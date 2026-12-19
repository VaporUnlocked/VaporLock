#include "app/Win32VaporLock.cpp"
#include <future>
#include <set>

namespace {
using Path = std::filesystem::path;
using Bytes = TrueCaptureWriter::Pixels;
void check(bool ok, const char* what) { if (!ok) throw std::runtime_error(what); }
std::string readText(const Path& p) {
    std::ifstream input(p, std::ios::binary);
    check(input.good(), "file did not open");
    return std::string(std::istreambuf_iterator<char>(input), {});
}
void putText(const Path& p, const std::string& text) {
    std::ofstream output(p, std::ios::binary);
    output << text;
    check(output.good(), "fixture did not write");
}
std::vector<Path> files(const Path& folder) {
    std::vector<Path> result;
    if (std::filesystem::exists(folder))
        for (const auto& item : std::filesystem::directory_iterator(folder)) result.push_back(item.path());
    return result;
}
struct Folder {
    Path path;
    Folder() {
        GUID g{};
        wchar_t name[40]{};
        check(SUCCEEDED(CoCreateGuid(&g)) && StringFromGUID2(g,name,40)>0, "temp name");
        path = std::filesystem::temp_directory_path() / (std::wstring(L"vl-true-test-") + name);
        check(std::filesystem::create_directory(path), "temp setup");
    }
    ~Folder() { std::error_code ec; std::filesystem::remove_all(path, ec); }
};
Bytes frame() {
    Bytes out(4*4*4);
    for (int i=0; i<16; ++i) {
        out[4*i]=i; out[4*i+1]=128+i; out[4*i+2]=255-i; out[4*i+3]=i*7;
    }
    return out;
}
void expectImage(const Path& path, const Bytes& pixels) {
    using Microsoft::WRL::ComPtr;
    ComPtr<IWICImagingFactory> f;
    ComPtr<IWICBitmapDecoder> d;
    ComPtr<IWICBitmapFrameDecode> bitmap;
    ComPtr<IWICFormatConverter> rgb;
    check(SUCCEEDED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&f)))
        && SUCCEEDED(f->CreateDecoderFromFilename(path.c_str(), nullptr, GENERIC_READ, WICDecodeMetadataCacheOnLoad, &d))
        && SUCCEEDED(d->GetFrame(0, &bitmap)) && SUCCEEDED(f->CreateFormatConverter(&rgb))
        && SUCCEEDED(rgb->Initialize(bitmap.Get(),GUID_WICPixelFormat24bppBGR,WICBitmapDitherTypeNone,nullptr,0,WICBitmapPaletteTypeCustom)), "PNG decode");
    UINT w=0,h=0;
    check(SUCCEEDED(rgb->GetSize(&w,&h)) && w==4 && h==4, "PNG lost source dimensions");
    Bytes restored(w*h*3);
    check(SUCCEEDED(rgb->CopyPixels(nullptr, w*3, static_cast<UINT>(restored.size()), restored.data())), "PNG pixel read");
    for (int i=0;i<16;++i) for(int c=0;c<3;++c)
        check(restored[3*i+c]==pixels[4*i+c], "PNG did not preserve a source color byte");
}
TrueCaptureStatus one(const Path& root, std::vector<std::string> names, const Path& model,
                      std::vector<TrueCaptureBox> boxes, const Bytes& pixels = frame()) {
    TrueCaptureWriter w(root, std::move(names), model, encodePreviewPng);
    check(w.submit(4,4,pixels,std::move(boxes)), "frame was not admitted");
    w.stop();
    return w.status();
}
void paired(const Path& root) {
    const auto pixels = frame();
    auto s = one(root, {"wall","person"}, {}, {{1,-1,1,3,4},{0,3,0,2,1}}, pixels);
    check(s.saved==1 && !s.errors, s.lastError.c_str());
    check(readText(root/"classes.txt")=="wall\nperson\n","class order wrong");
    auto images = files(root/"images");
    check(images.size()==1 && images.front().extension()==".png", "missing image");
    expectImage(images.front(), pixels);
    const auto label = root/"labels"/(images.front().stem().string()+".txt");
    check(readText(label)=="1 0.25 0.625 0.5 0.75\n0 0.875 0.125 0.25 0.25\n","wrong normalized/clipped label pair");
    s = one(root, {"person","wall","object"}, {}, {{0,0,0,4,4},{2,0,0,4,4}});
    check(s.saved==1 && !s.errors, s.lastError.c_str());
    check(readText(root/"classes.txt")=="wall\nperson\nobject\n","catalog was renumbered on model change");
    for (const auto& f : files(root/"labels")) if (f != label)
        check(readText(f)=="1 0.5 0.5 1 1\n2 0.5 0.5 1 1\n","incorrect IDs from second model");
    check(files(root/"images").size()==2 && files(root/"labels").size()==2, "unpaired capture");
}
void unnamed(const Path& parent) {
    const Path root=parent/"fallback", a=parent/"a.onnx", b=parent/"b.onnx", renamed=parent/"renamed";
    putText(a,"abc");putText(b,"hello");putText(renamed,"abc");
    for(const auto& model : {a,b,renamed}) {
        auto s=one(root,{},model,{{7,0,0,4,4}});
        check(s.saved==1 && !s.errors, s.lastError.c_str());
    }
    const std::string first="model_ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad_class_7";
    const std::string second="model_2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824_class_7";
    check(readText(root/"classes.txt")==first+"\n"+second+"\n","unnamed classes depend on path or raw ID alone");
    const auto s=one(root,{},parent/"absent",{{5,0,0,4,4}});
    check(!s.saved && s.errors==1,"unidentifiable class accepted");
    check(files(root/"labels").size()==3,"failed model produced a label");
}
void invalid(const Path& parent) {
    const auto root=parent/"invalid";
    auto s=one(root,{"x"},{},{{0,0,0,NAN,2}});
    check(!s.saved && s.errors==1 && !std::filesystem::exists(root),"invalid label produced output");
    s=one(root,{"x"},{},{{0,8,2,2,2}});
    check(!s.saved && s.errors==1 && !std::filesystem::exists(root),"fully cropped box produced a negative sample");
    TrueCaptureWriter w(root, {"x"}, {}, encodePreviewPng);
    check(!w.submit(4,4,Bytes(3),{{0,0,0,1,1}}) && !w.submit(4,4,frame(),{}),"malformed admission");
    w.stop();
    std::filesystem::create_directory(root);
    putText(root/"labels","blocked");
    s=one(root,{"x"},{},{{0,0,0,4,4}});
    check(s.errors==1 && !s.saved && readText(root/"labels")=="blocked" && files(root/"images").empty(),"partial disk failure damaged dataset");
    std::filesystem::remove(root/"labels");
    std::filesystem::create_directory(root/"labels");putText(root/"labels"/"imported.txt","2 .5 .5 1 1\n");
    s=one(root,{"x"},{},{{0,0,0,4,4}});
    check(!s.saved && s.errors==1 && !std::filesystem::exists(root/"classes.txt"),"assigned arbitrary IDs over existing labels");
    putText(root/"classes.txt","old\r\n\r\nbad\r\n");
    s=one(root,{"x"},{},{{0,0,0,4,4}});
    check(!s.saved && s.errors==1 && readText(root/"classes.txt")=="old\r\n\r\nbad\r\n","corrupt catalog silently rewritten");
    putText(root/"classes.txt","\xef\xbb\xbf" "original\r\nsecond entry\r\nthird\r\n");
    s=one(root,{"second entry","new"},{},{{1,0,0,4,4}});
    check(s.saved && !s.errors && readText(root/"classes.txt")=="original\nsecond entry\nthird\nnew\n","imported IDs changed");
}
void backlog(const Path& root) {
    const auto pixels = frame();
    std::promise<void> entered, release;
    auto waiting = release.get_future();
    std::atomic<int> calls{0};
    auto lease = std::make_shared<int>(1);
    std::weak_ptr<int> observer = lease;
    std::atomic_bool releasedBeforeEncode{true};
    TrueCaptureWriter w(root, {"x"}, {}, [&](int width, int height, const Bytes& p, Bytes& png) {
        if (!observer.expired()) releasedBeforeEncode=false;
        return encodePreviewPng(width,height,p,png);
    });
    auto delayed = [&, lease = std::move(lease)](Bytes& p) { ++calls; entered.set_value(); waiting.wait(); p=pixels; return true; };
    check(w.submit(4,4,{},{{0,0,0,4,4}},std::move(delayed)),"deferred admission");
    entered.get_future().wait();
    const bool queued = w.submit(4,4,pixels,{{0,0,0,4,4}});
    const bool busy = !w.available() && !w.submit(4,4,{},{{0,0,0,4,4}},[&](Bytes&) { ++calls; return false; });
    const bool earlyFiles = std::filesystem::exists(root);
    release.set_value();
    w.stop();
    auto s=w.status();
    check(queued && busy && !earlyFiles && s.saved==2 && s.dropped==1 && !s.errors && calls==1,"backpressure or deferred drain failed");
    check(releasedBeforeEncode, "live GPU texture retained during PNG encoding");
    for(const auto& path : files(root/"images")) expectImage(path,pixels);
    TrueCaptureWriter broken(root, {"x"}, {}, encodePreviewPng);
    check(broken.submit(4,4,{},{{0,0,0,2,2}},[](Bytes& b){ b.resize(1); return true; }),"submit readback");
    broken.stop();
    check(broken.status().errors==1 && files(root/"images").size()==2,"invalid readback was published");
}
void concurrent(const Path& root) {
    auto f=std::async(std::launch::async,[&]{return one(root,{"first"},{},{{0,0,0,4,4}});});
    auto g=std::async(std::launch::async,[&]{return one(root,{"second"},{},{{0,0,0,4,4}});});
    auto a=f.get(), b=g.get();
    check(a.saved==1 && b.saved==1, (!a.saved?a:b).lastError.c_str());
    auto names=readText(root/"classes.txt");
    check(names=="first\nsecond\n"||names=="second\nfirst\n","concurrent class update lost");
    std::set<char> ids;
    for (const auto& file : files(root/"labels")) ids.insert(readText(file).at(0));
    check(ids==std::set<char>{'0','1'},"parallel writers reused another class ID");
}
void recovery(const Path& root) {
    paired(root);
    auto name=files(root/"images").front().filename();
    auto stage=root/".vl-true-stage"/name.stem();
    std::filesystem::create_directories(stage);
    std::filesystem::rename(root/"images"/name,stage/"image.png");  // After label publication, before image rename.
    const auto s=one(root,{"wall"},{},{{0,0,0,2,2}});
    check(s.saved && !s.errors && !std::filesystem::exists(stage),"unfinished pair not recovered");
    expectImage(root/"images"/name,frame());
}
}
int main() {
    if (FAILED(CoInitializeEx(nullptr,COINIT_MULTITHREADED))) return 2;
    try {
        Folder folder;
        paired(folder.path/"pairs"); unnamed(folder.path); invalid(folder.path);
        backlog(folder.path/"backlog"); concurrent(folder.path/"concurrent"); recovery(folder.path/"recovery");
    } catch (const std::exception& error) { std::cerr<<error.what()<<'\n'; CoUninitialize(); return 1; }
    CoUninitialize();
    std::cout << "True Capture PNG, labels, class identity, failures, queue, concurrency and recovery passed\n";
}
