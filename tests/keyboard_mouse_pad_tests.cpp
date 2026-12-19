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
    MouseSpeed speed;
    const Clock::time_point start{10s};
    for (int step = 0; step < 16; ++step) speed.add(4, -2, start + step * 1ms);
    const auto [x, y] = speed.sample(start + 15ms, 16);
    require(std::abs(x - 4000) < 1 && std::abs(y + 2000) < 1, "constant mouse speed is wrong");
    // Every count contributes once per window regardless of the report rate.
    require(speed.sample(start + 31ms, 16) == std::pair{0.0, 0.0}, "the stick did not stop with the mouse");
    speed.add(50, 0, start + 40ms);
    speed.clear();
    require(speed.sample(start + 40ms, 16) == std::pair{0.0, 0.0}, "paused movement was replayed");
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
        bindings(); buttonsAndMovement(); mouseStick(); mouseSpeed();
        if (argc > 1 && std::string_view(argv[1]) == "--live") live();
        std::cout << "Keyboard and mouse pad tests passed\n";
        return 0;
    } catch (const std::exception& error) { std::cerr << error.what() << "\n"; return 1; }
}
