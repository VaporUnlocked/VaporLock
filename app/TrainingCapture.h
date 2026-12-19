#pragma once

#include <algorithm>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <memory>
#include <vector>

namespace vaporlock::capture { struct TextureFrame; }

namespace vaporlock::collection {

inline constexpr int kSampleAxisLimit = 16384;
inline constexpr std::size_t kSamplePixelLimit = 16777216;

struct SampleSize {
    int width = 0, height = 0;
    bool custom() const { return width != 0 || height != 0; }
};

struct SampleRequest {
    using Time = std::chrono::steady_clock::time_point;
    SampleSize size;
    Time notBefore{};
    bool due(Time observed) const { return size.custom() && observed >= notBefore; }
};

struct CropRect {
    int left = 0, top = 0, width = 0, height = 0;
    bool empty() const { return width <= 0 || height <= 0; }
    bool operator==(const CropRect&) const = default;
};

struct SamplePixels {
    // Uses the same origin as the detection crop. A matching crop shares the
    // detection pixels and an empty crop means no native sample is available.
    CropRect area;
    std::vector<unsigned char> bgra;
    bool requested = false;
    std::shared_ptr<capture::TextureFrame> texture;
};

inline CropRect enclosingCrop(CropRect first, CropRect second) {
    if (second.empty()) return first;
    const int left = std::min(first.left, second.left), top = std::min(first.top, second.top);
    return {
        left, top, std::max(first.left + first.width, second.left + second.width) - left,
        std::max(first.top + first.height, second.top + second.height) - top
    };
}

inline CropRect sampleCrop(int sourceWidth, int sourceHeight, CropRect detection, SampleSize size) {
    if (!size.custom()) return {};
    const int width = size.width ? size.width : detection.width;
    const int height = size.height ? size.height : detection.height;
    if (width <= 0 || height <= 0 || width > sourceWidth || height > sourceHeight
        || width > kSampleAxisLimit || height > kSampleAxisLimit
        || static_cast<std::size_t>(width) * height > kSamplePixelLimit) return {};
    const CropRect sample{
        std::clamp((2 * detection.left + detection.width - width) / 2, 0, sourceWidth - width),
        std::clamp((2 * detection.top + detection.height - height) / 2, 0, sourceHeight - height),
        width, height
    };
    // The shared readback must also fit the memory budget when one crop is
    // wider and the other is taller.
    const auto readback = enclosingCrop(detection, sample);
    return static_cast<std::size_t>(readback.width) * readback.height <= kSamplePixelLimit ? sample : CropRect{};
}

// source points to logical row zero. pitch may be negative for bottom-up video.
inline void copyCropRows(const unsigned char* source, std::int64_t pitch, CropRect readback,
                         CropRect crop, std::vector<unsigned char>& pixels, bool opaque = false) {
    const auto rowBytes = static_cast<std::size_t>(crop.width) * 4;
    pixels.resize(rowBytes * crop.height);
    const auto* first = source + static_cast<std::int64_t>(crop.top - readback.top) * pitch
        + (crop.left - readback.left) * 4;
    if (!opaque && pitch == static_cast<std::int64_t>(rowBytes)) {
        std::memcpy(pixels.data(), first, pixels.size());
        return;
    }
    for (int row = 0; row < crop.height; ++row) {
        auto* target = pixels.data() + static_cast<std::size_t>(row) * rowBytes;
        std::memcpy(target, first + row * pitch, rowBytes);
        if (opaque)
            for (std::size_t position = 3; position < rowBytes; position += 4) target[position] = 255;
    }
}

}
