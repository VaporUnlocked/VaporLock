#pragma once

#include "Model.h"

namespace vaporlock::vl {

struct BgraFrameView {
    std::span<const std::uint8_t> pixels;
    std::uint32_t width{};
    std::uint32_t height{};
    // Zero denotes tightly packed rows. Row padding and alpha are ignored.
    std::size_t rowStrideBytes{};
};

struct FrameTransform {
    std::uint32_t resizedWidth{};
    std::uint32_t resizedHeight{};
    std::uint32_t padX{};
    std::uint32_t padY{};
    double sourcePerPixelX{};
    double sourcePerPixelY{};
    std::uint32_t sourceWidth{};
    std::uint32_t sourceHeight{};
};

FrameTransform frameTransformFor(std::uint32_t sourceWidth, std::uint32_t sourceHeight, Shape target, bool letterbox);

// Reuse one workspace for repeated frames on the same thread. The tensor is
// normalized planar RGB, resized with half-pixel bilinear sampling.
class FramePreparer {
public:
    explicit FramePreparer(std::size_t reservedColumns = 0);
    FrameTransform prepareFrame(BgraFrameView frame, Shape target, bool letterbox, std::vector<float>& chw);

private:
    struct AxisSample {
        std::size_t lower;
        std::size_t upper;
        float fraction;
    };

    static AxisSample sampleAxis(std::uint32_t index, double sourcePerPixel, std::uint32_t sourceExtent);
    static float interpolate(const std::uint8_t* upper, const std::uint8_t* lower, const AxisSample& column,
                             float vertical, std::size_t channel);
    std::vector<AxisSample> columns_;
};

FrameTransform prepareFrame(BgraFrameView frame, Shape target, bool letterbox, std::vector<float>& chw);

} // namespace vaporlock::vl
