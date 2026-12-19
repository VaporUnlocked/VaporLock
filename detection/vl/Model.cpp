#include "Model.h"
#include "Wire.h"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <string_view>

namespace vaporlock::vl {
namespace {

void require(bool condition, const char* message) {
    if (!condition) {
        throw ModelError(message);
    }
}

std::size_t multiply(std::size_t left, std::size_t right) {
    require(right != 0 && left <= std::numeric_limits<std::size_t>::max() / right,
            "Invalid or overflowing VL tensor shape");
    return left * right;
}

std::size_t activationSize(const Shape& shape) {
    require(shape.channels <= wire::maximumAxis && shape.height <= wire::maximumAxis &&
                shape.width <= wire::maximumAxis,
            "VL tensor dimension exceeds the limit");
    const auto count = shape.elements();
    require(count <= maximumActivationFloats, "VL tensor exceeds the activation limit");
    return count;
}

bool validLabel(std::string_view label) {
    if (label.empty() || label.size() > wire::maximumClassBytes) {
        return false;
    }
    for (std::size_t index = 0; index < label.size();) {
        const auto first = static_cast<unsigned char>(label[index++]);
        std::uint32_t code = first;
        std::size_t trailing = 0;
        std::uint32_t minimum = 0;
        if (first >= 0xc2u && first <= 0xdfu) {
            code = first & 0x1fu;
            trailing = 1;
            minimum = 0x80u;
        } else if (first >= 0xe0u && first <= 0xefu) {
            code = first & 0x0fu;
            trailing = 2;
            minimum = 0x800u;
        } else if (first >= 0xf0u && first <= 0xf4u) {
            code = first & 0x07u;
            trailing = 3;
            minimum = 0x10000u;
        } else if (first >= 0x80u) {
            return false;
        }
        if (trailing > label.size() - index) {
            return false;
        }
        for (std::size_t byte = 0; byte < trailing; ++byte) {
            const auto next = static_cast<unsigned char>(label[index++]);
            if ((next & 0xc0u) != 0x80u) {
                return false;
            }
            code = (code << 6u) | (next & 0x3fu);
        }
        if (code < minimum || code > 0x10ffffu ||
            (code >= 0xd800u && code <= 0xdfffu) ||
            code < 0x20u || (code >= 0x7fu && code <= 0x9fu)) {
            return false;
        }
    }
    return true;
}

bool probability(float value) {
    return std::isfinite(value) && value >= 0.f && value <= 1.f;
}

void validateCalibration(const Calibration& calibration) {
    require(probability(calibration.confidence), "Invalid VL confidence");
    require(std::isfinite(calibration.nmsIou) && calibration.nmsIou > 0.f &&
                calibration.nmsIou < 1.f,
            "Invalid VL NMS IoU");
    require(calibration.voteIou == 0.f ||
                (std::isfinite(calibration.voteIou) &&
                 calibration.voteIou >= calibration.nmsIou && calibration.voteIou < 1.f),
            "Invalid VL voting IoU");
    require(probability(calibration.qualityPower) && probability(calibration.consensusWeight),
            "Invalid VL score calibration");
}

std::uint64_t convolutionAxis(std::uint32_t input, const Operation& operation) {
    const auto padded = static_cast<std::uint64_t>(input) + 2ull * operation.padding;
    require(padded >= operation.kernel, "VL convolution kernel exceeds padded input");
    return (padded - operation.kernel) / operation.stride + 1;
}

bool finiteWeights(const std::vector<float>& values) {
    return std::all_of(values.begin(), values.end(), [](float value) { return std::isfinite(value); });
}

void validateConvolution(const Shape& input, const Operation& operation, std::size_t outputCount,
                         std::size_t& parameterCount, std::uint64_t& convolutionMacs) {
    require(operation.kernel > 0 && operation.kernel <= wire::maximumAxis &&
                operation.stride > 0 && operation.stride <= wire::maximumAxis &&
                operation.padding <= wire::maximumAxis && operation.groups > 0,
            "Invalid VL convolution geometry");
    const auto& output = operation.output;
    require(input.channels % operation.groups == 0 && output.channels % operation.groups == 0,
            "Invalid VL convolution groups");
    require(output.height == convolutionAxis(input.height, operation) &&
                output.width == convolutionAxis(input.width, operation),
            "Invalid VL convolution output shape");
    const auto weightsPerChannel = multiply(multiply(input.channels / operation.groups,
                                                      operation.kernel), operation.kernel);
    const auto count = multiply(weightsPerChannel, output.channels);
    require(operation.weights.size() == count && operation.bias.size() == output.channels,
            "Invalid VL convolution parameter count");

    constexpr auto maximumParameters = maximumModelBytes / sizeof(float);
    require(count <= maximumParameters - parameterCount &&
                output.channels <= maximumParameters - parameterCount - count,
            "VL convolution parameters exceed the file limit");
    parameterCount += count + output.channels;
    require(weightsPerChannel <= (wire::maximumConvolutionMacs - convolutionMacs) / outputCount,
            "VL convolution work exceeds the model limit");
    convolutionMacs += static_cast<std::uint64_t>(weightsPerChannel) * outputCount;
    require(finiteWeights(operation.weights) && finiteWeights(operation.bias),
            "Nonfinite VL convolution parameter");
}

class Reader {
public:
    explicit Reader(std::span<const std::byte> data) : m_data(data) {}

    std::size_t remaining() const { return m_data.size() - m_offset; }

    std::span<const std::byte> take(std::size_t count) {
        require(count <= remaining(), "Truncated VL model");
        const auto bytes = m_data.subspan(m_offset, count);
        m_offset += count;
        return bytes;
    }

    std::uint32_t word() {
        const auto bytes = take(4);
        return wire::readWord(std::span<const std::byte, 4>(bytes.data(), bytes.size()));
    }

    float real() { return std::bit_cast<float>(word()); }

    Shape shape() { return {word(), word(), word()}; }

    std::size_t count(std::size_t maximum, const char* message) {
        const auto value = word();
        require(value > 0 && value <= maximum, message);
        return value;
    }

    std::vector<float> values(std::size_t count) {
        require(count <= remaining() / sizeof(float), "Truncated VL convolution parameters");
        std::vector<float> result(count);
        for (auto& value : result) {
            value = real();
        }
        return result;
    }

private:
    std::span<const std::byte> m_data;
    std::size_t m_offset{};
};

Operation readOperation(Reader& reader) {
    Operation operation;
    operation.code = static_cast<OpCode>(std::to_integer<std::uint8_t>(reader.take(1)[0]));
    require(operation.code >= OpCode::convolution && operation.code <= OpCode::nearestResize,
            "Unknown VL operation");
    operation.output = reader.shape();
    const auto inputs = reader.count(maximumOperationCount, "Invalid VL operation input count");
    require(inputs <= reader.remaining() / sizeof(std::uint32_t), "Truncated VL operation inputs");
    operation.inputs.resize(inputs);
    for (auto& tensor : operation.inputs) {
        tensor = reader.word();
    }
    if (operation.code == OpCode::convolution) {
        operation.kernel = reader.word();
        operation.stride = reader.word();
        operation.padding = reader.word();
        operation.groups = reader.word();
        const auto weights = reader.word();
        const auto bias = reader.word();
        const auto available = reader.remaining() / sizeof(float);
        require(weights <= available && bias <= available - weights,
                "Truncated VL convolution parameters");
        operation.weights = reader.values(weights);
        operation.bias = reader.values(bias);
    }
    return operation;
}

} // namespace

std::size_t Shape::elements() const {
    require(channels != 0, "Invalid VL tensor shape");
    return multiply(multiply(channels, height), width);
}

const Shape& tensorShape(const Model& model, std::uint32_t tensor) {
    if (tensor == 0) {
        return model.input;
    }
    require(tensor <= model.operations.size(), "VL tensor ID is out of range");
    return model.operations[tensor - 1].output;
}

void validate(const Model& model) {
    require(model.input.channels == 3, "VL image input must have three channels");
    auto activationCount = activationSize(model.input);
    require(!model.classes.empty() && model.classes.size() <= maximumClassCount,
            "Invalid VL class count");
    for (std::size_t index = 0; index < model.classes.size(); ++index) {
        const auto& label = model.classes[index];
        const auto previousEnd = model.classes.begin() + index;
        require(validLabel(label), "Invalid UTF-8 VL class label");
        require(std::find(model.classes.begin(), previousEnd, label) == previousEnd,
                "Duplicate VL class label");
    }
    validateCalibration(model.calibration);

    require(!model.operations.empty() && model.operations.size() <= maximumOperationCount,
            "Invalid VL operation count");
    std::size_t parameterCount = 0;
    std::uint64_t convolutionMacs = 0;
    for (std::size_t index = 0; index < model.operations.size(); ++index) {
        const auto& operation = model.operations[index];
        const auto& output = operation.output;
        const auto outputCount = activationSize(output);
        require(outputCount <= maximumActivationFloats - activationCount,
                "VL graph exceeds the cumulative activation limit");
        activationCount += outputCount;
        require(!operation.inputs.empty() && operation.inputs.size() <= maximumOperationCount,
                "Invalid VL operation input count");
        for (const auto tensor : operation.inputs) {
            require(tensor <= index, "VL operation reads a later tensor");
        }
        const auto& input = tensorShape(model, operation.inputs.front());
        if (operation.code != OpCode::convolution) {
            require(operation.kernel == 0 && operation.stride == 0 && operation.padding == 0 &&
                        operation.groups == 0 && operation.weights.empty() && operation.bias.empty(),
                    "Convolution fields are set on another VL operation");
        }

        switch (operation.code) {
        case OpCode::convolution:
            require(operation.inputs.size() == 1, "VL convolution needs one input");
            validateConvolution(input, operation, outputCount, parameterCount, convolutionMacs);
            break;
        case OpCode::relu:
            require(operation.inputs.size() == 1 && output == input, "Invalid VL ReLU shape");
            break;
        case OpCode::add:
            require(operation.inputs.size() == 2 && output == input &&
                        output == tensorShape(model, operation.inputs[1]),
                    "Invalid VL addition shape");
            break;
        case OpCode::concatenate: {
            require(operation.inputs.size() >= 2, "VL concatenation needs at least two inputs");
            std::uint64_t channels = 0;
            for (const auto tensor : operation.inputs) {
                const auto& source = tensorShape(model, tensor);
                require(source.height == output.height && source.width == output.width,
                        "Invalid VL concatenation spatial shape");
                channels += source.channels;
            }
            require(channels == output.channels, "Invalid VL concatenation channel count");
            break;
        }
        case OpCode::nearestResize:
            require(operation.inputs.size() == 1 && output.channels == input.channels,
                    "Invalid VL nearest-neighbor shape");
            break;
        default:
            throw ModelError("Unknown VL operation");
        }
    }

    require(!model.heads.empty() && model.heads.size() <= wire::maximumHeads,
            "Invalid VL detection head count");
    for (std::size_t index = 0; index < model.heads.size(); ++index) {
        const auto& head = model.heads[index];
        require(head.tensor != 0 && head.stride > 0, "Invalid VL detection head reference");
        const auto& output = tensorShape(model, head.tensor);
        require(output.channels == model.classes.size() + 5 &&
                    model.input.height % head.stride == 0 &&
                    model.input.width % head.stride == 0 &&
                    output.height == model.input.height / head.stride &&
                    output.width == model.input.width / head.stride,
                "Invalid VL detection head shape");
        const auto previousEnd = model.heads.begin() + index;
        require(std::none_of(model.heads.begin(), previousEnd, [&](const Head& previous) {
                    return head.tensor == previous.tensor || head.stride == previous.stride;
                }),
                "Duplicate VL detection head");
    }
}

Model decodeModel(std::span<const std::byte> data) {
    require(data.size() >= wire::headerBytes && data.size() <= maximumModelBytes,
            "Invalid VL model file size");
    Reader reader(data);
    const auto magic = reader.take(wire::magic.size());
    require(std::equal(magic.begin(), magic.end(), wire::magic.begin()), "Invalid VL model magic");
    require(reader.word() == formatVersion, "Unsupported VL model version");
    require(reader.word() == data.size(), "VL model size does not match its header");
    require(reader.word() == wire::crc32(data.subspan(wire::headerBytes)),
            "VL model checksum mismatch");

    Model model;
    model.input = reader.shape();
    model.calibration = {reader.real(), reader.real(), reader.real(), reader.real(), reader.real()};
    const auto classes = reader.count(maximumClassCount, "Invalid VL class count");
    model.classes.reserve(classes);
    for (std::size_t index = 0; index < classes; ++index) {
        const auto size = reader.count(wire::maximumClassBytes, "Invalid VL class label length");
        const auto label = reader.take(size);
        model.classes.emplace_back(reinterpret_cast<const char*>(label.data()), label.size());
    }

    const auto operations = reader.count(maximumOperationCount, "Invalid VL operation count");
    model.operations.reserve(operations);
    for (std::size_t index = 0; index < operations; ++index) {
        model.operations.push_back(readOperation(reader));
    }

    const auto heads = reader.count(wire::maximumHeads, "Invalid VL detection head count");
    model.heads.reserve(heads);
    for (std::size_t index = 0; index < heads; ++index) {
        model.heads.push_back({reader.word(), reader.word()});
    }
    require(reader.remaining() == 0, "Unexpected data after VL model");
    validate(model);
    return model;
}

std::vector<std::byte> wire::readModelBytes(const std::filesystem::path& file) {
    std::ifstream stream(file, std::ios::binary | std::ios::ate);
    require(static_cast<bool>(stream), "Cannot open VL model");
    const std::streamoff length = stream.tellg();
    require(length >= static_cast<std::streamoff>(wire::headerBytes) &&
                length <= static_cast<std::streamoff>(maximumModelBytes),
            "Invalid VL model file size");
    std::vector<std::byte> data(static_cast<std::size_t>(length));
    stream.seekg(0);
    stream.read(reinterpret_cast<char*>(data.data()), static_cast<std::streamsize>(data.size()));
    require(static_cast<bool>(stream) && stream.peek() == std::char_traits<char>::eof() &&
                !stream.bad(),
            "Cannot read complete VL model");
    return data;
}

Model loadModel(const std::filesystem::path& file) {
    return decodeModel(wire::readModelBytes(file));
}

} // namespace vaporlock::vl
