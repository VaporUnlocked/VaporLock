#pragma once

#include "detection/CudaPreprocess.h"

#include <d3d11.h>
#include <dxgi.h>
#include <wrl/client.h>
#include <cuda_d3d11_interop.h>
#include <cuda_runtime_api.h>
#include <limits>

namespace vaporlock::cuda {

// The inference runtime owns the stream and outlives this bridge. Its inference
// and output copies follow conversion in order before the next frame is lent.
class TrtTextureInput final {
public:
    explicit TrtTextureInput(cudaStream_t inferenceStream) : m_stream(inferenceStream) {}
    TrtTextureInput(const TrtTextureInput&) = delete;
    TrtTextureInput& operator=(const TrtTextureInput&) = delete;
    ~TrtTextureInput() { reset(); }

    float* data() const { return m_ready ? m_chw : nullptr; }
    std::size_t elements() const { return m_ready ? m_chwCapacity : 0; }

    bool prepare(ID3D11Texture2D* source, UINT left, UINT top, UINT width, UINT height,
                 int cudaDeviceIndex, std::wstring& error) {
        m_ready = false;
        if (!source || !width || !height || cudaDeviceIndex < 0 || !m_stream) {
            error = L"Missing CUDA capture texture, dimensions, device or inference stream.";
            return false;
        }
        D3D11_TEXTURE2D_DESC desc{};
        source->GetDesc(&desc);
        if (desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM || desc.SampleDesc.Count != 1
            || desc.ArraySize != 1 || left > desc.Width || width > desc.Width - left
            || top > desc.Height || height > desc.Height - top
            || static_cast<std::uint64_t>(width) * height > (std::numeric_limits<int>::max)() / 4U) {
            error = L"CUDA capture needs a native single-sampled BGRA8 crop within the source.";
            return false;
        }
        Microsoft::WRL::ComPtr<ID3D11Device> device;
        source->GetDevice(device.GetAddressOf());
        if (m_device.Get() != device.Get() || m_deviceIndex != cudaDeviceIndex || m_width != width || m_height != height) {
            reset();
            if (!initialize(device.Get(), width, height, cudaDeviceIndex, error)) {
                reset();
                return false;
            }
        }
        if (!checked(cudaSetDevice(m_deviceIndex), L"Select CUDA capture GPU", error)) return false;
        const D3D11_BOX crop{left, top, 0, left + width, top + height, 1};
        m_context->CopySubresourceRegion(m_crop.Get(), 0, 0, 0, 0, source, 0, &crop);
        // Map orders earlier D3D11 writes before the CUDA stream. Unmap hands
        // ownership back to D3D11 before the next frame reuses the crop.
        if (!checked(cudaGraphicsMapResources(1, &m_registered, m_stream), L"Map the capture crop", error)) return false;
        m_mapped = true;
        cudaArray_t mapped = nullptr;
        bool valid = checked(cudaGraphicsSubResourceGetMappedArray(&mapped, m_registered, 0, 0),
                             L"Read the mapped CUDA capture crop", error);
        if (valid) {
            const std::size_t rowBytes = static_cast<std::size_t>(width) * 4;
            valid = checked(cudaMemcpy2DFromArrayAsync(m_bgra, rowBytes, mapped, 0, 0, rowBytes, height,
                                                       cudaMemcpyDeviceToDevice, m_stream), L"Copy the GPU capture pixels", error);
        }
        const auto unmapped = cudaGraphicsUnmapResources(1, &m_registered, m_stream);
        if (unmapped == cudaSuccess) m_mapped = false;
        else if (valid) valid = checked(unmapped, L"Unmap the CUDA capture crop", error);
        if (valid && !launchNativeBgraToChw(m_bgra, m_chw, static_cast<int>(width), static_cast<int>(height), m_stream)) {
            valid = false;
            error = L"CUDA could not launch native BGRA to RGB tensor conversion.";
        }
        if (!valid) reset();
        m_ready = valid;
        return valid;
    }

    void reset() {
        m_ready = false;
        if (m_deviceIndex >= 0) {
            int previous = -1;
            cudaGetDevice(&previous);
            if (cudaSetDevice(m_deviceIndex) == cudaSuccess) {
                if (m_mapped) cudaGraphicsUnmapResources(1, &m_registered, m_stream);
                if (m_stream) cudaStreamSynchronize(m_stream);
                if (m_registered) cudaGraphicsUnregisterResource(m_registered);
                releaseBuffers(m_bgra, m_bgraCapacity, m_chw, m_chwCapacity);
                if (previous >= 0 && previous != m_deviceIndex) cudaSetDevice(previous);
            }
        }
        m_bgra = nullptr;
        m_chw = nullptr;
        m_bgraCapacity = m_chwCapacity = 0;
        m_registered = nullptr;
        m_mapped = false;
        m_crop.Reset();
        m_context.Reset();
        m_device.Reset();
        m_deviceIndex = -1;
        m_width = m_height = 0;
    }

private:
    static bool checked(cudaError_t status, const wchar_t* operation, std::wstring& error) {
        if (status == cudaSuccess) return true;
        error = operation;
        error += L": ";
        const char* message = cudaGetErrorName(status);
        while (message && *message) error.push_back(static_cast<wchar_t>(*message++));
        return false;
    }

    bool initialize(ID3D11Device* device, UINT width, UINT height, int index, std::wstring& error) {
        Microsoft::WRL::ComPtr<IDXGIDevice> dxgi;
        Microsoft::WRL::ComPtr<IDXGIAdapter> adapter;
        if (!device || FAILED(device->QueryInterface(IID_PPV_ARGS(dxgi.GetAddressOf())))
            || FAILED(dxgi->GetAdapter(adapter.GetAddressOf()))) {
            error = L"Unable to identify the D3D11 capture adapter.";
            return false;
        }
        int captureIndex = -1;
        if (!checked(cudaD3D11GetDevice(&captureIndex, adapter.Get()), L"Find the CUDA capture adapter", error)) return false;
        if (captureIndex != index) {
            error = L"The capture display and TensorRT inference use different GPUs.";
            return false;
        }
        if (!checked(cudaSetDevice(index), L"Select the CUDA capture adapter", error)) return false;
        m_deviceIndex = index;
        m_device = device;
        device->GetImmediateContext(m_context.GetAddressOf());
        D3D11_TEXTURE2D_DESC desc{};
        desc.Width = width;
        desc.Height = height;
        desc.MipLevels = desc.ArraySize = desc.SampleDesc.Count = 1;
        desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        desc.Usage = D3D11_USAGE_DEFAULT;
        if (FAILED(device->CreateTexture2D(&desc, nullptr, m_crop.GetAddressOf()))) {
            error = L"Unable to allocate a D3D11 texture for the CUDA capture crop.";
            return false;
        }
        if (!checked(cudaGraphicsD3D11RegisterResource(&m_registered, m_crop.Get(), cudaGraphicsRegisterFlagsNone),
                     L"Register the CUDA capture crop", error)
            || !checked(cudaGraphicsResourceSetMapFlags(m_registered, cudaGraphicsMapFlagsReadOnly),
                        L"Configure the CUDA capture map", error)) return false;
        if (!ensureBuffers(m_bgra, m_bgraCapacity, m_chw, m_chwCapacity, width, height, width, height)) {
            error = L"Unable to allocate CUDA memory for GPU capture preprocessing.";
            return false;
        }
        m_width = width;
        m_height = height;
        return true;
    }

    Microsoft::WRL::ComPtr<ID3D11Device> m_device;
    Microsoft::WRL::ComPtr<ID3D11DeviceContext> m_context;
    Microsoft::WRL::ComPtr<ID3D11Texture2D> m_crop;
    cudaGraphicsResource_t m_registered = nullptr;
    const cudaStream_t m_stream;
    std::uint8_t* m_bgra = nullptr;
    std::size_t m_bgraCapacity = 0;
    float* m_chw = nullptr;
    std::size_t m_chwCapacity = 0;
    int m_deviceIndex = -1;
    UINT m_width = 0, m_height = 0;
    bool m_mapped = false, m_ready = false;
};

}  // namespace vaporlock::cuda
