"""Run after timing, on an unobstructed Windows desktop. Uses the benchmark presenter.

Verify GPU input with preview and training collection on compatible DirectML and
TensorRT RTX hardware. CPU inference, the native test signal, and privacy masks
use the CPU-readable path. Supply a self-contained 640-square float NCHW model.
"""
import argparse
import base64
from io import BytesIO
import json
from pathlib import Path
import queue
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import time

import numpy as np
from PIL import Image

from desktop_latency import HIDDEN, Presenter, SIZE


RGB = (214, 40, 76)


def verify_pixels(image, masked, origin):
    rgb = np.asarray(image.convert("RGB"))
    if rgb.shape != (SIZE, SIZE, 3):
        raise AssertionError(f"{origin} has wrong size {rgb.shape}")
    if masked:
        if rgb.max() != 0:
            raise AssertionError(f"{origin} disclosed pixels under the full-frame mask")
    else:
        # Avoid the changing four-pixel presentation marker near the corner.
        difference = abs(rgb[SIZE//4, SIZE//4].astype(int) - RGB)
        if difference.max() > 3:
            raise AssertionError(f"{origin} lost the known capture color")


def run_case(root, screen, binary, provider, model, name, preview=False, dataset=False, masked=False):
    expect_gpu_input = model is not None and provider in {"dml", "trt"} and not masked
    directory = root / name
    directory.mkdir()
    images = directory / "dataset"
    cmd = [str(binary), "--headless", "--observe-only", "--gpu-capture",
           "--provider", provider, "--primary-display", "--region", f"0,0,{SIZE},{SIZE}",
           "--capture-fps", "30", "--inference-fps", "30", "--no-overlay",
           "--no-event-action", "--no-motion-compensation", "--ort-intra-op-threads", "2"]
    if model:
        cmd += ["--model", str(model)]
    if preview:
        cmd += ["--preview", "--preview-lossless", "--preview-fps", "10"]
    else:
        cmd += ["--no-preview"]
    if dataset:
        cmd += ["--dataset", "--dataset-anytime", "--no-dataset-capture-confidence",
                "--dataset-max-images", "2", "--dataset-jpeg-quality", "100",
                "--dataset-interval-ms", "100", "--dataset-directory", str(images)]
    if masked:
        cmd += ["--privacy-masks", "0 0 10000 10000"]

    for i in range(5):
        screen.draw(0, i + 2)
        time.sleep(.02)
    messages = queue.Queue()
    stopped = threading.Event()
    with subprocess.Popen(cmd, cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          stdin=subprocess.PIPE, creationflags=HIDDEN) as process:
        def read():
            with process.stdout:
                for line in process.stdout:
                    if stopped.is_set():
                        break
                    try:
                        row = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if row.get("type") in {"stats", "preview", "error"}:
                        messages.put(row)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            stats = {}
            previews = 0
            samples = []
            start = time.monotonic()
            index = 0
            while time.monotonic() - start < 60:
                screen.draw(0, index + 10)
                index += 1
                time.sleep(.02)
                while not messages.empty():
                    row = messages.get_nowait()
                    if row["type"] == "error":
                        raise RuntimeError(f"{name}: {row.get('message')}")
                    if row["type"] == "stats":
                        stats = row
                        if row.get("model") != ("loaded" if model else "test signal") or not row.get("observe_only"):
                            raise AssertionError(f"{name}: wrong model or session mode")
                        if row["output_sent_total"]:
                            raise AssertionError(f"{name}: observe-only session produced output")
                        if not expect_gpu_input and row["gpu_capture_frames"]:
                            raise AssertionError(f"{name}: expected all inference inputs to use CPU-readable pixels")
                    if row["type"] == "preview":
                        with Image.open(BytesIO(base64.b64decode(row["png"]))) as image:
                            verify_pixels(image, masked, name + " preview")
                        previews += 1
                if process.poll() is not None:
                    raise RuntimeError(f"{name}: engine exited with {process.returncode}")
                samples = list(images.rglob("*.jpg")) if dataset else []
                if (stats.get("capture_backend") == "dxgi" and stats.get("inference_total", 0) >= 3
                        and (not expect_gpu_input or stats["gpu_capture_frames"] > 0)
                        and (not preview or previews >= 2) and (not dataset or len(samples) == 2)):
                    break
            else:
                raise RuntimeError(f"{name}: no DXGI result (source={stats.get('capture_backend')}, "
                                   f"inferences={stats.get('inference_total')}, GPU input frames={stats.get('gpu_capture_frames')}, "
                                   f"expected GPU input={expect_gpu_input}, previews={previews}, samples={len(samples)})")
            for path in samples:
                with Image.open(path) as image:
                    verify_pixels(image, masked, name + " training image")
            print(f"PASS {name}: DXGI, {stats['inference_total']} inferences, "
                  f"{previews} previews, {len(samples)} training images, "
                  f"{stats['gpu_capture_frames']} GPU input frames", flush=True)
        finally:
            stopped.set()
            # The next stats line closes the output pipe and stops the engine.
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
            reader.join(timeout=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cpu", "dml", "trt", "model", "presenter"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    pixels = np.empty((SIZE, SIZE, 4), dtype=np.uint8)
    pixels[:] = (*reversed(RGB), 255)
    screen = Presenter(args.presenter.resolve(), [pixels])
    try:
        with TemporaryDirectory(prefix="vaporlock-fallback-") as folder:
            directory = Path(folder)
            model = directory / "models" / args.model.name
            model.parent.mkdir()
            shutil.copyfile(args.model, model)  # Keep the engine cache inside this temporary test directory.
            # No-model capture is synchronous and bypasses the ONNX capture worker.
            run_case(directory, screen, args.cpu.resolve(), "cpu", None, "raw-masked",
                     preview=True, dataset=True, masked=True)
            run_case(directory, screen, args.cpu.resolve(), "cpu", model, "cpu-requested")
            for provider in ("dml", "trt"):
                binary = getattr(args, provider).resolve()
                run_case(directory, screen, binary, provider, model, provider+"-preview", preview=True)
                run_case(directory, screen, binary, provider, model, provider+"-collection", dataset=True)
                run_case(directory, screen, binary, provider, model, provider+"-privacy", masked=True)
                run_case(directory, screen, binary, provider, model, provider+"-masked-outputs",
                         preview=True, dataset=True, masked=True)
    finally:
        screen.close()


if __name__ == "__main__":
    main()
