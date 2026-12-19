# Build VaporLock Community 2.0.9 on Windows

| Goal | Start here | What you run |
| --- | --- | --- |
| Edit the interface or run local detection | [Desktop build](#desktop-build) | `RunGui.bat` in the source folder |
| Build just the practice app or controller host | [Companion builds](#companion-builds) | The relevant PowerShell script |
| Produce the portable app | [Portable Windows build](#portable-windows-build) | `VaporLock.exe` inside the extracted ZIP |

Run the examples in **64-bit PowerShell** from the repository root unless a step changes directories. Stop on an error. Keep the build in a short, writable local path such as `C:\src\VaporLock`. Avoid linked folders and cloud sync for builds. Use a new directory for a new release.

## Prerequisites

- **Windows x64** and [Python 3.12 x64](https://www.python.org/downloads/release/python-31210/) with the Windows `py` launcher and pip. The packaging tools use the CPython 3.12 ABI.
- [Visual Studio or Build Tools](https://visualstudio.microsoft.com/downloads/) with [Desktop development with C++](https://learn.microsoft.com/en-us/cpp/build/vscpp-step-0-installation?view=msvc-170), MSVC x64 and a Windows SDK including the `fxc.exe` shader compiler. The native application uses C++20.
- [CMake](https://cmake.org/download/) and CTest on PATH. The desktop project requires 3.24+, Proving Grounds requires 3.25+, and the [Visual Studio 2026 generator](https://cmake.org/cmake/help/latest/generator/Visual%20Studio%2018%202026.html) requires 4.2+. The commands below use a Visual Studio x64 generator. Leave `CMAKE_GENERATOR` unset to let CMake select the installed version.
- Internet access on the first build for Python wheels, NuGet SDKs and any optional downloads you select. Git is optional if you start from the source ZIP.

The build was checked with Python 3.12.10, CMake 4.4.3 and Visual Studio 2026. Check your terminal before starting.

```powershell
py -3.12 -c "import struct, sys; print(sys.version); assert struct.calcsize('P') == 8"
cmake --version
ctest --version
cmake --help | Select-String 'Visual Studio'
```

## Get the source

Clone the current repository for fixes since the last release.

```powershell
git clone https://github.com/VaporUnlocked/VaporLock.git C:\src\VaporLock
Set-Location C:\src\VaporLock
```

For the **exact published revision**, use `git clone --branch v2.0.9 --depth 1 https://github.com/VaporUnlocked/VaporLock.git C:\src\VaporLock` instead. Alternatively, extract [Community-Source.zip][src] and open its root folder. Check that `BuildCommunity.ps1`, `CMakeLists.txt`, `detection\vl\CMakeLists.txt`, `ui`, `tools` and `aim-testing-suite` are present. The Windows app ZIP has a different layout.

## Desktop build

For everyday development, run this from the checkout. For a complete portable release, go directly to [Portable Windows build](#portable-windows-build) in a fresh checkout.

```powershell
.\BuildCommunity.ps1 -InstallDependencies -NativeDirectML
.\RunGui.bat
```

The first command creates `.venv` for the Qt interface, restores native SDKs into `build\dependencies` and compiles Release binaries. **RunGui.bat** starts `ui\vapor_lock_gui.py` with the checkout's Python. A desktop build needs no existing VaporLock release.

| File relative to `build\windows-release\Release` | Purpose |
| --- | --- |
| `VaporLock.exe` | Native ONNX engine used for CPU and, with its runtime, CUDA |
| `dml\VaporLockDml.exe` | DirectML engine, including `.vl` detection |
| `trt\VaporLockTensorRt.exe` | Only built with the TensorRT RTX SDK and CUDA Toolkit |
| `VaporLockLauncher.exe` | Launcher for the assembled portable folder |
| `VaporLockMouseHost.exe` | Separate Windows input helper |

Keep each engine beside its own DLLs. The packager places the launcher at the top of the portable folder as `VaporLock.exe` and moves the native engine under `engine\`. Copying just one EXE out of the build tree leaves the Qt application and workers behind.

- **CPU only** — `.\BuildCommunity.ps1 -InstallDependencies`.
- **Edit Python or Qt files** — close the app and rerun `.\RunGui.bat`. To see Python startup errors use `.\.venv\Scripts\python.exe -B .\ui\vapor_lock_gui.py`.
- **Edit C++** — run `cmake --build build/windows-release --config Release --parallel 2`. Rerun `BuildCommunity.ps1` with your chosen provider flags after changing SDKs.
- **Edit resources** — after changing inventoried `ui_system` payloads run `.\BuildCommunity.ps1 -RefreshManifests -SkipNativeBuild`. This refreshes the local runtime inventory. The public source ZIP has a separate inventory.

## Verify your build

The source helper configures CMake with tests off. Enable them in the **same** build directory to reuse the selected SDKs. Rerunning the source helper later sets this option back to off.

```powershell
cmake -S . -B build/windows-release -DBUILD_TESTING=ON
if ($LASTEXITCODE) { throw 'Test configuration failed' }
cmake --build build/windows-release --config Release --parallel 2
if ($LASTEXITCODE) { throw 'Test build failed' }
ctest --test-dir build/windows-release -C Release --output-on-failure
if ($LASTEXITCODE) { throw 'Native tests failed' }
```

CTest registers tests according to the available SDKs and fixtures. The public source omits synthetic ONNX files, so `OnnxCacheEligibility` and `InferenceMetadata` are omitted when their fixtures are absent. The DirectML and TensorRT texture tests require their respective builds and suitable hardware.

For a Qt layout check and a real window created offscreen, run the following from the source folder.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_settings208_layout.py' -v
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_control_desk.py' -v -k 'test_overview_reflows'
```

## Companion builds

**Proving Grounds** includes its own CMake project, assets and raylib source. Its script builds Release and runs SuiteCore.

```powershell
.\aim-testing-suite\build.ps1
```

The application is `aim-testing-suite\VaporLock Proving Grounds.exe`. It can run independently. The script puts its CMake files under `aim-testing-suite\build`.

**Xbox One controller host** uses a separate build. Its script restores and verifies a pinned .NET SDK and HIDMaestro packages, creates the controller resources and runs a software self-test.

```powershell
.\tools\build_controller_host.ps1
```

For 2.0.9 the output is `build\controller-host-2.0.9`. Keep the generated receipt with the host. Building it does not install a device driver or verify physical controller delivery. The standard signed USB transport uses this default build. See the [hardware guide](https://github.com/VaporUnlocked/VaporLock/blob/main/hardware/README.md) for separate device setup.

## Optional components

### CUDA

**Object detection → Tools → Model library & runtime setup** manages the CUDA runtime for native ONNX sessions.

### TensorRT RTX

The desktop app can stage the SDK from Model Library. To compile **and package** it, retain the complete [NVIDIA TensorRT for RTX](https://developer.nvidia.com/tensorrt-rtx) Windows SDK ZIP, version **1.6.1.120**. The packager checks the matching acknowledgements in `doc\Acknowledgements.txt`. Use a compatible [CUDA Toolkit](https://developer.nvidia.com/cuda-toolkit-archive) with `bin\nvcc.exe` and `nvvm\bin\cicc.exe`. A graphics driver alone cannot compile the CUDA source.

Set both paths to the files on your computer. This example uses the SDK archive pinned in `ui\acceleration_install.py` and the Toolkit 13.2 directory. The SDK's filename contains `cuda-12.9`. That is the name of the archive the project verifies.

```powershell
$sdkZip = "$HOME\Downloads\TensorRT-RTX-1.6.1.120-Windows-amd64-cuda-12.9-Release-external.zip"
$cuda = 'C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v13.2'
$ErrorActionPreference = 'Stop'
if ((Get-FileHash -LiteralPath $sdkZip).Hash -ne 'a688478af9e7b824f4918ef3b3038c3aca6f1ea84ff30a52d7ba8196c65a5a5a') {
    throw 'Expected the TensorRT RTX 1.6.1.120 Windows SDK ZIP'
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::ExtractToDirectory($sdkZip, "$PWD\build\rtx-sdk")
$trt = "$PWD\build\rtx-sdk\TensorRT-RTX-1.6.1.120"
.\BuildCommunity.ps1 -NativeDirectML -TensorRtRoot $trt -CudaToolkit $cuda
```

On subsequent builds, reuse the extracted directory and run the final `BuildCommunity.ps1` line again with `$trt` and `$cuda` set. If Model Library already staged the headers and binaries, point `-TensorRtRoot` at `.\build\dependencies\TensorRT-RTX-1.6.1.120` and include `--tensorrt-archive` with the original SDK ZIP during packaging.

### ABCurves helper for a checkout

To use this optional CPU helper while running `RunGui.bat`, prepare its own Python environment. The portable workflow builds its copy automatically.

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
py -3.12 -m venv .venv-motion
.\.venv-motion\Scripts\python.exe -m pip install -r requirements-motion.txt
.\.venv\Scripts\python.exe -B tools\build_community_bundle.py --phase motion --output "$PWD\build\abcurves-motion"
```

The source UI looks for `build\abcurves-motion\VaporLockMotionTools.exe`. The helper build needs a fresh output directory. Preserve or move an earlier build first.

## Portable Windows build

This is the complete **Community** packaging workflow for 2.0.9. It builds the native engines, launcher, Qt interface, workers, controller host and Proving Grounds from the checkout. The repository does not contain every vendor DLL. Packaging requires the NVIDIA SDK and CUDA Toolkit.

Use a fresh source checkout, the [prerequisites](#prerequisites) and enough free disk space for the expanded runtimes, build trees and archives. Keep the build folder separate from your everyday installation. Run the steps in order from the source root.

### 1. Prepare the Python environments

Pin the Qt version used for the 2.0.9 package. The base environment also needs PyInstaller and xxHash. The separate motion environment is also required for packaging.

```powershell
$ErrorActionPreference = 'Stop'
py -3.12 -m venv .venv
if ($LASTEXITCODE) { throw 'Python environment creation failed' }
.\.venv\Scripts\python.exe -m pip install -r requirements-community.txt PySide6==6.11.2 pyinstaller==6.22.3 xxhash==4.1.0
if ($LASTEXITCODE) { throw 'GUI and packaging dependencies did not install' }
.\.venv\Scripts\python.exe -m pip check
if ($LASTEXITCODE) { throw 'Dependency check failed' }
py -3.12 -m venv .venv-motion
if ($LASTEXITCODE) { throw 'Motion environment creation failed' }
.\.venv-motion\Scripts\python.exe -m pip install -r requirements-motion.txt
if ($LASTEXITCODE) { throw 'Motion dependencies did not install' }
```

### 2. Compile all three engines and both companions

Run the [TensorRT RTX block](#tensorrt-rtx) above **once**. Its last command builds the CPU/CUDA, DirectML and TensorRT RTX executables together. It also restores the ONNX Runtime and DirectML SDKs. Then run the following commands.

```powershell
.\aim-testing-suite\build.ps1
.\tools\build_controller_host.ps1
```

Run the [native and UI checks](#verify-your-build) before packaging. Leave the SDK folders, native DLLs and controller receipt in place.

### 3. Get the optional virtual mouse installer

The portable app can carry the official **FakerInput 0.1.1 x64** installer for **Virtual Mouse** output. Download `FakerInput-0.1.1-x64.msi` from the [FakerInput release](https://github.com/Ryochan7/FakerInput/releases/tag/v0.1.1) and set `$msi` below to its path. The packager only accepts the exact official file. None of these build steps installs a driver.

To leave it out, remove the `--virtual-mouse-msi` line in step 4. Users can still select their own official copy in the app.

### 4. Build, audit and package

Use new output directories for each build. The bundler requires an output directly under `build` whose name starts with `community-bundle-`. It records the input files for the build, so leave the source unchanged until the checks finish.

```powershell
$ErrorActionPreference = 'Stop'
$python = "$PWD\.venv\Scripts\python.exe"
$msi = "$HOME\Downloads\FakerInput-0.1.1-x64.msi"
$bundle = "$PWD\build\community-bundle-local"
$out = "$PWD\build\portable-local"
& $python -B tools\build_community_bundle.py --phase all --output $bundle
if ($LASTEXITCODE) { throw 'Bundle build failed' }
foreach ($check in 'audit','probe') {
    & $python -B tools\build_community_bundle.py --phase $check --output $bundle
    if ($LASTEXITCODE) { throw "Bundle $check failed" }
}
& $python -B tools\package_community_release.py @(
    '--package', "$bundle\package",
    '--native', "$PWD\build\windows-release\Release",
    '--suite', "$PWD\aim-testing-suite\VaporLock Proving Grounds.exe",
    '--virtual-mouse-msi', $msi,
    '--output', $out
)
if ($LASTEXITCODE) { throw 'ZIP assembly failed' }
```

The `audit` phase compares packaged source inputs with the checkout. The `probe` phase checks startup and the contents of each frozen worker. The assembly step validates the controller files, native runtimes, notices and ZIP contents.

### 5. Check the results

`build\portable-local` contains two binary ZIPs, `release-artifacts.json` and `SHA256SUMS.txt`. Confirm each ZIP before using it.

```powershell
$out = "$PWD\build\portable-local"
$files = Get-ChildItem -LiteralPath $out -Filter '*.zip' -File
$hashes = Get-Content -LiteralPath "$out\SHA256SUMS.txt"
if ($files.Count -ne 2) { throw 'Expected the two binary archives' }
foreach ($file in $files) {
    $sha = (Get-FileHash -LiteralPath $file.FullName).Hash
    if ("$sha  $($file.Name)" -notin $hashes) { throw "Check $($file.Name)" }
    Write-Output "Verified $($file.Name)"
}
```

Extract `VaporLock-2.0.9-Community-Windows-x64.zip` in a fresh folder and run `VaporLock\VaporLock.exe`. The other archive is standalone Proving Grounds. The generated checksum list covers your build. Local output hashes can differ from those of the official downloads.

### Optional source archive

The exporter requires an output outside the checkout. This command writes a new ZIP and verification receipt to its parent directory. Pass the suite path explicitly to include Proving Grounds. The exporter reads the local source, checks its file list and reads back every ZIP member. It excludes build trees, local profiles, personal models, SDK binaries and datasets.

```powershell
$archive = Join-Path (Split-Path -Parent $PWD.Path) 'VaporLock-2.0.9-Community-Source.zip'
.\.venv\Scripts\python.exe -B tools\export_public_source.py --aim-suite "$PWD\aim-testing-suite" --output $archive
if ($LASTEXITCODE) { throw 'Source export failed' }
Get-FileHash -LiteralPath $archive
```

The source archive is separate from the binary archives. Building or packaging this revision gives you no permission to upload or redistribute it. The [project license](../LICENSE) allows private builds for personal use. Sharing a binary requires prior written permission from **Cloudy.tired.days | VaporLock**, even if you give it away. [Third-party components](../THIRD_PARTY_NOTICES.md) keep their own terms.

If you have permission to distribute the source archive alongside the binaries, include its SHA-256 in your final checksum list.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| `py -3.12` fails or selects a 32-bit interpreter | Install x64 Python 3.12 with the launcher. Run the prerequisite check in a new terminal. |
| PowerShell blocks a downloaded script | Verify the archive and review the script. If local policy permits, unblock the trusted ZIP in Windows Properties before extracting it again. |
| CMake cannot find C++, a Windows SDK or `fxc` | Add MSVC x64 and the SDK in Visual Studio Installer. Use a CMake version that supports the selected generator. Use a fresh build folder if you changed generator or checkout path. |
| The public checkout lacks `third_party` SDK directories | Use `BuildCommunity.ps1` for the first build. The legacy CMake presets assume an existing SDK layout. |
| NuGet is unreachable | Supply extracted roots with `-OnnxRoot`, `-DirectMlOrtRoot` and `-DirectMlRoot`. Use Microsoft.ML.OnnxRuntime.Gpu.Windows 1.29.0, Microsoft.ML.OnnxRuntime.DirectML 1.24.4 and Microsoft.AI.DirectML 1.15.4. Python packages still need their own install. |
| A source EXE closes or the launcher reports a missing app | Launch the checkout through `RunGui.bat`. For a portable build extract the entire main ZIP and launch its top-level EXE. |
| Missing TensorRT acknowledgements | Keep the complete extracted SDK, including `doc\Acknowledgements.txt`, or provide the matching original archive with `--tensorrt-archive`. |
| A build reports an existing stage or a changed snapshot | Preserve the logs, choose new `$bundle` and `$out` paths and rerun step 4. If a worker fails, read the `freeze.log` or probe log named in the error. |

[src]: https://github.com/VaporUnlocked/VaporLock/releases/download/v2.0.9/VaporLock-2.0.9-Community-Source.zip
