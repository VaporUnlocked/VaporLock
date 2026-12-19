"""Responsive pane allocation keeps readable menus and previews independent."""
from itertools import combinations, product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QFrame
from settings_208_geometry import page_slots, prepare_page
from settings_208_paging import position_drawer


class Page(QWidget):
    def __init__(self, width, height, scale, *, choice=False, preview=False, detail=False):
        super().__init__()
        self.text_scale, self.section = scale, 'Motion'
        self.outer = QVBoxLayout(self)
        self.section_bar = QFrame(self)
        QVBoxLayout(self.section_bar)
        self.columns = QWidget(self)
        QVBoxLayout(self.columns)
        self.outer.addWidget(self.section_bar)
        self.outer.addWidget(self.columns)
        self.columns._drawer = QWidget(self) if detail else None
        self._settings208_choice_panel = QWidget(self) if choice else None
        self._settings208_preview_panel = QWidget(self) if preview else None
        self.resize(width, height)
        for widget in (self.columns._drawer, self._settings208_choice_panel, self._settings208_preview_panel):
            if widget is not None: widget.show()


class Settings208GeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_all_pane_combinations_fit_and_never_cover_the_preview(self):
        for size, scale, flags in product(((1700, 950), (925, 572), (600, 650), (900, 400)),
                                           (1, 2), product((False, True), repeat=3)):
            choice, preview, detail = flags
            with self.subTest(size=size, scale=scale, flags=flags):
                page = Page(*size, scale, choice=choice, preview=preview, detail=detail)
                try:
                    slots = page_slots(page)
                    visible = [rectangle for rectangle in (slots.choice, slots.preview, slots.detail)
                               if rectangle is not None]
                    if slots.fields_visible: visible.append(slots.main)
                    for rectangle in visible:
                        self.assertTrue(page.rect().contains(rectangle), rectangle)
                        self.assertGreater(rectangle.width(), 0)
                        self.assertGreater(rectangle.height(), 0)
                    for first, second in combinations(visible, 2):
                        self.assertFalse(first.intersects(second), (first, second))
                    if preview:
                        self.assertIsNotNone(slots.preview)
                    if choice:
                        self.assertIsNotNone(slots.choice)
                    if slots.choice is not None and slots.choice != slots.main:
                        host = slots.detail or slots.main
                        self.assertEqual(slots.choice.x(), host.right() + slots.gap + 1)
                    prepare_page(page)
                    position_drawer(page)
                    if preview:
                        self.assertFalse(page._settings208_preview_panel.isHidden())
                        self.assertEqual(page._settings208_preview_panel.geometry(), slots.preview)
                finally:
                    page.deleteLater()

    def test_wide_home_preserves_proportions_at_the_uniform_viewport_zoom(self):
        widths = []
        for width, scale in ((958, 1), (1700, 1.55)):
            page = Page(width, 950, scale, preview=True)
            page.section = 'Aim assist'
            try:
                slots = page_slots(page)
                widths.append(slots.main.width())
                self.assertGreater(slots.main.width(), slots.preview.width())
                self.assertEqual(slots.main.width(), round(374 * scale))
                self.assertEqual(slots.preview.width(), round(296 * scale))
                self.assertEqual(slots.main.x(), round(20 * scale))
                # HTML preview x=797, w=296 on a 1100 canvas. The response
                # drawer, x=705 and w=382, has its own 13px inset.
                self.assertEqual(width - slots.preview.right() - 1, round(7 * scale))
            finally:
                page.deleteLater()
        self.assertAlmostEqual(widths[1] / widths[0], 1.55, places=2)

    def test_choice_closing_restores_a_detail_page_hidden_for_portrait(self):
        page = Page(600, 500, 2, choice=True, preview=True, detail=True)
        try:
            detail = page.columns._drawer
            position_drawer(page)
            self.assertTrue(detail.isHidden())
            self.assertTrue(detail.property('settings208LayoutHidden'))
            self.assertFalse(page._settings208_preview_panel.isHidden())
            page._settings208_choice_panel.hide()
            page._settings208_choice_panel = None
            position_drawer(page)
            self.assertFalse(detail.isHidden())
            self.assertFalse(detail.property('settings208LayoutHidden'))
        finally:
            page.deleteLater()


if __name__ == '__main__':
    unittest.main()
