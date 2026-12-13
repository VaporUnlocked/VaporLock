# VaporLock Community

VaporLock is a Windows x64 desktop app for capturing video, detecting and tracking objects, and training detectors on your own images. It combines a C++20 engine with a Python and Qt interface. You can review detections without sending input, use aim assistance in authorized environments, or run the standalone Proving Grounds.

**[Download 2.0.8 for Windows x64 · 341 MiB][windows]** · [All downloads][release] · [Build from source](#build-from-source) · [What's new](docs/RELEASE_NOTES.md) · [Community](https://discord.gg/eWVvtuRz4T)

**Personal use only on `main`.** You may build and modify this revision for yourself. Sharing copies or making money from it requires [prior written permission](#use-and-licensing). The [2.0.8 downloads retain their original license](https://github.com/VaporUnlocked/VaporLock/blob/v2.0.8/LICENSE).

## Which download do I need?

The **Windows app** includes the CPU, DirectML and TensorRT RTX engines, CPU and DirectML annotation, local training tools and Proving Grounds. You can start without a VaporLock account, a key or a separate Python installation. Detection requires a compatible model.

| I want to… | Download |
| --- | --- |
| Run VaporLock or use local ONNX annotation | [Windows app][windows] |
| Use native CUDA inference | [Windows app][windows], then install CUDA in Model Library |
| Annotate ONNX images with CUDA | Windows app + [Annotation CUDA][annotation] + CUDA in Model Library |
| Use `.cloud` Studio, mask assistance or CPU/DirectML `.cloud` models | Windows app + [Cloud Tools][tools] |
| Use CUDA with `.cloud` | Windows app + [Cloud Tools][tools] + [Cloud CUDA][cloudcuda] |
| Run the Industrial Yard and firing range on their own | [Standalone Proving Grounds][pg] |
| Compile the exact 2.0.8 release | [Community source ZIP][source] or Git tag `v2.0.8` |

Annotation CUDA and Cloud CUDA serve different workers. Neither add-on is required just to run TensorRT RTX. Use packages from the **same release**.

## Install and run

1. Download the [Windows app][windows] and [SHA256SUMS.txt][checksums]. In PowerShell, run `Get-FileHash .\VaporLock-2.0.8-Community-Windows-x64.zip` in the download folder. Compare the hash with the line for that filename. Check any add-ons the same way.
2. Extract the main ZIP to a fresh, writable folder. With the app closed, extract any add-ons into the **same parent folder**. You should have a single `VaporLock` folder with `VaporLock.exe`, `app` and `engine` together.
3. Open `VaporLock.exe`. Under **Object detection → Tools → Model library & runtime setup**, choose a local model. You can also put it in `models` and refresh the library. The [model downloads][models] include `nanoparticle-003-c.onnx`. Keep a `.vl` file with its `model.json` when supplied and use DirectML for that format.
4. Choose the screen, window, video device or file under **Capture source**. Start with **Observe** to review the feed without movement output. **Aim preview** shows live annotations when capture and **Overlays → Preview stream** are on.

**True Capture is on by default.** To disable it, open **Image collection** and turn off **Save detections at 95% or higher**. This setting is separate from source-image collection. Review [Privacy](PRIVACY.md) before capturing sensitive content or sharing reports.

**Upgrading from 2.0.6 or the 2.0.7 source revision?** Back up the old folder. Copy your `profiles`, `models`, `datasets` and `captures` into the fresh installation. Copy each `.cloud` project as a complete folder. Leave old executables and libraries behind. Check external paths, your model and the capture area. See the [migration notes](docs/RELEASE_NOTES.md#get-started) for overlay settings and older `.pt` training selections.

## Build from source

### Run the desktop app from a checkout

Use Windows x64, [Python 3.12 x64](https://www.python.org/downloads/release/python-31210/) with the `py` launcher, [CMake](https://cmake.org/download/) on PATH and [Visual Studio or Build Tools](https://visualstudio.microsoft.com/downloads/) with **Desktop development with C++**, MSVC x64 and a Windows SDK. Use CMake 3.25 or newer for the full project. [Visual Studio 2026](https://cmake.org/cmake/help/latest/generator/Visual%20Studio%2018%202026.html) requires CMake 4.2 or newer. The first build downloads Python packages and native SDKs.

Use a short writable folder. For the current source, open PowerShell and run the following commands. If you extracted the [source archive][source], skip the Git commands and open PowerShell in the folder containing `BuildCommunity.ps1`.

```powershell
git clone https://github.com/VaporUnlocked/VaporLock.git C:\src\VaporLock
Set-Location C:\src\VaporLock
```

```powershell
py -3.12 -V
cmake --version
.\BuildCommunity.ps1 -InstallDependencies -AnnotationDML -NativeDirectML
.\RunGui.bat
```

This builds the CPU and DirectML engines, prepares the Qt interface and sets up CPU/DirectML annotation. **RunGui.bat** launches the interface. `build\windows-release\Release\VaporLock.exe` is the native engine. Keep it with its runtime DLLs. Source development works without the portable ZIPs or NVIDIA tools.

### Build the rest of the Windows app

The [complete Windows build guide](docs/BUILDING.md) covers the extra components and how to assemble the portable release. Start with [the full build sequence](docs/BUILDING.md#portable-windows-build) if your goal is a standalone `VaporLock.exe` and the matching add-on ZIPs.

| Component | Where to start |
| --- | --- |
| Verify the native engines and Qt interface | [Build checks](docs/BUILDING.md#verify-your-build) |
| Proving Grounds and Xbox One host | [Companion builds](docs/BUILDING.md#companion-builds) |
| CUDA, TensorRT RTX, `.cloud` and ABCurves | [Optional components](docs/BUILDING.md#optional-components) |
| Portable Windows app, add-ons and checksums | [Portable Windows build](docs/BUILDING.md#portable-windows-build) |
| Missing SDKs, wrong executable or a failed build | [Troubleshooting](docs/BUILDING.md#troubleshooting) |

The portable packager recompiles the application and workers. It also needs external runtime files from the verified 2.0.8 packages. The guide identifies those files and explains how to verify them. The source ZIP excludes downloaded SDKs, application data and personal models.

## Working with 2.0.8

### Capture and review

- **Search settings** finds controls by name. Use the page buttons in narrow windows. Numeric fields accept precise typed values beyond the slider's displayed range. **Save locally** preserves the active profile.
- **Processing** sets capture and inference limits independently. A capture limit of `0` follows the source. **Keep capture on GPU** is optional for compatible DirectML and TensorRT RTX sessions. Open **Processing → Tools → Performance & support export** to see the actual capture path, fresh frames, completed inferences and timing.
- **Image collection** can save a different native crop from the detection area. A 640 × 640 detection crop can trigger a 1024 × 1024 training sample if the source is large enough. Set either sample dimension to `0` to match detection. Check the larger area for private information.
- **True Capture** saves a PNG and its qualifying YOLO boxes at most once every 120 ms. Find `images`, `labels` and `classes.txt` under `captures\true detect`. Treat predictions as labels to review before training.

### Label and train locally

1. Open **Image labeling → Tools → Open annotation & review workspace**. Choose local ONNX models and the runs per model. Each matching run contributes one vote per object. Two models need at least two runs each and 50% agreement. With three or more models, use at least as many runs per model as models. The threshold is 60%, rounded up. Three models with three runs each need six votes out of nine.
2. Review disagreements and explicitly confirm empty images. Changing a label invalidates its previous approval. Valid imported labels can still be exported. Use **Datasets → Dataset health** before building a dataset ZIP.
3. Open **Local training → Tools → Open local training workspace**. Install the training runtime, select a dataset with training and validation splits, then start fresh or resume a compatible `.vldet` checkpoint. Export ONNX to use the model for detection or annotation. YOLO-format datasets remain supported. Hosted Ultralytics integration has been removed.

### Profiles and hardware

Use **Profile & API → Tools → Profiles & Auto-Tune** to manage profiles and review proposed changes. ABCurves is an optional movement curve. Auto-Tune requires a standard curve. **Output devices → Tools** provides setup and diagnostics. See the [hardware guide](https://github.com/VaporUnlocked/VaporLock/blob/main/hardware/README.md) for supported boards and the virtual mouse installer. Firmware builds and software checks do not establish physical compatibility with every adapter.

For more detail, open the [settings guide](https://github.com/VaporUnlocked/VaporLock/blob/main/VaporLock-Settings-Guide.html) locally in a browser. For support, include the app version, Windows version, selected backend, capture source and exact error. Review logs for tokens, private paths and identifying details before sharing.

## Use and licensing

Use VaporLock only where you have permission. Control mode can send input. Follow the rules of the application and environment you use.

The [VaporLock Personal Use License 2.0](LICENSE) covers the original VaporLock and Proving Grounds material in this revision. You may run, study, build, copy and modify it privately for your own personal, noncommercial use. You can share a link to this repository. The license gives no permission to upload copies to third-party services.

| What you want to do | Whose prior written permission you need |
| --- | --- |
| Share modified source code for free with no monetary gain | **Cloudy.tired.days \| VaporLock** or **Socrate** |
| Share unmodified code, executables or other project assets, even for free | **Cloudy.tired.days \| VaporLock** only |
| Earn money directly or indirectly, or make any other exception | **Cloudy.tired.days \| VaporLock** only |

Approval to share and approval to earn money are separate. Socrate cannot approve monetary gain. [Third-party components](THIRD_PARTY_NOTICES.md) keep their own licenses. [GitHub's terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#5-license-grant-to-other-users) still apply to viewing and forking public repositories. Earlier revisions keep the terms supplied with them.

[windows]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.8/VaporLock-2.0.8-Community-Windows-x64.zip
[release]: https://github.com/VaporUnlocked/VaporLock/releases/tag/v2.0.8
[annotation]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.8/VaporLock-2.0.8-Annotation-CUDA-Addon.zip
[tools]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.8/VaporLock-2.0.8-Cloud-Tools-Addon.zip
[cloudcuda]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.8/VaporLock-2.0.8-Cloud-CUDA-Addon.zip
[pg]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.8/VaporLock-Proving-Grounds-2.0.8-Windows-x64.zip
[source]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.8/VaporLock-2.0.8-Community-Source.zip
[checksums]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.8/SHA256SUMS.txt
[models]: https://github.com/VaporUnlocked/VaporLock/releases/tag/Vaporlock-Models
