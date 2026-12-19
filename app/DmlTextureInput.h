#pragma once
#include <d3d11_4.h>
#include <d3d12.h>
#include <d3dcompiler.h>
#include <dxgi1_4.h>
#include <dml_provider_factory.h>
#include <onnxruntime_cxx_api.h>
#include <wrl/client.h>
#include <array>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <stdexcept>
#include <string>

namespace vaporlock::inference {

// The capture owner submits the D3D11 copy, then this bridge schedules a
// float-NCHW conversion on ORT's actual DirectML queue. All pixel and tensor
// data stay in GPU memory. The caller runs ORT synchronously before reusing it.
class DmlTextureInput final {
    template<class T> using ComPtr = Microsoft::WRL::ComPtr<T>;
    static void check(HRESULT hr, const char* operation) {
        if (FAILED(hr)) {
            char code[16]{};
            std::snprintf(code, sizeof(code), "0x%08X", static_cast<unsigned>(hr));
            throw std::runtime_error(std::string(operation) + " (" + code + ")");
        }
    }
    struct Handle {
        HANDLE value = nullptr;
        ~Handle() { if (value) CloseHandle(value); }
    };

    struct Resources {
        explicit Resources(const OrtDmlApi* api) : api(api) {}
        ~Resources() {
            // The caller completes inference before replacing its input. Also
            // cover failure paths after preprocessing was queued before Run.
            if (previous && fence && fence->GetCompletedValue() < previous)
                fence->SetEventOnCompletion(previous, nullptr);
            tensor = Ort::Value{nullptr};
            if (allocation) {
                if (OrtStatus* status = api->FreeGPUAllocation(allocation))
                    Ort::GetApi().ReleaseStatus(status);
            }
        }
        const OrtDmlApi* api;
        UINT width = 0, height = 0;
        UINT64 previous = 0;
        ComPtr<ID3D11Device> capture;
        ComPtr<ID3D11DeviceContext4> context;
        ComPtr<ID3D11Texture2D> crop11;
        ComPtr<ID3D11Fence> fence11;
        ComPtr<ID3D12Fence> fence;
        ComPtr<ID3D12Resource> crop, input;
        ComPtr<ID3D12DescriptorHeap> views;
        ComPtr<ID3D12CommandAllocator> commands;
        ComPtr<ID3D12GraphicsCommandList> list;
        void* allocation = nullptr;
        Ort::Value tensor{nullptr};
    };

public:
    DmlTextureInput() = default;
    DmlTextureInput(const DmlTextureInput&) = delete;
    DmlTextureInput& operator=(const DmlTextureInput&) = delete;

    void attach(const OrtDmlApi* api, Ort::SessionOptions& options) {
        if (!api) throw std::runtime_error("DirectML provider API is unavailable.");
        ID3D12CommandQueue* borrowedQueue = nullptr;
        Ort::ThrowOnError(api->GetDMLCommandQueue(options, &borrowedQueue));
        if (!borrowedQueue) throw std::runtime_error("DirectML did not expose its command queue.");
        // The provider factory returns a borrowed pointer. Retain our own reference.
        ComPtr<ID3D12CommandQueue> queue(borrowedQueue);
        ComPtr<ID3D12Device> device;
        check(queue->GetDevice(IID_PPV_ARGS(&device)), "Get DirectML graphics device");
        const auto type = queue->GetDesc().Type;
        if (type != D3D12_COMMAND_LIST_TYPE_DIRECT && type != D3D12_COMMAND_LIST_TYPE_COMPUTE)
            throw std::runtime_error("The selected DirectML queue cannot run preprocessing.");
        resources_.reset();
        pipeline_.Reset();
        root_.Reset();
        normalization_.Reset();
        deviceId_ = -1;
        api_ = api;
        device_ = std::move(device);
        queue_ = std::move(queue);
    }

    void bindSession(const Ort::Session& session) {
        const auto inputs = session.GetMemoryInfoForInputs();
        if (inputs.empty() || inputs.front().GetDeviceType() != OrtMemoryInfoDeviceType_GPU ||
            inputs.front().GetAllocatorName() != "DML")
            throw std::runtime_error("This model's image input does not run on the DirectML device.");
        deviceId_ = inputs.front().GetDeviceId();
    }

    const Ort::Value& prepare(ID3D11Texture2D* source, const D3D11_BOX& box) {
        if (!queue_ || !source || deviceId_ < 0) throw std::runtime_error("DirectML texture input is unavailable.");
        D3D11_TEXTURE2D_DESC desc{};
        source->GetDesc(&desc);
        if (desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM || desc.SampleDesc.Count != 1 ||
            box.front != 0 || box.back != 1 || box.right <= box.left || box.bottom <= box.top ||
            box.right > desc.Width || box.bottom > desc.Height)
            throw std::runtime_error("DirectML texture input needs an in-bounds native BGRA8 crop.");
        const auto w = box.right - box.left, h = box.bottom - box.top;
        if (UINT64(w) * h * 3 > 128u * 1024u * 1024u)
            throw std::runtime_error("DirectML image tensor exceeds the inference allocation limit.");
        ComPtr<ID3D11Device> capture;
        source->GetDevice(capture.GetAddressOf());
        if (!resources_ || capture.Get() != resources_->capture.Get() ||
            w != resources_->width || h != resources_->height)
            resources_ = createResources(capture.Get(), w, h);

        auto& r = *resources_;
        const auto completed = r.fence->GetCompletedValue();
        if (completed == UINT64_MAX) throw std::runtime_error("DirectML capture device was removed.");
        // A single, immutable command list can be re-submitted only after
        // its prior execution completes. A synchronous CPU-output Run normally
        // makes this test free. No capture pixels cross this fence on the CPU.
        if (completed < r.previous)
            check(r.fence->SetEventOnCompletion(r.previous, nullptr), "Wait for previous texture conversion");
        r.context->CopySubresourceRegion(r.crop11.Get(), 0, 0, 0, 0, source, 0, &box);
        const auto copied = r.previous + 1, converted = copied + 1;
        check(r.context->Signal(r.fence11.Get(), copied), "Signal captured texture");
        r.context->Flush();
        // Record which submitted operations must drain even on a later failure.
        r.previous = copied;
        check(queue_->Wait(r.fence.Get(), copied), "Wait for captured texture");
        ID3D12CommandList* lists[]{ r.list.Get() };
        queue_->ExecuteCommandLists(1, lists);
        check(queue_->Signal(r.fence.Get(), converted), "Signal converted tensor");
        r.previous = converted;
        return r.tensor;
    }

private:
    void buildPipeline() {
        if (pipeline_) return;
        // The typed BGRA SRV exposes logical RGBA and performs UNORM conversion.
        // Hardware division by 255 can differ by an ULP. Look up the same
        // 256 rounded floats as CPU preprocessing to preserve model inputs.
        static constexpr char shader[] = R"(
            Texture2D<float4> pixels : register(t0);
            RWStructuredBuffer<float> plane : register(u0);
            cbuffer Conversion : register(b0) { float4 normalized[64]; }
            float scale(uint v) { return normalized[v >> 2][v & 3]; }
            [numthreads(16,16,1)] void main(uint3 p : SV_DispatchThreadID) {
                uint w, h;
                pixels.GetDimensions(w, h);
                if (p.x >= w || p.y >= h) return;
                uint i = p.y*w+p.x, n = w*h;
                uint3 rgb = (uint3)round(pixels.Load(int3(p.xy,0)).rgb * 255.0);
                plane[i] = scale(rgb.r); plane[n+i] = scale(rgb.g); plane[2*n+i] = scale(rgb.b);
            })";
        ComPtr<ID3DBlob> code, errors;
        check(D3DCompile(shader, sizeof(shader)-1, nullptr, nullptr, nullptr, "main", "cs_5_0",
                         D3DCOMPILE_IEEE_STRICTNESS | D3DCOMPILE_OPTIMIZATION_LEVEL3, 0,
                         &code, &errors), "Compile DirectML texture conversion");
        D3D12_DESCRIPTOR_RANGE ranges[2]{};
        ranges[0].RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_SRV;
        ranges[1].RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_UAV;
        ranges[0].NumDescriptors = ranges[1].NumDescriptors = 1;
        ranges[1].OffsetInDescriptorsFromTableStart = 1;
        D3D12_ROOT_PARAMETER parameters[2]{};
        parameters[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        parameters[0].DescriptorTable = {2, ranges};
        parameters[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
        D3D12_ROOT_SIGNATURE_DESC desc{};
        desc.NumParameters = 2; desc.pParameters = parameters;
        ComPtr<ID3DBlob> signature;
        check(D3D12SerializeRootSignature(&desc, D3D_ROOT_SIGNATURE_VERSION_1, &signature, nullptr),
              "Serialize DirectML texture conversion");
        ComPtr<ID3D12RootSignature> root;
        check(device_->CreateRootSignature(0, signature->GetBufferPointer(), signature->GetBufferSize(),
                                           IID_PPV_ARGS(&root)), "Create DirectML conversion signature");
        D3D12_COMPUTE_PIPELINE_STATE_DESC state{};
        state.pRootSignature = root.Get();
        state.CS = {code->GetBufferPointer(), code->GetBufferSize()};
        ComPtr<ID3D12PipelineState> pipeline;
        check(device_->CreateComputePipelineState(&state, IID_PPV_ARGS(&pipeline)),
              "Create DirectML conversion pipeline");
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type = D3D12_HEAP_TYPE_UPLOAD; heap.CreationNodeMask = heap.VisibleNodeMask = 1;
        D3D12_RESOURCE_DESC table{};
        table.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER; table.Width = 256 * sizeof(float);
        table.DepthOrArraySize = table.MipLevels = 1;
        table.Height = table.SampleDesc.Count = 1;
        table.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        ComPtr<ID3D12Resource> lut;
        check(device_->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &table, D3D12_RESOURCE_STATE_GENERIC_READ,
              nullptr, IID_PPV_ARGS(&lut)), "Allocate DirectML normalization table");
        D3D12_RANGE noReads{0, 0};
        void* mapped = nullptr;
        check(lut->Map(0, &noReads, &mapped), "Write DirectML normalization table");
        for (int i=0; i<256; ++i) static_cast<float*>(mapped)[i] = static_cast<float>(i) / 255.0f;
        lut->Unmap(0, nullptr);
        normalization_ = std::move(lut);
        pipeline_ = std::move(pipeline);
        root_ = std::move(root);
    }

    std::unique_ptr<Resources> createResources(ID3D11Device* capture, UINT w, UINT h) {
        auto r = std::make_unique<Resources>(api_);
        r->capture = capture; r->width = w; r->height = h;
        ComPtr<IDXGIDevice> dxgi;
        ComPtr<IDXGIAdapter> adapter;
        DXGI_ADAPTER_DESC desc{};
        check(r->capture.As(&dxgi), "Identify capture device");
        check(dxgi->GetAdapter(&adapter), "Identify capture adapter");
        check(adapter->GetDesc(&desc), "Read capture adapter identity");
        const auto luid = device_->GetAdapterLuid();
        if (luid.HighPart != desc.AdapterLuid.HighPart || luid.LowPart != desc.AdapterLuid.LowPart)
            throw std::runtime_error("DirectML and capture are on different graphics adapters.");
        ComPtr<ID3D11Device5> device11;
        check(r->capture.As(&device11), "Access capture texture sharing");
        ComPtr<ID3D11DeviceContext> immediate;
        capture->GetImmediateContext(&immediate);
        check(immediate.As(&r->context), "Access capture fence synchronization");
        buildPipeline();

        D3D12_HEAP_PROPERTIES heap{};
        heap.Type = D3D12_HEAP_TYPE_DEFAULT;
        heap.CreationNodeMask = heap.VisibleNodeMask = 1;
        D3D11_TEXTURE2D_DESC tex{};
        tex.Width = w; tex.Height = h; tex.ArraySize = tex.MipLevels = 1;
        tex.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        tex.SampleDesc.Count = 1;
        tex.BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
        tex.MiscFlags = D3D11_RESOURCE_MISC_SHARED | D3D11_RESOURCE_MISC_SHARED_NTHANDLE;
        check(capture->CreateTexture2D(&tex, nullptr, &r->crop11), "Allocate shared capture crop");
        ComPtr<IDXGIResource1> shared;
        check(r->crop11.As(&shared), "Get capture crop sharing interface");
        Handle textureHandle;
        check(shared->CreateSharedHandle(nullptr, DXGI_SHARED_RESOURCE_READ | DXGI_SHARED_RESOURCE_WRITE,
                                         nullptr, &textureHandle.value),
              "Share capture crop");
        check(device_->OpenSharedHandle(textureHandle.value, IID_PPV_ARGS(&r->crop)), "Open capture crop on D3D12");
        check(device_->CreateFence(0, D3D12_FENCE_FLAG_SHARED, IID_PPV_ARGS(&r->fence)),
              "Create shared capture fence");
        Handle fenceHandle;
        check(device_->CreateSharedHandle(r->fence.Get(), nullptr, GENERIC_ALL, nullptr, &fenceHandle.value),
              "Share capture fence");
        check(device11->OpenSharedFence(fenceHandle.value, IID_PPV_ARGS(&r->fence11)), "Open capture fence");

        const UINT count = w*h*3;
        D3D12_RESOURCE_DESC buffer{};
        buffer.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        buffer.Width = UINT64(count) * sizeof(float); buffer.Height = 1;
        buffer.DepthOrArraySize = buffer.MipLevels = 1; buffer.SampleDesc.Count = 1;
        buffer.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        buffer.Flags = D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
        check(device_->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &buffer,
              D3D12_RESOURCE_STATE_UNORDERED_ACCESS, nullptr, IID_PPV_ARGS(&r->input)), "Allocate DirectML input");
        D3D12_DESCRIPTOR_HEAP_DESC hd{};
        hd.Type = D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV; hd.NumDescriptors = 2;
        hd.Flags = D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE;
        check(device_->CreateDescriptorHeap(&hd, IID_PPV_ARGS(&r->views)), "Create texture conversion views");
        auto cpu = r->views->GetCPUDescriptorHandleForHeapStart();
        D3D12_SHADER_RESOURCE_VIEW_DESC srv{};
        srv.Format = tex.Format; srv.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
        srv.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING; srv.Texture2D.MipLevels = 1;
        device_->CreateShaderResourceView(r->crop.Get(), &srv, cpu);
        cpu.ptr += device_->GetDescriptorHandleIncrementSize(hd.Type);
        D3D12_UNORDERED_ACCESS_VIEW_DESC uav{};
        uav.ViewDimension = D3D12_UAV_DIMENSION_BUFFER;
        uav.Buffer.NumElements = count; uav.Buffer.StructureByteStride = sizeof(float);
        device_->CreateUnorderedAccessView(r->input.Get(), nullptr, &uav, cpu);
        const auto type = queue_->GetDesc().Type;
        check(device_->CreateCommandAllocator(type, IID_PPV_ARGS(&r->commands)), "Allocate texture conversion commands");
        check(device_->CreateCommandList(0, type, r->commands.Get(), pipeline_.Get(), IID_PPV_ARGS(&r->list)),
              "Create texture conversion commands");
        r->list->SetComputeRootSignature(root_.Get());
        ID3D12DescriptorHeap* heaps[]{r->views.Get()};
        r->list->SetDescriptorHeaps(1, heaps);
        r->list->SetComputeRootDescriptorTable(0, r->views->GetGPUDescriptorHandleForHeapStart());
        r->list->SetComputeRootConstantBufferView(1, normalization_->GetGPUVirtualAddress());
        r->list->Dispatch((w+15)/16, (h+15)/16, 1);
        // The shared texture promotes from COMMON for this read and decays
        // back after execution. Make the buffer's UAV writes visible to ORT.
        D3D12_RESOURCE_BARRIER done{};
        done.Type = D3D12_RESOURCE_BARRIER_TYPE_UAV; done.UAV.pResource = r->input.Get();
        r->list->ResourceBarrier(1, &done);
        check(r->list->Close(), "Close texture conversion commands");
        Ort::ThrowOnError(api_->CreateGPUAllocationFromD3DResource(r->input.Get(), &r->allocation));
        Ort::MemoryInfo memory("DML", OrtDeviceAllocator, deviceId_, OrtMemTypeDefault);
        const std::array<int64_t,4> shape{1, 3, h, w};
        r->tensor = Ort::Value::CreateTensor(memory, r->allocation, static_cast<size_t>(buffer.Width),
                                              shape.data(), shape.size(), ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT);
        return r;
    }
    const OrtDmlApi* api_ = nullptr;
    int deviceId_ = -1;
    ComPtr<ID3D12Device> device_;
    ComPtr<ID3D12CommandQueue> queue_;
    ComPtr<ID3D12RootSignature> root_;
    ComPtr<ID3D12PipelineState> pipeline_;
    ComPtr<ID3D12Resource> normalization_;
    std::unique_ptr<Resources> resources_;
};
}
