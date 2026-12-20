#include "app/KeyboardMousePad.h"

#include <iostream>
#include <set>
#include <stdexcept>

using namespace vaporlock::kbm;
using namespace std::chrono_literals;

static void require(bool ok, const char* message) { if (!ok) throw std::runtime_error(message); }

static Pad build(const Options& options, std::set<int> keys, double speedX = 0, double speedY = 0) {
    return buildPad(options, [&](int key) { return keys.contains(key); }, speedX, speedY);
}

static void bindings() {
    Bindings value = defaultBindings();
    require(value[A] == VK_SPACE && value[MoveUp] == 'W' && value[RightTrigger] == VK_LBUTTON
        && value[Y] == kWheelUp && value[Walk] == VK_LCONTROL, "default bindings changed");
    for (const wchar_t* bad : {L"a", L"a=", L"=q", L"a=q;a=e", L"unknown=q", L"a=alt", L"a=win", L"a=f13", L"a=f0", L"a=Q", L";"}) {
        auto copy = value;
        require(!parseBindings(bad, copy) && copy == value, "a malformed binding list was accepted or applied");
    }
    require(parseBindings(L"a=f12;b=none", value) && value[A] == VK_F12 && value[B] == 0 && value[MoveUp] == 0,
        "a valid binding list was not applied");
    require(!keyFromName(L"") && keyFromName(L"mouse5") == VK_XBUTTON2, "key names changed");
}

static void buttonsAndMovement() {
    Options options;
    require(build(options, {}) == Pad{}, "idle input is not neutral");
    const auto pad = build(options, {VK_SPACE, 'C', 'R', kWheelUp, 'Q', 'E', VK_LSHIFT, 'V', VK_TAB, VK_ESCAPE,
        '1', '2', '3', '4', VK_LBUTTON, VK_RBUTTON});
    require(pad.buttons == 0xF3FF && pad.leftTrigger == 255 && pad.rightTrigger == 255, "a button is missing");
    const auto up = build(options, {'W'});
    const auto diagonal = build(options, {'W', 'D'});
    require(up.leftY == 32767 && up.leftX == 0, "forward is not a full stick");
    require(std::abs(std::hypot(diagonal.leftX, diagonal.leftY) - 32767) < 2, "diagonal movement left the stick circle");
    require(build(options, {'W', 'S', 'A', 'D'}) == Pad{}, "opposing keys did not cancel");
    require(std::abs(build(options, {'W', VK_LCONTROL}).leftY - 16384) <= 1, "walk does not halve movement");
    TriggerRamp ramp;
    const Clock::time_point start{10s};
    int previous = -1;
    for (int ms = 0; ms <= 100; ++ms) {
        const int value = ramp.apply(true, 100, start + ms * 1ms);
        require(std::abs(value - 2.55 * ms) < .51 && value > previous, "the trigger does not rise 1% per millisecond");
        previous = value;
    }
    require(ramp.apply(true, 100, start + 5s) == 255, "a held trigger did not stay fully pulled");
    require(ramp.apply(false, 100, start + 5001ms) == 0, "letting go did not release the trigger at once");
    require(ramp.apply(true, 100, start + 5002ms) == 0 && ramp.apply(true, 100, start + 5052ms) == 128, "the next click did not start over");
    require(TriggerRamp{}.apply(true, 0, start) == 255, "zero pull time is not instant");
    options.bindings[Walk] = 0;
    require(build(options, {'W', 0}).leftY == 32767, "an unbound control was read as held");
}

static void mouseStick() {
    Options options;
    options.deadzone = 0;
    const auto right = stickFromSpeed(kFullDeflectionCounts / 2, 0, options);
    require(std::abs(right.first - 16384) <= 1 && right.second == 0, "mouse speed is not proportional");
    require(stickFromSpeed(0, -1000, options).second > 0, "moving the mouse up must push the stick up");
    options.invertY = true;
    require(stickFromSpeed(0, -1000, options).second < 0, "vertical inversion is ignored");
    const auto flick = stickFromSpeed(1e9, 1e9, options);
    require(std::abs(std::hypot(flick.first, flick.second) - 32767) < 2 && flick.first > 0, "a fast flick left the stick circle");
    require(stickFromSpeed(std::nan(""), 0, options) == std::pair<std::int16_t, std::int16_t>{}, "invalid speed moved the stick");
    options.deadzone = .2;
    require(std::hypot(stickFromSpeed(1, 0, options).first, 0) >= 32767 * .2, "slow motion stays inside the dead zone");
    require(stickFromSpeed(0, 0, options) == std::pair<std::int16_t, std::int16_t>{}, "the dead zone boost moves an idle stick");
    options.deadzone = 0; options.curve = 2;
    require(std::abs(stickFromSpeed(kFullDeflectionCounts / 2, 0, options).first - 8192) <= 1, "the response curve is ignored");
}

static void mouseSpeed() {
    const Clock::time_point start{10s};
    // Ordinary mice report every 8 ms with uneven timing. The stick must hold
    // steady between reports instead of pulsing with each one.
    for (const int reportMs : {1, 2, 8}) {
        MouseSpeed speed;
        double low = 1e9, high = 0;
        int next = 0;
        for (int step = 0; step < 400; ++step) {
            if (step == next * reportMs) { speed.add(4.0 * reportMs, -2.0 * reportMs, start + step * 1ms + (next * 7 % 5) * 100us); ++next; }
            const auto [x, y] = speed.sample(start + step * 1ms + 1ms, 16);
            if (step > 250) { low = std::min(low, x); high = std::max(high, x); }
        }
        require(low > 3600 && high < 4400, "constant mouse movement does not hold the stick steady");
    }
    MouseSpeed speed;
    speed.add(50, 0, start);
    double total = 0;
    for (int step = 0; step < 200; ++step) total += speed.sample(start + step * 1ms, 16).first * .001;
    require(std::abs(total - 50) < 1, "mouse movement was lost or repeated");
    require(speed.sample(start + 100ms, 16) == std::pair{0.0, 0.0}, "the stick did not stop with the mouse");
    speed.add(50, 0, start + 140ms);
    speed.clear();
    require(speed.sample(start + 145ms, 16) == std::pair{0.0, 0.0}, "paused movement was replayed");
}

static void flickCarry() {
    const Clock::time_point start{10s};
    Options options;
    // A quick flick at twice full speed ends up at the same place as a mouse.
    const auto turned = [&](int carryMs, double speed, int flickMs) {
        options.carryMs = carryMs;
        FlickCarry carry;
        double total = 0;
        for (int step = 0; step < 400; ++step) {
            const auto [x, y] = carry.apply(step > 0 && step <= flickMs / 2 ? speed : 0, 0, options, start + step * 2ms);
            require(y == 0 && x <= kFullDeflectionCounts + 1e-6, "carry-over left the stick range");
            total += x * .002;
            if (step == 399) require(x == 0, "carry-over never ended");
        }
        return total;
    };
    require(std::abs(turned(150, 2 * kFullDeflectionCounts, 100) - .2 * kFullDeflectionCounts) < 1, "a fast flick lost distance");
    require(std::abs(turned(0, 2 * kFullDeflectionCounts, 100) - .1 * kFullDeflectionCounts) < 1, "carry-over ignored zero");
    require(std::abs(turned(150, 9 * kFullDeflectionCounts, 100) - .25 * kFullDeflectionCounts) < 40, "carry-over ignored its limit");
    require(std::abs(turned(150, 2000, 100) - 200) < 1, "normal movement was changed");
    FlickCarry carry;
    options.carryMs = 150;
    for (int step = 0; step < 50; ++step) carry.apply(40000, 0, options, start + step * 2ms);
    require(carry.apply(-500, 0, options, start + 100ms).first == -500, "carry-over fought a change of direction");
    options.sensitivityX = 0;
    require(std::isfinite(carry.apply(500, 0, options, start + 102ms).first), "zero sensitivity broke carry-over");
}

// A game that builds up turning speed at a fixed rate and stops at once still
// turns as far as the mouse moved, also when one direction is slower.
static void turnBuildUp() {
    Options options;
    options.carryMs = 450;
    options.turnRampMs = 300;
    options.sensitivityY = 2.8;
    const double gain = kFullDeflectionCounts / .3 * .001;  // Counts per second gained each millisecond.
    const auto camera = [&](double& speed, double asked) {
        speed = asked * speed < 0 ? 0 : speed;
        speed = std::copysign(std::min(std::abs(asked), std::abs(speed) + gain), asked);
        return speed * .001;
    };
    for (const int rampMs : {0, 300}) for (const bool vertical : {false, true}) for (const double counts : {600.0, -600.0}) for (const int durationMs : {60, 160, 600}) {
        options.turnRampMs = rampMs;
        const Clock::time_point start{10s};
        MouseSpeed speed;
        FlickCarry carry;
        double turned = 0, turning = 0, last = 0;
        for (int step = 0; step < 2500; ++step) {
            const auto now = start + step * 1ms;
            const double moved = step < durationMs ? counts / durationMs : 0;
            speed.add(vertical ? 0 : moved, vertical ? moved : 0, now);
            const auto measured = speed.sample(now, options.smoothingMs);
            const auto [x, y] = carry.apply(measured.first, measured.second, options, now);
            last = vertical ? y : x;
            turned += camera(turning, last);
            require(last * counts >= 0, "turn build-up turned back");
        }
        require(last == 0, "turn build-up never ended");
        const double part = turned / counts;
        // The estimate trails by about a frame, so short flicks stay a little under.
        if (rampMs) require(part > .86 && part < 1.02, "turn build-up lost distance");
        else if (!vertical && durationMs < 200) require(part < .7, "the simulated game does not build up speed");
    }
}

// Out of the box, every mouse count turns the stick's camera by the same amount.
static void oneToOne() {
    const Options options;
    require(options.deadzone == 0 && options.curve == 1 && options.sensitivityX == 1 && options.sensitivityY == 1,
        "the default mapping is not one to one");
    for (const double speed : {100.0, 1000.0, 4000.0, 8000.0}) {
        const double expected = speed / kFullDeflectionCounts * 32767.0;
        require(std::abs(stickFromSpeed(speed, 0, options).first - expected) <= 1
            && std::abs(stickFromSpeed(0, -speed, options).second - expected) <= 1, "stick tilt does not follow mouse speed");
    }
    // The same distance turns equally far at any speed and report rate.
    for (const int reportMs : {1, 8}) for (const int durationMs : {160, 400, 1600}) {
        const Clock::time_point start{10s};
        MouseSpeed speed;
        FlickCarry carry;
        double turned = 0;
        for (int step = 0; step < 2500; ++step) {
            const auto now = start + step * 1ms;
            if (step < durationMs && step % reportMs == 0) speed.add(1200.0 * reportMs / durationMs, 0, now);
            const auto measured = speed.sample(now, options.smoothingMs);
            const auto [x, y] = carry.apply(measured.first, measured.second, options, now);
            turned += stickFromSpeed(x, y, options).first / 32767.0 * kFullDeflectionCounts * .001;
        }
        require(std::abs(turned - 1200) < 12, "the same mouse distance turned a different amount");
    }
}

// The stick a game squares must still turn in proportion to the mouse.
static void gameCurve() {
    Options options;
    options.deadzone = .2;
    options.curve = .5;
    for (const double part : {.05, .25, .5, .75, 1.0}) {
        const double stick = stickFromSpeed(kFullDeflectionCounts * part, 0, options).first / 32767.0;
        const double turn = std::pow((stick - .2) / .8, 2);
        require(std::abs(turn - part) < .002, "camera speed does not follow mouse speed");
    }
}

static void calibration() {
    Clock::time_point now{10s};
    Calibration test;
    test.advance(now);
    require(!test.active() && test.tilt(now) == 0, "calibration started by itself");
    test.begin(.1);
    require(test.active() && test.tilt(now) == 0, "calibration moved before the first key");
    test.advance(now); now += 5200ms;
    require(std::abs(test.tilt(now) - .208) < 1e-9, "the dead zone step has the wrong speed");
    test.advance(now);
    require(std::abs(test.result().deadzone - .2) < 1e-9 && test.tilt(now) == 0, "the dead zone was measured wrong");
    test.advance(now); now += 700ms;
    require(test.tilt(now) == 1, "full speed is not full tilt");
    test.advance(now); now += 1500ms;
    test.advance(now); test.advance(now); now += 300ms;
    require(std::abs(test.tilt(now) - .6) < 1e-9, "half speed ignores the dead zone");
    test.advance(now); now += 6000ms;
    test.advance(now);
    const auto result = test.result();
    require(result.step == Calibration::Done && std::abs(result.fullMs - 1500) < 1e-6 && std::abs(result.halfMs - 6000) < 1e-6
        && test.tilt(now) == 0 && !test.active(), "turn times were measured wrong");
    test.begin(0); test.advance(now);
    require(test.tilt(now + 61s) == 0 && test.result().step == Calibration::Cancelled, "a forgotten step kept turning");
}

// Exercise the real event handlers in-process, without hooks or OS input.
namespace vaporlock::kbm {
struct CaptureProbe {
    static void routes() {
        Options options;
        options.triggerRampMs = 0;
        Capture capture;
        capture.configure(options);
        capture.m_running = true;
        capture.allow(true, true, 31);
        const auto press = [&](int vk) { return capture.key(vk, true); };
        const auto release = [&](int vk) { return capture.key(vk, false); };
        const auto toggle = [&] {
            require(press(VK_F8) && press(VK_F8) && release(VK_F8), "F8 leaked or repeat lost");
        };
        const auto read = [&] { return capture.sample(Clock::now()); };
        MSLLHOOKSTRUCT wheel{};
        wheel.mouseData = static_cast<DWORD>(WHEEL_DELTA) << 16;
        require(!press('W') && !capture.mouse(WM_MOUSEMOVE, wheel), "paused conversion swallowed input");
        toggle();
        require(capture.converting() && capture.mouse(WM_MOUSEMOVE, wheel), "active conversion passed mouse motion");
        require(read() == Pad{} && !release('W'), "held desktop key duplicated on pad or lost release");
        require(press('W') && press(VK_RBUTTON) && capture.mouse(WM_MOUSEWHEEL, wheel), "exclusive input leaked");
        auto pad = read();
        require(pad.leftY && pad.leftTrigger && pad.buttons, "converted inputs did not reach the pad");
        capture.m_speed.add(50, 20, Clock::now() - 8ms);
        toggle();
        require(!capture.converting() && !capture.mouse(WM_MOUSEMOVE, wheel), "pause retained mouse");
        toggle(); // no scheduler tick between toggles
        require(read() == Pad{}, "stale motion, wheel, trigger or key survived F8");
        require(release('W') && release(VK_RBUTTON), "blocked down lost ownership of up");
        require(press('W') && read().leftY, "fresh input after F8 not accepted");
        capture.allow(true, true, 99);
        require(!capture.converting() && !capture.mouse(WM_MOUSEMOVE, wheel) && read() == Pad{},
                "F8 conversion followed focus to a different application");
        capture.allow(true, true, 31);
        require(read() == Pad{} && release('W'), "focus restoration replayed a held key");
        require(press('W'), "active movement key passed through");
        capture.m_allowedAt = GetTickCount64() - 300;
        require(!capture.converting(), "expired conversion still captured the desktop");
        capture.allow(true, true, 31);
        require(read() == Pad{} && release('W'), "stalled route retained a held key");
        options.blockInput = false;
        capture.configure(options);
        require(!capture.mouse(WM_MOUSEMOVE, wheel) && !press('W') && read().leftY && !release('W'),
                "explicit simultaneous input mode did not work");
        capture.allow(false, false);
        require(read() == Pad{} && !capture.converting(), "inactive desktop did not neutralize");
        capture.m_running = false;
    }
};
}

// Optional: uses harmless injected input on this desktop for a moment.
static void live() {
    Options options;
    options.bindings = {};
    options.bindings[A] = VK_PAUSE;
    options.bindings[Walk] = VK_LCONTROL;
    options.toggleKey = VK_RCONTROL;
    options.smoothingMs = 100;
    Capture capture(true);
    const auto keyEvent = [](int key, bool down) {
        INPUT input{}; input.type = INPUT_KEYBOARD; input.ki.wVk = static_cast<WORD>(key);
        if (!down) input.ki.dwFlags = KEYEVENTF_KEYUP;
        SendInput(1, &input, sizeof(input)); Sleep(15);
    };
    const auto move = [](int dx) {
        INPUT input{}; input.type = INPUT_MOUSE; input.mi.dx = dx; input.mi.dwFlags = MOUSEEVENTF_MOVE;
        SendInput(1, &input, sizeof(input));
    };
    POINT before{}, after{};
    require(capture.start(options), "input capture did not start");
    keyEvent(VK_RCONTROL, true); keyEvent(VK_RCONTROL, false);
    require(!capture.enabled(), "the toggle key was taken from an app that is not converted");
    capture.allow(true);
    keyEvent(VK_PAUSE, true);
    require(capture.sample(Clock::now()) == Pad{} && !capture.converting(), "conversion did not start paused");
    keyEvent(VK_PAUSE, false);
    keyEvent(VK_RCONTROL, true); keyEvent(VK_RCONTROL, false);
    require(capture.converting(), "the toggle key did not start conversion");
    GetCursorPos(&before);
    for (int step = 0; step < 10; ++step) move(6);
    Sleep(20);
    GetCursorPos(&after);
    const auto pad = capture.sample(Clock::now());
    std::cout << "raw stick while blocked: " << pad.rightX << ", pointer moved " << after.x - before.x << "\n";
    require(pad.rightX > 0, "blocked mouse movement did not reach the stick");
    require(std::abs(after.x - before.x) < 10, "blocked mouse movement still moved the pointer");
    keyEvent(VK_PAUSE, true);
    require(capture.sample(Clock::now()).buttons == 0x1000 && !(GetAsyncKeyState(VK_PAUSE) & 0x8000), "a blocked key was not converted");
    keyEvent(VK_PAUSE, false);
    const auto held = [](int key) { return (GetAsyncKeyState(key) & 0x8000) != 0; };
    capture.allow(true);
    keyEvent(VK_LCONTROL, true);
    require(!held(VK_LCONTROL) && capture.keyDown(VK_LCONTROL), "a converted Control key was not blocked");
    keyEvent(VK_LMENU, true); Sleep(20);
    require(held(VK_LCONTROL) && held(VK_LMENU), "Windows did not receive Control for an Alt shortcut");
    keyEvent(VK_LCONTROL, false); keyEvent(VK_LMENU, false); Sleep(20);
    require(!held(VK_LCONTROL) && !held(VK_LMENU), "a shortcut key stayed held");
    Sleep(300);
    require(!capture.converting() && capture.enabled(), "input stayed captured after the output loop stalled");
    capture.allow(false);
    require(capture.sample(Clock::now()) == Pad{}, "conversion continued in a window that was not allowed");
    capture.allow(true);
    keyEvent(VK_RCONTROL, true); keyEvent(VK_RCONTROL, false);
    require(!capture.enabled(), "the toggle key did not pause conversion");
    capture.stop();
    std::cout << "Live capture passed\n";
}

int main(int argc, char** argv) {
    try {
        bindings(); buttonsAndMovement(); mouseStick(); mouseSpeed(); flickCarry(); turnBuildUp(); oneToOne(); gameCurve(); calibration(); CaptureProbe::routes();
        if (argc > 1 && std::string_view(argv[1]) == "--live") live();
        std::cout << "Keyboard and mouse pad tests passed\n";
        return 0;
    } catch (const std::exception& error) { std::cerr << error.what() << "\n"; return 1; }
}
