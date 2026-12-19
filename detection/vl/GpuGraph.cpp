#include "GpuGraph.h"

#include <windows.h>
#include <d3d11_4.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <wrl/client.h>

#include "VlAdd.h"
#include "VlConcatenate.h"
#include "VlConvolution.h"
#include "VlNearestResize.h"
#include "VlNormalizeTexture.h"
#include "VlRelu.h"
#include "VlResizeTexture.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstring>
#include <limits>
#include <mutex>
#include <optional>

namespace vaporlock::vl {
namespace {

using Microsoft::WRL::ComPtr;

constexpr DWORD completionTimeoutMs = 5000;
constexpr DWORD retirementTimeoutMs = 100;
constexpr auto removedFenceValue = std::numeric_limits<std::uint64_t>::max();

void check(HRESULT result, const char* action) {
    if (FAILED(result)) {
        char code[9]{};
        const auto value = static_cast<std::uint32_t>(result);
        for (unsigned digit = 0; digit < 8; ++digit)
            code[digit] = "0123456789ABCDEF"[(value >> (28 - digit * 4)) & 0xf];
        throw ModelError(std::string(action) + " failed with HRESULT 0x" + code);
    }
}

struct Event {
    HANDLE handle = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    Event() {
        if (handle == nullptr) throw ModelError("Could not create the .vl GPU fence event");
    }
    ~Event() { CloseHandle(handle); }
    Event(const Event&) = delete;
    Event& operator=(const Event&) = delete;
};

struct SharedHandle {
    HANDLE value{};
    ~SharedHandle() { if (value) CloseHandle(value); }
    SharedHandle() = default;
    SharedHandle(const SharedHandle&) = delete;
    SharedHandle& operator=(const SharedHandle&) = delete;
};

struct TextureReplay {
    FrameTransform transform;
    ComPtr<ID3D12CommandAllocator> allocator;
    ComPtr<ID3D12GraphicsCommandList> commands;
};

struct TextureBinding {
    ComPtr<ID3D12Resource> texture;
    ComPtr<ID3D12DescriptorHeap> views;
    std::array<TextureReplay, 2> replays;
};

struct TextureImport {
    ComPtr<ID3D11Texture2D> source;
    HANDLE handle{};
    TextureBinding binding;
};

struct TextureInput {
    bool retireCopy(HANDLE event) noexcept {
        if (!copySource || FAILED(capture->GetDeviceRemovedReason())) return true;
        const auto completed = fence11->GetCompletedValue();
        if (copyFenceQueued && completed != removedFenceValue && completed >= lastCopy) return true;

        // Fence the producer queue itself. The shared fence may be unavailable
        // after a failed Signal or removal of the consumer device.
        ComPtr<ID3D11Device5> device11;
        if (FAILED(capture.As(&device11))) return false;
        if (!retirementFence) {
            ComPtr<ID3D11Fence> pending;
            if (FAILED(device11->CreateFence(0, D3D11_FENCE_FLAG_NONE, IID_PPV_ARGS(pending.GetAddressOf()))) ||
                FAILED(context->Signal(pending.Get(), 1))) {
                return FAILED(capture->GetDeviceRemovedReason());
            }
            retirementFence = std::move(pending);
            context->Flush();
        }
        if (retirementFence->GetCompletedValue() < 1 &&
            SUCCEEDED(retirementFence->SetEventOnCompletion(1, event))) {
            WaitForSingleObject(event, retirementTimeoutMs);
        }
        return retirementFence->GetCompletedValue() >= 1 || FAILED(capture->GetDeviceRemovedReason());
    }

    void releaseCopySource() noexcept {
        copySource.Reset();
        retirementFence.Reset();
        copyFenceQueued = false;
        lease.reset();
    }

    ComPtr<ID3D11Device> capture;
    ComPtr<ID3D11DeviceContext4> context;
    ComPtr<ID3D11Texture2D> shared11;
    ComPtr<ID3D11Texture2D> copySource;
    ComPtr<ID3D11Fence> fence11;
    ComPtr<ID3D11Fence> retirementFence;
    ComPtr<ID3D12Fence> fence12;
    TextureBinding copied;
    std::array<TextureImport, 3> imports;
    std::size_t nextImport{};
    std::shared_ptr<const void> lease;
    std::uint32_t width{};
    std::uint32_t height{};
    std::uint64_t lastCopy{};
    bool copyFenceQueued{};
};

bool sameAdapter(LUID first, LUID second) {
    return first.LowPart == second.LowPart && first.HighPart == second.HighPart;
}

struct Arguments {
    // Convolution has no second input. Add has no convolution groups.
    // Those unused words encode a fused ReLU without changing the shared shader ABI.
    std::uint32_t input0Offset{}, input1Offset{}, outputOffset{}, inputChannels{};
    std::uint32_t inputHeight{}, inputWidth{}, outputChannels{}, outputHeight{};
    std::uint32_t outputWidth{}, kernelSize{}, stride{}, padding{};
    std::uint32_t groups{}, coefficientOffset{}, biasOffset{std::numeric_limits<std::uint32_t>::max()}, dispatchGroupsX{};
};
static_assert(sizeof(Arguments) == 16 * sizeof(std::uint32_t));

struct Dispatch {
    OpCode code;
    Arguments arguments;
    std::uint32_t groupsY;
};

struct ReadbackHead {
    Shape shape;
    std::size_t source;
    std::size_t destination;
};

void transition(ID3D12GraphicsCommandList* commands, ID3D12Resource* resource,
                D3D12_RESOURCE_STATES before, D3D12_RESOURCE_STATES after) {
    D3D12_RESOURCE_BARRIER barrier{};
    barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    barrier.Transition = {resource, D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES, before, after};
    commands->ResourceBarrier(1, &barrier);
}

ComPtr<ID3D12Resource> buffer(ID3D12Device* device, std::size_t length, D3D12_HEAP_TYPE heapType,
                             D3D12_RESOURCE_STATES initialState, D3D12_RESOURCE_FLAGS flags = D3D12_RESOURCE_FLAG_NONE) {
    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = heapType;
    heap.CreationNodeMask = 1;
    heap.VisibleNodeMask = 1;
    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    desc.Width = length;
    desc.Height = 1;
    desc.DepthOrArraySize = 1;
    desc.MipLevels = 1;
    desc.SampleDesc.Count = 1;
    desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    desc.Flags = flags;
    ComPtr<ID3D12Resource> result;
    check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc, initialState,
          nullptr, IID_PPV_ARGS(result.GetAddressOf())), "Allocating a .vl GPU buffer");
    return result;
}

void writeUpload(ID3D12Resource* resource, const void* source, std::size_t bytes) {
    void* mapped = nullptr;
    const D3D12_RANGE noRead{0, 0};
    check(resource->Map(0, &noRead, &mapped), "Mapping a .vl upload buffer");
    std::memcpy(mapped, source, bytes);
    const D3D12_RANGE written{0, bytes};
    resource->Unmap(0, &written);
}

std::size_t shaderIndex(OpCode code) {
    return static_cast<std::size_t>(code) - 1;
}

std::vector<std::size_t> fusedReluOutputs(const Model& model) {
    std::vector<std::size_t> uses(model.operations.size() + 1);
    for (const auto& operation : model.operations)
        for (const auto tensor : operation.inputs) ++uses[tensor];
    for (const auto& head : model.heads) ++uses[head.tensor];

    std::vector<std::size_t> outputs(uses.size());
    for (std::size_t opIndex = 0; opIndex < model.operations.size(); ++opIndex) {
        const auto& operation = model.operations[opIndex];
        const auto input = operation.inputs.front();
        if (operation.code != OpCode::relu || input == 0 || uses[input] != 1) continue;
        const auto producer = model.operations[input - 1].code;
        if (producer == OpCode::convolution || producer == OpCode::add) outputs[input] = opIndex + 1;
    }
    return outputs;
}

} // namespace

struct GpuGraph::State {
    State(const Model& model, unsigned adapterOrdinal, std::optional<GpuAdapterLuid> selectedAdapter,
          GpuAdapterRequirement requirement)
        : inputShape(model.input) {
        validate(model);
        ComPtr<IDXGIFactory6> factory;
        check(CreateDXGIFactory2(0, IID_PPV_ARGS(factory.GetAddressOf())), "Creating a DXGI factory");
        ComPtr<IDXGIAdapter1> adapter;
        DXGI_ADAPTER_DESC1 description{};
        if (selectedAdapter) {
            const LUID luid{selectedAdapter->lowPart, selectedAdapter->highPart};
            auto found = factory->EnumAdapterByLuid(luid, IID_PPV_ARGS(adapter.GetAddressOf()));
            if (found == DXGI_ERROR_NOT_FOUND && requirement == GpuAdapterRequirement::allowSoftware)
                found = factory->EnumWarpAdapter(IID_PPV_ARGS(adapter.ReleaseAndGetAddressOf()));
            check(found, "Finding the selected .vl adapter by LUID");
            check(adapter->GetDesc1(&description), "Reading the selected .vl adapter");
            if (!sameAdapter(luid, description.AdapterLuid))
                throw ModelError("The selected .vl adapter LUID does not match");
            if ((description.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) != 0 && requirement == GpuAdapterRequirement::hardware)
                throw ModelError("The selected .vl adapter is not available as hardware");
        } else {
            unsigned physicalOrdinal = 0;
            for (UINT index = 0; ; ++index) {
                const auto result = factory->EnumAdapterByGpuPreference(index, DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE,
                                                                       IID_PPV_ARGS(adapter.ReleaseAndGetAddressOf()));
                if (result == DXGI_ERROR_NOT_FOUND) break;
                check(result, "Enumerating a DXGI adapter");
                check(adapter->GetDesc1(&description), "Reading a DXGI adapter");
                if ((description.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) == 0 && physicalOrdinal++ == adapterOrdinal)
                    break;
            }
        }
        if (!adapter || !factory->IsCurrent()) throw ModelError("The requested .vl D3D12 adapter is unavailable");
        check(D3D12CreateDevice(adapter.Get(), D3D_FEATURE_LEVEL_11_0, IID_PPV_ARGS(device.GetAddressOf())),
              "Opening the .vl D3D12 device");
        if (!sameAdapter(device->GetAdapterLuid(), description.AdapterLuid) || !factory->IsCurrent())
            throw ModelError("The .vl D3D12 adapter changed during initialization");
        adapterLabel = description.Description;

        D3D12_COMMAND_QUEUE_DESC queueDesc{};
        queueDesc.Type = D3D12_COMMAND_LIST_TYPE_COMPUTE;
        check(device->CreateCommandQueue(&queueDesc, IID_PPV_ARGS(queue.GetAddressOf())), "Creating a .vl compute queue");
        check(device->CreateCommandAllocator(queueDesc.Type, IID_PPV_ARGS(allocator.GetAddressOf())),
              "Creating a .vl command allocator");
        check(device->CreateCommandList(0, queueDesc.Type, allocator.Get(), nullptr, IID_PPV_ARGS(commands.GetAddressOf())),
              "Creating a .vl compute command list");
        check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(fence.GetAddressOf())), "Creating a .vl GPU fence");

        createPipelines();
        createBuffers(model);
        check(commands->Close(), "Closing the .vl coefficient upload command list");
    }

    void initialize() {
        submit(commands.Get());
        coefficientUpload.Reset();
        recordForwardPass();
    }

    static std::unique_ptr<State> open(const Model& model, unsigned ordinal, std::optional<GpuAdapterLuid> selected,
                                       GpuAdapterRequirement requirement = GpuAdapterRequirement::hardware) {
        auto state = std::make_unique<State>(model, ordinal, selected, requirement);
        try {
            state->initialize();
        } catch (...) {
            retainIfPending(state);
            throw;
        }
        return state;
    }

    static void retainIfPending(std::unique_ptr<State>& state) noexcept {
        if (!state->retire()) {
            // No safe completion proof is available. The process teardown
            // owns these resources now, including command lists and staging.
            OutputDebugStringA("Retaining unresolved .vl GPU resources until process exit.\n");
            static_cast<void>(state.release());
        }
    }

    bool retire() noexcept {
        if (executionPending && SUCCEEDED(device->GetDeviceRemovedReason())) {
            if (queuedCompletion == 0) {
                if (fenceValue >= removedFenceValue - 1 || FAILED(queue->Signal(fence.Get(), ++fenceValue)))
                    return FAILED(device->GetDeviceRemovedReason()) && (!textureInput || textureInput->retireCopy(event.handle));
                queuedCompletion = fenceValue;
            }
            if (fence->GetCompletedValue() < queuedCompletion &&
                SUCCEEDED(fence->SetEventOnCompletion(queuedCompletion, event.handle))) {
                WaitForSingleObject(event.handle, retirementTimeoutMs);
            }
            if (fence->GetCompletedValue() < queuedCompletion && SUCCEEDED(device->GetDeviceRemovedReason()))
                return false;
        }
        return !textureInput || textureInput->retireCopy(event.handle);
    }

    void createPipelines() {
        std::array<D3D12_ROOT_PARAMETER, 3> parameters{};
        parameters[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
        parameters[0].Constants.Num32BitValues = static_cast<UINT>(sizeof(Arguments) / sizeof(std::uint32_t));
        parameters[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_UAV;
        parameters[2].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
        D3D12_ROOT_SIGNATURE_DESC rootDesc{};
        rootDesc.NumParameters = static_cast<UINT>(parameters.size());
        rootDesc.pParameters = parameters.data();
        ComPtr<ID3DBlob> serialized;
        check(D3D12SerializeRootSignature(&rootDesc, D3D_ROOT_SIGNATURE_VERSION_1, serialized.GetAddressOf(), nullptr),
              "Serializing the .vl root signature");
        check(device->CreateRootSignature(0, serialized->GetBufferPointer(), serialized->GetBufferSize(),
              IID_PPV_ARGS(root.GetAddressOf())), "Creating the .vl root signature");

        const std::array<D3D12_SHADER_BYTECODE, 5> programs{{
            {vlConvolution, sizeof(vlConvolution)}, {vlRelu, sizeof(vlRelu)}, {vlAdd, sizeof(vlAdd)},
            {vlConcatenate, sizeof(vlConcatenate)}, {vlNearestResize, sizeof(vlNearestResize)},
        }};
        for (std::size_t i = 0; i < programs.size(); ++i) {
            D3D12_COMPUTE_PIPELINE_STATE_DESC desc{};
            desc.pRootSignature = root.Get();
            desc.CS = programs[i];
            check(device->CreateComputePipelineState(&desc, IID_PPV_ARGS(pipelines[i].GetAddressOf())),
                  "Creating a .vl compute pipeline");
        }
    }

    void createBuffers(const Model& model) {
        const auto inputCount = model.input.elements();
        inputBytes = inputCount * sizeof(float);
        auto count = static_cast<std::uint32_t>(inputCount);
        const auto fusedOutputs = fusedReluOutputs(model);
        std::vector<std::uint32_t> offsets(fusedOutputs.size());
        for (std::size_t opIndex = 0; opIndex < model.operations.size(); ++opIndex) {
            const auto outputTensor = opIndex + 1;
            // The fused producer writes to the ReLU tensor. Its own value is never read.
            if (fusedOutputs[outputTensor] != 0) continue;
            offsets[outputTensor] = count;
            count += static_cast<std::uint32_t>(model.operations[opIndex].output.elements());
        }
        std::vector<std::uint32_t> words;
        for (std::size_t opIndex = 0; opIndex < model.operations.size(); ++opIndex) {
            const auto outputTensor = opIndex + 1;
            const auto& op = model.operations[opIndex];
            const auto inputTensor = op.inputs.front();
            if (op.code == OpCode::relu && fusedOutputs[inputTensor] == outputTensor) continue;
            const auto fusedOutput = fusedOutputs[outputTensor];
            const auto& input = tensorShape(model, inputTensor);
            const auto& output = op.output;
            Arguments args{};
            args.input0Offset = offsets[inputTensor];
            args.outputOffset = offsets[fusedOutput != 0 ? fusedOutput : outputTensor];
            args.inputChannels = input.channels;
            args.inputHeight = input.height;
            args.inputWidth = input.width;
            args.outputChannels = output.channels;
            args.outputHeight = output.height;
            args.outputWidth = output.width;
            args.kernelSize = op.kernel;
            args.stride = op.stride;
            args.padding = op.padding;
            args.groups = op.groups;
            args.coefficientOffset = static_cast<std::uint32_t>(words.size());
            if (op.code == OpCode::convolution) {
                args.input1Offset = fusedOutput != 0 ? 1u : 0u;
                for (const float coefficient : op.weights) words.push_back(std::bit_cast<std::uint32_t>(coefficient));
                if (!op.bias.empty()) {
                    args.biasOffset = static_cast<std::uint32_t>(words.size());
                    for (const float coefficient : op.bias) words.push_back(std::bit_cast<std::uint32_t>(coefficient));
                }
            } else if (op.code == OpCode::add) {
                args.input1Offset = offsets[op.inputs[1]];
                args.groups = fusedOutput != 0 ? 1u : 0u;
            } else if (op.code == OpCode::concatenate) {
                args.inputChannels = static_cast<std::uint32_t>(op.inputs.size());
                std::uint32_t cumulative = 0;
                for (const auto tensor : op.inputs) {
                    cumulative += tensorShape(model, tensor).channels;
                    words.push_back(offsets[tensor]);
                    words.push_back(cumulative);
                }
            }
            const auto elements = static_cast<std::uint32_t>(output.elements());
            const auto dispatch = op.code == OpCode::convolution
                ? output.channels * ((output.width * output.height + 63) / 64) : (elements + 63) / 64;
            args.dispatchGroupsX = std::min(dispatch, static_cast<std::uint32_t>(D3D12_CS_DISPATCH_MAX_THREAD_GROUPS_PER_DIMENSION));
            dispatches.push_back({op.code, args, (dispatch + args.dispatchGroupsX - 1) / args.dispatchGroupsX});
        }
        if (words.empty()) words.push_back(0);
        std::size_t headBytes = 0;
        for (const auto head : model.heads) {
            const auto shape = tensorShape(model, head.tensor);
            heads.push_back({shape, offsets[head.tensor] * sizeof(float), headBytes});
            headBytes += shape.elements() * sizeof(float);
        }
        upload = buffer(device.Get(), inputBytes, D3D12_HEAP_TYPE_UPLOAD, D3D12_RESOURCE_STATE_GENERIC_READ);
        readback = buffer(device.Get(), headBytes, D3D12_HEAP_TYPE_READBACK, D3D12_RESOURCE_STATE_COPY_DEST);
        arena = buffer(device.Get(), count * sizeof(float), D3D12_HEAP_TYPE_DEFAULT,
                       D3D12_RESOURCE_STATE_COMMON, D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS);
        const auto wordBytes = words.size() * sizeof(words.front());
        auto uploadWords = buffer(device.Get(), wordBytes, D3D12_HEAP_TYPE_UPLOAD, D3D12_RESOURCE_STATE_GENERIC_READ);
        coefficients = buffer(device.Get(), wordBytes, D3D12_HEAP_TYPE_DEFAULT, D3D12_RESOURCE_STATE_COPY_DEST);
        writeUpload(uploadWords.Get(), words.data(), wordBytes);
        commands->CopyBufferRegion(coefficients.Get(), 0, uploadWords.Get(), 0, wordBytes);
        transition(commands.Get(), coefficients.Get(), D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
        coefficientUpload = std::move(uploadWords);
    }

    void submit(ID3D12GraphicsCommandList* list, ID3D11Device* producer = nullptr) {
        if (fenceValue >= removedFenceValue - 1)
            throw GpuExecutionError("The .vl GPU completion fence is exhausted. Restart the .vl GPU engine");
        failed = true;
        executionPending = true;
        queuedCompletion = 0;
        try {
            ID3D12CommandList* lists[]{list};
            queue->ExecuteCommandLists(1, lists);
            check(queue->Signal(fence.Get(), ++fenceValue), "Signaling a .vl GPU fence");
            queuedCompletion = fenceValue;
            if (fence->GetCompletedValue() < fenceValue) {
                check(fence->SetEventOnCompletion(fenceValue, event.handle), "Registering a .vl GPU fence event");
                const auto status = WaitForSingleObject(event.handle, completionTimeoutMs);
                if (fence->GetCompletedValue() < fenceValue) {
                    if (producer) check(producer->GetDeviceRemovedReason(), "Waiting for the lost .vl capture producer");
                    check(device->GetDeviceRemovedReason(), "Waiting for the lost .vl D3D12 device");
                    throw ModelError(status == WAIT_TIMEOUT ? "The .vl GPU submission timed out" : "Waiting for the .vl GPU failed");
                }
            }
            check(device->GetDeviceRemovedReason(), "Executing a .vl GPU graph");
        } catch (const ModelError& error) {
            throw GpuExecutionError(std::string(error.what()) + ". Restart the .vl GPU engine");
        }
        executionPending = false;
        failed = false;
    }

    void recordForwardPass() {
        check(allocator->Reset(), "Resetting the .vl upload command allocator");
        check(commands->Reset(allocator.Get(), nullptr), "Opening the .vl forward command list");
        commands->CopyBufferRegion(arena.Get(), 0, upload.Get(), 0, inputBytes);
        transition(commands.Get(), arena.Get(), D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        recordGraph(commands.Get());
        check(commands->Close(), "Closing the .vl forward command list");
    }

    void recordGraph(ID3D12GraphicsCommandList* list) {
        list->SetComputeRootSignature(root.Get());
        list->SetComputeRootUnorderedAccessView(1, arena->GetGPUVirtualAddress());
        list->SetComputeRootShaderResourceView(2, coefficients->GetGPUVirtualAddress());
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_UAV;
        barrier.UAV.pResource = arena.Get();
        for (const auto& dispatch : dispatches) {
            list->SetPipelineState(pipelines[shaderIndex(dispatch.code)].Get());
            list->SetComputeRoot32BitConstants(0, static_cast<UINT>(sizeof(Arguments) / sizeof(std::uint32_t)),
                                                &dispatch.arguments, 0);
            list->Dispatch(dispatch.arguments.dispatchGroupsX, dispatch.groupsY, 1);
            list->ResourceBarrier(1, &barrier);
        }
        transition(list, arena.Get(), D3D12_RESOURCE_STATE_UNORDERED_ACCESS, D3D12_RESOURCE_STATE_COPY_SOURCE);
        for (const auto& head : heads)
            list->CopyBufferRegion(readback.Get(), head.destination, arena.Get(), head.source, head.shape.elements() * sizeof(float));
        // The arena buffer decays to COMMON after each ExecuteCommandLists.
        // Both recorded variants run in separate synchronous submissions.
    }

    void createTexturePipeline() {
        if (texturePipeline) return;
        D3D12_DESCRIPTOR_RANGE range{};
        range.RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_SRV;
        range.NumDescriptors = 1;
        std::array<D3D12_ROOT_PARAMETER, 4> parameters{};
        parameters[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        parameters[0].DescriptorTable = {1, &range};
        parameters[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_UAV;
        parameters[2].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
        parameters[3].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
        parameters[3].Constants.ShaderRegister = 1;
        parameters[3].Constants.Num32BitValues = 8;
        D3D12_ROOT_SIGNATURE_DESC rootDesc{};
        rootDesc.NumParameters = static_cast<UINT>(parameters.size());
        rootDesc.pParameters = parameters.data();
        ComPtr<ID3DBlob> serialized;
        check(D3D12SerializeRootSignature(&rootDesc, D3D_ROOT_SIGNATURE_VERSION_1, serialized.GetAddressOf(), nullptr),
              "Serializing the .vl texture root signature");
        ComPtr<ID3D12RootSignature> normalizationRoot;
        check(device->CreateRootSignature(0, serialized->GetBufferPointer(), serialized->GetBufferSize(),
                                          IID_PPV_ARGS(normalizationRoot.GetAddressOf())),
              "Creating the .vl texture root signature");
        D3D12_COMPUTE_PIPELINE_STATE_DESC desc{};
        desc.pRootSignature = normalizationRoot.Get();
        desc.CS = {vlNormalizeTexture, sizeof(vlNormalizeTexture)};
        ComPtr<ID3D12PipelineState> normalizationPipeline;
        check(device->CreateComputePipelineState(&desc, IID_PPV_ARGS(normalizationPipeline.GetAddressOf())),
              "Creating the .vl texture normalization pipeline");
        desc.CS = {vlResizeTexture, sizeof(vlResizeTexture)};
        ComPtr<ID3D12PipelineState> resizePipeline;
        check(device->CreateComputePipelineState(&desc, IID_PPV_ARGS(resizePipeline.GetAddressOf())),
              "Creating the .vl texture resize pipeline");
        std::array<float, 256> normalized{};
        for (std::size_t index = 0; index < normalized.size(); ++index)
            normalized[index] = static_cast<float>(index) * (1.f / 255.f);
        auto lut = buffer(device.Get(), sizeof(normalized), D3D12_HEAP_TYPE_UPLOAD, D3D12_RESOURCE_STATE_GENERIC_READ);
        writeUpload(lut.Get(), normalized.data(), sizeof(normalized));
        textureLut = std::move(lut);
        textureRoot = std::move(normalizationRoot);
        textureResizePipeline = std::move(resizePipeline);
        texturePipeline = std::move(normalizationPipeline);
    }

    std::unique_ptr<TextureInput> createTextureInput(ID3D11Device* capture, std::uint32_t width, std::uint32_t height) {
        ComPtr<IDXGIDevice> dxgi;
        ComPtr<IDXGIAdapter> captureAdapter;
        DXGI_ADAPTER_DESC adapterDesc{};
        check(capture->QueryInterface(IID_PPV_ARGS(dxgi.GetAddressOf())), "Identifying the .vl capture device");
        check(dxgi->GetAdapter(captureAdapter.GetAddressOf()), "Identifying the .vl capture adapter");
        check(captureAdapter->GetDesc(&adapterDesc), "Reading the .vl capture adapter LUID");
        if (!sameAdapter(adapterDesc.AdapterLuid, device->GetAdapterLuid()))
            throw ModelError("The .vl capture texture is on a different adapter");
        ComPtr<ID3D11Device5> device11;
        check(capture->QueryInterface(IID_PPV_ARGS(device11.GetAddressOf())), "Opening .vl capture fence support");
        ComPtr<ID3D11DeviceContext> immediate;
        capture->GetImmediateContext(immediate.GetAddressOf());
        ComPtr<ID3D11Multithread> threading;
        check(immediate.As(&threading), "Checking .vl capture context thread protection");
        if (!threading->GetMultithreadProtected())
            throw ModelError("The .vl texture requires a multithread-protected capture context");

        createTexturePipeline();
        auto input = std::make_unique<TextureInput>();
        input->capture = capture;
        input->width = width;
        input->height = height;
        check(immediate.As(&input->context), "Opening .vl capture synchronization");
        check(device->CreateFence(0, D3D12_FENCE_FLAG_SHARED, IID_PPV_ARGS(input->fence12.GetAddressOf())),
              "Creating the .vl shared capture fence");
        SharedHandle fenceHandle;
        check(device->CreateSharedHandle(input->fence12.Get(), nullptr, GENERIC_ALL, nullptr, &fenceHandle.value),
              "Sharing the .vl capture fence");
        check(device11->OpenSharedFence(fenceHandle.value, IID_PPV_ARGS(input->fence11.GetAddressOf())),
              "Opening the .vl shared fence on D3D11");
        return input;
    }

    TextureBinding createTextureBinding(ComPtr<ID3D12Resource> resource) {
        TextureBinding binding;
        binding.texture = std::move(resource);
        D3D12_DESCRIPTOR_HEAP_DESC heap{};
        heap.Type = D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV;
        heap.NumDescriptors = 1;
        heap.Flags = D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE;
        check(device->CreateDescriptorHeap(&heap, IID_PPV_ARGS(binding.views.GetAddressOf())),
              "Allocating the .vl shared texture view");
        D3D12_SHADER_RESOURCE_VIEW_DESC srv{};
        srv.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        srv.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
        srv.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
        srv.Texture2D.MipLevels = 1;
        device->CreateShaderResourceView(binding.texture.Get(), &srv, binding.views->GetCPUDescriptorHandleForHeapStart());
        return binding;
    }

    void prepareCopyBinding(TextureInput& input) {
        if (input.copied.views) return;
        D3D11_TEXTURE2D_DESC texture{};
        texture.Width = input.width;
        texture.Height = input.height;
        texture.MipLevels = texture.ArraySize = texture.SampleDesc.Count = 1;
        texture.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        texture.Usage = D3D11_USAGE_DEFAULT;
        texture.BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
        texture.MiscFlags = D3D11_RESOURCE_MISC_SHARED | D3D11_RESOURCE_MISC_SHARED_NTHANDLE;
        ComPtr<ID3D11Texture2D> copy;
        check(input.capture->CreateTexture2D(&texture, nullptr, copy.GetAddressOf()),
              "Allocating the .vl shared BGRA texture");
        ComPtr<IDXGIResource1> shared;
        check(copy.As(&shared), "Opening .vl texture sharing");
        SharedHandle textureHandle;
        check(shared->CreateSharedHandle(nullptr, DXGI_SHARED_RESOURCE_READ | DXGI_SHARED_RESOURCE_WRITE,
                                         nullptr, &textureHandle.value), "Sharing the .vl BGRA texture");
        ComPtr<ID3D12Resource> resource;
        check(device->OpenSharedHandle(textureHandle.value, IID_PPV_ARGS(resource.GetAddressOf())),
              "Opening the .vl shared texture on D3D12");
        input.copied = createTextureBinding(std::move(resource));
        input.shared11 = std::move(copy);
    }

    TextureBinding* findDirectBinding(TextureInput& input, const LeasedCaptureTexture& frame,
                                      D3D11_TEXTURE2D_DESC description) {
        if (!frame.lease || !frame.sharedHandle || !(description.MiscFlags & D3D11_RESOURCE_MISC_SHARED_NTHANDLE))
            return nullptr;
        for (auto& entry : input.imports) {
            if (entry.source.Get() == frame.texture && entry.handle == frame.sharedHandle)
                return entry.binding.views ? &entry.binding : nullptr;
        }
        TextureImport imported;
        // Keep COM identity stable across handle reuse. Holding the frame lease
        // here would prevent the capture pool from ever recycling a cached slot.
        imported.source = frame.texture;
        imported.handle = frame.sharedHandle;
        ComPtr<ID3D12Resource> resource;
        if (SUCCEEDED(device->OpenSharedHandle(imported.handle, IID_PPV_ARGS(resource.GetAddressOf())))) {
            const auto extent = resource->GetDesc();
            if (extent.Dimension == D3D12_RESOURCE_DIMENSION_TEXTURE2D && extent.Width == input.width &&
                extent.Height == input.height && extent.Format == description.Format && extent.MipLevels == 1 &&
                extent.DepthOrArraySize == 1 && extent.SampleDesc.Count == 1 && extent.SampleDesc.Quality == 0 &&
                !(extent.Flags & D3D12_RESOURCE_FLAG_DENY_SHADER_RESOURCE)) {
                try {
                    imported.binding = createTextureBinding(std::move(resource));
                } catch (const ModelError&) {
                    // Opening direct input is optional and has not queued work.
                }
            }
        }
        auto& entry = input.imports[input.nextImport];
        input.nextImport = (input.nextImport + 1) % input.imports.size();
        entry = std::move(imported);
        return entry.binding.views ? &entry.binding : nullptr;
    }

    TextureReplay recordTextureReplay(const TextureInput& input, const TextureBinding& binding, bool letterbox) {
        TextureReplay replay;
        replay.transform = frameTransformFor(input.width, input.height, inputShape, letterbox);
        const bool identity = input.width == inputShape.width && input.height == inputShape.height;
        auto* pipeline = identity ? texturePipeline.Get() : textureResizePipeline.Get();
        const auto type = queue->GetDesc().Type;
        check(device->CreateCommandAllocator(type, IID_PPV_ARGS(replay.allocator.GetAddressOf())),
              "Allocating the .vl texture command allocator");
        check(device->CreateCommandList(0, type, replay.allocator.Get(), pipeline,
                                        IID_PPV_ARGS(replay.commands.GetAddressOf())),
              "Recording the .vl texture graph");
        auto* list = replay.commands.Get();
        // The shared texture and arena promote from COMMON when accessed.
        list->SetComputeRootSignature(textureRoot.Get());
        ID3D12DescriptorHeap* heaps[]{binding.views.Get()};
        list->SetDescriptorHeaps(1, heaps);
        list->SetComputeRootDescriptorTable(0, binding.views->GetGPUDescriptorHandleForHeapStart());
        list->SetComputeRootUnorderedAccessView(1, arena->GetGPUVirtualAddress());
        list->SetComputeRootConstantBufferView(2, textureLut->GetGPUVirtualAddress());
        if (!identity) {
            const auto& geometry = replay.transform;
            const std::array constants{input.width, input.height, inputShape.width, inputShape.height,
                                       geometry.resizedWidth, geometry.resizedHeight, geometry.padX, geometry.padY};
            list->SetComputeRoot32BitConstants(3, static_cast<UINT>(constants.size()), constants.data(), 0);
        }
        list->Dispatch((inputShape.width + 15) / 16, (inputShape.height + 15) / 16, 1);
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_UAV;
        barrier.UAV.pResource = arena.Get();
        list->ResourceBarrier(1, &barrier);
        recordGraph(list);
        check(list->Close(), "Closing the .vl texture graph command list");
        return replay;
    }

    std::vector<Tensor> run(std::span<const float> input) {
        if (input.size() != inputBytes / sizeof(float) ||
            !std::all_of(input.begin(), input.end(), [](float v) { return std::isfinite(v); }))
            throw ModelError("Input shape or values are invalid for this .vl GPU graph");
        const std::lock_guard lock(mutex);
        if (failed) throw GpuExecutionError("Restart the .vl GPU engine after an unresolved GPU failure");
        writeUpload(upload.Get(), input.data(), inputBytes);
        // The buffers and commands stay fixed. submit waits for this execution
        // before the upload buffer or command list can be used again.
        submit(commands.Get());
        return readOutputs();
    }

    void checkInterop(HRESULT status, TextureInput& input, const char* action) {
        if (SUCCEEDED(status)) return;
        if (!input.retireCopy(event.handle)) {
            failed = true;
            throw GpuExecutionError("The .vl capture copy could not be retired. Restart the .vl GPU engine");
        }
        input.releaseCopySource();
        check(status, action);
    }

    std::vector<Tensor> runTexture(LeasedCaptureTexture frame, std::optional<bool> letterbox,
                                   FrameTransform* transform, bool* directResult = nullptr) {
        if (directResult) *directResult = false;
        auto* bgra = frame.texture;
        if (!bgra) throw ModelError("The .vl capture texture is missing");
        D3D11_TEXTURE2D_DESC description{};
        bgra->GetDesc(&description);
        if (!supportsGpuTextureExtent(description.Width, description.Height) ||
            description.Format != DXGI_FORMAT_B8G8R8A8_UNORM || description.ArraySize != 1 ||
            description.MipLevels != 1 || description.SampleDesc.Count != 1 || description.SampleDesc.Quality != 0) {
            throw ModelError("The .vl capture texture must be single-sampled BGRA8 at a supported size");
        }
        const bool identity = description.Width == inputShape.width && description.Height == inputShape.height;
        if (!letterbox.has_value() && !identity)
            throw ModelError("The .vl native-size capture texture must match the model input dimensions");
        ComPtr<ID3D11Device> capture;
        bgra->GetDevice(capture.GetAddressOf());

        const std::lock_guard lock(mutex);
        if (failed) throw GpuExecutionError("Restart the .vl GPU engine after an unresolved GPU failure");
        if (!textureInput || textureInput->capture.Get() != capture.Get() ||
            textureInput->width != description.Width || textureInput->height != description.Height)
            textureInput = createTextureInput(capture.Get(), description.Width, description.Height);
        auto& input = *textureInput;
        auto* binding = findDirectBinding(input, frame, description);
        const bool direct = binding != nullptr;
        if (!direct) {
            prepareCopyBinding(input);
            binding = &input.copied;
        }
        const bool useLetterbox = !identity && letterbox.value_or(false);
        auto& replay = binding->replays[useLetterbox ? 1 : 0];
        if (!replay.commands) replay = recordTextureReplay(input, *binding, useLetterbox);
        if (input.fence12->GetCompletedValue() == removedFenceValue || input.lastCopy >= removedFenceValue - 1)
            throw ModelError("The .vl capture fence is unavailable");
        if (fenceValue >= removedFenceValue - 1)
            throw GpuExecutionError("The .vl GPU completion fence is exhausted. Restart the .vl GPU engine");
        const auto copied = input.lastCopy + 1;
        input.lease = std::move(frame.lease);
        if (!direct) {
            input.copySource = bgra;
            input.context->CopyResource(input.shared11.Get(), bgra);
        }
        checkInterop(input.context->Signal(input.fence11.Get(), copied), input, "Signaling the .vl capture texture");
        input.lastCopy = copied;
        input.copyFenceQueued = true;
        input.context->Flush();
        checkInterop(queue->Wait(input.fence12.Get(), copied), input, "Queuing the .vl capture texture wait");

        // Normalization and graph execution share a recorded command list.
        // This fence is the sole host completion wait for a successful frame.
        submit(replay.commands.Get(), capture.Get());
        input.releaseCopySource();
        if (transform) *transform = replay.transform;
        if (directResult) *directResult = direct;
        return readOutputs();
    }

    std::vector<Tensor> readOutputs() {
        std::vector<Tensor> result;
        result.reserve(heads.size());
        for (const auto& head : heads) result.push_back({head.shape, std::vector<float>(head.shape.elements())});
        void* mapped = nullptr;
        const auto& last = heads.back();
        const D3D12_RANGE read{0, last.destination + last.shape.elements() * sizeof(float)};
        check(readback->Map(0, &read, &mapped), "Mapping .vl GPU output");
        for (std::size_t i = 0; i < heads.size(); ++i) {
            auto& logits = result[i].values;
            std::memcpy(logits.data(), static_cast<const std::byte*>(mapped) + heads[i].destination, logits.size() * sizeof(float));
        }
        const D3D12_RANGE noWrite{0, 0};
        readback->Unmap(0, &noWrite);
        return result;
    }

    std::mutex mutex;
    Event event;
    ComPtr<ID3D12Device> device;
    ComPtr<ID3D12CommandQueue> queue;
    ComPtr<ID3D12CommandAllocator> allocator;
    ComPtr<ID3D12GraphicsCommandList> commands;
    ComPtr<ID3D12Fence> fence;
    ComPtr<ID3D12RootSignature> root;
    std::array<ComPtr<ID3D12PipelineState>, 5> pipelines;
    ComPtr<ID3D12Resource> upload, readback, arena, coefficients, coefficientUpload;
    ComPtr<ID3D12RootSignature> textureRoot;
    ComPtr<ID3D12PipelineState> texturePipeline;
    ComPtr<ID3D12PipelineState> textureResizePipeline;
    ComPtr<ID3D12Resource> textureLut;
    std::unique_ptr<TextureInput> textureInput;
    std::wstring adapterLabel;
    std::vector<Dispatch> dispatches;
    std::vector<ReadbackHead> heads;
    Shape inputShape;
    std::uint64_t fenceValue{};
    std::uint64_t queuedCompletion{};
    std::size_t inputBytes{};
    bool executionPending{};
    bool failed{};
};

GpuGraph::GpuGraph(const Model& model, unsigned adapterOrdinal)
    : state_(State::open(model, adapterOrdinal, std::nullopt)) {}
GpuGraph::GpuGraph(const Model& model, GpuAdapterLuid adapter)
    : GpuGraph(model, adapter, GpuAdapterRequirement::hardware) {}
GpuGraph::GpuGraph(const Model& model, GpuAdapterLuid adapter, GpuAdapterRequirement requirement)
    : state_(State::open(model, 0, adapter, requirement)) {}
GpuGraph::~GpuGraph() { State::retainIfPending(state_); }

std::vector<Tensor> GpuGraph::forwardHeads(std::span<const float> input) { return state_->run(input); }
void GpuGraph::prepareTexturePipelines() {
    const std::lock_guard lock(state_->mutex);
    state_->createTexturePipeline();
}
std::vector<Tensor> GpuGraph::forwardTexture(ID3D11Texture2D* bgra) {
    return state_->runTexture({bgra, nullptr, {}}, std::nullopt, nullptr);
}
std::vector<Tensor> GpuGraph::forwardTexture(ID3D11Texture2D* bgra, bool letterbox, FrameTransform& transform) {
    return state_->runTexture({bgra, nullptr, {}}, letterbox, &transform);
}
std::vector<Tensor> GpuGraph::forwardTexture(LeasedCaptureTexture frame, bool letterbox, FrameTransform& transform,
                                           bool& direct) {
    return state_->runTexture(std::move(frame), letterbox, &transform, &direct);
}
const std::wstring& GpuGraph::adapterName() const noexcept { return state_->adapterLabel; }
std::size_t GpuGraph::dispatchCount() const noexcept { return state_->dispatches.size(); }
std::size_t GpuGraph::activationArenaBytes() const noexcept { return static_cast<std::size_t>(state_->arena->GetDesc().Width); }

} // namespace vaporlock::vl
