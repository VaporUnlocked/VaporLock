"""Native source selectors beside the live detection preview."""
from __future__ import annotations

from PySide6.QtCore import QObject, QEvent, QRect, QTimer, Qt
from PySide6.QtWidgets import QLabel, QPushButton
from settings208_preview import get_aim_preview, preview_scale


class CapturePanel(QObject):
    """The header owns the live dock across all settings sections.

    Source controls keep their callbacks. An isolated host can request the
    same preview locally.
    """
    def __init__(self, center, card, body):
        super().__init__(card)
        self.center, self.card = center, card
        self.title, self.close = body.itemAt(0).widget(), body.itemAt(1).widget()
        source = center.capture_input
        self.panels = {'desktop': source.desktop, 'window': source.window_panel,
                       'device': source.device_panel, 'file': source.file_panel}
        self.preview = get_aim_preview(center)
        self.page_index, self.page_count = 0, 1
        self._source = center.settings.capture_source
        self._busy, self._requested_local = False, False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.arrange)
        self.hint = QLabel(center.t('Open Aim preview to see live detections.'), card)
        self.hint.setObjectName('settings208Help')
        self.hint.setWordWrap(True)
        self.previous = QPushButton('‹', card)
        self.next = QPushButton('›', card)
        self.page_label = QLabel(card)
        self.page_label.setObjectName('settings208Help')
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.previous.setAccessibleName(center.t('Previous source or preview page'))
        self.next.setAccessibleName(center.t('Next source or preview page'))
        for button in (self.previous, self.next):
            button.setObjectName('settings208Action')
            button.setProperty('tuningLockExempt', True)
        self.previous.clicked.connect(lambda: self.set_page(self.page_index - 1))
        self.next.clicked.connect(lambda: self.set_page(self.page_index + 1))
        while body.count():
            body.takeAt(0)
        body.setEnabled(False)
        for widget in (self.title, self.close, *self.panels.values()):
            widget.setParent(card)
        for widget in (card, self.title, self.close, *self.panels.values()):
            widget.installEventFilter(self)
        card._settings208_capture_panel = self

    def _local(self):
        controller = getattr(self.center, '_settings208_pages', None)
        return (controller is None or self._requested_local) and not bool(getattr(controller, 'preview_enabled', False))

    def attach(self, *, local_preview=False):
        self._requested_local = bool(local_preview)
        if self._local():
            old = self.preview.parentWidget()
            if old is not self.card:
                if old is not None and old.layout() is not None:
                    old.layout().removeWidget(self.preview)
                self.preview.setParent(self.card)
            self.preview.set_compact(True)
        self.queue()

    def queue(self, *_):
        if not self._busy and not self._timer.isActive():
            self._timer.start(0)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show,
                            QEvent.Type.Hide, QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.queue()
        return False

    @staticmethod
    def _height(widget, width):
        widget.ensurePolished()
        result = max(1, widget.minimumHeight(), widget.minimumSizeHint().height())
        if widget.hasHeightForWidth():
            result = max(result, widget.heightForWidth(max(1, width)))
        elif widget.layout() is not None and widget.layout().hasHeightForWidth():
            result = max(result, widget.layout().heightForWidth(max(1, width)))
        else:
            result = max(result, widget.sizeHint().height())
        return result

    @staticmethod
    def _place(widget, x, y, width, height):
        rectangle = QRect(int(x), int(y), max(1, int(width)), max(1, int(height)))
        if widget.geometry() != rectangle:
            widget.setGeometry(rectangle)
        widget.show()

    def set_page(self, index):
        self.page_index = max(0, min(self.page_count - 1, int(index)))
        self.arrange()

    def arrange(self):
        if (self._busy or not self.card.isVisible()
                or getattr(self.center, 'current_route', '') != 'settings208.capture'):
            return
        self._busy = True
        try:
            source = self.center.settings.capture_source
            if source != self._source:
                self._source, self.page_index = source, 0
            width, height = self.card.width(), self.card.height()
            scale = preview_scale(self.center)
            margin, gap = round(13 * scale), round(4 * scale)
            if height < 160 * scale:
                margin, gap = 8, 3
            monitor = self.center.capture_input.monitor
            selected = monitor.findData(self.center.settings.monitor)
            if selected != monitor.currentIndex():
                blocked = monitor.blockSignals(True)
                monitor.setCurrentIndex(selected)
                monitor.blockSignals(blocked)
            content_width = max(1, width - 2 * margin)
            close_width = min(content_width // 3, self.close.sizeHint().width())
            close_height = self._height(self.close, close_width)
            title_width = max(1, content_width - close_width - gap)
            header_height = max(close_height, self._height(self.title, title_width))
            self._place(self.title, margin, margin, title_width, header_height)
            self._place(self.close, width - margin - close_width, margin, close_width, close_height)
            top = margin + header_height + gap
            panel = self.panels.get(source)
            source_height = self._height(panel, content_width) if panel is not None else 0
            available = max(1, height - top - margin)
            local = self._local() and self.preview.parentWidget() is self.card
            # Keep the guidance as one readable line when the full sentence
            # would compete with the actual source selectors for height.
            full_hint = self.center.t('Open Aim preview to see live detections.')
            short_hint = self.center.t('Aim preview shows live detections.')
            if self.hint.text() != full_hint:
                self.hint.setText(full_hint)
            self.hint.setToolTip(full_hint)
            hint_height = self._height(self.hint, content_width)
            if source_height + gap + hint_height > available:
                self.hint.setText(short_hint)
                hint_height = self._height(self.hint, content_width)
            show_hint = source_height + (gap if panel is not None else 0) + hint_height <= available
            self.title.setToolTip(full_hint)
            self.card.setAccessibleDescription(full_hint)
            paged = local and panel is not None and available - source_height - gap < 200 * scale
            self.page_count = 2 if paged else 1
            self.page_index = min(self.page_index, self.page_count - 1)
            pager_height = max(self._height(self.previous, 40), self.page_label.fontMetrics().height() + 4)
            if paged:
                available -= pager_height + gap
            show_source = not paged or self.page_index == 0
            show_preview = local and (not paged or self.page_index == 1)
            for native_panel in self.panels.values():
                native_panel.setVisible(native_panel is panel and show_source)
            self.hint.setVisible(not local and show_hint)
            if panel is not None and show_source:
                self._place(panel, margin, top, content_width, source_height)
            if not local and show_hint:
                self._place(self.hint, margin, top + (source_height + gap if panel is not None else 0),
                            content_width, hint_height)
            elif self.preview.parentWidget() is self.card:
                self.preview.setVisible(show_preview)
                if show_preview:
                    preview_top = top + (source_height + gap if panel is not None and not paged else 0)
                    self._place(self.preview, margin, preview_top, content_width,
                                max(1, available - (source_height + gap if panel is not None and not paged else 0)))
            for widget in (self.previous, self.next, self.page_label):
                widget.setVisible(paged)
            if paged:
                bottom = height - margin - pager_height
                button_width = max(32, self.previous.sizeHint().width(), self.next.sizeHint().width())
                self._place(self.previous, margin, bottom, button_width, pager_height)
                self._place(self.next, width - margin - button_width, bottom, button_width, pager_height)
                self._place(self.page_label, margin + button_width + gap, bottom,
                            content_width - 2 * (button_width + gap), pager_height)
                self.page_label.setText(self.center.t('Source · 1 / 2' if self.page_index == 0 else 'Aim preview · 2 / 2'))
                self.previous.setEnabled(self.page_index > 0)
                self.next.setEnabled(self.page_index + 1 < self.page_count)
        finally:
            self._busy = False
