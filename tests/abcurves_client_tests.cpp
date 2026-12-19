#include "app/AbCurvesClient.h"

#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
struct Request {
    std::uint32_t version, operation;
    std::uint64_t timeUs;
    double x, y, acceptedX, acceptedY, scaleX, scaleY;
};
struct Reply {
    std::uint32_t version = 1, status = 0;
    std::uint64_t timeUs = 0;
    double x = 0, y = 0;
};
static_assert(sizeof(Request) == 64 && sizeof(Reply) == 32);

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

int fixture(const std::wstring& mode) {
    const HANDLE input = GetStdHandle(STD_INPUT_HANDLE), output = GetStdHandle(STD_OUTPUT_HANDLE);
    Reply reply;
    if (mode == L"startup-error") reply.status = 1;
    DWORD bytes = 0;
    if (!WriteFile(output, &reply, sizeof(reply), &bytes, nullptr)) return 1;
    if (mode == L"exit" || mode == L"startup-error") return 0;
    Request request;
    while (ReadFile(input, &request, sizeof(request), &bytes, nullptr) && bytes == sizeof(request)) {
        if (request.version != 1 || request.scaleX != 1 || request.scaleY != 1) return 2;
        reply = {};
        if (request.operation == 3) {
            if (mode == L"ignore-close") { Sleep(5000); return 6; }
            reply.status = 2;
            WriteFile(output, &reply, sizeof(reply), &bytes, nullptr);
            return 0;
        }
        if (mode == L"stall") { Sleep(5000); return 3; }
        if (mode == L"partial") {
            WriteFile(output, &reply, sizeof(reply) / 2, &bytes, nullptr);
            Sleep(5000);
            return 4;
        }
        if (mode == L"bad-version") reply.version = 2;
        if (request.operation == 2) {
            reply.timeUs = request.timeUs;
            reply.x = request.x - request.acceptedX;
            reply.y = request.y - request.acceptedY;
            if (mode == L"bad-time") ++reply.timeUs;
            if (mode == L"nonfinite") reply.x = std::numeric_limits<double>::quiet_NaN();
        }
        if (!WriteFile(output, &reply, sizeof(reply), &bytes, nullptr)) return 5;
    }
    return 0;
}
}

int main() {
    wchar_t mode[128]{};
    if (GetEnvironmentVariableW(L"VAPORLOCK_ABCURVES_CLIENT_FIXTURE", mode, 128)) return fixture(mode);
    try {
        wchar_t executable[32768]{};
        require(GetModuleFileNameW(nullptr, executable, 32768) != 0, "Missing test executable path");
        vaporlock::motion::AbCurvesClient client;
        std::wstring error;
        require(!client.start(L"missing-motion-worker.exe", error) && !error.empty(),
                "Missing motion helper was accepted");
        for (const auto* name : {L"echo", L"bad-version", L"stall", L"partial", L"exit",
                                 L"startup-error", L"bad-time", L"nonfinite", L"ignore-close"}) {
            SetEnvironmentVariableW(L"VAPORLOCK_ABCURVES_CLIENT_FIXTURE", name);
            const bool started = client.start(executable, error);
            SetEnvironmentVariableW(L"VAPORLOCK_ABCURVES_CLIENT_FIXTURE", nullptr);
            if (std::wstring(name) == L"startup-error") {
                require(!started && !error.empty(), "Motion model startup error was accepted");
                continue;
            }
            // Immediate exit can race the startup reply reader. Either stage
            // may detect it, and neither stage may permit numerical output.
            if (std::wstring(name) == L"exit" && !started) continue;
            require(started, "Fixture worker could not start");
            const auto before = std::chrono::steady_clock::now();
            const bool reset = client.reset(error);
            const double elapsed = std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - before).count();
            if (std::wstring(name) == L"echo" || std::wstring(name) == L"bad-time"
                    || std::wstring(name) == L"nonfinite" || std::wstring(name) == L"ignore-close") {
                require(reset, "Valid reset reply was rejected");
                double x = 0, y = 0;
                const bool stepped = client.step(8000, 10, -20, 2, -3, x, y, error);
                if (std::wstring(name) == L"echo" || std::wstring(name) == L"ignore-close") {
                    require(stepped && x == 8 && y == -17, "Motion protocol lost receipt coordinates");
                    require(client.reset(error), "Active motion stream could not reset");
                } else require(!stepped && !error.empty(), "Invalid numerical reply was accepted");
            } else {
                require(!reset && !error.empty(), "Broken motion worker was silently accepted");
                require(elapsed < 1000, "Motion worker exceeded the bounded failure deadline");
            }
            const auto beforeClose = std::chrono::steady_clock::now();
            client.close();
            const double closeMs = std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - beforeClose).count();
            require(closeMs < 3000, "Normal worker shutdown exceeded its bounded cleanup allowance");
        }
        std::cout << "ABCurves process protocol, failure deadlines and shutdown passed" << std::endl;
        return 0;
    } catch (const std::exception& error) {
        SetEnvironmentVariableW(L"VAPORLOCK_ABCURVES_CLIENT_FIXTURE", nullptr);
        std::cerr << error.what() << std::endl;
        return 1;
    }
}
