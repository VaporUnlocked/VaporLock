"""Controls for mouse and keyboard conversion on the Aim & Output page."""
import time

from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QGridLayout,
                               QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from numeric_limits import TYPED_RANGE
from keyboard_mouse_settings import (CONTROLS, DEFAULT_BINDINGS, KEY_TITLES, KEYS, NUMBERS, SWITCHES, TOGGLE_KEYS,
                                     calibrated, format_bindings, parse_bindings)


def key_combo(center, keys, value, title):
    combo = QComboBox()
    combo.setAccessibleName(center.t(title))
    for key in keys:
        combo.addItem(center.t(KEY_TITLES[key]), key)
    combo.setCurrentIndex(max(0, combo.findData(value)))
    return combo


class BindingsDialog(QDialog):
    def __init__(self, center):
        super().__init__(center)
        self.center = center
        self.setWindowTitle(center.t('Controller key assignments'))
        self.resize(620, 620)
        root = QVBoxLayout(self)
        note = QLabel(center.t('Choose the key or mouse button for each controller input. The mouse itself moves the output stick.'))
        note.setWordWrap(True)
        root.addWidget(note)
        content = QWidget(); grid = QGridLayout(content)
        current = parse_bindings(center.settings.kbm_bindings)
        self.combos = {}
        for row, (name, title) in enumerate(CONTROLS):
            grid.addWidget(QLabel(center.t(title)), row, 0)
            self.combos[name] = key_combo(center, KEYS, current[name], title)
            grid.addWidget(self.combos[name], row, 1)
        area = QScrollArea(); area.setWidgetResizable(True); area.setWidget(content)
        root.addWidget(area, 1)
        self.error = QLabel(); self.error.setWordWrap(True)
        root.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
                                   | QDialogButtonBox.StandardButton.RestoreDefaults)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(
            lambda: self.show_bindings(parse_bindings(DEFAULT_BINDINGS)))
        root.addWidget(buttons)

    def show_bindings(self, bindings):
        for name, combo in self.combos.items():
            combo.setCurrentIndex(combo.findData(bindings[name]))

    def save(self):
        value = format_bindings({name: combo.currentData() for name, combo in self.combos.items()})
        try:
            self.center.change('kbm_bindings', value)
        except ValueError as error:
            self.error.setText(self.center.t(str(error)))
            return
        if self.center.settings.kbm_bindings != value:
            self.error.setText(self.center.t('Unlock tuning to change settings.'))
            return
        self.accept()


def edit_bindings(center):
    dialog = BindingsDialog(center)
    try:
        return dialog.exec()
    finally:
        dialog.deleteLater()


STEPS = {
    1: 'Switch to the game, stand still and press Space.',
    2: 'The stick is moving slowly. Press Space as soon as the view starts to turn.',
    3: 'Press Space to turn at full speed.',
    4: 'Pick a landmark. Press Space when it crosses the middle of the screen.',
    5: 'Press Space when the same landmark returns to the middle.',
    6: 'Press Space to turn at half speed.',
    7: 'Press Space when your landmark crosses the middle of the screen.',
    8: 'Press Space when the same landmark returns to the middle.',
    10: 'Calibration stopped. Press Start to try again.',
}


class CalibrationDialog(QDialog):
    """Runs in front of the game's own window, so each step also beeps."""
    def __init__(self, center):
        super().__init__(center)
        self.center = center
        self.identity = 0
        self.step = 0
        self.setWindowTitle(center.t('Match this game to your mouse'))
        self.resize(560, 420)
        root = QVBoxLayout(self)
        note = QLabel(center.t('Set the game to use a controller, with its highest stick sensitivity and its lowest dead zone. Then start here and follow the steps in the game. Space moves on, Escape stops. You will hear a beep at each step.'))
        note.setWordWrap(True); root.addWidget(note)
        for step, text in STEPS.items():
            if step > 8: continue
            row = QLabel(f'{step}. ' + center.t(text)); row.setWordWrap(True)
            row.setProperty('_vaporlock_i18n_skip', True); root.addWidget(row)
        grid = QGridLayout()
        self.distance, self.dpi = QDoubleSpinBox(), QDoubleSpinBox()
        for row, (editor, title, value, suffix) in enumerate((
                (self.distance, 'Mouse distance for one full turn', 30, ' cm'), (self.dpi, 'Mouse DPI', 800, ''))):
            editor.setRange(0.01, TYPED_RANGE[1]); editor.setValue(value); editor.setSuffix(suffix)
            editor.setAccessibleName(center.t(title))
            grid.addWidget(QLabel(center.t(title)), row, 0); grid.addWidget(editor, row, 1)
        root.addLayout(grid)
        self.status = QLabel(); self.status.setWordWrap(True)
        self.status.setProperty('_vaporlock_i18n_skip', True); root.addWidget(self.status)
        self.start = QPushButton(center.t('Start')); self.start.clicked.connect(self.begin); root.addWidget(self.start)
        self.finished.connect(self.stop)

    def begin(self):
        number = self.identity + 1 if self.identity else int(time.time())
        if not self.center.engine.session_running or not self.center.engine.apply_live_setting('kbm_calibration', number):
            self.status.setText(self.center.t('Start a Control session in Mouse and keyboard mode first.'))
            return
        self.identity, self.step = number, 0
        self.status.setText(self.center.t(STEPS[1]))

    def stop(self):
        if self.identity and 0 < self.step < 9: self.center.engine.apply_live_setting('kbm_calibration', 0)
        self.identity = self.step = 0

    def refresh(self, result):
        if not self.identity or type(result) is not dict or result.get('id') != self.identity or result.get('step') == self.step:
            return
        self.step = result['step']
        if self.step > 1: QApplication.beep()
        if self.step != 9:
            self.status.setText(self.center.t(STEPS.get(self.step, STEPS[10])))
            return
        settings = self.center.settings
        try:
            values = calibrated(result, self.distance.value() / 2.54 * self.dpi.value(),
                                settings.kbm_sensitivity_x, settings.kbm_sensitivity_y)
        except ValueError as error:
            self.status.setText(self.center.t(str(error)))
            return
        for field, value in values.items(): self.center.change(field, value)
        if any(getattr(settings, field) != value for field, value in values.items()):
            self.status.setText(self.center.t('Unlock tuning to change settings.'))
            return
        self.status.setText(self.center.t('Calibration is applied. Save the profile to keep it. Press your conversion key in the game and try it.'))


class KeyboardMousePanel(QWidget):
    def __init__(self, center):
        super().__init__()
        self.center = center
        self.setObjectName('keyboardMousePanel')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel(); self.status.setObjectName('detail'); self.status.setWordWrap(True)
        self.status.setProperty('_vaporlock_i18n_skip', True)
        layout.addWidget(self.status)
        self.editors = {}
        self.toggle = key_combo(center, TOGGLE_KEYS, center.settings.kbm_toggle_key, 'Conversion on/off key')
        self.toggle.currentIndexChanged.connect(lambda index: self.commit('kbm_toggle_key', self.toggle.itemData(index)))
        self.editors['kbm_toggle_key'] = self.toggle
        center.setting(layout, 'Conversion on/off key',
                       'Conversion starts paused. Press this key in the destination app to switch it on or off.', self.toggle)
        self.bindings = QPushButton('Edit key assignments')
        self.bindings.clicked.connect(lambda: edit_bindings(center))
        center.setting(layout, 'Controller key assignments',
                       'Choose the key or mouse button for each controller input. The mouse itself moves the output stick.', self.bindings)
        self.calibration = None
        self.calibrate = QPushButton('Calibrate for a game')
        self.calibrate.clicked.connect(self.open_calibration)
        center.setting(layout, 'Match this game to your mouse',
                       'Measures how the game turns the camera, then sets the dead zone, curve and sensitivity so it follows your mouse.', self.calibrate)
        for field, (_low, _high, default, title, detail) in NUMBERS.items():
            percent = 100 if field == 'kbm_deadzone' else 1
            editor = QDoubleSpinBox()
            editor.setObjectName(field)
            editor.setDecimals(0 if type(default) is int or percent == 100 else 2)
            editor.setRange(*TYPED_RANGE)
            editor.setSingleStep(1 if editor.decimals() == 0 else .05)
            editor.setSuffix(' ms' if field.endswith('_ms') else ' %' if percent == 100 else '')
            editor.setKeyboardTracking(False)
            editor.setMinimumWidth(120)
            editor.setAccessibleName(center.t(title))
            editor.setValue(getattr(center.settings, field) * percent)
            editor.valueChanged.connect(lambda value, field=field, percent=percent, integer=type(default) is int:
                                        self.commit(field, int(value) if integer else value / percent))
            self.editors[field] = editor
            center.setting(layout, title, detail, editor)
        for field, (_default, title, detail) in SWITCHES.items():
            editor = QCheckBox()
            editor.setObjectName(field)
            editor.setAccessibleName(center.t(title))
            editor.setChecked(getattr(center.settings, field))
            editor.toggled.connect(lambda value, field=field: self.commit(field, value))
            self.editors[field] = editor
            center.setting(layout, title, detail, editor)
        self.refresh()

    def open_calibration(self):
        if self.calibration is None: self.calibration = CalibrationDialog(self.center)
        self.calibration.show(); self.calibration.raise_()

    def commit(self, field, value):
        try:
            self.center.change(field, value)
        except ValueError as error:
            self.refresh()
            self.status.setText(self.center.t(str(error)))
            return
        self.refresh()

    def refresh(self, status=None):
        """Show accepted values, including after a rejected or locked edit."""
        settings = self.center.settings
        for field, editor in self.editors.items():
            value = getattr(settings, field)
            previous = editor.blockSignals(True)
            try:
                if isinstance(editor, QComboBox): editor.setCurrentIndex(editor.findData(value))
                elif isinstance(editor, QCheckBox): editor.setChecked(value)
                else: editor.setValue(value * (100 if field == 'kbm_deadzone' else 1))
            finally:
                editor.blockSignals(previous)
        if self.calibration is not None and status is not None:
            self.calibration.refresh(status.get('keyboard_mouse_calibration'))
        self.setVisible(settings.virtual_controller_mode == 'keyboard-mouse')
        if status is None:
            text = 'Conversion starts paused. Press {key} in the destination app to switch it on or off.'
        elif status.get('keyboard_mouse_converting'):
            text = 'Mouse and keyboard conversion is on. Press {key} to pause it.'
        elif status.get('keyboard_mouse_enabled'):
            text = 'Mouse and keyboard conversion is waiting for the destination app.'
        else:
            text = 'Mouse and keyboard conversion is paused. Press {key} in the destination app to turn it on.'
        self.status.setText(self.center.t(text).format(key=self.center.t(KEY_TITLES[settings.kbm_toggle_key])))
