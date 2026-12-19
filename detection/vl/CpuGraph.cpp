#include "CpuGraph.h"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <utility>

namespace vaporlock::vl {
namespace {

std::size_t chw(const Shape& shape, std::size_t channel, std::size_t y, std::size_t x) {
    return (channel * shape.height + y) * shape.width + x;
}

void convolve(const Operation& operation, const Tensor& source, Tensor& output) {
    const auto& in = source.shape;
    const auto& out = output.shape;
    const auto inputPerGroup = in.channels / operation.groups;
    const auto outputPerGroup = out.channels / operation.groups;
    const auto kernel = std::size_t(operation.kernel);

    for (std::size_t channel = 0; channel < out.channels; ++channel) {
        const auto firstInput = channel / outputPerGroup * inputPerGroup;
        for (std::size_t y = 0; y < out.height; ++y) {
            const auto top = std::int64_t(y) * operation.stride - operation.padding;
            for (std::size_t x = 0; x < out.width; ++x) {
                const auto left = std::int64_t(x) * operation.stride - operation.padding;
                float sum = operation.bias[channel];
                for (std::size_t localInput = 0; localInput < inputPerGroup; ++localInput) {
                    const auto firstWeight = (channel * inputPerGroup + localInput) * kernel * kernel;
                    for (std::size_t ky = 0; ky < kernel; ++ky) {
                        const auto sourceY = top + std::int64_t(ky);
                        if (sourceY < 0 || sourceY >= in.height) continue;
                        for (std::size_t kx = 0; kx < kernel; ++kx) {
                            const auto sourceX = left + std::int64_t(kx);
                            if (sourceX < 0 || sourceX >= in.width) continue;
                            const auto inputIndex = chw(in, firstInput + localInput,
                                std::size_t(sourceY), std::size_t(sourceX));
                            sum += source.values[inputIndex] * operation.weights[firstWeight + ky * kernel + kx];
                        }
                    }
                }
                output.values[chw(out, channel, y, x)] = sum;
            }
        }
    }
}

void resize(const Tensor& source, Tensor& output) {
    const auto& in = source.shape;
    const auto& out = output.shape;
    for (std::size_t channel = 0; channel < out.channels; ++channel)
        for (std::size_t y = 0; y < out.height; ++y)
            for (std::size_t x = 0; x < out.width; ++x) {
                const auto sourceY = std::uint64_t(y) * in.height / out.height;
                const auto sourceX = std::uint64_t(x) * in.width / out.width;
                output.values[chw(out, channel, y, x)] = source.values[chw(in, channel, sourceY, sourceX)];
            }
}

} // namespace

std::vector<Tensor> forward(const Model& model, std::span<const float> input) {
    validate(model);
    if (input.size() != model.input.elements()) throw ModelError("CPU input data does not match its .vl shape.");

    std::vector<Tensor> tensors;
    tensors.reserve(model.operations.size() + 1);
    tensors.push_back({model.input, std::vector<float>(input.begin(), input.end())});
    for (const auto& operation : model.operations) {
        const auto& first = tensors[operation.inputs.front()];
        Tensor output{operation.output, std::vector<float>(operation.output.elements())};
        switch (operation.code) {
            case OpCode::convolution:
                convolve(operation, first, output);
                break;
            case OpCode::relu:
                std::transform(first.values.begin(), first.values.end(), output.values.begin(),
                    [](float value) { return std::max(value, 0.0f); });
                break;
            case OpCode::add: {
                const auto& second = tensors[operation.inputs[1]];
                for (std::size_t i = 0; i < output.values.size(); ++i)
                    output.values[i] = first.values[i] + second.values[i];
                break;
            }
            case OpCode::concatenate: {
                auto destination = output.values.begin();
                for (const auto inputId : operation.inputs) {
                    const auto& source = tensors[inputId].values;
                    destination = std::copy(source.begin(), source.end(), destination);
                }
                break;
            }
            case OpCode::nearestResize:
                resize(first, output);
                break;
        }
        tensors.push_back(std::move(output));
    }
    return tensors;
}

} // namespace vaporlock::vl
