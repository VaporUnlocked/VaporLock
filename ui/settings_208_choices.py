"""Native choice drawer with explicit pages and no scrolling."""
import math
from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QWidget, QPushButton, QLabel, QVBoxLayout, QHBoxLayout,
                               QGridLayout, QSizePolicy, QComboBox, QFrame, QLayout)
from settings_208_geometry import effective_scale


class ModelButton(QPushButton):
    """Keep the filename and extension visible even in a narrow status bar."""
    def __init__(self):
        super().__init__()
        self.setMinimumWidth(0)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event):
        from PySide6.QtWidgets import QStylePainter, QStyleOptionButton, QStyle
        option = QStyleOptionButton()
        self.initStyleOption(option)
        contents = self.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, self)
        label = self.text().replace('&&', '&')
        option.text = self.fontMetrics().elidedText(label, Qt.TextElideMode.ElideMiddle,
                                                   max(1, contents.width() - 4)).replace('&', '&&')
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        painter.end()


class PanelCombo(QComboBox):
    """Use adjacent options in the settings workspace and a native list elsewhere."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty('settings208SideChoice', True)

    def paintEvent(self, event):
        super().paintEvent(event)
        if getattr(self.window(), '_settings208_pages', None) is None:
            return
        scale = effective_scale(self.window())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.width() - 11 * scale, self.height() / 2)
        painter.scale(scale, scale)
        painter.setPen(QPen(QColor('#81c3f8' if self.isEnabled() else '#53677c'), 1.25))
        painter.drawPolyline([QPointF(-2, -3), QPointF(1, 0), QPointF(-2, 3)])
        painter.end()

    def showPopup(self):
        window = self.window()
        pages = getattr(window, '_settings208_pages', None)
        if pages is not None and window.stack.currentWidget() in pages.pages.values():
            pages.show_combo_choices(self, self.accessibleName())
        else:
            super().showPopup()


class ChoiceCard(QFrame):
    """Keep short menus close to their heading and paginate long ones."""
    def __init__(self, title, source, entries, selected, choose, close, page):
        super().__init__(page)
        self.setObjectName('settings208Card')
        self.setProperty('settings208ChoicePanel', True)
        host = page.columns._drawer
        self.setProperty('settings208FromDetail', bool(host and host.isAncestorOf(source)))
        body = QVBoxLayout(self)
        body.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        heading = QHBoxLayout()
        self.title = QLabel(title)
        self.title.setObjectName('settings208SectionTitle')
        self.title.setWordWrap(True)
        self.title.setMinimumWidth(0)
        heading.addWidget(self.title, 1)
        self.back = QPushButton('Back')
        self.back.setObjectName('settings208Action')
        self.back.clicked.connect(close)
        heading.addWidget(self.back)
        body.addLayout(heading)
        self.selector = ChoicePages(entries, selected, choose, self)
        body.addWidget(self.selector, 1)

    def height_for_width(self, width, scale):
        pad, gap = round(11 * scale), round(6 * scale)
        self.layout().setContentsMargins(pad, pad, pad, pad)
        self.layout().setSpacing(gap)
        available = max(1, width - 2 * (pad + self.frameWidth()))
        title_width = max(1, available - self.back.sizeHint().width() - gap)
        heading = max(self.back.sizeHint().height(), self.title.heightForWidth(title_width))
        rows, stride = self.selector.measure(available)
        return 2 * (pad + self.frameWidth()) + heading + gap + rows * stride


class ChoicePages(QWidget):
    def __init__(self, entries, selected, choose, parent=None):
        super().__init__(parent)
        self.page_index = 0
        self.page_count = 1
        self.entries = entries
        self.selected, self.choose = selected, choose
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.outer.setSpacing(6)
        self.body = QWidget()
        self.grid = QGridLayout(self.body)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(5)
        self.outer.addWidget(self.body, 1)
        self.pager = QWidget()
        bar = QHBoxLayout(self.pager)
        bar.setContentsMargins(0, 0, 0, 0)
        previous, following = QPushButton('‹'), QPushButton('›')
        previous.setAccessibleName('Previous choices')
        following.setAccessibleName('Next choices')
        previous.clicked.connect(lambda: self.set_page(self.page_index - 1))
        following.clicked.connect(lambda: self.set_page(self.page_index + 1))
        self.caption = QLabel()
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.addWidget(previous); bar.addWidget(self.caption, 1); bar.addWidget(following)
        self.previous, self.next = previous, following
        self.outer.addWidget(self.pager)
        self.buttons = []
        for label, value in self.entries:
            button = QPushButton(label.replace('&', '&&'), self.body)
            button.setCheckable(True); button.setChecked(value == selected)
            button.setObjectName('settings208Choice')
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(lambda checked=False, option=value: self.choose(option))
            self.buttons.append(button)
        self._signature = None
        QTimer.singleShot(0, self.arrange)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def set_page(self, index):
        self.page_index = max(0, min(self.page_count - 1, int(index)))
        self.arrange()

    def measure(self, width):
        scale = effective_scale(self.window())
        gap = round(4 * scale)
        self.grid.setSpacing(gap)
        height = max(round(27 * scale), max((button.sizeHint().height() for button in self.buttons), default=0))
        needed_width = max((button.sizeHint().width() for button in self.buttons), default=0)
        self.columns = 2 if len(self.buttons) > 15 and width >= max(round(240*scale), needed_width * 2 + gap) else 1
        return max(1, math.ceil(len(self.buttons) / self.columns)), height + gap

    def arrange(self):
        if not hasattr(self, 'buttons'): return
        total, stride = self.measure(self.width())
        columns = self.columns
        height = stride - self.grid.spacing()
        reserve = 0 if total * stride <= self.height() + self.grid.spacing() else self.pager.sizeHint().height() + self.outer.spacing()
        rows = max(1, (self.height() - reserve + self.grid.spacing()) // stride)
        capacity = rows * columns
        self.page_count = max(1, math.ceil(len(self.buttons) / capacity))
        self.page_index = min(self.page_index, self.page_count - 1)
        signature = (capacity, columns, height, self.width(), self.page_index)
        if signature != self._signature:
            while self.grid.count(): self.grid.takeAt(0)
            for index in range(self.grid.rowCount()): self.grid.setRowStretch(index, 0)
            for button in self.buttons: button.hide()
            start = self.page_index * capacity
            for index, button in enumerate(self.buttons[start:start + capacity]):
                label = self.entries[start + index][0]
                budget = (self.width() - (columns - 1) * self.grid.spacing()) // columns
                text = button.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight,
                        max(1, budget - round(14 * effective_scale(self.window()))))
                button.setText(text.replace('&', '&&'))
                button.setFixedHeight(height)
                self.grid.addWidget(button, index // columns, index % columns)
                button.show()
            self.grid.setRowStretch(rows, 1)
            self._signature = signature
        self.pager.setVisible(self.page_count > 1)
        self.previous.setEnabled(self.page_index > 0)
        self.next.setEnabled(self.page_index + 1 < self.page_count)
        self.caption.setText(f'{self.page_index + 1} / {self.page_count}')
