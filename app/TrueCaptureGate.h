#pragma once
#include <chrono>
#include <cmath>
#include <optional>
#include <vector>

struct TrueCaptureBox { int classId; double x, y, w, h; };

namespace vaporlock::true_capture {
// Detector scores arrive as float32, including the .cloud wire protocol.
constexpr double minimumScore = static_cast<double>(0.95F);

struct Observations {
    std::vector<TrueCaptureBox> boxes;

    void observe(int id, double score, double x, double y, double w, double h) {
        if (id >= 0 && score >= minimumScore && score <= 1.0
            && std::isfinite(x) && std::isfinite(y) && std::isfinite(w) && std::isfinite(h)
            && w > 0 && h > 0) boxes.push_back({id, x, y, w, h});
    }
    void supplement(const Observations& extra, std::size_t limit) {
        for (const auto& box : extra.boxes) {
            if (boxes.size() >= limit) break;
            boxes.push_back(box);
        }
    }
};

class Cadence {
    using Clock = std::chrono::steady_clock;
    std::optional<Clock::time_point> last;
public:
    bool due(Clock::time_point now) const {
        return !last || now - *last >= std::chrono::milliseconds(120);
    }
    template<class Submit>
    void admit(Clock::time_point now, Submit&& submit) {
        if (due(now) && submit()) last = now;
    }
};
}
