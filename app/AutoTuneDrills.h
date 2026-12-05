// Included in the engine translation unit so drills use its tracker, selector and scheduler.
// All detections, input states and output reports here are in memory.
#pragma once

namespace auto_tune {

struct Environment {
    double unitsX, unitsY, delayMs, slowDelayMs, frameMs, inferenceMs, grabRange;
    int seed, repeats;
    int stick;
    double rateX, rateY, deadzone, exponent;
};

enum class Drill { Stationary, Strafe, Crossing, Occlusion, Far };
constexpr int episodeMs = 1900;

struct Metrics {
    int episodes = 0, missed = 0, wrong = 0, decisions = 0, samples = 0;
    int eligible = 0, visible = 0, unrecovered = 0, gaps = 0;
    double squaredError = 0, overshoot = 0, settle = 0, recovery = 0;
};

void episode(const AppConfig& config, const Environment& env, Drill drill, unsigned seed, Metrics& m) {
    auto uniform = [&seed]() {
        seed = 1664525u * seed + 1013904223u;
        return static_cast<double>(seed) / 4294967296.;
    };
    const int w = config.captureRegion.width, h = config.captureRegion.height;
    const auto [refX, refY] = aimingReference(w, h, config);
    const double sceneScale = std::min(w, h) / 640.;
    const double range = std::min(env.grabRange, .42 * std::min(w,h));
    const double distance = range * (drill == Drill::Far ? .82 + .12 * uniform() : .30 + .12 * uniform());
    const double firstAngle = uniform() * 6.28318530718;
    double ux = 0, uy = 0;
    // The user's exclusion rectangles express intent. Starting a required dummy
    // inside one would punish a correctly functioning selector for leaving it alone.
    for (int direction = 0; direction < 16; ++direction) {
        const double angle = firstAngle + direction * 2.39996323;
        ux = std::cos(angle); uy = std::sin(angle);
        bool allowed = true;
        for (int sample = 0; sample <= 8; ++sample) {
            const double x = refX + ux*distance*sample/8., y = refY + uy*distance*sample/8.;
            if (x < 0 || x >= w || y < 0 || y >= h || pointExcluded(x,y,config,w,h)) allowed = false;
        }
        if (allowed) break;
    }
    const double tolerance = std::max(1.5, 4. * sceneScale);
    const double speed = (110. + 95. * uniform()) * sceneScale;
    const double delay = env.delayMs + (env.slowDelayMs - env.delayMs) * uniform();
    const double inferenceMs = env.inferenceMs * (.75 + .5 * uniform());
    const double frameMs = env.frameMs * (.91 + .18 * uniform());
    const double noisePhase = uniform() * 6.28;
    const int gapBegin = 880 + static_cast<int>(uniform() * 100);
    const int gapEnd = gapBegin + 80 + static_cast<int>(uniform() * 115);
    const auto filter = parseDetectionClassFilter(config.classFilter);
    const int classId = filter.classes.empty() ? 0 : filter.classes.front();

    int tick = 0;
    double viewX = 0, viewY = 0;
    struct Motion {int due; double x, y;};
    std::deque<Motion> pending;
    const AimTime epoch = AimTime{} + std::chrono::seconds(20);
    bool armed = false;
    double velocityX = 0, velocityY = 0;
    SHORT previousStickX = 0, previousStickY = 0;
    AimOutputScheduler scheduler(
        [&](const AimReport& r, const AimInputs&, const AppConfig&, AimOutputStatus&) {
            const int due = tick + static_cast<int>(std::round(delay));
            if (env.stick) {
                if (r.stickX != previousStickX || r.stickY != previousStickY) {
                    previousStickX = r.stickX; previousStickY = r.stickY;
                    const double sx = r.stickX/32767., sy = -r.stickY/32767.;
                    auto response = [&](double axis) {
                        const double value = std::clamp((std::abs(axis)-env.deadzone)/(1-env.deadzone),0.,1.);
                        return std::copysign(std::pow(value,env.exponent),axis);
                    };
                    pending.push_back({due,response(sx)*env.rateX,response(sy)*env.rateY});
                }
            } else if (r.dx || r.dy) pending.push_back({due,r.dx/env.unitsX,r.dy/env.unitsY});
            return true;
        },
        [&](const AppConfig&) { AimInputs input; input.down = armed; return input; });
    const auto generation = scheduler.configure(config);
    // Arm on release just as a new interactive output session would.
    AimTime now = epoch;
    scheduler.pollOnce(epoch-std::chrono::milliseconds(1));
    armed = true;
    IoUTracker tracker;
    TargetSelector selector;
    struct Frame {int captured, ready; bool visible; std::vector<Detection> boxes;};
    std::deque<Frame> frames;
    double nextFrame = uniform() * frameMs;
    int nearSince = -1, settled = -1, recoveryAt = -1;
    double overshoot = 0;
    ++m.episodes;
    for (tick = 0; tick < episodeMs; ++tick) {
        now = epoch + std::chrono::milliseconds(tick);
        while (!pending.empty() && pending.front().due <= tick) {
            if (env.stick) { velocityX = pending.front().x; velocityY = pending.front().y; }
            else { viewX += pending.front().x; viewY += pending.front().y; }
            pending.pop_front();
        }
        viewX += velocityX * .001; viewY += velocityY * .001;
        const double travel = drill == Drill::Strafe && tick >= 550 ?
            speed * std::sin((tick-550) * .0035) / 3.5 : 0.;
        const double tx = ux * distance - uy * travel, ty = uy * distance + ux * travel;
        const double errorX = tx - viewX, errorY = ty - viewY;
        const bool visible = drill != Drill::Occlusion || tick < gapBegin || tick >= gapEnd;
        if (tick >= nextFrame) {
            Frame frame{tick, tick + static_cast<int>(std::round(inferenceMs)), visible, {}};
            auto add = [&](double x, double y, bool intended) {
                Track shape;
                shape.detection.classId = classId;
                const double width = sceneScale * (intended ? 32. : 27.);
                const double height = sceneScale * (intended ? 79. : 68.);
                const auto [ox,oy] = rawTargetAnchorForBox(shape,config,{0,0,width,height});
                const double jitter = .45 * sceneScale;
                Detection d;
                d.classId = classId;
                d.label = intended ? L"reference" : L"neighbour";
                d.confidence = .91 + .035 * std::sin(.011*tick + noisePhase);
                d.box = {refX + x - viewX - ox + jitter * std::sin(.037*tick + noisePhase),
                         refY + y - viewY - oy + jitter * std::cos(.031*tick + noisePhase), width, height};
                if (d.box.cx() >= 0 && d.box.cx() < w && d.box.cy() >= 0 && d.box.cy() < h)
                    frame.boxes.push_back(std::move(d));
            };
            if (visible && filter.accepts(classId)) add(tx,ty,true);
            if (drill == Drill::Crossing && tick > 460) {
                double crossing = (1120.-tick) / 1000. * speed * 1.8;
                add(tx + ux * crossing - uy * 10 * sceneScale,ty + uy * crossing + ux * 10 * sceneScale,false);
            }
            if (drill == Drill::Occlusion && tick > 560) {
                const double separation = std::max(18. * sceneScale, range * .79);
                add(tx + ux * separation, ty + uy * separation,false);
            }
            frames.push_back(std::move(frame));
            nextFrame += frameMs;
        }
        while (!frames.empty() && frames.front().ready <= tick) {
            const Frame& frame = frames.front();
            const auto captured = epoch + std::chrono::milliseconds(frame.captured);
            auto tracks = tracker.update(frame.boxes, config, captured);
            auto selected = selector.select(tracks,w,h,config,now);
            const bool fresh = selected && targetEligibleForOutput(*selected,config,now,w,h);
            const bool right = fresh && selected->detection.label == L"reference";
            ++m.decisions;
            if (fresh && !right) ++m.wrong;
            if (frame.visible) {
                ++m.visible;
                if (right) ++m.eligible;
            }
            if (drill == Drill::Occlusion && frame.captured >= gapEnd && right && recoveryAt < 0)
                recoveryAt = tick-gapEnd;
            const double distanceNow = std::hypot(errorX,errorY);
            if (settled < 0) {
                if (right && frame.visible && distanceNow <= tolerance) {
                    if (nearSince < 0) nearSince = tick;
                    if (tick - nearSince >= 70) settled = nearSince;
                } else nearSince = -1;
            }
            scheduler.publish(selected,w,h,captured,generation);
            frames.pop_front();
        }
        scheduler.pollOnce(now);
        if (visible && tick >= 120 && tick % 10 == 0) {
            m.squaredError += errorX * errorX + errorY * errorY;
            ++m.samples;
        }
        if (drill == Drill::Stationary || drill == Drill::Far)
            overshoot = std::max(overshoot,-(errorX*ux+errorY*uy));
    }
    m.overshoot = std::max(m.overshoot,overshoot);
    m.missed += settled < 0;
    m.settle += settled < 0 ? episodeMs : settled;
    if (drill == Drill::Occlusion) {
        ++m.gaps;
        m.unrecovered += recoveryAt < 0;
        m.recovery += recoveryAt < 0 ? episodeMs-gapEnd : recoveryAt;
    }
}

int runDrills(std::istream& input, std::ostream& output) {
    Environment env{};
    std::string line, extra;
    if (!std::getline(input,line)) return 2;
    std::istringstream header(line);
    if (!(header >> env.unitsX >> env.unitsY >> env.delayMs >> env.slowDelayMs >> env.frameMs
          >> env.inferenceMs >> env.grabRange >> env.seed >> env.repeats >> env.stick
          >> env.rateX >> env.rateY >> env.deadzone >> env.exponent) || header >> extra
        || !(std::abs(env.unitsX) >= .001 && std::abs(env.unitsX) <= 1000
             && std::abs(env.unitsY) >= .001 && std::abs(env.unitsY) <= 1000
             && env.delayMs >= 0 && env.slowDelayMs >= env.delayMs && env.slowDelayMs <= 1000
             && env.frameMs >= 1 && env.frameMs <= 500 && env.inferenceMs >= 0 && env.inferenceMs <= 500
             && env.grabRange >= 1 && env.grabRange <= 1000000 && env.repeats >= 1 && env.repeats <= 12
             && (env.stick==0 || env.stick==1) && std::abs(env.rateX)<=1000000 && std::abs(env.rateY)<=1000000
             && env.deadzone>=0 && env.deadzone<=.5 && env.exponent>=1 && env.exponent<=3)) return 2;
    AppConfig config;
    int count = 0;
    while (std::getline(input,line)) {
        if (line != "score") {
            auto i = line.find('\t');
            if (i == std::string::npos || line.size() > 16384) return 2;
            auto key = narrowToWide(line.substr(0,i)), value = narrowToWide(line.substr(i+1));
            if (!(key == L"exclusion_zones" ? parseExclusionZones(value,config.exclusionZones)
                                             : applyLiveSetting(config,key,value))) return 2;
            continue;
        }
        if (++count > 96) return 2;
        // Only a simulated relative mouse exists here. Never initialize a capture or transport.
        config.movementEnabled = true; config.observeOnly = false;
        config.motionCompensationEnabled = false; config.eventActionEnabled = false;
        config.activationMode = 0;
        config.outputTransport = env.stick ? vaporlock::hardware::kVirtualXboxTransport : vaporlock::hardware::kMouseTransport;
        Metrics m;
        for (int i=0; i<env.repeats; ++i) {
            for (Drill d : {Drill::Stationary, Drill::Strafe, Drill::Crossing, Drill::Occlusion, Drill::Far})
                episode(config,env,d,static_cast<unsigned>(env.seed) + 7919u*i + 9721u*static_cast<unsigned>(d),m);
        }
        output << "{\"version\":1,\"episodes\":" << m.episodes << ",\"missed\":" << m.missed
               << ",\"wrong_fraction\":" << double(m.wrong)/m.decisions
               << ",\"coverage\":" << double(m.eligible)/std::max(1,m.visible)
               << ",\"unrecovered\":" << m.unrecovered << ",\"recovery_ms\":" << m.recovery/m.gaps
               << ",\"settle_ms\":" << m.settle/m.episodes << ",\"overshoot_px\":" << m.overshoot
               << ",\"rms_error_px\":" << std::sqrt(m.squaredError/m.samples) << "}" << std::endl;
        config = AppConfig{};
    }
    return count ? 0 : 2;
}

}  // namespace auto_tune

