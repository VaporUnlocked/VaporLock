"""Real Qt geometry and command ownership for the reference-native shell."""
from pathlib import Path
import os
import sys
from types import SimpleNamespace
import unittest
import tempfile
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import (QApplication, QBoxLayout, QComboBox, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QScrollArea, QPushButton, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from settings_208_layout import (Settings208Columns, Settings208Drawer,
    Settings208Navigation, install_settings_layout)


class Backdrop(QWidget):
    def set_vapor_intensity(self, value):
        self.intensity = value

    def set_vapor_motion(self, value):
        self.motion = value


class NativeFixture(QMainWindow):
    """Small native command owner with no capture or operating-system output."""
    def __init__(self):
        super().__init__()
        self.layout().setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        self.settings = SimpleNamespace(model_path='models/test.vl', provider='dml', region_width=640, region_height=640)
        self.engine = SimpleNamespace(_active_provider='')
        self.commands = []
        self.workspace_root = Backdrop()
        self.setCentralWidget(self.workspace_root)
        outer = QVBoxLayout(self.workspace_root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.command_bar = QFrame()
        self.command_bar.setObjectName('commandBar')
        header = QGridLayout(self.command_bar)
        self.profile_quick_switch = QComboBox()
        self.profile_quick_switch.addItem('default')
        header.addWidget(self.profile_quick_switch, 0, 0)
        self.undo_button = QToolButton()
        self.undo_button.clicked.connect(lambda: self.commands.append('undo'))
        self.save_button = QToolButton()
        self.save_button.clicked.connect(lambda: self.commands.append('save'))
        self.desk_session_actions = QWidget()
        actions = QHBoxLayout(self.desk_session_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        self.start_button = QPushButton('Start session')
        self.stop_button = QPushButton('Stop')
        self.start_button.clicked.connect(lambda: self.commands.append('start'))
        self.stop_button.clicked.connect(lambda: self.commands.append('stop'))
        actions.addWidget(self.start_button)
        actions.addWidget(self.stop_button)
        outer.addWidget(self.command_bar)
        self.native_workspace = QWidget()
        workspace = QVBoxLayout(self.native_workspace)
        workspace.setContentsMargins(0, 0, 0, 0)
        workspace.setSpacing(0)
        shell = QWidget()
        self._workspace_shell_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, shell)
        self._workspace_shell_layout.setContentsMargins(0, 0, 0, 0)
        self.navigation_deck = QWidget()
        self._workspace_shell_layout.addWidget(self.navigation_deck)
        self.stack = QStackedWidget()
        self.stack.addWidget(QWidget())
        self._workspace_shell_layout.addWidget(self.stack, 1)
        workspace.addWidget(shell, 1)
        footer = QFrame()
        footer.setObjectName('monitoringFooter')
        row = QHBoxLayout(footer)
        self.community_link = QLabel('Community')
        self.donation_link = QLabel('Donate')
        row.addWidget(self.community_link)
        row.addWidget(self.donation_link)
        workspace.addWidget(footer)
        outer.addWidget(self.native_workspace, 1)

    def open_profile(self):
        self.commands.append('import')

    def save_profile_as(self):
        self.commands.append('save-copy')

    def export_settings208_profile(self):
        self.commands.append('export')


class ReferenceLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.preferences = Path(temporary.name) / 'interface-preferences.json'
        patched = patch('localization.preference_path', return_value=self.preferences)
        patched.start()
        self.addCleanup(patched.stop)

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def close(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_navigation_keeps_exact_route_and_changes_only_after_activation(self):
        widget = Settings208Navigation()
        self.addCleanup(self.close, widget)
        received = []
        widget.routeRequested.connect(received.append)
        widget.set_routes([('settings208.aim', 'Aim assist'), ('settings208.capture', 'Capture', 'image', True)])
        widget.set_current_route('settings208.capture')
        self.assertEqual(received, [])
        self.assertTrue(widget.buttons['settings208.capture'].isChecked())
        widget.buttons['settings208.aim'].click()
        self.assertEqual(received, ['settings208.aim'])
        widget.set_compact(True)
        widget.compact.setCurrentIndex(widget.compact.findData('settings208.aim'))
        self.assertEqual(received[-1], 'settings208.aim')

    def test_reference_navigation_has_twenty_rows_and_no_scroll_area(self):
        from settings_208_style import install_reference_fonts, reference_stylesheet
        install_reference_fonts(self.app)
        navigation = Settings208Navigation()
        self.addCleanup(self.close, navigation)
        navigation.setStyleSheet(reference_stylesheet('1'))
        routes = [('settings208.' + str(i), ('Motion prediction' if i == 6 else 'Object detection' if i == 5 else 'Section ' + str(i)), 'gear', i in (8, 14)) for i in range(20)]
        routes += [('profiles', 'Profiles & Auto-Tune'), ('diagnostics', 'Diagnostics')]
        navigation.set_routes(routes)
        navigation.resize(142, 572)
        navigation.show()
        self.settle()
        self.assertEqual(len(navigation.buttons), 20)
        self.assertEqual(navigation.findChildren(QScrollArea), [])
        self.assertEqual(navigation._page_count, 1)
        self.assertEqual(sum(button.isVisible() for button in navigation.buttons.values()), 20)
        first, last = list(navigation.buttons.values())[0], list(navigation.buttons.values())[-1]
        self.assertEqual(first.mapTo(navigation, first.rect().topLeft()).y(), 14)
        self.assertEqual(last.mapTo(navigation, last.rect().topLeft()).y(), 528)
        self.assertEqual(last.height(), 25)
        for button in navigation.buttons.values():
            self.assertLessEqual(button.sizeHint().width(), button.width(), button.text())

    def test_shell_keeps_original_commands_and_donation_visible_at_supported_sizes(self):
        center = NativeFixture()
        self.addCleanup(self.close, center)
        center.resize(1100, 650)
        original_stop = center.stop_button
        original_profile = center.profile_quick_switch
        controller = install_settings_layout(center, [('settings208.aim', 'Aim assist'), ('profiles', 'Profiles')])
        center.show()
        for width, height in ((1920, 1080), (1100, 650), (1080, 1800), (720, 1000), (620, 460)):
            with self.subTest(size=(width, height)):
                center.resize(width, height)
                controller.arrange()
                self.settle()
                self.assertIs(center.stop_button, original_stop)
                self.assertIs(center.profile_quick_switch, original_profile)
                for widget in (center.stop_button, center.start_button, center.donation_link,
                               controller.import_button, controller.export_button, controller.save, controller.undo):
                    self.assertTrue(widget.isVisible(), widget.objectName())
                    position = widget.mapTo(center, widget.rect().topLeft())
                    self.assertGreaterEqual(position.x(), 0, widget.objectName())
                    self.assertGreaterEqual(position.y(), 0, widget.objectName())
                    self.assertLessEqual(position.x() + widget.width(), center.width(), widget.objectName())
                    self.assertLessEqual(position.y() + widget.height(), center.height(), widget.objectName())
        controller.undo.click()
        controller.import_button.click()
        controller.export_button.click()
        controller.save.click()
        center.stop_button.click()
        self.assertEqual(center.commands, ['undo', 'import', 'export', 'save', 'stop'])
        self.assertIs(install_settings_layout(center), controller)

    def test_accessibility_font_scaling_wraps_commands_without_hiding_stop_or_donation(self):
        from settings_208_style import install_reference_fonts, reference_stylesheet
        install_reference_fonts(self.app)
        center = NativeFixture()
        self.addCleanup(self.close, center)
        center.resize(620, 640)
        controller = install_settings_layout(center, [('settings208.aim', 'Aim assist'), ('profiles', 'Profiles & Auto-Tune')])
        center.show()
        for scale in ('1', '1.5', '2'):
            with self.subTest(scale=scale):
                center._live_owner = SimpleNamespace(_scale=scale)
                center.setStyleSheet(reference_stylesheet(scale))
                controller._mode = None
                controller.arrange()
                self.settle()
                for widget in (center.stop_button, center.donation_link, controller.import_button,
                               controller.export_button, controller.save):
                    p = widget.mapTo(center, widget.rect().topLeft())
                    self.assertTrue(widget.isVisible())
                    self.assertGreaterEqual(p.x(), 0)
                    self.assertLessEqual(p.x() + widget.width(), center.width())
                    self.assertLessEqual(p.y() + widget.height(), center.height())

    def test_reference_header_uses_spare_gap_for_native_session_icons(self):
        from PySide6.QtTest import QTest
        from settings_208_style import install_reference_fonts, reference_stylesheet
        from mission_icons import icon
        install_reference_fonts(self.app)
        center = NativeFixture()
        center.setStyleSheet(reference_stylesheet('1'))
        center.save_button.setIcon(icon('save'))
        center.undo_button.setIcon(icon('undo'))
        self.addCleanup(self.close, center)
        center.settings.profile_name = 'default'
        center.resize(1100, 650)
        original_stop = center.stop_button
        controller = install_settings_layout(center, [('settings208.aim', 'Aim assist'), ('profiles', 'Profiles')])
        center.show(); center.activateWindow(); self.settle()
        self.assertGreaterEqual(controller.profile.width(), 140)
        self.assertGreaterEqual(controller.search.width(), 130)
        header_widgets = (controller.profile, controller.search, controller.session, controller.commands)
        for previous, following in zip(header_widgets, header_widgets[1:]):
            self.assertLessEqual(previous.mapTo(center, previous.rect().topRight()).x(),
                                 following.mapTo(center, following.rect().topLeft()).x())
        self.assertEqual(center.profile_quick_switch.currentText(), 'default')
        for button in (controller.manage_profile, *controller._reference_commands):
            self.assertLessEqual(button.sizeHint().width(), button.width(), button.text())
        self.assertEqual(center.stop_button.text(), '')
        self.assertIs(center.stop_button, original_stop)
        self.assertEqual(center.stop_button.size().width(), 28)
        self.assertEqual(center.stop_button.accessibleName(), 'Stop')
        self.assertIn('Ctrl+Shift+F12', center.stop_button.toolTip())
        center.stop_button.setFocus(); self.settle()
        QTest.keyClick(center.stop_button, Qt.Key.Key_Space)
        self.assertEqual(center.commands, ['stop'])

    def test_visual_zoom_scales_whole_composition_without_changing_text_preference(self):
        from unittest.mock import Mock
        from settings_208_geometry import effective_scale
        center = NativeFixture()
        self.addCleanup(self.close, center)
        center._live_owner = SimpleNamespace(_scale='1.25')
        center.apply_ui_appearance = Mock()
        center.resize(1100, 650)
        controller = install_settings_layout(center, [('settings208.aim', 'Aim assist')])
        center.show(); self.settle()
        center.apply_ui_appearance.reset_mock()
        center.resize(1920, 1009)
        self.settle()
        self.assertAlmostEqual(center._settings208_visual_scale, 1009 / 650, places=4)
        self.assertAlmostEqual(effective_scale(center), 1.25 * 1009 / 650, places=4)
        self.assertEqual(center._live_owner._scale, '1.25')
        self.assertGreater(center.apply_ui_appearance.call_count, 0)
        self.assertFalse(controller._appearance_timer.isActive())
        self.assertAlmostEqual(controller.brand.width() / 129, effective_scale(center), places=2)
        center.resize(1080, 1920)
        self.settle()
        self.assertAlmostEqual(center._settings208_visual_scale, 1080 / 650, places=4)
        self.assertEqual(center._live_owner._scale, '1.25')

    def test_footer_reports_actual_values_and_changes_real_backdrop_controls(self):
        center = NativeFixture()
        self.addCleanup(self.close, center)
        controller = install_settings_layout(center)
        self.assertIn('test.vl', controller.model_status.text())
        self.assertIn('DirectML', controller.engine_status.text())
        self.assertIn('640 × 640', controller.capture_status.text())
        center._last_output_data = {'capture_width': 1920, 'capture_height': 1080}
        center.engine._active_provider = 'trt'
        controller.refresh()
        self.assertIn('1920 × 1080', controller.capture_status.text())
        self.assertIn('TensorRT', controller.engine_status.text())
        controller.cycle_vapor_intensity()
        self.assertEqual(center.workspace_root.intensity, 2)
        controller.toggle_vapor_motion()
        self.assertFalse(center.workspace_root.motion)
        controller.set_help('Aim strength', 'Fraction corrected at the reference rate.')
        self.assertEqual(controller.status_stack.currentIndex(), 1)
        controller.set_help()
        self.assertEqual(controller.status_stack.currentIndex(), 0)

    def test_inline_search_shortcuts_leave_text_editors_and_escape_behavior_intact(self):
        from PySide6.QtTest import QTest
        center = NativeFixture()
        self.addCleanup(self.close, center)
        center.resize(1000, 700)
        controller = install_settings_layout(center)
        editor = QLineEdit(center.stack.currentWidget())
        center.show()
        center.activateWindow()
        self.settle()
        editor.setFocus()
        self.settle()
        QTest.keyClicks(editor, '/')
        self.assertEqual(editor.text(), '/')
        QTest.keyClick(editor, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(editor.hasFocus())
        center.stop_button.setFocus()
        self.settle()
        QTest.keyClick(center.stop_button, Qt.Key.Key_Slash)
        self.assertTrue(controller.search.hasFocus())
        controller.search.setText('aim')
        QTest.keyClick(controller.search, Qt.Key.Key_Escape)
        self.assertEqual(controller.search.text(), '')
        controller.preview_button.setChecked(True)
        center.stop_button.setFocus()
        QTest.keyClick(center.stop_button, Qt.Key.Key_Escape)
        self.assertFalse(controller.preview_button.isChecked())

    def test_save_shortcut_commits_current_text_and_undo_keeps_editor_ownership(self):
        from PySide6.QtTest import QTest
        center = NativeFixture()
        self.addCleanup(self.close, center)
        controller = install_settings_layout(center)
        editor = QLineEdit(center.stack.currentWidget())
        editor.editingFinished.connect(lambda: center.commands.append('commit:' + editor.text()))
        center.show(); center.activateWindow(); self.settle()
        editor.setFocus(); self.settle()
        QTest.keyClicks(editor, 'abc')
        QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertNotIn('undo', center.commands)
        QTest.keyClick(editor, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(center.commands[-1], 'save')
        self.assertTrue(center.commands[-2].startswith('commit:'))
        center.stop_button.setFocus(); self.settle()
        QTest.keyClick(center.stop_button, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(center.commands[-1], 'undo')

    def test_unsaved_working_profile_name_preserves_empty_catalog_identity_and_native_gates(self):
        center = NativeFixture()
        self.addCleanup(self.close, center)
        center.settings.profile_name = 'My optic'
        center.dirty = True
        center.profile_quick_switch.setEnabled(False)
        controller = install_settings_layout(center)
        self.assertEqual(center.profile_quick_switch.currentText(), 'My optic *')
        self.assertIsNone(center.profile_quick_switch.currentData())
        self.assertIn('Not saved yet', center.profile_quick_switch.toolTip())
        self.assertFalse(center.profile_quick_switch.isEnabled())
        center.dirty = False
        controller.refresh()
        self.assertEqual(center.profile_quick_switch.currentText(), 'My optic')
        self.assertIsNone(center.profile_quick_switch.currentData())

    def test_effect_preferences_round_trip_without_replacing_other_preferences(self):
        import json
        self.preferences.write_text(json.dumps({'language': 'fr', 'textScale': '1.5'}))
        center = NativeFixture()
        self.addCleanup(self.close, center)
        first = install_settings_layout(center)
        first.cycle_vapor_intensity()
        first.toggle_vapor_motion()
        payload = json.loads(self.preferences.read_text())
        self.assertEqual(payload['language'], 'fr')
        self.assertEqual(payload['textScale'], '1.5')
        other = NativeFixture()
        self.addCleanup(self.close, other)
        second = install_settings_layout(other)
        self.assertEqual((second._intensity, second._motion), (2, False))

    def test_external_drawer_keeps_page_owned_reference_coordinates(self):
        page = QWidget()
        self.addCleanup(self.close, page)
        page.resize(925, 650)
        columns = Settings208Columns(page)
        columns.setProperty('settings208ExternalDrawer', True)
        columns.setGeometry(0, 46, 925, 560)
        columns.addWidget(QLabel('Aim activation'))
        drawer = Settings208Drawer('Aim tuning')
        drawer.setProperty('settings208DrawerWidth', 382)
        columns.set_drawer(drawer)
        drawer.setGeometry(543, 11, 382, 549)
        page.show()
        columns.arrange()
        self.settle()
        self.assertIs(drawer.parentWidget(), page)
        self.assertEqual((drawer.x(), drawer.y(), drawer.width(), drawer.height()), (543, 11, 382, 549))
        self.assertEqual(columns._items[0].width(), 374)
        self.assertLessEqual(sum(item.width() for item in columns._items), columns.width())
        columns.arrange()
        self.assertEqual((drawer.x(), drawer.y()), (543, 11))

    def test_columns_keep_native_drawer_content_and_reflow_without_sideways_scroll(self):
        columns = Settings208Columns()
        self.addCleanup(self.close, columns)
        for title in ('Aim activation', 'Aim movement'):
            panel = QLabel(title)
            panel.setMinimumHeight(60)
            columns.addWidget(panel)
        drawer = Settings208Drawer('Aim preview', QLabel('Existing preview'))
        drawer.setProperty('settings208DrawerWidth', 382)
        columns.set_drawer(drawer)
        columns.resize(925, 700)
        columns.show()
        columns.arrange()
        self.settle()
        self.assertEqual(columns.layout().getItemPosition(columns.layout().indexOf(drawer))[1], 2)
        self.assertGreater(drawer.width(), columns.width() * .35)
        self.assertLess(drawer.width(), columns.width() * .5)
        self.assertEqual(drawer.geometry().right(), columns.width() - 1)
        columns.resize(520, 1000)
        columns.arrange()
        self.settle()
        self.assertEqual(columns.layout().getItemPosition(columns.layout().indexOf(drawer))[1], 0)
        drawer.close_button.click()
        self.assertTrue(drawer.isHidden())


if __name__ == '__main__':
    unittest.main()
