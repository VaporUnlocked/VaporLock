"""Real targeting pane bounds, native offset commits and adaptive pages."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QPushButton, QScrollArea
from test_control_desk import control_desk


class Settings208PanelTests(unittest.TestCase):
    @staticmethod
    def settle(app):
        for _ in range(12):
            app.processEvents()

    def show_panel(self, app, center, width, height, scale):
        center._live_owner._scale = str(scale)
        center.apply_ui_appearance()
        center.resize(width, height)
        center._settings208_layout._mode = None
        center._settings208_layout.arrange()
        center.show_page('settings208.targeting')
        page = center._settings208_pages.pages['settings208.targeting']
        pane = page.anchor_panel
        pane.card.setProperty('settings208PanelCollapsed', False)
        pane.card.setProperty('settings208PanelExplicit', True)
        page.refresh()
        page.pager.arrange()
        self.settle(app)
        return page, pane

    def test_recorded_target_selection_layout_and_both_sample_views(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (app, center):
            center.resize(1100, 650)
            center.show()
            center.show_page('settings208.targeting')
            self.settle(app)
            page = center.stack.currentWidget()
            pane = page.anchor_panel
            def bounds(widget):
                return QRect(widget.mapTo(center, QPoint()), widget.size())
            self.assertEqual(bounds(page.section_bar), QRect(162, 56, 374, 39))
            self.assertEqual(bounds(page.pager.cards[0]), QRect(162, 99, 374, 458))
            self.assertEqual(len(page.pager.rows), 16)
            self.assertEqual(page.pager.page_count, 1)
            for index, row in enumerate(page.pager.rows):
                self.assertTrue(row.isVisible(), row.field)
                self.assertEqual(bounds(row), QRect(175, 104 + 28 * index, 348, 28))
                self.assertTrue(bounds(row).contains(bounds(row.editor)), row.field)
            self.assertEqual(bounds(pane.card), QRect(740, 58, 346, 545))
            self.assertEqual(bounds(pane.sample), QRect(748, 158, 330, 330))
            sample = pane.sample
            self.assertIs(sample.offset_diagram, pane.diagram)
            self.assertEqual(pane.diagram.bounds(sample).getRect(), (65., 5., 200., 320.))
            QTest.mouseClick(sample, Qt.MouseButton.LeftButton, pos=QPoint(205, 125))
            for row in (*pane.rows, *page.pager.rows):
                if row.field in ('anchor_x', 'anchor_y'):
                    self.assertEqual(row.editor.spin.value(), .4 if row.field == 'anchor_x' else -.25)
            pane.ranges.click()
            self.assertIsNone(sample.offset_diagram)
            pane.ranges.click()
            self.assertIs(sample.offset_diagram, pane.diagram)
            self.assertEqual((center.settings.anchor_x, center.settings.anchor_y), (.4, -.25))
            pane.close.click()
            center._settings208_pages.refresh()
            self.settle(app)
            self.assertFalse(pane.card.isVisible())
            page.panel_toggle.click()
            self.settle(app)
            self.assertTrue(pane.card.isVisible())

    def test_every_sample_offset_and_restore_stays_reachable_at_both_text_sizes(self):
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (app, center):
            center.show()
            for width, height in ((1100, 650), (620, 900), (900, 620)):
                for scale in (1, 2):
                    with self.subTest(width=width, height=height, scale=scale):
                        page, pane = self.show_panel(app, center, width, height, scale)
                        self.assertTrue(pane.card.isVisible())
                        self.assertFalse(pane.card.findChildren(QScrollArea))
                        required = {pane.sample, pane.help, *pane.rows, pane.restore}
                        seen = set()
                        for index in range(pane.page_count):
                            pane.set_page(index)
                            self.settle(app)
                            for widget in (pane.title, pane.close, pane.ranges, pane.help, pane.sample,
                                *pane.rows, pane.restore, pane.fit_hint,
                                pane.previous, pane.next, pane.page_label):
                                if not widget.isVisibleTo(pane.card):
                                    continue
                                bounds = QRect(widget.mapTo(pane.card, QPoint()), widget.size())
                                self.assertTrue(pane.card.rect().contains(bounds),
                                    (type(widget).__name__, index, bounds.getRect(), pane.card.size().toTuple()))
                                if widget in required:
                                    seen.add(widget)
                                if widget in pane.rows:
                                    self.assertGreaterEqual(widget.height(), 32 * scale)
                                    for child in (widget.caption, widget.editor):
                                        local = QRect(child.mapTo(widget, QPoint()), child.size())
                                        self.assertTrue(widget.rect().contains(local), (widget.field, local.getRect()))
                            if pane.sample.isVisibleTo(pane.card):
                                self.assertEqual(pane.sample.width(), pane.sample.height())
                                _, art, _box, _reference, _factor = pane.sample.geometry_for_sample()
                                self.assertAlmostEqual(art.width(), art.height())
                        self.assertEqual(seen, required)
                        if (width, height, scale) == (1100, 650, 1):
                            self.assertGreaterEqual(pane.card.width(), 310)
                            self.assertGreaterEqual(pane.card.height(), 200)
                        if scale == 2:
                            self.assertGreater(pane.page_count, 1)

    def test_native_offset_edits_drag_and_restore_roundtrip_current_profile(self):
        from batch4_geometry import anchor_offsets
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (app, center):
            center.show()
            _page, pane = self.show_panel(app, center, 1100, 650, 2)
            for index in range(pane.page_count):
                pane.set_page(index)
                self.settle(app)
                for row in pane.rows:
                    if row.isVisibleTo(pane.card):
                        row.editor.spin.setValue(.23 if row.field == 'anchor_x' else -.17)
            self.assertEqual((center.settings.anchor_x, center.settings.anchor_y), (.23, -.17))
            restored = center.prepare_profile_bytes(json.dumps(center.portable_profile(center.settings)).encode())
            self.assertEqual((restored.anchor_x, restored.anchor_y), (.23, -.17))
            pane.set_page(0)
            self.settle(app)
            sample = pane.sample
            _frame, _art, box, _reference, _factor = sample.geometry_for_sample()
            sample.pick(sample.point(box, .8, .3))
            expected = tuple(round(value, 2) for value in anchor_offsets(center.settings.anchor_mode, .8, .3))
            self.assertEqual((center.settings.anchor_x, center.settings.anchor_y), expected)
            button = pane.restore.findChild(QPushButton)
            self.assertIsNotNone(button)
            button.click()
            defaults = center.prepare_default_profile()
            self.assertEqual((center.settings.anchor_x, center.settings.anchor_y),
                (defaults.anchor_x, defaults.anchor_y))

    def test_tiny_sample_uniform_fit_restores_preference_on_page_and_close(self):
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (app, center):
            center.show()
            _page, pane = self.show_panel(app, center, 900, 620, 2)
            pane.set_page(0)
            self.settle(app)
            self.assertTrue(pane.sample.fit_capture)
            self.assertTrue(pane.fit_hint.isVisibleTo(pane.card))
            pane.set_page(1)
            self.settle(app)
            self.assertFalse(pane.sample.fit_capture)
            pane.set_page(0)
            self.settle(app)
            self.assertTrue(pane.sample.fit_capture)
            pane.card.hide()
            center._settings208_pages.refresh()
            self.settle(app)
            self.assertFalse(pane.sample.fit_capture)
            pane.card.show()
            self.settle(app)
            self.assertTrue(pane.sample.fit_capture)
            center._tuning_lock.toggle()
            before = center.settings.anchor_x
            pane.rows[0].editor.spin.setValue(.37)
            self.assertEqual(center.settings.anchor_x, before)


if __name__ == '__main__':
    unittest.main()
