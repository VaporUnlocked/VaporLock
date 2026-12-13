#pragma once

#include "CpuGraph.h"
#include "ImagePreparation.h"

#include <cstddef>
#include <memory>

struct ID3D11Texture2D;

namespace vaporlock::vl {

struct GpuAdapterLuid {
    std::uint32_t lowPart{};
    std::int32_t highPart{};
};

// sharedHandle is the NT handle for texture. The lease keeps the source
// contents and handle valid until the consumer has finished with them.
struct LeasedCaptureTexture {
    ID3D11Texture2D* texture{};
    void* sharedHandle{};
    std::shared_ptr<const void> lease;
};

enum class GpuAdapterRequirement { hardware, allowSoftware };

inline constexpr bool supportsGpuTextureExtent(std::uint32_t width, std::uint32_t height) noexcept {
    constexpr std::uint32_t maximumAxis = 16384;
    return width > 0 && width <= maximumAxis && height > 0 && height <= maximumAxis &&
           static_cast<std::uint64_t>(width) * height <= maximumActivationFloats / 3;
}

class GpuGraph {
public:
    explicit GpuGraph(const Model& model, unsigned adapterOrdinal = 0);
    GpuGraph(const Model& model, GpuAdapterLuid adapter);
    GpuGraph(const Model& model, GpuAdapterLuid adapter, GpuAdapterRequirement requirement);
    ~GpuGraph();

    GpuGraph(const GpuGraph&) = delete;
    GpuGraph& operator=(const GpuGraph&) = delete;

    // Results follow Model::heads. An instance serializes concurrent submissions.
    std::vector<Tensor> forwardHeads(std::span<const float> input);
    void prepareTexturePipelines();
    // The BGRA8 texture must have the exact input shape and use a multithread-
    // protected D3D11 immediate context on the selected adapter.
    std::vector<Tensor> forwardTexture(ID3D11Texture2D* bgra);
    // Resize or letterbox a same-adapter BGRA8 texture and report its placement.
    std::vector<Tensor> forwardTexture(ID3D11Texture2D* bgra, bool letterbox, FrameTransform& transform);
    std::vector<Tensor> forwardTexture(LeasedCaptureTexture frame, bool letterbox, FrameTransform& transform,
                                       bool& direct);
    const std::wstring& adapterName() const noexcept;
    std::size_t dispatchCount() const noexcept;
    std::size_t activationArenaBytes() const noexcept;

private:
    struct State;
    std::unique_ptr<State> state_;
};

} // namespace vaporlock::vl
