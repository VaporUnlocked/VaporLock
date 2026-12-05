// Included by the headless engine after capture, tracking and mouse types.
// A practice trial is a short-lived, direct mouse session bound to one window.
class AutoTuneTrial {
public:
    bool open(const std::wstring& argument) {
        std::wistringstream row(argument);
        std::uintptr_t window = 0;
        DWORD parent = 0;
        wchar_t first = 0, second = 0;
        if (m_window || !(row >> window >> first >> m_pid >> second >> parent)
                || first != L':' || second != L':' || !window || !m_pid || !parent
                || !(row >> std::ws).eof()) return false;
        m_window = reinterpret_cast<HWND>(window);
        m_client.value = OpenProcess(SYNCHRONIZE, FALSE, parent);
        return m_client.value && foreground();
    }
    bool requested() const { return m_window != nullptr; }
    bool xbox() const { return m_padSlot >= 0; }
    bool setPadSlot(const std::wstring& value) {
        if (xbox() || value.size() != 1 || value[0] < L'0' || value[0] > L'3') return false;
        m_padSlot = int(value[0] - L'0');
        return true;
    }
    int padSlot() const { return m_padSlot; }
    static bool sessionPipe(const std::wstring& pipe) {
        constexpr std::wstring_view prefix = L"VaporLockController-";
        return pipe.size() == prefix.size()+32 && pipe.compare(0,prefix.size(),prefix)==0
            && std::all_of(pipe.begin()+prefix.size(), pipe.end(), [](wchar_t c) {
                return (c>=L'0' && c<=L'9') || (c>=L'a' && c<=L'f');
            });
    }
    static bool permittedPad(const ControllerSnapshot& pad, int slot, int virtualSlot, int trigger) {
        const auto& g = pad.gamepad;
        return slot >= 0 && slot <= 3 && virtualSlot >= 0 && virtualSlot <= 3 && slot != virtualSlot
            && pad.connected && int(pad.slot)==slot && g.leftTrigger >= std::max(30,trigger)
            && !g.rightTrigger && !g.buttons && std::hypot(double(g.thumbLX),double(g.thumbLY)) <= 2400.
            && std::hypot(double(g.thumbRX),double(g.thumbRY)) <= 2400.;
    }
    static ControllerSnapshot zoomOnly(const ControllerSnapshot& physical) {
        ControllerSnapshot sanitized{};
        sanitized.connected = physical.connected;
        sanitized.slot = physical.slot;
        sanitized.gamepad.leftTrigger = physical.gamepad.leftTrigger;
        return sanitized;
    }
    bool accepts(const AppConfig& c) const {
        const auto ext = std::filesystem::path(c.modelPath).extension().wstring();
        const bool ownCloud = _wcsicmp(ext.c_str(), L".cloud") == 0 && !c.cloudPipe.empty() && c.cloudWorkerPid;
        const bool onnx = _wcsicmp(ext.c_str(), L".onnx") == 0 && c.cloudPipe.empty() && !c.cloudWorkerPid;
        const bool transport = xbox()
            ? c.outputTransport == vaporlock::hardware::kVirtualXboxTransport
                && c.controllerHostVirtualSlot >= 0 && c.controllerHostVirtualSlot <= 3
                && m_padSlot != c.controllerHostVirtualSlot && sessionPipe(c.controllerHostPipe)
                && c.activationSource == 1 && c.controllerBinding == 14
            : c.outputTransport == vaporlock::hardware::kMouseTransport && c.controllerHostPipe.empty()
                && c.activationSource != 1 && !c.activationKey;
        return transport && (onnx || ownCloud) && c.videoDevice.empty() && c.videoFile.empty()
            && (!c.captureWindow || (c.captureWindow == m_window && c.captureWindowPid == m_pid))
            && c.mouseHostToken.empty() && !c.mouseHostPid && c.movementEnabled && !c.observeOnly
            && !c.activationMode
            && !c.motionCompensationEnabled && !c.eventActionEnabled && !c.datasetEnabled && c.trueCaptureRoot.empty()
            && !c.previewEnabled && c.overlayMetadata;
    }
    bool arm(PhysicalMouseMonitor& mouse, const AppConfig& config) {
        if (!xbox() && !mouse.start()) return false;
        m_mouse = &mouse;
        m_quick = config.quickReleaseKey;
        m_virtualSlot = config.controllerHostVirtualSlot;
        m_trigger = config.controllerTriggerPress;
        m_deadline = GetTickCount64() + 6000;
        return check();
    }
    bool check() {
        if (!m_client.value || WaitForSingleObject(m_client.value, 0) != WAIT_TIMEOUT || !foreground()
                || !m_mouse || down(VK_LBUTTON)
                || down(VK_ESCAPE) || (m_quick && down(m_quick))) stop(Interrupted);
        if (xbox()) {
            std::lock_guard lock(m_inputMutex);
            const auto pad = m_controller.sample(m_padSlot+1, 14, DWORD(m_virtualSlot), m_trigger, m_trigger, 1);
            if (!permittedPad(pad,m_padSlot,m_virtualSlot,m_trigger)) stop(PadInterrupted);
        } else if (!m_mouse || !m_mouse->available() || !m_mouse->physicalButtonDown(1)
                   || m_mouse->physicalButtonDown(0) || !down(VK_RBUTTON)) stop(Interrupted);
        if (GetTickCount64() >= m_deadline) stop(Finished);
        return m_stop.load() == Active;
    }
    bool padMatches(const ControllerSnapshot& pad) {
        if (!permittedPad(pad,m_padSlot,m_virtualSlot,m_trigger)) stop(PadInterrupted);
        return m_stop.load()==Active;
    }
    bool allowWrite(const AimReport& report) {
        if (!check() || !m_hasTarget.load()) return false;
        if (std::hypot(double(report.dx), double(report.dy)) > 1024.) {
            stop(ExcessiveMovement);
            return false;
        }
        return true;
    }
    std::string sample(const std::optional<Track>& track, const AppConfig& c, int left, int top,
                       int width, int height, CaptureFrameIdentity frame, AimTime observed) {
        if (!check()) return {};
        if (m_seen && (frame.sourceGeneration != m_source || width != m_width || height != m_height)) {
            stop(SourceChanged); return {};
        }
        m_seen = true; m_source = frame.sourceGeneration; m_width = width; m_height = height;
        if (!c.captureWindow) {
            RECT client{};
            POINT origin{};
            if (!GetClientRect(m_window, &client) || !ClientToScreen(m_window, &origin)
                    || left < origin.x || top < origin.y || left + width > origin.x + client.right
                    || top + height > origin.y + client.bottom) {
                stop(SourceChanged); return {};
            }
        }
        if (!track || !track->hasObservation || !track->identityCertain || track->missed
                || !targetEligibleForOutput(*track, c, AimClock::now(), width, height)) {
            m_hasTarget = false;
            if (m_track) stop(Lost);
            return {};
        }
        const auto [x,y] = rawTargetAnchorForBox(*track,c,track->observedBox);
        const auto [rx,ry] = aimingReference(width,height,c);
        const double error = std::hypot(x-rx,y-ry);
        if (!std::isfinite(error) || error > 150. || (!m_track && error < 12.)) {
            stop(Offset); return {};
        }
        if (m_track && (track->id != m_track || track->detection.classId != m_class
                || track->observedBox.h < .65*m_initialHeight || track->observedBox.h > 1.4*m_initialHeight)) {
            stop(Changed); return {};
        }
        if (!m_track) {
            m_track = track->id; m_class = track->detection.classId; m_initialHeight = track->observedBox.h;
            m_initialError = error;
            m_firstObservation = observed;
        }
        m_lastObservation = observed;
        std::ostringstream json;
        json << std::setprecision(12) << "{\"type\":\"trial-sample\",\"frame\":" << frame.frameId
             << ",\"track\":" << m_track << ",\"ms\":"
             << std::chrono::duration<double,std::milli>(observed-m_firstObservation).count()
             << ",\"initial_error\":" << m_initialError << ",\"error\":" << error << "}";
        m_hasTarget = true;
        return json.str();
    }
    std::string finish(std::uint64_t writes, std::uint64_t failures) const {
        const char* reason = "Practice verification stopped.";
        switch (m_stop.load()) {
        case Finished: reason = "Trial completed."; break;
        case Interrupted: reason = "The window, held aim button or pause control changed."; break;
        case PadInterrupted: reason = "The physical controller, held left trigger or neutral controls changed."; break;
        case Offset: reason = "Start 12 to 150 pixels beside a stationary dummy and keep it in view."; break;
        case Changed: reason = "The selected target or its apparent size changed."; break;
        case Lost: reason = "The model lost the selected dummy."; break;
        case SourceChanged: reason = "The capture area changed or extends outside the selected window."; break;
        case ExcessiveMovement: reason = "The profile requested excessive movement."; break;
        }
        const auto age = m_lastObservation == AimTime{} ? -1.0 :
            std::chrono::duration<double,std::milli>(AimClock::now()-m_lastObservation).count();
        return std::string("{\"type\":\"trial-end\",\"completed\":") + (m_stop.load()==Finished?"true":"false")
            + ",\"writes\":" + std::to_string(writes) + ",\"failures\":" + std::to_string(failures)
            + ",\"last_age_ms\":" + std::to_string(age)
            + ",\"reason\":\"" + reason + "\"}";
    }
private:
    enum Stop { Active, Finished, Interrupted, PadInterrupted, Offset, Changed, Lost, SourceChanged, ExcessiveMovement };
    void stop(Stop reason) {
        auto previous = Active;
        m_stop.compare_exchange_strong(previous, reason);
        m_hasTarget = false;
    }
    static bool down(int key) { return (GetAsyncKeyState(key) & 0x8000) != 0; }
    bool foreground() const {
        DWORD current = 0;
        return GetForegroundWindow() == m_window && GetWindowThreadProcessId(m_window,&current) && current == m_pid;
    }
    ScopedWinHandle m_client;
    HWND m_window = nullptr;
    DWORD m_pid = 0;
    ULONGLONG m_deadline = 0;
    PhysicalMouseMonitor* m_mouse = nullptr;
    int m_quick = 0, m_padSlot = -1, m_virtualSlot = -1, m_trigger = 30;
    std::mutex m_inputMutex;
    XInputReader m_controller;
    std::atomic<Stop> m_stop{Active};
    std::atomic<bool> m_hasTarget{false};
    bool m_seen = false;
    std::uint64_t m_source = 0;
    int m_width = 0, m_height = 0, m_track = 0, m_class = 0;
    double m_initialHeight = 0, m_initialError = 0;
    AimTime m_firstObservation{}, m_lastObservation{};
};
