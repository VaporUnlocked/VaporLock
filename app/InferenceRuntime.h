#pragma once
#include <onnxruntime_cxx_api.h>
#include <array>
#include <atomic>
#include <cstdint>
#include <limits>
#include <memory>
#include <optional>
#include <string>
#include <stdexcept>
#include <thread>
#include <vector>
#include "CpuPlacement.h"
#include "InferenceShape.h"
#if VAPORLOCK_HAS_CUDA
#include "CudaGraphReplay.h"
#endif

namespace vaporlock::inference {

// One session, one Run owner. CPU-visible results are returned only after Run
// completes successfully. The environment, names, stable input storage, tensor
// wrappers share the same lifetime. Output slots are reset before every Run:
// provider-owned allocations must be refreshed even for declared static shapes.
class Runtime final {
public:
    Runtime(std::unique_ptr<Ort::Env> environment,std::unique_ptr<Ort::Session> session,
            std::string input,std::vector<std::string> outputs,
            std::array<std::int64_t,4> shape,ONNXTensorElementDataType type,const CpuPlacement* placement=nullptr,
            bool deferCpuInput=false)
        :m_environment(std::move(environment)),m_session(std::move(session)),
         m_inputName(std::move(input)),m_outputNames(std::move(outputs)),m_shape(shape),
         m_type(type),m_inputElements(checkedTensorElements(shape.data(),shape.size())),
         m_owner(std::this_thread::get_id()),m_placement(placement) {
        if(!m_environment || !m_session || m_inputName.empty() || m_outputNames.empty())
            throw std::invalid_argument("Incomplete inference session.");
        if(type!=ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT && type!=ONNX_TENSOR_ELEMENT_DATA_TYPE_UINT8)
            throw std::invalid_argument("Unsupported image tensor type.");
        for(const auto& name:m_outputNames) m_outputPointers.push_back(name.c_str());
        m_outputs.reserve(m_outputNames.size());
        for(std::size_t index=0;index<m_outputNames.size();++index) m_outputs.emplace_back(nullptr);
        if(!deferCpuInput) bindCpuInput();
    }
    Runtime(const Runtime&)=delete;
    Runtime& operator=(const Runtime&)=delete;
    std::vector<float>& floats() {
        if(m_floats.empty() && m_type==ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT) m_floats.resize(m_inputElements);
        return m_floats;
    }
    std::vector<std::uint8_t>& bytes() {
        if(m_bytes.empty() && m_type==ONNX_TENSOR_ELEMENT_DATA_TYPE_UINT8) m_bytes.resize(m_inputElements);
        return m_bytes;
    }
    // TensorRT also accepts an external device tensor. Reading this view must
    // not allocate the host image that CPU preprocessing would otherwise fill.
    const std::vector<float>& preparedFloats() const noexcept { return m_floats; }
#if VAPORLOCK_HAS_CUDA
    void enableCudaGraph(HMODULE ortModule, int device) {
        m_options.AddConfigEntry("gpu_graph_id","-1");
        m_cudaGraph=std::make_unique<CudaGraphReplay>(*m_session,ortModule,device);
    }

    bool cudaGraphActive() const noexcept { return m_cudaGraph && !m_cudaGraphRetired; }
#endif
    // Only cancellation may be called from another thread. The owner must join
    // its Run before destroying this object. A stuck provider remains subject
    // to the existing owned-process Stop timeout, never a detached thread.
    void cancel() {
        m_cancelled=true;
        m_options.SetTerminate();
#if VAPORLOCK_HAS_CUDA
        m_graphOptions.SetTerminate();
#endif
    }
    // TensorRT executes the model itself. Keep only tensor storage/ORT views;
    // discard the metadata session's CPU graph, weights and thread pool.
    void retireMetadataSession() {
        if (std::this_thread::get_id() != m_owner || m_cancelled)
            throw std::runtime_error("Cannot retire a foreign or cancelled metadata session.");
        m_session.reset();
    }
    const std::vector<Ort::Value>& run(float* deviceInput=nullptr,std::size_t deviceCapacity=0,int deviceId=0) {
        if (!m_session) throw std::runtime_error("TensorRT metadata session cannot execute CPU inference.");
        if(std::this_thread::get_id()!=m_owner || m_cancelled)
            throw std::runtime_error("Inference session is cancelled or used by another owner.");
        if(deviceInput && (m_type!=ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT || deviceCapacity<m_inputElements || deviceId<0 || deviceId>=64))
            throw std::runtime_error("CUDA image tensor capacity is invalid.");
        if(!deviceInput && (!m_input || m_boundDevice)) bindCpuInput();
#if VAPORLOCK_HAS_CUDA
        if(cudaGraphActive()) {
            try {
                const void* input = deviceInput ? static_cast<const void*>(deviceInput)
                    : m_type==ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT ? static_cast<const void*>(m_floats.data()) : m_bytes.data();
                const auto& output = m_cudaGraph->run(*m_session,m_graphOptions,input,deviceInput!=nullptr);
                if(m_cancelled) throw std::runtime_error("Inference session was cancelled.");
                return output;
            } catch(const std::exception&) {
                if(m_cancelled) throw;
                m_cudaGraphRetired = true;
            }
        }
#endif
        if(deviceInput) {
            if(deviceInput!=m_boundDevice || deviceId!=m_boundDeviceId) {
                Ort::MemoryInfo memory("Cuda",OrtDeviceAllocator,deviceId,OrtMemTypeDefault);
                m_input=Ort::Value::CreateTensor<float>(memory,deviceInput,m_inputElements,m_shape.data(),m_shape.size());
                m_boundDevice=deviceInput;
                m_boundDeviceId=deviceId;
            }
        }
        return runTensor(*m_input);
    }
#if VAPORLOCK_FORCE_DML
    const std::vector<Ort::Value>& runGpuInput(const Ort::Value& input) {
        if (!m_session || std::this_thread::get_id() != m_owner || m_cancelled)
            throw std::runtime_error("DirectML inference session is cancelled or used by another owner.");
        auto information = input.GetTensorTypeAndShapeInfo();
        std::array<int64_t,4> shape{};
        if (information.GetElementType() != m_type || information.GetDimensionsCount() != shape.size())
            throw std::runtime_error("The DirectML image tensor does not match the model input.");
        Ort::ThrowOnError(Ort::GetApi().GetDimensions(information, shape.data(), shape.size()));
        if (shape != m_shape) throw std::runtime_error("The DirectML image size does not match the model input.");
        return runTensor(input);
    }
#endif
private:
    const std::vector<Ort::Value>& runTensor(const Ort::Value& tensor) {
        // DirectML mixed-output fixture regression showed stale fixed-shape
        // results when caller allocations were retained. Keep the vector/names,
        // but let ORT provide every result anew; never assume shape proves reuse.
        for(auto& output:m_outputs) output=Ort::Value{nullptr};
        const char* input=m_inputName.c_str();
        // Run synchronizes device work before these CPU output tensors are
        // decoded. Never disable synchronization or expose device memory as CPU.
        {
            CpuPlacement::Scope placement(m_placement);
            m_session->Run(m_options,&input,&tensor,1,m_outputPointers.data(),m_outputs.data(),m_outputs.size());
        }
        if(m_cancelled) throw std::runtime_error("Inference session was cancelled.");
        return m_outputs;
    }
    void bindCpuInput() {
        auto memory=Ort::MemoryInfo::CreateCpu(OrtArenaAllocator,OrtMemTypeDefault);
        if(m_type==ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT)
            m_input=Ort::Value::CreateTensor<float>(memory,floats().data(),m_inputElements,m_shape.data(),m_shape.size());
        else m_input=Ort::Value::CreateTensor<std::uint8_t>(memory,bytes().data(),m_inputElements,m_shape.data(),m_shape.size());
        m_boundDevice=nullptr;
        m_boundDeviceId=-1;
    }
    std::unique_ptr<Ort::Env> m_environment;
    std::unique_ptr<Ort::Session> m_session;
    std::string m_inputName;
    std::vector<std::string> m_outputNames;
    std::vector<const char*> m_outputPointers;
    std::array<std::int64_t,4> m_shape;
    ONNXTensorElementDataType m_type;
    std::size_t m_inputElements;
    std::thread::id m_owner;
    const CpuPlacement* m_placement=nullptr;
    std::vector<float> m_floats;
    std::vector<std::uint8_t> m_bytes;
    std::optional<Ort::Value> m_input;
    float* m_boundDevice=nullptr;
    int m_boundDeviceId=-1;
    std::vector<Ort::Value> m_outputs;
    Ort::RunOptions m_options;
#if VAPORLOCK_HAS_CUDA
    Ort::RunOptions m_graphOptions;
    std::unique_ptr<CudaGraphReplay> m_cudaGraph;
    bool m_cudaGraphRetired = false;
#endif
    std::atomic<bool> m_cancelled{false};
};
} // namespace vaporlock::inference
