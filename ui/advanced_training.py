"""Typed controls for the local box trainer's image augmentation."""
from dataclasses import asdict
import json

from training_security import AUGMENTATION_BOUNDS, load_extra_arguments


GROUPS = (
    ('Geometry', (
        ('fliplr', 'Horizontal flip probability', .5),
        ('flipud', 'Vertical flip probability', .25),
        ('translate', 'Maximum translation fraction', .1),
        ('scale', 'Maximum scale variation', .15),
    )),
    ('Color', (
        ('hsv_h', 'Maximum hue variation', .02),
        ('hsv_s', 'Maximum saturation variation', .2),
        ('hsv_v', 'Maximum brightness variation', .2),
    )),
)


def open_editor(center):
    from vapor_lock_gui import appearance_palette
    if getattr(center, '_tuning_locked', False):
        return
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QCheckBox,
        QDoubleSpinBox, QScrollArea, QWidget, QDialogButtonBox, QGroupBox)
    owner = center.settings; stamp = asdict(owner)
    epoch = getattr(center, '_tuning_epoch', 0)
    profile = getattr(center, '_active_profile_path', None)
    generation = getattr(center, '_start_intent_generation', 0)
    try:
        values = load_extra_arguments(owner.training_extra_arguments)
    except ValueError:
        center.log('WARN', center.t('Advanced training settings are invalid. Load a valid profile before editing.'))
        return
    dialog = QDialog(center); dialog.setObjectName('advancedTrainingDialog')
    dialog.setWindowTitle(center.t('Advanced training settings')); dialog.resize(740, 600)
    colors = appearance_palette(center.ui_appearance, True)
    dialog.setStyleSheet(f'QDialog#advancedTrainingDialog {{background:{colors["carbon"]};color:{colors["ice"]};}}')
    layout = QVBoxLayout(dialog)
    hint = QLabel(center.t('Check an option to apply it to training images. Validation images keep their original appearance. Changes apply to the next run.'))
    hint.setWordWrap(True); layout.addWidget(hint)
    area = QScrollArea(); area.setWidgetResizable(True); area.setFrameShape(QScrollArea.Shape.NoFrame)
    body = QWidget(); content = QVBoxLayout(body); area.setWidget(body); layout.addWidget(area)
    controls = {}; edited = set()
    for title, fields in GROUPS:
        group = QGroupBox(center.t(title)); rows = QVBoxLayout(group); content.addWidget(group)
        for key, label, suggested in fields:
            row = QHBoxLayout(); rows.addLayout(row)
            override = QCheckBox(center.t(label)); override.setObjectName('override_'+key)
            override.setToolTip(center.t('Unchecked: keep this image property unchanged.'))
            override.setChecked(key in values); row.addWidget(override, 1)
            value = QDoubleSpinBox()
            value.setDecimals(6)
            value.setRange(*AUGMENTATION_BOUNDS[key])
            value.setSingleStep(.01)
            value.setKeyboardTracking(False)
            value.setValue(values.get(key, suggested))
            value.valueChanged.connect(lambda _number, name=key: edited.add(name))
            value.lineEdit().textEdited.connect(lambda _text, name=key: edited.add(name))
            if key in values and value.value() != values[key]:
                value.setToolTip(center.tf('Saved exact value: {value}. Editing replaces it with the displayed precision.', value=repr(values[key])))
            value.setObjectName('value_'+key); value.setAccessibleName(center.t(label))
            value.setEnabled(override.isChecked()); override.toggled.connect(value.setEnabled)
            row.addWidget(value); controls[key] = override, value
            mode = QLabel(center.t('Enabled' if override.isChecked() else 'Off'))
            mode.setObjectName('trainingOverrideMode')
            mode.setWordWrap(True); mode.setFixedWidth(160)
            row.addWidget(mode)
            override.toggled.connect(lambda checked, indicator=mode: indicator.setText(center.t('Enabled' if checked else 'Off')))
    content.addStretch(1)
    status = QLabel(); status.setWordWrap(True); status.setTextFormat(Qt.TextFormat.PlainText); layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
    layout.addWidget(buttons); apply = buttons.button(QDialogButtonBox.StandardButton.Apply)
    def commit():
        current = (not getattr(center, '_tuning_locked', False) and not getattr(center, '_native_closing', False)
            and not getattr(center, '_profile_transition_pending', False)
            and owner is center.settings and stamp == asdict(center.settings)
            and profile == getattr(center, '_active_profile_path', None)
            and epoch == getattr(center, '_tuning_epoch', 0)
            and generation == getattr(center, '_start_intent_generation', 0))
        if not current:
            status.setText(center.t('Settings changed. Close and reopen advanced training settings.')); apply.setEnabled(False); return
        for _, control in controls.values():
            control.interpretText()
        result = {key: control.value()
            for key, (override, control) in controls.items() if override.isChecked()}
        # Preserve valid historical precision when an editor was not changed.
        for key in result:
            if key in values and key not in edited:
                result[key] = values[key]
        raw = json.dumps(result, separators=(',', ':'), sort_keys=True)
        load_extra_arguments(raw)
        center.change('training_extra_arguments', raw)
        dialog.accept()
    apply.clicked.connect(commit); buttons.rejected.connect(dialog.reject)
    dialog.exec()
