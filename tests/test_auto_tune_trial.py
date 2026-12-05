"""Guarded practice verification. All movement/input interfaces are fakes."""

from io import BytesIO
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
import auto_tune_trial as trial


def trace():
    rows = [dict(type="trial-sample", frame=i+1, track=12, ms=i*30,
                 initial_error=60., error=max(2., 60.-10.*i)) for i in range(32)]
    end = dict(type="trial-end", completed=True, reason="Trial completed.", writes=4, failures=0,
               last_age_ms=25.)
    return rows, end


def args():
    return ["--headless", "--movement", "--overlay-metadata", "--no-preview", "--no-dataset",
            "--no-event-action", "--no-motion-compensation", "--activation-key", "right",
            "--activation-mode", "hold", "--activation-source", "either", "--output-transport",
            "mouse", "--quick-release-key", "mouse5", "--model", "example.onnx"]


class TrialScoringTests(unittest.TestCase):
    def test_actual_progress_and_settling(self):
        rows, end = trace()
        result = trial.score_trial(rows, end)
        self.assertTrue(result["verified"], result["reason"])
        self.assertEqual((60., 2., 180., 32, 4),
                         tuple(result[k] for k in ("initial_error_px", "final_error_px", "settle_ms",
                                                    "observed_frames", "accepted_writes")))

    def test_cannot_promote_a_centred_start_or_a_stale_result(self):
        rows, end = trace()
        for attr, value in (("writes", 0), ("failures", 1), ("last_age_ms", 200.),
                            ("completed", False)):
            with self.subTest(attr=attr):
                self.assertFalse(trial.score_trial(rows, end | {attr: value})["verified"])
        for attr, val in (("track", 13), ("frame", rows[-2]["frame"]), ("error", 31),
                          ("ms", float("nan")), ("ms", rows[-2]["ms"] + 300)):
            with self.subTest(attr=attr):
                damaged = [*rows[:-1], rows[-1] | {attr: val}]
                self.assertFalse(trial.score_trial(damaged, end)["verified"])
        self.assertFalse(trial.score_trial([row | {"initial_error": 1.} for row in rows], end)["verified"])
        self.assertFalse(trial.score_trial(rows[:3], end)["verified"])

    def test_launch_is_scoped_to_selected_capture_and_inert_actions(self):
        desktop = SimpleNamespace(capture_source="desktop")
        window = SimpleNamespace(capture_source="window")
        self.assertFalse(trial._launch_error(desktop, 99, 10, args()))
        self.assertFalse(trial._launch_error(window, 99, 10, args() + ["--capture-window", "99:10"]))
        for setting, extra in ((desktop, ["--event-action"]), (desktop, ["--observe-only"]),
                               (desktop, ["--preview"]), (desktop, ["--mouse-host-pid", "5"]),
                               (window, ["--capture-window", "99:1"]),
                               (desktop, ["--capture-window", "99:10"]), (window, [])):
            with self.subTest(extra=extra):
                self.assertTrue(trial._launch_error(setting, 99, 10, args() + extra))

    @unittest.skipUnless(os.name == "nt", "Windows subprocess admission")
    def test_older_engine_cannot_start_a_live_process(self):
        with patch.object(trial, "_guard_available", return_value=False), patch.object(trial.subprocess, "Popen") as popen:
            result = trial.run_trial(SimpleNamespace(capture_source="desktop"), 99, 10, threading.Event(),
                lambda msg: None, executable=sys.executable, arguments=args(), environment=None)
        self.assertFalse(result["verified"])
        self.assertIn("Update the engine", result["reason"])
        popen.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows subprocess admission")
    def test_normal_entry_consumes_timed_native_evidence_with_no_stdin(self):
        rows, end = trace()
        engine = MagicMock()
        engine.__enter__.return_value = engine
        engine.stdout = BytesIO(b"\n".join(json.dumps(row).encode() for row in [*rows, end]))
        engine.poll.return_value = 0
        keys = MagicMock()
        keys.focused.return_value = True
        keys.stopped.return_value = False
        keys.down.side_effect = itertools.chain([False], itertools.repeat(True))
        with patch.object(trial, "_guard_available", return_value=True), patch.object(trial, "_PracticeInput", return_value=keys), \
                patch.object(trial.subprocess, "Popen", return_value=engine) as popen:
            result = trial.run_trial(SimpleNamespace(capture_source="desktop"), 99, 10, threading.Event(),
                lambda msg: None, executable=sys.executable, arguments=args(), environment=None)
        self.assertTrue(result["verified"], result["reason"])
        self.assertIn(f"99:10:{os.getpid()}", popen.call_args.args[0])
        self.assertEqual(subprocess.DEVNULL, popen.call_args.kwargs["stdin"])

    @unittest.skipUnless(os.environ.get("VL_TRIAL_TEST_ENGINE") and os.name == "nt",
                         "Set VL_TRIAL_TEST_ENGINE to test a compiled Windows engine")
    def test_compiled_engine_refuses_invalid_window_before_any_output(self):
        engine = os.environ["VL_TRIAL_TEST_ENGINE"]
        self.assertTrue(trial._guard_available(engine, None, threading.Event()))
        result = subprocess.run([engine, "--headless", "--auto-tune-trial", "0:0:0"],
                                capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual("error", json.loads(result.stdout)["type"])


if __name__ == "__main__":
    unittest.main()
