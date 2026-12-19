#include "detection/vl/CustomerModel.h"
#include "detection/vl/Wire.h"

#include <windows.h>
#include <bcrypt.h>

#include <array>
#include <chrono>
#include <fstream>
#include <iostream>
#include <string_view>

using namespace vaporlock::vl;

namespace {

void check(bool result, const char* message) {
    if (!result) throw std::runtime_error(message);
}

struct Fixture {
    const std::filesystem::path directory = std::filesystem::temp_directory_path() /
        ("vl-customer-model-" + std::to_string(GetCurrentProcessId()) + "-" +
         std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    const std::filesystem::path model = directory / "model.vl";
    const std::filesystem::path otherModel = directory / "private.vl";
    const std::filesystem::path manifest = directory / "model.json";

    Fixture() { check(std::filesystem::create_directory(directory), "Cannot create test fixture directory"); }
    ~Fixture() {
        std::error_code error;
        std::filesystem::remove(manifest, error);
        std::filesystem::remove(model, error);
        std::filesystem::remove(otherModel, error);
        std::filesystem::remove(directory, error);
    }
};

std::vector<std::byte> makeModel(float confidence, bool large = false) {
    std::vector<std::byte> bytes(wire::magic.begin(), wire::magic.end());
    auto word = [&](std::uint32_t value) {
        const auto offset = bytes.size();
        bytes.resize(offset + 4);
        wire::writeWord(std::span<std::byte, 4>(bytes.data() + offset, 4), value);
    };
    auto real = [&](float value) { word(std::bit_cast<std::uint32_t>(value)); };
    auto shape = [&](std::uint32_t channels) { word(channels); word(1); word(2); };
    word(formatVersion);
    word(0);
    word(0);
    shape(3);
    real(confidence);
    real(0.65f);
    real(0);
    real(0);
    real(0);
    word(1);
    const std::uint32_t labelBytes = large ? 77 : 1;
    word(labelBytes);
    bytes.resize(bytes.size() + labelBytes, std::byte{'x'});
    word(large ? 3 : 1);
    auto convolution = [&](std::uint32_t inputTensor, std::uint32_t inputChannels, std::uint32_t outputChannels) {
        bytes.push_back(static_cast<std::byte>(OpCode::convolution));
        shape(outputChannels);
        word(1);
        word(inputTensor);
        word(1);
        word(1);
        word(0);
        word(1);
        const auto weightCount = inputChannels * outputChannels;
        word(weightCount);
        word(outputChannels);
        bytes.resize(bytes.size() + static_cast<std::size_t>(weightCount + outputChannels) * sizeof(float));
    };
    if (large) {
        // Together with the label length above, these dimensions place the
        // complete v1 file exactly at the 15 MiB boundary.
        convolution(0, 3, 1878);
        convolution(1, 1878, 2082);
        convolution(2, 2082, 6);
    } else {
        convolution(0, 3, 6);
    }
    word(1); // One detection head with stride 1.
    word(large ? 3 : 1);
    word(1);
    wire::writeWord(std::span<std::byte, 4>(bytes.data() + wire::lengthOffset, 4),
                    static_cast<std::uint32_t>(bytes.size()));
    wire::writeWord(std::span<std::byte, 4>(bytes.data() + wire::checksumOffset, 4),
                    wire::crc32(std::span<const std::byte>(bytes).subspan(wire::headerBytes)));
    return bytes;
}

void write(const std::filesystem::path& path, std::string_view content) {
    std::ofstream output(path, std::ios::binary);
    check(static_cast<bool>(output.write(content.data(), static_cast<std::streamsize>(content.size()))),
          "Cannot write test artifact");
}

void write(const std::filesystem::path& path, const std::vector<std::byte>& data) {
    write(path, std::string_view(reinterpret_cast<const char*>(data.data()), data.size()));
}

std::string hexDigest(std::vector<std::byte>& data) {
    std::array<UCHAR, 32> digest{};
    check(BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, reinterpret_cast<PUCHAR>(data.data()),
                     static_cast<ULONG>(data.size()), digest.data(), static_cast<ULONG>(digest.size())) == 0,
          "Cannot hash the test fixture");
    constexpr std::string_view hex = "0123456789abcdef";
    std::string result;
    for (auto byte : digest) {
        result += hex[byte >> 4];
        result += hex[byte & 15];
    }
    return result;
}

std::string releaseManifest(std::string_view sha256, std::size_t bytes, std::string_view width = "2",
                            std::string_view version = "1", std::string_view name = "model.vl") {
    // Key order is intentionally independent of the private publisher.
    return "{\n  \"file\":\"" + std::string(name) +
           "\", \"input_width\":" + std::string(width) +
           ", \"sha256\":\"" + std::string(sha256) +
           "\", \"format_version\":" + std::string(version) +
           ", \"input_height\":1, \"bytes\":" + std::to_string(bytes) +
           ", \"schema\":\"vl-customer-model-v1\"\n}\n";
}

void expectRejection(const std::filesystem::path& path, std::string_view message) {
    try {
        static_cast<void>(loadCustomerModel(path));
    } catch (const ModelError& error) {
        if (std::string_view(error.what()).find(message) != std::string_view::npos) return;
        throw;
    }
    throw std::runtime_error("A mismatched .vl release pair was accepted");
}

} // namespace

int main() try {
    Fixture fixture;
    auto approved = makeModel(0.25f);
    const auto other = makeModel(0.75f);
    check(approved.size() == other.size(), "The replacement must retain the same file size");
    const auto digest = hexDigest(approved);
    write(fixture.model, approved);
    write(fixture.otherModel, other);
    check(loadCustomerModel(fixture.model).calibration.confidence == 0.25f,
          "A standalone model.vl was not loaded");
    write(fixture.manifest, "{\"schema\":\"unrelated-metadata\",\"nested\":{\"schema\":\"vl-customer-model-v1\"}}");
    check(loadCustomerModel(fixture.model).calibration.confidence == 0.25f,
          "Unrelated metadata was treated as the .vl manifest");
    const auto validManifest = releaseManifest(digest, approved.size());
    write(fixture.manifest, "\xef\xbb\xbf" + validManifest);
    check(loadCustomerModel(fixture.model).input.width == 2, "A verified .vl pair did not load");

    write(fixture.model, other);
    check(loadModel(fixture.model).calibration.confidence == 0.75f, "The substitute model must be valid by itself");
    expectRejection(fixture.model, "SHA-256");
    check(loadCustomerModel(fixture.otherModel).calibration.confidence == 0.75f,
          "The canonical manifest was applied to another standalone .vl");
    write(fixture.model, approved);
    write(fixture.manifest, releaseManifest(digest, approved.size() + 4));
    expectRejection(fixture.model, "byte count");
    write(fixture.manifest, releaseManifest(digest, approved.size(), "1"));
    expectRejection(fixture.model, "input dimensions");
    write(fixture.manifest, releaseManifest(digest, approved.size(), "1.25"));
    expectRejection(fixture.model, "numeric field");
    write(fixture.manifest, releaseManifest(digest, approved.size(), "2", "2"));
    expectRejection(fixture.model, "numeric field");
    write(fixture.manifest, releaseManifest(digest, approved.size(), "2", "1", "../model.vl"));
    expectRejection(fixture.model, "does not name");
    write(fixture.manifest, "{\"schema\":\"vl-customer-model-v1\",\n");
    expectRejection(fixture.model, "Malformed or unreadable");
    write(fixture.manifest, "{\"schema\":\"vl-customer-model-v2\"}");
    expectRejection(fixture.model, "Unsupported");
    write(fixture.manifest, validManifest + std::string(16 * 1024, ' '));
    expectRejection(fixture.model, "Malformed or unreadable");

    auto largerModel = makeModel(0.25f, true);
    check(largerModel.size() == 15 * 1024 * 1024, "The larger fixture must sit exactly at the size limit");
    write(fixture.model, largerModel);
    write(fixture.manifest, releaseManifest(hexDigest(largerModel), largerModel.size()));
    check(loadCustomerModel(fixture.model).operations.size() == 3, "The verified larger model was not loaded");
    std::filesystem::resize_file(fixture.model, 15 * 1024 * 1024 + 1);
    expectRejection(fixture.model, "Invalid VL model file size");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
