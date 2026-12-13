#include "ImageSession.h"

#if defined(VAPORLOCK_VL_IMAGE_D3D12)
#include "GpuGraph.h"
#endif

#include <algorithm>
#include <chrono>
#include <mutex>
#include <utility>

namespace vaporlock::vl {
namespace {

using Clock = std::chrono::steady_clock;

float confidenceFor(const Model& model, std::optional<float> requested) {
    const float confidence = requested.value_or(model.calibration.confidence);
    if (!(confidence >= 0.f && confidence <= 1.f))
        throw ModelError("Invalid confidence for .vl frame inference");
    return confidence;
}

void mapDetections(std::vector<Detection>& boxes, const FrameTransform& transform) {
    const auto remap = [](float value, std::uint32_t pad, double scale, std::uint32_t extent) {
        return static_cast<float>(std::clamp((double(value) - pad) * scale, 0., double(extent)));
    };
    for (auto& box : boxes) {
        box.left = remap(box.left, transform.padX, transform.sourcePerPixelX, transform.sourceWidth);
        box.right = remap(box.right, transform.padX, transform.sourcePerPixelX, transform.sourceWidth);
        box.top = remap(box.top, transform.padY, transform.sourcePerPixelY, transform.sourceHeight);
        box.bottom = remap(box.bottom, transform.padY, transform.sourcePerPixelY, transform.sourceHeight);
    }
    std::erase_if(boxes, [](const Detection& box) {
        return box.right <= box.left || box.bottom <= box.top;
    });
}

double milliseconds(Clock::time_point start, Clock::time_point finish) {
    return std::chrono::duration<double, std::milli>(finish - start).count();
}

} // namespace

struct ImageSession::State {
    State(Model model, ImageBackend backend, unsigned ordinal, [[maybe_unused]] std::optional<GpuAdapterLuid> selected)
        : descriptor(std::move(model)), preparer(descriptor.input.width) {
        validate(descriptor);
        input.resize(descriptor.input.elements());
        if (backend == ImageBackend::d3d12) {
#if defined(VAPORLOCK_VL_IMAGE_D3D12)
            gpu = selected ? std::make_unique<GpuGraph>(descriptor, *selected)
                           : std::make_unique<GpuGraph>(descriptor, ordinal);
            adapter = gpu->adapterName();
#else
            throw ModelError("This build does not include the .vl D3D12 image backend");
#endif
        } else if (backend != ImageBackend::cpu || ordinal != 0) {
            throw ModelError("Invalid .vl image backend or adapter ordinal");
        }
    }

    std::vector<Tensor> forwardInput() {
#if defined(VAPORLOCK_VL_IMAGE_D3D12)
        if (gpu) return gpu->forwardHeads(input);
#endif
        auto tensors = forward(descriptor, input);
        std::vector<Tensor> heads;
        heads.reserve(descriptor.heads.size());
        for (const auto& head : descriptor.heads) heads.push_back(std::move(tensors[head.tensor]));
        return heads;
    }

    Model descriptor;
    std::vector<float> input;
    FramePreparer preparer;
    std::wstring adapter{L"CPU"};
    std::mutex mutex;
#if defined(VAPORLOCK_VL_IMAGE_D3D12)
    std::unique_ptr<GpuGraph> gpu;
#endif
};

ImageSession::ImageSession(Model model, ImageBackend backend, unsigned adapterOrdinal)
    : state_(std::make_unique<State>(std::move(model), backend, adapterOrdinal, std::nullopt)) {}

ImageSession::ImageSession(const std::filesystem::path& file, ImageBackend backend, unsigned adapterOrdinal)
    : ImageSession(loadModel(file), backend, adapterOrdinal) {}

ImageSession::ImageSession(Model model, GpuAdapterLuid adapter)
    : state_(std::make_unique<State>(std::move(model), ImageBackend::d3d12, 0, adapter)) {}

ImageSession::ImageSession(const std::filesystem::path& file, GpuAdapterLuid adapter)
    : ImageSession(loadModel(file), adapter) {}

ImageSession::~ImageSession() = default;

ImagePrediction ImageSession::predict(BgraFrameView frame, bool letterbox, std::optional<float> minimumConfidence) {
    const float confidence = confidenceFor(state_->descriptor, minimumConfidence);
    const std::lock_guard lock(state_->mutex);
    const auto start = Clock::now();
    const auto transform = state_->preparer.prepareFrame(frame, state_->descriptor.input, letterbox, state_->input);
    const auto prepared = Clock::now();
    auto heads = state_->forwardInput();
    const auto inferred = Clock::now();
    auto detections = decodeHeads(state_->descriptor, heads, confidence, visibleContentRect(transform));
    mapDetections(detections, transform);
    const auto completed = Clock::now();
    return {std::move(detections), milliseconds(start, prepared), milliseconds(prepared, inferred),
            milliseconds(inferred, completed)};
}

void ImageSession::prepareTexturePipelines() {
#if defined(VAPORLOCK_VL_IMAGE_D3D12)
    if (state_->gpu) {
        const std::lock_guard lock(state_->mutex);
        state_->gpu->prepareTexturePipelines();
        return;
    }
#endif
    throw ModelError("The .vl capture texture requires the D3D12 image backend");
}

ImagePrediction ImageSession::predictTexture(ID3D11Texture2D* bgra, std::optional<float> minimumConfidence) {
    return predictTextureImpl({bgra, nullptr, {}}, std::nullopt, minimumConfidence);
}

ImagePrediction ImageSession::predictTexture(ID3D11Texture2D* bgra, bool letterbox,
                                             std::optional<float> minimumConfidence) {
    return predictTextureImpl({bgra, nullptr, {}}, letterbox, minimumConfidence);
}

ImagePrediction ImageSession::predictTexture(LeasedCaptureTexture frame, bool letterbox,
                                             std::optional<float> minimumConfidence) {
    return predictTextureImpl(std::move(frame), letterbox, minimumConfidence);
}

ImagePrediction ImageSession::predictTextureImpl([[maybe_unused]] LeasedCaptureTexture frame,
                                                 [[maybe_unused]] std::optional<bool> letterbox,
                                                 [[maybe_unused]] std::optional<float> minimumConfidence) {
#if defined(VAPORLOCK_VL_IMAGE_D3D12)
    if (state_->gpu) {
        const float confidence = confidenceFor(state_->descriptor, minimumConfidence);
        const std::lock_guard lock(state_->mutex);
        const auto start = Clock::now();
        FrameTransform transform;
        bool direct = false;
        auto heads = letterbox.has_value() ? state_->gpu->forwardTexture(std::move(frame), *letterbox, transform, direct)
                                           : state_->gpu->forwardTexture(frame.texture);
        const auto inferred = Clock::now();
        const auto content = letterbox.has_value() ? std::optional{visibleContentRect(transform)} : std::nullopt;
        auto detections = decodeHeads(state_->descriptor, heads, confidence, content);
        if (letterbox.has_value() && (transform.sourceWidth != state_->descriptor.input.width ||
                                      transform.sourceHeight != state_->descriptor.input.height)) {
            mapDetections(detections, transform);
        }
        const auto completed = Clock::now();
        return {std::move(detections), 0., milliseconds(start, inferred), milliseconds(inferred, completed), direct};
    }
#endif
    throw ModelError("The .vl capture texture requires the D3D12 image backend");
}

const Model& ImageSession::model() const noexcept { return state_->descriptor; }
const std::wstring& ImageSession::adapterName() const noexcept { return state_->adapter; }

} // namespace vaporlock::vl
