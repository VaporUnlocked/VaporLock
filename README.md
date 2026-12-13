# VaporLock

VaporLock is a Windows vision, tracking and annotation application with a C++20
native engine and a Qt/Python interface. VaporLock 2.0.8 Community includes local
capture and inference, a dedicated .cloud Studio, and VaporLock Proving Grounds.
The Community client runs without a VaporLock account or key.

[Download 2.0.8](https://github.com/VaporUnlocked/VaporLock/releases/tag/v2.0.8) · [Release notes and upgrade guide](docs/RELEASE_NOTES.md#downloads) · [Donate](https://vaporunlocked.github.io/donations.github.io/)

Use only in lawful, authorized environments. Movement output changes input;
follow the rules of your environment. No ban avoidance, invisibility, model
accuracy, frame rate or compatibility is promised.

## License

Original VaporLock material is provided under [LICENSE](LICENSE): free use,
study, modification and sharing for noncommercial purposes. Selling the code,
paid forks or otherwise monetizing it or derivatives is not permitted. Because
of that condition this is **source-available**, not OSI-defined open source.
Third-party code, model weights, and assets retain their own licenses.
See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Included capabilities

- DXGI desktop capture, Windows Graphics Capture for selected windows, and GDI desktop fallback.
- ONNX CPU, DirectML, CUDA and TensorRT RTX backend source.
- Local `.cloud` inference and a dedicated **.cloud Studio** tab for desktop
  capture, image and video imports, YOLO label drafts, optional SAM mask
  assistance, S1/S2 training recipes, checkpoints, and model evaluation.
- Tracking, target selection, exclusion zones, movement/output configuration,
  overlays, diagnostics, and personal profile workflows in the settings workspace.
- Local multi-model annotation and training for VaporLock detectors.

Hardware and backend dependencies determine what can run. Use **Model Library** to
select a compatible local detection model you have permission to use.
You can also train a detector from your dataset and export it to ONNX.

## Windows downloads for 2.0.8

Start with **Community-Windows-x64**. It includes the native desktop app,
CPU, DirectML and TensorRT RTX engines, CPU and DirectML annotation, local
detector training tools and Proving Grounds. Local training sets up its own
runtime. Most users only need this ZIP.

| Optional feature | Additional ZIPs from the same release |
| --- | --- |
| CUDA annotation of local ONNX models | **Annotation-CUDA-Addon** and the CUDA runtime set up in Model Library |
| .cloud Studio, SAM mask assistance and CPU or DirectML .cloud models | **Cloud-Tools-Addon** |
| CUDA in .cloud Studio or .cloud model sessions | **Cloud-Tools-Addon** and **Cloud-CUDA-Addon** |

Extract the main ZIP to a fresh writable folder. Close VaporLock before adding
packages. Extract each add-on into the same parent directory so its
`VaporLock` folder merges into the existing one. Keep the version numbers
matched. The CUDA annotation and .cloud add-ons are independent. Native ONNX
CUDA setup remains in Model Library.

Check downloads against `SHA256SUMS.txt`. Inside `VaporLock/information`,
`RELEASE_CHECKSUMS.sha256` covers the main ZIP's payload and each add-on
has a separate checksum list. `RELEASE_MANIFEST.json` identifies which
package provides each file, including optional components.

## Settings workspace in 2.0.8

The settings window scales panels and spacing together and renders text
at the display's resolution. Narrow windows
use compact navigation. If a group needs more room, use the numbered page
buttons to reach the remaining settings without scrolling.

**Aim preview** opens the live detection feed from the active capture
session. **Overlays → Preview stream** controls frame delivery and the
preview options control which annotations appear. **View at 100%** opens
the latest frame at native resolution. The dock starts closed. Showing or
hiding it leaves the capture session and profile unchanged. Options open
beside the current settings. Switching sections closes **Aim tuning** and keeps
your edits. On **Target selection**, **Ranges** switches from the blue
offset diagram to the original skeleton. **Offsets** switches back.
In narrow windows, use **Aim point** to open the diagram.

Use **Search settings** to find a setting by name or description. The command
bar keeps profile controls, Undo, Import JSON, Export JSON and Save available,
alongside the existing Start and Stop controls. Context help and model, engine
and capture status remain available in the footer. The donation link stays
visible. Vapor intensity and motion have their own controls. The fluid
background deforms the original artwork in a GPU shader at the window's native
pixel resolution, including full-screen and portrait windows. A native-resolution
software renderer supports systems without the required GPU context. Animation
pauses when the app is hidden, minimized or inactive, and follows the explicit
Play/Pause setting during capture.

Numeric boxes keep precise typed entry beyond the slider's displayed range.
The redesign preserves profile values and defaults. Local multi-model
annotation, local detector training, .cloud Studio and recipes, Proving Grounds,
Magic Auto-Tune, controller setup, diagnostics and optional ABCurves remain
part of the workspace. Fonts, their OFL notices and reference-asset provenance
are included in portable builds and source exports.

## Collect training images

Open **Image collection** and enable **Source capture**. Set
**Sample width** and **Sample height** in pixels, then start capture. Use
**Match detection** (0) for either dimension to take that dimension from the
detection area. For example, a 640 × 640 detection area can trigger a
1024 × 1024 sample when the source provides enough pixels.

The sample uses native pixels from the same frame as the detection. It is
centered on the detection area and shifts inward at source edges. If the
requested size cannot fit the source or exceeds the supported image size,
collection skips the sample and reports the reason.

When you enable **Detection condition**, VaporLock checks the live detection
feed against **Minimum capture confidence** before saving a sample. Privacy
masks keep their positions in the source frame. Check the wider area for
sensitive content when enlarging samples.

## Annotate with multiple models

In **Image labeling → Tools → Open annotation & review workspace**, choose a primary ONNX model and add
any additional local models. Set the number of runs per model for each image.
Three models with four runs each perform twelve inferences per image.

VaporLock matches each object by class and position in the original image.
Every run that finds it counts once, including later runs from the same
model. With two models, run each at least twice and require half of all runs
to agree. With three or more, each model runs at least as many times as there
are models, and the box needs 60% of all runs, rounded up. Three models with
three runs each need six matching detections out of nine. Five matches leave
the box in local Review, where dashed amber outlines show its position and
vote count.

## Build from source

Requires Windows x64, Python 3.12 x64, CMake 3.24+, and an installed Visual Studio
C++20 toolchain with a Windows SDK. Dependencies are downloaded from their own
publishers only when you choose installation or a feature's setup action.
Use a short checkout path such as `C:\src\VaporLock`: Qt's dependency files can
exceed Windows path-length limits in deeply nested checkout/virtualenv folders.

```powershell
.\BuildCommunity.ps1 -InstallDependencies -AnnotationDML -NativeDirectML
.\RunGui.bat
```

`BuildCommunity.ps1` restores the pinned ONNX Runtime 1.29.0 Windows SDK and
builds the native CPU/CUDA executable. CPU runs with its adjacent ONNX Runtime
DLL. Install or refresh CUDA from Model Library to use the NVIDIA provider
and its runtime libraries. The build reuses a verified CUDA download cache
when it already contains the matching ONNX Runtime package.

For source annotation, `-AnnotationDML` prepares CPU and DirectML. Run
`.\BuildCommunity.ps1 -AnnotationCUDA -SkipNativeBuild` to prepare the optional
CUDA worker. These environments are independent of .cloud. Release builders
need both flags. The packager checks the installed ONNX Runtime versions and
requires the CUDA 13 build of the GPU wheel. Refresh CUDA in Model Library
after replacing the native engine.

Capture and inference FPS settings are independent ceilings. The sliders cover
common rates and the numeric fields accept higher values. Status & Diagnostics
shows the configured limits, fresh captures, completed inferences, and desktop
updates reported by DXGI. The source, model, and hardware determine the actual
rate.

**Processing → Keep capture on GPU** lets DirectML and TensorRT RTX
receive a native-size image crop in video memory. Select one display or a
window and start a new session. The capture and inference devices must be
compatible, and the model must accept a matching-size float32 NCHW input.
Hidden screen areas and desktop crosshair matching use the standard pixel
path. Preview and training collection can read their own frames while
inference continues on the GPU. **Diagnostics** reports which input
path the last inference used. The option defaults to off.

CUDA Graph replay uses persistent GPU buffers for compatible ONNX models.
The engine can use standard CUDA inference when replay is unavailable, and
the CUDA Graph replay setting controls whether the engine attempts replay.
Preparing replay can add model startup time.

TensorRT RTX has a separate native replay option. Use **Processing → Replay TensorRT graphs** to enable it for the next TensorRT RTX session. **Diagnostics**
shows when the native engine has enabled the runtime-managed replay strategy.
The runtime can fall back on individual models or shapes.

For a live `.cloud` session, the performance details include the native
detector round trip, worker preprocessing, model and postprocessing, result and
mask preparation, native decoding, and the remaining pipe and scheduling work.
Older workers report the round trip, worker stages, and native decoding.

`-CloudDML` installs the `.cloud` Python worker. `-NativeDirectML` also builds
`build/windows-release/Release/dml/VaporLockDml.exe` from the pinned
Microsoft.ML.OnnxRuntime.DirectML and Microsoft.AI.DirectML packages. Use
`-SkipNativeBuild` to prepare Python only or `-SyntheticOnly` for a base
executable intended for test signals.

For an offline native build, point the build at the extracted SDKs:

```powershell
.\BuildCommunity.ps1 -OnnxRoot C:\SDKs\onnxruntime -DirectMlOrtRoot C:\SDKs\onnxruntime-directml -DirectMlRoot C:\SDKs\directml
```

The CMake cache variables `ONNXRUNTIME_ROOT`, `ONNXRUNTIME_DML_ROOT`, `VAPORLOCK_DIRECTML_ROOT`,
`VAPORLOCK_TENSORRT_RTX_ROOT`, `CUDAToolkit_ROOT` and
`VAPORLOCK_CUDA_RUNTIME_ROOT` configure external SDKs. To build TensorRT RTX,
use Model Library's TensorRT RTX setup to stage the SDK, then run the build
with its SDK path and a compatible local CUDA Toolkit:

```powershell
.\BuildCommunity.ps1 -TensorRtRoot .\build\dependencies\TensorRT-RTX-1.6.1.120 -CudaToolkit 'C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v13.2'
```

Use the CUDA Toolkit path installed on your system. If you want DirectML in
the same build, also pass `-NativeDirectML` or the two extracted DirectML roots.

When assembling the portable ZIP, keep the NVIDIA SDK's original
`doc/Acknowledgements.txt` with the SDK. If Model Library staged just the
headers and binaries, pass `--tensorrt-archive <original-sdk-zip>` to the
packager. It checks the NVIDIA archive hash and both packaged DLLs before
copying the corresponding third-party notices.

`.cloud` worker dependencies are isolated in `.venv-cloud-cpu`,
`.venv-cloud-dml` and `.venv-cloud-cuda`. Run `.\BuildCommunity.ps1 -CloudCPU -SkipNativeBuild`
to add CPU training to a source checkout, or use `-CloudCUDA` to add NVIDIA CUDA
training. Automatic training uses the CUDA runtime when installed and can train
on CPU with the CPU runtime. CUDA users need a compatible official PyTorch build
and driver. Keep the CPU, CUDA and DirectML runtime DLLs in their respective
folders.

After editing `.cloud` implementation files or UI browser resources, pass
`-RefreshManifests` to `BuildCommunity.ps1` or run:

```powershell
.\.venv\Scripts\python.exe tools\refresh_public_manifests.py
```

To obtain the optional SAM mask-assistance checkpoint from its original
publisher (not included in this source archive), run
`.\.venv\Scripts\python.exe tools\fetch_sam_weights.py` after reviewing
`assets/cloud-annotation/LICENSE.txt`. The helper verifies the expected size
and SHA-256, and never loads the downloaded checkpoint.

The refresh command regenerates local safety inventories. No original publisher key or
historical official-build authorization is required for your changes.

## Magic Auto-Tune

Open **Profile & API → Tools → Profiles & Auto-Tune** with your model and
usual optic selected. Choose your practice window, face a textured wall and
switch back to the game during the three-second countdown. Follow the input
instructions shown for your output device.

The tuner measures camera response and times your capture and inference
pipeline. It compares profiles on stationary, moving, crossing, hidden and
distant simulated targets. A separate practice check measures settling on a
stationary dummy. **Review all profile settings** shows the evidence for each
change and identifies settings that need a different test or a user choice.
After verification, **Save tuned copy** creates a new profile. Select that
copy to use **Recheck camera response** or **Restore before Auto-Tune**.

## Optional ABCurves motion

**Movement → Response curve → ABCurves** uses a local learned continuous
pointer trajectory instead of the standard response curve. It is optional and
requires the bundled `app/VaporLockMotionTools.exe`; capture and detection keep
their existing runtimes. The planner runs in a separate CPU helper and does not
need a GPU model download, an account or a global Python installation.

The upstream planner commits movement in **32 ms blocks**. Learned pauses can
delay the start, and its trajectories do not guarantee an exact landing. The
current integration uses native output units with a 1:1 coordinate scale, rather
than a measured angular calibration. This option is unsuitable when an immediate
response is required. Releasing activation, changing targets or rejected output
clears the pending trajectory. Movement bounds still apply, and the helper
accounts for the actual accepted output after rounding or clipping.
Magic Auto-Tune currently does not score this response curve. Choose a standard
curve to run Auto-Tune; the saved ABCurves profile remains unchanged.

For source testing, prepare a Python 3.12 x64 `.venv-motion` with
`requirements-motion.txt`, then run:

```powershell
.\.venv\Scripts\python.exe -B tools\build_community_bundle.py --phase motion --output "$PWD\build\abcurves-motion"
```

This builds only the numerical helper at
`build/abcurves-motion/VaporLockMotionTools.exe`. The ordinary portable bundle
build includes it and its notices automatically. Upstream source and pretrained
assets are hash-pinned; unrelated models and dataset recordings remain excluded
from the public source export.

## True Capture

During a regular Control or Observe session, True Capture saves a lossless PNG when
the active model detects a box at **95% confidence or higher**. It saves at most
one image every **120 ms**. The matching YOLO label file contains the qualifying
boxes from that image. These are model predictions and can be reviewed before training.

Find the images under `captures/true detect/images` in your VaporLock folder,
the matching text files in `labels`, and the class list in `captures/true detect/classes.txt`.
True Capture starts enabled. Its switch and saved-image count are in
**Image collection**. The ordinary source-image collector has its own switch.
If the drive cannot keep up, the counter shows how many captures were skipped.
Normal Stop lets pending image and label pairs finish writing.

## Train a VaporLock detector

Open **Local training → Tools → Open local training workspace**.
Install the local training runtime and
select a prepared box dataset with separate training and validation splits.
Use **Build dataset ZIP** to prepare a dataset. Choose **Train from scratch**
or a compatible `.vldet` checkpoint with the same class names. Training saves a checkpoint and
validation curves. Enable **Export ONNX** to use the result in Model Library
or as one of the models in Annotation Suite. Use a fixed image size for the
most predictable TensorRT setup.

The standard portable build ships the local training tools. In a build
environment with PyInstaller available, use
`tools/package_community_release.py --audit-commercial --package <folder>`
to audit the assembled candidate. The audit requires external redistribution
records and test receipts tied to that candidate's fingerprint.

## Capture rate

Open **Processing → Capture FPS limit** and enter **0** to follow the
source. New profiles use Source rate. Enter a positive FPS value for a
manual cap. The capture and detection boxes accept typed values above the
slider range. **Inference FPS limit** is on the same page.

## Optional components

For Pico 2 / RP2350, Arduino Micro or Leonardo, and Teensy 4.x, see the
[USB bridge setup guide](hardware/README.md). The Community ZIP includes
the firmware source. Under **Output devices → Tools** you can list COM ports
and check that the selected VaporLock bridge responds without moving the pointer.

The Virtual Mouse option uses the signed FakerInput 0.1.1 x64 driver.
See [virtual mouse setup](hardware/README.md#optional-virtual-mouse-transport)
for the normal Windows setup process and how to include the installer in a
portable build.

From a source checkout, run `.\tools\build_controller_host.ps1` to build the
Xbox One/Series-compatible controller host. The script verifies the pinned
HIDMaestro releases and validates the bundled USB transport against its
Microsoft-signed driver catalog. The packager requires a verified host matching
the release. Build it in `build/controller-host-<version>` or supply the path
with `--controller-host`. A legacy build directory is accepted only for the
current version. Package assembly checks the receipt and each file's SHA-256.

In **Output devices**, select **Xbox One**, open **Tools → Output setup** and
choose **Install controller support**. Approve the Windows prompt once for
your account. The signed Xbox One transport needs no SDK, Driver Kit, or
signing certificate from you. The controller service starts on demand from
your normal account. **Remove controller component** revokes the service
approval and removes any older driver components VaporLock owns. The shared
signed USB transport remains available to other apps.

If an old HIDMaestro setup marker blocks installation, choose **Repair
leftover setup**, then retry installation. Repair backs up the marker under
`HKLM\SOFTWARE` and checks for existing HIDMaestro packages and devices.

For legacy UMDF maintainer builds, `-PrepareDriverSigningInputs` exports the
two INF and DLL pairs. `-SignedDriverDirectory <folder>` accepts both legacy
packages and their matching signed catalogs. The default bundle uses the
signed USB transport.

VaporLock Proving Grounds source is included in `aim-testing-suite`. Build it
with that folder's `build.ps1`, then open **Proving Grounds** in the Control
Center. Industrial Yard includes three combat modes and eight weapons, and the
firing range retains its four drills. Proving Grounds uses
the retained CC0 SWAT built-in character and original procedural view geometry;
the former game-derived character/weapon asset is excluded. Custom user GLBs
remain supported. A missing optional controller component does not prevent the
main client opening; affected controller operations report missing dependencies.

Use the portable ZIP or build from the public source. Keep the original
workspace, private Git history, backups and operational records local.
Use the separately verified public export for publication.
