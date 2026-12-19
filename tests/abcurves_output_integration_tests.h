// Opt-in real local-model integration. The only output transport is this
// in-memory sink; no operating-system input or capture is used by the test.
static void runAbCurvesOutputIntegrationTests() {
    wchar_t workerPath[32768]{};
    if (!GetEnvironmentVariableW(L"VAPORLOCK_TEST_ABCURVES_WORKER", workerPath,
                                 static_cast<DWORD>(std::size(workerPath)))) return;
    // Isolate the frozen bootloader's extraction so this test never deletes or
    // mistakes another application's temp directory for one of its own.
    const auto lifecycleTemp = std::filesystem::temp_directory_path()
        / (L"VaporLock-ABCurves-lifecycle-" + std::to_wstring(GetCurrentProcessId())
           + L"-" + std::to_wstring(GetTickCount64()));
    require(std::filesystem::create_directory(lifecycleTemp), "Could not create a fresh worker lifecycle directory");
    wchar_t previousTemp[32768]{}, previousTmp[32768]{};
    const DWORD tempLength = GetEnvironmentVariableW(L"TEMP", previousTemp, 32768);
    const DWORD tmpLength = GetEnvironmentVariableW(L"TMP", previousTmp, 32768);
    require(tempLength < 32768 && tmpLength < 32768, "Worker lifecycle environment is too long");
    const bool tempSet = SetEnvironmentVariableW(L"TEMP", lifecycleTemp.c_str()) != FALSE;
    const bool tmpSet = SetEnvironmentVariableW(L"TMP", lifecycleTemp.c_str()) != FALSE;
    vaporlock::motion::AbCurvesClient client;
    std::wstring error;
    const bool started = tempSet && tmpSet && client.start(workerPath, error);
    SetEnvironmentVariableW(L"TEMP", tempLength ? previousTemp : nullptr);
    SetEnvironmentVariableW(L"TMP", tmpLength ? previousTmp : nullptr);
    require(started, "Real ABCurves worker could not start");
    bool sawExtraction = false;
    for (const auto& entry : std::filesystem::directory_iterator(lifecycleTemp)) {
        sawExtraction = sawExtraction || std::filesystem::is_regular_file(
            entry.path() / L"third_party" / L"abcurves" / L"UPSTREAM.json");
    }
    require(sawExtraction, "Lifecycle test did not observe the frozen helper extraction");
    AppConfig config;
    config.responseCurve = 2;
    config.movementEnabled = true;
    config.movementGain = 1;
    config.movementSmoothing = 0;
    config.anchorSmoothing = 0;
    config.deadzone = 0;
    config.anchorSettleRadius = 0;
    config.maxSpeed = 100000;
    config.maxStep = 7;
    config.outputRate = 125;
    bool held = true, quickRelease = false;
    long movedX = 0, movedY = 0;
    int resets = 0;
    std::vector<double> durations;
    AimOutputScheduler scheduler(
        [&](const AimReport& report, const AimInputs&, const AppConfig&, AimOutputStatus&) {
            require(std::abs(report.dx) <= 7 && std::abs(report.dy) <= 7,
                    "Real ABCurves escaped configured step limits");
            movedX += report.dx; movedY += report.dy;
            return true;
        }, [&](const AppConfig&) {
            AimInputs input;
            input.down = held;
            input.quickReleaseDown = quickRelease;
            return input;
        });
    scheduler.useMotionPlanner(
        [&](std::uint64_t periodUs, std::wstring& failure) { ++resets; return client.reset(failure, periodUs); },
        [&](std::uint64_t at, double x, double y, double ax, double ay,
            double& dx, double& dy, std::wstring& failure) {
            const auto before = std::chrono::steady_clock::now();
            const bool success = client.step(at, x, y, ax, ay, dx, dy, failure);
            durations.push_back(std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - before).count());
            return success;
        });
    const auto revision = scheduler.configure(config);
    for (int tick = 0; tick <= 80; ++tick) {
        const auto now = aimTime(tick * .008);
        scheduler.publish(timedSubject(7, 390 - movedX, now, 315 - movedY), 640, 640, now, revision);
        scheduler.pollOnce(now);
        require(scheduler.status().fatalError.empty(), "Real ABCurves failed during bounded output");
        require(movedX >= 0 && movedX <= 100 && movedY >= 0 && movedY <= 25,
                "Real ABCurves crossed the observed target");
    }
    require(movedX > 0 && !durations.empty(), "Real ABCurves never produced a trajectory");
    const auto stoppedX = movedX, stoppedY = movedY;
    quickRelease = true;
    scheduler.pollOnce(aimTime(.648));
    scheduler.pollOnce(aimTime(.656));
    require(movedX == stoppedX && movedY == stoppedY && !scheduler.status().active,
            "Real ABCurves output continued during quick release");
    quickRelease = false;
    scheduler.publish(timedSubject(9, 390 - movedX, aimTime(.664), 315 - movedY),
                      640, 640, aimTime(.664), revision);
    const auto resetsBefore = resets;
    scheduler.pollOnce(aimTime(.664));
    require(movedX == stoppedX && movedY == stoppedY && resets == resetsBefore + 1,
            "Real ABCurves replayed a pre-release or replaced-target trajectory");
    scheduler.publish(std::nullopt, 640, 640, aimTime(.672), revision);
    scheduler.pollOnce(aimTime(.672));
    held = false;
    scheduler.pollOnce(aimTime(.680));
    require(movedX == stoppedX && movedY == stoppedY, "Real ABCurves moved after target loss");
    std::sort(durations.begin(), durations.end());
    std::cout << "Real ABCurves inert-sink integration passed: " << durations.size()
              << " steps, roundtrip p50 " << durations[durations.size() / 2]
              << " ms, p95 " << durations[durations.size() * 95 / 100] << " ms" << std::endl;
    held = true;
    config.outputRate = 1;
    movedX = movedY = 0;
    const auto lowRateRevision = scheduler.configure(config);
    durations.clear();
    for (int tick = 0; tick <= 4; ++tick) {
        const auto now = aimTime(2 + tick);
        scheduler.publish(timedSubject(77, 390 - movedX, now, 315 - movedY), 640, 640, now, lowRateRevision);
        scheduler.pollOnce(now);
        require(scheduler.status().fatalError.empty(), "Real low-rate ABCurves exceeded its reply budget");
    }
    require(movedX > 0, "Real low-rate ABCurves restarted every normal interval");
    std::sort(durations.begin(), durations.end());
    std::cout << "Real ABCurves 1Hz integration passed: " << durations.size()
              << " steps, maximum roundtrip " << durations.back() << " ms" << std::endl;
    scheduler.stop();
    client.close();
    require(std::filesystem::is_empty(lifecycleTemp), "Normal ABCurves shutdown left its extracted runtime behind");
    require(std::filesystem::remove(lifecycleTemp), "Could not remove the empty lifecycle test directory");
    std::cout << "Real ABCurves normal shutdown removed its frozen runtime extraction" << std::endl;
}
