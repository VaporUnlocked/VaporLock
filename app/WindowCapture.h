#pragma once

#include "VideoInput.h"
#include <memory>
#include <optional>

namespace vaporlock::capture { struct TextureFrame; }

namespace vaporlock::video {

struct WindowCaptureTiming {
    std::optional<double> dequeueMs;
    std::optional<double> readbackMs;
    std::optional<double> cpuCopyMs;
};

class WindowInput {
public:
    WindowInput();
    ~WindowInput();
    bool open(HWND window, DWORD pid, int captureFps);
    std::pair<int, int> sourceSize() const noexcept;
    HANDLE frameReadyEvent() const noexcept;
    bool isClosed() const noexcept;
    std::optional<double> minimumUpdateIntervalMs() const noexcept;
    WindowCaptureTiming lastTiming() const noexcept;
    std::uint64_t discardedFrames() const noexcept;
    Input::Result poll(Crop crop, int captureFps, Frame& output,
                       std::shared_ptr<capture::TextureFrame>* gpuFrame = nullptr,
                       bool shareModelTexture = false);

private:
    struct State;
    std::unique_ptr<State> state_;
};

}
