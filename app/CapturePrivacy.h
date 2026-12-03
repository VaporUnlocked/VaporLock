#pragma once

#include <algorithm>
#include <array>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace vaporlock::privacy {

// Coordinates are in ten-thousandths of the final capture extent. Outward
// rounding ensures a fractional pixel at any mask edge is covered.
using Mask = std::array<int, 4>;
constexpr int scale = 10000;
constexpr size_t maxMasks = 16;

inline bool parse(const std::wstring& value, std::vector<Mask>& result) {
    std::wistringstream stream(value);
    std::vector<Mask> masks;
    for (;;) {
        stream >> std::ws;
        if (stream.eof()) break;
        Mask mask{};
        if (masks.size() == maxMasks || !(stream >> mask[0] >> mask[1] >> mask[2] >> mask[3])
            || mask[0] < 0 || mask[1] < 0 || mask[2] > scale || mask[3] > scale
            || mask[0] >= mask[2] || mask[1] >= mask[3]) return false;
        masks.push_back(mask);
    }
    result = std::move(masks);
    return true;
}

class Redactor {
    using Span = std::pair<int, int>;
    struct Band {
        int top, bottom;
        std::vector<Span> spans;
    };

public:
    struct Reference {
        int width, height, offsetX, offsetY;
        bool operator==(const Reference&) const = default;
    };

    void apply(std::vector<unsigned char>& pixels, int width, int height, const std::vector<Mask>& masks) {
        apply(pixels, width, height, masks, {width, height, 0, 0});
    }

    // Mask coordinates stay relative to the detection crop. Its pixel origin
    // inside the destination may differ when training uses a separate crop.
    void apply(std::vector<unsigned char>& pixels, int width, int height,
               const std::vector<Mask>& masks, Reference reference) {
        if (width != m_width || height != m_height || masks != m_masks || reference != m_reference)
            prepare(width, height, masks, reference);
        for (const auto& band : m_bands) {
            for (int y = band.top; y < band.bottom; ++y) {
                auto* row = pixels.data() + static_cast<std::size_t>(y) * width * 4;
                for (const auto& [left, right] : band.spans) {
                    auto* pixel = row + left * 4;
                    for (int x = left; x < right; ++x, pixel += 4) {
                        pixel[0] = pixel[1] = pixel[2] = 0;
                        pixel[3] = 255;
                    }
                }
            }
        }
    }

private:
    void prepare(int width, int height, const std::vector<Mask>& masks, Reference reference) {
        std::vector<Mask> rectangles;
        std::vector<int> edges;
        for (const auto& mask : masks) {
            const int left = std::clamp(reference.offsetX + mask[0] * reference.width / scale, 0, width);
            const int right = std::clamp(reference.offsetX + (mask[2] * reference.width + scale - 1) / scale, 0, width);
            const int top = std::clamp(reference.offsetY + mask[1] * reference.height / scale, 0, height);
            const int bottom = std::clamp(reference.offsetY + (mask[3] * reference.height + scale - 1) / scale, 0, height);
            if (left == right || top == bottom) continue;
            rectangles.push_back({left, top, right, bottom});
            edges.push_back(top);
            edges.push_back(bottom);
        }
        std::sort(edges.begin(), edges.end());
        edges.erase(std::unique(edges.begin(), edges.end()), edges.end());
        std::vector<Band> bands;
        for (std::size_t index = 1; index < edges.size(); ++index) {
            Band band{edges[index - 1], edges[index], {}};
            std::vector<Span> spans;
            for (const auto& rect : rectangles) {
                if (rect[1] <= band.top && rect[3] >= band.bottom)
                    spans.emplace_back(rect[0], rect[2]);
            }
            std::sort(spans.begin(), spans.end());
            for (const auto& [left, right] : spans) {
                if (band.spans.empty() || left > band.spans.back().second)
                    band.spans.emplace_back(left, right);
                else
                    band.spans.back().second = std::max(band.spans.back().second, right);
            }
            if (!band.spans.empty()) bands.push_back(std::move(band));
        }
        m_masks = masks;
        m_bands = std::move(bands);
        m_width = width;
        m_height = height;
        m_reference = reference;
    }

    int m_width = 0, m_height = 0;
    Reference m_reference{};
    std::vector<Mask> m_masks;
    std::vector<Band> m_bands;
};

inline void redact(std::vector<unsigned char>& pixels, int width, int height,
                   const std::vector<Mask>& masks) {
    Redactor{}.apply(pixels, width, height, masks);
}

}
