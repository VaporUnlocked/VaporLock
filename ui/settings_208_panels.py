"""Adaptive native detail panels with explicit pages and no scroll viewport."""
from __future__ import annotations

from PySide6.QtCore import QObject, QEvent, QPointF, QRect, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QLabel, QPushButton


class OffsetDiagram:
    """Vector artwork and mouse transform in the settings canvas coordinates."""
    def __init__(self):
        def outline(*vertices):
            return QPolygonF([QPointF(x, y) for x, y in vertices])
        self.head = outline((-19,-148), (-12,-160), (11,-160), (19,-149),
                            (16,-127), (8,-119), (-8,-119), (-16,-127))
        self.body = outline((-10,-115), (-44,-102), (-43,-73), (-28,-32), (-32,-7),
                            (0,4), (32,-7), (28,-32), (43,-73), (44,-102), (10,-115))
        self.arm = outline((48,-98), (56,-91), (68,-46), (78,-2), (74,19),
                           (62,18), (56,-13), (44,-51), (39,-65))
        self.leg = outline((3,9), (32,-2), (37,39), (31,74), (37,96), (29,143),
                           (45,154), (44,160), (14,160), (10,136), (12,83))

    @staticmethod
    def bounds(widget):
        scale = max(1, min(widget.width(), widget.height())) / 330.
        area = QRectF(0, 0, 200 * scale, 320 * scale)
        area.moveCenter(QRectF(widget.rect()).center())
        return area

    @staticmethod
    def clamp(value):
        return max(-1., min(1., value))

    def pick(self, widget, position):
        area = self.bounds(widget)
        delta = position - area.center()
        widget.picked.emit(self.clamp(2 * delta.x() / area.width()),
                           self.clamp(2 * delta.y() / area.height()))

    @staticmethod
    def glow(painter, point, radius, color):
        gradient = QRadialGradient(point, radius)
        gradient.setColorAt(0, QColor(color))
        gradient.setColorAt(1, Qt.GlobalColor.transparent)
        painter.setBrush(gradient)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(point, radius, radius)

    def paint(self, widget, painter):
        area = self.bounds(widget)
        painter.save()
        painter.translate(area.center())
        painter.scale(area.width() / 200, area.height() / 320)
        painter.setPen(QPen(QColor('#11bde9ff'), 1))
        for i in range(-4, 5):
            painter.drawLine(-130, i * 40, 130, i * 40)
            painter.drawLine(i * 32, -165, i * 32, 165)
        self.glow(painter, QPointF(0, -45), 158, '#44126ed0')
        painter.setPen(QPen(QColor('#ab77c8fb'), 1.25))
        painter.setBrush(QColor('#7519609a'))
        painter.drawPolygon(self.head)
        painter.drawPolygon(self.body)
        for side in (-1, 1):
            painter.save()
            painter.scale(side, 1)
            painter.drawPolygon(self.arm)
            painter.drawPolygon(self.leg)
            painter.setBrush(QColor('#0a3055'))
            painter.setPen(QPen(QColor('#7ed6ff'), 1))
            for x, y in ((46,-91), (57,-46), (22,75), (22,8)):
                painter.drawEllipse(QPointF(x, y), 5, 5)
            painter.restore()
        x = self.clamp(widget.settings.anchor_x) * 100
        y = self.clamp(widget.settings.anchor_y) * 160
        painter.setPen(QPen(QColor('#ab68dfff'), 1))
        painter.drawLine(QPointF(-132, y), QPointF(132, y))
        painter.setPen(QPen(QColor('#6b68dfff'), 1))
        painter.drawLine(QPointF(x, -164), QPointF(x, 164))
        marker = QPointF(x, y)
        self.glow(painter, marker, 32, '#ca28ceff')
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor('#72e8ff'), 1.5))
        painter.drawEllipse(marker, 8, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#f2f8ff'))
        painter.drawEllipse(marker, 3, 3)
        painter.restore()


class AnchorPanel(QObject):
    """Lay out the real targeting sample and offset editors without squeezing.

    The ordinary reference canvas shows the complete pane. Smaller viewports
    paginate the same widgets. The diagram edits offsets relative to the chosen
    origin. Ranges shows the actual capture geometry including that origin.
    """
    def __init__(self, center, card, title, close, help_label, sample, rows, restore):
        super().__init__(card)
        self.center, self.card = center, card
        self.title, self.close, self.help = title, close, help_label
        self.help_text = help_label.text()
        self.help.setToolTip(self.help_text)
        self.sample, self.rows, self.restore = sample, tuple(rows), restore
        self.diagram = OffsetDiagram()
        self.sample.offset_diagram = self.diagram
        self.sample.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.sample.picked.connect(self.sync_offsets)
        self.ranges = QPushButton(center.t('Ranges'), card)
        self.ranges.setObjectName('settings208Action')
        self.ranges.setCheckable(True)
        self.ranges.setProperty('tuningLockExempt', True)
        self.ranges.setToolTip(center.t('Switch between the offset diagram and capture-scale ranges.'))
        self.ranges.toggled.connect(self.set_ranges)
        self.close.setAccessibleName(center.t('Close aim point offset'))
        self.close.setText('×')
        self.page_index, self.pages = 0, []
        self._original_fit = sample.fit_capture
        self._fitted = False
        self._busy = False
        self._signature = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.arrange)
        self.previous = QPushButton('‹', card)
        self.previous.setAccessibleName(center.t('Previous aim point page'))
        self.next = QPushButton('›', card)
        self.next.setAccessibleName(center.t('Next aim point page'))
        self.page_label = QLabel(card)
        self.page_label.setObjectName('settings208Help')
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fit_hint = QLabel(center.t('Preview fitted to panel'), card)
        self.fit_hint.setObjectName('settings208Help')
        self.fit_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for button in (self.previous, self.next):
            button.setObjectName('settings208Action')
            button.setProperty('tuningLockExempt', True)
        self.previous.clicked.connect(lambda: self.set_page(self.page_index - 1))
        self.next.clicked.connect(lambda: self.set_page(self.page_index + 1))
        layout = card.layout()
        while layout.count():
            layout.takeAt(0)
        layout.setEnabled(False)
        for widget in (title, close, help_label, sample, *rows, restore):
            widget.setParent(card)
        sample.setMinimumSize(0, 0)
        sample.setMaximumSize(16777215, 16777215)
        for widget in (card, title, help_label, close, self.ranges, *rows, restore):
            widget.installEventFilter(self)
        card.setProperty('settings208AnchorPanel', True)
        card._settings208_anchor_panel = self
        self.queue()

    def set_ranges(self, visible):
        self.sample.dragging = False
        self.sample.offset_diagram = None if visible else self.diagram
        self.ranges.setText(self.center.t('Offsets' if visible else 'Ranges'))
        self.sample.update()
        self._signature = None
        self.arrange()

    def sync_offsets(self, *_):
        pages = getattr(self.center, '_settings208_pages', None)
        if pages is not None:
            pages.sync_fields('anchor_x', 'anchor_y')

    @property
    def page_count(self):
        return max(1, len(self.pages))

    def set_page(self, index):
        self.page_index = max(0, min(self.page_count - 1, int(index)))
        self._signature = None
        self.arrange()

    def queue(self):
        if not self._busy and not self._timer.isActive():
            self._timer.start(0)

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.card and kind == QEvent.Type.Hide:
            self._set_fitted(False)
        if watched is self.card and kind == QEvent.Type.Show:
            self._signature = None
        if kind in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.FontChange,
                    QEvent.Type.StyleChange, QEvent.Type.LayoutRequest):
            self.queue()
        return False

    @staticmethod
    def _height(widget, width, minimum=0):
        widget.ensurePolished()
        height = max(minimum, widget.minimumHeight(), widget.minimumSizeHint().height())
        if widget.hasHeightForWidth():
            height = max(height, widget.heightForWidth(max(1, width)))
        return max(1, height)

    @staticmethod
    def _place(widget, x, y, width, height):
        rect = QRect(int(x), int(y), max(1, int(width)), max(1, int(height)))
        if widget.geometry() != rect:
            widget.setGeometry(rect)
        widget.show()

    def _set_fitted(self, fitted):
        fitted = bool(fitted)
        if fitted != self._fitted:
            if fitted:
                self._original_fit = self.sample.fit_capture
            self._fitted = fitted
            self.sample.set_fit_capture(True if fitted else self._original_fit)

    def arrange(self):
        if self._busy:
            return
        self._busy = True
        try:
            from settings208_preview import preview_scale
            scale = preview_scale(self.center)
            width, height = self.card.width(), self.card.height()
            margin, gap = round(13 * scale), max(3, round(4 * scale))
            short = height < 160 * scale
            if short:
                margin, gap = 8, 3
            copy = self.center.t('Drag the point to move it.') if short else self.help_text
            if self.ranges.isChecked() and not short:
                copy = self.center.t('Drag inside the box to change the aim point.')
            if self.help.text() != copy:
                self.help.setText(copy)
                self.help.setToolTip(copy)
            content_width = max(1, width - 2 * margin)
            close_width = max(round(28 * scale), self.close.sizeHint().width())
            ranges_width = max(round(64 * scale), self.ranges.sizeHint().width())
            close_height = self._height(self.close, close_width, round(25 * scale))
            title_width = max(1, content_width - close_width - ranges_width - 2 * gap)
            header_height = max(close_height, self._height(self.title, title_width))
            top = margin + header_height + gap
            row_height = max(round(32 * scale), *(max(row.editor.minimumHeight() + 2,
                row.caption.fontMetrics().height() + 4) for row in self.rows))
            for row in self.rows:
                row.setFixedHeight(row_height)
            help_height = self._height(self.help, content_width)
            restore_height = self._height(self.restore, content_width, round(26 * scale))
            unit = lambda n: round(n * scale)
            if (width >= unit(346) and height >= unit(545) and row_height <= unit(32)
                    and header_height <= unit(36) and restore_height <= unit(30)
                    and self._height(self.help, unit(306)) <= unit(38)):
                self._set_fitted(False)
                self.pages = [(self.help, self.sample, *self.rows, self.restore)]
                self.page_index = 0
                self._signature = None
                for widget in (self.previous, self.next, self.page_label, self.fit_hint):
                    widget.hide()
                left = (width - unit(346)) // 2
                end = left + unit(336) - close_width
                self._place(self.title, left + unit(20), unit(10), end - ranges_width - unit(28), unit(32))
                self._place(self.ranges, end - gap - ranges_width, unit(10), ranges_width, unit(32))
                self._place(self.close, end, unit(10), close_width, unit(32))
                self._place(self.help, left + unit(20), unit(43), unit(306), max(help_height, unit(20)))
                self._place(self.sample, (width - unit(330)) // 2, unit(100), unit(330), unit(330))
                for row, y in zip(self.rows, (446, 480)):
                    self._place(row, left + unit(19), unit(y), unit(306), row_height)
                self._place(self.restore, left + unit(19), unit(512), unit(306), restore_height)
                return
            # At 1x the normal 346x545 reference contains the square sample,
            # both real numeric rows and Restore, all in one pane.
            lower = help_height + (len(self.rows) + 2) * gap + len(self.rows) * row_height + restore_height
            full_side = min(content_width, height - top - margin - lower)
            sample_min = min(246, content_width)
            all_fit = full_side >= sample_min
            pager_height = max(round(27 * scale), self._height(self.previous, round(38 * scale)))
            available = max(1, height - top - margin - (pager_height + gap if not all_fit else 0))
            groups = [(self.help, self.sample, *self.rows, self.restore)] if all_fit else [(self.sample,)]
            if not all_fit:
                current, used = [], 0
                for widget, item_height in ((self.help, help_height),
                    *((row, row_height) for row in self.rows), (self.restore, restore_height)):
                    need = item_height + (gap if current else 0)
                    if current and used + need > available:
                        groups.append(tuple(current))
                        current, used = [], 0
                    current.append(widget)
                    used += item_height + (gap if len(current) > 1 else 0)
                if current:
                    groups.append(tuple(current))
            signature = (width, height, scale, header_height, row_height, help_height,
                         restore_height, tuple(tuple(id(widget) for widget in group) for group in groups), self.page_index)
            if signature == self._signature:
                return
            self._signature = signature
            self.pages = groups
            self.page_index = min(self.page_index, len(groups) - 1)
            self._place(self.title, margin, margin, title_width, header_height)
            self._place(self.ranges, width - margin - close_width - ranges_width - gap, margin,
                        ranges_width, close_height)
            self._place(self.close, width - margin - close_width, margin, close_width, close_height)
            for widget in (self.help, self.sample, *self.rows, self.restore, self.fit_hint):
                widget.hide()
            current = groups[self.page_index]
            y = top
            heights = {self.help: help_height, self.restore: restore_height,
                       **{row: row_height for row in self.rows}}
            for widget in current:
                if widget is self.sample:
                    side = min(content_width, full_side if all_fit else available)
                    fitting = side < sample_min
                    hint_height = self._height(self.fit_hint, content_width) if fitting else 0
                    if hint_height:
                        side = max(1, side - hint_height - gap)
                    self._set_fitted(fitting and self.card.isVisible())
                    self._place(widget, (width - side) // 2, y, side, side)
                    y += side + gap
                    if hint_height:
                        self._place(self.fit_hint, margin, y, content_width, hint_height)
                        y += hint_height + gap
                else:
                    self._place(widget, margin, y, content_width, heights[widget])
                    y += heights[widget] + gap
            if self.sample not in current:
                self._set_fitted(False)
            paged = len(groups) > 1
            for widget in (self.previous, self.next, self.page_label):
                widget.setVisible(paged)
            if paged:
                bottom = height - margin - pager_height
                button_width = max(round(38 * scale), self.previous.sizeHint().width())
                self._place(self.previous, margin, bottom, button_width, pager_height)
                self._place(self.next, width - margin - button_width, bottom, button_width, pager_height)
                self._place(self.page_label, margin + button_width + gap, bottom,
                            content_width - 2 * (button_width + gap), pager_height)
                self.page_label.setText(f'{self.page_index + 1} / {len(groups)}')
                self.previous.setEnabled(self.page_index > 0)
                self.next.setEnabled(self.page_index + 1 < len(groups))
        finally:
            self._busy = False
