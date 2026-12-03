#include "app/InferenceCadence.h"
#include "app/CloudCapturePacing.h"
#include "app/PipelineTiming.h"
#include <algorithm>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <sstream>
#include <string>
#include <vector>

using Cadence = vaporlock::InferenceCadence;
using D = Cadence::Decision;
static void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}
static Cadence::Clock::time_point at(double seconds) {
    return Cadence::Clock::time_point{} + std::chrono::duration_cast<Cadence::Clock::duration>(
        std::chrono::duration<double>(seconds));
}

static void verifySourceRateCapture() {
    using namespace std::chrono_literals;
    using namespace vaporlock::pipeline;
    int rate = -1;
    require(parseFrameRate(L"0", rate, true) && rate == kSourceCaptureRate, "Source-rate capture was rejected");
    require(!parseFrameRate(L"0", rate), "Inference accepted source-rate mode");
    require(!parseFrameRate(L"-1", rate, true), "Negative capture rate was accepted");
    require(parseFrameRate(L"2147483647", rate, true) && rate == kMaximumFrameRate,
            "The typed capture ceiling was lowered");
    FreshFrameSchedule schedule;
    const auto first = at(1);
    require(schedule.commit(first, 10), "First capped frame failed");
    require(schedule.next(kSourceCaptureRate) == FreshFrameSchedule::Time::min(),
            "Removing the cap retained a capture deadline");
    require(schedule.commit(first + 2ms, kSourceCaptureRate), "Source-rate frame was still paced");
    require(schedule.next(60) == first + 2ms + FreshFrameSchedule::period(60),
            "Restoring a cap ignored the last uncapped frame");
    require(!schedule.commit(first + 3ms, 60), "Restoring a cap allowed an early frame");

    Cadence detection;
    Cadence preview;
    int detections = 0, previews = 0;
    for (int i = 0; i < 1200; ++i) {
        const auto captured = at(2.0 + i / 120.0);
        require(schedule.commit(captured, kSourceCaptureRate), "A fresh uncapped frame was skipped");
        const bool accepted = detection.evaluate(captured, true, kSourceCaptureRate, 60, 0, true) == D::Run;
        if (accepted) ++detections;
        if (preview.evaluate(captured, accepted, 60, 15, 0, true) == D::Run) ++previews;
    }
    require(detections == 600, "Uncapped capture interfered with the detection rate");
    require(previews == 150, "Uncapped capture interfered with the preview rate");
}

static void verifyFreshCapturePacing() {
    using Schedule = vaporlock::pipeline::FreshFrameSchedule;
    using namespace std::chrono_literals;
    const auto first = at(1);
    Schedule schedule;
    require(!schedule.hasFresh(), "Fresh capture unexpectedly has a startup deadline");
    require(schedule.commit(first, 256), "First observation rejected");
    const auto deadline = schedule.next(256);
    require(deadline == first + Schedule::period(256), "Capture rate deadline drifted");
    require(!schedule.commit(deadline - Schedule::Clock::duration(1), 256),
            "Fresh capture exceeded the configured rate");
    require(schedule.next(256) == deadline, "An early acquisition advanced the capture rate deadline");
    require(schedule.next(128) == first + Schedule::period(128), "Live rate change retained the old deadline");
    require(schedule.commit(deadline + 10ms, 256), "Delayed fresh observation was lost");
    require(schedule.next(256) == deadline + 10ms + Schedule::period(256), "Fresh capture attempted to catch up");
    schedule.reset();
    require(!schedule.hasFresh() && schedule.commit(first, 256), "Fresh capture reset retained an old deadline");
    const auto fastest = Schedule::period(std::numeric_limits<int>::max());
    require(fastest >= Schedule::Clock::duration(1) && fastest < Schedule::period(1000000),
            "Configured frame rate clamped to the old ceiling");
}

static int simulateDesktopPolling(bool nonblocking, int sourceFps, int configuredFps,
                                  std::chrono::microseconds wakeDelay = {}) {
    using Schedule = vaporlock::pipeline::FreshFrameSchedule;
    using namespace std::chrono_literals;
    const auto start = at(1);
    const auto end = start + 10s;
    const auto sourcePeriod = Schedule::period(sourceFps);
    Schedule schedule;
    auto now = start;
    auto lastFrame = start;
    long long lastSourceFrame = -1;
    int fresh = 0;
    while (now < end) {
        if (schedule.hasFresh()) now = std::max(now, schedule.next(configuredFps));
        if (now >= end) break;
        const auto sourceFrame = (now - start) / sourcePeriod;
        if (sourceFrame <= lastSourceFrame) {
            // Model a coarse wait like the 13 ms acquisition delay observed on
            // Windows. The source continues presenting during both waits.
            now += nonblocking ? vaporlock::pipeline::desktopPollDelay(now - lastFrame) + wakeDelay : 13ms;
            continue;
        }
        require(schedule.commit(now, configuredFps), "Polling exceeded configured capture rate");
        lastSourceFrame = sourceFrame;
        lastFrame = now;
        ++fresh;
        now += 3ms; // Readback and inference finish before the next 120 Hz frame.
    }
    return fresh;
}

static std::vector<Cadence::Clock::time_point> simulatePhasePacing(
    vaporlock::pipeline::FreshFrameSchedule::Pacing pacing, int cap, bool pending,
    bool irregular, std::chrono::microseconds timerOvershoot) {
    using Schedule = vaporlock::pipeline::FreshFrameSchedule;
    using namespace std::chrono_literals;
    const auto end = at(10);
    std::vector<Schedule::Time> presented;
    for (int index = 0; index < 1200; ++index) {
        if (irregular && index > 0 && index * 848 / 1200 == (index - 1) * 848 / 1200)
            continue;
        const auto jitter = index % 2 ? 0us : 120us;
        presented.push_back(at(index / 120.0) + jitter);
    }
    Schedule schedule(pacing);
    std::vector<Schedule::Time> captured;
    std::size_t next = 0;
    auto now = presented.front();
    while (next < presented.size() && now < end) {
        if (schedule.hasFresh() && now < schedule.next(cap))
            now = schedule.next(cap) + timerOvershoot;
        if (now >= end) break;
        if (pending) {
            if (now < presented[next]) {
                now += 500us + timerOvershoot;
                continue;
            }
            // Like DXGI, a poll consumes the newest image already presented.
            next = std::upper_bound(presented.begin() + next, presented.end(), now) - presented.begin();
        } else {
            // Model a source that delivers only on the next presentation.
            next = std::lower_bound(presented.begin() + next, presented.end(), now) - presented.begin();
            if (next == presented.size()) break;
            now = presented[next++];
        }
        require(schedule.commit(now, cap), "Phase capture exceeded its admission deadline");
        captured.push_back(now);
        now += 7ms;
    }
    return captured;
}

static void verifyPhaseCapturePacing() {
    using Schedule = vaporlock::pipeline::FreshFrameSchedule;
    using Pacing = Schedule::Pacing;
    using namespace std::chrono_literals;
    const auto prior = simulatePhasePacing(Pacing::MinimumSpacing, 88, false, false, 0us);
    const auto phase = simulatePhasePacing(Pacing::KeepPhase, 88, false, false, 0us);
    const auto latePrior = simulatePhasePacing(Pacing::MinimumSpacing, 88, true, false, 1250us);
    const auto latePhase = simulatePhasePacing(Pacing::KeepPhase, 88, true, false, 1250us);
    const auto irregularPrior = simulatePhasePacing(Pacing::MinimumSpacing, 88, true, true, 1250us);
    const auto irregular = simulatePhasePacing(Pacing::KeepPhase, 88, true, true, 1250us);
    const auto equal = simulatePhasePacing(Pacing::KeepPhase, 120, true, false, 1250us);
    std::cout << "88 FPS on a 120 Hz source: presentation-driven " << prior.size() << " -> " << phase.size()
              << ", pending with timer overshoot " << latePrior.size() << " -> " << latePhase.size()
              << " frames in 10s. Irregular source: " << irregularPrior.size() << " -> " << irregular.size()
              << " frames. Equal cap: " << equal.size() << ".\n";
    require(prior.size() == 600 && phase.size() == 880, "88 FPS capture stayed locked to alternate 120 Hz presentations");
    require(latePrior.size() < 800 && latePhase.size() == 880, "Timer overshoot became permanent capture drift");
    require(irregular.size() >= 845 && irregular.size() <= 848, "Irregular 85 Hz source lost fresh captures");
    require(equal.size() == 1200, "120 FPS limit lost updates from a 120 Hz source");
    const auto verifyLimit = [](const auto& samples, int cap) {
        const auto interval = Schedule::period(cap);
        std::size_t first = 0;
        for (std::size_t i = 0; i < samples.size(); ++i) {
            while (samples[first] <= samples[i] - 1s) ++first;
            require(i - first + 1 <= static_cast<std::size_t>(cap + 1), "Rolling capture cap drift exceeded one frame");
            if (i) require(samples[i] - samples[i - 1] >= interval / 4, "Phase capture produced a burst");
        }
    };
    verifyLimit(phase, 88);
    verifyLimit(latePhase, 88);
    verifyLimit(irregular, 88);
    verifyLimit(equal, 120);
    Schedule schedule(Pacing::KeepPhase);
    const auto first = at(1);
    const auto interval = Schedule::period(88);
    require(schedule.commit(first, 88), "Phase schedule rejected its first frame");
    require(schedule.commit(first + interval + 2ms, 88), "Phase schedule rejected an ordinary late frame");
    require(schedule.next(88) == first + 2 * interval, "Ordinary jitter moved the scheduled phase");
    const auto lowerRate = Schedule::period(60);
    const auto changed = first + interval + 2ms + lowerRate;
    require(schedule.next(60) == changed, "Live rate change retained the old phase");
    require(schedule.commit(changed + 1ms, 60), "Phase schedule rejected the new rate");
    require(schedule.next(60) == changed + 1ms + lowerRate, "Phase schedule failed to anchor the new rate");
    const auto resumed = first + 1s;
    require(schedule.commit(resumed, 60), "Phase schedule rejected a post-stall frame");
    require(schedule.next(60) == resumed + lowerRate, "Phase schedule banked slots through a stall");
}

static void verifyPreviewPacing() {
    using Schedule = vaporlock::pipeline::FreshFrameSchedule;
    using namespace std::chrono_literals;
    constexpr int previewFps = 60;
    Cadence preview;
    Schedule minimumSpacing;
    int phaseFrames = 0, minimumSpacingFrames = 0;
    for (int i = 0; i < 900; ++i) {
        const auto completed = at(1.0 + i / 90.0) + (i % 2 ? 200us : 0us);
        if (preview.evaluate(completed, true, 256, previewFps, 0, true) == D::Run) ++phaseFrames;
        if (minimumSpacing.commit(completed, previewFps)) ++minimumSpacingFrames;
    }
    require(minimumSpacingFrames == 450, "Preview regression did not reproduce the 45 FPS cadence");
    require(phaseFrames >= 599 && phaseFrames <= 600, "Preview missed its 60 FPS cadence or exceeded its cap");

    for (int i = 0; i < 600; ++i) {
        const auto completed = at(12.0 + i / 60.0) + (i % 2 ? 2ms : 0ms);
        require(preview.evaluate(completed, true, 60, previewFps, 0, true) == D::Run,
                "Preview discarded a frame when its rate matched the paced producer");
    }
}

static void verifyWindowCaptureTiming() {
    vaporlock::pipeline::PipelineTiming timing;
    const auto report = [&] {
        std::ostringstream out;
        timing.json(out);
        return out.str();
    };
    require(report().find("capture_wgc_") == std::string::npos, "Idle window timing emitted unused stages");
    timing.captureWall.record(1.0);
    timing.windowDequeue.record(0.0);
    const auto gpu = report();
    require(gpu.find("\"capture_wgc_dequeue\":{\"count\":1") != std::string::npos &&
            gpu.find("capture_wgc_readback") == std::string::npos && gpu.find("capture_wgc_cpu_copy") == std::string::npos,
            "A GPU-only capture sample reported CPU work or lost a completed dequeue");
    timing.windowDequeue.record(.5);
    timing.windowReadback.record(1.0);
    timing.windowCpuCopy.record(.1);
    const auto mixed = report();
    require(mixed.find("\"capture_wgc_dequeue\":{\"count\":2") != std::string::npos &&
            mixed.find("\"capture_wgc_readback\":{\"count\":1") != std::string::npos &&
            mixed.find("\"capture_wgc_cpu_copy\":{\"count\":1") != std::string::npos,
            "Mixed capture stages lost their individual sample counts");
}

int main() {
    try {
        verifySourceRateCapture();
        verifyWindowCaptureTiming();
        verifyFreshCapturePacing();
        verifyPhaseCapturePacing();
        verifyPreviewPacing();
        const int coarseDesktop = simulateDesktopPolling(false, 120, 256);
        const int fastDesktop = simulateDesktopPolling(true, 120, 256);
        require(coarseDesktop >= 600 && coarseDesktop < 700, "Coarse wait did not reproduce source loss");
        require(fastDesktop == 1200, "Nonblocking capture missed fresh 120 Hz source frames");
        require(simulateDesktopPolling(true, 120, 256, std::chrono::microseconds(1250)) == 1200,
                "Nonblocking capture lost frames with measured timer wake jitter");
        require(simulateDesktopPolling(true, 120, 60) <= 600, "Polling exceeded user's 60 FPS limit");
        require(simulateDesktopPolling(true, 60, 256) == 600, "Polling produced duplicate desktop frames");
        require(simulateDesktopPolling(true, 120, 0) == 1200, "Source-rate polling repeated or skipped supplied frames");
        std::cout << "Desktop capture simulation: " << coarseDesktop << " -> " << fastDesktop
                  << " fresh frames in 10s (120 Hz source, 256 FPS cap).\n";
        for (int rate : {30, 60, 120, 144, 240, 256, 360, 1000}) {
            for (int seed = 0; seed < 5; ++seed) {
                Cadence cadence;
                for (int i = 0; i < rate * 10; ++i) {
                    const double jitter = ((i * 17 + seed * 11) % 19) * .000002;
                    require(cadence.evaluate(at(i / double(rate) + jitter), true, rate, rate, 0, true) == D::Run,
                            "Equal paced limits discarded a fresh frame with skip=0");
                }
            }
        }
        int oldRuns = 0, repairedRuns = 0;
        double oldLast = -1;
        Cadence cadence;
        for (int i = 0; i < 1200; ++i) {
            const double t = i / 120.0 + (i % 2 == 0 ? .00008 : 0);
            if (oldLast < 0 || t - oldLast >= 1.0 / 60) { ++oldRuns; oldLast = t; }
            if (cadence.evaluate(at(t), true, 120, 60, 0, true) == D::Run) ++repairedRuns;
        }
        require(oldRuns < 500, "Regression stimulus did not reproduce the old loss");
        require(repairedRuns >= 599 && repairedRuns <= 601, "Deadline cadence failed 60 Hz target");
        for (int seed = 0; seed < 5; ++seed) {
            Cadence c; int runs = 0;
            for (int i = 0; i < 2560; ++i) {
                double t = i / 256.0 + ((i * 13 + seed) % 23) * .000004;
                if (c.evaluate(at(t), true, 256, 120, 0, true) == D::Run) ++runs;
            }
            require(runs >= 1198 && runs <= 1201, "Mixed limits lost cadence or exceeded rate");
        }
        Cadence skipped;
        for (int seed = 0; seed < 5; ++seed) {
            Cadence sparse, explicitHalf, unpaced;
            int sparseRuns = 0, skippedRuns = 0, unpacedRuns = 0;
            for (int i = 0; i < 1200; ++i) {
                const auto t = at(i / 120.0 + ((17 * i + 11 + seed) % 19) * .000002);
                if (sparse.evaluate(t, i % 2 == 0, 120, 60, 0, true) == D::Run) ++sparseRuns;
                if (explicitHalf.evaluate(t, true, 120, 60, 1, true) == D::Run) ++skippedRuns;
                if (i % 2 == 0 && unpaced.evaluate(t, true, 60, 60, 0, false) == D::Run) ++unpacedRuns;
            }
            require(sparseRuns == 600, "Sparse fresh frames lost to jitter");
            require(skippedRuns == 600, "Explicit skip plus rate gate lost to jitter");
            require(unpacedRuns == 600, "GUI equal-rate jitter lost frames");
        }
        // Repeated near-deadline calls cannot accumulate unlimited rate credit.
        Cadence bounded; int boundedRuns = 0;
        for (int i = 0; i < 100000; ++i) {
            const double seconds = i * .0001;
            if (bounded.evaluate(at(seconds), true, 10000, 60, 0, true) == D::Run) ++boundedRuns;
            require(boundedRuns <= int((seconds + .00025) * 60) + 1, "Timing allowance exceeded bounded credit");
        }
        for (int i = 0; i < 300; ++i) {
            require(skipped.evaluate(at(i / 60.0), false, 60, 60, 2, true) == D::NoFreshFrame,
                    "Cached image admitted");
            require(skipped.evaluate(at(i / 60.0), true, 60, 60, 2, true) ==
                    (i % 3 == 2 ? D::Run : D::ExplicitSkip), "Explicit skip counted cached frames");
        }
        Cadence stalled;
        require(stalled.evaluate(at(0), true, 120, 60, 0, true) == D::Run, "First frame lost");
        require(stalled.evaluate(at(8), true, 120, 60, 0, true) == D::Run, "Stall recovery lost fresh frame");
        require(stalled.evaluate(at(8.000001), true, 120, 60, 0, true) == D::RateLimited, "Catch-up burst after stall");
        require(stalled.evaluate(at(8.000002), true, 120, 120, 0, true) == D::Run, "Live limit change retained old deadline");
        // GUI timer callbacks are not guaranteed capture-paced; no bypass there.
        Cadence gui;
        require(gui.evaluate(at(0), true, 60, 60, 0, false) == D::Run, "GUI first frame");
        require(gui.evaluate(at(.001), true, 60, 60, 0, false) == D::RateLimited, "Unpaced callback bypassed cap");
        gui.reset();
        require(gui.evaluate(at(.001), true, 60, 60, 0, false) == D::Run, "Reset retained deadline");
        std::cout << "PASS: 40 equal-limit jitter runs, 5 mixed-limit runs, stale/skip/stall/reset checks.\n"
                  << "Regression 10s: old=" << oldRuns << " repaired=" << repairedRuns << " target=600\n";
        return 0;
    } catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
