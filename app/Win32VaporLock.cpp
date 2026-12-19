#include <windows.h>
#include <winsvc.h>
#include <commctrl.h>
#include <commdlg.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <shellscalingapi.h>
#include <shellapi.h>
#include <wincodec.h>
#include <wrl/client.h>

#include "app/DesktopTextureFrame.h"
#include "app/HardwareOutput.h"
#include "app/AbCurvesClient.h"
#include "app/CrosshairReference.h"
#include "app/BoundedWindowsWrite.h"
#include "app/AsyncTelemetry.h"
#include "app/SharedPreview.h"
#include "app/CaptureSettingParse.h"
#include "app/CaptureQualification.h"
#include "app/TrueCaptureGate.h"
#include "app/TrueCaptureWriter.h"
#include "app/ModelClassNames.h"
#include "app/CaptureFile.h"
#include "app/BgraTensorCopy.h"
#include "app/BgraTensorResize.h"
#include "app/InferenceCadence.h"
#include "app/PipelineTiming.h"
#include "app/PipelineScheduler.h"
#include "app/FrameRate.h"
#include "app/FreshFramePacing.h"
#include "app/CaptureRecovery.h"
#include "app/VideoInput.h"
#include "app/WindowCapture.h"
#include "app/WindowCaptureWorker.h"
#include "app/CapturePrivacy.h"
#include "app/MouseOutputHost.h"
#include "app/ControllerTrigger.h"
#include "app/KeyboardMousePad.h"
#include "app/CudaDevice.h"
#if VAPORLOCK_HAS_VL
#include "detection/vl/CustomerModel.h"
#include "detection/vl/ImageSession.h"
#endif

#if VAPORLOCK_HAS_ONNXRUNTIME
#define ORT_API_MANUAL_INIT
#include <onnxruntime_cxx_api.h>
#include "app/DmlSession.h"
#include "app/InferenceRuntime.h"
#if VAPORLOCK_HAS_DML
#include <dml_provider_factory.h>
#endif
#if VAPORLOCK_FORCE_DML
#include "app/DmlAdapter.h"
#include "app/DmlTextureInput.h"
#endif
#if VAPORLOCK_FORCE_TENSORRT_RTX
#include "app/TensorRtRtxRuntime.h"
#if VAPORLOCK_HAS_CUDA_PREPROCESS
#include "app/TrtTextureInput.h"
#endif
#endif
#if VAPORLOCK_HAS_CUDA_PREPROCESS
#include "detection/CudaPreprocess.h"
#endif
#endif

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cwctype>
#include <cctype>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <future>
#include <functional>
#include <deque>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <limits>
#include <locale>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <regex>
#include <sstream>
#include <string>
#include <string_view>
#include <tuple>
#include <thread>
#include <utility>
#include <vector>

namespace {

using AimClock = std::chrono::steady_clock;
using AimTime = AimClock::time_point;
constexpr double kLegacyResponseHz = 60.0;

double timeRetention(double retainedAt60Hz, double elapsed) {
    return std::pow(std::clamp(retainedAt60Hz, 0.0, 0.999), std::max(0.0, elapsed) * kLegacyResponseHz);
}

double legacyDurationMs(int frames, int explicitMs) {
    return explicitMs >= 0 ? explicitMs : std::max(0, frames) * 1000.0 / kLegacyResponseHz;
}

constexpr COLORREF kWindow = RGB(13, 18, 27);
constexpr COLORREF kSidebar = RGB(17, 25, 38);
constexpr COLORREF kPanel = RGB(23, 33, 48);
constexpr COLORREF kPanelRaised = RGB(29, 42, 60);
constexpr COLORREF kField = RGB(10, 15, 23);
constexpr COLORREF kText = RGB(237, 243, 250);
constexpr COLORREF kMuted = RGB(150, 170, 194);
constexpr COLORREF kAccent = RGB(54, 203, 171);
constexpr COLORREF kWarm = RGB(247, 184, 72);

enum ControlId {
    IdRun = 2001, IdStop, IdNavLive, IdNavDetection, IdNavCapture, IdNavTracking,
    IdNavSelection, IdNavOutput, IdNavOverlay, IdNavProfiles, IdNavDiagnostics,
    IdModelPath, IdBrowseModel, IdUnloadModel, IdConfidence, IdNmsIou, IdClassFilter,
    IdCaptureSource, IdCaptureFps, IdInferenceFps, IdFrameSkip, IdTrackIou, IdSmoothing,
    IdMaxMissed, IdPredictLost, IdStrategy, IdAcquireRadius, IdRetainRadius, IdSwitching,
    IdMovement, IdActivationMode, IdActivationKey, IdGain, IdMaxStep, IdDeadzone,
    IdOverlay, IdOverlayBoxes, IdOverlayLabels, IdOverlayConfidence, IdOverlayIds,
    IdOverlayMotion, IdProfileName, IdLoadProfile, IdSaveProfile, IdResetProfile,
    IdClearLog, IdCopyDiagnostics
};

enum class Page { Live, Detection, Capture, Tracking, Selection, Output, Overlay, Profiles, Diagnostics };

struct RectF {
    double x = 0.0, y = 0.0, w = 0.0, h = 0.0;
    [[nodiscard]] double cx() const { return x + w * 0.5; }
    [[nodiscard]] double cy() const { return y + h * 0.5; }
    [[nodiscard]] double area() const { return w * h; }
};

struct Detection {
    RectF box;
    double confidence = 0.0;
    int classId = 0;
    std::wstring label = L"object";
    // Instance-segmentation masks are intentionally stored at prototype
    // resolution. They are used only for debug rendering and never leave the
    // native process.
    std::vector<std::uint8_t> segmentationMask;
    int segmentationMaskWidth = 0;
    int segmentationMaskHeight = 0;
    std::vector<float> segmentationCoefficients;
    float segmentationScaleX = 1.0F;
    float segmentationScaleY = 1.0F;
    float segmentationPadX = 0.0F;
    float segmentationPadY = 0.0F;
    int segmentationInputWidth = 0;
    int segmentationInputHeight = 0;
};
#include "app/InferenceBenchmarkTrace.h"
struct Track {
    int id = 0;
    Detection detection;
    double vx = 0.0, vy = 0.0, ax = 0.0, ay = 0.0;
    int age = 1, missed = 0;
    bool selected = false;
    double stableAnchorX = 0.0, stableAnchorY = 0.0;
    bool hasStableAnchor = false;
    RectF observedBox{};
    bool hasObservation = false;
    bool identityCertain = true;
    double motionConfidence = 0.0;
    int motionSamples = 0;
    double motionEvidenceSeconds = 0.0;
    // Capture time of the last real observation, never refreshed by prediction.
    AimTime lastUpdate{};
};

enum class InferenceProvider { Cpu, Cuda, DirectMl, TensorRtRtx };

struct Transform {
    float scaleX = 1.0F;
    float scaleY = 1.0F;
    float padX = 0.0F;
    float padY = 0.0F;
};

struct CaptureRegion {
    int xOffset = 0;
    int yOffset = 0;
    int width = 640;
    int height = 640;
};

struct ClassPolicy {
    int priority = 0;
    int anchorMode = 0;
    double anchorX = 0.0, anchorY = 0.0;
};

bool parseClassPolicies(const std::wstring& value, std::map<int, ClassPolicy>& target) {
    std::wistringstream input(value);
    input.imbue(std::locale::classic());
    int count = 0;
    if (!(input >> count) || count < 0 || count > 128) return false;
    std::map<int, ClassPolicy> parsed;
    for (int i = 0; i < count; ++i) {
        int classId = 0;
        ClassPolicy rule;
        if (!(input >> classId >> rule.priority >> rule.anchorMode >> rule.anchorX >> rule.anchorY)
            || classId < 0 || classId > 1000000 || parsed.contains(classId)
            || rule.priority < -1000000 || rule.priority > 1000000
            || rule.anchorMode < 0 || rule.anchorMode > 3
            || !std::isfinite(rule.anchorX) || !std::isfinite(rule.anchorY)
            || std::abs(rule.anchorX) > 1 || std::abs(rule.anchorY) > 1) return false;
        parsed.emplace(classId, rule);
    }
    input >> std::ws;
    if (!input.eof()) return false;
    target = std::move(parsed);
    return true;
}

struct ExclusionZone { int x, y, width, height; };

bool parseExclusionZones(const std::wstring& value, std::vector<ExclusionZone>& target) {
    if (value.size() > 1024) return false;
    std::wistringstream input(value);
    int count;
    if (!(input >> count) || count < 0 || count > 16) return false;
    std::vector<ExclusionZone> parsed;
    for (int i = 0; i < count; ++i) {
        ExclusionZone z{};
        if (!(input >> z.x >> z.y >> z.width >> z.height)
            || z.x < 0 || z.y < 0 || z.x >= 1000000 || z.y >= 1000000
            || z.width < 1 || z.height < 1 || z.width > 1000000-z.x || z.height > 1000000-z.y) return false;
        parsed.push_back(z);
    }
    input >> std::ws;
    if (!input.eof()) return false;
    target = std::move(parsed); return true;
}

struct AppConfig {
    std::vector<ExclusionZone> exclusionZones;
    std::map<int, ClassPolicy> classPolicies;
    std::wstring profileName = L"Default";
    std::wstring modelPath;
    InferenceProvider provider = InferenceProvider::Cpu;
    std::wstring classFilter;
    double confidence = 0.55;
    bool modelConfidenceActive = false;
    double acquireConfidence = 0.0; // Zero follows the detector floor.
    double retainConfidence = 0.0;
    double iou = 0.45;
    bool nmsEnabled = true;
    bool nmsClassAgnostic = false;
    // 0 auto, 1 YOLO class scores, 2 YOLO objectness, 3 end-to-end xyxy.
    int modelOutputFormat = 0;
    int modelCoordinateUnits = 0; // 0: metadata/pixels, 1: pixels, 2: normalized
    int maxDetections = 300;
    bool letterbox = true;
    bool requireNativePixels = false;
    bool trtNativeGraph = false;
    bool gpuCapture = false; // User request, checked against live capabilities.
    bool captureTextureSnapshot = false; // Set only on the eligible worker request.
    // Monitor is one-based. Zero means the virtual desktop and uses the GDI
    // compatibility path; physical monitors use DXGI Desktop Duplication.
    int captureMonitor = 1;
    std::wstring videoDevice, videoFile;
    HWND captureWindow = nullptr;
    DWORD captureWindowPid = 0;
    std::vector<vaporlock::privacy::Mask> capturePrivacyMasks;
    bool videoFullFrame = true;
    bool hasVideoSource() const { return captureWindow || !videoDevice.empty() || !videoFile.empty(); }
    CaptureRegion captureRegion{};
    int captureFps = vaporlock::pipeline::kSourceCaptureRate;
    int inferenceFps = 30;
    int frameSkip = 0;
    int ortIntraOpThreads = 0;
    int inferenceDevice = -1;
    std::wstring cpuSets;
    int ortInterOpThreads = 0;
    bool cudaGraphReplay = true;
    bool cudaPreprocess = true;
    double matchIou = 0.30;
    int maxMissed = 18;
    int trackRetentionMs = -1;
    double smoothing = 0.35;
    double boxSmoothing = 0.25;
    // A dedicated anchor filter prevents detection-box micro-jitter from
    // becoming movement output. It is independent from box smoothing so the
    // preview can remain informative without destabilizing the lock.
    double anchorSmoothing = 0.65;
    double anchorSettleRadius = 2.0;
    bool predictLost = true;
    int predictionLeadMs = 50;
    int predictionLimitMs = 500;
    double predictionMaxSpeed = 2000.0;
    double predictionMaxAcceleration = 12000.0;
    double predictionMaxDistance = 80.0;
    double predictionNoiseFloor = 1.0;
    int acquisitionRadius = 420;
    int nearRadius = 180;
    int snapRadius = 48;
    int retentionRadius = 540;
    // Zero is circular; one is rectangular/square distance.
    int fovShape = 0;
    double switchingThreshold = 0.18;
    int lockPersistenceMs = 900;
    int lostTargetTimeoutFrames = 12;
    int minimumTrackAge = 2;
    bool snapBypassesConfirmation = false;
    int nearCandidateWaitMs = 150;
    int lostTargetTimeoutMs = -1;
    int anchorMode = 0;
    double anchorOffsetX = 0.0;
    double anchorOffsetY = 0.0;
    // Optional class IDs that receive a tie-breaking preference during
    // acquisition. An empty watchlist preserves normal policy behavior.
    std::wstring watchlist;
    bool occlusionHandling = true;
    int occlusionGraceFrames = 12;
    int occlusionGraceMs = -1;
    int occlusionReacquireRadius = 180;
    int strategy = 0;
    // Session-level safety boundary. This is deliberately not a profile
    // setting: when present, no runtime update may enable an output path.
    bool observeOnly = false;
    bool movementEnabled = false;
    int activationMode = 0;
    int activationKey = 0;
    int quickReleaseKey = VK_XBUTTON2;
    // Keyboard, controller, or either input can authorize movement output.
    int activationSource = 0;
    // Zero chooses the first connected XInput controller; one through four
    // choose a specific player slot.
    int controllerSlot = 0;
    int controllerBinding = 15;
    int controllerTriggerPress = 30, controllerTriggerRelease = 30;
    bool manualTargetLockEnabled = false;
    int manualLockSource = 0;
    std::wstring manualLockKey = L"middle";
    int manualLockControllerBinding = 4;
    // A per-session, GUI-created auto-reset event used by global
    // shortcuts. It carries no capture, model, or user data.
    std::wstring manualLockEvent;
    double movementGain = 0.18;
    double assistanceX = 1.0;
    double assistanceY = 1.0;
    int maxStep = 24;
    int deadzone = 8;
    double movementSmoothing = 0.35;
    int outputRate = 120;
    int outputMaxObservationAgeMs = 150;
    // Relative-input units per capture pixel. Controller output interprets
    // these as virtual units before normalization to a stick deflection.
    double inputUnitsPerPixelX = 1.0;
    double inputUnitsPerPixelY = 1.0;
    double maxSpeed = 1440.0;
    // 0 capture center, 1 configured crosshair offset from capture center.
    bool crosshairEnabled = false;
    vaporlock::crosshair::Template crosshairTemplate;
    vaporlock::crosshair::Reference frameReference;
    int aimReference = 0;
    double aimReferenceX = 0.0, aimReferenceY = 0.0;
    // Named compensation presets describe observed image drift. Native output
    // always applies the inverse. 0 preset, 1 automatic, 2 combined.
    bool motionCompensationEnabled = false;
    // 0 hold, 1 one-shot click, 2 constant, 3 automatic gate.
    int motionCompensationActivationMode = 0;
    std::wstring motionCompensationActivationKey = L"left";
    int motionCompensationMode = 0;
    double motionCompensationVertical = 0.0;
    double motionCompensationHorizontal = 0.0;
    double motionCompensationStrength = 1.0;
    int motionCompensationAutoMinTracks = 3;
    double motionCompensationAutoConsensus = 24.0;
    double motionCompensationAutoSmoothing = 0.75;
    double motionCompensationAutoMaxRate = 240.0;
    // Snap-radius event action. It follows aim activation by default,
    // including both hold and toggle activation modes.
    bool eventActionEnabled = false;
    bool eventActionRequiresActivation = true;
    // Zero is a repeated click, one holds the configured button while valid.
    int eventActionMode = 0;
    // Zero left, one right, two middle.
    int eventActionButton = 0;
    int eventActionCooldownMs = 1000;
    // Mouse output is the portable default. The virtual Xbox route creates a
    // distinct device and never writes to a customer's physical controller.
    int outputTransport = vaporlock::hardware::kMouseTransport;
    std::wstring mouseHostToken;
    DWORD mouseHostPid = 0;
    // The primary-slot bridge mirrors a physical controller into Vapor Lock's
    // virtual controller after the user deliberately gives that virtual device
    // XInput slot 0. It is opt-in because slot order is controlled by Windows.
    // Zero is a separate device, one mirrors a pad, two converts mouse and keyboard.
    int virtualControllerMode = 0;
    vaporlock::kbm::Options keyboardMouse;
    DWORD controlCenterPid = 0;
    int controllerOutputStick = 1;
    double controllerOutputStrength = 1.0;
    double controllerOutputDeadzone = 0.0;
    bool virtualControllerManualPriority = true;
    // The optional Xbox One/Series bridge is hosted in a small elevated local
    // companion. The native engine only receives a random per-session pipe
    // name and never needs a controller-driver dependency itself.
    std::wstring controllerHostPipe;
    int controllerHostVirtualSlot = -1;
    // Hardware transports are deliberately movement-only. Device connection
    // details stay local to the profile and are never emitted as telemetry.
    std::wstring hardwareSerialPort;
    int hardwareSerialBaud = 115200;
    std::wstring kmboxNetAddress;
    int kmboxNetPort = 0;
    std::wstring kmboxNetDeviceCode;
    std::wstring kmboxALibraryPath;
    int kmboxAVendorId = 0x6688;
    int kmboxAProductId = 0x2021;
    bool invertX = false;
    bool invertY = false;
    int responseCurve = 0;
    std::wstring abcurvesWorker;
    bool overlayEnabled = true;
    bool overlayBoxes = true;
    bool overlayLabels = true;
    bool overlayConfidence = true;
    bool overlayIds = true;
    bool overlayMotion = true;
    bool overlayFov = true;
    // Instance masks are debug visualizations. Reconstructing many on each
    // inference can delay an otherwise stable output path, so opt in and cap
    // the default to one visible instance.
    bool overlaySegmentationMasks = false;
    int segmentationMaskLimit = 1;
    double segmentationMaskThreshold = 0.50;
    bool overlayMetadata = false;
    // Echoed display fence; never grants movement authority.
    std::uint64_t visualEpoch = 0;
    bool previewEnabled = false;
    int previewFps = 5;
    int previewQuality = 80;
    bool previewLossless = false;
    bool datasetEnabled = false;
    bool trueCaptureEnabled = true;
    std::filesystem::path trueCaptureRoot;
    vaporlock::collection::SampleSize datasetCaptureSize{};
    AimTime datasetSampleNotBefore{};
    vaporlock::collection::SampleRequest captureSampleRequest() const {
        return datasetEnabled ? vaporlock::collection::SampleRequest{datasetCaptureSize, datasetSampleNotBefore}
                              : vaporlock::collection::SampleRequest{};
    }
    bool datasetCaptureConfidenceEnabled = false;
    bool requiresDatasetQualification() const { return datasetEnabled && datasetCaptureConfidenceEnabled; }
    std::wstring datasetDirectory;
    double datasetMinConfidence = 0.50;
    int datasetIntervalMs = 1000;
    int datasetMaxImages = 0;
    int datasetMaxMiB = 0;
    bool datasetCaptureRequiresActivation = true;
    int datasetJpegQuality = 92;
};

struct ModelOutputLayout { bool endToEnd = false; bool objectness = false; };

float modelOutputValue(const float* values, int rows, int columns, bool transposed, int row, int column) {
    return transposed ? values[static_cast<std::size_t>(column) * rows + row]
                      : values[static_cast<std::size_t>(row) * columns + column];
}

// A six-column tensor is ambiguous: raw YOLO can expose two class scores,
// while end-to-end Ultralytics exports use xyxy, confidence, class ID. Only
// declare it end-to-end when its non-empty rows actually look like final boxes.
bool looksLikeEndToEndOutput(const float* values, int rows, int columns, bool transposed, int classCount) {
    if (!values || rows <= 0 || columns != 6 || transposed) return false;
    const int sampleCount = std::min(rows, 1024);
    int scoredRows = 0;
    int validBoxRows = 0;
    for (int row = 0; row < sampleCount; ++row) {
        const float score = modelOutputValue(values, rows, columns, transposed, row, 4);
        if (!std::isfinite(score) || score <= 0.001F || score > 1.0001F) continue;
        ++scoredRows;
        const float x1 = modelOutputValue(values, rows, columns, transposed, row, 0);
        const float y1 = modelOutputValue(values, rows, columns, transposed, row, 1);
        const float x2 = modelOutputValue(values, rows, columns, transposed, row, 2);
        const float y2 = modelOutputValue(values, rows, columns, transposed, row, 3);
        const float rawClassId = modelOutputValue(values, rows, columns, transposed, row, 5);
        if (!std::isfinite(rawClassId) || rawClassId < 0.0F || rawClassId >= 4096.0F) continue;
        const int classId = static_cast<int>(std::lround(rawClassId));
        const bool validClass = std::isfinite(rawClassId)
                                && std::abs(rawClassId - static_cast<float>(classId)) < 0.001F
                                && classId >= 0
                                && (classCount > 0 ? classId < classCount : classId < 4096);
        if (validClass && std::isfinite(x1) && std::isfinite(y1) && std::isfinite(x2) && std::isfinite(y2)
            && x2 > x1 && y2 > y1) {
            ++validBoxRows;
        }
    }
    return scoredRows > 0 && validBoxRows * 100 >= scoredRows * 85;
}

ModelOutputLayout resolveModelOutputLayout(int columns, int classCount, int configuredFormat) {
    if (configuredFormat == 3) return {true, false};
    if (configuredFormat == 2) return {false, true};
    if (configuredFormat == 1) return {false, false};
    if (classCount > 0 && columns == classCount + 4) return {false, false};
    if (classCount > 0 && columns == classCount + 5) return {false, true};
    // Do not guess that every six-column tensor is final xyxy output. The
    // runtime probe above can prove that case from output values instead.
    return {false, columns >= 85};
}

bool modelOutputTransposed(int64_t first, int64_t second, int classCount, int maskChannels, int format, bool endToEnd) {
    if (format == 3 || (format == 0 && endToEnd)) return false;
    const auto isFeatureCount = [&](int64_t dimension) {
        if (classCount <= 0) return false;
        return (format != 2 && dimension == 4LL + classCount + maskChannels)
            || (format != 1 && dimension == 5LL + classCount + maskChannels);
    };
    const bool firstFeatures = isFeatureCount(first), secondFeatures = isFeatureCount(second);
    if (firstFeatures != secondFeatures) return firstFeatures;
    // Final boxes may contain just one row. Only use the smaller-axis fallback
    // when both dimensions could actually contain raw detection features.
    return first >= 5 && first < second && second != 6 + maskChannels;
}

void applySessionSafety(AppConfig& config) {
    if (!config.observeOnly) return;
    config.movementEnabled = false;
    config.motionCompensationEnabled = false;
    config.eventActionEnabled = false;
    // Observing must not initialize an adapter, driver, serial device,
    // network endpoint, or virtual controller merely because the profile
    // selected one for a future Control session.
    config.outputTransport = vaporlock::hardware::kMouseTransport;
    config.mouseHostToken.clear();
    config.mouseHostPid = 0;
    config.controllerHostPipe.clear();
    config.controllerHostVirtualSlot = -1;
}

struct ScopedWinHandle {
    HANDLE value = nullptr;
    ~ScopedWinHandle() {
        if (value) CloseHandle(value);
    }
};

struct RuntimeStats {
    double fps = 0.0, captureMs = 0.0, detectMs = 0.0, trackMs = 0.0;
    int detections = 0, tracks = 0;
    bool outputActive = false, inferenceRan = false;
};

double boxIou(const RectF& a, const RectF& b) {
    const double left = std::max(a.x, b.x), top = std::max(a.y, b.y);
    const double right = std::min(a.x + a.w, b.x + b.w), bottom = std::min(a.y + a.h, b.y + b.h);
    const double overlap = std::max(0.0, right - left) * std::max(0.0, bottom - top);
    const double total = a.area() + b.area() - overlap;
    return total > 0.0 ? overlap / total : 0.0;
}

double distanceTo(double ax, double ay, double bx, double by) { return std::hypot(ax - bx, ay - by); }

std::wstring executableDirectory() {
    wchar_t path[MAX_PATH]{};
    GetModuleFileNameW(nullptr, path, MAX_PATH);
    return std::filesystem::path(path).parent_path().wstring();
}

std::filesystem::path defaultDatasetRoot() {
    // Portable releases intentionally keep datasets beside their other
    // release assets. The CPU/CUDA binary is in engine and the DirectML
    // binary is in engine/dml, so walk upward until that shared folder is
    // found.
    auto directory = std::filesystem::path(executableDirectory());
    for (int level = 0; level < 3; ++level) {
        const auto candidate = directory / L"datasets";
        if (std::filesystem::is_directory(candidate)) return candidate;
        if (!directory.has_parent_path()) break;
        directory = directory.parent_path();
    }
    return std::filesystem::path(executableDirectory()).parent_path() / L"datasets";
}

std::wstring readFile(const std::wstring& path) {
    std::wifstream stream(path);
    std::wstringstream value;
    value << stream.rdbuf();
    return value.str();
}

std::wstring jsonObject(const std::wstring& text, const std::wstring& key) {
    const auto keyAt = text.find(L"\"" + key + L"\"");
    if (keyAt == std::wstring::npos) return {};
    const auto open = text.find(L'{', keyAt);
    if (open == std::wstring::npos) return {};
    int depth = 0;
    for (std::size_t i = open; i < text.size(); ++i) {
        if (text[i] == L'{') ++depth;
        if (text[i] == L'}' && --depth == 0) return text.substr(open, i - open + 1);
    }
    return {};
}

std::wstring jsonString(const std::wstring& text, const std::wstring& key, const std::wstring& fallback = L"") {
    const auto keyAt = text.find(L"\"" + key + L"\"");
    if (keyAt == std::wstring::npos) return fallback;
    const auto colon = text.find(L':', keyAt);
    if (colon == std::wstring::npos) return fallback;
    const auto open = text.find_first_not_of(L" \t\r\n", colon + 1);
    if (open == std::wstring::npos || text[open] != L'\"') return fallback;
    const auto close = text.find(L'\"', open + 1);
    return close == std::wstring::npos ? fallback : text.substr(open + 1, close - open - 1);
}

double jsonNumber(const std::wstring& text, const std::wstring& key, double fallback) {
    const auto keyAt = text.find(L"\"" + key + L"\"");
    if (keyAt == std::wstring::npos) return fallback;
    const auto colon = text.find(L':', keyAt);
    const auto start = colon == std::wstring::npos ? std::wstring::npos : text.find_first_of(L"-0123456789", colon);
    if (start == std::wstring::npos) return fallback;
    wchar_t* end = nullptr;
    const double result = wcstod(text.c_str() + start, &end);
    return end == text.c_str() + start ? fallback : result;
}

bool jsonBool(const std::wstring& text, const std::wstring& key, bool fallback) {
    const auto keyAt = text.find(L"\"" + key + L"\"");
    if (keyAt == std::wstring::npos) return fallback;
    const auto colon = text.find(L':', keyAt);
    if (colon == std::wstring::npos) return fallback;
    const auto value = text.substr(colon + 1, 8);
    if (value.find(L"true") != std::wstring::npos) return true;
    if (value.find(L"false") != std::wstring::npos) return false;
    return fallback;
}

std::wstring jsonEscape(const std::wstring& value) {
    std::wstring escaped;
    for (wchar_t character : value) {
        if (character == L'\\' || character == L'\"') escaped.push_back(L'\\');
        escaped.push_back(character);
    }
    return escaped;
}

std::wstring strategyName(int strategy) {
    static const std::array<const wchar_t*, 5> names{L"Closest to center", L"Highest confidence", L"Largest object", L"Smallest object", L"Lowest movement"};
    return names[std::clamp(strategy, 0, 4)];
}

std::wstring strategyJsonName(int strategy) {
    static const std::array<const wchar_t*, 5> names{L"center", L"confidence", L"largest", L"smallest", L"movement"};
    return names[std::clamp(strategy, 0, 4)];
}

int strategyFromName(const std::wstring& value) {
    if (value == L"confidence") return 1;
    if (value == L"largest") return 2;
    if (value == L"smallest") return 3;
    if (value == L"movement") return 4;
    return 0;
}

struct DetectionClassFilter {
    bool unrestricted = true;
    std::vector<int> classes;

    bool accepts(int classId) const {
        return unrestricted || std::binary_search(classes.begin(), classes.end(), classId);
    }
};

DetectionClassFilter parseDetectionClassFilter(const std::wstring& filter) {
    DetectionClassFilter rule;
    if (filter.empty()) return rule;
    rule.unrestricted = false;
    std::wstringstream items(filter);
    std::wstring item;
    while (std::getline(items, item, L',')) {
        const auto first = item.find_first_not_of(L" \t");
        if (first == std::wstring::npos) continue;
        const auto last = item.find_last_not_of(L" \t");
        item = item.substr(first, last - first + 1);
        wchar_t* end = nullptr;
        errno = 0;
        const long value = std::wcstol(item.c_str(), &end, 10);
        if (errno != ERANGE && end == item.c_str() + item.size())
            rule.classes.push_back(static_cast<int>(value));
    }
    std::sort(rule.classes.begin(), rule.classes.end());
    return rule;
}

bool classAllowed(const std::wstring& filter, int classId) {
    return parseDetectionClassFilter(filter).accepts(classId);
}

bool classListed(const std::wstring& list, int classId) {
    if (list.empty()) return false;
    std::wistringstream input(list);
    input.imbue(std::locale::classic());
    std::wstring token;
    while (std::getline(input, token, L',')) {
        try {
            std::size_t consumed = 0;
            const int value = std::stoi(token, &consumed);
            if (consumed == token.size() && value == classId) return true;
        } catch (...) {
            // Invalid watchlist entries are ignored; the remaining entries
            // continue to work and the GUI validates ordinary input.
        }
    }
    return false;
}

std::wstring narrowToWide(const std::string& text) {
    if (text.empty()) return {};
    const int size = MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    std::wstring result(size, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), result.data(), size);
    return result;
}

std::string wideToUtf8(const std::wstring& text) {
    if (text.empty()) return {};
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
    std::string result(size, '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), result.data(), size, nullptr, nullptr);
    return result;
}

#if VAPORLOCK_HAS_ONNXRUNTIME
struct OrtRuntimeState {
    HMODULE module = nullptr;
    std::wstring error;
    std::once_flag initialized;
};

OrtRuntimeState& ortRuntimeState() {
    static OrtRuntimeState state;
    return state;
}

std::wstring windowsErrorMessage(DWORD code) {
    wchar_t* buffer = nullptr;
    const DWORD length = FormatMessageW(
        FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
        nullptr, code, 0, reinterpret_cast<wchar_t*>(&buffer), 0, nullptr);
    std::wstring message = length && buffer ? std::wstring(buffer, length) : L"Windows error " + std::to_wstring(code);
    if (buffer) LocalFree(buffer);
    while (!message.empty() && (message.back() == L'\r' || message.back() == L'\n' || message.back() == L' ')) message.pop_back();
    return message;
}

bool initializeOrtRuntime(std::wstring& error) {
    auto& state = ortRuntimeState();
    std::call_once(state.initialized, [&state] {
        std::vector<wchar_t> executablePath(32768);
        const DWORD length = GetModuleFileNameW(nullptr, executablePath.data(), static_cast<DWORD>(executablePath.size()));
        if (length == 0 || length >= executablePath.size()) {
            state.error = L"Vapor Lock could not locate its native engine directory.";
            return;
        }
        const auto runtimePath = std::filesystem::path(std::wstring(executablePath.data(), length)).parent_path() / L"onnxruntime.dll";
        if (!std::filesystem::is_regular_file(runtimePath)) {
            state.error = L"The private ONNX Runtime is missing beside the native engine: " + runtimePath.wstring();
            return;
        }
        state.module = LoadLibraryExW(
            runtimePath.c_str(), nullptr,
            LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (!state.module) {
            state.error = L"Vapor Lock could not load its private ONNX Runtime: " + windowsErrorMessage(GetLastError());
            return;
        }
        using GetApiBaseFunction = const OrtApiBase* (ORT_API_CALL*)();
        const auto getApiBase = reinterpret_cast<GetApiBaseFunction>(GetProcAddress(state.module, "OrtGetApiBase"));
        if (!getApiBase) {
            state.error = L"The private ONNX Runtime does not expose OrtGetApiBase.";
            FreeLibrary(state.module);
            state.module = nullptr;
            return;
        }
        const OrtApiBase* apiBase = getApiBase();
        const OrtApi* api = apiBase ? apiBase->GetApi(ORT_API_VERSION) : nullptr;
        if (!api) {
            state.error = L"The private ONNX Runtime is incompatible with this Vapor Lock engine.";
            FreeLibrary(state.module);
            state.module = nullptr;
            return;
        }
        Ort::InitApi(api);
    });
    if (!state.module) {
        error = state.error.empty() ? L"The private ONNX Runtime could not be initialized." : state.error;
        return false;
    }
    return true;
}
#endif

std::string base64Encode(const std::vector<unsigned char>& bytes) {
    static constexpr char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string encoded;
    encoded.reserve((bytes.size() + 2U) / 3U * 4U);
    for (std::size_t index = 0; index < bytes.size(); index += 3U) {
        const unsigned value = static_cast<unsigned>(bytes[index]) << 16U |
            (index + 1U < bytes.size() ? static_cast<unsigned>(bytes[index + 1U]) << 8U : 0U) |
            (index + 2U < bytes.size() ? static_cast<unsigned>(bytes[index + 2U]) : 0U);
        encoded.push_back(alphabet[(value >> 18U) & 63U]);
        encoded.push_back(alphabet[(value >> 12U) & 63U]);
        encoded.push_back(index + 1U < bytes.size() ? alphabet[(value >> 6U) & 63U] : '=');
        encoded.push_back(index + 2U < bytes.size() ? alphabet[value & 63U] : '=');
    }
    return encoded;
}

bool encodeJpeg(int width, int height, const std::vector<unsigned char>& bgra, int quality, std::vector<unsigned char>& encoded) {
    if (width <= 0 || height <= 0 || bgra.size() != static_cast<std::size_t>(width) * height * 4U) return false;
    Microsoft::WRL::ComPtr<IWICImagingFactory> factory;
    if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(factory.GetAddressOf())))) return false;
    Microsoft::WRL::ComPtr<IWICBitmap> bitmap;
    if (FAILED(factory->CreateBitmapFromMemory(width, height, GUID_WICPixelFormat32bppBGRA, width * 4,
                                                static_cast<UINT>(bgra.size()), const_cast<BYTE*>(bgra.data()), bitmap.GetAddressOf()))) return false;
    Microsoft::WRL::ComPtr<IStream> stream;
    if (FAILED(CreateStreamOnHGlobal(nullptr, TRUE, stream.GetAddressOf()))) return false;
    Microsoft::WRL::ComPtr<IWICBitmapEncoder> encoder;
    if (FAILED(factory->CreateEncoder(GUID_ContainerFormatJpeg, nullptr, encoder.GetAddressOf())) ||
        FAILED(encoder->Initialize(stream.Get(), WICBitmapEncoderNoCache))) return false;
    Microsoft::WRL::ComPtr<IWICBitmapFrameEncode> frame;
    Microsoft::WRL::ComPtr<IPropertyBag2> properties;
    if (FAILED(encoder->CreateNewFrame(frame.GetAddressOf(), properties.GetAddressOf()))) return false;
    PROPBAG2 option{};
    option.pstrName = const_cast<LPOLESTR>(L"ImageQuality");
    VARIANT value;
    VariantInit(&value);
    value.vt = VT_R4;
    value.fltVal = static_cast<float>(std::clamp(quality, 1, 100)) / 100.0F;
    if (FAILED(properties->Write(1, &option, &value)) || FAILED(frame->Initialize(properties.Get())) ||
        FAILED(frame->WriteSource(bitmap.Get(), nullptr)) || FAILED(frame->Commit()) || FAILED(encoder->Commit())) return false;
    HGLOBAL global = nullptr;
    if (FAILED(GetHGlobalFromStream(stream.Get(), &global)) || !global) return false;
    const auto size = GlobalSize(global);
    const auto* data = static_cast<const unsigned char*>(GlobalLock(global));
    if (!data || size == 0) return false;
    encoded.assign(data, data + size);
    GlobalUnlock(global);
    return true;
}

bool encodePreviewPng(int width, int height, const std::vector<unsigned char>& bgra, std::vector<unsigned char>& encoded) {
    Microsoft::WRL::ComPtr<IWICImagingFactory> factory;
    if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(factory.GetAddressOf())))) return false;
    Microsoft::WRL::ComPtr<IWICBitmap> bitmap;
    // Desktop alpha is undefined. Treat the fourth byte as padding to preserve opaque RGB.
    if (FAILED(factory->CreateBitmapFromMemory(width, height, GUID_WICPixelFormat32bppBGR, width * 4,
                                               static_cast<UINT>(bgra.size()), const_cast<BYTE*>(bgra.data()), bitmap.GetAddressOf()))) return false;
    Microsoft::WRL::ComPtr<IWICFormatConverter> rgb;
    if (FAILED(factory->CreateFormatConverter(rgb.GetAddressOf()))
        || FAILED(rgb->Initialize(bitmap.Get(), GUID_WICPixelFormat24bppBGR, WICBitmapDitherTypeNone, nullptr, 0.0, WICBitmapPaletteTypeCustom))) return false;
    Microsoft::WRL::ComPtr<IStream> stream;
    if (FAILED(CreateStreamOnHGlobal(nullptr, TRUE, stream.GetAddressOf()))) return false;
    Microsoft::WRL::ComPtr<IWICBitmapEncoder> encoder;
    if (FAILED(factory->CreateEncoder(GUID_ContainerFormatPng, nullptr, encoder.GetAddressOf()))
        || FAILED(encoder->Initialize(stream.Get(), WICBitmapEncoderNoCache))) return false;
    Microsoft::WRL::ComPtr<IWICBitmapFrameEncode> frame;
    WICPixelFormatGUID format = GUID_WICPixelFormat24bppBGR;
    if (FAILED(encoder->CreateNewFrame(frame.GetAddressOf(), nullptr))
        || FAILED(frame->Initialize(nullptr)) || FAILED(frame->SetSize(width, height))
        || FAILED(frame->SetPixelFormat(&format)) || !IsEqualGUID(format, GUID_WICPixelFormat24bppBGR)
        || FAILED(frame->WriteSource(rgb.Get(), nullptr)) || FAILED(frame->Commit()) || FAILED(encoder->Commit())) return false;
    STATSTG stats{};
    if (FAILED(stream->Stat(&stats, STATFLAG_NONAME)) || stats.cbSize.QuadPart == 0
        || stats.cbSize.QuadPart > vaporlock::io::AsyncTelemetry::maxLineBytes) return false;
    encoded.resize(static_cast<std::size_t>(stats.cbSize.QuadPart));
    ULONG bytesRead = 0;
    return SUCCEEDED(stream->Seek({}, STREAM_SEEK_SET, nullptr))
        && SUCCEEDED(stream->Read(encoded.data(), static_cast<ULONG>(encoded.size()), &bytesRead))
        && bytesRead == encoded.size();
}

void drawLine(std::vector<unsigned char>& bgra, int width, int height, int x0, int y0, int x1, int y1, const std::array<unsigned char, 3>& color) {
    if (width <= 0 || height <= 0 || bgra.size() != static_cast<std::size_t>(width) * height * 4U
        || std::max(x0, x1) < 0 || std::min(x0, x1) >= width
        || std::max(y0, y1) < 0 || std::min(y0, y1) >= height) return;
    const auto dx = std::abs(static_cast<std::int64_t>(x1) - x0);
    const auto dy = std::abs(static_cast<std::int64_t>(y1) - y0);
    const int sx = x0 < x1 ? 1 : -1, sy = y0 < y1 ? 1 : -1;
    const bool horizontal = dx >= dy;
    const auto major = horizontal ? dx : dy, minor = horizontal ? dy : dx;
    const auto origin = static_cast<std::int64_t>(horizontal ? x0 : y0);
    const auto extent = static_cast<std::int64_t>(horizontal ? width : height);
    const int direction = horizontal ? sx : sy;
    const auto first = std::max<std::int64_t>(0, direction > 0 ? -origin : origin - extent + 1);
    const auto last = std::min(major, direction > 0 ? extent - 1 - origin : origin);
    // Jump to the visible major-axis interval, preserving Bresenham's original
    // rounding phase. Work is bounded by the viewport, not off-screen distance.
    for (auto step = first; step <= last; ++step) {
        const auto offset = major ? static_cast<std::int64_t>(
            (static_cast<std::uint64_t>(minor) * step + major / 2) / major) : 0;
        const auto x = static_cast<std::int64_t>(x0) + sx * (horizontal ? step : offset);
        const auto y = static_cast<std::int64_t>(y0) + sy * (horizontal ? offset : step);
        if (x < 0 || y < 0 || x >= width || y >= height) continue;
        const auto index = (static_cast<std::size_t>(y) * width + x) * 4U;
        bgra[index] = color[2]; bgra[index + 1U] = color[1]; bgra[index + 2U] = color[0];
    }
}

void drawRectangle(std::vector<unsigned char>& bgra, int width, int height, const RectF& box, const std::array<unsigned char, 3>& color) {
    const int left = static_cast<int>(std::floor(box.x));
    const int top = static_cast<int>(std::floor(box.y));
    const int right = static_cast<int>(std::ceil(box.x + box.w));
    const int bottom = static_cast<int>(std::ceil(box.y + box.h));
    for (int thickness = 0; thickness < 2; ++thickness) {
        drawLine(bgra, width, height, left - thickness, top - thickness, right + thickness, top - thickness, color);
        drawLine(bgra, width, height, right + thickness, top - thickness, right + thickness, bottom + thickness, color);
        drawLine(bgra, width, height, right + thickness, bottom + thickness, left - thickness, bottom + thickness, color);
        drawLine(bgra, width, height, left - thickness, bottom + thickness, left - thickness, top - thickness, color);
    }
}

void drawFovGuide(std::vector<unsigned char>& bgra, int width, int height, int radius, bool rectangle,
                  const std::array<unsigned char, 3>& color, double offsetX = 0, double offsetY = 0) {
    if (radius <= 0) return;
    const int centerX = static_cast<int>(std::lround(width * 0.5 + offsetX));
    const int centerY = static_cast<int>(std::lround(height * 0.5 + offsetY));
    if (rectangle) {
        drawRectangle(bgra, width, height,
                      {static_cast<double>(centerX - radius), static_cast<double>(centerY - radius),
                       static_cast<double>(radius * 2), static_cast<double>(radius * 2)}, color);
        return;
    }
    constexpr int segments = 128;
    constexpr double tau = 6.28318530717958647692;
    int previousX = centerX + radius, previousY = centerY;
    for (int index = 1; index <= segments; ++index) {
        const double angle = tau * index / segments;
        const int x = static_cast<int>(std::lround(centerX + std::cos(angle) * radius));
        const int y = static_cast<int>(std::lround(centerY + std::sin(angle) * radius));
        drawLine(bgra, width, height, previousX, previousY, x, y, color);
        previousX = x;
        previousY = y;
    }
}

std::pair<double, double> rawTargetAnchorForBox(const Track& track, const AppConfig& config, const RectF& box) {
    double x = box.cx();
    double y = box.cy();
    const auto rule = config.classPolicies.find(track.detection.classId);
    const int mode = rule == config.classPolicies.end() ? config.anchorMode : rule->second.anchorMode;
    const double offsetX = rule == config.classPolicies.end() ? config.anchorOffsetX : rule->second.anchorX;
    const double offsetY = rule == config.classPolicies.end() ? config.anchorOffsetY : rule->second.anchorY;
    if (mode == 1) y = box.y;
    else if (mode == 2) y = box.y + box.h;
    else if (mode == 3) y = box.y + box.h * 0.25;
    x += box.w * std::clamp(offsetX, -1.0, 1.0);
    y += box.h * std::clamp(offsetY, -1.0, 1.0);
    return {x, y};
}

std::pair<double, double> rawTargetAnchor(const Track& track, const AppConfig& config, bool observation = false) {
    const auto& box = observation && track.hasObservation && track.hasStableAnchor ? track.observedBox : track.detection.box;
    return rawTargetAnchorForBox(track,config,box);
}

std::pair<double, double> targetAnchor(const Track& track, const AppConfig& config) {
    if (track.hasStableAnchor) return {track.stableAnchorX, track.stableAnchorY};
    return rawTargetAnchor(track, config);
}

bool pointExcluded(double x, double y, const AppConfig& config, int width=1000000, int height=1000000) {
    if (width <= 0 || height <= 0 || x < 0 || y < 0 || x > width-1 || y > height-1) return false;
    for (const auto& z : config.exclusionZones)
        if (x >= z.x && x <= std::min(z.x+z.width-1,width-1)
            && y >= z.y && y <= std::min(z.y+z.height-1,height-1)) return true;
    return false;
}

bool targetExcluded(const Track& track, const AppConfig& config, int width=1000000, int height=1000000) {
    if (config.exclusionZones.empty()) return false;
    const auto [x,y] = targetAnchor(track,config);
    // Observation geometry remains authoritative even during anchor smoothing.
    const auto [ox,oy] = rawTargetAnchorForBox(track,config,track.hasObservation ? track.observedBox : track.detection.box);
    return pointExcluded(x,y,config,width,height) || pointExcluded(ox,oy,config,width,height);
}

void updateStableAnchor(Track& track, const AppConfig& config, double elapsed = 1.0 / kLegacyResponseHz) {
    const auto [rawX, rawY] = rawTargetAnchor(track, config, true);
    if (!track.hasStableAnchor) {
        track.stableAnchorX = rawX;
        track.stableAnchorY = rawY;
        track.hasStableAnchor = true;
        return;
    }
    const double retained = timeRetention(std::clamp(config.anchorSmoothing, 0.0, 0.98), elapsed);
    track.stableAnchorX = track.stableAnchorX * retained + rawX * (1.0 - retained);
    track.stableAnchorY = track.stableAnchorY * retained + rawY * (1.0 - retained);
}

std::pair<double, double> aimingReference(int width, int height, const AppConfig& config) {
    if (config.frameReference.resolved) return {config.frameReference.x, config.frameReference.y};
    return {width * 0.5 + (config.aimReference == 1 ? config.aimReferenceX : 0.0),
            height * 0.5 + (config.aimReference == 1 ? config.aimReferenceY : 0.0)};
}

std::pair<double, double> settledOutputAnchor(const Track& track, int width, int height, const AppConfig& config) {
    auto [x, y] = targetAnchor(track, config);
    if (width <= 0 || height <= 0) return {x, y};
    const auto [centerX, centerY] = aimingReference(width, height, config);
    const double settleRadius = std::max(0.0, config.anchorSettleRadius);
    if (settleRadius > 0.0 && distanceTo(x, y, centerX, centerY) <= settleRadius) return {centerX, centerY};
    return {x, y};
}

double shapedDistance(double ax, double ay, double bx, double by, const AppConfig& config) {
    return config.fovShape == 1
        ? std::max(std::abs(ax - bx), std::abs(ay - by))
        : distanceTo(ax, ay, bx, by);
}

double anchorDistanceFromFrameCenter(double anchorX, double anchorY, int width, int height, const AppConfig& config) {
    const auto [x, y] = aimingReference(width, height, config);
    return shapedDistance(anchorX, anchorY, x, y, config);
}

std::pair<int, int> captureSourcePoint(int x, int y, int sourceWidth, int sourceHeight, DXGI_MODE_ROTATION rotation) {
    if (rotation == DXGI_MODE_ROTATION_ROTATE90) return {y, sourceHeight - 1 - x};
    if (rotation == DXGI_MODE_ROTATION_ROTATE180) return {sourceWidth - 1 - x, sourceHeight - 1 - y};
    if (rotation == DXGI_MODE_ROTATION_ROTATE270) return {sourceWidth - 1 - y, x};
    return {x, y};
}

class DesktopCapture {
public:
    struct Frame {
        CaptureFrameIdentity identity{};
        AimTime observed{}, acquired{};
        int frameWidth = 1, frameHeight = 1, frameLeft = 0, frameTop = 0;
        int sourceWidth = 0, sourceHeight = 0;
        bool fresh = false, attempted = false;
        int sourceBackend = 0;
        const char* recovery = "none";
        std::int64_t capturedAt = 0;
        std::uint64_t probes = 0, transitions = 0, timeouts = 0, dxgiImages = 0, dxgiCombined = 0;
        double captureMs = 0, acquireMs = 0, readbackMs = 0, cpuCopyMs = 0;
        std::vector<unsigned char> pixels;
        std::shared_ptr<vaporlock::capture::TextureFrame> texture;
        vaporlock::collection::SamplePixels sample;

        int width() const { return frameWidth; }
        int height() const { return frameHeight; }
        int left() const { return frameLeft; }
        int top() const { return frameTop; }
        int videoWidth() const { return sourceWidth; }
        int videoHeight() const { return sourceHeight; }
        bool freshFrame() const { return fresh; }
        bool hasCommittedFrame() const { return observed != AimTime{} && (texture || !pixels.empty()); }
        AimTime observedAt() const { return observed; }
        std::int64_t capturedAtMs() const { return capturedAt; }
        const std::vector<unsigned char>& bgra() const { return pixels; }
        CaptureFrameIdentity frameIdentity(std::uint64_t revision) const {
            return {identity.session, identity.sourceGeneration, identity.frameId, revision};
        }
        const char* backend() const {
            switch (sourceBackend) {
            case 1: return "dxgi";
            case 2: return "gdi";
            case 3: return "video-device";
            case 4: return "video-file";
            case 5: return "window";
            default: return "none";
            }
        }
        const char* recoveryReason() const { return recovery; }
        std::uint64_t recoveryProbes() const { return probes; }
        std::uint64_t recoveryTransitions() const { return transitions; }
        std::uint64_t dxgiTimeouts() const { return timeouts; }
        std::uint64_t dxgiFrames() const { return dxgiImages; }
        std::uint64_t dxgiCoalescedFrames() const { return dxgiCombined; }
        double workMilliseconds() const { return std::max(0., captureMs - acquireMs); }
    };

    DesktopCapture() : m_session(++s_sessionCounter) {}
    static HMONITOR sourceMonitor(int index) { return monitorFromIndex(index); }
    DesktopCapture(const DesktopCapture&) = delete;
    DesktopCapture& operator=(const DesktopCapture&) = delete;
    ~DesktopCapture() {
        resetDxgi();
        if (m_memory) { SelectObject(m_memory, m_oldBitmap); DeleteDC(m_memory); }
        if (m_bitmap) DeleteObject(m_bitmap);
    }

    void restartSession() {
        resetDxgi();
        m_bgra.clear();
        m_sample = {};
        m_observedAt = {}; m_presentedAt = {}; m_capturedAtMs = 0;
        m_frameUpdated = false; m_captureMs = 0.0;
        m_nextDxgiAttempt = {}; m_requestedMonitor = 0;
        m_nextGdiSample = {}; m_gdiRefreshCheck = {};
        m_geometry = {}; m_actualGeometry = {};
        m_committedBackend = m_acquiredBackend = 0;
        m_maskedContent = false; m_recoveryReason = "none";
        m_recovery = vaporlock::CaptureRecovery{};
        m_recovery.reset(AimClock::now());
        m_dxgiFrames = m_dxgiTimeouts = m_dxgiCoalescedFrames = 0;
        ++m_sourceGeneration; // Frame IDs remain monotonic on this object.
    }

    bool capture(const AppConfig& config) {
        return capture(config,0,[]{return false;});
    }

    template<class Cancelled>
    bool capture(const AppConfig& config,unsigned waitMs,Cancelled cancelled) {
        const auto started = std::chrono::steady_clock::now();
        m_frameUpdated = false;
        m_frameTexture.reset();
        m_presentedAt = {}; m_acquiredAt = {}; m_acquisitionMs = 0;
        m_dxgiReadbackMs = m_dxgiCpuCopyMs = 0.0;
        m_dxgiAttempted = false;
        if(cancelled()){m_captureMs=0;return true;}
        const auto geometry = std::make_tuple(config.captureMonitor, config.captureRegion.xOffset,
            config.captureRegion.yOffset, config.captureRegion.width, config.captureRegion.height);
        if (geometry != m_geometry) {
            m_bgra.clear();
            m_observedAt = {};
            m_geometry = geometry;
            ++m_sourceGeneration;
            m_recovery.reset(started);
            m_nextDxgiAttempt = {};
            m_nextGdiSample = {};
            m_gdiRefreshCheck = {};
        }
        if (config.captureMonitor <= 0 && m_duplication) resetDxgi();
        const bool captured = config.captureMonitor > 0 ? captureDxgi(config, std::min(waitMs, 4U), cancelled) : captureGdi(config);
        if (captured && m_frameUpdated) {
            if (m_committedBackend != m_acquiredBackend) {
                ++m_sourceGeneration;
                m_committedBackend = m_acquiredBackend;
            }
            const auto actualGeometry = std::make_tuple(m_left, m_top, m_width, m_height);
            if (actualGeometry != m_actualGeometry) {
                m_actualGeometry = actualGeometry;
                ++m_sourceGeneration;
            }
            ++m_frameId;
            m_capturedAtMs = std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::system_clock::now().time_since_epoch()).count();
            m_observedAt = m_presentedAt == AimTime{} ? started : m_presentedAt;
        }
        m_captureMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - started).count();
        return captured;
    }

    AimTime acquiredAt() const { return m_acquiredAt; }
    bool dxgiAttempted() const { return m_dxgiAttempted; }
    double acquisitionMilliseconds() const { return m_acquisitionMs; }
    double dxgiReadbackMilliseconds() const { return m_dxgiReadbackMs; }
    double dxgiCpuCopyMilliseconds() const { return m_dxgiCpuCopyMs; }
    double workMilliseconds() const { return std::max(0.,m_captureMs-m_acquisitionMs); }
    HBITMAP bitmap() const { return m_bitmap; }
    int width() const { return m_width; }
    int height() const { return m_height; }
    int left() const { return m_left; }
    int top() const { return m_top; }
    int videoWidth() const { return 0; }
    int videoHeight() const { return 0; }
    bool freshFrame() const { return m_frameUpdated; }
    bool hasCommittedFrame() const { return m_observedAt != AimTime{} && !m_bgra.empty(); }
    const char* backend() const { return m_committedBackend == 1 ? "dxgi" : m_committedBackend == 2 ? "gdi" : "none"; }
    const char* recoveryReason() const { return m_recoveryReason; }
    std::uint64_t recoveryProbes() const { return m_recovery.probes; }
    std::uint64_t recoveryTransitions() const { return m_recovery.transitions; }
    std::uint64_t dxgiTimeouts() const { return m_dxgiTimeouts; }
    std::uint64_t dxgiFrames() const { return m_dxgiFrames; }
    std::uint64_t dxgiCoalescedFrames() const { return m_dxgiCoalescedFrames; }
    AimTime observedAt() const { return m_observedAt; }
    std::int64_t capturedAtMs() const { return m_capturedAtMs; }
    const std::vector<unsigned char>& bgra() const { return m_bgra; }
    CaptureFrameIdentity frameIdentity(std::uint64_t revision) const {
        return {m_session, m_sourceGeneration, m_frameId, revision};
    }

    void takeFrame(Frame& frame, std::uint64_t revision) {
        frame.identity = frameIdentity(revision);
        frame.observed = m_observedAt;
        frame.acquired = m_acquiredAt;
        frame.frameWidth = m_width; frame.frameHeight = m_height;
        frame.frameLeft = m_left; frame.frameTop = m_top;
        frame.fresh = m_frameUpdated;
        frame.attempted = m_dxgiAttempted;
        frame.sourceBackend = m_committedBackend;
        frame.recovery = m_recoveryReason;
        frame.capturedAt = m_capturedAtMs;
        frame.probes = m_recovery.probes;
        frame.transitions = m_recovery.transitions;
        frame.timeouts = m_dxgiTimeouts;
        frame.dxgiImages = m_dxgiFrames;
        frame.dxgiCombined = m_dxgiCoalescedFrames;
        frame.captureMs = m_captureMs;
        frame.acquireMs = m_acquisitionMs;
        frame.readbackMs = dxgiReadbackMilliseconds();
        frame.cpuCopyMs = dxgiCpuCopyMilliseconds();
        if (m_frameUpdated) {
            frame.texture = std::move(m_frameTexture);
            frame.pixels.swap(m_bgra);
            std::swap(frame.sample, m_sample);
        }
    }

private:
    inline static std::atomic<std::uint64_t> s_sessionCounter{0};
    const std::uint64_t m_session;
    std::uint64_t m_sourceGeneration = 0, m_frameId = 0;
    std::int64_t m_capturedAtMs = 0;
    std::tuple<int, int, int, int> m_actualGeometry{};
    AimTime m_observedAt{};
    AimTime m_presentedAt{}, m_acquiredAt{};
    std::tuple<int, int, int, int, int> m_geometry{};
    static int monitorRefreshRate(HMONITOR monitor) {
        MONITORINFOEXW info{};
        info.cbSize = sizeof(info);
        DEVMODEW mode{};
        mode.dmSize = sizeof(mode);
        if (!GetMonitorInfoW(monitor, &info) || !EnumDisplaySettingsW(info.szDevice, ENUM_CURRENT_SETTINGS, &mode)
            || mode.dmDisplayFrequency <= 1 || mode.dmDisplayFrequency > static_cast<DWORD>(vaporlock::pipeline::kMaximumFrameRate)) return 0;
        return static_cast<int>(mode.dmDisplayFrequency);
    }

    static BOOL CALLBACK fastestMonitorRefresh(HMONITOR monitor, HDC, LPRECT, LPARAM context) {
        auto& fastest = *reinterpret_cast<int*>(context);
        fastest = std::max(fastest, monitorRefreshRate(monitor));
        return TRUE;
    }

    bool gdiSampleDue(const AppConfig& config, AimTime now) const {
        return config.captureFps != vaporlock::pipeline::kSourceCaptureRate || now >= m_nextGdiSample;
    }

    bool captureGdi(const AppConfig& config) {
        const auto acquisitionStarted = AimClock::now();
        if (!gdiSampleDue(config, acquisitionStarted)) return true;
        // GDI has no frame notifications. In source-rate mode sample at the
        // display cadence, including when desktop duplication is unavailable.
        if (config.captureFps == vaporlock::pipeline::kSourceCaptureRate) {
            if (acquisitionStarted >= m_gdiRefreshCheck) {
                int refresh = 0;
                if (config.captureMonitor > 0) refresh = monitorRefreshRate(monitorFromIndex(config.captureMonitor));
                else EnumDisplayMonitors(nullptr, nullptr, fastestMonitorRefresh, reinterpret_cast<LPARAM>(&refresh));
                m_gdiRefreshRate = refresh > 0 ? refresh : 60;
                m_gdiRefreshCheck = acquisitionStarted + std::chrono::seconds(1);
            }
            m_nextGdiSample = acquisitionStarted + vaporlock::pipeline::FreshFrameSchedule::period(m_gdiRefreshRate);
        } else {
            m_nextGdiSample = {};
        }
        HDC screen = GetDC(nullptr);
        if (!screen) return false;
        int desktopX = GetSystemMetrics(SM_XVIRTUALSCREEN);
        int desktopY = GetSystemMetrics(SM_YVIRTUALSCREEN);
        int desktopWidth = GetSystemMetrics(SM_CXVIRTUALSCREEN);
        int desktopHeight = GetSystemMetrics(SM_CYVIRTUALSCREEN);
        if (config.captureMonitor > 0) {
            MONITORINFO info{sizeof(MONITORINFO)};
            if (!GetMonitorInfoW(monitorFromIndex(config.captureMonitor), &info)) { ReleaseDC(nullptr, screen); return false; }
            desktopX = info.rcMonitor.left; desktopY = info.rcMonitor.top;
            desktopWidth = info.rcMonitor.right - info.rcMonitor.left;
            desktopHeight = info.rcMonitor.bottom - info.rcMonitor.top;
        }
        if (desktopWidth <= 0 || desktopHeight <= 0) { ReleaseDC(nullptr, screen); return false; }
        const int width = std::clamp(config.captureRegion.width, 1, desktopWidth);
        const int height = std::clamp(config.captureRegion.height, 1, desktopHeight);
        const vaporlock::collection::CropRect detection{
            std::clamp((desktopWidth - width) / 2 + config.captureRegion.xOffset, 0, desktopWidth - width),
            std::clamp((desktopHeight - height) / 2 + config.captureRegion.yOffset, 0, desktopHeight - height),
            width, height
        };
        const auto request = config.captureSampleRequest();
        const bool sampleRequested = request.due(acquisitionStarted);
        const auto sample = sampleRequested ? vaporlock::collection::sampleCrop(desktopWidth, desktopHeight, detection, request.size)
                                            : vaporlock::collection::CropRect{};
        const auto readback = vaporlock::collection::enclosingCrop(detection, sample);
        const bool needsBitmap = request.size.custom()
            ? m_gdiWidth < readback.width || m_gdiHeight < readback.height
            : m_gdiWidth != readback.width || m_gdiHeight != readback.height;
        if (!m_memory || needsBitmap) {
            if (m_memory) { SelectObject(m_memory, m_oldBitmap); DeleteDC(m_memory); m_memory = nullptr; }
            if (m_bitmap) { DeleteObject(m_bitmap); m_bitmap = nullptr; }
            BITMAPINFO info{};
            info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
            info.bmiHeader.biWidth = readback.width;
            info.bmiHeader.biHeight = -readback.height;
            info.bmiHeader.biPlanes = 1;
            info.bmiHeader.biBitCount = 32;
            info.bmiHeader.biCompression = BI_RGB;
            m_memory = CreateCompatibleDC(screen);
            m_bitmap = CreateDIBSection(screen, &info, DIB_RGB_COLORS, &m_gdiPixels, nullptr, 0);
            if (!m_memory || !m_bitmap) {
                if (m_memory) { DeleteDC(m_memory); m_memory = nullptr; }
                if (m_bitmap) { DeleteObject(m_bitmap); m_bitmap = nullptr; }
                ReleaseDC(nullptr, screen);
                return false;
            }
            m_oldBitmap = SelectObject(m_memory, m_bitmap);
            m_gdiWidth = readback.width; m_gdiHeight = readback.height;
        }
        const BOOL copied = BitBlt(m_memory, 0, 0, readback.width, readback.height, screen,
                                   desktopX + readback.left, desktopY + readback.top, SRCCOPY | CAPTUREBLT);
        GdiFlush();
        ReleaseDC(nullptr, screen);
        if (!copied) return false;
        const auto* pixels = static_cast<const unsigned char*>(m_gdiPixels);
        const auto copy = [&](auto area, auto& result) {
            vaporlock::collection::copyCropRows(pixels, m_gdiWidth * 4, readback, area, result);
        };
        copyCaptureRegions(detection, sample, desktopX, desktopY, sampleRequested, copy);
        m_frameUpdated = true;
        m_presentedAt = acquisitionStarted; m_acquiredAt = acquisitionStarted;
        m_acquiredBackend = 2;
        return true;
    }

    template<class Copy>
    void copyCaptureRegions(vaporlock::collection::CropRect detection, vaporlock::collection::CropRect sample,
                            int sourceLeft, int sourceTop, bool sampleRequested, Copy copy) {
        m_width = detection.width;
        m_height = detection.height;
        m_left = sourceLeft + detection.left;
        m_top = sourceTop + detection.top;
        copy(detection, m_bgra);
        if (sample.empty() || sample == detection) m_sample.bgra.clear();
        else copy(sample, m_sample.bgra);
        m_sample.area = sample;
        m_sample.texture.reset();
        m_sample.requested = sampleRequested;
        if (!sample.empty()) {
            m_sample.area.left += sourceLeft;
            m_sample.area.top += sourceTop;
        }
    }

    bool recoverGdi(const AppConfig& config, const char* reason, bool unavailable = false) {
        // This flag describes pixels Windows already masked in a DXGI frame;
        // it is not a permanent prohibition on capturing the whole monitor.
        // Ordinary screen-DC capture retains Windows display-affinity rules.
        // Keep the last DXGI mask observation visible in recovery diagnostics.
        if (m_maskedContent) reason = "dxgi-stalled-after-masked-frame";
        const auto now = AimClock::now();
        const bool first = m_observedAt == AimTime{};
        // An empty startup buffer is not evidence that DXGI is unavailable.
        // It may initially report only a pointer event or an old idle desktop.
        // Give image delivery the same bounded probe policy used mid-session.
        if (!(first && unavailable) && !m_recovery.probeDue(now)) return true;
        if (!gdiSampleDue(config, now)) return true;
        if ((first && unavailable) || m_recovery.recovering) {
            if (!captureGdi(config)) return false;
            m_recovery.recover(); m_recoveryReason = reason;
            return true;
        }
        m_recovery.probing(now);
        // A probe is provisional. Do not replace the committed pixels,
        // geometry, identity or clock until actual GDI progression is verified.
        auto retained = std::move(m_bgra);
        auto retainedSample = std::move(m_sample);
        const auto geometry = std::make_tuple(m_width, m_height, m_left, m_top);
        const auto presented = m_presentedAt;
        const auto acquiredBackend = m_acquiredBackend;
        const bool captured = captureGdi(config);
        if (!captured) m_recovery.failedProbe();
        if (captured && m_recovery.progressing(m_bgra, m_width, m_height)) {
            m_recovery.recover(); m_recoveryReason = reason;
            return true;
        }
        if (captured && first) {
            // One real startup observation also serves a motionless desktop.
            // Keep the probe comparison/deadline, but do not latch GDI: the
            // next genuinely newer DXGI presentation can still take over.
            m_recoveryReason = "dxgi-startup-snapshot";
            return true;
        }
        m_bgra = std::move(retained);
        m_sample = std::move(retainedSample);
        std::tie(m_width, m_height, m_left, m_top) = geometry;
        m_presentedAt = presented; m_acquiredBackend = acquiredBackend;
        m_frameUpdated = false;
        return true; // Successful provisional poll; no image was committed.
    }

    template<class Cancelled>
    bool captureDxgi(const AppConfig& config, unsigned waitMs, Cancelled cancelled) {
        const int monitor = config.captureMonitor;
        const auto& region = config.captureRegion;
        if (m_requestedMonitor != monitor) {
            resetDxgi(); m_requestedMonitor = monitor;
            m_recovery.failedProbe(); m_nextDxgiAttempt = {};
        }
        if (m_recovery.recovering) {
            // Keep a verified, progressing source for this capture geometry.
            // Repeated promotion on short DXGI bursts caused half-second gaps
            // and retired valid target/preview state on every failed return.
            // Initial DXGI-unavailable fallback follows the same policy; an
            // explicit monitor/crop reset or a new session retries DXGI.
            if (m_duplication || m_device) resetDxgi();
            return recoverGdi(config, m_recoveryReason);
        }
        if (!m_duplication) {
            const auto now = AimClock::now();
            if (now < m_nextDxgiAttempt) return recoverGdi(config, "dxgi-unavailable", true);
            m_nextDxgiAttempt = now + vaporlock::CaptureRecovery::interval;
            if (!initializeDxgi(monitor)) return recoverGdi(config, "dxgi-unavailable", true);
        }
        DXGI_OUTDUPL_FRAME_INFO frameInfo{};
        Microsoft::WRL::ComPtr<IDXGIResource> resource;
        // DXGI can accumulate dirty regions while we own the previous frame.
        // Release immediately before Acquire, avoiding redundant GPU desktop
        // copies while inference is using our independent CPU snapshot.
        if (FAILED(releaseOwnedFrame())) {
            resetDxgi();
            return recoverGdi(config, "dxgi-release-failed", true);
        }
        // Native desktop ONNX uses a nonblocking poll and schedules retries
        // with a high-resolution timer. Callers can request a wait.
        if(cancelled())return true;
        const auto acquiring=AimClock::now();
        const HRESULT acquired = m_duplication->AcquireNextFrame(waitMs, &frameInfo, resource.GetAddressOf());
        const auto acquiredAt=AimClock::now();
        m_dxgiAttempted = true;
        m_acquisitionMs=std::chrono::duration<double,std::milli>(acquiredAt-acquiring).count();
        // AcquireNextFrame cannot be cancelled. Retire an intervening config,
        // shutdown or revocation before copying/committing any image.
        if(cancelled()) {
            if(SUCCEEDED(acquired)) {
                m_frameAcquired=true;
                if(FAILED(releaseOwnedFrame()))resetDxgi();
            }
            return true;
        }
        if (acquired == DXGI_ERROR_WAIT_TIMEOUT) {
            ++m_dxgiTimeouts;
            return recoverGdi(config, "dxgi-timeout");
        }
        if (acquired == DXGI_ERROR_ACCESS_LOST) {
            resetDxgi();
            return recoverGdi(config, "dxgi-access-lost", true);
        }
        if (FAILED(acquired)) {
            return recoverGdi(config, "dxgi-acquire-failed", true);
        }
        m_frameAcquired = true; m_acquiredAt=acquiredAt;
        if (frameInfo.ProtectedContentMaskedOut) m_maskedContent = true;
        auto release = [&]() {
            if (FAILED(releaseOwnedFrame())) resetDxgi();
        };
        if (frameInfo.LastPresentTime.QuadPart == 0) {
            release();
            return recoverGdi(config, "dxgi-no-image-update");
        }
        LARGE_INTEGER counter{}, frequency{};
        if (frameInfo.LastPresentTime.QuadPart > 0 && QueryPerformanceCounter(&counter)
            && QueryPerformanceFrequency(&frequency) && frequency.QuadPart > 0
            && frameInfo.LastPresentTime.QuadPart <= counter.QuadPart) {
            const double age = static_cast<double>(counter.QuadPart - frameInfo.LastPresentTime.QuadPart)
                                                 / static_cast<double>(frequency.QuadPart);
            m_presentedAt = AimClock::now() - std::chrono::duration_cast<AimClock::duration>(std::chrono::duration<double>(age));
        }
        if (!m_recovery.acceptPresentation(m_presentedAt, AimClock::now(), m_observedAt)) {
            release();
            return recoverGdi(config, "dxgi-stale-presentation");
        }
        Microsoft::WRL::ComPtr<ID3D11Texture2D> desktopTexture;
        const HRESULT queried = resource.As(&desktopTexture);
        if (FAILED(queried)) { release(); return false; }
        D3D11_TEXTURE2D_DESC source{};
        desktopTexture->GetDesc(&source);
        DXGI_OUTPUT_DESC outputDescription{};
        if (FAILED(m_output->GetDesc(&outputDescription))) { release(); return false; }
        const auto rotation = outputDescription.Rotation;
        const bool swapped = rotation == DXGI_MODE_ROTATION_ROTATE90 || rotation == DXGI_MODE_ROTATION_ROTATE270;
        const int logicalWidth = static_cast<int>(swapped ? source.Height : source.Width);
        const int logicalHeight = static_cast<int>(swapped ? source.Width : source.Height);
        const int width = std::clamp(region.width, 1, logicalWidth);
        const int height = std::clamp(region.height, 1, logicalHeight);
        const int left = std::clamp((logicalWidth - width) / 2 + region.xOffset, 0, logicalWidth - width);
        const int top = std::clamp((logicalHeight - height) / 2 + region.yOffset, 0, logicalHeight - height);
        const vaporlock::collection::CropRect detection{left, top, width, height};
        const auto request = config.captureSampleRequest();
        const bool sampleRequested = request.due(m_presentedAt);
        const auto sample = sampleRequested ? vaporlock::collection::sampleCrop(logicalWidth, logicalHeight, detection, request.size)
                                            : vaporlock::collection::CropRect{};
        const auto readback = vaporlock::collection::enclosingCrop(detection, sample);
        const auto [x0, y0] = captureSourcePoint(readback.left, readback.top, source.Width, source.Height, rotation);
        const auto [x1, y1] = captureSourcePoint(readback.left + readback.width - 1, readback.top + readback.height - 1,
                                                 source.Width, source.Height, rotation);
        const int cropLeft = std::min(x0, x1), cropTop = std::min(y0, y1);
        const int cropWidth = std::abs(x1 - x0) + 1, cropHeight = std::abs(y1 - y0) + 1;
        const D3D11_BOX crop{static_cast<UINT>(cropLeft), static_cast<UINT>(cropTop), 0,
            static_cast<UINT>(cropLeft + cropWidth), static_cast<UINT>(cropTop + cropHeight), 1};
        if (config.captureTextureSnapshot && source.Format == DXGI_FORMAT_B8G8R8A8_UNORM
            && (rotation == DXGI_MODE_ROTATION_IDENTITY || rotation == DXGI_MODE_ROTATION_UNSPECIFIED)
            && width == region.width && height == region.height) {
            m_frameTexture = m_textures.snapshot(m_device.Get(), m_context.Get(), desktopTexture.Get(), detection,
                                                 sample, sampleRequested, m_sample, false);
        }
        if (m_frameTexture) {
            m_width = width;
            m_height = height;
            m_left = outputDescription.DesktopCoordinates.left + left;
            m_top = outputDescription.DesktopCoordinates.top + top;
            m_bgra.clear();
            if (!m_sample.area.empty()) {
                m_sample.area.left += outputDescription.DesktopCoordinates.left;
                m_sample.area.top += outputDescription.DesktopCoordinates.top;
            }
        } else if (!readDxgiPixels(source, desktopTexture.Get(), crop, rotation, request.size.custom(),
                       readback, detection, sample, sampleRequested, outputDescription.DesktopCoordinates)) {
            release();
            return false;
        }
        m_frameUpdated = true;
        m_acquiredBackend = 1;
        m_maskedContent = frameInfo.ProtectedContentMaskedOut != FALSE;
        ++m_dxgiFrames;
        if (frameInfo.AccumulatedFrames > 1) m_dxgiCoalescedFrames += frameInfo.AccumulatedFrames - 1;
        m_recovery.presented(AimClock::now());
        m_recoveryReason = "none";
        return true;
    }

    bool readDxgiPixels(const D3D11_TEXTURE2D_DESC& source, ID3D11Texture2D* desktopTexture, const D3D11_BOX& crop,
                        DXGI_MODE_ROTATION rotation, bool custom, vaporlock::collection::CropRect readback,
                        vaporlock::collection::CropRect detection, vaporlock::collection::CropRect sample,
                        bool sampleRequested, RECT desktop) {
        const int cropLeft = static_cast<int>(crop.left), cropTop = static_cast<int>(crop.top);
        if (!ensureStagingSurface(source, crop.right-crop.left, crop.bottom-crop.top, custom)) return false;
        m_context->CopySubresourceRegion(m_staging.Get(), 0, 0, 0, 0, desktopTexture, 0, &crop);
        D3D11_MAPPED_SUBRESOURCE mapped{};
        const auto mapStarted = AimClock::now();
        const HRESULT mappedResult = m_context->Map(m_staging.Get(), 0, D3D11_MAP_READ, 0, &mapped);
        const auto mapFinished = AimClock::now();
        m_dxgiReadbackMs = std::chrono::duration<double, std::milli>(mapFinished - mapStarted).count();
        if (FAILED(mappedResult)) return false;
        const auto* pixels = static_cast<const unsigned char*>(mapped.pData);
        const auto copy = [&](auto area, auto& result) {
            if (rotation == DXGI_MODE_ROTATION_IDENTITY || rotation == DXGI_MODE_ROTATION_UNSPECIFIED) {
                vaporlock::collection::copyCropRows(pixels, mapped.RowPitch, readback, area, result);
            } else {
                const auto rowBytes = static_cast<std::size_t>(area.width) * 4U;
                result.resize(rowBytes * area.height);
                for (int row = 0; row < area.height; ++row) {
                    auto* target = result.data() + static_cast<std::size_t>(row) * rowBytes;
                    for (int column = 0; column < area.width; ++column) {
                        const auto [sx, sy] = captureSourcePoint(area.left + column, area.top + row, source.Width, source.Height, rotation);
                        memcpy(target + column * 4U,
                               pixels + static_cast<std::size_t>(sy - cropTop) * mapped.RowPitch + (sx - cropLeft) * 4U, 4U);
                    }
                }
            }
        };
        copyCaptureRegions(detection, sample, desktop.left, desktop.top, sampleRequested, copy);
        m_dxgiCpuCopyMs = std::chrono::duration<double, std::milli>(AimClock::now() - mapFinished).count();
        m_context->Unmap(m_staging.Get(), 0);
        return true;
    }

    bool initializeDxgi(int monitor) {
        const HMONITOR target = monitorFromIndex(monitor);
        if (!target) return false;
        Microsoft::WRL::ComPtr<IDXGIFactory1> factory;
        if (FAILED(CreateDXGIFactory1(IID_PPV_ARGS(factory.GetAddressOf())))) return false;
        for (UINT adapterIndex = 0;; ++adapterIndex) {
            Microsoft::WRL::ComPtr<IDXGIAdapter1> adapter;
            if (factory->EnumAdapters1(adapterIndex, adapter.GetAddressOf()) == DXGI_ERROR_NOT_FOUND) break;
            DXGI_ADAPTER_DESC1 description{};
            if (FAILED(adapter->GetDesc1(&description)) || (description.Flags & DXGI_ADAPTER_FLAG_SOFTWARE)) continue;
            for (UINT outputIndex = 0;; ++outputIndex) {
                Microsoft::WRL::ComPtr<IDXGIOutput> output;
                if (adapter->EnumOutputs(outputIndex, output.GetAddressOf()) == DXGI_ERROR_NOT_FOUND) break;
                DXGI_OUTPUT_DESC outputDescription{};
                if (FAILED(output->GetDesc(&outputDescription)) || outputDescription.Monitor != target) continue;
                if (FAILED(output.As(&m_output))) continue;
                m_adapter = adapter;
                break;
            }
            if (m_output) break;
        }
        if (!m_adapter || !m_output) { resetDxgi(); return false; }
        UINT flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT;
        D3D_FEATURE_LEVEL feature{};
        if (FAILED(D3D11CreateDevice(m_adapter.Get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, flags, nullptr, 0, D3D11_SDK_VERSION,
                                     m_device.GetAddressOf(), &feature, m_context.GetAddressOf()))) {
            resetDxgi();
            return false;
        }
        Microsoft::WRL::ComPtr<IDXGIDevice1> dxgiDevice;
        if (SUCCEEDED(m_device.As(&dxgiDevice))) dxgiDevice->SetMaximumFrameLatency(1);
        if (FAILED(m_output->DuplicateOutput(m_device.Get(), m_duplication.GetAddressOf()))) { resetDxgi(); return false; }
        m_captureMonitor = monitor;
        return true;
    }

    static BOOL CALLBACK enumerateMonitor(HMONITOR monitor, HDC, LPRECT, LPARAM context) {
        reinterpret_cast<std::vector<HMONITOR>*>(context)->push_back(monitor);
        return TRUE;
    }

    static HMONITOR monitorFromIndex(int monitor) {
        std::vector<HMONITOR> monitors;
        EnumDisplayMonitors(nullptr, nullptr, enumerateMonitor, reinterpret_cast<LPARAM>(&monitors));
        return monitor > 0 && static_cast<std::size_t>(monitor) <= monitors.size() ? monitors[static_cast<std::size_t>(monitor - 1)] : nullptr;
    }

    bool ensureStagingSurface(const D3D11_TEXTURE2D_DESC& source, int width, int height, bool retainLarger = false) {
        const bool fits = retainLarger ? static_cast<UINT>(width) <= m_stagingWidth && static_cast<UINT>(height) <= m_stagingHeight
                                      : static_cast<UINT>(width) == m_stagingWidth && static_cast<UINT>(height) == m_stagingHeight;
        if (m_staging && fits && source.Format == m_stagingFormat) return true;
        m_staging.Reset();
        D3D11_TEXTURE2D_DESC staging{};
        staging.Width = static_cast<UINT>(width);
        staging.Height = static_cast<UINT>(height);
        staging.MipLevels = 1;
        staging.ArraySize = 1;
        staging.Format = source.Format;
        staging.SampleDesc.Count = 1;
        staging.Usage = D3D11_USAGE_STAGING;
        staging.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        if (FAILED(m_device->CreateTexture2D(&staging, nullptr, m_staging.GetAddressOf()))) return false;
        m_stagingWidth = static_cast<UINT>(width);
        m_stagingHeight = static_cast<UINT>(height);
        m_stagingFormat = source.Format;
        return true;
    }

    HRESULT releaseOwnedFrame() noexcept {
        if (!m_frameAcquired) return S_OK;
        m_frameAcquired = false;
        return m_duplication ? m_duplication->ReleaseFrame() : E_UNEXPECTED;
    }

    void resetDxgi() {
        releaseOwnedFrame();
        m_staging.Reset();
        m_textures = {};
        m_duplication.Reset();
        m_context.Reset();
        m_device.Reset();
        m_output.Reset();
        m_adapter.Reset();
        m_stagingWidth = m_stagingHeight = 0;
        m_stagingFormat = DXGI_FORMAT_UNKNOWN;
        m_captureMonitor = 0;
    }

    vaporlock::capture::CaptureTexturePools m_textures;
    std::shared_ptr<vaporlock::capture::TextureFrame> m_frameTexture;
    HBITMAP m_bitmap = nullptr;
    HDC m_memory = nullptr;
    HGDIOBJ m_oldBitmap = nullptr;
    void* m_gdiPixels = nullptr;
    int m_gdiWidth = 0, m_gdiHeight = 0;
    int m_width = 1, m_height = 1;
    int m_left = 0, m_top = 0;
    double m_captureMs = 0.0, m_acquisitionMs=0.0;
    double m_dxgiReadbackMs = 0.0, m_dxgiCpuCopyMs = 0.0;
    bool m_frameUpdated = false;
    bool m_frameAcquired = false, m_dxgiAttempted = false;
    int m_acquiredBackend = 0, m_committedBackend = 0;
    bool m_maskedContent = false;
    int m_requestedMonitor = 0;
    AimTime m_nextDxgiAttempt{}, m_nextGdiSample{}, m_gdiRefreshCheck{};
    int m_gdiRefreshRate = 60;
    vaporlock::CaptureRecovery m_recovery;
    std::uint64_t m_dxgiTimeouts = 0, m_dxgiFrames = 0, m_dxgiCoalescedFrames = 0;
    const char* m_recoveryReason = "none";
    std::vector<unsigned char> m_bgra;
    vaporlock::collection::SamplePixels m_sample;
    Microsoft::WRL::ComPtr<IDXGIAdapter1> m_adapter;
    Microsoft::WRL::ComPtr<IDXGIOutput1> m_output;
    Microsoft::WRL::ComPtr<ID3D11Device> m_device;
    Microsoft::WRL::ComPtr<ID3D11DeviceContext> m_context;
    Microsoft::WRL::ComPtr<IDXGIOutputDuplication> m_duplication;
    Microsoft::WRL::ComPtr<ID3D11Texture2D> m_staging;
    UINT m_stagingWidth = 0, m_stagingHeight = 0;
    DXGI_FORMAT m_stagingFormat = DXGI_FORMAT_UNKNOWN;
    int m_captureMonitor = 0;
};

#include "app/DesktopCaptureWorker.h"

void drawSegmentationMask(std::vector<unsigned char>& bgra, int width, int height, const Detection& detection,
                          const std::array<unsigned char, 3>& color) {
    if (detection.segmentationMask.empty() || detection.segmentationMaskWidth <= 0 || detection.segmentationMaskHeight <= 0
        || detection.segmentationInputWidth <= 0 || detection.segmentationInputHeight <= 0) return;
    const int left = std::max(0, static_cast<int>(std::floor(detection.box.x)));
    const int top = std::max(0, static_cast<int>(std::floor(detection.box.y)));
    const int right = std::min(width, static_cast<int>(std::ceil(detection.box.x + detection.box.w)));
    const int bottom = std::min(height, static_cast<int>(std::ceil(detection.box.y + detection.box.h)));
    for (int y = top; y < bottom; ++y) {
        const int maskY = std::clamp(static_cast<int>(((y * detection.segmentationScaleY + detection.segmentationPadY)
                            / detection.segmentationInputHeight) * detection.segmentationMaskHeight), 0, detection.segmentationMaskHeight - 1);
        for (int x = left; x < right; ++x) {
            const int maskX = std::clamp(static_cast<int>(((x * detection.segmentationScaleX + detection.segmentationPadX)
                                / detection.segmentationInputWidth) * detection.segmentationMaskWidth), 0, detection.segmentationMaskWidth - 1);
            if (!detection.segmentationMask[static_cast<std::size_t>(maskY) * detection.segmentationMaskWidth + maskX]) continue;
            const auto offset = (static_cast<std::size_t>(y) * width + x) * 4U;
            // A restrained alpha makes the actual object edge visible without
            // hiding the debug frame beneath it.
            bgra[offset] = static_cast<unsigned char>((static_cast<int>(bgra[offset]) * 3 + color[2] * 2) / 5);
            bgra[offset + 1U] = static_cast<unsigned char>((static_cast<int>(bgra[offset + 1U]) * 3 + color[1] * 2) / 5);
            bgra[offset + 2U] = static_cast<unsigned char>((static_cast<int>(bgra[offset + 2U]) * 3 + color[0] * 2) / 5);
        }
    }
}

std::vector<unsigned char> visualizedFrame(int width, int height, std::vector<unsigned char> pixels,
                                         const std::vector<Track>& tracks, const std::optional<Track>& selected, const AppConfig& config) {
    if (!config.overlayEnabled) return pixels;
    if (config.overlayFov) {
        const auto [refX, refY] = aimingReference(width, height, config);
        const double offsetX = refX - width * 0.5, offsetY = refY - height * 0.5;
        drawFovGuide(pixels, width, height, config.acquisitionRadius, config.fovShape == 1, {70, 120, 170}, offsetX, offsetY);
        drawFovGuide(pixels, width, height, config.nearRadius, config.fovShape == 1, {70, 180, 210}, offsetX, offsetY);
        drawFovGuide(pixels, width, height, config.snapRadius, config.fovShape == 1, {232, 135, 197}, offsetX, offsetY);
    }
    for (const auto& track : tracks) {
        if (config.overlaySegmentationMasks) drawSegmentationMask(pixels, width, height, track.detection,
                                                                  track.selected ? std::array<unsigned char, 3>{255, 190, 50} : std::array<unsigned char, 3>{50, 210, 170});
        if (config.overlayBoxes) drawRectangle(pixels, width, height, track.detection.box, track.selected ? std::array<unsigned char, 3>{255, 190, 50} : std::array<unsigned char, 3>{50, 210, 170});
    }
    if (selected) {
        const auto [anchorX, anchorY] = targetAnchor(*selected, config);
        const double seconds = std::clamp(config.predictionLeadMs / 1000.0, 0.0, config.predictionLimitMs / 1000.0);
        const double predictedX = anchorX + selected->vx * seconds + 0.5 * selected->ax * seconds * seconds;
        const double predictedY = anchorY + selected->vy * seconds + 0.5 * selected->ay * seconds * seconds;
        const std::array<unsigned char, 3> warm{255, 190, 50};
        drawLine(pixels, width, height, static_cast<int>(anchorX) - 8, static_cast<int>(anchorY), static_cast<int>(anchorX) + 8, static_cast<int>(anchorY), warm);
        drawLine(pixels, width, height, static_cast<int>(anchorX), static_cast<int>(anchorY) - 8, static_cast<int>(anchorX), static_cast<int>(anchorY) + 8, warm);
        if (config.overlayMotion) drawLine(pixels, width, height, static_cast<int>(anchorX), static_cast<int>(anchorY), static_cast<int>(predictedX), static_cast<int>(predictedY), warm);
    }
    return pixels;
}

#include "app/DatasetWriter.h"
#include "app/TrueCaptureGate.h"

template<class Writer>
bool submitTrueCapture(Writer& writer, const DesktopCapture::Frame& frame, bool privacyMasked,
                       vaporlock::true_capture::Observations& observations) {
    if (!frame.freshFrame() || observations.boxes.empty()) return false;
    std::function<bool(std::vector<unsigned char>&)> readback;
    if (frame.pixels.empty()) {
        if (privacyMasked || !frame.texture || frame.texture->width != static_cast<UINT>(frame.width())
            || frame.texture->height != static_cast<UINT>(frame.height())) return false;
        readback = [texture = frame.texture](auto& pixels) { return texture->readback(pixels); };
    }
    return writer.submit(frame.width(), frame.height(), frame.bgra(), std::move(observations.boxes), std::move(readback));
}

void validateNativeFrameSize(const AppConfig& config, std::pair<int, int> frameSize, std::pair<int, int> modelSize) {
    const auto [width, height] = frameSize;
    const auto [inputWidth, inputHeight] = modelSize;
    if (inputWidth <= 0 || inputHeight <= 0)
        throw std::runtime_error("Require 1:1 model input needs a model with known input dimensions.");
    const bool usesConfiguredCrop = !config.hasVideoSource() || !config.videoFullFrame;
    if (usesConfiguredCrop && (width != config.captureRegion.width || height != config.captureRegion.height))
        throw std::runtime_error("Require 1:1 model input: the capture source could not provide the requested crop. "
            "The captured frame is " + std::to_string(width) + " x " + std::to_string(height) + ".");
    if (frameSize != modelSize)
        throw std::runtime_error("Require 1:1 model input: capture is " + std::to_string(width) + " x "
            + std::to_string(height) + ", but the model takes " + std::to_string(inputWidth) + " x "
            + std::to_string(inputHeight) + ". Match the capture size or turn off Require 1:1 model input.");
}

// A window or media source in full-frame mode has no selected inference crop.
// Preserve its normal resize behavior unless native pixels were requested.
std::pair<int, int> preferredModelSize(const AppConfig& config, std::pair<int, int> frameSize) {
    if (config.hasVideoSource() && config.videoFullFrame && !config.requireNativePixels)
        return {640, 640};
    return frameSize;
}

class OnnxDetector {
public:
    ~OnnxDetector() { clearModel(); }

    void clearModel() {
#if VAPORLOCK_HAS_VL
        m_vlSession.reset();
        m_vlCaptureQualifies = false;
#endif
#if VAPORLOCK_FORCE_DML
        m_dmlTexture.reset();
#endif
#if VAPORLOCK_FORCE_TENSORRT_RTX && VAPORLOCK_HAS_CUDA_PREPROCESS
        m_trtTexture.reset();
#endif
#if VAPORLOCK_HAS_CUDA_PREPROCESS
        if(m_usingCudaDevice) vaporlock::cuda::activateDevice(m_inferenceDevice);
#endif
        m_modelPath.clear();
        m_providerName.clear();
        m_deviceName.clear();
#if VAPORLOCK_HAS_ONNXRUNTIME
#if VAPORLOCK_FORCE_TENSORRT_RTX
        m_tensorRtViews.clear();
        m_tensorRt.reset();
#endif
        m_runtime.reset();
        m_cpuPlacement.configure(L"");
        m_inputName.clear();
        m_outputNames.clear();
        m_inputNhwc = false;
        m_dynamicAxes = {};
        m_resizeFallbackFor.reset();
        m_modelClassCount = -1;
        m_modelEndToEnd = false;
        m_modelLabels.clear();
        m_outputShapes.clear();
        m_detectionOutputIndex = -1;
        m_prototypeOutputIndex = -1;
        m_semanticOutputIndex = -1;
        m_maskChannels = 0;

#endif
#if VAPORLOCK_HAS_CUDA_PREPROCESS
        vaporlock::cuda::releaseBuffers(m_cudaBgra, m_cudaBgraCapacity, m_cudaChw, m_cudaChwCapacity);
        m_cudaPreprocessEnabled = false;
#endif
    }

    bool loadConfiguredModel(const std::wstring& path, const AppConfig& config,
                             std::pair<int, int> frameSize, std::wstring& error) {
        const auto requested = preferredModelSize(config, frameSize);
        if (loadModel(path, config.provider, config.ortIntraOpThreads, config.ortInterOpThreads,
            config.cudaGraphReplay, config.cudaPreprocess, error, config.inferenceDevice, config.cpuSets,
            config.gpuCapture, config.trtNativeGraph, requested))
            return true;
#if VAPORLOCK_HAS_ONNXRUNTIME
        if (_wcsicmp(std::filesystem::path(path).extension().c_str(), L".vl") == 0) return false;
        return tryResizeFallback(path, config, requested, error);
#else
        return false;
#endif
    }

    bool loadModel(const std::wstring& path, InferenceProvider requestedProvider, int intraOpThreads, int interOpThreads, bool cudaGraphReplay, bool cudaPreprocess, std::wstring& error, int deviceIndex = -1, const std::wstring& cpuSets = L"", [[maybe_unused]] bool gpuCapture = false, [[maybe_unused]] bool trtNativeGraph = false, [[maybe_unused]] std::pair<int, int> preferredSize = {640, 640}) {
        if(deviceIndex < -1 || deviceIndex >= 64) { error=L"Invalid inference GPU index."; return false; }
        if (path.empty()) { clearModel(); return true; }
        if (!std::filesystem::exists(path)) { error = L"The selected model file no longer exists."; return false; }
        auto extension=std::filesystem::path(path).extension().wstring();
        std::transform(extension.begin(),extension.end(),extension.begin(),[](wchar_t c){return static_cast<wchar_t>(towlower(c));});
        if (extension == L".vl") {
#if VAPORLOCK_HAS_VL
            try {
                auto model = vaporlock::vl::loadCustomerModel(std::filesystem::path(path));
                const auto adapter = vaporlock::inference::chooseDmlAdapter(deviceIndex);
                auto session = std::make_unique<vaporlock::vl::ImageSession>(std::move(model),
                    vaporlock::vl::GpuAdapterLuid{adapter.luid.LowPart, adapter.luid.HighPart});
                if (gpuCapture) {
                    try {
                        session->prepareTexturePipelines();
                    } catch (const vaporlock::vl::ModelError&) {
                        // Inference will report a transport failure and fall back
                        // to the captured pixels if texture preparation still fails.
                    }
                }
                clearModel();
                m_modelPath = path;
                m_inferenceDevice = static_cast<int>(adapter.legacyIndex);
                m_usingCudaDevice = false;
                m_providerName = L".vl D3D12";
                m_deviceName = session->adapterName();
                m_vlSession = std::move(session);
                return true;
            } catch (const std::exception& e) {
                error = narrowToWide(e.what());
                return false;
            }
#else
            error = L"Open the VaporLock DirectML engine to run .vl models.";
            return false;
#endif
        }
        if (extension != L".onnx") { error = L"Choose a supported model file (.onnx or .vl)."; return false; }
        clearModel();
        m_inferenceDevice = requestedProvider==InferenceProvider::Cpu ? -1 : std::max(0,deviceIndex);
        m_usingCudaDevice = requestedProvider==InferenceProvider::Cuda || requestedProvider==InferenceProvider::TensorRtRtx;
#if VAPORLOCK_HAS_CUDA_PREPROCESS
        if(m_usingCudaDevice) {
            std::string name;
            if(!vaporlock::cuda::selectDevice(m_inferenceDevice,name)) {
                error=L"The selected CUDA GPU is unavailable or incompatible. Choose another inference GPU."; return false;
            }
            m_deviceName=narrowToWide(name);
        }
#endif
#if !VAPORLOCK_HAS_CUDA_PREPROCESS
        (void)cudaPreprocess;
#endif
#if VAPORLOCK_HAS_ONNXRUNTIME
        if (!initializeOrtRuntime(error)) return false;
        try {
            if(m_usingCudaDevice && m_deviceName.empty()) m_deviceName=narrowToWide(vaporlock::inference::cudaDeviceName(m_inferenceDevice));
            auto environment = std::make_unique<Ort::Env>(ORT_LOGGING_LEVEL_WARNING, "VaporLock");
            m_cpuPlacement.configure(requestedProvider==InferenceProvider::Cpu ? cpuSets : L"");
            Ort::SessionOptions options;
#if VAPORLOCK_HAS_CUDA
            bool tryCudaReplay = false;
#endif
            options.SetGraphOptimizationLevel(GraphOptimizationLevel::ORT_ENABLE_ALL);
            if (intraOpThreads > 0) options.SetIntraOpNumThreads(intraOpThreads);
            if (interOpThreads > 0) options.SetInterOpNumThreads(interOpThreads);
            if(requestedProvider==InferenceProvider::Cpu) m_cpuPlacement.options(options,intraOpThreads);
#if VAPORLOCK_FORCE_DML
            (void)requestedProvider;
            (void)cudaGraphReplay;
            (void)cudaPreprocess;
            options.DisableMemPattern();
            options.SetExecutionMode(ExecutionMode::ORT_SEQUENTIAL);
            const OrtDmlApi* dmlApi = nullptr;
            Ort::ThrowOnError(Ort::GetApi().GetExecutionProviderApi(
                "DML", ORT_API_VERSION, reinterpret_cast<const void**>(&dmlApi)));
            if (!dmlApi) throw std::runtime_error("The private ONNX Runtime does not expose the DirectML provider API.");
            const auto dmlAdapter = vaporlock::inference::chooseDmlAdapter(deviceIndex);
            m_inferenceDevice = static_cast<int>(dmlAdapter.legacyIndex);
            Ort::ThrowOnError(dmlApi->SessionOptionsAppendExecutionProvider_DML(options, dmlAdapter.legacyIndex));
            if (gpuCapture) {
                try {
                    auto bridge = std::make_unique<vaporlock::inference::DmlTextureInput>();
                    bridge->attach(dmlApi, options);
                    m_dmlTexture = std::move(bridge);
                } catch (const std::exception& ex) {
                    std::cerr << "DirectML GPU capture unavailable: " << ex.what() << '\n';
                }
            }
            const std::wstring providerName = L"DirectML";
#else
            std::wstring providerName = L"CPU";
#if VAPORLOCK_FORCE_TENSORRT_RTX
            (void)cudaGraphReplay;
            if (requestedProvider == InferenceProvider::TensorRtRtx) {
                providerName = L"TensorRT RTX";
                options.SetGraphOptimizationLevel(GraphOptimizationLevel::ORT_DISABLE_ALL);
                options.SetIntraOpNumThreads(1);
                options.SetInterOpNumThreads(1);
                options.AddConfigEntry("session.intra_op.allow_spinning", "0");
                options.AddConfigEntry("session.inter_op.allow_spinning", "0");
            } else if (requestedProvider == InferenceProvider::DirectMl) {
                error = L"DirectML uses the VaporLockDml engine. Choose DirectML from the control center so it launches that engine.";
                return false;
            } else if (requestedProvider != InferenceProvider::Cpu) {
                error = L"This TensorRT RTX engine accepts only TensorRT RTX or CPU.";
                return false;
            }
#else
#if VAPORLOCK_HAS_CUDA
            if (requestedProvider == InferenceProvider::Cuda) {
                tryCudaReplay = cudaGraphReplay;
                providerName = L"CUDA";
            } else if (requestedProvider == InferenceProvider::DirectMl) {
                error = L"DirectML uses the VaporLockDml engine. Choose DirectML from the control center so it launches that engine.";
                return false;
            }
#else
            (void)cudaGraphReplay;
            (void)cudaPreprocess;
            if (requestedProvider != InferenceProvider::Cpu) {
                error = L"This Vapor Lock engine was built without the requested inference provider.";
                return false;
            }
#endif
#endif
#endif
            const auto [preferredWidth, preferredHeight] = preferredSize;
#if VAPORLOCK_FORCE_DML
            auto session = std::make_unique<Ort::Session>(
                vaporlock::inference::openSpecializedImageSession(*environment, path.c_str(), options,
                    preferredWidth, preferredHeight, &m_dynamicAxes));
            if (m_dmlTexture) {
                try {
                    m_dmlTexture->bindSession(*session);
                } catch (const std::exception& ex) {
                    std::cerr << "DirectML GPU capture unavailable: " << ex.what() << '\n';
                    m_dmlTexture.reset();
                }
            }
#else
            std::unique_ptr<Ort::Session> session;
#if VAPORLOCK_HAS_CUDA
            if (requestedProvider == InferenceProvider::Cuda) {
                auto regularOptions = options.Clone();
                vaporlock::inference::appendCudaProvider(regularOptions, m_inferenceDevice, false);
                if (tryCudaReplay) {
                    try {
                        auto graphOptions = options.Clone();
#if ORT_API_VERSION >= 22 && !defined(ORT_MINIMAL_BUILD)
                        vaporlock::inference::specializeImageInput(*environment, path.c_str(),
                            preferredWidth, preferredHeight, graphOptions, &m_dynamicAxes);
#endif
                        vaporlock::inference::appendCudaProvider(graphOptions, m_inferenceDevice, true);
                        session = std::make_unique<Ort::Session>(*environment, path.c_str(), graphOptions);
                    } catch (const Ort::Exception&) {
                        tryCudaReplay = false;
                    }
                }
                if (!session) {
                    session = std::make_unique<Ort::Session>(vaporlock::inference::openSpecializedImageSession(
                        *environment, path.c_str(), regularOptions, preferredWidth, preferredHeight, &m_dynamicAxes));
                    if (cudaGraphReplay) providerName += L" (graph replay unavailable for this model)";
                }
            }
#endif
            if (!session) session = std::make_unique<Ort::Session>(*environment, path.c_str(), options);
#endif
            if (session->GetInputCount() < 1 || session->GetOutputCount() < 1) {
                error = L"A supported detector must expose at least one image input and one output (found "
                        + std::to_wstring(session->GetInputCount()) + L" input(s), "
                        + std::to_wstring(session->GetOutputCount()) + L" output(s)).";
                return false;
            }
            Ort::AllocatorWithDefaultOptions allocator;
            std::string selectedInputName;
            std::vector<int64_t> selectedInputShape;
            ONNXTensorElementDataType selectedInputType = ONNX_TENSOR_ELEMENT_DATA_TYPE_UNDEFINED;
            bool foundImageInput = false;
            std::wstring discoveredInputs;
            for (std::size_t index = 0; index < session->GetInputCount(); ++index) {
                auto inputName = session->GetInputNameAllocated(index, allocator);
                const auto inputType = session->GetInputTypeInfo(index);
                if (!discoveredInputs.empty()) discoveredInputs += L", ";
                discoveredInputs += narrowToWide(inputName.get());
                if (inputType.GetONNXType() != ONNX_TYPE_TENSOR) continue;
                const auto candidate = inputType.GetTensorTypeAndShapeInfo();
                const auto candidateShape = candidate.GetShape();
                const bool nchwCandidate = candidateShape.size() == 4 && candidateShape[1] == 3;
                const bool nhwcCandidate = candidateShape.size() == 4 && candidateShape[3] == 3;
                if (!foundImageInput && (nchwCandidate || nhwcCandidate)) {
                    selectedInputName = inputName.get();
                    selectedInputShape = candidateShape;
                    selectedInputType = candidate.GetElementType();
                    foundImageInput = true;
                }
            }
            if (!foundImageInput) {
                error = L"This model does not expose a four-dimensional NCHW or NHWC, three-channel image input. Inputs found: "
                        + (discoveredInputs.empty() ? L"none" : discoveredInputs) + L".";
                return false;
            }
            std::vector<std::string> outputNames;
            std::vector<std::vector<int64_t>> outputShapes;
            int detectionOutputIndex = -1;
            int prototypeOutputIndex = -1;
            int semanticOutputIndex = -1;
            int maskChannels = 0;
            for (std::size_t index = 0; index < session->GetOutputCount(); ++index) {
                auto outputName = session->GetOutputNameAllocated(index, allocator);
                outputNames.emplace_back(outputName.get());
                const auto outputType = session->GetOutputTypeInfo(index);
                std::vector<int64_t> outputShape;
                if (outputType.GetONNXType() == ONNX_TYPE_TENSOR) outputShape = outputType.GetTensorTypeAndShapeInfo().GetShape();
                if ((outputShape.size() == 2 || outputShape.size() == 3) && detectionOutputIndex < 0) detectionOutputIndex = static_cast<int>(index);
                if (outputShape.size() == 4 && prototypeOutputIndex < 0 && outputShape.size() > 1 && outputShape[1] > 0) {
                    prototypeOutputIndex = static_cast<int>(index);
                    maskChannels = static_cast<int>(outputShape[1]);
                }
                outputShapes.push_back(std::move(outputShape));
            }
            if (detectionOutputIndex < 0 && prototypeOutputIndex >= 0) {
                semanticOutputIndex = prototypeOutputIndex;
                prototypeOutputIndex = -1;
                maskChannels = 0;
            }
            const auto& shape = selectedInputShape;
            const auto inputType = selectedInputType;
            std::wstring shapeDescription = L"[";
            for (std::size_t index = 0; index < shape.size(); ++index) {
                if (index) shapeDescription += L", ";
                shapeDescription += shape[index] > 0 ? std::to_wstring(shape[index]) : L"dynamic";
            }
            shapeDescription += L"]";
            int modelClassCount = -1;
            bool modelEndToEnd = false;
            bool modelNormalizedCoordinates = false;
            std::vector<std::wstring> modelLabels;
            try {
                auto names = session->GetModelMetadata().LookupCustomMetadataMapAllocated("names", allocator);
                if (names && names.get()) {
                    modelLabels = modelClassNames(narrowToWide(names.get()));
                    if (!modelLabels.empty()) modelClassCount = static_cast<int>(modelLabels.size());
                }
            } catch (const std::exception&) {
                // Class metadata is optional. Shape/runtime validation remains authoritative.
            }
            try {
                auto endToEnd = session->GetModelMetadata().LookupCustomMetadataMapAllocated("end2end", allocator);
                if (endToEnd && endToEnd.get()) {
                    std::string value(endToEnd.get());
                    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char character) {
                        return static_cast<char>(std::tolower(character));
                    });
                    modelEndToEnd = value == "true" || value == "1" || value == "yes";
                }
            } catch (const std::exception&) {
                // End-to-end metadata is optional; the value probe remains available.
            }
            const bool channelsFirstCandidate = shape.size() == 4 && shape[1] == 3;
            try {
                auto units = session->GetModelMetadata().LookupCustomMetadataMapAllocated("coordinate_units", allocator);
                if (units && units.get()) modelNormalizedCoordinates = std::string(units.get()) == "normalized";
            } catch (const std::exception&) {
                // Standard YOLO exports use pixels when no unit metadata exists.
            }
            // A specialized spatial axis can also equal three. Use the original
            // model layout to distinguish it from the channel dimension.
            const bool nhwc = shape.size() == 4 && shape[3] == 3 &&
                (!channelsFirstCandidate || m_dynamicAxes.channelsLast);
            const bool nchw = channelsFirstCandidate && !nhwc;
            if (!nchw && !nhwc) {
                error = L"This detector needs one four-dimensional NCHW or NHWC, three-channel image input; found shape "
                        + shapeDescription + L".";
                return false;
            }
            if (inputType != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT && inputType != ONNX_TENSOR_ELEMENT_DATA_TYPE_UINT8) {
                error = L"This detector supports float or uint8 image inputs. This model uses an unsupported input type.";
                return false;
            }
            const auto rawAxes = vaporlock::inference::dynamicImageAxes(shape);
            m_dynamicAxes.width |= rawAxes.width;
            m_dynamicAxes.height |= rawAxes.height;
            const auto declaredWidth = shape[nchw ? 3 : 2], declaredHeight = shape[nchw ? 2 : 1];
            const auto width = declaredWidth > 0 ? declaredWidth : preferredWidth;
            const auto height = declaredHeight > 0 ? declaredHeight : preferredHeight;
            if (width > INT_MAX || height > INT_MAX)
                throw std::invalid_argument("Image input dimensions exceed the supported range.");
            const auto inputWidth = static_cast<int>(width), inputHeight = static_cast<int>(height);
            if (inputWidth <= 0 || inputHeight <= 0) {
                error = L"The model input dimensions could not be resolved.";
                return false;
            }

            m_inputName = std::move(selectedInputName);
            m_outputNames = std::move(outputNames);
            m_inputHeight = inputHeight;
            m_inputWidth = inputWidth;
            m_inputNhwc = nhwc;
            m_inputShape = nhwc ? std::array<int64_t, 4>{1, m_inputHeight, m_inputWidth, 3}
                                : std::array<int64_t, 4>{1, 3, m_inputHeight, m_inputWidth};
            vaporlock::inference::checkedTensorElements(m_inputShape.data(), m_inputShape.size());
            m_inputType = inputType;
            m_modelClassCount = modelClassCount;
            m_modelEndToEnd = modelEndToEnd;
            m_modelNormalizedCoordinates = modelNormalizedCoordinates;
            m_modelLabels = std::move(modelLabels);
            m_outputShapes = std::move(outputShapes);
            m_detectionOutputIndex = detectionOutputIndex;
            m_prototypeOutputIndex = prototypeOutputIndex;
            m_semanticOutputIndex = semanticOutputIndex;
            m_maskChannels = maskChannels;
#if VAPORLOCK_FORCE_TENSORRT_RTX
            if (requestedProvider == InferenceProvider::TensorRtRtx) {
                if (inputType != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT) {
                    error = L"TensorRT RTX currently requires a float image-input model.";
                    return false;
                }
                auto tensorRt = std::make_unique<vaporlock::tensorrt_rtx::Runtime>();
                if (!tensorRt->load(std::filesystem::path(path), m_inputName, m_outputNames, m_inputShape, error, m_inferenceDevice, trtNativeGraph)) return false;
                m_tensorRt = std::move(tensorRt);
                auto memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
                m_tensorRtViews.reserve(m_outputNames.size());
                for (std::size_t i = 0; i < m_outputNames.size(); ++i) {
                    const auto output = m_tensorRt->outputBuffer(i);
                    m_tensorRtViews.emplace_back(Ort::Value::CreateTensor<float>(memory, output.values.data(), output.values.size(),
                                                                                 output.shape.data(), output.shape.size()));
                }
#if VAPORLOCK_HAS_CUDA_PREPROCESS
                if (gpuCapture && cudaPreprocess)
                    m_trtTexture = std::make_unique<vaporlock::cuda::TrtTextureInput>(m_tensorRt->stream());
#endif
            }
#endif
#if VAPORLOCK_HAS_CUDA_PREPROCESS
            m_cudaPreprocessEnabled = (requestedProvider == InferenceProvider::Cuda || requestedProvider == InferenceProvider::TensorRtRtx)
                && cudaPreprocess && !m_inputNhwc && inputType == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT;
            if (m_cudaPreprocessEnabled) providerName += L" + GPU preprocess";
#if !VAPORLOCK_FORCE_DML
            else if ((requestedProvider == InferenceProvider::Cuda || requestedProvider == InferenceProvider::TensorRtRtx) && cudaPreprocess)
                providerName += L" + CPU preprocess (GPU preprocessing requires float NCHW input)";
#endif
#elif VAPORLOCK_HAS_CUDA && !VAPORLOCK_FORCE_DML
            if (requestedProvider == InferenceProvider::Cuda && cudaPreprocess)
                providerName += L" + CPU preprocess (GPU preprocessing not included in this engine)";
#endif
            const bool deferCpuInput = gpuCapture && !m_inputNhwc && inputType == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT
                && (requestedProvider == InferenceProvider::DirectMl || requestedProvider == InferenceProvider::TensorRtRtx);
            m_runtime = std::make_unique<vaporlock::inference::Runtime>(
                std::move(environment), std::move(session), m_inputName,
                m_outputNames, m_inputShape, m_inputType, &m_cpuPlacement, deferCpuInput);
#if VAPORLOCK_HAS_CUDA
            if (tryCudaReplay) {
                try {
                    m_runtime->enableCudaGraph(ortRuntimeState().module, m_inferenceDevice);
                } catch (const std::exception&) {
                    // Unsupported graph capture must not block ordinary CUDA.
                    if (!loadModel(path, requestedProvider, intraOpThreads, interOpThreads,
                                   false, cudaPreprocess, error, deviceIndex, cpuSets,
                                   gpuCapture, trtNativeGraph, preferredSize))
                        return false;
                    m_providerName += L" (graph replay unavailable for this model)";
                    return true;
                }
            }
#endif
#if VAPORLOCK_FORCE_TENSORRT_RTX
            if (m_tensorRt) {
                m_runtime->retireMetadataSession();
                m_deviceName = m_tensorRt->deviceName();
#if VAPORLOCK_HAS_CUDA_PREPROCESS
                if (!m_cudaPreprocessEnabled && !cudaPreprocess) providerName += L" + CPU preprocess (GPU preprocessing disabled)";
#else
                providerName += L" + CPU preprocess (GPU preprocessing not included in this engine)";
#endif
            }
#endif
            m_modelPath = path;
            m_providerName = providerName;
#if VAPORLOCK_FORCE_DML
            m_deviceName = dmlAdapter.name;
#endif
            return true;
        } catch (const std::exception& exception) {
            error = L"ONNX Runtime could not open this model: " + narrowToWide(exception.what());
            return false;
        }
#else
        error = L"ONNX Runtime was not found when Vapor Lock was built.";
        return false;
#endif
    }

    bool canResizeCaptureTexture([[maybe_unused]] const AppConfig& config) const noexcept {
#if VAPORLOCK_HAS_VL
        return m_vlSession && !config.requireNativePixels;
#else
        return false;
#endif
    }

    bool canShareWindowCaptureTexture() const noexcept {
#if VAPORLOCK_HAS_VL
        return m_vlSession != nullptr;
#else
        return false;
#endif
    }

    bool supportsCaptureTexture([[maybe_unused]] const AppConfig& config, [[maybe_unused]] int width,
                                [[maybe_unused]] int height) const {
#if VAPORLOCK_FORCE_DML || (VAPORLOCK_FORCE_TENSORRT_RTX && VAPORLOCK_HAS_CUDA_PREPROCESS)
        if (!config.gpuCapture || (!config.captureWindow && (config.hasVideoSource() || config.captureMonitor <= 0))
            || (!config.captureWindow && config.crosshairEnabled) || !config.capturePrivacyMasks.empty()) return false;
#if VAPORLOCK_HAS_VL
        if (m_vlSession) {
            const auto& input = m_vlSession->model().input;
            return vaporlock::video::validDimensions(width, height) &&
                (canResizeCaptureTexture(config) || (width == static_cast<int>(input.width)
                    && height == static_cast<int>(input.height)));
        }
#endif
        return !m_inputNhwc && m_inputType == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT
            && width == m_inputWidth && height == m_inputHeight
#if VAPORLOCK_FORCE_DML
            && m_dmlTexture;
#else
            && m_trtTexture;
#endif
#else
        return false;
#endif
    }

    DetectionBatch<Detection> detectTexture([[maybe_unused]] const DesktopCapture::Frame& frame, [[maybe_unused]] const AppConfig& config,
                                            [[maybe_unused]] CaptureFrameIdentity identity,
                                            [[maybe_unused]] vaporlock::true_capture::Observations* observations = nullptr) {
#if VAPORLOCK_FORCE_DML || (VAPORLOCK_FORCE_TENSORRT_RTX && VAPORLOCK_HAS_CUDA_PREPROCESS)
        if (!frame.texture || !supportsCaptureTexture(config, frame.width(), frame.height()))
            throw std::runtime_error("GPU capture settings changed before inference.");
        validateNativeInput(frame.width(), frame.height(), config);
        DetectionBatch<Detection> batch;
        batch.capture.identity = identity;
        m_feedObserved = false;
#if VAPORLOCK_HAS_VL
        if (m_vlSession) {
            batch.targeting = detectVl(frame.width(), frame.height(), frame.bgra(), config, &batch.capture,
                                       observations, frame.texture);
            return batch;
        }
#endif
        batch.targeting = detectOnnx(frame.width(), frame.height(), frame.bgra(), config, nullptr, frame.texture->texture.Get(), observations);
        if (config.requiresDatasetQualification())
            batch.capture.observeFeed(batch.targeting, config.datasetMinConfidence, m_feedObserved);
        return batch;
#else
        throw std::runtime_error("GPU capture unavailable in this engine.");
#endif
    }

    DetectionBatch<Detection> detectBatch(int width, int height, const std::vector<unsigned char>& bgra,
                                         const AppConfig& config, CaptureFrameIdentity identity,
                                         vaporlock::true_capture::Observations* observations = nullptr) {
        DetectionBatch<Detection> batch;
        batch.capture.identity = identity;
        m_feedObserved = false;
        batch.targeting = detect(width, height, bgra, config, nullptr, observations);
        if (config.requiresDatasetQualification()) {
#if VAPORLOCK_HAS_VL
            if (m_vlSession && m_feedObserved) {
                batch.capture.observed = true;
                batch.capture.qualifies = m_vlCaptureQualifies;
                return batch;
            }
#endif
            // These are the exact current decoded detections, before tracking.
            // Testing every valid score is equivalent to testing their maximum.
            batch.capture.observeFeed(batch.targeting, config.datasetMinConfidence, m_feedObserved);
        }
        return batch;
    }

    std::vector<Detection> detect(int width, int height, const std::vector<unsigned char>& bgra, const AppConfig& config,
                                  CaptureQualification* captureQualification = nullptr,
                                  vaporlock::true_capture::Observations* observations = nullptr) {
        if (captureQualification) {
            captureQualification->observed = captureQualification->qualifies = false;
            if (!config.requiresDatasetQualification()) captureQualification = nullptr;
        }
        prepareFrameInput(width, height, config);
#if VAPORLOCK_HAS_VL
        if (m_vlSession) return detectVl(width, height, bgra, config, captureQualification, observations);
#endif
#if VAPORLOCK_HAS_ONNXRUNTIME
        if (m_runtime && !bgra.empty()) {
            try {
                return detectOnnx(width, height, bgra, config, captureQualification, nullptr, observations);
            } catch (const std::exception& ex) {
                // Some dynamic graphs only discover incompatible spatial dimensions at Run.
                const auto path = m_modelPath;
                auto error = narrowToWide(ex.what());
                if (!tryResizeFallback(path, config, preferredModelSize(config, {width, height}), error))
                    throw std::runtime_error(wideToUtf8(error));
                if (captureQualification) *captureQualification = {};
                if (observations) observations->boxes.clear();
                return detectOnnx(width, height, bgra, config, captureQualification, nullptr, observations);
            }
        }
#else
        (void)bgra;
#endif
        m_preprocessMs = 0.0;
        m_modelMs = 0.0;
        m_postprocessMs = 0.0;
        return simulate(width, height, config);
    }

    std::wstring status() const {
#if VAPORLOCK_HAS_VL
        if (m_vlSession) {
            const auto input = m_vlSession->model().input;
            return L"Model ready: " + std::filesystem::path(m_modelPath).filename().wstring()
                + L" (" + m_providerName + L"; input " + std::to_wstring(input.width) + L" x "
                + std::to_wstring(input.height) + L"; model NMS calibration)";
        }
#endif
#if VAPORLOCK_HAS_ONNXRUNTIME
        if (m_runtime) {
            std::wstring shape;
            const auto& primaryOutputShape = m_detectionOutputIndex >= 0
                ? m_outputShapes[static_cast<std::size_t>(m_detectionOutputIndex)]
                : m_outputShapes.empty() ? std::vector<int64_t>{} : m_outputShapes.front();
            for (const auto dimension : primaryOutputShape) {
                if (!shape.empty()) shape += L" x ";
                shape += dimension > 0 ? std::to_wstring(dimension) : L"dynamic";
            }
            const std::wstring classes = m_modelClassCount > 0 ? L"; class metadata " + std::to_wstring(m_modelClassCount) : L"; no class-count metadata";
            std::wstring layout = m_prototypeOutputIndex >= 0 ? L"; instance segmentation" : m_semanticOutputIndex >= 0 ? L"; semantic segmentation" : L"";
            if (m_modelEndToEnd) layout += L"; end-to-end xyxy output";
            return L"Model ready: " + std::filesystem::path(m_modelPath).filename().wstring() + L" (" + m_providerName
                   + (cudaGraphActive() ? L" + CUDA Graph replay" : L"")
                   + L"; input " + std::to_wstring(m_inputWidth) + L" x " + std::to_wstring(m_inputHeight)
                   + (m_inputNhwc ? L" NHWC" : L" NCHW")
                   + (shape.empty() ? L"; non-tensor output" : L"; output " + shape) + classes + layout + L")";
        }
#endif
        return L"No model loaded - test signal active";
    }

    std::optional<float> savedModelConfidence() const noexcept {
#if VAPORLOCK_HAS_VL
        if (m_vlSession) return m_vlSession->model().calibration.confidence;
#endif
        return std::nullopt;
    }

    double preprocessMilliseconds() const { return m_preprocessMs; }
    std::vector<std::string> classNames() const {
#if VAPORLOCK_HAS_VL
        if (m_vlSession) return m_vlSession->model().classes;
#endif
        std::vector<std::string> names;
#if VAPORLOCK_HAS_ONNXRUNTIME
        names.reserve(m_modelLabels.size());
        for (const auto& label : m_modelLabels) names.push_back(wideToUtf8(label));
#endif
        return names;
    }
    double modelMilliseconds() const { return m_modelMs; }
    double postprocessMilliseconds() const { return m_postprocessMs; }
    bool usedDirectCaptureTexture() const noexcept {
#if VAPORLOCK_HAS_VL
        return m_vlSession && m_vlDirectCapture;
#else
        return false;
#endif
    }
    const std::wstring& deviceName() const noexcept { return m_deviceName; }
    int deviceIndex() const noexcept { return m_inferenceDevice; }
    std::pair<int, int> onnxInputSize() const noexcept {
#if VAPORLOCK_HAS_VL
        if (m_vlSession) {
            const auto input = m_vlSession->model().input;
            return {static_cast<int>(input.width), static_cast<int>(input.height)};
        }
#endif
#if VAPORLOCK_HAS_ONNXRUNTIME
        if (m_runtime) return {m_inputWidth, m_inputHeight};
#endif
        return {0, 0};
    }
    void validateNativeInput(int width, int height, const AppConfig& config) const {
        if (!config.requireNativePixels || m_modelPath.empty()) return;
        validateNativeFrameSize(config, {width, height}, onnxInputSize());
    }

    void prepareFrameInput(int width, int height, const AppConfig& config) {
#if VAPORLOCK_HAS_ONNXRUNTIME
        const auto desired = preferredModelSize(config, {width, height});
        if ((config.requireNativePixels || m_resizeFallbackFor != desired) &&
            ((m_dynamicAxes.width && desired.first != m_inputWidth) ||
             (m_dynamicAxes.height && desired.second != m_inputHeight))) {
            const auto path = m_modelPath; // Reload clears the currently loaded model.
            std::wstring error;
            if (!loadConfiguredModel(path, config, {width, height}, error))
                throw std::runtime_error(wideToUtf8(error));
        }
#endif
        validateNativeInput(width, height, config);
    }

#if VAPORLOCK_HAS_ONNXRUNTIME
    bool tryResizeFallback(const std::wstring& path, const AppConfig& config,
                           std::pair<int, int> requested, std::wstring& error) {
        // The previous runtime used 640 on each free axis. Keep that working option
        // for resize-enabled crops a backend cannot compile or run at their own size.
        if (config.requireNativePixels || m_resizeFallbackFor == requested ||
            ((!m_dynamicAxes.width || requested.first == 640) &&
             (!m_dynamicAxes.height || requested.second == 640))) return false;
        std::wstring fallbackError;
        if (!loadConfiguredModel(path, config, {640, 640}, fallbackError)) {
            error += L" Resize fallback also failed: " + fallbackError;
            return false;
        }
        m_resizeFallbackFor = requested;
        std::cerr << "Model could not use " << requested.first << " x " << requested.second
                  << ". Resizing to " << m_inputWidth << " x " << m_inputHeight << ". "
                  << wideToUtf8(error) << '\n';
        error.clear();
        return true;
    }
#endif
    bool cudaGraphActive() const noexcept {
#if VAPORLOCK_HAS_ONNXRUNTIME && VAPORLOCK_HAS_CUDA
        return m_runtime && m_runtime->cudaGraphActive();
#else
        return false;
#endif
    }
    bool trtStreamCapturable() const noexcept {
#if VAPORLOCK_FORCE_TENSORRT_RTX
        return m_tensorRt && m_tensorRt->graphCapturable();
#else
        return false;
#endif
    }
    const char* trtNativeReplayStatus() const noexcept {
#if VAPORLOCK_FORCE_TENSORRT_RTX
        if (m_tensorRt) return m_tensorRt->nativeReplayStatus();
#endif
        return "off";
    }
    int cpuPlacementCount() const noexcept {
#if VAPORLOCK_HAS_ONNXRUNTIME
        return static_cast<int>(m_cpuPlacement.ids.size());
#else
        return 0;
#endif
    }

private:
#if VAPORLOCK_HAS_VL
    std::vector<Detection> detectVl(int width, int height, const std::vector<unsigned char>& bgra,
                                   const AppConfig& config, CaptureQualification* qualification,
                                   vaporlock::true_capture::Observations* observations,
                                   const std::shared_ptr<vaporlock::capture::TextureFrame>& texture = {}) {
        if (width <= 0 || height <= 0) throw std::runtime_error("The .vl frame dimensions are invalid.");
        const bool qualify = config.requiresDatasetQualification();
        double score = qualify ? std::min(config.confidence, config.datasetMinConfidence) : config.confidence;
        if (observations) score = std::min(score, vaporlock::true_capture::minimumScore);
        auto prediction = texture
            ? m_vlSession->predictTexture({texture->texture.Get(), texture->sharedHandle, texture},
                                          config.letterbox, static_cast<float>(score))
            : m_vlSession->predict({bgra, static_cast<std::uint32_t>(width), static_cast<std::uint32_t>(height)},
                                   config.letterbox, static_cast<float>(score));
        m_preprocessMs = prediction.preprocessingMs;
        m_modelMs = prediction.modelMs;
        m_postprocessMs = prediction.postprocessingMs;
        m_vlDirectCapture = prediction.directCaptureTexture;
        CaptureQualification observed;
        observed.observed = qualify;
        std::vector<Detection> detections;
        for (const auto& box : prediction.detections) {
            const auto label = static_cast<int>(box.classId);
            const bool allowed = classAllowed(config.classFilter, label);
            observed.observe(box.score, config.datasetMinConfidence, allowed, box.left, box.top, box.right, box.bottom);
            if (observations && observations->boxes.size() < static_cast<std::size_t>(config.maxDetections))
                observations->observe(label, box.score, box.left, box.top, box.right - box.left, box.bottom - box.top);
            if (!allowed || box.score < static_cast<float>(config.confidence) ||
                detections.size() >= static_cast<std::size_t>(config.maxDetections)) continue;
            Detection detection;
            detection.box = {box.left, box.top, box.right - box.left, box.bottom - box.top};
            detection.classId = label;
            detection.confidence = box.score;
            detection.label = narrowToWide(m_vlSession->model().classes[box.classId]);
            detections.push_back(std::move(detection));
        }
        m_feedObserved = observed.observed;
        m_vlCaptureQualifies = observed.qualifies;
        if (qualification) {
            qualification->observed = observed.observed;
            qualification->qualifies = observed.qualifies;
        }
        return detections;
    }
#endif

    std::vector<Detection> simulate(int width, int height, const AppConfig& config) {
        const double t = std::chrono::duration<double>(std::chrono::steady_clock::now() - m_started).count();
        std::vector<Detection> detections;
        Detection primary;
        primary.box = {(std::sin(t * 0.85) * 0.34 + 0.5) * width - width * 0.045, (std::cos(t * 0.60) * 0.27 + 0.5) * height - height * 0.065, width * 0.09, height * 0.13};
        primary.confidence = 0.86;
        primary.classId = 0;
        primary.label = L"test-object";
        if (primary.confidence >= config.confidence && classAllowed(config.classFilter, 0)) detections.push_back(primary);
        Detection secondary;
        secondary.box = {width * 0.15, height * 0.18, width * 0.07, height * 0.10};
        secondary.confidence = 0.61;
        secondary.classId = 1;
        secondary.label = L"reference";
        if (secondary.confidence >= config.confidence && classAllowed(config.classFilter, 1)) detections.push_back(secondary);
        return detections;
    }

#if VAPORLOCK_HAS_ONNXRUNTIME
    std::vector<Detection> detectOnnx(int width, int height, const std::vector<unsigned char>& bgra, const AppConfig& config,
                                      CaptureQualification* captureQualification, ID3D11Texture2D* texture = nullptr,
                                      vaporlock::true_capture::Observations* observations = nullptr) {
#if VAPORLOCK_HAS_CUDA_PREPROCESS
        if(m_usingCudaDevice && !vaporlock::cuda::activateDevice(m_inferenceDevice))
            throw std::runtime_error("The selected CUDA GPU is no longer available.");
#endif
        if (width <= 0 || height <= 0 || (!texture && bgra.size() != static_cast<std::size_t>(width) * height * 4U)) {
            throw std::runtime_error("Desktop capture returned an invalid frame.");
        }
        const auto started = std::chrono::steady_clock::now();
        const Transform transform = makeTransform(width, height, config.letterbox);
#if VAPORLOCK_FORCE_DML
        const Ort::Value* dmlInput = nullptr;
        if (texture) {
            const D3D11_BOX crop{0, 0, 0, static_cast<UINT>(width), static_cast<UINT>(height), 1};
            dmlInput = &m_dmlTexture->prepare(texture, crop);
        }
#endif
#if VAPORLOCK_FORCE_TENSORRT_RTX && VAPORLOCK_HAS_CUDA_PREPROCESS
        if (texture) {
            std::wstring error;
            if (!m_trtTexture->prepare(texture, 0, 0, width, height, m_inferenceDevice, error))
                throw std::runtime_error(wideToUtf8(error));
        }
#endif
#if VAPORLOCK_HAS_CUDA_PREPROCESS
        // Strict mode uses the exact RGB copy path, including with a CUDA model.
        const bool useCudaPreprocess = !texture && m_cudaPreprocessEnabled && !config.requireNativePixels;
        if (useCudaPreprocess && (!vaporlock::cuda::ensureBuffers(m_cudaBgra, m_cudaBgraCapacity, m_cudaChw, m_cudaChwCapacity, width, height, m_inputWidth, m_inputHeight) ||
                                  !vaporlock::cuda::preprocessBgra(bgra.data(), m_cudaBgra, m_cudaChw, width, height, m_inputWidth, m_inputHeight, config.letterbox))) {
            throw std::runtime_error("CUDA preprocessing failed. Disable CUDA preprocessing to use the CPU image-preprocessing path.");
        }
#else
        const bool useCudaPreprocess = false;
#endif
        if (!texture && !useCudaPreprocess) preprocess(width, height, bgra, transform);
        const auto afterPreprocess = std::chrono::steady_clock::now();
        const std::vector<Ort::Value>* outputValues = nullptr;
#if VAPORLOCK_FORCE_TENSORRT_RTX
        if (m_tensorRt) {
            std::wstring tensorRtError;
            float* tensorRtInput = nullptr;
            std::size_t tensorRtCapacity = 0;
#if VAPORLOCK_HAS_CUDA_PREPROCESS
            if (texture) { tensorRtInput = m_trtTexture->data(); tensorRtCapacity = m_trtTexture->elements(); }
            else if (useCudaPreprocess) { tensorRtInput = m_cudaChw; tensorRtCapacity = m_cudaChwCapacity; }
#endif
            if (!m_tensorRt->run(m_runtime->preparedFloats(), tensorRtError, tensorRtInput, tensorRtCapacity))
                throw std::runtime_error(wideToUtf8(tensorRtError));
            outputValues = &m_tensorRtViews;
        } else
#endif
#if VAPORLOCK_FORCE_DML
        if (dmlInput) outputValues = &m_runtime->runGpuInput(*dmlInput);
        else
#endif
        if (useCudaPreprocess) {
#if VAPORLOCK_HAS_CUDA_PREPROCESS
            outputValues = &m_runtime->run(m_cudaChw, m_cudaChwCapacity,m_inferenceDevice);
#endif
        } else outputValues = &m_runtime->run();
        if (!outputValues) throw std::runtime_error("Inference did not produce a completed output set.");
        const auto& outputs = *outputValues;
        const auto afterModel = std::chrono::steady_clock::now();
        m_preprocessMs = std::chrono::duration<double, std::milli>(afterPreprocess - started).count();
        m_modelMs = std::chrono::duration<double, std::milli>(afterModel - afterPreprocess).count();
        const auto finish = [&](std::vector<Detection> result) {
            m_postprocessMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - afterModel).count();
            return result;
        };
        if (m_detectionOutputIndex < 0) {
            if (m_semanticOutputIndex >= 0 && static_cast<std::size_t>(m_semanticOutputIndex) < outputs.size()) {
                return finish(decodeSemanticMasks(outputs[static_cast<std::size_t>(m_semanticOutputIndex)], transform, width, height, config, captureQualification, observations));
            }
            return finish({});
        }
        if (static_cast<std::size_t>(m_detectionOutputIndex) >= outputs.size()
            || !outputs[static_cast<std::size_t>(m_detectionOutputIndex)].IsTensor()) return finish({});
        const auto& detectionOutput = outputs[static_cast<std::size_t>(m_detectionOutputIndex)];
        const auto information = detectionOutput.GetTensorTypeAndShapeInfo();
        if (information.GetElementType() != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT) return finish({});
        const auto outputShape = information.GetShape();
        if (outputShape.size() != 2 && outputShape.size() != 3) return finish({});
        const int64_t first = outputShape.size() == 3 ? outputShape[1] : outputShape[0];
        const int64_t second = outputShape.size() == 3 ? outputShape[2] : outputShape[1];
        const int maskChannels = m_prototypeOutputIndex >= 0 ? m_maskChannels : 0;
        const bool transposed = modelOutputTransposed(first, second, m_modelClassCount, maskChannels, config.modelOutputFormat, m_modelEndToEnd);
        const int rows = static_cast<int>(transposed ? second : first);
        const int columns = static_cast<int>(transposed ? first : second);
        if (rows < 0 || columns < 5) return finish({});
        const float* values = detectionOutput.GetTensorData<float>();
        const bool feedObserved = config.requiresDatasetQualification()
            && captureTensorElements(outputShape, information.GetElementCount(), outputShape.size() == 3)
            && std::all_of(values, values + information.GetElementCount(), [](float value) { return std::isfinite(value); });
        auto at = [&](int row, int column) { return modelOutputValue(values, rows, columns, transposed, row, column); };
        ModelOutputLayout layout = resolveModelOutputLayout(columns, m_modelClassCount, config.modelOutputFormat);
        if (config.modelOutputFormat == 0 && maskChannels > 0 && m_modelClassCount > 0) {
            if (columns == m_modelClassCount + maskChannels + 4) layout = {false, false};
            else if (columns == m_modelClassCount + maskChannels + 5) layout = {false, true};
        }
        if (config.modelOutputFormat == 0 && columns == 6 + maskChannels
            && (m_modelEndToEnd || looksLikeEndToEndOutput(values, rows, columns, transposed, m_modelClassCount))) {
            layout = {true, false};
        }
        const bool endToEnd = layout.endToEnd;
        const bool objectness = layout.objectness;
        if (endToEnd && columns < 6) return finish({});
        if (rows == 0) {
            m_feedObserved = config.requiresDatasetQualification()
                && information.GetElementCount() == 0 && columns <= 8197
                && (outputShape.size() == 2 || outputShape[0] == 1);
            return finish({});
        }
        m_feedObserved = feedObserved && rows <= 1048576 && columns <= 8197;
        const int activeMaskChannels = maskChannels;
        const bool normalizedCoordinates = config.modelCoordinateUnits == 2
            || (config.modelCoordinateUnits == 0 && m_modelNormalizedCoordinates);
        const auto captureRows = transposed ? second : first;
        const auto captureColumns = transposed ? first : second;
        const std::int64_t inferredCaptureClasses = (captureColumns > 0 && captureColumns <= 8197
            && activeMaskChannels >= 0 && activeMaskChannels <= 4096)
                ? captureColumns - (objectness ? 5 : 4) - activeMaskChannels : 0;
        const std::int64_t captureClassCount = endToEnd ? 4096
            : (m_modelClassCount > 0 ? std::min<std::int64_t>(m_modelClassCount, inferredCaptureClasses) : inferredCaptureClasses);
        if (captureQualification) {
            std::size_t sourceBytes = 0;
            // Postprocessed/end-to-end rows may already suppress candidates at
            // an internal cutoff. Do not claim an independent lower cutoff.
            captureQualification->observed = (!endToEnd && captureRows > 0 && captureRows <= 1048576
                && captureColumns > 0 && captureColumns <= 8197 && captureClassCount > 0 && captureClassCount <= 4096
                && activeMaskChannels >= 0 && activeMaskChannels <= 4096
                && captureTensorElements(outputShape, information.GetElementCount(), outputShape.size() == 3)
                && captureBgraBytes(width, height, bgra.size(), sourceBytes));
        }
        struct DecodedCandidate {
            RectF box;
            float confidence;
            int classId;
            int row, maskStart;
        };
        const auto classFilter = parseDetectionClassFilter(config.classFilter);
        std::vector<DecodedCandidate> candidates;
        std::vector<DecodedCandidate> captureOnly;
        const double decodeThreshold = observations ? std::min(config.confidence, vaporlock::true_capture::minimumScore) : config.confidence;
        candidates.reserve(static_cast<std::size_t>(rows));
        for (int row = 0; row < rows; ++row) {
            float x1, y1, x2, y2, score;
            int classId = 0;
            int maskStart = 0;
            bool captureClassFactsValid = true;
            if (endToEnd) {
                const float rawClassId = at(row, 5);
                if (!std::isfinite(rawClassId) || rawClassId < 0.0F || rawClassId >= 4096.0F
                    || std::abs(rawClassId - std::round(rawClassId)) > 0.001F) continue;
                x1 = at(row, 0); y1 = at(row, 1); x2 = at(row, 2); y2 = at(row, 3); score = at(row, 4); classId = static_cast<int>(std::lround(rawClassId));
                if (columns < 6 + activeMaskChannels) throw std::runtime_error("End-to-end segmentation output is missing mask coefficients.");
                maskStart = 6;
            } else {
                const float centerX = at(row, 0), centerY = at(row, 1), boxWidth = at(row, 2), boxHeight = at(row, 3);
                const int classStart = objectness ? 5 : 4;
                const int inferredClassCount = columns - classStart - activeMaskChannels;
                const int classCount = m_modelClassCount > 0 ? std::min(m_modelClassCount, inferredClassCount) : inferredClassCount;
                if (classCount <= 0) continue;
                float classScore = -1.0F;
                for (int column = classStart; column < classStart + classCount; ++column) {
                    if (at(row, column) > classScore) { classScore = at(row, column); classId = column - classStart; }
                }
                score = objectness ? at(row, 4) * classScore : classScore;
                captureClassFactsValid = std::isfinite(classScore) && classScore >= 0.0F && classScore <= 1.0F
                    && (!objectness || (std::isfinite(at(row, 4)) && at(row, 4) >= 0.0F && at(row, 4) <= 1.0F));
                x1 = centerX - boxWidth * 0.5F; y1 = centerY - boxHeight * 0.5F;
                x2 = centerX + boxWidth * 0.5F; y2 = centerY + boxHeight * 0.5F;
                maskStart = classStart + classCount;
            }
            // Same inference's raw candidate, before the independent targeting
            // cutoff/NMS. No low-confidence Detection/mask/annotation allocation.
            if (captureQualification && captureQualification->observed && captureClassFactsValid
                && std::isfinite(x1) && std::isfinite(y1) && std::isfinite(x2) && std::isfinite(y2)) {
                float captureX1 = x1, captureY1 = y1, captureX2 = x2, captureY2 = y2;
                if (normalizedCoordinates) {
                    captureX1 *= m_inputWidth; captureX2 *= m_inputWidth;
                    captureY1 *= m_inputHeight; captureY2 *= m_inputHeight;
                }
                captureX1 = std::clamp((captureX1 - transform.padX) / transform.scaleX, 0.0F, static_cast<float>(width));
                captureX2 = std::clamp((captureX2 - transform.padX) / transform.scaleX, 0.0F, static_cast<float>(width));
                captureY1 = std::clamp((captureY1 - transform.padY) / transform.scaleY, 0.0F, static_cast<float>(height));
                captureY2 = std::clamp((captureY2 - transform.padY) / transform.scaleY, 0.0F, static_cast<float>(height));
                captureQualification->observe(score, config.datasetMinConfidence,
                    classId >= 0 && classFilter.accepts(classId), captureX1, captureY1, captureX2, captureY2);
            }
            if (!std::isfinite(x1) || !std::isfinite(y1) || !std::isfinite(x2) || !std::isfinite(y2)
                || !std::isfinite(score) || score < decodeThreshold || score > 1.0001F
                || classId < 0 || !classFilter.accepts(classId)) continue;
            if (normalizedCoordinates) {
                x1 *= m_inputWidth; x2 *= m_inputWidth; y1 *= m_inputHeight; y2 *= m_inputHeight;
            }
            x1 = std::clamp((x1 - transform.padX) / transform.scaleX, 0.0F, static_cast<float>(width));
            x2 = std::clamp((x2 - transform.padX) / transform.scaleX, 0.0F, static_cast<float>(width));
            y1 = std::clamp((y1 - transform.padY) / transform.scaleY, 0.0F, static_cast<float>(height));
            y2 = std::clamp((y2 - transform.padY) / transform.scaleY, 0.0F, static_cast<float>(height));
            if (x2 <= x1 || y2 <= y1) continue;
            auto& destination = score < config.confidence ? captureOnly : candidates;
            destination.push_back({{x1, y1, x2 - x1, y2 - y1}, score, classId, row, maskStart});
        }
        std::sort(candidates.begin(), candidates.end(), [](const auto& left, const auto& right) {
            return left.confidence > right.confidence;
        });
        std::vector<Detection> kept;
        for (const auto& candidate : candidates) {
            const bool duplicate = config.nmsEnabled && !endToEnd && std::any_of(kept.begin(), kept.end(), [&](const Detection& accepted) {
                return (config.nmsClassAgnostic || accepted.classId == candidate.classId)
                       && boxIou(accepted.box, candidate.box) >= config.iou;
            });
            if (duplicate) continue;
            auto& detection = kept.emplace_back();
            detection.box = candidate.box;
            detection.confidence = candidate.confidence;
            detection.classId = candidate.classId;
            if (activeMaskChannels > 0) {
                detection.segmentationCoefficients.reserve(static_cast<std::size_t>(activeMaskChannels));
                for (int channel = 0; channel < activeMaskChannels; ++channel)
                    detection.segmentationCoefficients.push_back(at(candidate.row, candidate.maskStart + channel));
            }
            detection.segmentationScaleX = transform.scaleX;
            detection.segmentationScaleY = transform.scaleY;
            detection.segmentationPadX = transform.padX;
            detection.segmentationPadY = transform.padY;
            detection.segmentationInputWidth = m_inputWidth;
            detection.segmentationInputHeight = m_inputHeight;
            const auto labelIndex = static_cast<std::size_t>(candidate.classId);
            detection.label = labelIndex < m_modelLabels.size() && !m_modelLabels[labelIndex].empty()
                ? m_modelLabels[labelIndex] : L"class-" + std::to_wstring(candidate.classId);
            if (kept.size() >= static_cast<std::size_t>(config.maxDetections)) break;
        }
        if (observations) {
            for (const auto& d : kept)
                observations->observe(d.classId, d.confidence, d.box.x, d.box.y, d.box.w, d.box.h);
            // Higher-confidence tracking boxes were processed first. Leave the original
            // targeting candidate order, NMS, mask budget and detection limit untouched.
            std::sort(captureOnly.begin(), captureOnly.end(), [](const auto& a, const auto& b) {
                return a.confidence > b.confidence;
            });
            for (const auto& d : captureOnly) {
                if (observations->boxes.size() >= static_cast<std::size_t>(config.maxDetections)) break;
                if (config.nmsEnabled && !endToEnd && std::any_of(observations->boxes.begin(), observations->boxes.end(), [&](const auto& b) {
                    return (config.nmsClassAgnostic || b.classId == d.classId) && boxIou({b.x,b.y,b.w,b.h}, d.box) >= config.iou;
                })) continue;
                observations->observe(d.classId, d.confidence, d.box.x, d.box.y, d.box.w, d.box.h);
            }
        }
        if (config.previewEnabled && config.overlayEnabled && config.overlaySegmentationMasks && m_prototypeOutputIndex >= 0
            && static_cast<std::size_t>(m_prototypeOutputIndex) < outputs.size()) {
            decodeInstanceMasks(kept, outputs[static_cast<std::size_t>(m_prototypeOutputIndex)], config);
        }
        return finish(std::move(kept));
    }

    std::vector<Detection> decodeSemanticMasks(const Ort::Value& output, const Transform& transform, int sourceWidth, int sourceHeight, const AppConfig& config,
                                               CaptureQualification* captureQualification,
                                               vaporlock::true_capture::Observations* observations) {
        if (!output.IsTensor()) return {};
        const auto info = output.GetTensorTypeAndShapeInfo();
        if (info.GetElementType() != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT) return {};
        const auto shape = info.GetShape();
        if (shape.size() != 4 || shape[0] <= 0 || shape[1] <= 1 || shape[2] <= 0 || shape[3] <= 0) return {};
        const int classes = static_cast<int>(shape[1]);
        const int maskHeight = static_cast<int>(shape[2]);
        const int maskWidth = static_cast<int>(shape[3]);
        const std::size_t plane = static_cast<std::size_t>(maskWidth) * maskHeight;
        if (captureQualification) {
            std::size_t sourceBytes = 0;
            captureQualification->observed = (classes <= 4096 && shape[1] <= 4096
                && shape[2] <= 16384 && shape[3] <= 16384 && plane <= 16777216
                && captureTensorElements(shape, info.GetElementCount())
                && captureBgraBytes(sourceWidth, sourceHeight, static_cast<std::size_t>(sourceWidth) * sourceHeight * 4U, sourceBytes));
        }
        const float* logits = output.GetTensorData<float>();
        m_feedObserved = config.requiresDatasetQualification() && classes <= 4096
            && shape[2] <= 16384 && shape[3] <= 16384 && plane <= 16777216
            && captureTensorElements(shape, info.GetElementCount())
            && std::all_of(logits, logits + info.GetElementCount(), [](float value) { return std::isfinite(value); });
        std::vector<int> labels(plane, 0);
        std::vector<float> confidence(plane, 0.0F);
        for (std::size_t pixel = 0; pixel < plane; ++pixel) {
            int bestClass = 0;
            float best = logits[pixel];
            float total = 0.0F;
            for (int classId = 0; classId < classes; ++classId) {
                const float value = logits[static_cast<std::size_t>(classId) * plane + pixel];
                if (captureQualification && !std::isfinite(value)) captureQualification->observed = false;
                if (value > best) { best = value; bestClass = classId; }
            }
            labels[pixel] = bestClass;
            if (bestClass == 0) continue; // Background never enters a scored component.
            for (int classId = 0; classId < classes; ++classId) total += std::exp(std::clamp(logits[static_cast<std::size_t>(classId) * plane + pixel] - best, -60.0F, 0.0F));
            confidence[pixel] = 1.0F / std::max(1.0F, total);
        }
        std::vector<std::uint8_t> visited(plane, 0);
        std::vector<Detection> detections;
        vaporlock::true_capture::Observations extra;
        const int minimumPixels = std::max(4, static_cast<int>(plane / 20000));
        std::vector<std::size_t> queue;
        const auto classFilter = parseDetectionClassFilter(config.classFilter);
        for (std::size_t start = 0; start < plane; ++start) {
            if (visited[start] || labels[start] == 0) continue;
            const int classId = labels[start];
            queue.clear();
            queue.push_back(start);
            visited[start] = 1;
            int minX = static_cast<int>(start % maskWidth), maxX = minX, minY = static_cast<int>(start / maskWidth), maxY = minY;
            double score = 0.0;
            for (std::size_t cursor = 0; cursor < queue.size(); ++cursor) {
                const std::size_t pixel = queue[cursor];
                score += confidence[pixel];
                const int x = static_cast<int>(pixel % maskWidth), y = static_cast<int>(pixel / maskWidth);
                minX = std::min(minX, x); maxX = std::max(maxX, x); minY = std::min(minY, y); maxY = std::max(maxY, y);
                const std::array<std::pair<int, int>, 4> neighbours{{{x - 1, y}, {x + 1, y}, {x, y - 1}, {x, y + 1}}};
                for (const auto [nextX, nextY] : neighbours) {
                    if (nextX < 0 || nextY < 0 || nextX >= maskWidth || nextY >= maskHeight) continue;
                    const std::size_t next = static_cast<std::size_t>(nextY) * maskWidth + nextX;
                    if (!visited[next] && labels[next] == classId) { visited[next] = 1; queue.push_back(next); }
                }
            }
            const double average = score / std::max<std::size_t>(1, queue.size());
            auto sourceX = [&](int x) { return std::clamp((x * static_cast<float>(m_inputWidth) / maskWidth - transform.padX) / transform.scaleX, 0.0F, static_cast<float>(sourceWidth)); };
            auto sourceY = [&](int y) { return std::clamp((y * static_cast<float>(m_inputHeight) / maskHeight - transform.padY) / transform.scaleY, 0.0F, static_cast<float>(sourceHeight)); };
            const float x1 = sourceX(minX), y1 = sourceY(minY), x2 = sourceX(maxX + 1), y2 = sourceY(maxY + 1);
            if (captureQualification && queue.size() >= static_cast<std::size_t>(minimumPixels)) {
                captureQualification->observe(average, config.datasetMinConfidence,
                    classFilter.accepts(classId), x1, y1, x2, y2);
            }
            const auto limit = static_cast<std::size_t>(config.maxDetections);
            if (observations && classFilter.accepts(classId) && queue.size() >= static_cast<std::size_t>(minimumPixels)) {
                // Components arrive in raster order. Prioritize the actual target set,
                // then use spare slots for high-confidence capture-only components.
                const bool targetBox = detections.size() < limit && average >= config.confidence;
                auto& destination = targetBox ? *observations : extra;
                if (destination.boxes.size() < limit) destination.observe(classId, average, x1, y1, x2-x1, y2-y1);
            }
            const bool captureComplete = (!observations || observations->boxes.size() + extra.boxes.size() >= limit)
                && (!captureQualification || !captureQualification->observed || captureQualification->qualifies);
            // After the original first-max target set, bounded continuation
            // visits capture-only components without Detection/mask allocation.
            if (detections.size() >= static_cast<std::size_t>(config.maxDetections)) {
                if (captureComplete) break;
                continue;
            }
            if (static_cast<int>(queue.size()) < minimumPixels || average < config.confidence || !classFilter.accepts(classId)) continue;
            if (x2 <= x1 || y2 <= y1) continue;
            Detection detection;
            detection.box = {x1, y1, x2 - x1, y2 - y1};
            detection.confidence = average;
            detection.classId = classId;
            detection.label = static_cast<std::size_t>(classId) < m_modelLabels.size() && !m_modelLabels[static_cast<std::size_t>(classId)].empty()
                                  ? m_modelLabels[static_cast<std::size_t>(classId)] : L"class-" + std::to_wstring(classId);
            detection.segmentationMask.assign(plane, 0);
            for (const auto pixel : queue) detection.segmentationMask[pixel] = 1;
            detection.segmentationMaskWidth = maskWidth;
            detection.segmentationMaskHeight = maskHeight;
            detection.segmentationScaleX = transform.scaleX;
            detection.segmentationScaleY = transform.scaleY;
            detection.segmentationPadX = transform.padX;
            detection.segmentationPadY = transform.padY;
            detection.segmentationInputWidth = m_inputWidth;
            detection.segmentationInputHeight = m_inputHeight;
            detections.push_back(std::move(detection));
            if (detections.size() >= static_cast<std::size_t>(config.maxDetections)
                && captureComplete) break;
        }
        if (observations) observations->supplement(extra, static_cast<std::size_t>(config.maxDetections));
        return detections;
    }

    void decodeInstanceMasks(std::vector<Detection>& detections, const Ort::Value& prototypeOutput, const AppConfig& config) const {
        if (!prototypeOutput.IsTensor() || config.segmentationMaskLimit <= 0) return;
        const auto info = prototypeOutput.GetTensorTypeAndShapeInfo();
        if (info.GetElementType() != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT) return;
        const auto shape = info.GetShape();
        if (shape.size() != 4 || shape[0] <= 0 || shape[1] <= 0 || shape[2] <= 0 || shape[3] <= 0) return;
        const int channels = static_cast<int>(shape[1]);
        const int maskHeight = static_cast<int>(shape[2]);
        const int maskWidth = static_cast<int>(shape[3]);
        const float* prototypes = prototypeOutput.GetTensorData<float>();
        const std::size_t plane = static_cast<std::size_t>(maskWidth) * maskHeight;
        int decoded = 0;
        for (auto& detection : detections) {
            if (decoded >= config.segmentationMaskLimit || static_cast<int>(detection.segmentationCoefficients.size()) != channels) continue;
            detection.segmentationMask.assign(plane, 0);
            detection.segmentationMaskWidth = maskWidth;
            detection.segmentationMaskHeight = maskHeight;
            const float inputLeft = static_cast<float>(detection.box.x) * detection.segmentationScaleX + detection.segmentationPadX;
            const float inputTop = static_cast<float>(detection.box.y) * detection.segmentationScaleY + detection.segmentationPadY;
            const float inputRight = static_cast<float>(detection.box.x + detection.box.w) * detection.segmentationScaleX + detection.segmentationPadX;
            const float inputBottom = static_cast<float>(detection.box.y + detection.box.h) * detection.segmentationScaleY + detection.segmentationPadY;
            const auto bounds = [](int maskSide, int inputSide, float low, float high) {
                const auto center = [&](int index) {
                    return (static_cast<float>(index) + 0.5F) * inputSide / maskSide;
                };
                int first = 0, end = maskSide;
                while (first < end && center(first) < low) ++first;
                while (end > first && center(end - 1) > high) --end;
                return std::pair{first, end};
            };
            const auto [left, right] = bounds(maskWidth, detection.segmentationInputWidth, inputLeft, inputRight);
            const auto [top, bottom] = bounds(maskHeight, detection.segmentationInputHeight, inputTop, inputBottom);
            for (int y = top; y < bottom; ++y) for (int x = left; x < right; ++x) {
                const auto pixel = static_cast<std::size_t>(y) * maskWidth + x;
                double logit = 0.0;
                for (int channel = 0; channel < channels; ++channel) {
                    logit += static_cast<double>(detection.segmentationCoefficients[static_cast<std::size_t>(channel)])
                             * prototypes[static_cast<std::size_t>(channel) * plane + pixel];
                }
                const double probability = 1.0 / (1.0 + std::exp(-std::clamp(logit, -60.0, 60.0)));
                detection.segmentationMask[pixel] = probability >= config.segmentationMaskThreshold ? 1 : 0;
            }
            detection.segmentationCoefficients.clear();
            ++decoded;
        }
    }

    Transform makeTransform(int width, int height, bool letterbox) const {
        Transform transform;
        if (letterbox) {
            const float scale = std::min(static_cast<float>(m_inputWidth) / width, static_cast<float>(m_inputHeight) / height);
            transform.scaleX = scale;
            transform.scaleY = scale;
            transform.padX = std::floor((m_inputWidth - width * scale) * 0.5F);
            transform.padY = std::floor((m_inputHeight - height * scale) * 0.5F);
        } else {
            transform.scaleX = static_cast<float>(m_inputWidth) / width;
            transform.scaleY = static_cast<float>(m_inputHeight) / height;
        }
        return transform;
    }

    void preprocess(int width, int height, const std::vector<unsigned char>& bgra, const Transform& transform) {
        if (vaporlock::image::identityGeometry(width, height, m_inputWidth, m_inputHeight,
                transform.scaleX, transform.scaleY, transform.padX, transform.padY)) {
            if (m_inputType == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT)
                vaporlock::image::copyBgraToRgb<float>(bgra, m_runtime->floats(), m_inputNhwc);
            else
                vaporlock::image::copyBgraToRgb<std::uint8_t>(bgra, m_runtime->bytes(), m_inputNhwc);
            return;
        }
        if (m_inputType == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT)
            m_resize.run<float>(bgra, m_runtime->floats(), width, height, m_inputWidth, m_inputHeight,
                transform.scaleX, transform.scaleY, transform.padX, transform.padY, m_inputNhwc);
        else
            m_resize.run<std::uint8_t>(bgra, m_runtime->bytes(), width, height, m_inputWidth, m_inputHeight,
                transform.scaleX, transform.scaleY, transform.padX, transform.padY, m_inputNhwc);
    }

#if VAPORLOCK_FORCE_DML
    std::unique_ptr<vaporlock::inference::DmlTextureInput> m_dmlTexture;
#endif
#if VAPORLOCK_FORCE_TENSORRT_RTX && VAPORLOCK_HAS_CUDA_PREPROCESS
    std::unique_ptr<vaporlock::cuda::TrtTextureInput> m_trtTexture;
#endif
    vaporlock::image::BgraTensorResize m_resize;
    vaporlock::inference::CpuPlacement m_cpuPlacement;
    std::unique_ptr<vaporlock::inference::Runtime> m_runtime;
    std::string m_inputName;
    std::vector<std::string> m_outputNames;
    int m_inputWidth = 640, m_inputHeight = 640;
    vaporlock::inference::DynamicImageAxes m_dynamicAxes;
    std::optional<std::pair<int, int>> m_resizeFallbackFor;
    ONNXTensorElementDataType m_inputType = ONNX_TENSOR_ELEMENT_DATA_TYPE_UNDEFINED;
    std::array<int64_t, 4> m_inputShape{};
    bool m_inputNhwc = false;
    int m_modelClassCount = -1;
    bool m_modelEndToEnd = false;
    bool m_modelNormalizedCoordinates = false;
    std::vector<std::wstring> m_modelLabels;
    std::vector<std::vector<int64_t>> m_outputShapes;
    int m_detectionOutputIndex = -1;
    int m_prototypeOutputIndex = -1;
    int m_semanticOutputIndex = -1;
    int m_maskChannels = 0;

#if VAPORLOCK_FORCE_TENSORRT_RTX
    std::unique_ptr<vaporlock::tensorrt_rtx::Runtime> m_tensorRt;
    std::vector<Ort::Value> m_tensorRtViews;
#endif
#if VAPORLOCK_HAS_CUDA_PREPROCESS
    bool m_cudaPreprocessEnabled = false;
    std::uint8_t* m_cudaBgra = nullptr;
    float* m_cudaChw = nullptr;
    std::size_t m_cudaBgraCapacity = 0;
    std::size_t m_cudaChwCapacity = 0;
#endif
#endif
    std::wstring m_modelPath;
#if VAPORLOCK_HAS_VL
    std::unique_ptr<vaporlock::vl::ImageSession> m_vlSession;
    bool m_vlCaptureQualifies = false;
#endif
    std::wstring m_providerName;
    std::wstring m_deviceName;
    int m_inferenceDevice = -1;
    bool m_usingCudaDevice = false;
    double m_preprocessMs = 0.0;
    double m_modelMs = 0.0;
    bool m_feedObserved = false;
    double m_postprocessMs = 0.0;
#if VAPORLOCK_HAS_VL
    bool m_vlDirectCapture = false;
#endif
    std::chrono::steady_clock::time_point m_started = std::chrono::steady_clock::now();
};

class IoUTracker {
    struct Tracked : Track {
        std::deque<std::tuple<AimTime, double, double>> observations;
    };
public:
    std::vector<Track> update(const std::vector<Detection>& input, const AppConfig& config, AimTime now = AimClock::now()) {
        if (now <= m_lastObservation) return snapshot();
        m_lastObservation = now;
        std::vector<std::size_t> detections;
        for (std::size_t index = 0; index < input.size(); ++index) {
            const auto& detection = input[index];
            const auto& b = detection.box;
            if (std::isfinite(detection.confidence) && detection.confidence >= config.confidence
                && std::isfinite(b.x) && std::isfinite(b.y) && std::isfinite(b.w) && std::isfinite(b.h)
                && b.w > 0 && b.h > 0) detections.push_back(index);
        }
        const auto detectionAt = [&](int index) -> const Detection& { return input[detections[index]]; };
        std::vector<std::tuple<double, int, int>> candidates;
        std::vector<Tracked*> tracks;
        tracks.reserve(m_tracks.size());
        for (auto& [id, track] : m_tracks) {
            const int slot = static_cast<int>(tracks.size());
            tracks.push_back(&track); // The map's ID order is also the sort tie-break order.
            const double elapsed = std::chrono::duration<double>(now - track.lastUpdate).count();
            if (elapsed * 1000 > legacyDurationMs(config.maxMissed, config.trackRetentionMs)) continue;
            RectF predicted = track.observedBox;
            const double horizon = std::min(elapsed, config.predictionLimitMs / 1000.0);
            predicted.x += track.vx * horizon;
            predicted.y += track.vy * horizon;
            const double diagonal = std::max(1.0, std::hypot(predicted.w, predicted.h));
            for (int index = 0; index < static_cast<int>(detections.size()); ++index) {
                if (track.detection.classId != detectionAt(index).classId) continue;
                const auto& box = detectionAt(index).box;
                const double sizeRatio = std::max(box.area(), predicted.area()) / std::max(1.0, std::min(box.area(), predicted.area()));
                if (sizeRatio > 2.5) continue;
                const double displacement = distanceTo(predicted.cx(), predicted.cy(), box.cx(), box.cy());
                const double overlap = boxIou(predicted, box);
                const double gate = diagonal * 0.6 + std::min(diagonal, config.predictionMaxSpeed * elapsed);
                if (overlap < config.matchIou && displacement > gate) continue;
                const double cost = 0.65 * (1.0 - overlap) + displacement / diagonal + 0.1 * (sizeRatio - 1.0);
                candidates.emplace_back(cost, slot, index);
            }
        }
        std::sort(candidates.begin(), candidates.end());
        std::vector<bool> usedTracks(tracks.size()), usedDetections(detections.size());
        std::vector<bool> ambiguousDetections(detections.size());
        // Small candidate lists can be scanned directly. For dense observations,
        // each link visits only other pairs sharing this track or detection.
        struct Links { std::size_t track, detection; };
        const std::size_t end = candidates.size();
        std::vector<std::size_t> byTrack, byDetection;
        std::vector<Links> links;
        if (end > 32) {
            byTrack.assign(tracks.size(), end);
            byDetection.assign(detections.size(), end);
            links.resize(end);
            for (std::size_t index = end; index-- > 0;) {
                const auto [cost, track, detection] = candidates[index];
                links[index] = {byTrack[track], byDetection[detection]};
                byTrack[track] = byDetection[detection] = index;
            }
        }
        for (const auto& [cost, slot, index] : candidates) {
            if (usedTracks[slot] || usedDetections[index]) continue;
            // A near tie is insufficient identity evidence, particularly at a
            // crossing. Keep both identities available instead of transferring one.
            bool ambiguous = false;
            const auto consider = [&](const auto& other) {
                const auto [otherCost, otherSlot, otherIndex] = other;
                if (usedTracks[otherSlot] || usedDetections[otherIndex]) return;
                if (((otherSlot == slot && otherIndex != index) || (otherIndex == index && otherSlot != slot))
                    && std::abs(otherCost - cost) < 0.08) {
                    ambiguous = true;
                    ambiguousDetections[index] = ambiguousDetections[otherIndex] = true;
                }
            };
            if (links.empty()) {
                for (const auto& other : candidates) consider(other);
            } else {
                for (auto other = byTrack[slot]; other != end; other = links[other].track)
                    consider(candidates[other]);
                for (auto other = byDetection[index]; other != end; other = links[other].detection)
                    consider(candidates[other]);
            }
            auto& track = *tracks[slot];
            if (ambiguous) { track.identityCertain = false; continue; }
            const RectF previousBox = track.detection.box;
            Detection updated = detectionAt(index);
            const double elapsed = std::clamp(std::chrono::duration<double>(now - track.lastUpdate).count(), 0.0001, 2.0);
            const bool reacquired = track.missed > 0 || !track.identityCertain;
            const double retained = reacquired ? 0.0 : timeRetention(std::clamp(config.boxSmoothing, 0.0, 0.95), elapsed);
            updated.box.x = previousBox.x * retained + updated.box.x * (1.0 - retained);
            updated.box.y = previousBox.y * retained + updated.box.y * (1.0 - retained);
            updated.box.w = previousBox.w * retained + updated.box.w * (1.0 - retained);
            updated.box.h = previousBox.h * retained + updated.box.h * (1.0 - retained);
            const double dx = detectionAt(index).box.cx() - track.observedBox.cx();
            const double dy = detectionAt(index).box.cy() - track.observedBox.cy();
            if (reacquired) track.observations.clear();
            track.observations.emplace_back(now, detectionAt(index).box.cx(), detectionAt(index).box.cy());
            while (track.observations.size() > 2 && now - std::get<0>(track.observations[1]) >= std::chrono::milliseconds(50))
                track.observations.pop_front();
            const auto [motionTime, originX, originY] = track.observations.front();
            const double motionDt = std::max(0.0001, std::chrono::duration<double>(now - motionTime).count());
            const double motionX = detectionAt(index).box.cx() - originX;
            const double motionY = detectionAt(index).box.cy() - originY;
            const bool noise = std::hypot(motionX, motionY) <= config.predictionNoiseFloor || std::hypot(dx, dy) < 0.0001;
            const double rawVx = noise ? 0.0 : std::clamp(motionX / motionDt, -config.predictionMaxSpeed, config.predictionMaxSpeed);
            const double rawVy = noise ? 0.0 : std::clamp(motionY / motionDt, -config.predictionMaxSpeed, config.predictionMaxSpeed);
            const double previousVx = track.vx;
            const double previousVy = track.vy;
            const bool reversed = dx * previousVx + dy * previousVy < 0.0;
            const double motionRetained = timeRetention(config.smoothing, elapsed);
            if (reacquired || noise || reversed) {
                track.vx = track.vy = 0.0;
                track.ax = track.ay = 0.0;
                track.motionSamples = 0;
                track.motionEvidenceSeconds = 0.0;
                if (reversed) {
                    track.observations.clear();
                    track.observations.emplace_back(now, detectionAt(index).box.cx(), detectionAt(index).box.cy());
                }
            } else {
                track.vx = previousVx * motionRetained + rawVx * (1.0 - motionRetained);
                track.vy = previousVy * motionRetained + rawVy * (1.0 - motionRetained);
                const double rawAx = (track.vx - previousVx) / elapsed;
                const double rawAy = (track.vy - previousVy) / elapsed;
                track.ax = std::clamp(track.ax * motionRetained + rawAx * (1.0 - motionRetained), -config.predictionMaxAcceleration, config.predictionMaxAcceleration);
                track.ay = std::clamp(track.ay * motionRetained + rawAy * (1.0 - motionRetained), -config.predictionMaxAcceleration, config.predictionMaxAcceleration);
                ++track.motionSamples;
                track.motionEvidenceSeconds += elapsed;
            }
            track.motionConfidence = std::clamp(track.motionEvidenceSeconds / 0.05, 0.0, 1.0);
            track.detection = std::move(updated);
            track.observedBox = detectionAt(index).box;
            if (reacquired) track.hasStableAnchor = false;
            updateStableAnchor(track, config, elapsed);
            track.hasObservation = true;
            track.identityCertain = true;
            ++track.age;
            track.missed = 0;
            track.lastUpdate = now;
            usedTracks[slot] = true;
            usedDetections[index] = true;
        }
        std::vector<int> expired;
        for (std::size_t slot = 0; slot < tracks.size(); ++slot) {
            auto& track = *tracks[slot];
            if (!usedTracks[slot]) {
                ++track.missed;
                if (config.predictLost) {
                    const double elapsed = std::clamp(std::chrono::duration<double>(now - track.lastUpdate).count(), 0.0, config.predictionLimitMs / 1000.0);
                    track.detection.box = track.observedBox;
                    track.detection.box.x += std::clamp(track.vx * elapsed, -config.predictionMaxDistance, config.predictionMaxDistance);
                    track.detection.box.y += std::clamp(track.vy * elapsed, -config.predictionMaxDistance, config.predictionMaxDistance);
                }
            }
            if (track.missed > 0 && std::chrono::duration<double, std::milli>(now - track.lastUpdate).count()
                > legacyDurationMs(config.maxMissed, config.trackRetentionMs)) expired.push_back(track.id);
        }
        for (int id : expired) m_tracks.erase(id);
        for (int index = 0; index < static_cast<int>(detections.size()); ++index) {
            if (usedDetections[index]) continue;
            // An unresolved association must not regain authority by becoming a
            // new, certain identity in the very same observation.
            if (ambiguousDetections[index]) continue;
            Tracked track;
            track.id = m_nextId++;
            track.detection = detectionAt(index);
            track.observedBox = track.detection.box;
            track.hasObservation = true;
            updateStableAnchor(track, config);
            track.lastUpdate = now;
            track.observations.emplace_back(now, track.observedBox.cx(), track.observedBox.cy());
            m_tracks.emplace(track.id, std::move(track));
        }
        return snapshot();
    }

private:
    std::vector<Track> snapshot() const {
        std::vector<Track> tracks;
        tracks.reserve(m_tracks.size());
        for (const auto& [id, track] : m_tracks) tracks.push_back(track);
        return tracks;
    }

    std::map<int, Tracked> m_tracks;
    int m_nextId = 1;
    AimTime m_lastObservation{};
};

double medianValue(std::vector<double> values) {
    if (values.empty()) return 0.0;
    const std::size_t middle = values.size() / 2;
    std::nth_element(values.begin(), values.begin() + static_cast<std::ptrdiff_t>(middle), values.end());
    const double upper = values[middle];
    if (values.size() % 2 != 0) return upper;
    std::nth_element(values.begin(), values.begin() + static_cast<std::ptrdiff_t>(middle - 1), values.end());
    return (upper + values[middle - 1]) * 0.5;
}

// Finds motion that is shared by several visible boxes. Object motion tends to
// disagree; image/camera jitter tends to agree. The result is already the
// inverse correction in capture-coordinate pixels per second.
class MotionCompensationState {
public:
    std::pair<double, double> update(const std::vector<Track>& tracks, const AppConfig& config, AimTime now = AimClock::now()) {
        const double elapsed = m_lastUpdate == AimTime{} ? 1.0 / kLegacyResponseHz
            : std::max(0.0, std::chrono::duration<double>(now - m_lastUpdate).count());
        m_lastUpdate = now;
        m_retained = timeRetention(config.motionCompensationAutoSmoothing, elapsed);
        contributors = 0;
        automaticValid = false;
        // Keep the estimator available for calibration even when correction
        // output itself is disabled. It only contributes to movement after
        // the separate compensation activation gate has approved output.
        if (config.motionCompensationMode != 1 && config.motionCompensationMode != 2) {
            automaticX = automaticY = 0.0;
            return {0.0, 0.0};
        }

        const int required = std::max(2, config.motionCompensationAutoMinTracks);
        std::vector<const Track*> candidates;
        candidates.reserve(tracks.size());
        for (const auto& track : tracks) {
            if (track.missed != 0 || track.age < required || track.detection.confidence < config.confidence
                || !track.identityCertain || !track.hasObservation || now < track.lastUpdate
                || now - track.lastUpdate > std::chrono::milliseconds(config.outputMaxObservationAgeMs)
                || !std::isfinite(track.vx) || !std::isfinite(track.vy)) continue;
            candidates.push_back(&track);
        }
        if (static_cast<int>(candidates.size()) < required) return decay(config);

        std::vector<double> xs, ys;
        xs.reserve(candidates.size());
        ys.reserve(candidates.size());
        for (const Track* track : candidates) {
            xs.push_back(track->vx);
            ys.push_back(track->vy);
        }
        const double medianX = medianValue(xs);
        const double medianY = medianValue(ys);
        const double tolerance = std::max(0.001, config.motionCompensationAutoConsensus);
        xs.clear();
        ys.clear();
        for (const Track* track : candidates) {
            if (std::hypot(track->vx - medianX, track->vy - medianY) <= tolerance) {
                xs.push_back(track->vx);
                ys.push_back(track->vy);
            }
        }
        if (static_cast<int>(xs.size()) < required) return decay(config);

        const double limit = std::max(0.001, config.motionCompensationAutoMaxRate);
        const double desiredX = std::clamp(-medianValue(xs), -limit, limit);
        const double desiredY = std::clamp(-medianValue(ys), -limit, limit);
        const double retained = m_retained;
        if (!hasEstimate) {
            automaticX = desiredX;
            automaticY = desiredY;
            hasEstimate = true;
        } else {
            automaticX = automaticX * retained + desiredX * (1.0 - retained);
            automaticY = automaticY * retained + desiredY * (1.0 - retained);
        }
        contributors = static_cast<int>(xs.size());
        automaticValid = true;
        return {automaticX, automaticY};
    }

    int contributors = 0;
    bool automaticValid = false;
    double automaticHorizontalCorrection() const { return automaticX; }
    double automaticVerticalCorrection() const { return automaticY; }

private:
    std::pair<double, double> decay(const AppConfig& config) {
        (void)config;
        const double retained = m_retained;
        automaticX *= retained;
        automaticY *= retained;
        if (std::abs(automaticX) < 0.001) automaticX = 0.0;
        if (std::abs(automaticY) < 0.001) automaticY = 0.0;
        return {automaticX, automaticY};
    }

    double automaticX = 0.0;
    double automaticY = 0.0;
    bool hasEstimate = false;
    AimTime m_lastUpdate{};
    double m_retained = 0;
};

std::pair<double, double> predictedTargetAnchor(const Track& track, const AppConfig& config, AimTime now = AimClock::now()) {
    auto [x, y] = targetAnchor(track, config);
    if (!config.predictLost || !track.identityCertain || track.missed != 0 || track.motionConfidence <= 0.0) return {x, y};
    const double age = std::max(0.0, std::chrono::duration<double>(now - track.lastUpdate).count());
    const double seconds = std::clamp(age + config.predictionLeadMs / 1000.0, 0.0, config.predictionLimitMs / 1000.0);
    const double certainty = std::clamp(track.motionConfidence, 0.0, 1.0);
    double dx = (std::clamp(track.vx, -config.predictionMaxSpeed, config.predictionMaxSpeed) * seconds
        + 0.5 * std::clamp(track.ax, -config.predictionMaxAcceleration, config.predictionMaxAcceleration) * seconds * seconds) * certainty;
    double dy = (std::clamp(track.vy, -config.predictionMaxSpeed, config.predictionMaxSpeed) * seconds
        + 0.5 * std::clamp(track.ay, -config.predictionMaxAcceleration, config.predictionMaxAcceleration) * seconds * seconds) * certainty;
    const double magnitude = std::hypot(dx, dy);
    if (!std::isfinite(magnitude)) return {x, y};
    if (magnitude > config.predictionMaxDistance && magnitude > 0.0) {
        dx *= config.predictionMaxDistance / magnitude;
        dy *= config.predictionMaxDistance / magnitude;
    }
    return {x + dx, y + dy};
}

double retentionConfidence(const AppConfig& config) {
    return std::max(config.confidence, config.retainConfidence);
}

double acquisitionConfidence(const AppConfig& config) {
    return std::max(retentionConfidence(config), config.acquireConfidence);
}

bool targetObservationFresh(const Track& selected, const AppConfig& config, AimTime now = AimClock::now()) {
    if (!selected.hasObservation || !selected.identityCertain || selected.missed != 0
        || !std::isfinite(selected.detection.confidence) || selected.detection.confidence < config.confidence
        || selected.lastUpdate == AimTime{} || selected.lastUpdate > now) return false;
    const auto [x, y] = targetAnchor(selected, config);
    return std::isfinite(x) && std::isfinite(y)
           && now - selected.lastUpdate <= std::chrono::milliseconds(std::max(1, config.outputMaxObservationAgeMs));
}

bool targetEligibleForOutput(const Track& selected, const AppConfig& config, AimTime now = AimClock::now(), int width=1000000, int height=1000000) {
    return config.frameReference.usable(now) && targetObservationFresh(selected, config, now)
        && selected.detection.confidence >= retentionConfidence(config)
        && !targetExcluded(selected, config,width,height);
}

bool targetEligibleForOutput(const std::optional<Track>& selected, const AppConfig& config, AimTime now = AimClock::now(), int width=1000000, int height=1000000) {
    return selected && targetEligibleForOutput(*selected, config, now,width,height);
}

bool targetInsideSnapRadius(const std::optional<Track>& selected, int width, int height, const AppConfig& config) {
    if (!targetEligibleForOutput(selected, config,AimClock::now(),width,height) || config.snapRadius <= 0 || width <= 0 || height <= 0) return false;
    const auto [anchorX, anchorY] = targetAnchor(*selected, config);
    return anchorDistanceFromFrameCenter(anchorX, anchorY, width, height, config) <= config.snapRadius;
}

bool targetAnchorInsideDeadzone(const Track& selected, int width, int height, const AppConfig& config) {
    if (width <= 0 || height <= 0) return true;
    const auto [anchorX, anchorY] = settledOutputAnchor(selected, width, height, config);
    // Output precision remains a literal circular pixel radius. Selection FOV
    // shape is intentionally independent so changing it never changes where
    // relative movement settles.
    const auto [x, y] = aimingReference(width, height, config);
    return distanceTo(anchorX, anchorY, x, y) <= config.deadzone;
}

LONG quantizeRelativeStep(double requested, double& remainder, int maximumStep) {
    if (!std::isfinite(requested)) {
        remainder = 0.0;
        return 0;
    }
    if (requested == 0.0) {
        remainder = 0.0;
        return 0;
    }
    // Do not let fractional error from the opposite direction delay a new
    // correction. Within one direction, retain the fraction so a 0 px dead
    // zone can still converge instead of repeatedly rounding tiny movement to
    // zero.
    if ((requested > 0.0 && remainder < 0.0) || (requested < 0.0 && remainder > 0.0)) remainder = 0.0;
    const double limit = static_cast<double>(std::max(1, maximumStep));
    if (std::abs(requested) > limit) {
        remainder = 0;
        return static_cast<LONG>(std::copysign(limit, requested));
    }
    // Clamp the new request, not its already-authorized sub-unit remainder.
    // For example, repeated 0.8 requests with a one-unit cap must average 0.8.
    const double accumulated = requested + remainder;
    const LONG step = static_cast<LONG>(std::clamp(std::trunc(accumulated), -limit, limit));
    remainder = accumulated - static_cast<double>(step);
    return step;
}

LONG quantizeBlendedStep(double tracking, double compensation, double& trackingRemainder,
                        double& compensationRemainder, int maximumStep) {
    if (!std::isfinite(tracking) || !std::isfinite(compensation)) {
        trackingRemainder = compensationRemainder = 0;
        return 0;
    }
    const double requested = tracking + compensation;
    const double limit = static_cast<double>(std::max(1, maximumStep));
    if (!std::isfinite(requested) || std::abs(requested) > limit) {
        trackingRemainder = compensationRemainder = 0;
        return std::isfinite(requested) ? static_cast<LONG>(std::copysign(limit, requested)) : 0;
    }
    const auto integrate = [](double requested, double remainder) {
        if (requested == 0) return 0.0;
        if ((requested > 0 && remainder < 0) || (requested < 0 && remainder > 0)) remainder = 0;
        return requested + remainder;
    };
    tracking = integrate(tracking, trackingRemainder);
    compensation = integrate(compensation, compensationRemainder);
    const double total = tracking + compensation;
    trackingRemainder = compensationRemainder = 0;
    if (!std::isfinite(total)) return 0;
    const LONG step = static_cast<LONG>(std::clamp(std::trunc(total), -limit, limit));
    if (total == 0) return step;
    const double remainder = total - step;
    if (std::abs(remainder) >= 1) return step; // Bound cancellation roundoff for extreme inputs.
    if ((tracking > 0 && compensation > 0) || (tracking < 0 && compensation < 0)) {
        // Both sources contribute to one quantized report. Preserve their share
        // of the sub-unit remainder so cancelling either cannot erase the other.
        trackingRemainder = remainder * (tracking / total);
        compensationRemainder = remainder - trackingRemainder;
    } else if (std::abs(tracking) >= std::abs(compensation)) {
        // Opposing requests cancel before quantization; only the net source
        // retains a remainder. Neither side accumulates hidden opposing debt.
        trackingRemainder = remainder;
    } else compensationRemainder = remainder;
    return step;
}

// SendInput exposes no ownership for a pressed mouse button. Track physical
// button transitions separately so the snap action never releases a button a
// person is currently holding.
class PhysicalMouseMonitor {
public:
    PhysicalMouseMonitor() = default;
    PhysicalMouseMonitor(const PhysicalMouseMonitor&) = delete;
    PhysicalMouseMonitor& operator=(const PhysicalMouseMonitor&) = delete;

    ~PhysicalMouseMonitor() { stop(); }

    bool start() {
        if (m_started) return m_available;
        m_started = true;
        for (int button = 0; button < 3; ++button) {
            m_down[button] = (GetAsyncKeyState(virtualKeyFor(button)) & 0x8000) != 0;
        }

        std::promise<bool> ready;
        auto result = ready.get_future();
        m_thread = std::thread([this, ready = std::move(ready)]() mutable {
            MSG message{};
            PeekMessageW(&message, nullptr, 0, 0, PM_NOREMOVE);
            PhysicalMouseMonitor* expected = nullptr;
            if (!s_instance.compare_exchange_strong(expected, this)) { ready.set_value(false); return; }
            m_hook = SetWindowsHookExW(WH_MOUSE_LL, hookProc, GetModuleHandleW(nullptr), 0);
            m_available = m_hook != nullptr;
            ready.set_value(m_available);
            while (m_available && !m_stop.load()) {
                while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) {
                    TranslateMessage(&message); DispatchMessageW(&message);
                }
                MsgWaitForMultipleObjects(0, nullptr, FALSE, 2, QS_ALLINPUT);
            }
            if (m_hook) UnhookWindowsHookEx(m_hook);
            m_hook = nullptr;
            s_instance = nullptr;
            m_available = false;
        });
        return result.get();
    }

    void pump() {
        // Physical transitions are serviced independently of inference/output.
    }

    [[nodiscard]] bool available() const { return m_available; }
    [[nodiscard]] bool physicalButtonDown(int button) const { return m_down[indexFor(button)]; }
    [[nodiscard]] std::uint64_t pressEpoch(int button) const { return m_pressEpoch[indexFor(button)]; }

private:
    static int indexFor(int button) {
        return std::clamp(button, 0, 2);
    }

    static int virtualKeyFor(int button) {
        switch (button) {
        case 1: return VK_RBUTTON;
        case 2: return VK_MBUTTON;
        default: return VK_LBUTTON;
        }
    }

    static int buttonForMessage(WPARAM message) {
        switch (message) {
        case WM_LBUTTONDOWN:
        case WM_LBUTTONUP: return 0;
        case WM_RBUTTONDOWN:
        case WM_RBUTTONUP: return 1;
        case WM_MBUTTONDOWN:
        case WM_MBUTTONUP: return 2;
        default: return -1;
        }
    }

    static bool isDownMessage(WPARAM message) {
        return message == WM_LBUTTONDOWN || message == WM_RBUTTONDOWN || message == WM_MBUTTONDOWN;
    }

    static LRESULT CALLBACK hookProc(int code, WPARAM message, LPARAM data) {
        auto* instance = s_instance.load();
        if (code == HC_ACTION && instance != nullptr) {
            const auto* event = reinterpret_cast<const MSLLHOOKSTRUCT*>(data);
            const int button = buttonForMessage(message);
            if (event != nullptr && button >= 0 && (event->flags & LLMHF_INJECTED) == 0) {
                instance->observePhysicalButton(button, isDownMessage(message));
            }
        }
        return CallNextHookEx(nullptr, code, message, data);
    }

    void observePhysicalButton(int button, bool down) {
        const int index = indexFor(button);
        if (down && !m_down[index]) {
            m_down[index] = true;
            ++m_pressEpoch[index];
        } else if (!down) {
            m_down[index] = false;
        }
    }

    void stop() {
        m_stop = true;
        if (m_thread.joinable()) m_thread.join();
    }

    inline static std::atomic<PhysicalMouseMonitor*> s_instance{nullptr};
    HHOOK m_hook = nullptr;
    std::array<std::atomic<bool>, 3> m_down{};
    std::array<std::atomic<std::uint64_t>, 3> m_pressEpoch{};
    std::thread m_thread;
    std::atomic<bool> m_stop{false};
    bool m_started = false;
    std::atomic<bool> m_available{false};
};

class MouseSnapEventAction {
public:
    struct UpdateResult {
        bool sent = false;
        bool failed = false;
        bool yieldedToPhysical = false;
        bool monitorUnavailable = false;
    };

    explicit MouseSnapEventAction(PhysicalMouseMonitor& monitor) : m_monitor(monitor) {}

    ~MouseSnapEventAction() {
        UpdateResult ignored;
        releaseSafely(ignored);
    }

    UpdateResult update(const AppConfig& config, bool eventActionAuthorized, bool targetInsideSnap, std::chrono::steady_clock::time_point now) {
        UpdateResult result;
        const bool actionEnabled = config.eventActionEnabled && eventActionAuthorized;
        if (actionEnabled && !m_monitor.start()) {
            result.monitorUnavailable = true;
            return result;
        }
        m_monitor.pump();
        if (!m_monitor.available()) return result;
        if (m_held && (m_monitor.pressEpoch(m_heldButton) != m_pressEpochAtAcquire
                       || m_monitor.physicalButtonDown(m_heldButton))) {
            m_yieldedToPhysical = true;
        }

        if (!actionEnabled || !targetInsideSnap) {
            releaseSafely(result);
            if (!m_held) {
                m_yieldedToPhysical = false;
                m_yieldedUntilExit = false;
            }
            return result;
        }

        // Once a person uses the same button, finish any already-injected
        // press only after their physical press has ended. Do not re-arm until
        // the target leaves the snap radius and enters again.
        if (m_held && m_yieldedToPhysical) {
            result.yieldedToPhysical = true;
            releaseSafely(result);
            if (!m_held) m_yieldedUntilExit = true;
            return result;
        }

        // Changing the selected mouse button live must never leave the old
        // button held. Releasing is attempted before the new button is used.
        if (m_held && (m_heldButton != config.eventActionButton || config.eventActionMode != 1)) {
            releaseSafely(result);
            if (m_held) return result;
        }
        if (m_yieldedUntilExit) {
            result.yieldedToPhysical = true;
            return result;
        }
        if (m_monitor.physicalButtonDown(config.eventActionButton)) {
            m_yieldedUntilExit = true;
            result.yieldedToPhysical = true;
            return result;
        }
        if (m_held) return result;

        if (config.eventActionMode == 1) {
            beginPress(config.eventActionButton, result);
            return result;
        }

        const int cooldown = std::max(0, config.eventActionCooldownMs);
        if (m_lastClick.time_since_epoch().count() != 0
            && std::chrono::duration_cast<std::chrono::milliseconds>(now - m_lastClick).count() < cooldown) {
            return result;
        }
        m_lastClick = now;
        if (!beginPress(config.eventActionButton, result)) return result;

        // A physical press that arrives with an automated click gets priority
        // as well. Its release is deferred until the physical hold is over.
        m_monitor.pump();
        if (m_monitor.pressEpoch(m_heldButton) != m_pressEpochAtAcquire
            || m_monitor.physicalButtonDown(m_heldButton)) {
            m_yieldedToPhysical = true;
            result.yieldedToPhysical = true;
            releaseSafely(result);
            if (!m_held) m_yieldedUntilExit = true;
            return result;
        }
        if (send(config.eventActionButton, false)) {
            m_held = false;
            ++m_sent;
            result.sent = true;
            return result;
        }
        ++m_failed;
        result.failed = true;
        return result;
    }

    void releaseSafely(UpdateResult& result) {
        if (!m_held || !m_monitor.available()) return;
        m_monitor.pump();
        if (m_monitor.physicalButtonDown(m_heldButton)) {
            m_yieldedToPhysical = true;
            result.yieldedToPhysical = true;
            return;
        }
        if (send(m_heldButton, false)) {
            m_held = false;
            ++m_sent;
            result.sent = true;
        } else {
            ++m_failed;
            result.failed = true;
        }
    }

    [[nodiscard]] bool held() const { return m_held; }
    [[nodiscard]] std::uint64_t sentTotal() const { return m_sent; }
    [[nodiscard]] std::uint64_t failedTotal() const { return m_failed; }

private:
    bool beginPress(int button, UpdateResult& result) {
        if (!send(button, true)) {
            ++m_failed;
            result.failed = true;
            return false;
        }
        m_held = true;
        m_heldButton = button;
        m_pressEpochAtAcquire = m_monitor.pressEpoch(button);
        ++m_sent;
        result.sent = true;
        return true;
    }

    static DWORD flagFor(int button, bool down) {
        switch (button) {
        case 1: return down ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_RIGHTUP;
        case 2: return down ? MOUSEEVENTF_MIDDLEDOWN : MOUSEEVENTF_MIDDLEUP;
        default: return down ? MOUSEEVENTF_LEFTDOWN : MOUSEEVENTF_LEFTUP;
        }
    }

    static bool send(int button, bool down) {
        INPUT input{};
        input.type = INPUT_MOUSE;
        input.mi.dwFlags = flagFor(button, down);
        return SendInput(1, &input, sizeof(input)) == 1;
    }

    PhysicalMouseMonitor& m_monitor;
    bool m_held = false;
    int m_heldButton = 0;
    std::uint64_t m_pressEpochAtAcquire = 0;
    bool m_yieldedToPhysical = false;
    bool m_yieldedUntilExit = false;
    std::chrono::steady_clock::time_point m_lastClick{};
    std::uint64_t m_sent = 0;
    std::uint64_t m_failed = 0;
};

struct TargetingVisualSnapshot {
    CaptureFrameIdentity identity{};
    AimTime sampledAt{};
    int trackId = 0;
    bool eligible = false;
    double x = 0, y = 0;
};

std::string overlayMetadata(int width, int height, const std::vector<Track>& tracks, const std::optional<Track>& selected,
                         bool manualLock, const AppConfig& config, int captureLeft, int captureTop, AimTime observedAt,
                         CaptureFrameIdentity identity = {}, TargetingVisualSnapshot guide = {}, bool sourceBoundary = false) {
    // Pair original capture age with a shared Windows clock so pipe/UI delays
    // cannot turn an old observation into a fresh overlay frame.
    const auto emittedTick = GetTickCount64();
    const auto now = AimClock::now();
    std::ostringstream payload;
    payload << std::fixed << std::setprecision(3)
            << "{\"type\":\"overlay\",\"width\":" << width
            << ",\"height\":" << height
            << ",\"schema\":2,\"session\":" << identity.session
            << ",\"source_generation\":" << identity.sourceGeneration
            << ",\"source_boundary\":" << (sourceBoundary ? "true" : "false")
            << ",\"frame_id\":" << identity.frameId
            << ",\"config_revision\":" << identity.configRevision
            << ",\"control_epoch\":" << config.visualEpoch
            << ",\"emitted_tick_ms\":" << emittedTick
            << ",\"observation_age_ms\":";
    if (observedAt != AimTime{} && observedAt <= now)
        payload << std::chrono::duration<double, std::milli>(now - observedAt).count();
    else
        payload << "null";
    payload
            << ",\"capture_left\":" << captureLeft
            << ",\"capture_top\":" << captureTop
            << ",\"reference_x\":" << aimingReference(width, height, config).first
            << ",\"reference_y\":" << aimingReference(width, height, config).second
            << ",\"reference_inside\":" << (!sourceBoundary && config.frameReference.inside ? "true" : "false")
            << ",\"crosshair_detected\":" << (config.frameReference.detected ? "true" : "false")
            << ",\"crosshair_age_ms\":" << (config.frameReference.detected ? std::chrono::duration<double,std::milli>(now-config.frameReference.matched).count() : 0.)
            << ",\"selected_track\":" << (selected ? selected->id : 0)
            << ",\"manual_lock\":" << (manualLock ? "true" : "false")
            << ",\"tracks\":[";
    bool first = true;
    for (const auto& track : tracks) {
        if (!first) payload << ',';
        first = false;
        const auto [anchorX, anchorY] = targetAnchor(track, config);
        const bool isSelected = selected && selected->id == track.id;
        const bool eligible = targetEligibleForOutput(track, config, now,width,height);
        const bool guideCurrent = isSelected && guide.eligible && guide.trackId == track.id
            && guide.identity == identity && guide.sampledAt != AimTime{} && guide.sampledAt <= now;
        payload << "{\"id\":" << track.id
                << ",\"class_id\":" << track.detection.classId
                << ",\"has_observation\":" << (track.hasObservation ? "true" : "false")
                << ",\"observed_x\":" << track.observedBox.x
                << ",\"observed_y\":" << track.observedBox.y
                << ",\"observed_w\":" << track.observedBox.w
                << ",\"observed_h\":" << track.observedBox.h
                << ",\"label\":\"" << wideToUtf8(jsonEscape(track.detection.label)) << "\""
                << ",\"confidence\":" << track.detection.confidence
                << ",\"x\":" << track.detection.box.x
                << ",\"y\":" << track.detection.box.y
                << ",\"w\":" << track.detection.box.w
                << ",\"h\":" << track.detection.box.h
                << ",\"missed\":" << track.missed
                << ",\"selected\":" << (isSelected ? "true" : "false")
                << ",\"eligible\":" << (eligible ? "true" : "false")
                << ",\"observation_age_ms\":";
        if (track.hasObservation && track.lastUpdate != AimTime{} && track.lastUpdate <= now)
            payload << std::chrono::duration<double, std::milli>(now - track.lastUpdate).count();
        else payload << "null";
        payload
                << ",\"anchor_x\":" << anchorX
                << ",\"anchor_y\":" << anchorY
                << ",\"guide_valid\":" << (guideCurrent ? "true" : "false")
                << ",\"predicted_x\":" << (guideCurrent ? guide.x : anchorX)
                << ",\"predicted_y\":" << (guideCurrent ? guide.y : anchorY)
                << '}';
    }
    payload << "]}";
    return payload.str();
}

class TargetSelector {
    struct RetainedLock {
        int trackId = 0, classId = -1;
        double anchorX = 0, anchorY = 0;
        RectF box{};
        AimTime observedAt{};
    };
public:
    bool toggleManualLock() {
        if (!m_locked) return false;
        m_manualLocked = !m_manualLocked;
        return true;
    }
    [[nodiscard]] bool manuallyLocked() const { return m_manualLocked; }

    std::optional<Track> select(std::vector<Track>& tracks, int width, int height, const AppConfig& config,
                                AimTime now = AimClock::now()) {
        std::vector<Track*> visible;
        Track* current = nullptr;
        for (auto& track : tracks) {
            track.selected = false;
            // Keep weaker fresh observations as identity-ambiguity evidence.
            // Acquisition thresholds gate selection, not the evidence set.
            if (targetObservationFresh(track, config, now)) visible.push_back(&track);
            if (track.id == m_locked) current = &track;
        }
        // Crossing an exclusion boundary ends lock ownership immediately, even
        // for manual locks; lost-target grace must not revive the excluded ID.
        if (current && targetExcluded(*current, config,width,height)) {
            m_locked = 0; m_manualLocked = false; m_retained.reset();
            m_nearWaitStarted.reset(); current = nullptr;
        }
        const auto distance = [&](const Track& track) {
            const auto [x, y] = targetAnchor(track, config);
            return anchorDistanceFromFrameCenter(x, y, width, height, config);
        };
        const auto band = [&](const Track& track) {
            const double d = distance(track);
            return d <= std::max(0, config.snapRadius) ? 0 : d <= std::max(config.snapRadius, config.nearRadius) ? 1 : 2;
        };
        const auto confirmed = [&](const Track& track) {
            return track.age >= config.minimumTrackAge || (config.snapBypassesConfirmation && band(track) == 0);
        };
        const auto score = [&](const Track& track) {
            switch (config.strategy) {
            case 1: return 1.0 - track.detection.confidence;
            case 2: return -track.detection.box.area();
            case 3: return track.detection.box.area();
            case 4: return std::hypot(track.vx, track.vy);
            default: return distance(track);
            }
        };
        const auto preferred = [&](const Track& a, const Track& b) {
            const bool watchedA = classListed(config.watchlist, a.detection.classId);
            const bool watchedB = classListed(config.watchlist, b.detection.classId);
            return watchedA != watchedB ? watchedA : classPriority(a, config) > classPriority(b, config);
        };
        const auto better = [&](const Track& a, const Track& b) {
            if (preferred(a, b)) return true;
            if (preferred(b, a)) return false;
            return band(a) != band(b) ? band(a) < band(b) : score(a) < score(b);
        };
        const auto mark = [&](Track* track) -> std::optional<Track> {
            track->selected = true;
            m_locked = track->id;
            m_nearWaitStarted.reset();
            if (track->missed == 0 && track->identityCertain && track->hasObservation) {
                const auto [x, y] = targetAnchor(*track, config);
                m_retained = RetainedLock{track->id, track->detection.classId, x, y,
                                         track->observedBox, track->lastUpdate};
            }
            return *track;
        };
        const bool currentVisible = current && targetEligibleForOutput(*current, config, now,width,height);
        if (currentVisible && distance(*current) <= config.retentionRadius) {
            if (m_manualLocked || now - m_lockedSince < std::chrono::milliseconds(config.lockPersistenceMs)) {
                m_challengerId = 0; return mark(current);
            }
            Track* challenger = nullptr;
            for (auto* candidate : visible) {
                if (targetExcluded(*candidate,config,width,height) || candidate->id == current->id || candidate->detection.confidence < acquisitionConfidence(config)
                    || !confirmed(*candidate) || distance(*candidate) > config.acquisitionRadius) continue;
                if (!challenger || better(*candidate, *challenger)) challenger = candidate;
            }
            if (!challenger || !materiallyBetter(*challenger, *current, config, distance, band)) {
                m_challengerId = 0; return mark(current);
            }
            // A one-frame score/zone fluctuation must not steal a valid lock.
            // Explicit class/watchlist priority still takes effect immediately.
            // Evidence uses distinct capture time, so repeated selector calls or
            // a slow delivery cannot turn a single picture into confirmation.
            if (!preferred(*challenger, *current)) {
                if (m_challengerId != challenger->id) {
                    m_challengerId = challenger->id;
                    m_challengerSince = challenger->lastUpdate;
                    return mark(current);
                }
                if (challenger->lastUpdate <= m_challengerSince
                    || challenger->lastUpdate - m_challengerSince < std::chrono::milliseconds(50)) return mark(current);
            }
            m_challengerId = 0;
            m_lockedSince = now;
            return mark(challenger);
        }
        m_challengerId = 0;
        // Memory may reserve a lock, but missing/uncertain tracks cannot move.
        const double holdMs = legacyDurationMs(config.lostTargetTimeoutFrames, config.lostTargetTimeoutMs);
        const double graceMs = std::min(holdMs, legacyDurationMs(config.occlusionGraceFrames, config.occlusionGraceMs));
        if (m_retained && !currentVisible && now >= m_retained->observedAt
            && std::chrono::duration<double, std::milli>(now - m_retained->observedAt).count() <= holdMs) {
            const double ageMs = std::chrono::duration<double, std::milli>(now - m_retained->observedAt).count();
            if (config.occlusionHandling && !m_manualLocked && ageMs <= graceMs) {
                Track* recovery = nullptr;
                int plausible = 0;
                const double diagonal = std::hypot(m_retained->box.w, m_retained->box.h);
                const double radius = std::min({static_cast<double>(config.retentionRadius),
                    static_cast<double>(config.occlusionReacquireRadius), diagonal * 0.5});
                for (auto* candidate : visible) {
                    if (candidate->detection.classId != m_retained->classId) continue;
                    const auto [x, y] = targetAnchor(*candidate, config);
                    const auto& box = candidate->observedBox;
                    const double sizeRatio = std::max({box.w / std::max(1.0, m_retained->box.w),
                        m_retained->box.w / std::max(1.0, box.w), box.h / std::max(1.0, m_retained->box.h),
                        m_retained->box.h / std::max(1.0, box.h)});
                    if (sizeRatio > 1.5 || std::hypot(x - m_retained->anchorX, y - m_retained->anchorY) > radius) continue;
                    ++plausible;
                    if (candidate->age >= config.minimumTrackAge
                        && candidate->detection.confidence >= acquisitionConfidence(config)
                        && !targetExcluded(*candidate,config,width,height)) recovery = candidate;
                }
                // Preferences cannot substitute for identity evidence.
                if (plausible == 1 && recovery) {
                    m_lockedSince = now;
                    return mark(recovery);
                }
            }
            if (current) { current->selected = true; return *current; }
            return std::nullopt;
        }
        m_locked = 0; m_manualLocked = false; m_retained.reset();
        Track* best = nullptr;
        bool nearContender = false;
        for (auto* candidate : visible) {
            if (targetExcluded(*candidate,config,width,height)) continue;
            if (candidate->detection.confidence < acquisitionConfidence(config)) continue;
            if (distance(*candidate) > config.acquisitionRadius) continue;
            if (!confirmed(*candidate)) { if (band(*candidate) <= 1) nearContender = true; continue; }
            if (!best || better(*candidate, *best)) best = candidate;
        }
        if (nearContender && (!best || band(*best) == 2)) {
            if (!m_nearWaitStarted) m_nearWaitStarted = now;
            if (now - *m_nearWaitStarted < std::chrono::milliseconds(config.nearCandidateWaitMs)) return std::nullopt;
        }
        // Preserve the wait budget across contender replacement/disappearance.
        if (!best) return std::nullopt;
        m_lockedSince = now;
        return mark(best);
    }
private:
    static int classPriority(const Track& track, const AppConfig& config) {
        const auto rule = config.classPolicies.find(track.detection.classId);
        return rule == config.classPolicies.end() ? 0 : rule->second.priority;
    }
    template <typename Distance, typename Band>
    static bool materiallyBetter(const Track& candidate, const Track& current, const AppConfig& config, const Distance& distance, const Band& band) {
        const bool candidateWatched = classListed(config.watchlist, candidate.detection.classId);
        const bool currentWatched = classListed(config.watchlist, current.detection.classId);
        if (candidateWatched != currentWatched) return candidateWatched;
        const int a = classPriority(candidate, config), b = classPriority(current, config);
        if (a != b) return a > b;
        const int candidateBand = band(candidate), currentBand = band(current);
        if (candidateBand != currentBand) return candidateBand < currentBand;
        const double margin = std::clamp(config.switchingThreshold, 0.0, 0.95);
        switch (config.strategy) {
        case 1: return candidate.detection.confidence > current.detection.confidence + margin;
        case 2: return candidate.detection.box.area() > current.detection.box.area() * (1.0 + margin);
        case 3: return candidate.detection.box.area() < current.detection.box.area() * (1.0 - margin);
        case 4: return std::hypot(candidate.vx, candidate.vy) < std::hypot(current.vx, current.vy) * (1.0 - margin);
        default: return distance(candidate) < distance(current) * (1.0 - margin);
        }
    }
    int m_locked = 0;
    int m_challengerId = 0;
    AimTime m_challengerSince{};
    bool m_manualLocked = false;
    std::chrono::steady_clock::time_point m_lockedSince{};
    std::optional<RetainedLock> m_retained;
    std::optional<AimTime> m_nearWaitStarted;
};

int headlessKeyFromName(const std::wstring& value) {
    if (value == L"left") return VK_LBUTTON;
    if (value == L"middle") return VK_MBUTTON;
    if (value == L"shift") return VK_LSHIFT;
    if (value == L"control") return VK_LCONTROL;
    if (value == L"space") return VK_SPACE;
    if (value == L"f") return 'F';
    if (value == L"g") return 'G';
    return VK_RBUTTON;
}

std::optional<int> quickReleaseKeyFromName(const std::wstring& name) {
    if (name == L"none") return 0;
    if (name == L"mouse4") return VK_XBUTTON1;
    if (name == L"mouse5") return VK_XBUTTON2;
    if (name == L"middle" || name == L"shift" || name == L"control" || name == L"space")
        return headlessKeyFromName(name);
    return std::nullopt;
}

struct XInputGamepad {
    WORD buttons = 0;
    BYTE leftTrigger = 0;
    BYTE rightTrigger = 0;
    SHORT thumbLX = 0;
    SHORT thumbLY = 0;
    SHORT thumbRX = 0;
    SHORT thumbRY = 0;
};

struct XInputState {
    DWORD packetNumber = 0;
    XInputGamepad gamepad{};
};

struct ControllerSnapshot {
    bool connected = false;
    bool bindingDown = false;
    DWORD slot = 0;
    XInputGamepad gamepad{};
};

constexpr WORD kPadDpadUp = 0x0001;
constexpr WORD kPadDpadDown = 0x0002;
constexpr WORD kPadDpadLeft = 0x0004;
constexpr WORD kPadDpadRight = 0x0008;
constexpr WORD kPadStart = 0x0010;
constexpr WORD kPadBack = 0x0020;
constexpr WORD kPadLeftThumb = 0x0040;
constexpr WORD kPadRightThumb = 0x0080;
constexpr WORD kPadLeftShoulder = 0x0100;
constexpr WORD kPadRightShoulder = 0x0200;
constexpr WORD kPadA = 0x1000;
constexpr WORD kPadB = 0x2000;
constexpr WORD kPadX = 0x4000;
constexpr WORD kPadY = 0x8000;

int controllerBindingFromName(const std::wstring& value) {
    if (value == L"a") return 0;
    if (value == L"b") return 1;
    if (value == L"x") return 2;
    if (value == L"y") return 3;
    if (value == L"left_shoulder") return 4;
    if (value == L"right_shoulder") return 5;
    if (value == L"left_thumb") return 6;
    if (value == L"right_thumb") return 7;
    if (value == L"back") return 8;
    if (value == L"start") return 9;
    if (value == L"dpad_up") return 10;
    if (value == L"dpad_down") return 11;
    if (value == L"dpad_left") return 12;
    if (value == L"dpad_right") return 13;
    if (value == L"left_trigger") return 14;
    return 15;  // right trigger
}

bool isKnownControllerBinding(const std::wstring& value) {
    return value == L"a" || value == L"b" || value == L"x" || value == L"y"
           || value == L"left_shoulder" || value == L"right_shoulder"
           || value == L"left_thumb" || value == L"right_thumb"
           || value == L"back" || value == L"start"
           || value == L"dpad_up" || value == L"dpad_down"
           || value == L"dpad_left" || value == L"dpad_right"
           || value == L"left_trigger" || value == L"right_trigger";
}

bool controllerBindingDown(const XInputGamepad& pad, int binding) {
    switch (binding) {
    case 0: return (pad.buttons & kPadA) != 0;
    case 1: return (pad.buttons & kPadB) != 0;
    case 2: return (pad.buttons & kPadX) != 0;
    case 3: return (pad.buttons & kPadY) != 0;
    case 4: return (pad.buttons & kPadLeftShoulder) != 0;
    case 5: return (pad.buttons & kPadRightShoulder) != 0;
    case 6: return (pad.buttons & kPadLeftThumb) != 0;
    case 7: return (pad.buttons & kPadRightThumb) != 0;
    case 8: return (pad.buttons & kPadBack) != 0;
    case 9: return (pad.buttons & kPadStart) != 0;
    case 10: return (pad.buttons & kPadDpadUp) != 0;
    case 11: return (pad.buttons & kPadDpadDown) != 0;
    case 12: return (pad.buttons & kPadDpadLeft) != 0;
    case 13: return (pad.buttons & kPadDpadRight) != 0;
    case 14: return pad.leftTrigger >= 30;
    default: return pad.rightTrigger >= 30;
    }
}

class XInputReader {
public:
    ~XInputReader() {
        if (m_library) FreeLibrary(m_library);
    }

    void resetTrigger() { m_trigger.reset(); }

    ControllerSnapshot sample(int configuredSlot, int binding, std::optional<DWORD> ignoredSlot = std::nullopt, int press = 30, int release = 30, int source = 0) {
        ControllerSnapshot snapshot;
        if (!load()) { m_trigger.reset(); return snapshot; }
        const DWORD first = configuredSlot > 0 ? static_cast<DWORD>(configuredSlot - 1) : 0;
        const DWORD last = configuredSlot > 0 ? first + 1 : 4;
        for (DWORD slot = first; slot < last; ++slot) {
            // A virtual output controller has no user input. Excluding its
            // XInput slot prevents it from displacing a physical controller
            // when this profile uses automatic controller selection.
            if (ignoredSlot && slot == *ignoredSlot) continue;
            // Asking Windows about an empty slot is slow. Check one again only
            // a few times per second; connected slots are read every time.
            const ULONGLONG tick = GetTickCount64();
            if (tick < m_retryAt[slot]) continue;
            XInputState state{};
            if (m_getState(slot, &state) != ERROR_SUCCESS) { m_retryAt[slot] = tick + 250; continue; }
            m_retryAt[slot] = 0;
            snapshot.connected = true;
            snapshot.slot = slot;
            snapshot.gamepad = state.gamepad;
            if (binding == 14 || binding == 15) {
                const int value = binding == 14 ? state.gamepad.leftTrigger : state.gamepad.rightTrigger;
                snapshot.bindingDown = m_trigger.sample(value, press, release,
                    static_cast<int>(slot) + binding * 4 + source * 128 + configuredSlot * 512);
            } else {
                m_trigger.reset();
                snapshot.bindingDown = controllerBindingDown(state.gamepad, binding);
            }
            return snapshot;
        }
        m_trigger.reset();
        return snapshot;
    }

private:
    vaporlock::ControllerTrigger m_trigger;
    using GetState = DWORD(WINAPI*)(DWORD, XInputState*);

    bool load() {
        if (m_attempted) return m_getState != nullptr;
        m_attempted = true;
        for (const wchar_t* name : {L"xinput1_4.dll", L"xinput1_3.dll", L"xinput9_1_0.dll"}) {
            m_library = LoadLibraryW(name);
            if (!m_library) continue;
            m_getState = reinterpret_cast<GetState>(GetProcAddress(m_library, "XInputGetState"));
            if (m_getState) return true;
            FreeLibrary(m_library);
            m_library = nullptr;
        }
        return false;
    }

    std::array<ULONGLONG, 4> m_retryAt{};
    HMODULE m_library = nullptr;
    GetState m_getState = nullptr;
    bool m_attempted = false;
};

bool applyLiveSetting(AppConfig& config, const std::wstring& field, const std::wstring& value) {
    if (field == L"class_policies") return parseClassPolicies(value, config.classPolicies);
    auto integer = [&](int& target, int minimum, int maximum) {
        wchar_t* end = nullptr;
        const long long parsed = std::wcstoll(value.c_str(), &end, 10);
        if (end == value.c_str() || *end != L'\0') return false;
        target = static_cast<int>(std::clamp(parsed, static_cast<long long>(minimum), static_cast<long long>(maximum)));
        return true;
    };
    auto decimal = [&](double& target, double minimum, double maximum) {
        wchar_t* end = nullptr;
        const double parsed = std::wcstod(value.c_str(), &end);
        if (end == value.c_str() || *end != L'\0' || !std::isfinite(parsed)) return false;
        target = std::clamp(parsed, minimum, maximum);
        return true;
    };
    auto boolean = [&](bool& target) {
        if (value == L"1" || value == L"true") { target = true; return true; }
        if (value == L"0" || value == L"false") { target = false; return true; }
        return false;
    };

    // New settings reject out-of-domain values instead of silently clamping.
    auto boundedDecimal = [&](double& target, double maximum) {
        wchar_t* end = nullptr;
        const double parsed = std::wcstod(value.c_str(), &end);
        if (end == value.c_str() || *end != L'\0' || !std::isfinite(parsed)
            || parsed < 0.0 || parsed > maximum) return false;
        target = parsed; return true;
    };
    if (field == L"assistance_x") return boundedDecimal(config.assistanceX, 4.0);
    if (field == L"assistance_y") return boundedDecimal(config.assistanceY, 4.0);
    if (field == L"controller_output_deadzone") return boundedDecimal(config.controllerOutputDeadzone, 0.5);
    if (field == L"acquire_confidence") return boundedDecimal(config.acquireConfidence, 1.0);
    if (field == L"retain_confidence") return boundedDecimal(config.retainConfidence, 1.0);

    if (field == L"confidence") {
        if (!decimal(config.confidence, 0.01, 1.0)) return false;
        config.modelConfidenceActive = false;
        return true;
    }
    if (field == L"nms_iou") return decimal(config.iou, 0.01, 1.0);
    if (field == L"nms_enabled") return boolean(config.nmsEnabled);
    if (field == L"nms_class_agnostic") return boolean(config.nmsClassAgnostic);
    if (field == L"model_coordinate_units") {
        if (value == L"auto") config.modelCoordinateUnits = 0;
        else if (value == L"pixels") config.modelCoordinateUnits = 1;
        else if (value == L"normalized") config.modelCoordinateUnits = 2;
        else return false;
        return true;
    }
    if (field == L"model_output_format") {
        if (value == L"auto") config.modelOutputFormat = 0;
        else if (value == L"yolo-class") config.modelOutputFormat = 1;
        else if (value == L"yolo-objectness") config.modelOutputFormat = 2;
        else if (value == L"end-to-end") config.modelOutputFormat = 3;
        else return false;
        return true;
    }
    if (field == L"max_detections") return integer(config.maxDetections, 1, 5000);
    if (field == L"resize_mode") {
        if (value == L"stretch") { config.letterbox = false; return true; }
        if (value == L"letterbox") { config.letterbox = true; return true; }
        return false;
    }
    if (field == L"require_native_pixels") return boolean(config.requireNativePixels);
    if (field == L"class_filter") { config.classFilter = value; return true; }

    if (field == L"monitor") return integer(config.captureMonitor, 0, 32);
    if (field == L"region_x") return integer(config.captureRegion.xOffset, -1000000, 1000000);
    if (field == L"region_y") return integer(config.captureRegion.yOffset, -1000000, 1000000);
    if (field == L"region_width") return integer(config.captureRegion.width, 1, 1000000);
    if (field == L"region_height") return integer(config.captureRegion.height, 1, 1000000);
    if (field == L"capture_fps") return vaporlock::pipeline::parseFrameRate(value, config.captureFps, true);
    if (field == L"inference_fps") return vaporlock::pipeline::parseFrameRate(value, config.inferenceFps);
    if (field == L"frame_skip") return integer(config.frameSkip, 0, 600);

    if (field == L"match_iou") return decimal(config.matchIou, 0.01, 1.0);
    if (field == L"max_missed") {
        if (!integer(config.maxMissed, 0, 600)) return false;
        config.trackRetentionMs = static_cast<int>(std::lround(config.maxMissed * 1000.0 / kLegacyResponseHz));
        return true;
    }
    if (field == L"smoothing") return decimal(config.smoothing, 0.0, 0.95);
    if (field == L"box_smoothing") return decimal(config.boxSmoothing, 0.0, 0.95);
    if (field == L"anchor_smoothing") return decimal(config.anchorSmoothing, 0.0, 0.98);
    if (field == L"anchor_settle_radius") return decimal(config.anchorSettleRadius, 0.0, 1000000.0);
    if (field == L"overlay_segmentation_masks") return boolean(config.overlaySegmentationMasks);
    if (field == L"segmentation_mask_limit") return integer(config.segmentationMaskLimit, 0, 128);
    if (field == L"segmentation_mask_threshold") return decimal(config.segmentationMaskThreshold, 0.01, 0.99);
    if (field == L"predict_lost") return boolean(config.predictLost);
    if (field == L"prediction_lead_ms") return integer(config.predictionLeadMs, 0, 1000000);
    if (field == L"prediction_limit_ms") return integer(config.predictionLimitMs, 1, 1000000);
    if (field == L"prediction_max_speed") return decimal(config.predictionMaxSpeed, 0.0, 1000000.0);
    if (field == L"prediction_max_acceleration") return decimal(config.predictionMaxAcceleration, 0.0, 1000000.0);
    if (field == L"prediction_max_distance") return decimal(config.predictionMaxDistance, 0.0, 1000000.0);
    if (field == L"prediction_noise_floor") return decimal(config.predictionNoiseFloor, 0.0, 1000000.0);
    if (field == L"track_retention_ms") return integer(config.trackRetentionMs, 0, 1000000);
    if (field == L"lost_target_timeout_ms") return integer(config.lostTargetTimeoutMs, 0, 1000000);
    if (field == L"occlusion_grace_ms") return integer(config.occlusionGraceMs, 0, 1000000);
    if (field == L"snap_bypasses_confirmation") return boolean(config.snapBypassesConfirmation);
    if (field == L"near_candidate_wait_ms") return integer(config.nearCandidateWaitMs, 0, 1000000);

    if (field == L"strategy") return integer(config.strategy, 0, 4);
    if (field == L"acquisition_radius") return integer(config.acquisitionRadius, 1, 1000000);
    if (field == L"near_radius") return integer(config.nearRadius, 0, 1000000);
    if (field == L"snap_radius") return integer(config.snapRadius, 0, 1000000);
    if (field == L"retention_radius") return integer(config.retentionRadius, 1, 1000000);
    if (field == L"fov_shape") {
        if (value == L"circle") config.fovShape = 0;
        else if (value == L"rectangle") config.fovShape = 1;
        else return false;
        return true;
    }
    if (field == L"switching") return decimal(config.switchingThreshold, 0.0, 0.95);
    if (field == L"lock_persistence_ms") return integer(config.lockPersistenceMs, 0, 1000000);
    if (field == L"lost_target_timeout") {
        if (!integer(config.lostTargetTimeoutFrames, 0, 1000000)) return false;
        config.lostTargetTimeoutMs = static_cast<int>(std::lround(config.lostTargetTimeoutFrames * 1000.0 / kLegacyResponseHz));
        return true;
    }
    if (field == L"minimum_track_age") return integer(config.minimumTrackAge, 1, 1000000);
    if (field == L"anchor_mode") {
        if (value == L"center") config.anchorMode = 0;
        else if (value == L"top") config.anchorMode = 1;
        else if (value == L"bottom") config.anchorMode = 2;
        else if (value == L"upper-quarter") config.anchorMode = 3;
        else return false;
        return true;
    }
    if (field == L"anchor_x") return decimal(config.anchorOffsetX, -1.0, 1.0);
    if (field == L"anchor_y") return decimal(config.anchorOffsetY, -1.0, 1.0);
    if (field == L"watchlist") {
        config.watchlist = value;
        return true;
    }
    if (field == L"occlusion_handling") return boolean(config.occlusionHandling);
    if (field == L"occlusion_grace_frames") {
        if (!integer(config.occlusionGraceFrames, 0, 1000000)) return false;
        config.occlusionGraceMs = static_cast<int>(std::lround(config.occlusionGraceFrames * 1000.0 / kLegacyResponseHz));
        return true;
    }
    if (field == L"occlusion_reacquire_radius") return integer(config.occlusionReacquireRadius, 0, 1000000);

    if (field == L"movement_enabled") {
        bool requested = false;
        if (!boolean(requested)) return false;
        config.movementEnabled = requested && !config.observeOnly;
        return true;
    }
    if (field == L"activation_mode") { config.activationMode = value == L"toggle" ? 1 : 0; return value == L"hold" || value == L"toggle"; }
    if (field == L"activation_key") {
        const int key = headlessKeyFromName(value);
        config.activationKey = key == VK_LSHIFT ? 1 : key == VK_LCONTROL ? 2 : key == VK_SPACE ? 3 : 0;
        return value == L"right" || value == L"shift" || value == L"control" || value == L"space";
    }
    if (field == L"quick_release_key") {
        const auto key = quickReleaseKeyFromName(value);
        if (!key) return false;
        config.quickReleaseKey = *key;
        return true;
    }
    if (field == L"activation_source") {
        config.activationSource = value == L"controller" ? 1 : value == L"either" ? 2 : 0;
        return value == L"keyboard" || value == L"controller" || value == L"either";
    }
    if (field == L"controller_slot") return integer(config.controllerSlot, 0, 4);
    if (field == L"controller_binding") {
        if (!isKnownControllerBinding(value)) return false;
        config.controllerBinding = controllerBindingFromName(value);
        return true;
    }
    if (field == L"gain") return decimal(config.movementGain, 0.0, 1000000.0);
    if (field == L"max_step") return integer(config.maxStep, 1, 1000000);
    if (field == L"deadzone") return integer(config.deadzone, 0, 1000000);
    if (field == L"movement_smoothing") return decimal(config.movementSmoothing, 0.0, 0.95);
    if (field == L"output_rate") return integer(config.outputRate, 1, 1000000);
    if (field == L"output_max_observation_age_ms") return integer(config.outputMaxObservationAgeMs, 1, 2000);
    if (field == L"input_units_per_pixel_x") return decimal(config.inputUnitsPerPixelX, 0.001, 1000.0);
    if (field == L"input_units_per_pixel_y") return decimal(config.inputUnitsPerPixelY, 0.001, 1000.0);
    if (field == L"max_speed") return decimal(config.maxSpeed, 0.0, 1000000.0);
    if (field == L"aim_reference") {
        if (value == L"capture-center") config.aimReference = 0;
        else if (value == L"crosshair-offset") config.aimReference = 1;
        else return false;
        return true;
    }
    if (field == L"aim_reference_x") return decimal(config.aimReferenceX, -1000000.0, 1000000.0);
    if (field == L"aim_reference_y") return decimal(config.aimReferenceY, -1000000.0, 1000000.0);
    if (field == L"motion_compensation_enabled") {
        bool requested = false;
        if (!boolean(requested)) return false;
        config.motionCompensationEnabled = requested && !config.observeOnly;
        return true;
    }
    if (field == L"motion_compensation_activation_mode") {
        config.motionCompensationActivationMode = value == L"click" ? 1 : value == L"constant" ? 2 : value == L"automatic" ? 3 : 0;
        return value == L"hold" || value == L"click" || value == L"constant" || value == L"automatic";
    }
    if (field == L"motion_compensation_activation_key") {
        const int key = headlessKeyFromName(value);
        if (key == 0) return false;
        config.motionCompensationActivationKey = value;
        return true;
    }
    if (field == L"motion_compensation_mode") {
        config.motionCompensationMode = value == L"automatic" ? 1 : value == L"combined" ? 2 : 0;
        return value == L"preset" || value == L"automatic" || value == L"combined";
    }
    if (field == L"motion_compensation_vertical") return decimal(config.motionCompensationVertical, -1000000.0, 1000000.0);
    if (field == L"motion_compensation_horizontal") return decimal(config.motionCompensationHorizontal, -1000000.0, 1000000.0);
    if (field == L"motion_compensation_strength") return decimal(config.motionCompensationStrength, 0.0, 1000000.0);
    if (field == L"motion_compensation_auto_min_tracks") return integer(config.motionCompensationAutoMinTracks, 2, 1000000);
    if (field == L"motion_compensation_auto_consensus") return decimal(config.motionCompensationAutoConsensus, 0.001, 1000000.0);
    if (field == L"motion_compensation_auto_smoothing") return decimal(config.motionCompensationAutoSmoothing, 0.0, 0.999);
    if (field == L"motion_compensation_auto_max_rate") return decimal(config.motionCompensationAutoMaxRate, 0.001, 1000000.0);
    if (field == L"event_action_enabled") {
        bool requested = false;
        if (!boolean(requested)) return false;
        config.eventActionEnabled = requested && !config.observeOnly;
        return true;
    }
    if (field == L"event_action_requires_activation") return boolean(config.eventActionRequiresActivation);
    if (field == L"event_action_mode") {
        config.eventActionMode = value == L"hold" ? 1 : 0;
        return value == L"click" || value == L"hold";
    }
    if (field == L"event_action_button") {
        config.eventActionButton = value == L"right" ? 1 : value == L"middle" ? 2 : 0;
        return value == L"left" || value == L"right" || value == L"middle";
    }
    if (field == L"event_action_cooldown_ms") return integer(config.eventActionCooldownMs, 0, 86400000);
    if (field == L"virtual_controller_manual_priority") return boolean(config.virtualControllerManualPriority);
    if (field == L"virtual_controller_stick") { config.controllerOutputStick = value == L"left" ? 0 : 1; return value == L"left" || value == L"right"; }
    if (field == L"virtual_controller_strength") return decimal(config.controllerOutputStrength, 0.0, 64.0);
    if (field == L"kbm_sensitivity_x") return decimal(config.keyboardMouse.sensitivityX, 0.01, 100.0);
    if (field == L"kbm_sensitivity_y") return decimal(config.keyboardMouse.sensitivityY, 0.01, 100.0);
    if (field == L"kbm_curve") return decimal(config.keyboardMouse.curve, 0.2, 4.0);
    if (field == L"kbm_deadzone") return decimal(config.keyboardMouse.deadzone, 0.0, 0.5);
    if (field == L"kbm_smoothing_ms") return integer(config.keyboardMouse.smoothingMs, 4, 100);
    if (field == L"kbm_invert_y") return boolean(config.keyboardMouse.invertY);
    if (field == L"kbm_block_input") return boolean(config.keyboardMouse.blockInput);
    if (field == L"kbm_bindings") return vaporlock::kbm::parseBindings(value, config.keyboardMouse.bindings);
    if (field == L"kbm_toggle_key") {
        const auto key = vaporlock::kbm::keyFromName(value);
        if (!key || *key < VK_BACK || *key == vaporlock::kbm::kWheelUp || *key == vaporlock::kbm::kWheelDown) return false;
        config.keyboardMouse.toggleKey = *key;
        return true;
    }
    if (field == L"invert_x") return boolean(config.invertX);
    if (field == L"invert_y") return boolean(config.invertY);
    if (field == L"response_curve") {
        const int requested = value == L"abcurves" ? 2 : value == L"quadratic" ? 1 : 0;
        if (value != L"linear" && value != L"quadratic" && value != L"abcurves") return false;
        // Loading a planner and replacing its coordinate state is a session operation.
        if ((requested == 2) != (config.responseCurve == 2)) return false;
        config.responseCurve = requested;
        return true;
    }

    if (field == L"preview_enabled") return boolean(config.previewEnabled);
    if (field == L"preview_fps") return integer(config.previewFps, 1, 120);
    if (field == L"preview_quality") return integer(config.previewQuality, 30, 100);
    if (field == L"preview_lossless") return boolean(config.previewLossless);
    if (field == L"overlay_enabled") return boolean(config.overlayEnabled);
    if (field == L"overlay_boxes") return boolean(config.overlayBoxes);
    if (field == L"overlay_motion") return boolean(config.overlayMotion);
    if (field == L"overlay_fov") return boolean(config.overlayFov);
    if (field == L"overlay_metadata") return boolean(config.overlayMetadata);

    if (field == L"dataset_enabled") return boolean(config.datasetEnabled);
    if (field == L"true_capture_enabled") return boolean(config.trueCaptureEnabled);
    if (field == L"dataset_capture_confidence_enabled") return boolean(config.datasetCaptureConfidenceEnabled);
    if (field == L"dataset_capture_requires_activation") return boolean(config.datasetCaptureRequiresActivation);
    if (field == L"dataset_directory") { config.datasetDirectory = value; return true; }
    if (field == L"dataset_min_confidence") return vaporlock::collection::confidence(value, config.datasetMinConfidence);
    if (field == L"dataset_interval_ms") return vaporlock::collection::integer(value, 100, 1000000, config.datasetIntervalMs);
    if (field == L"dataset_max_images") return vaporlock::collection::integer(value, 0, 1000000, config.datasetMaxImages);
    if (field == L"dataset_max_mib") return vaporlock::collection::integer(value, 0, 1000000, config.datasetMaxMiB);
    if (field == L"dataset_selected_only" || field == L"dataset_require_detections") return true;
    if (field == L"dataset_jpeg_quality") return vaporlock::collection::integer(value, 30, 100, config.datasetJpegQuality);
    return false;
}

class LiveConfigReader {
public:
    bool stopRequested() const { return m_stopRequested; }
    std::uint64_t takeRejectedEpoch() { return std::exchange(m_rejectedEpoch, 0); }
    bool applyAvailable(AppConfig& config) {
        bool changed = false;
        const HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
        if (!input || input == INVALID_HANDLE_VALUE) return false;
        for (;;) {
            DWORD available = 0;
            if (!PeekNamedPipe(input, nullptr, 0, nullptr, &available, nullptr) || available == 0) break;
            std::array<char, 1024> chunk{};
            DWORD read = 0;
            if (!ReadFile(input, chunk.data(), static_cast<DWORD>(std::min<std::size_t>(chunk.size(), available)), &read, nullptr) || read == 0) break;
            // The GUI only emits small one-line commands. Bound incomplete
            // input so a damaged pipe cannot grow the native process forever.
            if (m_buffer.size() + read > kMaximumBufferedBytes) m_buffer.clear();
            m_buffer.append(chunk.data(), read);
        }
        for (;;) {
            const std::size_t newline = m_buffer.find('\n');
            if (newline == std::string::npos) break;
            std::string line = m_buffer.substr(0, newline);
            m_buffer.erase(0, newline + 1);
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line == "STOP_CAPTURE") {
                m_stopRequested = true;
                return false;
            }
            const std::size_t tab = line.find('\t');
            if (tab == std::string::npos || tab == 0) continue;
            const auto epochTab = line.find('\t', tab + 1);
            std::uint64_t epoch = config.visualEpoch;
            if (epochTab != std::string::npos) {
                const auto text = line.substr(epochTab + 1);
                if (text.empty() || text.size() > 15 || text.find_first_not_of("0123456789") != std::string::npos) continue;
                epoch = 0;
                for (const char digit : text) epoch = epoch * 10 + (digit - '0');
                if (epoch <= config.visualEpoch) continue;
            }
            // A rejected epoch command stops this GUI session. Do not apply a
            // later queued command and accidentally acknowledge past the failure.
            // Keep this latched until a new process owns a fresh command stream.
            if (m_rejectionLatched) {
                if (epochTab != std::string::npos) m_rejectedEpoch = epoch;
                continue;
            }
            AppConfig proposed = config;
            if (applyLiveSetting(proposed, narrowToWide(line.substr(0, tab)),
                                 narrowToWide(line.substr(tab + 1, epochTab == std::string::npos ? epochTab : epochTab - tab - 1)))) {
                applySessionSafety(proposed);
                proposed.visualEpoch = epoch;
                config = std::move(proposed);
                changed = true;
            } else if (epochTab != std::string::npos) {
                m_rejectionLatched = true;
                m_rejectedEpoch = epoch;
            }
        }
        return changed;
    }

private:
    static constexpr std::size_t kMaximumBufferedBytes = 64 * 1024;
    std::string m_buffer;
    std::uint64_t m_rejectedEpoch = 0;
    bool m_rejectionLatched = false;
    bool m_stopRequested = false;
};

#pragma pack(push, 1)
struct ControllerHostFrame {
    std::uint32_t magic = 0x48434C56; // "VLCH" little-endian
    std::uint16_t version = 2;
    WORD buttons = 0;
    BYTE leftTrigger = 0;
    BYTE rightTrigger = 0;
    SHORT leftX = 0;
    SHORT leftY = 0;
    SHORT rightX = 0;
    SHORT rightY = 0;
    SHORT trackingX = 0;
    SHORT trackingY = 0;
    BYTE flags = 0;
    BYTE reserved = 0;
    std::uint64_t sentAtMilliseconds = 0;
};
#pragma pack(pop)

static_assert(sizeof(ControllerHostFrame) == 32, "Controller bridge wire format changed unexpectedly.");

class ControllerHostOutput {
public:
    explicit ControllerHostOutput(std::wstring pipeName)
        : m_pipePath(L"\\\\.\\pipe\\" + std::move(pipeName)), m_started(GetTickCount64()) { }

    ~ControllerHostOutput() { disconnect(); }
    ControllerHostOutput(const ControllerHostOutput&) = delete;
    ControllerHostOutput& operator=(const ControllerHostOutput&) = delete;

    [[nodiscard]] bool connected() const { return m_pipe != INVALID_HANDLE_VALUE; }
    [[nodiscard]] bool unavailableTooLong() const { return m_failed || (!connected() && GetTickCount64() - m_started > 6000); }
    [[nodiscard]] const std::wstring& lastError() const { return m_lastError; }

    // Guarded trials accept only the frame pipe hosted by the installed service.
    // The control center separately requires the session-specific signed USB receipt.
    bool verifyTrialEndpoint() {
        if (!ensureConnected()) return false;
        ULONG peer = 0;
        if (!GetNamedPipeServerProcessId(m_pipe, &peer) || !peer) return false;
        const auto manager = OpenSCManagerW(nullptr, nullptr, SC_MANAGER_CONNECT);
        if (!manager) return false;
        const auto service = OpenServiceW(manager, L"VaporLockControllerBridge", SERVICE_QUERY_STATUS);
        SERVICE_STATUS_PROCESS status{};
        DWORD bytes = 0;
        const bool ok = service && QueryServiceStatusEx(service, SC_STATUS_PROCESS_INFO,
            reinterpret_cast<BYTE*>(&status), sizeof(status), &bytes)
            && status.dwCurrentState == SERVICE_RUNNING && status.dwProcessId == peer;
        if (service) CloseServiceHandle(service);
        CloseServiceHandle(manager);
        return ok;
    }

    bool send(const ControllerSnapshot& physical, SHORT trackingX, SHORT trackingY,
              bool proxyMode, bool leftStick, bool trackingActive, bool manualPriority) {
        if (!ensureConnected()) return false;

        ControllerHostFrame frame{};
        if (physical.connected) {
            frame.buttons = physical.gamepad.buttons;
            frame.leftTrigger = physical.gamepad.leftTrigger;
            frame.rightTrigger = physical.gamepad.rightTrigger;
            frame.leftX = physical.gamepad.thumbLX;
            frame.leftY = physical.gamepad.thumbLY;
            frame.rightX = physical.gamepad.thumbRX;
            frame.rightY = physical.gamepad.thumbRY;
            frame.flags |= 1 << 0;
        }
        frame.trackingX = trackingX;
        frame.trackingY = trackingY;
        if (proxyMode) frame.flags |= 1 << 1;
        if (leftStick) frame.flags |= 1 << 2;
        if (trackingActive) frame.flags |= 1 << 3;
        if (manualPriority) frame.flags |= 1 << 4;
        frame.sentAtMilliseconds = GetTickCount64();

        const DWORD failure = m_writer.write(m_pipe, &frame, sizeof(frame), 5);
        if (failure == ERROR_SUCCESS) {
            m_lastError.clear();
            return true;
        }
        m_lastError = failure == ERROR_TIMEOUT
            ? L"The controller bridge stopped consuming input. Output was stopped instead of queuing stale movement."
            : L"The Xbox One-compatible controller bridge pipe stopped (Windows error " + std::to_wstring(failure) + L").";
        m_failed = true;
        disconnect();
        return false;
    }

private:
    bool ensureConnected() {
        if (m_failed) return false;
        if (!m_writer.ready()) {
            m_lastError = L"Windows could not prepare asynchronous controller output.";
            m_failed = true;
            return false;
        }
        if (connected()) return true;
        const ULONGLONG now = GetTickCount64();
        if (now < m_nextAttempt) return false;
        m_nextAttempt = now + 150;
        // Startup retries remain paced, but waiting for a busy pipe must not
        // hold the movement scheduler's cancellation lock for 100 ms.
        m_pipe = CreateFileW(m_pipePath.c_str(), GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr);
        if (m_pipe == INVALID_HANDLE_VALUE) {
            const DWORD failure = GetLastError();
            m_lastError = L"Connecting to the Xbox One-compatible controller bridge failed (Windows error "
                          + std::to_wstring(failure) + L").";
            return false;
        }
        return true;
    }

    void disconnect() {
        if (m_pipe != INVALID_HANDLE_VALUE) CloseHandle(m_pipe);
        m_pipe = INVALID_HANDLE_VALUE;
    }

    std::wstring m_pipePath;
    HANDLE m_pipe = INVALID_HANDLE_VALUE;
    ULONGLONG m_started = 0;
    ULONGLONG m_nextAttempt = 0;
    std::wstring m_lastError;
    vaporlock::io::BoundedWindowsWrite m_writer;
    bool m_failed = false;
};

#include "app/AimOutput.h"

// The converted pad is always passed through. Assistance joins the mouse on
// the same stick unless the person asked for their own input to win.
bool sendKeyboardMousePad(ControllerHostOutput& host, const vaporlock::kbm::Pad& pad,
                          const AimReport& report, const AppConfig& settings) {
    ControllerSnapshot source;
    source.connected = true;
    source.gamepad = {pad.buttons, pad.leftTrigger, pad.rightTrigger, pad.leftX, pad.leftY, pad.rightX, pad.rightY};
    const bool left = settings.controllerOutputStick == 0;
    const bool active = report.active && (report.stickX || report.stickY);
    int x = report.stickX, y = report.stickY;
    if (active && !settings.virtualControllerManualPriority) {
        x = std::clamp(x + (left ? pad.leftX : pad.rightX), -32767, 32767);
        y = std::clamp(y + (left ? pad.leftY : pad.rightY), -32767, 32767);
    }
    return host.send(source, static_cast<SHORT>(x), static_cast<SHORT>(y), true, left, active,
                     settings.virtualControllerManualPriority);
}

template<class Capture>
void updateFrameReference(AppConfig& config, const Capture& capture,
                          vaporlock::crosshair::Matcher& matcher, std::uint64_t generation) {
    if (config.hasVideoSource()) {
        matcher.reset();
        const int width = capture.width(), height = capture.height();
        auto reference = vaporlock::crosshair::screenReference(0, 0, capture.videoWidth(), capture.videoHeight(),
            capture.left(), capture.top(), width, height);
        if (config.aimReference == 1) {
            reference.x = width * .5 + config.aimReferenceX;
            reference.y = height * .5 + config.aimReferenceY;
            reference.inside = reference.x >= 0 && reference.y >= 0 && reference.x < width && reference.y < height;
        }
        reference.status = reference.inside ? "video-reference" : "outside-capture";
        config.frameReference = reference;
        return;
    }
    if (!config.crosshairEnabled && config.aimReference == 1) {
        matcher.reset();
        vaporlock::crosshair::Reference reference;
        reference.resolved = true;
        reference.x = capture.width() * .5 + config.aimReferenceX;
        reference.y = capture.height() * .5 + config.aimReferenceY;
        reference.inside = reference.x >= 0 && reference.y >= 0
            && reference.x < capture.width() && reference.y < capture.height();
        reference.status = reference.inside ? "manual" : "outside-capture";
        config.frameReference = reference;
        return;
    }
    int sx=GetSystemMetrics(SM_XVIRTUALSCREEN),sy=GetSystemMetrics(SM_YVIRTUALSCREEN);
    int sw=GetSystemMetrics(SM_CXVIRTUALSCREEN),sh=GetSystemMetrics(SM_CYVIRTUALSCREEN);
    if(config.captureMonitor>0) {
        MONITORINFO info{sizeof(MONITORINFO)};
        if(!GetMonitorInfoW(DesktopCapture::sourceMonitor(config.captureMonitor),&info))sw=sh=0;
        else {sx=info.rcMonitor.left;sy=info.rcMonitor.top;sw=info.rcMonitor.right-sx;sh=info.rcMonitor.bottom-sy;}
    }
    auto ref=vaporlock::crosshair::screenReference(sx,sy,sw,sh,capture.left(),capture.top(),capture.width(),capture.height());
    if(config.captureMonitor==0 && !MonitorFromPoint(POINT{static_cast<LONG>(sx+sw*.5),static_cast<LONG>(sy+sh*.5)},MONITOR_DEFAULTTONULL)) {ref.inside=false;ref.status="screen-gap";}
    if(!config.crosshairEnabled) {
        matcher.reset();
    } else if(config.crosshairTemplate.samples.empty()||config.captureMonitor<=0) {
        matcher.reset();ref.status="recalibrate";
    } else {
        const auto identity=capture.frameIdentity(generation);
        ref=matcher.update(config.crosshairTemplate,{config.captureMonitor,sx,sy,sw,sh,
            config.captureRegion.xOffset,config.captureRegion.yOffset,config.captureRegion.width,config.captureRegion.height},
            capture.bgra(),capture.width(),capture.height(),capture.left(),capture.top(),
            generation,identity.sourceGeneration,identity.frameId,capture.observedAt(),AimClock::now(),ref);
    }
    config.frameReference=ref;
}

#include "app/PreviewWorker.h"
#include "app/AutoTuneTrial.h"
#include "app/AutoTuneDrills.h"

std::string modelInspectionReport(const std::wstring& status, std::optional<float> savedConfidence) {
    std::ostringstream report;
    report.imbue(std::locale::classic());
    report << "{\"type\":\"model\",\"message\":\"" << wideToUtf8(jsonEscape(status)) << "\"";
    if (savedConfidence) {
        report << ",\"saved_confidence\":" << std::setprecision(std::numeric_limits<float>::max_digits10)
               << *savedConfidence;
    }
    report << '}';
    return report.str();
}

void appendConfidenceTelemetry(std::ostream& report, const AppConfig& config) {
    const auto flags = report.flags();
    const auto precision = report.precision();
    report << ",\"confidence_source\":\"" << (config.modelConfidenceActive ? "model" : "manual") << "\""
           << ",\"confidence_threshold\":" << std::defaultfloat
           << std::setprecision(std::numeric_limits<double>::max_digits10) << config.confidence;
    report.flags(flags);
    report.precision(precision);
}

int runHeadless(int argc, wchar_t* argv[]) {
    if (argc == 3 && std::wstring_view(argv[1]) == L"--headless" && std::wstring_view(argv[2]) == L"--auto-tune-drills")
        return auto_tune::runDrills(std::cin, std::cout);
    if (argc == 3 && std::wstring_view(argv[1]) == L"--headless" && std::wstring_view(argv[2]) == L"--list-video-devices") {
        std::vector<vaporlock::video::Device> devices;
        if (!vaporlock::video::listDevices(devices)) {
            std::cout << R"({"type":"error","message":"Windows video device enumeration failed."})" << std::endl;
            return 1;
        }
        std::cout << R"({"type":"video-devices","devices":[)";
        bool first = true;
        for (const auto& device : devices) {
            if (!first) std::cout << ',';
            first = false;
            std::cout << R"({"id":")" << wideToUtf8(jsonEscape(device.id))
                      << R"(","name":")" << wideToUtf8(jsonEscape(device.name)) << R"("})";
        }
        std::cout << "]}" << std::endl;
        return 0;
    }
    if (argc == 3 && std::wstring_view(argv[1]) == L"--headless" && std::wstring_view(argv[2]) == L"--probe-virtual-mouse") {
        std::wstring message;
        const bool available = vaporlock::hardware::probeVirtualMouse(message);
        if (available) message = L"FakerInput 0.1.1 is ready for relative mouse movement.";
        std::cout << R"({"type":"virtual-mouse","ready":)" << (available ? "true" : "false")
                  << R"(,"message":")" << wideToUtf8(jsonEscape(message)) << "\"}" << std::endl;
        return available ? 0 : 1;
    }
    // Exact read-only query, with no model/runtime initialization, capture,
    // input request. Extra arguments never reach this path.
    if (argc == 3 && std::wstring_view(argv[1]) == L"--headless" && std::wstring_view(argv[2]) == L"--capabilities") {
        std::cout << "{\"type\":\"capabilities\",\"protocol_version\":1,\"auto_tune_trial\":1,\"auto_tune_xbox_trial\":1,\"true_capture\":1,\"cuda_preprocess\":"
#if VAPORLOCK_HAS_ONNXRUNTIME && (VAPORLOCK_HAS_CUDA || VAPORLOCK_FORCE_TENSORRT_RTX) && VAPORLOCK_HAS_CUDA_PREPROCESS && !VAPORLOCK_FORCE_DML
                  << "true"
#else
                  << "false"
#endif
                  << ",\"cuda_graph_replay\":"
#if VAPORLOCK_HAS_ONNXRUNTIME && VAPORLOCK_HAS_CUDA && !VAPORLOCK_FORCE_DML && !VAPORLOCK_FORCE_TENSORRT_RTX
                  << "true"
#else
                  << "false"
#endif
#if VAPORLOCK_FORCE_TENSORRT_RTX
                  << ",\"trt_native_graph_replay\":true"
#endif
                  << "}" << std::endl;
        return 0;
    }
    AppConfig config;
    std::wstring previewSharedToken;
    AutoTuneTrial trial;
    std::string trialSample;
    bool inspectModel = false;
    bool graphReplaySpecified = false;
    bool useModelConfidence = false;
    bool manualConfidenceSpecified = false;
    for (int index = 1; index < argc; ++index) {
        const std::wstring argument = argv[index];
        auto next = [&]() -> std::wstring { return ++index < argc ? argv[index] : L""; };
        if (argument == L"--true-capture") {
            config.trueCaptureRoot = next();
            if (!config.trueCaptureRoot.is_absolute()) {
                std::cout << R"({"type":"error","message":"True Capture requires an absolute dataset folder."})" << std::endl;
                return 2;
            }
            continue;
        }
        if (argument == L"--true-capture-disabled") { config.trueCaptureEnabled = false; continue; }
        if (argument == L"--control-center-pid") { config.controlCenterPid = static_cast<DWORD>(wcstoul(next().c_str(), nullptr, 10)); continue; }
        if (argument == L"--auto-tune-trial") {
            if (!trial.open(next())) {
                std::cout << R"({"type":"error","message":"Practice verification requires a focused window and an active control center."})" << std::endl;
                return 2;
            }
            continue;
        }
        if (argument == L"--auto-tune-xbox-slot") {
            if (!trial.setPadSlot(next())) {
                std::cout << R"({"type":"error","message":"Choose a single physical Xbox controller slot for the practice check."})" << std::endl;
                return 2;
            }
            continue;
        }
        if (argument == L"--preview-shared") { previewSharedToken = next(); continue; }
        if (argument == L"--trt-native-graph") { config.trtNativeGraph = true; continue; }
        if (argument == L"--gpu-capture") { config.gpuCapture = true; continue; }
        if (argument == L"--require-native-pixels") { config.requireNativePixels = true; continue; }
        if (argument == L"--assistance-x" || argument == L"--assistance-y"
            || argument == L"--controller-output-deadzone" || argument == L"--acquire-confidence"
            || argument == L"--retain-confidence") {
            auto field = argument.substr(2);
            std::replace(field.begin(), field.end(), L'-', L'_');
            if (!applyLiveSetting(config, field, next())) {
                std::cout << "{\"type\":\"error\",\"message\":\"Invalid assistance or confidence setting\"}" << std::endl;
                return 2;
            }
            continue;
        }
        if (argument == L"--model-coordinate-units") {
            if (!applyLiveSetting(config, L"model_coordinate_units", next())) {
                std::cout << "{\"type\":\"error\",\"message\":\"Unsupported model coordinate units\"}" << std::endl;
                return 2;
            }
            continue;
        }
        if (argument == L"--aim-setting") {
            const auto setting = next();
            const auto equal = setting.find(L'=');
            if (equal == std::wstring::npos || !applyLiveSetting(config, setting.substr(0, equal), setting.substr(equal + 1))) {
                std::cout << "{\"type\":\"error\",\"message\":\"Invalid aim setting.\"}" << std::endl;
                return 2;
            }
            continue;
        }
        if (argument == L"--quick-release-key") {
            const auto key = quickReleaseKeyFromName(next());
            if (!key) {
                std::cout << "{\"type\":\"error\",\"message\":\"Unsupported quick-release key\"}" << std::endl;
                return 2;
            }
            config.quickReleaseKey = *key;
            continue;
        }
        if (argument == L"--privacy-masks") {
            if (!vaporlock::privacy::parse(next(), config.capturePrivacyMasks)) {
                std::cout << R"({"type":"error","message":"Invalid capture privacy mask."})" << std::endl;
                return 2;
            }
            continue;
        }
        if (argument == L"--capture-window") {
            std::wistringstream target(next());
            std::uintptr_t handle = 0;
            wchar_t separator = 0;
            if (config.hasVideoSource() || !(target >> handle >> separator >> config.captureWindowPid)
                || separator != L':' || !handle || !config.captureWindowPid || !(target >> std::ws).eof()) {
                std::cout << R"({"type":"error","message":"Choose a valid capture window."})" << std::endl;
                return 2;
            }
            config.captureWindow = reinterpret_cast<HWND>(handle);
            continue;
        }
        if (argument == L"--video-device" || argument == L"--video-file") {
            const auto selected = next();
            const std::size_t limit = argument == L"--video-device" ? 2048 : 32000;
            if (selected.empty() || selected.size() > limit || config.hasVideoSource()) {
                std::cout << R"({"type":"error","message":"Choose exactly one valid video source."})" << std::endl;
                return 2;
            }
            if (argument == L"--video-device") config.videoDevice = selected;
            else config.videoFile = selected;
            continue;
        }
        if (argument == L"--crop-video") {
            config.videoFullFrame = false;
            continue;
        }
        // Keep this separate from the long compatibility parser below. MSVC
        // otherwise reaches its nested conditional limit as options grow.
        if (argument == L"--motion-compensation") {
            config.motionCompensationEnabled = true;
            continue;
        }
        if (argument == L"--no-motion-compensation") {
            config.motionCompensationEnabled = false;
            continue;
        }
        if (argument == L"--motion-compensation-activation-mode") {
            const auto mode = next();
            config.motionCompensationActivationMode = mode == L"click" ? 1 : mode == L"constant" ? 2 : mode == L"automatic" ? 3 : 0;
            continue;
        }
        if (argument == L"--motion-compensation-activation-key") {
            const auto key = next();
            if (headlessKeyFromName(key) == 0) {
                std::cout << "{\"type\":\"error\",\"message\":\"Unsupported motion compensation activation key\"}" << std::endl;
                return 2;
            }
            config.motionCompensationActivationKey = key;
            continue;
        }
        if (argument == L"--motion-compensation-mode") {
            const auto mode = next();
            config.motionCompensationMode = mode == L"automatic" ? 1 : mode == L"combined" ? 2 : 0;
            continue;
        }
        if (argument == L"--motion-compensation-vertical") {
            config.motionCompensationVertical = std::clamp(wcstod(next().c_str(), nullptr), -1000000.0, 1000000.0);
            continue;
        }
        if (argument == L"--motion-compensation-horizontal") {
            config.motionCompensationHorizontal = std::clamp(wcstod(next().c_str(), nullptr), -1000000.0, 1000000.0);
            continue;
        }
        if (argument == L"--motion-compensation-strength") {
            config.motionCompensationStrength = std::clamp(wcstod(next().c_str(), nullptr), 0.0, 1000000.0);
            continue;
        }
        if (argument == L"--motion-compensation-auto-min-tracks") {
            config.motionCompensationAutoMinTracks = std::clamp(_wtoi(next().c_str()), 2, 1000000);
            continue;
        }
        if (argument == L"--motion-compensation-auto-consensus") {
            config.motionCompensationAutoConsensus = std::clamp(wcstod(next().c_str(), nullptr), 0.001, 1000000.0);
            continue;
        }
        if (argument == L"--motion-compensation-auto-smoothing") {
            config.motionCompensationAutoSmoothing = std::clamp(wcstod(next().c_str(), nullptr), 0.0, 0.999);
            continue;
        }
        if (argument == L"--motion-compensation-auto-max-rate") {
            config.motionCompensationAutoMaxRate = std::clamp(wcstod(next().c_str(), nullptr), 0.001, 1000000.0);
            continue;
        }
        if (argument == L"--mouse-host-token") {
            config.mouseHostToken = next();
            if (!vaporlock::mouse_host::validToken(config.mouseHostToken)) {
                std::cout << R"({"type":"output-error","message":"Invalid administrator mouse session token."})" << std::endl;
                return 2;
            }
            continue;
        }
        if (argument == L"--mouse-host-pid") {
            const auto value = next();
            wchar_t* end = nullptr;
            errno = 0;
            config.mouseHostPid = wcstoul(value.c_str(), &end, 10);
            if (value.empty() || !end || *end || value.front() < L'1' || value.front() > L'9'
                || errno == ERANGE || !config.mouseHostPid) {
                std::cout << R"({"type":"output-error","message":"Invalid administrator mouse process identity."})" << std::endl;
                return 2;
            }
            continue;
        }
        // Collection options form a separate early-handled group. Keeping
        // their validators here avoids MSVC's limit on nested else-if blocks.
        if (argument == L"--dataset" || argument == L"--no-dataset"
                || argument.rfind(L"--dataset-", 0) == 0 || argument == L"--no-dataset-capture-confidence") {
            if (argument == L"--dataset") config.datasetEnabled = true;
            else if (argument == L"--no-dataset") config.datasetEnabled = false;
            else if (argument == L"--dataset-capture-confidence") config.datasetCaptureConfidenceEnabled = true;
            else if (argument == L"--no-dataset-capture-confidence") config.datasetCaptureConfidenceEnabled = false;
            else if (argument == L"--dataset-directory") config.datasetDirectory = next();
            else if (argument == L"--dataset-min-confidence") {
                if (!vaporlock::collection::confidence(next(), config.datasetMinConfidence)) {
                    std::cout << "{\"type\":\"error\",\"message\":\"Invalid capture confidence\"}" << std::endl;
                    return 2;
                }
            }
            else if (argument == L"--dataset-interval-ms") {
                if (!vaporlock::collection::integer(next(), 100, 1000000, config.datasetIntervalMs)) {
                    std::cout << "{\"type\":\"error\",\"message\":\"Invalid capture interval\"}" << std::endl;
                    return 2;
                }
            }
            else if (argument == L"--dataset-requires-activation") config.datasetCaptureRequiresActivation = true;
            else if (argument == L"--dataset-capture-width" || argument == L"--dataset-capture-height") {
                auto& size = argument == L"--dataset-capture-width" ? config.datasetCaptureSize.width : config.datasetCaptureSize.height;
                if (!vaporlock::collection::integer(next(), 0, vaporlock::collection::kSampleAxisLimit, size)) {
                    std::cout << "{\"type\":\"error\",\"message\":\"Invalid training capture dimension\"}" << std::endl;
                    return 2;
                }
            }
            else if (argument == L"--dataset-max-images" || argument == L"--dataset-max-mib") {
                auto& limit = argument == L"--dataset-max-images" ? config.datasetMaxImages : config.datasetMaxMiB;
                if (!vaporlock::collection::integer(next(), 0, 1000000, limit)) {
                    std::cout << "{\"type\":\"error\",\"message\":\"Invalid collection limit\"}" << std::endl;
                    return 2;
                }
            }
            else if (argument == L"--dataset-anytime") config.datasetCaptureRequiresActivation = false;
            else if (argument == L"--dataset-jpeg-quality") {
                if (!vaporlock::collection::integer(next(), 30, 100, config.datasetJpegQuality)) {
                    std::cout << "{\"type\":\"error\",\"message\":\"Invalid capture JPEG quality\"}" << std::endl;
                    return 2;
                }
            }
            // Historical label policy is intentionally ignored: raw source
            // capture is now labeled only by the background worker.
            else if (argument != L"--dataset-selected-only" && argument != L"--dataset-all-detections"
                     && argument != L"--dataset-allow-empty" && argument != L"--dataset-require-detections") {
                std::cout << "{\"type\":\"error\",\"message\":\"Unknown dataset option\"}" << std::endl;
                return 2;
            }
            continue;
        }
        if (argument == L"--model") config.modelPath = next();
        else if (argument == L"--provider") {
            const auto provider = next();
            if (provider == L"cpu") config.provider = InferenceProvider::Cpu;
            else if (provider == L"cuda") config.provider = InferenceProvider::Cuda;
            else if (provider == L"dml") config.provider = InferenceProvider::DirectMl;
            else if (provider == L"trt") config.provider = InferenceProvider::TensorRtRtx;
            else { std::cout << "{\"type\":\"error\",\"message\":\"Provider must be cpu, cuda, or dml\"}" << std::endl; return 2; }
        }
        else if (argument == L"--inference-device") {
            const auto text=next();
            if(text.empty() || text.size()>2 || (text!=L"-1" && text.find_first_not_of(L"0123456789")!=std::wstring::npos)) return 2;
            config.inferenceDevice=_wtoi(text.c_str());
            if(config.inferenceDevice < -1 || config.inferenceDevice >= 64) return 2;
        }
        else if (argument == L"--use-model-confidence") useModelConfidence = true;
        else if (argument == L"--confidence") {
            manualConfidenceSpecified = true;
            if (!applyLiveSetting(config, L"confidence", next())) {
                std::cout << "{\"type\":\"error\",\"message\":\"Invalid confidence threshold\"}" << std::endl;
                return 2;
            }
        }
        else if (argument == L"--nms-iou") config.iou = std::clamp(wcstod(next().c_str(), nullptr), 0.01, 1.0);
        else if (argument == L"--nms") config.nmsEnabled = true;
        else if (argument == L"--no-nms") config.nmsEnabled = false;
        else if (argument == L"--class-agnostic-nms") config.nmsClassAgnostic = true;
        else if (argument == L"--class-aware-nms") config.nmsClassAgnostic = false;
        else if (argument == L"--model-output-format") {
            const auto format = next();
            if (format == L"auto") config.modelOutputFormat = 0;
            else if (format == L"yolo-class") config.modelOutputFormat = 1;
            else if (format == L"yolo-objectness") config.modelOutputFormat = 2;
            else if (format == L"end-to-end") config.modelOutputFormat = 3;
            else { std::cout << "{\"type\":\"error\",\"message\":\"Unsupported model output format\"}" << std::endl; return 2; }
        }
        else if (argument == L"--max-detections") config.maxDetections = std::clamp(_wtoi(next().c_str()), 1, 5000);
        else if (argument == L"--resize-mode") config.letterbox = next() != L"stretch";
        else if (argument == L"--class-filter") config.classFilter = next();
        else if (argument == L"--primary-display") config.captureMonitor = 1;
        else if (argument == L"--monitor") config.captureMonitor = std::clamp(_wtoi(next().c_str()), 0, 32);
        else if (argument == L"--region") {
            std::wstringstream values(next());
            std::wstring value;
            std::array<int*, 4> targets{&config.captureRegion.xOffset, &config.captureRegion.yOffset, &config.captureRegion.width, &config.captureRegion.height};
            for (auto* target : targets) {
                if (!std::getline(values, value, L',')) { std::cout << "{\"type\":\"error\",\"message\":\"Region must be x,y,width,height\"}" << std::endl; return 2; }
                *target = _wtoi(value.c_str());
            }
            if (config.captureRegion.width <= 0 || config.captureRegion.height <= 0) { std::cout << "{\"type\":\"error\",\"message\":\"Region width and height must be positive\"}" << std::endl; return 2; }
        }
        else if (argument == L"--crosshair-enabled") config.crosshairEnabled=true;
        else if (argument == L"--crosshair-template") {
            if(!vaporlock::crosshair::parse(next(),config.crosshairTemplate)) {
                std::cout << "{\"type\":\"error\",\"message\":\"Invalid crosshair calibration\"}" << std::endl;return 2;
            }
        }
        else if (argument == L"--capture-fps" || argument == L"--inference-fps") {
            const bool captureRate = argument == L"--capture-fps";
            auto& rate = captureRate ? config.captureFps : config.inferenceFps;
            if (!vaporlock::pipeline::parseFrameRate(next(), rate, captureRate)) {
                std::cout << "{\"type\":\"error\",\"message\":\"Capture rate can be zero (source rate) or a positive integer. Inference rate must be positive.\"}" << std::endl;
                return 2;
            }
        }
        else if (argument == L"--frame-skip") config.frameSkip = std::clamp(_wtoi(next().c_str()), 0, 60);
        else if (argument == L"--predict-lost") config.predictLost = true;
        else if (argument == L"--no-predict-lost") config.predictLost = false;
        else if (argument == L"--cpu-sets") { config.cpuSets=next(); if(config.cpuSets.size()>768)return 2; }
        else if (argument == L"--ort-intra-op-threads") config.ortIntraOpThreads = std::clamp(_wtoi(next().c_str()), 0, 64);
        else if (argument == L"--ort-inter-op-threads") config.ortInterOpThreads = std::clamp(_wtoi(next().c_str()), 0, 32);
        else if (argument == L"--cuda-graph-replay" || argument == L"--no-cuda-graph-replay") {
            graphReplaySpecified = true;
            config.cudaGraphReplay = argument == L"--cuda-graph-replay";
        }
        else if (argument == L"--cuda-preprocess") config.cudaPreprocess = true;
        else if (argument == L"--no-cuda-preprocess") config.cudaPreprocess = false;
        else if (argument == L"--match-iou") config.matchIou = std::clamp(wcstod(next().c_str(), nullptr), 0.01, 1.0);
        else if (argument == L"--smoothing") config.smoothing = std::clamp(wcstod(next().c_str(), nullptr), 0.0, 0.95);
        else if (argument == L"--box-smoothing" || argument == L"--anchor-smoothing" || argument == L"--anchor-settle-radius") {
            const double value = wcstod(next().c_str(), nullptr);
            if (argument == L"--box-smoothing") config.boxSmoothing = std::clamp(value, 0.0, 0.95);
            else if (argument == L"--anchor-smoothing") config.anchorSmoothing = std::clamp(value, 0.0, 0.98);
            else config.anchorSettleRadius = std::clamp(value, 0.0, 1000000.0);
        }
        else if (argument == L"--max-missed") config.maxMissed = std::clamp(_wtoi(next().c_str()), 0, 600);
        else if (argument == L"--prediction-lead-ms") config.predictionLeadMs = std::clamp(_wtoi(next().c_str()), 0, 1000);
        else if (argument == L"--prediction-limit-ms") config.predictionLimitMs = std::clamp(_wtoi(next().c_str()), 1, 5000);
        else if (argument == L"--strategy") config.strategy = std::clamp(_wtoi(next().c_str()), 0, 4);
        else if (argument == L"--acquire-radius") config.acquisitionRadius = std::clamp(_wtoi(next().c_str()), 1, 10000);
        else if (argument == L"--near-radius") config.nearRadius = std::clamp(_wtoi(next().c_str()), 0, 10000);
        else if (argument == L"--snap-radius") config.snapRadius = std::clamp(_wtoi(next().c_str()), 0, 10000);
        else if (argument == L"--retain-radius") config.retentionRadius = std::clamp(_wtoi(next().c_str()), 1, 10000);
        else if (argument == L"--fov-shape") config.fovShape = next() == L"rectangle" ? 1 : 0;
        else if (argument == L"--switching") config.switchingThreshold = std::clamp(wcstod(next().c_str(), nullptr), 0.0, 0.95);
        else if (argument == L"--lock-persistence-ms") config.lockPersistenceMs = std::clamp(_wtoi(next().c_str()), 0, 30000);
        else if (argument == L"--lost-target-timeout") config.lostTargetTimeoutFrames = std::clamp(_wtoi(next().c_str()), 0, 600);
        else if (argument == L"--min-track-age") config.minimumTrackAge = std::clamp(_wtoi(next().c_str()), 1, 120);
        else if (argument == L"--anchor-mode") {
            const auto mode = next();
            config.anchorMode = mode == L"top" ? 1 : mode == L"bottom" ? 2 : mode == L"upper-quarter" ? 3 : 0;
        }
        else if (argument == L"--exclusion-zones") {
            if (!parseExclusionZones(next(), config.exclusionZones)) {
                std::cout << "{\"type\":\"error\",\"message\":\"Invalid exclusion zones\"}" << std::endl;
                return 2;
            }
        }
        else if (argument == L"--class-policies") {
            if (!parseClassPolicies(next(), config.classPolicies)) {
                std::cout << "{\"type\":\"error\",\"message\":\"Invalid class policy rules\"}" << std::endl;
                return 1;
            }
        }
        else if (argument == L"--anchor-x") config.anchorOffsetX = std::clamp(wcstod(next().c_str(), nullptr), -1.0, 1.0);
        else if (argument == L"--anchor-y") config.anchorOffsetY = std::clamp(wcstod(next().c_str(), nullptr), -1.0, 1.0);
        else if (argument == L"--watchlist") config.watchlist = next();
        else if (argument == L"--occlusion-handling") config.occlusionHandling = true;
        else if (argument == L"--no-occlusion-handling") config.occlusionHandling = false;
        else if (argument == L"--occlusion-grace-frames") config.occlusionGraceFrames = std::clamp(_wtoi(next().c_str()), 0, 1000000);
        else if (argument == L"--occlusion-reacquire-radius") config.occlusionReacquireRadius = std::clamp(_wtoi(next().c_str()), 0, 1000000);
        else if (argument == L"--observe-only") config.observeOnly = true;
        else if (argument == L"--movement") config.movementEnabled = true;
        else if (argument == L"--activation-mode") config.activationMode = next() == L"toggle" ? 1 : 0;
        else if (argument == L"--activation-key") { const int key = headlessKeyFromName(next()); config.activationKey = key == VK_LSHIFT ? 1 : key == VK_LCONTROL ? 2 : key == VK_SPACE ? 3 : 0; }
        else if (argument == L"--activation-source") {
            const auto source = next();
            config.activationSource = source == L"controller" ? 1 : source == L"either" ? 2 : 0;
        }
        else if (argument == L"--controller-slot") config.controllerSlot = std::clamp(_wtoi(next().c_str()), 0, 4);
        else if (argument == L"--controller-binding") config.controllerBinding = controllerBindingFromName(next());
        else if (argument == L"--controller-trigger-press" || argument == L"--controller-trigger-release") {
            const auto raw = next();
            int parsed = 0;
            if (raw.empty() || raw.size() > 3 || raw.find_first_not_of(L"0123456789") != std::wstring::npos
                || (parsed = _wtoi(raw.c_str())) < 1 || parsed > 255) return 2;
            if (argument == L"--controller-trigger-press") config.controllerTriggerPress = parsed;
            else config.controllerTriggerRelease = parsed;
        }
        // Accepted as no-ops so older saved command lines remain compatible.
        else if (argument == L"--controller-manual-override" || argument == L"--no-controller-manual-override") { }
        else if (argument == L"--controller-deadzone") { (void)next(); }
        else if (argument == L"--manual-target-lock") config.manualTargetLockEnabled = true;
        else if (argument == L"--no-manual-target-lock") config.manualTargetLockEnabled = false;
        else if (argument == L"--manual-lock-source") {
            const auto source = next();
            config.manualLockSource = source == L"controller" ? 1 : source == L"either" ? 2 : 0;
        }
        else if (argument == L"--manual-lock-key") config.manualLockKey = next();
        else if (argument == L"--manual-lock-controller-binding") config.manualLockControllerBinding = controllerBindingFromName(next());
        else if (argument == L"--manual-lock-event") config.manualLockEvent = next();
        else if (argument == L"--gain") config.movementGain = std::clamp(wcstod(next().c_str(), nullptr), 0.0, 4.0);
        else if (argument == L"--max-step") config.maxStep = std::clamp(_wtoi(next().c_str()), 1, 500);
        else if (argument == L"--deadzone") config.deadzone = std::clamp(_wtoi(next().c_str()), 0, 500);
        else if (argument == L"--movement-smoothing") config.movementSmoothing = std::clamp(wcstod(next().c_str(), nullptr), 0.0, 0.95);
        else if (argument == L"--output-rate") config.outputRate = std::max(1, _wtoi(next().c_str()));
        else if (argument == L"--event-action") config.eventActionEnabled = true;
        else if (argument == L"--no-event-action") config.eventActionEnabled = false;
        else if (argument == L"--event-action-requires-activation") config.eventActionRequiresActivation = true;
        else if (argument == L"--event-action-independent") config.eventActionRequiresActivation = false;
        else if (argument == L"--event-action-mode") config.eventActionMode = next() == L"hold" ? 1 : 0;
        else if (argument == L"--event-action-button") {
            const auto button = next();
            config.eventActionButton = button == L"right" ? 1 : button == L"middle" ? 2 : 0;
        }
        else if (argument == L"--event-action-cooldown-ms") config.eventActionCooldownMs = std::clamp(_wtoi(next().c_str()), 0, 86400000);
        else if (argument == L"--output-transport") {
            if (!vaporlock::hardware::parseTransport(next(), config.outputTransport)) {
                std::cout << "{\"type\":\"error\",\"message\":\"Unsupported output transport\"}" << std::endl;
                return 2;
            }
        }
        else if (argument == L"--virtual-controller-mode") {
            const auto mode = next();
            config.virtualControllerMode = mode == L"slot0-proxy" ? 1 : mode == L"keyboard-mouse" ? 2 : 0;
        }
        else if (argument == L"--virtual-controller-stick") config.controllerOutputStick = next() == L"left" ? 0 : 1;
        else if (argument == L"--virtual-controller-strength") config.controllerOutputStrength = std::clamp(wcstod(next().c_str(), nullptr), 0.0, 64.0);
        else if (argument == L"--virtual-controller-manual-priority") config.virtualControllerManualPriority = true;
        else if (argument == L"--no-virtual-controller-manual-priority") config.virtualControllerManualPriority = false;
        else if (argument == L"--controller-host-pipe") config.controllerHostPipe = next();
        else if (argument == L"--controller-host-virtual-slot") config.controllerHostVirtualSlot = std::clamp(_wtoi(next().c_str()), 0, 3);
        else if (argument == L"--hardware-serial-port") config.hardwareSerialPort = next();
        else if (argument == L"--hardware-serial-baud") config.hardwareSerialBaud = std::clamp(_wtoi(next().c_str()), 1200, 4000000);
        else if (argument == L"--kmbox-net-address") config.kmboxNetAddress = next();
        else if (argument == L"--kmbox-net-port") config.kmboxNetPort = std::clamp(_wtoi(next().c_str()), 0, 65535);
        else if (argument == L"--kmbox-net-device-code") config.kmboxNetDeviceCode = next();
        else if (argument == L"--kmbox-a-library") config.kmboxALibraryPath = next();
        else if (argument == L"--kmbox-a-vid") config.kmboxAVendorId = static_cast<int>(std::clamp<unsigned long>(wcstoul(next().c_str(), nullptr, 0), 0, 65535));
        else if (argument == L"--kmbox-a-pid") config.kmboxAProductId = static_cast<int>(std::clamp<unsigned long>(wcstoul(next().c_str(), nullptr, 0), 0, 65535));
        else if (argument == L"--invert-x") config.invertX = true;
        else if (argument == L"--invert-y") config.invertY = true;
        else if (argument == L"--response-curve") {
            const auto curve = next();
            if (curve != L"linear" && curve != L"quadratic" && curve != L"abcurves") {
                std::cout << R"({"type":"error","message":"Unsupported movement response"})" << std::endl;
                return 2;
            }
            config.responseCurve = curve == L"abcurves" ? 2 : curve == L"quadratic" ? 1 : 0;
        }
        else if (argument == L"--abcurves-worker") config.abcurvesWorker = next();
        else if (argument == L"--preview") config.previewEnabled = true;
        else if (argument == L"--no-preview") config.previewEnabled = false;
        else if (argument == L"--preview-fps") config.previewFps = std::clamp(_wtoi(next().c_str()), 1, 120);
        else if (argument == L"--preview-quality") config.previewQuality = std::clamp(_wtoi(next().c_str()), 30, 100);
        else if (argument == L"--preview-lossless") config.previewLossless = true;
        else if (argument == L"--overlay") config.overlayEnabled = true;
        else if (argument == L"--no-overlay") config.overlayEnabled = false;
        else if (argument == L"--overlay-boxes") config.overlayBoxes = true;
        else if (argument == L"--no-overlay-boxes") config.overlayBoxes = false;
        else if (argument == L"--overlay-motion") config.overlayMotion = true;
        else if (argument == L"--no-overlay-motion") config.overlayMotion = false;
        else if (argument == L"--overlay-fov") config.overlayFov = true;
        else if (argument == L"--no-overlay-fov") config.overlayFov = false;
        else if (argument == L"--overlay-metadata" || argument == L"--overlay-segmentation-masks" || argument == L"--no-overlay-segmentation-masks"
                 || argument == L"--segmentation-mask-limit" || argument == L"--segmentation-mask-threshold") {
            if (argument == L"--overlay-metadata") config.overlayMetadata = true;
            else if (argument == L"--overlay-segmentation-masks") config.overlaySegmentationMasks = true;
            else if (argument == L"--no-overlay-segmentation-masks") config.overlaySegmentationMasks = false;
            else if (argument == L"--segmentation-mask-limit") config.segmentationMaskLimit = std::clamp(_wtoi(next().c_str()), 0, 128);
            else config.segmentationMaskThreshold = std::clamp(wcstod(next().c_str(), nullptr), 0.01, 0.99);
        }
        else if (argument == L"--inspect-model") inspectModel = true;
        else if (argument == L"--headless") continue;
        else {
            std::cout << "{\"type\":\"error\",\"message\":\"Unknown option\"}" << std::endl;
            return 2;
        }
    }

    if (!vaporlock::validTriggerThresholds(config.controllerTriggerPress, config.controllerTriggerRelease)) return 2;
    if ((trial.xbox() && !trial.requested()) || (trial.requested() && !trial.accepts(config))) {
        std::cout << R"({"type":"error","message":"Practice verification requires the guarded output device and a no-fire session with a local model."})" << std::endl;
        return 2;
    }
    if (trial.xbox()) config.controllerSlot = trial.padSlot()+1;

    if (config.provider == InferenceProvider::TensorRtRtx && graphReplaySpecified)
        config.trtNativeGraph = config.cudaGraphReplay;
    if (!config.videoFile.empty()) config.observeOnly = true;
    applySessionSafety(config);

    if (useModelConfidence && _wcsicmp(std::filesystem::path(config.modelPath).extension().c_str(), L".vl") != 0) {
        std::cout << R"({"type":"error","message":"--use-model-confidence requires a .vl model. Use --confidence for ONNX or other models."})" << std::endl;
        return 2;
    }

    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    std::optional<vaporlock::video::Input> video;
    std::optional<vaporlock::video::WindowInput> window;
    auto openExternalSource = [&] {
        if (config.captureWindow) {
            window.emplace();
            if (window->open(config.captureWindow, config.captureWindowPid, config.captureFps)) return true;
            std::cout << R"({"type":"error","message":"Windows could not capture the selected window. Choose an open window with graphics capture support."})" << std::endl;
        } else {
            video.emplace();
            if (video->open(config.videoDevice, config.videoFile, config.captureFps)) return true;
            std::cout << R"({"type":"error","message":"Could not open the video source. Check that the device is available or that Windows can decode the file."})" << std::endl;
        }
        return false;
    };
    OnnxDetector detector;
    if (!config.modelPath.empty()) {
        const bool requestedCudaGraph = config.provider == InferenceProvider::Cuda && config.cudaGraphReplay
            && std::filesystem::path(config.modelPath).extension() == L".onnx";
        if (requestedCudaGraph && !inspectModel)
            std::cout << "{\"type\":\"notice\",\"message\":\"Preparing CUDA Graph replay for this model.\"}" << std::endl;
        std::wstring error;
        std::pair<int, int> inputSize{config.captureRegion.width, config.captureRegion.height};
        if (!inspectModel && config.hasVideoSource() && config.videoFullFrame && config.requireNativePixels) {
            if (!openExternalSource()) return 1;
            inputSize = window ? window->sourceSize() : video->sourceSize();
        }
        if (!detector.loadConfiguredModel(config.modelPath, config, inputSize, error)) {
            std::cout << "{\"type\":\"error\",\"message\":\"" << wideToUtf8(jsonEscape(error)) << "\"}" << std::endl;
            return 1;
        }
        const auto savedConfidence = detector.savedModelConfidence();
        if (inspectModel) {
            std::cout << modelInspectionReport(detector.status(), savedConfidence) << std::endl;
            return 0;
        }
        if (useModelConfidence && !manualConfidenceSpecified) {
            if (!savedConfidence) {
                std::cout << "{\"type\":\"error\",\"message\":\"The model has no saved confidence threshold\"}" << std::endl;
                return 2;
            }
            config.confidence = *savedConfidence;
            config.modelConfidenceActive = true;
        }
        try {
            // External video dimensions are verified against the actual decoded frame.
            if (!config.hasVideoSource())
                detector.validateNativeInput(config.captureRegion.width, config.captureRegion.height, config);
        } catch (const std::exception& exception) {
            std::cout << "{\"type\":\"error\",\"message\":\""
                      << wideToUtf8(jsonEscape(narrowToWide(exception.what()))) << "\"}" << std::endl;
            return 1;
        }
        if (requestedCudaGraph && !detector.cudaGraphActive())
            std::cout << "{\"type\":\"notice\",\"message\":\"CUDA Graph replay is unavailable for this model. Standard CUDA inference will be used.\"}" << std::endl;
    } else if (inspectModel) {
        std::cout << "{\"type\":\"error\",\"message\":\"Choose an ONNX model before inspecting it\"}" << std::endl;
        return 2;
    }

    std::unique_ptr<vaporlock::motion::AbCurvesClient> motionPlanner;
    if (config.responseCurve == 2 && !config.observeOnly) {
        if (config.outputTransport == vaporlock::hardware::kVirtualXboxTransport) {
            std::cout << R"({"type":"error","message":"ABCurves requires relative pointer output. Choose Linear or Quadratic for controller output."})" << std::endl;
            return 2;
        }
        auto worker = std::filesystem::path(config.abcurvesWorker);
        if (worker.empty()) {
            wchar_t module[32768]{};
            const DWORD count = GetModuleFileNameW(nullptr, module, static_cast<DWORD>(std::size(module)));
            if (count && count < std::size(module))
                worker = std::filesystem::path(module).parent_path() / L"VaporLockMotionTools.exe";
        }
        motionPlanner = std::make_unique<vaporlock::motion::AbCurvesClient>();
        std::wstring error;
        if (!motionPlanner->start(worker, error)) {
            std::cout << "{\"type\":\"error\",\"message\":\""
                << wideToUtf8(jsonEscape(error)) << "\"}" << std::endl;
            return 1;
        }
        std::cout << R"({"type":"motion","mode":"abcurves","ready":true,"planning_interval_ms":32,"message":"ABCurves Continuous ready. Calibrated pointer units use a 1:1 common-count approximation."})" << std::endl;
    }

    const bool usingVirtualXbox = config.outputTransport == vaporlock::hardware::kVirtualXboxTransport;
    const bool usingHardwareOutput = vaporlock::hardware::usesHardwareTransport(config.outputTransport);
    const bool usingControllerHost = usingVirtualXbox && !config.controllerHostPipe.empty();
    const bool usingMouseHost = !config.mouseHostToken.empty() || config.mouseHostPid != 0;
    std::optional<vaporlock::mouse_host::Client> mouseHost;
    if (usingMouseHost) {
        mouseHost.emplace();
        if (config.outputTransport != vaporlock::hardware::kMouseTransport ||
            !mouseHost->connect(config.mouseHostToken, config.mouseHostPid)) {
            std::cout << R"({"type":"output-error","message":"Administrator mouse output is unavailable. Stop the session and prepare it again under Movement > Transport."})" << std::endl;
            return 1;
        }
        std::cout << R"({"type":"output","transport":"mouse","message":"Administrator relative mouse output connected."})" << std::endl;
    }
    if (usingVirtualXbox && !usingControllerHost) {
        std::cout << "{\"type\":\"output-error\",\"message\":\"Prepare the local Xbox One-compatible controller bridge from the control center before starting this output transport.\"}" << std::endl;
        return 1;
    }
    std::optional<ControllerHostOutput> controllerHostOutput;
    if (usingControllerHost) controllerHostOutput.emplace(config.controllerHostPipe);
    if (trial.xbox() && (!controllerHostOutput || !controllerHostOutput->verifyTrialEndpoint())) {
        std::cout << R"({"type":"error","message":"The Xbox practice session could not verify the installed controller service."})" << std::endl;
        return 2;
    }
    bool trialPadNeutral = true;
    std::optional<vaporlock::kbm::Capture> keyboardMouse;
    if (usingControllerHost && config.virtualControllerMode == 2) {
        if (trial.requested()) {
            std::cout << R"({"type":"error","message":"Practice checks need a physical controller. Choose Mirror my controller or New virtual controller first."})" << std::endl;
            return 2;
        }
        keyboardMouse.emplace();
        if (!keyboardMouse->start(config.keyboardMouse)) {
            std::cout << R"({"type":"output-error","message":"Windows did not allow mouse and keyboard conversion. Close other input remapping tools, then start again."})" << std::endl;
            return 1;
        }
        std::cout << R"({"type":"output","transport":"virtual-xbox","message":"Mouse and keyboard conversion is paused. Press its toggle key in the destination app to turn it on."})" << std::endl;
    }
    const auto keyHeld = [&](int key) {
        return key && ((GetAsyncKeyState(key) & 0x8000) != 0 || (keyboardMouse && keyboardMouse->keyDown(key)));
    };

    std::optional<vaporlock::hardware::HardwareMovementOutput> hardwareOutput;
    if (usingHardwareOutput) {
        vaporlock::hardware::HardwareOutputConfig hardwareConfig;
        hardwareConfig.serialPort = config.hardwareSerialPort;
        hardwareConfig.serialBaud = config.hardwareSerialBaud;
        hardwareConfig.kmboxNetAddress = config.kmboxNetAddress;
        hardwareConfig.kmboxNetPort = config.kmboxNetPort;
        hardwareConfig.kmboxNetDeviceCode = config.kmboxNetDeviceCode;
        hardwareConfig.kmboxALibraryPath = config.kmboxALibraryPath;
        hardwareConfig.kmboxAVendorId = config.kmboxAVendorId;
        hardwareConfig.kmboxAProductId = config.kmboxAProductId;
        hardwareOutput.emplace();
        std::wstring outputError;
        if (!hardwareOutput->prepare(config.outputTransport, hardwareConfig, outputError)) {
            std::cout << "{\"type\":\"output-error\",\"message\":\"Hardware output is unavailable: "
                      << wideToUtf8(jsonEscape(outputError)) << "\"}" << std::endl;
            return 1;
        }
        const bool serial = config.outputTransport == vaporlock::hardware::kSerialHidBridgeTransport
            || config.outputTransport == vaporlock::hardware::kMakcuLegacyTransport
            || config.outputTransport == vaporlock::hardware::kMakcuBinaryTransport;
        std::cout << "{\"type\":\"output\",\"transport\":\""
                  << wideToUtf8(vaporlock::hardware::transportWireName(config.outputTransport))
                  << "\",\"message\":\""
                  << (serial ? "Serial port opened. Firmware response is unverified." : "Hardware output prepared.")
                  << "\"}" << std::endl;
    }
    if (usingControllerHost) {
        std::cout << "{\"type\":\"output\",\"transport\":\"virtual-xbox\",\"message\":\"Controller bridge is preparing.\"}" << std::endl;
    }

    DesktopCapture desktopCapture;
    DesktopCapture::Frame capture;
    vaporlock::video::Frame videoFrame;
    if (config.hasVideoSource() && !video && !window && !openExternalSource()) return 1;
    IoUTracker tracker;
    TargetSelector selector;
    MotionCompensationState motionCompensation;
    std::vector<Track> tracks;
    std::optional<Track> selected;
    vaporlock::InferenceCadence inferenceCadence;
    vaporlock::pipeline::PipelineTiming pipelineTiming;
    vaporlock::pipeline::FrameSchedule frameSchedule;
    vaporlock::pipeline::DeadlineWait frameWait;
    AimTime previousLoop{}, previousObservation{}, previousCompletion{};
    const auto started = std::chrono::steady_clock::now();
    auto lastReport = started;
    long long explicitSkippedFrames = 0, rateLimitedFrames = 0, noFreshFramePolls = 0;
    long long completedInferences = 0;
    long long syntheticInferences = 0;
    long long obsoleteInferences = 0;
    std::uint64_t trackingGeneration = 0, trackingSource = 0;
    long long freshCaptures = 0;
    struct RateSample {
        AimTime time;
        long long captures, inferences;
        std::uint64_t outputs, sourceGeneration, dxgiFrames, dxgiCoalesced, windowAcquisitions;
    };
    std::deque<RateSample> rateSamples{{started, 0, 0, 0, 0, 0, 0, 0}};
    double inferenceWorkMs = 0.0, modelWorkMs = 0.0;
    double captureMs = 0.0;
    std::optional<bool> lastModelInputResized;
    double inferenceMs = 0.0;
    double preprocessMs = 0.0;
    double modelMs = 0.0;
    double captureAcquireMs=0.,captureWallMs=0.;
    std::uint64_t retiredCaptureAttempts=0;
    double postprocessMs = 0.0;
    double trackingMs = 0.0;
    int detections = 0;
    bool manualLockWasDown = false;
    vaporlock::InferenceCadence previewCadence;
    PhysicalMouseMonitor physicalMouse;
    if (trial.requested() && !trial.arm(physicalMouse, config)) {
        std::cout << R"({"type":"error","message":"Keep the practice window focused and hold the requested control beside a dummy."})" << std::endl;
        return 2;
    }
    MouseSnapEventAction eventAction(physicalMouse);
    using Telemetry = vaporlock::io::AsyncTelemetry;
    Telemetry telemetry(GetStdHandle(STD_OUTPUT_HANDLE));
    DatasetWriter datasetWriter(
        {},
        [&](std::string message) {
            telemetry.publish(Telemetry::Kind::Notice, "{\"type\":\"notice\",\"message\":\""
                + wideToUtf8(jsonEscape(narrowToWide(message))) + "\"}");
        }, {}, {}, [&](std::uint64_t count, const std::wstring& path) {
            telemetry.publish(Telemetry::Kind::Dataset, "{\"type\":\"dataset\",\"samples\":" + std::to_string(count)
                + ",\"path\":\"" + wideToUtf8(jsonEscape(path)) + "\"}");
        });
    std::optional<TrueCaptureWriter> trueWriter;
    vaporlock::true_capture::Cadence trueCadence;
    AimOutputScheduler output(
        [&](const AimReport& report, const AimInputs& input, const AppConfig& settings, AimOutputStatus& status) {
            if (telemetry.failed() && report.active) {
                status.fatalError = L"The control center connection was closed.";
                return false;
            }
            if (usingControllerHost) {
                if (trial.xbox()) {
                    const bool movement = report.stickX || report.stickY;
                    const bool held = trial.check() && trial.padMatches(input.controller);
                    const bool authorized = held && (!movement || trial.allowWrite(report));
                    const auto zoom = authorized ? AutoTuneTrial::zoomOnly(input.controller) : ControllerSnapshot{};
                    const bool proxy = authorized && settings.virtualControllerMode == 1;
                    const bool ok = controllerHostOutput->send(zoom, authorized ? report.stickX : 0,
                        authorized ? report.stickY : 0, proxy, settings.controllerOutputStick==0,
                        authorized && movement, false);
                    trialPadNeutral = ok && !proxy && !(authorized && movement);
                    status.controllerReady = ok;
                    if (!ok) status.fatalError = L"The practice controller stopped accepting reports.";
                    return ok && (authorized || !movement);
                }
                const bool ok = keyboardMouse
                    ? sendKeyboardMousePad(*controllerHostOutput, input.pad, report, settings)
                    : controllerHostOutput->send(input.controller, report.stickX, report.stickY,
                        settings.virtualControllerMode == 1, settings.controllerOutputStick == 0,
                        report.active && (report.stickX || report.stickY), settings.virtualControllerManualPriority);
                status.controllerReady = controllerHostOutput->connected();
                if (!ok && controllerHostOutput->unavailableTooLong()) status.fatalError = controllerHostOutput->lastError();
                return ok;
            }
            if (usingHardwareOutput && (report.dx || report.dy)) {
                std::wstring error;
                const bool ok = hardwareOutput->sendRelativeMovement(report.dx, report.dy, error);
                if (!ok) {
                    if (settings.outputTransport == vaporlock::hardware::kVirtualMouseTransport)
                        status.movementError = std::move(error);
                    else
                        status.fatalError = error.empty() ? L"The hardware transport rejected output." : std::move(error);
                }
                return ok;
            }
            if (mouseHost && (report.dx || report.dy)) {
                vaporlock::mouse_host::Reply reply{};
                if (!mouseHost->send(report.dx, report.dy, reply)) {
                    status.fatalError = L"Administrator mouse output disconnected. Prepare it again under Movement > Transport.";
                    return false;
                }
                if (reply.accepted) return true;
                status.movementError = reply.error == ERROR_RETRY
                    ? L"Mouse output paused because the foreground window or input desktop changed."
                    : L"Windows rejected administrator mouse movement.";
                if (reply.error && reply.error != ERROR_RETRY)
                    status.movementError += L" Windows error " + std::to_wstring(reply.error) + L".";
                return false;
            }
            if (trial.requested() && (report.dx || report.dy)
                    && (!trial.accepts(settings) || !trial.allowWrite(report))) return false;
            return usingHardwareOutput ? true : submitWindowsAim(report, input, settings, status);
        }, {},
        [&](const AppConfig& settings, bool authorized, bool insideSnap, AimTime now, AimOutputStatus& status) {
            if (trial.requested()) {
                if (!trial.check() && trial.xbox() && !trialPadNeutral)
                    trialPadNeutral = controllerHostOutput->send({},0,0,false,false,false,false);
                return;
            }
            if (telemetry.failed()) {
                authorized = insideSnap = false;
                status.fatalError = L"The control center connection was closed.";
            }
            if (mouseHost && !mouseHost->connected()) {
                authorized = insideSnap = false;
                status.fatalError = L"Administrator mouse output disconnected. Prepare it again under Movement > Transport.";
            }
            const auto result = eventAction.update(settings, authorized, insideSnap, now);
            status.eventHolding = eventAction.held();
            status.eventMonitor = !settings.eventActionEnabled || !authorized || physicalMouse.available();
            status.eventSent = eventAction.sentTotal(); status.eventFailed = eventAction.failedTotal();
            status.eventReason = !settings.eventActionEnabled ? "disabled" : !authorized ? "activation-not-authorized"
                : result.monitorUnavailable ? "physical-input-monitor-unavailable" : result.yieldedToPhysical ? "physical-button-priority"
                : !insideSnap ? "outside-snap-radius" : result.failed ? "windows-rejected"
                : settings.eventActionMode == 1 ? "holding" : result.sent ? "clicked" : "click-cooldown";
        },
        [&](const AppConfig& current, std::uint64_t revision, bool authorized, bool nativeRunning) {
            datasetWriter.observeOutput(current, revision, authorized, nativeRunning && !telemetry.failed());
        }, mouseHost ? AimOutputScheduler::KeySampler([&](int activation, int compensation, int quickRelease) {
            return mouseHost->sample(activation, compensation, quickRelease);
        }) : keyboardMouse ? AimOutputScheduler::KeySampler([&](int activation, int compensation, int quickRelease) {
            return std::optional<vaporlock::mouse_host::InputState>(
                {keyHeld(activation), keyHeld(compensation), keyHeld(quickRelease)});
        }) : AimOutputScheduler::KeySampler{});
    if (keyboardMouse) output.usePad([&](const AppConfig& settings, bool inputDesktop, bool foreground) {
        DWORD owner = 0;
        if (foreground) GetWindowThreadProcessId(GetForegroundWindow(), &owner);
        // The control center stays usable with a normal pointer, and input is
        // never taken while there is no controller to receive it.
        keyboardMouse->allow(foreground && owner && owner != settings.controlCenterPid
            && controllerHostOutput->connected(), inputDesktop);
        keyboardMouse->configure(settings.keyboardMouse);
        return keyboardMouse->sample(AimClock::now());
    });
    if (motionPlanner) {
        output.useMotionPlanner(
            [&](std::uint64_t periodUs, std::wstring& error) { return motionPlanner->reset(error, periodUs); },
            [&](std::uint64_t timeUs, double errorX, double errorY, double acceptedX, double acceptedY,
                double& x, double& y, std::wstring& error) {
                return motionPlanner->step(timeUs, errorX, errorY, acceptedX, acceptedY, x, y, error);
            });
    }
    LiveConfigPump liveConfig(config, output, [&](std::uint64_t epoch) {
        telemetry.publish(Telemetry::Kind::Control,
            "{\"type\":\"setting-rejected\",\"control_epoch\":" + std::to_string(epoch)
            + ",\"code\":\"SETTING_REJECTED\"}");
    }, [&] {
        if (usingControllerHost) controllerHostOutput->send({}, 0, 0, false, false, false, false);
        telemetry.publish(Telemetry::Kind::Control, R"({"type":"capture-stopping"})");
    });
    vaporlock::io::SharedPreview sharedPreview(previewSharedToken);
    PreviewWorker previewWorker(
        {},
        [&](std::string error) {
            telemetry.publish(Telemetry::Kind::Notice, "{\"type\":\"notice\",\"message\":\""
                + wideToUtf8(jsonEscape(narrowToWide(error))) + "\"}");
        }, {}, [&](std::string line, std::uint64_t revision) {
            liveConfig.withCurrent(revision, [&] {
                telemetry.publish(Telemetry::Kind::Preview, std::move(line));
            });
        }, &sharedPreview);
    std::optional<DesktopCaptureWorker> captureWorker;
    using WindowWorker = vaporlock::video::WindowCaptureWorker;
    std::optional<WindowWorker> windowWorker;
    WindowWorker::Packet windowPacket;
    const auto retireSource = [&](CaptureFrameIdentity identity) {
        // The encoder acquires the config lock when publishing.
        previewWorker.configure(false);
        telemetry.clear(Telemetry::Kind::Preview);
        liveConfig.withCurrent(identity.configRevision, [&] {
            output.observeSource(identity, identity.configRevision);
            datasetWriter.observeSource(identity);
        });
    };
    if (window) windowWorker.emplace(*window, retireSource);
    else if (!video && !config.modelPath.empty())
        captureWorker.emplace([&](std::uint64_t revision) {
            return telemetry.failed() || !liveConfig.current(revision);
        }, retireSource);

    InferenceBenchmarkTrace benchTrace(config.observeOnly);
    liveConfig.startOutput();
    const auto fail = [&](std::string line, int code) {
        output.stop();
        if (captureWorker) captureWorker->stop();
        if (windowWorker) windowWorker->stop();
        if (!datasetWriter.stop()) {
            telemetry.publish(Telemetry::Kind::Notice, "{\"type\":\"notice\",\"message\":\"Collection is still finishing cleanup.\"}");
            while (!datasetWriter.stop()) {} // remain closing; no freed graph/detach
        }
        previewWorker.configure(false);
        if (trueWriter) trueWriter->stop();
        if (liveConfig.stopRequested()) {
            const auto saved = trueWriter ? trueWriter->status() : TrueCaptureStatus{};
            line = "{\"type\":\"capture-stopped\",\"true_capture_saved\":" + std::to_string(saved.saved)
                + ",\"true_capture_dropped\":" + std::to_string(saved.dropped)
                + ",\"true_capture_errors\":" + std::to_string(saved.errors)
                + ",\"true_capture_last_error\":\"" + wideToUtf8(jsonEscape(narrowToWide(saved.lastError))) + "\"}";
        }
        telemetry.finish(std::move(line));
        return code;
    };
    XInputReader controllerInput;
    ScopedWinHandle manualLockEvent;
    if (config.manualTargetLockEnabled && !config.manualLockEvent.empty()) {
        manualLockEvent.value = OpenEventW(SYNCHRONIZE, FALSE, config.manualLockEvent.c_str());
    }

    vaporlock::crosshair::Matcher crosshairMatcher;
    vaporlock::crosshair::Reference previousReference;
    std::optional<std::uint64_t> appliedConfigGeneration;
    DesktopCaptureWorker::Progress captureProgress;
    vaporlock::privacy::Redactor privacyRedactor;
    vaporlock::privacy::Redactor sampleRedactor;
    bool retireGpuCapture = false;
    std::uint64_t gpuCaptureFrames = 0;
    bool lastInferenceUsedGpuCapture = false;
    while (!liveConfig.stopRequested()) {
        if (trial.requested() && !trial.check()) {
            output.stop();
            const auto status = output.status();
            if (trial.xbox() && !controllerHostOutput->send({},0,0,false,false,false,false))
                return fail(R"({"type":"error","message":"The controller did not accept its final neutral report."})", 1);
            return fail(trial.finish(status.sent, status.failed), 0);
        }
        if (telemetry.failed()) return fail("{\"type\":\"error\",\"message\":\"The control center connection was closed.\"}", 1);
        const auto frameStarted = std::chrono::steady_clock::now();
        const auto now = frameStarted;
        const bool timingReady = now - started >= std::chrono::seconds(2);
        const auto waitForCaptureRate = [&](AimTime deadline) {
            const auto waitStarted = AimClock::now();
            const bool reached = frameWait.until(deadline, liveConfig.changedEvent(),
                [&] { return telemetry.failed() || liveConfig.stopRequested(); });
            // Only count completed positive rate waits. Source polling and
            // interrupted waits do not measure this rate deadline.
            if (timingReady && reached && waitStarted < deadline) {
                const auto woke = AimClock::now();
                pipelineTiming.captureRateWait.record(std::chrono::duration<double, std::milli>(woke - waitStarted).count());
                pipelineTiming.captureRateOvershoot.record(std::chrono::duration<double, std::milli>(woke - deadline).count());
            }
            return reached;
        };
        if (timingReady && previousLoop >= started + std::chrono::seconds(2))
            pipelineTiming.loopInterval.record(std::chrono::duration<double,std::milli>(now-previousLoop).count());
        previousLoop = now;
        const auto outputGeneration = liveConfig.read(config, appliedConfigGeneration);
        if(trackingGeneration==outputGeneration)config.frameReference=previousReference;
        const bool desktopModelCapture = captureWorker && config.captureMonitor > 0;
        const bool sourceRateCapture = config.captureFps == vaporlock::pipeline::kSourceCaptureRate;
        const bool freshCapturePaced = windowWorker || desktopModelCapture || sourceRateCapture;
        auto frameDeadline = freshCapturePaced || config.hasVideoSource()
            ? frameStarted : frameSchedule.begin(frameStarted, config.captureFps);
        previewWorker.configure(config.previewEnabled);
        if (!config.previewEnabled) telemetry.clear(Telemetry::Kind::Preview);
        if (!config.overlayMetadata && !config.previewEnabled) telemetry.clear(Telemetry::Kind::Overlay);
        const auto captureStarted = AimClock::now();
        const auto captureCancelled=[&] {
            return telemetry.failed() || !liveConfig.current(outputGeneration);
        };
        bool captureOk = true;
        bool rateViolation = false;
        if (config.datasetEnabled && config.datasetCaptureSize.custom())
            config.datasetSampleNotBefore = datasetWriter.nextSampleAt(outputGeneration, config.datasetIntervalMs);
        const auto sampleRequest = config.captureSampleRequest();
        const DesktopCaptureWorker::Request captureRequest{config.captureMonitor, config.captureRegion,
            config.captureFps, outputGeneration, sampleRequest, !retireGpuCapture && detector.supportsCaptureTexture(
                config, config.captureRegion.width, config.captureRegion.height)};
        capture.fresh = capture.attempted = false;
        if (video || window) {
            const auto& region = config.captureRegion;
            using Result = vaporlock::video::Input::Result;
            const vaporlock::video::Crop crop{region.xOffset, region.yOffset, region.width, region.height,
                                               config.videoFullFrame, sampleRequest};
            Result result;
            if (windowWorker) {
                auto inputSize = detector.onnxInputSize();
                if (retireGpuCapture || !detector.supportsCaptureTexture(config, inputSize.first, inputSize.second)) inputSize = {};
                const bool gpuResize = inputSize.first > 0 && detector.canResizeCaptureTexture(config);
                const bool shareModelTexture = inputSize.first > 0 && detector.canShareWindowCaptureTexture();
                result = windowWorker->take({crop, config.captureFps, outputGeneration, inputSize, gpuResize, shareModelTexture},
                                            windowPacket, std::chrono::milliseconds(8));
            } else {
                result = video->poll(crop, config.captureFps, videoFrame);
            }
            if (result == Result::Finished)
                return fail(window ? R"({"type":"notice","message":"The selected window closed. Capture stopped."})"
                                   : R"({"type":"notice","message":"Video playback finished."})", 0);
            if (result == Result::Failed)
                return fail(R"({"type":"error","message":"Video input stopped or returned an unsupported frame."})", 1);
            if (result == Result::Ready) {
                auto& frame = windowWorker ? windowPacket.frame : videoFrame;
                if (windowWorker) {
                    capture.identity = windowPacket.identity;
                    capture.acquired = windowPacket.acquired;
                    capture.captureMs = windowPacket.captureMs;
                    capture.capturedAt = windowPacket.capturedAtMs;
                } else {
                    if (std::tie(frame.left, frame.top, frame.width, frame.height, frame.sourceWidth, frame.sourceHeight)
                            != std::tie(capture.frameLeft, capture.frameTop, capture.frameWidth, capture.frameHeight,
                                        capture.sourceWidth, capture.sourceHeight)) ++capture.identity.sourceGeneration;
                    capture.identity.session = 1;
                    ++capture.identity.frameId;
                    capture.identity.configRevision = outputGeneration;
                    capture.acquired = AimClock::now();
                    capture.captureMs = std::chrono::duration<double, std::milli>(capture.acquired - captureStarted).count();
                    capture.capturedAt = std::chrono::duration_cast<std::chrono::milliseconds>(
                        std::chrono::system_clock::now().time_since_epoch()).count();
                }
                capture.frameWidth = frame.width;
                capture.frameHeight = frame.height;
                capture.frameLeft = frame.left;
                capture.frameTop = frame.top;
                capture.sourceWidth = frame.sourceWidth;
                capture.sourceHeight = frame.sourceHeight;
                capture.sourceBackend = windowWorker ? 5 : config.videoFile.empty() ? 3 : 4;
                capture.observed = frame.observed;
                capture.fresh = true;
                capture.texture = std::move(windowPacket.texture);
                capture.pixels.swap(frame.bgra);
                std::swap(capture.sample, frame.sample);
                frame.sample.texture.reset();
            }
        } else if (captureWorker) {
            captureWorker->submit(captureRequest);
            const auto result = captureWorker->take(capture, outputGeneration, std::chrono::milliseconds(8), &captureProgress);
            captureOk = result != DesktopCaptureWorker::Result::Failed;
            rateViolation = result == DesktopCaptureWorker::Result::RateViolation;
        } else {
            captureOk = desktopCapture.capture(config);
            desktopCapture.takeFrame(capture, outputGeneration);
        }
        const auto afterCapture = AimClock::now();
        if ((video || window || freshCapturePaced || captureWorker) && captureCancelled()) {++retiredCaptureAttempts;continue;}
        if (rateViolation) return fail("{\"type\":\"error\",\"message\":\"Capture violated its fresh-frame rate boundary.\"}", 1);
        if(!captureOk)return fail("{\"type\":\"error\",\"message\":\"Desktop capture failed\"}",1);
        if (capture.freshFrame() && !config.capturePrivacyMasks.empty()) {
            // A texture produced before a live privacy change may arrive without CPU pixels.
            // Convert that exact crop before redaction and retire its unmasked representation.
            if (capture.texture) {
                if (capture.pixels.empty() && !capture.texture->readback(capture.pixels))
                    return fail(R"({"type":"error","message":"Could not read the frame to apply its privacy masks."})",1);
                capture.texture.reset();
            }
            privacyRedactor.apply(capture.pixels, capture.width(), capture.height(), config.capturePrivacyMasks);
        }
        if (timingReady && capture.attempted) pipelineTiming.captureAcquire.record(capture.acquireMs);
        const auto sourceIdentity = capture.frameIdentity(outputGeneration);
        const bool sourceChanged = capture.freshFrame() && (trackingSource != sourceIdentity.sourceGeneration
            || trackingGeneration != outputGeneration);
        if (sourceChanged) {
            lastModelInputResized.reset();
            lastInferenceUsedGpuCapture = false;
            // Invalidate queued encoding outside the config lock (the encoder
            // publishes under that lock). Then retire the source before inference.
            previewWorker.configure(false);
            telemetry.clear(Telemetry::Kind::Preview);
            liveConfig.withCurrent(outputGeneration, [&] {
                tracker = IoUTracker{}; selector = TargetSelector{};
                motionCompensation = MotionCompensationState{};
                tracks.clear(); selected.reset();
                trackingGeneration = outputGeneration; trackingSource = sourceIdentity.sourceGeneration;
                output.observeSource(sourceIdentity, outputGeneration);
                if (config.overlayMetadata || config.previewEnabled) telemetry.publish(Telemetry::Kind::Overlay,
                    overlayMetadata(capture.width(), capture.height(), {}, {}, false, config,
                        capture.left(), capture.top(), capture.observedAt(), sourceIdentity, {}, true));
            });
            previewWorker.configure(config.previewEnabled);
        }
        if (capture.freshFrame()) {
            if (timingReady) {
                pipelineTiming.capture.record(capture.workMilliseconds());
                pipelineTiming.captureWall.record(capture.captureMs);
                if (windowWorker) {
                    const auto& sample = windowPacket.timing;
                    if (sample.dequeueMs) pipelineTiming.windowDequeue.record(*sample.dequeueMs);
                    if (sample.readbackMs) pipelineTiming.windowReadback.record(*sample.readbackMs);
                    if (sample.cpuCopyMs) pipelineTiming.windowCpuCopy.record(*sample.cpuCopyMs);
                    if (windowPacket.pacingWaitMs > 0) {
                        pipelineTiming.captureRateWait.record(windowPacket.pacingWaitMs);
                        pipelineTiming.captureRateOvershoot.record(windowPacket.pacingOvershootMs);
                    }
                }
                if (capture.sourceBackend == 1) {
                    pipelineTiming.captureDxgiReadback.record(capture.readbackMs);
                    pipelineTiming.captureDxgiCpuCopy.record(capture.cpuCopyMs);
                }
                if (captureWorker && captureProgress.capturePacingWaitMs > 0) {
                    pipelineTiming.captureRateWait.record(captureProgress.capturePacingWaitMs);
                    pipelineTiming.captureRateOvershoot.record(captureProgress.capturePacingOvershootMs);
                }
                if (previousObservation >= started + std::chrono::seconds(2))
                    pipelineTiming.observationInterval.record(std::chrono::duration<double,std::milli>(capture.observedAt()-previousObservation).count());
            }
            previousObservation = capture.observedAt();
        }
        if (capture.freshFrame()) {
            const auto identity = capture.frameIdentity(outputGeneration);
            if (windowWorker) windowWorker->withCurrentSource(identity, [&] { datasetWriter.observeSource(identity); });
            else datasetWriter.observeSource(identity);
        }
        if (capture.freshFrame()) ++freshCaptures;
        else if (!captureWorker && !video && !window) ++noFreshFramePolls;
        const bool needsController = config.activationSource != 0
                                      || (config.manualTargetLockEnabled && config.manualLockSource != 0)
                                      || (usingVirtualXbox && config.virtualControllerMode == 1);
        const std::optional<DWORD> ignoredControllerSlot = usingControllerHost && config.controllerHostVirtualSlot >= 0
                                                             ? std::optional<DWORD>{static_cast<DWORD>(config.controllerHostVirtualSlot)}
                                                             : std::nullopt;
        const ControllerSnapshot controller = needsController
                                                ? controllerInput.sample(config.controllerSlot, config.controllerBinding, ignoredControllerSlot,
                                                    config.controllerTriggerPress, config.controllerTriggerRelease, config.activationSource)
                                                : ControllerSnapshot{};
        const bool manualKeyDown = config.manualTargetLockEnabled && config.manualLockSource != 1
            && keyHeld(headlessKeyFromName(config.manualLockKey));
        const bool manualControllerDown = controller.connected && controllerBindingDown(controller.gamepad, config.manualLockControllerBinding);
        const bool manualLockDown = config.manualTargetLockEnabled
                                    && (config.manualLockSource == 1 ? manualControllerDown
                                        : config.manualLockSource == 2 ? (manualKeyDown || manualControllerDown)
                                                                       : manualKeyDown);
        const bool manualLockRequested = manualLockEvent.value
                                         && WaitForSingleObject(manualLockEvent.value, 0) == WAIT_OBJECT_0;
        if ((manualLockDown && !manualLockWasDown) || manualLockRequested) selector.toggleManualLock();
        manualLockWasDown = manualLockDown;
        const bool inferenceEligible = capture.hasCommittedFrame()
            && (capture.freshFrame() || (!config.hasVideoSource() && config.modelPath.empty()));
        const auto decision = inferenceCadence.evaluate(afterCapture, inferenceEligible,
            config.captureFps, config.inferenceFps, config.frameSkip, true);
        using InferenceDecision = vaporlock::InferenceCadence::Decision;
        if (decision == InferenceDecision::ExplicitSkip) ++explicitSkippedFrames;
        else if (decision == InferenceDecision::RateLimited) ++rateLimitedFrames;
        if (decision == InferenceDecision::Run) {
            std::vector<Detection> currentDetections;
            DetectionBatch<Detection> detectionBatch;
            const auto captureIdentity = capture.frameIdentity(outputGeneration);
            std::optional<vaporlock::true_capture::Observations> trueObservations;
            if (config.trueCaptureEnabled && !config.trueCaptureRoot.empty() && !config.modelPath.empty() && !benchTrace.active()
                && capture.freshFrame() && trueCadence.due(afterCapture))
                trueObservations.emplace();
            auto* captureBoxes = trueObservations ? &*trueObservations : nullptr;
            updateFrameReference(config,capture,crosshairMatcher,outputGeneration);
            output.observeReference(config.frameReference,captureIdentity,outputGeneration);
            if (desktopModelCapture) captureWorker->submit(captureRequest);
            bool usedGpuCapture = false;
            try {
                if (capture.texture && !retireGpuCapture) {
                    // A model shape change must succeed before trying the optional texture transport.
                    detector.prepareFrameInput(capture.width(), capture.height(), config);
                    try {
                        detectionBatch = detector.detectTexture(capture, config, captureIdentity, captureBoxes);
                        usedGpuCapture = true;
                        ++gpuCaptureFrames;
#if VAPORLOCK_HAS_VL
                    } catch (const vaporlock::vl::GpuExecutionError&) {
                        throw;
#endif
                    } catch (const std::exception& ex) {
                        if (captureBoxes) captureBoxes->boxes.clear();
                        retireGpuCapture = true;
                        telemetry.publish(Telemetry::Kind::Notice, "{\"type\":\"notice\",\"message\":\"GPU capture switched to pixel readback: "
                            + wideToUtf8(jsonEscape(narrowToWide(ex.what()))) + "\"}");
                    }
                }
                if (!usedGpuCapture) {
                    if (capture.texture && !capture.texture->readback(capture.pixels))
                        throw std::runtime_error("Could not recover the GPU capture frame for CPU readback.");
                    detectionBatch = detector.detectBatch(capture.width(), capture.height(), capture.bgra(), config, captureIdentity, captureBoxes);
                }
                currentDetections = std::move(detectionBatch.targeting);
            } catch (const std::exception& exception) {
                return fail("{\"type\":\"error\",\"message\":\"Inference failed: " + wideToUtf8(jsonEscape(narrowToWide(exception.what()))) + "\"}", 1);
            }
            const auto afterInference = std::chrono::steady_clock::now();
            // A long model run must not publish an already expired matched reference.
            if(config.frameReference.detected&&!config.frameReference.usable(afterInference)) {
                AppConfig fallback=config;fallback.crosshairEnabled=false;fallback.aimReference=0;
                vaporlock::crosshair::Matcher unused;updateFrameReference(fallback,capture,unused,outputGeneration);
                config.frameReference=fallback.frameReference;config.frameReference.status="lost";
            }
            // Serialize only the stateful CPU commit with config changes.
            // Session::Run and preview encoding never hold this lock.
            const auto commitTracking = [&] {
                if (trackingGeneration != outputGeneration || trackingSource != captureIdentity.sourceGeneration) {
                    tracker = IoUTracker{}; selector = TargetSelector{};
                    motionCompensation = MotionCompensationState{};
                    tracks.clear(); selected.reset();
                    trackingGeneration = outputGeneration;
                    trackingSource = captureIdentity.sourceGeneration;
                }
                const auto& r=config.frameReference;
                if(previousReference.detected!=r.detected||previousReference.inside!=r.inside
                    || std::hypot(previousReference.x-r.x,previousReference.y-r.y)>.25) selector=TargetSelector{};
                previousReference=r;
                tracks = tracker.update(currentDetections, config, capture.observedAt());
                selected = config.frameReference.usable(AimClock::now()) ? selector.select(tracks, capture.width(), capture.height(), config) : std::optional<Track>{};
                if (trial.requested())
                    trialSample = trial.sample(selected, config, capture.left(), capture.top(), capture.width(),
                                               capture.height(), captureIdentity, capture.observedAt());
                output.publish(selected, capture.width(), capture.height(), capture.observedAt(), outputGeneration,
                               motionCompensation.update(tracks, config, capture.observedAt()), captureIdentity, config.frameReference);
            };
            const auto withCurrentCapture = [&](auto action) {
                bool sourceCurrent = true;
                const bool configCurrent = liveConfig.withCurrent(outputGeneration, [&] {
                    if (captureWorker) sourceCurrent = captureWorker->withCurrentSource(captureIdentity, action);
                    else if (windowWorker) sourceCurrent = windowWorker->withCurrentSource(captureIdentity, action);
                    else action();
                });
                return configCurrent && sourceCurrent;
            };
            const bool accepted = withCurrentCapture(commitTracking);
            if (!accepted) ++obsoleteInferences;
            else if (const auto [inputWidth, inputHeight] = detector.onnxInputSize(); inputWidth > 0 && inputHeight > 0)
                lastModelInputResized = capture.width() != inputWidth || capture.height() != inputHeight;
            const auto afterTracking = std::chrono::steady_clock::now();
            if (accepted) benchTrace.record(captureIdentity.frameId, capture.observedAt(), afterInference, afterTracking,
                usedGpuCapture, capture.backend(), currentDetections, detector.preprocessMilliseconds(),
                detector.modelMilliseconds(), detector.postprocessMilliseconds(),
                usedGpuCapture && detector.usedDirectCaptureTexture());
            detections = static_cast<int>(currentDetections.size());
            captureWallMs=capture.captureMs;
            captureAcquireMs=capture.acquireMs;
            captureMs=capture.workMilliseconds();
            inferenceMs = std::chrono::duration<double, std::milli>(afterInference - afterCapture).count();
            preprocessMs = detector.preprocessMilliseconds();
            modelMs = detector.modelMilliseconds();
            postprocessMs = detector.postprocessMilliseconds();
            ++completedInferences;
            lastInferenceUsedGpuCapture = usedGpuCapture;
            if (config.modelPath.empty()) ++syntheticInferences;
            inferenceWorkMs += inferenceMs;
            modelWorkMs += modelMs;
            trackingMs = std::chrono::duration<double, std::milli>(afterTracking - afterInference).count();
            if (timingReady) {
                pipelineTiming.preprocess.record(preprocessMs);
                pipelineTiming.model.record(modelMs);
                pipelineTiming.postprocess.record(postprocessMs);
                pipelineTiming.tracking.record(trackingMs);
                pipelineTiming.observationAge.record(std::chrono::duration<double,std::milli>(afterTracking-capture.observedAt()).count());
                if (previousCompletion >= started + std::chrono::seconds(2))
                    pipelineTiming.completionInterval.record(std::chrono::duration<double,std::milli>(afterTracking-previousCompletion).count());
            }
            previousCompletion = afterTracking;

            if (accepted && captureBoxes && !captureBoxes->boxes.empty()) {
                if (!trueWriter) trueWriter.emplace(config.trueCaptureRoot, detector.classNames(), config.modelPath, encodePreviewPng);
                // Recheck the config/source generation immediately before admission. Only
                // the writer owns encoding and any texture readback for an accepted frame.
                withCurrentCapture([&] {
                    trueCadence.admit(AimClock::now(), [&] {
                        return submitTrueCapture(*trueWriter, capture, !config.capturePrivacyMasks.empty(), *captureBoxes);
                    });
                });
            }

            if (accepted && trial.requested()) {
                if (!trialSample.empty())
                    withCurrentCapture([&] { telemetry.publish(Telemetry::Kind::Overlay, std::move(trialSample)); });
            } else if (accepted && config.overlayMetadata) {
                auto line = overlayMetadata(capture.width(), capture.height(), tracks, selected,
                    selector.manuallyLocked(), config, capture.left(), capture.top(), capture.observedAt(),
                    captureIdentity, output.visualSnapshot(captureIdentity));
                withCurrentCapture([&] { telemetry.publish(Telemetry::Kind::Overlay, std::move(line)); });
            }

            if (accepted && config.datasetEnabled && capture.freshFrame() && (!sampleRequest.size.custom() || capture.sample.requested)) {
                auto& sample = capture.sample;
                const vaporlock::collection::CropRect detectionArea{capture.left(), capture.top(), capture.width(), capture.height()};
                if (!sampleRequest.size.custom() || sample.area == detectionArea) {
                    datasetWriter.admit(capture.width(), capture.height(), capture.bgra(), captureIdentity,
                        detectionBatch.capture, true, capture.observedAt(), capture.capturedAtMs(), false, capture.texture);
                } else {
                    if (!sample.bgra.empty() && !config.capturePrivacyMasks.empty())
                        sampleRedactor.apply(sample.bgra, sample.area.width, sample.area.height, config.capturePrivacyMasks,
                            {capture.width(), capture.height(), capture.left() - sample.area.left, capture.top() - sample.area.top});
                    datasetWriter.admit(sample.area.width, sample.area.height, sample.bgra, captureIdentity,
                        detectionBatch.capture, true, capture.observedAt(), capture.capturedAtMs(), true, sample.texture);
                }
            }
            const int pacedInferenceRate = sourceRateCapture ? config.inferenceFps
                : std::min(config.captureFps, config.inferenceFps);
            if (config.previewEnabled && previewCadence.evaluate(afterCapture, accepted,
                    pacedInferenceRate, config.previewFps, 0, true) == InferenceDecision::Run) {
                previewWorker.publish({capture.width(), capture.height(), capture.bgra(), tracks, selected, config, outputGeneration,
                    captureIdentity, capture.observedAt(), capture.pixels.empty() ? capture.texture : nullptr});
            }
        }

        const auto reportNow = std::chrono::steady_clock::now();
        std::optional<AimOutputStatus> reportStatus;
        if (reportNow - lastReport >= std::chrono::milliseconds(250))
            reportStatus.emplace(output.status());
        const auto fatalOutputError = reportStatus ? reportStatus->fatalError : output.fatalError();
        if (!fatalOutputError.empty()) {
            return fail("{\"type\":\"output-error\",\"message\":\"" + wideToUtf8(jsonEscape(fatalOutputError)) + "\"}", 1);
        }
        if (reportStatus) {
            const auto& outputStatus = *reportStatus;
            const bool activationAuthorized = outputStatus.authorized;
            const bool outputActive = outputStatus.active;
            const bool compensationActive = outputStatus.compensationActive;
            const bool targetInsideSnap = outputStatus.insideSnap;
            const bool eventActionActivationAuthorized = !outputStatus.quickReleaseHeld
                && (!config.eventActionRequiresActivation || activationAuthorized);
            const char* outputReason = outputStatus.reason.c_str();
            const char* eventActionReason = outputStatus.eventReason.c_str();
            const auto collectionStatus = datasetWriter.status();
            const auto trueStatus = trueWriter ? trueWriter->status() : TrueCaptureStatus{};
            const double uptime = std::max(0.001, std::chrono::duration<double>(reportNow - started).count());
            const bool virtualControllerReady = usingVirtualXbox && outputStatus.controllerReady;
            const int virtualControllerSlot = usingVirtualXbox && config.controllerHostVirtualSlot >= 0
                ? config.controllerHostVirtualSlot + 1 : 0;
            const bool proxyReady = config.virtualControllerMode == 1
                                    && virtualControllerReady
                                    && virtualControllerSlot == 1
                                    && controller.connected
                                    && controller.slot != 0;
            std::ostringstream report;
            const auto windowProgress = windowWorker ? windowWorker->progress() : WindowWorker::Progress{};
            rateSamples.push_back({reportNow, freshCaptures, completedInferences, outputStatus.sent,
                sourceIdentity.sourceGeneration, capture.dxgiFrames(), capture.dxgiCoalescedFrames(), windowProgress.acquired});
            while (rateSamples.size() > 2 && reportNow - rateSamples[1].time >= std::chrono::seconds(1)) rateSamples.pop_front();
            const auto& previousRate = rateSamples.front();
            const double rateSeconds = std::max(0.001, std::chrono::duration<double>(reportNow - previousRate.time).count());
            report << std::fixed << std::setprecision(2)
                      << "{\"type\":\"stats\",\"fps\":" << (freshCaptures - previousRate.captures) / rateSeconds
                      << ",\"capture_fps\":" << (freshCaptures - previousRate.captures) / rateSeconds
                      << ",\"inference_fps\":" << (completedInferences - previousRate.inferences) / rateSeconds
                      << ",\"control_epoch\":" << config.visualEpoch
                      << ",\"output_fps\":" << (outputStatus.sent - previousRate.outputs) / rateSeconds
                      << ",\"capture_total\":" << freshCaptures
                      << ",\"emitted_tick_ms\":" << GetTickCount64()
                      << ",\"inference_total\":" << completedInferences
                      << ",\"synthetic_inference_total\":" << syntheticInferences
                      << ",\"inference_obsolete_total\":" << obsoleteInferences
                      << ",\"inference_device\":\"" << wideToUtf8(jsonEscape(detector.deviceName())) << "\""
                      << ",\"inference_device_index\":" << detector.deviceIndex()
                      << ",\"trt_native_graph_requested\":" << (config.trtNativeGraph ? "true" : "false")
                      << ",\"trt_native_graph_capturable\":" << (config.trtNativeGraph && detector.trtStreamCapturable() ? "true" : "false")
                      << ",\"trt_native_graph_status\":\"" << detector.trtNativeReplayStatus() << "\""
                      << ",\"cuda_graph_replay_active\":" << (detector.cudaGraphActive() ? "true" : "false")
                      << ",\"cpu_placement_count\":" << detector.cpuPlacementCount()
                      << ",\"high_resolution_pacing\":" << ((windowWorker ? windowProgress.highResolutionPacing :
                          desktopModelCapture ? captureProgress.highResolutionPacing : frameWait.highResolution()) ? "true" : "false")
                      << ",\"inference_explicit_skip_total\":" << explicitSkippedFrames
                      << ",\"inference_rate_limited_total\":" << rateLimitedFrames
                      << ",\"capture_no_fresh_poll_total\":" << (windowWorker ? windowProgress.emptyPolls :
                          captureWorker ? captureProgress.noFreshPolls : noFreshFramePolls)
                      << ",\"uptime_seconds\":" << uptime
                      << ",\"inference_work_ms\":" << inferenceWorkMs
                      << ",\"model_work_ms\":" << modelWorkMs
                      << ",\"capture_ms\":" << captureMs
                      << ",\"inference_ms\":" << inferenceMs
                      << ",\"capture_wall_ms\":" << captureWallMs
                      << ",\"capture_acquire_ms\":" << captureAcquireMs
                      << ",\"capture_config_retired_total\":" << (retiredCaptureAttempts + captureProgress.retiredAttempts)
                      << ",\"fresh_capture_pacing\":" << (freshCapturePaced?"true":"false")
                      << ",\"preprocess_ms\":" << preprocessMs
                      << ",\"model_ms\":" << modelMs
                      << ",\"postprocess_ms\":" << postprocessMs
                      << ",\"tracking_ms\":" << trackingMs
                      << ",\"detections\":" << detections
                      << ",\"tracks\":" << tracks.size()
                       << ",\"selected_track\":" << (selected ? selected->id : 0)
                       << ",\"selected_class\":" << (selected ? selected->detection.classId : -1)
                       << ",\"selected_confidence\":" << (selected ? selected->detection.confidence : 0.0f)
                       << ",\"selected_missed\":" << (selected ? selected->missed : 0)
                       << ",\"manual_lock\":" << (selector.manuallyLocked() ? "true" : "false")
                       << ",\"controller_connected\":" << (controller.connected ? "true" : "false")
                       << ",\"physical_controller_slot\":" << (controller.connected ? static_cast<int>(controller.slot + 1) : 0)
                       << ",\"output_transport\":\"" << wideToUtf8(vaporlock::hardware::transportWireName(config.outputTransport)) << "\""
                       << ",\"mouse_elevated\":" << (usingMouseHost ? "true" : "false")
                       << ",\"virtual_controller_ready\":" << (virtualControllerReady ? "true" : "false")
                       << ",\"virtual_controller_slot\":" << virtualControllerSlot
                       << ",\"virtual_controller_mode\":\"" << (config.virtualControllerMode == 1 ? "slot0-proxy" : config.virtualControllerMode == 2 ? "keyboard-mouse" : "separate") << "\""
                       << ",\"keyboard_mouse_enabled\":" << (keyboardMouse && keyboardMouse->enabled() ? "true" : "false")
                       << ",\"keyboard_mouse_converting\":" << (keyboardMouse && keyboardMouse->converting() ? "true" : "false")
                       << ",\"virtual_controller_backend\":\"xbox-one-hid\""
                       << ",\"controller_proxy_ready\":" << (proxyReady ? "true" : "false")
                       << ",\"observe_only\":" << (config.observeOnly ? "true" : "false")
                       << ",\"output_active\":" << (outputActive ? "true" : "false")
                       << ",\"activation_authorized\":" << (activationAuthorized ? "true" : "false")
                       << ",\"input_available\":" << (outputStatus.inputAvailable ? "true" : "false")
                       << ",\"activation_input_down\":" << (outputStatus.activationInputDown ? "true" : "false")
                       << ",\"output_reason\":\"" << outputReason << "\""
                       << ",\"movement_error\":\"" << wideToUtf8(jsonEscape(outputStatus.movementError)) << "\""
                       << ",\"motion_compensation_enabled\":" << (config.motionCompensationEnabled ? "true" : "false")
                       << ",\"motion_compensation_active\":" << (compensationActive ? "true" : "false")
                       << ",\"motion_compensation_mode\":\"" << (config.motionCompensationMode == 1 ? "automatic" : config.motionCompensationMode == 2 ? "combined" : "preset") << "\""
                       << ",\"motion_compensation_auto_valid\":" << (motionCompensation.automaticValid ? "true" : "false")
                       << ",\"motion_compensation_auto_tracks\":" << motionCompensation.contributors
                       << ",\"motion_compensation_auto_correction_horizontal\":" << motionCompensation.automaticHorizontalCorrection()
                       << ",\"motion_compensation_auto_correction_vertical\":" << motionCompensation.automaticVerticalCorrection()
                       << ",\"output_sent_total\":" << outputStatus.sent
                       << ",\"output_observation_age_ms\":" << outputStatus.observationAgeMs
                       << ",\"output_history_entries\":" << outputStatus.acceptedMotionEntries
                       << ",\"output_history_complete\":" << (outputStatus.motionHistoryComplete ? "true" : "false")
                       << ",\"output_failed_total\":" << outputStatus.failed
                       << ",\"event_action_enabled\":" << (config.eventActionEnabled ? "true" : "false")
                       << ",\"event_action_requires_activation\":" << (config.eventActionRequiresActivation ? "true" : "false")
                       << ",\"event_action_activation_authorized\":" << (eventActionActivationAuthorized ? "true" : "false")
                       << ",\"event_action_inside_snap\":" << (targetInsideSnap ? "true" : "false")
                       << ",\"event_action_holding\":" << (outputStatus.eventHolding ? "true" : "false")
                       << ",\"event_action_physical_monitor\":" << (outputStatus.eventMonitor ? "true" : "false")
                       << ",\"event_action_mode\":\"" << (config.eventActionMode == 1 ? "hold" : "click") << "\""
                       << ",\"event_action_reason\":\"" << eventActionReason << "\""
                       << ",\"event_action_sent_total\":" << outputStatus.eventSent
                       << ",\"event_action_failed_total\":" << outputStatus.eventFailed
                       << ",\"collection_status_known\":" << (collectionStatus ? "true" : "false");
            if (collectionStatus) {
                report << ",\"collection_saved\":" << collectionStatus->saved
                       << ",\"collection_saved_bytes\":" << collectionStatus->savedBytes
                       << ",\"collection_limit_reason\":\"" << collectionStatus->limitReason << "\""
                       << ",\"collection_dropped\":" << collectionStatus->dropped
                       << ",\"collection_pending\":" << (collectionStatus->pending ? "true" : "false")
                       << ",\"collection_encoding\":" << (collectionStatus->encoding ? "true" : "false")
                       << ",\"collection_root_ready\":" << (collectionStatus->rootReady ? "true" : "false")
                       << ",\"collection_cleanup_pending\":" << (collectionStatus->cleanupPending ? "true" : "false")
                       << ",\"collection_retirement_pending\":" << (collectionStatus->retirementPending ? "true" : "false")
                       << ",\"collection_qualification_unavailable\":" << (collectionStatus->qualificationUnavailable ? "true" : "false")
                       << ",\"collection_error\":\"" << collectionStatus->error << "\""
                       << ",\"collection_owned_bgra_bytes\":" << collectionStatus->ownedBgraBytes
                       << ",\"collection_highwater_bgra_bytes\":" << collectionStatus->highWaterBgraBytes;
            }
            report << ",\"true_capture_saved\":" << trueStatus.saved
                   << ",\"true_capture_dropped\":" << trueStatus.dropped
                   << ",\"true_capture_errors\":" << trueStatus.errors
                   << ",\"true_capture_last_error\":\"" << wideToUtf8(jsonEscape(narrowToWide(trueStatus.lastError))) << "\""
                   << ",\"configured_capture_fps\":" << config.captureFps
                   << ",\"configured_inference_fps\":" << config.inferenceFps
                   << ",\"configured_frame_skip\":" << config.frameSkip
                   << ",\"crosshair_status\":\"" << config.frameReference.status << "\""
                   << ",\"emitted_tick_ms\":" << GetTickCount64()
                   << ",\"crosshair_age_ms\":" << (config.frameReference.detected ? std::chrono::duration<double,std::milli>(AimClock::now()-config.frameReference.matched).count() : 0.)
                   << ",\"crosshair_detected\":" << (config.frameReference.detected ? "true" : "false")
                   << ",\"reference_inside\":" << (config.frameReference.inside ? "true" : "false")
                   << ",\"reference_x\":" << config.frameReference.x << ",\"reference_y\":" << config.frameReference.y
                   << ",\"capture_width\":" << capture.width() << ",\"capture_height\":" << capture.height()
                   << ",\"capture_source\":\"" << (window ? "window" : video
                       ? (config.videoFile.empty() ? "video-device" : "video-file") : "desktop") << "\""
                   << ",\"capture_backend\":\"" << capture.backend() << "\""
                   << ",\"capture_recovery_reason\":\"" << capture.recoveryReason() << "\""
                   << ",\"capture_recovery_probes\":" << capture.recoveryProbes()
                   << ",\"capture_recovery_transitions\":" << capture.recoveryTransitions()
                   << ",\"capture_dxgi_timeouts\":" << (captureWorker ? captureProgress.dxgiTimeouts : capture.dxgiTimeouts())
                   << ",\"capture_dxgi_frames\":" << capture.dxgiFrames()
                   << ",\"capture_dxgi_coalesced_frames\":" << capture.dxgiCoalescedFrames();
            if (windowWorker) {
                report << ",\"capture_wgc_discarded_frames\":" << windowProgress.poolDiscards
                       << ",\"capture_wgc_acquired_frames\":" << windowProgress.acquired
                       << ",\"capture_wgc_replaced_frames\":" << windowProgress.replaced
                       << ",\"capture_wgc_retired_frames\":" << windowProgress.retired
                       << ",\"capture_wgc_acquisition_fps\":" << (windowProgress.acquired - previousRate.windowAcquisitions) / rateSeconds;
                report << ",\"capture_wgc_min_update_interval_ms\":";
                if (const auto interval = windowProgress.minimumIntervalMs)
                    report << std::setprecision(4) << *interval << std::setprecision(2);
                else
                    report << "null";
            }
            const auto& currentRate = rateSamples.back();
            // Compare desktop updates and processing rates over the same sample window.
            // Suppress DXGI estimates if that window straddled a source change.
            if (capture.hasCommittedFrame() && std::string_view(capture.backend()) == "dxgi"
                    && previousRate.sourceGeneration == currentRate.sourceGeneration
                    && currentRate.dxgiFrames >= previousRate.dxgiFrames
                    && currentRate.dxgiCoalesced >= previousRate.dxgiCoalesced) {
                const auto captured = currentRate.dxgiFrames - previousRate.dxgiFrames;
                const auto coalesced = currentRate.dxgiCoalesced - previousRate.dxgiCoalesced;
                report << ",\"capture_dxgi_update_fps\":" << (captured + coalesced) / rateSeconds
                       << ",\"capture_dxgi_coalesced_fps\":" << coalesced / rateSeconds;
            } else {
                report << ",\"capture_dxgi_update_fps\":null,\"capture_dxgi_coalesced_fps\":null";
            }
            if (const auto [inputWidth, inputHeight] = detector.onnxInputSize(); inputWidth > 0 && inputHeight > 0)
                report << ",\"model_input_width\":" << inputWidth << ",\"model_input_height\":" << inputHeight;
            if (trackingGeneration == outputGeneration && lastModelInputResized.has_value())
                report << ",\"model_input_resized\":" << (*lastModelInputResized ? "true" : "false");
            report << ",\"gpu_capture_frames\":" << gpuCaptureFrames
                   << ",\"gpu_capture_active\":" << (lastInferenceUsedGpuCapture ? "true" : "false")
                   << ",\"gpu_capture_requested\":" << (config.gpuCapture ? "true" : "false");
            report << ",\"timing\":";
            pipelineTiming.json(report);
            appendConfidenceTelemetry(report, config);
            report << ",\"model\":\"" << (config.modelPath.empty() ? "test signal" : "loaded") << "\"}";
            telemetry.publish(Telemetry::Kind::Stats, report.str());
            lastReport = reportNow;
        }

        if (timingReady && decision == InferenceDecision::Run)
            pipelineTiming.postTrackingWork.record(
                std::chrono::duration<double, std::milli>(AimClock::now() - previousCompletion).count());

        if (windowWorker) continue;
        if (video) {
            if (!capture.freshFrame())
                frameWait.until(AimClock::now() + std::chrono::milliseconds(2), liveConfig.changedEvent(),
                    [&] { return telemetry.failed(); });
            continue;
        }
        if (desktopModelCapture) continue;
        if (sourceRateCapture) {
            // Keep waiting for the next desktop image without spending another
            // rate slot. Back off only when the source returned immediately.
            if(!capture.freshFrame() && afterCapture-captureStarted<std::chrono::milliseconds(1))
                frameWait.until(AimClock::now()+std::chrono::milliseconds(1),liveConfig.changedEvent(),[&]{return telemetry.failed();});
            continue;
        }
        int pacingFps = config.captureFps;
        while (!waitForCaptureRate(frameDeadline)) {
            if (telemetry.failed() || liveConfig.stopRequested()) break;
            const int updatedFps = liveConfig.captureFps();
            if (updatedFps != pacingFps) {
                // Recompute from this acquisition's start, not the wake time.
                // Same-rate changes cannot create extra acquisitions or move
                // the existing deadline farther into the future.
                frameSchedule.reset();
                frameDeadline = frameSchedule.begin(frameStarted, updatedFps);
                pacingFps = updatedFps;
            }
        }
    }
    return fail({}, 0);
}

struct LabelRow { int y; std::wstring label; std::wstring detail; };

class MainWindow {
public:
    int run(HINSTANCE instance, int show) {
        m_instance = instance;
        SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE);
        INITCOMMONCONTROLSEX common{sizeof(INITCOMMONCONTROLSEX), ICC_STANDARD_CLASSES | ICC_BAR_CLASSES};
        InitCommonControlsEx(&common);
        WNDCLASSW windowClass{};
        windowClass.lpfnWndProc = windowProc;
        windowClass.hInstance = instance;
        windowClass.lpszClassName = L"VaporLockMainWindow";
        windowClass.hCursor = LoadCursor(nullptr, IDC_ARROW);
        RegisterClassW(&windowClass);
        m_hwnd = CreateWindowExW(0, windowClass.lpszClassName, L"Vapor Lock", WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN,
            CW_USEDEFAULT, CW_USEDEFAULT, 1480, 920, nullptr, nullptr, instance, this);
        ShowWindow(m_hwnd, show);
        UpdateWindow(m_hwnd);
        HANDLE frameTimer = CreateWaitableTimerExW(nullptr, nullptr,
            CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_MODIFY_STATE | SYNCHRONIZE);
        MSG message{};
        while (true) {
            if (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) {
                if (message.message == WM_QUIT) break;
                TranslateMessage(&message);
                DispatchMessageW(&message);
            }
            const auto now = AimClock::now();
            if (m_running && now >= m_nextFrame) {
                step();
                if (m_config.captureFps == vaporlock::pipeline::kSourceCaptureRate) {
                    m_nextFrame = m_capture.freshFrame() ? now : now + std::chrono::milliseconds(1);
                } else {
                    m_nextFrame = now + vaporlock::pipeline::FreshFrameSchedule::period(m_config.captureFps);
                }
                continue;
            }
            DWORD timeout = INFINITE;
            bool armed = false;
            if (m_running) {
                const double remainingMs = std::chrono::duration<double, std::milli>(m_nextFrame - now).count();
                LARGE_INTEGER due{};
                due.QuadPart = -std::max<LONGLONG>(1, static_cast<LONGLONG>(std::ceil(remainingMs * 10'000.0)));
                armed = frameTimer && SetWaitableTimer(frameTimer, &due, 0, nullptr, nullptr, FALSE);
                timeout = static_cast<DWORD>(std::ceil(remainingMs)) + 1;
            }
            const DWORD waitResult = MsgWaitForMultipleObjectsEx(armed ? 1 : 0,
                armed ? &frameTimer : nullptr, timeout, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
            if (waitResult == WAIT_FAILED) {
                if (frameTimer) CloseHandle(frameTimer);
                frameTimer = nullptr;
                if (MsgWaitForMultipleObjectsEx(0, nullptr, timeout, QS_ALLINPUT, MWMO_INPUTAVAILABLE) == WAIT_FAILED)
                    break;
            }
        }
        if (frameTimer) CloseHandle(frameTimer);
        return static_cast<int>(message.wParam);
    }

private:
    static LRESULT CALLBACK windowProc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam) {
        MainWindow* self = nullptr;
        if (message == WM_NCCREATE) {
            self = static_cast<MainWindow*>(reinterpret_cast<CREATESTRUCTW*>(lparam)->lpCreateParams);
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(self));
            self->m_hwnd = hwnd;
        } else {
            self = reinterpret_cast<MainWindow*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        }
        return self ? self->handle(message, wparam, lparam) : DefWindowProcW(hwnd, message, wparam, lparam);
    }

    LRESULT handle(UINT message, WPARAM wparam, LPARAM lparam) {
        switch (message) {
        case WM_CREATE: createControls(); loadDefaultProfile(); appendLog(L"Vapor Lock is ready"); return 0;
        case WM_SIZE: layout(); return 0;
        case WM_GETMINMAXINFO: reinterpret_cast<MINMAXINFO*>(lparam)->ptMinTrackSize = {1100, 700}; return 0;
        case WM_COMMAND: command(LOWORD(wparam), HIWORD(wparam)); return 0;
        case WM_DRAWITEM: drawButton(reinterpret_cast<DRAWITEMSTRUCT*>(lparam)); return TRUE;
        case WM_CTLCOLORSTATIC: return controlColor(reinterpret_cast<HDC>(wparam), false);
        case WM_CTLCOLOREDIT: return controlColor(reinterpret_cast<HDC>(wparam), true);
        case WM_CTLCOLORLISTBOX: return controlColor(reinterpret_cast<HDC>(wparam), true);
        case WM_PAINT: paint(); return 0;
        case WM_DESTROY: m_running = false; destroyResources(); PostQuitMessage(0); return 0;
        default: return DefWindowProcW(m_hwnd, message, wparam, lparam);
        }
    }

    HWND button(const wchar_t* text, int id) {
        HWND result = CreateWindowW(L"BUTTON", text, WS_CHILD | WS_VISIBLE | BS_OWNERDRAW, 0, 0, 100, 32, m_hwnd,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), m_instance, nullptr);
        SendMessageW(result, WM_SETFONT, reinterpret_cast<WPARAM>(m_font), TRUE);
        return result;
    }
    HWND edit(const wchar_t* text, int id, bool readOnly = false) {
        DWORD style = WS_CHILD | WS_VISIBLE | WS_BORDER | ES_AUTOHSCROLL;
        if (readOnly) style |= ES_READONLY;
        HWND result = CreateWindowW(L"EDIT", text, style, 0, 0, 100, 28, m_hwnd, reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), m_instance, nullptr);
        SendMessageW(result, WM_SETFONT, reinterpret_cast<WPARAM>(m_font), TRUE);
        return result;
    }
    HWND combo(int id) {
        HWND result = CreateWindowW(L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | WS_VSCROLL, 0, 0, 100, 180, m_hwnd,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), m_instance, nullptr);
        SendMessageW(result, WM_SETFONT, reinterpret_cast<WPARAM>(m_font), TRUE);
        return result;
    }
    HWND check(const wchar_t* text, int id) {
        HWND result = CreateWindowW(L"BUTTON", text, WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX, 0, 0, 100, 26, m_hwnd,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)), m_instance, nullptr);
        SendMessageW(result, WM_SETFONT, reinterpret_cast<WPARAM>(m_font), TRUE);
        return result;
    }

    void createControls() {
        m_font = CreateFontW(17, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
        m_smallFont = CreateFontW(14, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
        m_titleFont = CreateFontW(28, 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
        m_panelBrush = CreateSolidBrush(kPanel);
        m_fieldBrush = CreateSolidBrush(kField);
        m_sidebarBrush = CreateSolidBrush(kSidebar);
        m_run = button(L"Start capture", IdRun);
        m_stop = button(L"Stop", IdStop);
        m_nav = {button(L"Live view", IdNavLive), button(L"Detection", IdNavDetection), button(L"Capture", IdNavCapture), button(L"Tracking", IdNavTracking), button(L"Selection", IdNavSelection), button(L"Output", IdNavOutput), button(L"Overlay", IdNavOverlay), button(L"Profiles", IdNavProfiles), button(L"Diagnostics", IdNavDiagnostics)};
        m_modelPath = edit(L"", IdModelPath, true); m_browseModel = button(L"Browse...", IdBrowseModel); m_unloadModel = button(L"Unload", IdUnloadModel);
        m_confidence = edit(L"0.55", IdConfidence); m_nmsIou = edit(L"0.45", IdNmsIou); m_classFilter = edit(L"", IdClassFilter);
        m_captureSource = combo(IdCaptureSource); SendMessageW(m_captureSource, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(L"All displays")); SendMessageW(m_captureSource, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(L"Primary display"));
        m_captureFps = edit(L"0", IdCaptureFps); m_inferenceFps = edit(L"30", IdInferenceFps); m_frameSkip = edit(L"0", IdFrameSkip);
        m_trackIou = edit(L"0.30", IdTrackIou); m_smoothing = edit(L"0.35", IdSmoothing); m_maxMissed = edit(L"18", IdMaxMissed); m_predictLost = check(L"Predict tracks between detections", IdPredictLost);
        m_strategy = combo(IdStrategy); for (int i = 0; i < 5; ++i) SendMessageW(m_strategy, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(strategyName(i).c_str()));
        m_acquireRadius = edit(L"420", IdAcquireRadius); m_retainRadius = edit(L"540", IdRetainRadius); m_switching = edit(L"0.18", IdSwitching);
        m_movement = check(L"Enable relative mouse output", IdMovement);
        m_activationMode = combo(IdActivationMode); SendMessageW(m_activationMode, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(L"Hold key")); SendMessageW(m_activationMode, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(L"Toggle key"));
        m_activationKey = combo(IdActivationKey); for (const auto* key : {L"Right mouse button", L"Left Shift", L"Left Control", L"Space"}) SendMessageW(m_activationKey, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(key));
        m_gain = edit(L"0.18", IdGain); m_maxStep = edit(L"24", IdMaxStep); m_deadzone = edit(L"8", IdDeadzone);
        m_overlay = check(L"Show tracking overlay", IdOverlay); m_overlayBoxes = check(L"Bounding boxes", IdOverlayBoxes); m_overlayLabels = check(L"Class labels", IdOverlayLabels); m_overlayConfidence = check(L"Confidence values", IdOverlayConfidence); m_overlayIds = check(L"Track identities", IdOverlayIds); m_overlayMotion = check(L"Prediction vectors", IdOverlayMotion);
        m_profileName = edit(L"Default", IdProfileName); m_loadProfile = button(L"Import profile", IdLoadProfile); m_saveProfile = button(L"Save as...", IdSaveProfile); m_resetProfile = button(L"Reset settings", IdResetProfile);
        m_clearLog = button(L"Clear log", IdClearLog); m_copyDiagnostics = button(L"Copy diagnostics", IdCopyDiagnostics);
        m_log = CreateWindowW(L"EDIT", L"", WS_CHILD | ES_MULTILINE | ES_READONLY | WS_VSCROLL | ES_AUTOVSCROLL, 0, 0, 100, 100, m_hwnd, nullptr, m_instance, nullptr);
        SendMessageW(m_log, WM_SETFONT, reinterpret_cast<WPARAM>(m_smallFont), TRUE);
        pushConfig();
    }

    std::vector<HWND> controls() const {
        return {m_modelPath, m_browseModel, m_unloadModel, m_confidence, m_nmsIou, m_classFilter, m_captureSource, m_captureFps, m_inferenceFps, m_frameSkip, m_trackIou, m_smoothing, m_maxMissed, m_predictLost, m_strategy, m_acquireRadius, m_retainRadius, m_switching, m_movement, m_activationMode, m_activationKey, m_gain, m_maxStep, m_deadzone, m_overlay, m_overlayBoxes, m_overlayLabels, m_overlayConfidence, m_overlayIds, m_overlayMotion, m_profileName, m_loadProfile, m_saveProfile, m_resetProfile, m_clearLog, m_copyDiagnostics, m_log};
    }
    void show(HWND control, bool visible) { ShowWindow(control, visible ? SW_SHOW : SW_HIDE); }
    void hidePageControls() {
        for (HWND control : controls()) show(control, false);
        m_labels.clear();
    }
    void layout() {
        if (!m_hwnd) return;
        RECT window{};
        GetClientRect(m_hwnd, &window);
        const int sidebarWidth = 220;
        const int headerHeight = 78;
        const int statusHeight = 32;
        MoveWindow(m_run, sidebarWidth + 24, 20, 132, 38, TRUE);
        MoveWindow(m_stop, sidebarWidth + 166, 20, 86, 38, TRUE);
        int navigationY = 114;
        for (HWND navigation : m_nav) { MoveWindow(navigation, 14, navigationY, sidebarWidth - 28, 38, TRUE); navigationY += 45; }
        m_content = {sidebarWidth + 24, headerHeight + 24, window.right - 24, window.bottom - statusHeight - 18};
        hidePageControls();
        if (m_page == Page::Live) layoutLive();
        else if (m_page == Page::Detection) layoutDetection();
        else if (m_page == Page::Capture) layoutCapture();
        else if (m_page == Page::Tracking) layoutTracking();
        else if (m_page == Page::Selection) layoutSelection();
        else if (m_page == Page::Output) layoutOutput();
        else if (m_page == Page::Overlay) layoutOverlay();
        else if (m_page == Page::Profiles) layoutProfiles();
        else layoutDiagnostics();
        InvalidateRect(m_hwnd, nullptr, TRUE);
    }
    void title(const std::wstring& heading, const std::wstring& subheading) { m_heading = heading; m_subheading = subheading; }
    void settingsPanel() { m_settingsPanel = {m_content.left, m_content.top + 74, std::min(m_content.left + 820, m_content.right), m_content.bottom}; }
    void row(const std::wstring& label, const std::wstring& detail, HWND control, int& y, int width = 310) {
        m_labels.push_back({y, label, detail});
        MoveWindow(control, m_content.left + 465, y - 4, width, 30, TRUE);
        show(control, true);
        y += 72;
    }
    void checkRow(const std::wstring& detail, HWND control, int& y) {
        MoveWindow(control, m_content.left + 18, y, 360, 28, TRUE);
        show(control, true);
        m_labels.push_back({y + 28, L"", detail});
        y += 76;
    }
    RECT previewSide() const { return {m_content.left + 850, m_content.top + 74, m_content.right, m_content.bottom}; }
    void layoutLive() { title(L"Live monitoring", L"Desktop capture, model inference, and tracked output in one place."); m_preview = {m_content.left, m_content.top + 74, m_content.right, m_content.bottom}; }
    void layoutDetection() {
        title(L"Detection", L"Load a model and control which detections enter the tracking system.");
        settingsPanel(); int y = m_content.top + 100;
        row(L"Model", L"ONNX model used for detection", m_modelPath, y, 145);
        MoveWindow(m_browseModel, m_content.left + 620, y - 76, 100, 30, TRUE); show(m_browseModel, true);
        MoveWindow(m_unloadModel, m_content.left + 730, y - 76, 78, 30, TRUE); show(m_unloadModel, true);
        row(L"Confidence threshold", L"Discard detections below this confidence", m_confidence, y);
        row(L"NMS overlap", L"Remove duplicate boxes above this overlap", m_nmsIou, y);
        row(L"Allowed class IDs", L"Comma-separated IDs; leave blank for all classes", m_classFilter, y);
        m_preview = previewSide();
    }
    void layoutCapture() {
        title(L"Capture", L"Choose the desktop surface and pace the processing loop.");
        settingsPanel(); int y = m_content.top + 100;
        row(L"Desktop surface", L"All displays includes the entire virtual desktop", m_captureSource, y);
        row(L"Capture rate", L"Enter 0 to follow the source or type an FPS cap", m_captureFps, y);
        row(L"Inference FPS", L"Maximum model evaluations per second", m_inferenceFps, y);
        row(L"Frame skip", L"Extra captured frames to skip before inference", m_frameSkip, y);
        m_preview = previewSide();
    }
    void layoutTracking() {
        title(L"Tracking", L"Tune identity continuity and motion estimation.");
        settingsPanel(); int y = m_content.top + 100;
        row(L"Match overlap", L"Minimum overlap needed to preserve an identity", m_trackIou, y);
        row(L"Motion smoothing", L"Higher values dampen velocity changes", m_smoothing, y);
        row(L"Lost frame limit", L"Frames retained after a target disappears", m_maxMissed, y);
        checkRow(L"Continue a lost track along its estimated motion", m_predictLost, y);
        m_preview = previewSide();
    }
    void layoutSelection() {
        title(L"Target selection", L"Choose how Vapor Lock acquires and keeps a tracked object.");
        settingsPanel(); int y = m_content.top + 100;
        row(L"Selection method", L"Priority rule applied to visible tracks", m_strategy, y);
        row(L"Acquisition radius", L"Maximum center distance for a new target", m_acquireRadius, y);
        row(L"Retention radius", L"Maximum center distance before losing a lock", m_retainRadius, y);
        row(L"Switching hysteresis", L"Higher values resist switching targets", m_switching, y);
        m_preview = previewSide();
    }
    void layoutOutput() {
        title(L"Output", L"Optional relative mouse movement for compatible camera-control software.");
        settingsPanel(); int y = m_content.top + 100;
        checkRow(L"Disabled by default. Output requires a selected target and activation.", m_movement, y);
        row(L"Activation mode", L"Hold keeps output active while a key is down; Toggle latches it", m_activationMode, y);
        row(L"Activation key", L"Key that authorizes movement output", m_activationKey, y);
        row(L"Movement gain", L"How strongly target offset becomes movement", m_gain, y);
        row(L"Maximum step", L"Safety cap for one output update", m_maxStep, y);
        row(L"Dead zone", L"Ignore target offsets within this many pixels", m_deadzone, y);
        m_preview = previewSide();
    }
    void layoutOverlay() {
        title(L"Overlay", L"Control what the live preview reveals about the tracking state.");
        settingsPanel(); int y = m_content.top + 100;
        checkRow(L"Hide every tracking annotation from the preview", m_overlay, y);
        checkRow(L"Draw a box around each active track", m_overlayBoxes, y);
        checkRow(L"Show the detector class label", m_overlayLabels, y);
        checkRow(L"Show detector confidence", m_overlayConfidence, y);
        checkRow(L"Show persistent track identities", m_overlayIds, y);
        checkRow(L"Show estimated motion direction", m_overlayMotion, y);
        m_preview = previewSide();
    }
    void layoutProfiles() {
        title(L"Profiles", L"Store a complete working configuration as a portable JSON profile.");
        settingsPanel(); int y = m_content.top + 100;
        row(L"Profile name", L"Name saved inside the profile", m_profileName, y);
        MoveWindow(m_loadProfile, m_content.left + 18, y + 4, 150, 34, TRUE);
        MoveWindow(m_saveProfile, m_content.left + 178, y + 4, 130, 34, TRUE);
        MoveWindow(m_resetProfile, m_content.left + 318, y + 4, 150, 34, TRUE);
        show(m_loadProfile, true); show(m_saveProfile, true); show(m_resetProfile, true);
        m_preview = previewSide();
    }
    void layoutDiagnostics() {
        title(L"Diagnostics", L"Live runtime information and a timestamped event log.");
        m_settingsPanel = {m_content.left, m_content.top + 74, m_content.right, m_content.bottom};
        MoveWindow(m_clearLog, m_content.left, m_content.top + 76, 116, 32, TRUE);
        MoveWindow(m_copyDiagnostics, m_content.left + 126, m_content.top + 76, 158, 32, TRUE);
        show(m_clearLog, true); show(m_copyDiagnostics, true);
        MoveWindow(m_log, m_content.left, m_content.top + 122, m_content.right - m_content.left, m_content.bottom - (m_content.top + 122), TRUE);
        show(m_log, true);
        m_preview = {0, 0, 0, 0};
    }

    void command(int id, int event) {
        if (id == IdRun && event == BN_CLICKED) start();
        else if (id == IdStop && event == BN_CLICKED) stop();
        else if (id >= IdNavLive && id <= IdNavDiagnostics && event == BN_CLICKED) { m_page = static_cast<Page>(id - IdNavLive); layout(); }
        else if (id == IdBrowseModel && event == BN_CLICKED) loadModelDialog();
        else if (id == IdUnloadModel && event == BN_CLICKED) { m_detector.clearModel(); m_config.modelPath.clear(); pushConfig(); appendLog(L"Model unloaded; test signal restored"); }
        else if (id == IdLoadProfile && event == BN_CLICKED) loadProfileDialog();
        else if (id == IdSaveProfile && event == BN_CLICKED) saveProfileDialog();
        else if (id == IdResetProfile && event == BN_CLICKED) resetProfile();
        else if (id == IdClearLog && event == BN_CLICKED) { m_logText.clear(); SetWindowTextW(m_log, L""); }
        else if (id == IdCopyDiagnostics && event == BN_CLICKED) copyDiagnostics();
        else if (event == EN_KILLFOCUS || event == CBN_SELCHANGE || event == BN_CLICKED) {
            pullConfig();
            m_outputGeneration = m_output.configure(m_config);
            if (id == IdCaptureFps && m_running) refreshTimer();
            InvalidateRect(m_hwnd, nullptr, FALSE);
        }
    }

    void start() {
        if (m_running) return;
        pullConfig();
        pushConfig();
        m_capture.restartSession();
        m_running = true;
        m_frames = 0;
        m_started = std::chrono::steady_clock::now();
        m_inferenceCadence.reset();
        m_tracker = IoUTracker{};
        m_selector = TargetSelector{};
        m_selected.reset();
        m_outputGeneration = m_output.configure(m_config);
        m_output.start();
        refreshTimer();
        appendLog(L"Capture pipeline started");
        InvalidateRect(m_hwnd, nullptr, FALSE);
    }
    void stop() {
        m_output.stop();
        if (!m_running) return;
        m_running = false;
        m_stats.outputActive = false;
        appendLog(L"Capture pipeline stopped");
        InvalidateRect(m_hwnd, nullptr, FALSE);
    }
    void refreshTimer() {
        m_nextFrame = AimClock::now();
    }

    std::wstring chooseFile(const wchar_t* title, const wchar_t* filter, bool save) {
        wchar_t path[MAX_PATH]{};
        OPENFILENAMEW dialog{};
        dialog.lStructSize = sizeof(dialog);
        dialog.hwndOwner = m_hwnd;
        dialog.lpstrFile = path;
        dialog.nMaxFile = MAX_PATH;
        dialog.lpstrTitle = title;
        dialog.lpstrFilter = filter;
        dialog.Flags = OFN_PATHMUSTEXIST | (save ? OFN_OVERWRITEPROMPT : OFN_FILEMUSTEXIST);
        return (save ? GetSaveFileNameW(&dialog) : GetOpenFileNameW(&dialog)) ? std::wstring(path) : L"";
    }
    void loadModelDialog() {
        m_output.clear();
#if VAPORLOCK_HAS_VL
        const auto path = chooseFile(L"Load model", L"Supported Models\0*.onnx;*.vl\0VL Models\0*.vl\0ONNX Models\0*.onnx\0All Files\0*.*\0", false);
#else
        const auto path = chooseFile(L"Load ONNX model", L"ONNX Models\0*.onnx\0All Files\0*.*\0", false);
#endif
        if (path.empty()) return;
        std::wstring error;
        if (!m_detector.loadConfiguredModel(path, m_config, {m_config.captureRegion.width, m_config.captureRegion.height}, error)) { MessageBoxW(m_hwnd, error.c_str(), L"Could not load model", MB_ICONWARNING); return; }
        m_config.modelPath = path;
        pushConfig();
        appendLog(L"Model loaded: " + std::filesystem::path(path).filename().wstring());
    }
    void loadProfileDialog() {
        const auto path = chooseFile(L"Import profile", L"JSON Profiles\0*.json\0All Files\0*.*\0", false);
        if (!path.empty()) loadProfile(path);
    }
    void saveProfileDialog() {
        pullConfig();
        const auto path = chooseFile(L"Save profile", L"JSON Profiles\0*.json\0All Files\0*.*\0", true);
        if (!path.empty()) saveProfile(path);
    }

    static std::wstring value(HWND control) {
        wchar_t buffer[1024]{};
        GetWindowTextW(control, buffer, 1024);
        return buffer;
    }
    static bool isChecked(HWND control) { return SendMessageW(control, BM_GETCHECK, 0, 0) == BST_CHECKED; }
    static void setChecked(HWND control, bool checked) { SendMessageW(control, BM_SETCHECK, checked ? BST_CHECKED : BST_UNCHECKED, 0); }
    static double number(HWND control, double fallback, double low, double high) {
        wchar_t buffer[64]{};
        GetWindowTextW(control, buffer, 64);
        wchar_t* end = nullptr;
        double result = wcstod(buffer, &end);
        if (end == buffer) result = fallback;
        return std::clamp(result, low, high);
    }
    static int integer(HWND control, int fallback, int low, int high) {
        return static_cast<int>(std::lround(number(control, fallback, low, high)));
    }
    static void setNumber(HWND control, double value, int decimals) {
        wchar_t buffer[64]{};
        if (decimals == 0) swprintf_s(buffer, L"%.0f", value);
        else swprintf_s(buffer, L"%.*f", decimals, value);
        SetWindowTextW(control, buffer);
    }

    void pullConfig() {
        m_config.confidence = number(m_confidence, m_config.confidence, 0.01, 1.0);
        m_config.iou = number(m_nmsIou, m_config.iou, 0.01, 1.0);
        m_config.classFilter = value(m_classFilter);
        m_config.captureMonitor = SendMessageW(m_captureSource, CB_GETCURSEL, 0, 0) == 1 ? 1 : 0;
        vaporlock::pipeline::parseFrameRate(value(m_captureFps), m_config.captureFps, true);
        vaporlock::pipeline::parseFrameRate(value(m_inferenceFps), m_config.inferenceFps);
        m_config.frameSkip = integer(m_frameSkip, m_config.frameSkip, 0, 60);
        m_config.matchIou = number(m_trackIou, m_config.matchIou, 0.01, 1.0);
        m_config.smoothing = number(m_smoothing, m_config.smoothing, 0.0, 0.95);
        m_config.maxMissed = integer(m_maxMissed, m_config.maxMissed, 0, 600);
        m_config.predictLost = isChecked(m_predictLost);
        m_config.strategy = std::clamp(static_cast<int>(SendMessageW(m_strategy, CB_GETCURSEL, 0, 0)), 0, 4);
        m_config.acquisitionRadius = integer(m_acquireRadius, m_config.acquisitionRadius, 1, 10000);
        m_config.retentionRadius = integer(m_retainRadius, m_config.retentionRadius, 1, 10000);
        m_config.switchingThreshold = number(m_switching, m_config.switchingThreshold, 0.0, 0.95);
        m_config.movementEnabled = isChecked(m_movement);
        m_config.activationMode = std::clamp(static_cast<int>(SendMessageW(m_activationMode, CB_GETCURSEL, 0, 0)), 0, 1);
        m_config.activationKey = std::clamp(static_cast<int>(SendMessageW(m_activationKey, CB_GETCURSEL, 0, 0)), 0, 3);
        m_config.movementGain = number(m_gain, m_config.movementGain, 0.0, 4.0);
        m_config.maxStep = integer(m_maxStep, m_config.maxStep, 1, 500);
        m_config.deadzone = integer(m_deadzone, m_config.deadzone, 0, 500);
        m_config.overlayEnabled = isChecked(m_overlay);
        m_config.overlayBoxes = isChecked(m_overlayBoxes);
        m_config.overlayLabels = isChecked(m_overlayLabels);
        m_config.overlayConfidence = isChecked(m_overlayConfidence);
        m_config.overlayIds = isChecked(m_overlayIds);
        m_config.overlayMotion = isChecked(m_overlayMotion);
        m_config.profileName = value(m_profileName);
    }

    void pushConfig() {
        setNumber(m_confidence, m_config.confidence, 2);
        setNumber(m_nmsIou, m_config.iou, 2);
        SetWindowTextW(m_classFilter, m_config.classFilter.c_str());
        SendMessageW(m_captureSource, CB_SETCURSEL, m_config.captureMonitor == 1 ? 1 : 0, 0);
        setNumber(m_captureFps, m_config.captureFps, 0);
        setNumber(m_inferenceFps, m_config.inferenceFps, 0);
        setNumber(m_frameSkip, m_config.frameSkip, 0);
        setNumber(m_trackIou, m_config.matchIou, 2);
        setNumber(m_smoothing, m_config.smoothing, 2);
        setNumber(m_maxMissed, m_config.maxMissed, 0);
        setChecked(m_predictLost, m_config.predictLost);
        SendMessageW(m_strategy, CB_SETCURSEL, m_config.strategy, 0);
        setNumber(m_acquireRadius, m_config.acquisitionRadius, 0);
        setNumber(m_retainRadius, m_config.retentionRadius, 0);
        setNumber(m_switching, m_config.switchingThreshold, 2);
        setChecked(m_movement, m_config.movementEnabled);
        SendMessageW(m_activationMode, CB_SETCURSEL, m_config.activationMode, 0);
        SendMessageW(m_activationKey, CB_SETCURSEL, m_config.activationKey, 0);
        setNumber(m_gain, m_config.movementGain, 2);
        setNumber(m_maxStep, m_config.maxStep, 0);
        setNumber(m_deadzone, m_config.deadzone, 0);
        setChecked(m_overlay, m_config.overlayEnabled);
        setChecked(m_overlayBoxes, m_config.overlayBoxes);
        setChecked(m_overlayLabels, m_config.overlayLabels);
        setChecked(m_overlayConfidence, m_config.overlayConfidence);
        setChecked(m_overlayIds, m_config.overlayIds);
        setChecked(m_overlayMotion, m_config.overlayMotion);
        SetWindowTextW(m_profileName, m_config.profileName.c_str());
        SetWindowTextW(m_modelPath, m_config.modelPath.empty() ? L"No ONNX model loaded" : m_config.modelPath.c_str());
        m_outputGeneration = m_output.configure(m_config);
        layout();
    }

    void step() {
        const auto started = std::chrono::steady_clock::now();
        if (!m_capture.capture(m_config)) { appendLog(L"Desktop capture failed"); return; }
        if (!m_capture.hasCommittedFrame() || (!m_capture.freshFrame()
            && m_config.captureFps == vaporlock::pipeline::kSourceCaptureRate)) return;
        updateFrameReference(m_config,m_capture,m_crosshairMatcher,m_outputGeneration);
        m_output.observeReference(m_config.frameReference,m_capture.frameIdentity(m_outputGeneration),m_outputGeneration);
        const auto identity = m_capture.frameIdentity(m_outputGeneration);
        if (m_capture.freshFrame() && identity.sourceGeneration != m_trackingSource) {
            m_trackingSource = identity.sourceGeneration;
            m_tracker = IoUTracker{}; m_selector = TargetSelector{};
            m_tracks.clear(); m_selected.reset(); m_lastDetections.clear();
            m_output.observeSource(identity, m_outputGeneration);
        }
        const auto afterCapture = std::chrono::steady_clock::now();
        ++m_frames;
        const auto now = std::chrono::steady_clock::now();
        m_stats.inferenceRan = m_inferenceCadence.evaluate(afterCapture, m_capture.freshFrame(),
            m_config.captureFps, m_config.inferenceFps, m_config.frameSkip, false)
            == vaporlock::InferenceCadence::Decision::Run;
        if (m_stats.inferenceRan) {
            try {
                m_lastDetections = m_detector.detect(m_capture.width(), m_capture.height(), m_capture.bgra(), m_config);
            } catch (const std::exception& exception) {
                stop();
                appendLog(L"Inference failed: " + narrowToWide(exception.what()));
                MessageBoxW(m_hwnd, narrowToWide(exception.what()).c_str(), L"Inference failed", MB_ICONWARNING);
                return;
            }
            const auto afterDetect = std::chrono::steady_clock::now();
            m_tracks = m_tracker.update(m_lastDetections, m_config, m_capture.observedAt());
            m_selected = m_config.frameReference.usable(AimClock::now()) ? m_selector.select(m_tracks, m_capture.width(), m_capture.height(), m_config) : std::optional<Track>{};
            m_stats.detectMs = std::chrono::duration<double, std::milli>(afterDetect - afterCapture).count();
            m_stats.trackMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - afterDetect).count();
        } else {
            m_stats.detectMs = 0.0;
            m_stats.trackMs = 0.0;
        }
        emitMovement();
        const double runtime = std::max(0.001, std::chrono::duration<double>(now - m_started).count());
        m_stats.fps = m_frames / runtime;
        m_stats.captureMs = std::chrono::duration<double, std::milli>(afterCapture - started).count();
        m_stats.detections = static_cast<int>(m_lastDetections.size());
        m_stats.tracks = static_cast<int>(m_tracks.size());
        // Only the image surface changes per frame. Repainting the entire window
        // caused visible flashing of navigation and settings controls.
        if (m_preview.right > m_preview.left && m_preview.bottom > m_preview.top) {
            InvalidateRect(m_hwnd, &m_preview, FALSE);
        }
        RECT client{};
        GetClientRect(m_hwnd, &client);
        const RECT status{220, std::max<LONG>(0, client.bottom - 32), client.right, client.bottom};
        InvalidateRect(m_hwnd, &status, FALSE);
    }

    void emitMovement() {
        if (m_stats.inferenceRan) m_output.publish(m_selected, m_capture.width(), m_capture.height(), m_capture.observedAt(),
            m_outputGeneration, {}, m_capture.frameIdentity(m_outputGeneration), m_config.frameReference);
        m_stats.outputActive = m_output.status().active;
    }

    void loadDefaultProfile() {
        const auto path = std::filesystem::path(executableDirectory()) / L"profiles" / L"default.json";
        if (std::filesystem::exists(path)) loadProfile(path.wstring());
    }
    void loadProfile(const std::wstring& path) {
        const auto source = readFile(path);
        if (source.empty()) { MessageBoxW(m_hwnd, L"This profile could not be read.", L"Profile error", MB_ICONWARNING); return; }
        AppConfig loaded = m_config;
        const auto general = jsonObject(source, L"general");
        const auto model = jsonObject(source, L"model");
        const auto capture = jsonObject(source, L"capture");
        const auto tracking = jsonObject(source, L"tracking");
        const auto selection = jsonObject(source, L"selection");
        const auto movement = jsonObject(source, L"movement");
        const auto overlay = jsonObject(source, L"overlay");
        const auto performance = jsonObject(source, L"performance");
        loaded.profileName = jsonString(general, L"profileName", loaded.profileName);
        loaded.modelPath = jsonString(model, L"path", loaded.modelPath);
        loaded.confidence = jsonNumber(model, L"confidenceThreshold", loaded.confidence);
        loaded.iou = jsonNumber(model, L"iouThreshold", loaded.iou);
        loaded.classFilter = jsonString(model, L"classFilter", loaded.classFilter);
        const auto provider = jsonString(model, L"provider", L"cpu");
        loaded.provider = provider == L"cuda" ? InferenceProvider::Cuda : provider == L"dml" ? InferenceProvider::DirectMl
                        : provider == L"trt" ? InferenceProvider::TensorRtRtx : InferenceProvider::Cpu;
        loaded.letterbox = jsonString(model, L"resizeMode", L"letterbox") != L"stretch";
        loaded.requireNativePixels = jsonBool(model, L"requireNativePixels", false);
        loaded.maxDetections = static_cast<int>(jsonNumber(jsonObject(source, L"detection"), L"maxDetections", loaded.maxDetections));
        loaded.captureMonitor = static_cast<int>(jsonNumber(capture, L"monitor", jsonString(capture, L"surface", L"primary") == L"all" ? 0 : 1));
        const auto region = jsonString(capture, L"region", L"");
        if (!region.empty()) {
            std::wstringstream values(region);
            std::wstring value;
            std::array<int*, 4> targets{&loaded.captureRegion.xOffset, &loaded.captureRegion.yOffset, &loaded.captureRegion.width, &loaded.captureRegion.height};
            for (auto* target : targets) if (std::getline(values, value, L',')) *target = _wtoi(value.c_str());
        }
        const double captureRate = jsonNumber(capture, L"fps", loaded.captureFps);
        const double inferenceRate = jsonNumber(performance, L"inferenceFps", loaded.inferenceFps);
        const auto validFrameRate = [](double fps, int minimum) {
            return fps >= minimum && fps <= vaporlock::pipeline::kMaximumFrameRate && std::trunc(fps) == fps;
        };
        if (!validFrameRate(captureRate, 0) || !validFrameRate(inferenceRate == 0 ? 1 : inferenceRate, 1)) {
            MessageBoxW(m_hwnd, L"Capture rate can be zero (source rate) or a positive integer. Inference rate must be positive.", L"Profile error", MB_ICONWARNING);
            return;
        }
        loaded.captureFps = static_cast<int>(captureRate);
        loaded.inferenceFps = inferenceRate == 0 ? 1 : static_cast<int>(inferenceRate);
        loaded.frameSkip = static_cast<int>(jsonNumber(performance, L"frameSkipping", loaded.frameSkip));
        loaded.ortIntraOpThreads = static_cast<int>(jsonNumber(performance, L"ortIntraOpThreads", loaded.ortIntraOpThreads));
        loaded.ortInterOpThreads = static_cast<int>(jsonNumber(performance, L"ortInterOpThreads", loaded.ortInterOpThreads));
        loaded.cudaGraphReplay = jsonBool(performance, L"cudaGraphReplay", loaded.cudaGraphReplay);
        loaded.cudaPreprocess = jsonBool(performance, L"cudaPreprocess", loaded.cudaPreprocess);
        loaded.matchIou = jsonNumber(tracking, L"matchIou", loaded.matchIou);
        loaded.maxMissed = static_cast<int>(jsonNumber(tracking, L"maxLostFrames", loaded.maxMissed));
        loaded.smoothing = jsonNumber(tracking, L"smoothing", loaded.smoothing);
        loaded.predictLost = jsonBool(tracking, L"predictLost", loaded.predictLost);
        loaded.strategy = strategyFromName(jsonString(selection, L"strategy", L"center"));
        loaded.acquisitionRadius = static_cast<int>(jsonNumber(selection, L"acquisitionRadius", loaded.acquisitionRadius));
        loaded.retentionRadius = static_cast<int>(jsonNumber(selection, L"retentionRadius", loaded.retentionRadius));
        loaded.switchingThreshold = jsonNumber(selection, L"switchingHysteresis", loaded.switchingThreshold);
        loaded.movementEnabled = jsonBool(movement, L"enabled", loaded.movementEnabled);
        loaded.movementGain = jsonNumber(movement, L"gain", loaded.movementGain);
        loaded.maxStep = static_cast<int>(jsonNumber(movement, L"maxStep", loaded.maxStep));
        loaded.deadzone = static_cast<int>(jsonNumber(movement, L"deadzone", loaded.deadzone));
        loaded.activationMode = jsonString(movement, L"activationMode", L"hold") == L"toggle" ? 1 : 0;
        const auto key = jsonString(movement, L"activationKey", L"RightMouseButton");
        loaded.activationKey = key == L"LeftShift" ? 1 : key == L"LeftControl" ? 2 : key == L"Space" ? 3 : 0;
        loaded.overlayEnabled = jsonBool(overlay, L"enabled", loaded.overlayEnabled);
        loaded.overlayBoxes = jsonBool(overlay, L"boxes", loaded.overlayBoxes);
        loaded.overlayLabels = jsonBool(overlay, L"labels", loaded.overlayLabels);
        loaded.overlayConfidence = jsonBool(overlay, L"confidence", loaded.overlayConfidence);
        loaded.overlayIds = jsonBool(overlay, L"ids", loaded.overlayIds);
        loaded.overlayMotion = jsonBool(overlay, L"motion", loaded.overlayMotion);
        m_config = loaded;
        if (!m_config.modelPath.empty()) {
            std::wstring error;
            if (!m_detector.loadConfiguredModel(m_config.modelPath, m_config, {m_config.captureRegion.width, m_config.captureRegion.height}, error)) {
                appendLog(L"Profile model was unavailable: " + error);
                m_config.modelPath.clear();
            }
        }
        m_activeProfile = path;
        pushConfig();
        appendLog(L"Profile loaded: " + std::filesystem::path(path).filename().wstring());
    }
    void saveProfile(const std::wstring& path) {
        std::wofstream file(path);
        if (!file) { MessageBoxW(m_hwnd, L"The profile could not be written.", L"Profile error", MB_ICONWARNING); return; }
        static const std::array<const wchar_t*, 4> keys{L"RightMouseButton", L"LeftShift", L"LeftControl", L"Space"};
        file << L"{\n  \"version\": 2,\n"
            << L"  \"general\": { \"profileName\": \"" << jsonEscape(m_config.profileName) << L"\" },\n"
            << L"  \"model\": { \"path\": \"" << jsonEscape(m_config.modelPath) << L"\", \"provider\": \"" << (m_config.provider == InferenceProvider::Cuda ? L"cuda" : m_config.provider == InferenceProvider::DirectMl ? L"dml" : m_config.provider == InferenceProvider::TensorRtRtx ? L"trt" : L"cpu") << L"\", \"resizeMode\": \"" << (m_config.letterbox ? L"letterbox" : L"stretch") << L"\", \"requireNativePixels\": " << (m_config.requireNativePixels ? L"true" : L"false") << L", \"confidenceThreshold\": " << m_config.confidence << L", \"iouThreshold\": " << m_config.iou << L", \"classFilter\": \"" << jsonEscape(m_config.classFilter) << L"\" },\n"
            << L"  \"detection\": { \"maxDetections\": " << m_config.maxDetections << L" },\n"
            << L"  \"capture\": { \"source\": \"desktop\", \"monitor\": " << m_config.captureMonitor << L", \"region\": \"" << m_config.captureRegion.xOffset << L"," << m_config.captureRegion.yOffset << L"," << m_config.captureRegion.width << L"," << m_config.captureRegion.height << L"\", \"fps\": " << m_config.captureFps << L" },\n"
            << L"  \"tracking\": { \"matchIou\": " << m_config.matchIou << L", \"maxLostFrames\": " << m_config.maxMissed << L", \"smoothing\": " << m_config.smoothing << L", \"predictLost\": " << (m_config.predictLost ? L"true" : L"false") << L" },\n"
            << L"  \"selection\": { \"strategy\": \"" << strategyJsonName(m_config.strategy) << L"\", \"acquisitionRadius\": " << m_config.acquisitionRadius << L", \"retentionRadius\": " << m_config.retentionRadius << L", \"switchingHysteresis\": " << m_config.switchingThreshold << L" },\n"
            << L"  \"movement\": { \"enabled\": " << (m_config.movementEnabled ? L"true" : L"false") << L", \"gain\": " << m_config.movementGain << L", \"maxStep\": " << m_config.maxStep << L", \"deadzone\": " << m_config.deadzone << L", \"activationMode\": \"" << (m_config.activationMode ? L"toggle" : L"hold") << L"\", \"activationKey\": \"" << keys[m_config.activationKey] << L"\" },\n"
            << L"  \"overlay\": { \"enabled\": " << (m_config.overlayEnabled ? L"true" : L"false") << L", \"boxes\": " << (m_config.overlayBoxes ? L"true" : L"false") << L", \"labels\": " << (m_config.overlayLabels ? L"true" : L"false") << L", \"confidence\": " << (m_config.overlayConfidence ? L"true" : L"false") << L", \"ids\": " << (m_config.overlayIds ? L"true" : L"false") << L", \"motion\": " << (m_config.overlayMotion ? L"true" : L"false") << L" },\n"
            << L"  \"performance\": { \"inferenceFps\": " << m_config.inferenceFps << L", \"frameSkipping\": " << m_config.frameSkip << L", \"ortIntraOpThreads\": " << m_config.ortIntraOpThreads << L", \"ortInterOpThreads\": " << m_config.ortInterOpThreads << L", \"cudaGraphReplay\": " << (m_config.cudaGraphReplay ? L"true" : L"false") << L", \"cudaPreprocess\": " << (m_config.cudaPreprocess ? L"true" : L"false") << L" }\n}\n";
        m_activeProfile = path;
        appendLog(L"Profile saved: " + std::filesystem::path(path).filename().wstring());
    }
    void resetProfile() {
        stop();
        m_detector.clearModel();
        m_config = AppConfig{};
        m_activeProfile.clear();
        m_tracks.clear();
        m_selected.reset();
        m_lastDetections.clear();
        pushConfig();
        appendLog(L"Settings restored to factory defaults");
    }

    void copyDiagnostics() {
        const std::wstring report = L"Vapor Lock diagnostics\r\nState: " + std::wstring(m_running ? L"Running" : L"Stopped") + L"\r\n" + m_detector.status() + L"\r\nCapture FPS: " + std::to_wstring(static_cast<int>(m_stats.fps)) + L"\r\nCapture: " + std::to_wstring(m_stats.captureMs) + L" ms\r\nInference: " + std::to_wstring(m_stats.detectMs) + L" ms\r\nTracks: " + std::to_wstring(m_stats.tracks) + L"\r\n\r\n" + m_logText;
        if (!OpenClipboard(m_hwnd)) return;
        EmptyClipboard();
        const auto bytes = (report.size() + 1) * sizeof(wchar_t);
        HGLOBAL memory = GlobalAlloc(GMEM_MOVEABLE, bytes);
        if (memory) {
            auto* destination = static_cast<wchar_t*>(GlobalLock(memory));
            memcpy(destination, report.c_str(), bytes);
            GlobalUnlock(memory);
            SetClipboardData(CF_UNICODETEXT, memory);
        }
        CloseClipboard();
        appendLog(L"Diagnostics copied to clipboard");
    }
    void appendLog(const std::wstring& message) {
        const auto now = std::chrono::system_clock::to_time_t(std::chrono::system_clock::now());
        tm local{};
        localtime_s(&local, &now);
        wchar_t timestamp[24]{};
        wcsftime(timestamp, 24, L"%H:%M:%S", &local);
        m_logText += L"[" + std::wstring(timestamp) + L"] " + message + L"\r\n";
        if (m_logText.size() > 24000) m_logText.erase(0, 8000);
        SetWindowTextW(m_log, m_logText.c_str());
        SendMessageW(m_log, EM_SETSEL, m_logText.size(), m_logText.size());
        SendMessageW(m_log, EM_SCROLLCARET, 0, 0);
    }

    LRESULT controlColor(HDC hdc, bool field) {
        SetTextColor(hdc, kText);
        SetBkColor(hdc, field ? kField : kPanel);
        return reinterpret_cast<LRESULT>(field ? m_fieldBrush : m_panelBrush);
    }
    void drawButton(const DRAWITEMSTRUCT* item) {
        if (!item || item->CtlType != ODT_BUTTON) return;
        const int id = item->CtlID;
        const bool selectedNavigation = id >= IdNavLive && id <= IdNavDiagnostics && static_cast<int>(m_page) == id - IdNavLive;
        const bool pressed = (item->itemState & ODS_SELECTED) != 0;
        const bool disabled = (item->itemState & ODS_DISABLED) != 0;
        COLORREF color = selectedNavigation ? RGB(33, 82, 83) : (id == IdRun ? RGB(30, 116, 99) : id == IdStop ? RGB(70, 50, 52) : kPanelRaised);
        if (pressed) color = RGB(43, 61, 82);
        if (disabled) color = RGB(34, 42, 53);
        HBRUSH brush = CreateSolidBrush(color);
        FillRect(item->hDC, &item->rcItem, brush);
        DeleteObject(brush);
        HPEN border = CreatePen(PS_SOLID, 1, selectedNavigation ? kAccent : RGB(55, 71, 91));
        HGDIOBJ old = SelectObject(item->hDC, border);
        Rectangle(item->hDC, item->rcItem.left, item->rcItem.top, item->rcItem.right, item->rcItem.bottom);
        SelectObject(item->hDC, old);
        DeleteObject(border);
        wchar_t caption[128]{};
        GetWindowTextW(item->hwndItem, caption, 128);
        SetBkMode(item->hDC, TRANSPARENT);
        SetTextColor(item->hDC, disabled ? kMuted : kText);
        SelectObject(item->hDC, m_smallFont);
        RECT text = item->rcItem;
        text.left += 12;
        DrawTextW(item->hDC, caption, -1, &text, DT_SINGLELINE | DT_VCENTER | DT_LEFT);
    }
    void textAt(HDC hdc, int x, int y, const std::wstring& text) {
        TextOutW(hdc, x, y, text.c_str(), static_cast<int>(text.size()));
    }
    void paint() {
        PAINTSTRUCT paintState{};
        HDC hdc = BeginPaint(m_hwnd, &paintState);
        RECT client{};
        GetClientRect(m_hwnd, &client);
        HBRUSH background = CreateSolidBrush(kWindow);
        FillRect(hdc, &client, background);
        DeleteObject(background);
        RECT sidebar{0, 0, 220, client.bottom};
        FillRect(hdc, &sidebar, m_sidebarBrush);
        HBRUSH header = CreateSolidBrush(RGB(19, 28, 41));
        RECT top{220, 0, client.right, 78};
        FillRect(hdc, &top, header);
        DeleteObject(header);
        SetBkMode(hdc, TRANSPARENT);
        SelectObject(hdc, m_titleFont);
        SetTextColor(hdc, kText);
        textAt(hdc, 18, 24, L"VAPOR LOCK");
        SelectObject(hdc, m_smallFont);
        SetTextColor(hdc, kMuted);
        textAt(hdc, 18, 60, L"Vision tracking workspace");
        SelectObject(hdc, m_titleFont);
        SetTextColor(hdc, kText);
        textAt(hdc, m_content.left, m_content.top, m_heading);
        SelectObject(hdc, m_smallFont);
        SetTextColor(hdc, kMuted);
        textAt(hdc, m_content.left, m_content.top + 38, m_subheading);
        drawRunStatus(hdc, client);
        if (m_page != Page::Live && m_page != Page::Diagnostics) drawSettings(hdc);
        if (m_preview.right > m_preview.left) drawPreview(hdc);
        drawStatusBar(hdc, client);
        EndPaint(m_hwnd, &paintState);
    }
    void drawRunStatus(HDC hdc, const RECT& client) {
        const std::wstring status = m_running ? L"CAPTURING" : L"READY";
        SetTextColor(hdc, m_running ? kAccent : kWarm);
        SelectObject(hdc, m_smallFont);
        textAt(hdc, client.right - 300, 20, status);
        SetTextColor(hdc, kMuted);
        const std::wstring model = m_config.modelPath.empty() ? L"Test signal" : std::filesystem::path(m_config.modelPath).filename().wstring();
        textAt(hdc, client.right - 300, 42, model);
    }
    void drawSettings(HDC hdc) {
        FillRect(hdc, &m_settingsPanel, m_panelBrush);
        HPEN border = CreatePen(PS_SOLID, 1, RGB(49, 65, 84));
        HGDIOBJ old = SelectObject(hdc, border);
        Rectangle(hdc, m_settingsPanel.left, m_settingsPanel.top, m_settingsPanel.right, m_settingsPanel.bottom);
        SelectObject(hdc, old);
        DeleteObject(border);
        for (const auto& label : m_labels) {
            SelectObject(hdc, m_font);
            SetTextColor(hdc, kText);
            if (!label.label.empty()) textAt(hdc, m_content.left + 18, label.y, label.label);
            SelectObject(hdc, m_smallFont);
            SetTextColor(hdc, kMuted);
            if (!label.detail.empty()) textAt(hdc, m_content.left + 18, label.y + (label.label.empty() ? 0 : 25), label.detail);
        }
    }
    void drawPreview(HDC hdc) {
        HBRUSH panel = CreateSolidBrush(RGB(8, 13, 20));
        FillRect(hdc, &m_preview, panel);
        DeleteObject(panel);
        HPEN border = CreatePen(PS_SOLID, 1, RGB(49, 65, 84));
        HGDIOBJ old = SelectObject(hdc, border);
        Rectangle(hdc, m_preview.left, m_preview.top, m_preview.right, m_preview.bottom);
        SelectObject(hdc, old);
        DeleteObject(border);
        if (m_capture.bgra().empty()) {
            SetTextColor(hdc, kMuted);
            SelectObject(hdc, m_font);
            const std::wstring message = L"Start capture to see the live desktop feed";
            DrawTextW(hdc, message.c_str(), -1, &m_preview, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
            return;
        }
        // Only committed pixels may be shown. The GDI DIB can contain an
        // uncommitted recovery probe while detection still owns the old frame.
        BITMAPINFO bitmapInfo{};
        bitmapInfo.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        bitmapInfo.bmiHeader.biWidth = m_capture.width();
        bitmapInfo.bmiHeader.biHeight = -m_capture.height();
        bitmapInfo.bmiHeader.biPlanes = 1;
        bitmapInfo.bmiHeader.biBitCount = 32;
        bitmapInfo.bmiHeader.biCompression = BI_RGB;
        const int availableWidth = m_preview.right - m_preview.left - 16;
        const int availableHeight = m_preview.bottom - m_preview.top - 54;
        const double scale = std::min(availableWidth / static_cast<double>(m_capture.width()), availableHeight / static_cast<double>(m_capture.height()));
        const int drawWidth = static_cast<int>(m_capture.width() * scale);
        const int drawHeight = static_cast<int>(m_capture.height() * scale);
        const int x = m_preview.left + (m_preview.right - m_preview.left - drawWidth) / 2;
        const int y = m_preview.top + 34 + (availableHeight - drawHeight) / 2;
        SetStretchBltMode(hdc, HALFTONE);
        StretchDIBits(hdc, x, y, drawWidth, drawHeight, 0, 0, m_capture.width(), m_capture.height(),
            m_capture.bgra().data(), &bitmapInfo, DIB_RGB_COLORS, SRCCOPY);
        SetBkMode(hdc, TRANSPARENT);
        SelectObject(hdc, m_smallFont);
        SetTextColor(hdc, kMuted);
        textAt(hdc, m_preview.left + 12, m_preview.top + 10, L"LIVE PREVIEW");
        if (m_config.overlayEnabled) drawTracks(hdc, x, y, scale);
    }
    void drawTracks(HDC hdc, int x, int y, double scale) {
        HPEN normal = CreatePen(PS_SOLID, 2, kAccent);
        HPEN selected = CreatePen(PS_SOLID, 3, kWarm);
        for (const auto& track : m_tracks) {
            const int left = x + static_cast<int>(track.detection.box.x * scale);
            const int top = y + static_cast<int>(track.detection.box.y * scale);
            const int right = x + static_cast<int>((track.detection.box.x + track.detection.box.w) * scale);
            const int bottom = y + static_cast<int>((track.detection.box.y + track.detection.box.h) * scale);
            if (m_config.overlayBoxes) {
                HGDIOBJ old = SelectObject(hdc, track.selected ? selected : normal);
                Rectangle(hdc, left, top, right, bottom);
                SelectObject(hdc, old);
            }
            std::wstring label;
            if (m_config.overlayIds) label += L"#" + std::to_wstring(track.id) + L" ";
            if (m_config.overlayLabels) label += track.detection.label;
            if (m_config.overlayConfidence) {
                if (!label.empty()) label += L" ";
                wchar_t score[16]{};
                swprintf_s(score, L"%.0f%%", track.detection.confidence * 100.0);
                label += score;
            }
            if (!label.empty()) { SetTextColor(hdc, kText); textAt(hdc, left + 4, std::max(y, top - 20), label); }
            if (m_config.overlayMotion) {
                const int centerX = left + (right - left) / 2;
                const int centerY = top + (bottom - top) / 2;
                MoveToEx(hdc, centerX, centerY, nullptr);
                LineTo(hdc, centerX + static_cast<int>(track.vx * scale * 3.0), centerY + static_cast<int>(track.vy * scale * 3.0));
            }
        }
        DeleteObject(normal);
        DeleteObject(selected);
    }
    void drawStatusBar(HDC hdc, const RECT& client) {
        HBRUSH bar = CreateSolidBrush(RGB(19, 28, 41));
        RECT status{220, client.bottom - 32, client.right, client.bottom};
        FillRect(hdc, &status, bar);
        DeleteObject(bar);
        SelectObject(hdc, m_smallFont);
        SetTextColor(hdc, kMuted);
        const std::wstring value = L"Capture " + std::to_wstring(static_cast<int>(m_stats.fps)) + L" FPS   |   Capture " + std::to_wstring(static_cast<int>(m_stats.captureMs)) + L" ms   |   Inference " + std::to_wstring(static_cast<int>(m_stats.detectMs)) + L" ms   |   Tracks " + std::to_wstring(m_stats.tracks) + L"   |   Output " + (m_stats.outputActive ? L"active" : L"idle");
        textAt(hdc, 238, client.bottom - 23, value);
    }
    void destroyResources() {
        if (m_font) DeleteObject(m_font);
        if (m_smallFont) DeleteObject(m_smallFont);
        if (m_titleFont) DeleteObject(m_titleFont);
        if (m_panelBrush) DeleteObject(m_panelBrush);
        if (m_fieldBrush) DeleteObject(m_fieldBrush);
        if (m_sidebarBrush) DeleteObject(m_sidebarBrush);
    }

    HINSTANCE m_instance = nullptr;
    HWND m_hwnd = nullptr;
    HFONT m_font = nullptr, m_smallFont = nullptr, m_titleFont = nullptr;
    HBRUSH m_panelBrush = nullptr, m_fieldBrush = nullptr, m_sidebarBrush = nullptr;
    HWND m_run = nullptr, m_stop = nullptr, m_modelPath = nullptr, m_browseModel = nullptr, m_unloadModel = nullptr, m_confidence = nullptr, m_nmsIou = nullptr, m_classFilter = nullptr, m_captureSource = nullptr, m_captureFps = nullptr, m_inferenceFps = nullptr, m_frameSkip = nullptr, m_trackIou = nullptr, m_smoothing = nullptr, m_maxMissed = nullptr, m_predictLost = nullptr, m_strategy = nullptr, m_acquireRadius = nullptr, m_retainRadius = nullptr, m_switching = nullptr, m_movement = nullptr, m_activationMode = nullptr, m_activationKey = nullptr, m_gain = nullptr, m_maxStep = nullptr, m_deadzone = nullptr, m_overlay = nullptr, m_overlayBoxes = nullptr, m_overlayLabels = nullptr, m_overlayConfidence = nullptr, m_overlayIds = nullptr, m_overlayMotion = nullptr, m_profileName = nullptr, m_loadProfile = nullptr, m_saveProfile = nullptr, m_resetProfile = nullptr, m_clearLog = nullptr, m_copyDiagnostics = nullptr, m_log = nullptr;
    std::array<HWND, 9> m_nav{};
    Page m_page = Page::Live;
    RECT m_content{}, m_settingsPanel{}, m_preview{};
    std::wstring m_heading = L"Live monitoring", m_subheading, m_logText, m_activeProfile;
    std::vector<LabelRow> m_labels;
    AppConfig m_config;
    DesktopCapture m_capture;
    vaporlock::crosshair::Matcher m_crosshairMatcher;
    OnnxDetector m_detector;
    IoUTracker m_tracker;
    std::uint64_t m_trackingSource = 0;
    TargetSelector m_selector;
    std::vector<Detection> m_lastDetections;
    std::vector<Track> m_tracks;
    std::optional<Track> m_selected;
    RuntimeStats m_stats;
    bool m_running = false;
    AimOutputScheduler m_output{[](const AimReport& report, const AimInputs& input, const AppConfig& settings, AimOutputStatus& status) {
        return submitWindowsAim(report,input,settings,status);
    }};
    std::uint64_t m_outputGeneration = 0;
    long long m_frames = 0;
    vaporlock::InferenceCadence m_inferenceCadence;
    AimTime m_nextFrame{};
    std::chrono::steady_clock::time_point m_started = std::chrono::steady_clock::now();
};

} // namespace

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int show) {
    SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE);
    SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_APPLICATION_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS);
    SetDllDirectoryW(L"");
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (argv) {
        const bool headless = std::any_of(argv, argv + argc, [](const wchar_t* argument) { return wcscmp(argument, L"--headless") == 0; });
        if (headless) {
            const int result = runHeadless(argc, argv);
            LocalFree(argv);
            return result;
        }
        LocalFree(argv);
    }
    MainWindow window;
    return window.run(instance, show);
}
