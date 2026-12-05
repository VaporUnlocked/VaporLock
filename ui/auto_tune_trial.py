"""Verify a candidate against fresh observations of one stationary practice dummy."""

import ctypes
from ctypes import wintypes
import json
import math
import os
from pathlib import Path
from queue import Empty, Queue
from statistics import median
import subprocess
import threading
import time


def _result(reason):
    return dict(verified=False, reason=reason, initial_error_px=None, final_error_px=None,
                settle_ms=None, observed_frames=0, accepted_writes=0)


def score_trial(samples, end):
    """Score raw observed anchor errors, timed from the engine's first eligible observation."""
    result = _result("The engine did not complete the practice check.")
    if end.get("completed") is not True:
        result["reason"] = str(end.get("reason") or result["reason"])
        return result
    writes, failures = end.get("writes"), end.get("failures")
    if type(writes) is not int or writes < 1 or type(failures) is not int or failures != 0:
        result["reason"] = "The trial requires a successful movement with no rejected writes."
        return result
    result["accepted_writes"] = writes
    last_age = end.get("last_age_ms")
    if type(last_age) not in (int, float) or not 0 <= last_age <= 150:
        result["reason"] = "The trial ended without a fresh observation of the dummy."
        return result
    if len(samples) < 5:
        result["reason"] = "Too few fresh observations to verify the dummy."
        return result
    initial = samples[0].get("initial_error")
    if type(initial) not in (int, float) or not 12 <= initial <= 150:
        result["reason"] = "Start 12 to 150 pixels beside a stationary dummy."
        return result
    track = samples[0].get("track")
    previous_frame, previous_ms = -1, -1.
    points = []
    for row in samples:
        frame, stamp, error = row.get("frame"), row.get("ms"), row.get("error")
        if (type(track) is not int or track <= 0 or row.get("track") != track
                or row.get("initial_error") != initial or type(frame) is not int or frame <= previous_frame
                or type(stamp) not in (float, int) or not math.isfinite(stamp) or stamp < 0 or stamp <= previous_ms
                or type(error) not in (int, float) or not 0 <= error <= 150):
            result["reason"] = "Target identity, time, or measured positions were inconsistent."
            return result
        previous_frame, previous_ms = frame, stamp
        points.append((stamp, error))
    result.update(initial_error_px=initial, observed_frames=len(points))
    recent = [p for p in points if p[0] >= previous_ms - 500]
    result["final_error_px"] = median(p[1] for p in recent)
    tolerance = max(3., min(6., initial * .30))
    stable_start = None
    for index, (stamp, error) in enumerate(points):
        if error > tolerance:
            stable_start = None
        elif stable_start is None or (index and stamp - points[index-1][0] > 150):
            stable_start = stamp
    if len(recent) < 4 or stable_start is None or previous_ms - stable_start < 400:
        result["reason"] = "The observed aim point did not stay within the settling tolerance for 400 ms."
        return result
    result.update(verified=True, settle_ms=round(stable_start, 1),
                  reason="The engine reported accepted movement and fresh observations settled on one tracked dummy.")
    return result


_QUICK_KEYS = {"mouse5": 0x06, "mouse4": 0x05, "middle": 0x04, "shift": 0x10,
               "control": 0x11, "space": 0x20, "none": 0}


class _PracticeInput:
    def __init__(self, hwnd, pid, quick_key):
        self.hwnd, self.pid = hwnd, pid
        self.quick = _QUICK_KEYS[quick_key]
        self.user = ctypes.WinDLL("user32")
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.user.GetAsyncKeyState.argtypes = (ctypes.c_int,)
        self.user.GetAsyncKeyState.restype = ctypes.c_short

    def down(self, key):
        return bool(key and self.user.GetAsyncKeyState(key) & 0x8000)

    def focused(self):
        current = wintypes.DWORD()
        return (self.user.GetForegroundWindow() == self.hwnd
                and self.user.GetWindowThreadProcessId(self.hwnd, ctypes.byref(current))
                and current.value == self.pid)

    def stopped(self):
        return self.down(0x1B) or self.down(self.quick) or self.down(0x01)


def _guard_available(executable, env, cancel):
    with subprocess.Popen([str(executable), "--headless", "--capabilities"], env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as probe:
        try:
            deadline = time.monotonic() + 8
            while not cancel.is_set() and time.monotonic() < deadline:
                try:
                    raw, _ = probe.communicate(timeout=.1)
                except subprocess.TimeoutExpired:
                    continue
                if probe.returncode:
                    return False
                for line in raw.splitlines():
                    try:
                        row = json.loads(line)
                    except (UnicodeError, ValueError):
                        continue
                    if (isinstance(row, dict) and row.get("type") == "capabilities"
                            and row.get("auto_tune_trial") == 1):
                        return True
                return False
            return False
        finally:
            if probe.poll() is None:
                probe.kill()
            probe.communicate()


def _launch_error(settings, hwnd, pid, args):
    def option(key):
        if args.count(key) != 1 or args.index(key) + 1 >= len(args):
            return None
        return args[args.index(key) + 1]

    needed = {"--headless", "--movement", "--no-preview", "--overlay-metadata",
              "--no-event-action", "--no-motion-compensation", "--no-dataset"}
    forbidden = {"--auto-tune-trial", "--video-device", "--video-file", "--inspect-model", "--observe-only",
                 "--dataset", "--preview", "--event-action", "--motion-compensation", "--mouse-host-pipe",
                 "--mouse-host-pid", "--mouse-host-token", "--controller-host-pipe", "--cloud-pipe"}
    if (not hwnd or not pid or not needed.issubset(args) or forbidden.intersection(args)
            or option("--output-transport") != "mouse" or option("--activation-key") != "right"
            or option("--activation-mode") != "hold" or option("--activation-source") not in ("keyboard","either")
            or not str(option("--model") or "").lower().endswith(".onnx")
            or option("--quick-release-key") not in _QUICK_KEYS):
        return "Practice verification needs a local ONNX model, relative mouse, and held right mouse."
    window = option("--capture-window")
    if ((settings.capture_source == "window" and window == f"{hwnd}:{pid}") or
            (settings.capture_source == "desktop" and "--capture-window" not in args)):
        return ""
    return "The selected practice window and the profile capture source do not match."


def run_trial(settings, hwnd, pid, cancel, progress, *, executable, arguments, environment):
    """Run only the installed guard-capable engine; cancellation never sends a button event."""
    args = list(arguments)
    reason = _launch_error(settings, hwnd, pid, args)
    if reason:
        return _result(reason)
    executable = Path(executable)
    if os.name != "nt" or not executable.is_file():
        return _result("Practice verification needs the local Windows engine.")
    env = ({key: environment.value(key) for key in environment.keys()}
           if hasattr(environment, "value") else environment)
    try:
        if cancel.is_set() or not _guard_available(executable, env, cancel):
            return _result("Cancelled." if cancel.is_set() else
                           "The selected engine does not support guarded practice verification. Update the engine.")
        keys = _PracticeInput(hwnd, pid, args[args.index("--quick-release-key")+1])
        progress("Release right mouse, aim 12–150 pixels beside one stationary dummy, then hold right mouse.")
        deadline = time.monotonic() + 60
        released, held_since = False, None
        while True:
            if cancel.is_set() or keys.stopped():
                return _result("Practice verification was cancelled.")
            if time.monotonic() >= deadline:
                return _result("No held aim was detected in the selected practice window.")
            right = keys.down(0x02)
            if not right:
                released = True
            if released and right and keys.focused():
                if held_since is None:
                    held_since = time.monotonic()
                if time.monotonic() - held_since >= .15:
                    break
            else:
                held_since = None
            cancel.wait(.015)
        progress("Keep holding right mouse. Checking the stationary dummy…")
        args.extend(("--auto-tune-trial", f"{hwnd}:{pid}:{os.getpid()}"))
        with subprocess.Popen([str(executable), *args], cwd=executable.parent, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            messages = Queue()
            def read_output():
                try:
                    for line in process.stdout:
                        try:
                            row = json.loads(line)
                        except (UnicodeError, ValueError):
                            continue
                        if isinstance(row, dict) and row.get("type") in ("trial-sample", "trial-end", "error", "output-error"):
                            messages.put(row)
                finally:
                    messages.put(None)

            reader = threading.Thread(target=read_output, daemon=True)
            reader.start()
            samples = []
            deadline = time.monotonic() + 45
            try:
                while time.monotonic() < deadline:
                    if cancel.is_set() or not keys.focused() or not keys.down(0x02) or keys.stopped():
                        return _result("The practice window, held aim button, or pause control changed.")
                    try:
                        row = messages.get(timeout=.012)
                    except Empty:
                        continue
                    if row is None:
                        return _result("The engine stopped before completing the practice trial.")
                    if row["type"] == "trial-end":
                        return score_trial(samples, row)
                    if row["type"] == "trial-sample":
                        samples.append(row)
                    else:
                        return _result(row.get("message") or "The practice engine reported an error.")
                return _result("The engine timed out during practice verification.")
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                reader.join()
    except (OSError, ValueError) as exc:
        return _result(f"Could not run practice verification. {exc}")
