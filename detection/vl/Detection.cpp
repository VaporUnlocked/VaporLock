#include "Detection.h"
#include "ImagePreparation.h"

#include <algorithm>
#include <cmath>
#include <type_traits>

namespace vaporlock::vl {
namespace {

constexpr std::size_t maxDetections = 100;
constexpr std::size_t maxCandidates = 3000;
constexpr float minimumVoteRatio = 0.25f;
constexpr float minimumConsensusOverlap = 0.55f;

bool probability(float value) {
    return value >= 0.f && value <= 1.f;
}

float sigmoid(float value) {
    return 1.f / (1.f + std::exp(-std::clamp(value, -80.f, 80.f)));
}

float intersectionOverUnion(const Detection& first, const Detection& second) {
    const float width = std::min(first.right, second.right) - std::max(first.left, second.left);
    if (width <= 0.f) return 0.f;
    const float height = std::min(first.bottom, second.bottom) - std::max(first.top, second.top);
    if (height <= 0.f) return 0.f;
    const float intersection = width * height;
    const float firstArea = (first.right - first.left) * (first.bottom - first.top);
    const float secondArea = (second.right - second.left) * (second.bottom - second.top);
    return intersection / (firstArea + secondArea - intersection);
}

struct Candidate {
    Detection box;
    std::size_t order;
};

struct TracedCandidate : Candidate {
    std::size_t headIndex;
    std::size_t cell;
};

template<bool Trace>
using DecodeCandidate = std::conditional_t<Trace, TracedCandidate, Candidate>;

template<bool Trace>
using DecodedDetection = std::conditional_t<Trace, DetectionWithProvenance, Detection>;

template<class Retained>
decltype(auto) retainedBox(Retained& value) {
    if constexpr (std::is_same_v<std::remove_cv_t<Retained>, Detection>) {
        return (value);
    } else {
        return (value.box);
    }
}

bool ranksBefore(const Candidate& first, const Candidate& second) {
    if (first.box.score != second.box.score) return first.box.score > second.box.score;
    return first.order < second.order;
}

struct BoxVote {
    float left{};
    float top{};
    float right{};
    float bottom{};
    float weight{};
    float support{};

    void add(const Detection& box) {
        const float influence = std::max(1e-6f, box.score * box.score);
        left += influence * box.left;
        top += influence * box.top;
        right += influence * box.right;
        bottom += influence * box.bottom;
        weight += influence;
    }

    void refine(Detection& box, const ContentRect& content) const {
        box.left = std::clamp(left / weight, content.left, content.right);
        box.top = std::clamp(top / weight, content.top, content.bottom);
        box.right = std::clamp(right / weight, content.left, content.right);
        box.bottom = std::clamp(bottom / weight, content.top, content.bottom);
    }
};

bool decodeGeometry(Detection& box, const Tensor& head, std::size_t cell, std::size_t plane,
                    float stride, const ContentRect& content) {
    const float dx = head.values[cell];
    const float dy = head.values[plane + cell];
    const float logWidth = head.values[2 * plane + cell];
    const float logHeight = head.values[3 * plane + cell];
    if (!std::isfinite(dx) || !std::isfinite(dy) || !std::isfinite(logWidth) || !std::isfinite(logHeight)) {
        return false;
    }

    const float x = (static_cast<float>(cell % head.shape.width) + 0.5f + std::clamp(dx, -4.f, 4.f)) * stride;
    const float y = (static_cast<float>(cell / head.shape.width) + 0.5f + std::clamp(dy, -4.f, 4.f)) * stride;
    const float halfWidth = 0.5f * stride * std::exp(std::clamp(logWidth, -4.f, 4.f));
    const float halfHeight = 0.5f * stride * std::exp(std::clamp(logHeight, -4.f, 4.f));
    box.left = std::clamp(x - halfWidth, content.left, content.right);
    box.top = std::clamp(y - halfHeight, content.top, content.bottom);
    box.right = std::clamp(x + halfWidth, content.left, content.right);
    box.bottom = std::clamp(y + halfHeight, content.top, content.bottom);
    return box.right > box.left && box.bottom > box.top;
}

template<bool Trace>
std::vector<DecodedDetection<Trace>> suppress(std::vector<DecodeCandidate<Trace>>& ranked,
                                              const Calibration& calibration, float minimumConfidence,
                                              const ContentRect& content) {
    const bool accumulate = calibration.voteIou > 0.f || calibration.consensusWeight > 0.f;
    const bool orderedVoting = accumulate && ranked.size() <= maxDetections;
    const bool filterTail = accumulate && !orderedVoting;
    const auto leadEnd = filterTail ? std::partition(ranked.begin(), ranked.end(), [minimumConfidence](const Candidate& entry) {
        return entry.box.score >= minimumConfidence;
    }) : ranked.end();
    const auto leadCount = static_cast<std::size_t>(leadEnd - ranked.begin());
    if (!leadCount) return {};

    std::vector<DecodedDetection<Trace>> kept;
    kept.reserve(std::min(maxDetections, leadCount));
    std::vector<BoxVote> votes;
    if (accumulate) votes.reserve(kept.capacity());
    const auto firstSuppressor = [&](const Detection& box, float& sharedArea) {
        return std::find_if(kept.begin(), kept.end(), [&](const auto& entry) {
            const auto& previous = retainedBox(entry);
            if (box.classId != previous.classId) return false;
            sharedArea = intersectionOverUnion(box, previous);
            return sharedArea > calibration.nmsIou;
        });
    };
    const auto voteFor = [&](const Detection& box, std::size_t index, float sharedArea) {
        auto& vote = votes[index];
        if (calibration.voteIou > 0.f && sharedArea >= calibration.voteIou) vote.add(box);
        if (calibration.consensusWeight > 0.f && sharedArea >= minimumConsensusOverlap) {
            vote.support += box.score * sharedArea;
        }
    };

    // Suppression needs candidates in rank order. Grow the next batch when
    // overlaps keep the first batch from filling the output.
    auto first = ranked.begin();
    auto batch = std::min(maxDetections, leadCount);
    while (first != leadEnd && kept.size() < maxDetections) {
        const auto remaining = static_cast<std::size_t>(leadEnd - first);
        const auto last = first + std::min(remaining, batch);
        if (last != leadEnd) std::nth_element(first, last, leadEnd, ranksBefore);
        std::sort(first, last, ranksBefore);
        for (; first != last && kept.size() < maxDetections; ++first) {
            const Detection& box = first->box;
            const bool canKeep = !orderedVoting || box.score >= minimumConfidence;
            if (!canKeep && (kept.empty() || box.score < minimumVoteRatio * retainedBox(kept.back()).score)) {
                first = leadEnd;
                break;
            }
            float sharedArea = 0.f;
            const auto suppressor = firstSuppressor(box, sharedArea);
            if (suppressor == kept.end()) {
                if (!canKeep) continue;
                if constexpr (Trace) kept.push_back({box, first->headIndex, first->cell});
                else kept.push_back(box);
                if (accumulate) {
                    auto& vote = votes.emplace_back();
                    if (calibration.voteIou > 0.f) vote.add(box);
                }
            } else if (accumulate && box.score >= minimumVoteRatio * retainedBox(*suppressor).score) {
                voteFor(box, static_cast<std::size_t>(suppressor - kept.begin()), sharedArea);
            }
        }
        batch += std::min(batch, leadCount - batch);
    }
    if (!accumulate) return kept;

    if (filterTail) {
        // With a large pool, most remaining candidates cannot contribute.
        // Sort only actual contributors, keeping the original summation order.
        struct TailVote {
            const Candidate* candidate;
            std::size_t suppressor;
            float sharedArea;
        };
        std::vector<TailVote> tail;
        const float scoreFloor = minimumVoteRatio * retainedBox(kept.back()).score;
        const float overlapFloor = calibration.voteIou == 0.f ? minimumConsensusOverlap :
            calibration.consensusWeight == 0.f ? calibration.voteIou :
            std::min(calibration.voteIou, minimumConsensusOverlap);
        for (; first != ranked.end(); ++first) {
            const auto& box = first->box;
            if (box.score < scoreFloor) continue;
            float sharedArea = 0.f;
            const auto suppressor = firstSuppressor(box, sharedArea);
            if (suppressor != kept.end() && sharedArea >= overlapFloor && box.score >= minimumVoteRatio * retainedBox(*suppressor).score) {
                tail.push_back({&*first, static_cast<std::size_t>(suppressor - kept.begin()), sharedArea});
            }
        }
        std::sort(tail.begin(), tail.end(), [](const TailVote& a, const TailVote& b) {
            return ranksBefore(*a.candidate, *b.candidate);
        });
        for (const auto& vote : tail) {
            voteFor(vote.candidate->box, vote.suppressor, vote.sharedArea);
        }
    }

    for (std::size_t index = 0; index < votes.size(); ++index) {
        auto& box = retainedBox(kept[index]);
        const auto& vote = votes[index];
        if (calibration.voteIou > 0.f) vote.refine(box, content);
        if (calibration.consensusWeight > 0.f) {
            const float support = vote.support / std::max(box.score, 1e-6f);
            box.score *= 1.f - calibration.consensusWeight / (1.f + support);
        }
    }
    if (calibration.consensusWeight > 0.f) {
        std::erase_if(kept, [minimumConfidence](const auto& entry) {
            return retainedBox(entry).score < minimumConfidence;
        });
        std::stable_sort(kept.begin(), kept.end(), [](const auto& first, const auto& second) {
            return retainedBox(first).score > retainedBox(second).score;
        });
    }
    return kept;
}

template<bool Trace>
std::vector<DecodedDetection<Trace>> decode(const Model& model, std::span<const Tensor> heads,
                                           float minimumConfidence, std::optional<ContentRect> content) {
    const auto& calibration = model.calibration;
    if (!probability(minimumConfidence) || !(calibration.nmsIou > 0.f && calibration.nmsIou < 1.f) ||
        !(calibration.voteIou == 0.f || (calibration.voteIou >= calibration.nmsIou && calibration.voteIou < 1.f)) ||
        !probability(calibration.qualityPower) || !probability(calibration.consensusWeight)) {
        throw ModelError("Invalid VL detection score or calibration");
    }
    if (model.input.height == 0 || model.input.width == 0 || heads.empty() || heads.size() != model.heads.size() ||
        model.classes.empty() || model.classes.size() > maximumClassCount) {
        throw ModelError("Invalid VL detection head layout");
    }
    const float inputWidth = static_cast<float>(model.input.width);
    const float inputHeight = static_cast<float>(model.input.height);
    const auto bounds = content.value_or(ContentRect{0.f, 0.f, inputWidth, inputHeight});
    if (!(bounds.left >= 0.f && bounds.top >= 0.f && bounds.right <= inputWidth && bounds.bottom <= inputHeight &&
          bounds.right > bounds.left && bounds.bottom > bounds.top)) {
        throw ModelError("Invalid VL detection content rectangle");
    }

    // Calibration can reduce a lead score. Neighboring boxes may still
    // support a surviving lead when they score below the final cutoff.
    const auto candidateConfidence = calibration.voteIou > 0.f || calibration.consensusWeight > 0.f
        ? minimumConfidence * minimumVoteRatio
        : minimumConfidence;
    // Sigmoid is monotone and bounded by exp(x) for negative x. Avoid
    // evaluating quality for cells that cannot meet the score floor.
    const float logitFloor = candidateConfidence > 0.f ? std::log(candidateConfidence) : -80.f;
    const float classLogitFloor = sigmoid(logitFloor) < candidateConfidence ? logitFloor : -80.f;
    std::vector<DecodeCandidate<Trace>> ranked;
    ranked.reserve(256);
    const auto trim = [&] {
        std::nth_element(ranked.begin(), ranked.begin() + maxCandidates, ranked.end(), ranksBefore);
        ranked.resize(maxCandidates);
    };
    std::size_t order = 0;
    const auto classCount = static_cast<std::uint32_t>(model.classes.size());

    for (std::size_t index = 0; index < heads.size(); ++index) {
        const auto& spec = model.heads[index];
        const auto& head = heads[index];
        if (spec.tensor == 0 || spec.stride == 0 || head.shape != tensorShape(model, spec.tensor) ||
            head.shape.channels != classCount + 5 || head.shape.height == 0 || head.shape.width == 0 ||
            model.input.height % spec.stride != 0 || model.input.width % spec.stride != 0 ||
            head.shape.height != model.input.height / spec.stride ||
            head.shape.width != model.input.width / spec.stride || head.shape.elements() != head.values.size()) {
            throw ModelError("VL detection head shape does not match the model and input stride");
        }

        const auto plane = head.values.size() / head.shape.channels;
        const float stride = static_cast<float>(spec.stride);
        for (std::size_t cell = 0; cell < plane; ++cell) {
            float quality = 1.f;
            bool hasQuality = calibration.qualityPower == 0.f;
            Detection box;
            bool decoded = false;
            for (std::uint32_t classId = 0; classId < classCount; ++classId) {
                const auto classPlane = static_cast<std::size_t>(classId) + 5;
                const float logit = head.values[classPlane * plane + cell];
                if (!std::isfinite(logit) || (classLogitFloor > -80.f && logit < classLogitFloor)) continue;
                const float classScore = sigmoid(logit);
                if (classScore < candidateConfidence) continue;
                if (!hasQuality) {
                    const float qualityLogit = head.values[4 * plane + cell];
                    if (!std::isfinite(qualityLogit)) break;
                    quality = sigmoid(qualityLogit);
                    if (calibration.qualityPower < 1.f) quality = std::pow(quality, calibration.qualityPower);
                    if (quality < candidateConfidence) break;
                    hasQuality = true;
                }
                const float score = quality * classScore;
                if (score < candidateConfidence) continue;
                if (!decoded) {
                    if (!decodeGeometry(box, head, cell, plane, stride, bounds)) break;
                    decoded = true;
                }
                box.classId = classId;
                box.score = score;
                if constexpr (Trace) ranked.push_back({{box, order++}, index, cell});
                else ranked.push_back({box, order++});
                if (ranked.size() == 2 * maxCandidates) trim();
            }
        }
    }
    if (ranked.size() > maxCandidates) trim();
    return suppress<Trace>(ranked, calibration, minimumConfidence, bounds);
}

} // namespace

ContentRect visibleContentRect(const FrameTransform& transform) noexcept {
    return {static_cast<float>(transform.padX), static_cast<float>(transform.padY),
            static_cast<float>(std::uint64_t{transform.padX} + transform.resizedWidth),
            static_cast<float>(std::uint64_t{transform.padY} + transform.resizedHeight)};
}

std::vector<Detection> decodeHeads(const Model& model, std::span<const Tensor> heads, float minimumConfidence,
                                   std::optional<ContentRect> content) {
    return decode<false>(model, heads, minimumConfidence, content);
}

std::vector<DetectionWithProvenance> decodeHeadsWithProvenance(
    const Model& model, std::span<const Tensor> heads, float minimumConfidence, std::optional<ContentRect> content) {
    return decode<true>(model, heads, minimumConfidence, content);
}

} // namespace vaporlock::vl
