// Exercise the production serial writer on local recording pipes, never a device.
#include "app/HardwareOutput.cpp"
#include "hardware/VaporLockHidBridge/BridgeProtocol.h"

#include <chrono>
#include <iostream>
#include <stdexcept>
#include <thread>
#include <utility>

namespace {
void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

struct Handle {
    HANDLE value = INVALID_HANDLE_VALUE;
    ~Handle() { if (value && value != INVALID_HANDLE_VALUE) CloseHandle(value); }
};

void bridgeFrames() {
    VaporLockBridge::Decoder decoder;
    long x = 0, y = 0;
    const auto consume = [&](const std::string& bytes) {
        VaporLockBridge::Frame result = VaporLockBridge::None;
        for (char c : bytes) {
            require(result == VaporLockBridge::None, "bridge accepted an incomplete line");
            result = decoder.feed(c, x, y);
        }
        return result;
    };
    for (int i = -32768; i <= 32767; ++i) {
        const auto frame = vaporlock::hardware::makeVaporLockBridgeMoveCommand(i, -1 - i);
        require(consume(frame) == VaporLockBridge::Move && x == i && y == -1 - i,
                "Windows bridge frame did not round trip through firmware");
    }
    for (const char* line : {"VLMB 2 0 1\n", "VLMB 1 1 -32769\n", "VLMB 1 32768 1\n",
                              "VLMB 1 0 1more\n", "VLMB 1 2 3 4\n", "VLMB 1 0\r1 0\n",
                              "VLMB 1 1 -\n", "VLMB 1 9999999999999999999 0\n", "VLMB HELLO 2\n"})
        require(consume(line) == VaporLockBridge::None, "malformed serial frame accepted");
    require(consume(std::string(48, 'x') + "VLMB 1 0 1\n") == VaporLockBridge::None,
            "overlong line restarted mid-frame");
    require(consume(std::string("VLMB 1 0 1") + '\0' + "2\n") == VaporLockBridge::None,
            "embedded zero accepted");
    require(consume("VLMB HEL") == VaporLockBridge::None && consume("LO 1\r\n") == VaporLockBridge::Hello,
            "bridge probe failed after a corrupt message");
    require(consume("VLMB 1 -9 7\r\n") == VaporLockBridge::Move && x == -9 && y == 7,
            "CRLF frame rejected");
}

void adapterSettings() {
    using namespace vaporlock::hardware;
    std::wstring path, error;
    require(serialPortPath(L"  com003 ", path) && path == L"\\\\.\\COM3", "COM port normalization");
    require(serialPortPath(L"\\\\.\\COM257", path) && path == L"\\\\.\\COM257", "high COM port");
    for (const auto* bad : {L"COM", L"COM0", L"COM-1", L"COM65536", L"COM9999999999999", L"COM1\\x", L"\\\\.\\pipe\\COM2"})
        require(!serialPortPath(bad, path) && path.empty(), "invalid device path");
    DCB dcb{};
    dcb.fAbortOnError = dcb.fDsrSensitivity = dcb.fNull = dcb.fErrorChar = TRUE;
    dcb.fOutX = dcb.fInX = dcb.fOutxCtsFlow = dcb.fOutxDsrFlow = TRUE;
    configureSerialFormat(dcb, 4000000);
    require(!dcb.fAbortOnError && !dcb.fNull && !dcb.fDsrSensitivity && !dcb.fErrorChar &&
            !dcb.fOutX && !dcb.fInX && !dcb.fOutxCtsFlow && !dcb.fOutxDsrFlow &&
            dcb.BaudRate == 4000000 && dcb.fDtrControl == DTR_CONTROL_ENABLE &&
            dcb.ByteSize == 8 && dcb.Parity == NOPARITY && dcb.StopBits == ONESTOPBIT, "inherited serial state");
    HardwareMovementOutput adapter;
    for (int id : {kMakcuLegacyTransport, kMakcuBinaryTransport, kSerialHidBridgeTransport, kKmboxNetTransport, kKmboxATransport}) {
        int parsed = -1;
        require(usesHardwareTransport(id) && parseTransport(transportWireName(id), parsed) && parsed == id,
                "transport lost between settings and native adapter");
        require(!adapter.prepare(id, {}, error) && !error.empty() && !adapter.ready(), "missing config accepted");
    }
}

void dllAdapter(const wchar_t* fixture) {
    using namespace vaporlock::hardware;
    HardwareMovementOutput adapter;
    HardwareOutputConfig settings;
    std::wstring error;
    settings.kmboxALibraryPath = fixture;
    settings.kmboxAVendorId = 111;
    settings.kmboxAProductId = 0;
    require(!adapter.prepare(kKmboxATransport, settings, error) && !error.empty() && !adapter.ready(),
            "failed vendor initialization left the device ready");
    settings.kmboxAProductId = 222;
    require(adapter.prepare(kKmboxATransport, settings, error) && adapter.ready() && error.empty(),
            "DLL initialization failed on retry");
    require(!adapter.sendRelativeMovement(12, 12, error) && !error.empty(), "DLL error was lost");
    require(adapter.sendRelativeMovement(-40000, 40000, error) && error.empty(), "DLL parameter or recovery error");
    adapter.close();
    require(!adapter.ready(), "DLL was not released");
}

void loopbackNetworkAdapter() {
    using namespace vaporlock::hardware;
    WSADATA data{};
    require(WSAStartup(MAKEWORD(2,2), &data) == 0, "Winsock initialization");
    for (int scenario : {0, 1, 2, 3}) {
        const SOCKET server = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        sockaddr_in bound{};
        bound.sin_family = AF_INET;
        bound.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        int length = sizeof(bound);
        DWORD timeout = 1200;
        require(server != INVALID_SOCKET && bind(server, reinterpret_cast<sockaddr*>(&bound), length) == 0 &&
            getsockname(server, reinterpret_cast<sockaddr*>(&bound), &length) == 0 &&
            setsockopt(server, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<char*>(&timeout), sizeof(timeout)) == 0,
            "loopback server initialization");
        bool valid = false;
        std::jthread peer([&] {
            sockaddr_in client{};
            int size = sizeof(client);
            KmboxMovePacket packet{};
            if (recvfrom(server, reinterpret_cast<char*>(&packet), sizeof(packet), 0,
                         reinterpret_cast<sockaddr*>(&client), &size) != sizeof(KmboxPacketHeader) ||
                packet.header.deviceCode != 0x1234abcd || packet.header.command != kKmboxConnectCommand) return;
            const int replyBytes = scenario == 0 ? sizeof(packet.header) : scenario == 3 ? 8 : sizeof(packet);
            if (scenario == 2) ++packet.header.sequence;
            if (sendto(server, reinterpret_cast<char*>(&packet), replyBytes, 0,
                       reinterpret_cast<sockaddr*>(&client), size) != replyBytes) return;
            if (scenario >= 2) { valid = true; return; }
            valid = recvfrom(server, reinterpret_cast<char*>(&packet), sizeof(packet), 0, nullptr, nullptr) == sizeof(packet)
                && packet.header.command == kKmboxMoveCommand && packet.header.sequence == 2
                && packet.mouse.x == -12 && packet.mouse.y == 27 && !packet.mouse.buttons;
        });
        HardwareOutputConfig cfg;
        cfg.kmboxNetAddress = L"127.0.0.1";
        cfg.kmboxNetPort = ntohs(bound.sin_port);
        cfg.kmboxNetDeviceCode = L"1234abcd";
        HardwareMovementOutput adapter;
        std::wstring error;
        const bool prepared = adapter.prepare(kKmboxNetTransport, cfg, error);
        const bool ok = scenario < 2 ? prepared && adapter.sendRelativeMovement(-12, 27, error) && error.empty()
                                     : !prepared && !error.empty() && !adapter.ready();
        peer.join();
        closesocket(server);
        adapter.close();
        require(valid && ok && !adapter.ready(), "network acknowledgment or command format");
    }
    WSACleanup();
}

void virtualMouseReports() {
    for (const auto [x, y] : {std::pair{0, 0}, {0, 1}, {1, 0}, {-1, 0},
             {0, -1}, {15, -23}, {-32768, 32767}, {1000000, -1000000}}) {
        const auto report = vaporlock::hardware::makeVirtualMouseMove(x, y);
        const auto axis = [&](std::size_t offset) {
            const int raw = report[offset] | (static_cast<int>(report[offset + 1]) << 8);
            return raw < 32768 ? raw : raw - 65536;
        };
        require(report.size() == 65 && report[0] == 0x40 && report[1] == 8 && report[2] == 3,
                "virtual mouse report does not match the installed provider's relative envelope");
        require(axis(4) == std::clamp(x, -32767, 32767), "virtual mouse report corrupted X movement");
        require(axis(6) == std::clamp(y, -32767, 32767), "virtual mouse report corrupted Y movement");
        require(report[3] == 0 && std::all_of(report.begin() + 8, report.end(), [](auto value) { return value == 0; }),
                "relative movement report included unintended button, wheel, or padding data");
    }
}

void unreadSerialWrite() {
    const auto path = L"\\\\.\\pipe\\VaporLock-serial-test-" + std::to_wstring(GetCurrentProcessId());
    const HANDLE server = CreateNamedPipeW(path.c_str(), PIPE_ACCESS_INBOUND | FILE_FLAG_OVERLAPPED,
        PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
        1, 0, 32, 0, nullptr);
    require(server != INVALID_HANDLE_VALUE, "could not create unread pipe");
    std::jthread rescue([server] { Sleep(600); CloseHandle(server); });
    Handle writer{CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr)};
    require(writer.value != INVALID_HANDLE_VALUE, "could not open unread pipe");
    vaporlock::io::BoundedWindowsWrite operation;
    const auto command = vaporlock::hardware::makeVaporLockBridgeMoveCommand(123, -456);
    std::wstring error;
    bool rejected = false;
    double longest = 0;
    for (int index = 0; index < 8192; ++index) {
        const auto before = std::chrono::steady_clock::now();
        const bool accepted = vaporlock::hardware::writeExact(
            operation, writer.value, command.data(), static_cast<DWORD>(command.size()), 115200, error);
        longest = std::max(longest, std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - before).count());
        if (!accepted) { rejected = true; break; }
    }
    std::cout << "Unread serial writer maximum call: " << longest << " ms\n";
    require(rejected && !error.empty(), "unread serial writer did not report failure");
    require(longest < 200, "serial writer blocked behind unread receiver");
}

void healthySerialWrites() {
    const auto path = L"\\\\.\\pipe\\VaporLock-serial-healthy-" + std::to_wstring(GetCurrentProcessId());
    Handle server{CreateNamedPipeW(path.c_str(), PIPE_ACCESS_INBOUND,
        PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
        1, 0, 4096, 0, nullptr)};
    require(server.value != INVALID_HANDLE_VALUE, "could not create recording pipe");
    Handle writer{CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr)};
    require(writer.value != INVALID_HANDLE_VALUE, "could not open recording pipe");
    vaporlock::io::BoundedWindowsWrite operation;
    const auto check = [&](const auto& frame, int baud) {
        std::wstring error = L"old error";
        require(vaporlock::hardware::writeExact(operation, writer.value, frame.data(),
                    static_cast<DWORD>(frame.size()), baud, error), "healthy movement command was rejected");
        require(error.empty(), "successful write retained an old error");
        std::vector<char> received(frame.size());
        DWORD count = 0;
        require(ReadFile(server.value, received.data(), static_cast<DWORD>(received.size()), &count, nullptr)
                    && count == frame.size(), "recording pipe received a partial movement command");
        require(std::memcmp(frame.data(), received.data(), frame.size()) == 0, "movement wire bytes changed");
    };
    for (int baud : {1200, 9600, 115200, 1000000, 4000000}) {
        for (const auto [x, y] : {std::pair{0, 0}, std::pair{-32768, 32767}, std::pair{32767, -32768}}) {
            check(vaporlock::hardware::makeMakcuLegacyMoveCommand(x, y), baud);
            check(vaporlock::hardware::makeMakcuBinaryMoveFrame(x, y), baud);
            check(vaporlock::hardware::makeVaporLockBridgeMoveCommand(x, y), baud);
        }
    }
    require(DisconnectNamedPipe(server.value), "could not disconnect recording pipe");
    const auto frame = vaporlock::hardware::makeMakcuBinaryMoveFrame(1, 2);
    std::wstring error;
    require(!vaporlock::hardware::writeExact(operation, writer.value, frame.data(),
                static_cast<DWORD>(frame.size()), 115200, error) && !error.empty(),
            "broken pipe was reported as successful movement");
}

void serialTimeouts() {
    using vaporlock::hardware::serialWriteTimeoutMilliseconds;
    require(serialWriteTimeoutMilliseconds(22, 115200) == 22, "normal serial deadline did not account for wire time");
    require(serialWriteTimeoutMilliseconds(22, 1200) == 204, "slow serial line was assigned an impossible deadline");
    require(serialWriteTimeoutMilliseconds(22, 4000000) == 21, "fast serial line inherited a slow deadline");
    require(serialWriteTimeoutMilliseconds(22, -1) == 204, "invalid baud was not clamped like serial configuration");
    require(serialWriteTimeoutMilliseconds(MAXDWORD, 1200) < INFINITE, "serial deadline overflowed into an infinite wait");
}

void partialWriteIsNotSuccess() {
    const auto path = L"\\\\.\\pipe\\VaporLock-serial-partial-" + std::to_wstring(GetCurrentProcessId());
    Handle server{CreateNamedPipeW(path.c_str(), PIPE_ACCESS_INBOUND,
        PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
        1, 0, 32, 0, nullptr)};
    require(server.value != INVALID_HANDLE_VALUE, "could not create short-write pipe");
    Handle client{CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr)};
    require(client.value != INVALID_HANDLE_VALUE, "could not open short-write pipe");
    DWORD mode = PIPE_READMODE_BYTE | PIPE_NOWAIT;
    require(SetNamedPipeHandleState(client.value, &mode, nullptr, nullptr), "could not set short-write pipe mode");
    vaporlock::io::BoundedWindowsWrite writer;
    const std::vector<std::uint8_t> frame(1024 * 64, 42);
    require(writer.write(client.value, frame.data(), static_cast<DWORD>(frame.size()), 50) == ERROR_WRITE_FAULT,
            "partial successful Windows write was reported as a complete movement command");
}

void asynchronousCompletion() {
    const auto path = L"\\\\.\\pipe\\VaporLock-serial-pending-" + std::to_wstring(GetCurrentProcessId());
    Handle server{CreateNamedPipeW(path.c_str(), PIPE_ACCESS_INBOUND,
        PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
        1, 0, 32, 0, nullptr)};
    require(server.value != INVALID_HANDLE_VALUE, "could not create delayed-reader pipe");
    Handle client{CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr)};
    require(client.value != INVALID_HANDLE_VALUE, "could not open delayed-reader pipe");
    std::vector<std::uint8_t> frame(1024 * 64), received(frame.size());
    for (std::size_t index = 0; index < frame.size(); ++index) frame[index] = static_cast<std::uint8_t>(index);
    bool complete = false;
    std::jthread reader([&] {
        Sleep(20);
        std::size_t offset = 0;
        while (offset < received.size()) {
            DWORD count = 0;
            if (!ReadFile(server.value, received.data() + offset, static_cast<DWORD>(received.size() - offset),
                          &count, nullptr) || !count) break;
            offset += count;
        }
        complete = offset == frame.size();
    });
    vaporlock::io::BoundedWindowsWrite writer;
    const DWORD outcome = writer.write(client.value, frame.data(), static_cast<DWORD>(frame.size()), 150);
    if (outcome != ERROR_SUCCESS) DisconnectNamedPipe(server.value);
    reader.join();
    require(outcome == ERROR_SUCCESS && complete && received == frame,
            "overlapped completion did not preserve the full command buffer");
}

void rejectedWriteInputs() {
    vaporlock::io::BoundedWindowsWrite writer;
    const std::uint8_t byte = 0;
    require(writer.write(INVALID_HANDLE_VALUE, &byte, 1, 5) == ERROR_INVALID_HANDLE,
            "invalid handle did not fail immediately");
    require(writer.write(INVALID_HANDLE_VALUE, &byte, 0, 5) == ERROR_INVALID_PARAMETER,
            "empty frame was accepted");
    require(writer.write(INVALID_HANDLE_VALUE, nullptr, 1, 5) == ERROR_INVALID_PARAMETER,
            "missing frame was accepted");
    require(writer.write(INVALID_HANDLE_VALUE, &byte, 1, INFINITE) == ERROR_INVALID_PARAMETER,
            "unbounded write timeout was accepted");
}
}

int wmain(int argc, wchar_t** argv) {
    try {
        if (argc == 2) dllAdapter(argv[1]);
        bridgeFrames();
        adapterSettings();
        loopbackNetworkAdapter();
        virtualMouseReports();
        serialTimeouts();
        rejectedWriteInputs();
        healthySerialWrites();
        partialWriteIsNotSuccess();
        asynchronousCompletion();
        unreadSerialWrite();
        std::cout << "Hardware output tests passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
