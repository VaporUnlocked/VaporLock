#pragma once

#include "Detection.h"
#include "GpuGraph.h"
#include "ImagePreparation.h"

#include <memory>
#include <optional>

namespace vaporlock::vl {

enum class ImageBackend { cpu, d3d12 };

struct ImagePrediction {
    std::vector<Detection> detections;
    double preprocessingMs{};
    double modelMs{};
    double postprocessingMs{};
    bool directCaptureTexture{};
};

class ImageSession {
public:
    explicit ImageSession(Model model, ImageBackend backend = ImageBackend::cpu, unsigned adapterOrdinal = 0);
    explicit ImageSession(const std::filesystem::path& file, ImageBackend backend = ImageBackend::cpu,
                          unsigned adapterOrdinal = 0);
    ImageSession(Model model, GpuAdapterLuid adapter);
    ImageSession(const std::filesystem::path& file, GpuAdapterLuid adapter);
    ~ImageSession();

    ImageSession(const ImageSession&) = delete;
    ImageSession& operator=(const ImageSession&) = delete;

    // The caller owns the BGRA view through this synchronous call. The session
    // serializes calls. Returned coordinates refer to the original BGRA frame.
    ImagePrediction predict(BgraFrameView frame, bool letterbox = true,
                            std::optional<float> minimumConfidence = std::nullopt);
    // Compile the optional texture pipelines before the capture window starts.
    void prepareTexturePipelines();
    // Exact-size BGRA8. Hold the capture texture lease through this call.
    // GPU conversion runs with the graph and is included in modelMs.
    ImagePrediction predictTexture(ID3D11Texture2D* bgra,
                                   std::optional<float> minimumConfidence = std::nullopt);
    // Resized BGRA8 on the selected adapter. Boxes refer to the source texture.
    ImagePrediction predictTexture(ID3D11Texture2D* bgra, bool letterbox, std::optional<float> minimumConfidence);
    ImagePrediction predictTexture(LeasedCaptureTexture frame, bool letterbox, std::optional<float> minimumConfidence);
    const Model& model() const noexcept;
    const std::wstring& adapterName() const noexcept;

private:
    ImagePrediction predictTextureImpl(LeasedCaptureTexture frame, std::optional<bool> letterbox,
                                       std::optional<float> minimumConfidence);
    struct State;
    std::unique_ptr<State> state_;
};

} // namespace vaporlock::vl
