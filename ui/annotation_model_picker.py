"""ONNX annotation model selections shared by local datasets and Platform previews."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from annotation_selection import annotation_run_summary, model_paths, validate_additional_models


class AnnotationModels(QWidget):
    def __init__(self, center, prefix):
        super().__init__()
        self.center = center
        self.prefix = prefix
        self.primary_field = prefix + '_annotation_model'
        self.extra_field = prefix + '_annotation_additional_models'
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.primary = QComboBox()
        self.primary.setAccessibleName(center.t('Primary annotation model'))
        self.primary.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        layout.addWidget(self.primary)
        self.populate(center.discovered_local_models())
        self.primary.currentIndexChanged.connect(self.select_primary)
        select = QPushButton(center.t('Choose additional models…'))
        select.clicked.connect(self.choose)
        layout.addWidget(select)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.refresh_summary()

    def populate(self, models):
        from vapor_lock_gui import ROOT, resolve_product_path
        selected = getattr(self.center.settings, self.primary_field)
        selected_path = resolve_product_path(selected) if selected else None
        self._library = tuple(models)
        paths = dict.fromkeys(path for path in self._library if path.suffix.lower() == '.onnx')
        if selected_path:
            paths[selected_path] = None
        self.primary.blockSignals(True)
        self.primary.clear()
        self.primary.addItem(self.center.t('Use current detection model'), '')
        for path in paths:
            label = path.relative_to(ROOT / 'models') if path.is_relative_to(ROOT / 'models') else path
            self.primary.addItem(str(label), str(path))
        self.primary.setCurrentIndex(self.primary.findData(str(selected_path) if selected_path else ''))
        self.primary.addItem(self.center.t('Browse for model…'), None)
        self.primary.blockSignals(False)

    def select_primary(self, index):
        if index < 0:
            return
        path = self.primary.itemData(index)
        if path is None:
            from vapor_lock_gui import ROOT
            path, _filter = QFileDialog.getOpenFileName(self, self.center.t('Choose annotation model'),
                                                        str(ROOT / 'models'), 'ONNX (*.onnx)')
            if not path:
                self.populate(self._library)
                return
        self.center.change(self.primary_field, path)
        self.populate(self._library)

    def refresh_summary(self):
        paths = model_paths(self.center.settings, self.prefix)
        summary = annotation_run_summary(self.center, self.prefix, len(paths))
        self.summary.setText('\n'.join(filter(None, (', '.join(path.name for path in paths), summary))))

    def choose(self):
        from vapor_lock_gui import ROOT, resolve_product_path
        center = self.center
        settings = center.settings
        current = getattr(settings, self.primary_field) or settings.model_path
        primary = resolve_product_path(current) if current else None
        selected = [resolve_product_path(path) for path in getattr(settings, self.extra_field)]
        dialog = QDialog(self)
        dialog.setWindowTitle(center.t('Choose additional annotation models'))
        dialog.resize(520, 380)
        layout = QVBoxLayout(dialog)
        choices = QListWidget()
        choices.setAccessibleName(center.t('Additional annotation models'))
        layout.addWidget(choices)
        items = {}

        def add(path, checked=False):
            if path == primary or path.suffix.lower() != '.onnx':
                return
            if path not in items:
                label = path.relative_to(ROOT / 'models') if path.is_relative_to(ROOT / 'models') else path
                item = QListWidgetItem(str(label), choices)
                item.setToolTip(str(path))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                items[path] = item
            if checked:
                items[path].setCheckState(Qt.CheckState.Checked)

        for path in selected:
            add(path, True)
        for path in center.discovered_local_models():
            add(path)
        browse = QPushButton(center.t('Add ONNX files…'))
        def add_files():
            paths, _filter = QFileDialog.getOpenFileNames(dialog, center.t('Add ONNX files'),
                                                          str(ROOT / 'models'), 'ONNX (*.onnx)')
            for path in paths:
                add(resolve_product_path(path), True)
        browse.clicked.connect(add_files)
        layout.addWidget(browse)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted and center.settings is settings:
            paths = [str(path) for path, item in items.items() if item.checkState() == Qt.CheckState.Checked]
            try:
                validate_additional_models(paths)
            except ValueError as error:
                QMessageBox.information(center, center.t('Annotation models'), str(error))
                return
            center.change(self.extra_field, paths)
