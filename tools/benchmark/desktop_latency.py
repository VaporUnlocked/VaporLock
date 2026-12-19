"""Windows-only, observe-only, matched-pixel DXGI inference benchmark.

Run with --help for input paths. In an x64 MSVC developer shell build the
verifier with "cl /O2 /EHsc /std:c++17 desktop_marker.cpp d3d11.lib dxgi.lib"
and the publisher with "cl /LD /O2 /EHsc /std:c++17 desktop_presenter.cpp
d3d11.lib dxgi.lib". Use an unobstructed primary display during measurement.
The verifier reads four marker pixels and the images stay local. The "cpu"
suffix selects CPU capture readback for a GPU inference backend.
"""

import argparse
import csv
import ctypes as ct
import hashlib
import io
import json
import os
import shutil
import subprocess
import threading
import time
from bisect import bisect_left
from ctypes import wintypes as wt
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

HIDDEN = subprocess.CREATE_NO_WINDOW
SIZE = 640
FIRST = 1000
MASK24 = 0xFFFFFF
u = ct.WinDLL("user32", use_last_error=True)


def bind(dll, name, result, *args):
    api = getattr(dll, name)
    api.restype = result
    api.argtypes = args
    return api


class Presenter:
    def __init__(self, library, samples, foreground=False, layered=False, sync=False):
        bind(u, "SetProcessDpiAwarenessContext", wt.BOOL, ct.c_void_p)(-4)
        self.left = (u.GetSystemMetrics(0) - SIZE) // 2
        self.top = (u.GetSystemMetrics(1) - SIZE) // 2
        if min(self.left, self.top) < 0:
            raise RuntimeError("Primary display must accommodate the native 640×640 crop")
        create = bind(
            u,
            "CreateWindowExW",
            wt.HWND,
            wt.DWORD,
            wt.LPCWSTR,
            wt.LPCWSTR,
            wt.DWORD,
            ct.c_int,
            ct.c_int,
            ct.c_int,
            ct.c_int,
            wt.HWND,
            wt.HMENU,
            wt.HINSTANCE,
            ct.c_void_p,
        )
        # Topmost, tool window, no activation. No keyboard or mouse input is produced.
        self.get_foreground = bind(u, "GetForegroundWindow", wt.HWND)
        self.set_foreground = bind(u, "SetForegroundWindow", wt.BOOL, wt.HWND)
        self.previous = self.get_foreground() if foreground else None
        self.window = create(
            (0x88 if foreground else 0x08000088) | (0x80000 if layered else 0),
            "STATIC",
            "VaporLock latency benchmark",
            0x80000000,
            self.left,
            self.top,
            SIZE,
            SIZE,
            None,
            None,
            None,
            None,
        )
        if not self.window:
            raise ct.WinError(ct.get_last_error())
        bind(u, "ShowWindow", wt.BOOL, wt.HWND, ct.c_int)(self.window, 5 if foreground else 4)
        if foreground:
            self.set_foreground(self.window)
            if self.get_foreground() != self.window:
                self.close_window()
                raise RuntimeError(
                    "Windows did not grant foreground focus for the high-rate presentation test"
                )
        bind(u, "UpdateWindow", wt.BOOL, wt.HWND)(self.window)
        self.sync = bind(ct.WinDLL("dwmapi"), "DwmFlush", ct.c_long) if sync else None
        self.layered = layered
        self.samples = samples
        if layered:
            self.start_layered()
        else:
            self.dll = ct.CDLL(str(library))
            self.setup = bind(self.dll, "setup", ct.c_long, wt.HWND, wt.UINT, wt.BOOL)
            self.upload = bind(self.dll, "upload", ct.c_long, ct.c_void_p)
            self.publish = bind(self.dll, "publish", ct.c_long, wt.UINT, wt.UINT, ct.POINTER(ct.c_longlong))
            self.cleanup = bind(self.dll, "close_presenter", None)
            self.freq = ct.c_longlong()
            ct.windll.kernel32.QueryPerformanceFrequency(ct.byref(self.freq))
            self.check(self.setup(self.window, SIZE, foreground))
            for sample in samples:
                self.check(self.upload(sample.ctypes.data))
        self.peek = bind(u, "PeekMessageW", wt.BOOL, ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT)
        self.dispatch = bind(u, "DispatchMessageW", ct.c_ssize_t, ct.POINTER(wt.MSG))

    def start_layered(self):
        self.gdi = ct.WinDLL("gdi32", use_last_error=True)
        self.dc = bind(self.gdi, "CreateCompatibleDC", wt.HDC, wt.HDC)(None)
        # BITMAPINFOHEADER for a top-down, 32-bit BGRA DIB.
        info = (ct.c_uint32 * 10)(40, SIZE, (-SIZE) & 0xFFFFFFFF, 32 * 65536 + 1, 0, 0, 0, 0, 0, 0)
        self.bits = ct.c_void_p()
        self.bitmap = bind(
            self.gdi,
            "CreateDIBSection",
            wt.HBITMAP,
            wt.HDC,
            ct.c_void_p,
            wt.UINT,
            ct.POINTER(ct.c_void_p),
            wt.HANDLE,
            wt.DWORD,
        )(self.dc, info, 0, ct.byref(self.bits), None, 0)
        if not self.bitmap or not self.bits.value:
            raise ct.WinError(ct.get_last_error())
        self.select = bind(self.gdi, "SelectObject", wt.HANDLE, wt.HDC, wt.HANDLE)
        self.old = self.select(self.dc, self.bitmap)
        self.src = wt.POINT(0, 0)
        self.dst = wt.POINT(self.left, self.top)
        self.extent = wt.SIZE(SIZE, SIZE)
        self.layer = bind(
            u,
            "UpdateLayeredWindow",
            wt.BOOL,
            wt.HWND,
            wt.HDC,
            ct.POINTER(wt.POINT),
            ct.POINTER(wt.SIZE),
            wt.HDC,
            ct.POINTER(wt.POINT),
            wt.DWORD,
            ct.c_void_p,
            wt.DWORD,
        )
        self.tag = (ct.c_uint32 * 4).from_address(self.bits.value + (8 * SIZE + 8) * 4)

    @staticmethod
    def check(code):
        if code != 0:
            raise RuntimeError(f"DXGI presenter failed: HRESULT 0x{code & 0xFFFFFFFF:08x}")

    def draw(self, index, identity):
        message = wt.MSG()
        while self.peek(ct.byref(message), None, 0, 0, 1):
            self.dispatch(ct.byref(message))
        if self.layered:
            pixels = self.samples[index]
            ct.memmove(self.bits, pixels.ctypes.data, pixels.nbytes)
            self.tag[:] = (0xFFEADC51, 0xFF000000 | identity, 0xFF000000 | (identity ^ MASK24), 0xFF461C8A)
            submit = time.perf_counter_ns()
            if not self.layer(
                self.window,
                None,
                ct.byref(self.dst),
                ct.byref(self.extent),
                self.dc,
                ct.byref(self.src),
                0,
                None,
                4,
            ):
                raise ct.WinError(ct.get_last_error())
            if self.sync:
                self.check(self.sync())
            return submit
        stamp = ct.c_longlong()
        self.check(self.publish(index, identity, ct.byref(stamp)))
        return stamp.value * 1_000_000_000 // self.freq.value

    def close(self):
        if self.layered:
            self.select(self.dc, self.old)
            bind(self.gdi, "DeleteObject", wt.BOOL, wt.HANDLE)(self.bitmap)
            bind(self.gdi, "DeleteDC", wt.BOOL, wt.HDC)(self.dc)
        else:
            self.cleanup()
        self.close_window()

    def close_window(self):
        if self.previous and self.get_foreground() == self.window:
            self.set_foreground(self.previous)
        bind(u, "DestroyWindow", wt.BOOL, wt.HWND)(self.window)


def file_hash(path):
    with path.open("rb") as reader:
        return hashlib.file_digest(reader, "sha256").hexdigest()


def sources(folder, count, manifest=None, record=None):
    if manifest:
        requested = read_csv(manifest)
        if any(Path(row["name"]).name != row["name"] for row in requested):
            raise ValueError("Source names must be files in the supplied images folder")
        ordered = [(folder / row["name"], row["sha256"]) for row in requested]
    else:
        paths = sorted(
            path for path in folder.iterdir() if path.suffix.lower() in {".jpg", ".jpeg", ".png"}
        )
        positions = np.linspace(0, len(paths) - 1, min(count, len(paths)), dtype=int)
        ordered = [(paths[index], None) for index in positions]
    if not ordered:
        raise ValueError("No source images")
    samples = []
    fingerprints = []
    for path, expected in ordered:
        content = path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if expected and digest != expected:
            raise ValueError(f"Source image changed: {path.name}")
        fingerprints.append((path.name, digest))
        with Image.open(io.BytesIO(content)) as im:
            w, h = im.size
            if min(w, h) < SIZE:
                raise ValueError(f"Source {path.name} is smaller than the native crop")
            left, top = (w - SIZE) // 2, (h - SIZE) // 2
            rgb = np.array(im.convert("RGB").crop((left, top, left + SIZE, top + SIZE)))
        pixels = np.empty((SIZE, SIZE, 4), dtype=np.uint8)
        pixels[:, :, :3] = rgb[:, :, ::-1]
        pixels[:, :, 3] = 255
        samples.append(pixels)
    if record:
        with record.open("x", newline="") as fp:
            writer = csv.writer(fp)
            writer.writerow(["name", "sha256"])
            writer.writerows(fingerprints)
    return samples


def stamp(data, identity):
    words = data.view("<u4").reshape(SIZE, SIZE)
    for i, value in enumerate((0xEADC51, identity, identity ^ MASK24, 0x461C8A)):
        words[8, 8 + i] = value | 0xFF000000


def read_csv(path):
    with path.open(newline="") as reader:
        return list(csv.DictReader(reader))


def join(folder, n):
    traces = read_csv(folder / "engine.csv")
    reference = []
    for row in read_csv(folder / "desktop.csv"):
        ns = int(row["present_ticks"]) * 10**9 // int(row["qpc_frequency"])
        reference.append((ns, int(row["source_id"])))
    times = [r[0] for r in reference]
    # Native reconstructs DXGI LastPresentTime from two very close QPC samples.
    # Require <= 100 microseconds (hundreds of times smaller than a refresh).
    submissions = {int(r["source_id"]): int(r["submit_ns"]) for r in read_csv(folder / "submissions.csv")}
    found = {}
    errors = []
    for row in traces:
        if row["source"] != "dxgi":
            continue
        observed = int(row["observed_ns"])
        near = bisect_left(times, observed)
        nearby = range(max(0, near - 1), min(len(reference), near + 1))
        idx = min(nearby, key=lambda i: abs(times[i] - observed), default=None)
        if idx is None or abs(times[idx] - observed) > 100_000:
            continue
        clock, identity = reference[idx]
        if FIRST <= identity < FIRST + n and clock >= submissions[identity] and identity not in found:
            # Other desktop updates with the same stable patch can arrive after
            # its first presentation. Always measure from that first appearance.
            found[identity] = dict(row, source_id=identity, matched_present_ns=clock)
            errors.append(abs(clock - observed))
    presented = {}
    for moment, identity in reference:
        if FIRST <= identity < FIRST + n and moment >= submissions[identity]:
            presented.setdefault(identity, moment)
    for identity, row in found.items():
        row["first_present_ns"] = presented[identity]
        row["submit_ns"] = submissions[identity]
        row["submit_to_result_ms"] = (int(row["result_ns"]) - submissions[identity]) / 1e6
        row["age_ms"] = (int(row["result_ns"]) - presented[identity]) / 1e6
        row["publish_ms"] = (int(row["result_ns"]) - int(row["after_inference_ns"])) / 1e6
        if row["age_ms"] < 0:
            raise ValueError("Cross-clock alignment failed")
    return found, presented, max(errors, default=None)


def quantiles(values):
    return {k: float(np.percentile(values, q)) for k, q in (("p50", 50), ("p95", 95), ("p99", 99))}


def benchmark(opts, binary, detector, label, samples, outfile):
    outfile.mkdir()
    n = opts.frames
    expected_gpu = label.split("-")[1] == "gpu"
    cache_root = (
        (detector.parent.parent if detector.parent.name.lower() == "models" else detector.parent)
        / "cache"
        / "tensorrt-rtx-v2"
    )
    cache_before = set(cache_root.glob("*.vlcache"))
    with TemporaryDirectory(prefix="vaporlock-latency-") as tmp:
        work = Path(tmp)
        # A separate folder per trial prevents stale trace reuse. Native binaries
        # and model can be staged outside the project tree to avoid build locks.
        argv = [
            str(binary),
            "--headless",
            "--observe-only",
            "--model",
            str(detector),
            "--provider",
            label.split("-")[0],
            "--primary-display",
            "--region",
            f"0,0,{SIZE},{SIZE}",
            "--confidence",
            str(opts.confidence),
            "--capture-fps",
            "0",
            "--inference-fps",
            "1000",
            "--no-preview",
            "--no-overlay",
            "--no-event-action",
            "--no-motion-compensation",
        ]
        if expected_gpu:
            argv.append("--gpu-capture")
        if opts.require_native_pixels:
            argv.append("--require-native-pixels")
        if label.endswith("-graph"):
            argv.append("--trt-native-graph")
        env = {**os.environ, "VAPORLOCK_BENCH_TRACE": str(work / "engine.csv")}
        engine_start = time.perf_counter()
        first_result_report = []
        engine = subprocess.Popen(
            argv,
            env=env,
            cwd=work,
            creationflags=HIDDEN,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        stop = threading.Event()
        ready = threading.Event()

        def drain():
            with engine.stdout, (work / "telemetry.jsonl").open("wb") as log:
                for line in engine.stdout:
                    log.write(line)
                    try:
                        row = json.loads(line)
                        if (
                            row.get("type") == "stats"
                            and row.get("inference_total", 0) > 0
                            and not ready.is_set()
                        ):
                            first_result_report.append(time.perf_counter())
                            ready.set()
                    except (ValueError, UnicodeError):
                        pass
                    if stop.is_set():
                        break

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        watcher = None
        screen = None
        try:
            with (work / "watcher.txt").open("wb") as watchlog:
                watcher = subprocess.Popen(
                    [str(opts.marker), str(work / "desktop.csv"), str(work / "stop"), str(SIZE)],
                    cwd=work,
                    stdout=watchlog,
                    stderr=watchlog,
                    creationflags=HIDDEN,
                )
                screen = Presenter(opts.presenter, samples, opts.foreground, opts.layered, opts.dwm_sync)
                warm = 0
                start = time.perf_counter()
                while time.perf_counter() - start < opts.startup_limit:
                    if engine.poll() is not None or watcher.poll() is not None:
                        raise RuntimeError(
                            f"Launch failed: engine {engine.poll()}, verifier {watcher.poll()}"
                        )
                    for _ in range(4):
                        warm += 1
                        screen.draw(warm % len(samples), 1 + warm % 500)
                        time.sleep(0.015)
                    if ready.is_set() and time.perf_counter() - first_result_report[0] >= opts.warmup:
                        break
                else:
                    raise RuntimeError("Engine emitted no ready telemetry")
                # Source identities and bytes are identical across all tests.
                timed_start = time.perf_counter()
                submissions = []
                period = 1_000_000_000 / opts.rate
                due = time.perf_counter_ns()
                for i in range(n):
                    if i % 32 == 0 and (engine.poll() is not None or watcher.poll() is not None):
                        raise RuntimeError("Engine or marker verifier exited during the timed interval")
                    while (delay := due - time.perf_counter_ns()) > 0:
                        time.sleep(delay / 1e9)
                    submissions.append((FIRST + i, screen.draw(i % len(samples), FIRST + i)))
                    due += period
                    # Avoid submitting a burst to make up for OS preemption.
                    due = max(due, time.perf_counter_ns())
                for i in range(28):
                    time.sleep(0.01)
                    screen.draw(i % len(samples), 600 + i)
                if engine.poll() is not None:
                    raise RuntimeError(f"Engine exited before benchmark shutdown ({engine.returncode})")
                stop.set()
                for i in range(300):
                    if engine.poll() is not None:
                        break
                    screen.draw(i % len(samples), 700 + i % 200)
                    time.sleep(0.012)
                if engine.poll() != 1:
                    raise RuntimeError(
                        f"Unexpected engine exit after telemetry disconnect ({engine.returncode})"
                    )
                with (work / "submissions.csv").open("w", newline="") as file:
                    writer = csv.writer(file)
                    writer.writerow(["source_id", "submit_ns"])
                    writer.writerows(submissions)
            (work / "stop").touch()
            if watcher.wait(timeout=5) != 0:
                raise RuntimeError("DXGI verifier failed")
        finally:
            if screen is not None:
                screen.close()
            (work / "stop").touch()
            if watcher and watcher.poll() is None:
                try:
                    watcher.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    watcher.kill()
                    watcher.wait()
            if engine.poll() is None:
                engine.kill()
                engine.wait()
            if engine.stdin:
                engine.stdin.close()
            reader.join(timeout=3)
            for item in work.iterdir():
                if item.name != "stop" and item.is_file():
                    shutil.copy2(item, outfile / item.name)
    found, presented, error = join(outfile, n)
    if len(found) < min(18, n * 0.25):
        raise RuntimeError(
            f"Insufficient verified source frames: {len(found)} matches, {len(presented)} visible, {n} submitted"
        )
    rows = list(found.values())
    with (outfile / "matched.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    statuses = []
    with (outfile / "telemetry.jsonl").open() as stream:
        for line in stream:
            try:
                status = json.loads(line)
            except ValueError:
                continue
            if status.get("type") == "stats":
                statuses.append(status)
    last_status = statuses[-1]
    graph_requested = bool(last_status.get("trt_native_graph_requested", False))
    graph_capturable = bool(last_status.get("trt_native_graph_capturable", False))
    if label.endswith("-graph") and not graph_requested:
        raise RuntimeError(f"TensorRT native graph strategy was not requested: {last_status}")
    if not label.endswith("-graph") and graph_requested:
        raise RuntimeError("Graph baseline unexpectedly requested the graph strategy")
    cache_after = set(cache_root.glob("*.vlcache"))
    info = {
        "new_local_trt_engine_caches": sorted(p.name for p in cache_after - cache_before),
        "trt_native_graph_requested": graph_requested,
        "trt_native_graph_capturable": graph_capturable,
        "engine_exit_reason": "benchmark telemetry reader disconnected after measurement",
        "engine_exit_code": engine.returncode,
        "first_stats_with_inference_s": round(first_result_report[0] - engine_start, 3),
        "warm_after_first_result_report_s": round(timed_start - first_result_report[0], 3),
        "label": label,
        "require_native_pixels": opts.require_native_pixels,
        "model_sha256": file_hash(detector),
        "binary_sha256": file_hash(binary),
        "foreground": opts.foreground,
        "dwm_sync": opts.dwm_sync,
        "publisher": "atomic-layered-window" if opts.layered else "DXGI-flip",
        "rate_requested_hz": opts.rate,
        "submitted": n,
        "visible": len(presented),
        "matched": len(found),
        "clock_match_max_us": error / 1000,
        "gpu_input_count": sum(int(r["gpu_capture"]) for r in rows),
        "results_with_detections": sum(int(r["detections"]) > 0 for r in rows),
        "source_to_result_ms": quantiles([r["age_ms"] for r in rows]),
        "submit_to_result_ms": quantiles([r["submit_to_result_ms"] for r in rows]),
        "verified_results_hz": (len(rows) - 1)
        * 1e9
        / (max(int(r["result_ns"]) for r in rows) - min(int(r["result_ns"]) for r in rows)),
        "source_hz": (len(presented) - 1) * 1e9 / (max(presented.values()) - min(presented.values())),
    }
    (outfile / "summary.json").write_text(json.dumps(info, indent=2))
    if info["gpu_input_count"] != (len(rows) if expected_gpu else 0):
        raise RuntimeError(f"Requested path not active: {info}")
    print(json.dumps(info), flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("images", "model", "dml", "trt", "marker", "presenter", "output"):
        ap.add_argument("--" + name, type=Path, required=True)
    ap.add_argument(
        "--modes",
        nargs="+",
        choices=["dml-cpu", "trt-cpu", "dml-gpu", "trt-gpu", "trt-cpu-graph", "trt-gpu-graph"],
        required=True,
    )
    ap.add_argument("--frames", type=int, default=360)
    ap.add_argument("--image-count", type=int, default=48)
    ap.add_argument(
        "--source-list",
        type=Path,
        help="Replay an earlier source_inputs.csv even if new images were collected",
    )
    ap.add_argument("--rate", type=float, default=120)
    ap.add_argument(
        "--require-native-pixels",
        action="store_true",
        help="Run strict single native-pixel input, matching the GUI setting",
    )
    ap.add_argument(
        "--dwm-sync",
        action="store_true",
        help="Wait for the compositor after each layered window publication",
    )
    ap.add_argument(
        "--layered",
        action="store_true",
        help="Present by atomically replacing a DWM layered window surface",
    )
    ap.add_argument(
        "--foreground",
        action="store_true",
        help="Temporarily focus the explicit benchmark window and enable high-rate flip presentation",
    )
    ap.add_argument("--warmup", type=float, default=6)
    ap.add_argument("--startup-limit", type=float, default=120)
    ap.add_argument("--confidence", type=float, default=0.20)
    opts = ap.parse_args()
    if not 1 < opts.frames < MASK24 - FIRST or opts.rate <= 0 or opts.image_count < 1:
        raise ValueError("Invalid frame count, rate or image count")
    for key in ("images", "model", "dml", "trt", "marker", "presenter", "output"):
        setattr(opts, key, getattr(opts, key).resolve())
    opts.output.mkdir(parents=True, exist_ok=False)
    samples = sources(opts.images, opts.image_count, opts.source_list, opts.output / "source_inputs.csv")
    with (opts.output / "frame_hashes.csv").open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["source_id", "sha256_bgra"])
        for i in range(opts.frames):
            sample = samples[i % len(samples)]
            stamp(sample, FIRST + i)
            writer.writerow([FIRST + i, hashlib.sha256(sample).hexdigest()])
    for i, label in enumerate(opts.modes):
        benchmark(
            opts,
            getattr(opts, label.split("-")[0]),
            opts.model,
            label,
            samples,
            opts.output / f"{i + 1:02d}-{label}",
        )


if __name__ == "__main__":
    main()
