"""Regression coverage for the native Control Desk and its startup profile."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))


@contextmanager
def control_desk(root):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication
    import vapor_lock_gui as gui

    environment = {"QT_QPA_PLATFORM": "offscreen", "LOCALAPPDATA": str(root), "APPDATA": str(root)}
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    if os.name == "nt":
        environment["QT_QPA_FONTDIR"] = str(fonts)
    with (patch.dict(os.environ, environment),
          patch.multiple(gui, ROOT=root, PROFILE_DIRECTORY=root / "profiles",
                         INITIALIZATION_DIRECTORY=root / "setup", load_preferred_language=lambda: "en"),
          patch.object(gui.ControlCenter, "register_global_hotkeys")):
        app = QApplication.instance() or QApplication([])
        if os.name == "nt":
            for filename in ("segoeui.ttf", "segoeuib.ttf"):
                QFontDatabase.addApplicationFont(str(fonts / filename))
        app.setFont(QFont("Segoe UI", 11))
        window = gui.ControlCenter()
        try:
            yield app, window
        finally:
            window.hide()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class ControlDeskTests(unittest.TestCase):
    def test_overview_reflows_and_preserves_access_to_session_controls(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QBoxLayout, QLabel, QLineEdit
        from mission_layout import MetricGrid, TaskColumns

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (app, window):
            window.show()
            page = window.pages["overview"]
            viewport = page.viewport()
            for width, height, portrait, overview_fits in (
                (1920, 1009, False, True), (1078, 1870, True, True), (862, 1496, True, True),
                (719, 1247, True, False), (1920, 1009, False, True),
            ):
                with self.subTest(width=width, height=height):
                    window.resize(width, height)
                    for _ in range(6):
                        app.processEvents()
                    self.assertEqual(window.navigation_deck.property("navigationRail"), not portrait)
                    self.assertEqual(window.more_tabs_button.isVisible(), portrait)
                    layout = page.findChild(TaskColumns).layout()
                    expected = QBoxLayout.Direction.TopToBottom if portrait else QBoxLayout.Direction.LeftToRight
                    self.assertEqual(layout.direction(), expected)
                    expected_metrics = 2 if (width, height) == (1078, 1870) else 4
                    self.assertEqual(page.findChild(MetricGrid).columns, expected_metrics)
                    self.assertEqual(page.horizontalScrollBar().maximum(), 0)
                    if overview_fits:
                        self.assertEqual(page.verticalScrollBar().maximum(), 0)
                    action = window.testing_suite_button
                    action_rect = QRect(action.mapTo(viewport, QPoint()), action.size())
                    self.assertTrue(viewport.rect().contains(action_rect))
                    self.assertTrue(window.donation_link.isVisible())
                    self.assertGreaterEqual(page.findChild(QLabel, "pageTitle").font().pixelSize(), 22)
                    self.assertGreaterEqual(window._desk_overview.rates["capture_fps"].font().pixelSize(), 14)
            self.assertEqual(window.local_api_token.echoMode(), QLineEdit.EchoMode.Password)

    def test_startup_applies_the_remembered_profile_before_building_pages(self):
        import vapor_lock_gui as gui

        build_pages = gui.ControlCenter.build_pages
        rendered = []

        def record_build(window):
            rendered.append((window.settings.profile_name, window.settings.capture_fps))
            return build_pages(window)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            profiles = root / "profiles"
            profiles.mkdir()
            preferred = profiles / "previous.json"
            preferred.write_text(json.dumps({"profile_name": "Previous", "capture_fps": 640}), encoding="utf-8")
            (profiles / "default.json").write_text(json.dumps({"profile_name": "Preset"}), encoding="utf-8")
            selection = root / "selection.json"
            selection.write_text(json.dumps({"schema_version": 1, "product_root": str(root),
                                             "profile_path": str(preferred)}), encoding="utf-8")
            with (patch.object(gui.ControlCenter, "build_pages", record_build),
                  patch.object(gui.ControlCenter, "profile_selection_file", return_value=selection),
                  control_desk(root) as (_app, window)):
                self.assertEqual(rendered, [("Previous", 640)])
                self.assertEqual(window._active_profile_path, preferred)
                self.assertEqual(window._desk_overview.rates["capture_fps"].value(), 640)
                self.assertFalse(window.dirty)


class DesktopOverlayTests(unittest.TestCase):
    def test_switch_and_shortcut_control_the_same_live_overlay(self):
        from dataclasses import replace
        from unittest.mock import PropertyMock
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            window.show_page("overlay")
            switch = window.desktop_overlay_switch
            for field in ("desktop_overlay_enabled", "desktop_overlay_visible"):
                self.assertIs(window._discrete_registry.target(f"discrete.{field}.1"), switch)

            engine = window.engine
            engine._settings = replace(window.settings)
            with (patch.object(gui.EngineBridge, "active", new_callable=PropertyMock, return_value=True),
                  patch.object(engine.process, "write", side_effect=len) as write):
                window.update_desktop_overlay()
                self.assertTrue(window.desktop_overlay.isVisible())
                window.hotkey_toggle_overlay()
                self.assertFalse(switch.isChecked())
                self.assertEqual(switch.text(), "Off")
                self.assertFalse(window.settings.desktop_overlay_enabled)
                self.assertFalse(window.settings.desktop_overlay_visible)
                self.assertFalse(window.desktop_overlay.isVisible())
                write.assert_called_once_with(b"overlay_metadata\t0\t1\n")

                write.reset_mock()
                switch.click()
                self.assertEqual(switch.text(), "On")
                self.assertTrue(window.desktop_overlay.isVisible())
                write.assert_called_once_with(b"overlay_metadata\t1\t2\n")

                write.reset_mock()
                engine._api_observations = True
                window.change("desktop_overlay_visible", False)
                self.assertFalse(switch.isChecked())
                self.assertFalse(window.desktop_overlay.isVisible())
                write.assert_called_once_with(b"overlay_metadata\t1\t3\n")

    def test_old_profiles_keep_their_effective_overlay_state(self):
        import vapor_lock_gui as gui

        for enabled in (True, False):
            for visible in (True, False):
                with self.subTest(enabled=enabled, visible=visible):
                    profile = json.dumps({"desktop_overlay_enabled": enabled,
                                          "desktop_overlay_visible": visible}).encode()
                    settings = gui.ControlCenter.prepare_profile_bytes(None, profile)
                    self.assertIs(settings.desktop_overlay_enabled, enabled and visible)
                    self.assertIs(settings.desktop_overlay_visible, enabled and visible)

    def test_fixed_guide_survives_an_idle_screen_but_tracks_and_measured_references_expire(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPixmap
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            overlay = window.desktop_overlay
            settings = gui.Settings(desktop_overlay_enabled=True, desktop_overlay_status=False,
                                    desktop_overlay_labels=False, overlay_fov=True, snap_radius=16,
                                    near_radius=0, acquisition_radius=0, region_width=96, region_height=96)
            frame = dict(capture_left=0, capture_top=0, width=96, height=96, reference_x=48, reference_y=48,
                         emitted_tick_ms=10000, observation_age_ms=0, reference_inside=True,
                         crosshair_detected=False, selected_track=0,
                         tracks=[dict(id=1, x=8, y=12, w=14, h=14, observation_age_ms=0)])

            def screen(tick):
                with patch.object(gui, "native_tick_ms", return_value=tick):
                    canvas = QPixmap(overlay.size())
                    canvas.fill(Qt.GlobalColor.transparent)
                    overlay.render(canvas)
                    return canvas.toImage()

            with patch.object(gui, "native_tick_ms", return_value=10000):
                try:
                    overlay.apply_settings(settings, True)
                    overlay.set_payload(frame)
                    fresh = screen(10000)
                    self.assertGreater(fresh.pixelColor(64, 48).alpha(), 0)
                    self.assertGreater(fresh.pixelColor(8, 20).alpha(), 0)
                    idle = screen(10151)
                    self.assertGreater(idle.pixelColor(64, 48).alpha(), 0)
                    self.assertEqual(idle.pixelColor(8, 20).alpha(), 0)

                    overlay.set_payload(dict(frame, source_boundary=True, reference_inside=False, tracks=[]))
                    self.assertEqual(screen(10000).pixelColor(64, 48).alpha(), 0)

                    settings.crosshair_enabled = True
                    overlay.apply_settings(settings, True)
                    overlay.set_payload(dict(frame, crosshair_detected=True, crosshair_age_ms=0))
                    self.assertGreater(screen(10000).pixelColor(64, 48).alpha(), 0)
                    self.assertEqual(screen(10101).pixelColor(64, 48).alpha(), 0)
                finally:
                    overlay.hide()
