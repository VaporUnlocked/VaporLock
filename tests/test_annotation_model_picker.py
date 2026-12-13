"""Exercise model selection, voting feedback, worker arguments and saved profiles."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_control_desk import control_desk


class AnnotationModelPickerTests(unittest.TestCase):
    def test_local_annotation_selects_and_saves_multiple_models(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog, QListWidget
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
                for extras, expected_count, expected_votes in ((paths[1:2], 2, 13), (paths[1:], 3, 24)):
                    picker = window.dataset_annotation_models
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
                    field = 'dataset_annotation_passes'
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
                    self.assertEqual([local[index+1] for index, arg in enumerate(local)
                                      if arg == '--additional-model'], [str(path) for path in paths[1:]])
                    self.assertEqual(local[local.index('--passes')+1], '13')
                self.assertNotIn('dataset_annotation_additional_models', window.api_safe_settings())
                profile = root / 'saved.json'
                self.assertTrue(window.write_profile(profile))
                saved = json.loads(profile.read_bytes())
                self.assertEqual(saved['dataset_annotation_additional_models'], [str(path.relative_to(root)) for path in paths[1:]])
                loaded = gui.ControlCenter.prepare_profile_bytes(None, profile.read_bytes())
                self.assertEqual(loaded.dataset_annotation_additional_models, [str(p) for p in paths[1:]])
                self.assertEqual(loaded.dataset_annotation_passes, 13)
                legacy = gui.ControlCenter.prepare_profile_bytes(None, b'{"dataset_annotation_passes":2}')
                self.assertEqual(legacy.dataset_annotation_additional_models, [])

    def test_invalid_model_lists_and_run_counts_are_rejected(self):
        import vapor_lock_gui as gui
        for value in ('bad.onnx', [7], ['malformed.cloud'], ['bad\nname.onnx']):
            with self.subTest(value=value), self.assertRaises(ValueError):
                gui.ControlCenter.prepare_profile_bytes(None, json.dumps({
                    'dataset_annotation_additional_models': value}).encode())
        with self.assertRaises(ValueError):
            gui.ControlCenter.prepare_profile_bytes(None, b'{"dataset_annotation_passes":0}')
