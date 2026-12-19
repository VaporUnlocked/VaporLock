"""Controls for mouse and keyboard conversion on the Aim & Output page."""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QGridLayout,
                               QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from keyboard_mouse_settings import (CONTROLS, DEFAULT_BINDINGS, KEY_TITLES, KEYS, NUMBERS, SWITCHES, TOGGLE_KEYS,
                                     format_bindings, parse_bindings)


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
        for field, (low, high, default, title, detail) in NUMBERS.items():
            percent = 100 if field == 'kbm_deadzone' else 1
            editor = QDoubleSpinBox()
            editor.setObjectName(field)
            editor.setDecimals(0 if type(default) is int or percent == 100 else 2)
            editor.setRange(low * percent, high * percent)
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
            editor.blockSignals(True)
            if isinstance(editor, QComboBox): editor.setCurrentIndex(editor.findData(value))
            elif isinstance(editor, QCheckBox): editor.setChecked(value)
            else: editor.setValue(value * (100 if field == 'kbm_deadzone' else 1))
            editor.blockSignals(False)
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
