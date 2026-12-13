#pragma once
// Explicitly enabled for observe-only measurements. Never includes images or coordinates.
class InferenceBenchmarkTrace {
public:
    explicit InferenceBenchmarkTrace(bool observeOnly) {
        if (!observeOnly) return;
        wchar_t path[32768]{};
        const DWORD count = GetEnvironmentVariableW(L"VAPORLOCK_BENCH_TRACE", path, ARRAYSIZE(path));
        if (!count || count >= ARRAYSIZE(path)) return;
        m_file = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (m_file == INVALID_HANDLE_VALUE) throw std::runtime_error("Could not create a new benchmark trace file.");
        m_buffer = "frame_id,observed_ns,after_inference_ns,result_ns,gpu_capture,source,detections,signature,preprocess_ms,model_ms,postprocess_ms,direct_capture_texture\n";
    }
    ~InferenceBenchmarkTrace() {
        if (m_file != INVALID_HANDLE_VALUE) { flush(); CloseHandle(m_file); }
    }
    bool active() const { return m_file != INVALID_HANDLE_VALUE; }
    void record(std::uint64_t id, AimTime observed, AimTime inferred, AimTime result, bool gpu,
                const char* source, const std::vector<Detection>& detections,
                double preprocessMs, double modelMs, double postprocessMs, bool directTexture = false) {
        if (m_file == INVALID_HANDLE_VALUE) return;
        const auto ns = [](AimTime t) { return std::chrono::duration_cast<std::chrono::nanoseconds>(t.time_since_epoch()).count(); };
        std::uint64_t signature = 14695981039346656037ULL;
        const auto mix = [&](std::int64_t value) {
            signature ^= static_cast<std::uint64_t>(value);
            signature *= 1099511628211ULL;
        };
        for (const auto& d : detections) {
            mix(d.classId); mix(std::llround(d.confidence * 10000));
            for (double v : {d.box.x, d.box.y, d.box.w, d.box.h}) mix(std::llround(v * 16));
        }
        m_buffer += std::to_string(id) + "," + std::to_string(ns(observed)) + "," + std::to_string(ns(inferred))
            + "," + std::to_string(ns(result)) + (gpu ? ",1," : ",0,") + source + "," + std::to_string(detections.size())
            + "," + std::to_string(signature) + "," + std::to_string(preprocessMs) + "," + std::to_string(modelMs)
            + "," + std::to_string(postprocessMs) + (directTexture ? ",1\n" : ",0\n");
        if (m_buffer.size() >= 8192 && !flush()) throw std::runtime_error("Could not write the benchmark trace.");
    }
private:
    bool flush() {
        DWORD written = 0;
        bool ok = WriteFile(m_file, m_buffer.data(), static_cast<DWORD>(m_buffer.size()), &written, nullptr)
            && written == m_buffer.size();
        m_buffer.clear();
        return ok;
    }
    HANDLE m_file = INVALID_HANDLE_VALUE;
    std::string m_buffer;
};
