"""Complete native settings pages for the supplied 2.0.8 design.

The reference owns presentation. Settings, validation and commands remain owned
by ControlCenter and its existing local capture/controller subsystems.
Editors are views of those settings, not another saved configuration or engine.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
import json
import math

from PySide6.QtCore import Qt, QTimer, QSize, QEvent
from PySide6.QtGui import QColor, QKeySequence, QAction, QPainter
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox,
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
    QKeySequenceEdit, QLayout, QAbstractSpinBox)

from settings_208_catalog import (ALIASES, CHOICES, HELP, LABELS, RANGE_HINTS,
    SECTION_FIELDS, SECTION_TITLES)
from settings_208_layout import Settings208Columns
from settings_208_choices import ModelButton, PanelCombo
from mission_layout import ActionFlow, ElidedLabel
from numeric_limits import SLIDER_LIMITS
from settings_208_guards import edit_reason
from keyboard_mouse_settings import KEY_TITLES as KBM_KEY_TITLES
from settings_208_geometry import effective_scale


SECTION_ORDER = ('Aim assist', 'Motion', 'Tracking', 'Targeting', 'Activation',
    'Detection', 'Prediction', 'Overlay', 'Capture', 'Inference', 'Output', 'Drift',
    'Shortcuts', 'System', 'Collection')
ROUTE_KEYS = ('aim', 'motion', 'tracking', 'targeting', 'activation', 'detection',
    'prediction', 'overlay', 'capture', 'inference', 'output', 'drift', 'shortcuts',
    'system', 'collection')
ROUTES = tuple(('settings208.' + key, SECTION_TITLES.get(section, section), None,
                index in (8, 14))
               for index, (section, key) in enumerate(zip(SECTION_ORDER, ROUTE_KEYS)))
EXTRA_ROUTES = (('overview', 'Overview', 'home', True),
    ('model', 'Model library', 'file', False), ('profiles', 'Profiles & Auto-Tune', 'profile', False),
    ('diagnostics', 'Diagnostics', 'activity', False),
    ('dataset', 'Collection status', 'database', False),
    ('misc', 'Activity & tools', 'gear', False))
QUICK = (('Aim activation', ('activation_key', 'controller_binding', 'activation_source')),
    ('Aim movement', ('gain', 'movement_smoothing', 'assistance_x', 'assistance_y', 'response_curve')),
    ('Target tracking', ('acquisition_radius', 'retention_radius', 'confidence', 'prediction_lead_ms')))


def field_label(field):
    return LABELS.get(field, field.replace('_', ' ').capitalize())


def _title(text, name='settings208SectionTitle'):
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    return label


class CardHeading(QLabel):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.objectName() != 'settings208CardTitle':
            return
        scale = effective_scale(self.window())
        start = self.fontMetrics().horizontalAdvance(self.text()) + round(14 * scale)
        if start < self.width():
            painter = QPainter(self)
            painter.setPen(QColor(144, 206, 255, 32))
            painter.drawLine(start, self.height() // 2, self.width(), self.height() // 2)
            painter.end()


def _card(title=None):
    card = QFrame()
    card.setObjectName('settings208Card')
    card.setMinimumWidth(0)
    card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 8, 12, 9)
    layout.setSpacing(2)
    if title:
        label = CardHeading(title)
        label.setObjectName('settings208CardTitle')
        label.setMinimumWidth(0)
        layout.addWidget(label)
    return card, layout


class SectionFlow(ActionFlow):
    """Align buttons on their row's centerline even after text wraps."""
    def _arrange(self, rect, place, skip=None):
        items = [(item, self.itemSize(item)) for item in self._items
                 if not item.isEmpty() and item.widget() is not skip]
        # The five controls have authored positions in the first section.
        # Fall back to measured rows for translations and narrow viewports.
        if self.parentWidget().property('quickHeader') and len(items) == 5:
            scale = effective_scale(self.parentWidget().window())
            positions = [round(x * scale) for x in (1, 92, 142, 195, 268)]
            widths = [max(size.width(), round(w * scale))
                      for (_, size), w in zip(items, (0, 0, 52, 52, 85))]
            if all(x + w <= limit for x, w, limit in zip(positions, widths, positions[1:] + [rect.width()])):
                if place:
                    for (item, size), x, width in zip(items, positions, widths):
                        box = item.geometry()
                        box.setRect(rect.x() + x, rect.y() + (rect.height() - size.height()) // 2,
                                    width, size.height())
                        item.setGeometry(box)
                return max(size.height() for _, size in items)
        rows, x, gap = [], 0, self.spacing()
        for item, size in items:
            if not rows or x + size.width() > rect.width():
                rows.append([])
                x = 0
            rows[-1].append((item, size, x))
            x += size.width() + gap
        heights = [max(size.height() for _, size, _ in row) for row in rows]
        total = sum(heights) + max(0, len(rows) - 1) * gap
        if place:
            y = rect.y() + max(0, rect.height() - total) // 2
            for row, height in zip(rows, heights):
                for item, size, x in row:
                    box = item.geometry()
                    box.setRect(rect.x() + x, y + (height - size.height()) // 2,
                                min(rect.width(), size.width()), size.height())
                    item.setGeometry(box)
                y += height + gap
        return total

    def header_height(self, width, scale, skip=None):
        margins = self.parentWidget().contentsMargins()
        bounds = self.geometry()
        bounds.setWidth(max(1, width - margins.left() - margins.right()))
        measured = self._arrange(bounds, False, skip) + margins.top() + margins.bottom()
        return max(round(39 * scale), measured)


class SectionBar(QFrame):
    """Keep the reference's controls together, wrapping at large text sizes."""
    def event(self, event):
        result = super().event(event)
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest,
                            QEvent.Type.FontChange) and self.layout():
            scale = effective_scale(self.window())
            height = self.layout().header_height(self.width(), scale)
            if self.minimumHeight() != height:
                self.setMinimumHeight(height)
        return result


class ChoiceCombo(PanelCombo):
    """The reference's side-panel choices, retaining native keyboard values."""
    def __init__(self, row):
        super().__init__()
        self.row = row

    def showPopup(self):
        self.row.owner.show_choices(self.row)

    def hidePopup(self):
        # The native widget also calls this when pagination reparents/hides its
        # source row. Our drawer is a sibling panel with explicit Back/Escape;
        # that incidental hide must not dismiss the freshly opened choices.
        super().hidePopup()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.row.owner.close_choices()
            event.accept()
            return
        super().keyPressEvent(event)


class FieldRow(QFrame):
    """A real, validated native editor with an exact-value box and reset action."""
    def __init__(self, controller, field, *, origin=None):
        super().__init__()
        self.owner, self.center, self.field = controller, controller.center, field
        self.origin = origin
        self.setObjectName('settings208FieldRow')
        self.setProperty('guideField', field)
        self.setProperty('settings208Label', field_label(field))
        self.setProperty('settings208Proxy', True)
        self.setMinimumWidth(0)
        self.detail = HELP.get(field, '')
        self.setToolTip(self.detail)
        self.setProperty('settings208Help', self.detail)
        row = QHBoxLayout(self)
        row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        row.setContentsMargins(0, 1, 0, 1)
        row.setSpacing(7)
        caption = self.caption = ElidedLabel()
        caption.setText(self.center.t(field_label(field)))
        caption.setObjectName('settings208FieldLabel')
        caption.setToolTip(self.detail)
        caption.setFixedWidth(self.caption_width())
        caption.setProperty('_vaporlock_i18n_skip', True)
        caption.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        row.addWidget(caption, 42)
        self.editor = self.make_editor()
        self.editor.setProperty('guideField', field)
        self.editor.setProperty('settings208Proxy', True)
        self.editor.setToolTip(self.detail)
        self.editor.setAccessibleName(self.center.t(field_label(field)))
        self.editor.setMinimumWidth(0)
        guarded = self.center._tuning_lock.wrap(self.editor)
        guarded.setMinimumWidth(0)
        row.addWidget(guarded, 58)
        reset = QAction('Restore product default', self)
        reset.triggered.connect(self.reset_value)
        self.addAction(reset)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.reset_button = reset
        self.refresh(force=True)

    def minimumSizeHint(self):
        return QSize(0, 0)

    def caption_width(self):
        scale = effective_scale(self.center)
        value = self.value()
        numeric = type(value) in (int, float) and self.field not in CHOICES
        desired = (self.width() - round(42 * scale)) if type(value) is bool else round((132 if numeric else 164) * scale)
        required = 35 if type(value) is bool else 100 if numeric else 120
        if numeric:
            if self.property('quickSetting'):
                metrics = self.caption.fontMetrics()
                longest = max(metrics.horizontalAdvance(self.center.t(field_label(key)))
                              for key in ('assistance_x', 'confidence', 'acquisition_radius'))
                desired = max(desired, min(round(154 * scale), longest + 1))
            elif self.origin == 'Targeting':
                desired = max(desired, self.caption.fontMetrics().horizontalAdvance(self.caption.text()) + 1)
            else:
                desired = round(154 * scale)
        return max(30, min(desired, self.width() - round((required + 7) * scale)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'caption'): self.caption.setFixedWidth(self.caption_width())

    def value(self):
        return self.center.ui_language if self.field == 'ui_language' else getattr(self.center.settings, self.field)

    def commit(self, value):
        reason = edit_reason(self.center, self.field)
        if reason:
            self.owner.notice(reason)
            self.refresh(force=True)
            return
        try:
            if self.field == 'ui_language':
                self.center.language_changed(self.center.language_choice.findData(value))
            else:
                self.center.change(self.field, value)
            self.owner.refresh()
        except (ValueError, TypeError, OverflowError, OSError) as error:
            self.owner.notice(str(error) or 'This value could not be applied.')
        self.refresh(force=True)

    def make_editor(self):
        value = self.value()
        if type(value) is bool:
            box = QCheckBox()
            box.setProperty('missionSwitch', True)
            box.setFixedWidth(round(34 * effective_scale(self.center)))
            box.toggled.connect(self.commit)
            return box
        if self.field in CHOICES:
            combo = ChoiceCombo(self)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(6)
            readable = {'dml': 'DirectML', 'trt': 'TensorRT RTX', 'cuda': 'CUDA', 'cpu': 'CPU',
                'abcurves': 'ABCurves continuous', 'quadratic': 'Quadratic precision',
                'mouse': 'Relative mouse', 'virtual-xbox': 'Xbox One', 'slot0-proxy': 'Mirror my controller',
                'separate': 'New virtual controller', 'keyboard-mouse': 'Mouse and keyboard', 'mouse5': 'Mouse Button 5', 'mouse4': 'Mouse Button 4'}
            if self.field == 'controller_slot': readable = {0: 'Automatic', **{i: f'Controller {i}' for i in range(1, 5)}}
            if self.field == 'kbm_toggle_key': readable = dict(KBM_KEY_TITLES)
            readable.update({
                'output_transport': {'serial-hid-bridge': 'USB bridge · RP2350 / Arduino / Teensy',
                    'makcu-v1': 'MAKCU · Legacy', 'makcu-v2': 'MAKCU · Binary',
                    'kmbox-net': 'KMBox Net', 'kmbox-a': 'KMBox A', 'virtual-mouse': 'Virtual mouse'},
                'strategy': {0: 'Closest to reference', 1: 'Highest confidence', 2: 'Largest object',
                             3: 'Smallest object', 4: 'Lowest movement'},
                'activation_key': {'right':'Right mouse button', 'left':'Left mouse button', 'middle':'Middle mouse button'},
                'activation_source': {'mouse':'Mouse / keyboard', 'controller':'Controller', 'either':'Any input'},
                'capture_source': {'desktop':'Desktop display', 'window':'Selected window', 'device':'Capture card / camera', 'file':'Video file'},
            }.get(self.field, {}))
            for choice in CHOICES[self.field]:
                combo.addItem(self.center.t(readable.get(choice, str(choice).replace('-', ' ').replace('_', ' ').capitalize())), choice)
            combo.currentIndexChanged.connect(lambda index: self.commit(combo.itemData(index)) if index >= 0 else None)
            return combo
        if type(value) in (int, float):
            control_type = self.center._numeric_registry._control_type
            hints = RANGE_HINTS.get(self.field)
            if hints is None:
                magnitude = max(10, abs(value) * 2)
                signed = value < 0 or SLIDER_LIMITS.get(self.field, (0,))[0] < 0
                hints = (-magnitude if signed else 0, magnitude, 0 if type(value) is int else 3)
            low, high, decimals = hints
            # These are slider hints. Any number can be typed, except that a
            # frame rate cannot be negative.
            expert = (0, 2147483647) if self.field == 'capture_fps' else (1, 2147483647) if self.field == 'inference_fps' else None
            if self.field in SLIDER_LIMITS:
                low, high = max(low, SLIDER_LIMITS[self.field][0]), min(high, SLIDER_LIMITS[self.field][1])
            suffix = (' fps' if self.field in ('capture_fps', 'inference_fps', 'preview_fps') else
                ' Hz' if self.field == 'output_rate' else ' ms' if self.field.endswith('_ms') else
                ' px' if self.field.endswith('_radius') or self.field in ('region_x','region_y','region_width','region_height','deadzone','aim_reference_x','aim_reference_y') else
                '×' if self.field in ('gain','assistance_x','assistance_y') else '')
            control = control_type(low, high, value, decimals, suffix, expert_range=expert)
            control.layout().setSpacing(7)
            control.spin.setProperty('settings208CompactNumeric', True)
            control.spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            control.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
            if self.field == 'capture_fps': control.spin.setSpecialValueText(self.center.t('Source rate'))
            control.spin.setMinimumWidth(66)
            control.spin.setMaximumWidth(104)
            control.spin.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            control.slider.setMinimumWidth(18)
            control.changed.connect(lambda number: self.commit(int(number) if type(value) is int else number))
            control.pass_slider_wheel_to_parent()
            return control
        if self.field.startswith('hotkey_') and not self.field.endswith('_target'):
            editor = QKeySequenceEdit()
            editor.setClearButtonEnabled(True)
            editor.keySequenceChanged.connect(lambda key: self.commit(key.toString(QKeySequence.SequenceFormat.PortableText)))
            return editor
        if self.field == 'model_path':
            button = ModelButton()
            button.clicked.connect(lambda: self.owner.open_models(button))
            return button
        if self.field == 'kbm_bindings':
            from keyboard_mouse_ui import edit_bindings
            button = QPushButton(self.center.t('Edit key assignments'))
            button.clicked.connect(lambda: (edit_bindings(self.center), self.owner.refresh()))
            return button
        if isinstance(value, (list, dict)):
            button = QPushButton()
            button.clicked.connect(self.edit_json)
            return button
        editor = QLineEdit()
        editor.setMinimumWidth(0)
        if self.field == 'hardware_serial_port': editor.setPlaceholderText('COM3')
        if self.field == 'kmbox_net_device_code': editor.setEchoMode(QLineEdit.EchoMode.Password)
        if self.field in ('class_filter', 'watchlist'):
            editor.setPlaceholderText(self.center.t('All classes' if self.field == 'class_filter' else 'No preference'))
        if self.field == 'virtual_controller_identity': editor.setReadOnly(True)
        editor.editingFinished.connect(lambda: self.commit(editor.text().strip()))
        return editor

    def parse_json_value(self, text):
        if len(text.encode('utf-8')) > 1048576:
            raise ValueError('This field exceeds the profile size limit.')
        try:
            value = json.loads(text, parse_constant=lambda _name: (_ for _ in ()).throw(ValueError('Use finite JSON values.')))
            payload = asdict(self.center.settings)
            payload[self.field] = value
            replacement = self.center.prepare_profile_bytes(json.dumps(payload, allow_nan=False).encode())
        except RecursionError as error:
            raise ValueError('This JSON structure is nested too deeply.') from error
        return getattr(replacement, self.field)

    def edit_json(self):
        reason = edit_reason(self.center, self.field)
        if reason:
            self.owner.notice(reason)
            return
        dialog = QDialog(self.center)
        dialog.setWindowTitle(field_label(self.field))
        dialog.resize(650, 430)
        layout = QVBoxLayout(dialog)
        if self.detail:
            text = _title(self.detail, 'settings208Help'); layout.addWidget(text)
        editor = QPlainTextEdit(json.dumps(self.value(), indent=2, ensure_ascii=False))
        editor.setAccessibleName(field_label(self.field)); layout.addWidget(editor, 1)
        error = _title('', 'settings208Error'); layout.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(buttons); buttons.rejected.connect(dialog.reject)
        def apply():
            try:
                reason = edit_reason(self.center, self.field)
                if reason: raise ValueError(reason)
                value = self.parse_json_value(editor.toPlainText())
                self.center.change(self.field, value)
                if getattr(self.center.settings, self.field) != value:
                    raise ValueError('Stop the active operation or unlock tuning before applying this change.')
            except (ValueError, TypeError, OverflowError) as problem:
                error.setText(str(problem)); return
            dialog.accept(); self.owner.refresh()
        buttons.accepted.connect(apply)
        dialog.exec(); dialog.deleteLater()

    def reset_value(self):
        self.commit(self.owner.defaults[self.field] if self.field != 'ui_language' else 'en')

    def refresh(self, *, force=False):
        value = self.value()
        scale = effective_scale(self.center)
        self.layout().setSpacing(round(7 * scale))
        self.layout().setContentsMargins(0, round(scale), 0, round(scale))
        if hasattr(self.editor, 'spin'):
            self.editor.layout().setSpacing(round(5 * scale))
            self.editor.spin.setProperty('settings208CompactMinimum', round(65 * scale))
        caption = self.center.t(field_label(self.field))
        if self.caption.accessibleName() != caption: self.caption.setText(caption)
        self.caption.setFixedWidth(self.caption_width())
        reason = edit_reason(self.center, self.field)
        self.editor.setEnabled(reason is None)
        if isinstance(self.editor, QCheckBox):
            self.editor.setFixedWidth(round(34 * effective_scale(self.center)))
        self.reset_button.setEnabled(reason is None)
        self.editor.setToolTip(reason or self.detail)
        if self.field == 'model_path':
            from pathlib import Path
            name = Path(str(value).replace('\\', '/')).name if value else self.center.t('Choose model')
            self.editor.setText(name.replace('&', '&&') + '  ›')
            self.editor.setToolTip(reason or value or self.center.t('Select a local model or browse for a file.'))
            self.editor.setAccessibleName(caption + ' · ' + name)
            force = True
        focus = QApplication.focusWidget()
        if not force and (focus is self.editor or focus is not None and self.editor.isAncestorOf(focus)):
            return
        editor = self.editor
        blocked = editor.blockSignals(True)
        try:
            if hasattr(editor, 'set_value'):
                editor.set_value(value)
                from control_fit import fit_numeric
                fit_numeric(editor.spin)
            elif isinstance(editor, QCheckBox): editor.setChecked(value)
            elif isinstance(editor, QComboBox):
                index = editor.findData(value)
                if index < 0: editor.addItem(str(value), value); index = editor.count() - 1
                editor.setCurrentIndex(index)
            elif isinstance(editor, QKeySequenceEdit): editor.setKeySequence(QKeySequence(value))
            elif isinstance(editor, QLineEdit): editor.setText(str(value))
            elif self.field in ('kbm_bindings', 'model_path'): pass  # The button opens its own editor.
            elif isinstance(editor, QPushButton):
                if self.origin == 'Targeting' and not value:
                    editor.setText(self.center.t('None'))
                else:
                    editor.setText('Edit…  ' + str(len(value)) + (' entries' if len(value) != 1 else ' entry'))
        finally:
            editor.blockSignals(blocked)
        changed = self.field != 'ui_language' and value != self.owner.defaults[self.field]
        self.setProperty('changed', changed)
        self.reset_button.setVisible(changed)


class ReferencePage(QWidget):
    def __init__(self, controller, section):
        super().__init__()
        self.owner, self.center, self.section = controller, controller.center, section
        self.setObjectName('settings208Page')
        self.content = self
        self.setMinimumSize(0, 0)
        self.outer = QVBoxLayout(self)
        self.outer.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.outer.setContentsMargins(20, 10, 13, 14 if section == 'Aim assist' else 5)
        self.outer.setSpacing(8 if section == 'Aim assist' else 4)
        self.populated = False; self.rows = []; self.drawer = None
        self.pager = None
        self._settings208_choice_panel = None
        self._settings208_preview_panel = None

    def ensure_content(self):
        if self.populated: return
        self.populated = True
        bar = SectionBar(); bar.setObjectName('settings208SectionBar')
        bar.setProperty('quickHeader', self.section == 'Aim assist')
        bar.setContentsMargins(8, 3, 8, 3)
        bar.setMinimumHeight(39)
        top = SectionFlow(bar); top.setSpacing(5)
        heading = _title(self.center.t(SECTION_TITLES.get(self.section, self.section)))
        heading.setWordWrap(False)
        top.addWidget(heading)
        from mission_icons import icon
        self.changed_only = QToolButton(bar)
        self.changed_only.setObjectName('settings208Filter')
        self.changed_only.setCheckable(True)
        self.changed_only.setIcon(icon('filter', '#b2cbe4', '#72e8ff', '#7594ad'))
        self.changed_only.setAccessibleName(self.center.t('Changed only'))
        self.changed_only.setToolTip(self.center.t('Show only changed settings'))
        self.changed_only.setChecked(bool(self.owner.state.get('filters', {}).get(self.section, False)))
        self.changed_only.toggled.connect(self.filter_rows)
        if self.section != 'Aim assist': top.addWidget(self.changed_only)
        else: self.changed_only.hide()
        self.section_bar = bar
        self.outer.addWidget(bar)
        self.columns = Settings208Columns(split_at=760)
        self.columns.setProperty('settings208ExternalDrawer', True)
        self.columns.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.text_scale = effective_scale(self.center)
        self.columns._split_at = int(750 * self.text_scale)
        self.outer.addWidget(self.columns, 1)
        if self.section == 'Aim assist':
            enabled = QCheckBox(''); enabled.setProperty('missionSwitch', True)
            enabled.setChecked(self.center.settings.movement_enabled)
            enabled.toggled.connect(lambda checked: self.center.change('movement_enabled', checked))
            self.assist_switch = enabled; top.addWidget(self.center._tuning_lock.wrap(enabled))
            for name in ('hold', 'toggle'):
                button = QPushButton(name.capitalize()); button.setObjectName('settings208Action'); button.setCheckable(True)
                button.setProperty('settings208ActivationMode', name)
                button.clicked.connect(lambda checked=False, mode=name: self.center.change('activation_mode', mode))
                top.addWidget(self.center._tuning_lock.wrap(button))
            self.tuning_button = QPushButton('Aim tuning ›'); self.tuning_button.setObjectName('settings208Action'); self.tuning_button.clicked.connect(self.toggle_drawer)
            self.tuning_button.setProperty('settings208Details', True)
            top.addWidget(self.tuning_button)
            self.quick_stack = QWidget()
            quick = QVBoxLayout(self.quick_stack)
            quick.setContentsMargins(0, 0, 0, 0); quick.setSpacing(0)
            self.quick_cards = []
            for index, (title, fields) in enumerate(QUICK):
                card, body = _card(title)
                body.setContentsMargins(13, 6, 13, 3); body.setSpacing(0)
                body.itemAt(0).widget().setFixedHeight(24)
                for field in fields:
                    self.add_field(body, field)
                    self.rows[-1].setProperty('quickSetting', True)
                self.quick_cards.append(card)
                quick.addWidget(card)
                if index < 2: quick.addSpacing(8 if index == 0 else 10)
            self.columns.addWidget(self.quick_stack)
            # The three quick cards form the reference's single 374px column.
            self.columns._split_at = 100000
        else:
            fields = [field for field in SECTION_FIELDS.get(self.section, ()) if field not in ALIASES]
            if self.section == 'Motion':
                fields = ['response_curve', *(field for field in fields if field != 'response_curve')]
                self.curve_buttons = {}
                curve_group = QWidget(bar)
                curves = QHBoxLayout(curve_group)
                curves.setContentsMargins(0, 0, 0, 0)
                curves.setSpacing(5)
                for caption, curve in (('Linear', 'linear'), ('Quadratic', 'quadratic'), ('ABCurves', 'abcurves')):
                    button = QPushButton(caption)
                    button.setCheckable(True)
                    button.setObjectName('settings208Action')
                    button.setToolTip('Choose the movement response curve. ABCurves uses continuous pointer motion and applies on the next session.')
                    button.clicked.connect(lambda checked=False, value=curve: self.owner.set_curve(value))
                    self.curve_buttons[curve] = button
                    curves.addWidget(self.center._tuning_lock.wrap(button))
            for offset in range(0, len(fields), 18):
                card, body = _card()
                card.setProperty('settings208FieldCard', True)
                for field in fields[offset:offset + 18]: self.add_field(body, field)
                self.columns.addWidget(card)
            self.add_workflow_actions()
            if self.section == 'Capture': self.make_capture_panel()
            if self.section == 'Targeting': self.make_anchor_panel()
        self.empty = _title('No matching settings', 'settings208Help'); self.empty.hide()
        self.outer.addWidget(self.empty)
        from settings_208_paging import FieldPager
        main_rows = [row for row in self.rows if any(item.isAncestorOf(row) for item in self.columns._items)]
        self.pager = FieldPager(self, main_rows, tuple(self.columns._items)) if main_rows else None
        if self.pager is None:
            self.changed_only.hide()
        if self.section == 'Motion':
            top.addWidget(curve_group)
        if self.pager is not None and self.changed_only.isChecked(): self.filter_rows()
        # show_route refreshes after the stack assigns the real viewport size.
        # Building on a hidden page's default geometry paginates it twice.

    def add_field(self, layout, field):
        if field != 'ui_language' and not hasattr(self.center.settings, field): return
        row = FieldRow(self.owner, field, origin=self.section)
        layout.addWidget(row); self.rows.append(row)
        self.owner.rows.setdefault(field, []).append(row)

    def open_panel(self):
        card = self.columns._drawer
        card.setProperty('settings208PanelCollapsed', False)
        card.setProperty('settings208PanelExplicit', True)
        card.show()
        if self.pager is not None:
            self.pager.arrange()

    def add_panel_toggle(self, card):
        toggle = QToolButton(self.section_bar)
        toggle.setObjectName('settings208Action')
        self.panel_toggle = toggle
        toggle.setText('Source' if self.section == 'Capture' else 'Aim point')
        toggle.clicked.connect(self.open_panel)
        self.section_bar.layout().addWidget(toggle)
        close = QPushButton('Close')
        close.setObjectName('settings208Action')
        def hide():
            self.owner.close_choices()
            card.setProperty('settings208PanelCollapsed', True)
            card.setProperty('settings208PanelExplicit', False)
            card.hide()
            if self.pager is not None: self.pager.arrange()
        close.clicked.connect(hide)
        card.layout().insertWidget(1, close, 0, Qt.AlignmentFlag.AlignRight)

    def make_capture_panel(self):
        card, body = _card('Source selection')
        card.setProperty('settings208DrawerWidth', 346)
        card.setProperty('settings208DrawerTop', 12)
        card.setProperty('settings208DrawerRight', 14)
        card.setProperty('settings208DrawerHeight', 545)
        card.setProperty('settings208DrawerBottom', 15)
        card.setProperty('settings208PassivePanel', True)
        self.add_panel_toggle(card)
        source = self.center.capture_input
        # These session-local HWND/device selectors do not live in profile JSON.
        # Preserve their actual discovery, selection and source-state callbacks.
        for panel in (source.desktop, source.window_panel, source.device_panel, source.file_panel):
            body.addWidget(panel)
        source.sync()
        self.capture_preview_body = body
        from settings_208_capture_panel import CapturePanel
        self.capture_panel = CapturePanel(self.center, card, body)
        self.columns.set_drawer(card)
        self.columns.set_drawer_visible(True)
        self.place_preview()

    def place_preview(self):
        if hasattr(self, 'capture_panel'):
            self.capture_panel.attach()

    def make_anchor_panel(self):
        # Both the offset grid and the capture-scale view edit the same profile.
        sample = getattr(self.center, 'targeting_sample', None)
        if sample is None: return
        card, body = _card('Aim point offset')
        card.setProperty('settings208DrawerWidth', 346)
        card.setProperty('settings208DrawerTop', 12)
        card.setProperty('settings208DrawerRight', 14)
        card.setProperty('settings208DrawerHeight', 545)
        card.setProperty('settings208DrawerBottom', 15)
        card.setProperty('settings208PassivePanel', True)
        self.add_panel_toggle(card)
        heading, close = body.itemAt(0).widget(), body.itemAt(1).widget()
        heading.setObjectName('settings208SectionTitle')
        help_label = _title(self.center.t('Drag to change the horizontal and vertical offsets.'), 'settings208OffsetHelp')
        body.addWidget(help_label)
        body.addWidget(sample)
        start = len(self.rows)
        for field in ('anchor_x', 'anchor_y'): self.add_field(body, field)
        restore = QPushButton('Restore offsets')
        restore.setObjectName('settings208RestoreOffsets')
        restore.clicked.connect(lambda: self.center.apply_settings208_changes(
            {field: self.owner.defaults[field] for field in ('anchor_x', 'anchor_y')}))
        wrapped_restore = self.center._tuning_lock.wrap(restore)
        body.addWidget(wrapped_restore)
        from settings_208_panels import AnchorPanel
        self.anchor_panel = AnchorPanel(self.center, card, heading, close,
            help_label, sample, self.rows[start:], wrapped_restore)
        self.columns.set_drawer(card)
        self.columns.set_drawer_visible(True)

    def add_workflow_actions(self):
        commands = {
            'Capture': [('Capture settings', lambda: self.center.show_page('capture')),
                        ('100% snapshot', self.open_snapshot)],
            'Detection': [('Model library', lambda: self.center.show_page('model'))],
            'Targeting': [('Class rules', lambda: self.center.show_page('selection'))],
            'Activation': [('Controller tester', self.center.open_controller_test)],
            'Output': [('Input routing', self.choose_routing),
                       ('Serial port', self.choose_serial_port),
                       ('Check USB', self.check_bridge),
                       ('Setup', lambda: self.center.show_page('output'))],
            'Drift': [('Presets & calibration', lambda: self.center.show_page('output'))],
            'Collection': [('Collection status', lambda: self.center.show_page('dataset'))],
            'System': [('Profiles & Auto-Tune', lambda: self.center.show_page('profiles')),
                       ('API access', lambda: self.center.show_page('automation')),
                       ('Preferences', lambda: self.center.show_page('interface'))],
            'Inference': [('Diagnostics', lambda: self.center.show_page('diagnostics'))],
        }.get(self.section, ())
        self.workflow_tabs = {}
        bar = self.section_bar
        if len(commands) > 1:
            # Keep the filter and pager anchored when several routes share a page.
            bar = self.workflow_bar = SectionBar()
            bar.setObjectName('settings208SectionBar')
            bar.setContentsMargins(8, 3, 8, 3)
            SectionFlow(bar).setSpacing(5)
            self.outer.insertWidget(1, bar)
        for title, command in commands:
            label = self.center.t(title)
            tab = QPushButton(label.replace('&', '&&'), bar)
            tab.setObjectName('settings208Action')
            tab.setProperty('workflowTab', True)
            tab.setAccessibleName(label)
            def run(_checked=False, action=command):
                self.owner.close_choices()
                action()
            tab.clicked.connect(run)
            bar.layout().addWidget(tab)
            self.workflow_tabs[title] = tab

    def choose_routing(self):
        source = self.workflow_tabs['Input routing']
        entries = [
            ('Game reads both pads · no mirror', 'separate'),
            ('Game reads only pad 1 · mirror', 'slot0-proxy'),
            ('Mouse and keyboard · ' + KBM_KEY_TITLES[self.center.settings.kbm_toggle_key], 'keyboard-mouse'),
        ]
        def select(mode):
            self.owner.close_choices()
            for field in ('virtual_controller_mode', 'output_transport'):
                reason = edit_reason(self.center, field)
                if reason:
                    self.owner.notice(reason)
                    return
            if (self.center.engine.active or self.center._policy_start_pending
                    or self.center._pending_controller_start is not None):
                self.owner.notice('Stop the session before switching controller routes.')
                return
            self.center.change('virtual_controller_mode', mode)
            if self.center.settings.output_transport != 'virtual-xbox':
                self.center.change('output_transport', 'virtual-xbox')
            self.owner.refresh()
        self.owner.open_choices(source, self.center.t('Which input does the game read?'), entries,
            self.center.settings.virtual_controller_mode if self.center.settings.output_transport == 'virtual-xbox' else None,
            select)

    def bridge_notice(self, message):
        self.owner.notice(message)
        if self.center.stack.currentWidget() is self and self.owner.choice_state is None:
            self.owner.open_choices(self.workflow_tabs['Check USB'], message, [(self.center.t('Close'), 0)],
                                    None, lambda _: self.owner.close_choices())

    def choose_serial_port(self):
        from serial_bridge import port_name, serial_choices
        choices = serial_choices()
        if not choices:
            self.bridge_notice('No serial ports found. Connect the board or enter its port manually.')
            return
        def select(name):
            self.owner.close_choices()
            reason = edit_reason(self.center, 'hardware_serial_port')
            if reason:
                self.bridge_notice(reason)
                return
            self.center.change('hardware_serial_port', name)
            self.owner.refresh()
        self.owner.open_choices(self.workflow_tabs['Serial port'], 'Serial port', choices,
                                port_name(self.center.settings.hardware_serial_port), select)

    def check_bridge(self):
        from serial_bridge import BridgeCheck
        settings = self.center.settings
        if settings.output_transport != 'serial-hid-bridge':
            self.bridge_notice('Choose USB bridge as the output device before checking it.')
            return
        if self.center.engine.active or self.center._policy_start_pending:
            self.bridge_notice('Stop the session before checking the serial port.')
            return
        if not hasattr(self, 'bridge_check'):
            self.bridge_check = BridgeCheck(self)
            self.bridge_check.finished.connect(lambda ok, message: self.bridge_notice(message))
        if not self.bridge_check.active:
            self.owner.notice('Checking USB bridge…')
            self.bridge_check.start(settings.hardware_serial_port, settings.hardware_serial_baud)

    def open_snapshot(self):
        if self.center._last_preview_frame.isNull():
            self.owner.notice(self.center.t('No captured snapshot is available.'))
            return
        self.center.open_native_preview()

    def toggle_drawer(self):
        self.owner.close_choices()
        if self.drawer is None:
            from settings208_preview import ResponseDrawer
            self.drawer = ResponseDrawer(self.center)
            self.drawer.setProperty('settings208DrawerWidth', 382)
            self.drawer.setProperty('settings208DrawerHeight', 549)
            self.drawer.closeRequested.connect(self.close_drawer)
        visible = self.columns._drawer is not self.drawer or self.drawer.isHidden()
        self.columns.set_drawer(self.drawer); self.columns.set_drawer_visible(visible)
        self.tuning_button.setText('Close panel' if visible else 'Aim tuning ›')
        self.drawer.refresh()
        if self.pager is not None: self.pager.arrange()

    def close_drawer(self):
        self.owner.close_choices()
        self.columns.set_drawer_visible(False)
        self.tuning_button.setText('Aim tuning ›')
        if self.pager is not None: self.pager.arrange()

    def filter_rows(self):
        self.owner.state.setdefault('filters', {})[self.section] = self.changed_only.isChecked()
        if self.pager is None: return
        rows = [row for row in self.pager.rows if not self.changed_only.isChecked()
                or row.value() != self.owner.defaults.get(row.field, row.value())]
        self.pager.set_filter(rows if self.changed_only.isChecked() else None)

    def minimumSizeHint(self):
        return QSize(0, 0)

    # The pager fits rows to the assigned viewport. Propagating a header's
    # wrapping hint to QStackedLayout makes it measure every hidden page
    # whenever the window, preview or current tab changes size.
    def hasHeightForWidth(self):
        return False

    def heightForWidth(self, width):
        return -1

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.pager is not None: self.pager.queue()
        elif self.populated: self.position_drawer()

    def position_drawer(self):
        from settings_208_paging import position_drawer
        position_drawer(self)

    def refresh(self):
        if not self.populated: return
        scale = effective_scale(self.center)
        if scale != self.text_scale:
            self.text_scale = scale
            self.columns._split_at = 100000 if self.section == 'Aim assist' else int(750 * scale)
            self.columns._mode = None
            self.columns.arrange()
        for bar in (self.section_bar, getattr(self, 'workflow_bar', None)):
            if bar is not None:
                bar.setContentsMargins(*(round(n * scale) for n in (8, 3, 8, 3)))
                bar.layout().setSpacing(round(5 * scale))
        self.changed_only.setFixedSize(round(26 * scale), round(25 * scale))
        self.changed_only.setIconSize(QSize(round(15 * scale), round(15 * scale)))
        for row in self.rows: row.refresh()
        for curve, button in getattr(self, 'curve_buttons', {}).items():
            button.setChecked(self.center.settings.response_curve == curve)
            button.setEnabled(edit_reason(self.center, 'response_curve') is None)
        if hasattr(self, 'assist_switch'):
            self.tuning_button.setText('Close panel' if self.drawer is not None and not self.drawer.isHidden() else 'Aim tuning ›')
            blocked = self.assist_switch.blockSignals(True)
            self.assist_switch.setChecked(self.center.settings.movement_enabled)
            self.assist_switch.blockSignals(blocked)
            for button in self.content.findChildren(QPushButton):
                mode = button.property('settings208ActivationMode')
                if mode: button.setChecked(mode == self.center.settings.activation_mode)
        if self.drawer is not None and self.drawer.isVisible(): self.drawer.refresh()
        if self.pager is not None:
            if self.changed_only.isChecked():
                changed = tuple(row for row in self.pager.rows
                    if row.value() != self.owner.defaults.get(row.field, row.value()))
                if changed != self.pager.filtered: self.pager.set_filter(changed)
            self.pager.arrange()
        else: self.position_drawer()


class SettingsPages:
    def __init__(self, center):
        self.center = center
        self.defaults = asdict(center.prepare_default_profile())
        state = getattr(center, '_settings208_ui_state', None)
        # Showing the dock must never change a profile's preview stream setting.
        self.state = state if isinstance(state, dict) else {'search': '', 'preview': False, 'last_route': 'settings208.aim', 'pages': {}, 'filters': {}}
        center._settings208_ui_state = self.state
        self.rows = {}; self.preview = None; self.last_route = self.state.get('last_route', 'settings208.aim')
        self.choice_state = None
        self.preview_enabled = bool(self.state.get('preview', False))
        self.preview_page = None
        self.pages = {}
        self.routes = (*ROUTES, *EXTRA_ROUTES)
        for section, key in zip(SECTION_ORDER, ROUTE_KEYS):
            self.pages['settings208.' + key] = ReferencePage(self, section)
        self.search_page = ReferencePage(self, 'Search results')
        self.pages['settings208.search'] = self.search_page
        self.timer = QTimer(center); self.timer.setInterval(250)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self._notice = ''

    def set_curve(self, curve):
        reason = edit_reason(self.center, 'response_curve')
        if reason:
            self.notice(reason)
            return
        self.center.change('response_curve', curve)
        self.refresh()

    def notice(self, text):
        self._notice = text
        self.center.log('INFO', text)
        layout = getattr(self.center, '_settings208_layout', None)
        if layout is not None: layout.set_help(text) if hasattr(layout, 'set_help') else None

    def show_route(self, route):
        if route not in self.pages: return False
        if self.choice_state is not None:
            self.close_choices()
        previous = self.center.stack.currentWidget()
        if (isinstance(previous, ReferencePage) and previous is not self.pages[route]
                and previous.drawer is not None and not previous.drawer.isHidden()):
            previous.close_drawer()
        page = self.pages[route]
        layout = getattr(self.center, '_settings208_layout', None)
        if layout is not None:
            layout.scale_page(page)
        page.ensure_content()
        if self.preview_enabled:
            self.attach_preview(page)
        self.center.current_page = 'capture' if page.section == 'Capture' else route
        self.center.current_route = route
        self.center.stack.setCurrentWidget(page)
        if route != 'settings208.search':
            self.last_route = route
            self.state['last_route'] = route
            if self.state.get('search'):
                self.state['search'] = ''
                shell = getattr(self.center, '_settings208_layout', None)
                if shell is not None:
                    blocked = shell.search.blockSignals(True); shell.search.clear(); shell.search.blockSignals(blocked)
        if layout is not None:
            layout.set_current_route(route); layout.refresh()
        page.refresh()
        if page.section == 'Capture': page.place_preview()
        else: self.center._shared_preview_shell.hide()
        self.sync_preview_button()
        return True

    def control(self, field, section=None):
        if section is not None:
            key = ROUTE_KEYS[SECTION_ORDER.index(section)]
            page = self.pages['settings208.' + key]
            page.ensure_content()
            matching = next((row for row in page.rows if row.field == field), None)
            if matching is not None: return matching.editor
        if not self.rows.get(field):
            for title, key in zip(SECTION_ORDER, ROUTE_KEYS):
                if field in SECTION_FIELDS.get(title, ()):
                    self.pages['settings208.' + key].ensure_content(); break
        return self.rows[field][0].editor

    def sync_fields(self, *fields):
        """Mirror edits between visible controls without waiting for the status timer."""
        for field in fields:
            for row in self.rows.get(field, ()):
                if row.isVisible():
                    row.refresh()

    def filter(self, text):
        self.state['search'] = text
        query = text.strip().casefold()
        if not query:
            self.show_route(self.last_route); return
        tokens = query.split()
        fields = [field for field in (*self.defaults, 'ui_language') if field not in ALIASES and
            all(word in (field + ' ' + field_label(field) + ' ' + HELP.get(field, '') + ' ' +
                ' '.join(alias for alias, target in ALIASES.items() if target == field) + ' ' +
                ' '.join(map(str, CHOICES.get(field, ())))).casefold() for word in tokens)]
        page = self.search_page
        # Reuse every search editor while filtering; typing does not destroy a
        # focused numeric field or create a second configuration store.
        page.ensure_content()
        for field in fields:
            if not any(row.field == field for row in page.rows):
                if not hasattr(page, 'search_card'):
                    page.search_card, page.search_body = _card('Results')
                    page.columns.addWidget(page.search_card)
                page.add_field(page.search_body, field)
        for row in page.rows: row.setVisible(row.field in fields)
        page.empty.setVisible(not fields)
        if page.pager is None and page.rows:
            from settings_208_paging import FieldPager
            page.pager = FieldPager(page, page.rows, tuple(page.columns._items))
        elif page.pager is not None:
            page.pager.rows = tuple(page.rows)
            for row in page.rows:
                if row not in page.pager.origins: page.pager.origins[row] = (row.parentWidget(), row.parentWidget().layout().indexOf(row))
        if page.pager is not None: page.pager.set_filter([row for row in page.rows if row.field in fields])
        self.show_route('settings208.search')

    def open_models(self, source):
        # The footer is available on legacy workspaces as well. Only a
        # reference page has the side-by-side layout for a choice panel.
        if not isinstance(self.center.stack.currentWidget(), ReferencePage):
            self.center.show_page('settings208.detection')
        reason = edit_reason(self.center, 'model_path')
        if reason:
            self.notice(reason)
            return
        from pathlib import Path
        from vapor_lock_gui import resolve_product_path
        value = self.center.settings.model_path
        try:
            selected = str(resolve_product_path(value)) if value else ''
        except (OSError, ValueError, RuntimeError):
            # A broken saved path must never prevent selecting a replacement.
            selected = ''
        entries = [(self.center.t('Browse for a model…'), None)]
        try:
            self.center.populate_model_library()
            library = self.center.model_library
            for index in range(library.count()):
                path = library.itemData(index)
                if path:
                    entries.append((library.itemText(index), path))
                    if selected and Path(path) == Path(selected):
                        selected = path
        except OSError as error:
            self.notice(str(error))
        if selected and not any(path == selected for _, path in entries) and Path(selected).is_file():
            entries.insert(1, (Path(selected).name + ' · ' + self.center.t('Current file'), selected))
        entries.append((self.center.t('Test signal · no model'), ''))

        def select(path):
            self.close_choices()
            reason = edit_reason(self.center, 'model_path')
            if reason:
                self.notice(reason)
                return
            if path is None:
                self.center.browse_model()
            elif path and not Path(path).is_file():
                self.notice('This model is no longer available. Reopen the list or browse for the file.')
            else:
                self.center.change('model_path', path)
            self.refresh()
        self.open_choices(source, self.center.t('Choose model'), entries, selected, select)

    def show_choices(self, row):
        self.show_combo_choices(row.editor, field_label(row.field), row.commit, row.value())

    def show_combo_choices(self, combo, title, commit=None, selected=None):
        def choose(value):
            if combo.isEnabled():
                if commit is not None: commit(value)
                else:
                    index = combo.findData(value)
                    if index >= 0: combo.setCurrentIndex(index)
            self.close_choices()
        entries = [(combo.itemText(index), combo.itemData(index)) for index in range(combo.count())]
        self.open_choices(combo, title, entries, combo.currentData() if selected is None else selected, choose)

    def open_choices(self, source, title, entries, selected, choose):
        self.close_choices()
        page = self.center.stack.currentWidget()
        if not isinstance(page, ReferencePage) or not source.isEnabled(): return
        from settings_208_choices import ChoiceCard
        card = ChoiceCard(title, source, entries, selected, choose, self.close_choices, page)
        self.choice_state = (page, None, False, None, card)
        page._settings208_choice_panel = card
        card.show()
        if page.pager is not None: page.pager.arrange()
        else: page.position_drawer()

    def choose(self, row, value):
        row.commit(value)
        self.close_choices()

    def close_choices(self):
        if self.choice_state is None: return
        page, _previous, _visible, _maximum, card = self.choice_state
        self.choice_state = None
        page._settings208_choice_panel = None
        card.hide(); card.deleteLater()
        if page.pager is not None: page.pager.arrange()
        else: page.position_drawer()

    def restore_preview_host(self, *, moving=False):
        page = self.preview_page
        if page is None: return
        self.preview_page = None
        page._settings208_preview_panel = None
        if self.preview is not None:
            self.preview.hide()
            if not moving:
                self.preview.setParent(self.center)
        if moving or not page.isVisible(): return
        if page.pager is not None: page.pager.arrange()
        else: page.position_drawer()

    def ensure_preview(self):
        if self.preview is None:
            from settings208_preview import get_aim_preview
            self.preview = get_aim_preview(self.center)
            if not getattr(self.preview, '_settings208_header_connected', False):
                self.preview.closeRequested.connect(lambda: self.toggle_preview(False))
                self.preview._settings208_header_connected = True
        return self.preview

    def attach_preview(self, page):
        # Reserve the dock before the first layout. Otherwise a tab briefly
        # builds a two-column table and immediately reparents it into one.
        preview = self.ensure_preview()
        if self.preview_page is not page:
            self.restore_preview_host(moving=True)
            self.preview_page = page
            preview.setParent(page)
            page._settings208_preview_panel = preview
        preview.set_compact(False)
        preview.show()

    def toggle_preview(self, visible):
        self.preview_enabled = bool(visible)
        self.state['preview'] = bool(visible)
        page = self.center.stack.currentWidget()
        if not isinstance(page, ReferencePage):
            if not visible or self.center.current_page in ('overview', 'capture'):
                self.place_legacy_preview()
                self.sync_preview_button()
                return
            self.show_route('settings208.aim')
            return
        page.ensure_content()
        if visible:
            self.attach_preview(page)
            if page.pager is not None: page.pager.arrange()
            else: page.position_drawer()
        elif self.preview is not None:
            self.restore_preview_host()
            self.preview.hide()
        self.sync_preview_button()

    def sync_preview_button(self):
        layout = getattr(self.center, '_settings208_layout', None)
        if layout is not None and hasattr(layout, 'preview_button'):
            blocked = layout.preview_button.blockSignals(True)
            layout.preview_button.setChecked(self.preview_enabled)
            layout.preview_button.blockSignals(blocked)

    def size_legacy_preview(self):
        if self.preview is None or self.preview_page is not None or not self.preview_enabled:
            return
        if self.center.current_page == 'overview':
            portrait = self.center.height() > self.center.width()
            height = min(146 if portrait else 260, max(100, self.center.height() // (12 if portrait else 4)))
        elif self.center.current_page == 'capture':
            height = min(360, max(120, self.center.height() // 3))
        else:
            return
        self.preview.setMinimumHeight(height)

    def place_legacy_preview(self):
        """Overview and Capture share the same live dock as the settings pages."""
        self.center._shared_preview_shell.hide()
        if self.preview_page is not None: self.restore_preview_host(moving=True)
        target = {'overview': '_overview_preview_slot', 'capture': '_capture_preview_layout'}.get(self.center.current_page)
        if self.center.current_page == 'overview':
            self.center._overview_preview_heading.hide()
            overview = self.center._desk_overview
            if self.preview_enabled and overview._tabs.checkedId() != 0:
                overview._tabs.button(0).setChecked(True)
                overview.reflow()
            self.center._overview_preview_card.setVisible(self.preview_enabled)
        if not target or not self.preview_enabled:
            if self.preview is not None: self.preview.hide()
            return
        self.ensure_preview()
        self.preview.set_compact(True)
        slot = getattr(self.center, target)
        if slot.indexOf(self.preview) < 0: slot.addWidget(self.preview)
        self.size_legacy_preview()
        self.preview.show()

    def refresh(self):
        center = self.center
        if getattr(center, '_native_closing', False) or center.isMinimized(): return
        layout = getattr(center, '_settings208_layout', None)
        if layout is not None and layout.scale_pending: return
        page = center.stack.currentWidget()
        if isinstance(page, ReferencePage): page.refresh()
        if self.preview is not None and self.preview.isVisible(): self.preview.refresh()

    def restore_after_rebuild(self, route):
        query = self.state.get('search', '')
        wanted_preview = bool(self.state.get('preview', False))
        shell = getattr(self.center, '_settings208_layout', None)
        if route == 'settings208.search' and query:
            if shell is not None:
                blocked = shell.search.blockSignals(True); shell.search.setText(query); shell.search.blockSignals(blocked)
            self.filter(query)
        else:
            self.center.show_page(route)
        if route.startswith('settings208.'):
            self.toggle_preview(wanted_preview)

    def dispose(self):
        self.timer.stop(); self.timer.deleteLater()
        # Capture can construct the dock even before the header has opened it.
        # An old canvas must not retain a previous profile's image on rebuild.
        dock = getattr(self.center, '_settings208_aim_preview', None)
        if dock is not None:
            dock.hide()
            dock.deleteLater()
            self.center._settings208_aim_preview = None



def install_settings_pages(center):
    previous = getattr(center, '_settings208_pages', None)
    if previous is not None: previous.dispose()
    controller = SettingsPages(center)
    center._settings208_pages = controller
    center._settings208_routes = controller.routes
    center.pages.update(controller.pages)
    return controller
