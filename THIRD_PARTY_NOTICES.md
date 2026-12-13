# Third-party rights

The [VaporLock Personal Use License 2.0](LICENSE) covers only original material
that VaporLock's copyright holders may license. Keep all existing vendor LICENSE,
COPYING, NOTICE and attribution files. They take precedence for that material.
The included Qt qwebchannel.js is used under its upstream LGPL-3.0 option.
Full LGPL-3.0 and its incorporated GPL-3.0 text accompany it under
third_party/qt/. The VaporLock personal use terms do not restrict the rights
these licenses grant in Qt or other separately licensed material. Distributions
of Qt libraries must also satisfy their applicable source/relinking and notice
obligations; no official-build signature is required to rebuild this client.
The public source export excludes private models, datasets, credentials and
SDK/runtime binaries; do not upload the workspace itself or its build history.

Dependencies include Qt/PySide, ONNX Runtime, DirectML, PyTorch, CUDA/TensorRT,
OpenCV, SAM/TinyViT and controller components. These are independent projects;
their licenses and redistribution conditions must be checked for the exact
versions and build you distribute. Downloading a dependency is not permission
to relicense it. Obtain SDKs and redistributables from their original publishers.

The local VaporLock detector uses PyTorch for training and ONNX for model
export. Imported weights and datasets retain their own license terms. Check the
rights for each imported model and dataset before redistribution.

The portable GUI uses Qt/PySide, including [Qt Serial Port](https://doc.qt.io/qt-6/qtserialport-index.html)
for on-demand USB diagnostics. The Qt Virtual Keyboard module is excluded.
Preserve the Qt and PySide upstream notices and corresponding source or
source offer applicable to the shipped binaries. Preserve the notices and
replacement rights for any LGPL dependencies in the OpenCV wheels, including
FFmpeg. The Xbox One host carries the HIDMaestro, usbip-win2 and .NET notices.
Proving Grounds includes its bundled license texts for the runtime and assets.

### Library source and replacement

The 2.0.8 Windows GUI dynamically loads Qt 6.11.2, PySide6 and Shiboken6.
The LGPL and GPL texts are in `information/third-party/qt` in the main ZIP.
Download the corresponding unmodified sources from the Qt archives.

- [Qt 6.11.2 source modules](https://download.qt.io/archive/qt/6.11/6.11.2/submodules/) include
  qtbase, qtserialport, qtsvg and qtwebengine. The last source archive contains
  [Qt PDF](https://doc.qt.io/qt-6/qtpdf-index.html). The app uses the PDF
  library and omits the browser engine.
- [PySide6 and Shiboken6 6.11.2 source](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.11.2-src/)
  includes the binding sources and build scripts.

To use a modified library, close the application and back up the folder.
Build ABI-compatible x64 shared libraries and replace the matching libraries
in `app/_internal/PySide6` or `app/_internal/shiboken6`, keeping their names
and plugin locations. You may modify, replace and debug these LGPL components,
including by reverse engineering for that purpose. A locally replaced file
will naturally differ from the published ZIP checksum.

The .cloud tools include the OpenCV 4.13.0.92 Windows video plugin. Its
notices are in the OpenCV distribution metadata in
`runtime/cloud/common-opencv-v2`. See the
[OpenCV 4.13.0 plugin manifest](https://github.com/opencv/opencv/blob/4.13.0/3rdparty/ffmpeg/ffmpeg.cmake),
[matching plugin build scripts](https://github.com/opencv/opencv_3rdparty/tree/d82ad9a54a7b42a1648a9cae8fed5c2f20ea396c/ffmpeg)
and [FFmpeg 4.4.6 sources](https://github.com/FFmpeg/FFmpeg/tree/n4.4.6).
The .cloud worker verifies its runtime inventory. For modified components
use the Community source and regenerate the component inventories and
worker with `tools/build_community_bundle.py`.

### Drivers and acceleration

**FakerInput 0.1.1** is an optional signed x64 driver by Travis Nickles
(Ryochan7), under the MIT license. The source distribution includes the
upstream notice in third_party/fakerinput/LICENSE. Packages that include the
official installer carry the same notice alongside it under
hardware/virtual-mouse. [Upstream license](https://github.com/Ryochan7/FakerInput/blob/v0.1.1/LICENSE)

The portable package carries NVIDIA's original TensorRT for RTX acknowledgements
in `information/third-party/tensorrt-rtx/Acknowledgements.txt`.
The NVIDIA runtime files in the application and its optional .cloud CUDA
package are provided for use with VaporLock on compatible NVIDIA systems.
They remain subject to NVIDIA's license restrictions and intellectual
property rights. The VaporLock license grants no separate right to extract,
modify or redistribute them as a standalone SDK. The .cloud CUDA package
omits the optional Nsight profiling host and multi-GPU solver.

- [Qt module licensing](https://doc.qt.io/qt-6/licensing.html)
- [ONNX Runtime MIT license](https://github.com/microsoft/onnxruntime/blob/main/LICENSE)
- [OpenCV wheel licenses](https://github.com/opencv/opencv-python#licensing)
- [DirectML redistributable versions](https://learn.microsoft.com/en-us/windows/ai/directml/dml-version-history)
- [TensorRT for RTX license](https://docs.nvidia.com/deeplearning/tensorrt-rtx/latest/reference/sla.html)
- [CUDA license](https://docs.nvidia.com/cuda/eula/index.html)
- [cuDNN license](https://docs.nvidia.com/cudnn/reference/eula/)

The source export and its private verification report distinguish absent binary
dependencies from included source. Never replace upstream notices with the
VaporLock license or claim ownership of third-party code or community datasets.

**ABCurves 2.0.0**, copyright 2026 Optima Manent, is included under its
[MIT license](https://github.com/optima-manent/ABCurves/blob/e197441f8d343d3b4a4069c7cae20764d0953d15/LICENSE).
The optional numerical motion helper contains the unmodified Continuous Planner
runtime and its seven pretrained inference assets from commit
`e197441f8d343d3b4a4069c7cae20764d0953d15`. The exact selection and SHA-256
identities are recorded in `third_party/abcurves/UPSTREAM.json` in source, or
`information/third-party/abcurves/UPSTREAM.json` in portable packages. The MIT
notice and upstream dataset-license explanation accompany that record. No
recordings, sample gestures, dataset records, Static Planner or Renderer are
distributed. The upstream dataset's CC BY 4.0 license applies to dataset records;
their presence is not needed by this helper.

The included pretrained assets are unmodified. Attribution retained for their
training source: Uses ABCurves movement datasets by Optima Manent, licensed
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/legalcode).
[ABCurves upstream project](https://github.com/optima-manent/ABCurves).

The helper runs **NumPy 2.5.4** and **ONNX Runtime CPU 1.24.4** in its own process.
Preserve the NumPy wheel license (including bundled numerical-library notices)
and ONNX Runtime `LICENSE` and `ThirdPartyNotices.txt`; portable packages include
these under `information/third-party/motion-licenses`. It uses no remote service.


## Settings reference typography and artwork

The four font files supplied in the 2.0.8 interface reference retain their
original family names and are bundled under the SIL Open Font License 1.1:

- **Inter Regular and Bold**, copyright 2020 The Inter Project Authors.
  [Included license](assets/settings208/Inter-OFL.txt).
- **DM Mono Regular**, copyright 2020 The DM Mono Project Authors.
  [Included license](assets/settings208/DMMono-OFL.txt).
- **Barlow Condensed Bold Italic**, copyright 2017 The Barlow Project Authors.
  [Included license](assets/settings208/Barlow-OFL.txt).

The vapor artwork was supplied inside the user's VaporLock-Settings.html.
The desktop samples that artwork with the reference's changing fluid equations
in a native-resolution shader, with a software deformation fallback. This inclusion makes no claim of ownership
of supplied artwork. Asset byte identities and the original document's hash
are recorded in [the reference asset record](assets/settings208/REFERENCE_ASSETS.json).
Portable copies keep this record and the font notices with their assets.
