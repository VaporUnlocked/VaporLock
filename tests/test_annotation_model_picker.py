"""Exercise model selection, voting feedback, worker arguments and saved profiles."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_control_desk import control_desk


class AnnotationModelPickerTests(unittest.TestCase):
    def test_both_workflows_use_and_save_independent_model_selections(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog, QListWidget
        from annotation_suite_ui import fingerprint, run_cloud
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            models = root / 'models'
            models.mkdir()
            paths = [models / (letter + '.onnx') for letter in 'abc']
            # Serialized ONNX Identity graph. A producer name distinguishes the
            # three files without requiring the ONNX SDK in the GUI environment.
            graph = (b'\x08\t::\n\x10\n\x01x\x12\x01y"\x08Identity\x12\x04test'
                     b'Z\x0f\n\x01x\x12\n\n\x08\x08\x01\x12\x04\n\x02\x08\x01'
                     b'b\x0f\n\x01y\x12\n\n\x08\x08\x01\x12\x04\n\x02\x08\x01B\x04\n\x00\x10\r')
            for path in paths:
                path.write_bytes(graph + b'\x12\x01' + path.stem.encode())
            with control_desk(root) as (_app, window):
                for prefix, extras, expected_count, expected_votes in (
                        ('dataset', paths[1:2], 2, 13), ('ultralytics', paths[1:], 3, 24)):
                    picker = getattr(window, prefix + '_annotation_models')
                    picker.primary.setCurrentIndex(picker.primary.findData(str(paths[0])))

                    def select_rows(dialog):
                        choices = dialog.findChild(QListWidget)
                        for index in range(choices.count()):
                            item = choices.item(index)
                            if Path(item.toolTip()) in extras:
                                item.setCheckState(Qt.CheckState.Checked)
                        return QDialog.DialogCode.Accepted

                    with patch.object(QDialog, 'exec', select_rows):
                        picker.choose()
                    field = prefix + '_annotation_passes'
                    control = next(w for w in window.pages['dataset'].findChildren(gui.RangeControl)
                                   if w.property('guideField') == field)
                    self.assertEqual(control.slider.maximum(), 10)
                    control.spin.setValue(1)
                    total = expected_count ** 2
                    self.assertIn(f'{2 if expected_count == 2 else 6} of {total} runs', picker.summary.text())
                    self.assertIn(f'minimum of {expected_count} runs per model', picker.summary.text())
                    control.spin.setValue(5)
                    if expected_count == 3:
                        self.assertIn('9 of 15 runs', picker.summary.text())
                    control.spin.setValue(13)
                    self.assertEqual(getattr(window.settings, field), 13)
                    self.assertIn(f'{expected_count * 13} inferences per image', picker.summary.text())
                    self.assertIn(f'{expected_votes} of {expected_count * 13} runs', picker.summary.text())
                with patch.object(window, 'start_dataset_worker', return_value=True) as launch:
                    window.change('dataset_effects_enabled', False)
                    window.annotate_dataset()
                    local = launch.call_args.args[0]
                    self.assertEqual(local.count('--additional-model'), 1)
                    self.assertEqual(local[local.index('--additional-model')+1], str(paths[1]))
                    self.assertEqual(local[local.index('--passes')+1], '13')
                    window.change('ultralytics_owner', 'team')
                    window.change('ultralytics_dataset', 'images')
                    with patch('annotation_suite_ui.restore_key', return_value='test'):
                        self.assertTrue(run_cloud(window, False))
                    remote = launch.call_args.args[0]
                    self.assertEqual([remote[i+1] for i, arg in enumerate(remote) if arg == '--additional-model'],
                                     [str(p) for p in paths[1:]])
                    self.assertEqual([remote[i+1] for i, arg in enumerate(remote) if arg == '--expected-additional-model-sha256'],
                                     [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths[1:]])
                stamp = fingerprint(window.settings)
                paths[2].write_bytes(b'updated extra model')
                self.assertNotEqual(stamp, fingerprint(window.settings))
                self.assertNotIn('dataset_annotation_additional_models', window.api_safe_settings())
                profile = root / 'saved.json'
                self.assertTrue(window.write_profile(profile))
                saved = json.loads(profile.read_bytes())
                self.assertEqual(saved['dataset_annotation_additional_models'], [str(paths[1].relative_to(root))])
                loaded = gui.ControlCenter.prepare_profile_bytes(None, profile.read_bytes())
                self.assertEqual(loaded.ultralytics_annotation_additional_models, [str(p) for p in paths[1:]])
                self.assertEqual(loaded.dataset_annotation_passes, 13)
                legacy = gui.ControlCenter.prepare_profile_bytes(None, b'{"dataset_annotation_passes":2}')
                self.assertEqual(legacy.dataset_annotation_additional_models, [])

    def test_invalid_model_lists_and_run_counts_are_rejected(self):
        import vapor_lock_gui as gui
        for value in ('bad.onnx', [7], ['malformed.cloud'], ['bad\nname.onnx']):
            with self.subTest(value=value), self.assertRaises(ValueError):
                gui.ControlCenter.prepare_profile_bytes(None, json.dumps({
                    'dataset_annotation_additional_models': value}).encode())
        for field in ('dataset_annotation_passes', 'ultralytics_annotation_passes'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                gui.ControlCenter.prepare_profile_bytes(None, json.dumps({field: 0}).encode())
