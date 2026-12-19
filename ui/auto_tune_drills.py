"""Compare output settings against deterministic, in-memory native practice drills."""
from __future__ import annotations

import math
from pathlib import Path
import secrets
import subprocess
import time
import json
from dataclasses import asdict, is_dataclass

from exclusion_zones import zones_wire
from model_discovery import uses_saved_model_confidence, valid_model_confidence

# Only the fields consumed by the detector-independent drill path are serialized.
# Personal credentials, folder names and hotkeys never enter the child process.
DRILL_FIELDS = (
    "region_width region_height confidence match_iou smoothing box_smoothing anchor_smoothing "
    "anchor_settle_radius predict_lost prediction_lead_ms prediction_limit_ms prediction_max_speed "
    "prediction_max_acceleration prediction_max_distance prediction_noise_floor track_retention_ms "
    "strategy acquisition_radius near_radius snap_radius retention_radius fov_shape switching "
    "lock_persistence_ms lost_target_timeout_ms minimum_track_age snap_bypasses_confirmation "
    "near_candidate_wait_ms anchor_mode anchor_x anchor_y watchlist occlusion_handling "
    "occlusion_grace_ms occlusion_reacquire_radius class_filter class_policies exclusion_zones "
    "acquire_confidence retain_confidence assistance_x assistance_y gain max_step deadzone "
    "movement_smoothing output_rate output_max_observation_age_ms input_units_per_pixel_x "
    "input_units_per_pixel_y max_speed invert_x invert_y response_curve aim_reference "
    "aim_reference_x aim_reference_y controller_output_deadzone virtual_controller_strength"
).split()


def _bounded(value, low, high, name):
    if type(value) not in (float, int) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"The {name} measurement is outside the supported range.")
    return value


def _environment(settings, readings):
    stick = readings.get("type") == "physical-stick"
    if stick:
        units_x = units_y = 1.
        rate_x = _bounded(readings.get("turn_rate_x"), .001, 1000000., "horizontal turn speed")
        rate_y = _bounded(readings.get("turn_rate_y"), .001, 1000000., "vertical turn speed")
        if readings.get("inverted_x"):
            rate_x = -rate_x
        if readings.get("inverted_y"):
            rate_y = -rate_y
        deadzone = _bounded(readings.get("controller_output_deadzone"), 0., .5, "stick dead zone")
        exponent = _bounded(readings.get("stick_curve_exponent"), 1., 3., "stick curve")
    else:
        units_x = _bounded(readings.get("input_units_per_pixel_x"), .001, 1000, "horizontal scale")
        units_y = _bounded(readings.get("input_units_per_pixel_y"), .001, 1000, "vertical scale")
        # A signed physical response belongs to the camera model only. The
        # engine's profile scales are magnitudes, with independent invert flags.
        if readings.get("inverted_x"):
            units_x = -units_x
        if readings.get("inverted_y"):
            units_y = -units_y
        rate_x = rate_y = deadzone = 0.
        exponent = 1.
    delay = _bounded(readings.get("delay_ms"), 0, 1000, "visible camera delay")
    slow_delay = _bounded(readings.get("delay_p95_ms", delay), delay, 1000, "slow camera delay")
    frame = _bounded(readings.get("capture_interval_ms", readings.get("frame_ms")), 1, 500, "frame interval")
    # Without native timings the wall sampler does not measure inference. Exercise an
    # explicitly modeled range and disclose it with the result.
    inference = _bounded(readings.get("inference_ms", min(12., frame * .5)), 0, 500, "inference delay")
    return (units_x, units_y, delay, slow_delay, frame, inference, settings["acquisition_radius"],
            int(stick), rate_x, rate_y, deadzone, exponent)


def _wire(config):
    lines = []
    for field in DRILL_FIELDS:
        value = config[field]
        if field == "class_policies":
            from tuning_tools import policies_wire
            value = policies_wire(value)
        elif field == "exclusion_zones":
            value = zones_wire(value)
        elif type(value) is bool:
            value = int(value)
        value = str(value)
        if any(c in value for c in "\r\n\t"):
            raise ValueError(f"Invalid characters in {field}.")
        lines.append(f"{field}\t{value}\n")
    return "".join(lines) + "score\n"


def _frame_geometry(settings, measurement):
    if "capture_width" not in measurement and "capture_height" not in measurement:
        return settings
    width, height = measurement.get("capture_width"), measurement.get("capture_height")
    if any(type(v) is not int or not 1 <= v <= 1000000 for v in (width,height)):
        raise ValueError("The active capture frame dimensions are unavailable.")
    # Full-frame sources can ignore the persisted crop. These overrides are
    # local to scoring and never become profile edits.
    return settings | {"region_width":width,"region_height":height}


def _evaluate(executable, environment, variants, seed, repeats, cancel):
    if cancel.is_set():
        raise InterruptedError("Auto-Tune was cancelled.")
    params = " ".join(map(str, (*environment[:7], seed, repeats, *environment[7:]))) + "\n"
    payload = (params + "".join(_wire(v) for v in variants)).encode("utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen([str(executable), "--headless", "--auto-tune-drills"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=flags, cwd=executable.parent)
    try:
        deadline = time.monotonic() + 60
        while True:
            if cancel.is_set():
                raise InterruptedError("Auto-Tune was cancelled.")
            if time.monotonic() >= deadline:
                raise RuntimeError("Timed out running the native profile drills.")
            try:
                output, _ = proc.communicate(payload, timeout=.15)
                break
            except subprocess.TimeoutExpired:
                # communicate() retains in-flight I/O after timeout.
                payload = None
        if proc.returncode:
            raise RuntimeError("The native engine could not run profile drills. Use a matching Control Desk and engine build.")
        scores = [json.loads(row) for row in output.splitlines() if row.strip()]
        if len(scores) != len(variants) or any(
                s.get("version") != 1 or s.get("episodes") != repeats * 5 or
                any(not isinstance(v,(int,float)) or not math.isfinite(v) for v in s.values())
                for s in scores):
            raise RuntimeError("The native engine returned incomplete profile drill results.")
        return scores
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def _rank(s):
    # Gate missing/unrecovered targets before speed. Centering an unrelated dummy,
    # oscillation and post-acquisition error all count against the profile.
    cost = (s["settle_ms"] + s["recovery_ms"] + 12*s["rms_error_px"] +
            15*s["overshoot_px"] + 8000*s["wrong_fraction"] + 1400*(1-s["coverage"]))
    return s["missed"] + s["unrecovered"], cost


def _non_regressing(new, old):
    return (new["missed"] <= old["missed"] and new["unrecovered"] <= old["unrecovered"]
            and new["wrong_fraction"] <= old["wrong_fraction"] + .002
            and new["coverage"] >= old["coverage"] - .02
            and new["overshoot_px"] <= old["overshoot_px"] + 2.0
            and new["rms_error_px"] <= 1.15 * old["rms_error_px"] + 1.
            and new["settle_ms"] <= 1.10 * old["settle_ms"] + 15.)


def _distinct(base, changes):
    seen = set()
    variants = []
    for values in ({}, *changes):
        config = base | values
        key = tuple(str(config[field]) for field in DRILL_FIELDS)
        if key not in seen:
            variants.append(config)
            seen.add(key)
    return variants


def tune_profile(settings, measurement, cancel, progress):
    """Return holdout scores from the native tracker/selector/scheduler with a simulated camera.

    The live wall calibration and prediction model are external to the drills. A
    successful holdout is evidence for these stimuli, never live game verification.
    """
    current = asdict(settings) if is_dataclass(settings) else dict(settings)
    if current.get("response_curve") == "abcurves":
        raise ValueError("Auto-Tune does not score ABCurves trajectories. Choose Linear or Quadratic to run it; this profile is unchanged.")
    if uses_saved_model_confidence(current.get('model_path', ''), current.get('use_model_confidence')):
        cutoff = measurement.get('confidence_threshold')
        if not valid_model_confidence(cutoff):
            raise ValueError('The native engine did not confirm the saved .vl confidence.')
        current['confidence'] = cutoff
    stick = measurement.get("type") == "physical-stick"
    if current["output_transport"] != ("virtual-xbox" if stick else "mouse"):
        raise ValueError("The camera calibration does not match the selected output.")
    for axis in ("x","y"):
        observed = measurement.get(f"inverted_{axis}")
        if observed is not None and (type(observed) is not bool or observed != current[f"invert_{axis}"]):
            raise ValueError(f"The measured {axis.upper()} camera direction conflicts with this profile's Invert setting. "
                             "Review that axis and run Auto-Tune again.")
    if current.get("crosshair_enabled"):
        raise ValueError("The dynamic crosshair reference needs a measured reference for each frame. These drills use the fixed aim reference.")
    current = _frame_geometry(current, measurement)
    env = _environment(current, measurement)
    executable = Path(measurement["drill_executable"])
    if not executable.is_file():
        raise ValueError("The native engine for profile drills is unavailable.")
    x, y = abs(env[0]), abs(env[1])
    delay, slow_delay, frame, inference, grab = env[2:7]
    # Training and verification use independent, per-run seeds. Both profiles see
    # precisely the same scene and timing for every comparison.
    seed = secrets.randbelow(1 << 29)
    holdout = seed ^ 0x53A6D47
    clock = max(frame, slow_delay + inference)
    room = min(current["region_width"],current["region_height"]) * .42
    reach = max(8., min(room,grab))
    grip_rates = sorted({max(1, min(1000, round(1000/(clock * scale)))) for scale in (.68, 1., 1.45, 1.9)})
    measured = ({"controller_output_deadzone":env[10]} if stick else
                {"input_units_per_pixel_x": x, "input_units_per_pixel_y": y})
    budget = {"max_step": max(1,min(1000000,math.ceil(reach * max(x,y)))),
              "max_speed": min(1000000., max(1.,reach * max(x,y) / .035))}
    progress("Comparing response times on stationary, moving and crossing dummies…")
    options = [measured]
    if stick:
        # Deflection controls angular velocity. Do not fit count scales, step limits
        # or mouse rate presets to a controller velocity response.
        for strength in (.35,.65,1.,1.4):
            for gain in (.10,.20,.35):
                options.append(measured | {"virtual_controller_strength":strength,"gain":gain})
    else:
        options.append(measured | budget)
        for rate in grip_rates:
            for gain in (.22,.45,.7):
                options.append(measured | budget | {"gain":gain,"output_rate":rate,"movement_smoothing":0.})
    def choose(options, base):
        variants = _distinct(base, options)
        scores = _evaluate(executable,env,variants,seed,10,cancel)
        permitted = [i for i,s in enumerate(scores) if _non_regressing(s,scores[0])]
        index = min(permitted,key=lambda i:_rank(scores[i]))
        return variants[index]

    # Include settle controls here so a baseline with a deadzone wider than
    # the drill tolerance does not disqualify all gain/output-rate comparisons.
    options += [v | {"deadzone":0,"anchor_settle_radius":1.} for v in options]
    # Motion and identity retention interact: a successful first large turn
    # can move a box farther than its association gate on the next image.
    # Evaluate several paired alternatives so a poor starting profile cannot
    # prevent either group from improving in isolation.
    max_axis = max(.01,current["assistance_x"],current["assistance_y"])
    for rate in ([] if stick else grip_rates):
        for normalized_gain in (.28,.48):
            options.append(measured | {"output_rate":rate, "gain":normalized_gain/max_axis,
                           "max_step":max(1,round(reach*.75*max(x,y))),
                           "max_speed":min(1000000., max(1.,reach * max(x,y)/.075)),
                           "deadzone":0,"anchor_settle_radius":1.,"movement_smoothing":0.,
                           "box_smoothing":0.,"anchor_smoothing":0.,
                           "lost_target_timeout_ms":round(200+slow_delay),
                           "track_retention_ms":round(190+2*frame),
                           "occlusion_grace_ms":round(165+frame)})
    for gain in (.12,.20,.28):
        for smooth in (0.,.25):
            options.append(measured | {"gain":gain/max_axis, "deadzone":1,
                                       "anchor_settle_radius":1., "movement_smoothing":smooth,
                                       "box_smoothing":smooth, "anchor_smoothing":smooth})
    tuned = choose(options, current)
    progress("Testing tracking through brief gaps and decoys…")
    options = [{"track_retention_ms": round(frame*n),
                "lost_target_timeout_ms": round(frame*n + slow_delay),
                "occlusion_grace_ms": round(frame*n)} for n in (2,4,7,10)]
    for n in (0, .65, 1.25):
        options.append({"prediction_lead_ms":round((delay+inference)*n),
                        "anchor_smoothing":0., "box_smoothing":0.})
    # Far starts retain the initial grab requirement even when trying a
    # tighter geometry. A candidate that misses them cannot be promoted.
    options += [{"acquisition_radius":max(1,math.ceil(reach*ratio))}
                for ratio in (1.,1.2) if math.ceil(reach*ratio) < grab]
    tuned = choose(options,tuned)
    progress("Checking both profiles on fresh dummy drills…")
    baseline, candidate = _evaluate(executable,env,[current,tuned],holdout,5,cancel)
    quality = (candidate["missed"] == 0 and candidate["unrecovered"] == 0
               and candidate["wrong_fraction"] < .02 and candidate["coverage"] >= .90)
    verified = quality and _non_regressing(candidate,baseline) and _rank(candidate) <= _rank(baseline)
    result = {k:v for k,v in tuned.items() if v != current[k]} if verified else {}
    if not quality:
        reason = "The candidate failed to settle, recover or keep the intended dummy reliably in the independent drills."
    elif not verified:
        reason = "The candidate regressed on the independent drills, so its changes were discarded."
    elif result:
        reason = "The candidate passed the independent, simulated-camera drills."
    else:
        reason = "The current profile performed at least as well on the independent drills."
    return {"changes":result,"verified":verified,"reason":reason,"baseline":baseline,
            "candidate":candidate,"verified_fields":sorted(set(result) | {k for k,v in measured.items() if tuned[k] == v}) if verified else [],
            "validation":("Native tracker, selector and Xbox scheduler. Simulated camera fitted to physical stick input; virtual bridge unverified."
                          if stick else "Native tracker, selector and mouse scheduler; simulated camera and detections."),
            "timing_source": {"capture":"native" if "capture_interval_ms" in measurement else "wall sampling",
                              "inference":"native" if "inference_ms" in measurement else "modeled"},
            "frame_size":(current["region_width"],current["region_height"]),
            "training_seed":seed,"validation_seed":holdout}

