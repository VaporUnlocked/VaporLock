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
    double deadzone = 0.10;    // Stick radius where any motion starts.
    int smoothingMs = 16;      // Averaging window for mouse speed.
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

// Mouse counts per second that reach full deflection at sensitivity 1.
inline constexpr double kFullDeflectionCounts = 4000.0;

inline std::pair<std::int16_t, std::int16_t> stickFromSpeed(double countsX, double countsY, const Options& options) {
    const double x = countsX * options.sensitivityX / kFullDeflectionCounts;
    const double y = countsY * options.sensitivityY / kFullDeflectionCounts * (options.invertY ? 1.0 : -1.0);
    const double radius = std::hypot(x, y);
    if (!std::isfinite(radius) || radius <= 0) return {std::int16_t{0}, std::int16_t{0}};
    const double shaped = std::pow(std::min(radius, 1.0), options.curve);
    const double scale = 32767.0 * (options.deadzone + (1.0 - options.deadzone) * shaped) / radius;
    return {static_cast<std::int16_t>(std::lround(x * scale)), static_cast<std::int16_t>(std::lround(y * scale))};
}

// Average speed over a short fixed window. It returns to exactly zero once
// the mouse stops, so the stick cannot drift on a decaying tail.
class MouseSpeed {
public:
    void add(double dx, double dy, Clock::time_point when) {
        if (m_moves.size() >= 4096) m_moves.pop_front();
        m_moves.push_back({when, dx, dy});
    }
    void clear() { m_moves.clear(); }
    std::pair<double, double> sample(Clock::time_point now, int windowMs) {
        const auto window = std::chrono::milliseconds(std::clamp(windowMs, 4, 100));
        while (!m_moves.empty() && now - m_moves.front().when >= window) m_moves.pop_front();
        double x = 0, y = 0;
        for (const auto& move : m_moves) { x += move.dx; y += move.dy; }
        const double seconds = std::chrono::duration<double>(window).count();
        return {x / seconds, y / seconds};
    }
private:
    struct Move { Clock::time_point when; double dx, dy; };
    std::deque<Move> m_moves;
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
    void allow(bool allowed, bool inputDesktop = true) {
        m_allowedAt = GetTickCount64();
        m_allowed = allowed;
        if (!inputDesktop) for (auto& down : m_down) down = false;
    }
    [[nodiscard]] bool converting() const { return m_enabled && allowedNow(); }
    [[nodiscard]] bool enabled() const { return m_running && m_enabled; }
    // Blocked input never reaches GetAsyncKeyState. Callers combine both.
    [[nodiscard]] bool keyDown(int key) const {
        return key > 0 && key < 256 && m_down[static_cast<std::size_t>(key)];
    }

    Pad sample(Clock::time_point now) {
        std::lock_guard lock(m_mutex);
        if (!converting()) { m_speed.clear(); return {}; }
        const auto [x, y] = m_speed.sample(now, m_options.smoothingMs);
        return buildPad(m_options, [&](int key) {
            if (key == kWheelUp) return now < m_wheelUpUntil;
            if (key == kWheelDown) return now < m_wheelDownUntil;
            return keyDown(key);
        }, x, y);
    }

private:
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

    // Windows drops a hook whose callback is slow. These do no I/O or waiting.
    bool key(int code, bool down) {
        if (code <= 0 || code >= 256) return false;
        const auto index = static_cast<std::size_t>(code);
        const bool repeat = down && m_down[index];
        m_down[index] = down;
        if (!down) {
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
        if (code == m_toggleKey) {
            // Other apps keep this key unless there is conversion to pause.
            const bool toggle = !shortcut && (m_enabled || allowedNow());
            if (toggle) m_enabled = !m_enabled;
            m_blocked[index] = toggle;
            return toggle;
        }
        const bool block = m_block && converting() && !shortcut && m_mapped[index];
        m_blocked[index] = block;
        return block;
    }

    bool mouse(WPARAM message, const MSLLHOOKSTRUCT& event) {
        switch (message) {
        case WM_MOUSEMOVE: return m_block && converting();
        case WM_LBUTTONDOWN: case WM_LBUTTONUP: return key(VK_LBUTTON, message == WM_LBUTTONDOWN);
        case WM_RBUTTONDOWN: case WM_RBUTTONUP: return key(VK_RBUTTON, message == WM_RBUTTONDOWN);
        case WM_MBUTTONDOWN: case WM_MBUTTONUP: return key(VK_MBUTTON, message == WM_MBUTTONDOWN);
        case WM_XBUTTONDOWN: case WM_XBUTTONUP:
            return key(HIWORD(event.mouseData) == XBUTTON1 ? VK_XBUTTON1 : VK_XBUTTON2, message == WM_XBUTTONDOWN);
        case WM_MOUSEWHEEL: {
            if (!converting()) return false;
            const bool up = static_cast<SHORT>(HIWORD(event.mouseData)) > 0;
            if (!m_mapped[up ? kWheelUp : kWheelDown]) return false;
            std::lock_guard lock(m_mutex);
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
        if ((dx == 0 && dy == 0) || !converting()) return;
        std::lock_guard lock(m_mutex);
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
    std::optional<std::pair<double, double>> m_absolute;
    Clock::time_point m_wheelUpUntil{}, m_wheelDownUntil{};
    std::array<std::atomic<bool>, 256> m_down{}, m_blocked{}, m_mapped{}, m_replayed{};
    std::atomic<ULONGLONG> m_allowedAt{0};
    std::atomic<int> m_toggleKey{VK_F8};
    std::atomic<bool> m_block{true}, m_allowed{false}, m_enabled{false}, m_running{false}, m_stop{false};
    std::thread m_thread;
};
}
