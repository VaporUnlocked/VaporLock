"""Native reference illustration and response controls, with no device output."""
from dataclasses import asdict
import json
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QWidget, QScrollArea

from default_profile import DEFAULT_PROFILE_JSON
from numeric_limits import TYPED_LIMITS
from settings208_preview import ResponseIllustration, ResponseDrawer, get_aim_preview
from vapor_lock_gui import RangeControl, Settings


class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def center(self):
        settings = Settings(movement_enabled=True, acquisition_radius=100,
                            retention_radius=140, confidence=.34, gain=1.,
                            deadzone=0, movement_smoothing=0.)
        center = SimpleNamespace(settings=settings, t=lambda text: text, _tuning_locked=False,
                                 _numeric_registry=SimpleNamespace(_control_type=RangeControl, register=Mock()))
        center.change = Mock(side_effect=lambda key, value: setattr(settings, key, value))
        return center

    def clean(self, widget):
        widget.hide()
        widget.close()
        widget.deleteLater()
        self.app.processEvents()

    def test_timer_runs_only_when_visible_and_not_paused(self):
        preview = ResponseIllustration(self.center())
        try:
            self.assertFalse(preview._timer.isActive())
            preview.show()
            self.app.processEvents()
            self.assertTrue(preview._timer.isActive())
            self.assertGreaterEqual(preview._timer.interval(), 34)
            preview.toggle_motion()
            self.assertTrue(preview.paused)
            self.assertFalse(preview._timer.isActive())
            preview.toggle_motion()
            self.assertTrue(preview._timer.isActive())
            preview.hide()
            self.assertFalse(preview._timer.isActive())
        finally:
            self.clean(preview)

    def test_capture_pixel_scale_and_round_trip_match_both_shapes(self):
        center = self.center()
        preview = ResponseIllustration(center)
        try:
            for width, height, radius in ((296, 552, 140), (430, 650, 1000000)):
                preview.resize(width, height)
                center.settings.retention_radius = radius
                for shape in ('circle', 'rectangle'):
                    center.settings.fov_shape = shape
                    rect = preview.ring_rect(100)
                    self.assertAlmostEqual(rect.width(), 200 * preview.pixel_scale())
                    self.assertEqual(rect.width(), rect.height())
                    self.assertEqual(rect.center(), preview.plot_rect().center())
                    point = QPointF(71.25, -32.5)
                    converted = preview.screen_to_world(preview.world_to_screen(point))
                    self.assertAlmostEqual(converted.x(), point.x())
                    self.assertAlmostEqual(converted.y(), point.y())
        finally:
            self.clean(preview)

    def test_clipping_the_panel_out_of_the_viewport_suspends_animation(self):
        parent = QWidget()
        parent.resize(400, 600)
        preview = ResponseIllustration(self.center(), parent)
        preview.resize(296, 552)
        try:
            parent.show()
            self.app.processEvents()
            self.assertTrue(preview._timer.isActive())
            preview.move(0, 800)
            self.app.processEvents()
            preview._tick()
            self.assertFalse(preview._timer.isActive())
            preview.move(0, 0)
            self.app.processEvents()
            self.assertTrue(preview._timer.isActive())
        finally:
            self.clean(parent)

    def test_lock_retention_and_rectangle_distance_use_the_actual_radii(self):
        center = self.center()
        preview = ResponseIllustration(center)
        try:
            preview.resize(296, 552)
            preview.set_target(80., 0.)
            self.assertTrue(preview.locked)
            preview.set_target(120., 0.)
            self.assertTrue(preview.locked)
            preview.set_target(150., 0.)
            self.assertFalse(preview.locked)
            preview.set_target(120., 0.)
            self.assertFalse(preview.locked)
            preview.set_target(80., 80.)
            self.assertFalse(preview.locked)
            center.settings.fov_shape = 'rectangle'
            preview.refresh()
            self.assertTrue(preview.locked)
            center.settings.movement_enabled = False
            preview.refresh()
            self.assertFalse(preview.locked)
        finally:
            self.clean(preview)

    def test_drag_and_simulation_never_change_the_profile(self):
        center = self.center()
        original = asdict(center.settings)
        preview = ResponseIllustration(center)
        try:
            preview.resize(296, 552)
            preview.show()
            self.app.processEvents()
            point = preview.world_to_screen(QPointF(70, 30)).toPoint()
            QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=point)
            QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=point)
            for _ in range(140):
                preview.advance(1 / 30)
            self.assertAlmostEqual(preview.follower.x(), preview.target.x(), delta=.01)
            self.assertAlmostEqual(preview.follower.y(), preview.target.y(), delta=.01)
            self.assertLessEqual(len(preview._trail), 26)
            self.assertEqual(len(preview._errors), 100)
            self.assertEqual(asdict(center.settings), original)
            center.change.assert_not_called()
            self.assertFalse(preview.grab().isNull())
            preview.reset_preview()
            self.assertEqual(preview.follower, QPointF())
            self.assertEqual(len(preview._errors), 0)
            self.assertIsNone(preview._user_target)
        finally:
            self.clean(preview)

    def test_axis_strength_and_pausing_are_effective(self):
        center = self.center()
        center.settings.assistance_x = 0.
        preview = ResponseIllustration(center)
        try:
            preview.set_target(60., 40.)
            for _ in range(40):
                preview.advance(.03)
            self.assertEqual(preview.follower.x(), 0.)
            self.assertGreater(preview.follower.y(), 30)
            preview.toggle_motion()  # clear the dragged target and resume
            preview.toggle_motion()  # pause the illustration
            before = preview.target
            preview.advance(.06)
            self.assertEqual(preview.target, before)
            with self.assertRaises(ValueError):
                preview.set_target(float('nan'), 0)
            with self.assertRaises(ValueError):
                preview.advance(float('inf'))
        finally:
            self.clean(preview)

    def test_actual_timer_animates_and_pause_holds_target_while_follower_settles(self):
        center = self.center()
        center.settings.gain = .2
        preview = ResponseIllustration(center)
        preview.resize(296, 552)
        try:
            preview.show()
            self.app.processEvents()
            before = preview.target
            QTest.qWait(150)
            self.assertNotEqual(preview.target, before)
            self.assertGreaterEqual(len(preview._trail), 2)
            preview.toggle_motion()
            held, follower = preview.target, preview.follower
            before_error = math.hypot((held - follower).x(), (held - follower).y())
            preview.advance(.06)
            after_error = math.hypot((held - preview.follower).x(), (held - preview.follower).y())
            self.assertEqual(preview.target, held)
            self.assertLess(after_error, before_error)
            self.assertIn('paused', preview.accessibleDescription())
            for _ in range(300):
                preview.advance(.06)
            preview._sync_timer()
            self.assertFalse(preview._timer.isActive())
            self.assertEqual(preview.target, held)
            center.change.assert_not_called()
        finally:
            self.clean(preview)

    def test_compact_target_and_error_views_keep_buttons_visible_without_scroll(self):
        center = self.center()
        preview = ResponseIllustration(center)
        preview.set_compact(True)
        try:
            preview.setMinimumSize(0, 0)
            for scale, width, height in (('1', 320, 280), ('2', 592, 378), ('2', 592, 88),
                                         ('1', 690, 252), ('1', 296, 185)):
                center._live_owner = SimpleNamespace(_scale=scale)
                preview.resize(width, height)
                preview.show()
                preview.refresh()
                self.app.processEvents()
                self.assertEqual(preview.view_page_count, 2)
                self.assertFalse(preview.findChildren(QScrollArea))
                for index in range(2):
                    preview.set_view_page(index)
                    self.app.processEvents()
                    self.assertEqual(preview.view_page, index)
                    occupied = [preview.plot_rect().toRect()]
                    for button in (preview.pause_button, preview.reset_button,
                                   preview.view_button, preview.close_button):
                        self.assertTrue(button.isVisible())
                        self.assertTrue(preview.rect().contains(button.geometry()))
                        self.assertFalse(any(r.intersects(button.geometry()) for r in occupied))
                        self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()), button.width())
                        occupied.append(button.geometry())
                    self.assertTrue(preview.rect().contains(preview.plot_rect().toRect()))
                    self.assertFalse(preview.grab().isNull())
                preview.pause_button.click()
                self.assertTrue(preview.paused)
                preview.reset_button.click()
                self.assertFalse(preview.paused)
            center.change.assert_not_called()
        finally:
            self.clean(preview)

    def test_singleton_reuses_state_and_recovers_a_deleted_native_widget(self):
        from shiboken6 import delete
        from PySide6.QtWidgets import QLabel, QPushButton
        from PySide6.QtGui import QImage
        from vapor_lock_gui import FittedPreview
        center = self.center()
        def build_capture_widgets():
            center._fitted_preview = FittedPreview()
            center.policy_preview_status = QLabel('Stopped')
            center.preview_native_button = QPushButton('View at 100%')
        build_capture_widgets()
        first = get_aim_preview(center)
        frame = QImage(30, 20, QImage.Format.Format_RGB32)
        frame.fill(0xffedacbd)
        center._fitted_preview.canvas.set_frame(frame)
        self.assertIs(get_aim_preview(center), first)
        self.assertEqual(get_aim_preview(center).canvas._frame.cacheKey(), frame.cacheKey())
        delete(first)
        build_capture_widgets()
        replacement = get_aim_preview(center)
        try:
            self.assertIsNot(replacement, first)
            self.assertFalse(replacement.isVisible())
            self.assertIs(replacement.canvas, center._fitted_preview.canvas)
            self.assertTrue(replacement.canvas._frame.isNull())
        finally:
            self.clean(replacement)

    def test_drawer_presets_use_defaults_and_a_single_transaction_hook(self):
        center = self.center()
        center.apply_settings208_changes = Mock(side_effect=lambda values: [setattr(center.settings, k, v) for k, v in values.items()])
        drawer = ResponseDrawer(center)
        try:
            self.assertTrue(drawer.apply_preset('Smooth'))
            self.assertEqual((center.settings.gain, center.settings.movement_smoothing, center.settings.response_curve),
                             (.48, .55, 'quadratic'))
            center.apply_settings208_changes.assert_called_once_with({'gain':.48,'movement_smoothing':.55,'response_curve':'quadratic'})
            self.assertTrue(drawer.preset_buttons['Smooth'].isChecked())
            self.assertTrue(drawer.apply_preset('Default'))
            defaults = json.loads(DEFAULT_PROFILE_JSON)
            for key in drawer.PRESET_FIELDS:
                self.assertEqual(getattr(center.settings, key), defaults[key])
            center._numeric_registry.register.assert_not_called()
            center.change.assert_not_called()
        finally:
            self.clean(drawer)

    def test_drawer_curves_numeric_expert_values_and_extra_controls_are_connected(self):
        center = self.center()
        drawer = ResponseDrawer(center)
        try:
            slider = drawer.curve_sliders['gain']
            slider.setValue(round(2.35 * drawer.controls['gain'].scale))
            self.assertAlmostEqual(center.settings.gain, 2.35)
            drawer.controls['gain'].spin.setValue(500.125)
            self.assertAlmostEqual(center.settings.gain, 500.125)
            self.assertEqual(drawer.controls['gain'].spin.value(), 500.125)
            self.assertEqual(slider.value(), slider.maximum())
            drawer.controls['max_step'].spin.setValue(7200)
            self.assertEqual(center.settings.max_step, 7200)
            drawer.controls['fov_shape'].setCurrentIndex(1)
            drawer.controls['manual_target_lock_enabled'].setChecked(True)
            self.assertEqual(center.settings.fov_shape, 'rectangle')
            self.assertTrue(center.settings.manual_target_lock_enabled)
            center._numeric_registry.register.assert_not_called()
        finally:
            self.clean(drawer)

    def test_default_preset_uses_the_centers_canonical_profile_loader(self):
        center = self.center()
        canonical = Settings(gain=.83, movement_smoothing=.17, response_curve='quadratic')
        center.prepare_default_profile = Mock(return_value=canonical)
        drawer = ResponseDrawer(center)
        try:
            self.assertTrue(drawer.apply_preset('Default'))
            center.prepare_default_profile.assert_called_once_with()
            self.assertEqual((center.settings.gain, center.settings.movement_smoothing,
                              center.settings.response_curve), (.83, .17, 'quadratic'))
            for field, control in drawer.controls.items():
                if hasattr(control, 'spin'):
                    self.assertTrue(control.spin.property('settings208CompactNumeric'), field)
        finally:
            self.clean(drawer)

    def test_real_workspace_presets_keep_registry_owners_and_group_undo(self):
        from test_control_desk import control_desk
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (app, center):
            counts = dict(center._numeric_registry._registration_count)
            before = {field: getattr(center.settings, field) for field in ResponseDrawer.PRESET_FIELDS}
            history = len(center._undo_history)
            drawer = ResponseDrawer(center)
            # This standalone test drawer has no QWidget parent; apply the
            # same native theme it inherits inside the real workspace.
            drawer.setStyleSheet(center.styleSheet() + drawer.styleSheet())
            try:
                drawer.resize(382, 549)
                drawer.show()
                app.processEvents()
                self.assertEqual(center._numeric_registry._registration_count, counts)
                original = next(ref() for ref, *_rest in center._numeric_registry._controls['numeric.gain'] if ref() is not None)
                original_parent = original.parentWidget()
                with self.assertRaisesRegex(ValueError, 'original owning layout'):
                    drawer.bind_controls({'gain': original})
                self.assertIs(original.parentWidget(), original_parent)
                self.assertTrue(drawer.apply_preset('Smooth'))
                self.assertEqual(len(center._undo_history), history + 1)
                self.assertEqual(center._undo_history[-1][0], '__settings208_group__')
                self.assertTrue(center.undo_tuning())
                self.assertEqual({field: getattr(center.settings, field) for field in before}, before)
                drawer.refresh()
                app.processEvents()
                self.assertFalse(drawer.findChildren(QScrollArea))
                self.assertEqual(drawer.page_count, 1)
            finally:
                self.clean(drawer)

    def test_drawer_lock_blocks_preset_and_programmatic_proxy_mutations(self):
        center = self.center()
        drawer = ResponseDrawer(center)
        try:
            original = asdict(center.settings)
            center._tuning_locked = True
            drawer.refresh()
            self.assertFalse(drawer.apply_preset('Direct'))
            drawer.controls['gain'].spin.setValue(7.)
            drawer.controls['fov_shape'].setCurrentIndex(1)
            self.assertEqual(asdict(center.settings), original)
            self.assertEqual(drawer.controls['gain'].spin.value(), center.settings.gain)
            center.change.assert_not_called()
        finally:
            self.clean(drawer)

    def test_reusing_original_numeric_control_does_not_double_apply_an_edit(self):
        center = self.center()
        drawer = ResponseDrawer(center)
        original = RangeControl(0., 4., center.settings.gain, 2)
        original.changed.connect(lambda value: center.change('gain', value))
        try:
            drawer.bind_controls({'gain': original})
            self.assertIs(drawer.controls['gain'], original)
            drawer.curve_sliders['gain'].setValue(73)
            center.change.assert_called_once_with('gain', .73)
            self.assertAlmostEqual(center.settings.gain, .73)
            center._numeric_registry.register.assert_not_called()
        finally:
            self.clean(drawer)

    def test_short_drawer_uses_explicit_pages_with_all_controls_reachable(self):
        center = self.center()
        drawer = ResponseDrawer(center)
        drawer.resize(382, 310)
        try:
            drawer.show()
            for _ in range(3):
                self.app.processEvents()
            self.assertLessEqual(drawer.height(), 310)
            self.assertFalse(drawer.findChildren(QScrollArea))
            self.assertGreater(drawer.page_count, 1)
            seen = set()
            for index in range(drawer.page_count):
                drawer.set_page(index)
                self.app.processEvents()
                seen.update(key for key, control in drawer.controls.items() if control.isVisibleTo(drawer))
            self.assertEqual(seen, set(drawer.controls))
            self.assertFalse(drawer.next_button.isEnabled())
            drawer.previous_button.click()
            self.assertEqual(drawer.page_index, drawer.page_count - 2)
            self.assertEqual(center.settings.gain, 1.)
        finally:
            self.clean(drawer)

    def test_refresh_does_not_destroy_uncommitted_numeric_text(self):
        center = self.center()
        drawer = ResponseDrawer(center)
        drawer.resize(382, 549)
        try:
            drawer.show()
            self.app.processEvents()
            spin = drawer.controls['gain'].spin
            spin.setFocus()
            self.app.processEvents()
            spin.lineEdit().setText('3.1415')
            drawer.refresh()
            self.app.processEvents()
            self.assertEqual(spin.lineEdit().text(), '3.1415')
            self.assertEqual(center.settings.gain, 1.)
        finally:
            self.clean(drawer)

    def test_reference_drawer_coordinates_labels_and_typed_number_controls(self):
        drawer = ResponseDrawer(self.center())
        # Match the real ControlCenter parent theme; another test may have
        # intentionally changed QApplication's fallback/system font.
        from settings_208_style import install_reference_fonts, reference_stylesheet
        install_reference_fonts(self.app)
        drawer.setStyleSheet(drawer.styleSheet() + reference_stylesheet())
        drawer.resize(382, 549)
        try:
            drawer.show()
            for _ in range(4):
                self.app.processEvents()
            self.assertTrue(drawer._exact_active)
            self.assertEqual(drawer.page_count, 1)
            self.assertEqual(drawer.heading.geometry().getRect(), (19, 13, 290, 25))
            self.assertEqual(drawer._caption_row.mapTo(drawer, QPoint()).y(), 49)
            self.assertEqual(drawer._items_before[1].mapTo(drawer, QPoint()).y(), 73)
            self.assertEqual(drawer._items_before[1].height(), 52)
            self.assertEqual(drawer.divider.mapTo(drawer, QPoint()).y(), 282)
            for index, ((field, *_rest), wrapper) in enumerate(zip(drawer.CURVES, drawer._curve_panels)):
                self.assertEqual(wrapper.mapTo(drawer, QPoint()).y(), 141 + 69 * (index // 2))
                self.assertEqual(drawer.curve_sliders[field].height(), 38)
                self.assertFalse(drawer._curve_titles[field].wordWrap())
            for index, (field, *_rest) in enumerate(drawer.EXTRAS):
                self.assertEqual(drawer.controls[field].mapTo(drawer, QPoint()).y(), 290 + 31 * index)
            self.assertEqual(drawer._curve_titles['movement_smoothing'].text(), 'Aim smoothing')
            self.assertEqual(drawer._curve_titles['assistance_x'].text(), 'Horizontal strength')
            self.assertEqual(drawer._row_labels['deadzone'].text(), 'Aim dead zone')
            self.assertEqual(drawer._row_labels['max_step'].text(), 'Max step per update')
            self.assertEqual(drawer._row_labels['output_rate'].text(), 'Output frequency')
            for field, control in drawer.controls.items():
                if hasattr(control, 'spin'):
                    self.assertEqual(control.spin.buttonSymbols(), QAbstractSpinBox.ButtonSymbols.NoButtons)
                    self.assertFalse(control.spin.isReadOnly())
                    self.assertGreaterEqual(control.spin.maximum(),
                                            TYPED_LIMITS.get(field, (0, 1_000_000))[1])
            # Resizing away from the reference canvas must preserve every
            # editor and replace the exact view with explicit pages, then back.
            controls = dict(drawer.controls)
            for height, exact in ((310, False), (549, True)):
                drawer.resize(382, height)
                for _ in range(4):
                    self.app.processEvents()
                self.assertEqual(drawer._exact_active, exact)
                self.assertEqual(drawer.controls, controls)
                self.assertLessEqual(drawer.height(), height)
            drawer.controls['gain'].spin.setValue(12345.678901)
            for _ in range(4):
                self.app.processEvents()
            self.assertEqual(drawer.center.settings.gain, 12345.678901)
            self.assertFalse(drawer._exact_active)
            self.assertEqual(drawer.controls['gain'].spin.value(), 12345.678901)
            self.assertFalse(drawer.findChildren(QScrollArea))
        finally:
            self.clean(drawer)


if __name__ == '__main__':
    unittest.main()
