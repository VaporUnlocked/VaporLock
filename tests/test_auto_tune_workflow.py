"""Profile persistence, countdown, cancellation and acceptance in the normal Qt workspace."""
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))
from test_control_desk import control_desk
from auto_tune_observe import PipelineSample
from auto_tune_profiles import restored_profile, save_copy


class TuneWorkflowTests(unittest.TestCase):
    def test_fresh_capture_and_inference_are_separate_measurements(self):
        pipe = PipelineSample()
        stats = dict(uptime_seconds=1., capture_total=60, inference_total=20,
                     inference_work_ms=80., model_work_ms=60.)
        self.assertIsNone(pipe.observe(stats))
        self.assertIsNone(pipe.observe(stats))
        result = pipe.observe(dict(uptime_seconds=3., capture_total=180, inference_total=60,
                                   inference_work_ms=240., model_work_ms=180.))
        self.assertAlmostEqual(result['capture_interval_ms'], 1000/60)
        self.assertEqual((result['inference_ms'], result['model_ms'], result['frames']), (4.,3.,40))

    def test_pipeline_rejects_a_window_resize_between_samples(self):
        sample = PipelineSample()
        stats = dict(uptime_seconds=1., capture_total=60, inference_total=20,
                     inference_work_ms=80., model_work_ms=60., capture_width=1920, capture_height=1080)
        self.assertIsNone(sample.observe(stats))
        with self.assertRaisesRegex(ValueError, 'capture size changed'):
            sample.observe(dict(stats, capture_width=1280, capture_height=720))

    def test_pipeline_requires_and_retains_the_reported_model_cutoff(self):
        sample = PipelineSample(require_model_confidence=True)
        stats = dict(uptime_seconds=1., capture_total=60, inference_total=20,
                     inference_work_ms=80., model_work_ms=60.,
                     confidence_source='model', confidence_threshold=.31)
        for change in ({'confidence_source': 'profile'}, {'confidence_threshold': float('nan')},
                       {'confidence_threshold': None}, {'confidence_threshold': True}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'did not confirm'):
                sample.observe(stats | change)
        self.assertIsNone(sample.observe(stats))
        with self.assertRaisesRegex(ValueError, 'changed'):
            sample.observe(dict(stats, confidence_threshold=.38))
        result = sample.observe(dict(stats, uptime_seconds=3., capture_total=180, inference_total=60,
                                     inference_work_ms=240., model_work_ms=180.))
        self.assertEqual(result['confidence_threshold'], .31)

    def test_moving_to_another_display_invalidates_camera_measurement(self):
        from auto_tune_ui import TuneDialog
        dialog = SimpleNamespace(original=object(), hwnd=12, pid=34,
                                 measurement={'calibration_patch': (480, 240, 900, 432)})
        with patch('auto_tune_measure.practice_window') as window:
            window.return_value.patch.return_value = (480, 240, 900, 432)
            self.assertIs(TuneDialog.check_window_geometry(dialog), window.return_value)
            window.return_value.patch.return_value = (2400, 240, 900, 432)
            with self.assertRaisesRegex(ValueError, 'moved or resized'):
                TuneDialog.check_window_geometry(dialog)

    def test_round_trip_preserves_source_and_later_unrelated_edits(self):
        import vapor_lock_gui as gui
        base = gui.Settings(profile_name='My optic')
        read = lambda data: gui.ControlCenter.prepare_profile_bytes(None, data)
        serialize = gui.ControlCenter.portable_profile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Normalise through the same loader used when opening a saved profile.
            base = read(json.dumps(serialize(base)).encode())
            source = root/'original.json'
            data = json.dumps(serialize(base)).encode()
            source.write_bytes(data)
            new = save_copy(root, base, {'gain': .42}, source, serialize, read, lambda: True)
            loaded = read(new.read_bytes())
            self.assertEqual(loaded.gain,.42)
            self.assertEqual(source.read_bytes(),data)
            restored, original = restored_profile(root,new,loaded,serialize,read)
            self.assertEqual(original,source)
            self.assertEqual(asdict(restored),asdict(base))
            after, original = restored_profile(root,new,replace(loaded, preview_enabled=False),serialize,read)
            self.assertFalse(after.preview_enabled)
            self.assertIsNone(original)
            with self.assertRaises(ValueError):
                restored_profile(root,new,replace(loaded,gain=.88),serialize,read)
            with self.assertRaises(ValueError):
                save_copy(root,base,{'gain':.5},source,serialize,read,lambda:False)
            self.assertEqual(len(list(root.glob('*.json'))),2)

    def test_button_countdown_and_cancel_make_no_measurement_or_file(self):
        import auto_tune_ui as ui
        from PySide6.QtWidgets import QPushButton
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            with patch.object(ui, 'windows_for_capture', return_value=[('Practice',123,45)]), \
                    patch('auto_tune_measure.run_measurement') as measure:
                center.findChild(QPushButton,'magicAutoTune').click()
                dialog = center._auto_tune_dialog
                self.assertIsNotNone(dialog)
                dialog.window_choice.setCurrentIndex(1)
                dialog.action.click()
                self.assertIn('3',dialog.status.text())
                self.assertTrue(center.model_probe_busy())
                self.assertFalse(center.start_button.isEnabled())
                dialog.tick()
                measure.assert_not_called()
                center.hotkey_emergency_stop()
                dialog.tick()
                app.processEvents()
                self.assertIsNone(center._auto_tune_dialog)
                measure.assert_not_called()
                self.assertEqual(list((Path(tmp)/'profiles').glob('Auto-Tune*.json')),[])

    def test_verified_copy_requires_two_countdowns_and_live_success(self):
        import auto_tune_ui as ui
        from PySide6.QtWidgets import QPushButton
        wall = dict(type='relative-mouse',input_units_per_pixel_x=1.04,input_units_per_pixel_y=1.05,
                    delay_ms=36.,frame_ms=16.7,heldout_max_error_px=.33)
        model_time = dict(inference_ms=4.,model_ms=3.,capture_interval_ms=16.7,provider_used='dml')
        metrics = dict(settle_ms=210,overshoot_px=2,rms_error_px=4,wrong_fraction=0,coverage=1,missed=0)
        candidate = dict(verified=True,baseline=metrics,candidate=metrics,changes={'gain':.44},verified_fields=['gain'])
        class Probe:
            def __init__(self,_parent,_settings,_target,finished,**kwargs):self.finished=finished
            def start(self):self.finished(model_time,'')
        def pump(dialog, app, phase):
            end=time.monotonic()+3
            while dialog.phase != phase and time.monotonic()<end:
                app.processEvents()
                time.sleep(.01)
            self.assertEqual(dialog.phase,phase,dialog.status.text())
        for ok in (False,True):
            with self.subTest(ok=ok), tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
                model=Path(tmp)/'model.onnx'
                model.touch()
                center.settings.model_path=str(model)
                result=dict(verified=ok,reason='No fresh dummy.',initial_error_px=64,final_error_px=3,settle_ms=210)
                launched=[]
                def measure(*_):
                    launched.append(time.monotonic())
                    return wall
                with patch.object(ui,'windows_for_capture',return_value=[('Practice',123,45)]), \
                        patch('auto_tune_measure.run_measurement',side_effect=measure), \
                        patch('auto_tune_observe.ObserveProbe',Probe), \
                        patch('auto_tune_drills.tune_profile',return_value=candidate), \
                        patch('auto_tune_trial.run_trial',return_value=result) as trial, \
                        patch('vapor_lock_gui.EngineBridge.launch_for') as launch:
                    from PySide6.QtCore import QProcessEnvironment
                    launch.return_value=(model,QProcessEnvironment.systemEnvironment())
                    center.findChild(QPushButton,'magicAutoTune').click()
                    dialog=center._auto_tune_dialog
                    dialog.window_choice.setCurrentIndex(1)
                    start=time.monotonic()
                    dialog.action.click()
                    end=start+6
                    while dialog.phase != 'verify' and time.monotonic()<end:
                        app.processEvents()
                        time.sleep(.01)
                    self.assertEqual(dialog.phase,'verify',dialog.status.text())
                    self.assertGreaterEqual(launched[0]-start,3.)
                    dialog.action.click()
                    trial.assert_not_called()
                    dialog.deadline=time.monotonic()-1
                    pump(dialog,app,'passed' if ok else 'verify')
                    trial.assert_called_once()
                    if ok:
                        dialog.action.click()
                        self.assertEqual(dialog.phase,'saved',dialog.status.text())
                    files=list((Path(tmp)/'profiles').glob('Auto-Tune*.json'))
                    self.assertEqual(len(files),int(ok))
                    if ok:
                        self.assertNotEqual(center.settings.gain,.44)
                        dialog.reject()
                        self.assertTrue(center.load_profile_path(files[0]))
                        self.assertEqual(center.settings.gain,.44)
                        undo=next(b for b in center.findChildren(QPushButton) if b.text()=='Restore before Auto-Tune')
                        undo.click()
                        self.assertNotEqual(center.settings.gain,.44)
                    else:dialog.reject()


if __name__ == '__main__':
    unittest.main()
