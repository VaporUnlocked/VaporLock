"""True Capture goes to the product folder in normal sessions and follows the saved profile."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))
from test_control_desk import control_desk


class TrueCaptureSettingsTests(unittest.TestCase):
    def test_regular_sessions_and_old_profiles_default_to_true_capture(self):
        import vapor_lock_gui as gui
        from PySide6.QtWidgets import QCheckBox
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            dest = Path(tmp)/'captures'/'true detect'
            self.assertEqual(center.engine.true_capture_directory, dest)
            self.assertTrue(center.prepare_profile_bytes(b'{}').true_capture_enabled)
            center.settings.dataset_enabled = False
            switch = center.findChild(QCheckBox, 'trueCapture')
            self.assertTrue(switch.isChecked())
            for observe in (False, True):
                args = gui.EngineBridge.arguments_for(center.settings, 'cpu', observe_only=observe, true_capture_directory=dest)
                self.assertEqual(args[args.index('--true-capture')+1], str(dest))
                self.assertIn('--no-dataset', args)
                self.assertNotIn('--true-capture-disabled', args)
            switch.click()
            self.assertFalse(center.settings.true_capture_enabled)
            path = Path(tmp)/'config.json'
            self.assertTrue(center.write_profile(path))
            self.assertFalse(center.prepare_profile_bytes(path.read_bytes()).true_capture_enabled)
            self.assertIn('--true-capture-disabled', gui.EngineBridge.arguments_for(
                center.settings,'cpu',true_capture_directory=dest))
            self.assertFalse(dest.exists())

    def test_diagnostics_and_auto_tune_do_not_own_a_capture_directory(self):
        import vapor_lock_gui as gui
        from model_probe import inert_settings
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            probe = gui.EngineBridge(center)
            self.assertIsNone(probe.true_capture_directory)
            safe = inert_settings(center.settings)
            self.assertFalse(safe.true_capture_enabled)
            self.assertNotIn('--true-capture', gui.EngineBridge.arguments_for(safe, 'cpu', observe_only=True))


if __name__ == '__main__':
    unittest.main()
