"""Native, responsive shell for the 2.0.8 settings reference.

Only presentation is owned here. Existing ControlCenter widgets keep their
signals, profile guards, emergency Stop, and native command ownership.
"""
from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
import json
import re
import tempfile
import weakref

from shiboken6 import isValid

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QBoxLayout, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMenu, QPushButton, QSizePolicy, QStackedWidget, QLayout,
    QAbstractButton, QKeySequenceEdit, QPlainTextEdit, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from mission_layout import ActionFlow
from settings_208_geometry import effective_scale


_ICON_NAMES = {
    'aim': 'target', 'aim_assist': 'target', 'motion': 'pulse', 'tracking': 'search',
    'targeting': 'target', 'activation': 'key', 'detection': 'detection',
    'prediction': 'movement', 'overlay': 'display', 'capture': 'image',
    'inference': 'chip', 'output': 'games', 'drift': 'pulse',
    'shortcuts': 'keyboard', 'system': 'gear', 'collection': 'database',
    'annotation': 'tag', 'training': 'model', 'cloud': 'model',
    'recipe': 'filter', 'profiles': 'profiles', 'model': 'model',
    'overview': 'overview', 'diagnostics': 'chart', 'misc': 'wrench',
}


# The reference draws these small line icons around a common center. Use
# route keys so changing the navigation order cannot swap their meanings.
_RAIL_ART = {
    'aim': '<circle r="8"/><circle r="1.5" fill="currentColor"/><path d="M0 -11v5M0 11v-5M-11 0h5M11 0h-5"/>',
    'motion': '<path d="M-10 0h6l3 -9 5 17 3 -8h4"/>',
    'tracking': '<circle cx="2" cy="-1" r="6"/><circle cx="2" cy="-1" r="1.5" fill="currentColor"/><path d="M-9 9l6 -5"/>',
    'targeting': '<path d="M3 8h5v-5M8 -3v-5h-5M-3 -8h-5v5M-8 3v5h5"/>',
    'activation': '<rect x="-6" y="-10" width="13" height="20" rx="6"/><path d="M0 -5v4"/>',
    'detection': '<path d="M-11 0l6 -6h9l7 6 -7 6h-9Z"/><circle r="2.5" fill="currentColor"/>',
    'prediction': '<path d="M-11 -6l5 6 -5 6M-5 -6l5 6 -5 6M1 -6l5 6 -5 6"/>',
    'overlay': '<rect x="-9" y="-7" width="18" height="13" rx="1"/><path d="M0 6v4M-5 10h10"/>',
    'capture': '<rect x="-10" y="-6" width="20" height="14" rx="3"/><circle cy="1" r="4"/><path d="M-4 -9h8"/>',
    'inference': '<rect x="-7" y="-7" width="14" height="14" rx="2"/><path d="M-3 -10v3M3 -10v3M-3 7v3M3 7v3M-10 -3h3M-10 3h3M7 -3h3M7 3h3"/><rect x="-3" y="-3" width="6" height="6" fill="currentColor"/>',
    'output': '<path d="M-10 -6h6l4 4h7l3 3v6h-6l-3 -3h-2l-3 3h-6ZM-7 0h6M-4 -3v6"/><circle cx="5" cy="1" r="1"/>',
    'drift': '<path d="M-10 -6l7 -2 7 3 6 -1M-10 0l7 -2 7 3 6 -1M-10 6l7 -2 7 3 6 -1"/>',
    'shortcuts': '<rect x="-10" y="-6" width="20" height="13" rx="2"/><path d="M-6 -2h2M-1 -2h2M4 -2h2M-5 3h10"/>',
    'system': '<path d="M-9 -6h18M-9 0h18M-9 6h18"/><g fill="currentColor"><circle cx="4" cy="-6" r="2"/><circle cx="-4" r="2"/><circle cx="4" cy="6" r="2"/></g>',
    'collection': '<path d="M-10 -6l10 4 10 -4M-10 -1l10 4 10 -4M-10 4l10 4 10 -4"/>',
    'annotation': '<path d="M-8 -8H2l8 8 -10 10 -8 -8Z"/><circle cx="-3" cy="-3" r="1.5"/>',
    'datasets': '<ellipse cy="-6" rx="8" ry="3"/><path d="M-8 -6V6c0 4 16 4 16 0V-6M-8 0c0 4 16 4 16 0"/>',
    'training': '<path d="M-8 6l8 -14 8 14M0 6V-8"/><g fill="currentColor"><circle cy="-8" r="2"/><circle cx="-8" cy="6" r="2"/><circle cy="6" r="2"/><circle cx="8" cy="6" r="2"/></g>',
    'cloud': '<path d="M-6 7a5 5 0 0 1 0 -10a6 6 0 0 1 12 0a5 5 0 0 1 0 10Z"/>',
    'recipe': '<path d="M-8 -6h2M-2 -6H9M-8 0h2M-2 0H9M-8 6h2M-2 6H9"/>',
}


@lru_cache(maxsize=len(_RAIL_ART))
def _rail_icon(route):
    from mission_icons import svg_icon
    source = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-12 -12 24 24" '
              'fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round">'
              + _RAIL_ART[route] + '</svg>')
    return svg_icon(source, '#91b5d5', '#72e8ff', '#7594ad')


def _reference_font(role='ui', pixel_size=13):
    try:
        from settings_208_style import reference_font
        return reference_font(role, pixel_size)
    except ImportError:
        font = QFont('Inter' if role != 'brand' else 'Barlow Condensed')
        font.setPixelSize(pixel_size)
        font.setBold(role in ('strong', 'brand'))
        font.setItalic(role == 'brand')
        return font


class StatusLabel(QLabel):
    """Preserve the actual status value first, even on a narrow display."""
    def paintEvent(self, event):
        title, separator, value = self.text().partition('   ')
        if not separator:
            return super().paintEvent(event)
        painter = QPainter(self)
        strong = self.font()
        strong.setBold(True)
        box = self.contentsRect()
        gap = self.fontMetrics().horizontalAdvance('   ')
        label_width = self.fontMetrics().horizontalAdvance(title)
        metrics = QFontMetrics(strong)
        if label_width + gap + metrics.horizontalAdvance(value) <= box.width():
            painter.setPen(QColor('#b2cbe4'))
            painter.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
            box.setLeft(box.left() + label_width + gap)
        painter.setPen(QColor('#f2f8ff'))
        painter.setFont(strong)
        painter.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(value, Qt.TextElideMode.ElideMiddle, box.width()))
        painter.end()


def _plain_label(text='', name='settings208Status'):
    label = StatusLabel(text) if name == 'settings208Status' else QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setMinimumWidth(0)
    return label


class ReferenceCommandFlow(ActionFlow):
    """Reference button spacing, with native wrapping only when needed."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.factor = 1.
        self.setSpacing(0)

    def naturalWidth(self):
        items = [item for item in self._items if not item.isEmpty()]
        return sum(self.itemSize(item).width() for item in items) + sum(round(v * self.factor) for v in (10, 2, 5, 6)[:max(0, len(items) - 1)])

    def _arrange(self, rect, place):
        x, y, height = rect.x(), rect.y(), 0
        items = [item for item in self._items if not item.isEmpty()]
        maximum_height = max((self.itemSize(item).height() for item in items), default=0)
        if place and self._arrange(QRect(0, 0, rect.width(), 0), False) <= maximum_height:
            y += max(0, (rect.height() - maximum_height + 1) // 2)
        for index, item in enumerate(items):
            size = self.itemSize(item)
            gap = round((10, 2, 5, 6)[index - 1] * self.factor) if index else 0
            if x > rect.x() and x + gap + size.width() > rect.x() + rect.width():
                x = rect.x(); y += height + round(4 * self.factor); height = 0; gap = 0
            x += gap
            if place:
                item.setGeometry(QRect(x, y, size.width(), size.height()))
            x += size.width()
            height = max(height, size.height())
        return y - rect.y() + height


class SettingsSearch(QLineEdit):
    """Draw the magnifier and existing slash shortcut at native resolution."""
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_icons()

    def _fit_icons(self):
        scale = effective_scale(self.window())
        self._icons = self.width() >= round(168 * scale)
        self.setTextMargins(round(22 * scale) if self._icons else 0, 0, 0, 0)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not getattr(self, '_icons', False):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = effective_scale(self.window())
        painter.translate(0, self.height() / 2)
        painter.scale(scale, scale)
        painter.setPen(QPen(QColor('#b2cbe4'), 1.3))
        painter.drawEllipse(QPointF(14, -1), 4.5, 4.5)
        painter.drawLine(QPointF(17, 2), QPointF(21, 6))
        if not self.text():
            painter.setFont(_reference_font('ui', 13))
            painter.drawText(QPointF(self.width() / scale - 17, 5), '/')
        painter.end()


class Settings208Brand(QWidget):
    """The reference's vector VL mark and two-colour condensed wordmark."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('settings208Brand')
        self.setAccessibleName('VaporLock')
        self.setFixedSize(129, 35)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(self.width() / 129., self.height() / 35.)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.save()
        painter.translate(2, 9)
        painter.scale(.4, .4)
        for points, ink in (
            (((0, 0), (12, 0), (25, 31), (38, 0), (50, 0), (30, 46), (20, 46)), '#72e8ff'),
            (((39, 34), (48, 13), (50, 13), (50, 37), (65, 37), (65, 46), (39, 46)), '#f2f8ff'),
        ):
            path = QPainterPath(QPointF(*points[0]))
            for point in points[1:]:
                path.lineTo(QPointF(*point))
            path.closeSubpath()
            painter.fillPath(path, QColor(ink))
        painter.restore()
        painter.setPen(QColor(176, 220, 255, 56))
        painter.drawLine(128, 5, 128, 30)
        font = _reference_font('brand', 18)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        baseline = (35 + metrics.ascent() - metrics.descent()) / 2
        painter.setPen(QColor('#f2f8ff'))
        painter.drawText(QPointF(35, baseline), 'VAPOR')
        painter.setPen(QColor('#72e8ff'))
        painter.drawText(QPointF(35 + metrics.horizontalAdvance('VAPOR'), baseline), 'LOCK')
        painter.end()


class Settings208Navigation(QFrame):
    """Flat reference sidebar, with an accessible section chooser in portrait."""

    routeRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('settings208Navigation')
        self._routes = []
        self._all_titles = {}
        self._caption_timer = QTimer(self)
        self._caption_timer.setSingleShot(True)
        self._caption_timer.timeout.connect(self._fit_captions)
        # Portrait-to-landscape can restore the rail before Qt applies the
        # smaller desktop font. Measure rows again once that change settles.
        self._caption_timer.timeout.connect(self._paginate)
        self.buttons = {}
        self._compact = False
        self._presentation = None
        self._current = ''
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.body = QWidget()
        self.body.setObjectName('settings208NavigationBody')
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 14, 0, 8)
        self.body_layout.setSpacing(1)
        layout.addWidget(self.body, 1)
        self.pager = QWidget(self)
        page_row = QHBoxLayout(self.pager)
        page_row.setContentsMargins(5, 3, 5, 3)
        page_row.setSpacing(3)
        self.previous_page = QToolButton()
        self.previous_page.setText('‹')
        self.previous_page.setAccessibleName('Previous settings sections')
        self.next_page = QToolButton()
        self.next_page.setText('›')
        self.next_page.setAccessibleName('Next settings sections')
        self.page_label = QLabel()
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        page_row.addWidget(self.previous_page)
        page_row.addWidget(self.page_label, 1)
        page_row.addWidget(self.next_page)
        self.previous_page.clicked.connect(lambda: self._change_page(-1))
        self.next_page.clicked.connect(lambda: self._change_page(1))
        layout.addWidget(self.pager)
        self.pager.hide()
        self._page = 0
        self._page_count = 1
        self._page_size = 20
        self._dividers = []
        self._paginating = False
        self.compact = QComboBox(self)
        self.compact.setObjectName('settings208NavCombo')
        self.compact.setAccessibleName('Settings section')
        self.compact.setProperty('tuningLockExempt', True)
        self.compact.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.compact.setMinimumContentsLength(10)
        self.compact.setMaxVisibleItems(20)
        self.compact.currentIndexChanged.connect(self._combo_changed)
        layout.addWidget(self.compact)
        self.compact.hide()

    @staticmethod
    def _normalise(routes):
        entries = routes.items() if isinstance(routes, Mapping) else routes
        result = []
        for entry in entries:
            if isinstance(entry, Mapping):
                key = entry.get('key', entry.get('route'))
                title = entry.get('title', entry.get('label', key))
                icon = entry.get('icon')
                divider = bool(entry.get('separator_before', False))
            else:
                key, title, *options = entry
                if isinstance(title, Mapping):
                    data = title
                    title = data.get('title', data.get('label', key))
                    icon = data.get('icon')
                    divider = bool(data.get('separator_before', False))
                else:
                    icon = options[0] if options else None
                    divider = bool(options[1]) if len(options) > 1 else False
            if not isinstance(key, str) or not key or not isinstance(title, str) or not title:
                raise ValueError('A settings route requires a key and display title')
            result.append((key, title, icon or _ICON_NAMES.get(key.rsplit('.', 1)[-1], 'gear'), divider))
        if len({row[0] for row in result}) != len(result):
            raise ValueError('Settings navigation routes must be unique')
        return result

    def set_routes(self, routes):
        entries = self._normalise(routes)
        self._all_titles = {row[0]: row[1] for row in entries}
        reference = [row for row in entries if row[0].startswith('settings208.') and row[0] != 'settings208.search']
        entries = (reference or entries)[:20]
        self._dividers = []
        self._page = 0
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.buttons.clear()
        self._routes = entries
        self.compact.blockSignals(True)
        self.compact.clear()
        for key, title, icon_name, divider in entries:
            if divider:
                line = QFrame(self.body)
                line.setObjectName('settings208NavDivider')
                line.setFrameShape(QFrame.Shape.NoFrame)
                self.body_layout.addWidget(line)
                self._dividers.append((key, line))
            button = QPushButton(title.replace('&', '&&'), self.body)
            button.setObjectName('settings208NavButton')
            button.setCheckable(True)
            button.installEventFilter(self)
            button.setAccessibleName(title)
            button.setMinimumHeight(0)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _checked=False, route=key: self.routeRequested.emit(route))
            try:
                from mission_icons import icon
                section = key.removeprefix('settings208.')
                image = (_rail_icon(section) if section in _RAIL_ART and key.startswith('settings208.')
                         else icon(icon_name, '#bfd1e6', '#72e8ff', '#7594ad'))
                button.setIcon(image)
                button.setIconSize(QSize(14, 14))
                self.compact.addItem(image, title, key)
            except (OSError, ValueError):
                self.compact.addItem(title, key)
            self.buttons[key] = button
            self.body_layout.addWidget(button)
        self.body_layout.addStretch(1)
        self.compact.blockSignals(False)
        self.set_current_route(self._current if self._current in self.buttons else
                               (entries[0][0] if entries else ''))
        self.set_compact(self._compact, force=True)
        self._paginate()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._caption_timer.start(0)
        return False

    def _fit_captions(self):
        # Keep the original glyph proportions. The rail gets wider or changes
        # to its compact chooser when natural captions no longer fit.
        for button in self.buttons.values():
            if not isValid(button):
                continue
            current = button.font()
            if current.stretch() != 100:
                current.setStretch(100)
                button.setFont(current)

    def rail_width(self):
        self._fit_captions()
        factor = effective_scale(self.window())
        size = round(14 * factor)
        for button in self.buttons.values():
            if button.iconSize().width() != size:
                button.setIconSize(QSize(size, size))
        natural = max((button.sizeHint().width() for button in self.buttons.values()), default=0)
        return max(round(142 * factor), natural + round(factor))

    def _combo_changed(self, index):
        key = self.compact.itemData(index)
        if key:
            self.routeRequested.emit(key)

    def set_current_route(self, key):
        self._current = key
        for route, button in self.buttons.items():
            button.setChecked(route == key)
        self.compact.blockSignals(True)
        self.compact.setCurrentIndex(self.compact.findData(key))
        self.compact.setPlaceholderText(self._all_titles.get(key, key.replace('_', ' ').title()))
        self.compact.blockSignals(False)
        keys = [row[0] for row in self._routes]
        if key in keys:
            page = keys.index(key) // max(1, self._page_size)
            if page != self._page:
                self._page = page
                self._paginate()

    def set_compact(self, compact, *, force=False):
        compact = bool(compact)
        owner = getattr(self.window(), '_live_owner', None)
        factor = effective_scale(self.window())
        rail_width = self.rail_width()
        presentation = (compact, rail_width)
        if presentation == self._presentation and not force:
            return
        self._presentation = presentation
        self._compact = compact
        self.body.setVisible(not compact)
        self.pager.setVisible(not compact and self._page_count > 1)
        self.compact.setVisible(compact)
        self.setMinimumWidth(0 if compact else rail_width)
        self.setMaximumWidth(16777215 if compact else rail_width)
        self.setSizePolicy(QSizePolicy.Policy.Expanding if compact else QSizePolicy.Policy.Fixed,
                           QSizePolicy.Policy.Fixed if compact else QSizePolicy.Policy.Expanding)
        self.layout().setContentsMargins(*(round(v * factor) for v in (10, 6, 10, 6)) if compact else (0, 0, 0, 0))
        self.body_layout.setContentsMargins(*(round(v * factor) for v in (0, 14, 0, 8)))
        self.body_layout.setSpacing(round(factor))
        self.setProperty('compact', compact)
        self.updateGeometry()
        self._paginate()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._paginate()

    def _change_page(self, delta):
        self._page = max(0, min(self._page_count - 1, self._page + delta))
        self._paginate()

    def _paginate(self):
        if self._paginating or self._compact or not self._routes:
            return
        self._paginating = True
        try:
            factor = effective_scale(self.window())
            count = len(self._routes)
            minimum = max(round(21 * factor), max((max(button.fontMetrics().height() + round(6 * factor), button.minimumSizeHint().height()) for button in self.buttons.values()), default=21))
            available = max(1, self.height() - round(22 * factor) - len(self._dividers) * round(10 * factor) - max(0, count - 1) * round(factor))
            pager_height = round(32 * factor)
            self._page_count = 1 if count * minimum <= available else max(1, (count + max(1, (available - pager_height) // minimum) - 1) // max(1, (available - pager_height) // minimum))
            self._page_size = (count + self._page_count - 1) // self._page_count
            self._page = max(0, min(self._page, self._page_count - 1))
            self.pager.setVisible(self._page_count > 1)
            row_height = max(minimum, min(round(25 * factor), (available - (pager_height if self._page_count > 1 else 0)) // self._page_size))
            start, end = self._page * self._page_size, (self._page + 1) * self._page_size
            visible = {row[0] for row in self._routes[start:end]}
            for key, button in self.buttons.items():
                button.setVisible(key in visible)
                button.setFixedHeight(row_height)
            for key, divider in self._dividers:
                divider.setVisible(key in visible and key != self._routes[start][0])
                divider.setFixedHeight(round(9 * factor))
            self.previous_page.setEnabled(self._page > 0)
            self.next_page.setEnabled(self._page + 1 < self._page_count)
            self.page_label.setText(f'{self._page + 1} / {self._page_count}')
            self._caption_timer.start(0)
        finally:
            self._paginating = False

    def sizeHint(self):
        return QSize(157, 42 if self._compact else 560)


class Settings208Columns(QWidget):
    """Two native settings columns and an optional true-size detail panel."""

    def __init__(self, parent=None, *, split_at=790):
        super().__init__(parent)
        self.setObjectName('settings208Columns')
        self._items = []
        self._drawer = None
        self._split_at = split_at
        self._mode = None
        self._replaced_visibility = {}
        self._arranging = False
        layout = QGridLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(10)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

    def addWidget(self, widget):
        self._items.append(widget)
        widget.setMinimumWidth(0)
        self._mode = None
        self.arrange()

    add = addWidget

    def set_drawer(self, widget):
        if self._drawer is not None:
            self.layout().removeWidget(self._drawer)
            self._drawer.setProperty('settings208LayoutHidden', False)
            self._drawer.hide()
        self._drawer = widget
        if widget is not None:
            host = self.parentWidget() if self.property('settings208ExternalDrawer') else self
            widget.setParent(host or self)
            widget.setMinimumWidth(0)
        self._mode = None
        self.arrange()

    def set_drawer_visible(self, visible):
        if self._drawer is not None:
            self._drawer.setProperty('settings208LayoutHidden', False)
            self._drawer.setVisible(visible)
            self._mode = None
            self.arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def arrange(self):
        if self._arranging:
            return
        self._arranging = True
        try:
            drawer = self._drawer is not None and not self._drawer.isHidden()
            external = bool(self.property('settings208ExternalDrawer'))
            owner = getattr(self.window(), '_live_owner', None)
            factor = effective_scale(self.window())
            width = max(1, self.width())
            gap = round(12 * factor)
            self.layout().setHorizontalSpacing(gap)
            requested = self._drawer.property('settings208DrawerWidth') if drawer else None
            drawer_width = min(width, round((int(requested) if requested else 296) * factor))
            side = drawer and width >= round(374 * factor) + drawer_width + 2 * gap
            force_one = bool(self.property('settings208ForceOneColumn'))
            columns = 2 if not force_one and (external or not drawer) and width >= max(self._split_at, round(720 * factor)) else 1
            main_width = min(round(374 * factor), width)
            mode = (columns, side, drawer, len(self._items), main_width, drawer_width, external)
            if self._mode == mode:
                return
            self._mode = mode
            grid = self.layout()
            for widget in self._items:
                grid.removeWidget(widget)
            if self._drawer is not None:
                grid.removeWidget(self._drawer)
            for col in range(3):
                grid.setColumnMinimumWidth(col, 0)
                grid.setColumnStretch(col, 0)
            if external:
                # The page reserves space for its independent native panes.
                for widget, hidden in self._replaced_visibility.items():
                    if isValid(widget):
                        widget.setVisible(not hidden)
                self._replaced_visibility.clear()
                for index, widget in enumerate(self._items):
                    widget.setFixedWidth(main_width)
                    grid.addWidget(widget, index // columns, index % columns,
                                   Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
                grid.setColumnStretch(2, 1)
            elif drawer and not side:
                # A portrait panel is a page, never a second vertically hidden
                # pane. Its Close action restores exactly the previous cards.
                for widget in self._items:
                    if widget not in self._replaced_visibility:
                        self._replaced_visibility[widget] = widget.isHidden()
                    widget.hide()
                self._drawer.setFixedWidth(drawer_width)
                grid.addWidget(self._drawer, 0, 0, 1, 3,
                               Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
                grid.setColumnStretch(0, 1)
            else:
                for widget, hidden in self._replaced_visibility.items():
                    if isValid(widget):
                        widget.setVisible(not hidden)
                self._replaced_visibility.clear()
                for index, widget in enumerate(self._items):
                    widget.setFixedWidth(main_width)
                    grid.addWidget(widget, index // columns, index % columns,
                                   Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
                if drawer:
                    self._drawer.setFixedWidth(drawer_width)
                    grid.addWidget(self._drawer, 0, 2, max(1, len(self._items)), 1,
                                   Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
                    grid.setColumnStretch(1, 1)
                else:
                    grid.setColumnStretch(2, 1)
            self.updateGeometry()
        finally:
            self._arranging = False


class Settings208Drawer(QFrame):
    closed = Signal()

    def __init__(self, title, content=None, parent=None):
        super().__init__(parent)
        self.setObjectName('settings208Drawer')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 14, 15, 14)
        layout.setSpacing(12)
        row = QHBoxLayout()
        heading = _plain_label(title, 'settings208Title')
        row.addWidget(heading, 1)
        self.close_button = QPushButton('Close')
        self.close_button.setObjectName('settings208Action')
        self.close_button.clicked.connect(self.close_panel)
        row.addWidget(self.close_button)
        layout.addLayout(row)
        self.content = content
        if content is not None:
            layout.addWidget(content)

    def close_panel(self):
        self.hide()
        self.closed.emit()
        parent = self.parentWidget()
        if isinstance(parent, Settings208Columns):
            parent.arrange()


class Settings208Layout(QObject):
    routeRequested = Signal(str)
    searchChanged = Signal(str)
    aimPreviewRequested = Signal(bool)
    vaporIntensityChanged = Signal(int)
    vaporMotionChanged = Signal(bool)

    def __init__(self, center, routes=None):
        super().__init__(center)
        self.center = center
        self._disposed = False
        self._applied_vapor = None
        self._arrange_timer = QTimer(self)
        self._arrange_timer.setSingleShot(True)
        self._arrange_timer.timeout.connect(self._finish_arrangement)
        self._refresh_viewport = False
        self._appearance_timer = QTimer(self)
        self._appearance_timer.setSingleShot(True)
        self._appearance_timer.timeout.connect(self._apply_visual_appearance)
        self._style_key = None
        self._viewport_style = ''
        self._interactive_resize = False
        center.destroyed.connect(self.dispose)
        self._arranging = False
        self._mode = None
        self._scale_hint = None
        self._footer_mode = None
        self._last_help = None
        self._intensity, self._motion = self._read_vapor_preferences()
        self._build_header()
        self._build_navigation(routes or getattr(center, '_settings208_routes', ()))
        self._build_footer()
        center.installEventFilter(self)
        center.workspace_root.installEventFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(250)
        self._refresh_timer.timeout.connect(self.refresh)
        self._refresh_timer.start()
        self.refresh()
        self._arrange_timer.start(0)

    def dispose(self, *_args):
        self._disposed = True
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        if hasattr(self, '_refresh_timer'):
            self._refresh_timer.stop()
        self._arrange_timer.stop()
        self._appearance_timer.stop()

    def _apply_visual_appearance(self):
        if self._disposed or not isValid(self.center): return
        self._scale_hint = None
        self._mode = self._footer_mode = None
        if hasattr(self.center, '_settings208_pages'):
            self.refresh_scale()
        else:
            apply = getattr(self.center, 'apply_ui_appearance', None)
            if apply is not None: apply()
            self.arrange()

    def interactive_resize(self, active):
        """Keep the existing type scale while Windows is tracking the window edge."""
        if self._interactive_resize == active:
            return
        self._interactive_resize = active
        if not active:
            self.arrange()

    def refresh_scale(self):
        """Reflow only the visible settings and bars. Never restyle the window on resize."""
        from settings_208_style import reference_stylesheet
        center = self.center
        scale = getattr(getattr(center, '_live_owner', None), '_scale', '1')
        zoom = getattr(center, '_settings208_visual_scale', 1.)
        if self._style_key != (scale, zoom):
            self._style_key = (scale, zoom)
            # At design size all rules are already inherited from the base theme.
            self._viewport_style = reference_stylesheet(scale, zoom) if zoom != 1. else ''
            for widget in (self.header, self.navigation, self.footer):
                self.scale_page(widget)
        self.arrange()
        page = center.stack.currentWidget()
        if page is not None and page.objectName() == 'settings208Page':
            self.scale_page(page)
            # Qt commits the wrapped header/footer on the next event turn.
            # Measuring now can move every editor to a compact layout and back.
            self._refresh_viewport = True
            self._arrange_timer.start(0)

    @property
    def scale_pending(self):
        return self._refresh_viewport or self._appearance_timer.isActive()

    def _finish_arrangement(self):
        self.arrange()
        if self._refresh_viewport and not self._appearance_timer.isActive():
            self._refresh_viewport = False
            page = self.center.stack.currentWidget()
            if page is not None and page.objectName() == 'settings208Page':
                page.refresh()

    def scale_page(self, page):
        if page.styleSheet() != self._viewport_style:
            page.setStyleSheet(self._viewport_style)

    @staticmethod
    def _read_vapor_preferences():
        from localization import preference_path
        try:
            raw = preference_path().read_bytes()
            if len(raw) > 1024 * 1024:
                return 1, True
            preferences = json.loads(raw)
            value = preferences.get('settings208Vapor', {}) if isinstance(preferences, dict) else {}
            intensity = value.get('intensity', 1)
            motion = value.get('motion', True)
            return (intensity if type(intensity) is int and 0 <= intensity <= 3 else 1,
                    motion if type(motion) is bool else True)
        except (OSError, ValueError, TypeError, AttributeError):
            return 1, True

    def _persist_vapor_preferences(self):
        from localization import preference_path
        path = preference_path()
        temporary = None
        try:
            if path.is_file():
                raw = path.read_bytes()
                if len(raw) > 1024 * 1024:
                    raise ValueError('Oversized interface preferences')
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError('Invalid interface preferences')
            else:
                payload = {}
            payload['settings208Vapor'] = {'intensity': self._intensity, 'motion': self._motion}
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                             prefix='.settings208-', suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(payload, stream, ensure_ascii=False, allow_nan=False)
            temporary.replace(path)
            temporary = None
            return True
        except (OSError, ValueError, TypeError):
            message = 'Could not save interface effects preferences.'
            self.vapor_intensity.setToolTip(message)
            self.vapor_pause.setToolTip(message)
            if hasattr(self.center, 'log'):
                self.center.log('WARN', message)
            return False
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def _build_header(self):
        center = self.center
        self.header = center.command_bar
        self.header.setProperty('settings208', True)
        grid = self.header.layout()
        while grid.count():
            item = grid.takeAt(0)
            if item.widget():
                item.widget().hide()
        grid.setContentsMargins(13, 5, 12, 5)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(5)
        self.brand = Settings208Brand(self.header)
        self.profile = QFrame(self.header)
        self.profile.setObjectName('settings208Profile')
        row = QHBoxLayout(self.profile)
        row.setContentsMargins(4, 0, 2, 0)
        row.setSpacing(6)
        manage = self.manage_profile = QPushButton('Profile')
        manage.setObjectName('settings208Action')
        manage.setToolTip('Manage profiles')
        manage.setFixedWidth(40)
        manage.setStyleSheet('padding:0px; border:0px; min-width:0px;')
        manage.clicked.connect(lambda: self.routeRequested.emit('profiles'))
        row.addWidget(manage)
        center.profile_quick_switch.setParent(self.profile)
        center.profile_quick_switch.setMinimumWidth(65)
        center.profile_quick_switch.setMaximumWidth(110)
        center.profile_quick_switch.setVisible(True)
        row.addWidget(center.profile_quick_switch, 1)
        self.profile.setMinimumWidth(118)
        self.profile.setMaximumWidth(160)
        self.search = SettingsSearch(self.header)
        self.search.setObjectName('settings208Search')
        self.search.setPlaceholderText('Search settings')
        self.search.setAccessibleName('Search settings')
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(130)
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(self.searchChanged)
        self.search.returnPressed.connect(self._activate_search)
        self.search.setProperty('tuningLockExempt', True)
        self.search.installEventFilter(self)
        from mission_layout import ActionFlow, ActionRow
        self.commands = ActionRow(self.header)
        row = ReferenceCommandFlow(self.commands)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.preview_button = QPushButton('Aim preview')
        self.preview_button.setCheckable(True)
        self.preview_button.setToolTip('Show live detections from the current capture session')
        self.preview_button.setObjectName('settings208Action')
        self.preview_button.toggled.connect(self.aimPreviewRequested)
        row.addWidget(self.preview_button)
        self.undo = center.undo_button
        self.undo.setParent(self.commands)
        self.undo.setText('Undo')
        self.undo.setObjectName('settings208Action')
        self.undo.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.undo.setStyleSheet('padding:1px; min-width:0px;')
        row.addWidget(self.undo)
        self.undo.show()
        self.import_button = QPushButton('Import JSON')
        self.import_button.setObjectName('settings208Action')
        self.import_button.setStyleSheet('padding:1px 0px; min-width:0px;')
        self.import_button.clicked.connect(center.open_profile)
        row.addWidget(self.import_button)
        self.export_button = QPushButton('Export JSON')
        self.export_button.setObjectName('settings208Action')
        self.export_button.clicked.connect(lambda: getattr(center, 'export_settings208_profile', center.save_profile_as)())
        row.addWidget(self.export_button)
        self.save = center.save_button
        self.save.setParent(self.commands)
        self.save.setText('Save locally')
        self.save.setObjectName('settings208Save')
        self.save.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.save.setStyleSheet('padding:1px 0px; min-width:0px; letter-spacing:-0.15px;')
        row.addWidget(self.save)
        self.save.show()
        self.session = center.desk_session_actions
        self.session.setParent(self.header)
        self.session.show()
        self.shortcut_search = QShortcut(QKeySequence('Ctrl+F'), center)
        self.shortcut_search.activated.connect(self._focus_search_shortcut)
        self.shortcut_slash = QShortcut(QKeySequence('/'), center)
        self.shortcut_slash.activated.connect(self._focus_search_shortcut)
        self.shortcut_save = QShortcut(QKeySequence('Ctrl+S'), center)
        self.shortcut_save.activated.connect(self._save_profile_shortcut)
        self.shortcut_undo = QShortcut(QKeySequence('Ctrl+Z'), center)
        self.shortcut_undo.activated.connect(self._undo_profile_shortcut)
        self._header_widgets = (self.brand, self.profile, self.search, self.commands, self.session)
        self._reference_commands = (self.preview_button, self.undo, self.import_button, self.export_button, self.save)

    def _build_navigation(self, routes):
        center = self.center
        self.old_navigation = center.navigation_deck
        center._workspace_shell_layout.removeWidget(self.old_navigation)
        self.old_navigation.hide()
        self.navigation = Settings208Navigation(center.native_workspace)
        self.navigation.set_routes(routes)
        self.navigation.routeRequested.connect(self.routeRequested)
        center._workspace_shell_layout.insertWidget(0, self.navigation)
        self._install_extra_routes(routes)

    def _install_extra_routes(self, routes):
        entries = Settings208Navigation._normalise(routes)
        visible = set(self.navigation.buttons)
        extra = [row for row in entries if row[0] not in visible]
        coordinator = getattr(self.center, '_live_coordinator', None)
        menu = getattr(coordinator, 'menu', None)
        if menu is None and extra:
            if not hasattr(self, '_extra_button'):
                self._extra_button = QToolButton(self.session)
                self._extra_button.setText('⋯')
                self._extra_button.setAccessibleName('More workspaces')
                self._extra_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
                self._extra_menu = QMenu(self._extra_button)
                self._extra_button.setMenu(self._extra_menu)
                self.session.layout().addWidget(self._extra_button)
            menu = self._extra_menu
        for previous in getattr(self, '_extra_actions', ()):
            if menu is not None:
                menu.removeAction(previous)
                previous.deleteLater()
        self._extra_actions = []
        if menu is not None and extra:
            self._extra_actions.append(menu.addSeparator())
            for route, title, _icon, _divider in extra:
                action = menu.addAction(title)
                action.triggered.connect(lambda _checked=False, key=route: self.routeRequested.emit(key))
                self._extra_actions.append(action)

    def _build_footer(self):
        center = self.center
        self.footer = center.native_workspace.findChild(QFrame, 'monitoringFooter')
        if self.footer is None:
            self.footer = QFrame(center.native_workspace)
            center.native_workspace.layout().addWidget(self.footer)
        self.footer.setObjectName('settings208Footer')
        old = self.footer.layout()
        while old is not None and old.count():
            item = old.takeAt(0)
            if item.widget():
                item.widget().hide()
        # QGridLayout cannot replace an installed layout until Qt releases it.
        # Reuse the original QHBoxLayout and put a responsive grid inside it.
        if old is None:
            old = QHBoxLayout(self.footer)
        old.setContentsMargins(12, 3, 12, 3)
        old.setSpacing(0)
        self.footer_body = QWidget(self.footer)
        self.footer_grid = QGridLayout(self.footer_body)
        self.footer_grid.setContentsMargins(0, 0, 0, 0)
        self.footer_grid.setSpacing(5)
        old.addWidget(self.footer_body)
        self.status_stack = QStackedWidget(self.footer_body)
        self.status_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_stack.setMinimumWidth(0)
        info = QWidget()
        row = QHBoxLayout(info)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(18)
        self.model_status = _plain_label()
        self.engine_status = _plain_label()
        self.capture_status = _plain_label()
        row.addWidget(self.model_status, 3)
        row.addWidget(self.engine_status, 2)
        row.addWidget(self.capture_status, 2)
        self.status_stack.addWidget(info)
        help_body = QWidget()
        row = QHBoxLayout(help_body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        self.help_title = _plain_label('', 'settings208HelpTitle')
        self.help_text = _plain_label('', 'settings208Help')
        row.addWidget(self.help_title, 1)
        row.addWidget(self.help_text, 4)
        self.status_stack.addWidget(help_body)
        from mission_layout import ActionFlow, ActionRow
        self.footer_actions = ActionRow(self.footer_body)
        row = ActionFlow(self.footer_actions)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.vapor_intensity = QToolButton()
        self.vapor_intensity.setObjectName('settings208Action')
        self.vapor_intensity.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.vapor_intensity.clicked.connect(self.cycle_vapor_intensity)
        self.vapor_pause = QToolButton()
        self.vapor_pause.setObjectName('settings208Action')
        self.vapor_pause.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.vapor_pause.clicked.connect(self.toggle_vapor_motion)
        row.addWidget(self.vapor_intensity)
        row.addWidget(self.vapor_pause)
        for name in ('community_link', 'donation_link'):
            link = getattr(center, name, None)
            if link is not None:
                link.setParent(self.footer_actions)
                row.addWidget(link)
                link.show()
        self._set_vapor_labels()

    def set_routes(self, routes):
        self.navigation.set_routes(routes)
        self._install_extra_routes(routes)
        self.arrange()

    def set_current_route(self, key):
        self.navigation.set_current_route(key)

    def focus_search(self):
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def _is_text_editing(self):
        widget = self.center.focusWidget()
        for _ in range(32):
            if widget is None or widget is self.center:
                return False
            if isinstance(widget, (QLineEdit, QAbstractSpinBox, QPlainTextEdit, QTextEdit, QKeySequenceEdit)):
                return True
            widget = widget.parentWidget()
        return False

    def _focus_search_shortcut(self):
        if not self._is_text_editing() and QApplication.activeModalWidget() is None:
            self.focus_search()

    def _is_shortcut_editor(self):
        widget = self.center.focusWidget()
        for _ in range(32):
            if widget is None or widget is self.center:
                return False
            if isinstance(widget, QKeySequenceEdit) or str(widget.property('guideField') or '').startswith('hotkey_'):
                return True
            widget = widget.parentWidget()
        return False

    def _save_profile_shortcut(self):
        if self._is_shortcut_editor() or QApplication.activeModalWidget() is not None:
            return
        # Like a mouse click on Save, changing focus commits a native editor's
        # pending text before the existing guarded save handler snapshots it.
        self.save.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.save.click()

    def _undo_profile_shortcut(self):
        if not self._is_text_editing() and QApplication.activeModalWidget() is None:
            self.undo.click()

    def _activate_search(self):
        callback = getattr(self.center, 'activate_settings208_search', None)
        if callback is not None:
            callback()

    def set_help(self, title='', detail=''):
        self.help_title.setText(title)
        self.help_text.setText(detail)
        self.help_text.setToolTip(detail)
        self.status_stack.setCurrentIndex(int(bool(title or detail)))

    def _show_help(self, widget):
        title = widget.property('settings208Label') or widget.accessibleName()
        detail = widget.property('settings208Help') or widget.toolTip()
        if title or detail:
            title = re.sub('<[^>]*>', '', str(title or ''))
            detail = re.sub('<[^>]*>', '', str(detail or ''))
            self._last_help = weakref.ref(widget)
            self.set_help(title, detail)

    def _set_vapor_labels(self):
        self.vapor_intensity.setText('Vapor · ' + ('Low', 'Medium', 'High', 'Off')[self._intensity])
        self.vapor_pause.setText('Pause vapor' if self._motion else 'Play vapor')
        self.vapor_pause.setAccessibleName(self.vapor_pause.text())

    def _apply_vapor(self):
        backdrop = getattr(self.center, '_settings208_backdrop', self.center.workspace_root)
        intensity = getattr(backdrop, 'set_vapor_intensity', getattr(backdrop, 'set_intensity', None))
        motion = getattr(backdrop, 'set_vapor_motion', getattr(backdrop, 'set_motion', None))
        self.vapor_intensity.setEnabled(intensity is not None)
        self.vapor_pause.setEnabled(motion is not None)
        capture_active = bool(getattr(self.center.engine, 'active', False))
        state = (id(backdrop), self._intensity, self._motion, capture_active)
        if state != self._applied_vapor:
            self._applied_vapor = state
            if intensity is not None:
                intensity(self._intensity)
            if motion is not None:
                motion(self._motion)
            capture = getattr(backdrop, 'set_capture_active', None)
            if capture is not None:
                capture(capture_active)

    def cycle_vapor_intensity(self):
        self._intensity = (self._intensity + 1) % 4
        self._set_vapor_labels()
        self._apply_vapor()
        self._persist_vapor_preferences()
        self.vaporIntensityChanged.emit(self._intensity)

    def toggle_vapor_motion(self):
        self._motion = not self._motion
        self._set_vapor_labels()
        self._apply_vapor()
        self._persist_vapor_preferences()
        self.vaporMotionChanged.emit(self._motion)

    def refresh_profile(self):
        if self._disposed or not isValid(self.center):
            return
        center = self.center
        settings = center.settings
        combo = center.profile_quick_switch
        index = combo.currentIndex()
        if index >= 0 and combo.itemData(index) in (None, ''):
            working = str(getattr(settings, 'profile_name', '') or 'Untitled')
            text = working + (' *' if getattr(center, 'dirty', False) else '')
            if combo.itemText(index) != text:
                blocked = combo.blockSignals(True)
                combo.setItemText(index, text)
                combo.blockSignals(blocked)
            tooltip = 'Current working profile: ' + working
            if getattr(center, '_active_profile_path', None) is None:
                tooltip += ' · Not saved yet'
            combo.setToolTip(tooltip)
            combo.setAccessibleDescription(tooltip)

    def refresh(self):
        if self._disposed or not isValid(self.center):
            return
        self.refresh_profile()
        center = self.center
        settings = center.settings
        model = Path(str(settings.model_path).replace('\\', '/')).name or 'None selected'
        provider = getattr(center.engine, '_active_provider', '') or settings.provider
        provider = {'auto': 'Automatic', 'dml': 'DirectML', 'cpu': 'CPU', 'cuda': 'CUDA',
                    'trt': 'TensorRT', 'tensorrt-rtx': 'TensorRT RTX'}.get(provider, provider)
        self.model_status.setText('Model   ' + model)
        self.model_status.setToolTip(model)
        self.engine_status.setText('Engine   ' + str(provider))
        self.engine_status.setToolTip(self.engine_status.text())
        width, height = settings.region_width, settings.region_height
        actual = getattr(center, '_last_output_data', None)
        if isinstance(actual, dict):
            width = actual.get('capture_width', width)
            height = actual.get('capture_height', height)
        capture = f'{width} × {height} px' if width and height else 'Source size'
        self.capture_status.setText('Capture   ' + capture)
        self.capture_status.setToolTip(self.capture_status.text())
        self._apply_vapor()
        self.arrange()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind not in self._handled_events or self._disposed or not isValid(self.center):
            return False
        center = self.center
        if kind == QEvent.Type.Resize or kind == QEvent.Type.FontChange:
            if watched is center or watched is center.workspace_root:
                if kind == QEvent.Type.FontChange:
                    self._mode = None
                self._arrange_timer.start(0)
            return False
        if kind == QEvent.Type.ShortcutOverride:
            search_chord = (event.key() == Qt.Key.Key_F and event.modifiers() == Qt.KeyboardModifier.ControlModifier)
            slash = event.text() == '/' and not event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier)
            save_or_undo = event.key() in (Qt.Key.Key_S, Qt.Key.Key_Z) and event.modifiers() == Qt.KeyboardModifier.ControlModifier
            if save_or_undo and self._is_shortcut_editor():
                event.accept()
                return True
            if (search_chord or slash or (event.key() == Qt.Key.Key_Z and event.modifiers() == Qt.KeyboardModifier.ControlModifier)) and self._is_text_editing():
                # Text/shortcut editors receive their own key event. A shortcut
                # must not consume a path separator or a user-recorded chord.
                event.accept()
                return True
            return False
        if watched is self.search and kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.search.clear()
            return True
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and isinstance(watched, QWidget) and center.isAncestorOf(watched):
            if QApplication.activePopupWidget() is None and QApplication.activeModalWidget() is None and not self._is_text_editing():
                pages = getattr(center, '_settings208_pages', None)
                if pages is not None and pages.choice_state is not None:
                    pages.close_choices()
                    return True
                if self.preview_button.isChecked():
                    self.preview_button.setChecked(False)
                    return True
                if self.search.text():
                    self.search.clear()
                    return True
        if isinstance(watched, QWidget) and center.isAncestorOf(watched):
            if kind in (QEvent.Type.Enter, QEvent.Type.FocusIn):
                self._show_help(watched)
            elif kind in (QEvent.Type.Leave, QEvent.Type.FocusOut) and self._last_help is not None:
                if self._last_help() is watched:
                    self._last_help = None
                    self.set_help()
        return False

    _handled_events = frozenset((QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride,
        QEvent.Type.Resize, QEvent.Type.FontChange, QEvent.Type.Enter, QEvent.Type.FocusIn,
        QEvent.Type.Leave, QEvent.Type.FocusOut))

    def arrange(self):
        if self._arranging or self._disposed or not isValid(self.center):
            return
        self._arranging = True
        try:
            center = self.center
            width = center.width()
            canonical_width, canonical_height = (650, 1100) if center.height() > width else (1100, 650)
            zoom = round(max(1., min(width / canonical_width, center.height() / canonical_height)), 4)
            if self._interactive_resize:
                # The cards, pager and preview still reflow at each new size.
                zoom = getattr(center, '_settings208_visual_scale', zoom)
            if getattr(center, '_settings208_visual_scale', None) != zoom:
                center._settings208_visual_scale = zoom
                self._appearance_timer.start(0)
            factor = effective_scale(center)
            # Keep the enlarged text. Reclaim ornamental padding, logo and
            # icon space first when the user's text size exceeds the canvas.
            tight = width < 520 * factor
            chrome = zoom if tight else factor
            if self._scale_hint != (factor, tight):
                self._scale_hint = (factor, tight)
                self.brand.setFixedSize(round(129 * chrome), round(35 * chrome))
                self.search._fit_icons()
                self.header.layout().setContentsMargins(round(13 * chrome), round(5 * chrome), round(12 * chrome), round(5 * chrome))
                self.footer.layout().setContentsMargins(*(round(n * chrome) for n in (16, 3, 14, 3)))
                self.footer.setMinimumHeight(round(32 * chrome))
                self.header.setMinimumHeight(round(46 * chrome))
                self.footer_actions.layout().setSpacing(round(6 * chrome))
                self.manage_profile.setFixedWidth(max(round(40 * factor), self.manage_profile.sizeHint().width()))
                center.profile_quick_switch.setMinimumWidth(round(65 * factor))
                center.profile_quick_switch.setMaximumWidth(16777215)
                self.commands.layout().factor = chrome
                for button, reference_width in zip(self._reference_commands, (101, 50, 81, 88, 88)):
                    button.setFixedWidth(max(round(reference_width * chrome), button.sizeHint().width()))
                    button.setFixedHeight(max(round(28 * chrome), button.sizeHint().height()))
                self._mode = None
                self._footer_mode = None
            # Additional native session actions occupy the reference's spare
            # 93px between Search and Aim preview; their callbacks never change.
            session_scale = max(chrome, .75 * factor)
            self.session.setFixedWidth(round(93 * session_scale))
            self.session.layout().setSpacing(round(2 * session_scale))
            self.session.layout().setContentsMargins(0, 0, round(3 * session_scale), 0)
            self.session.layout().setAlignment(Qt.AlignmentFlag.AlignRight)
            for button in self.session.findChildren(QAbstractButton, options=Qt.FindChildOption.FindDirectChildrenOnly):
                button.setFixedSize(round(28 * session_scale), round(28 * session_scale))
                button.setIconSize(QSize(round(14 * session_scale), round(14 * session_scale)))
                if button is center.start_button or button is center.stop_button:
                    button.setText('')
                    source = 'Start session' if button is center.start_button else 'Stop'
                    button.setAccessibleName(center.t(source) if hasattr(center, 't') else source)
            if not center.start_button.toolTip():
                center.start_button.setToolTip('Start capture')
            if not center.stop_button.toolTip():
                center.stop_button.setToolTip('Stop · Ctrl+Shift+F12')
            rail_width = self.navigation.rail_width()
            compact_nav = width < rail_width + round(407 * factor) or (center.height() > width and width < round(790 * factor))
            self.navigation.set_compact(compact_nav)
            center._workspace_shell_layout.setDirection(
                QBoxLayout.Direction.TopToBottom if compact_nav else
                QBoxLayout.Direction.LeftToRight)
            self.navigation.show()
            self.old_navigation.hide()
            grid = self.header.layout()
            margins = grid.contentsMargins()
            available = max(0, width - margins.left() - margins.right())
            minimums = [widget.minimumSizeHint().width() for widget in self._header_widgets]
            minimums[0] = self.brand.width()
            minimums[1] = round(118 * factor)
            minimums[2] = round(130 * factor)
            minimums[4] = self.session.width()
            natural_commands = self.commands.layout().naturalWidth()
            desktop = available >= (self.brand.width() + self.session.width() + round((140 + 130) * factor)
                                      + natural_commands + round(13 * factor))
            mode = 0 if desktop else 1
            if not desktop and available < sum(minimums[i] for i in (0, 1, 2, 4)) + 18:
                mode = 2
            if not desktop and available < sum(minimums[i] for i in (0, 1, 4)) + 12:
                mode = 3
            if mode == 0:
                # A drag changes the budget, not the widget order. Keep the
                # grid and focus intact until the header crosses a breakpoint.
                selectors = max(1, available - self.brand.width() - self.session.width()
                                - natural_commands - round(13 * factor))
                profile_width = min(round(175 * factor), max(round(140 * factor), selectors - round(130 * factor)))
                self.profile.setFixedWidth(profile_width)
                self.search.setFixedWidth(min(round(234 * factor), max(round(130 * factor), selectors - profile_width)))
            if mode != self._mode:
                self._mode = mode
                for widget in self._header_widgets:
                    grid.removeWidget(widget)
                for col in range(7):
                    grid.setColumnStretch(col, 0)
                    grid.setColumnMinimumWidth(col, 0)
                self.commands.setMinimumWidth(natural_commands if mode == 0 else 0)
                self.commands.setMaximumWidth(natural_commands if mode == 0 else 16777215)
                if mode == 0:
                    grid.setHorizontalSpacing(0)
                    grid.addWidget(self.brand, 0, 0)
                    grid.setColumnMinimumWidth(1, round(8 * factor))
                    grid.addWidget(self.profile, 0, 2)
                    grid.setColumnMinimumWidth(3, round(5 * factor))
                    grid.addWidget(self.search, 0, 4)
                    grid.addWidget(self.session, 0, 5, Qt.AlignmentFlag.AlignRight)
                    grid.addWidget(self.commands, 0, 6)
                    grid.setColumnStretch(5, 1)
                else:
                    grid.setHorizontalSpacing(6)
                    # Keep the active profile readable before assigning surplus
                    # width to search in the two-line portrait header.
                    self.profile.setMinimumWidth(round((155 if mode == 1 and available >= 540 * factor else 118) * factor))
                    self.profile.setMaximumWidth(round(175 * factor))
                    self.search.setMinimumWidth(round(130 * factor))
                    self.search.setMaximumWidth(round(260 * factor))
                    if mode == 1:
                        grid.addWidget(self.brand, 0, 0)
                        grid.addWidget(self.profile, 0, 1)
                        grid.addWidget(self.search, 0, 2)
                        grid.addWidget(self.session, 0, 3, Qt.AlignmentFlag.AlignRight)
                        grid.addWidget(self.commands, 1, 0, 1, 4)
                        grid.setColumnStretch(2, 1)
                    elif mode == 2:
                        grid.addWidget(self.brand, 0, 0)
                        grid.addWidget(self.profile, 0, 1)
                        grid.addWidget(self.session, 0, 2, Qt.AlignmentFlag.AlignRight)
                        grid.addWidget(self.search, 1, 0, 1, 3)
                        grid.addWidget(self.commands, 2, 0, 1, 3)
                        grid.setColumnStretch(1, 1)
                    else:
                        grid.addWidget(self.brand, 0, 0)
                        grid.addWidget(self.session, 0, 1, Qt.AlignmentFlag.AlignRight)
                        grid.addWidget(self.profile, 1, 0)
                        grid.addWidget(self.search, 1, 1)
                        grid.addWidget(self.commands, 2, 0, 1, 2)
                        grid.setColumnStretch(1, 1)
                for widget in self._header_widgets:
                    widget.show()
            # Native footer stays readable and keeps the donation link visible.
            footer_mode = available < self.footer_actions.layout().naturalWidth() + round(420 * factor)
            if footer_mode != self._footer_mode:
                self._footer_mode = footer_mode
                self.footer_grid.removeWidget(self.status_stack)
                self.footer_grid.removeWidget(self.footer_actions)
                if footer_mode:
                    self.footer_grid.addWidget(self.status_stack, 0, 0)
                    self.footer_actions.setMinimumWidth(0)
                    self.footer_grid.addWidget(self.footer_actions, 1, 0)
                else:
                    self.footer_grid.addWidget(self.status_stack, 0, 0)
                    self.footer_actions.setMinimumWidth(self.footer_actions.layout().naturalWidth())
                    self.footer_grid.addWidget(self.footer_actions, 0, 1)
                self.footer_grid.setColumnStretch(0, 1)
            for columns in center.stack.currentWidget().findChildren(Settings208Columns) if center.stack.currentWidget() else ():
                columns.arrange()
        finally:
            self._arranging = False


def install_settings_layout(center, routes=None):
    existing = getattr(center, '_settings208_layout', None)
    if existing is not None:
        if routes is not None:
            existing.set_routes(routes)
        return existing
    controller = Settings208Layout(center, routes)
    center._settings208_layout = controller
    return controller
