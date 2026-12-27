#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <cfgmgr32.h>
#include <hidsdi.h>
#include <initguid.h>
#include <devpkey.h>
#include <setupapi.h>

#include "app/HardwareOutput.h"
#include "app/BoundedWindowsWrite.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cctype>
#include <cstddef>
#include <cwchar>
#include <cstring>
#include <cwctype>
#include <limits>
#include <memory>
#include <string_view>

namespace vaporlock::hardware {
namespace {

constexpr std::uint32_t kKmboxConnectCommand = 0xaf3c2828U;
constexpr std::uint32_t kKmboxMoveCommand = 0xaede7345U;
constexpr DWORD kSerialWriteAllowanceMs = 20;

#pragma pack(push, 1)
struct KmboxPacketHeader {
    std::uint32_t deviceCode = 0;
    std::uint32_t nonce = 0;
    std::uint32_t sequence = 0;
    std::uint32_t command = 0;
};

struct KmboxMousePacket {
    std::int32_t buttons = 0;
    std::int32_t x = 0;
    std::int32_t y = 0;
    std::int32_t wheel = 0;
    std::array<std::int32_t, 10> points{};
};

struct KmboxMovePacket {
    KmboxPacketHeader header;
    KmboxMousePacket mouse;
};

#pragma pack(pop)

static_assert(sizeof(KmboxPacketHeader) == 16, "KMBox Net header layout changed unexpectedly.");
static_assert(sizeof(KmboxMousePacket) == 56, "KMBox Net movement layout changed unexpectedly.");
static_assert(sizeof(KmboxMovePacket) == 72, "KMBox Net packet layout changed unexpectedly.");

std::wstring trim(std::wstring value) {
    const auto first = value.find_first_not_of(L" \t\r\n");
    if (first == std::wstring::npos) return L"";
    const auto last = value.find_last_not_of(L" \t\r\n");
    return value.substr(first, last - first + 1);
}

std::wstring uppercase(std::wstring value) {
    std::transform(value.begin(), value.end(), value.begin(), [](wchar_t character) {
        return static_cast<wchar_t>(std::towupper(character));
    });
    return value;
}

int clampI16(int value) {
    return std::clamp(value, static_cast<int>(std::numeric_limits<std::int16_t>::min()),
                      static_cast<int>(std::numeric_limits<std::int16_t>::max()));
}

// The exact FakerInput 0.1.1 vendor control collection and report envelope
// are defined by upstream's MIT-licensed Device.c and fakerinputcommon.h.
constexpr USHORT kFakerInputVendorId = 0xfe0f;
constexpr USHORT kFakerInputProductId = 0x00ff;
constexpr USHORT kFakerInputHidVersion = 0x0002;
constexpr USHORT kFakerInputUsagePage = 0xff00;
constexpr USHORT kFakerInputControlUsage = 1;
constexpr std::size_t kFakerInputReportSize = 65;
constexpr std::size_t kFakerInputEnvelopeSize = 2;
constexpr std::uint8_t kFakerInputControlReport = 0x40;
constexpr std::uint8_t kFakerInputRelativeMouseReport = 0x03;
constexpr std::uint8_t kFakerInputRelativeMouseSize = 8;
constexpr DWORD kVirtualMouseWriteTimeoutMs = 20;

std::array<std::uint8_t, kFakerInputReportSize> makeVirtualMouseMove(int x, int y) {
    std::array<std::uint8_t, kFakerInputReportSize> report{};
    report[0] = kFakerInputControlReport;
    report[1] = kFakerInputRelativeMouseSize;
    report[2] = kFakerInputRelativeMouseReport;
    const auto setAxis = [&](std::size_t offset, int value) {
        const auto bits = static_cast<std::uint16_t>(std::clamp(value, -32767, 32767));
        report[offset] = static_cast<std::uint8_t>(bits & 0xffU);
        report[offset + 1] = static_cast<std::uint8_t>(bits >> 8U);
    };
    setAxis(4, x);
    setAxis(6, y);
    return report;
}

bool hasDeviceString(DEVINST device, const DEVPROPKEY& key, const wchar_t* expected) {
    std::array<wchar_t, 512> value{};
    ULONG size = static_cast<ULONG>(sizeof(value));
    DEVPROPTYPE type = 0;
    if (CM_Get_DevNode_PropertyW(device, &key, &type, reinterpret_cast<PBYTE>(value.data()), &size, 0) != CR_SUCCESS)
        return false;
    if (size == 0 || size % sizeof(wchar_t) != 0 || size > sizeof(value) || value[size / sizeof(wchar_t) - 1] != L'\0')
        return false;
    if (type == DEVPROP_TYPE_STRING) return _wcsicmp(value.data(), expected) == 0;
    if (type != DEVPROP_TYPE_STRING_LIST || size < 2 * sizeof(wchar_t) ||
        value[size / sizeof(wchar_t) - 2] != L'\0') return false;
    for (const wchar_t* entry = value.data(); *entry; entry += std::wcslen(entry) + 1)
        if (_wcsicmp(entry, expected) == 0) return true;
    return false;
}

bool isExpectedVirtualMouseRoot(DEVINST device) {
    // HIDClass publishes this collection below the installed FakerInput root
    // device. A compatible mapping cannot be inferred from VID/PID alone.
    for (int depth = 0; depth < 8; ++depth) {
        if (hasDeviceString(device, DEVPKEY_Device_HardwareIds, L"ROOT\\FakerInput")) {
            return hasDeviceString(device, DEVPKEY_Device_DriverProvider, L"Ryodigi Solutions LLC")
                && hasDeviceString(device, DEVPKEY_Device_DriverVersion, L"0.1.1.0");
        }
        DEVINST parent = 0;
        if (CM_Get_Parent(&parent, device, 0) != CR_SUCCESS) break;
        device = parent;
    }
    return false;
}

bool isVirtualMouseControlInterface(HANDLE device) {
    HIDD_ATTRIBUTES attributes{};
    attributes.Size = sizeof(attributes);
    if (!HidD_GetAttributes(device, &attributes) ||
        attributes.VendorID != kFakerInputVendorId ||
        attributes.ProductID != kFakerInputProductId ||
        attributes.VersionNumber != kFakerInputHidVersion) return false;
    PHIDP_PREPARSED_DATA data = nullptr;
    if (!HidD_GetPreparsedData(device, &data)) return false;
    HIDP_CAPS caps{};
    const NTSTATUS result = HidP_GetCaps(data, &caps);
    HidD_FreePreparsedData(data);
    return result == HIDP_STATUS_SUCCESS && caps.UsagePage == kFakerInputUsagePage
        && caps.Usage == kFakerInputControlUsage && caps.OutputReportByteLength == kFakerInputReportSize;
}

HANDLE openVirtualMouse(std::wstring& error) {
    GUID hidClass{};
    HidD_GetHidGuid(&hidClass);
    const HDEVINFO interfaces = SetupDiGetClassDevsW(&hidClass, nullptr, nullptr, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
    if (interfaces == INVALID_HANDLE_VALUE) {
        error = L"Windows could not enumerate installed HID devices.";
        return INVALID_HANDLE_VALUE;
    }
    HANDLE result = INVALID_HANDLE_VALUE;
    bool foundCompatible = false;
    for (DWORD index = 0; ; ++index) {
        SP_DEVICE_INTERFACE_DATA interfaceData{};
        interfaceData.cbSize = sizeof(interfaceData);
        if (!SetupDiEnumDeviceInterfaces(interfaces, nullptr, &hidClass, index, &interfaceData)) break;
        DWORD required = 0;
        SetupDiGetDeviceInterfaceDetailW(interfaces, &interfaceData, nullptr, 0, &required, nullptr);
        if (required < sizeof(SP_DEVICE_INTERFACE_DETAIL_DATA_W)) continue;
        auto storage = std::make_unique<std::byte[]>(required);
        auto* detail = reinterpret_cast<SP_DEVICE_INTERFACE_DETAIL_DATA_W*>(storage.get());
        detail->cbSize = sizeof(*detail);
        SP_DEVINFO_DATA deviceInfo{};
        deviceInfo.cbSize = sizeof(deviceInfo);
        if (!SetupDiGetDeviceInterfaceDetailW(interfaces, &interfaceData, detail, required, nullptr, &deviceInfo)) continue;
        if (!isExpectedVirtualMouseRoot(deviceInfo.DevInst)) continue;
        const HANDLE query = CreateFileW(detail->DevicePath, 0, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                         nullptr, OPEN_EXISTING, 0, nullptr);
        if (query == INVALID_HANDLE_VALUE) continue;
        const bool matchingCollection = isVirtualMouseControlInterface(query);
        CloseHandle(query);
        if (!matchingCollection) continue;
        foundCompatible = true;
        result = CreateFileW(detail->DevicePath, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             nullptr, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr);
        if (result != INVALID_HANDLE_VALUE && isVirtualMouseControlInterface(result)) break;
        if (result != INVALID_HANDLE_VALUE) {
            CloseHandle(result);
            result = INVALID_HANDLE_VALUE;
        }
    }
    SetupDiDestroyDeviceInfoList(interfaces);
    if (result != INVALID_HANDLE_VALUE) error.clear();
    else error = foundCompatible
        ? L"Windows could not open the installed FakerInput virtual mouse for movement."
        : L"FakerInput 0.1.1 is unavailable. Install its signed x64 package from Virtual mouse settings.";
    return result;
}

bool serialPortPath(const std::wstring& configuredPort, std::wstring& path) {
    path.clear();
    std::wstring port = uppercase(trim(configuredPort));
    if (port.rfind(L"\\\\.\\", 0) == 0) port.erase(0, 4);
    if (port.size() <= 3 || port.size() > 8 || port.rfind(L"COM", 0) != 0) return false;
    unsigned portNumber = 0;
    for (std::size_t index = 3; index < port.size(); ++index) {
        if (port[index] < L'0' || port[index] > L'9') return false;
        portNumber = portNumber * 10 + (port[index] - L'0');
    }
    if (portNumber < 1 || portNumber > 65535) return false;
    path = L"\\\\.\\COM" + std::to_wstring(portNumber);
    return true;
}

void configureSerialFormat(DCB& settings, int baud) {
    settings.BaudRate = static_cast<DWORD>(std::clamp(baud, 1200, 4000000));
    settings.ByteSize = 8;
    settings.Parity = NOPARITY;
    settings.StopBits = ONESTOPBIT;
    settings.fBinary = TRUE;
    settings.fParity = FALSE;
    settings.fOutxCtsFlow = FALSE;
    settings.fOutxDsrFlow = FALSE;
    settings.fDtrControl = DTR_CONTROL_ENABLE;
    settings.fRtsControl = RTS_CONTROL_ENABLE;
    settings.fOutX = FALSE;
    settings.fInX = FALSE;
    settings.fDsrSensitivity = FALSE;
    settings.fAbortOnError = FALSE;
    settings.fErrorChar = FALSE;
    settings.fNull = FALSE;
}

bool configureSerial(HANDLE handle, int baud, bool avoidBridgeReset, std::wstring& error) {
    DCB settings{};
    settings.DCBlength = sizeof(settings);
    if (!GetCommState(handle, &settings)) {
        error = L"Windows could not read the selected serial device settings (error "
            + std::to_wstring(GetLastError()) + L").";
        return false;
    }
    configureSerialFormat(settings, baud);
    // Native USB boards can reset when DTR or RTS changes on open. Keep the
    // bridge application running so the diagnostic handshake cannot race its
    // bootloader. MAKCU keeps the historical signal behavior.
    if (avoidBridgeReset) {
        settings.fDtrControl = DTR_CONTROL_DISABLE;
        settings.fRtsControl = RTS_CONTROL_DISABLE;
    }
    if (!SetCommState(handle, &settings)) {
        error = L"Windows rejected the selected serial settings (error "
            + std::to_wstring(GetLastError()) + L"). Check the device baud rate.";
        return false;
    }
    COMMTIMEOUTS timeouts{};
    // 8N1 uses ten wire bits per byte. Keep a short allowance beyond the
    // configured line time instead of delaying every stalled device by 120 ms.
    timeouts.WriteTotalTimeoutMultiplier = (10000U + settings.BaudRate - 1U) / settings.BaudRate;
    timeouts.WriteTotalTimeoutConstant = kSerialWriteAllowanceMs;
    timeouts.ReadIntervalTimeout = MAXDWORD;
    if (!SetCommTimeouts(handle, &timeouts)) {
        error = L"Windows could not set serial-device timeouts.";
        return false;
    }
    SetupComm(handle, 4096, 4096);
    PurgeComm(handle, PURGE_RXABORT | PURGE_RXCLEAR | PURGE_TXABORT | PURGE_TXCLEAR);
    return true;
}

DWORD serialWriteTimeoutMilliseconds(DWORD size, int baud) {
    const auto rate = static_cast<std::uint64_t>(std::clamp(baud, 1200, 4000000));
    const auto wireTime = (static_cast<std::uint64_t>(size) * 10000U + rate - 1U) / rate;
    return static_cast<DWORD>(std::min<std::uint64_t>(MAXDWORD - 1U, wireTime + kSerialWriteAllowanceMs));
}

bool writeExact(io::BoundedWindowsWrite& writer, HANDLE handle, const void* data, DWORD size,
                int baud, std::wstring& error) {
    const DWORD failure = writer.write(handle, data, size, serialWriteTimeoutMilliseconds(size, baud));
    if (failure != ERROR_SUCCESS) {
        error = failure == ERROR_TIMEOUT
            ? L"The serial device did not finish its movement command in time. Output was stopped to avoid queued stale movement."
            : L"The serial device could not complete its movement command (Windows error " + std::to_wstring(failure) + L").";
        return false;
    }
    error.clear();
    return true;
}

FARPROC resolveExport(HMODULE library, const char* undecorated, const char* decorated) {
    if (!library) return nullptr;
    if (auto* result = GetProcAddress(library, undecorated)) return result;
    return GetProcAddress(library, decorated);
}

}  // namespace

struct HardwareMovementOutput::Impl {
    int transport = kMouseTransport;
    HANDLE serial = INVALID_HANDLE_VALUE;
    io::BoundedWindowsWrite writer;
    int serialBaud = 115200;
    SOCKET socket = INVALID_SOCKET;
    bool winsockStarted = false;
    sockaddr_in kmboxAddress{};
    std::uint32_t kmboxDeviceCode = 0;
    std::uint32_t kmboxSequence = 0;
    HMODULE kmboxALibrary = nullptr;
    using KmboxAInit = int(__cdecl*)(int, int);
    using KmboxAMove = int(__cdecl*)(int, int);
    KmboxAInit kmboxAInit = nullptr;
    KmboxAMove kmboxAMove = nullptr;
    HANDLE virtualMouse = INVALID_HANDLE_VALUE;

    void releaseVirtualMouse() noexcept {
        if (virtualMouse != INVALID_HANDLE_VALUE) CloseHandle(virtualMouse);
        virtualMouse = INVALID_HANDLE_VALUE;
    }
};

bool probeVirtualMouse(std::wstring& error) {
    const HANDLE device = openVirtualMouse(error);
    if (device == INVALID_HANDLE_VALUE) return false;
    CloseHandle(device);
    return true;
}

bool parseTransport(const std::wstring& value, int& transport) {
    if (value == L"mouse") transport = kMouseTransport;
    else if (value == L"virtual-xbox") transport = kVirtualXboxTransport;
    else if (value == L"makcu-v1") transport = kMakcuLegacyTransport;
    else if (value == L"makcu-v2") transport = kMakcuBinaryTransport;
    else if (value == L"serial-hid-bridge") transport = kSerialHidBridgeTransport;
    else if (value == L"kmbox-net") transport = kKmboxNetTransport;
    else if (value == L"kmbox-a") transport = kKmboxATransport;
    else if (value == L"virtual-mouse") transport = kVirtualMouseTransport;
    else return false;
    return true;
}

const wchar_t* transportWireName(int transport) {
    switch (transport) {
    case kVirtualXboxTransport: return L"virtual-xbox";
    case kMakcuLegacyTransport: return L"makcu-v1";
    case kMakcuBinaryTransport: return L"makcu-v2";
    case kSerialHidBridgeTransport: return L"serial-hid-bridge";
    case kKmboxNetTransport: return L"kmbox-net";
    case kKmboxATransport: return L"kmbox-a";
    case kVirtualMouseTransport: return L"virtual-mouse";
    default: return L"mouse";
    }
}

bool usesHardwareTransport(int transport) {
    return transport == kMakcuLegacyTransport || transport == kMakcuBinaryTransport
           || transport == kSerialHidBridgeTransport || transport == kKmboxNetTransport
           || transport == kKmboxATransport || transport == kVirtualMouseTransport;
}

std::string makeMakcuLegacyMoveCommand(int x, int y) {
    return ".move(" + std::to_string(clampI16(x)) + "," + std::to_string(clampI16(y)) + ")\r\n";
}

std::vector<std::uint8_t> makeMakcuBinaryMoveFrame(int x, int y) {
    const auto appendI16 = [](std::vector<std::uint8_t>& target, int value) {
        const auto signedValue = static_cast<std::int16_t>(clampI16(value));
        const auto raw = static_cast<std::uint16_t>(signedValue);
        target.push_back(static_cast<std::uint8_t>(raw & 0xffU));
        target.push_back(static_cast<std::uint8_t>((raw >> 8U) & 0xffU));
    };
    std::vector<std::uint8_t> frame{0x50, 0x0d, 0x07, 0x00};
    appendI16(frame, x);
    appendI16(frame, y);
    frame.push_back(1);   // one direct segment
    frame.push_back(0);   // no curve control point
    frame.push_back(0);
    return frame;
}

std::string makeVaporLockBridgeMoveCommand(int x, int y) {
    return "VLMB 1 " + std::to_string(clampI16(x)) + " " + std::to_string(clampI16(y)) + "\n";
}

bool isVaporLockBridgeReady(std::string_view response) {
    while (!response.empty()) {
        const auto end = response.find('\n');
        auto line = response.substr(0, end == std::string_view::npos ? response.size() : end);
        if (!line.empty() && line.back() == '\r') line.remove_suffix(1);
        if (end != std::string_view::npos && line == "VLMB READY 1") return true;
        if (end == std::string_view::npos) break;
        response.remove_prefix(end + 1);
    }
    return false;
}

bool probeSerialBridge(HANDLE handle, int baud, std::wstring& error) {
    if (handle == INVALID_HANDLE_VALUE) {
        error = L"The USB bridge port is not open.";
        return false;
    }
    COMMTIMEOUTS previous{};
    if (!GetCommTimeouts(handle, &previous)) {
        error = L"Windows could not read the USB bridge timeout settings.";
        return false;
    }
    COMMTIMEOUTS probe = previous;
    probe.ReadIntervalTimeout = 20;
    probe.ReadTotalTimeoutMultiplier = 0;
    probe.ReadTotalTimeoutConstant = 45;
    if (!SetCommTimeouts(handle, &probe)) {
        error = L"Windows could not prepare the USB bridge diagnostic.";
        return false;
    }

    const std::string hello = "VLMB HELLO 1\n";
    io::BoundedWindowsWrite writer;
    std::string response;
    response.reserve(256);
    bool ready = false;
    for (int attempt = 0; attempt < 3 && !ready; ++attempt) {
        PurgeComm(handle, PURGE_RXABORT | PURGE_RXCLEAR);
        const DWORD writeFailure = writer.write(handle, hello.data(), static_cast<DWORD>(hello.size()),
                                                serialWriteTimeoutMilliseconds(static_cast<DWORD>(hello.size()), baud));
        if (writeFailure != ERROR_SUCCESS) {
            error = writeFailure == ERROR_TIMEOUT
                ? L"The USB bridge did not accept its diagnostic request in time."
                : L"Windows could not query the USB bridge (error " + std::to_wstring(writeFailure) + L").";
            SetCommTimeouts(handle, &previous);
            return false;
        }
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(420);
        while (std::chrono::steady_clock::now() < deadline && response.size() < 256) {
            OVERLAPPED operation{};
            operation.hEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
            if (!operation.hEvent) break;
            std::array<char, 64> buffer{};
            DWORD count = 0;
            const BOOL started = ReadFile(handle, buffer.data(), static_cast<DWORD>(buffer.size()), &count, &operation);
            if (!started && GetLastError() == ERROR_IO_PENDING) {
                const auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - std::chrono::steady_clock::now());
                const DWORD wait = static_cast<DWORD>(std::clamp<std::int64_t>(remaining.count(), 1, 100));
                if (WaitForSingleObject(operation.hEvent, wait) == WAIT_OBJECT_0)
                    GetOverlappedResult(handle, &operation, &count, FALSE);
                else {
                    CancelIoEx(handle, &operation);
                    GetOverlappedResult(handle, &operation, &count, TRUE);
                }
            }
            if (started || count) {
                response.append(buffer.data(), count);
                if (isVaporLockBridgeReady(response)) { ready = true; }
            }
            CloseHandle(operation.hEvent);
            if (ready) break;
        }
        if (!ready) response.clear();
    }
    SetCommTimeouts(handle, &previous);
    if (!ready) {
        error = L"The selected COM port did not identify itself as a VaporLock bridge. Check the uploaded firmware, USB mode and board port.";
        return false;
    }
    error.clear();
    return true;
}

bool parseKmboxDeviceCode(const std::wstring& value, std::uint32_t& code) {
    std::wstring text = uppercase(trim(value));
    if (text.rfind(L"0X", 0) == 0) text.erase(0, 2);
    if (text.size() != 8) return false;
    std::uint32_t result = 0;
    for (const wchar_t character : text) {
        int digit = -1;
        if (character >= L'0' && character <= L'9') digit = character - L'0';
        else if (character >= L'A' && character <= L'F') digit = character - L'A' + 10;
        if (digit < 0) return false;
        result = (result << 4U) | static_cast<std::uint32_t>(digit);
    }
    code = result;
    return true;
}

HardwareMovementOutput::HardwareMovementOutput() = default;
HardwareMovementOutput::~HardwareMovementOutput() { close(); }
HardwareMovementOutput::HardwareMovementOutput(HardwareMovementOutput&&) noexcept = default;
HardwareMovementOutput& HardwareMovementOutput::operator=(HardwareMovementOutput&&) noexcept = default;

bool HardwareMovementOutput::prepare(int transport, const HardwareOutputConfig& config, std::wstring& error) {
    close();
    error.clear();
    if (!usesHardwareTransport(transport)) {
        error = L"The selected output transport is not a hardware movement adapter.";
        return false;
    }
    auto state = std::make_unique<Impl>();
    state->transport = transport;

    if (transport == kVirtualMouseTransport) {
        if (!state->writer.ready()) {
            error = L"Windows could not prepare asynchronous virtual mouse output.";
            return false;
        }
        state->virtualMouse = openVirtualMouse(error);
        if (state->virtualMouse == INVALID_HANDLE_VALUE) return false;
        m_impl = std::move(state);
        return true;
    }

    if (transport == kMakcuLegacyTransport || transport == kMakcuBinaryTransport || transport == kSerialHidBridgeTransport) {
        std::wstring path;
        if (!serialPortPath(config.serialPort, path)) {
            error = L"Choose a serial port in the form COM3 before starting this hardware output.";
            return false;
        }
        if (!state->writer.ready()) {
            error = L"Windows could not prepare asynchronous serial output.";
            return false;
        }
        state->serialBaud = std::clamp(config.serialBaud, 1200, 4000000);
        state->serial = CreateFileW(path.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                                    OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr);
        if (state->serial == INVALID_HANDLE_VALUE) {
            const DWORD failure = GetLastError();
            error = L"Windows could not open " + path.substr(4) + L" (error " + std::to_wstring(failure) + L"). ";
            error += failure == ERROR_ACCESS_DENIED || failure == ERROR_SHARING_VIOLATION
                ? L"Close other applications using this port, including Serial Monitor."
                : L"Reconnect the device and check its COM port under Output devices.";
            return false;
        }
        if (!configureSerial(state->serial, config.serialBaud,
                             transport == kSerialHidBridgeTransport, error)) {
            CloseHandle(state->serial);
            return false;
        }
        if (transport == kSerialHidBridgeTransport && !probeSerialBridge(state->serial, state->serialBaud, error)) {
            PurgeComm(state->serial, PURGE_TXABORT | PURGE_TXCLEAR | PURGE_RXABORT | PURGE_RXCLEAR);
            CloseHandle(state->serial);
            state->serial = INVALID_HANDLE_VALUE;
            return false;
        }
        m_impl = std::move(state);
        return true;
    }

    if (transport == kKmboxNetTransport) {
        std::uint32_t deviceCode = 0;
        if (trim(config.kmboxNetAddress).empty() || config.kmboxNetPort < 1 || config.kmboxNetPort > 65535
            || !parseKmboxDeviceCode(config.kmboxNetDeviceCode, deviceCode)) {
            error = L"Enter the KMBox Net address, port, and eight-character device code before starting output.";
            return false;
        }
        WSADATA winsock{};
        if (WSAStartup(MAKEWORD(2, 2), &winsock) != 0) {
            error = L"Windows networking could not start the KMBox Net adapter.";
            return false;
        }
        state->winsockStarted = true;
        state->socket = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        if (state->socket == INVALID_SOCKET) {
            WSACleanup();
            error = L"Windows could not create the KMBox Net connection.";
            return false;
        }
        state->kmboxAddress.sin_family = AF_INET;
        state->kmboxAddress.sin_port = htons(static_cast<u_short>(config.kmboxNetPort));
        if (InetPtonW(AF_INET, trim(config.kmboxNetAddress).c_str(), &state->kmboxAddress.sin_addr) != 1) {
            closesocket(state->socket);
            WSACleanup();
            error = L"The KMBox Net address must be a valid IPv4 address.";
            return false;
        }
        state->kmboxDeviceCode = deviceCode;
        state->kmboxSequence = 1;
        KmboxPacketHeader connect{};
        connect.deviceCode = state->kmboxDeviceCode;
        connect.nonce = static_cast<std::uint32_t>(GetTickCount64());
        connect.sequence = state->kmboxSequence;
        connect.command = kKmboxConnectCommand;
        const int sent = sendto(state->socket, reinterpret_cast<const char*>(&connect), sizeof(connect), 0,
                                reinterpret_cast<const sockaddr*>(&state->kmboxAddress), sizeof(state->kmboxAddress));
        if (sent != sizeof(connect)) {
            closesocket(state->socket);
            WSACleanup();
            error = L"The KMBox Net adapter could not send its connection request.";
            return false;
        }
        fd_set readable{};
        FD_ZERO(&readable);
        FD_SET(state->socket, &readable);
        timeval timeout{0, 250000};
        const int selected = select(0, &readable, nullptr, nullptr, &timeout);
        // Some firmware appends data to the acknowledgment. Winsock rejects
        // the whole datagram if recvfrom is given just a header-sized buffer.
        std::vector<char> reply(65536);
        sockaddr_in peer{};
        int peerSize = sizeof(peer);
        const int received = selected > 0
            ? recvfrom(state->socket, reply.data(), static_cast<int>(reply.size()), 0,
                       reinterpret_cast<sockaddr*>(&peer), &peerSize)
            : SOCKET_ERROR;
        KmboxPacketHeader response{};
        if (received >= static_cast<int>(sizeof(response))) std::memcpy(&response, reply.data(), sizeof(response));
        if (received < static_cast<int>(sizeof(response)) || peer.sin_addr.s_addr != state->kmboxAddress.sin_addr.s_addr
            || peer.sin_port != state->kmboxAddress.sin_port
            || response.command != connect.command || response.sequence != connect.sequence) {
            closesocket(state->socket);
            WSACleanup();
            error = L"The KMBox Net device did not acknowledge its connection request.";
            return false;
        }
        m_impl = std::move(state);
        return true;
    }

    if (transport == kKmboxATransport) {
        const std::wstring libraryPath = trim(config.kmboxALibraryPath);
        if (libraryPath.empty()) {
            error = L"Choose the official KMBox A DLL before starting KMBox A output.";
            return false;
        }
        state->kmboxALibrary = LoadLibraryExW(libraryPath.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        if (!state->kmboxALibrary) {
            error = L"Windows could not load the selected KMBox A DLL (error " + std::to_wstring(GetLastError())
                + L"). Choose the full path to the x64 DLL and keep its dependencies alongside it.";
            return false;
        }
        state->kmboxAInit = reinterpret_cast<Impl::KmboxAInit>(resolveExport(state->kmboxALibrary, "KM_init", "_KM_init@8"));
        state->kmboxAMove = reinterpret_cast<Impl::KmboxAMove>(resolveExport(state->kmboxALibrary, "KM_move", "_KM_move@8"));
        if (!state->kmboxAInit || !state->kmboxAMove) {
            FreeLibrary(state->kmboxALibrary);
            error = L"The selected KMBox A DLL does not expose the official movement API.";
            return false;
        }
        if (state->kmboxAInit(std::clamp(config.kmboxAVendorId, 0, 65535), std::clamp(config.kmboxAProductId, 0, 65535)) != 0) {
            FreeLibrary(state->kmboxALibrary);
            error = L"The KMBox A device did not accept the selected vendor and product IDs.";
            return false;
        }
        m_impl = std::move(state);
        return true;
    }

    error = L"The selected hardware output is not implemented in this build.";
    return false;
}

bool HardwareMovementOutput::sendRelativeMovement(int x, int y, std::wstring& error) {
    error.clear();
    if (!m_impl) {
        error = L"The selected hardware movement adapter is not prepared.";
        return false;
    }
    if (m_impl->serial != INVALID_HANDLE_VALUE) {
        const auto send = [&](const auto& frame) {
            return writeExact(m_impl->writer, m_impl->serial, frame.data(),
                              static_cast<DWORD>(frame.size()), m_impl->serialBaud, error);
        };
        const bool accepted = m_impl->transport == kMakcuBinaryTransport
            ? send(makeMakcuBinaryMoveFrame(x, y))
            : send(m_impl->transport == kMakcuLegacyTransport
                ? makeMakcuLegacyMoveCommand(x, y) : makeVaporLockBridgeMoveCommand(x, y));
        if (!accepted) close();
        return accepted;
    }
    if (m_impl->transport == kKmboxNetTransport) {
        KmboxMovePacket packet{};
        packet.header.deviceCode = m_impl->kmboxDeviceCode;
        packet.header.nonce = static_cast<std::uint32_t>(GetTickCount64());
        packet.header.sequence = ++m_impl->kmboxSequence;
        packet.header.command = kKmboxMoveCommand;
        packet.mouse.x = clampI16(x);
        packet.mouse.y = clampI16(y);
        const int sent = sendto(m_impl->socket, reinterpret_cast<const char*>(&packet), sizeof(packet), 0,
                                reinterpret_cast<const sockaddr*>(&m_impl->kmboxAddress), sizeof(m_impl->kmboxAddress));
        if (sent != sizeof(packet)) {
            error = L"Windows could not send the KMBox Net datagram.";
            return false;
        }
        return true;
    }
    if (m_impl->transport == kKmboxATransport) {
        if (m_impl->kmboxAMove(clampI16(x), clampI16(y)) != 0) {
            error = L"The KMBox A device did not accept the movement command.";
            return false;
        }
        return true;
    }
    if (m_impl->transport == kVirtualMouseTransport) {
        if (!x && !y) {
            error.clear();
            return true;
        }
        if (m_impl->virtualMouse == INVALID_HANDLE_VALUE) {
            m_impl->virtualMouse = openVirtualMouse(error);
            if (m_impl->virtualMouse == INVALID_HANDLE_VALUE) return false;
        }
        const auto report = makeVirtualMouseMove(x, y);
        const auto reportSize = static_cast<DWORD>(report.size());
        // FakerInput can acknowledge the contained HID data without the
        // control envelope. No other partial completion is accepted.
        const DWORD failure = m_impl->writer.write(m_impl->virtualMouse, report.data(), reportSize,
            kVirtualMouseWriteTimeoutMs, reportSize - static_cast<DWORD>(kFakerInputEnvelopeSize));
        if (failure != ERROR_SUCCESS) {
            m_impl->releaseVirtualMouse();
            error = L"FakerInput could not complete relative movement (Windows error " + std::to_wstring(failure)
                + L"). VaporLock will reopen it on the next movement.";
            return false;
        }
        error.clear();
        return true;
    }
    error = L"The selected hardware movement adapter is not available.";
    return false;
}

bool HardwareMovementOutput::ready() const {
    return m_impl != nullptr;
}

void HardwareMovementOutput::close() noexcept {
    if (!m_impl) return;
    if (m_impl->serial != INVALID_HANDLE_VALUE) {
        PurgeComm(m_impl->serial, PURGE_TXABORT | PURGE_TXCLEAR);
        CloseHandle(m_impl->serial);
    }
    if (m_impl->socket != INVALID_SOCKET) closesocket(m_impl->socket);
    if (m_impl->winsockStarted) WSACleanup();
    if (m_impl->kmboxALibrary) FreeLibrary(m_impl->kmboxALibrary);
    m_impl->releaseVirtualMouse();
    m_impl.reset();
}

}  // namespace vaporlock::hardware
