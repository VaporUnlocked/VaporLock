#include "app/InferenceRuntime.h"
#include "app/DmlSession.h"
#include <filesystem>
#include <fstream>
#include <iostream>

void require(bool ok,const char* message) { if(!ok) throw std::runtime_error(message); }

#if ORT_API_VERSION >= 22 && !defined(ORT_MINIMAL_BUILD)
namespace {
struct TemporaryModel {
    wchar_t path[MAX_PATH]{};
    TemporaryModel() {
        require(GetTempFileNameW(std::filesystem::temp_directory_path().c_str(), L"vli", 0, path) != 0,
                "Could not create the input-shape fixture");
    }
    ~TemporaryModel() { DeleteFileW(path); }
};

// ONNX helper.make_model, IR 10, opset 18, one float Identity(image -> output).
// Keep the named dimensions in the serialized original: some model-editor
// versions discard their names when writing an optimized identity graph.
constexpr char dynamicNchw[] =
    "\010\012:Q\012\031\012\005image\022\006output\042\010Identity\022\001sZ!\012\005image\022\030\012\026\010"
    "\001\022\022\012\002\010\001\012\002\010\003\012\003\022\001h\012\003\022\001wb\016\012"
    "\006output\022\004\012\002\010\001B\004\012\000\020\022";
constexpr char mixedNhwc[] =
    "\010\012:Q\012\031\012\005image\022\006output\042\010Identity\022\001sZ!\012\005image\022\030\012\026\010"
    "\001\022\022\012\002\010\001\012\003\010\360\001\012\003\022\001w\012\002\010\003b\016\012"
    "\006output\022\004\012\002\010\001B\004\012\000\020\022";
constexpr char dynamicNhwc[] =
    "\010\012:Q\012\031\012\005image\022\006output\042\010Identity\022\001sZ!\012\005image\022\030\012\026\010"
    "\001\022\022\012\002\010\001\012\003\022\001h\012\003\022\001w\012\002\010\003b\016\012"
    "\006output\022\004\012\002\010\001B\004\012\000\020\022";
constexpr char fixedNchw[] =
    "\010\012:O\012\031\012\005image\022\006output\042\010Identity\022\001sZ\037\012\005image\022\026\012\024\010"
    "\001\022\020\012\002\010\001\012\002\010\003\012\002\010\002\012\002\010\002b\016\012"
    "\006output\022\004\012\002\010\001B\004\012\000\020\022";

template<std::size_t N>
void writeFixture(const wchar_t* path, const char (&model)[N]) {
    std::ofstream out(std::filesystem::path(path), std::ios::binary);
    out.exceptions(std::ios::badbit | std::ios::failbit);
    out.write(model, N - 1);
    out.close();
}

void verifyDeferredInput(const wchar_t* model) {
    auto env = std::make_unique<Ort::Env>(ORT_LOGGING_LEVEL_ERROR, "deferred-input-test");
    Ort::SessionOptions options;
    options.SetIntraOpNumThreads(1);
    options.SetInterOpNumThreads(1);
    auto session = std::make_unique<Ort::Session>(*env, model, options);
    vaporlock::inference::Runtime runtime(std::move(env), std::move(session), "image", {"output"}, {1,3,2,2},
                                         ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, nullptr, true);
    require(runtime.preparedFloats().capacity() == 0, "Unused CPU fallback allocated an image tensor");
    float undersized[1]{};
    bool rejected = false;
    try { runtime.run(undersized, 1, 0); }
    catch (const std::runtime_error& e) { rejected = std::string(e.what()).find("capacity is invalid") != std::string::npos; }
    require(rejected && runtime.preparedFloats().capacity() == 0,
            "External device validation did not use declared shape independently of CPU storage");
    require(runtime.run()[0].GetTensorData<float>()[11] == 0 && runtime.preparedFloats().size() == 12,
            "First ordinary Run did not initialize and bind the deferred CPU tensor");
    runtime.floats()[11] = 11;
    require(runtime.run()[0].GetTensorData<float>()[11] == 11, "CPU fallback lost its bound data");
    runtime.retireMetadataSession();
    require(runtime.preparedFloats()[11] == 11, "TensorRT metadata retirement invalidated CPU input");
}

void verifyImageShapes() {
    using namespace vaporlock::inference;
    Ort::Env env(ORT_LOGGING_LEVEL_ERROR, "shape-test");
    Ort::SessionOptions options;
    options.SetIntraOpNumThreads(1);
    options.SetInterOpNumThreads(1);
    TemporaryModel fixture;
    const auto check = [&](int width, int height, const std::vector<int64_t>& expected, DynamicImageAxes axes) {
        DynamicImageAxes source;
        auto session = openSpecializedImageSession(env, fixture.path, options, width, height, &source);
        require(source.width == axes.width && source.height == axes.height, "Original dynamic image axes were lost");
        require(source.channelsLast == axes.channelsLast, "Original channel layout was lost");
        const auto info = session.GetInputTypeInfo(0);
        const auto actual = info.GetTensorTypeAndShapeInfo().GetShape();
        if (actual != expected) {
            std::cerr << "Requested " << width << " x " << height << ", session returned";
            for (const auto dimension : actual) std::cerr << ' ' << dimension;
            std::cerr << '\n';
            throw std::runtime_error("Incorrect specialized input dimensions");
        }
        const auto count = checkedTensorElements(expected.data(), expected.size());
        std::vector<float> pixels(count);
        pixels.back() = 7.5F;
        auto memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
        auto input = Ort::Value::CreateTensor<float>(memory, pixels.data(), count, expected.data(), expected.size());
        const char* image = "image";
        const char* output = "output";
        const auto result = session.Run(Ort::RunOptions{nullptr}, &image, &input, 1, &output, 1);
        require(result[0].GetTensorTypeAndShapeInfo().GetShape() == expected &&
                result[0].GetTensorData<float>()[count - 1] == 7.5F, "Tensor did not execute at the selected shape");
    };
    writeFixture(fixture.path, dynamicNchw);
    check(320, 320, {1, 3, 320, 320}, {true, true});
    check(640, 640, {1, 3, 640, 640}, {true, true});
    check(320, 192, {1, 3, 192, 320}, {true, true});
    check(3, 32, {1, 3, 32, 3}, {true, true, false});
    bool oversizedRejected = false;
    try { openSpecializedImageSession(env, fixture.path, options, 100000, 100000); }
    catch (const std::invalid_argument&) { oversizedRejected = true; }
    require(oversizedRejected, "An oversized dynamic tensor reached session compilation");
    writeFixture(fixture.path, mixedNhwc);
    check(320, 192, {1, 240, 320, 3}, {true, false, true});
    writeFixture(fixture.path, dynamicNhwc);
    check(32, 3, {1, 3, 32, 3}, {true, true, true});
    writeFixture(fixture.path, fixedNchw);
    check(320, 320, {1, 3, 2, 2}, {});
    verifyDeferredInput(fixture.path);
}
}
#endif

int wmain(int argc,wchar_t** argv) {
    try {
        if (argc == 2 && std::wstring_view(argv[1]) == L"--image-shapes") {
#if ORT_API_VERSION >= 22 && !defined(ORT_MINIMAL_BUILD)
            verifyImageShapes();
            std::cout << "ONNX Runtime image specialization and inference passed.\n";
            return 0;
#else
            std::cout << "This ONNX Runtime has no model editor for spatial specialization.\n";
            return 77;
#endif
        }
        require(argc==2,"Fixture path missing");
        auto env=std::make_unique<Ort::Env>(ORT_LOGGING_LEVEL_ERROR,"metadata-test");
        Ort::SessionOptions options;
        options.SetIntraOpNumThreads(1); options.SetInterOpNumThreads(1);
        auto session=std::make_unique<Ort::Session>(*env,argv[1],options);
        vaporlock::inference::Runtime runtime(std::move(env),std::move(session),"image",{"output"},
            std::array<std::int64_t,4>{1,3,2,2},ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT);
        for(std::size_t i=0;i<runtime.floats().size();++i) runtime.floats()[i]=static_cast<float>(i);
        const auto& outputs=runtime.run();
        require(outputs.size()==1 && outputs[0].GetTensorData<float>()[11]==11,"CPU fixture did not run correctly");
        bool foreignRejected=false;
        std::thread foreign([&]{try{runtime.retireMetadataSession();}catch(const std::runtime_error&){foreignRejected=true;}});
        foreign.join();require(foreignRejected,"Foreign owner retired session");
        require(runtime.run()[0].GetTensorData<float>()[5]==5,"Rejected retirement damaged CPU session");
        auto* storage=runtime.floats().data();
        runtime.retireMetadataSession();
        require(runtime.floats().data()==storage && runtime.floats()[11]==11,"Retirement invalidated input storage");
        bool fallbackRejected=false;
        try{runtime.run();}catch(const std::runtime_error& e){fallbackRejected=std::string(e.what()).find("cannot execute CPU inference")!=std::string::npos;}
        require(fallbackRejected,"Retired metadata session allowed CPU fallback");
        runtime.cancel();
        std::cout << "Actual ORT CPU inference, ownership, metadata retirement and fallback rejection passed.\n";
        return 0;
    } catch(const std::exception& e) { std::cerr<<e.what()<<'\n';return 1; }
}
