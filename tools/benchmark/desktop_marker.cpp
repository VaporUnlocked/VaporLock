// Independent clock and frame-ID check for the desktop capture latency benchmark.
// Only four pixels inside the benchmark patch are read; no screen frames are saved.
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <wrl/client.h>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>

using Microsoft::WRL::ComPtr;

static void check(HRESULT hr, const char* stage) {
    if (FAILED(hr)) {
        char msg[128]{};
        std::snprintf(msg, sizeof(msg), "%s (HRESULT 0x%08lx)", stage, static_cast<unsigned long>(hr));
        throw std::runtime_error(msg);
    }
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 4) return 2; // path to CSV, stop file, square patch width
    try {
        const int size = std::stoi(argv[3]);
        ComPtr<IDXGIFactory1> factory;
        check(CreateDXGIFactory1(IID_PPV_ARGS(&factory)), "create DXGI factory");
        ComPtr<IDXGIAdapter1> adapter;
        ComPtr<IDXGIOutput> screen;
        DXGI_OUTPUT_DESC output{};
        for (UINT i=0; !screen; ++i) {
            adapter.Reset();
            check(factory->EnumAdapters1(i, &adapter), "primary display not found");
            for (UINT j=0; ; ++j) {
                ComPtr<IDXGIOutput> candidate;
                HRESULT hr = adapter->EnumOutputs(j, &candidate);
                if (hr == DXGI_ERROR_NOT_FOUND) break;
                check(hr, "enumerate output");
                check(candidate->GetDesc(&output), "output descriptor");
                if (output.AttachedToDesktop && output.DesktopCoordinates.left == 0 && output.DesktopCoordinates.top == 0) {
                    screen = candidate;
                    break;
                }
            }
        }
        if (output.Rotation != DXGI_MODE_ROTATION_IDENTITY || size > output.DesktopCoordinates.right || size > output.DesktopCoordinates.bottom)
            throw std::runtime_error("benchmark requires a primary display with unrotated duplication pixels and a fitting crop");
        ComPtr<ID3D11Device> device;
        ComPtr<ID3D11DeviceContext> context;
        check(D3D11CreateDevice(adapter.Get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                nullptr, 0, D3D11_SDK_VERSION, &device, nullptr, &context), "create D3D11 device");
        ComPtr<IDXGIOutput1> output1;
        check(screen.As(&output1), "obtain DXGI output");
        ComPtr<IDXGIOutputDuplication> duplication;
        check(output1->DuplicateOutput(device.Get(), &duplication), "duplicate benchmark display");
        D3D11_TEXTURE2D_DESC desc{};
        desc.Width=4; desc.Height=1; desc.MipLevels=1; desc.ArraySize=1;
        desc.Format=DXGI_FORMAT_B8G8R8A8_UNORM; desc.SampleDesc.Count=1;
        desc.Usage=D3D11_USAGE_STAGING; desc.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
        ComPtr<ID3D11Texture2D> readback;
        check(device->CreateTexture2D(&desc, nullptr, &readback), "create 4-pixel verification buffer");
        const UINT x=(output.DesktopCoordinates.right-size)/2+8, y=(output.DesktopCoordinates.bottom-size)/2+8;
        const D3D11_BOX box{x,y,0,x+4,y+1,1};
        LARGE_INTEGER freq;
        QueryPerformanceFrequency(&freq);
        std::ofstream out{std::filesystem::path(argv[1])};
        out << "present_ticks,qpc_frequency,source_id,dxgi_accumulated\n" << std::flush;
        if (!out) throw std::runtime_error("open marker log");
        while (!std::filesystem::exists(argv[2])) {
            DXGI_OUTDUPL_FRAME_INFO info{};
            ComPtr<IDXGIResource> frame;
            HRESULT hr=duplication->AcquireNextFrame(100, &info, &frame);
            if (hr==DXGI_ERROR_WAIT_TIMEOUT) continue;
            check(hr, "acquire desktop frame");
            if (info.LastPresentTime.QuadPart) {
                ComPtr<ID3D11Texture2D> tex;
                check(frame.As(&tex), "access captured texture");
                context->CopySubresourceRegion(readback.Get(),0,0,0,0,tex.Get(),0,&box);
                D3D11_MAPPED_SUBRESOURCE mapped{};
                check(context->Map(readback.Get(),0,D3D11_MAP_READ,0,&mapped), "read benchmark ID");
                const auto* pixels=static_cast<const std::uint32_t*>(mapped.pData);
                const UINT id=pixels[1]&0xffffff;
                const bool valid=(pixels[0]&0xffffff)==0xeadc51 && (pixels[2]&0xffffff)==(id^0xffffff)
                    && (pixels[3]&0xffffff)==0x461c8a;
                context->Unmap(readback.Get(),0);
                check(duplication->ReleaseFrame(), "release desktop frame");
                if (valid) out << info.LastPresentTime.QuadPart << ',' << freq.QuadPart << ',' << id << ',' << info.AccumulatedFrames << '\n';
            } else check(duplication->ReleaseFrame(), "release cursor update");
        }
        out.close();
        if (!out) throw std::runtime_error("write marker log");
    } catch (const std::exception& e) {
        std::fprintf(stderr, "%s\n", e.what());
        return 1;
    }
    return 0;
}
