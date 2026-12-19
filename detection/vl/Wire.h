#pragma once

#include "Model.h"

#include <array>
#include <bit>
#include <limits>

namespace vaporlock::vl::wire {

// Version 1 uses unsigned little-endian u32 and little-endian IEEE-754 f32.
// Header: 8 magic bytes, u32 version, u32 total file bytes, u32 CRC-32/ISO-HDLC
// of the payload. The CRC detects accidental corruption, not authenticity.
//
// Payload in order:
//   u32 input channels, height, width
//   f32 confidence, NMS IoU, voting IoU, quality power, consensus weight
//   u32 class count, followed by (u32 UTF-8 byte count, UTF-8 bytes) for each
//   u32 operation count, followed by operation records in execution order
//   u32 head count, followed by (u32 tensor id, u32 stride) for each
//
// Each operation record is u8 opcode, u32 output channels, height, width,
// u32 input count, and a u32 tensor id per input. A convolution then has
// u32 kernel, stride, padding, groups, weight count, bias count, followed by
// all f32 weights in OIHW order and all f32 biases. No padding is inserted.
// IDs advance from zero (input); each reference must point to an earlier ID.
// Resize uses source coordinate floor(destination * input size / output size).
inline constexpr std::array<std::byte, 8> magic{
    std::byte{'V'}, std::byte{'L'}, std::byte{'P'}, std::byte{'K'},
    std::byte{'G'}, std::byte{0x0d}, std::byte{0x0a}, std::byte{0x1a}};
inline constexpr std::size_t versionOffset = magic.size();
inline constexpr std::size_t lengthOffset = versionOffset + 4;
inline constexpr std::size_t checksumOffset = lengthOffset + 4;
inline constexpr std::size_t headerBytes = checksumOffset + 4;
inline constexpr std::size_t maximumClassBytes = 128;
inline constexpr std::size_t maximumHeads = 16;
inline constexpr std::uint32_t maximumAxis = 16384;
inline constexpr std::uint64_t maximumConvolutionMacs = 4ull * 1024 * 1024 * 1024;

std::vector<std::byte> readModelBytes(const std::filesystem::path& file);

static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);

inline constexpr auto crcTable = [] {
    std::array<std::uint32_t, 256> table{};
    for (std::uint32_t index = 0; index < table.size(); ++index) {
        auto remaining = index;
        for (int bit = 0; bit < 8; ++bit) {
            const auto mask = 0u - (remaining & 1u);
            remaining = (remaining >> 1u) ^ (0xedb88320u & mask);
        }
        table[index] = remaining;
    }
    return table;
}();

inline std::uint32_t crc32(std::span<const std::byte> data) {
    std::uint32_t remaining = 0xffffffffu;
    for (auto value : data) {
        const auto index = (remaining ^ std::to_integer<std::uint32_t>(value)) & 0xffu;
        remaining = (remaining >> 8u) ^ crcTable[index];
    }
    return remaining ^ 0xffffffffu;
}

inline std::uint32_t readWord(std::span<const std::byte, 4> bytes) {
    std::uint32_t value = 0;
    for (std::size_t index = 0; index < bytes.size(); ++index) {
        value |= std::to_integer<std::uint32_t>(bytes[index]) << (index * 8);
    }
    return value;
}

inline void writeWord(std::span<std::byte, 4> bytes, std::uint32_t value) {
    for (std::size_t index = 0; index < bytes.size(); ++index) {
        bytes[index] = static_cast<std::byte>((value >> (index * 8)) & 0xffu);
    }
}

} // namespace vaporlock::vl::wire
