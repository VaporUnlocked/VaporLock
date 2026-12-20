#pragma once
#include <windows.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <deque>
#include <future>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <thread>
#include <tuple>
#include <utility>

// Converts this computer's mouse and keyboard into Xbox-style pad state.
// Bindings and stick math are plain data so tests never need a device.
namespace vaporlock::kbm {

using Clock = std::chrono::steady_clock;

// Wheel notches have no virtual key. These unassigned codes hold short pulses.
inline constexpr int kWheelUp = 0x0E;
inline constexpr int kWheelDown = 0x0F;

enum Control : int {
    A, B, X, Y, LeftShoulder, RightShoulder, LeftThumb, RightThumb, Back, Start,
    DpadUp, DpadDown, DpadLeft, DpadRight, LeftTrigger, RightTrigger,
    MoveUp, MoveDown, MoveLeft, MoveRight, Walk, ControlCount
};

struct Entry { std::wstring_view name; int key; };

inline constexpr std::array<std::wstring_view, ControlCount> kControlNames{
    L"a", L"b", L"x", L"y", L"left_shoulder", L"right_shoulder", L"left_thumb", L"right_thumb",
    L"back", L"start", L"dpad_up", L"dpad_down", L"dpad_left", L"dpad_right",
    L"left_trigger", L"right_trigger", L"move_up", L"move_down", L"move_left", L"move_right", L"walk"};

// Matches the interface's defaults in ui/keyboard_mouse_settings.py.
inline constexpr std::wstring_view kDefaultBindings =
    L"a=space;b=c;x=r;y=wheel_up;left_shoulder=q;right_shoulder=e;left_thumb=shift;right_thumb=v;"
    L"back=tab;start=escape;dpad_up=1;dpad_down=2;dpad_left=3;dpad_right=4;"
    L"left_trigger=mouse_right;right_trigger=mouse_left;"
    L"move_up=w;move_down=s;move_left=a;move_right=d;walk=control";

// Alt and the Windows keys are never bindable: they always reach Windows, so
// a person can switch away from a converted app.
inline std::optional<int> keyFromName(std::wstring_view name) {
    if (name.empty()) return std::nullopt;
    if (name.size() == 1) {
        const wchar_t c = name[0];
        if (c >= L'a' && c <= L'z') return c - L'a' + 'A';
        if (c >= L'0' && c <= L'9') return c - L'0' + '0';
        return std::nullopt;
    }
    if (name[0] == L'f' && name.size() <= 3 && name.find_first_not_of(L"0123456789", 1) == name.npos) {
        const int number = std::stoi(std::wstring(name.substr(1)));
        if (number >= 1 && number <= 12 && name[1] != L'0') return VK_F1 + number - 1;
        return std::nullopt;
    }
    static constexpr std::array<Entry, 30> names{{
        {L"none", 0}, {L"mouse_left", VK_LBUTTON}, {L"mouse_right", VK_RBUTTON}, {L"mouse_middle", VK_MBUTTON},
        {L"mouse4", VK_XBUTTON1}, {L"mouse5", VK_XBUTTON2}, {L"wheel_up", kWheelUp}, {L"wheel_down", kWheelDown},
        {L"space", VK_SPACE}, {L"shift", VK_LSHIFT}, {L"right_shift", VK_RSHIFT}, {L"control", VK_LCONTROL},
        {L"right_control", VK_RCONTROL}, {L"tab", VK_TAB}, {L"escape", VK_ESCAPE}, {L"enter", VK_RETURN},
        {L"backspace", VK_BACK}, {L"caps_lock", VK_CAPITAL}, {L"up", VK_UP}, {L"down", VK_DOWN},
        {L"left", VK_LEFT}, {L"right", VK_RIGHT}, {L"insert", VK_INSERT}, {L"delete", VK_DELETE},
        {L"home", VK_HOME}, {L"end", VK_END}, {L"page_up", VK_PRIOR}, {L"page_down", VK_NEXT},
        {L"grave", VK_OEM_3}, {L"pause", VK_PAUSE}}};
    for (const auto& entry : names) if (entry.name == name) return entry.key;
    return std::nullopt;
}

using Bindings = std::array<int, ControlCount>;

// All-or-nothing: a malformed list never replaces a working one.
inline bool parseBindings(std::wstring_view text, Bindings& target) {
    Bindings parsed{};
    std::array<bool, ControlCount> seen{};
    while (!text.empty()) {
        const auto end = text.find(L';');
        const auto item = text.substr(0, end);
        text = end == text.npos ? std::wstring_view{} : text.substr(end + 1);
        const auto equals = item.find(L'=');
        if (equals == item.npos || equals + 1 >= item.size()) return false;
        const auto control = std::find(kControlNames.begin(), kControlNames.end(), item.substr(0, equals));
        const auto key = keyFromName(item.substr(equals + 1));
        if (control == kControlNames.end() || !key) return false;
        const auto index = static_cast<std::size_t>(control - kControlNames.begin());
        if (seen[index]) return false;
        seen[index] = true;
        parsed[index] = *key;
    }
    target = parsed;
    return true;
}

inline Bindings defaultBindings() {
    Bindings result{};
    parseBindings(kDefaultBindings, result);
    return result;
}

struct Options {
    Bindings bindings = defaultBindings();
    double sensitivityX = 1.0, sensitivityY = 1.0;
    double curve = 1.0;        // Response exponent; below 1 lifts small motion.
    double deadzone = 0.0;     // Stick radius where any motion starts.
    int smoothingMs = 16;      // Averaging window for mouse speed.
    int carryMs = 150;         // Longest turn kept back when the stick is already full.
    int turnRampMs = 0;        // Time the game takes to reach its top turning speed.
    int triggerRampMs = 100;   // Time a click takes to pull LT or RT all the way.
    int calibration = 0;       // A new number starts the calibration steps.
    bool invertY = false;
    bool blockInput = true;    // Keep converted input away from other apps.
    int toggleKey = VK_F8;
    bool operator==(const Options&) const = default;
};

struct Pad {
    std::uint16_t buttons = 0;
    std::uint8_t leftTrigger = 0, rightTrigger = 0;
    std::int16_t leftX = 0, leftY = 0, rightX = 0, rightY = 0;
    bool operator==(const Pad&) const = default;
};

// Mouse counts per second that reach full deflection at sensitivity 1. With no
// dead zone and a linear curve, stick tilt is then proportional to mouse speed,
// so every count turns the camera by the same angle. The scale assumes a game
// at 1.00 stick sensitivity turns about 176 degrees per second at full tilt,
// which matches the common 0.022 degrees per count of a mouse at 1.00.
inline constexpr double kFullDeflectionCounts = 8000.0;

inline std::pair<std::int16_t, std::int16_t> stickFromSpeed(double countsX, double countsY, const Options& options) {
    const double x = countsX * options.sensitivityX / kFullDeflectionCounts;
    const double y = countsY * options.sensitivityY / kFullDeflectionCounts * (options.invertY ? 1.0 : -1.0);
    const double radius = std::hypot(x, y);
    if (!std::isfinite(radius) || radius <= 0) return {std::int16_t{0}, std::int16_t{0}};
    const double shaped = std::pow(std::min(radius, 1.0), std::max(0.0, options.curve));
    const double deadzone = std::clamp(options.deadzone, 0.0, 1.0);
    const double scale = 32767.0 * (deadzone + (1.0 - deadzone) * shaped) / radius;
    return {static_cast<std::int16_t>(std::lround(x * scale)), static_cast<std::int16_t>(std::lround(y * scale))};
}

// Mouse speed from a tapered window that spans several reports. A plain
// average over a window shorter than that jumps as each report enters and
// leaves it, which is a visible stutter with an ordinary 125 Hz mouse. The
// taper ends at exactly zero, so the stick cannot drift after the mouse stops.
class MouseSpeed {
public:
    void add(double dx, double dy, Clock::time_point when) {
        if (m_moves.size() >= 4096) m_moves.pop_front();
        if (m_last != Clock::time_point{}) {
            const double gap = std::chrono::duration<double, std::milli>(when - m_last).count();
            if (gap > 0 && gap < 50) m_gapMs += (std::min(gap, 16.0) - m_gapMs) * 0.15;
        }
        m_last = when;
        m_moves.push_back({when, dx, dy, m_gapMs * 4.0});
    }
    void clear() { m_moves.clear(); m_last = {}; m_gapMs = 1.0; }
    std::pair<double, double> sample(Clock::time_point now, int windowMs) {
        // Each report keeps the window it arrived with. Resizing it midway
        // would count part of that movement twice.
        const auto halfWindow = [&](const Move& move) {
            return std::clamp(std::max(double(windowMs), move.windowMs), 1.0, 10000.0) / 2000.0;
        };
        const auto ageOf = [&](const Move& move) { return std::chrono::duration<double>(now - move.when).count(); };
        while (!m_moves.empty() && ageOf(m_moves.front()) >= 2.0 * halfWindow(m_moves.front())) m_moves.pop_front();
        double x = 0, y = 0;
        for (const auto& move : m_moves) {
            const double age = ageOf(move), half = halfWindow(move);
            const double weight = std::max(0.0, 1.0 - std::abs(age - half) / half) / half;
            x += move.dx * weight;
            y += move.dy * weight;
        }
        return {x, y};
    }
private:
    struct Move { Clock::time_point when; double dx, dy, windowMs; };
    std::deque<Move> m_moves;
    Clock::time_point m_last{};
    double m_gapMs = 1.0;  // Typical time between mouse reports.
};

// A stick can only turn so fast. Movement past full tilt is kept and turned
// right after, so a quick flick covers the same distance as on a mouse. What is
// kept is limited, and it is dropped when the mouse changes direction.
// Some games also build up turning speed at a fixed rate and stop at once. The
// turn lost while they speed up is estimated and added the same way.
class FlickCarry {
public:
    void clear() { m_x = m_y = 0; m_turnX = m_turnY = {}; m_last = {}; }
    // Takes and returns counts per second.
    std::pair<double, double> apply(double x, double y, const Options& options, Clock::time_point now) {
        const double seconds = m_last == Clock::time_point{} ? 0.0
            : std::clamp(std::chrono::duration<double>(now - m_last).count(), 0.0, 0.05);
        m_last = now;
        const double fullX = fullSpeed(options.sensitivityX), fullY = fullSpeed(options.sensitivityY);
        double tiltX = x / fullX, tiltY = y / fullY;  // 1 is full tilt.
        if (!std::isfinite(tiltX) || !std::isfinite(tiltY)) { clear(); return {0.0, 0.0}; }
        if (m_x * tiltX + m_y * tiltY < 0) m_x = m_y = 0;
        if (options.turnRampMs > 0) {
            const double wantX = tiltX, wantY = tiltY;
            // Once the mouse stops, the camera must never turn back.
            if (wantX == 0 && m_x * m_turnX.asked <= 0) m_x = 0;
            if (wantY == 0 && m_y * m_turnY.asked <= 0) m_y = 0;
            // The kept turn is given back over a few frames, without overshoot.
            tiltX += m_x / std::max(kGiveBackSeconds, seconds);
            tiltY += m_y / std::max(kGiveBackSeconds, seconds);
            const double asked = std::hypot(tiltX, tiltY), fit = asked > 1 ? 1 / asked : 1;
            tiltX *= fit; tiltY *= fit;
            // The camera gains the same angle per second in both directions, so
            // the direction with the lower top speed reaches it sooner.
            const double gain = seconds * 1000.0 / options.turnRampMs;
            m_x += (wantX - m_turnX.follow(tiltX, gain, seconds)) * seconds;
            m_y += (wantY - m_turnY.follow(tiltY, gain * fullX / fullY, seconds)) * seconds;
            limitKept(options);
            if (wantX == 0 && wantY == 0 && std::hypot(m_x, m_y) < kNothingLeft) m_x = m_y = 0;
            return {tiltX * fullX, tiltY * fullY};
        }
        if (seconds > 0) { tiltX += m_x / seconds; tiltY += m_y / seconds; }
        const double radius = std::hypot(tiltX, tiltY), scale = radius > 1 ? 1 / radius : 1;
        const double sentX = tiltX * scale, sentY = tiltY * scale;
        m_x = (tiltX - sentX) * seconds;
        m_y = (tiltY - sentY) * seconds;
        limitKept(options);
        return {sentX * fullX, sentY * fullY};
    }
private:
    static constexpr double kGiveBackSeconds = 0.04, kNothingLeft = 0.0001, kGameFrameSeconds = 0.016;
    // Estimates how fast the game is turning in one direction; 1 is full speed.
    struct Turning {
        double asked = 0, speed = 0;
        double follow(double tilt, double gain, double seconds) {
            if (tilt * asked < 0) asked = speed = 0;
            // Between reports the request jitters faster than any game frame.
            asked += (tilt - asked) * std::min(1.0, seconds / kGameFrameSeconds);
            speed = std::copysign(std::min(std::abs(asked), std::abs(speed) + gain), asked);
            return tilt == 0 ? 0 : speed;
        }
    };
    void limitKept(const Options& options) {
        const double kept = std::hypot(m_x, m_y), limit = std::max(0, options.carryMs) / 1000.0;
        if (kept > limit) { m_x *= limit / kept; m_y *= limit / kept; }
    }
    static double fullSpeed(double sensitivity) {
        return kFullDeflectionCounts / std::max(1e-9, std::abs(sensitivity));
    }
    double m_x = 0, m_y = 0;  // Seconds of full tilt still to turn.
    Turning m_turnX, m_turnY;
    Clock::time_point m_last{};
};

// Measures how one game turns the camera. The person presses the advance key
// in the game at each step; the interface turns the times into settings.
class Calibration {
public:
    enum Step : int { Idle, Ready, DeadZone, FullReady, FullStart, FullTurn, HalfReady, HalfStart, HalfTurn, Done, Cancelled };
    static constexpr int kAdvanceKey = VK_SPACE, kCancelKey = VK_ESCAPE;
    static constexpr double kRampPerSecond = 0.04, kReactionSeconds = 0.2;

    void begin(double deadzone) { *this = {}; m_step = Ready; m_deadzone = deadzone; }
    void cancel() { if (active()) m_step = Cancelled; }
    [[nodiscard]] bool active() const { return m_step > Idle && m_step < Done; }
    void advance(Clock::time_point now) {
        if (!active()) return;
        const double seconds = std::chrono::duration<double>(now - m_since).count();
        if (m_step == DeadZone) m_deadzone = std::clamp((seconds - kReactionSeconds) * kRampPerSecond, 0.0, 0.9);
        if (m_step == FullTurn) m_fullMs = seconds * 1000;
        if (m_step == HalfTurn) m_halfMs = seconds * 1000;
        m_step = static_cast<Step>(m_step + 1);
        m_since = now;
    }
    // Horizontal tilt from 0 to 1. A forgotten step stops by itself.
    double tilt(Clock::time_point now) {
        const double seconds = std::chrono::duration<double>(now - m_since).count();
        const bool turning = m_step == DeadZone || m_step == FullStart || m_step == FullTurn || m_step == HalfStart || m_step == HalfTurn;
        if (turning && seconds > 60) { cancel(); return 0; }
        if (m_step == DeadZone) return std::clamp(seconds * kRampPerSecond, 0.0, 1.0);
        if (m_step == FullStart || m_step == FullTurn) return 1;
        if (m_step == HalfStart || m_step == HalfTurn) return m_deadzone + (1 - m_deadzone) * 0.5;
        return 0;
    }
    struct Result { int step = Idle; double deadzone = 0, fullMs = 0, halfMs = 0; };
    [[nodiscard]] Result result() const { return {m_step, m_deadzone, m_fullMs, m_halfMs}; }
private:
    Step m_step = Idle;
    Clock::time_point m_since{};
    double m_deadzone = 0, m_fullMs = 0, m_halfMs = 0;
};

template <class KeyDown>
Pad buildPad(const Options& options, KeyDown&& keyDown, double speedX, double speedY) {
    const auto held = [&](Control control) {
        const int key = options.bindings[control];
        return key != 0 && keyDown(key);
    };
    static constexpr std::array<std::uint16_t, LeftTrigger> bits{
        0x1000, 0x2000, 0x4000, 0x8000, 0x0100, 0x0200, 0x0040, 0x0080, 0x0020, 0x0010,
        0x0001, 0x0002, 0x0004, 0x0008};
    Pad pad;
    for (int control = 0; control < LeftTrigger; ++control)
        if (held(static_cast<Control>(control))) pad.buttons |= bits[static_cast<std::size_t>(control)];
    pad.leftTrigger = held(LeftTrigger) ? 255 : 0;
    pad.rightTrigger = held(RightTrigger) ? 255 : 0;
    double x = double(held(MoveRight)) - double(held(MoveLeft));
    double y = double(held(MoveUp)) - double(held(MoveDown));
    if (const double radius = std::hypot(x, y); radius > 0) {
        const double scale = 32767.0 * (held(Walk) ? 0.5 : 1.0) / radius;
        pad.leftX = static_cast<std::int16_t>(std::lround(x * scale));
        pad.leftY = static_cast<std::int16_t>(std::lround(y * scale));
    }
    std::tie(pad.rightX, pad.rightY) = stickFromSpeed(speedX, speedY, options);
    return pad;
}

// Games read a trigger press at different depths. A click passes through all of
// them on its way to a full pull, and letting go drops straight to zero.
class TriggerRamp {
public:
    std::uint8_t apply(bool held, int rampMs, Clock::time_point now) {
        if (!held) { m_since.reset(); return 0; }
        if (!m_since) m_since = now;
        const double elapsed = std::chrono::duration<double, std::milli>(now - *m_since).count();
        return rampMs <= 0 || elapsed >= rampMs ? 255 : static_cast<std::uint8_t>(std::lround(255.0 * elapsed / rampMs));
    }
private:
    std::optional<Clock::time_point> m_since;
};

// Owns the hooks and raw mouse input for one session. Conversion starts paused
// and the toggle key switches it, so input is never captured by surprise.
class Capture {
public:
    explicit Capture(bool acceptInjected = false) : m_acceptInjected(acceptInjected) {}
    ~Capture() { stop(); }
    Capture(const Capture&) = delete;
    Capture& operator=(const Capture&) = delete;

    bool start(const Options& options) {
        if (m_thread.joinable()) return m_running;
        configure(options);
        std::promise<bool> ready;
        auto result = ready.get_future();
        m_thread = std::thread([this, ready = std::move(ready)]() mutable { run(ready); });
        return result.get();
    }
    void stop() {
        m_stop = true;
        if (m_stopEvent) SetEvent(m_stopEvent);
        if (m_thread.joinable()) m_thread.join();
    }
    void configure(const Options& options) {
        std::lock_guard lock(m_mutex);
        if (options == m_options) return;
        if (options.calibration != m_options.calibration && m_options.smoothingMs >= 0) {
            if (options.calibration > 0) m_calibration.begin(options.deadzone);
            else m_calibration.cancel();
            m_calibrating = m_calibration.active();
        }
        if (options.bindings != m_options.bindings || options.blockInput != m_options.blockInput
                || options.toggleKey != m_options.toggleKey || options.calibration != m_options.calibration)
            resetConversion();
        m_options = options;
        std::array<bool, 256> mapped{};
        for (const int key : options.bindings) if (key > 0 && key < 256) mapped[static_cast<std::size_t>(key)] = true;
        for (std::size_t key = 0; key < mapped.size(); ++key) m_mapped[key] = mapped[key];
        m_toggleKey = options.toggleKey;
        m_block = options.blockInput;
    }
    // The caller decides whether the current foreground window may be converted.
    // Key releases are not delivered while Windows shows another desktop, such
    // as an administrator prompt, so held keys are forgotten there.
    // Permission expires, so a stalled output loop gives normal input back.
    void allow(bool allowed, bool inputDesktop = true, DWORD foregroundPid = 0) {
        // A desktop capture can outlive many foreground windows. Only convert
        // input in the application where the user actually pressed the toggle.
        std::lock_guard lock(m_mutex);
        const auto now = GetTickCount64();
        allowed = allowed && inputDesktop;
        if (m_allowed && (!allowed || foregroundPid != m_foregroundPid
                || now - m_allowedAt >= kAllowLifetimeMs)) {
            m_allowed = false;
            resetConversion();
        }
        if (!inputDesktop) {
            for (auto& down : m_down) down = false;
            for (auto& blocked : m_blocked) blocked = false;
        }
        m_foregroundPid = foregroundPid;
        m_allowedAt = now;
        m_allowed = allowed;
    }
    [[nodiscard]] bool converting() const {
        return m_enabled && allowedNow() && m_foregroundPid == m_destinationPid;
    }
    [[nodiscard]] bool acceptingInput() const { return converting() && !m_calibrating; }
    [[nodiscard]] bool convertedKeyDown(int key) const {
        return keyDown(key) && m_pressedAt[static_cast<std::size_t>(key)] == m_generation;
    }
    [[nodiscard]] bool enabled() const { return m_running && m_enabled; }
    // Blocked input never reaches GetAsyncKeyState. Callers combine both.
    [[nodiscard]] bool keyDown(int key) const {
        return key > 0 && key < 256 && m_down[static_cast<std::size_t>(key)];
    }

    Pad sample(Clock::time_point now) {
        std::lock_guard lock(m_mutex);
        if (m_calibrating) {
            m_speed.clear();
            m_carry.clear();
            m_left = m_right = {};
            if (!allowedNow()) return {};
            Pad pad;
            pad.rightX = static_cast<std::int16_t>(std::lround(m_calibration.tilt(now) * 32767.0));
            m_calibrating = m_calibration.active();
            return pad;
        }
        if (!converting()) { m_speed.clear(); m_carry.clear(); m_left = m_right = {}; return {}; }
        const auto measured = m_speed.sample(now, m_options.smoothingMs);
        const auto [x, y] = m_carry.apply(measured.first, measured.second, m_options, now);
        Pad pad = buildPad(m_options, [&](int key) {
            if (key == kWheelUp) return now < m_wheelUpUntil;
            if (key == kWheelDown) return now < m_wheelDownUntil;
            return convertedKeyDown(key);
        }, x, y);
        pad.leftTrigger = m_left.apply(pad.leftTrigger != 0, m_options.triggerRampMs, now);
        pad.rightTrigger = m_right.apply(pad.rightTrigger != 0, m_options.triggerRampMs, now);
        return pad;
    }

    [[nodiscard]] Calibration::Result calibration() {
        std::lock_guard lock(m_mutex);
        return m_calibration.result();
    }

private:
    // Called with m_mutex held. Do not clear the hook's press/release
    // bookkeeping. Windows still needs the up for a key pressed before F8.
    void resetConversion() {
        ++m_generation;
        m_speed.clear();
        m_carry.clear();
        m_left = m_right = {};
        m_absolute.reset();
        m_wheelUpUntil = m_wheelDownUntil = {};
    }
    friend struct CaptureProbe;
    static constexpr auto kWheelPulse = std::chrono::milliseconds(60);
    static constexpr ULONGLONG kAllowLifetimeMs = 250;
    static constexpr UINT kReplayKey = WM_APP + 1;
    static constexpr std::array<int, 4> kModifiers{VK_LCONTROL, VK_RCONTROL, VK_LSHIFT, VK_RSHIFT};

    [[nodiscard]] bool allowedNow() const {
        return m_running && m_allowed && GetTickCount64() - m_allowedAt < kAllowLifetimeMs;
    }
    // Windows never saw a blocked Control or Shift. Alt shortcuts such as the
    // emergency stop need it, so it is pressed again on their behalf.
    void releaseModifiersToWindows() {
        for (const int modifier : kModifiers) {
            const auto index = static_cast<std::size_t>(modifier);
            if (!m_blocked[index].exchange(false)) continue;
            m_replayed[index] = true;
            PostThreadMessageW(GetCurrentThreadId(), kReplayKey, static_cast<WPARAM>(modifier), 1);
        }
    }
    static void replayKey(int code, bool down) {
        INPUT input{};
        input.type = INPUT_KEYBOARD;
        input.ki.wVk = static_cast<WORD>(code);
        input.ki.wScan = static_cast<WORD>(MapVirtualKeyW(static_cast<UINT>(code), MAPVK_VK_TO_VSC));
        input.ki.dwFlags = (down ? 0u : KEYEVENTF_KEYUP) | (code == VK_RCONTROL ? KEYEVENTF_EXTENDEDKEY : 0u);
        SendInput(1, &input, sizeof(input));
    }

    static bool mouseButton(int code) {
        return code == VK_LBUTTON || code == VK_RBUTTON || code == VK_MBUTTON || code == VK_XBUTTON1 || code == VK_XBUTTON2;
    }

    // Windows drops a hook whose callback is slow. These do no I/O or waiting.
    bool key(int code, bool down) {
        if (code <= 0 || code >= 256) return false;
        const auto index = static_cast<std::size_t>(code);
        const bool repeat = down && m_down[index];
        const auto generation = m_generation.load();
        m_down[index] = down;
        if (!down) {
            m_pressedAt[index] = 0;
            // Keep the release behind the replayed press, or it would stay held.
            if (m_replayed[index].exchange(false)) {
                PostThreadMessageW(GetCurrentThreadId(), kReplayKey, static_cast<WPARAM>(code), 0);
                return true;
            }
            return m_blocked[index].exchange(false);
        }
        if (repeat) return m_blocked[index];
        if (code == VK_LMENU || code == VK_RMENU) releaseModifiersToWindows();
        // Alt and Windows shortcuts stay with Windows while converting.
        const bool shortcut = m_down[VK_LMENU] || m_down[VK_RMENU] || m_down[VK_LWIN] || m_down[VK_RWIN];
        if (m_calibrating && allowedNow() && !shortcut
                && (code == Calibration::kAdvanceKey || code == Calibration::kCancelKey)) {
            std::lock_guard lock(m_mutex);
            if (code == Calibration::kAdvanceKey) m_calibration.advance(Clock::now());
            else m_calibration.cancel();
            m_calibrating = m_calibration.active();
            m_blocked[index] = true;
            return true;
        }
        if (code == m_toggleKey) {
            // Other apps keep this key unless there is conversion to pause.
            const bool toggle = !shortcut && (m_enabled || allowedNow());
            if (toggle) {
                std::lock_guard lock(m_mutex);
                const bool enable = !m_enabled && !m_calibrating && allowedNow();
                m_enabled = false;
                if (m_calibrating) {
                    m_calibration.cancel();
                    m_calibrating = false;
                }
                resetConversion();
                m_destinationPid = m_foregroundPid.load();
                m_enabled = enable;
            }
            m_blocked[index] = toggle;
            return toggle;
        }
        // A game that also sees a mouse button switches back to mouse controls.
        const bool convert = acceptingInput() && !shortcut;
        m_pressedAt[index] = convert ? generation : 0;
        const bool block = m_block && convert && (m_mapped[index] || mouseButton(code));
        m_blocked[index] = block;
        return block;
    }

    bool mouse(WPARAM message, const MSLLHOOKSTRUCT& event) {
        switch (message) {
        case WM_MOUSEMOVE: return m_block && (converting() || (m_calibrating && allowedNow()));
        case WM_MOUSEHWHEEL: return m_block && converting();
        case WM_LBUTTONDOWN: case WM_LBUTTONUP: return key(VK_LBUTTON, message == WM_LBUTTONDOWN);
        case WM_RBUTTONDOWN: case WM_RBUTTONUP: return key(VK_RBUTTON, message == WM_RBUTTONDOWN);
        case WM_MBUTTONDOWN: case WM_MBUTTONUP: return key(VK_MBUTTON, message == WM_MBUTTONDOWN);
        case WM_XBUTTONDOWN: case WM_XBUTTONUP:
            return key(HIWORD(event.mouseData) == XBUTTON1 ? VK_XBUTTON1 : VK_XBUTTON2, message == WM_XBUTTONDOWN);
        case WM_MOUSEWHEEL: {
            std::lock_guard lock(m_mutex);
            if (!acceptingInput()) return false;
            const bool up = static_cast<SHORT>(HIWORD(event.mouseData)) > 0;
            if (!m_mapped[up ? kWheelUp : kWheelDown]) return m_block;
            (up ? m_wheelUpUntil : m_wheelDownUntil) = Clock::now() + kWheelPulse;
            return m_block;
        }
        default: return false;
        }
    }

    static LRESULT CALLBACK keyboardHook(int code, WPARAM message, LPARAM data) {
        if (auto* self = s_instance.load(); self && code == HC_ACTION) {
            const auto& event = *reinterpret_cast<const KBDLLHOOKSTRUCT*>(data);
            if ((self->m_acceptInjected || !(event.flags & LLKHF_INJECTED))
                    && self->key(static_cast<int>(event.vkCode), message == WM_KEYDOWN || message == WM_SYSKEYDOWN)) return 1;
        }
        return CallNextHookEx(nullptr, code, message, data);
    }
    static LRESULT CALLBACK mouseHook(int code, WPARAM message, LPARAM data) {
        if (auto* self = s_instance.load(); self && code == HC_ACTION) {
            const auto& event = *reinterpret_cast<const MSLLHOOKSTRUCT*>(data);
            if ((self->m_acceptInjected || !(event.flags & LLMHF_INJECTED)) && self->mouse(message, event)) return 1;
        }
        return CallNextHookEx(nullptr, code, message, data);
    }

    void rawInput(HRAWINPUT handle) {
        RAWINPUT input{};
        UINT size = sizeof(input);
        if (GetRawInputData(handle, RID_INPUT, &input, &size, sizeof(RAWINPUTHEADER)) == static_cast<UINT>(-1)
                || input.header.dwType != RIM_TYPEMOUSE) return;
        // Injected movement carries no device handle.
        if (!input.header.hDevice && !m_acceptInjected) return;
        if (!acceptingInput()) return;
        std::lock_guard lock(m_mutex);
        if (!acceptingInput()) return;
        const auto& mouse = input.data.mouse;
        double dx = mouse.lLastX, dy = mouse.lLastY;
        if (mouse.usFlags & MOUSE_MOVE_ABSOLUTE) {
            // Remote desktops and tablets report positions, not movement.
            const bool virtualDesktop = (mouse.usFlags & MOUSE_VIRTUAL_DESKTOP) != 0;
            const double width = GetSystemMetrics(virtualDesktop ? SM_CXVIRTUALSCREEN : SM_CXSCREEN);
            const double height = GetSystemMetrics(virtualDesktop ? SM_CYVIRTUALSCREEN : SM_CYSCREEN);
            const std::pair position{mouse.lLastX * width / 65535.0, mouse.lLastY * height / 65535.0};
            const auto previous = std::exchange(m_absolute, position);
            if (!previous) return;
            dx = position.first - previous->first;
            dy = position.second - previous->second;
        } else m_absolute.reset();
        if (dx == 0 && dy == 0) return;
        m_speed.add(dx, dy, Clock::now());
    }

    void run(std::promise<bool>& ready) {
        Capture* expected = nullptr;
        const bool claimed = s_instance.compare_exchange_strong(expected, this);
        const HWND window = claimed ? CreateWindowExW(0, L"STATIC", L"", 0, 0, 0, 0, 0, HWND_MESSAGE, nullptr,
                                                      GetModuleHandleW(nullptr), nullptr) : nullptr;
        RAWINPUTDEVICE device{0x01, 0x02, RIDEV_INPUTSINK, window};
        const bool raw = window && RegisterRawInputDevices(&device, 1, sizeof(device));
        const HHOOK keys = raw ? SetWindowsHookExW(WH_KEYBOARD_LL, keyboardHook, GetModuleHandleW(nullptr), 0) : nullptr;
        const HHOOK buttons = keys ? SetWindowsHookExW(WH_MOUSE_LL, mouseHook, GetModuleHandleW(nullptr), 0) : nullptr;
        m_running = buttons != nullptr && m_stopEvent != nullptr;
        if (m_running) SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST);
        ready.set_value(m_running);
        while (m_running && !m_stop) {
            MsgWaitForMultipleObjectsEx(1, &m_stopEvent, INFINITE, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
            MSG message{};
            while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) {
                if (message.message == WM_INPUT) rawInput(reinterpret_cast<HRAWINPUT>(message.lParam));
                if (!message.hwnd && message.message == kReplayKey) replayKey(static_cast<int>(message.wParam), message.lParam != 0);
                DispatchMessageW(&message);
            }
        }
        m_running = false;
        if (buttons) UnhookWindowsHookEx(buttons);
        if (keys) UnhookWindowsHookEx(keys);
        if (raw) { device.dwFlags = RIDEV_REMOVE; device.hwndTarget = nullptr; RegisterRawInputDevices(&device, 1, sizeof(device)); }
        if (window) DestroyWindow(window);
        if (claimed) s_instance = nullptr;
    }

    inline static std::atomic<Capture*> s_instance{nullptr};
    struct Event {
        HANDLE value = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        ~Event() { if (value) CloseHandle(value); }
    } m_event;
    const HANDLE m_stopEvent = m_event.value;
    const bool m_acceptInjected;
    std::mutex m_mutex;
    Options m_options{.smoothingMs = -1};  // Never equal to a real configuration.
    MouseSpeed m_speed;
    FlickCarry m_carry;
    TriggerRamp m_left, m_right;
    Calibration m_calibration;
    std::atomic<bool> m_calibrating{false};
    std::optional<std::pair<double, double>> m_absolute;
    Clock::time_point m_wheelUpUntil{}, m_wheelDownUntil{};
    std::array<std::atomic<bool>, 256> m_down{}, m_blocked{}, m_mapped{}, m_replayed{};
    std::array<std::atomic<ULONGLONG>, 256> m_pressedAt{};
    std::atomic<ULONGLONG> m_generation{1};
    std::atomic<DWORD> m_foregroundPid{0}, m_destinationPid{0};
    std::atomic<ULONGLONG> m_allowedAt{0};
    std::atomic<int> m_toggleKey{VK_F8};
    std::atomic<bool> m_block{true}, m_allowed{false}, m_enabled{false}, m_running{false}, m_stop{false};
    std::thread m_thread;
};
}
