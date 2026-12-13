"""Complete, paginated .cloud recipe editor using the trainer's verified schema."""
from __future__ import annotations

from copy import deepcopy
import math

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QSpinBox, QToolButton, QVBoxLayout, QWidget)

from cloud_recipe import MODEL_FIELDS, load_recipe, resolve_recipe, save_recipe, schema
from mission_layout import ActionFlow, ActionRow
from settings_208_style import ReferenceSlider, reference_font
from settings_208_geometry import effective_scale


class _Label(QLabel):
    """Elide visually; keep complete native text, tooltip and accessible name."""
    def __init__(self, text='', parent=None):
        super().__init__(text, parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setTextFormat(Qt.TextFormat.PlainText)

    def minimumSizeHint(self):
        return QSize(0, self.fontMetrics().height()+2)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        painter.setFont(self.font())
        painter.drawText(self.contentsRect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                                      max(0, self.contentsRect().width())))


class _Choice(QComboBox):
    """The native value model with a paginated choice surface instead of a popup."""
    def __init__(self, owner, field):
        super().__init__()
        self.owner, self.field = owner, field
        self.setMinimumContentsLength(3)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)

    def showPopup(self):
        self.owner.open_choices(self.field)


class RecipePanel(QWidget):
    """Edit the entire schema as a guarded draft, without any scroll container."""
    def __init__(self, center, parent=None):
        super().__init__(parent)
        self.center, self.suite = center, center._cloud_suite
        self.t = center.t
        self.specs = schema()
        self.controls, self.rows, self.sliders = {}, {}, {}
        self._loading = self._applying = False
        self._baseline = self._baseline_raw = None
        self._dirty = self._conflict = False
        self._error = ''
        self._page_index = 0
        self._pages = []
        self._choice_field = None
        self._choice_page = 0
        self._choice_buttons = []
        self._headings = []
        self._layout_key = None
        self.setObjectName('settings208RecipePanel')
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        header = QFrame()
        header.setObjectName('settings208Card')
        commands = QVBoxLayout(header)
        commands.setContentsMargins(10, 6, 10, 6)
        commands.setSpacing(4)
        outer.addWidget(header)
        self.toolbar = ActionRow()
        self.toolbar_layout = ActionFlow(self.toolbar)
        self.toolbar_layout.setContentsMargins(0, 0, 0, 0)
        self.toolbar_layout.setSpacing(4)
        self.preset = _Choice(self, '__preset__')
        self.preset.addItem(self.t('S2 Player'), 'player')
        self.preset.addItem(self.t('S1 Legacy'), 'legacy')
        self.preset.setAccessibleName(self.t('Training preset'))
        self.preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.toolbar_layout.addWidget(self.preset)
        self.import_button = self._button('Import', self.import_recipe, self.toolbar_layout)
        self.export_button = self._button('Export', self.export_recipe, self.toolbar_layout, exempt=True)
        self.reset_button = self._button('Reset preset', self.reset_preset, self.toolbar_layout)
        self.apply_button = self._button('Apply recipe', self.apply_recipe, self.toolbar_layout)
        self.apply_button.setObjectName('settings208Save')
        commands.addWidget(self.toolbar)
        self.message = _Label()
        self.message.setObjectName('settings208Help')
        self.message.setAccessibleName(self.t('Recipe status'))
        self.message.setMinimumWidth(0)
        commands.addWidget(self.message)
        self.body = QWidget()
        self.body.setMinimumSize(0, 0)
        self.body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.body.installEventFilter(self)
        self.columns_layout = QHBoxLayout(self.body)
        self.columns_layout.setContentsMargins(0, 0, 0, 0)
        self.columns_layout.setSpacing(10)
        self.cards, self.column_layouts = [], []
        for _ in range(2):
            card = QFrame()
            card.setObjectName('settings208Card')
            card.setMinimumSize(0, 0)
            column = QVBoxLayout(card)
            column.setContentsMargins(10, 6, 10, 6)
            column.setSpacing(0)
            self.columns_layout.addWidget(card, 1)
            self.cards.append(card)
            self.column_layouts.append(column)
        outer.addWidget(self.body, 1)
        self.navigation = ActionRow()
        navigation = ActionFlow(self.navigation)
        navigation.setContentsMargins(0, 0, 0, 0)
        navigation.setSpacing(4)
        self.back_button = self._button('Back to recipe', self.close_choices, navigation, exempt=True)
        self.back_button.hide()
        self.previous_button = self._button('Previous', lambda: self.set_page(self.page_index-1), navigation, exempt=True)
        self.page_label = _Label()
        self.page_label.setObjectName('settings208Status')
        self.page_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        navigation.addWidget(self.page_label)
        self.next_button = self._button('Next', lambda: self.set_page(self.page_index+1), navigation, exempt=True)
        self.reload_button = self._button('Reload', self.reload_current, navigation, exempt=True)
        self.reload_button.setToolTip(self.t('Reload current settings'))
        footer = QFrame()
        footer.setObjectName('settings208Card')
        footer_row = QHBoxLayout(footer)
        footer_row.setContentsMargins(5, 3, 5, 3)
        footer_row.addWidget(self.navigation)
        outer.addWidget(footer)
        # Unvisited recipe pages have no window stylesheet to resolve. The
        # pool owns the editors until their first visit and never opens.
        self._unvisited = QWidget()
        self._unvisited.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.destroyed.connect(self._unvisited.deleteLater)
        self._reflow_timer = QTimer(self)
        self._reflow_timer.setSingleShot(True)
        self._reflow_timer.timeout.connect(self._repage)
        for setting in self.specs.SETTINGS:
            self._make_row(setting)
        self.preset.currentIndexChanged.connect(self.reset_preset)
        self._reload_source()
        self.refresh()

    def _button(self, text, callback, layout, exempt=False):
        button = QToolButton()
        button.setText(self.t(text))
        button.setObjectName('settings208Action')
        button.setMinimumWidth(0)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setProperty('tuningLockExempt', exempt)
        button.clicked.connect(lambda _checked=False: callback())
        layout.addWidget(button)
        return button

    def _make_row(self, setting):
        # Editors stay with a card for their lifetime unless their column
        # actually changes. Reparenting resets focus and repolishes descendants.
        row = QFrame(self._unvisited)
        row.hide()
        row.setObjectName('settings208FieldRow')
        row.setProperty('guideField', 'recipe.'+setting.name)
        row.setToolTip(self.t(setting.help))
        row.setMinimumWidth(0)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(6)
        label = _Label(self.t(setting.label))
        label.setObjectName('settings208FieldLabel')
        label.setToolTip(self.t(setting.label) + '\n' + self.t(setting.help))
        label.setAccessibleName(self.t(setting.label))
        label_share = 75 if setting.kind == 'bool' else 51 if setting.kind in ('int', 'float') else 44
        layout.addWidget(label, label_share)
        field = setting.name
        if field == 'allow_no_validation':
            control = _Label(self.t('Validation required'))
            control.setObjectName('settings208Help')
            control.setToolTip(self.t('Cloud Studio requires a reviewed validation split.'))
        elif field in ('device', 'seed'):
            control = QLineEdit()
            control.textChanged.connect(self._draft_changed)
        elif setting.kind == 'bool':
            control = QCheckBox()
            control.setProperty('missionSwitch', True)
            control.toggled.connect(self._draft_changed)
        elif setting.kind == 'choice':
            control = _Choice(self, field)
            for item in setting.choices:
                text, value = item if isinstance(item, tuple) else (str(item), item)
                control.addItem(self.t(text), value)
            control.currentIndexChanged.connect(self._draft_changed)
        else:
            control = QSpinBox() if setting.kind == 'int' else QDoubleSpinBox()
            if isinstance(control, QDoubleSpinBox):
                control.setDecimals(setting.decimals)
            control.setRange(setting.minimum, setting.maximum)
            control.setSingleStep(setting.step)
            control.setKeyboardTracking(False)
            control.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            control.setAlignment(Qt.AlignmentFlag.AlignRight)
            control.setProperty('settings208CompactNumeric', True)
            if field == 'batch_size':
                control.setSpecialValueText(self.t('Automatic'))
            control.valueChanged.connect(self._draft_changed)
            control.lineEdit().textEdited.connect(self._draft_changed)
        control.setProperty('guideField', 'recipe.'+field)
        control.setProperty('settings208Proxy', True)
        control.setToolTip(self.t(setting.help))
        control.setAccessibleName(self.t(setting.label))
        control.setMinimumWidth(0)
        editor = control
        if setting.kind in ('int', 'float') and field not in ('seed',):
            editor = QWidget()
            value_layout = QHBoxLayout(editor)
            value_layout.setContentsMargins(0, 0, 0, 0)
            value_layout.setSpacing(4)
            slider = ReferenceSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 1000)
            slider.setMinimumWidth(20)
            slider.setAccessibleName(self.t('Adjust '+setting.label))
            slider.setToolTip(self.t(setting.help))
            slider.valueChanged.connect(lambda value, spec=setting: self._slider_changed(spec, value))
            self.sliders[field] = slider
            value_layout.addWidget(slider, 1)
            value_layout.addWidget(control)
            control.valueChanged.connect(lambda _value, name=field: self._sync_slider(name))
        layout.addWidget(editor, 100 - label_share)
        self.controls[field], self.rows[field] = control, row

    def _source(self):
        settings = self.center.settings
        return deepcopy({
            'preset': settings.cloud_recipe_preset, 'overrides': self.suite.draft_overrides(),
            'mode': settings.cloud_mode, 'initial': settings.cloud_initial_model,
            'checkpoint': settings.cloud_checkpoint, 'profile': str(getattr(self.center, '_active_profile_path', None)),
            'profile_name': settings.profile_name,
        })

    def _raw(self):
        result = {}
        for name, control in self.controls.items():
            if name == 'allow_no_validation': result[name] = False
            elif isinstance(control, QCheckBox): result[name] = control.isChecked()
            elif isinstance(control, QComboBox): result[name] = control.currentData()
            else: result[name] = control.text()
        return self.preset.currentData(), result

    def values(self):
        result = {}
        for name, control in self.controls.items():
            if name == 'allow_no_validation': result[name] = False
            elif isinstance(control, QCheckBox): result[name] = control.isChecked()
            elif isinstance(control, QComboBox): result[name] = control.currentData()
            elif isinstance(control, QLineEdit):
                result[name] = int(control.text().strip()) if name == 'seed' else control.text().strip()
            else:
                if not control.hasAcceptableInput():
                    raise ValueError(self.t('Enter a valid value for ')+self.specs.SETTING_BY_NAME[name].label)
                control.interpretText()
                result[name] = control.value()
        preset = self.preset.currentData()
        return preset, resolve_recipe(preset, result)

    def _load(self, preset, values, *, preserve_model=False):
        values = resolve_recipe(preset, values)
        if preserve_model and self.center.settings.cloud_mode == 'initialize':
            existing = resolve_recipe(self._baseline['preset'], self._baseline['overrides'])
            values.update({name: existing[name] for name in MODEL_FIELDS})
        self._loading = True
        try:
            self.preset.setCurrentIndex(self.preset.findData(preset))
            for name, control in self.controls.items():
                if name == 'allow_no_validation': continue
                value = values[name]
                if isinstance(control, QCheckBox): control.setChecked(value)
                elif isinstance(control, QComboBox): control.setCurrentIndex(control.findData(value))
                elif isinstance(control, QLineEdit): control.setText(str(value))
                else: control.setValue(value)
                self._sync_slider(name)
        finally:
            self._loading = False

    def _reload_source(self):
        source = self._source()
        self._load(source['preset'], resolve_recipe(source['preset'], source['overrides']))
        self._baseline, self._baseline_raw = source, self._raw()
        self._dirty = self._conflict = False
        self._error = ''

    def reload_current(self):
        self._reload_source()
        self.refresh()

    def _draft_changed(self, *_args):
        if self._loading or self._applying: return
        self._dirty = self._raw() != self._baseline_raw
        self._error = ''
        self.refresh()

    def _slider_changed(self, setting, position):
        if self._loading: return
        value = setting.minimum + (setting.maximum-setting.minimum)*position/1000.
        self.controls[setting.name].setValue(round(value) if setting.kind == 'int' else value)

    def _sync_slider(self, name):
        slider = self.sliders.get(name)
        if slider is None: return
        setting = self.specs.SETTING_BY_NAME[name]
        value = self.controls[name].value()
        was = slider.blockSignals(True)
        slider.setValue(round(1000*(value-setting.minimum)/max(1e-30, setting.maximum-setting.minimum)))
        slider.blockSignals(was)

    def _reason(self):
        reason = self.suite.reason()
        if reason: return reason
        if self.center.settings.cloud_mode == 'resume':
            return self.t('Resume inherits the checkpoint recipe. Use Check project / checkpoint to inspect it.')
        return ''

    def refresh(self):
        if self._loading or self._applying: return
        if self._baseline_raw is not None:
            self._dirty = self._raw() != self._baseline_raw
        current = self._source()
        if current != self._baseline:
            if not self._dirty: self._reload_source()
            else: self._conflict = True
        else:
            self._conflict = False
        reason = self._reason()
        editing = not reason and not self._conflict
        initialized = self.center.settings.cloud_mode == 'initialize'
        s2 = self.controls['architecture'].currentData() == 'cloudvision_s2_v1'
        for name, control in self.controls.items():
            available = True
            if name in MODEL_FIELDS:
                available = not initialized and (name not in ('vertices', 'roi_size') if s2 else name != 'mask_size')
            if name in ('mask_bce_weight', 'mask_dice_weight', 'mask_boundary_weight',
                        'background_rois_per_image', 'negative_mask_weight', 'mask_target_samples'):
                available = initialized or s2
            if name == 'contour_edge_weight': available = initialized or not s2
            control.setEnabled(editing and available)
            if name in self.sliders: self.sliders[name].setEnabled(control.isEnabled())
        for button in (self.preset, self.import_button, self.reset_button): button.setEnabled(editing)
        if self._choice_field is not None:
            choice = self.preset if self._choice_field == '__preset__' else self.controls[self._choice_field]
            for button in self._choice_buttons:
                button.setEnabled(choice.isEnabled())
        self.apply_button.setEnabled(editing and self._dirty)
        self.reload_button.setEnabled(self._dirty or self._conflict)
        if self._conflict:
            text = self.t('Training settings changed elsewhere. Reload current settings before applying this draft.')
        elif reason or self._error:
            text = reason or self._error
        elif self._dirty:
            text = self.t('Unsaved recipe draft. Apply recipe to save it.')
        else:
            text = self.t('Recipe is current. Validation is required.')
        self.message.setText(text)
        self.message.setToolTip(text)
        self._queue_repage()

    def apply_recipe(self):
        self.refresh()
        if self._conflict or self._reason(): return False
        try:
            preset, values = self.values()
            if not self._dirty: return True
            if self.center.settings.cloud_mode == 'initialize':
                inherited = resolve_recipe(self._baseline['preset'], self._baseline['overrides'])
                if any(values[name] != inherited[name] for name in MODEL_FIELDS):
                    raise ValueError(self.t('Model dimensions are inherited from the initial .cloud file.'))
            self._applying = True
            self.suite.apply_recipe(preset, values)
            current = self._source()
            resolved = resolve_recipe(current['preset'], current['overrides'])
            if current['preset'] != preset or resolved != values:
                raise ValueError(self.t('The recipe could not be fully applied. Reload current settings.'))
            self._reload_source()
            self._error = self.t('Training recipe updated.')
            return True
        except (ValueError, TypeError, OverflowError, OSError) as error:
            self._error = str(error)
            return False
        finally:
            self._applying = False
            self.refresh()

    def reset_preset(self, *_args):
        if self._loading: return
        if self._reason() or self._conflict:
            self.refresh()
            return
        try:
            preset = self.preset.currentData()
            self._load(preset, resolve_recipe(preset, {}), preserve_model=True)
            self._draft_changed()
        except (ValueError, TypeError, OverflowError) as error:
            self._error = str(error); self.refresh()

    def import_recipe(self, path=None):
        self.refresh()
        if self._reason() or self._conflict: return False
        if path is None:
            path, _filter = QFileDialog.getOpenFileName(self, self.t('Import .cloud training recipe'), '', 'JSON (*.json)')
        if not path: return False
        try:
            self._load(*load_recipe(path), preserve_model=True)
            self._draft_changed()
            return True
        except (ValueError, TypeError, OverflowError, OSError) as error:
            self._error = str(error); self.refresh(); return False

    def export_recipe(self, path=None):
        if path is None:
            path, _filter = QFileDialog.getSaveFileName(self, self.t('Export .cloud training recipe'), 'cloud-recipe.json', 'JSON (*.json)')
        if not path: return False
        try:
            save_recipe(path, *self.values())
            return True
        except (ValueError, TypeError, OverflowError, OSError) as error:
            self._error = str(error); self.refresh(); return False

    @property
    def page_index(self):
        return self._choice_page if self._choice_field is not None else self._page_index

    @property
    def page_count(self):
        if self._choice_field is not None:
            control = self.preset if self._choice_field == '__preset__' else self.controls[self._choice_field]
            return max(1, math.ceil(control.count()/max(1, self._capacity)))
        return max(1, len(self._pages))

    def set_page(self, index):
        if self._choice_field is not None: self._choice_page = max(0, min(self.page_count-1, index))
        else: self._page_index = max(0, min(self.page_count-1, index))
        self._render_page()

    def open_choices(self, field):
        control = self.preset if field == '__preset__' else self.controls[field]
        if not control.isEnabled(): return
        pages = getattr(self.center, '_settings208_pages', None)
        if pages is not None and self.isAncestorOf(control) and self.window() is self.center:
            title = self.t('Training preset') if field == '__preset__' else self.t(self.specs.SETTING_BY_NAME[field].label)
            pages.show_combo_choices(control, title)
            return
        self._choice_field, self._choice_page = field, 0
        self._render_page()

    def close_choices(self):
        self._choice_field = None
        self._render_page()

    def _queue_repage(self):
        if not self._reflow_timer.isActive(): self._reflow_timer.start(0)

    def _repage(self):
        scale = effective_scale(self.center)
        key = (self.body.width(), self.body.height(), scale)
        if key == self._layout_key: return
        rescale = self._layout_key is None or self._layout_key[2] != scale
        self._layout_key = key
        self._row_height, self._heading_height = round(28*scale), round(22*scale)
        self.page_label.setFixedHeight(self.next_button.sizeHint().height())
        self._column_count = 2 if self.body.width() >= round(740*scale) else 1
        available = max(self._row_height+self._heading_height, self.body.height()-14)
        self._capacity = max(1, int(available/self._row_height))*self._column_count
        if rescale:
            font = reference_font('ui', round(13*scale))
            for row in self.rows.values(): row.setFixedHeight(self._row_height)
            for control in self.controls.values():
                control.setFont(font)
                if isinstance(control, (QSpinBox, QDoubleSpinBox)):
                    control.setMaximumWidth(round(110*scale))
        previous_pages = self._pages
        self._pages = []
        settings, index = self.specs.SETTINGS, 0
        while index < len(settings):
            columns = []
            for _column in range(self._column_count):
                entries, used, group = [], 0, None
                while index < len(settings):
                    setting = settings[index]
                    cost = self._row_height+(self._heading_height if setting.group != group else 0)
                    if entries and used+cost > available: break
                    if setting.group != group:
                        entries.append(('group', setting.group)); group = setting.group
                    entries.append(('field', setting.name)); used += cost; index += 1
                columns.append(entries)
            self._pages.append(columns)
        self._page_index = min(self._page_index, len(self._pages)-1)
        if self._choice_field is not None:
            self._choice_page = min(self._choice_page, self.page_count-1)
        elif not rescale and previous_pages == self._pages:
            return
        self._render_page()

    def _clear_columns(self, keep):
        for layout in self.column_layouts:
            while layout.count():
                item = layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    if widget not in keep: widget.hide()
                    if widget in self._headings or widget in self._choice_buttons:
                        widget.deleteLater()
        self._headings.clear(); self._choice_buttons.clear()

    def _render_page(self):
        if not self._pages: return
        keep = {self.rows[value] for entries in self._pages[self._page_index]
                for kind, value in entries if kind == 'field'} if self._choice_field is None else set()
        self._clear_columns(keep)
        self.back_button.setVisible(self._choice_field is not None)
        for index, card in enumerate(self.cards): card.setVisible(index < self._column_count)
        if self._choice_field is not None:
            control = self.preset if self._choice_field == '__preset__' else self.controls[self._choice_field]
            start = self._choice_page*self._capacity
            per_column = max(1, self._capacity//self._column_count)
            for offset in range(min(self._capacity, control.count()-start)):
                choice = start+offset
                button = QPushButton(control.itemText(choice))
                button.setObjectName('settings208RecipeChoice')
                button.setMinimumWidth(0)
                # The ordinary workspace button has a 33px minimum. These
                # are real 28px paginated choice cells, including at 2x text.
                button.setStyleSheet('QPushButton { min-height:0; padding:0 6px; }')
                button.setCheckable(True); button.setChecked(control.currentIndex() == choice)
                button.setEnabled(control.isEnabled())
                button.setFixedHeight(self._row_height)
                button.setToolTip(control.itemText(choice))
                button.clicked.connect(lambda _checked=False, value=choice: self._select_choice(value))
                self.column_layouts[min(offset//per_column, self._column_count-1)].addWidget(button)
                self._choice_buttons.append(button)
            title = self.t('Training preset') if self._choice_field == '__preset__' else self.specs.SETTING_BY_NAME[self._choice_field].label
        else:
            for column, entries in enumerate(self._pages[self._page_index]):
                for kind, value in entries:
                    if kind == 'group':
                        widget = _Label(self.t(value)); widget.setObjectName('settings208CardTitle')
                        widget.setFixedHeight(self._heading_height); self._headings.append(widget)
                    else: widget = self.rows[value]
                    self.column_layouts[column].addWidget(widget)
                    if widget.isHidden(): widget.show()
            title = self.t('Recipe')
        for index in range(self._column_count): self.column_layouts[index].addStretch(1)
        self.page_label.setText(f'{title} · {self.page_index+1} / {self.page_count}')
        self.page_label.setToolTip(self.page_label.text())
        # Flow layouts measure their items instead of distributing surplus
        # width. An Ignored label contributes zero width and loses the only
        # visible page count, even though Previous/Next remain functional.
        self.page_label.setMinimumWidth(self.page_label.fontMetrics().horizontalAdvance(self.page_label.text())+2)
        self.page_label.updateGeometry()
        self.previous_button.setEnabled(self.page_index > 0)
        self.next_button.setEnabled(self.page_index+1 < self.page_count)

    def _select_choice(self, index):
        control = self.preset if self._choice_field == '__preset__' else self.controls[self._choice_field]
        if not control.isEnabled(): return
        control.setCurrentIndex(index)
        self.close_choices()

    def eventFilter(self, watched, event):
        if watched is self.body and event.type() == QEvent.Type.Resize: self._queue_repage()
        return False

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh(); self._queue_repage()
