#include "WindowCapture.h"
#include "DesktopTextureFrame.h"

#include <d3d11.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>

namespace vaporlock::video {
namespace {
using namespace winrt::Windows::Graphics;
using namespace winrt::Windows::Graphics::Capture;
using namespace winrt::Windows::Graphics::DirectX;
using winrt::Windows::Foundation::TimeSpan;

// The property is absent on older Windows versions and in older SDK projections.
template <class Session>
std::optional<TimeSpan> readMinimumInterval(const Session& session) {
    if constexpr (requires { session.MinUpdateInterval(); }) {
        try { return session.MinUpdateInterval(); } catch (const winrt::hresult_error&) {}
    }
    return std::nullopt;
}

bool ownsWindow(HWND window, DWORD pid) {
    DWORD owner = 0;
    return IsWindow(window) && GetWindowThreadProcessId(window, &owner) && owner == pid;
}

Clock::time_point observationTime(Direct3D11CaptureFrame const& frame) {
    LARGE_INTEGER frequency{}, count{};
    const auto now = Clock::now();
    if (!QueryPerformanceCounter(&count) || !QueryPerformanceFrequency(&frequency)) return now;
    const auto ticks = frame.SystemRelativeTime().count();
    const double age = static_cast<double>(count.QuadPart) / frequency.QuadPart - ticks / 10000000.0;
    return age > 0.0 ? now - std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(age)) : now;
}
}

struct WindowInput::State {
    struct FrameSignal {
        HANDLE event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
        ~FrameSignal() { if (event) CloseHandle(event); }
    };
    std::shared_ptr<FrameSignal> signal = std::make_shared<FrameSignal>();
    Direct3D11CaptureFramePool::FrameArrived_revoker frameArrived;
    HWND window = nullptr;
    DWORD pid = 0;
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<ID3D11Texture2D> staging;
    capture::CaptureTexturePools textures;
    int stagingWidth = 0, stagingHeight = 0;
    Direct3D11::IDirect3DDevice compositor{nullptr};
    GraphicsCaptureItem item{nullptr};
    Direct3D11CaptureFramePool pool{nullptr};
    GraphicsCaptureSession session{nullptr};
    int captureFps = 0;
    std::optional<TimeSpan> defaultInterval, activeInterval;
    WindowCaptureTiming timing;
    std::uint64_t discardedFrames = 0;
    GraphicsCaptureItem::Closed_revoker closedEvent;
    std::shared_ptr<std::atomic<bool>> closed = std::make_shared<std::atomic<bool>>(false);
    SizeInt32 size{};

    template <class Session>
    void applyCaptureRate(const Session& captureSession) {
        if constexpr (requires { captureSession.MinUpdateInterval(TimeSpan{}); }) {
            if (!defaultInterval) return;
            // VaporLock already paces the consumer. Remove Windows' extra producer
            // ceiling for source/high rates, and restore its default for lower caps.
            const bool needsFasterUpdates = captureFps == pipeline::kSourceCaptureRate
                || std::chrono::duration<double>(1.0 / captureFps) < *defaultInterval;
            const auto requested = needsFasterUpdates ? TimeSpan::zero() : *defaultInterval;
            if (activeInterval == requested) return;
            try { captureSession.MinUpdateInterval(requested); } catch (const winrt::hresult_error&) {}
            // A host can clamp or reject the request. Report its actual setting.
            activeInterval = readMinimumInterval(captureSession);
        }
    }

    void startSession() {
        frameArrived.revoke();
        pool = Direct3D11CaptureFramePool::CreateFreeThreaded(compositor,
            DirectXPixelFormat::B8G8R8A8UIntNormalized, 2, size);
        if (signal->event) {
            frameArrived = pool.FrameArrived(winrt::auto_revoke, [signal = signal](auto&&, auto&&) {
                SetEvent(signal->event);
            });
        }
        session = pool.CreateCaptureSession(item);
        try { session.IsCursorCaptureEnabled(false); } catch (const winrt::hresult_error&) {}
        defaultInterval = activeInterval = readMinimumInterval(session);
        applyCaptureRate(session);
        session.StartCapture();
    }

    ~State() {
        closedEvent.revoke();
        frameArrived.revoke();
        try {
            if (session) session.Close();
            if (pool) pool.Close();
        } catch (const winrt::hresult_error&) {}
    }
};

WindowInput::WindowInput() = default;
WindowInput::~WindowInput() = default;

bool WindowInput::open(HWND window, DWORD pid, int captureFps) {
    state_.reset();
    try {
        if (!ownsWindow(window, pid) || !GraphicsCaptureSession::IsSupported()) return false;
        auto state = std::make_unique<State>();
        state->window = window;
        state->pid = pid;
        state->captureFps = captureFps;
        winrt::check_hresult(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0, D3D11_SDK_VERSION,
            state->device.GetAddressOf(), nullptr, state->context.GetAddressOf()));
        ComPtr<IDXGIDevice> dxgi;
        winrt::check_hresult(state->device.As(&dxgi));
        winrt::com_ptr<IInspectable> inspectable;
        winrt::check_hresult(CreateDirect3D11DeviceFromDXGIDevice(dxgi.Get(), inspectable.put()));
        state->compositor = inspectable.as<Direct3D11::IDirect3DDevice>();
        const auto interop = winrt::get_activation_factory<GraphicsCaptureItem, IGraphicsCaptureItemInterop>();
        winrt::check_hresult(interop->CreateForWindow(window, winrt::guid_of<GraphicsCaptureItem>(),
                                                     winrt::put_abi(state->item)));
        state->size = state->item.Size();
        if (!ownsWindow(window, pid) || !validDimensions(state->size.Width, state->size.Height)) return false;
        state->closedEvent = state->item.Closed(winrt::auto_revoke,
            [closed = state->closed, signal = state->signal](auto&&, auto&&) {
                closed->store(true);
                if (signal->event) SetEvent(signal->event);
            });
        state->startSession();
        state_ = std::move(state);
        return true;
    } catch (const winrt::hresult_error&) {
        return false;
    }
}

std::pair<int, int> WindowInput::sourceSize() const noexcept {
    if (!state_) return {};
    return {state_->size.Width, state_->size.Height};
}

HANDLE WindowInput::frameReadyEvent() const noexcept {
    return state_ ? state_->signal->event : nullptr;
}

bool WindowInput::isClosed() const noexcept {
    return !state_ || state_->closed->load();
}

std::optional<double> WindowInput::minimumUpdateIntervalMs() const noexcept {
    if (!state_ || !state_->activeInterval) return std::nullopt;
    return std::chrono::duration<double, std::milli>(*state_->activeInterval).count();
}

WindowCaptureTiming WindowInput::lastTiming() const noexcept {
    return state_ ? state_->timing : WindowCaptureTiming{};
}

std::uint64_t WindowInput::discardedFrames() const noexcept {
    return state_ ? state_->discardedFrames : 0;
}

Input::Result WindowInput::poll(Crop crop, int captureFps, Frame& output,
                                std::shared_ptr<capture::TextureFrame>* gpuFrame, bool shareModelTexture) {
    using Result = Input::Result;
    if (!state_) return Result::Failed;
    auto& state = *state_;
    state.timing = {};
    if (state.closed->load() || !ownsWindow(state.window, state.pid)) return Result::Finished;
    try {
        if (captureFps != state.captureFps) {
            state.captureFps = captureFps;
            state.applyCaptureRate(state.session);
        }
        const auto dequeueStarted = Clock::now();
        Direct3D11CaptureFrame frame{nullptr};
        for (int index = 0; index < 2; ++index) {
            auto next = state.pool.TryGetNextFrame();
            if (!next) break;
            if (frame) {
                frame.Close();
                ++state.discardedFrames;
            }
            frame = std::move(next);
        }
        if (!frame) return Result::Pending;
        struct CloseFrame {
            Direct3D11CaptureFrame& frame;
            ~CloseFrame() {
                try { if (frame) frame.Close(); } catch (const winrt::hresult_error&) {}
            }
        } closeFrame{frame};
        if (IsIconic(state.window)) return Result::Pending;
        const auto size = frame.ContentSize();
        if (!validDimensions(size.Width, size.Height)) return Result::Failed;
        if (size.Width != state.size.Width || size.Height != state.size.Height) {
            frame.Close();
            frame = nullptr;
            state.staging.Reset();
            // Restarting the session requests the first frame at the new size,
            // including when the window's contents stop changing after resize.
            state.session.Close();
            state.size = size;
            state.startSession();
            return Result::Pending;
        }
        const auto access = frame.Surface().as<::Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess>();
        ComPtr<ID3D11Texture2D> source;
        winrt::check_hresult(access->GetInterface(IID_PPV_ARGS(source.GetAddressOf())));
        D3D11_TEXTURE2D_DESC description{};
        source->GetDesc(&description);
        if (description.Width < static_cast<UINT>(size.Width) || description.Height < static_cast<UINT>(size.Height))
            return Result::Pending;
        state.timing.dequeueMs = std::chrono::duration<double, std::milli>(Clock::now() - dequeueStarted).count();
        const auto region = cropRect(size.Width, size.Height, crop);
        output.observed = observationTime(frame);
        const bool sampleRequested = crop.sampleRequest.due(output.observed);
        const auto sample = sampleRequested ? collection::sampleCrop(size.Width, size.Height, region, crop.sampleRequest.size) : CropRect{};
        const auto readback = collection::enclosingCrop(region, sample);
        const D3D11_BOX box{
            static_cast<UINT>(readback.left), static_cast<UINT>(readback.top), 0,
            static_cast<UINT>(readback.left + readback.width), static_cast<UINT>(readback.top + readback.height), 1
        };
        if (gpuFrame && description.Format == DXGI_FORMAT_B8G8R8A8_UNORM) {
            // Take ownership of the crop before releasing Windows' pooled surface.
            *gpuFrame = state.textures.snapshot(state.device.Get(), state.context.Get(), source.Get(), region,
                                                sample, sampleRequested, output.sample, true, shareModelTexture);
            if (*gpuFrame) {
                output.width = region.width;
                output.height = region.height;
                output.left = region.left;
                output.top = region.top;
                output.sourceWidth = size.Width;
                output.sourceHeight = size.Height;
                output.bgra.clear();
                return Result::Ready;
            }
        }
        const bool needsStaging = crop.sampleRequest.size.custom()
            ? state.stagingWidth < readback.width || state.stagingHeight < readback.height
            : state.stagingWidth != readback.width || state.stagingHeight != readback.height;
        if (!state.staging || needsStaging) {
            state.staging.Reset();
            description.Width = readback.width;
            description.Height = readback.height;
            description.Usage = D3D11_USAGE_STAGING;
            description.BindFlags = 0;
            description.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
            description.MiscFlags = 0;
            winrt::check_hresult(state.device->CreateTexture2D(&description, nullptr, state.staging.GetAddressOf()));
            state.stagingWidth = readback.width;
            state.stagingHeight = readback.height;
        }
        const auto readbackStarted = Clock::now();
        state.context->CopySubresourceRegion(state.staging.Get(), 0, 0, 0, 0, source.Get(), 0, &box);
        D3D11_MAPPED_SUBRESOURCE mapping{};
        winrt::check_hresult(state.context->Map(state.staging.Get(), 0, D3D11_MAP_READ, 0, &mapping));
        const auto mapped = Clock::now();
        state.timing.readbackMs = std::chrono::duration<double, std::milli>(mapped - readbackStarted).count();
        struct Unmap {
            State& state;
            ~Unmap() { state.context->Unmap(state.staging.Get(), 0); }
        } unmap{state};
        copyCroppedBgra(static_cast<const BYTE*>(mapping.pData), static_cast<LONG>(mapping.RowPitch),
                        readback, region, sample, sampleRequested, output);
        state.timing.cpuCopyMs = std::chrono::duration<double, std::milli>(Clock::now() - mapped).count();
        output.sourceWidth = size.Width;
        output.sourceHeight = size.Height;
        return Result::Ready;
    } catch (const winrt::hresult_error&) {
        return state.closed->load() || !ownsWindow(state.window, state.pid) ? Result::Finished : Result::Failed;
    }
}

}
