#pragma once

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <span>
#include <stdexcept>
#include <string>
#include <vector>

namespace vaporlock::vl {

inline constexpr std::uint32_t formatVersion = 1;
inline constexpr std::size_t maximumModelBytes = 15 * 1024 * 1024;
inline constexpr std::size_t maximumActivationFloats = 32 * 1024 * 1024;
inline constexpr std::size_t maximumOperationCount = 512;
inline constexpr std::size_t maximumClassCount = 256;

class ModelError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

class GpuExecutionError : public ModelError {
public:
    using ModelError::ModelError;
};

struct Shape {
    std::uint32_t channels{};
    std::uint32_t height{};
    std::uint32_t width{};

    std::size_t elements() const;
    bool operator==(const Shape&) const = default;
};

enum class OpCode : std::uint8_t {
    convolution = 1,
    relu = 2,
    add = 3,
    concatenate = 4,
    nearestResize = 5,
};

struct Operation {
    OpCode code{};
    // Tensor zero is the input. Operation i produces tensor i + 1.
    std::vector<std::uint32_t> inputs;
    Shape output;
    // Convolution weights are OIHW, including grouped convolutions.
    std::uint32_t kernel{};
    std::uint32_t stride{};
    std::uint32_t padding{};
    std::uint32_t groups{};
    std::vector<float> weights;
    std::vector<float> bias;
};

struct Head {
    // CHW planes are x offset, y offset, log width, log height, quality, and class logits.
    std::uint32_t tensor{};
    std::uint32_t stride{};
    bool operator==(const Head&) const = default;
};

struct Calibration {
    float confidence{0.25f};
    float nmsIou{0.65f};
    float voteIou{};
    float qualityPower{};
    float consensusWeight{};
    bool operator==(const Calibration&) const = default;
};

struct Model {
    Shape input;
    std::vector<std::string> classes;
    std::vector<Operation> operations;
    std::vector<Head> heads;
    Calibration calibration;
};

const Shape& tensorShape(const Model& model, std::uint32_t tensor);
void validate(const Model& model);
Model decodeModel(std::span<const std::byte> data);
Model loadModel(const std::filesystem::path& file);

} // namespace vaporlock::vl
