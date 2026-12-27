# VaporLock Community release notes

## 2.0.9-3 Community

- Merged the 2.0.9-2 external hardware bridge reliability fixes into `main`.
- Added Arabic as a saved display language, with right-to-left layout, translated
  settings and embedded controls, and a bundled Arabic settings guide.
- The capture and GPU inference work from `codex/vl-pipeline` was audited against
  current code. Its active capture paths were already included; no older
  training or `.cloud` files were restored to the Community edition.

Extract the Windows ZIP to a fresh folder and keep your existing profiles and
models when moving to the new copy.

## 2.0.9-1 Community

- **Controller routing.** Open **Output devices → Input routing** with the
  session stopped. Choose **Game reads both pads** if one press registers twice.
  This sends separate output without copying physical buttons and sticks.
  Choose **Game reads only pad 1** for mirroring. VaporLock now respects a
  selected physical slot and sends a neutral report if that source disappears.
- **Mouse and keyboard.** F8 starts or pauses conversion in the destination
  app. Pausing clears held inputs, wheel pulses, trigger ramps and queued
  motion. Switching apps releases the converted controls. Press held keys
  again after returning. **Send only controller input** also pauses mouse
  actions on lock. If the game reads raw mouse input directly, select
  controller input in its own settings.
- **Navigation.** Named tabs at the top of each relevant page replace the
  Tools menu. Open **Processing → Diagnostics** for performance reports or
  **Profile & API → Profiles & Auto-Tune** for profile management.
- **Models.** Click **Object detection → Detection model** or the model
  button in the bottom bar. Pick a file from the side panel or use **Browse
  for a model**. A file removed after the panel opens no longer replaces
  your current selection.

Extract the Windows archive to a fresh folder. Back up your existing installation
before copying over your profiles, models and data. Keep the new executables and
libraries together.

## 2.0.9 Community

- **Mouse and keyboard to controller.** VaporLock can turn your mouse and
  keyboard into the virtual Xbox One controller. The mouse moves a stick, keys
  and mouse buttons press the controller inputs you assign. In **Output
  devices**, choose the virtual controller output and the **Mouse and
  keyboard** mode, then start a Control session. Conversion starts paused. Press
  **F8** in the destination app to switch it on or off, or choose another key.
  Sensitivity, curve, dead zone, smoothing and every assignment are saved in
  the profile. The virtual controller needs the usual Xbox One host setup.
  Alt shortcuts such as the emergency stop keep working during conversion.
  Your normal input comes back if the controller or the engine stops
  responding. The stick follows the mouse one to one in games set to 1.00 stick
  sensitivity with no dead zone. For other games, the optional **Calibrate for a
  game** measures how the camera turns and sets the values to match. Fast
  flicks finish their full distance instead of stopping at the stick's limit.
  **Game turn build-up** does the same for games that speed up gradually.
  A click pulls LT or RT from 0 to 100% over 100 ms, so games with different
  trigger thresholds all register it. Letting go releases it at once.
- **Dataset tools are no longer in this edition.** Local training, datasets,
  image labeling and the on-screen overlay have been removed from the free
  version. Image collection, True Capture and the live preview inside the app
  stay. Files you already have in **datasets** are left alone. Keep a 2.0.8
  installation if you still need the removed tools.
- **.cloud has been removed.** The studio, training, workers, add-ons and
  .cloud models are gone. Keep a 2.0.8 installation if you still need to open
  a .cloud project. Old profiles still load.
- **Less background work.** Empty controller slots are checked four times per
  second instead of on every input update. The software-drawn background uses
  about a fifth of a CPU core instead of more than half of one, and the window
  opens a little sooner.
- **Number fields take any value.** Type any number from -1 billion to 1
  billion, and the profile keeps it and loads it again. Several engine limits are
  wider, and the same limits now apply at launch and during capture. The engine
  uses the nearest value it can when a number has no meaning, such as a
  confidence above 1. Frame rates cannot be negative.
- **Capture origin** accepts negative X and Y values, so the capture area can
  move left and up from the center.
- **Bug-fix releases** are numbered 2.0.9-1, 2.0.9-2 and so on.

## 2.0.8 Community

This version is no longer available to download. It includes the changes from the 2.0.7 source revision.

- **USB bridge setup.** The main ZIP includes the Arduino sketch, header and
  setup guide under **hardware**. On **Output devices**, use **Serial port** and
  **Check USB** to check the firmware without moving the pointer.
  The check requires the updated sketch. Existing protocol 1 movement frames
  still work. Firmware builds were checked for Pico, Pico 2, Pico 2 W,
  Micro, Leonardo and Teensy 4.0/4.1. Physical device tests remain outstanding.
- **Hardware connections.** Serial controls support the engine's full
  1,200–4,000,000 baud range and COM numbers above 256. Windows errors now
  identify busy ports. KMBox Net accepts replies with extra data and checks
  the sender. KMBox A uses the selected x64 DLL and its dependencies.
- **Xbox One.** The portable build checks the version and file hashes of its
  controller host before creating the ZIP. No Xbox 360 profile is included.
- **Smaller Windows download.** The native app no longer ships Chromium,
  its developer tools or browser locales. The main ZIP keeps the native
  engines, CPU and DirectML annotation, local detector training tools and
  Proving Grounds. CUDA annotation and .cloud tools have separate add-ons.
  Existing .cloud models and projects still work with the matching tools.
  The .cloud CUDA add-on omits the unused Nsight profiling host and multi-GPU
  solver. Use the matching 2.0.8 tools and runtime together.
  See [Downloads](#downloads) to choose the packages you need.
- **CUDA annotation** now uses ONNX Runtime 1.29.0 for CUDA 13, matching the
  runtime in Model Library. The previous worker looked for CUDA 12 libraries
  and could fail even when CUDA appeared in the provider list. After an
  upgrade, install the matching annotation add-on and refresh CUDA in Model
  Library.

- **Settings and live preview.** Search the new workspace, type exact values
  into numeric fields and open choices beside the current controls. **Aim
  preview** shows the live annotated feed during capture. Narrow and portrait
  windows use paged controls. Switching tabs and resizing now avoid repeated
  measurements of hidden pages. The background renders at native resolution
  with a software fallback and a separate pause control.

- **ABCurves** is an optional response curve for continuous pointer motion. Its
  separate bundled CPU helper uses the pinned upstream Continuous Planner and
  pretrained assets. The planner commits 32 ms blocks and may introduce learned
  pauses; it does not guarantee immediate movement or exact landing. Coordinates
  currently use a 1:1 native-unit scale. Activation release, target replacement
  and rejected writes clear queued motion. Existing movement bounds apply;
  accepted output is reconciled after rounding or clipping. The normal response curves
  remain available. Magic Auto-Tune currently does not score ABCurves and asks
  for a standard response curve before starting. Portable packages retain the upstream MIT notice, provenance
  and the numerical runtimes' notices.

- **Model Library** can open local `.vl` detector files. VaporLock uses its
  DirectML engine for these files and can keep compatible window crops on the
  GPU through model input resizing. Import a `.vl` file from Model Library or
  place it in the `models` folder and refresh the library.
- **Detection confidence source** in **Model interpretation** lets a `.vl`
  profile use the cutoff stored in its model. Model inspection displays the
  saved value. Source changes take effect when the next session starts.
- The native loader supports `.vl` files up to 15 MiB. For a model delivered
  with `model.json`, keep both files together so VaporLock can verify the exact
  model bytes before starting inference.
- **Training Data** can train a multi-class VaporLock detector locally from a
  prepared box dataset. The trainer uses its own Python runtime, records
  validation mAP and exports checked ONNX models for inference and annotation.
- Removed the Ultralytics package installer, hosted annotation connection and
  backend selection. **Annotation Suite** uses local ONNX models, and
  **Build dataset ZIP** still exports YOLO-format labels for use in local tools.
- **Virtual Mouse** uses the signed FakerInput 0.1.1 x64 driver for relative
  Windows pointer output. Setup can use the exact official installer in the
  portable package or an official copy you select. Installation requires
  Windows administrator approval.
- Portable packages omit Qt Virtual Keyboard while retaining the desktop UI.
  The commercial packaging audit checks redistribution evidence against
  the exact files and test receipts for the candidate.

## 2.0.7 source changes included in 2.0.8

- The 2.0.7 source revision used Interception. For 2.0.8 use the new
  **Virtual Mouse** setup described above. Leave old driver files behind.
- **Targeting** centers the sample skeleton and its box on the range rings in
  both Actual size and Fit whole capture.
- **True Capture** saves a lossless image and matching YOLO labels for detections
  at or above 95% confidence, at most once every 120 ms. Find the dataset in
  `captures/true detect`. Search for **Save detections at 95% or higher**.
- **Magic Auto-Tune** in **Profiles & Auto-Tune** starts with a three-second
  countdown, measures camera and model response, and compares the current profile
  with alternatives. A successful practice check unlocks **Save tuned copy**.

- Annotation previews added support for multiple
  ONNX models on each image. Every run counts once per object. With two
  models, a box needs half of all runs. With three or more, it needs 60%,
  rounded up. For three models at three runs each, six of nine must agree.

## 2.0.6

- **Local annotation** keeps detections found in later views and flags
  disagreements for review. It preserves reviewed labels and leaves images
  with missed detections in the dataset.
- **Dataset export** includes valid imported positives and current approvals.
  An approval expires when its image or label changes. Confirm backgrounds
  explicitly in Review. Stable automatic positives can be included by choice.
- **TensorRT RTX native replay** is available in the model performance settings.
  Status & Diagnostics shows the replay state reported by the engine.
- **TensorRT RTX** now prepares GPU capture input on the inference stream and
  reuses the model's output buffers across frames. This removes a CPU wait
  between preprocessing and inference.
- **Capture diagnostics** show the active source and backend, recovery reason,
  fresh captures, completed detections, and DXGI desktop updates. Support
  exports retain the source and backend for windows, devices, and video files.
- **Selected-window capture** keeps acquiring frames while the model is busy.
  The next detection uses the newest available frame. Diagnostics still count
  fresh frames delivered and completed detections. Support exports include
  frames replaced while waiting and the minimum update interval Windows applied.
  Source rate and high capture limits request faster updates from Windows.
- **Keep capture on GPU** in Capture & Preview sends compatible desktop and
  selected-window crops to DirectML or TensorRT RTX in video memory. It is
  off by default. Live previews and accepted training samples can still read
  pixels for display or storage. Status & Diagnostics reports the input path
  actually used and breaks down Windows window capture timings.
- **Dynamic ONNX models** use the selected crop for variable input dimensions.
  Diagnostics shows the actual capture and model sizes. With **Require 1:1
  model input**, full-frame capture uses the source dimensions.
- **.cloud session timing** shows the worker's inference stages, result and
  mask preparation, native decoding, and remaining pipe and scheduling time.
- **Training collection** can save a custom-size native crop from the same
  source frame as the detection. Set **Sample width** and **Sample height** in
  **Training Data → Collection** before starting capture.
- **Desktop overlay** follows the captured window and hides when it is
  minimized. For a capture device or video file, the overlay is centered on
  the selected display and scales down to fit when needed.

## 2.0.5

- **1:1 full-frame capture** compares the actual window, video file, or capture
  device frame with the ONNX model input size. Saved crop dimensions apply only
  when cropping is enabled.
- **Dataset collection** skips confidence qualification while collection is off.
  Turning collection back on restores the configured confidence check.
- **.cloud Studio** saves drafts and approvals without validating every unchanged
  annotation again. The image queue updates the affected entries in place.
- **Control Desk** reflows on portrait and narrow displays, uses larger text,
  and shows the workspace sooner at startup. Overview and Capture & Preview
  adapt their layout to the available space.
- **Desktop overlay** uses one visibility switch shared with the overlay shortcut.
  Capture rings stay visible while active capture is waiting for a new frame.
- **VaporLock Proving Grounds** remains available as a separate Windows download.

## 2.0.4

- **Glass Control Desk** brings the navy and mint design to Overview, Targeting,
  Aim & Output, Models & Profiles, and the advanced workspace. Alternate
  application themes have been removed. Numeric boxes remain editable, with
  values beyond the slider ranges.
- **Source-rate capture** follows the frame source when the capture rate is
  set to 0. The detection rate has a separate ceiling. Overview and Diagnostics
  show measured rates during a session.
- The shared live preview fits the capture’s aspect ratio. **View at 100%**
  displays native pixels. Targeting uses the skeleton sample for aim point and
  range adjustments.
- Reduced repeated work in capture, inference, preview delivery, and controller
  output. Actual timing depends on the source, model, and hardware.
- **VaporLock Proving Grounds** is included with the portable app and available
  as a standalone Windows download. It includes Industrial Yard and the Firing
  Range drills.

## 2.0.3

- **Xbox One output** uses a bundled Microsoft-signed USB transport. Setup
  requires no Windows SDK, Driver Kit, or signing certificate from the user.
- **Movement > Output device > Install controller support** requests one
  Windows administrator approval. After setup, a service creates and removes
  the controller on demand for the approved account.
- **Movement > Output device > Repair leftover setup** backs up a lone
  HIDMaestro setup marker that can block upgrades.
- The controller starts in its own slot by default on new profiles. **Mirror
  my controller** still requires the virtual pad to occupy Controller 1.
  VaporLock checks XInput state when Windows reports two matching devices
  and asks for physical stick movement when the slot is ambiguous.
- Removed the dormant Xbox 360 installer and native fallback.
- The interface uses labels such as **Aim point**, **Grab range**, **Drop
  range**, **Panic key**, and **Recoil control**. Duplicate suppression, raw
  class IDs, and prediction settings are in **Advanced**. The bundled guides
  use the updated names and controller setup steps.
- **Remove controller component** revokes the VaporLock service approval.
  Windows keeps the signed USB transport available to other apps.

## 2.0.2

- **Capture > Source & rate > Window** captures a selected app at its native
  dimensions or with a centered native crop. Capture follows the window when
  moved, pauses when minimized, and stops when the window closes.
- **Capture > Preview > Capture privacy masks** covers selected areas with
  opaque rectangles before preview, inference, or dataset capture. Masks
  are saved with each profile and use coordinates relative to the final
  frame. Review mask placement whenever you change the source or crop.
- **Model Library > Runtime repair** checks the shipped native engines and
  elevated mouse helper against the installed manifest. Choose the matching
  Community Windows ZIP to restore missing or changed files.

- **Movement > Transport** offers **Elevate mouse output** alongside Relative
  Mouse. Windows asks for administrator approval for a movement-only helper.
  Prepare it before starting capture. Approval expires when the session stops
  or when the helper waits two minutes for a session to connect.
- Administrator mouse output checks the selected native engine for matching
  protocol support before requesting approval or starting capture.
- Elevated Relative Mouse reads the configured activation, compensation and
  quick-release controls through its helper. Movement Diagnostics shows
  whether the activation input is held, released or unavailable.

## 2.0.1

- Target assistance slows as it approaches the measured aim point, and relative
  steps stay within the remaining correction. Automatic scene compensation
  pauses during target assistance when set to automatic activation. New default profiles start with
  compensation disabled.
- Use **Targeting > Aim point** for the detection-box preset, offsets, and visual
  picker. The transparent skeleton shows the detection box, aim point, and
  targeting zones at one screen pixel per capture pixel. Turn on **Fit whole
  capture** to see the full capture area. **Targeting > Class rules** contains
  per-class overrides.
- **Capture** owns source, rate, performance, and preview controls. **Movement**
  owns response, calibration, and motion compensation. Live desktop video is
  available from Capture and Overview and fits the source frame's aspect ratio.
- **Dataset health** is available from Training Data and .cloud Studio. Check for
  duplicates and split leakage, missing labels or reviews, tiny targets, and
  underrepresented classes before training.
- **Movement > Control > Quick release** pauses aim assist, motion compensation,
  and snap actions while held. Mouse Button 5 is the default.
- **Training Data > Review > Analyze review queue** moves uncertain detections,
  disagreements between two ONNX models, and rare classes up the review queue.
- **.cloud Studio > Results** shows recall and mean matched box overlap for
  separate target sizes and visibility groups. Tag visibility in **Annotate**.
- **Capture > Source & rate** supports Windows video capture devices such as
  capture cards and cameras. Use the full native frame or the centered crop.
  Local video files play through inference and preview in Observe mode.
- The optional Xbox-compatible controller host builds from the public source
  and can be included in the Windows portable package. First-time driver setup
  uses a matching Windows SDK and Windows Driver Kit in the default location.
- **Movement > Diagnostics** reports Windows mouse and virtual mouse output
  rejections. The virtual mouse reconnects after a rejected report. Both
  transports retry from fresh observations after a short pause.

## 2.0.0

## What's new

- **Capture and preview.** The lossless preview can read native capture frames
  through shared memory. Capture and inference run independently, with separate
  rate limits and live diagnostics. Enable **Require 1:1 model input** for a
  compatible ONNX model to feed a model-sized native crop through the pipeline
  without resizing. A 640 × 640 model uses a 640 × 640 crop at native pixel
  density. The capture dimensions must match the model input.
- **.cloud Studio.** Import desktop captures, images, video and YOLO labels.
  Label manually or use SAM mask assistance. Manage dataset splits, train with
  S1 or S2 recipes, resume from checkpoints, evaluate on validation or test
  splits, inspect a prediction on one image, and export the ONNX graph pair.
- **VaporLock Proving Grounds.** Industrial Yard has eight weapons and three
  modes, Clear the Yard, Hold the Line, and Free Practice. The Firing Range
  keeps all four original drills. Open Proving Grounds from VaporLock or run
  the standalone Windows build.

## Downloads

| Asset | Use |
| --- | --- |
| Community-Windows-x64 ZIP | Portable VaporLock and Proving Grounds |
| Proving Grounds Windows x64 ZIP | Standalone yard and range with its own local settings |
| Community Source ZIP | Source, build files, tests and notices |
| SHA256SUMS.txt | SHA-256 hashes of the downloadable archives |

## Get started

1. Extract the Community ZIP into a fresh writable folder, then open
   `VaporLock/VaporLock.exe`. Windows x64 is required. Use CPU for a baseline or
   DirectML on a supported GPU with current drivers.
2. For detection, choose a compatible model in Model Library. The DirectML
   default expects `models/nanoparticle-003-c.onnx`. Download that model from
   [VaporLock Models](https://github.com/VaporUnlocked/VaporLock/releases/tag/Vaporlock-Models)
   or use your own compatible model.
3. To upgrade from 2.0.6 or the 2.0.7 source revision, keep the old folder
   as a backup. Copy your own `profiles`, `models`, `datasets` and `captures`
   folders into the new copy.
   Profile paths relative to the old application folder follow the new copy.
   Check any absolute paths to external folders. Leave the old executables,
   runtime files and libraries behind. Profile settings for tools that this
   edition no longer has are ignored. Check the selected model, capture area
   and backend before starting a session.
4. Use `SHA256SUMS.txt` to check each download. The main ZIP also has file
   checksums and a manifest in `information`.

For standalone Proving Grounds, extract its ZIP and open
`VaporLock Proving Grounds.exe`. It requires Windows x64 and a working OpenGL
3.3-capable graphics driver. Custom character GLBs, reports and settings live
beside the executable.

The main Windows ZIP includes the Xbox One controller host. Setup is optional.
See [LICENSE](../LICENSE) and [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)
for the Community source terms and bundled components.
