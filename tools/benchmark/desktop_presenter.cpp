// A non-activating window supplied by the benchmark owns this flip-model swapchain.
// Immutable photographs are uploaded once, so presentation does not time CPU copies.
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_5.h>
#include <wrl/client.h>
#include <array>
#include <vector>
#include <cstdint>
using Microsoft::WRL::ComPtr;

namespace {
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<IDXGISwapChain1> swap;
    ComPtr<ID3D11Texture2D> back;
    std::vector<ComPtr<ID3D11Texture2D>> images;
    UINT size;
    UINT presentFlags;
}
#define CHECK(call) do { auto resultChecked=(call); if(FAILED(resultChecked)) return resultChecked; } while(false)

extern "C" __declspec(dllexport) HRESULT setup(HWND window, UINT extent, BOOL highRate) {
    size=extent;
    ComPtr<IDXGIFactory2> factory;
    CHECK(CreateDXGIFactory1(IID_PPV_ARGS(&factory)));
    ComPtr<IDXGIAdapter1> adapter;
    bool match=false;
    for (UINT i=0; !match; ++i) {
        adapter.Reset();
        CHECK(factory->EnumAdapters1(i, &adapter));
        for (UINT j=0; ;++j) {
            ComPtr<IDXGIOutput> output;
            const HRESULT result=adapter->EnumOutputs(j, &output);
            if (result==DXGI_ERROR_NOT_FOUND) break;
            CHECK(result);
            DXGI_OUTPUT_DESC desc{};
            CHECK(output->GetDesc(&desc));
            if (desc.AttachedToDesktop && !desc.DesktopCoordinates.left && !desc.DesktopCoordinates.top) {
                match=true;
                break;
            }
        }
    }
    CHECK(D3D11CreateDevice(adapter.Get(),D3D_DRIVER_TYPE_UNKNOWN,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,
        nullptr,0,D3D11_SDK_VERSION,&device,nullptr,&context));
    DXGI_SWAP_CHAIN_DESC1 desc{};
    desc.Width=size; desc.Height=size; desc.Format=DXGI_FORMAT_B8G8R8A8_UNORM;
    desc.SampleDesc.Count=1; desc.BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT;
    desc.BufferCount=2; desc.SwapEffect=DXGI_SWAP_EFFECT_FLIP_DISCARD; desc.Scaling=DXGI_SCALING_NONE;
    desc.AlphaMode=DXGI_ALPHA_MODE_IGNORE;
    presentFlags=0;
    if (highRate) {
        ComPtr<IDXGIFactory5> factory5;
        BOOL tearing=FALSE;
        if (SUCCEEDED(factory.As(&factory5)) && SUCCEEDED(factory5->CheckFeatureSupport(DXGI_FEATURE_PRESENT_ALLOW_TEARING,&tearing,sizeof(tearing))) && tearing) {
            desc.Flags=DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING;
            presentFlags=DXGI_PRESENT_ALLOW_TEARING;
        }
    }
    CHECK(factory->CreateSwapChainForHwnd(device.Get(),window,&desc,nullptr,nullptr,&swap));
    ComPtr<IDXGIDevice1> dx;
    CHECK(device.As(&dx));
    CHECK(dx->SetMaximumFrameLatency(highRate ? 3 : 1));
    CHECK(swap->GetBuffer(0,IID_PPV_ARGS(&back)));
    return S_OK;
}

extern "C" __declspec(dllexport) HRESULT upload(const void* pixels) {
    if(!device || !pixels) return E_INVALIDARG;
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width=size; desc.Height=size; desc.MipLevels=1; desc.ArraySize=1;
    desc.Format=DXGI_FORMAT_B8G8R8A8_UNORM; desc.SampleDesc.Count=1; desc.Usage=D3D11_USAGE_IMMUTABLE;
    desc.BindFlags=D3D11_BIND_SHADER_RESOURCE;
    D3D11_SUBRESOURCE_DATA data{};
    data.pSysMem=pixels; data.SysMemPitch=size*4;
    ComPtr<ID3D11Texture2D> texture;
    CHECK(device->CreateTexture2D(&desc,&data,&texture));
    images.push_back(std::move(texture));
    return S_OK;
}

extern "C" __declspec(dllexport) HRESULT publish(UINT index, UINT id, LARGE_INTEGER* submitTicks) {
    if(!swap || !submitTicks || index>=images.size() || id>0xffffff) return E_INVALIDARG;
    context->CopyResource(back.Get(),images[index].Get());
    const std::array<UINT,4> tag{0xffeadc51,0xff000000|id,0xff000000|(id^0xffffff),0xff461c8a};
    const D3D11_BOX region{8,8,0,12,9,1};
    context->UpdateSubresource(back.Get(),0,&region,tag.data(),16,0);
    QueryPerformanceCounter(submitTicks);
    return swap->Present(0,presentFlags);
}

extern "C" __declspec(dllexport) void close_presenter() {
    if (context) { context->ClearState(); context->Flush(); }
    images.clear();
    back.Reset(); swap.Reset(); context.Reset(); device.Reset();
}
