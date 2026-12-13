#pragma once

#include <windows.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <filesystem>
#include <mutex>
#include <string>
#include <thread>

namespace vaporlock::motion {

// The child computes trajectories only. It receives no window/device handles,
// and the existing engine remains the sole authority for physical output.
class AbCurvesClient {
public:
    AbCurvesClient() = default;
    ~AbCurvesClient() { close(); }
    AbCurvesClient(const AbCurvesClient&) = delete;
    AbCurvesClient& operator=(const AbCurvesClient&) = delete;

    bool start(const std::filesystem::path& executable, std::wstring& error) {
        close();
        std::error_code filesystemError;
        const auto path = std::filesystem::absolute(executable, filesystemError);
        if (filesystemError || path.extension() != L".exe" || !std::filesystem::is_regular_file(path, filesystemError))
            return fail(error, L"The ABCurves motion worker is missing. Rebuild or repair this VaporLock copy.");
        SECURITY_ATTRIBUTES inherited{sizeof(inherited), nullptr, TRUE};
        HANDLE childInput = nullptr, childOutput = nullptr;
        if (!CreatePipe(&childInput, &m_input, &inherited, 4096)
                || !CreatePipe(&m_output, &childOutput, &inherited, 4096)) {
            if (childInput) CloseHandle(childInput);
            if (childOutput) CloseHandle(childOutput);
            return fail(error, L"Windows could not create the ABCurves worker channel.");
        }
        SetHandleInformation(m_input, HANDLE_FLAG_INHERIT, 0);
        SetHandleInformation(m_output, HANDLE_FLAG_INHERIT, 0);
        const HANDLE diagnostic = CreateFileW(L"NUL", GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                             &inherited, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        alignas(void*) std::array<std::uint8_t, 1024> attributes{};
        SIZE_T attributeBytes = attributes.size();
        auto* attributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(attributes.data());
        STARTUPINFOEXW startup{};
        startup.StartupInfo.cb = sizeof(startup);
        startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        startup.StartupInfo.hStdInput = childInput;
        startup.StartupInfo.hStdOutput = childOutput;
        startup.StartupInfo.hStdError = diagnostic;
        startup.lpAttributeList = attributeList;
        const HANDLE childHandles[]{childInput, childOutput, diagnostic};
        const bool attributeReady = diagnostic != INVALID_HANDLE_VALUE
            && InitializeProcThreadAttributeList(attributeList, 1, 0, &attributeBytes);
        const bool handleListReady = attributeReady && UpdateProcThreadAttribute(attributeList, 0,
            PROC_THREAD_ATTRIBUTE_HANDLE_LIST, const_cast<HANDLE*>(childHandles), sizeof(childHandles), nullptr, nullptr);
        m_job = CreateJobObjectW(nullptr, nullptr);
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        const bool jobReady = m_job && SetInformationJobObject(m_job, JobObjectExtendedLimitInformation,
                                                              &limits, sizeof(limits));
        PROCESS_INFORMATION process{};
        std::wstring command = L"\"" + path.wstring() + L"\"";
        const bool launched = handleListReady && jobReady && CreateProcessW(path.c_str(), command.data(),
            nullptr, nullptr, TRUE, CREATE_NO_WINDOW | CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT,
            nullptr, path.parent_path().c_str(), &startup.StartupInfo, &process);
        if (attributeReady) DeleteProcThreadAttributeList(attributeList);
        CloseHandle(childInput);
        CloseHandle(childOutput);
        if (diagnostic != INVALID_HANDLE_VALUE) CloseHandle(diagnostic);
        if (!launched) return fail(error, L"Windows could not start the ABCurves motion worker.");
        m_process = process.hProcess;
        const bool assigned = AssignProcessToJobObject(m_job, m_process) != FALSE;
        if (!assigned || ResumeThread(process.hThread) == static_cast<DWORD>(-1)) {
            TerminateProcess(m_process, ERROR_PROCESS_ABORTED);
            CloseHandle(process.hThread);
            return fail(error, L"Windows could not isolate the ABCurves motion worker.");
        }
        CloseHandle(process.hThread);
        m_readerStop = false;
        {
            std::lock_guard lock(m_replyMutex);
            m_replyReady = m_pipeFailed = false;
        }
        try {
            m_reader = std::thread([this] { readLoop(); });
        } catch (const std::exception&) {
            return fail(error, L"Windows could not start the ABCurves reply reader.");
        }
        Reply ready{};
        if (!readReply(ready, 30000) || ready.version != 1 || ready.status != 0 || ready.timeUs != 0
                || ready.x != 0 || ready.y != 0)
            return fail(error, L"ABCurves could not load and warm its motion model.");
        return true;
    }

    bool reset(std::wstring& error, std::uint64_t nominalPeriodUs = 0) {
        // Low-rate streams advance more causal model intervals per receipt.
        // Keep ordinary rates at 25ms, allowing at most 10% of a long period
        // (bounded at 100ms) for the numerical reply.
        m_replyTimeoutMs = static_cast<DWORD>(std::clamp<std::uint64_t>(
            (nominalPeriodUs + 9999) / 10000, 25, 100));
        Request request{};
        request.operation = 1;
        request.timeUs = nominalPeriodUs;
        request.scaleX = request.scaleY = 1;
        Reply reply{};
        if (!transact(request, reply) || reply.timeUs != 0 || reply.x != 0 || reply.y != 0)
            return fail(error, L"ABCurves could not reset its motion stream. The session stopped.");
        return true;
    }

    bool step(std::uint64_t timeUs, double errorX, double errorY, double acceptedX, double acceptedY,
              double& x, double& y, std::wstring& error) {
        Request request{};
        request.operation = 2;
        request.timeUs = timeUs;
        request.errorX = errorX;
        request.errorY = errorY;
        request.acceptedX = acceptedX;
        request.acceptedY = acceptedY;
        request.scaleX = request.scaleY = 1;
        Reply reply{};
        if (!transact(request, reply) || reply.timeUs != timeUs
                || !std::isfinite(reply.x) || !std::isfinite(reply.y))
            return fail(error, L"ABCurves stopped producing valid motion. The session stopped.");
        x = reply.x;
        y = reply.y;
        return true;
    }

    void close(bool graceful = true) noexcept {
        // Give a healthy worker and its one-file bootloader time to finish
        // normally and remove their own extracted runtime. Numerical failures
        // bypass this path and immediately retire the entire process tree.
        if (graceful && m_process && m_input
                && WaitForSingleObject(m_process, 0) == WAIT_TIMEOUT) {
            Request request{};
            request.operation = 3;
            DWORD written = 0;
            const bool sent = WriteFile(m_input, &request, sizeof(request), &written, nullptr)
                && written == sizeof(request);
            CloseHandle(m_input);
            m_input = nullptr;
            if (sent) WaitForSingleObject(m_process, 2000);
        }
        m_readerStop = true;
        if (m_job) { CloseHandle(m_job); m_job = nullptr; }
        if (m_input) { CloseHandle(m_input); m_input = nullptr; }
        if (m_reader.joinable()) {
            CancelSynchronousIo(m_reader.native_handle());
            m_reader.join();
        }
        if (m_process) { WaitForSingleObject(m_process, 1000); CloseHandle(m_process); m_process = nullptr; }
        if (m_output) { CloseHandle(m_output); m_output = nullptr; }
    }

private:
    struct Request {
        std::uint32_t version = 1, operation = 0;
        std::uint64_t timeUs = 0;
        double errorX = 0, errorY = 0, acceptedX = 0, acceptedY = 0, scaleX = 1, scaleY = 1;
    };
    struct Reply {
        std::uint32_t version = 0, status = 0;
        std::uint64_t timeUs = 0;
        double x = 0, y = 0;
    };
    static_assert(sizeof(Request) == 64 && sizeof(Reply) == 32);

    bool transact(const Request& request, Reply& reply) {
        DWORD written = 0;
        // Exactly one 64-byte request is in flight. The child had to consume
        // the previous request before issuing its reply, so this 4096-byte pipe
        // cannot fill while the caller follows the serialized request protocol.
        return m_process && WaitForSingleObject(m_process, 0) == WAIT_TIMEOUT
            && WriteFile(m_input, &request, sizeof(request), &written, nullptr) && written == sizeof(request)
            && readReply(reply, m_replyTimeoutMs) && reply.version == 1 && reply.status == 0;
    }

    bool readReply(Reply& reply, DWORD timeoutMs) {
        std::unique_lock lock(m_replyMutex);
        if (!m_replyChanged.wait_for(lock, std::chrono::milliseconds(timeoutMs),
                                     [&] { return m_replyReady || m_pipeFailed; })
                || m_pipeFailed) return false;
        reply = m_reply;
        m_replyReady = false;
        return true;
    }

    void readLoop() noexcept {
        // Blocking pipe reads wake on actual completion rather than the Windows
        // scheduler's sleep quantum. The caller still has a bounded deadline,
        // and close() cancels the read and retires the entire worker process.
        while (!m_readerStop) {
            Reply reply{};
            auto* destination = reinterpret_cast<std::uint8_t*>(&reply);
            DWORD received = 0;
            while (received < sizeof(reply) && !m_readerStop) {
                DWORD count = 0;
                if (!ReadFile(m_output, destination + received,
                              static_cast<DWORD>(sizeof(reply) - received), &count, nullptr) || !count) {
                    std::lock_guard lock(m_replyMutex);
                    m_pipeFailed = true;
                    m_replyChanged.notify_one();
                    return;
                }
                received += count;
            }
            if (m_readerStop) return;
            std::lock_guard lock(m_replyMutex);
            if (m_replyReady) { m_pipeFailed = true; m_replyChanged.notify_one(); return; }
            m_reply = reply;
            m_replyReady = true;
            m_replyChanged.notify_one();
        }
    }

    bool fail(std::wstring& error, const wchar_t* message) {
        error = message;
        close(false);
        return false;
    }

    HANDLE m_job = nullptr, m_process = nullptr, m_input = nullptr, m_output = nullptr;
    std::thread m_reader;
    std::atomic<bool> m_readerStop{false};
    std::mutex m_replyMutex;
    std::condition_variable m_replyChanged;
    Reply m_reply{};
    bool m_replyReady = false, m_pipeFailed = false;
    DWORD m_replyTimeoutMs = 25;
};

}  // namespace vaporlock::motion
