"""Complete native recipe flow: paging, real schema, conflicts and guard states."""
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'ui'))

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QCheckBox, QLabel, QScrollArea, QScrollBar

from cloud_recipe import MODEL_FIELDS, load_recipe, resolve_recipe, save_recipe, schema
from settings_208_recipe import RecipePanel
from settings_208_style import reference_stylesheet
from test_control_desk import control_desk


class RecipePanelTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.context = control_desk(Path(self.directory.name))
        self.application, self.center = self.context.__enter__()
        self.addCleanup(lambda: self.context.__exit__(None, None, None))
        self.panel = RecipePanel(self.center)
        self.panel.setStyleSheet(reference_stylesheet())
        self.panel.resize(760, 501)
        self.panel.show()
        self.addCleanup(self.panel.deleteLater)
        self.addCleanup(self.panel.close)
        self.settle()

    def settle(self):
        for _ in range(12): self.application.processEvents()

    def test_every_schema_field_is_reachable_without_a_scroll_container(self):
        self.assertEqual(len(self.controls), 58)
        self.assertEqual(set(self.controls), set(schema().SETTING_BY_NAME))
        self.assertEqual(self.panel.findChildren(QScrollArea), [])
        reached = set()
        for page in range(self.panel.page_count):
            self.panel.set_page(page); self.settle()
            for name, row in self.panel.rows.items():
                if row.isVisibleTo(self.panel):
                    reached.add(name)
                    point = row.mapTo(self.panel, QPoint())
                    self.assertGreaterEqual(point.y(), 0, name)
                    self.assertLessEqual(point.y()+row.height(), self.panel.height(), name)
        self.assertEqual(reached, set(self.controls))

    def test_same_page_resize_preserves_editor_parent_focus_and_draft(self):
        from unittest.mock import patch
        panel = self.panel
        field = next(name for name, row in panel.rows.items() if row.isVisible()
                     and panel.controls[name].isEnabled() and name in panel.sliders)
        control = panel.controls[field]
        control.setFocus()
        control.stepUp()
        draft = control.value()
        parent = panel.rows[field].parentWidget()
        with patch.object(panel, '_clear_columns', wraps=panel._clear_columns) as clear:
            for width in (764, 772, 769, 760):
                panel.resize(width, 501)
                self.settle()
            clear.assert_not_called()
        self.assertIs(panel.rows[field].parentWidget(), parent)
        self.assertTrue(control.hasFocus())
        self.assertEqual(control.value(), draft)

    @property
    def controls(self):
        return self.panel.controls

    def test_clean_refresh_retains_actual_epochs_instead_of_an_old_draft(self):
        self.assertEqual(self.controls['epochs'].value(), 300)
        self.center.change('cloud_epochs', 317)
        self.panel.refresh()
        self.assertEqual(self.controls['epochs'].value(), 317)
        self.assertTrue(self.panel.apply_recipe())
        self.assertEqual(self.center.settings.cloud_epochs, 317)

    def test_external_changes_preserve_dirty_draft_and_block_stale_apply(self):
        self.controls['epochs'].setValue(350)
        self.center.change('cloud_epochs', 317)
        self.panel.refresh()
        self.assertEqual(self.controls['epochs'].value(), 350)
        self.assertFalse(self.panel.apply_recipe())
        self.assertFalse(self.panel.apply_button.isEnabled())
        self.assertIn('changed elsewhere', self.panel.message.text())
        self.assertEqual(self.center.settings.cloud_epochs, 317)
        self.panel.reload_current()
        self.assertEqual(self.controls['epochs'].value(), 317)
        self.assertFalse(self.panel._dirty)

    def test_apply_updates_real_cloudsuite_and_roundtrips_the_verified_recipe(self):
        self.controls['epochs'].setValue(337)
        self.controls['learning_rate'].setValue(.0004)
        self.controls['seed'].setText('4294967295')
        self.controls['seed'].textEdited.emit('4294967295')
        self.controls['device'].setText('cuda:1')
        self.controls['device'].textEdited.emit('cuda:1')
        self.assertTrue(self.panel.apply_recipe(), self.panel.message.text())
        self.assertEqual(self.center.settings.cloud_epochs, 337)
        self.assertEqual(self.center.settings.cloud_device, 'cuda:1')
        self.assertEqual(self.center.settings.cloud_recipe_overrides['seed'], 4294967295)
        self.assertEqual(self.center.settings.cloud_recipe_overrides['learning_rate'], .0004)
        destination = Path(self.directory.name)/'recipe.json'
        self.assertTrue(self.panel.export_recipe(destination))
        preset, values = load_recipe(destination)
        self.assertEqual(values['epochs'], 337)
        self.assertEqual(values['seed'], 4294967295)
        self.assertEqual(self.panel.values(), (preset, values))

    def test_invalid_batch_or_seed_never_changes_training_settings(self):
        original = self.center._cloud_suite.draft_overrides()
        self.controls['batch_size'].setValue(0)
        self.assertFalse(self.panel.apply_recipe())
        self.assertEqual(self.center._cloud_suite.draft_overrides(), original)
        self.panel.reload_current()
        self.controls['seed'].setText('not a seed')
        self.controls['seed'].textEdited.emit('not a seed')
        self.assertFalse(self.panel.apply_recipe())
        self.assertEqual(self.center._cloud_suite.draft_overrides(), original)

    def test_validation_override_is_readonly_and_rejected_on_import(self):
        self.assertIsInstance(self.controls['allow_no_validation'], QLabel)
        self.assertNotIsInstance(self.controls['allow_no_validation'], QCheckBox)
        self.assertFalse(self.panel.values()[1]['allow_no_validation'])
        path = Path(self.directory.name)/'bad.json'
        path.write_text(json.dumps({'allow_no_validation': True}))
        self.assertFalse(self.panel.import_recipe(path))
        self.assertFalse(self.panel.values()[1]['allow_no_validation'])

    def test_busy_and_resume_guard_edits_but_allow_recipe_review(self):
        with patch.object(self.center._cloud_suite, 'reason', return_value='Background task is active.'):
            self.panel.refresh()
            self.assertFalse(self.controls['epochs'].isEnabled())
            self.assertFalse(self.panel.import_button.isEnabled())
            self.assertFalse(self.panel.apply_recipe())
        self.center.change('cloud_mode', 'resume')
        self.panel.refresh()
        self.assertFalse(self.controls['epochs'].isEnabled())
        self.assertFalse(self.controls['architecture'].isEnabled())
        self.assertFalse(self.panel.apply_recipe())
        self.assertIn('checkpoint', self.panel.message.text())
        self.assertTrue(self.panel.export_button.isEnabled())

    def test_initial_model_dimensions_survive_import_and_cannot_be_applied_by_bypass(self):
        self.center.change('cloud_mode', 'initialize')
        self.panel.refresh()
        before = {field: self.panel.values()[1][field] for field in MODEL_FIELDS}
        self.assertTrue(all(not self.controls[field].isEnabled() for field in MODEL_FIELDS))
        path = Path(self.directory.name)/'legacy.json'
        save_recipe(path, 'legacy', {'input_size': 640})
        self.assertTrue(self.panel.import_recipe(path), self.panel.message.text())
        self.assertEqual({field: self.panel.values()[1][field] for field in MODEL_FIELDS}, before)
        different = next(self.controls['input_size'].itemData(index)
                         for index in range(self.controls['input_size'].count())
                         if self.controls['input_size'].itemData(index) != before['input_size'])
        self.controls['input_size'].setCurrentIndex(self.controls['input_size'].findData(different))
        self.assertFalse(self.panel.apply_recipe())
        self.assertIn('inherited', self.panel.message.text())

    def test_schema_architecture_enables_only_applicable_fields(self):
        self.assertFalse(self.controls['vertices'].isEnabled())
        self.assertFalse(self.controls['roi_size'].isEnabled())
        self.assertTrue(self.controls['mask_size'].isEnabled())
        control = self.controls['architecture']
        control.setCurrentIndex(control.findData('cloudvision_s1_v2'))
        self.assertTrue(self.controls['vertices'].isEnabled())
        self.assertFalse(self.controls['mask_size'].isEnabled())
        self.assertFalse(self.controls['mask_bce_weight'].isEnabled())
        self.assertTrue(self.controls['contour_edge_weight'].isEnabled())

    def test_preset_choices_survive_refresh_before_selection(self):
        self.panel.preset.showPopup()
        self.settle()
        self.panel.refresh()
        self.assertEqual(self.panel._choice_field, '__preset__')
        self.assertTrue(self.panel._choice_buttons[1].isEnabled())
        self.panel._choice_buttons[1].click()
        self.assertEqual(self.panel.preset.currentData(), 'legacy')
        self.assertIsNone(self.panel._choice_field)

    def test_large_choice_lists_are_paginated_and_select_real_values(self):
        self.panel.resize(420, 501); self.settle()
        self.panel.open_choices('input_size'); self.settle()
        self.assertGreater(self.panel.page_count, 1)
        self.panel.set_page(self.panel.page_count-1)
        self.settle()
        selected = self.panel._choice_buttons[-1]
        selected.click()
        self.assertEqual(self.controls['input_size'].currentData(), 1024)
        self.assertIsNone(self.panel._choice_field)
        self.assertFalse(any(bar.isVisible() for bar in self.panel.findChildren(QScrollBar)))

    def test_narrow_and_large_text_pages_fit_the_available_height(self):
        for scale, width, height in (('1', 420, 501), ('2', 620, 501), ('2', 420, 420)):
            with self.subTest(scale=scale, size=(width, height)):
                self.center._live_owner._scale = scale
                self.panel.setStyleSheet(reference_stylesheet(scale))
                self.panel.resize(width, height)
                self.panel.refresh(); self.settle()
                self.assertEqual(self.panel.width(), width)
                reached = set()
                for page in range(self.panel.page_count):
                    self.panel.set_page(page); self.settle()
                    for name, row in self.panel.rows.items():
                        if row.isVisibleTo(self.panel):
                            reached.add(name)
                            point = row.mapTo(self.panel, QPoint())
                            self.assertGreaterEqual(point.x(), 0, name)
                            self.assertGreaterEqual(point.y(), 0, name)
                            self.assertLessEqual(point.x()+row.width(), self.panel.width(), name)
                            self.assertLessEqual(point.y()+row.height(), self.panel.height(), name)
                self.assertEqual(reached, set(self.controls))

    def test_page_indicator_remains_visible_in_wrapped_navigation(self):
        for scale, width, height in (('1', 760, 501), ('1', 420, 501), ('2', 620, 501), ('2', 420, 420)):
            with self.subTest(scale=scale, size=(width, height)):
                self.center._live_owner._scale=scale
                self.panel.setStyleSheet(reference_stylesheet(scale))
                self.panel.resize(width, height)
                self.panel.refresh(); self.settle()
                for choice in (False, True):
                    if choice: self.panel.open_choices('input_size')
                    self.panel.set_page(self.panel.page_count-1); self.settle()
                    label=self.panel.page_label
                    self.assertTrue(label.isVisibleTo(self.panel))
                    self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
                    point=label.mapTo(self.panel, QPoint())
                    self.assertGreaterEqual(point.x(),0)
                    self.assertLessEqual(point.x()+label.width(),self.panel.width())
                    self.assertLessEqual(point.y()+label.height(),self.panel.height())
                    self.assertIn(f'{self.panel.page_index+1} / {self.panel.page_count}',label.text())
                    if choice:self.panel.close_choices()


if __name__ == '__main__':
    unittest.main()
