"""Native cards and preflight controls for the Control Desk."""

from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from frame_rate import MAX_FRAME_RATE, SOURCE_CAPTURE_RATE
from mission_layout import ActionFlow, ActionRow, MetricGrid, TaskCard, TaskColumns, TaskDetails
from session_diagnostics import capture_label

SOURCE_CHOICES = (
    ("Desktop display", "desktop"), ("Selected window", "window"),
    ("Capture card or camera", "device"), ("Video file", "file"),
)


def label(text, name, *, dynamic=False, wrap=False):
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if dynamic:
        widget.setProperty("_vaporlock_i18n_skip", True)
    return widget


def card(title):
    widget = TaskCard(title)
    widget.body.setContentsMargins(15, 15, 15, 15)
    widget.body.setSpacing(9)
    return widget


def columns(proportions):
    widget = TaskColumns(proportions=proportions)
    widget.layout().setSpacing(12)
    return widget


def field(layout, title, editor):
    caption = label(title, "deskFieldLabel", wrap=True)
    control = editor if editor.focusPolicy() != Qt.FocusPolicy.NoFocus else editor.focusProxy()
    if control is not None:
        control.setAccessibleName(title)
        caption.setBuddy(control)
    else:
        editor.setAccessibleName(title)
    layout.addWidget(caption)
    layout.addWidget(editor)


def link(text, callback):
    button = QPushButton(text)
    button.setObjectName("deskLink")
    button.clicked.connect(callback)
    return button


def set_tone(widget, value):
    if widget.property("tone") != value:
        widget.setProperty("tone", value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class DeskGrid(QWidget):
    """Reflow two-column controls into one column in a narrow workspace."""

    def __init__(self, split_at=460):
        super().__init__()
        self._split_at = split_at
        self._items = []
        self._columns = 0
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)

    def add(self, widget):
        self._items.append(widget)
        self._arrange()

    def remove(self, widget):
        self._items.remove(widget)
        self.layout().removeWidget(widget)
        self._columns = 0
        self._arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def event(self, event):
        result = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest and hasattr(self, '_items'):
            self._arrange()
        return result

    def minimumSizeHint(self):
        minimum = super().minimumSizeHint()
        minimum.setWidth(max((widget.minimumSizeHint().expandedTo(widget.minimumSize()).width()
                              for widget in self._items), default=0))
        return minimum

    def _arrange(self):
        grid = self.layout()
        widths = [item.minimumSizeHint().expandedTo(item.minimumSize()).width() for item in self._items]
        needed = max(widths[::2], default=0) + max(widths[1::2], default=0) + grid.spacing()
        columns = 2 if self.width() >= max(self._split_at, needed) else 1
        if self._columns == columns and grid.count() == len(self._items):
            return
        self._columns = columns
        for widget in self._items:
            grid.removeWidget(widget)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, int(self._columns == 2))
        for index, widget in enumerate(self._items):
            grid.addWidget(widget, index // self._columns, index % self._columns)


def choice_buttons(combo, choices, *, tiled=False):
    """Present the existing combo's values as an exclusive visible choice."""
    holder = DeskGrid(split_at=355) if tiled else QWidget()
    if not tiled:
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
    group = QButtonGroup(holder)
    for key, caption, detail in choices:
        index = combo.findData(key)
        button = QPushButton(caption + ("\n" + detail if tiled else ""))
        button.setObjectName("deskDevice" if tiled else "deskSegment")
        button.setToolTip(detail or caption)
        button.setCheckable(True)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        group.addButton(button, index)
        if tiled:
            holder.add(button)
        else:
            row.addWidget(button)
    group.idClicked.connect(combo.setCurrentIndex)

    def select(index):
        button = group.button(index)
        if button is not None:
            button.setChecked(True)

    combo.currentIndexChanged.connect(select)
    select(combo.currentIndex())
    combo.setParent(holder)
    combo.hide()
    return holder


class Overview:
    def __init__(self, center, layout):
        self.center = center
        self.metrics = {}
        boxes = []
        for key, title in (("state", "SESSION"), ("detection", "DETECTION TIME"),
                           ("capture", "CAPTURE RATE"), ("model", "SELECTED MODEL")):
            box = QFrame()
            box.setObjectName("monitoringMetric")
            box.setMinimumHeight(80)
            body = QVBoxLayout(box)
            body.setContentsMargins(13, 12, 13, 12)
            body.setSpacing(3)
            body.addWidget(label(title, "deskEyebrow"))
            body.addStretch(1)
            value = label("—", "deskStatusValue" if key == "model" else "deskMetricValue", dynamic=True)
            hint = label("", "deskMetricHint", dynamic=True)
            for widget in (value, hint):
                widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                body.addWidget(widget)
            self.metrics[key] = value, hint
            boxes.append(box)
        self._metrics_grid = MetricGrid(boxes)
        layout.addWidget(self._metrics_grid)
        area = columns((56, 44))
        layout.addWidget(area)
        self._area = area
        self._compact_summary = DeskGrid(split_at=610)
        self._compact_summary.hide()
        area.left_layout.addWidget(self._compact_summary)
        self._checks_card = self._build_checks(area.left_layout)
        self._setup_card = self._build_setup(area.left_layout)
        self._build_preview(area.right_layout)
        self._status_card = self._build_status(area.right_layout)
        self._session_card = self._build_session(area.right_layout)
        area.left_layout.addStretch(1)
        area.right_layout.addStretch(1)
        self._mode = None
        self._tabs = QButtonGroup(center)
        heading = layout.itemAt(0).widget().layout()
        self._tag = heading.itemAt(heading.count() - 1).widget()
        for index, caption in enumerate(("Session", "Checks", "Setup")):
            button = QPushButton(caption)
            button.setObjectName("settings208Action")
            button.setCheckable(True)
            button.setChecked(index == 0)
            self._tabs.addButton(button, index)
            heading.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
            button.hide()
        self._tabs.idClicked.connect(lambda _index: self.reflow())

    def reflow(self):
        compact = bool(self.center.property("deskCompactOverview"))
        # Shorter windows cannot fit both stacks of cards. Reuse the original
        # editors on explicit pages so a resize never discards a draft.
        portrait = self.center.height() > self.center.width()
        short = (self.center.height() < 1400 if portrait else
                 self.center.height() < 950 or self.center.width() < 1450)
        tab = self._tabs.checkedId() if short else -1
        mode = (compact, tab)
        if mode == self._mode:
            return
        self._mode = mode
        left, right = self._area.left_layout, self._area.right_layout
        for button in self._tabs.buttons():
            button.setVisible(short)
        self._tag.setVisible(not short)
        for widget in tuple(self._compact_summary._items):
            self._compact_summary.remove(widget)
        self._compact_summary.hide()
        self._metrics_grid.setVisible(tab in (-1, 0))
        self._setup_card.setVisible(tab in (-1, 2))
        self._checks_card.setVisible(tab in (-1, 1))
        self._status_card.setVisible(tab in (-1, 1))
        self._session_card.setVisible(tab in (-1, 0))
        self._area.right.setVisible(tab != 2)
        self.center._overview_preview_card.setVisible(tab in (-1, 0) and
            getattr(getattr(self.center, '_settings208_pages', None), 'preview_enabled', True))
        if short:
            left.insertWidget(1, self._checks_card)
            left.insertWidget(2, self._session_card)
            right.insertWidget(1, self._status_card)
        elif compact:
            self._compact_summary.add(self._checks_card)
            self._compact_summary.add(self._status_card)
            self._compact_summary.show()
            left.insertWidget(left.count() - 1, self._session_card)
        else:
            left.insertWidget(1, self._checks_card)
            right.insertWidget(1, self._status_card)
            right.insertWidget(2, self._session_card)

    def _build_checks(self, layout):
        group = card("Quick checks")
        layout.addWidget(group)
        self.configured = label("", "deskTag", dynamic=True)
        group.body.itemAt(0).layout().addWidget(self.configured)
        self.checks = {}
        for key, title, route in (
            ("model", "Model selected", "model"), ("capture", "Screen source selected", "capture"),
            ("output", "Output device selected", "output"),
        ):
            row = QFrame()
            row.setObjectName("deskCheckRow")
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 4, 0, 4)
            indicator = label("", "deskCheckStatus", dynamic=True)
            indicator.setFixedSize(22, 22)
            indicator.setAlignment(Qt.AlignmentFlag.AlignCenter)
            line.addWidget(indicator)
            copy = QVBoxLayout()
            copy.setSpacing(2)
            copy.addWidget(label(title, "deskCheckTitle"))
            readout = label("", "deskMetricHint", dynamic=True, wrap=True)
            copy.addWidget(readout)
            line.addLayout(copy, 1)
            button = link("Review →", lambda _checked=False, page=route: self.center.show_page(page))
            button.setAccessibleName(f"Review {title.lower()}")
            line.addWidget(button)
            group.body.addWidget(row)
            self.checks[key] = (indicator, readout)
        return group

    def _build_setup(self, layout):
        center = self.center
        group = card("Capture & model")
        layout.addWidget(group)
        group.body.itemAt(0).layout().addWidget(link("Full capture settings →", lambda: center.show_page("capture")))
        settings = DeskGrid(split_at=440)
        group.body.addWidget(settings)
        source_panel, model_panel = QWidget(), QWidget()
        source, model = QVBoxLayout(source_panel), QVBoxLayout(model_panel)
        for section in (source, model):
            section.setContentsMargins(0, 0, 0, 0)
            section.setSpacing(5)

        self.source = QComboBox()
        for title, value in SOURCE_CHOICES:
            self.source.addItem(title, value)
        self.source.currentIndexChanged.connect(self._set_source)
        source_editor = center._tuning_lock.wrap(self.source)
        source_editor.setFocusProxy(self.source)
        field(source, "Capture source", source_editor)
        self.region = QPushButton()
        self.region.setObjectName("deskSelectButton")
        self.region.clicked.connect(self._open_area)
        region_editor = center._tuning_lock.wrap(self.region)
        region_editor.setFocusProxy(self.region)
        field(source, "Screen area watched", region_editor)
        rates = DeskGrid(split_at=270)
        source.addWidget(rates)
        self.rates = {}
        for key, title, minimum in (("capture_fps", "Max capture rate", SOURCE_CAPTURE_RATE),
                                    ("inference_fps", "Max detection rate", 1)):
            editor = QSpinBox()
            editor.setObjectName("deskRateEditor")
            editor.setProperty("settings208FlexibleNumeric", True)
            editor.setRange(minimum, MAX_FRAME_RATE)
            editor.setSuffix(" fps")
            editor.setKeyboardTracking(False)
            editor.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            if key == "capture_fps":
                editor.setSpecialValueText(center.t("Source rate"))
            editor.valueChanged.connect(lambda value, name=key: center.change(name, value))
            cell = QWidget()
            cell_layout = QVBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.setSpacing(5)
            wrapper = center._tuning_lock.wrap(editor)
            wrapper.setFocusProxy(editor)
            field(cell_layout, title, wrapper)
            rates.add(cell)
            self.rates[key] = editor
        source.addStretch(1)

        self.provider = QComboBox()
        self.provider.currentIndexChanged.connect(
            lambda index: center.change("provider", self.provider.itemData(index)))
        provider_editor = center._tuning_lock.wrap(self.provider)
        provider_editor.setFocusProxy(self.provider)
        field(model, "Detection engine", provider_editor)
        file_row = QWidget()
        file_line = QHBoxLayout(file_row)
        file_line.setContentsMargins(0, 0, 0, 0)
        file_line.setSpacing(6)
        self.model_file = QLineEdit()
        self.model_file.setReadOnly(True)
        self.model_file.setPlaceholderText("Choose a model")
        file_line.addWidget(self.model_file, 1)
        browse = QPushButton("Browse")
        browse.clicked.connect(center.browse_model)
        file_line.addWidget(center._tuning_lock.wrap(browse))
        file_row.setFocusProxy(self.model_file)
        field(model, "Model file", file_row)

        self.native_pixels = self._toggle(
            model, "Require 1:1 model input", "Use matching native pixels without resizing.",
            "require_native_pixels")
        graph = center.cuda_graph_control("CUDA Graph replay")
        self._toggle(model, "CUDA Graph replay", "Use replay with supported CUDA models.",
                     "cuda_graph_replay", graph)
        settings.add(source_panel)
        settings.add(model_panel)

        extra = TaskDetails("Capture privacy & extra options")
        group.body.addWidget(extra)
        from capture_privacy import open_editor
        extra.body.addWidget(link("Manage hidden screen areas →", lambda: open_editor(center)),
                             alignment=Qt.AlignmentFlag.AlignLeft)
        extra.body.addWidget(link("Source and performance settings →", lambda: center.show_page("capture")),
                             alignment=Qt.AlignmentFlag.AlignLeft)
        return group

    def _toggle(self, layout, title, hint, key, control=None):
        row = QFrame()
        row.setObjectName("deskCheckRow")
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 5, 0, 5)
        copy = QVBoxLayout()
        copy.setSpacing(2)
        copy.addWidget(label(title, "deskFieldLabel", wrap=True))
        copy.addWidget(label(hint, "deskMetricHint", wrap=True))
        line.addLayout(copy, 1)
        if control is None:
            control = QCheckBox()
            control.toggled.connect(lambda on: self.center.change(key, on))
        control.setProperty("missionSwitch", True)
        control.setProperty("deskIconSwitch", True)
        control.setAccessibleName(title)
        line.addWidget(self.center._tuning_lock.wrap(control))
        layout.addWidget(row)
        return control

    def _build_preview(self, layout):
        group = card("Aim preview")
        self.center._overview_preview_card = group
        self.center._overview_preview_heading = group.body.itemAt(0).layout().itemAt(0).widget()
        layout.addWidget(group)
        self.preview_button = QPushButton()
        self.preview_button.setCheckable(True)
        self.preview_button.toggled.connect(lambda enabled: self.center.change("preview_enabled", enabled))
        group.body.itemAt(0).layout().addWidget(self.center._tuning_lock.wrap(self.preview_button))
        self.center._overview_preview_slot = group.body

    def _build_status(self, layout):
        group = card("Aim key & output status")
        layout.addWidget(group)
        self.status = {}
        group.body.addLayout(self.status_row())
        group.body.addWidget(link("Open diagnostics →", lambda: self.center.show_page("diagnostics")),
                             alignment=Qt.AlignmentFlag.AlignLeft)
        return group

    def status_row(self, labels=None):
        values = QHBoxLayout()
        for key, title in (("aim", "AIM KEY"), ("output", "OUTPUT"), ("target", "TARGET")):
            column = QVBoxLayout()
            column.setSpacing(6)
            column.addWidget(label(title, "deskEyebrow"))
            value = label("", "deskStatusValue", dynamic=True, wrap=True)
            (self.status if labels is None else labels)[key] = value
            column.addWidget(value)
            values.addLayout(column, 1)
        return values

    def _build_session(self, layout):
        center = self.center
        group = card("Session mode")
        layout.addWidget(group)
        actions = ActionRow()
        flow = ActionFlow(actions)
        self.session_mode = QComboBox()
        for title, key in (("Control", "control"), ("Observe only", "observe")):
            self.session_mode.addItem(title, key)
        self.session_mode.setAccessibleName("Session mode")
        self.session_mode.currentIndexChanged.connect(self._set_session_mode)
        flow.addWidget(center._tuning_lock.wrap(self.session_mode))
        flow.addWidget(link("Setup & calibration", center.open_setup_and_calibration))
        center.testing_suite_button = QPushButton("Open Proving Grounds")
        center.testing_suite_button.clicked.connect(center.open_testing_suite)
        flow.addWidget(center._tuning_lock.wrap(center.testing_suite_button))
        group.body.addWidget(actions)
        return group

    def _open_area(self):
        if self.center.settings.capture_source == "desktop":
            from visual_geometry_ui import open_region_editor
            open_region_editor(self.center)
        else:
            self.center.show_page("capture")

    def _set_source(self, index):
        value = self.source.itemData(index)
        if value is not None:
            self.center.change("capture_source", value)
            self.refresh()
            if value != "desktop" and self.center.settings.capture_source == value:
                self.center.show_page("capture")

    def _set_session_mode(self, index):
        owner = self.center.session_mode_choice
        owner.setCurrentIndex(owner.findData(self.session_mode.itemData(index)))
        self.refresh()

    def sync_providers(self, other):
        with QSignalBlocker(self.provider):
            self.provider.clear()
            for index in range(other.count()):
                value = other.itemData(index)
                self.provider.addItem("Automatic" if value == "auto" else other.itemText(index), value)
            self.provider.setCurrentIndex(self.provider.findData(self.center.settings.provider))

    def refresh(self):
        center = self.center
        config = center.settings
        mode = center.t("Observe only" if center.session_mode == "observe" else "Control")
        source_name = center.t(next(title for title, key in SOURCE_CHOICES if key == config.capture_source))
        capture = center.t("Full native frame") if config.capture_source != "desktop" and config.video_full_frame else (
            f"{config.region_width} × {config.region_height}")
        path = Path(config.model_path) if config.model_path else None
        model, model_hint = self.metrics["model"]
        model.setText(path.stem if path else center.t("Test signal"))
        model.setToolTip(config.model_path)
        model_hint.setText(path.suffix.upper().lstrip(".") if path else center.t("Choose a local model"))
        engine = center.engine.provider_label(center.engine.active_provider if center.engine.session_running else config.provider)
        self.metrics["detection"][1].setText(engine)
        self.metrics["state"][1].setText(center.t("Capture running" if center.engine.session_running else "Capture stopped"))
        rate = config.capture_fps
        self.metrics["capture"][1].setText(center.t("Source rate") if rate == SOURCE_CAPTURE_RATE else f"{rate} fps {center.t('cap')}")
        transport = getattr(center, "output_transport_combo", None)
        index = transport.findData(config.output_transport) if transport is not None else -1
        device = transport.itemText(index) if index >= 0 else config.output_transport
        self.output_device = device
        for key, value in (("engine", engine), ("mode", mode), ("output", device)):
            center.desk_sidebar_values[key].setText(value)

        source_ready = config.region_width > 0 and config.region_height > 0
        if config.capture_source == "window":
            source_ready = bool(getattr(center, "capture_input", None) and center.capture_input.window.currentData())
        elif config.capture_source == "device":
            source_ready = bool(config.video_device)
        elif config.capture_source == "file":
            source_ready = bool(config.video_file and Path(config.video_file).is_file())
        output_on = config.movement_enabled or config.event_action_enabled or config.motion_compensation_enabled
        checks = (
            ("model", center._desk_model_available, center.readiness.text()),
            ("capture", source_ready, f"{source_name} · {capture}" if source_ready else center.t("Select a capture source")),
            ("output", index >= 0 and (output_on or center.session_mode == "observe"),
             mode if center.session_mode == "observe" else device if output_on else center.t("Output off")),
        )
        count = sum(bool(ready) for _key, ready, _detail in checks)
        self.configured.setText(center.tf("{count} / 3 configured", count=count))
        set_tone(self.configured, "mint" if count == 3 else "amber")
        for key, ready, detail in checks:
            mark, readout = self.checks[key]
            mark.setText("✓" if ready else "!")
            set_tone(mark, "mint" if ready else "amber")
            readout.setText(detail)
        self.model_file.setText(path.name if path else "")
        self.region.setText(f"{center.t('Centered crop')} · {capture}" if config.capture_source == "desktop"
                            and (config.region_x, config.region_y) == (0, 0) else capture)
        self.preview_button.setText(center.t("Preview on" if config.preview_enabled else "Preview off"))
        self.preview_button.setVisible(getattr(center, '_settings208_pages', None) is None)
        for editor, value in (
            (self.source, self.source.findData(config.capture_source)),
            (self.provider, self.provider.findData(config.provider)),
            (self.session_mode, self.session_mode.findData(center.session_mode)),
        ):
            with QSignalBlocker(editor):
                editor.setCurrentIndex(value)
        for editor, value in ((self.native_pixels, config.require_native_pixels), (self.preview_button, config.preview_enabled)):
            with QSignalBlocker(editor):
                editor.setChecked(value)
        idle = not center.engine.active and not center.xbox_compatible_bridge.preparing
        for control in (self.source, self.region, self.session_mode):
            control.setEnabled(idle)
        for key, editor in center._desk_crop_fields.items():
            with QSignalBlocker(editor):
                editor.setValue(getattr(config, key))
        preview_control = center._desk_preview_enabled
        if preview_control is not None:
            with QSignalBlocker(preview_control):
                preview_control.setChecked(config.preview_enabled)
                preview_control.setText(center.t("On" if config.preview_enabled else "Off"))
        native_control = center._desk_native_pixels
        if native_control is not None and native_control.isChecked() != config.require_native_pixels:
            native_control.setChecked(config.require_native_pixels)
        for key, editor in self.rates.items():
            value = getattr(config, key)
            with QSignalBlocker(editor):
                editor.setValue(value)
            if editor.isVisible():
                from control_fit import fit_numeric
                fit_numeric(editor)
            capture_rate = getattr(center, "_desk_capture_rates", {}).get(key)
            if capture_rate is not None and capture_rate.spin.value() != value:
                capture_rate.set_value(value)

    def update_live(self, data, metrics):
        center = self.center
        for key, value, unit in (("capture", metrics["capture"], "fps"),
                                 ("detection", metrics["inference_ms"], "ms")):
            set_text(self.metrics[key][0], f"{value:.1f} {unit}" if value is not None else "—")
        aim = ("Unavailable" if data.get("input_available") is False else
               "Held" if data.get("activation_input_down") is True else
               "Waiting" if center.engine.active and "activation_input_down" not in data else "Released")
        output = ("Observe only" if data.get("observe_only") is True else
                  "Active" if data.get("output_active") is True else
                  "Panic key" if data.get("output_reason") == "quick-release-held" else
                  "Error" if data.get("movement_error") else "Idle" if center.engine.active else "Stopped")
        track = data.get("selected_track")
        target = f"#{track}" if type(track) is int and track > 0 else center.t("None")
        rows = (("aim", "Aim key", center.t(aim), "mint" if aim == "Held" else ""),
                ("output", "Output", center.t(output), "mint" if output == "Active" else "amber" if output in {"Panic key", "Error"} else ""),
                ("target", "Target", target, "cyan" if track else ""))
        pipeline = center._desk_pipeline_status
        if pipeline:
            set_text(pipeline["capture"], self.metrics["capture"][0].text() if metrics["capture"] is not None
                     else center.localized_engine_state(center._last_engine_state))
            source = capture_label("capture_source", data.get("capture_source"))
            backend = capture_label("capture_backend", data.get("capture_backend"))
            if source is None and data.get("capture_backend") == "none":
                backend = None
            capture = " · ".join(center.t(caption) for caption in (source, backend) if caption)
            set_text(pipeline["capture_source"], capture or "—")
            set_text(pipeline["detection"], self.metrics["detection"][0].text() if metrics["inference_ms"] is not None
                     else center.t("Idle"))
            set_text(pipeline["output"], self.output_device)
        diagnostics = getattr(center, "_desk_diagnostics_status", {})
        for pill, (key, caption, value, tone) in zip(center.desk_status_pills, rows):
            set_text(self.status[key], value)
            if key in diagnostics:
                set_text(diagnostics[key], value)
            set_text(pill, f"{center.t(caption).upper()} · {value.lower()}")
            set_tone(pill, tone)


def set_text(label, text):
    if label.text() != text:
        label.setText(text)
