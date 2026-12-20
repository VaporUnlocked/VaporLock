# VaporLock Community

VaporLock is a Windows x64 desktop app for capturing video, detecting and tracking objects, and collecting images. It combines a C++20 engine with a Python and Qt interface. You can review detections without sending input, use aim assistance in authorized environments, or run the standalone Proving Grounds.

**[Download 2.0.9-1 for Windows x64][windows]** · [All downloads][release] · [Build from source](#build-from-source) · [What's new](docs/RELEASE_NOTES.md) · [Community](https://discord.gg/eWVvtuRz4T)

**Personal use only on `main`.** You may build and modify this revision for yourself. Sharing copies or making money from it requires [prior written permission](#use-and-licensing). Earlier releases keep the license supplied with them.

## Which download do I need?

The **Windows app** includes the CPU, DirectML and TensorRT RTX engines and Proving Grounds. You can start without a VaporLock account, a key or a separate Python installation. Detection requires a compatible model.

| I want to… | Download |
| --- | --- |
| Run VaporLock | [Windows app][windows] |
| Use native CUDA inference | [Windows app][windows], then install CUDA in Model Library |
| Run the Industrial Yard and firing range on their own | [Standalone Proving Grounds][pg] |
| Compile the exact 2.0.9-1 release | [Community source ZIP][source] or Git tag `v2.0.9-1` |

## Install and run

1. Download the [Windows app][windows] and [SHA256SUMS.txt][checksums]. In PowerShell, run `Get-FileHash .\VaporLock-2.0.9-1-Community-Windows-x64.zip` in the download folder. Compare the hash with the line for that filename.
2. Extract the main ZIP to a fresh, writable folder. You should have a single `VaporLock` folder with `VaporLock.exe`, `app` and `engine` together.
3. Open `VaporLock.exe`. Click **Object detection → Detection model** or the model button on the bottom bar. Choose a file from `models` or use **Browse for a model** to select one elsewhere. Open **Object detection → Model library** to manage runtimes. The [model downloads][models] include `nanoparticle-003-c.onnx`. Keep a `.vl` file with its `model.json` when supplied and use DirectML for that format.
4. Choose the screen, window, video device or file under **Capture source**. Start with **Observe** to review the feed without movement output. **Aim preview** shows live annotations when capture and **Live preview → Preview stream** are on.

**True Capture is on by default.** To disable it, open **Image collection** and turn off **Save detections at 95% or higher**. This setting is separate from source-image collection. Review [Privacy](PRIVACY.md) before capturing sensitive content or sharing reports.

**Upgrading from 2.0.6 or the 2.0.7 source revision?** Back up the old folder. Copy your `profiles`, `models`, `datasets` and `captures` into the fresh installation. VaporLock no longer opens `.cloud` models or projects. Keep the old release if you still need them. Leave old executables and libraries behind. Check external paths, your model and the capture area. See the [migration notes](docs/RELEASE_NOTES.md#get-started).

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
.\BuildCommunity.ps1 -InstallDependencies -NativeDirectML
.\RunGui.bat
```

This builds the CPU and DirectML engines and prepares the Qt interface. **RunGui.bat** launches the interface. `build\windows-release\Release\VaporLock.exe` is the native engine. Keep it with its runtime DLLs. Source development works without the portable ZIPs or NVIDIA tools.

### Build the rest of the Windows app

The [complete Windows build guide](docs/BUILDING.md) covers the extra components and how to assemble the portable release. Start with [the full build sequence](docs/BUILDING.md#portable-windows-build) if your goal is a standalone `VaporLock.exe`.

| Component | Where to start |
| --- | --- |
| Verify the native engines and Qt interface | [Build checks](docs/BUILDING.md#verify-your-build) |
| Proving Grounds and Xbox One host | [Companion builds](docs/BUILDING.md#companion-builds) |
| CUDA, TensorRT RTX and ABCurves | [Optional components](docs/BUILDING.md#optional-components) |
| Portable Windows app and checksums | [Portable Windows build](docs/BUILDING.md#portable-windows-build) |
| Missing SDKs, wrong executable or a failed build | [Troubleshooting](docs/BUILDING.md#troubleshooting) |

The portable packager recompiles the application from the checkout. The source ZIP excludes downloaded SDKs, application data and personal models.

## Working with 2.0.9-1

### Capture and review

- **Search settings** finds controls by name. Use the page buttons in narrow windows. Numeric fields accept precise typed values beyond the slider's displayed range. **Save locally** preserves the active profile.
- **Processing** sets capture and inference limits independently. A capture limit of `0` follows the source. **Keep capture on GPU** is optional for compatible DirectML and TensorRT RTX sessions. Open **Processing → Diagnostics** to see the actual capture path, fresh frames, completed inferences and timing.
- **Image collection** can save a different native crop from the detection area. A 640 × 640 detection crop can trigger a 1024 × 1024 sample if the source is large enough. Set either sample dimension to `0` to match detection. Check the larger area for private information.
- **True Capture** saves a PNG and its qualifying YOLO boxes at most once every 120 ms. Find `images`, `labels` and `classes.txt` under `captures\true detect`. The boxes are model predictions. Review them before you use them.

### If controller presses register twice

Stop the session and open **Output devices → Input routing**. Choose **Game reads both pads** if the game already sees your physical controller. The virtual device then sends separate output. Choose **Game reads only pad 1** to mirror a physical controller to the first slot. Start the session before connecting the physical controller if the virtual controller needs the first slot. Mirroring leaves your physical controller visible to Windows.

### Use a mouse and keyboard as a controller

1. Set up the Xbox One host under **Output devices → Setup**.
2. Choose **Output devices → Input routing → Mouse and keyboard**. Review **Send only controller input**, sensitivity and key assignments.
3. Start a **Control** session. Conversion starts paused. Press **F8** in the destination app to switch it on or off. Shortcuts that include Alt, such as the emergency stop, keep working.

**Send only controller input** blocks standard mouse events and mapped keys during conversion and pauses mouse actions on lock. A game that reads raw mouse input directly can still detect your mouse. In that case, use its controller input setting. Pausing clears converted input and queued motion. Switching apps releases the virtual controls. After returning, release and press any held keys again.

Some games read the mouse directly and can still see it move. If the view stutters, set the game's aiming input device to **Controller**.

The stick follows your mouse one to one when the game uses **1.00** horizontal and vertical stick sensitivity, a linear response curve and no stick dead zone. No calibration is needed. Movement faster than the game's top turn speed finishes slightly later. Some games build up turning speed instead of turning at full speed at once. **Game turn build-up** adds back the movement this would lose. If a game uses other values, **Calibrate for a game** measures how it turns the camera and sets the dead zone, curve and sensitivity to match. Check that the rules of an online game allow input conversion before you use it there.

### Profiles and hardware

Use **Profile & API → Profiles & Auto-Tune** to manage profiles and review proposed changes. ABCurves is an optional movement curve. Auto-Tune requires a standard curve. **Output devices → Setup** provides setup and diagnostics. See the [hardware guide](https://github.com/VaporUnlocked/VaporLock/blob/main/hardware/README.md) for supported boards and the virtual mouse installer. Firmware builds and software checks do not establish physical compatibility with every adapter.

For more detail, open the [settings guide](https://github.com/VaporUnlocked/VaporLock/blob/main/VaporLock-Settings-Guide.html) locally in a browser. For support, include the app version, Windows version, selected backend, capture source and exact error. Review logs for tokens, private paths and identifying details before sharing.

## Use and licensing

Use VaporLock only where you have permission. Control mode can send input. Follow the rules of the application and environment you use.

The [VaporLock Personal Use License 2.0](LICENSE) covers the original VaporLock and Proving Grounds material in this revision. You may run, study, build, copy and modify it privately for your own personal, noncommercial use. You can share a link to this repository. The license gives no permission to upload copies to third-party services.

**Cloudy.tired.days | VaporLock is the sole owner of the VaporLock project.** The owner may grant exceptions in writing. Socrate, the co-developer, has one delegated role. He may give prior written permission to share modified source code for free, with no monetary gain.

Only the owner may approve **any monetary gain**, distribution of unmodified code, binaries or other assets, or any other exception. Sharing and monetization each require separate, explicit written approval in advance.

[Third-party components](THIRD_PARTY_NOTICES.md) keep their own licenses. [GitHub's terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#5-license-grant-to-other-users) still apply to viewing and forking public repositories. Earlier revisions keep the terms supplied with them.

[windows]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.9-1/VaporLock-2.0.9-1-Community-Windows-x64.zip
[release]: https://github.com/VaporUnlocked/VaporLock/releases/tag/v2.0.9-1
[pg]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.9-1/VaporLock-Proving-Grounds-2.0.9-1-Windows-x64.zip
[source]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.9-1/VaporLock-2.0.9-1-Community-Source.zip
[checksums]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.9-1/SHA256SUMS.txt
[models]: https://github.com/VaporUnlocked/VaporLock/releases/tag/Vaporlock-Models
