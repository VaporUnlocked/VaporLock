"""Reference assets, native readability, real controls and atmosphere lifecycle."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ui"))

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QToolButton, QWidget

from interface_themes import CONTROL_DESK, CONTROL_DESK_COLORS
from settings_208_style import (BRAND_FAMILY, MONO_FAMILY, UI_FAMILY, ReferenceSlider,
                               VaporBackdrop, asset_path, install_reference_fonts,
                               reference_font, reference_stylesheet)


class ReferenceStyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        install_reference_fonts(cls.application)

    def test_embedded_assets_have_matching_identities_and_font_notices(self):
        record = json.loads(asset_path("REFERENCE_ASSETS.json").read_bytes())
        for row in (*record["fonts"], record["background"], record["backdrop_cache"], *record["switches"]):
            raw = asset_path(row["file"]).read_bytes()
            self.assertEqual(len(raw), row["bytes"])
            self.assertEqual(sha256(raw).hexdigest(), row["sha256"])
        for row in record["fonts"]:
            notice = asset_path(row["license"]).read_text(encoding="utf8")
            self.assertIn("SIL OPEN FONT LICENSE Version 1.1", notice)
            self.assertIn("Copyright", notice)

    def test_reference_families_load_without_system_font_substitution(self):
        families = install_reference_fonts(self.application)
        self.assertEqual(set(families), {UI_FAMILY, MONO_FAMILY, BRAND_FAMILY})
        for family in families:
            self.assertIn(family, QFontDatabase.families())
        self.assertEqual(reference_font("brand", 23).family(), BRAND_FAMILY)
        self.assertTrue(reference_font("brand", 23).italic())
        self.assertEqual(reference_font("mono", 12).pixelSize(), 12)
        self.assertIs(families, install_reference_fonts(self.application))

    def test_fixed_reference_palette_and_text_scale(self):
        self.assertEqual(CONTROL_DESK.canvas, "#050b15")
        self.assertEqual(CONTROL_DESK_COLORS["baby"], "#72e8ff")
        self.assertEqual(CONTROL_DESK_COLORS["ice"], "#f2f8ff")
        ordinary, large = reference_stylesheet("1"), reference_stylesheet("2")
        self.assertIn('font-family:"Inter"', ordinary)
        self.assertIn("font-size:14px;", ordinary)
        self.assertIn("font-size:28px;", large)
        self.assertIn('sans-serif; font-size:15px;',ordinary)
        self.assertIn('sans-serif; font-size:30px;',large)
        self.assertIn("QPushButton#settings208NavButton:checked", ordinary)
        self.assertIn("#2877ff", ordinary)
        self.assertNotIn("#61dfb5", ordinary)

    def test_slider_paint_keeps_native_keyboard_and_signal_behavior(self):
        slider = ReferenceSlider(Qt.Orientation.Horizontal)
        slider.setRange(-50, 150)
        slider.setValue(30)
        slider.resize(210, 28)
        slider.setStyleSheet(reference_stylesheet())
        values = []
        slider.valueChanged.connect(values.append)
        slider.show()
        slider.setFocus()
        self.application.processEvents()
        before = slider.grab().toImage()
        QTest.keyClick(slider, Qt.Key.Key_Right)
        self.assertEqual(slider.value(), 31)
        self.assertEqual(values, [31])
        self.assertFalse(before.isNull())
        self.assertNotEqual(before.pixelColor(12, 13), before.pixelColor(185, 13))
        slider.hide()
        slider.deleteLater()

    def test_short_track_still_paints_the_full_slider_range(self):
        slider = ReferenceSlider(Qt.Orientation.Horizontal)
        slider.setStyleSheet(reference_stylesheet())
        slider.resize(66, 24)
        slider.setValue(slider.minimum())
        low = slider.grab().toImage()
        slider.setValue(slider.maximum())
        high = slider.grab().toImage()
        self.assertGreater(sum(low.pixel(x, 11) != high.pixel(x, 11) for x in range(16, 50)), 12)
        slider.deleteLater()

    def test_style_does_not_reduce_numeric_editor_bounds(self):
        editor = QDoubleSpinBox()
        editor.setRange(-1_000_000, 1_000_000)
        editor.setDecimals(6)
        editor.setStyleSheet(reference_stylesheet())
        editor.setValue(123456.789123)
        self.assertEqual(editor.value(), 123456.789123)
        self.assertEqual(editor.minimum(), -1_000_000)
        self.assertEqual(editor.maximum(), 1_000_000)

    def test_vapor_levels_and_motion_controls_change_real_rendering(self):
        backdrop = VaporBackdrop()
        backdrop.resize(620, 380)
        backdrop.show()
        self.application.processEvents()
        medium = backdrop.grab().toImage()
        backdrop.set_vapor_intensity(3)
        off = backdrop.grab().toImage()
        self.assertNotEqual(medium, off)
        self.assertEqual(off.pixelColor(200, 200).name(), "#040d1f")
        self.assertFalse(backdrop._timer.isActive())
        backdrop.set_vapor_intensity(1)
        backdrop.set_vapor_motion(False)
        self.assertFalse(backdrop._timer.isActive())
        frozen_phase = backdrop._phase
        self.application.processEvents()
        self.assertEqual(backdrop._phase, frozen_phase)
        backdrop.set_vapor_motion(True)
        with patch.object(self.application,'applicationState',return_value=Qt.ApplicationState.ApplicationActive):
            backdrop._refresh_timer()
            self.assertTrue(backdrop._timer.isActive())
            backdrop.set_capture_active(True)
            self.assertTrue(backdrop._timer.isActive())
        self.assertTrue(backdrop.vapor_motion)
        backdrop.hide()
        backdrop.set_capture_active(False)
        self.assertFalse(backdrop._timer.isActive())
        backdrop.deleteLater()

    def test_asset_lookup_cannot_escape_its_owned_directory(self):
        with self.assertRaises(ValueError):
            asset_path("../private.ttf")

    def test_reference_switch_overrides_the_previous_workspace_svg(self):
        from monitoring_styles import monitoring_stylesheet
        root = QWidget()
        root.setStyleSheet(monitoring_stylesheet(None, {}, "1") + reference_stylesheet())
        box = QCheckBox(root)
        box.setProperty("missionSwitch", True)
        box.setChecked(True)
        box.resize(40, 24)
        root.resize(60, 40)
        root.show()
        self.application.processEvents()
        image = box.grab().toImage()
        colors = {image.pixelColor(x, y).name() for x in range(image.width()) for y in range(image.height())}
        self.assertIn("#217dff", colors)
        self.assertNotIn("#61dfb5", colors)
        root.hide()
        root.deleteLater()

    def test_reference_row_reset_and_editor_remain_compact(self):
        from monitoring_styles import monitoring_stylesheet
        for scale in ("1", "1.5", "2"):
            with self.subTest(scale=scale):
                row = QFrame()
                row.setObjectName("settings208FieldRow")
                row.setStyleSheet(monitoring_stylesheet(None, {}, scale) + reference_stylesheet(scale))
                layout = QHBoxLayout(row)
                combo = QComboBox(); combo.addItems(["Linear", "ABCurves continuous"])
                reset = QToolButton(); reset.setObjectName("settings208ResetField"); reset.setText("↺")
                reset.setFixedWidth(19)
                layout.addWidget(combo); layout.addWidget(reset)
                row.show()
                self.application.processEvents()
                self.assertEqual(reset.width(), round(19 * float(scale)))
                self.assertLessEqual(combo.height(), round(24 * float(scale)) + 4)
                self.assertGreaterEqual(combo.height(), combo.fontMetrics().height())
                row.hide()
                row.deleteLater()

    def test_presentation_zoom_renders_larger_native_fonts_without_changing_user_scale(self):
        ordinary=reference_stylesheet('1',visual_scale=1.55)
        self.assertIn('sans-serif; font-size:23px;',ordinary)
        self.assertIn('font-size:22px;',ordinary)
        personal=reference_stylesheet('1.5',visual_scale=1.55)
        self.assertIn('sans-serif; font-size:35px;',personal)
        for invalid in (0,.9,float('inf'),True):
            with self.assertRaises(ValueError):reference_stylesheet('1',visual_scale=invalid)


class ReferenceAssetPackagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "tools"))
        import build_community_bundle as builder
        import export_public_source as exporter
        cls.builder, cls.exporter = builder, exporter

    def test_portable_staging_keeps_fonts_backdrop_notices_and_frozen_locations(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            data = self.builder.settings208_assets_data(target)
            snapshot, destination = data[0]
            self.assertEqual(destination, "assets/settings208")
            self.assertEqual({p.name for p in snapshot.iterdir()}, set(self.builder.SETTINGS208_ASSET_NAMES))
            for path in snapshot.iterdir():
                self.assertEqual(path.read_bytes(), asset_path(path.name).read_bytes())
            self.assertEqual(self.builder.settings208_assets_data(target), data)
            frozen = target / "frozen"
            shutil.copytree(snapshot, frozen / "assets/settings208")
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "_MEIPASS", str(frozen), create=True):
                self.assertEqual(asset_path("Inter-Regular.ttf"), frozen / "assets/settings208/Inter-Regular.ttf")
                self.assertTrue(asset_path("vapor-map.png").is_file())

    def test_staging_rejects_modified_reference_fonts(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            shutil.copytree(ROOT / "assets/settings208", target / "assets/settings208")
            (target / "assets/settings208/Inter-Regular.ttf").write_bytes(b"corrupted font")
            with patch.object(self.builder, "ROOT", target):
                with self.assertRaisesRegex(ValueError, "identity differs"):
                    self.builder.settings208_assets_data(target / "build")

    def test_public_source_retains_real_design_assets_and_regression_tests(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            shutil.copytree(ROOT / "assets/settings208", target / "assets/settings208")
            names = ("tests/test_settings208_style.py", "tests/test_settings208_layout.py",
                     "tests/test_settings208_preview.py", "tests/test_settings208_pages.py",
                     "ui/settings_208_style.py", "ui/settings_208_layout.py")
            for name in names:
                path = target / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("# authored source\n")
            selected = {name for name, _path in self.exporter.select_files(target)}
            expected = {"assets/settings208/" + name for name in self.builder.SETTINGS208_ASSET_NAMES}
            self.assertTrue(expected <= selected)
            self.assertTrue(set(names) <= selected)


if __name__ == "__main__":
    unittest.main()
