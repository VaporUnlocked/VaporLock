#pragma once

static void runTrueCaptureCloudWireTest() {
    std::wostringstream endpoint;
    endpoint << cloud_native::pipePrefix() << std::hex << std::setw(32) << std::setfill(L'0') << GetCurrentProcessId();
    const auto name = endpoint.str(), path = L"\\\\.\\pipe\\" + name;
    ScopedWinHandle server{CreateNamedPipeW(path.c_str(), PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
        PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS, 1,4096,4096,0,nullptr)};
    require(server.value != INVALID_HANDLE_VALUE, "could not open a private .cloud fixture");
    cloud_native::Detector detector;
    detector.connect(name,GetCurrentProcessId());
    const CaptureFrameIdentity identity{17,17,3,2};
    AppConfig config;
    config.confidence=.99;config.maxDetections=2;config.outputMaxObservationAgeMs=2000;
    vaporlock::true_capture::Observations observations;
    const std::vector<unsigned char> pixels(8*8*4,91);
    auto client=std::async(std::launch::async,[&] {
        return detector.detect(8,8,pixels,config,identity,&observations);
    });
    constexpr DWORD wireBytes=sizeof(cloud_native::Frame)+sizeof(CaptureFrameIdentity)+8*8*4;
    DWORD buffered=0;
    const auto deadline=AimClock::now()+std::chrono::seconds(2);
    while (buffered<wireBytes && AimClock::now()<deadline) {
        require(PeekNamedPipe(server.value,nullptr,0,nullptr,&buffered,nullptr)!=FALSE,"failed to read .cloud request");
        if (buffered<wireBytes) Sleep(1);
    }
    require(buffered==wireBytes,".cloud fixture did not receive an entire capture request");
    std::array<unsigned char,wireBytes> bytes;
    DWORD count=0;
    require(ReadFile(server.value,bytes.data(),wireBytes,&count,nullptr) && count==wireBytes, "missing .cloud frame");
    cloud_native::Frame frame{};
    std::memcpy(&frame,bytes.data(),sizeof(frame));
    require(frame.confidence==.95F && frame.maximum==2 && frame.width==8 && frame.height==8
            && std::equal(pixels.begin(),pixels.end(),bytes.end()-pixels.size()),
            "capture confidence or exact .cloud input pixels changed");
    cloud_native::Result reply{};
    std::memcpy(reply.magic,"VLCRES01",8);
    reply.sequence=frame.sequence;reply.captured=frame.captured;
    reply.width=8;reply.height=8;reply.count=2;reply.bytes=2*sizeof(cloud_native::Item);reply.maximum=1;reply.identity=identity;
    std::array<cloud_native::Item,2> boxes{};
    boxes[0]={1,1,5,5,1.F}; boxes[1]={5,5,7,7,.95F};
    require(WriteFile(server.value,&reply,sizeof(reply),&count,nullptr) && count==sizeof(reply)
            && WriteFile(server.value,boxes.data(),sizeof(boxes),&count,nullptr) && count==sizeof(boxes),
            "failed to deliver captured .cloud fixture result");
    const auto target=client.get();
    require(target.size()==1 && target[0].box.x==1 && target[0].label==L"player"
            && observations.boxes.size()==2 && observations.boxes[1].x==5 && observations.boxes[1].w==2,
            ".cloud lost the capture-only label or changed the target set");
}

static void runTrueCaptureGateTests() {
    using namespace vaporlock::true_capture;
    using namespace std::chrono_literals;
    runTrueCaptureCloudWireTest();
    require(modelClassNames(LR"(["one, two","box\u00e9","a\"b"])") ==
            std::vector<std::wstring>{L"one, two",L"box\u00e9",L"a\"b"}, "ONNX JSON list labels were misidentified");
    require(modelClassNames(LR"({2: "it's", '0': 'first',})") ==
            std::vector<std::wstring>{L"first",L"",L"it's"}, "sparse Python-style class metadata lost its numeric IDs");
    require(modelClassNames(L"{4150:'excessive'}").empty() && modelClassNames(L"['broken]").empty(),
            "malformed model name metadata supplied a misleading label");
    Observations facts;
    facts.observe(1, std::nextafter(0.95F, 0.F), 0, 1, 2, 3);
    facts.observe(2, 1.01, 0, 1, 2, 3);
    facts.observe(3, 1.0, 0, 1, 0, 3);
    facts.observe(-1, 1.0, 0, 1, 2, 3);
    facts.observe(1, std::numeric_limits<double>::quiet_NaN(), 0, 1, 2, 3);
    facts.observe(3, 1.0, 0, std::numeric_limits<double>::infinity(), 2, 3);
    facts.observe(4, 0.95F, 0, 1, 2, 3);
    facts.observe(5, 1.00F, 2, 1, 4, 1);
    require(facts.boxes.size() == 2 && facts.boxes[0].classId == 4 && facts.boxes[1].w == 4,
            "invalid box/score or incorrect float32 95% boundary");
    Observations first, visible;
    first.observe(1, .96, 0,0,2,2);
    visible.observe(1, .999, 4,0,2,2);
    visible.supplement(first,1);
    require(visible.boxes.size()==1 && visible.boxes[0].x==4,
            "an earlier capture-only semantic component displaced the actual target");

    const auto start = AimClock::now();
    Cadence cadence;
    int attempts = 0;
    cadence.admit(start, [&] { ++attempts; return false; });
    cadence.admit(start + 1ms, [&] { ++attempts; return true; });
    cadence.admit(start + 120ms, [&] { ++attempts; return true; });
    cadence.admit(start + 121ms, [&] { ++attempts; return true; });
    require(attempts == 3 && !cadence.due(start + 240ms) && cadence.due(start + 241ms),
            "True Capture must pace admissions and retry a rejected job without waiting");
    AppConfig config;
    require(config.trueCaptureRoot.empty() && config.trueCaptureEnabled
            && applyLiveSetting(config,L"true_capture_enabled",L"0") && !config.trueCaptureEnabled
            && !applyLiveSetting(config,L"true_capture_enabled",L"invalid")
            && applyLiveSetting(config,L"true_capture_enabled",L"true") && config.trueCaptureEnabled,
            "invalid live True Capture setting semantics");

    using Microsoft::WRL::ComPtr;
    ComPtr<ID3D11Device> gpu;
    ComPtr<ID3D11DeviceContext> context;
    auto createDevice = [&](D3D_DRIVER_TYPE driver) {
        return SUCCEEDED(D3D11CreateDevice(nullptr,driver,nullptr,0,nullptr,0,D3D11_SDK_VERSION,
                                           gpu.GetAddressOf(),nullptr,context.GetAddressOf()));
    };
    const bool hardware = createDevice(D3D_DRIVER_TYPE_HARDWARE);
    require(hardware || createDevice(D3D_DRIVER_TYPE_WARP), "unable to create D3D11 test device");
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = 4; desc.Height = 2; desc.ArraySize = desc.MipLevels = desc.SampleDesc.Count = 1;
    desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    const std::array<std::uint32_t,8> sourcePixels{1,2,3,4,5,6,7,8};
    D3D11_SUBRESOURCE_DATA sourceData{sourcePixels.data(),16,0};
    ComPtr<ID3D11Texture2D> source;
    require(SUCCEEDED(gpu->CreateTexture2D(&desc,&sourceData,source.GetAddressOf())), "could not allocate test texture");
    vaporlock::capture::DesktopTexturePool pool;
    D3D11_BOX crop{1,0,0,3,2,1};
    DesktopCapture::Frame frame;
    frame.frameWidth = frame.frameHeight = 2; frame.fresh = true;
    frame.texture = pool.capture(gpu.Get(),context.Get(),source.Get(),crop);
    require(frame.texture != nullptr, "could not capture native D3D11 test texture");
    struct Sink {
        std::vector<TrueCaptureBox> boxes;
        std::function<bool(std::vector<unsigned char>&)> read;
        bool submit(int,int,const std::vector<unsigned char>& input,std::vector<TrueCaptureBox> b,
                    std::function<bool(std::vector<unsigned char>&)> r) {
            if (!input.empty()) return false;
            boxes=std::move(b);read=std::move(r);return true;
        }
    } sink;
    require(!submitTrueCapture(sink,frame,true,facts) && !sink.read, "unredacted GPU texture escaped with a privacy mask");
    frame.fresh = false;
    require(!submitTrueCapture(sink,frame,false,facts), "stale frame consumed the observations");
    frame.fresh = true;
    require(submitTrueCapture(sink,frame,false,facts) && sink.read && sink.boxes.size()==2,
            "exact texture was not retained for deferred readback");
    frame.texture.reset();
    const std::array<std::uint32_t,8> nextPixels{};
    context->UpdateSubresource(source.Get(),0,nullptr,nextPixels.data(),16,0);
    auto next=pool.capture(gpu.Get(),context.Get(),source.Get(),crop);
    require(next!=nullptr, "capture stalled while one frame was admitted");
    const std::array<std::uint32_t,4> expected{2,3,6,7};
    std::vector<unsigned char> result;
    require(sink.read(result) && result.size()==sizeof(expected)
            && std::memcmp(result.data(),expected.data(),sizeof(expected))==0,
            "deferred GPU readback followed a later game frame or wrong detector crop");
    std::cout << "True Capture D3D11 crop verified on " << (hardware ? "hardware" : "WARP") << '\n';
}
