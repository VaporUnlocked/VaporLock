"""Reference pages exercise actual profile/validation commands without device output."""
from copy import deepcopy
from dataclasses import asdict, fields
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch, PropertyMock

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'ui')]
from test_control_desk import control_desk
from settings_208_catalog import ALIASES, CHOICES, SECTION_FIELDS
from settings_208_pages import ROUTES, SECTION_ORDER
import vapor_lock_gui as gui


class Settings208PagesTests(unittest.TestCase):
    @staticmethod
    def settle(app):
        for _ in range(6): app.processEvents()

    def test_all_current_settings_are_covered_without_retired_account_controls(self):
        reference = {name for group in SECTION_FIELDS.values() for name in group}
        self.assertTrue({field.name for field in fields(gui.Settings)} <= reference)
        self.assertFalse(any(name.startswith('ultralytics_') for name in reference))
        self.assertEqual(CHOICES['response_curve'], ['linear', 'quadratic', 'abcurves'])
        self.assertEqual(len(SECTION_ORDER), 15)

    def test_every_reference_page_builds_without_mutating_profile_or_registry(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            before = asdict(center.settings)
            numeric = deepcopy(center._numeric_registry._registration_count)
            for route, *_ in ROUTES:
                center.show_page(route)
                app.processEvents()
                self.assertIs(center.stack.currentWidget(), center._settings208_pages.pages[route])
            self.assertEqual(asdict(center.settings), before)
            self.assertEqual(center._numeric_registry._registration_count, numeric)

    def test_numeric_and_discrete_edits_use_actual_profile_handlers(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            page = center._settings208_pages
            gain = page.control('gain')
            gain.spin.setValue(5.123456)
            self.assertEqual(center.settings.gain, 5.123456)
            self.assertGreater(gain.spin.value(), gain.slider.maximum() / gain.scale)
            runs = page.control('dataset_max_images', 'Collection')
            runs.spin.setValue(125)
            self.assertEqual(center.settings.dataset_max_images, 125)
            curve = page.control('response_curve')
            curve.setCurrentIndex(curve.findData('abcurves'))
            self.assertEqual(center.settings.response_curve, 'abcurves')
            restored = center.prepare_profile_bytes(json.dumps(center.portable_profile(center.settings)).encode())
            self.assertEqual((restored.gain, restored.dataset_max_images, restored.response_curve),
                             (5.123456, 125, 'abcurves'))

    def test_search_choices_and_changed_filter_apply_actual_settings(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            pages = center._settings208_pages
            pages.filter('abcurves')
            results = [row for row in pages.search_page.rows if not row.isHidden()]
            self.assertIn('response_curve', [row.field for row in results])
            center.show_page('settings208.motion')
            row = next(row for row in pages.pages['settings208.motion'].rows if row.field == 'response_curve')
            pages.show_choices(row)
            self.assertIsNotNone(pages.choice_state)
            pages.choose(row, 'abcurves')
            self.assertEqual(center.settings.response_curve, 'abcurves')
            self.assertIsNone(pages.choice_state)
            page = pages.pages['settings208.motion']
            page.changed_only.setChecked(True)
            self.assertFalse(row.isHidden())
            pages.filter('max_missed')
            self.assertIn('track_retention_ms', [row.field for row in pages.search_page.rows if not row.isHidden()])

    def test_export_is_a_copy_and_preserves_active_profile_and_dirty_state(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            destination = Path(tmp) / 'exported.json'
            center.change('gain', .72)
            active, dirty = center._active_profile_path, center.dirty
            with patch.object(gui.QFileDialog, 'getSaveFileName', return_value=(str(destination), 'JSON')):
                self.assertTrue(center.export_settings208_profile())
            self.assertEqual(center._active_profile_path, active)
            self.assertEqual(center.dirty, dirty)
            self.assertEqual(json.loads(destination.read_text())['gain'], .72)

    def test_grouped_preset_undo_rebuilds_reference_pages_and_keeps_shell(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            before = {key: getattr(center.settings, key) for key in ('gain', 'movement_smoothing', 'response_curve')}
            shell = center._settings208_layout
            self.assertTrue(center.apply_settings208_changes({'gain': .48, 'movement_smoothing': .55, 'response_curve': 'quadratic'}))
            self.assertEqual(len(center._undo_history), 1)
            self.assertTrue(center.undo_tuning())
            app.processEvents()
            self.assertIs(center._settings208_layout, shell)
            self.assertEqual({key: getattr(center.settings, key) for key in before}, before)
            self.assertEqual(center.current_route, 'settings208.aim')
            self.assertIs(center.stack.currentWidget(), center._settings208_pages.pages['settings208.aim'])

    def test_capture_keeps_session_picker_and_uses_live_detection_dock(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.show()
            center.show_page('settings208.capture')
            center._settings208_pages.toggle_preview(True)
            self.settle(app)
            page = center._settings208_pages.pages['settings208.capture']
            self.assertTrue(page.isAncestorOf(center.capture_input.window))
            self.assertTrue(page.isAncestorOf(center.capture_input.device))
            self.assertIs(page._settings208_preview_panel, center._settings208_pages.preview)
            self.assertIs(center.policy_preview_view, page._settings208_preview_panel.canvas)
            self.assertTrue(center.policy_preview_view.isVisible())
            self.assertFalse(center._shared_preview_shell.isVisible())
            center.show_page('overview')
            self.settle(app)
            self.assertFalse(center._shared_preview_shell.isVisible())
            center.show_page('settings208.capture')
            center.update_live_preview_placement()
            self.assertFalse(center._shared_preview_shell.isVisible())
            self.assertEqual(center.current_page, 'capture')

    def test_aim_preview_receives_native_pixels_and_png_across_routes_and_clears_stale_frames(self):
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QImage
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.resize(1100, 650)
            center.show()
            self.settle(app)
            shell = center._settings208_layout
            pages = center._settings208_pages
            native = center.policy_preview_view
            engine = center.engine
            shell.preview_button.click()
            self.settle(app)
            dock = pages.preview
            self.assertIs(dock.canvas, native)
            self.assertIs(dock.snapshot, center.preview_native_button)
            self.assertFalse(dock.snapshot.isEnabled())
            self.assertFalse(engine.active)
            frame = QImage(320, 180, QImage.Format.Format_RGB32)
            frame.fill(0xff115588)
            frame.setPixel(42, 60, 0xffffeedd)
            with (patch.object(type(engine), 'active', new_callable=PropertyMock, return_value=True),
                  patch.object(engine, '_has_telemetry', True)):
                engine._preview_observed_at = time.monotonic()
                engine.preview_pixels.emit(frame)
                self.assertEqual(dock.canvas._frame.cacheKey(), center._last_preview_frame.cacheKey())
                self.assertEqual(dock.canvas._frame.pixel(42, 60), 0xffffeedd)
                self.assertTrue(dock.snapshot.isEnabled())
                self.assertTrue(dock.canvas.isVisible())
                self.assertAlmostEqual(dock.canvas.width()/dock.canvas.height(), 16/9, delta=.02)
                dock.close_button.click()
                self.assertFalse(shell.preview_button.isChecked())
                self.assertFalse(dock.isVisible())
                self.assertTrue(center.settings.preview_enabled)
                png = QBuffer()
                png.open(QIODevice.OpenModeFlag.WriteOnly)
                square = QImage(240, 240, QImage.Format.Format_RGB32)
                square.fill(0xff17c571)
                self.assertTrue(square.save(png, 'PNG'))
                png.close()
                engine._preview_observed_at = time.monotonic()
                engine.preview.emit(bytes(png.data()), 240, 240)
                shell.preview_button.click()
                self.assertEqual(dock.canvas._frame.pixel(120, 120), 0xff17c571)
                for route, size in (('motion', (900, 620)), ('capture', (620, 900)),
                                    ('aim', (1100, 650))):
                    center.resize(*size)
                    center.show_page('settings208.' + route)
                    self.settle(app)
                    engine._preview_observed_at = time.monotonic()
                    engine.preview_pixels.emit(square)
                    self.assertIs(pages.preview, dock)
                    self.assertIs(dock.canvas, native)
                    self.assertTrue(native.isVisible())
                    self.assertEqual(native.width(), native.height())
                    self.assertGreater(native.width(), 100)
                    self.assertTrue(dock.rect().contains(dock.plot_rect().toRect()))
                    self.assertEqual(native.grab().toImage().pixelColor(native.rect().center()).rgb(), 0xff17c571)
                engine.preview_invalidated.emit()
                self.assertTrue(native._frame.isNull())
                engine._preview_observed_at = time.monotonic() - 5
                engine.preview_pixels.emit(frame)
                self.assertTrue(native._frame.isNull())
                self.assertTrue(center._preview_stale)
                self.assertFalse(dock.snapshot.isEnabled())
                self.assertIn('fresh', dock.status.text())
            center.change('preview_enabled', False)
            self.settle(app)
            engine.preview_pixels.emit(frame)
            self.assertTrue(native._frame.isNull())
            self.assertTrue(dock.options.isVisible())
            dock.options.click()
            self.assertEqual(center.current_route, 'settings208.overlay')
            self.assertFalse(center.settings.preview_enabled)
            center.change('preview_enabled', True)
            self.settle(app)
            self.assertEqual(dock.status.text(), 'Stopped')
            self.assertTrue(dock.snapshot.isVisible())

    def test_interactive_resize_reflows_without_restyling_hidden_pages_or_the_window(self):
        from PySide6.QtCore import QEvent, QObject
        class StyleObserver(QObject):
            def __init__(self):
                super().__init__()
                self.changed = []
                self.moved = []
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Type.StyleChange: self.changed.append(obj)
                if event.type() == QEvent.Type.ParentChange: self.moved.append(obj)
                return False
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.resize(1100, 650)
            center.show()
            center.show_page('settings208.motion')
            self.settle(app)
            motion = center.stack.currentWidget()
            center.show_page('settings208.aim')
            self.settle(app)
            shell = center._settings208_layout
            observer = StyleObserver()
            center.installEventFilter(observer)
            motion.installEventFilter(observer)
            motion.rows[0].editor.installEventFilter(observer)
            # The stack can query every page while fitting the viewport.
            # Only the visible page should measure its wrapping buttons.
            flow = motion.section_bar.layout()
            with patch.object(flow, '_arrange', wraps=flow._arrange) as measure:
                for width in (620, 1150, 1080, 1920):
                    center.stack.layout().heightForWidth(width)
                measure.assert_not_called()
            with patch.object(center, 'apply_ui_appearance', wraps=center.apply_ui_appearance) as restyle:
                shell.interactive_resize(True)
                for size in ((1150, 690), (1240, 735), (620, 900), (1080, 1870)):
                    center.resize(*size)
                    self.settle(app)
                    self.assertFalse(shell._appearance_timer.isActive())
                    self.assertEqual(center._settings208_visual_scale, 1.)
                shell.interactive_resize(False)
                self.settle(app)
                self.assertEqual(observer.changed, [])
                self.assertAlmostEqual(center.stack.currentWidget().text_scale, 1080 / 650, places=4)
                # Both final sizes fit the same three cards. The intermediate
                # height of the old wrapped header must not trigger pagination.
                for row in center.stack.currentWidget().rows:
                    row.installEventFilter(observer)
                center.resize(1920, 1009)
                self.settle(app)
                self.assertFalse(shell.scale_pending)
                self.assertEqual(observer.moved, [])
                center.show_page('settings208.motion')
                self.settle(app)
                self.assertEqual(motion.text_scale, center._settings208_visual_scale)
                self.assertGreater(motion.rows[0].caption.fontMetrics().height(), 20)
                observer.changed.clear()
                center.show_page('settings208.aim')
                center.show_page('settings208.motion')
                self.settle(app)
                self.assertEqual(observer.changed, [])
                restyle.assert_not_called()

    def test_tuning_lock_and_invalid_values_do_not_bypass_existing_guards(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            pages = center._settings208_pages
            gain = pages.control('gain')
            before = center.settings.gain
            center._tuning_lock.toggle()
            gain.spin.setValue(6)
            self.assertEqual(center.settings.gain, before)
            center._tuning_lock.toggle()

    def test_recorded_default_and_tuning_while_switching_sections(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.resize(1100, 650); center.show()
            pages = center._settings208_pages
            shell = center._settings208_layout
            self.settle(app)
            page = pages.pages['settings208.aim']
            self.assertIs(center.stack.currentWidget(), page)
            self.assertFalse(pages.preview_enabled)
            self.assertFalse(shell.preview_button.isChecked())
            self.assertIsNone(page._settings208_preview_panel)
            center.refresh_profile_quick_switch()
            self.assertEqual(center.profile_quick_switch.currentText(), center.settings.profile_name)
            capture = center.settings.preview_enabled
            shell.preview_button.click(); self.settle(app)
            self.assertTrue(pages.preview.isVisible())
            shell.preview_button.click(); self.settle(app)
            self.assertFalse(pages.preview.isVisible())
            self.assertEqual(center.settings.preview_enabled, capture)
            page.tuning_button.click(); self.settle(app)
            drawer = page.drawer
            bounds = drawer.geometry()
            drawer.preset_buttons['Smooth'].click()
            self.settle(app)
            self.assertEqual(pages.control('movement_smoothing', 'Aim assist').spin.value(), .55)
            spin = drawer.controls['gain'].spin
            spin.setFocus()
            spin.selectAll()
            QTest.keyClicks(spin, '1.84')
            QTest.keyClick(spin, Qt.Key.Key_Return)
            self.assertEqual(pages.control('gain', 'Aim assist').spin.value(), 1.84)
            self.settle(app)
            self.assertEqual(drawer.page_count, 1)
            self.assertEqual(drawer.geometry(), bounds)
            self.assertTrue(drawer.preset_custom.isVisible())
            drawer.controls['assistance_x'].spin.setValue(1.85)
            self.settle(app)
            label = drawer._curve_titles['assistance_x']
            self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
            self.assertEqual(drawer.page_count, 1)
            from PySide6.QtWidgets import QStyle, QStyleOptionFrame
            for field in drawer._curve_titles:
                editor = drawer.controls[field].spin.lineEdit()
                option = QStyleOptionFrame()
                editor.initStyleOption(option)
                area = editor.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option, editor)
                self.assertGreaterEqual(area.width(), editor.fontMetrics().horizontalAdvance(editor.text()) + 4, field)
            center.show_page('settings208.targeting'); self.settle(app)
            center.show_page('settings208.aim'); self.settle(app)
            self.assertTrue(drawer.isHidden())
            self.assertFalse(page.tuning_button.text().startswith('Close'))
            self.assertEqual(pages.control('gain', 'Aim assist').spin.value(), 1.84)

    def test_reference_card_and_drawer_distances_are_exact(self):
        from PySide6.QtCore import QPoint, QRect
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.resize(1100, 650); center.show()
            center._settings208_pages.toggle_preview(False)
            center.show_page('settings208.aim'); self.settle(app)
            page = center._settings208_pages.pages['settings208.aim']
            rect = lambda widget: QRect(widget.mapTo(center, QPoint()), widget.size())
            cards = [rect(card) for card in page.quick_cards]
            shell = center._settings208_layout
            self.assertEqual(rect(shell.header), QRect(0, 0, 1100, 46))
            self.assertEqual(rect(shell.navigation), QRect(0, 46, 142, 572))
            self.assertEqual(rect(shell.footer), QRect(0, 618, 1100, 32))
            self.assertEqual(rect(page.section_bar), QRect(162, 56, 374, 39))
            self.assertEqual([r.topLeft() for r in cards], [QPoint(162, y) for y in (103, 240, 443)])
            self.assertEqual(rect(page.assist_switch).center().y(), rect(page.section_bar).center().y())
            self.assertEqual(rect(page.tuning_button).x(), 438)
            self.assertEqual([card.width() for card in cards], [374]*3)
            self.assertEqual([card.height() for card in cards], [129,193,161])
            self.assertEqual(cards[1].top()-cards[0].bottom()-1,8)
            self.assertEqual(cards[2].top()-cards[1].bottom()-1,10)
            page.toggle_drawer(); self.settle(app)
            self.assertEqual(rect(page.drawer), QRect(705, 57, 382, 549))
            self.assertEqual(page.drawer.page_count, 1)
            self.assertEqual(page.drawer.width(),382)
            self.assertTrue(page.rect().contains(page.drawer.geometry()))
            self.assertFalse(rect(page.drawer).intersects(rect(page.columns)))

    def test_window_resizing_restores_cards_and_choices_do_not_displace_preview(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.resize(900, 620)
            center.show()
            center.show_page('settings208.aim')
            pages = center._settings208_pages
            page = pages.pages['settings208.aim']
            pages.toggle_preview(True)
            self.settle(app)
            self.assertGreater(page.pager.page_count, 1)
            box = lambda widget: QRect(widget.mapTo(page, QPoint()), widget.size())
            for width, height in ((1100, 650), (1920, 1009), (1080, 1870), (1100, 650)):
                with self.subTest(width=width, height=height):
                    center.resize(width, height)
                    self.settle(app)
                    self.assertTrue(all(card.isVisible() for card in page.quick_cards))
                    if width == 1100:
                        rail = center._settings208_layout.navigation
                        self.assertEqual(rail.buttons['settings208.aim'].height(), 25)
                        last = list(rail.buttons.values())[-1]
                        self.assertLessEqual(last.mapTo(center, QPoint(0, last.height())).y(), 618)
                    self.assertEqual(page.pager.page_count, 1)
                    cards = [box(card) for card in page.quick_cards]
                    scale = page.text_scale
                    self.assertEqual([r.width() for r in cards], [round(374 * scale)] * 3)
                    self.assertEqual([cards[i+1].top() - cards[i].bottom() - 1 for i in (0, 1)],
                                     [round(8 * scale), round(10 * scale)])
                    preview = box(pages.preview)
                    combo = page.rows[0].editor
                    options = QStyleOptionComboBox()
                    combo.initStyleOption(options)
                    field = combo.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, options,
                                                         QStyle.SubControl.SC_ComboBoxEditField, combo)
                    self.assertLessEqual(combo.fontMetrics().horizontalAdvance(combo.currentText()), field.width())
                    combo.showPopup()
                    self.settle(app)
                    menu = box(page._settings208_choice_panel)
                    self.assertTrue(page._settings208_choice_panel.isVisible())
                    self.assertEqual(menu.left() - cards[0].right() - 1, round(12 * scale))
                    self.assertEqual(box(pages.preview), preview)
                    self.assertFalse(menu.intersects(preview))
                    self.assertEqual(cards, [box(card) for card in page.quick_cards])
                    pages.close_choices()
                    self.settle(app)
                    self.assertEqual(box(pages.preview), preview)
                    self.assertTrue(all(card.isVisible() for card in page.quick_cards))

    def test_settings_paginate_without_scrolling_or_losing_controls(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QScrollArea
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.show()
            for width, height in ((1100,650), (620,900), (900,620)):
                center.resize(width,height)
                for route, *_ in ROUTES:
                    center.show_page(route); self.settle(app)
                    page = center._settings208_pages.pages[route]
                    if width == 1100:
                        bar = QRect(page.section_bar.mapTo(center, QPoint()), page.section_bar.size())
                        self.assertEqual(bar, QRect(162, 56, 374, 39), route)
                        if page.pager is not None:
                            for card in page.pager.cards:
                                if card.isVisible():
                                    self.assertEqual(card.width(), bar.width(), route)
                    helper = getattr(page,'capture_panel',None) or getattr(page,'anchor_panel',None)
                    if helper is not None:
                        helper.close.click(); self.settle(app)
                    self.assertFalse(page.findChildren(QScrollArea), route)
                    if page.pager is None: continue
                    visited = set()
                    for index in range(page.pager.page_count):
                        page.pager.set_page(index); self.settle(app)
                        for row in page.pager.rows:
                            if row.isVisible():
                                visited.add(row)
                                rect = QRect(row.mapTo(page,QPoint()),row.size())
                                self.assertTrue(page.rect().contains(rect), (route,width,height,row.field,rect))
                    self.assertEqual(visited,set(page.pager.rows), (route,width,height))

    def test_preview_returns_the_actual_capture_and_targeting_panels(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.resize(1100,650); center.show()
            pages = center._settings208_pages
            for route in ('settings208.capture','settings208.targeting'):
                center.show_page(route); self.settle(app)
                page = pages.pages[route]
                original = page.columns._drawer
                self.assertIsNotNone(original)
                pages.toggle_preview(True); self.settle(app)
                self.assertIs(page._settings208_preview_panel,pages.preview)
                pages.toggle_preview(False); self.settle(app)
                self.assertIs(page.columns._drawer,original)
                self.assertIsNone(page._settings208_preview_panel)

    def test_choice_drawer_stays_open_when_its_source_row_is_paginated(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.resize(1100,650); center.show()
            center.show_page('settings208.motion'); self.settle(app)
            pages = center._settings208_pages
            row = next(row for row in pages.pages['settings208.motion'].rows if row.field == 'response_curve')
            row.editor.showPopup(); self.settle(app)
            self.assertIsNotNone(pages.choice_state)
            row.editor.hidePopup(); self.settle(app)
            self.assertIsNotNone(pages.choice_state)
            from settings_208_choices import ChoicePages
            selector = pages.choice_state[-1].findChild(ChoicePages)
            button = selector.buttons[next(i for i, (_label,value) in enumerate(selector.entries) if value == 'abcurves')]
            button.click(); self.settle(app)
            self.assertEqual(center.settings.response_curve,'abcurves')
            self.assertIsNone(pages.choice_state)

    def test_preview_fits_standalone_pages(self):
        from PySide6.QtCore import QPoint,QRect
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app,center):
            center.show()
            for width,height in ((1100,650),(620,900)):
                center.resize(width,height)
                for route in ('settings208.collection','settings208.system'):
                    center.show_page(route); self.settle(app)
                    pages = center._settings208_pages
                    page = pages.pages[route]
                    pages.toggle_preview(True); self.settle(app)
                    rect = QRect(pages.preview.mapTo(page,QPoint()),pages.preview.size())
                    self.assertTrue(page.rect().contains(rect),(route,rect))
                    self.assertLessEqual(pages.preview.width(),round(296*page.text_scale))
                    pages.toggle_preview(False); self.settle(app)
                    self.assertTrue(page.section_bar.isVisible())

    def test_search_preview_and_changed_filter_survive_profile_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.show(); pages = center._settings208_pages
            center.change('gain', .7)
            center.show_page('settings208.motion')
            pages.pages['settings208.motion'].changed_only.setChecked(True)
            pages.filter('aim strength'); pages.toggle_preview(True)
            self.settle(app)
            center.rebuild_pages(); self.settle(app)
            pages = center._settings208_pages
            self.assertEqual(center.current_route,'settings208.search')
            self.assertEqual(center._settings208_layout.search.text(),'aim strength')
            self.assertTrue(pages.preview_enabled)
            self.assertIs(pages.search_page._settings208_preview_panel,pages.preview)
            pages.toggle_preview(False)
            center.show_page('settings208.motion'); self.settle(app)
            page = pages.pages['settings208.motion']
            self.assertTrue(page.changed_only.isChecked())
            self.assertEqual({row.field for row in page.pager.filtered}, {'gain'})

    def test_busy_edits_and_rejected_group_undo_preserve_state(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            pages = center._settings208_pages
            original = center.settings.inference_cuda_device
            self.assertTrue(center.apply_settings208_changes({'inference_cuda_device':original+1, 'gain':.7}))
            history = deepcopy(center._undo_history)
            with patch.object(type(center.engine),'active',new_callable=PropertyMock,return_value=True):
                self.assertFalse(center.undo_tuning())
            self.assertEqual(center._undo_history,history)
            self.assertEqual(center.settings.inference_cuda_device,original+1)
            self.assertTrue(center.undo_tuning())
            self.assertEqual(center.settings.inference_cuda_device,original)

    def test_adjacent_choices_keep_preview_and_settings_values_independent(self):
        from PySide6.QtCore import QPoint,QRect
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app,center):
            center.resize(1920,1009); center.show()
            center.show_page('settings208.motion'); self.settle(app)
            pages=center._settings208_pages
            page=pages.pages['settings208.motion']
            row=next(row for row in page.rows if row.field=='response_curve')
            pages.toggle_preview(True); self.settle(app)
            preview=pages.preview
            row.editor.showPopup(); self.settle(app)
            choice=pages.choice_state[-1]
            self.assertIs(page._settings208_preview_panel,preview)
            self.assertTrue(preview.isVisible())
            self.assertTrue(choice.isVisible())
            self.assertFalse(preview.geometry().intersects(choice.geometry()))
            self.assertTrue(page.rect().contains(choice.geometry()))
            self.assertTrue(page.rect().contains(preview.geometry()))
            pages.close_choices(); self.settle(app)
            self.assertTrue(preview.isVisible())
            self.assertIsNone(page._settings208_choice_panel)

    def test_capture_tabs_and_monitor_choices_preserve_the_preview(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.resize(1100, 650)
            center.show()
            pages = center._settings208_pages
            center.show_page('settings208.capture')
            pages.toggle_preview(True)
            self.settle(app)
            page = center.stack.currentWidget()
            before = pages.preview.geometry()
            self.assertEqual(set(page.workflow_tabs), {'Capture settings', '100% snapshot'})
            with patch.object(pages, 'notice') as notice:
                page.workflow_tabs['100% snapshot'].click()
                notice.assert_called_once()
            self.settle(app)
            self.assertIsNone(pages.choice_state)
            self.assertEqual(before, pages.preview.geometry())
            page.panel_toggle.click()
            self.settle(app)
            monitor = center.capture_input.monitor
            self.assertTrue(monitor.isVisible())
            monitor.showPopup()
            self.settle(app)
            menu = page._settings208_choice_panel
            self.assertGreater(menu.x(), page.capture_panel.card.geometry().right())
            self.assertEqual(before, pages.preview.geometry())
            self.assertFalse(menu.geometry().intersects(before))
            pages.close_choices()
            self.assertIsNone(pages.choice_state)

    def test_workflow_tabs_are_visible_and_open_their_routes_directly(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.show()
            pages = center._settings208_pages
            for width, height in ((1100, 650), (820, 1180), (1920, 1009)):
                center.resize(width, height)
                for route in ('capture', 'detection', 'targeting', 'activation', 'output', 'drift',
                              'collection', 'system', 'inference'):
                    center.show_page('settings208.' + route)
                    self.settle(app)
                    page = center.stack.currentWidget()
                    self.assertTrue(page.workflow_tabs)
                    boxes = []
                    for title, tab in page.workflow_tabs.items():
                        self.assertNotEqual(title, 'Tools')
                        self.assertTrue(tab.isVisible(), (width, route, title))
                        bar = getattr(page, 'workflow_bar', page.section_bar)
                        self.assertIs(tab.parentWidget(), bar)
                        self.assertTrue(bar.rect().contains(tab.geometry()), (width, route, title))
                        self.assertTrue(page.rect().contains(bar.geometry()), (width, route, title))
                        self.assertLess(bar.geometry().bottom(), page.columns.y(), (width, route, title))
                        self.assertFalse(any(box.intersects(tab.geometry()) for box in boxes))
                        boxes.append(tab.geometry())
                    self.assertEqual(len({box.center().y() for box in boxes}), 1, (width, route))
                    self.assertIsNone(pages.choice_state)
            center.show_page('settings208.detection')
            center.stack.currentWidget().workflow_tabs['Model library'].click()
            self.assertEqual(center.current_route, 'model')
            self.assertIsNone(pages.choice_state)

    def test_choose_model_from_folder_footer_and_browse_uses_normal_selection(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            from PySide6.QtWidgets import QPushButton
            root = Path(tmp)
            model = root / 'models' / 'local' / 'test & sample.onnx'
            model.parent.mkdir(parents=True)
            model.touch()
            other = root / 'outside.onnx'
            other.touch()
            pages = center._settings208_pages
            center.resize(1100, 650)
            center.show()
            center.show_page('settings208.detection')
            pages.toggle_preview(True)
            self.settle(app)
            page = center.stack.currentWidget()
            button = pages.control('model_path')
            self.assertIsInstance(button, QPushButton)
            button.click()
            self.settle(app)
            drawer = page._settings208_choice_panel
            self.assertGreater(drawer.x(), page.section_bar.geometry().right())
            self.assertFalse(drawer.geometry().intersects(pages.preview.geometry()))
            selector = drawer.selector
            index = next(i for i, (_, path) in enumerate(selector.entries) if path == str(model))
            selector.buttons[index].click()
            self.settle(app)
            self.assertIsNone(pages.choice_state)
            self.assertEqual(center.settings.model_path, str(model))
            self.assertEqual(center.model_library.currentData(), str(model))
            self.assertIn(model.name, button.text().replace('&&', '&'))
            from PySide6.QtCore import Qt
            from PySide6.QtTest import QTest
            footer = center._settings208_layout.model_status
            footer.setFocus()
            QTest.mouseMove(footer)
            self.settle(app)
            self.assertTrue(footer.isVisible())
            QTest.mouseClick(footer, Qt.MouseButton.LeftButton)
            self.settle(app)
            selector = pages.choice_state[-1].selector
            self.assertEqual(selector.selected, str(model))
            with patch.object(gui.QFileDialog, 'getOpenFileName', return_value=(str(other), '')):
                selector.buttons[0].click()
                self.settle(app)
            self.assertEqual(center.settings.model_path, str(other))
            self.assertIn(other.name, button.text())
            button.click()
            pages.choice_state[-1].back.click()
            self.assertEqual(center.settings.model_path, str(other))
            button.click()
            model.unlink()
            selector = pages.choice_state[-1].selector
            index = next(i for i, (_, path) in enumerate(selector.entries) if path == str(model))
            selector.buttons[index].click()
            self.assertEqual(center.settings.model_path, str(other))
            self.assertIsNone(pages.choice_state)

    def test_controller_routing_respects_consent_and_does_not_mirror_both_pads(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.show()
            center.show_page('settings208.output')
            self.settle(app)
            page = center.stack.currentWidget()
            for index, mode in ((1, 'slot0-proxy'), (0, 'separate'), (2, 'keyboard-mouse')):
                page.workflow_tabs['Input routing'].click()
                self.settle(app)
                page._settings208_choice_panel.selector.buttons[index].click()
                self.settle(app)
                self.assertEqual(center.settings.output_transport, 'virtual-xbox')
                self.assertEqual(center.settings.virtual_controller_mode, mode)
                self.assertEqual(center.controller_mode_combo.currentData(), mode)
                self.assertEqual(center.output_transport_combo.currentData(), 'virtual-xbox')
                self.assertFalse(center.controller_consent_box.isChecked())
                self.assertFalse(center.settings.controller_output_opt_in)
            self.assertEqual(center.settings.kbm_toggle_key, 'f8')

    def test_movement_has_visible_abcurves_action_and_clean_window_title(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app,center):
            center.resize(1920,1009);center.show()
            center.show_page('settings208.motion');self.settle(app)
            page=center._settings208_pages.pages['settings208.motion']
            button=page.curve_buttons['abcurves']
            self.assertTrue(button.isVisible())
            self.assertEqual(len({item.y() for item in page.curve_buttons.values()}), 1)
            button.click();self.settle(app)
            self.assertEqual(center.settings.response_curve,'abcurves')
            self.assertTrue(button.isChecked())
            self.assertEqual(center.windowTitle(),'VaporLock')
            center.apply_interface_language()
            self.assertEqual(center.windowTitle(),'VaporLock')

    def test_json_editor_rejects_invalid_payloads_and_source_rate_is_unlimited(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (_, center):
            pages = center._settings208_pages
            pages.control('capture_privacy_masks','Capture')
            row = pages.rows['capture_privacy_masks'][0]
            before = deepcopy(center.settings.capture_privacy_masks)
            for text in ('[NaN]', '{}', '['*1100+']'*1100, ' '*1048577):
                with self.subTest(text=text[:30]), self.assertRaises(ValueError):
                    row.parse_json_value(text)
            self.assertEqual(center.settings.capture_privacy_masks,before)
            capture = pages.control('capture_fps','Capture')
            capture.spin.setValue(0)
            self.assertEqual(capture.spin.specialValueText(),'Source rate')
            capture.spin.setValue(100000)
            self.assertEqual(center.settings.capture_fps,100000)


if __name__ == '__main__':
    unittest.main()
