"""Local wall calibration. Measures visible displacement in physical desktop pixels."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import math
import os
from statistics import median
import time

import numpy as np


class MeasurementError(ValueError):
    """No verified measurement is available for this setup."""


@dataclass(frozen=True)
class Pulse:
    axis: int
    counts: int
    pixels: float
    delay_ms: float
    frame_ms: float


PROBES = ((0, 14), (0, -14), (1, 14), (1, -14),
          (0, -22), (0, 22), (1, -22), (1, 22))


class _WallReference:
    """Independent tile correlations reject HUD and weapon motion in the center."""

    def __init__(self, frame):
        height, width = frame.shape
        size = min(128, height // 2, width // 4)
        if size < 48:
            raise MeasurementError("The practice window is too small to measure the wall.")
        self.size = size
        self.window = np.outer(np.hanning(size), np.hanning(size)).astype(np.float32)
        candidates = []
        # Most HUD/crosshair elements sit at or below the aim point. Use the
        # upper two thirds and spread samples horizontally over the wall.
        for y in np.linspace(0, max(0, height*2//3-size), 3, dtype=int):
            for x in np.linspace(0, width-size, 7, dtype=int):
                tile = frame[y:y + size, x:x + size]
                gradients = np.diff(tile.astype(np.float32), axis=1)
                quality = float(gradients.std())
                if quality >= .75 and tile.std() >= 2.5:
                    candidates.append((quality, int(x), int(y)))
        self.regions = [(x,y) for _,x,y in sorted(set(candidates), reverse=True)[:12]]
        if len(self.regions) < 3:
            raise MeasurementError("Aim at a stationary wall with visible texture on both sides.")
        self.spectrum = self._spectrum([frame[y:y+size, x:x+size] for x,y in self.regions])

    def _spectrum(self, tiles):
        tiles = np.asarray(tiles, dtype=np.float32)
        tiles = (tiles - tiles.mean(axis=(-1, -2), keepdims=True)) * self.window
        return np.fft.rfft2(tiles, axes=(-2, -1))

    def displacement(self, frame):
        n = self.size
        tiles = [frame[y:y+n, x:x+n] for x, y in self.regions]
        cross = self._spectrum(tiles) * self.spectrum.conj()
        cross /= np.maximum(np.abs(cross), 1e-8)
        correlation = np.fft.irfft2(cross, s=(n, n), axes=(-2, -1))
        offsets = []
        for surface in correlation:
            y, x = np.unravel_index(surface.argmax(), surface.shape)
            peak = surface[y, x]
            if peak < .15:
                continue
            # A three-point local peak fit gives a fractional desktop-pixel shift.
            def vertex(left, right):
                curvature = 2 * peak - left - right
                return float((right - left) / (2 * curvature)) if curvature > 1e-8 else 0.
            dx = (x if x <= n//2 else x-n) + vertex(surface[y, (x-1)%n], surface[y, (x+1)%n])
            dy = (y if y <= n//2 else y-n) + vertex(surface[(y-1)%n, x], surface[(y+1)%n, x])
            if max(abs(dx), abs(dy)) < n * .4:
                offsets.append((dx, dy))
        if len(offsets) >= 3:
            offsets = np.array(offsets)
            center = np.median(offsets, axis=0)
            consistent = offsets[np.linalg.norm(offsets - center, axis=1) <= 2.5]
            if len(consistent) >= max(3, len(tiles)//2+1):
                return np.median(consistent, axis=0)
        raise MeasurementError("The wall did not move consistently. Hold a textured, stationary scene.")


def analyze_pulse(axis, counts, sent, times, frames, check=None):
    """Estimate one signed displacement near response onset, before idle sway dominates."""
    times = np.asarray(times, dtype=float)
    if (len(frames) != len(times) or len(times) < 6 or not np.isfinite(times).all()
            or (np.diff(times) <= 0).any() or not (times[0] < sent < times[-1])):
        raise MeasurementError("Too few usable frames to measure camera response.")
    pre = np.flatnonzero(times <= sent)
    if len(pre) < 2:
        raise MeasurementError("Missing stationary baseline.")
    ref = _WallReference(frames[pre[-1]])
    offsets = []
    for frame in frames:
        if check is not None:
            check()
        offsets.append(ref.displacement(frame))
    moves = np.array(offsets)
    base = np.median(moves[pre], axis=0)
    sweep = np.linalg.norm(moves[pre] - base, axis=1).max()
    if sweep > 2.0:
        raise MeasurementError("The view was already moving before the calibration pulse.")
    moves -= base
    # Background moves opposite to the in-game camera. Signed scales preserve inverted-axis evidence.
    post = np.flatnonzero(times > sent)
    threshold = max(1.55, 2*sweep + .5)
    onset = next((int(i) for i in post[:-1] if abs(moves[i, axis]) >= threshold
                  and moves[i, axis] * moves[i+1, axis] > 0 and abs(moves[i+1, axis]) >= threshold), None)
    if onset is None:
        raise MeasurementError("No repeatable camera response was visible. Check the optic and wall texture.")
    early = (times >= times[onset]) & (times <= times[onset] + .035)
    delta = np.median(moves[early], axis=0)
    if abs(delta[1-axis]) > max(2.5, .2 * abs(delta[axis])):
        raise MeasurementError("The camera moved on the other axis. Hold the mouse still and retry.")
    pixels = -float(delta[axis])
    if abs(pixels) < 2 or abs(pixels) > ref.size * .36:
        raise MeasurementError("The motion is outside the reliable measurement range for this optic.")
    return Pulse(axis, counts, pixels, float(times[onset]-sent)*1000, float(np.median(np.diff(times)))*1000)


def fit_measurements(pulses):
    """Fit scale on the smaller bidirectional probes, validate separately at another amplitude."""
    if sorted((p.axis, p.counts) for p in pulses) != sorted(PROBES):
        raise MeasurementError("Both directions and both probe sizes must be measured for each axis.")
    result = {}
    errors = []
    for axis, key in enumerate(("x", "y")):
        train = [p.pixels / p.counts for p in pulses if p.axis == axis and abs(p.counts) == 14]
        scale = median(train)
        if not math.isfinite(scale) or train[0] * train[1] <= 0:
            raise MeasurementError(f"The {key.upper()} axis moved in inconsistent directions.")
        if max(train) - min(train) > .15 * abs(scale):
            raise MeasurementError(f"The {key.upper()} axis responds differently in opposite directions.")
        for p in pulses:
            if p.axis == axis and abs(p.counts) == 22:
                error = abs(p.pixels-scale*p.counts)
                if not math.isfinite(error) or error > max(1.25, .1*abs(scale*p.counts)):
                    raise MeasurementError(f"The independent {key.upper()} movement did not verify the fitted sensitivity.")
                errors.append(error)
        result["input_units_per_pixel_"+key] = 1 / abs(scale)
        result["inverted_"+key] = scale < 0
    delays = [p.delay_ms for p in pulses]
    result.update(type="relative-mouse", delay_ms=float(median(delays)), delay_p95_ms=float(np.percentile(delays, 95)),
                  frame_ms=median(p.frame_ms for p in pulses), heldout_max_error_px=max(errors),
                  samples=len(pulses), heldout_samples=len(errors))
    return result


class _MouseInput(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _MousePacket(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("mouse", _MouseInput)]


class _PracticeWindow:
    quick_release = 0

    def __init__(self, hwnd, pid):
        self.user = u = ctypes.WinDLL("user32", use_last_error=True)
        self.hwnd, self.pid = hwnd, pid
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.SetThreadDpiAwarenessContext.argtypes = [wintypes.HANDLE]
        u.SetThreadDpiAwarenessContext.restype = wintypes.HANDLE
        u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_MousePacket), ctypes.c_int]
        u.SendInput.restype = wintypes.UINT

    def focused(self, cancel):
        if cancel.is_set():
            raise MeasurementError("Calibration cancelled.")
        owner = wintypes.DWORD()
        self.user.GetWindowThreadProcessId(self.hwnd, ctypes.byref(owner))
        if not owner.value or owner.value != self.pid or owner.value == os.getpid():
            raise MeasurementError("The selected practice window is no longer available.")
        if (self.user.GetAsyncKeyState(0x1B) & 0x8000
                or self.quick_release and self.user.GetAsyncKeyState(self.quick_release) & 0x8000):
            raise MeasurementError("Calibration cancelled by the pause control.")
        return self.user.GetForegroundWindow() == self.hwnd

    def check(self, cancel, *, waiting=False):
        focused = self.focused(cancel)
        held = bool(self.user.GetAsyncKeyState(2) & 0x8000)
        firing = bool(self.user.GetAsyncKeyState(1) & 0x8000)
        if waiting:
            return focused and held and not firing
        if not focused or not held or firing:
            raise MeasurementError("The window lost focus or right mouse was released or left mouse pressed.")
        return True

    def patch(self):
        u = self.user
        previous = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        if not previous:
            raise MeasurementError("Could not read the physical size of the practice window.")
        try:
            origin, client = wintypes.POINT(), wintypes.RECT()
            if not u.GetClientRect(self.hwnd, ctypes.byref(client)) or not u.ClientToScreen(self.hwnd, ctypes.byref(origin)):
                raise MeasurementError("The practice window's capture area is unavailable.")
            crop = getattr(self, 'desktop_crop', None)
            if crop is not None and not crop_inside_client(crop, origin.x, origin.y, client.right, client.bottom):
                raise MeasurementError("The profile's desktop capture area extends outside the practice window. "
                                       "Choose the correct display or use selected-window capture.")
            width, height = min(900, client.right), min(432, client.bottom//2)
            if width < 192 or height < 128:
                raise MeasurementError("Enlarge the practice window before calibration.")
            # Take scenery above screen center, away from reticle, hands and most HUD elements.
            left = origin.x + (client.right-width)//2
            top = origin.y + client.bottom//2 - 2*height//3
            vx, vy, vw, vh = (u.GetSystemMetrics(i) for i in (76, 77, 78, 79))
            if left < vx or top < vy or left+width > vx+vw or top+height > vy+vh:
                raise MeasurementError("Move the complete practice view onto a display.")
            return left, top, width, height
        finally:
            u.SetThreadDpiAwarenessContext(previous)

    def frame(self, patch):
        from crosshair_reference import capture_desktop_pixels
        from PySide6.QtGui import QImage
        image = capture_desktop_pixels(*patch).convertToFormat(QImage.Format.Format_Grayscale8)
        return np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
            image.height(), image.bytesPerLine())[:, :image.width()].copy()

    def move(self, axis, counts, cancel):
        self.check(cancel)
        packet = _MousePacket(0, _MouseInput(counts if axis == 0 else 0,
                                            counts if axis == 1 else 0, 0, 1, 0, 0))
        stamp = time.perf_counter()
        if self.user.SendInput(1, ctypes.byref(packet), ctypes.sizeof(packet)) != 1:
            raise MeasurementError("Windows did not accept the standard relative mouse movement.")
        return stamp


def _collect(window, patch, seconds, cancel):
    times, frames = [], []
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        window.check(cancel)
        frame = window.frame(patch)
        times.append(time.perf_counter())
        frames.append(frame)
        cancel.wait(.005)
    return times, frames


def fit_stick_measurements(sample_times, stick, pairs):
    """Fit a local stick-speed curve and response lag, checking a separate sequence."""
    times = np.asarray(sample_times, dtype=float)
    values = np.asarray(stick, dtype=float)
    rows = np.asarray(pairs, dtype=float)  # [interval midpoint, visible X speed, visible Y speed]
    if (len(times) < 80 or values.shape != (len(times), 2) or np.any(np.diff(times)<=0)
            or rows.ndim != 2 or rows.shape[1] != 3 or len(rows) < 60
            or not all(np.isfinite(a).all() for a in (times, values, rows))):
        raise MeasurementError("Not enough verified stick and wall samples.")
    split = times[0] + (times[-1]-times[0])*.6
    boundary_gap = .25
    train = rows[:,0] < split-boundary_gap
    holdout = rows[:,0] > split+boundary_gap
    # Each block needs neutral and moving observations to distinguish dead zone
    # from low sensitivity, including repeatable motion in both directions.
    best = None
    for lag in np.arange(0, .181, .01):
        aligned = np.column_stack([np.interp(rows[:,0]-lag, times, values[:,a]) for a in (0,1)])
        masks = [np.abs(aligned[:,1-a]) < .14 for a in (0,1)]
        if any(not _stick_coverage(aligned[:,a], group & masks[a])
               for a in (0,1) for group in (train, holdout)):
            continue
        for deadzone in np.arange(0, .41, .025):
            magnitude = np.maximum(0., (np.abs(aligned)-deadzone)/(1-deadzone))
            for exponent in (1., 1.5, 2.):
                drive = np.sign(aligned) * magnitude**exponent
                rates, scores = [], []
                for axis in (0,1):
                    group = train & masks[axis] & (np.abs(drive[:,axis]) > .04)
                    if group.sum() < 8:
                        break
                    # Median regression through the origin handles duplicate compositor frames.
                    rate = float(np.median(rows[group,axis+1]/drive[group,axis]))
                    if not math.isfinite(rate) or abs(rate) < 20:
                        break
                    group = train & masks[axis] & (np.abs(aligned[:,axis]) >= .07)
                    actual, predicted = rows[group,axis+1], drive[group,axis]*rate
                    norm = max(8., float(np.percentile(np.abs(actual), 80)))
                    scores.append(float(np.mean(np.minimum(np.abs(actual-predicted)/norm, 2.))))
                    rates.append(rate)
                if len(rates) == 2 and (best is None or sum(scores) < best[0]):
                    best = sum(scores), deadzone, exponent, lag, rates, masks, aligned
    if best is None:
        raise MeasurementError("Repeat two sweeps on each axis, including small and large deflections in both directions.")
    _, deadzone, exponent, lag, rates, masks, aligned = best
    errors = []
    for axis in (0,1):
        group = holdout & masks[axis] & (np.abs(aligned[:,axis]) >= .07)
        command = aligned[group,axis]
        speed = rows[group,axis+1]
        estimate = rates[axis] * np.sign(command) * (np.maximum(0.,np.abs(command)-deadzone)/(1-deadzone))**exponent
        norm = max(8.,float(np.percentile(np.abs(speed),80)))
        errors.append(float(np.percentile(np.abs(speed-estimate),75))/norm)
    if max(errors) > .23:
        raise MeasurementError("The independent stick sweeps did not verify the turn-speed curve.")
    return dict(type="physical-stick", controller_output_deadzone=round(float(deadzone),3),
                turn_rate_x=abs(rates[0]), turn_rate_y=abs(rates[1]), inverted_x=rates[0]<0,
                inverted_y=rates[1]<0, stick_curve_exponent=exponent, delay_ms=round(lag*1000),
                frame_ms=float(np.median(np.diff(times)))*1000, heldout_relative_error=max(errors),
                samples=len(rows), heldout_samples=int(holdout.sum()))


def _stick_coverage(axis, mask):
    levels = np.abs(axis[mask])
    return (len(levels) >= 14 and (levels<.08).sum() >= 3 and ((levels>=.08)&(levels<.35)).sum() >= 3
            and (axis[mask]>.45).sum() >= 3 and (axis[mask]<-.45).sum() >= 3)


def _measure_stick(settings, window, cancel, progress):
    from tuning_tools import ControllerReader
    reader = ControllerReader()
    if reader.get_state is None:
        raise MeasurementError("XInput is unavailable for the physical Xbox One stick test.")
    side = settings.virtual_controller_stick
    if side not in ("left", "right"):
        raise MeasurementError("Choose the stick used to turn the practice camera.")
    prompt = (f"Hold the left trigger. Slowly sweep the {side} stick left/right, then up/down, "
              "from neutral to just beyond half travel. Repeat the same sequence at the chime.")
    progress(prompt)
    deadline = time.perf_counter() + 20.
    while time.perf_counter() < deadline:
        if window.focused(cancel):
            available = reader.sample()
            ready = [n for n,p in available.items() if p.left_trigger >= 30 and p.right_trigger < 30
                     and settings.controller_slot in (0,n)]
            if len(ready) == 1:
                slot = ready[0]
                break
            if len(ready)>1:
                raise MeasurementError("Several controllers are active. Choose a specific controller slot.")
        cancel.wait(.025)
    else:
        raise MeasurementError("The selected window and controller did not become ready with the left trigger held.")
    times, stick, pairs = [], [], []
    patch = window.patch()
    reference, reference_time = None, 0
    started = time.perf_counter()
    reminder = False
    while time.perf_counter()-started < 18:
        if not window.focused(cancel):
            raise MeasurementError("The selected practice window lost focus.")
        pad = reader.sample().get(slot)
        if pad is None or pad.left_trigger<30 or pad.right_trigger>=30:
            raise MeasurementError("The controller disconnected or the practice trigger hold ended.")
        if window.patch()!=patch:
            raise MeasurementError("The practice window moved or resized during calibration.")
        stick_time = time.perf_counter()
        stick.append([getattr(pad, k)/32768. for k in (("lx","ly") if side=="left" else ("rx","ry"))])
        times.append(stick_time)
        frame = window.frame(patch)
        now = time.perf_counter()
        if now-reference_time >= .045:
            if reference is not None and now-reference_time <= .12:
                try:
                    motion = reference.displacement(frame)
                except MeasurementError:
                    motion = None
                if motion is not None:
                    dt = now - reference_time
                    pairs.append([(now+reference_time)/2, -motion[0]/dt, motion[1]/dt])
            try:
                reference = _WallReference(frame)
            except MeasurementError:
                reference = None
            reference_time = now
        if not reminder and now-started >= 18*.6:
            progress("Keep holding the trigger and repeat the horizontal and vertical sweeps for verification.")
            import winsound
            try:
                winsound.PlaySound("SystemAsterisk", winsound.SND_ALIAS | winsound.SND_ASYNC)
            except RuntimeError:
                pass  # Users can repeat the sequence continuously when audio is muted.
            reminder = True
        cancel.wait(.008)
    if cancel.is_set():
        raise MeasurementError("Calibration cancelled.")
    return dict(fit_stick_measurements(times, stick, pairs), calibration_patch=patch)


def crop_inside_client(crop, left, top, width, height):
    x, y, w, h = crop
    return left <= x and top <= y and x+w <= left+width and y+h <= top+height


def practice_window(settings, hwnd, pid):
    window = _PracticeWindow(hwnd, pid)
    from auto_tune_trial import _QUICK_KEYS
    window.quick_release = _QUICK_KEYS.get(settings.quick_release_key, 0)
    if settings.capture_source == 'desktop':
        from batch4_geometry import enumerate_displays, region_pixels
        display = next((d for d in enumerate_displays() if d.index == settings.monitor), None)
        if display is None:
            raise MeasurementError("The profile's capture display is unavailable.")
        x, y, w, h = region_pixels(display, settings.region_x, settings.region_y,
                                   settings.region_width, settings.region_height)
        window.desktop_crop = (x+display.left, y+display.top, w, h)
    return window


def run_measurement(settings, hwnd, pid, cancel, progress):
    """Called on a worker AFTER the UI countdown. All eight probes require the physical hold."""
    if settings.output_transport not in ("mouse", "virtual-xbox"):
        raise MeasurementError("This output transport has no verified camera-response calibration.")
    if settings.capture_source not in ("window", "desktop"):
        raise MeasurementError("Wall calibration requires a local practice window or desktop display.")
    if os.name != "nt" or type(hwnd) is not int or type(pid) is not int or hwnd <= 0 or pid <= 0:
        raise MeasurementError("Choose a running local Windows practice window for calibration.")
    window = practice_window(settings, hwnd, pid)
    if settings.output_transport == "virtual-xbox":
        return _measure_stick(settings, window, cancel, progress)
    progress("In the selected practice window, face a textured wall. Hold right mouse and keep the view still.")
    deadline = time.perf_counter() + 20
    while not window.check(cancel, waiting=True):
        if time.perf_counter() >= deadline:
            raise MeasurementError("The selected window was not focused with right mouse held.")
        cancel.wait(.025)
    patch = window.patch()
    pulses = []
    for index, (axis, counts) in enumerate(PROBES):
        window.check(cancel)
        if window.patch() != patch:
            raise MeasurementError("The practice window moved or resized during calibration.")
        progress(f"Measuring camera movement {index+1} of {len(PROBES)}. Release right mouse to stop.")
        before_t, before = _collect(window, patch, .12, cancel)
        if len(before) < 2:
            raise MeasurementError("The wall preview is too slow for accurate calibration.")
        ref = _WallReference(before[-1])
        if np.linalg.norm(ref.displacement(before[0])) > 2:
            raise MeasurementError("The scene is moving. Hold still on a textured wall.")
        stamp = window.move(axis, counts, cancel)
        after_t, after = _collect(window, patch, .24, cancel)
        window.check(cancel)
        pulses.append(analyze_pulse(axis, counts, stamp, before_t+after_t, before+after,
                                    check=lambda: window.check(cancel)))
    window.check(cancel)
    return dict(fit_measurements(pulses), calibration_patch=patch)
