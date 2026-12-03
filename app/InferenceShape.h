#pragma once

#include <cstddef>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <vector>

namespace vaporlock::inference {

struct DynamicImageAxes {
    bool width = false;
    bool height = false;
    bool channelsLast = false;
};

inline DynamicImageAxes dynamicImageAxes(const std::vector<std::int64_t>& shape) {
    if (shape.size() != 4) return {};
    if (shape[1] == 3) return {shape[3] <= 0, shape[2] <= 0};
    if (shape[3] == 3) return {shape[2] <= 0, shape[1] <= 0, true};
    return {};
}

inline std::size_t checkedTensorElements(const std::int64_t* dimensions, std::size_t count) {
    std::size_t elements = 1;
    for (std::size_t i = 0; i < count; ++i) {
        if (dimensions[i] <= 0 || static_cast<std::uint64_t>(dimensions[i]) >
                std::numeric_limits<std::size_t>::max() / elements)
            throw std::invalid_argument("Inference tensor dimensions are invalid.");
        elements *= static_cast<std::size_t>(dimensions[i]);
    }
    // Conservative element bound covers up to 1 GiB even for float64/int64.
    if (elements > 128U * 1024U * 1024U)
        throw std::invalid_argument("Inference tensor exceeds the supported allocation bound.");
    return elements;
}

} // namespace vaporlock::inference
