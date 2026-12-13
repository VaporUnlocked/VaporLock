#pragma once

#include "CpuGraph.h"

#include <optional>

namespace vaporlock::vl {

struct FrameTransform;

struct Detection {
    std::uint32_t classId{};
    float score{};
    float left{};
    float top{};
    float right{};
    float bottom{};
};

struct ContentRect {
    float left{};
    float top{};
    float right{};
    float bottom{};
};

ContentRect visibleContentRect(const FrameTransform& transform) noexcept;

// Heads follow Model::heads order. Coordinates are pixels in the model input.
// Proposals are clipped to the visible content before ranking and suppression.
std::vector<Detection> decodeHeads(const Model& model, std::span<const Tensor> heads, float minimumConfidence,
                                   std::optional<ContentRect> content = std::nullopt);

// Adds the original lead location to each emitted box, in decodeHeads order.
// Voting can refine the box without changing its lead. Cell is a CHW spatial offset.
struct DetectionWithProvenance {
    Detection box;
    std::size_t headIndex{};
    std::size_t cell{};
};

std::vector<DetectionWithProvenance> decodeHeadsWithProvenance(
    const Model& model, std::span<const Tensor> heads, float minimumConfidence,
    std::optional<ContentRect> content = std::nullopt);

} // namespace vaporlock::vl
