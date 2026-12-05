#pragma once
#include "app/CaptureQualification.h"
#include "app/TrueCaptureGate.h"
#include <windows.h>
#include <bcrypt.h>
#include <objbase.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <condition_variable>
#include <deque>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iomanip>
#include <locale>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <unordered_map>

struct TrueCaptureStatus {
    std::uint64_t saved, dropped, errors;
    std::string lastError;
};

class TrueCaptureWriter {
public:
    using Pixels = std::vector<unsigned char>;
    using Encode = std::function<bool(int, int, const Pixels&, Pixels&)>;
    using Readback = std::function<bool(Pixels&)>;
    using Path = std::filesystem::path;

    TrueCaptureWriter(Path root, std::vector<std::string> classNames, Path modelFile, Encode encode)
        : root_(std::move(root)), names_(std::move(classNames)), model_(std::move(modelFile)),
          encode_(std::move(encode)), worker_([this] { run(); }) {}
    TrueCaptureWriter(const TrueCaptureWriter&) = delete;
    ~TrueCaptureWriter() { stop(); }

    bool available() const { return !closing_.load() && pending_.load() < 2; }
    TrueCaptureStatus status() const {
        std::lock_guard lock(errorMutex_);
        return {saved_.load(), dropped_.load(), errors_.load(), lastError_};
    }
    bool submit(int width, int height, const Pixels& bgra, std::vector<TrueCaptureBox> boxes,
                Readback readback = {}) {
        std::size_t checked = 0;
        const auto bytes = static_cast<std::size_t>(width) * static_cast<std::size_t>(height) * 4U;
        if (boxes.empty() || !captureBgraBytes(width, height, readback ? bytes : bgra.size(), checked)) {
            error("Frame dimensions, pixels or detections are missing.");
            return false;
        }
        {
            std::lock_guard lock(queueMutex_);
            if (!available()) { ++dropped_; return false; }
            ++pending_;
        }
        try {
            Job job{width, height, {}, std::move(boxes), std::move(readback)};
            if (!job.readback) job.pixels = bgra;
            {
                std::lock_guard lock(queueMutex_);
                queue_.push_back(std::move(job));
            }
            ready_.notify_one();
            return true;
        } catch (const std::exception& e) {
            {
                std::lock_guard lock(queueMutex_);
                --pending_;
            }
            ready_.notify_one();
            error(e.what());
            return false;
        }
    }
    void stop() {
        {
            std::lock_guard lock(queueMutex_);
            closing_ = true;
        }
        ready_.notify_one();
        if (worker_.joinable()) worker_.join();
    }

private:
    struct Job { int width, height; Pixels pixels; std::vector<TrueCaptureBox> boxes; Readback readback; };
    Path root_;
    std::vector<std::string> names_;
    Path model_;
    Encode encode_;
    std::string digest_;
    bool recovered_ = false;
    std::atomic_bool closing_{false};
    std::atomic<unsigned> pending_{0};
    std::atomic<std::uint64_t> saved_{0}, dropped_{0}, errors_{0};
    mutable std::mutex errorMutex_;
    std::string lastError_;
    std::mutex queueMutex_;
    std::condition_variable ready_;
    std::deque<Job> queue_;
    std::thread worker_; // Start only after every object used by the thread is constructed.

    void error(const std::string& message) {
        std::lock_guard lock(errorMutex_);
        lastError_ = message;
        ++errors_;
    }
    void run() {
        const auto com = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        for (;;) {
            Job job;
            {
                std::unique_lock lock(queueMutex_);
                ready_.wait(lock, [&] { return !queue_.empty() || (closing_ && !pending_); });
                if (queue_.empty()) break;
                job = std::move(queue_.front());
                queue_.pop_front();
            }
            try {
                if (FAILED(com)) throw std::runtime_error("Could not initialize the PNG worker.");
                save(job);
                ++saved_;
            } catch (const std::exception& e) { error(e.what()); }
              catch (...) { error("Unexpected error saving the frame."); }
            --pending_;
        }
        if (SUCCEEDED(com)) CoUninitialize();
    }

    static std::string hex(const unsigned char* data, std::size_t size) {
        static constexpr char digits[] = "0123456789abcdef";
        std::string result(size * 2, '0');
        for (std::size_t i = 0; i < size; ++i) {
            result[i * 2] = digits[data[i] >> 4];
            result[i * 2 + 1] = digits[data[i] & 15];
        }
        return result;
    }
    static std::string modelDigest(const Path& model) {
        std::ifstream input(model, std::ios::binary);
        if (!input) throw std::runtime_error("Cannot identify a model with unnamed classes. Check its model file.");
        struct Hash {
            BCRYPT_ALG_HANDLE algorithm{};
            BCRYPT_HASH_HANDLE hash{};
            ~Hash() {
                if (hash) BCryptDestroyHash(hash);
                if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
            }
        } h;
        if (BCryptOpenAlgorithmProvider(&h.algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0
            || BCryptCreateHash(h.algorithm, &h.hash, nullptr, 0, nullptr, 0, 0) < 0)
            throw std::runtime_error("Could not initialize model fingerprinting.");
        std::array<unsigned char, 65536> buffer;
        do {
            input.read(reinterpret_cast<char*>(buffer.data()), buffer.size());
            if (input.bad() || (!input.eof() && input.fail())
                || BCryptHashData(h.hash, buffer.data(), static_cast<ULONG>(input.gcount()), 0) < 0)
                throw std::runtime_error("Could not read the model fingerprint.");
        } while (!input.eof());
        std::array<unsigned char, 32> digest;
        if (BCryptFinishHash(h.hash, digest.data(), static_cast<ULONG>(digest.size()), 0) < 0)
            throw std::runtime_error("Could not finish model fingerprinting.");
        return hex(digest.data(), digest.size());
    }
    static bool validName(const std::string& s) {
        if (s.empty() || s.size() > INT_MAX || s.find_first_not_of(' ') == std::string::npos) return false;
        if (std::any_of(s.begin(), s.end(), [](unsigned char c){ return c < 32 || c == 127; })) return false;
        return MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.data(), static_cast<int>(s.size()), nullptr, 0) > 0;
    }
    std::string className(int id) {
        if (static_cast<std::size_t>(id) < names_.size() && !names_[id].empty()) {
            if (!validName(names_[id])) throw std::runtime_error("An observed model class contains an invalid name.");
            return names_[id];
        }
        if (digest_.empty()) digest_ = modelDigest(model_);
        return "model_" + digest_ + "_class_" + std::to_string(id);
    }
    struct Entry { std::string name; double x, y, w, h; };
    std::vector<Entry> entries(const Job& job) {
        std::vector<Entry> out;
        for (const auto& b : job.boxes) {
            if (b.classId < 0 || !std::isfinite(b.x) || !std::isfinite(b.y)
                || !std::isfinite(b.w) || !std::isfinite(b.h) || !std::isfinite(b.x+b.w)
                || !std::isfinite(b.y+b.h) || b.w <= 0 || b.h <= 0)
                throw std::runtime_error("A detection has an invalid class or box.");
            const double w = job.width, h = job.height;
            const double x1 = std::clamp(b.x, 0.0, w), x2 = std::clamp(b.x+b.w, 0.0, w);
            const double y1 = std::clamp(b.y, 0.0, h), y2 = std::clamp(b.y+b.h, 0.0, h);
            if (x2 > x1 && y2 > y1)
                out.push_back({className(b.classId), (x1+x2)/(2*w), (y1+y2)/(2*h), (x2-x1)/w, (y2-y1)/h});
        }
        if (out.empty()) throw std::runtime_error("No detection covers a pixel area inside the saved frame.");
        return out;
    }
    static void ownDirectory(const Path& path) {
        std::filesystem::create_directories(path);
        auto attr = GetFileAttributesW(path.c_str());
        if (attr == INVALID_FILE_ATTRIBUTES || !(attr & FILE_ATTRIBUTE_DIRECTORY) || (attr & FILE_ATTRIBUTE_REPARSE_POINT))
            throw std::runtime_error("A dataset directory is unavailable or redirects to another folder.");
    }
    static void write(const Path& path, const char* data, std::size_t size) {
        std::ofstream out;
        out.exceptions(std::ios::failbit | std::ios::badbit);
        out.open(path, std::ios::binary | std::ios::trunc);
        out.write(data, static_cast<std::streamsize>(size));
        out.close();
    }
    static void publish(const Path& src, const Path& dst, bool replace = false) {
        if (!MoveFileExW(src.c_str(), dst.c_str(), MOVEFILE_WRITE_THROUGH | (replace ? MOVEFILE_REPLACE_EXISTING : 0)))
            throw std::system_error(static_cast<int>(GetLastError()), std::system_category(), "Could not publish dataset file");
    }
    struct CatalogLock {
        HANDLE handle{INVALID_HANDLE_VALUE};
        explicit CatalogLock(const Path& root) {
            const auto file = root / L".vl-true-write.lock";
            const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(10);
            for (;;) {
                handle = CreateFileW(file.c_str(), GENERIC_READ | DELETE, 0, nullptr, OPEN_ALWAYS,
                                     FILE_ATTRIBUTE_HIDDEN | FILE_FLAG_DELETE_ON_CLOSE | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
                if (handle != INVALID_HANDLE_VALUE) break;
                const auto code = GetLastError();
                if ((code != ERROR_SHARING_VIOLATION && code != ERROR_ACCESS_DENIED && code != ERROR_DELETE_PENDING)
                    || std::chrono::steady_clock::now() >= deadline)
                    throw std::system_error(static_cast<int>(code), std::system_category(), "Could not lock classes.txt");
                std::this_thread::sleep_for(std::chrono::milliseconds(10));
            }
        }
        ~CatalogLock() { CloseHandle(handle); }
    };
    static bool ownId(const std::wstring& id) {
        return id.size() == 35 && id.starts_with(L"tc_") && id.find_first_not_of(L"0123456789abcdef", 3) == id.npos;
    }
    static bool cleanup(const Path& stage) {
        std::error_code ec;
        for (auto name : {L"image.png", L"label.txt", L"classes.txt"}) {
            std::filesystem::remove(stage / name, ec);
            if (ec) return false;
        }
        return std::filesystem::remove(stage, ec) && !ec;
    }
    void recover(const Path& staging) {
        for (const auto& d : std::filesystem::directory_iterator(staging)) {
            const auto id = d.path().filename().wstring();
            const auto attrs = GetFileAttributesW(d.path().c_str());
            if (!ownId(id) || attrs == INVALID_FILE_ATTRIBUTES || (attrs & FILE_ATTRIBUTE_REPARSE_POINT)
                || !(attrs & FILE_ATTRIBUTE_DIRECTORY)) continue;
            const auto label = root_ / L"labels" / (id + L".txt");
            const auto image = root_ / L"images" / (id + L".png");
            // Only a published label authorizes finishing a pair. The class catalog is published first.
            if (std::filesystem::exists(label) && !std::filesystem::exists(image)) {
                const auto staged = d.path() / L"image.png";
                const auto imageAttributes = GetFileAttributesW(staged.c_str());
                if (imageAttributes == INVALID_FILE_ATTRIBUTES || (imageAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)))
                    throw std::runtime_error("An interrupted True Capture pair is missing its staged image.");
                publish(staged, image);
            }
            cleanup(d.path());
        }
    }
    void save(Job& job) {
        std::size_t bytes = 0;
        // Return a shared capture texture to the live source immediately after copying its pixels.
        if (auto read = std::move(job.readback); read && !read(job.pixels))
            throw std::runtime_error("Could not read the captured pixels for these detections.");
        if (!captureBgraBytes(job.width, job.height, job.pixels.size(), bytes))
            throw std::runtime_error("The capture readback returned incomplete pixels.");
        const auto boxes = entries(job);
        Pixels png;
        if (!encode_(job.width, job.height, job.pixels, png) || png.empty())
            throw std::runtime_error("Could not encode the captured PNG.");
        Pixels{}.swap(job.pixels);
        ownDirectory(root_);
        CatalogLock lock(root_);
        ownDirectory(root_ / L"images");
        ownDirectory(root_ / L"labels");
        const auto staging = root_ / L".vl-true-stage";
        ownDirectory(staging);
        if (!recovered_) {
            const auto attr = GetFileAttributesW(staging.c_str());
            if (attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_HIDDEN))
                SetFileAttributesW(staging.c_str(), attr | FILE_ATTRIBUTE_HIDDEN);
            recover(staging);
            recovered_ = true;
        }
        const auto catalog = root_ / L"classes.txt";
        std::vector<std::string> classes;
        std::unordered_map<std::string, std::size_t> ids;
        if (std::filesystem::exists(catalog)) {
            const auto attr = GetFileAttributesW(catalog.c_str());
            if (attr == INVALID_FILE_ATTRIBUTES || (attr & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)))
                throw std::runtime_error("classes.txt is not a regular local file.");
            std::ifstream in(catalog, std::ios::binary);
            if (!in) throw std::runtime_error("Could not open the existing classes.txt.");
            for (std::string line; std::getline(in, line);) {
                if (classes.empty() && line.starts_with("\xef\xbb\xbf")) line.erase(0, 3);
                if (!line.empty() && line.back() == '\r') line.pop_back();
                if (!validName(line)) throw std::runtime_error("An existing classes.txt entry is invalid. Its class IDs were preserved.");
                ids.try_emplace(line, classes.size());
                classes.push_back(std::move(line));
            }
            if (!in.eof() || in.bad()) throw std::runtime_error("Could not read the complete classes.txt.");
        }
        if (classes.empty() && !std::filesystem::is_empty(root_ / L"labels"))
            throw std::runtime_error("Existing labels lack a class list. Restore classes.txt before adding captures.");
        const auto oldSize = classes.size();
        auto registerName = [&](const std::string& name) {
            const auto [it, added] = ids.try_emplace(name, classes.size());
            if (added) classes.push_back(name);
            return it->second;
        };
        // Preserve model order for a new catalog, while indexing existing datasets by their own class names.
        for (const auto& name : names_) if (validName(name)) registerName(name);
        std::ostringstream labels;
        labels.imbue(std::locale::classic());
        labels << std::setprecision(15);
        for (const auto& b : boxes)
            labels << registerName(b.name) << ' ' << b.x << ' ' << b.y << ' ' << b.w << ' ' << b.h << '\n';
        const auto text = labels.str();
        GUID guid{};
        if (FAILED(CoCreateGuid(&guid))) throw std::runtime_error("Could not allocate a unique sample name.");
        const auto id = "tc_" + hex(reinterpret_cast<const unsigned char*>(&guid), sizeof(guid));
        const auto stage = staging / id;
        if (!std::filesystem::create_directory(stage)) throw std::runtime_error("Capture filename collision.");
        const auto label = root_ / "labels" / (id + ".txt");
        const auto image = root_ / "images" / (id + ".png");
        bool labelVisible = false;
        try {
            write(stage / "image.png", reinterpret_cast<const char*>(png.data()), png.size());
            write(stage / "label.txt", text.data(), text.size());
            if (classes.size() != oldSize) {
                std::string value;
                for (const auto& name : classes) { value += name; value += '\n'; }
                write(stage / "classes.txt", value.data(), value.size());
                publish(stage / "classes.txt", catalog, true);
            }
            publish(stage / "label.txt", label);
            labelVisible = true;
            publish(stage / "image.png", image);
        } catch (...) {
            std::error_code ec;
            if (labelVisible) std::filesystem::remove(label, ec);
            if (!ec) cleanup(stage);
            recovered_ = false;
            throw;
        }
        cleanup(stage);
    }
};
