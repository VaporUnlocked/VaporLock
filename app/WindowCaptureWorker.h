#pragma once
#include "CaptureQualification.h"
#include "CloudCapturePacing.h"
#include "PipelineScheduler.h"
#include "WindowCapture.h"

#include <functional>
#include <thread>

namespace vaporlock::video {

// One producer owns the WGC session after open(). The pending slot holds the
// newest complete native observation while the consumer processes its own frame.
template<class Source>
class WindowCaptureWorkerFor {
public:
    using Result = Input::Result;
    struct Request {
        Crop crop;
        int fps;
        std::uint64_t revision;
        std::pair<int, int> gpuInputSize;
        bool gpuResize = false;
        bool shareModelTexture = false;
    };
    struct Packet {
        Frame frame;
        std::shared_ptr<capture::TextureFrame> texture;
        CaptureFrameIdentity identity;
        Clock::time_point acquired{};
        std::int64_t capturedAtMs = 0;
        double captureMs = 0, pacingWaitMs = 0, pacingOvershootMs = 0;
        WindowCaptureTiming timing;
    };
    struct Progress {
        std::uint64_t acquired = 0, replaced = 0, retired = 0, poolDiscards = 0, emptyPolls = 0;
        std::optional<double> minimumIntervalMs;
        bool highResolutionPacing = false;
    };
    using SourceChanged = std::function<void(CaptureFrameIdentity)>;

    explicit WindowCaptureWorkerFor(Source& source, SourceChanged changed = {})
        : source_(source), sourceChanged_(std::move(changed)), signal_(CreateEventW(nullptr, FALSE, FALSE, nullptr)),
          producer_([this] { run(); }) {}
    ~WindowCaptureWorkerFor() {
        stop();
        if (signal_) CloseHandle(signal_);
    }
    WindowCaptureWorkerFor(const WindowCaptureWorkerFor&) = delete;
    WindowCaptureWorkerFor& operator=(const WindowCaptureWorkerFor&) = delete;

    Result take(Request request, Packet& output, std::chrono::milliseconds timeout) {
        std::unique_lock lock(mutex_);
        if (!request_ || request_->revision != request.revision || request_->gpuInputSize != request.gpuInputSize
                || request_->gpuResize != request.gpuResize || request_->shareModelTexture != request.shareModelTexture) {
            ++serial_;
            if (ready_) ++progress_.retired;
            discardPending();
            if (signal_) SetEvent(signal_);
            wake_.notify_one();
        }
        // The dataset admission deadline can advance within the same revision.
        request_ = request;
        wake_.wait_for(lock, timeout, [&] { return stopping_ || terminal_ || ready_; });
        if (terminal_) return *terminal_;
        if (stopping_ || !ready_) return Result::Pending;
        std::swap(output, pending_);
        discardPending();
        return Result::Ready;
    }
    Progress progress() {
        std::lock_guard lock(mutex_);
        return progress_;
    }
    template<class Action>
    bool withCurrentSource(CaptureFrameIdentity id, Action action) {
        std::lock_guard lock(mutex_);
        if (stopping_ || terminal_ || !request_ || id.configRevision != request_->revision ||
                id.session != 1 || id.sourceGeneration != sourceGeneration_) return false;
        action();
        return true;
    }
    void stop() {
        {
            std::lock_guard lock(mutex_);
            stopping_ = true;
            wake_.notify_all();
            if (signal_) SetEvent(signal_);
        }
        if (producer_.joinable()) producer_.join();
    }

private:
    void discardPending() {
        ready_ = false;
        pending_.texture.reset();
        pending_.frame.sample.texture.reset();
    }
    void run() {
        struct Apartment {
            HRESULT result = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
            ~Apartment() { if (SUCCEEDED(result)) CoUninitialize(); }
        } apartment;
        pipeline::DeadlineWait wait;
        pipeline::FreshFrameSchedule schedule(pipeline::FreshFrameSchedule::Pacing::KeepPhase);
        Packet next;
        auto size = source_.sourceSize();
        std::optional<collection::CropRect> lastRegion;
        double pacingWait = 0, pacingOvershoot = 0;
        for (;;) {
            Request request{};
            std::uint64_t serial;
            {
                std::unique_lock lock(mutex_);
                wake_.wait(lock, [&] { return stopping_ || request_.has_value(); });
                if (stopping_) return;
                request = *request_;
                serial = serial_;
            }
            const auto cancelled = [&] { return stopping_ || serial_ != serial; };
            const auto before = Clock::now();
            const auto deadline = schedule.next(request.fps);
            if (before < deadline && !source_.isClosed()) {
                if (!wait.until(deadline, signal_, [&] { return cancelled() || source_.isClosed(); })) continue;
                const auto woke = Clock::now();
                pacingWait = std::chrono::duration<double, std::milli>(woke - before).count();
                pacingOvershoot = std::chrono::duration<double, std::milli>(woke - deadline).count();
            }
            const auto region = cropRect(size.first, size.second, request.crop);
            const bool useTexture = validDimensions(region.width, region.height)
                && (request.gpuResize || request.gpuInputSize == std::pair{region.width, region.height});
            const auto started = Clock::now();
            Result result = Result::Failed;
            try {
                result = source_.poll(request.crop, request.fps, next.frame, useTexture ? &next.texture : nullptr,
                                      useTexture && request.shareModelTexture);
            } catch (const std::exception&) {
                // A readback allocation or session error must reach the consumer.
            }
            const auto acquired = Clock::now();
            const auto newSize = source_.sourceSize();
            if (result == Result::Ready) {
                next.acquired = acquired;
                next.captureMs = std::chrono::duration<double, std::milli>(acquired - started).count();
                next.capturedAtMs = std::chrono::duration_cast<std::chrono::milliseconds>(
                    std::chrono::system_clock::now().time_since_epoch()).count();
                next.timing = source_.lastTiming();
                next.pacingWaitMs = std::exchange(pacingWait, 0.);
                next.pacingOvershootMs = std::exchange(pacingOvershoot, 0.);
                schedule.commit(acquired, request.fps);
            }
            {
                std::unique_lock lock(mutex_);
                if (stopping_) return;
                progress_.highResolutionPacing = wait.highResolution();
                progress_.poolDiscards = source_.discardedFrames();
                progress_.minimumIntervalMs = source_.minimumUpdateIntervalMs();
                if (result == Result::Ready) ++progress_.acquired;
                else if (result == Result::Pending) ++progress_.emptyPolls;
                const bool ended = result == Result::Failed || result == Result::Finished;
                const bool resized = size != newSize;
                size = newSize;
                if (resized) lastRegion.reset();
                const bool geometryChanged = result == Result::Ready && lastRegion && *lastRegion != region;
                if (ended || resized || geometryChanged) {
                    ++sourceGeneration_;
                    if (ready_) ++progress_.retired;
                    discardPending();
                    if (ended) terminal_ = result;
                    const CaptureFrameIdentity id{1, sourceGeneration_, std::max<std::uint64_t>(progress_.acquired, 1), request.revision};
                    lock.unlock();
                    if (sourceChanged_) sourceChanged_(id);
                    lock.lock();
                }
                if (ended) { wake_.notify_all(); return; }
                if (!cancelled() && result == Result::Ready) {
                    lastRegion = region;
                    next.identity = {1, sourceGeneration_, progress_.acquired, request.revision};
                    if (ready_) ++progress_.replaced;
                    std::swap(next, pending_);
                    ready_ = true;
                    wake_.notify_one();
                } else if (result == Result::Ready) ++progress_.retired;
                // Reuse the pixel vectors, but release overwritten leases before
                // asking the finite texture pool for another observation.
                next.texture.reset();
                next.frame.sample.texture.reset();
            }
            if (result == Result::Pending) {
                const auto event = source_.frameReadyEvent();
                wait.until(acquired + std::chrono::milliseconds(event ? 50 : 2), signal_, cancelled, event);
            }
        }
    }

    Source& source_;
    SourceChanged sourceChanged_;
    HANDLE signal_ = nullptr;
    std::mutex mutex_;
    std::condition_variable wake_;
    std::atomic<bool> stopping_{false};
    std::atomic<std::uint64_t> serial_{0};
    std::uint64_t sourceGeneration_ = 1;
    std::optional<Request> request_;
    std::optional<Result> terminal_;
    Packet pending_;
    bool ready_ = false;
    Progress progress_;
    std::thread producer_;
};

using WindowCaptureWorker = WindowCaptureWorkerFor<WindowInput>;
}
