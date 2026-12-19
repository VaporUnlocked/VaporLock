#include "app/DmlTextureInput.h"
#include "app/DmlAdapter.h"
#include "app/InferenceRuntime.h"
#include <iostream>

using Microsoft::WRL::ComPtr;
using namespace vaporlock::inference;

// ONNX opset 17 fixture: y = Add(x, x), FP32 [1, 3, height, width].
static constexpr unsigned char model[] = {
    8,8,58,85,10,14,10,1,120,10,1,120,18,1,121,34,3,65,100,100,18,5,116,119,
    105,99,101,90,29,10,1,120,18,24,10,22,8,1,18,18,10,2,8,1,10,2,8,3,10,
    3,18,1,104,10,3,18,1,119,98,29,10,1,121,18,24,10,22,8,1,18,18,10,2,
    8,1,10,2,8,3,10,3,18,1,104,10,3,18,1,119,66,4,10,0,16,17
};
static void require(bool ok, const char* reason) { if (!ok) throw std::runtime_error(reason); }

int main() try {
    DmlAdapter adapter{};
    try { adapter = chooseDmlAdapter(); }
    catch (const std::runtime_error& e) {
        if (std::string(e.what()) == "No hardware adapter supports DirectML's DirectX 12 requirement.") {
            std::cout << "Skipped: no hardware D3D12 adapter.\n";
            return 77;
        }
        throw;
    }
    ComPtr<IDXGIFactory4> factory;
    ComPtr<IDXGIAdapter> dxgi;
    require(SUCCEEDED(CreateDXGIFactory1(IID_PPV_ARGS(&factory))) &&
            SUCCEEDED(factory->EnumAdapterByLuid(adapter.luid, IID_PPV_ARGS(&dxgi))), "Adapter enumeration");
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    require(SUCCEEDED(D3D11CreateDevice(dxgi.Get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            nullptr, 0, D3D11_SDK_VERSION, &device, nullptr, &context)), "Capture device creation");
    auto env = std::make_unique<Ort::Env>(ORT_LOGGING_LEVEL_WARNING, "TextureInputTest");
    Ort::SessionOptions options;
    options.DisableMemPattern();
    options.SetExecutionMode(ExecutionMode::ORT_SEQUENTIAL);
    const OrtDmlApi* api = nullptr;
    Ort::ThrowOnError(Ort::GetApi().GetExecutionProviderApi("DML", ORT_API_VERSION, reinterpret_cast<const void**>(&api)));
    Ort::ThrowOnError(api->SessionOptionsAppendExecutionProvider_DML(options, adapter.legacyIndex));
    {
        // Retiring a bridge before any session exists must leave the factory queue usable.
        DmlTextureInput probe;
        probe.attach(api, options);
    }
    DmlTextureInput input;
    input.attach(api, options);
    auto session = std::make_unique<Ort::Session>(*env, model, sizeof(model), options);
    input.bindSession(*session);

    constexpr UINT tw = 43, th = 37, w = 31, h = 29;
    Runtime runtime(std::move(env), std::move(session), "x", {"y"}, {1,3,h,w}, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT,
                    nullptr, true);
    D3D11_TEXTURE2D_DESC td{};
    td.Width = tw; td.Height = th; td.ArraySize = td.MipLevels = td.SampleDesc.Count = 1;
    td.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    ComPtr<ID3D11Texture2D> texture;
    require(SUCCEEDED(device->CreateTexture2D(&td, nullptr, &texture)), "Capture texture creation");
    std::array<BYTE,tw*th*4> bytes{};
    for (UINT frame = 0; frame < 16; ++frame) {
        for (UINT i = 0; i < bytes.size(); ++i) bytes[i] = static_cast<BYTE>(i * 37 + frame * 17 + i / 4);
        context->UpdateSubresource(texture.Get(), 0, nullptr, bytes.data(), tw*4, 0);
        const UINT x0 = frame % (tw-w), y0 = frame % (th-h);
        const D3D11_BOX crop{x0, y0, 0, x0+w, y0+h, 1};
        const auto& result = runtime.runGpuInput(input.prepare(texture.Get(), crop));
        const auto* values = result.front().GetTensorData<float>();
        for (UINT y=0; y<h; ++y) for (UINT x=0; x<w; ++x) for (UINT c=0; c<3; ++c) {
            const auto expected = 2*(static_cast<float>(bytes[4*((y+y0)*tw+x+x0)+2-c])/255.0f);
            const auto actual = values[(c*h+y)*w+x];
            if (actual != expected) {
                std::cerr << "frame=" << frame << " x=" << x << " y=" << y << " c=" << c
                          << " actual=" << std::hexfloat << actual << " expected=" << expected << '\n';
                throw std::runtime_error("GPU input differs from native CPU pixel conversion");
            }
        }
    }
    require(runtime.preparedFloats().capacity() == 0, "GPU capture allocated an unused CPU image tensor");
    bool rejected = false;
    try { input.prepare(texture.Get(), {0,0,0,tw+1,th,1}); } catch (const std::runtime_error&) { rejected = true; }
    require(rejected, "Out-of-range crop accepted");
    ComPtr<ID3D11Device> other;
    if (SUCCEEDED(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_WARP, nullptr, 0, nullptr, 0,
                                    D3D11_SDK_VERSION, &other, nullptr, nullptr))) {
        ComPtr<ID3D11Texture2D> foreign;
        require(SUCCEEDED(other->CreateTexture2D(&td, nullptr, &foreign)), "Software device texture creation");
        rejected = false;
        try { input.prepare(foreign.Get(), {0,0,0,w,h,1}); }
        catch (const std::runtime_error& e) {
            rejected = std::string(e.what()).find("different graphics adapters") != std::string::npos;
        }
        require(rejected, "Mismatched capture adapter accepted");
    }
    std::fill(runtime.floats().begin(), runtime.floats().end(), 0.25f);
    require(runtime.run()[0].GetTensorData<float>()[0] == 0.5f, "CPU input failed after GPU runs");
    const auto* cpuStorage = runtime.preparedFloats().data();
    const auto& gpuAgain = runtime.runGpuInput(input.prepare(texture.Get(), {0,0,0,w,h,1}));
    require(gpuAgain[0].GetTensorData<float>()[0] == 2*(static_cast<float>(bytes[2])/255.0f),
            "GPU input failed after CPU fallback");
    require(runtime.preparedFloats().data() == cpuStorage && runtime.run()[0].GetTensorData<float>()[0] == 0.5f,
            "Changing back to GPU capture invalidated the prepared CPU tensor");
    std::cout << "16 dynamic crop frames matched exactly on all RGB channels; CPU input restored.\n";
    return 0;
} catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
