"""Live detection dock, offline response illustration and native response drawer."""
from __future__ import annotations

from collections import deque
import json
import math
import sys
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QLinearGradient, QPainter, QPainterPath,
                          QPen, QRadialGradient)
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QStackedWidget, QSizePolicy, QSlider, QVBoxLayout,
                               QWidget)

from default_profile import DEFAULT_PROFILE_JSON
from numeric_limits import TYPED_LIMITS
from settings_208_catalog import LABELS
from settings_208_choices import PanelCombo
from settings_208_geometry import effective_scale as preview_scale
from shiboken6 import isValid

ACCENT, TEXT, MUTED = '#72e8ff', '#f2f8ff', '#b2cbe4'


def get_aim_preview(center):
    """All hosts share the current capture page's native preview widgets."""
    preview = getattr(center, '_settings208_aim_preview', None)
    if preview is None or not isValid(preview) or preview.fitted is not center._fitted_preview:
        if preview is not None and isValid(preview):
            preview.hide()
            preview.deleteLater()
        preview = AimPreview(center, center if isinstance(center, QWidget) else None)
        preview.hide()
        center._settings208_aim_preview = preview
    return preview


def _t(center, text):
    translator = getattr(center, 't', None)
    return translator(text) if translator else text


def _number(settings, field, default=0.):
    value = getattr(settings, field, default)
    return float(value) if type(value) in (float, int) and math.isfinite(value) else float(default)


def _font(size, *, bold=False, mono=False):
    font = QFont('DM Mono' if mono else 'Inter')
    font.setPixelSize(size)
    font.setBold(bold)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.NoSubpixelAntialias)
    return font


def _text(painter, rect, value, size=12, color=TEXT, *, bold=False, mono=False, right=False):
    painter.setFont(_font(size, bold=bold, mono=mono))
    painter.setPen(QColor(color))
    painter.drawText(rect, (Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft)
                     | Qt.AlignmentFlag.AlignVCenter, value)


def _halo(painter, point, radius, color=ACCENT, alpha=100):
    gradient = QRadialGradient(point, radius)
    start, end = QColor(color), QColor(color)
    start.setAlpha(alpha)
    end.setAlpha(0)
    gradient.setColorAt(0, start)
    gradient.setColorAt(1, end)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawEllipse(point, radius, radius)


class AimPreview(QFrame):
    """Host the existing annotated frame, expiry status and native snapshot action."""
    closeRequested = Signal()

    def __init__(self, center, parent=None):
        super().__init__(parent)
        self.center = center
        self.setObjectName('settings208Drawer')
        self.setAccessibleName(_t(center, 'Aim preview'))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.title = QLabel(_t(center, 'Aim preview'), self)
        self.title.setObjectName('settings208SectionTitle')
        self.close_button = QPushButton('×', self)
        self.close_button.setAccessibleName(_t(center, 'Close aim preview'))
        self.close_button.setObjectName('settings208Action')
        self.close_button.setProperty('tuningLockExempt', True)
        self.close_button.clicked.connect(self.closeRequested.emit)
        self.fitted = center._fitted_preview
        self.canvas = self.fitted.canvas
        self.status = center.policy_preview_status
        self.snapshot = center.preview_native_button
        for widget in (self.fitted, self.status, self.snapshot):
            widget.setParent(self)
            widget.show()
        self.status.setObjectName('settings208Status')
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setWordWrap(True)
        self.snapshot.setObjectName('settings208Action')
        self.options = QPushButton(_t(center, 'Preview settings'), self)
        self.options.setObjectName('settings208Action')
        self.options.clicked.connect(lambda: center.show_page('settings208.overlay'))
        self._compact = False
        self._geometry_key = None
        self.canvas.frame_size_changed.connect(self.refresh)

    def sizeHint(self):
        return QSize(296, 140 if self._compact else 552)

    def plot_rect(self):
        return QRectF(self.canvas.geometry().translated(self.fitted.pos()))

    def set_compact(self, compact):
        self._compact = compact
        self.setMinimumHeight(0)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.center.refresh_preview_status()
        self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh()

    def refresh(self, *_):
        if not self.isVisible():
            return
        scale = preview_scale(self.center)
        enabled = self.center.settings.preview_enabled
        key = (self.size(), scale, self.canvas._frame.size(), enabled, self._compact,
               self.title.fontMetrics().height(), self.snapshot.sizeHint(), self.status.text())
        if self._geometry_key == key:
            return
        self._geometry_key = key
        width, height = self.width(), self.height()
        gap = min(round(10 * scale), max(3, height // 24), max(3, width // 16))
        available = max(1, width - 2 * gap)
        action = self.snapshot if enabled else self.options
        bar = max(round(28 * scale), self.close_button.sizeHint().height(), action.sizeHint().height())
        short = height < bar * 8 + 4 * gap
        line_height = self.status.fontMetrics().height()
        # In a stacked viewport put the controls beside the image. A header
        # and footer on a 194 px dock would leave only 60 px for the frame.
        side = max(action.sizeHint().width(), round(106 * scale))
        if short and available - side - gap >= min(round(110 * scale), height - 2 * gap):
            x = width - gap - side
            self.title.hide()
            self.close_button.setGeometry(width - gap - bar, gap, bar, bar)
            room = height - bar - 3 * gap
            show_action = room >= bar + gap + 2 * line_height
            self.snapshot.setVisible(show_action and enabled)
            self.options.setVisible(show_action and not enabled)
            if show_action:
                action.setGeometry(x, height - gap - bar, side, bar)
                room -= bar + gap
            self.status.setVisible(room >= 2 * line_height)
            self.status.setGeometry(x, 2 * gap + bar, side, max(1, room))
            self._fit(gap, gap, available - side - gap, max(1, height - 2 * gap))
            return
        action_width = min(available, action.sizeHint().width())
        inline = short and available >= bar + gap + action_width
        self.close_button.setGeometry(width - gap - bar, gap, bar, bar)
        title_width = available - bar - gap - (action_width + gap if inline else 0)
        self.title.setVisible(title_width >= self.title.sizeHint().width())
        self.title.setGeometry(gap, gap, max(0, title_width), bar)
        show_action = not short or inline
        self.snapshot.setVisible(show_action and enabled)
        self.options.setVisible(show_action and not enabled)
        if inline:
            action.setGeometry(width - 2 * gap - bar - action_width, gap, action_width, bar)
        else:
            action.setGeometry(gap, height - gap - bar, available, bar)
        top = 2 * gap + bar
        bottom = height - gap if short else height - 2 * gap - bar
        if short:
            # In a short overview strip the status takes the title's place.
            self.title.hide()
            self.status.setVisible(title_width >= self.status.fontMetrics().horizontalAdvance(self.status.text()))
            self.status.setGeometry(gap, gap, max(0, title_width), bar)
        else:
            self.status.show()
            bottom -= line_height * 2 + gap
            self.status.setGeometry(gap, bottom + gap, available, line_height * 2)
        self._fit(gap, top, available, max(1, bottom - top))

    def _fit(self, left, top, width, limit):
        self.fitted.height_limit = limit
        self.fitted.resize(width, self.fitted.height())
        self.fitted.fit_frame()
        self.fitted.move(left, top + (limit - self.fitted.height()) // 2)


class ResponseIllustration(QWidget):
    """A draggable settings illustration, with no physical input or output."""
    closeRequested = Signal()

    def __init__(self, center, parent=None):
        super().__init__(parent)
        from settings_208_style import install_reference_fonts
        install_reference_fonts(QApplication.instance())
        self.center = center
        self.setObjectName('settings208ResponseIllustration')
        self.setProperty('settings208Illustration', True)
        self.setAccessibleName(_t(center, 'Response illustration'))
        self.setToolTip(_t(center, 'Illustration only. This does not measure the native engine or send mouse input.'))
        self.setMinimumSize(160, 140)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._timer = QTimer(self)
        self._timer.setInterval(34)
        self._timer.timeout.connect(self._tick)
        self._observed_window = None
        self._last_tick = time.monotonic()
        self._phase = .42
        self._follower, self._target, self._desired = QPointF(), QPointF(), QPointF()
        self._compact, self._view_page = False, 0
        self._user_target = self._previous_target = None
        self._locked = self._paused = self._dragging = False
        self._trail, self._errors = deque(maxlen=26), deque(maxlen=100)
        self.pause_button = QPushButton(_t(center, 'Pause motion'), self)
        self.pause_button.setProperty('tuningLockExempt', True)
        self.pause_button.clicked.connect(self.toggle_motion)
        self.reset_button = QPushButton(_t(center, 'Reset preview'), self)
        self.reset_button.setProperty('tuningLockExempt', True)
        self.reset_button.clicked.connect(self.reset_preview)
        self.close_button = QPushButton('×', self)
        self.close_button.setAccessibleName(_t(center, 'Close aim preview'))
        self.close_button.setProperty('tuningLockExempt', True)
        self.close_button.clicked.connect(self.closeRequested.emit)
        self.view_button = QPushButton(_t(center, 'Error graph ›'), self)
        self.view_button.setProperty('tuningLockExempt', True)
        self.view_button.clicked.connect(lambda: self.set_view_page(1 - self._view_page))
        self.refresh()

    def sizeHint(self):
        return QSize(296, 552)

    @property
    def locked(self):
        return self._locked

    @property
    def target(self):
        return QPointF(self._target)

    @property
    def follower(self):
        return QPointF(self._follower)

    @property
    def paused(self):
        return self._paused

    @property
    def view_page_count(self):
        return 2 if self._is_compact() else 1

    @property
    def view_page(self):
        return self._view_page if self._is_compact() else 0

    def set_view_page(self, index):
        self._view_page = max(0, min(self.view_page_count - 1, int(index)))
        self._arrange_buttons()
        self.update()

    def set_compact(self, compact):
        if self._compact != bool(compact):
            self._compact = bool(compact)
            self._view_page = 0
        self._arrange_buttons()
        self.update()

    def _scale(self):
        return preview_scale(self.center)

    def _is_compact(self):
        scale = self._scale()
        return self._compact or self.height() < 500 * scale or self.width() < 250 * scale

    def _is_strip(self):
        return self._is_compact() and (self.height() < 245 * self._scale()
                                       or self.width() > 2 * self.height())

    def plot_rect(self):
        if self._is_strip():
            inset = min(10, max(4, self.height() // 14))
            side = max(1, min(self.height() - 2 * inset, round(self.width() * .32)))
            return QRectF(inset, (self.height() - side) // 2, side, side)
        if self._is_compact():
            scale = self._scale()
            footer_top = self.view_button.y() if hasattr(self, 'view_button') else self.height() - 80 * scale
            side = max(1., min(self.width() - 24. * scale, footer_top - 56. * scale))
            return QRectF((self.width() - side) / 2, 48 * scale, side, side)
        scale = self._scale()
        side = min(max(1., self.width() - 28. * scale), max(150. * scale, self.height() - 286. * scale))
        return QRectF((self.width() - side) / 2, 54 * scale, side, side)

    def pixel_scale(self):
        """One capture pixel maps uniformly to this many painter pixels."""
        plot, settings = self.plot_rect(), self.center.settings
        outer = max(1., _number(settings, 'acquisition_radius', 132),
                    _number(settings, 'retention_radius', 158))
        inset = min(24., .09 * plot.width())
        return min(.68 * plot.width() / 272., max(1., plot.width() / 2 - inset) / outer)

    def ring_rect(self, radius):
        plot, scale = self.plot_rect(), self.pixel_scale()
        r = max(0., float(radius)) * scale
        return QRectF(plot.center().x() - r, plot.center().y() - r, 2 * r, 2 * r)

    def world_to_screen(self, point):
        plot, scale = self.plot_rect(), self.pixel_scale()
        return QPointF(plot.center().x() + point.x() * scale,
                       plot.center().y() + point.y() * scale)

    def screen_to_world(self, point):
        plot, scale = self.plot_rect(), self.pixel_scale()
        return QPointF((point.x() - plot.center().x()) / scale,
                       (point.y() - plot.center().y()) / scale)

    def _target_distance(self, point):
        if getattr(self.center.settings, 'fov_shape', 'circle') == 'rectangle':
            return max(abs(point.x()), abs(point.y()))
        return math.hypot(point.x(), point.y())

    def _update_lock(self):
        settings = self.center.settings
        radius = _number(settings, 'retention_radius' if self._locked else 'acquisition_radius', 132)
        self._locked = (bool(getattr(settings, 'movement_enabled', False))
                        and _number(settings, 'confidence', .34) <= .95
                        and self._target_distance(self._target) <= max(0., radius))
        self._desired = QPointF(self._target) if self._locked else QPointF()

    def set_target(self, x, y=None):
        """Place an inert target in capture-pixel coordinates."""
        if isinstance(x, QPointF) and y is None:
            x, y = x.x(), x.y()
        if type(x) not in (int, float) or type(y) not in (int, float) or not all(map(math.isfinite, (x, y))):
            raise ValueError('The simulated target needs two finite coordinates.')
        plot, scale = self.plot_rect(), self.pixel_scale()
        half = max(1., plot.width() / 2 - 10) / scale
        self._user_target = QPointF(max(-half, min(half, x)), max(-half, min(half, y)))
        self._target = QPointF(self._user_target)
        self._paused, self._previous_target = False, None
        self._update_lock()
        self._refresh_buttons()
        self._sync_timer()
        self.update()

    def toggle_motion(self):
        if self._user_target is not None:
            self._user_target = None
            self._paused, self._previous_target = False, None
            self._trail.clear()
        else:
            self._paused = not self._paused
        self._previous_target = None
        self._refresh_buttons()
        self._sync_timer()
        self.update()

    def reset_preview(self):
        self._phase = .0
        self._target, self._follower, self._desired = QPointF(), QPointF(), QPointF()
        self._user_target = self._previous_target = None
        self._locked = self._paused = False
        self._trail.clear()
        self._errors.clear()
        self._refresh_buttons()
        self.refresh()
        self._sync_timer()

    def advance(self, dt):
        if type(dt) not in (int, float) or not math.isfinite(dt) or dt < 0:
            raise ValueError('The illustration interval must be finite and nonnegative.')
        dt = min(.06, float(dt))
        settings, scale = self.center.settings, self.pixel_scale()
        if self._user_target is None and not self._paused:
            self._phase += dt
            view = self.plot_rect().width() / 272.
            self._target = QPointF(116. * math.sin(self._phase * 1.22) * view / scale,
                                  56. * math.sin(self._phase * 2.44) * view / scale)
        elif self._user_target is not None:
            self._target = QPointF(self._user_target)
        self._update_lock()
        predicted = QPointF(self._target)
        if dt and self._previous_target is not None and self._locked:
            lead = max(0., min(_number(settings, 'prediction_lead_ms', 0),
                               _number(settings, 'prediction_limit_ms', 150))) / 1000.
            vx = (self._target.x() - self._previous_target.x()) / dt
            vy = (self._target.y() - self._previous_target.y()) / dt
            distance = math.hypot(vx * lead, vy * lead)
            factor = min(1., max(0., _number(settings, 'prediction_max_distance', 80)) / max(1e-9, distance))
            predicted += QPointF(vx * lead * factor, vy * lead * factor)
        self._previous_target = QPointF(self._target)
        desired = predicted if self._locked else QPointF()
        self._desired = QPointF(desired)
        dx, dy = desired.x() - self._follower.x(), desired.y() - self._follower.y()
        distance = math.hypot(dx, dy)
        if dt and (not self._locked or distance > max(0., _number(settings, 'deadzone', 3))):
            if self._locked:
                gain = max(0., _number(settings, 'gain', .64))
                smoothing = max(0., min(1., _number(settings, 'movement_smoothing', 0)))
                fraction = 1. - math.exp(-dt * 29. * gain * (1. - smoothing))
                if getattr(settings, 'response_curve', 'linear') == 'quadratic':
                    fraction *= min(1., max(.02, distance / max(1., _number(settings, 'acquisition_radius', 132))))
                fraction = min(fraction, max(0., _number(settings, 'max_step', 125)) / max(1e-9, distance))
                fx = min(1., fraction * max(0., _number(settings, 'assistance_x', 1)))
                fy = min(1., fraction * max(0., _number(settings, 'assistance_y', 1)))
            else:
                fx = fy = min(1., dt * 16.)
            self._follower += QPointF(dx * fx, dy * fy)
        if dt:
            if not self._paused or self._user_target is not None:
                self._trail.append(QPointF(self._target))
            self._errors.append(math.hypot(self._target.x() - self._follower.x(),
                                          self._target.y() - self._follower.y()))
        self.update()

    def refresh(self):
        self._update_lock()
        self._refresh_buttons()
        self._arrange_buttons()
        self._sync_timer()
        self.update()

    def _refresh_buttons(self):
        resume = self._paused or self._user_target is not None
        if self._is_strip() or getattr(self, '_short_actions', False):
            caption = 'Resume' if resume else 'Pause'
        else:
            caption = 'Resume motion' if resume else 'Pause motion'
        self.pause_button.setText(_t(self.center, caption))
        self.setAccessibleDescription(_t(self.center, self._motion_caption()))

    def _motion_caption(self):
        if self._user_target is not None:
            return 'Target placed · resume motion to move it'
        return 'Target motion paused' if self._paused else 'Target motion running'

    def _state_caption(self):
        if not getattr(self.center.settings, 'movement_enabled', False):
            return 'Assist off'
        if _number(self.center.settings, 'confidence', .34) > .95:
            return 'Below threshold'
        return 'Tracking' if self._locked else 'Searching'

    def _needs_settle(self):
        settings = self.center.settings
        delta = self._desired - self._follower
        if self._locked:
            if _number(settings, 'gain', 0) <= 0 or _number(settings, 'max_step', 0) <= 0:
                return False
            delta = QPointF(delta.x() if _number(settings, 'assistance_x', 1) > 0 else 0,
                            delta.y() if _number(settings, 'assistance_y', 1) > 0 else 0)
        return math.hypot(delta.x(), delta.y()) > max(.02, _number(settings, 'deadzone', 0) if self._locked else .02)

    def _sync_timer(self):
        visible = (self.isVisible() and not self.window().isMinimized()
                   and not self.visibleRegion().isEmpty())
        if visible and (not self._paused or self._needs_settle()):
            if not self._timer.isActive():
                self._last_tick = time.monotonic()
                self._timer.start()
        else:
            self._timer.stop()

    def _tick(self):
        if not self.isVisible() or self.window().isMinimized() or self.visibleRegion().isEmpty():
            self._timer.stop()
            return
        now = time.monotonic()
        self.advance(max(0., min(.06, now - self._last_tick)))
        self._last_tick = now
        self._sync_timer()

    def showEvent(self, event):
        window = self.window()
        if window is not self._observed_window:
            if self._observed_window is not None:
                self._observed_window.removeEventFilter(self)
            self._observed_window = window
            if window is not self:
                window.installEventFilter(self)
        self._sync_timer()
        super().showEvent(event)

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        if watched is self._observed_window and event.type() in (QEvent.Type.WindowStateChange, QEvent.Type.Show):
            QTimer.singleShot(0, self._sync_timer)
        return False

    def resizeEvent(self, event):
        self._arrange_buttons()
        super().resizeEvent(event)

    def _arrange_buttons(self):
        if not hasattr(self, 'view_button'):
            return
        width = self.width()
        scale = self._scale()
        strip = self._is_strip()
        self.view_button.setVisible(self._is_compact())
        graph, target = ('Graph', 'Target') if strip else ('Error graph ›', '‹ Target view')
        self.view_button.setText(_t(self.center, target if self._view_page else graph))
        font_size = round((13 if strip else 14) * scale)
        if strip:
            plot = self.plot_rect()
            margin = int(plot.left())
            left = int(plot.right()) + 2 * margin
            room = max(3, width - left - margin)
            gap = max(3, min(margin, room // 20))
            height = max(1, min(round(30 * scale), (self.height() - 3 * margin) // 2))
            font_size = max(10, min(font_size, round(height * .75), room // 14))
            self.close_button.setGeometry(width - margin - height, margin, height, height)
            for index, button in enumerate((self.view_button, self.pause_button, self.reset_button)):
                x = left + round(index * (room + gap) / 3)
                end = left + round((index + 1) * (room + gap) / 3) - gap
                button.setGeometry(x, self.height() - height - margin, max(1, end - x), height)
        else:
            margin, gap = round(12 * scale), round(7 * scale)
            button_height = round(31 * scale)
            half = max(1, (width - 2 * margin - gap) // 2)
            self.close_button.setGeometry(max(0, width - round(39 * scale)), round(8 * scale),
                                          round(27 * scale), round(27 * scale))
            self.pause_button.setGeometry(margin, self.height() - margin - button_height, half, button_height)
            self.reset_button.setGeometry(margin + half + gap, self.height() - margin - button_height, half, button_height)
            self.view_button.setGeometry(margin, self.height() - 2 * margin - 2 * button_height,
                                         width - 2 * margin, button_height)
        style = f'font-family:"Inter", sans-serif; min-height:0; padding:0; font-size:{font_size}px;'
        for button in (self.close_button, self.pause_button, self.reset_button, self.view_button):
            if button.styleSheet() != style:
                button.setStyleSheet(style)
        self._short_actions = strip or any(
            button.fontMetrics().horizontalAdvance(_t(self.center, caption)) + 6 > button.width()
            for button, caption in ((self.pause_button, 'Resume motion'), (self.reset_button, 'Reset preview')))
        self.reset_button.setText(_t(self.center, 'Reset' if self._short_actions else 'Reset preview'))
        self._refresh_buttons()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.plot_rect().contains(event.position()):
            self._dragging = True
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            target = self.screen_to_world(event.position())
            self.set_target(target.x(), target.y())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            target = self.screen_to_world(event.position())
            self.set_target(target.x(), target.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor('#4777a4'), 1))
        p.setBrush(QColor('#071a30'))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)
        if self._is_compact():
            self._paint_compact(p)
            p.end()
            self._sync_timer()
            return
        scale = self._scale()
        font_size = lambda value: max(10, round(value * scale))
        _text(p, QRectF(15 * scale, 13 * scale, self.width() - 62 * scale, 23 * scale),
              _t(self.center, 'Response illustration'), font_size(18), bold=True)
        plot = self.plot_rect()
        self._paint_field(p, plot)
        base = plot.bottom()
        _text(p, QRectF(15 * scale, base + 10 * scale, 82 * scale, 22 * scale), _t(self.center, 'Acquire'), font_size(14), ACCENT)
        _text(p, QRectF(100 * scale, base + 10 * scale, 82 * scale, 22 * scale), _t(self.center, 'Retain'), font_size(14), '#a5baff')
        _text(p, QRectF(self.width() - 81 * scale, base + 10 * scale, 66 * scale, 22 * scale),
              '×' + format(self.pixel_scale(), '.2f'), font_size(14), MUTED, mono=True, right=True)
        state = self._state_caption()
        _text(p, QRectF(15 * scale, base + 39 * scale, self.width() - 30 * scale, 20 * scale),
              _t(self.center, state), font_size(15), ACCENT if self._locked else TEXT, bold=True)
        gap = math.hypot(self._target.x() - self._follower.x(), self._target.y() - self._follower.y())
        _text(p, QRectF(15 * scale, base + 65 * scale, self.width() - 105 * scale, 20 * scale),
              _t(self.center, 'Illustrated error'), font_size(14), MUTED)
        _text(p, QRectF(self.width() - 103 * scale, base + 65 * scale, 88 * scale, 20 * scale),
              format(gap, '.0f') + ' px', font_size(15), ACCENT, mono=True, right=True)
        chart = QRectF(15 * scale, base + 92 * scale, self.width() - 30 * scale, 52 * scale)
        self._paint_error_chart(p, chart)
        note = self._motion_caption()
        if getattr(self.center.settings, 'response_curve', 'linear') == 'abcurves':
            note = 'Illustration only · ABCurves is not simulated'
        _text(p, QRectF(15 * scale, min(self.height() - 72. * scale, base + 154 * scale),
              self.width() - 30 * scale, 20 * scale), _t(self.center, note), font_size(13), MUTED)
        p.end()
        # Scrolling an illustrated panel back into view does not emit Show.
        # Painting is the first useful opportunity to resume its stopped timer.
        self._sync_timer()

    def _paint_compact(self, p):
        scale = self._scale()
        if self._is_strip():
            plot = self.plot_rect()
            if self._view_page:
                self._paint_error_chart(p, plot)
            else:
                self._paint_field(p, plot)
            x = self.view_button.x()
            bounds = self.close_button.geometry()
            title = QRectF(x, bounds.y(), bounds.x() - x - 6, bounds.height())
            _text(p, title, _t(self.center, 'Response illustration'),
                  min(round(17 * scale), round(bounds.height() * .76)), bold=True)
            status = QRectF(x, title.bottom(), self.width() - 2 * plot.left() - x,
                            self.view_button.y() - title.bottom())
            if status.height() >= 19 * scale:
                error = math.hypot(self._target.x() - self._follower.x(), self._target.y() - self._follower.y())
                _text(p, status, _t(self.center, self._state_caption()) + f' · {error:.0f} px',
                      round(14 * scale), MUTED)
            return
        width, margin = self.width(), 12 * scale
        size = lambda value: max(10, round(value * scale))
        _text(p, QRectF(margin, 10 * scale, width - 58 * scale, 26 * scale),
              _t(self.center, 'Response illustration'), size(18), bold=True)
        if self._view_page == 0:
            plot = self.plot_rect()
            self._paint_field(p, plot)
            state = self._state_caption()
            box = QRectF(plot.left() + 4, plot.bottom() - 24 * scale,
                         max(1, plot.width() - 8), 22 * scale)
            p.fillRect(box, QColor(3, 16, 35, 190))
            _text(p, box.adjusted(3, 0, -3, 0), _t(self.center, state), size(14),
                  ACCENT if self._locked else TEXT, bold=True)
        else:
            top = 47 * scale
            gap = math.hypot(self._target.x() - self._follower.x(), self._target.y() - self._follower.y())
            _text(p, QRectF(margin, top, width - 2 * margin, 22 * scale),
                  _t(self.center, 'Distance to target') + '  ' + format(gap, '.0f') + ' px', size(14), TEXT, bold=True)
            bottom = max(top + 30 * scale, self.view_button.y() - 30 * scale)
            chart = QRectF(margin, top + 28 * scale, width - 2 * margin, max(1, bottom - top - 30 * scale))
            self._paint_error_chart(p, chart)
            _text(p, QRectF(margin, bottom + 2 * scale, width - 2 * margin, 21 * scale),
                  _t(self.center, 'Target paused' if self._paused else 'Target placed' if self._user_target is not None else 'Target motion running'), size(13), MUTED)

    def _paint_error_chart(self, p, chart):
        p.setPen(QPen(QColor('#2b486b'), 1))
        for index in range(3):
            y = chart.bottom() - index * chart.height() / 2
            p.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))
        if not self._errors:
            return
        points = [QPointF(chart.right() - (len(self._errors) - 1 - index) * chart.width() / 99,
                  chart.bottom() - min(1., error / 200.) * chart.height())
                  for index, error in enumerate(self._errors)]
        line = QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)
        area = QPainterPath(line)
        area.lineTo(points[-1].x(), chart.bottom())
        area.lineTo(points[0].x(), chart.bottom())
        area.closeSubpath()
        gradient = QLinearGradient(chart.topLeft(), chart.bottomLeft())
        gradient.setColorAt(0, QColor('#469cdb'))
        gradient.setColorAt(1, QColor('#071a30'))
        p.fillPath(area, gradient)
        p.setPen(QPen(QColor(ACCENT), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)

    def _paint_field(self, p, plot):
        scale = min(self._scale(), max(.35, plot.width() / 160.))
        p.setPen(QPen(QColor('#385e86'), 1))
        p.setBrush(QColor('#041327'))
        p.drawRoundedRect(plot, 8, 8)
        p.save()
        p.setClipRect(plot.adjusted(1, 1, -1, -1))
        _halo(p, plot.center(), plot.width() * .62, '#2165c6', 70)
        p.setPen(QPen(QColor('#19314b'), 1))
        for i in range(-6, 7):
            step = plot.width() / 11.4
            p.drawLine(QPointF(plot.left(), plot.center().y() + i * step), QPointF(plot.right(), plot.center().y() + i * step))
            p.drawLine(QPointF(plot.center().x() + i * step, plot.top()), QPointF(plot.center().x() + i * step, plot.bottom()))
        for field, color, style in (('acquisition_radius', ACCENT, Qt.PenStyle.SolidLine),
                                    ('retention_radius', '#a5baff', Qt.PenStyle.DashLine)):
            p.setPen(QPen(QColor(color), 1.6, style))
            p.setBrush(Qt.BrushStyle.NoBrush)
            rect = self.ring_rect(_number(self.center.settings, field))
            p.drawRect(rect) if getattr(self.center.settings, 'fov_shape', 'circle') == 'rectangle' else p.drawEllipse(rect)
        p.setPen(QPen(QColor('#95c6ef'), 1.3 * scale))
        origin = plot.center()
        for sign in (-1, 1):
            p.drawLine(origin + QPointF(sign * 6 * scale, 0), origin + QPointF(sign * 14 * scale, 0))
            p.drawLine(origin + QPointF(0, sign * 6 * scale), origin + QPointF(0, sign * 14 * scale))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(TEXT))
        p.drawEllipse(origin, 2 * scale, 2 * scale)
        for i in range(1, len(self._trail)):
            color = QColor(ACCENT)
            color.setAlpha(int(175 * (i / max(1, len(self._trail))) ** 2))
            p.setPen(QPen(color, 1. + 2. * i / len(self._trail)))
            p.drawLine(self.world_to_screen(self._trail[i - 1]), self.world_to_screen(self._trail[i]))
        target = self.world_to_screen(self._target)
        _halo(p, target, 36 * scale, '#39dfff', 130)
        p.setBrush(QColor(ACCENT))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(target, 6 * scale, 6 * scale)
        p.setBrush(QColor(TEXT))
        p.drawEllipse(target, 2.5 * scale, 2.5 * scale)
        cursor = self.world_to_screen(self._follower)
        p.setPen(QPen(QColor(TEXT), 2.3 * scale))
        for sx in (-1, 1):
            for sy in (-1, 1):
                p.drawLine(cursor + QPointF(sx * 8 * scale, sy * 13 * scale), cursor + QPointF(sx * 13 * scale, sy * 13 * scale))
                p.drawLine(cursor + QPointF(sx * 13 * scale, sy * 13 * scale), cursor + QPointF(sx * 13 * scale, sy * 8 * scale))
        p.restore()


class CurveSlider(QSlider):
    """Curved response track, retaining ordinary Qt keyboard semantics."""
    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setObjectName('settings208CurveSlider')
        self.setMinimumHeight(38)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _point(self, fraction):
        scale = self.height() / 38.
        return QPointF(6 * scale + max(1, self.width() - 12 * scale) * fraction,
                       self.height() - 7 * scale - (self.height() - 13 * scale) * fraction * (2 - fraction))

    def _set_point(self, event):
        scale = self.height() / 38.
        fraction = max(0., min(1., (event.position().x() - 6 * scale) / max(1, self.width() - 12 * scale)))
        self.setValue(round(self.minimum() + fraction * (self.maximum() - self.minimum())))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.setSliderDown(True)
            self._set_point(event)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._set_point(event)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(False)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1. if self.isEnabled() else .45)
        points = [self._point(i / 54) for i in range(55)]
        path = QPainterPath(points[0])
        for point in points[1:]:
            path.lineTo(point)
        p.setPen(QPen(QColor('#41688c'), 2))
        p.drawPath(path)
        f = (self.value() - self.minimum()) / max(1, self.maximum() - self.minimum())
        if f:
            active = QPainterPath(points[0])
            for point in points[1:max(1, math.ceil(f * 54))]:
                active.lineTo(point)
            active.lineTo(self._point(f))
            stroke = QLinearGradient(0, 0, self.width(), 0)
            stroke.setColorAt(0, QColor('#2773ed'))
            stroke.setColorAt(1, QColor(ACCENT))
            p.setPen(QPen(stroke, 2.4))
            p.drawPath(active)
        at = self._point(f)
        _halo(p, at, 12, '#2abaff', 90)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(TEXT))
        p.drawEllipse(at, 4.2, 4.2)
        p.setBrush(QColor('#248cda'))
        p.drawEllipse(at, 2, 2)
        if self.hasFocus():
            p.setPen(QPen(QColor(ACCENT), 1, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)
        p.end()


class PresetButton(QAbstractButton):
    def __init__(self, title, gain, smoothing, parent=None):
        super().__init__(parent)
        self.setText(title)
        self.gain, self.smoothing = gain, smoothing
        self.setCheckable(True)
        self.setMinimumSize(65, 52)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title + ' response preset')

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = max(.1, self.height() / 52.)
        p.scale(scale, scale)
        width, height = self.width() / scale, self.height() / scale
        p.setOpacity(1. if self.isEnabled() else .45)
        p.setPen(QPen(QColor(ACCENT if self.isChecked() else '#36577c'), 1))
        p.setBrush(QColor('#16477b' if self.isChecked() else '#0e2844'))
        p.drawRoundedRect(QRectF(0, 0, width, height).adjusted(.5, .5, -.5, -.5), 5, 5)
        curve = QPainterPath()
        for i in range(25):
            x = width * .2 + width * .6 * i / 24
            y = 25 - (14 + min(2., self.gain) * 5) * (i / 24) ** (1 + self.smoothing * 2)
            curve.lineTo(x, y) if i else curve.moveTo(x, y)
        p.setPen(QPen(QColor(ACCENT if self.isChecked() else '#6cb4fa'), 1.7))
        p.drawPath(curve)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(TEXT if self.isChecked() else ACCENT))
        p.drawEllipse(curve.currentPosition(), 2.3, 2.3)
        p.setFont(_font(12))
        p.setPen(QColor(TEXT))
        p.drawText(QRectF(3, 30, width - 6, 18), Qt.AlignmentFlag.AlignCenter, self.text())
        if self.hasFocus():
            p.setPen(QPen(QColor(TEXT), 1, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(0, 0, width, height).adjusted(3, 3, -3, -3), 3, 3)
        p.end()


class ResponseDrawer(QFrame):
    closeRequested = Signal()
    PRESET_FIELDS = ('gain', 'movement_smoothing', 'response_curve')
    CURVES = (('gain', 'Aim strength', 0., 4., 2),
              ('movement_smoothing', 'Aim smoothing', 0., .95, 2),
              ('assistance_x', 'Horizontal strength', 0., 2., 2),
              ('assistance_y', 'Vertical strength', 0., 2., 2))
    EXTRAS = (('near_radius', 'Near target radius', 0, 5000, 0, ' px'),
              ('snap_radius', 'Snap radius', 0, 1000, 0, ' px'),
              ('deadzone', 'Aim dead zone', 0, 500, 0, ' px'),
              ('max_step', 'Max step per update', 1, 500, 0, ''),
              ('output_rate', 'Output frequency', 1, 120, 0, ' Hz'),
              ('lock_persistence_ms', 'Min lock time', 0, 30000, 0, ' ms'))

    def __init__(self, center, parent=None):
        super().__init__(parent)
        self.center = center
        self.setObjectName('settings208ResponseDrawer')
        self.setStyleSheet('''
            QFrame#settings208ResponseDrawer { background:rgba(5,21,41,237); border:1px solid rgba(130,205,255,87); border-radius:8px; }
            QWidget#settings208DrawerBody { background:transparent; }
        ''')
        self.setMinimumWidth(310)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        prepare = getattr(center, 'prepare_default_profile', None)
        if prepare is not None:
            prepared = prepare()
            default_values = tuple(getattr(prepared, field) for field in self.PRESET_FIELDS)
        else:
            defaults = json.loads(DEFAULT_PROFILE_JSON)
            default_values = tuple(defaults[field] for field in self.PRESET_FIELDS)
        self.presets = {'Default': default_values,
                        'Smooth': (.48, .55, 'quadratic'),
                        'Balanced': (.75, .25, 'linear'),
                        'Direct': (1., 0., 'linear')}
        self.controls, self.curve_sliders, self._control_slots = {}, {}, {}
        self.preset_buttons, self._wrappers = {}, {}
        self._curve_panels, self._curve_widgets = [], []
        self._row_widgets = {}
        self._curve_titles, self._curve_units, self._row_labels = {}, {}, {}
        self._exact_active = False
        self._label_scale = None
        self._page_index = 0
        self._paging = False
        self._paging_signature = None
        self._curve_columns = None
        self._group_signature = None
        self._page_timer = QTimer(self)
        self._page_timer.setSingleShot(True)
        self._page_timer.timeout.connect(self._paginate)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(9)
        top = QHBoxLayout()
        title = self.heading = QLabel(_t(center, 'Aim response & limits'))
        title.setObjectName('settings208DrawerHeading')
        top.addWidget(title, 1)
        close = self.close_button = QPushButton(_t(center, 'Close'))
        close.setProperty('tuningLockExempt', True)
        close.clicked.connect(self.closeRequested.emit)
        top.addWidget(close)
        outer.addLayout(top)
        self.status = QLabel()
        self.status.setObjectName('detail')
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.stack = QStackedWidget()
        self.stack.setMinimumSize(0, 0)
        self.stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        body = self._staging = QWidget(self)
        body.setObjectName('settings208DrawerBody')
        body.hide()
        content = QVBoxLayout(body)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(6)
        cards = QWidget()
        row = QHBoxLayout(cards)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for name, values in self.presets.items():
            button = PresetButton(_t(center, name), values[0], values[1])
            button.clicked.connect(lambda _checked=False, preset=name: self.apply_preset(preset))
            self.preset_buttons[name] = button
            row.addWidget(button)
        content.addWidget(self._wrap(cards))
        curves = QWidget()
        grid = QGridLayout(curves)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(5)
        for index, (field, caption, lo, hi, decimals) in enumerate(self.CURVES):
            panel = QWidget()
            panel.setMinimumWidth(120)
            vbox = QVBoxLayout(panel)
            vbox.setContentsMargins(0, 0, 0, 0)
            vbox.setSpacing(0)
            head = QHBoxLayout()
            head.setContentsMargins(0, 0, 0, 0)
            head.setSpacing(4)
            title = QLabel(_t(center, LABELS.get(field, caption)))
            title.setObjectName('fieldTitle')
            self._curve_titles[field] = title
            title.setWordWrap(True)
            head.addWidget(title, 1)
            control = self._range(field, lo, hi, decimals)
            control.slider.hide()
            control.spin.setProperty('settings208BareValue', True)
            control.spin.setProperty('settings208CompactMinimum', 36)
            control.spin.setMinimumWidth(36)
            control.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
            control.spin.setStyleSheet('background:transparent; border:0; padding:0; min-height:20px; max-height:20px;')
            control.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            head.addWidget(control)
            if field != 'movement_smoothing':
                # Keep the multiplier outside the editable number so caret
                # placement, paste and uncommitted precision remain unchanged.
                self._curve_units[field] = QLabel('×')
                head.addWidget(self._curve_units[field])
            vbox.addLayout(head)
            curve = CurveSlider()
            curve.setStyleSheet('min-height:38px; max-height:38px;')
            curve.setRange(control.slider.minimum(), control.slider.maximum())
            curve.setValue(control.slider.value())
            curve.setAccessibleName(_t(center, 'Adjust ' + caption))
            curve.valueChanged.connect(control.slider.setValue)
            control.slider.valueChanged.connect(curve.setValue)
            self.curve_sliders[field] = curve
            vbox.addWidget(curve)
            self._wrappers[field] = (control, head)
            wrapped = self._wrap(panel)
            self._curve_panels.append(wrapped)
            self._curve_widgets.append(panel)
            grid.addWidget(wrapped, index // 2, index % 2)
        content.addWidget(curves)
        divider = self.divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setStyleSheet('background:rgba(155,207,255,57); border:0;')
        content.addWidget(divider)
        for field, caption, lo, hi, decimals, suffix in self.EXTRAS:
            row_widget = QWidget()
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            label = QLabel(_t(center, LABELS.get(field, caption)))
            label.setObjectName('fieldTitle')
            self._row_labels[field] = label
            label.setMinimumWidth(93)
            label.setWordWrap(True)
            row.addWidget(label)
            control = self._range(field, lo, hi, decimals, suffix)
            control.spin.setMinimumWidth(75)
            row.addWidget(control, 1)
            self._wrappers[field] = (control, row)
            self._row_widgets[field] = row_widget
            content.addWidget(self._wrap(row_widget))
        row_widget = QWidget()
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel(_t(center, 'Aim area shape'))
        label.setObjectName('fieldTitle')
        row.addWidget(label)
        shape = PanelCombo()
        shape.setAccessibleName(label.text())
        for text, value in (('Circle', 'circle'), ('Rectangle', 'rectangle')):
            shape.addItem(_t(center, text), value)
        shape.setProperty('settings208Proxy', True)
        self._row_labels['fov_shape'] = label
        self.shape_row = row_widget
        self._row_widgets['fov_shape'] = row_widget
        shape.currentIndexChanged.connect(lambda _index: self._change('fov_shape', shape.currentData()))
        self.controls['fov_shape'] = shape
        row.addWidget(shape, 1)
        content.addWidget(self._wrap(row_widget))
        self.manual_row = manual_row = QWidget()
        self._row_widgets['manual_target_lock_enabled'] = manual_row
        manual_layout = QHBoxLayout(manual_row)
        manual_layout.setContentsMargins(0, 0, 0, 0)
        manual_label = QLabel(_t(center, LABELS.get('manual_target_lock_enabled', 'Enable manual target lock')))
        manual_label.setObjectName('fieldTitle')
        self._row_labels['manual_target_lock_enabled'] = manual_label
        manual_layout.addWidget(manual_label, 1)
        manual = QCheckBox()
        manual.setProperty('missionSwitch', True)
        manual.setAccessibleName(manual_label.text())
        manual.setProperty('settings208Proxy', True)
        manual.toggled.connect(lambda value: self._change('manual_target_lock_enabled', value))
        self.controls['manual_target_lock_enabled'] = manual
        manual_layout.addWidget(manual)
        content.addWidget(self._wrap(manual_row))
        self._items_before, self._items_after = [], []
        after = False
        while content.count():
            item = content.takeAt(0)
            widget = item.widget()
            if widget is curves:
                after = True
                continue
            if widget is not None:
                (self._items_after if after else self._items_before).append(widget)
        caption_row = QWidget(body)
        caption_layout = QHBoxLayout(caption_row)
        caption_layout.setContentsMargins(0, 0, 0, 0)
        self.preset_caption = QLabel(_t(center, 'Aim response preset'))
        self.preset_custom = QLabel(_t(center, 'Custom'))
        caption_layout.addWidget(self.preset_caption, 1)
        caption_layout.addWidget(self.preset_custom)
        self._items_before.insert(0, caption_row)
        self._caption_row, self._cards = caption_row, cards
        for wrapped in self._curve_panels:
            grid.removeWidget(wrapped)
            wrapped.setParent(body)
        curves.deleteLater()
        self._curve_rows = []
        for _ in self._curve_panels:
            row_widget = QWidget(body)
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(12)
            self._curve_rows.append(row_widget)
        outer.addWidget(self.stack, 1)
        self.pager = QWidget()
        pager = QHBoxLayout(self.pager)
        pager.setContentsMargins(0, 0, 0, 0)
        pager.setSpacing(6)
        self.previous_button = QPushButton(_t(center, 'Previous'))
        self.previous_button.setProperty('tuningLockExempt', True)
        self.previous_button.clicked.connect(lambda: self.set_page(self._page_index - 1))
        self.page_label = QLabel()
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.next_button = QPushButton(_t(center, 'Next'))
        self.next_button.setProperty('tuningLockExempt', True)
        self.next_button.clicked.connect(lambda: self.set_page(self._page_index + 1))
        pager.addWidget(self.previous_button)
        pager.addWidget(self.page_label, 1)
        pager.addWidget(self.next_button)
        outer.addWidget(self.pager)
        self._header_row = top
        self.pager.hide()
        self._paginate()
        self.refresh()

    def sizeHint(self):
        return QSize(382, 549)

    @property
    def page_count(self):
        return max(1, self.stack.count())

    @property
    def page_index(self):
        return self._page_index

    def set_page(self, index):
        self._page_index = max(0, min(self.page_count - 1, int(index)))
        self.stack.setCurrentIndex(self._page_index)
        self.previous_button.setEnabled(self._page_index > 0)
        self.next_button.setEnabled(self._page_index + 1 < self.page_count)
        self.page_label.setText(f'{self._page_index + 1} / {self.page_count}')

    @staticmethod
    def _height_for(widget, width):
        widget.ensurePolished()
        height = max(widget.minimumHeight(), widget.minimumSizeHint().height())
        layout = widget.layout()
        if layout is not None and layout.hasHeightForWidth():
            height = max(height, layout.heightForWidth(width))
        if widget.hasHeightForWidth():
            height = max(height, widget.heightForWidth(width))
        return max(1, height)

    def _paginate(self):
        if self._paging or not hasattr(self, 'pager'):
            return
        self._paging = True
        try:
            self._apply_label_style()
            if self._fits_reference():
                self._reference_layout()
                return
            self._leave_reference_layout()
            width = max(120, self.width() - 28)
            minimum = max(panel.minimumSizeHint().width() for panel in self._curve_panels)
            columns = 2 if width >= 2 * minimum + 12 else 1
            curve_rows = self._curve_rows[:math.ceil(len(self._curve_panels) / columns)]
            if columns != self._curve_columns:
                for row in self._curve_rows:
                    for panel in self._curve_panels:
                        row.layout().removeWidget(panel)
                for panel in self._curve_panels:
                    panel.setParent(self._staging)
                for index, panel in enumerate(self._curve_panels):
                    curve_rows[index // columns].layout().addWidget(panel, 1)
                    panel.show()
                self._curve_columns = columns
            items = self._items_before + curve_rows + self._items_after
            heights = [self._height_for(widget, width) for widget in items]
            margins, spacing = self.layout().contentsMargins(), self.layout().spacing()
            available = max(70, self.height() - margins.top() - margins.bottom()
                            - self._header_row.sizeHint().height() - spacing)
            if self.status.text():
                available -= self._height_for(self.status, width) + spacing
            needs_pages = sum(heights) + 6 * (len(items) - 1) > available
            budget = max(60, available - (self.pager.sizeHint().height() + spacing if needs_pages else 0))
            signature = (width, budget, columns, tuple(heights))
            if signature == self._paging_signature:
                return
            self._paging_signature = signature
            groups, current, used = [], [], 0
            for widget, height in zip(items, heights):
                extra = height + (6 if current else 0)
                if current and used + extra > budget:
                    groups.append(current)
                    current, used = [], 0
                current.append(widget)
                used += height + (6 if len(current) > 1 else 0)
            if current:
                groups.append(current)
            group_signature = tuple(tuple(id(widget) for widget in group) for group in groups)
            if group_signature == self._group_signature:
                self.pager.setVisible(len(groups) > 1)
                self.set_page(self._page_index)
                return
            self._group_signature = group_signature
            for widget in self._items_before + self._curve_rows + self._items_after:
                widget.setParent(self._staging)
            while self.stack.count():
                page = self.stack.widget(0)
                self.stack.removeWidget(page)
                page.deleteLater()
            for group in groups:
                page = QWidget()
                layout = QVBoxLayout(page)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.setSpacing(6)
                for widget in group:
                    layout.addWidget(widget)
                    widget.show()
                layout.addStretch(1)
                self.stack.addWidget(page)
            self.pager.setVisible(len(groups) > 1)
            self.set_page(self._page_index)
        finally:
            self._paging = False

    def _apply_label_style(self):
        """Keep the drawer's type hierarchy independent of generic field rows."""
        scale = preview_scale(self.center)
        if scale == self._label_scale:
            return
        self._label_scale = scale
        self.heading.setStyleSheet(f'font-size:{17 * scale:g}px; font-weight:700; color:{TEXT};')
        self.preset_caption.setStyleSheet(f'font-size:{12 * scale:g}px; font-weight:700; color:{MUTED};')
        self.preset_custom.setStyleSheet(f'font-size:{12 * scale:g}px; color:#72e8ff;')
        self.close_button.setStyleSheet(f'font-size:{12 * scale:g}px; font-weight:700; color:{MUTED}; '
            'background:#163452; border:0; border-radius:3px; padding:0;')
        for label in self._curve_titles.values():
            label.setStyleSheet(f'font-size:{11.6 * scale:g}px; font-weight:400; color:{TEXT};')
        for unit in self._curve_units.values():
            unit.setStyleSheet(f'font-size:{round(13 * scale)}px; font-weight:700; color:#8ddaff;')
        for label in self._row_labels.values():
            label.setStyleSheet(f'font-size:{12.5 * scale:g}px; font-weight:400; color:{TEXT};')
        for field, curve in self.curve_sliders.items():
            self.controls[field].spin.setProperty('settings208CompactMinimum', round(36 * scale))
            curve.setStyleSheet(f'min-height:{38 * scale:g}px; max-height:{38 * scale:g}px;')
            self.controls[field].spin.setStyleSheet(f'background:transparent; border:0; padding:0; '
                f'font-size:{13 * scale:g}px; min-height:{20 * scale:g}px; max-height:{20 * scale:g}px; '
                'color:#72e8ff; font-weight:700;')
            # The internal line edit otherwise inherits the full text field's
            # horizontal padding, clipping the last decimal on Windows.
            self.controls[field].spin.lineEdit().setStyleSheet(
                'QLineEdit { margin:0; padding:0; border:0; background:transparent; min-height:0; '
                f'color:#72e8ff; font-size:{13 * scale:g}px; font-weight:700; }}')
        for field, *_ in self.EXTRAS:
            self.controls[field].spin.setProperty('settings208CompactMinimum', round(66 * scale))
        for button in self.preset_buttons.values():
            button.setMinimumSize(round(65 * scale), round(52 * scale))

    def _curve_width(self, scale):
        # The number and its unit align with the right edge of the preset
        # above. Keep the smaller inset for the painted graph separately.
        return 159 + (self.width() / scale - 382) // 2

    def _fits_reference(self):
        # At the supplied 1x canvas the coordinates below reproduce the HTML.
        # Smaller viewports/larger type keep all controls in explicit pages.
        scale = preview_scale(self.center)
        if (not 370 * scale <= self.width() <= 420 * scale
                or self.height() < round(549 * scale) or self.status.text()):
            return False
        panel_width = round(self._curve_width(scale) * scale)
        for field, title in self._curve_titles.items():
            unit = self._curve_units.get(field)
            needed = (title.fontMetrics().horizontalAdvance(title.text()) +
                      self.controls[field].spin.minimumWidth() + (unit.sizeHint().width() if unit else 0))
            if needed + round(scale) > panel_width:
                return False
        return True

    def _reference_layout(self):
        if not self._exact_active:
            self._exact_active = True
            self.layout().setEnabled(False)
            self._header_row.setEnabled(False)
            for panel in self._curve_widgets:
                panel.layout().setEnabled(False)
                panel.layout().itemAt(0).layout().setEnabled(False)
            for row in self._row_widgets.values():
                row.layout().setEnabled(False)
            for control in self.controls.values():
                if hasattr(control, 'spin'):
                    control.layout().setEnabled(False)
            for widget in self._items_before + self._curve_panels + self._curve_rows + self._items_after:
                widget.setParent(self._staging)
            while self.stack.count():
                old_page = self.stack.widget(0)
                self.stack.removeWidget(old_page)
                old_page.deleteLater()
            self._reference_page = QWidget()
            for widget in self._items_before + self._curve_panels + self._items_after:
                widget.setParent(self._reference_page)
                widget.show()
            self.stack.addWidget(self._reference_page)
            self._paging_signature = self._group_signature = None
        scale = preview_scale(self.center)
        width, offset = self.width() / scale, 45
        def place(widget, x, y, w, h):
            widget.setGeometry(round(x * scale), round(y * scale), round(w * scale), round(h * scale))
        extra = width - 382
        place(self.heading, 19, 13, width - 92, 25)
        place(self.close_button, width - 68, 11, 54, 25)
        self.status.hide()
        self.pager.hide()
        place(self.stack, 0, offset, width, self.height() / scale - offset)
        place(self._caption_row, 19, 49 - offset, width - 40, 18)
        place(self._items_before[1], 18, 73 - offset, width - 40, 52)
        for index, ((field, *_), wrapper, panel) in enumerate(zip(self.CURVES, self._curve_panels, self._curve_widgets)):
            x = 20 + (185 + extra // 2) * (index % 2)
            panel_width = self._curve_width(scale)
            place(wrapper, x, 141 + 69 * (index // 2) - offset, panel_width, 62)
            if panel is not wrapper:
                place(panel, 0, 0, panel_width, 62)
            self._curve_titles[field].setWordWrap(False)
            control = self.controls[field]
            unit = self._curve_units.get(field)
            end = panel_width
            if unit is not None:
                unit_width = unit.sizeHint().width() / scale
                end -= unit_width
                place(unit, end, 0, unit_width, 21)
            numeric_width = min(control.spin.maximumWidth() / scale, max(36, control.spin.minimumWidth() / scale))
            place(self._curve_titles[field], 0, 1, end - numeric_width - 1, 20)
            place(control, end - numeric_width, 0, numeric_width, 21)
            place(control.spin, 0, 0, numeric_width, 21)
            place(self.curve_sliders[field], 0, 22, panel_width - 5, 38)
        place(self.divider, 19, 282 - offset, width - 40, 1)
        for index, (field, *_rest) in enumerate(self.EXTRAS):
            wrapper = self._items_after[index + 1]
            row = self._row_widgets[field]
            place(wrapper, 18, 290 + 31 * index - offset, width - 37, 28)
            if row is not wrapper:
                place(row, 0, 0, width - 37, 28)
            place(self._row_labels[field], 0, 0, 139, 28)
            control = self.controls[field]
            place(control, 141, 0, width - 178, 28)
            spin_width = max(66, control.spin.minimumWidth() / scale)
            # Value-sized Qt editors can be narrower than the reserved column.
            # Dock their actual bounds to the right edge, including at 150% DPI.
            editor_width = min(spin_width, control.spin.maximumWidth() / scale)
            place(control.spin, control.width() / scale - editor_width, 2, editor_width, 24)
            place(control.slider, 0, 2, max(8, control.width() / scale - spin_width - 5), 24)
        for index, field in enumerate(('fov_shape', 'manual_target_lock_enabled'), 6):
            wrapper, row = self._items_after[index + 1], self._row_widgets[field]
            place(wrapper, 18, 290 + 31 * index - offset, width - 37, 28)
            if wrapper is not row:
                place(row, 0, 0, width - 37, 28)
            place(self._row_labels[field], 0, 0, 282 if index == 7 else 165, 28)
            place(self.controls[field], width - 72 if index == 7 else 171,
                                             6 if index == 7 else 3,
                                             35 if index == 7 else width - 208,
                                             16 if index == 7 else 22)
        self.set_page(0)

    def _leave_reference_layout(self):
        if not self._exact_active:
            return
        self._exact_active = False
        self.layout().setEnabled(True)
        self._header_row.setEnabled(True)
        for panel in self._curve_widgets:
            panel.layout().setEnabled(True)
            panel.layout().itemAt(0).layout().setEnabled(True)
        for title in self._curve_titles.values():
            title.setWordWrap(True)
        for row in self._row_widgets.values():
            row.layout().setEnabled(True)
        for control in self.controls.values():
            if hasattr(control, 'spin'):
                control.layout().setEnabled(True)
        self._curve_columns = None
        self._paging_signature = self._group_signature = None
        self.layout().invalidate()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_page_timer'):
            self._page_timer.start(0)

    def showEvent(self, event):
        super().showEvent(event)
        self._page_timer.start(0)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, '_page_timer'):
            self._paging_signature = None
            self._page_timer.start(0)

    def wheelEvent(self, event):
        # Setting sliders/number fields retain their own input semantics. The
        # drawer itself never pans or changes pages in response to a wheel.
        event.accept()

    def _wrap(self, widget):
        lock = getattr(self.center, '_tuning_lock', None)
        return lock.wrap(widget) if lock is not None else widget

    def _range(self, field, low, high, decimals=0, suffix=''):
        registry = getattr(self.center, '_numeric_registry', None)
        factory = getattr(registry, '_control_type', None)
        if factory is None:
            factory = getattr(sys.modules.get(type(self.center).__module__), 'RangeControl', None)
        if factory is None:
            raise RuntimeError('The native range-control type is unavailable.')
        control = factory(low, high, float(getattr(self.center.settings, field)), decimals, suffix,
                          expert_range=TYPED_LIMITS.get(field))
        control.setProperty('settings208Proxy', True)
        control.setProperty('guideField', field)
        control.spin.setProperty('settings208CompactNumeric', True)
        control.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        control.spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        if hasattr(control, 'pass_slider_wheel_to_parent'):
            control.pass_slider_wheel_to_parent()
        slot = lambda value, key=field, places=decimals: self._change(key, int(value) if not places else value)
        control.changed.connect(slot)
        self._control_slots[field] = slot
        self.controls[field] = control
        return control

    def _editable(self):
        if getattr(self.center, '_tuning_locked', False):
            return False
        from batch4_guard import editable
        return editable(self.center)

    def _change(self, field, value):
        if not self._editable():
            self.refresh(force=True)
            return False
        try:
            self.center.change(field, value)
            self.status.clear()
        except ValueError as error:
            self.status.setText(str(error))
            self.refresh(force=True)
            return False
        self.refresh(force=True)
        pages = getattr(self.center, '_settings208_pages', None)
        if pages is not None:
            pages.sync_fields(field)
        return getattr(self.center.settings, field) == value

    def apply_preset(self, name):
        if name not in self.presets:
            raise ValueError('Choose one of the response presets.')
        if not self._editable():
            self.refresh()
            return False
        changes = dict(zip(self.PRESET_FIELDS, self.presets[name]))
        transaction = getattr(self.center, 'apply_settings208_changes', None)
        try:
            if transaction is not None:
                transaction(changes)
            else:
                for field, value in changes.items():
                    self.center.change(field, value)
            self.status.clear()
        except ValueError as error:
            self.status.setText(str(error))
            self.refresh()
            return False
        self.refresh()
        return all(getattr(self.center.settings, field) == value for field, value in changes.items())

    def bind_controls(self, controls):
        """Reuse unregistered range controls without duplicate callbacks.

        A sealed registry also owns its control ancestry; registered owners must
        stay in that original layout. The drawer's ordinary proxies avoid moving
        those owners. Unregistered controls retain their original callbacks.
        """
        for field, replacement in controls.items():
            if field not in self._wrappers or field not in self.controls:
                continue
            registry = getattr(self.center, '_numeric_registry', None)
            if (getattr(registry, '_root', None) is not None
                    and id(replacement) in getattr(registry, '_tokens', {})):
                raise ValueError('Registered numeric controls retain their original owning layout.')
            old, layout = self._wrappers[field]
            if replacement is old:
                continue
            slot = self._control_slots.pop(field, None)
            if slot is not None:
                old.changed.disconnect(slot)
            layout.replaceWidget(old, replacement)
            old.hide()
            old.deleteLater()
            self.controls[field] = replacement
            self._wrappers[field] = (replacement, layout)
            curve = self.curve_sliders.get(field)
            if curve is not None:
                curve.valueChanged.disconnect()
                curve.setRange(replacement.slider.minimum(), replacement.slider.maximum())
                curve.valueChanged.connect(replacement.slider.setValue)
                replacement.slider.valueChanged.connect(curve.setValue)
                replacement.slider.hide()
        self.refresh()

    def refresh(self, *, force=False):
        self.status.setVisible(bool(self.status.text()))
        focus = QApplication.focusWidget()
        for field, control in self.controls.items():
            if not force and focus is not None and (focus is control or control.isAncestorOf(focus)
                    or self.curve_sliders.get(field) is focus):
                continue
            value = getattr(self.center.settings, field)
            if hasattr(control, 'set_value'):
                control.set_value(float(value))
                from control_fit import fit_numeric
                fit_numeric(control.spin)
                curve = self.curve_sliders.get(field)
                if curve is not None:
                    curve.blockSignals(True)
                    curve.setValue(control.slider.value())
                    curve.blockSignals(False)
            elif isinstance(control, QComboBox):
                control.blockSignals(True)
                control.setCurrentIndex(control.findData(value))
                control.blockSignals(False)
            else:
                control.blockSignals(True)
                control.setChecked(value)
                control.blockSignals(False)
        for name, button in self.preset_buttons.items():
            button.setChecked(all(getattr(self.center.settings, field) == value
                                  for field, value in zip(self.PRESET_FIELDS, self.presets[name])))
        self.preset_custom.setVisible(not any(button.isChecked() for button in self.preset_buttons.values()))
        if getattr(self.center, '_tuning_lock', None) is None:
            enabled = not getattr(self.center, '_tuning_locked', False)
            for control in self.controls.values():
                control.setEnabled(enabled)
            for button in self.preset_buttons.values():
                button.setEnabled(enabled)
        self._page_timer.start(0)
