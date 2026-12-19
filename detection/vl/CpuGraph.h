#pragma once

#include "Model.h"

#include <span>
#include <vector>

namespace vaporlock::vl {

struct Tensor {
    Shape shape;
    std::vector<float> values;
};

// Returns the input as tensor 0, then each operation's output in model order.
std::vector<Tensor> forward(const Model& model, std::span<const float> input);

} // namespace vaporlock::vl
