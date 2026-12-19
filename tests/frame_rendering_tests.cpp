// Synthetic pixels only: no engine entry point, capture, input, or licensing.
#include "app/Win32VaporLock.cpp"

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
#include "capture_recovery_tests.h"

static void referenceLine(std::vector<unsigned char>& pixels, int width, int height, int x0, int y0, int x1, int y1) {
    const int dx = std::abs(x1 - x0), sx = x0 < x1 ? 1 : -1;
    const int dy = -std::abs(y1 - y0), sy = y0 < y1 ? 1 : -1;
    int error = dx + dy;
    for (;;) {
        if (x0 >= 0 && y0 >= 0 && x0 < width && y0 < height) {
            const auto at = (static_cast<std::size_t>(y0) * width + x0) * 4;
            pixels[at] = 200; pixels[at + 1] = 160; pixels[at + 2] = 120;
        }
        if (x0 == x1 && y0 == y1) break;
        const int twice = error * 2;
        if (twice >= dy) { error += dy; x0 += sx; }
        if (twice <= dx) { error += dx; y0 += sy; }
    }
}

static void verifyVideoCrop() {
    // The native row width is 16 bytes and each source row has four bytes of padding.
    std::array<unsigned char, 60> bottomUp{};
    for (int y = 0; y < 3; ++y) for (int x = 0; x < 4; ++x) {
        auto* pixel = bottomUp.data() + (2 - y) * 20 + x * 4;
        pixel[0] = static_cast<unsigned char>(10 * y + x);
        pixel[1] = static_cast<unsigned char>(40 + x);
        pixel[2] = static_cast<unsigned char>(90 + y);
    }
    using namespace vaporlock::video;
    Frame frame;
    require(copyBgra(bottomUp.data(), bottomUp.size(), 40, -20, 4, 3, {1, 0, 2, 2, false}, frame),
            "Video crop rejected a valid bottom-up padded frame");
    require(frame.left == 2 && frame.top == 0 && frame.width == 2 && frame.height == 2
                && frame.sourceWidth == 4 && frame.sourceHeight == 3, "Video crop geometry changed");
    require(frame.bgra == std::vector<unsigned char>{2,42,90,255, 3,43,90,255, 12,42,91,255, 13,43,91,255},
            "Video crop changed source pixels or scanline orientation");
    require(!copyBgra(bottomUp.data(), 55, 40, -20, 4, 3, {0, 0, 4, 3, true}, frame),
            "Video crop accepted a short source buffer");
    require(copyBgra(bottomUp.data(), bottomUp.size(), 0, 20, 4, 3, {100, 100, 1, 1, true}, frame)
                && frame.left == 0 && frame.top == 0 && frame.width == 4 && frame.height == 3,
            "Full-frame video applied the saved desktop crop");
}

static void verifyCaptureTextureSnapshots() {
    using Microsoft::WRL::ComPtr;
    using vaporlock::collection::CropRect;
    using vaporlock::collection::SamplePixels;
    using vaporlock::capture::TextureFrame;

    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    require(SUCCEEDED(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_WARP, nullptr,
                D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0, D3D11_SDK_VERSION,
                device.GetAddressOf(), nullptr, context.GetAddressOf())),
            "Could not open the software D3D11 device for the snapshot test");

    constexpr CropRect full{0, 0, 13, 9}, modelArea{7, 3, 3, 2}, sampleArea{4, 1, 8, 6};
    const auto pattern = [](CropRect area, int generation, bool opaque) {
        std::vector<unsigned char> pixels;
        for (int y = area.top; y < area.top + area.height; ++y) {
            for (int x = area.left; x < area.left + area.width; ++x) {
                pixels.push_back(static_cast<unsigned char>(generation + y * 13 + x));
                pixels.push_back(static_cast<unsigned char>(32 + generation + x * 3));
                pixels.push_back(static_cast<unsigned char>(64 + generation + y * 5));
                pixels.push_back(static_cast<unsigned char>(opaque ? 255 : generation + x + y));
            }
        }
        return pixels;
    };
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = full.width;
    desc.Height = full.height;
    desc.MipLevels = desc.ArraySize = desc.SampleDesc.Count = 1;
    desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    const auto first = pattern(full, 1, false);
    const auto second = pattern(full, 80, false);
    const UINT pitch = full.width * 4;
    const D3D11_SUBRESOURCE_DATA initial{first.data(), pitch, 0};
    ComPtr<ID3D11Texture2D> source;
    require(SUCCEEDED(device->CreateTexture2D(&desc, &initial, source.GetAddressOf())),
            "Could not create the numbered source texture");

    vaporlock::capture::CaptureTexturePools pools;
    SamplePixels sample;
    const auto take = [&](CropRect area, bool opaque) {
        return pools.snapshot(device.Get(), context.Get(), source.Get(), modelArea, area, true, sample, opaque);
    };
    const auto model = take(sampleArea, true);
    const auto larger = sample.texture;
    require(model && larger && model != larger && sample.requested && sample.area == sampleArea
                && sample.bgra.empty() && model->width == modelArea.width && model->height == modelArea.height
                && larger->width == sampleArea.width && larger->height == sampleArea.height,
            "Distinct model and training crops did not get independent native-sized textures");

    // Windows can reuse its capture surface immediately after snapshot() returns.
    context->UpdateSubresource(source.Get(), 0, nullptr, second.data(), pitch, 0);
    std::vector<unsigned char> pixels;
    require(model->readback(pixels) && pixels == pattern(modelArea, 1, true),
            "Window model snapshot lost its original crop, channels or opaque alpha");
    require(larger->readback(pixels) && pixels == pattern(sampleArea, 1, true),
            "Window training snapshot lost its original crop, channels or opaque alpha");

    sample.bgra = {42};
    const auto matching = take(modelArea, false);
    require(matching && sample.requested && sample.area == modelArea && !sample.texture && sample.bgra.empty(),
            "Matching sample retained a stale separate texture or pixel buffer");
    require(matching->readback(pixels) && pixels == pattern(modelArea, 80, false),
            "Shared model crop failed to preserve the second desktop observation and its source alpha");

    // Hold all three training textures while the model pool still has a free slot.
    std::array<std::shared_ptr<TextureFrame>, 2> held;
    for (auto& lease : held) {
        require(take(sampleArea, false) && sample.texture, "Training snapshot lease was unavailable too early");
        lease = sample.texture;
    }
    sample.bgra = {19, 23};
    const auto previous = sample;
    require(!take(sampleArea, false) && sample.area == previous.area && sample.requested == previous.requested
                && sample.texture == previous.texture && sample.bgra == previous.bgra,
            "A failed training snapshot replaced part of the previously published sample");
    held.front().reset();
    require(take(sampleArea, false) && sample.texture && sample.texture->readback(pixels)
                && pixels == pattern(sampleArea, 80, false),
            "A released training lease did not make a correct new snapshot available");
    require(larger->readback(pixels) && pixels == pattern(sampleArea, 1, true),
            "Reusing a training slot overwrote a still-owned observation");
}

static void verifyNativeFrameSize() {
    const auto rejects = [](const AppConfig& config, std::pair<int, int> frame,
                            std::pair<int, int> model, std::string_view diagnostic) {
        try {
            validateNativeFrameSize(config, frame, model);
        } catch (const std::runtime_error& error) {
            return std::string_view(error.what()).find(diagnostic) != std::string_view::npos;
        }
        return false;
    };
    std::array<AppConfig, 3> sources{};
    sources[0].videoFile = L"fixture.mp4";
    sources[1].videoDevice = L"fixture camera";
    sources[2].captureWindow = reinterpret_cast<HWND>(1);
    for (auto& config : sources) {
        config.captureRegion = {0, 0, 640, 640};
        validateNativeFrameSize(config, {1920, 1080}, {1920, 1080});
        require(rejects(config, {1280, 720}, {1920, 1080}, "model takes"),
                "A full-frame source accepted a frame whose size no longer matches the model");
        config.videoFullFrame = false;
        validateNativeFrameSize(config, {640, 640}, {640, 640});
        require(rejects(config, {320, 320}, {320, 320}, "requested crop"),
                "An explicit video crop accepted clipped dimensions");
    }
    AppConfig desktop;
    desktop.captureRegion = {0, 0, 640, 640};
    require(rejects(desktop, {320, 320}, {320, 320}, "requested crop"),
            "Desktop capture accepted clipped dimensions");
    require(rejects(desktop, {640, 640}, {0, 0}, "known input dimensions"),
            "Strict input accepted a model without usable input dimensions");
}

static void verifyNativeSampleCapture() {
    using namespace vaporlock::video;
    using namespace vaporlock::collection;
    constexpr int width = 7, height = 5, pitch = 32;
    std::array<unsigned char, height * pitch> source{};
    for (int y = 0; y < height; ++y)
        for (int x = 0; x < width; ++x)
            source[(height - 1 - y) * pitch + x * 4] = static_cast<unsigned char>(1 + x + 20 * y);
    const int scanline = (height - 1) * pitch;
    Frame frame;
    Crop crop{12, -4, 3, 2, false, {{5, 4}}};
    const auto read = [&] { return copyBgra(source.data(), source.size(), scanline, -pitch, width, height, crop, frame); };
    require(read() && frame.width == 3 && frame.height == 2 && frame.left == 4 && frame.top == 0,
            "Independent sample changed detection geometry");
    const CropRect sample{2, 0, 5, 4};
    require(frame.sample.requested && frame.sample.area == sample && frame.sample.bgra.size() == 5U * 4 * 4,
            "Independent sample did not shift inward or preserve size at the source edge");
    const auto detection = frame.bgra;
    const auto samplePixels = frame.sample.bgra;
    require(frame.bgra.front() == 5 && frame.sample.bgra.front() == 3
                && frame.sample.bgra[(3 * 5 + 4) * 4] == 67,
            "Independent sample did not preserve native pixels outside the detection crop");

    Frame staged;
    // Window and desktop readback may transfer just the enclosing source
    // region while retaining the exact origins of both output crops.
    const auto readback = enclosingCrop({4, 0, 3, 2}, sample);
    copyCroppedBgra(source.data() + scanline + readback.left * 4, -pitch, readback,
                    {4, 0, 3, 2}, sample, true, staged);
    require(staged.bgra == detection && staged.sample.bgra == samplePixels,
            "Cropped staging changed the paired source coordinates");

    vaporlock::privacy::Redactor redactor;
    redactor.apply(frame.sample.bgra, 5, 4, {{5000, 5000, 10000, 10000}}, {3, 2, 2, 0});
    for (int y = 0; y < 4; ++y)
        for (int x = 0; x < 5; ++x) {
            const auto offset = (y * 5 + x) * 4;
            const auto expected = y == 1 && x >= 3 ? 0 : samplePixels[offset];
            require(frame.sample.bgra[offset] == expected && frame.sample.bgra[offset + 3] == 255,
                    "Independent sample did not translate privacy to the same source pixels");
        }
    redactor.apply(frame.sample.bgra, 5, 4, {{0, 0, 10000, 10000}}, {3, 2, -2, -1});
    require(frame.sample.bgra[0] == 0 && frame.sample.bgra[4] == samplePixels[4],
            "Privacy spanning a sample edge was not clipped");

    crop.sampleRequest.size = {0, 4};
    require(read() && frame.bgra == detection && frame.sample.area == CropRect{4, 0, 3, 4},
            "Zero did not preserve the detected width independently");
    crop.sampleRequest.size = {3, 2};
    require(read() && frame.sample.requested && frame.sample.bgra.empty() && frame.sample.area == CropRect{4, 0, 3, 2},
            "Matching detection and sample sizes copied the same pixels twice");
    crop.sampleRequest.size = {8, 4};
    require(read() && frame.sample.requested && frame.sample.area.empty() && frame.sample.bgra.empty() && frame.bgra == detection,
            "Unavailable size fabricated sample pixels or interrupted detection");
    crop.sampleRequest = {};
    require(read() && !frame.sample.requested && frame.sample.bgra.empty() && frame.bgra == detection,
            "Disabled sample capture kept earlier pixels");
    frame.observed = Clock::now();
    crop.sampleRequest = {{5, 4}, frame.observed + std::chrono::seconds(1)};
    require(read() && !frame.sample.requested && frame.sample.bgra.empty() && frame.bgra == detection,
            "A frame during collection cooldown paid for another crop");
    frame.observed = crop.sampleRequest.notBefore;
    require(read() && frame.sample.requested && frame.sample.bgra == samplePixels,
            "The first due frame did not provide training pixels");
    require(sampleCrop(8192, 8192, {0, 4095, 8192, 2}, {2, 8192}).empty(),
            "Crossed aspect ratios exceeded the shared readback pixel budget");
}

static void verifyDatasetQualificationGate() {
    AppConfig config;
    for (const auto collecting : {false, true}) {
        for (const auto confidenceGate : {false, true}) {
            config.datasetEnabled = collecting;
            config.datasetCaptureConfidenceEnabled = confidenceGate;
            require(config.requiresDatasetQualification() == (collecting && confidenceGate),
                    "Inference qualified a frame without an enabled confidence-gated collection");
        }
    }
}

static void verifyLines() {
    int cases = 0;
    for (int x0 : {-50, -17, -1, 0, 1, 5, 12, 23, 24, 25, 40})
    for (int y0 : {-50, -17, -1, 0, 1, 5, 12, 23, 24, 25, 40})
    for (int x1 : {-50, -17, -1, 0, 1, 5, 12, 23, 24, 25, 40})
    for (int y1 : {-50, -17, -1, 0, 1, 5, 12, 23, 24, 25, 40}) {
        std::vector<unsigned char> reference(24 * 24 * 4), actual(reference.size());
        referenceLine(reference, 24, 24, x0, y0, x1, y1);
        drawLine(actual, 24, 24, x0, y0, x1, y1, {120, 160, 200});
        require(reference == actual, "Clipped raster changed the visible pixels");
        ++cases;
    }
    std::vector<unsigned char> extreme(24 * 24 * 4);
    drawLine(extreme, 24, 24, INT_MIN, INT_MIN, INT_MAX, INT_MAX, {120, 160, 200});
    for (int y = 0; y < 24; ++y) for (int x = 0; x < 24; ++x)
        require(extreme[(y * 24 + x) * 4] == (x == y ? 200 : 0), "Extreme diagonal overflowed");
    std::cout << "Visible-pixel parity cases: " << cases << "; extreme endpoints passed\n";
}

struct CaptureLookaheadFixture {
    std::mutex mutex;
    std::condition_variable wake;
    int attempts = 0, allowed = 0;
    std::uint64_t source = 1;

    bool reached(int count) {
        std::unique_lock lock(mutex);
        return wake.wait_for(lock, std::chrono::seconds(2), [&] { return attempts >= count; });
    }
    void release(int count, std::uint64_t generation) {
        std::lock_guard lock(mutex);
        allowed = count;
        source = generation;
        wake.notify_all();
    }
};

struct CaptureLookaheadSource {
    using Frame = DesktopCapture::Frame;
    static inline CaptureLookaheadFixture* fixture = nullptr;

    template<class Cancelled>
    bool capture(const AppConfig& config, unsigned, Cancelled cancelled) {
        frame.fresh = false;
        std::unique_lock lock(fixture->mutex);
        const int attempt = ++fixture->attempts;
        fixture->wake.notify_all();
        if (!fixture->wake.wait_for(lock, std::chrono::seconds(2), [&] { return fixture->allowed >= attempt; }))
            return false;
        if (cancelled()) return true;
        frame.identity = {1, fixture->source, static_cast<std::uint64_t>(attempt), 0};
        lock.unlock();
        frame.observed = frame.acquired = AimClock::now();
        frame.frameWidth = config.captureRegion.width;
        frame.frameHeight = config.captureRegion.height;
        frame.pixels.assign(static_cast<std::size_t>(frame.frameWidth) * frame.frameHeight * 4U,
                            static_cast<unsigned char>(attempt));
        frame.fresh = true;
        return true;
    }

    bool freshFrame() const { return frame.fresh; }
    AimTime acquiredAt() const { return frame.acquired; }
    AimTime observedAt() const { return frame.observed; }
    std::uint64_t dxgiTimeouts() const { return 0; }
    void takeFrame(Frame& destination, std::uint64_t revision) {
        frame.identity.configRevision = revision;
        std::swap(destination, frame);
    }
    Frame frame;
};

static void verifyCaptureLookahead() {
    using namespace std::chrono_literals;
    using Worker = DesktopCaptureWorkerFor<CaptureLookaheadSource>;
    CaptureLookaheadFixture fixture;
    CaptureLookaheadSource::fixture = &fixture;
    std::atomic<std::uint64_t> liveRevision{1}, observedSource{0};
    Worker worker([&](std::uint64_t revision) { return liveRevision != revision; },
                  [&](CaptureFrameIdentity identity) { observedSource = identity.sourceGeneration; });
    const Worker::Request request{1, {0, 0, 640, 640}, 256, 1};
    Worker::Progress progress;
    DesktopCapture::Frame frame;
    worker.submit(request);
    fixture.release(1, 1);
    require(worker.take(frame, 1, 2s, &progress) == Worker::Result::Frame && observedSource == 1,
            "Initial capture or source notification did not arrive");
    require(frame.width() == 640 && frame.height() == 640 && frame.pixels.front() == 1,
            "Capture did not preserve the default crop and its pixels");
    const auto original = frame.identity;

    worker.submit(request); // Start lookahead while the first frame remains in inference.
    worker.submit(request);
    require(fixture.reached(2), "Next capture did not start during inference");
    require(worker.take(frame, 1, 0ms) == Worker::Result::Pending
                && frame.identity == original && frame.pixels.front() == 1,
            "Pending capture changed the consumer's committed frame");
    require(worker.withCurrentSource(original, [] {}), "An in-progress read retired the current source");
    fixture.release(2, 2);
    require(worker.take(frame, 1, 2s) == Worker::Result::Frame
                && frame.identity.frameId == 2 && frame.pixels.front() == 2 && observedSource == 2,
            "The one-slot lookahead did not commit the next source");
    require(!worker.withCurrentSource(original, [] {}), "A previous capture source could still publish");

    worker.submit(request);
    require(fixture.reached(3), "The next read was not scheduled");
    liveRevision = 2;
    auto revised = request;
    revised.revision = 2;
    worker.submit(revised);
    fixture.release(4, 2);
    require(worker.take(frame, 1, 0ms) == Worker::Result::Pending,
            "A superseded capture escaped its configuration revision");
    require(worker.take(frame, 2, 2s, &progress) == Worker::Result::Frame
                && frame.identity.frameId == 4 && frame.identity.configRevision == 2 && frame.pixels.front() == 4,
            "A new request did not replace obsolete in-flight capture");
    require(progress.retiredAttempts == 1, "An obsolete capture attempt was not counted");
    worker.stop();
    CaptureLookaheadSource::fixture = nullptr;
    std::cout << "640x640 capture lookahead, source transition and config cancellation passed\n";
}

struct NumberedWindowSource {
    using Result = vaporlock::video::Input::Result;
    ScopedWinHandle event;
    std::atomic<int> available{0};
    std::atomic<int> appliedWidth{0};
    std::atomic<bool> textureRequested{false};
    std::atomic<bool> sharingRequested{false};
    std::atomic<bool> closed{false};
    int consumed = 0;
    NumberedWindowSource() { event.value = CreateEventW(nullptr, FALSE, FALSE, nullptr); }
    std::pair<int, int> sourceSize() const { return {2, 1}; }
    HANDLE frameReadyEvent() const { return event.value; }
    bool isClosed() const { return closed.load(); }
    std::uint64_t discardedFrames() const { return 0; }
    std::optional<double> minimumUpdateIntervalMs() const { return 0.; }
    vaporlock::video::WindowCaptureTiming lastTiming() const { return {}; }
    void publish(int count) { available = count; SetEvent(event.value); }
    Result poll(vaporlock::video::Crop crop, int, vaporlock::video::Frame& frame,
                std::shared_ptr<vaporlock::capture::TextureFrame>* texture, bool share) {
        appliedWidth = crop.width;
        if (closed) return Result::Finished;
        if (consumed == available) return Result::Pending;
        textureRequested = texture != nullptr;
        sharingRequested = share;
        const BYTE id = static_cast<BYTE>(++consumed);
        const BYTE pixels[] = {id, 0, 0, 255, id, 0, 0, 255};
        frame.observed = AimClock::now();
        return vaporlock::video::copyBgra(pixels, sizeof(pixels), 0, 8, 2, 1, crop, frame)
            ? Result::Ready : Result::Failed;
    }
};

static void verifyWindowCaptureWorker() {
    using namespace std::chrono_literals;
    using Worker = vaporlock::video::WindowCaptureWorkerFor<NumberedWindowSource>;
    NumberedWindowSource source;
    Worker worker(source);
    Worker::Request request{{0, 0, 2, 1, false}, 0, 1, {}};
    Worker::Packet packet;
    source.publish(1);
    require(worker.take(request, packet, 2s) == Worker::Result::Ready && packet.frame.bgra.front() == 1,
            "Window capture did not deliver the first native sample");
    const auto first = packet.identity;
    const auto waitForAcquisitions = [&](std::uint64_t count) {
        const auto deadline = AimClock::now() + 2s;
        while (worker.progress().acquired < count && AimClock::now() < deadline) Sleep(1);
        require(worker.progress().acquired == count, "Window producer stalled behind the consumer");
    };
    source.publish(5);
    waitForAcquisitions(5);
    require(packet.frame.bgra.front() == 1 && worker.withCurrentSource(first, [] {}),
            "New images changed an in-flight observation from the same source");
    require(worker.take(request, packet, 0ms) == Worker::Result::Ready && packet.identity.frameId == 5
                && packet.frame.bgra.front() == 5 && worker.progress().replaced == 3,
            "A slow consumer received backlog or lost the overwritten-frame count");
    require(worker.take(request, packet, 0ms) == Worker::Result::Pending,
            "An unchanged window produced a duplicate");
    source.publish(6);
    waitForAcquisitions(6);
    request.crop.width = 1;
    request.crop.sampleRequest.size = {2, 1};
    ++request.revision;
    require(worker.take(request, packet, 0ms) == Worker::Result::Pending && !worker.withCurrentSource(first, [] {}),
            "A pending observation survived a crop or configuration revision");
    const auto deadline = AimClock::now() + 2s;
    while (source.appliedWidth != 1 && AimClock::now() < deadline) Sleep(1);
    require(source.appliedWidth == 1, "Window producer did not apply the new crop");
    source.publish(7);
    require(worker.take(request, packet, 2s) == Worker::Result::Ready && packet.frame.width == 1
                && packet.identity.configRevision == 2 && packet.frame.sample.bgra.size() == 8
                && packet.frame.sample.bgra.front() == 7 && packet.frame.bgra.front() == 7,
            "The reconfigured consumer lost matching native training and model pixels");

    request.gpuInputSize = {2, 1};
    request.gpuResize = true;
    require(worker.take(request, packet, 0ms) == Worker::Result::Pending, "GPU resize replayed a buffered frame");
    source.publish(8);
    require(worker.take(request, packet, 2s) == Worker::Result::Ready && source.textureRequested && !source.sharingRequested
            && packet.frame.width == 1 && packet.frame.bgra.front() == 8,
            "A resize-capable consumer lost the native crop texture request or pixel fallback");
    source.publish(9);
    waitForAcquisitions(9);
    request.shareModelTexture = true;
    require(worker.take(request, packet, 0ms) == Worker::Result::Pending, "Shared transport replayed a buffered ordinary texture");
    source.publish(10);
    require(worker.take(request, packet, 2s) == Worker::Result::Ready && source.textureRequested && source.sharingRequested
            && packet.frame.bgra.front() == 10, "The shared texture request was lost across capture reconfiguration");
    request.gpuResize = false;
    require(worker.take(request, packet, 0ms) == Worker::Result::Pending, "Native-size transport replayed a buffered frame");
    source.publish(11);
    require(worker.take(request, packet, 2s) == Worker::Result::Ready && !source.textureRequested && !source.sharingRequested
            && packet.frame.bgra.front() == 11, "A native-size-only consumer was offered a mismatched texture");

    request.fps = 1;
    ++request.revision;
    require(worker.take(request, packet, 0ms) == Worker::Result::Pending, "Capped source duplicated a frame");
    source.closed = true;
    SetEvent(source.event.value);
    require(worker.take(request, packet, 500ms) == Worker::Result::Finished
                && !worker.withCurrentSource(packet.identity, [] {}), "Closing the window left a stale observation");
}

static void verifyPreviewQueue(bool cancel) {
    std::promise<void> started, release;
    auto released = release.get_future();
    auto beginning = started.get_future();
    std::atomic<int> calls{0};
    std::mutex mutex;
    std::condition_variable wake;
    std::vector<std::string> values;
    PreviewWorker worker([&](std::string value) {
        std::lock_guard lock(mutex); values.push_back(std::move(value)); wake.notify_all();
    }, [](std::string) {}, [&](PreviewWorker::Frame frame) {
        if (calls++ == 0) { started.set_value(); released.wait(); }
        return std::to_string(frame.width);
    });
    worker.configure(true);
    worker.publish({1});
    const bool began = beginning.wait_for(std::chrono::seconds(2)) == std::future_status::ready;
    if (cancel) { worker.configure(false); worker.configure(true); }
    const auto before = AimClock::now();
    for (int i = 2; i <= 2000; ++i) worker.publish({i});
    const auto ms = std::chrono::duration<double, std::milli>(AimClock::now() - before).count();
    release.set_value();
    bool delivered;
    {
        std::unique_lock lock(mutex);
        delivered = wake.wait_for(lock, std::chrono::seconds(2), [&] { return values.size() >= (cancel ? 1U : 2U); });
    }
    worker.stop();
    require(began && delivered, "Preview worker failed to complete");
    require(values == (cancel ? std::vector<std::string>{"2000"} : std::vector<std::string>{"1", "2000"}),
            "Preview worker replayed a backlog or a disabled generation");
    require(!worker.publish({2001}), "Stopped preview worker accepted more work");
    require(ms < 1000, "Publishing previews waited for the encoder");
    std::cout << "Preview latest-only queue cancel=" << cancel << "; 1999 submissions ms=" << ms << '\n';
}

static void verifyThreadedEncoding(bool lossless) {
    std::promise<std::pair<bool, std::string>> result;
    auto future = result.get_future();
    PreviewWorker worker([&](std::string data) { result.set_value({true, std::move(data)}); },
                         [&](std::string error) { result.set_value({false, std::move(error)}); });
    worker.configure(true);
    PreviewWorker::Frame frame;
    constexpr int width = 31, height = 16;
    frame.width = width;
    frame.height = height;
    frame.pixels.resize(width * height * 4);
    for (int pixel = 0; pixel < width * height; ++pixel) {
        frame.pixels[pixel * 4] = static_cast<unsigned char>(pixel * 17);
        frame.pixels[pixel * 4 + 1] = static_cast<unsigned char>(pixel * 23);
        frame.pixels[pixel * 4 + 2] = static_cast<unsigned char>(pixel * 61);
        frame.pixels[pixel * 4 + 3] = 0;
    }
    const auto original = frame.pixels;
    frame.config.overlayEnabled = false;
    frame.config.previewLossless = lossless;
    worker.publish(std::move(frame));
    const bool completed = future.wait_for(std::chrono::seconds(2)) == std::future_status::ready;
    worker.stop();
    require(completed, "Actual preview encoding stalled");
    const auto [success, text] = future.get();
    require(success && text.starts_with("{\"type\":\"preview\",\"width\":31,\"height\":16,")
            && text.find("\"schema\":2") != std::string::npos,
            "Preview worker did not initialize its own image-encoding context");
    if (!lossless) {
        require(text.find("\"jpeg\":\"/9j/") != std::string::npos && text.find("\"png\"") == std::string::npos,
                "Default preview did not use the JPEG wire format");
        return;
    }

    std::vector<unsigned char> png;
    require(encodePreviewPng(width, height, original, png)
            && text.ends_with("\"png\":\"" + base64Encode(png) + "\"}") && text.find("\"jpeg\"") == std::string::npos,
            "Threaded preview did not send the lossless PNG bytes");
    Microsoft::WRL::ComPtr<IWICImagingFactory> factory;
    require(SUCCEEDED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(factory.GetAddressOf()))),
            "Cannot create PNG test decoder factory");
    Microsoft::WRL::ComPtr<IWICStream> stream;
    Microsoft::WRL::ComPtr<IWICBitmapDecoder> decoder;
    Microsoft::WRL::ComPtr<IWICBitmapFrameDecode> decodedFrame;
    require(SUCCEEDED(factory->CreateStream(stream.GetAddressOf()))
            && SUCCEEDED(stream->InitializeFromMemory(png.data(), static_cast<DWORD>(png.size())))
            && SUCCEEDED(factory->CreateDecoderFromStream(stream.Get(), nullptr, WICDecodeMetadataCacheOnLoad, decoder.GetAddressOf()))
            && SUCCEEDED(decoder->GetFrame(0, decodedFrame.GetAddressOf())), "Cannot decode lossless preview PNG");
    UINT decodedWidth = 0, decodedHeight = 0;
    require(SUCCEEDED(decodedFrame->GetSize(&decodedWidth, &decodedHeight)) && decodedWidth == width && decodedHeight == height,
            "Lossless preview changed the captured dimensions");
    Microsoft::WRL::ComPtr<IWICFormatConverter> bgra;
    std::vector<unsigned char> decoded(original.size());
    require(SUCCEEDED(factory->CreateFormatConverter(bgra.GetAddressOf()))
            && SUCCEEDED(bgra->Initialize(decodedFrame.Get(), GUID_WICPixelFormat32bppBGRA, WICBitmapDitherTypeNone, nullptr, 0., WICBitmapPaletteTypeCustom))
            && SUCCEEDED(bgra->CopyPixels(nullptr, width * 4, static_cast<UINT>(decoded.size()), decoded.data())),
            "Cannot read the decoded lossless preview pixels");
    for (std::size_t pixel = 0; pixel < decoded.size(); pixel += 4) {
        require(std::equal(decoded.begin() + pixel, decoded.begin() + pixel + 3, original.begin() + pixel)
                && decoded[pixel + 3] == 255, "Lossless preview changed RGB or reused undefined capture alpha");
    }
}

static void verifyOutputDuringBackpressure() {
    HANDLE read = nullptr, write = nullptr;
    require(CreatePipe(&read, &write, nullptr, 4096) != 0, "Test pipe creation failed");
    std::atomic<int> reports{0};
    {
        vaporlock::io::AsyncTelemetry telemetry(write);
        telemetry.publish(vaporlock::io::AsyncTelemetry::Kind::Preview, std::string(200000, 'X'));
        AimOutputScheduler output([&](const AimReport& report, const AimInputs&, const AppConfig&, AimOutputStatus&) {
            if (report.dx || report.dy) ++reports;
            return true; // Record only; never send a real input event.
        }, [](const AppConfig&) { AimInputs input; input.down = true; return input; });
        AppConfig config;
        config.movementEnabled = true;
        config.outputRate = 120;
        const auto generation = output.configure(config);
        output.start();
        for (int iteration = 0; iteration < 20; ++iteration) {
            Track target;
            target.id = 1; target.age = 5; target.hasObservation = true;
            target.detection.confidence = .95;
            target.detection.box = {340, 300, 40, 40};
            target.observedBox = target.detection.box;
            target.lastUpdate = AimClock::now();
            output.publish(target, 640, 640, target.lastUpdate, generation);
            telemetry.publish(vaporlock::io::AsyncTelemetry::Kind::Stats, "latest-state");
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        }
        output.stop();
        telemetry.stop();
    }
    CloseHandle(write); CloseHandle(read);
    require(reports > 0, "Blocked visualization pipe stopped the independent output scheduler");
    std::cout << "Output reports during unread visual pipe: " << reports << " (recording sink only)\n";
}

static void verifySharedPreview() {
    using Preview = vaporlock::io::SharedPreview;
    std::wstring token = L"00000000000000000000000000000000";
    std::swprintf(token.data(), token.size() + 1, L"%016llx%016llx",
        static_cast<unsigned long long>(GetCurrentProcessId()),
        static_cast<unsigned long long>(GetTickCount64()));
    const auto name = L"Local\\VaporLockPreview-" + token;
    const auto mapping = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE,
        0, static_cast<DWORD>(Preview::slotBytes * Preview::slotCount), name.c_str());
    const auto mutex = CreateMutexW(nullptr, FALSE, (name + L"-lock").c_str());
    require(mapping && mutex, "Cannot create preview test transport");
    const auto* data = static_cast<const unsigned char*>(MapViewOfFile(mapping, FILE_MAP_READ, 0, 0, 0));
    require(data, "Cannot map preview test transport");
    {
        Preview shared(token);
        require(shared.available(), "Native preview worker could not open the GUI mapping");
        for (const auto [width, height] : {std::pair{31, 17}, std::pair{1920, 1080}}) {
            PreviewWorker::Frame frame;
            frame.width = width;
            frame.height = height;
            frame.config.previewLossless = true;
            frame.config.overlayEnabled = false;
            frame.identity = {1, 1, static_cast<std::uint64_t>(width), 1};
            frame.pixels.resize(static_cast<std::size_t>(width) * height * 4);
            for (std::size_t i = 0; i < frame.pixels.size(); ++i)
                frame.pixels[i] = static_cast<unsigned char>((i * 31 + i / 7) % 256);
            const auto source = frame.pixels;
            const auto line = PreviewWorker::encode(std::move(frame), &shared);
            const std::size_t slot = width == 31 ? 0 : 1;
            require(line.ends_with(",\"raw_slot\":" + std::to_string(slot) + "}"),
                "Lossless preview did not send a shared frame reference");
            const auto* buffer = data + slot * Preview::slotBytes;
            std::uint64_t frameId = 0;
            std::uint32_t mappedWidth = 0, mappedHeight = 0;
            std::memcpy(&frameId, buffer, sizeof(frameId));
            std::memcpy(&mappedWidth, buffer + 8, sizeof(mappedWidth));
            std::memcpy(&mappedHeight, buffer + 12, sizeof(mappedHeight));
            require(frameId == width && mappedWidth == width && mappedHeight == height, "Wrong shared frame header");
            for (std::size_t i = 0; i < source.size(); ++i)
                require(buffer[16 + i] == (i % 4 == 3 ? 255 : source[i]), "Shared preview changed a source color");
        }
    }
    UnmapViewOfFile(data);
    CloseHandle(mutex);
    CloseHandle(mapping);
}

static void verifyPreviewRecovery() {
    std::mutex mutex;
    std::condition_variable wake;
    int errors = 0, successes = 0, encoded = 0;
    PreviewWorker worker([&](std::string) {
        std::lock_guard lock(mutex); ++successes; wake.notify_all();
    }, [&](std::string message) {
        require(message == "test encoder failure", "Unexpected preview failure");
        std::lock_guard lock(mutex); ++errors; wake.notify_all();
    }, [&](PreviewWorker::Frame frame) -> std::string {
        { std::lock_guard lock(mutex); ++encoded; wake.notify_all(); }
        if (frame.width < 3) throw std::runtime_error("test encoder failure");
        return "recovered";
    });
    const auto wait = [&](auto ready) {
        std::unique_lock lock(mutex);
        return wake.wait_for(lock, std::chrono::seconds(2), ready);
    };
    require(!worker.publish({1}), "Disabled worker accepted a preview");
    worker.configure(true);
    worker.publish({1});
    require(wait([&] { return errors == 1; }), "Preview failure was not reported");
    worker.publish({2});
    require(wait([&] { return encoded == 2; }), "Second encoding did not execute");
    worker.publish({3});
    require(wait([&] { return successes == 1; }), "Encoder failure permanently disabled previews");
    require(errors == 1, "Repeated encoder failures flooded notices");
    worker.configure(false);
    worker.configure(true);
    worker.publish({1});
    require(wait([&] { return errors == 2; }), "Re-enabled preview suppressed the new failure");
    worker.stop();
    std::cout << "Preview encoder recovery and once-per-generation failure reporting passed\n";
}

static int wireFixture(const std::wstring& datasetDirectory) {
    const auto wait = [](auto predicate) {
        const auto deadline = AimClock::now() + std::chrono::seconds(3);
        while (!predicate()) {
            if (AimClock::now() >= deadline) return false;
            Sleep(1);
        }
        return true;
    };
    vaporlock::io::AsyncTelemetry telemetry(GetStdHandle(STD_OUTPUT_HANDLE));
    DatasetWriter dataset([&](std::uint64_t count) {
        telemetry.publish(vaporlock::io::AsyncTelemetry::Kind::Dataset,
            "{\"type\":\"dataset\",\"samples\":" + std::to_string(count) + "}");
    }, [&](std::string message) {
        telemetry.publish(vaporlock::io::AsyncTelemetry::Kind::Notice,
            "{\"type\":\"notice\",\"message\":\"" + wideToUtf8(jsonEscape(narrowToWide(message))) + "\"}");
    });
    telemetry.publish(vaporlock::io::AsyncTelemetry::Kind::Stats, "{\"type\":\"stats\",\"fps\":60,\"inference_total\":1}");
    telemetry.publish(vaporlock::io::AsyncTelemetry::Kind::Overlay,
        overlayMetadata(32, 16, {}, {}, false, AppConfig{}, 0, 0, AimClock::now() - std::chrono::milliseconds(100), {1, 1, 1, 2}));
    PreviewWorker worker([&](std::string line) { telemetry.publish(vaporlock::io::AsyncTelemetry::Kind::Preview, std::move(line)); },
                         [](std::string) {});
    worker.configure(true);
    PreviewWorker::Frame frame;
    frame.width = 32; frame.height = 16; frame.pixels.resize(32 * 16 * 4, 255); frame.config.overlayEnabled = false;
    AppConfig collection;
    collection.datasetEnabled = true;
    collection.datasetCaptureRequiresActivation = false;
    collection.datasetDirectory = datasetDirectory;
    collection.datasetJpegQuality = 83;
    require(wait([&] { return dataset.observeOutput(collection, 2, true, true); }), "wire collection configuration failed");
    require(wait([&] { const auto status = dataset.status(); return status && status->rootReady; }), "wire collection root unavailable");
    const CaptureFrameIdentity identity{1, 1, 1, 2};
    frame.identity = identity; frame.observedAt = AimClock::now();
    require(wait([&] { return dataset.observeSource(identity); }), "wire collection source unavailable");
    require(dataset.admit(32, 16, frame.pixels, identity, {identity, true, true}, true,
                          AimClock::now(), 12345) == DatasetWriter::Admission::Accepted,
            "wire collection frame rejected");
    worker.publish(std::move(frame));
    std::cin.get(); // The Qt regression reader acknowledges all four records.
    dataset.stop();
    worker.stop();
    telemetry.stop();
    return 0;
}

int main(int argc, char** argv) {
  try {
    if (argc == 3 && std::string_view(argv[1]) == "--wire-fixture") return wireFixture(narrowToWide(argv[2]));
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    verifyCaptureRecovery();
    require(captureSourcePoint(0, 0, 4, 3, DXGI_MODE_ROTATION_ROTATE90) == std::pair{0, 2}, "90 degree corner mapping");
    require(captureSourcePoint(2, 3, 4, 3, DXGI_MODE_ROTATION_ROTATE90) == std::pair{3, 0}, "90 degree opposite corner");
    require(captureSourcePoint(0, 0, 4, 3, DXGI_MODE_ROTATION_ROTATE180) == std::pair{3, 2}, "180 degree corner mapping");
    require(captureSourcePoint(0, 0, 4, 3, DXGI_MODE_ROTATION_ROTATE270) == std::pair{3, 0}, "270 degree corner mapping");
    for (auto rotation : {DXGI_MODE_ROTATION_IDENTITY, DXGI_MODE_ROTATION_ROTATE90, DXGI_MODE_ROTATION_ROTATE180, DXGI_MODE_ROTATION_ROTATE270}) {
        const bool swap = rotation == DXGI_MODE_ROTATION_ROTATE90 || rotation == DXGI_MODE_ROTATION_ROTATE270;
        std::array<bool, 12> visited{};
        for (int y = 0; y < (swap ? 4 : 3); ++y) for (int x = 0; x < (swap ? 3 : 4); ++x) {
            const auto [sx, sy] = captureSourcePoint(x, y, 4, 3, rotation);
            require(sx >= 0 && sx < 4 && sy >= 0 && sy < 3, "Rotated pixel out of bounds");
            require(!visited[sy * 4 + sx], "Rotation duplicated a pixel");
            visited[sy * 4 + sx] = true;
        }
    }
    verifyLines();
    verifyVideoCrop();
    verifyCaptureTextureSnapshots();
    verifyNativeFrameSize();
    verifyNativeSampleCapture();
    verifyDatasetQualificationGate();
    verifyCaptureLookahead();
    verifyWindowCaptureWorker();
    verifyPreviewQueue(false);
    verifyPreviewQueue(true);
    verifyThreadedEncoding(false);
    verifyThreadedEncoding(true);
    verifySharedPreview();
    verifyPreviewRecovery();
    verifyOutputDuringBackpressure();
    for (const auto [width, height] : {std::pair{640, 640}, std::pair{1024, 1024}, std::pair{1920, 1080}}) {
        std::vector<unsigned char> pixels(static_cast<std::size_t>(width) * height * 4);
        for (std::size_t index = 0; index < pixels.size(); ++index)
            pixels[index] = static_cast<unsigned char>((index * 31 + index / 7) % 256);
        for (int radius : {64, 420, 10000, 1000000}) {
            const auto before = AimClock::now();
            for (int pass = 0; pass < 5; ++pass)
                drawFovGuide(pixels, width, height, radius, false, {120, 160, 200});
            const double ms = std::chrono::duration<double, std::milli>(AimClock::now() - before).count() / 5;
            std::cout << "FOV " << width << 'x' << height << " radius=" << radius << " mean_ms=" << ms << '\n';
        }
        const auto before = AimClock::now();
        std::size_t bytes = 0;
        for (int pass = 0; pass < 5; ++pass) {
            std::vector<unsigned char> jpeg;
            if (!encodeJpeg(width, height, pixels, 65, jpeg)) return 2;
            bytes = base64Encode(jpeg).size();
        }
        std::cout << "JPEG_BASE64 " << width << 'x' << height << " bytes=" << bytes << " mean_ms="
                  << std::chrono::duration<double, std::milli>(AimClock::now() - before).count() / 5 << '\n';
    }
    CoUninitialize();
    return 0;
  } catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}
