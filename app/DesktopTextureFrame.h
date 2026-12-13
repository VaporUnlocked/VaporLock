#pragma once
#include "TrainingCapture.h"

#include <d3d11_4.h>
#include <dxgi1_2.h>
#include <wrl/client.h>
#include <array>
#include <cstdint>
#include <memory>
#include <vector>

namespace vaporlock::capture {
using Microsoft::WRL::ComPtr;

// An owned, native-sized crop. Windows can reclaim the source surface once the copy is submitted.
struct TextureFrame {
    TextureFrame() = default;
    ~TextureFrame() { if (sharedHandle) CloseHandle(sharedHandle); }
    TextureFrame(const TextureFrame&) = delete;
    TextureFrame& operator=(const TextureFrame&) = delete;

    ComPtr<ID3D11Texture2D> texture;
    HANDLE sharedHandle = nullptr;
    UINT width = 0, height = 0;
    bool opaque = false;
    bool sharingRequested = false;

    // Recover the same observation if device interoperability is unavailable.
    bool readback(unsigned char* pixels, size_t bytes) const {
        const auto rowBytes = static_cast<size_t>(width) * 4;
        if (!texture || !pixels || bytes != rowBytes * height) return false;
        ComPtr<ID3D11Device> device;
        texture->GetDevice(device.GetAddressOf());
        ComPtr<ID3D11DeviceContext> context;
        device->GetImmediateContext(context.GetAddressOf());
        D3D11_TEXTURE2D_DESC desc{};
        texture->GetDesc(&desc);
        desc.Usage = D3D11_USAGE_STAGING;
        desc.BindFlags = 0;
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        desc.MiscFlags = 0;
        ComPtr<ID3D11Texture2D> staging;
        if (FAILED(device->CreateTexture2D(&desc, nullptr, staging.GetAddressOf()))) return false;
        context->CopyResource(staging.Get(), texture.Get());
        D3D11_MAPPED_SUBRESOURCE mapped{};
        if (FAILED(context->Map(staging.Get(), 0, D3D11_MAP_READ, 0, &mapped))) return false;
        for (UINT y = 0; y < height; ++y) {
            auto* row = pixels + y * rowBytes;
            memcpy(row, static_cast<const BYTE*>(mapped.pData) + static_cast<size_t>(y) * mapped.RowPitch, rowBytes);
            if (opaque) for (size_t x = 3; x < rowBytes; x += 4) row[x] = 255;
        }
        context->Unmap(staging.Get(), 0);
        return true;
    }

    bool readback(std::vector<unsigned char>& pixels) const {
        pixels.resize(static_cast<size_t>(width) * height * 4);
        return readback(pixels.data(), pixels.size());
    }
};

class DesktopTexturePool {
public:
    std::shared_ptr<TextureFrame> capture(ID3D11Device* device, ID3D11DeviceContext* context,
            ID3D11Texture2D* source, const D3D11_BOX& crop, bool opaque = false, bool shareable = false) {
        if (!m_threadSafe) {
            ComPtr<ID3D11Multithread> threading;
            if (FAILED(context->QueryInterface(IID_PPV_ARGS(threading.GetAddressOf())))) return {};
            threading->SetMultithreadProtected(TRUE);
            if (!threading->GetMultithreadProtected()) return {};
            m_threadSafe = true;
        }
        const UINT width = crop.right - crop.left, height = crop.bottom - crop.top;
        for (auto& slot : m_slots) {
            if (slot && slot.use_count() != 1) continue;
            if (!slot || slot->width != width || slot->height != height || slot->sharingRequested != shareable) {
                D3D11_TEXTURE2D_DESC desc{};
                desc.Width = width;
                desc.Height = height;
                desc.ArraySize = desc.MipLevels = desc.SampleDesc.Count = 1;
                desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
                desc.Usage = D3D11_USAGE_DEFAULT;
                auto replacement = std::make_shared<TextureFrame>();
                if (shareable) {
                    desc.BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
                    desc.MiscFlags = D3D11_RESOURCE_MISC_SHARED | D3D11_RESOURCE_MISC_SHARED_NTHANDLE;
                    ComPtr<IDXGIResource1> shared;
                    if (SUCCEEDED(device->CreateTexture2D(&desc, nullptr, replacement->texture.GetAddressOf())) &&
                        SUCCEEDED(replacement->texture.As(&shared))) {
                        HANDLE handle = nullptr;
                        if (SUCCEEDED(shared->CreateSharedHandle(nullptr, DXGI_SHARED_RESOURCE_READ | DXGI_SHARED_RESOURCE_WRITE,
                                                                nullptr, &handle)))
                            replacement->sharedHandle = handle;
                    }
                }
                if (!replacement->sharedHandle) {
                    desc.BindFlags = desc.MiscFlags = 0;
                    if (FAILED(device->CreateTexture2D(&desc, nullptr, replacement->texture.ReleaseAndGetAddressOf()))) return {};
                }
                replacement->width = width;
                replacement->height = height;
                replacement->sharingRequested = shareable;
                slot = std::move(replacement);
            }
            slot->opaque = opaque;
            context->CopySubresourceRegion(slot->texture.Get(), 0, 0, 0, 0, source, 0, &crop);
            return slot;
        }
        return {};
    }
private:
    std::array<std::shared_ptr<TextureFrame>, 3> m_slots{};
    bool m_threadSafe = false;
};

struct CaptureTexturePools {
    DesktopTexturePool model, samplePool;

    std::shared_ptr<TextureFrame> snapshot(ID3D11Device* device, ID3D11DeviceContext* context,
            ID3D11Texture2D* source, collection::CropRect detection, collection::CropRect sample,
            bool sampleRequested, collection::SamplePixels& samplePixels, bool opaque, bool shareModel = false) {
        const auto box = [](collection::CropRect r) -> D3D11_BOX {
            return {static_cast<UINT>(r.left), static_cast<UINT>(r.top), 0,
                    static_cast<UINT>(r.left + r.width), static_cast<UINT>(r.top + r.height), 1};
        };
        auto frame = model.capture(device, context, source, box(detection), opaque, shareModel);
        if (!frame) return {};
        std::shared_ptr<TextureFrame> extra;
        if (!sample.empty() && sample != detection) {
            extra = samplePool.capture(device, context, source, box(sample), opaque);
            if (!extra) return {};
        }
        samplePixels.bgra.clear();
        samplePixels.area = sample;
        samplePixels.requested = sampleRequested;
        samplePixels.texture = std::move(extra);
        return frame;
    }
};
} // namespace vaporlock::capture
