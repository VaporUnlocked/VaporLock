"""Source selectors and one animated Aim preview, without live video surfaces."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'ui')]
from test_control_desk import control_desk
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPushButton, QScrollArea, QWidget


class Settings208CapturePanelTests(unittest.TestCase):
    @staticmethod
    def settle(app):
        for _ in range(10):
            app.processEvents()

    def assert_inside(self, card, widget, context):
        self.assertTrue(widget.isVisible(), (context, widget.objectName(), 'hidden'))
        rectangle = QRect(widget.mapTo(card, QPoint()), widget.size())
        self.assertTrue(card.rect().contains(rectangle),
                        (context, type(widget).__name__, widget.objectName(), rectangle, card.rect()))

    def test_empty_preview_honors_a_small_explicit_height_budget(self):
        from PySide6.QtWidgets import QApplication
        from vapor_lock_gui import FittedPreview
        app = QApplication.instance() or QApplication([])
        fitted = FittedPreview()
        try:
            fitted.resize(400, 150)
            fitted.show()
            for budget in (118, 80, 36):
                fitted.height_limit = budget
                fitted.fit_frame()
                self.settle(app)
                self.assertEqual(fitted.height(), budget)
                self.assertEqual(fitted.canvas.height(), budget)
        finally:
            fitted.close()
            fitted.deleteLater()

    def test_source_selectors_fit_all_sizes_with_single_global_aim_preview(self):
        with (tempfile.TemporaryDirectory() as tmp,
              patch('video_input_ui.CaptureSourceControls.refresh_windows'),
              patch('video_input_ui.CaptureSourceControls.refresh_devices'),
              control_desk(Path(tmp)) as (app, center)):
            center.show()
            center.show_page('settings208.capture')
            center._settings208_pages.toggle_preview(True)
            page = center._settings208_pages.pages['settings208.capture']
            helper = page.capture_panel
            card = helper.card
            from settings208_preview import get_aim_preview
            native_preview = center._shared_preview_shell
            preview = get_aim_preview(center)
            seen = set()
            for scale in ('1', '2'):
                center._live_owner._scale = scale
                center.apply_ui_appearance()
                center._settings208_layout._mode = None
                for width, height in ((1100, 650), (620, 900), (900, 620)):
                    center.resize(width, height)
                    card.setProperty('settings208PanelCollapsed', False)
                    card.setProperty('settings208PanelExplicit', True)
                    for source in ('desktop', 'window', 'device', 'file'):
                        center.change('capture_source', source)
                        center.capture_input.sync()
                        page.pager.arrange()
                        page.place_preview()
                        self.settle(app)
                        context = scale, width, height, source
                        self.assertIs(center._shared_preview_shell, native_preview)
                        self.assertFalse(card.findChildren(QScrollArea), context)
                        self.assert_inside(page, card, context)
                        selector_seen = source == 'desktop'
                        for index in range(helper.page_count):
                            helper.set_page(index)
                            self.settle(app)
                            self.assert_inside(card, helper.close, context)
                            for widget in card.findChildren(QWidget):
                                if isinstance(widget, (QComboBox, QLineEdit, QPushButton, QLabel)) and widget.isVisible():
                                    self.assert_inside(card, widget, context)
                            self.assertFalse(native_preview.isVisible(), context)
                            self.assertFalse(card.isAncestorOf(center.policy_preview_view), context)
                            self.assertIs(helper.preview, preview)
                            self.assertIs(center._settings208_pages.preview, preview)
                            self.assertFalse(card.isAncestorOf(preview), context)
                            if helper.hint.isVisible():
                                self.assert_inside(card, helper.hint, context)
                            else:
                                self.assertIn('Aim preview', helper.title.toolTip())
                            panel = helper.panels.get(source)
                            if panel is not None and panel.isVisible():
                                selector_seen = True
                                self.assert_inside(card, panel, context)
                        self.settle(app)
                        self.assertFalse(helper._timer.isActive(), context)
                        self.assertTrue(selector_seen, context)
                        seen.add(context)
            self.assertEqual(len(seen), 24)

    def test_source_callbacks_keep_one_live_preview_and_native_snapshot_action(self):
        with (tempfile.TemporaryDirectory() as tmp,
              patch('video_input_ui.CaptureSourceControls.refresh_windows') as windows,
              patch('video_input_ui.CaptureSourceControls.refresh_devices') as devices,
              control_desk(Path(tmp)) as (app, center)):
            center.resize(1100, 650)
            center.show()
            center.show_page('settings208.capture')
            center._settings208_pages.toggle_preview(True)
            page = center._settings208_pages.pages['settings208.capture']
            helper = page.capture_panel
            original = center._shared_preview_shell
            source = center.capture_input
            source.source.setCurrentIndex(source.source.findData('window'))
            self.settle(app)
            self.assertEqual(center.settings.capture_source, 'window')
            self.assertTrue(source.window_panel.isVisible())
            source.refresh_window_button.click()
            self.assertTrue(windows.called)
            source.source.setCurrentIndex(source.source.findData('device'))
            self.settle(app)
            self.assertEqual(center.settings.capture_source, 'device')
            source.refresh_button.click()
            self.assertTrue(devices.called)
            source.source.setCurrentIndex(source.source.findData('file'))
            self.settle(app)
            self.assertTrue(source.file_panel.isVisible())
            # The existing Browse callback still opens the original picker.
            import video_input_ui
            with patch.object(video_input_ui.QFileDialog, 'getOpenFileName',
                              return_value=('C:/example/test.mp4', '')):
                browse = source.file_panel.findChildren(QPushButton)[0]
                browse.click()
            self.assertEqual(center.settings.video_file, 'C:/example/test.mp4')
            frame = QImage(640, 640, QImage.Format.Format_RGB32)
            frame.fill(0xff225588)
            center.policy_preview_view.set_frame(frame)
            self.settle(app)
            self.assertEqual(center.policy_preview_view.width(), center.policy_preview_view.height())
            center.show_page('overview')
            self.settle(app)
            self.assertIsNot(original.parentWidget(), helper.card)
            helper.queue()
            self.settle(app)
            self.assertIsNot(original.parentWidget(), helper.card)
            center.show_page('settings208.capture')
            page.pager.arrange()
            page.place_preview()
            self.settle(app)
            self.assertFalse(original.isVisible())
            self.assertIsNot(original.parentWidget(), helper.card)
            self.assertIs(center._shared_preview_shell, original)
            from settings208_preview import get_aim_preview
            self.assertIs(helper.preview, get_aim_preview(center))
            self.assertFalse(helper.card.isAncestorOf(helper.preview))
            center._settings208_pages.toggle_preview(False)
            helper.attach()
            self.settle(app)
            self.assertFalse(helper.preview.isVisible())
            self.assertFalse(original.isVisible())
            self.assertTrue(helper.hint.isVisible())
            # Exercise the actual existing native-resolution action using a
            # generated frame, without starting capture or touching a device.
            import vapor_lock_gui as gui
            center._last_preview_frame = frame
            center.preview_native_button.setEnabled(True)
            center.open_native_preview()
            self.settle(app)
            dialogs = [dialog for dialog in center.findChildren(gui.QDialog)
                       if dialog.isVisible() and '100%' in dialog.windowTitle()]
            self.assertEqual(len(dialogs), 1)
            native_canvas = dialogs[0].findChild(gui.PreviewCanvas)
            self.assertTrue(native_canvas._native_pixels)
            self.assertEqual(native_canvas._frame, frame)
            self.assertEqual(native_canvas.size(), frame.size())
            dialogs[0].close()


if __name__ == '__main__':
    unittest.main()
