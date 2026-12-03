#include "app/TrtTextureInput.h"
#include "app/BgraTensorCopy.h"
#include <cstdio>
#include <vector>

using Microsoft::WRL::ComPtr;

int main() {
    ComPtr<IDXGIFactory1> factory;
    if (FAILED(CreateDXGIFactory1(IID_PPV_ARGS(factory.GetAddressOf())))) return 1;
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    int cudaDevice = -1;
    for (UINT i = 0; ; ++i) {
        ComPtr<IDXGIAdapter1> adapter;
        const HRESULT found = factory->EnumAdapters1(i, adapter.GetAddressOf());
        if (found == DXGI_ERROR_NOT_FOUND) break;
        if (FAILED(found)) return 1;
        if (cudaD3D11GetDevice(&cudaDevice, adapter.Get()) != cudaSuccess) {
            cudaGetLastError();
            continue;
        }
        if (SUCCEEDED(D3D11CreateDevice(adapter.Get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, 0,
                                       nullptr, 0, D3D11_SDK_VERSION, device.GetAddressOf(),
                                       nullptr, context.GetAddressOf()))) break;
    }
    if (!device) {
        std::puts("No D3D11 CUDA adapter available");
        return 77;
    }
    constexpr UINT sourceWidth = 40, sourceHeight = 13;
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = sourceWidth;
    desc.Height = sourceHeight;
    desc.MipLevels = desc.ArraySize = desc.SampleDesc.Count = 1;
    desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    desc.Usage = D3D11_USAGE_DEFAULT;
    ComPtr<ID3D11Texture2D> source;
    if (FAILED(device->CreateTexture2D(&desc, nullptr, source.GetAddressOf()))) return 1;
    struct TestStream {
        cudaStream_t stream{};
        ~TestStream() { if (stream) cudaStreamDestroy(stream); }
    } inference;
    if (cudaSetDevice(cudaDevice) != cudaSuccess || cudaStreamCreateWithFlags(&inference.stream, cudaStreamNonBlocking) != cudaSuccess)
        return 1;
    vaporlock::cuda::TrtTextureInput input(inference.stream);
    std::wstring error;
    auto check = [&](UINT left, UINT top, UINT width, UINT height, UINT phase) {
        std::vector<std::uint8_t> pixels(sourceWidth * sourceHeight * 4);
        for (UINT y = 0; y < sourceHeight; ++y) {
            for (UINT x = 0; x < sourceWidth; ++x) {
                const auto value = (x - left) + (y - top) * width + phase;
                auto* pixel = pixels.data() + (y * sourceWidth + x) * 4;
                pixel[0] = static_cast<std::uint8_t>(value);
                pixel[1] = static_cast<std::uint8_t>(value * 17 + 31);
                pixel[2] = static_cast<std::uint8_t>(255 - value);
                pixel[3] = static_cast<std::uint8_t>(value ^ 0x5a);
            }
        }
        context->UpdateSubresource(source.Get(), 0, nullptr, pixels.data(), sourceWidth * 4, 0);
        std::vector<std::uint8_t> crop;
        for (UINT y = 0; y < height; ++y) {
            const auto* row = pixels.data() + ((top + y) * sourceWidth + left) * 4;
            crop.insert(crop.end(), row, row + width * 4);
        }
        std::vector<float> reference(width * height * 3), actual(reference.size());
        vaporlock::image::copyBgraToRgb<float>(crop, reference, false);
        if (!input.prepare(source.Get(), left, top, width, height, cudaDevice, error)) {
            std::fwprintf(stderr, L"%ls\n", error.c_str());
            return false;
        }
        if (input.elements() != actual.size()
            || cudaMemcpyAsync(actual.data(), input.data(), actual.size() * sizeof(float), cudaMemcpyDeviceToHost, inference.stream) != cudaSuccess
            || cudaStreamSynchronize(inference.stream) != cudaSuccess) return false;
        if (actual != reference) {
            std::puts("GPU tensor differs from CPU reference");
            return false;
        }
        return true;
    };
    if (!check(3, 2, 32, 8, 0) || !check(5, 1, 32, 8, 29) || !check(33, 10, 7, 3, 113)) return 1;
    if (input.prepare(source.Get(), 39, 0, 2, 1, cudaDevice, error) || input.data() || input.elements()) return 1;
    if (input.prepare(source.Get(), 0, 0, 8, 8, cudaDevice + 1, error) || input.data() || input.elements()) return 1;
    desc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    ComPtr<ID3D11Texture2D> rgba;
    if (FAILED(device->CreateTexture2D(&desc, nullptr, rgba.GetAddressOf()))
        || input.prepare(rgba.Get(), 0, 0, 8, 8, cudaDevice, error) || input.data() || input.elements()) return 1;
    if (!check(0, 0, 32, 8, 255)) return 1;
    std::puts("Passed all 256 channel values, changing frames/crops, odd dimensions, bounds, format, adapter mismatch and recovery");
    return 0;
}
