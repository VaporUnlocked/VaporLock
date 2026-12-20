"""Viewport-fitted native settings and explicit pages without scrolling."""
from __future__ import annotations

import math
from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from settings_208_geometry import prepare_page


class FieldPager(QObject):
    def __init__(self, page, rows, original_items):
        super().__init__(page)
        self.page = page
        self.rows = tuple(rows)
        self.original_items = tuple(original_items)
        self.origins = {row: (row.parentWidget(), row.parentWidget().layout().indexOf(row)) for row in rows}
        self.page_index = int(page.owner.state.setdefault('pages', {}).get(page.section, 0))
        self.page_count = 1
        self._signature = None
        self._arranging = False
        self.filtered = None
        # Plain field cards can be paged in place. Moving every editor to a
        # second set of parents forces Qt to repolish the entire controls tree.
        self.cards = [card for card in self.original_items
                      if card.property('settings208FieldCard')][:2]
        for card in self.cards:
            card.layout().setSpacing(0)
        while len(self.cards) < 2:
            card = QFrame(page.columns)
            card.setObjectName('settings208Card')
            card.setMinimumSize(0, 0)
            layout = QVBoxLayout(card)
            layout.setContentsMargins(13, 5, 13, 5)
            layout.setSpacing(0)
            card.hide()
            self.cards.append(card)
        self.controls = QWidget(page.section_bar)
        self.controls.setObjectName('settings208PageButtons')
        bar = QHBoxLayout(self.controls)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(3)
        self.previous = QPushButton('‹')
        self.previous.setAccessibleName('Previous settings page')
        self.previous.clicked.connect(lambda: self.set_page(self.page_index - 1))
        bar.addWidget(self.previous)
        self.numbers = []
        for _ in range(5):
            button = QPushButton()
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, item=button: self.set_page(item.property('pageIndex')))
            self.numbers.append(button)
            bar.addWidget(button)
        self.next = QPushButton('›')
        self.next.setAccessibleName('Next settings page')
        self.next.clicked.connect(lambda: self.set_page(self.page_index + 1))
        bar.addWidget(self.next)
        for button in (self.previous, *self.numbers, self.next):
            button.setObjectName('settings208PageButton')
            button.setFixedWidth(26)
        page.section_bar.layout().addWidget(self.controls)
        self.controls.hide()
        self._queued = False

    def queue(self):
        if not self._queued:
            self._queued = True
            QTimer.singleShot(0, self._queued_arrange)

    def _queued_arrange(self):
        self._queued = False
        shell = getattr(self.page.center, '_settings208_layout', None)
        # The pending scale change will refresh this page with the final
        # viewport. Do not paginate with the previous orientation's fonts.
        if shell is not None and shell.scale_pending: return
        self.arrange()

    def set_page(self, index):
        if index is None: return
        self.page_index = max(0, min(self.page_count - 1, int(index)))
        self._signature = None
        self.page.owner.state.setdefault('pages', {})[self.page.section] = self.page_index
        self.arrange()

    def set_filter(self, rows):
        self.filtered = tuple(rows) if rows is not None else None
        self.page_index = 0
        self._signature = None
        self.arrange()

    def _items(self, items):
        columns = self.page.columns
        if tuple(columns._items) == tuple(items): return
        for item in columns._items:
            if item not in items:
                columns.layout().removeWidget(item)
                item.hide()
        columns._items = list(items)
        for item in items: item.show()
        columns._mode = None

    def _restore_quick(self, scale, row_height, title_height, standard):
        for row in self.rows:
            parent, index = self.origins[row]
            if row.parentWidget() is not parent:
                parent.layout().insertWidget(index, row)
            row.setFixedHeight(row_height)
            row.show()
        self._items(self.original_items)
        self.page_count = 1
        self.page_index = 0
        self.controls.hide()
        stack_height = 0
        for card, count in zip(self.page.quick_cards, (3, 5, 4)):
            border = card.frameWidth()
            inset = max(0, round(13 * scale) - border)
            top = max(0, round(5 * scale) - border)
            bottom = max(0, round(4 * scale) - border)
            card.layout().setContentsMargins(inset, top, inset, bottom)
            card.layout().itemAt(0).widget().setFixedHeight(title_height)
            if standard:
                # Quantize row boundaries once. Rounding each of twelve rows
                # separately makes the last card drift on fractional DPI.
                for index in range(count):
                    row = card.layout().itemAt(index + 1).widget()
                    row.setFixedHeight(round((index + 1) * 32 * scale) - round(index * 32 * scale))
                card.setFixedHeight(round((33 + count * 32) * scale))
            else:
                card.setFixedHeight(title_height + count * row_height + round(9 * scale))
            stack_height += card.height()
        self.page.quick_stack.layout().itemAt(1).spacerItem().changeSize(0, round(8*scale))
        self.page.quick_stack.layout().itemAt(3).spacerItem().changeSize(0, round(10*scale))
        self.page.quick_stack.setFixedHeight(stack_height + round(8 * scale) + round(10 * scale))
        self.page.quick_stack.layout().invalidate()

    def arrange(self):
        if self._arranging or not self.page.populated: return
        self._arranging = True
        try:
            page = self.page
            scale = page.text_scale
            slots = prepare_page(page)
            page.outer.activate()
            header = page.section_bar.layout()
            bar_width = page.section_bar.maximumWidth()
            header_height = header.header_height(bar_width, scale)
            if (tabs := getattr(page, 'workflow_bar', None)) is not None:
                header_height += tabs.layout().header_height(bar_width, scale) + page.outer.spacing()
            available = max(28, slots.main.height() - header_height - page.outer.spacing())
            rows = self.rows if self.filtered is None else self.filtered
            # Ordinary rows follow the 28-unit table rhythm. The three
            # introductory groups use 32, including when they are paged.
            stride = 32 if page.section == 'Aim assist' else 28
            minimum_row = max(round(stride * scale), max((max(row.editor.minimumHeight() + 2,
                row.caption.fontMetrics().height() + 8) for row in rows if hasattr(row, 'editor')), default=0))
            quick_title = max(round(24 * scale), page.section_bar.fontMetrics().height() + 4)
            quick_row = minimum_row
            standard = quick_row == round(32 * scale) and quick_title == round(24 * scale)
            quick_height = (sum(round(n * scale) for n in (129, 8, 193, 10, 161)) if standard else
                            3 * (quick_title + round(9 * scale)) + 12 * quick_row + round(18 * scale))
            # A wrapped page selector will disappear when the three original
            # cards fit. Never count that second line against the natural layout.
            quick_available = slots.main.height() - header.header_height(
                bar_width, scale, skip=self.controls) - page.outer.spacing()
            if page.section == 'Aim assist' and self.filtered is None and quick_available >= quick_height:
                signature = ('quick', scale, quick_row, quick_title)
                if signature != self._signature:
                    self._restore_quick(scale, quick_row, quick_title, standard)
                    page.empty.hide()
                    self._signature = signature
                page.columns.arrange()
                self.position_drawer()
                return
            width = slots.main.width()
            columns = 2 if page.section != 'Aim assist' and width >= round(760 * scale) else 1
            page.columns.setProperty('settings208ForceOneColumn', columns == 1)
            row_height = minimum_row
            limit = 13 if page.section == 'Search results' else 18
            per_column = max(1, min(limit, int((available - round(10 * scale)) // row_height)))
            capacity = max(1, per_column * columns)
            self.page_count = max(1, math.ceil(len(rows) / capacity))
            self.page_index = max(0, min(self.page_count - 1, self.page_index))
            start = self.page_index * capacity
            visible = rows[start:start + capacity]
            chunks = tuple(visible[i:i + per_column] for i in range(0, len(visible), per_column))
            signature = (chunks, row_height, scale)
            if signature != self._signature:
                shown = set(visible)
                for row in self.rows:
                    if row not in shown and not row.isHidden():
                        row.hide()
                active_cards = []
                for index, chunk in enumerate(chunks):
                    card = self.cards[index]
                    inset = max(0, round(13 * scale) - card.frameWidth())
                    top = max(0, round(5 * scale) - card.frameWidth())
                    card.layout().setContentsMargins(inset, top, inset, top)
                    # Settings208Columns owns the width. Resetting its maximum
                    # here let long values widen individual cards after reflow.
                    layout = card.layout()
                    for slot, row in enumerate(chunk):
                        if layout.indexOf(row) != slot:
                            layout.insertWidget(slot, row)
                        row.setFixedHeight(row_height)
                        if row.isHidden(): row.show()
                    card.setFixedHeight(len(chunk) * row_height + round(10 * scale))
                    active_cards.append(card)
                self._items(active_cards)
                self._signature = signature
            self._update_buttons(scale)
            page.empty.setVisible(not rows)
            page.columns.arrange()
            self.position_drawer()
        finally:
            self._arranging = False

    def _update_buttons(self, scale):
        self.controls.setVisible(self.page_count > 1)
        if self.page_count == 1: return
        slots = 5 if self.page.section_bar.width() >= 560 * scale else 3
        first = max(0, min(self.page_index - slots // 2, self.page_count - slots))
        for offset, button in enumerate(self.numbers):
            index = first + offset
            shown = offset < slots and index < self.page_count
            button.setVisible(shown)
            if shown:
                button.setText(str(index + 1))
                button.setProperty('pageIndex', index)
                button.setChecked(index == self.page_index)
                button.setFixedWidth(round(26 * scale))
        self.previous.setEnabled(self.page_index > 0)
        self.next.setEnabled(self.page_index + 1 < self.page_count)

    def position_drawer(self):
        position_drawer(self.page)


def position_drawer(page):
    """Place independent menu/choice/preview panes, never over one another."""
    drawer = page.columns._drawer
    if drawer is not None and drawer.property('settings208PassivePanel'):
        collapsed = bool(drawer.property('settings208PanelCollapsed'))
        explicit = bool(drawer.property('settings208PanelExplicit'))
        has_preview = getattr(page, '_settings208_preview_panel', None) is not None
        # Never automatically cover the source settings with a passive
        # inspector. An explicit Source / Aim point click still opens it.
        fits = page.width() >= round((20 + 374 + 12 + 346 + (315 if has_preview else 13)) * page.text_scale)
        if getattr(page, 'capture_panel', None) is not None:
            fits = fits and page.center.settings.capture_source != 'desktop'
        # A periodic value refresh must not reopen a dismissed panel or flash
        # one that has yielded its space to an adjacent choice list.
        wanted = not collapsed and (fits or explicit)
        if drawer.property('settings208AutoVisible') != wanted:
            drawer.setProperty('settings208AutoVisible', wanted)
            drawer.setProperty('settings208LayoutHidden', False)
            drawer.setVisible(wanted)
    slots = prepare_page(page)
    for widget, rectangle in ((drawer, slots.detail),
            (getattr(page, '_settings208_choice_panel', None), slots.choice),
            (getattr(page, '_settings208_preview_panel', None), slots.preview)):
        if widget is None: continue
        active = not widget.isHidden() or bool(widget.property('settings208LayoutHidden'))
        if rectangle is None:
            if active:
                widget.setProperty('settings208LayoutHidden', True)
                widget.hide()
            continue
        if widget.parentWidget() is not page:
            page.columns.layout().removeWidget(widget)
            widget.setParent(page)
        widget.setProperty('settings208LayoutHidden', False)
        widget.setMinimumSize(0, 0)
        widget.setMaximumSize(16777215, 16777215)
        if widget.geometry() != rectangle: widget.setGeometry(rectangle)
        widget.show()
        widget.raise_()
