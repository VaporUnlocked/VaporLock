#include "ImagePreparation.h"
#include "Wire.h"

#include <algorithm>
#include <cmath>
#include <limits>

#if defined(_M_X64) || defined(__SSE2__) || (defined(_M_IX86_FP) && _M_IX86_FP >= 2)
#include <cstring>
#include <emmintrin.h>
#define VL_PREPARE_SSE2 1
#endif

namespace vaporlock::vl {
namespace {

constexpr std::size_t bytesPerPixel = 4;
constexpr float inverse255 = 1.f / 255.f;
constexpr float letterboxValue = 114.f * inverse255;

#if defined(VL_PREPARE_SSE2)
inline __m128 expandBgra(const std::uint8_t* pixel, __m128i zero) {
    std::int32_t packed;
    std::memcpy(&packed, pixel, sizeof(packed));
    const auto bytes = _mm_cvtsi32_si128(packed);
    const auto words = _mm_unpacklo_epi8(bytes, zero);
    return _mm_cvtepi32_ps(_mm_unpacklo_epi16(words, zero));
}
#endif

std::size_t strideFor(BgraFrameView frame) {
    constexpr auto max = std::numeric_limits<std::size_t>::max();
    if (frame.width == 0 || frame.height == 0 || frame.width > max / bytesPerPixel) {
        throw ModelError("Invalid .vl BGRA frame dimensions");
    }
    const auto rowBytes = static_cast<std::size_t>(frame.width) * bytesPerPixel;
    const std::size_t stride = frame.rowStrideBytes == 0 ? rowBytes : frame.rowStrideBytes;
    const auto priorRows = static_cast<std::size_t>(frame.height - 1);
    if (stride < rowBytes || priorRows > (max - rowBytes) / stride ||
        frame.pixels.size() < priorRows * stride + rowBytes) {
        throw ModelError("Invalid .vl BGRA buffer size or row stride");
    }
    return stride;
}

} // namespace

FrameTransform frameTransformFor(std::uint32_t sourceWidth, std::uint32_t sourceHeight, Shape target, bool letterbox) {
    if (sourceWidth == 0 || sourceHeight == 0 || target.width == 0 || target.height == 0)
        throw ModelError("Invalid .vl frame transform dimensions");
    auto width = target.width;
    auto height = target.height;
    if (letterbox) {
        const double ratio = std::min(static_cast<double>(target.width) / sourceWidth,
                                      static_cast<double>(target.height) / sourceHeight);
        width = static_cast<std::uint32_t>(std::clamp(std::round(sourceWidth * ratio), 1., double(target.width)));
        height = static_cast<std::uint32_t>(std::clamp(std::round(sourceHeight * ratio), 1., double(target.height)));
    }
    return {width, height, (target.width - width) / 2, (target.height - height) / 2,
            static_cast<double>(sourceWidth) / width, static_cast<double>(sourceHeight) / height,
            sourceWidth, sourceHeight};
}

FramePreparer::FramePreparer(std::size_t reservedColumns) {
    if (reservedColumns > wire::maximumAxis) throw ModelError("Invalid .vl image workspace width");
    columns_.reserve(reservedColumns);
}

FramePreparer::AxisSample FramePreparer::sampleAxis(std::uint32_t index, double sourcePerPixel,
                                                   std::uint32_t sourceExtent) {
    const auto last = static_cast<std::size_t>(sourceExtent - 1);
    const double coordinate = std::clamp((index + 0.5) * sourcePerPixel - 0.5, 0., double(last));
    const auto lower = static_cast<std::size_t>(coordinate);
    return {lower, std::min(lower + 1, last), static_cast<float>(coordinate - static_cast<double>(lower))};
}

float FramePreparer::interpolate(const std::uint8_t* upper, const std::uint8_t* lower, const AxisSample& column,
                                 float vertical, std::size_t channel) {
    const auto left = bytesPerPixel * column.lower + channel;
    const auto right = bytesPerPixel * column.upper + channel;
    const float top = static_cast<float>(upper[left]) + column.fraction * (upper[right] - upper[left]);
    const float bottom = static_cast<float>(lower[left]) + column.fraction * (lower[right] - lower[left]);
    return (top + vertical * (bottom - top)) * inverse255;
}

FrameTransform FramePreparer::prepareFrame(BgraFrameView frame, Shape target, bool letterbox, std::vector<float>& chw) {
    if (target.channels != 3 || target.width == 0 || target.height == 0 ||
        target.width > wire::maximumAxis || target.height > wire::maximumAxis) {
        throw ModelError("Invalid .vl image tensor shape");
    }
    const auto elementCount = target.elements();
    if (elementCount > maximumActivationFloats) throw ModelError("Invalid .vl image tensor shape");
    const auto frameStride = strideFor(frame);
    const auto transform = frameTransformFor(frame.width, frame.height, target, letterbox);
    chw.resize(elementCount);
    if (transform.resizedWidth != target.width || transform.resizedHeight != target.height)
        std::fill(chw.begin(), chw.end(), letterboxValue);

    const std::size_t plane = chw.size() / 3;
    float* red = chw.data();
    float* green = red + plane;
    float* blue = green + plane;
    const bool resize = frame.width != transform.resizedWidth || frame.height != transform.resizedHeight;
    if (resize) {
        columns_.resize(transform.resizedWidth);
        for (std::uint32_t x = 0; x < transform.resizedWidth; ++x)
            columns_[x] = sampleAxis(x, transform.sourcePerPixelX, frame.width);
    }

    for (std::uint32_t y = 0; y < transform.resizedHeight; ++y) {
        const auto destination = static_cast<std::size_t>(y + transform.padY) * target.width + transform.padX;
        if (!resize) {
            const auto* source = frame.pixels.data() + static_cast<std::size_t>(y) * frameStride;
            for (std::size_t x = 0; x < transform.resizedWidth; ++x) {
                const auto* pixel = source + bytesPerPixel * x;
                red[destination + x] = pixel[2] * inverse255;
                green[destination + x] = pixel[1] * inverse255;
                blue[destination + x] = pixel[0] * inverse255;
            }
        } else {
            const auto row = sampleAxis(y, transform.sourcePerPixelY, frame.height);
            const auto* upper = frame.pixels.data() + row.lower * frameStride;
            const auto* lower = frame.pixels.data() + row.upper * frameStride;
#if defined(VL_PREPARE_SSE2)
            const auto zero = _mm_setzero_si128();
            const auto vertical = _mm_set1_ps(row.fraction);
            const auto normalization = _mm_set1_ps(inverse255);
            for (std::size_t x = 0; x < transform.resizedWidth; ++x) {
                const auto& column = columns_[x];
                const auto left = bytesPerPixel * column.lower, right = bytesPerPixel * column.upper;
                const auto horizontal = _mm_set1_ps(column.fraction);
                const auto topLeft = expandBgra(upper + left, zero);
                const auto topRight = expandBgra(upper + right, zero);
                const auto bottomLeft = expandBgra(lower + left, zero);
                const auto bottomRight = expandBgra(lower + right, zero);
                const auto top = _mm_add_ps(topLeft, _mm_mul_ps(horizontal, _mm_sub_ps(topRight, topLeft)));
                const auto bottom = _mm_add_ps(bottomLeft, _mm_mul_ps(horizontal, _mm_sub_ps(bottomRight, bottomLeft)));
                const auto pixel = _mm_mul_ps(_mm_add_ps(top, _mm_mul_ps(vertical, _mm_sub_ps(bottom, top))), normalization);
                _mm_store_ss(blue + destination + x, pixel);
                _mm_store_ss(green + destination + x, _mm_shuffle_ps(pixel, pixel, _MM_SHUFFLE(1, 1, 1, 1)));
                _mm_store_ss(red + destination + x, _mm_movehl_ps(pixel, pixel));
            }
#else
            for (std::size_t x = 0; x < transform.resizedWidth; ++x) {
                const auto& column = columns_[x];
                red[destination + x] = interpolate(upper, lower, column, row.fraction, 2);
                green[destination + x] = interpolate(upper, lower, column, row.fraction, 1);
                blue[destination + x] = interpolate(upper, lower, column, row.fraction, 0);
            }
#endif
        }
    }
    return transform;
}

FrameTransform prepareFrame(BgraFrameView frame, Shape target, bool letterbox, std::vector<float>& chw) {
    FramePreparer preparer;
    return preparer.prepareFrame(frame, target, letterbox, chw);
}

} // namespace vaporlock::vl
