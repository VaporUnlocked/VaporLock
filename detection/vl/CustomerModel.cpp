#include "CustomerModel.h"
#include "Wire.h"

#include <windows.h>
#include <bcrypt.h>
#include <roapi.h>
#include <windows.data.json.h>
#include <wrl/client.h>
#include <wrl/wrappers/corewrappers.h>

#include <array>
#include <fstream>
#include <optional>
#include <string_view>

namespace vaporlock::vl {
namespace {

using ABI::Windows::Data::Json::IJsonObject;
using ABI::Windows::Data::Json::IJsonObjectStatics;
using Microsoft::WRL::ComPtr;
using Microsoft::WRL::Wrappers::HString;
using Microsoft::WRL::Wrappers::HStringReference;

constexpr std::wstring_view schemaPrefix = L"vl-customer-model-";
constexpr std::wstring_view schemaVersion = L"vl-customer-model-v1";
constexpr std::size_t maximumManifestBytes = 16 * 1024;

struct Manifest {
    std::wstring sha256;
    std::size_t bytes;
    std::uint32_t width;
    std::uint32_t height;
};

struct RuntimeApartment {
    HRESULT result = RoInitialize(RO_INIT_MULTITHREADED);
    ~RuntimeApartment() { if (SUCCEEDED(result)) RoUninitialize(); }
};

std::wstring_view view(const HString& text) {
    unsigned length = 0;
    const auto* characters = text.GetRawBuffer(&length);
    return {characters, length};
}

std::size_t readInteger(IJsonObject& object, const wchar_t* key, std::size_t maximum) {
    double value = 0;
    if (FAILED(object.GetNamedNumber(HStringReference(key).Get(), &value)) ||
        !(value >= 1 && value <= static_cast<double>(maximum)) ||
        value != static_cast<double>(static_cast<std::size_t>(value)))
        throw ModelError("Invalid numeric field in .vl release manifest");
    return static_cast<std::size_t>(value);
}

std::optional<Manifest> readManifest(const std::filesystem::path& path) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) {
        std::error_code error;
        if (std::filesystem::exists(path, error) || error)
            throw ModelError("Cannot open the adjacent .vl release manifest");
        return std::nullopt;
    }
    std::array<char, maximumManifestBytes + 1> buffer{};
    stream.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
    if (stream.bad()) throw ModelError("Cannot read the adjacent .vl release manifest");
    std::string_view raw(buffer.data(), static_cast<std::size_t>(stream.gcount()));
    if (raw.starts_with("\xef\xbb\xbf")) raw.remove_prefix(3);
    const auto unrecognized = [&]() -> std::optional<Manifest> {
        if (raw.find("vl-customer-model-") != std::string_view::npos)
            throw ModelError("Malformed or unreadable .vl release manifest");
        return std::nullopt;
    };
    if (raw.empty() || stream.gcount() > static_cast<std::streamsize>(maximumManifestBytes))
        return unrecognized();
    const auto sourceLength = static_cast<int>(raw.size());
    const auto jsonLength = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, raw.data(),
                                                 sourceLength, nullptr, 0);
    if (!jsonLength) return unrecognized();
    std::wstring text(static_cast<std::size_t>(jsonLength), L'\0');
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, raw.data(), sourceLength, text.data(), jsonLength))
        return unrecognized();

    RuntimeApartment apartment;
    ComPtr<IJsonObjectStatics> factory;
    HString json;
    ComPtr<IJsonObject> object;
    boolean parsed = false;
    if ((FAILED(apartment.result) && apartment.result != RPC_E_CHANGED_MODE) ||
        FAILED(RoGetActivationFactory(HStringReference(RuntimeClass_Windows_Data_Json_JsonObject).Get(),
                                      IID_PPV_ARGS(factory.GetAddressOf()))) ||
        FAILED(json.Set(text.data(), static_cast<unsigned>(text.size()))) ||
        FAILED(factory->TryParse(json.Get(), object.GetAddressOf(), &parsed)) || !parsed || !object)
        return unrecognized();

    HString schema;
    if (FAILED(object->GetNamedString(HStringReference(L"schema").Get(), schema.ReleaseAndGetAddressOf())) ||
        !view(schema).starts_with(schemaPrefix))
        return std::nullopt;
    if (view(schema) != schemaVersion ||
        readInteger(*object.Get(), L"format_version", formatVersion) != formatVersion)
        throw ModelError("Unsupported .vl release manifest version");
    HString file;
    if (FAILED(object->GetNamedString(HStringReference(L"file").Get(), file.ReleaseAndGetAddressOf())) ||
        view(file) != L"model.vl")
        throw ModelError("The .vl release manifest does not name model.vl");
    HString sha256;
    if (FAILED(object->GetNamedString(HStringReference(L"sha256").Get(), sha256.ReleaseAndGetAddressOf())) ||
        view(sha256).size() != 64 ||
        view(sha256).find_first_not_of(L"0123456789abcdef") != std::wstring_view::npos)
        throw ModelError("Invalid SHA-256 in .vl release manifest");
    return Manifest{std::wstring(view(sha256)), readInteger(*object.Get(), L"bytes", maximumModelBytes),
                    static_cast<std::uint32_t>(readInteger(*object.Get(), L"input_width", wire::maximumAxis)),
                    static_cast<std::uint32_t>(readInteger(*object.Get(), L"input_height", wire::maximumAxis))};
}

bool matchesSha256(std::span<std::byte> bytes, std::wstring_view expected) {
    std::array<UCHAR, 32> hash{};
    if (BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, reinterpret_cast<PUCHAR>(bytes.data()),
                   static_cast<ULONG>(bytes.size()), hash.data(), static_cast<ULONG>(hash.size())) != 0)
        throw ModelError("Cannot compute SHA-256 for .vl release verification");
    constexpr std::wstring_view hex = L"0123456789abcdef";
    for (std::size_t index = 0; index < hash.size(); ++index) {
        if (hex[hash[index] >> 4] != expected[index * 2] ||
            hex[hash[index] & 15] != expected[index * 2 + 1])
            return false;
    }
    return true;
}

} // namespace

Model loadCustomerModel(const std::filesystem::path& file) {
    auto data = wire::readModelBytes(file);
    const bool canonical = CompareStringOrdinal(file.filename().c_str(), -1, L"model.vl", -1, TRUE) == CSTR_EQUAL;
    if (!canonical) return decodeModel(data);
    const auto manifest = readManifest(file.parent_path() / L"model.json");
    if (!manifest) return decodeModel(data);
    if (manifest->bytes != data.size()) throw ModelError(".vl model byte count differs from the release manifest");
    if (!matchesSha256(data, manifest->sha256)) throw ModelError(".vl model SHA-256 differs from the release manifest");
    auto model = decodeModel(data);
    if (model.input.width != manifest->width || model.input.height != manifest->height)
        throw ModelError(".vl model input dimensions differ from the release manifest");
    return model;
}

} // namespace vaporlock::vl
