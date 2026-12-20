// Converted input through the real settings, scheduler and controller pipe.
static void runKeyboardMouseOutputTests() {
    {
        AppConfig config;
        require(applyLiveSetting(config, L"kbm_toggle_key", L"f9") && config.keyboardMouse.toggleKey == VK_F9
            && applyLiveSetting(config, L"kbm_smoothing_ms", L"8") && config.keyboardMouse.smoothingMs == 8
            && applyLiveSetting(config, L"kbm_bindings", L"a=q") && config.keyboardMouse.bindings[vaporlock::kbm::A] == 'Q',
            "a valid conversion setting was rejected");
        const auto accepted = config.keyboardMouse;
        for (const auto& [field, value] : std::initializer_list<std::pair<const wchar_t*, const wchar_t*>>{
                {L"kbm_toggle_key", L"mouse_left"}, {L"kbm_toggle_key", L"none"}, {L"kbm_toggle_key", L"wheel_up"},
                {L"kbm_smoothing_ms", L"fast"}, {L"kbm_curve", L"nan"}, {L"kbm_invert_y", L"maybe"},
                {L"kbm_bindings", L"a=q;a=e"}})
            require(!applyLiveSetting(config, field, value) && config.keyboardMouse == accepted,
                "an invalid conversion setting was accepted or changed the profile");
        // Numbers outside the range follow the same clamping as other live settings.
        require(applyLiveSetting(config, L"kbm_trigger_ramp_ms", L"40") && config.keyboardMouse.triggerRampMs == 40
            && applyLiveSetting(config, L"kbm_trigger_ramp_ms", L"-5") && config.keyboardMouse.triggerRampMs == 0, "trigger pull time was not applied");
        require(applyLiveSetting(config, L"kbm_turn_ramp_ms", L"360") && config.keyboardMouse.turnRampMs == 360, "turn build-up was not applied");
        require(applyLiveSetting(config, L"kbm_deadzone", L"1.6") && config.keyboardMouse.deadzone == 1.0
            && applyLiveSetting(config, L"kbm_smoothing_ms", L"-1") && config.keyboardMouse.smoothingMs == 0,
            "conversion limits are not enforced");
    }
    {
        const auto name = L"VaporLock-test-kbm-" + std::to_wstring(GetCurrentProcessId());
        ScopedWinHandle reader{CreateNamedPipeW((L"\\\\.\\pipe\\" + name).c_str(), PIPE_ACCESS_INBOUND,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS, 1, 0, 4096, 0, nullptr)};
        require(reader.value != INVALID_HANDLE_VALUE, "conversion pipe fixture failed");
        ControllerHostOutput host(name);
        vaporlock::kbm::Pad pad;
        pad.buttons = 0x1000; pad.rightTrigger = 255; pad.leftY = 32767; pad.rightX = 5000; pad.rightY = -32000;
        AimReport report;
        AppConfig config;
        config.virtualControllerManualPriority = false;
        const auto sent = [&] {
            require(sendKeyboardMousePad(host, pad, report, config), "converted controller frame rejected");
            ControllerHostFrame frame{};
            DWORD received = 0;
            require(ReadFile(reader.value, &frame, sizeof(frame), &received, nullptr) && received == sizeof(frame),
                "converted controller frame incomplete");
            return frame;
        };
        auto frame = sent();
        // Connected physical input with passthrough, and no active assistance.
        require((frame.flags & 11) == 3 && frame.trackingX == 0 && frame.trackingY == 0 && frame.buttons == 0x1000
            && frame.rightTrigger == 255 && frame.leftY == 32767 && frame.rightX == 5000 && frame.rightY == -32000,
            "conversion without assistance changed the input");
        report.active = true; report.stickX = 300; report.stickY = -20000;
        frame = sent();
        require(frame.trackingX == 5300 && frame.trackingY == -32767 && frame.rightX == 5000,
            "assistance did not join the mouse on the output stick");
        config.controllerOutputStick = 0;
        frame = sent();
        require(frame.trackingX == 300 && frame.trackingY == 12767, "assistance joined the wrong stick");
        config.virtualControllerManualPriority = true;
        frame = sent();
        require(frame.trackingX == 300 && frame.trackingY == -20000, "manual priority still mixed the sticks");
    }
    {
        const auto name = L"VaporLock-test-route-" + std::to_wstring(GetCurrentProcessId());
        ScopedWinHandle reader{CreateNamedPipeW((L"\\\\.\\pipe\\" + name).c_str(), PIPE_ACCESS_INBOUND,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS, 1, 0, 4096, 0, nullptr)};
        require(reader.value != INVALID_HANDLE_VALUE, "route pipe fixture failed");
        ControllerHostOutput host(name);
        AppConfig config;
        config.virtualControllerMode = 1;
        config.controllerHostVirtualSlot = 0;
        config.controllerSlot = 3;
        AimInputs input;
        input.controller.connected = true;
        input.controller.slot = 2;
        input.controller.gamepad.buttons = 0x1000;
        input.controller.gamepad.thumbRX = 10001;
        const auto send = [&] {
            require(sendControllerPad(host, input, {}, config), "controller route rejected");
            ControllerHostFrame frame{};
            DWORD received = 0;
            require(ReadFile(reader.value, &frame, sizeof(frame), &received, nullptr) && received == sizeof(frame),
                "controller route report incomplete");
            return frame;
        };
        const auto first = send();
        require((first.flags & 3) == 3 && first.buttons == 0x1000 && first.rightX == 10001, "lost selected physical pad");
        input.controller.slot = 1;
        require(!send().flags, "wrong physical slot mirrored");
        input.controller.slot = 0;
        config.controllerSlot = 0;
        require(!send().flags, "feedback from the virtual pad");
        input.controller.slot = 2;
        input.valid = false;
        require(!send().buttons, "mirrored outside the destination");
        input.valid = true;
        config.controllerHostVirtualSlot = -1;
        require(!send().flags, "mirrored an unverified output slot");
        config.controllerHostVirtualSlot = 0;
        config.virtualControllerMode = 0;
        require(!(send().flags & 2), "both-device route duplicated physical input");
    }
    {
        // Converted input reaches the sink even when assistance is off.
        AppConfig config;
        config.outputTransport = vaporlock::hardware::kVirtualXboxTransport;
        config.virtualControllerMode = 2;
        config.movementEnabled = false;
        std::atomic<int> seen{0};
        AimOutputScheduler scheduler([&](const AimReport& report, const AimInputs& input, const AppConfig&, AimOutputStatus&) {
            if (!report.active && input.pad.buttons == 0x2000) ++seen;
            return true;
        });
        scheduler.usePad([](const AppConfig&, bool, bool) { vaporlock::kbm::Pad pad; pad.buttons = 0x2000; return AimOutputScheduler::PadSample{pad, true}; });
        scheduler.configure(config);
        scheduler.start();
        for (int wait = 0; wait < 100 && seen < 3; ++wait) Sleep(5);
        scheduler.stop();
        require(seen >= 3, "converted input waited for assistance");
    }
    {
        AppConfig config;
        config.outputTransport = vaporlock::hardware::kVirtualXboxTransport;
        config.virtualControllerMode = 2;
        config.motionCompensationEnabled = true;
        config.motionCompensationActivationMode = 2;
        bool enabled = false;
        AimReport sent{};
        AimInputs submitted{};
        AimOutputScheduler scheduler([&](const AimReport& report, const AimInputs& input, const AppConfig&, AimOutputStatus&) {
            sent = report; submitted = input; return true;
        });
        scheduler.usePad([&](const AppConfig&, bool, bool) {
            vaporlock::kbm::Pad pad;
            if (enabled) pad.buttons = 0x1000;
            return AimOutputScheduler::PadSample{pad, enabled};
        });
        scheduler.configure(config);
        auto now = AimClock::now();
        scheduler.pollOnce(now);
        require(!submitted.valid && !sent.active && !scheduler.status().compensationActive,
                "paused conversion still authorized output");
        enabled = true;
        scheduler.pollOnce(now + std::chrono::milliseconds(20));
        require(submitted.pad.buttons == 0x1000, "active conversion lost physical input");
        enabled = false;
        scheduler.pollOnce(now + std::chrono::milliseconds(21));
        require(!sent.active && !submitted.pad.buttons && !submitted.valid, "F8 did not neutralize the pad");
        enabled = true;
        scheduler.pollOnce(now + std::chrono::milliseconds(40));
        scheduler.stop();
        require(!sent.active && !submitted.pad.buttons && !submitted.valid, "stop repeated a stale pad state");
    }
}
