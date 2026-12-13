"""ABCurves profile and native launch integration, without pointer output."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_control_desk import control_desk
import vapor_lock_gui as gui


class AbCurvesUiTests(unittest.TestCase):
    def test_select_and_restore_optional_mode(self):
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (_, desk):
            self.assertEqual(desk.settings.response_curve, "linear")
            combo = desk.response_curve_combo
            combo.setCurrentIndex(combo.findData("abcurves"))
            self.assertEqual(desk.settings.response_curve, "abcurves")
            profile = gui.ControlCenter.portable_profile(desk.settings)
            loaded = desk.prepare_profile_bytes(json.dumps(profile).encode())
            self.assertEqual(loaded.response_curve, "abcurves")
            legacy = desk.prepare_profile_bytes(b'{"response_curve":"quadratic"}')
            self.assertEqual(legacy.response_curve, "quadratic")
            with self.assertRaises(ValueError):
                desk.prepare_profile_bytes(b'{"response_curve":"unknown"}')

    def test_launch_uses_motion_worker_only_when_needed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            helper = root / "VaporLockMotionTools.exe"
            helper.touch()
            settings = gui.Settings(response_curve="abcurves", movement_enabled=True)
            with patch.multiple(gui, ROOT=root, COMPONENT_ROOT=root):
                args = gui.EngineBridge.arguments_for(settings, "cpu")
                self.assertEqual(args[args.index("--response-curve") + 1], "abcurves")
                self.assertEqual(args[args.index("--abcurves-worker") + 1], str(helper.resolve()))
                self.assertNotIn("--abcurves-worker", gui.EngineBridge.arguments_for(settings, "cpu", observe_only=True))
                settings.response_curve = "linear"
                self.assertNotIn("--abcurves-worker", gui.EngineBridge.arguments_for(settings, "cpu"))
                settings.response_curve = "abcurves"
                settings.movement_enabled = False
                self.assertIn("--abcurves-worker", gui.EngineBridge.arguments_for(settings, "cpu"))

    def test_missing_helper_and_unsupported_units_are_visible(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = gui.Settings(response_curve="abcurves", movement_enabled=True)
            with patch.multiple(gui, ROOT=root, COMPONENT_ROOT=root):
                with self.assertRaisesRegex(ValueError, "motion worker is missing"):
                    gui.EngineBridge.arguments_for(settings, "cpu")
                settings.output_transport = "virtual-xbox"
                with self.assertRaisesRegex(ValueError, "Xbox stick"):
                    gui.EngineBridge.arguments_for(settings, "cpu")

    def test_motion_readiness_reaches_the_engine_log(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        engine = gui.EngineBridge(None)
        messages = []
        engine.message.connect(messages.append)
        process = Mock()
        process.read.return_value = b'{"type":"motion","mode":"abcurves","ready":true,"message":"ABCurves Continuous ready."}\n'
        process.bytesAvailable.return_value = 0
        original = engine.process
        engine.process = process
        try:
            engine._read_output()
            self.assertEqual(messages, ["ABCurves Continuous ready."])
        finally:
            engine.process = original
            engine.deleteLater()

    def test_auto_tune_rejects_unscored_mode_before_starting_measurements(self):
        from types import SimpleNamespace
        from auto_tune_ui import TuneDialog
        dialog = SimpleNamespace(phase="ready", original=gui.Settings(response_curve="abcurves"),
                                 fail=Mock(), countdown=Mock())
        TuneDialog.start(dialog)
        dialog.fail.assert_called_once()
        self.assertIn("profile is unchanged", dialog.fail.call_args.args[0])
        dialog.countdown.assert_not_called()

    def test_direct_drills_cannot_silently_score_another_response_curve(self):
        import threading
        import auto_tune_drills as drills
        profile = {"response_curve": "abcurves"}
        with patch.object(drills, "_evaluate") as evaluate:
            with self.assertRaisesRegex(ValueError, "does not score ABCurves"):
                drills.tune_profile(profile, {}, threading.Event(), lambda _: None)
            evaluate.assert_not_called()
        self.assertEqual(profile, {"response_curve": "abcurves"})

    def test_switching_abcurves_requires_session_restart(self):
        engine = gui.EngineBridge(None)
        try:
            engine._settings = gui.Settings()
            self.assertFalse(engine.apply_live_setting("response_curve", "abcurves"))
            engine._settings.response_curve = "abcurves"
            self.assertFalse(engine.apply_live_setting("response_curve", "linear"))
        finally:
            engine.deleteLater()


if __name__ == "__main__":
    unittest.main()
