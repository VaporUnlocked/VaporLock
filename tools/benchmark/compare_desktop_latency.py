"""Compare four-cell counterbalanced desktop_latency.py traces on identical frame IDs."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

import numpy as np


def rows(path):
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def percentiles(vals):
    return {
        name: round(float(np.percentile(vals, q)), 3) for name, q in (("p50", 50), ("p95", 95), ("p99", 99))
    }


def summarize(directory, others=(), minimum_source_hz=0):
    manifest = (directory / "frame_hashes.csv").read_bytes()
    runs = []
    for suite in (directory, *others):
        if (suite / "frame_hashes.csv").read_bytes() != manifest:
            raise ValueError("Input frame manifests differ")
        batch = sorted(p for p in suite.iterdir() if p.is_dir() and (p / "summary.json").exists())
        if not batch or len(batch) % 4:
            raise ValueError(f"Every block must contain all four modes in {suite}")
        runs.extend(batch)
    modes = ("dml-cpu", "dml-gpu", "trt-cpu", "trt-gpu")
    setup = None
    binaries = {}
    paired = {m: [] for m in modes}
    visible = {m: [] for m in modes}
    all_by_mode = {m: [] for m in modes}
    pairs = {"dml": [], "trt": []}
    source_durations = {m: [] for m in modes}
    trials = []
    common_sizes = []
    exclusions = []
    for begin in range(0, len(runs), 4):
        block = runs[begin : begin + 4]
        if any(
            json.loads((path / "summary.json").read_text())["source_hz"] < minimum_source_hz
            for path in block
        ):
            exclusions.append([str(path.parent.name + "/" + path.name) for path in block])
            continue
        cells = {}
        for path in runs[begin : begin + 4]:
            spec = json.loads((path / "summary.json").read_text())
            mode = spec["label"]
            settings = tuple(
                spec.get(k)
                for k in (
                    "model_sha256",
                    "require_native_pixels",
                    "publisher",
                    "rate_requested_hz",
                    "submitted",
                    "dwm_sync",
                )
            )
            if setup is not None and setup != settings:
                raise ValueError("A trial used a different model, capture setting, or source schedule")
            setup = settings
            provider = mode.split("-")[0]
            if binaries.setdefault(provider, spec["binary_sha256"]) != spec["binary_sha256"]:
                raise ValueError(f"Trials use different {provider} binaries")
            if mode in cells:
                raise ValueError(f"Repeated {mode} within block")
            matched = rows(path / "matched.csv")
            if not matched:
                raise ValueError(f"Empty {path}")
            data = {int(r["source_id"]): r for r in matched}
            if len(data) != len(matched):
                raise ValueError("Duplicate source ID")
            if any(
                str(r["gpu_capture"]) != ("1" if mode.endswith("-gpu") else "0") or r["source"] != "dxgi"
                for r in matched
            ):
                raise ValueError(f"Unverified capture path in {path}")
            with (path / "telemetry.jsonl").open() as stream:
                reports = []
                for line in stream:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if row.get("type") == "stats" and isinstance(row.get("timing"), dict):
                        reports.append(row)
            if reports:
                last = reports[-1]
                spec["session_model_histogram_after_2s"] = last.get("timing", {}).get("model", {})
                spec["session_preprocessing_histogram_after_2s"] = last.get("timing", {}).get(
                    "preprocess", {}
                )
                spec["session_capture_readback_histogram_after_2s"] = last.get("timing", {}).get(
                    "capture_dxgi_readback", {}
                )
            for field in ("preprocess_ms", "model_ms", "postprocess_ms"):
                if field in matched[0]:
                    values = [float(r[field]) for r in matched]
                    spec["verified_" + field] = {
                        **percentiles(values),
                        "mean": round(float(np.mean(values)), 3),
                    }
            cells[mode] = data
            all_by_mode[mode].extend(data.values())
            submitted = rows(path / "submissions.csv")
            # Use the full source playback interval, including submitted frames that were missed.
            duration = (int(submitted[-1]["submit_ns"]) - int(submitted[0]["submit_ns"])) * 1e-9 + 1 / spec[
                "rate_requested_hz"
            ]
            source_durations[mode].append(duration)
            visible[mode].append((spec["visible"], spec["submitted"]))
            trials.append(
                {**spec, "trial": path.parent.name + "/" + path.name, "duration_seconds": duration}
            )
        common = sorted(set.intersection(*(set(cells[m]) for m in modes)))
        if not common:
            raise ValueError("No four-way matching source IDs")
        common_sizes.append(len(common))
        for mode in modes:
            paired[mode].extend(cells[mode][i] for i in common)
        for backend, matched_pairs in pairs.items():
            a, b = cells[backend + "-cpu"], cells[backend + "-gpu"]
            matched_pairs.extend((a[i], b[i]) for i in sorted(a.keys() & b.keys()))
    if not common_sizes:
        raise ValueError("No block met the required source cadence")
    report = {
        "minimum_source_hz": minimum_source_hz,
        "excluded_blocks": exclusions,
        "input_bgra_sha256_manifest": hashlib.sha256(
            (directory / "frame_hashes.csv").read_bytes()
        ).hexdigest(),
        "four_way_common_ids_per_block": common_sizes,
        "endpoint": "First desktop presentation of source ID through completed tracking/result publication",
        "modes": {},
        "within_backend_pairs": {},
        "trials": trials,
    }
    for mode in modes:
        data = all_by_mode[mode]
        common = paired[mode]
        duration = sum(source_durations[mode])
        num_visible = sum(a for a, b in visible[mode])
        num_submitted = sum(b for a, b in visible[mode])
        report["modes"][mode] = {
            "all_verified": len(data),
            "visible": num_visible,
            "submitted": num_submitted,
            "verified_results_per_second": round(len(data) / duration, 2),
            "witnessed_source_frames_per_second": round(num_visible / duration, 2),
            "submitted_per_second": round(num_submitted / duration, 2),
            "any_matching_frame_source_to_result_ms": percentiles([float(r["age_ms"]) for r in data]),
            "four_way_same_frame_source_to_result_ms": percentiles([float(r["age_ms"]) for r in common]),
            "four_way_same_frame_submit_to_result_ms": percentiles(
                [float(r["submit_to_result_ms"]) for r in common]
            ),
            "four_way_common_fraction_within_20ms": round(
                sum(float(r["age_ms"]) <= 20 for r in common) / len(common), 4
            ),
            "all_verified_fraction_within_20ms": round(
                sum(float(r["age_ms"]) <= 20 for r in data) / len(data), 4
            ),
        }
        for field in ("preprocess_ms", "model_ms", "postprocess_ms"):
            if field in common[0]:
                values = [float(r[field]) for r in common]
                report["modes"][mode]["matched_" + field] = {
                    **percentiles(values),
                    "mean": round(float(np.mean(values)), 3),
                }
    for mode, data in pairs.items():
        diffs = [float(a["age_ms"]) - float(b["age_ms"]) for a, b in data]
        report["within_backend_pairs"][mode] = {
            "n": len(data),
            "same_detection_count": sum(a["detections"] == b["detections"] for a, b in data),
            "same_detection_signature": sum(a["signature"] == b["signature"] for a, b in data),
            "positive_frames_cpu": sum(int(a["detections"]) > 0 for a, b in data),
            "median_paired_saving_ms": round(median(diffs), 3),
            "paired_savings_ms": percentiles(diffs),
            "faster_frame_fraction": round(sum(d > 0 for d in diffs) / len(diffs), 4),
        }
    return report


def summarize_graph(directory):
    trials = sorted(p for p in directory.iterdir() if p.is_dir() and (p / "summary.json").exists())
    candidates = ("trt-cpu", "trt-cpu-graph", "trt-gpu-graph")
    modes = [m for m in candidates if any(path.name.partition("-")[2] == m for path in trials)]
    if len(modes) < 2 or len(trials) % len(modes):
        raise ValueError("Need complete, paired graph trials")
    by_mode = {mode: [] for mode in modes}
    specs = []
    for i in range(0, len(trials), len(modes)):
        pair = {}
        for path in trials[i : i + len(modes)]:
            spec = json.loads((path / "summary.json").read_text())
            mode = spec["label"]
            if mode not in by_mode or mode in pair:
                raise ValueError("Each block must contain a graph-on and a graph-off run")
            if mode.endswith("-graph") and not spec["trt_native_graph_requested"]:
                raise ValueError("Requested native graph strategy was unavailable")
            pair[mode] = {int(r["source_id"]): r for r in rows(path / "matched.csv")}
            specs.append(spec)
        common = sorted(set.intersection(*(set(pair[mode]) for mode in modes)))
        for mode, matched_rows in by_mode.items():
            matched_rows.extend(pair[mode][key] for key in common)
    report = {}
    for mode, samples in by_mode.items():
        report[mode] = {"matched": len(samples)}
        for field in ("age_ms", "submit_to_result_ms", "model_ms", "preprocess_ms", "postprocess_ms"):
            values = [float(r[field]) for r in samples]
            report[mode][field] = {**percentiles(values), "mean": round(float(np.mean(values)), 3)}
    report["comparisons"] = {}
    for i, baseline in enumerate(modes[:-1]):
        for candidate in modes[i + 1 :]:
            aligned = list(zip(by_mode[baseline], by_mode[candidate], strict=True))
            report["comparisons"][baseline + " -> " + candidate] = {
                "median_paired_saving_ms": round(
                    median(float(a["age_ms"]) - float(b["age_ms"]) for a, b in aligned), 3
                ),
                "same_detection_count": sum(a["detections"] == b["detections"] for a, b in aligned),
                "same_detection_signature": sum(a["signature"] == b["signature"] for a, b in aligned),
            }
    report["trials"] = specs
    return report


def compare_precision(fp32, mixed):
    if (fp32 / "frame_hashes.csv").read_bytes() != (mixed / "frame_hashes.csv").read_bytes():
        raise ValueError("Precision comparison requires identical source pixels")
    report = {}
    for mode in ("trt-cpu-graph", "trt-gpu-graph"):
        reference = sorted(fp32.glob("*-" + mode + "/summary.json"))
        candidate = sorted(mixed.glob("*-" + mode + "/summary.json"))
        if not candidate or len(reference) < len(candidate):
            raise ValueError("Each mixed trial needs a corresponding FP32 reference")
        # Pair trials chronologically. A single exploratory mixed run uses
        # the first matching reference without selecting it by its timing.
        reference = reference[: len(candidate)]
        paired = []
        conditions = []
        for orig_path, mixed_path in zip(reference, candidate, strict=True):
            a, b = (json.loads(path.read_text()) for path in (orig_path, mixed_path))
            for key in (
                "require_native_pixels",
                "publisher",
                "dwm_sync",
                "rate_requested_hz",
                "binary_sha256",
                "trt_native_graph_requested",
            ):
                if a[key] != b[key]:
                    raise ValueError("Mixed-precision comparison settings differ: " + key)
            if a["model_sha256"] == b["model_sha256"]:
                raise ValueError("Expected different model artifacts")
            original, converted = (
                {int(r["source_id"]): r for r in rows(path.parent / "matched.csv")}
                for path in (orig_path, mixed_path)
            )
            paired.extend((original[k], converted[k]) for k in sorted(original.keys() & converted.keys()))
            conditions.append({"fp32": a, "mixed": b})
        if not paired:
            raise ValueError("No common precision samples")
        result = {
            "paired": len(paired),
            "equal_detection_count": sum(a["detections"] == b["detections"] for a, b in paired),
            "equal_detection_signature": sum(a["signature"] == b["signature"] for a, b in paired),
            "trial_conditions": conditions,
        }
        for idx, precision in enumerate(("fp32", "mixed")):
            result[precision] = {}
            for field in ("age_ms", "submit_to_result_ms", "model_ms"):
                values = [float(pair[idx][field]) for pair in paired]
                result[precision][field] = {**percentiles(values), "mean": round(float(np.mean(values)), 3)}
        result["median_paired_saving_ms"] = round(
            median(float(a["age_ms"]) - float(b["age_ms"]) for a, b in paired), 3
        )
        report[mode] = result
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory", type=Path)
    ap.add_argument("--graph", action="store_true")
    ap.add_argument(
        "--fp32-reference", type=Path, help="Compare this mixed suite against a same-input FP32 reference"
    )
    ap.add_argument(
        "--also",
        type=Path,
        action="append",
        default=[],
        help="Include another complete four-cell series with identical frame hashes and model/settings",
    )
    ap.add_argument(
        "--min-source-hz",
        type=float,
        default=0,
        help="Keep only entire four-way blocks in which each trial met this observed source rate",
    )
    args = ap.parse_args()
    if args.fp32_reference:
        result = compare_precision(args.fp32_reference, args.directory)
        name = "precision-comparison.json"
    elif args.graph:
        result = summarize_graph(args.directory)
        name = "comparison.json"
    else:
        result = summarize(args.directory, args.also, args.min_source_hz)
        name = f"comparison-min-{args.min_source_hz:g}hz.json" if args.min_source_hz else "comparison.json"
    (args.directory / name).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "trials"}, indent=2))
