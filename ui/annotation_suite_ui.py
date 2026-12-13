"""Native controls and effects previews for local annotation."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QTextOption
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QLabel, QMessageBox, QPushButton, QSizePolicy, QScrollArea, QTextEdit, QVBoxLayout, QWidget)

from annotation_variations import EFFECTS, VariationOptions
from annotation_selection import model_arguments, model_paths
from vlui_native_injection import native_injection


def _boolean(center, layout, prefix, suffix, title, detail):
    field = prefix + '_effects_' + suffix
    control = QCheckBox(title)
    control.setChecked(getattr(center.settings, field))
    control.toggled.connect(lambda value: center.change(field, value))
    center._discrete_registry.register('discrete.'+field+'.1',field,control)
    center.setting(layout,title,detail,center.feature_control(control))
    return control


def add_effects_controls(center, layout, prefix):
    center.section(layout,'Random image effects')
    explanation=QLabel(center.t('Image effects replace existing pixels after annotation. Accepted labels and image dimensions stay unchanged.'))
    explanation.setWordWrap(True);layout.addWidget(explanation)
    enabled=_boolean(center,layout,prefix,'enabled','Enable random image effects',
        'Apply effects after annotation. Existing images are overwritten by default; label coordinates do not change.')
    extra=_boolean(center,layout,prefix,'extra_copies','Create extra copies',
        'Off by default. Enable to create additional images instead of replacing the existing image.')
    count=center.range(prefix+'_effects_copies',1,10,0)
    center.setting(layout,'Additional copies per image','Used only when Create extra copies is enabled.',center.feature_control(count))
    def update_count(*_args):count.setEnabled(enabled.isChecked() and extra.isChecked())
    enabled.toggled.connect(update_count);extra.toggled.connect(update_count);update_count()
    center._annotation_effect_counts=getattr(center,'_annotation_effect_counts',{})
    center._annotation_effect_counts[prefix]=count
    strength=QComboBox()
    for title,value in (('Mild','mild'),('Medium','medium'),('Strong','strong')):
        strength.addItem(title,value)
    strength.setCurrentIndex(max(0,strength.findData(getattr(center.settings,prefix+'_effects_strength'))))
    strength.currentIndexChanged.connect(lambda i:center.change(prefix+'_effects_strength',strength.itemData(i)))
    center._discrete_registry.register('discrete.'+prefix+'_effects_strength.1',prefix+'_effects_strength',strength)
    center.setting(layout,'Effect strength','Randomise the selected effects within this strength.',center.feature_control(strength))
    effects=QWidget(); row=QVBoxLayout(effects);row.setContentsMargins(0,0,0,0)
    for name,title in (('blur','Blur'),('colour','Colour'),('exposure','Brightness / contrast'),('noise','Noise'),('compression','JPEG compression')):
        field=prefix+'_effects_'+name; checkbox=QCheckBox(title)
        checkbox.setChecked(getattr(center.settings,field)); checkbox.toggled.connect(lambda value,field=field:center.change(field,value))
        center._discrete_registry.register('discrete.'+field+'.1',field,checkbox);row.addWidget(checkbox)
    center.setting(layout,'Effects','Choose at least one. No crop, rotation, resize or flip is applied.',center.feature_control(effects))
    from mission_layout import WrappedPath
    center.dataset_effects_target = WrappedPath()
    layout.addWidget(center.dataset_effects_target)
    button = QPushButton('Preview effects')
    button.clicked.connect(lambda: inspect_local(center))
    layout.addWidget(center.feature_control(button))
    refresh_local_target(center)


def effect_options(settings,prefix):
    return VariationOptions(enabled=getattr(settings,prefix+'_effects_enabled'),
        extra_copies=getattr(settings,prefix+'_effects_extra_copies'),
        copies=getattr(settings,prefix+'_effects_copies'),strength=getattr(settings,prefix+'_effects_strength'),
        effects=tuple(name for name in EFFECTS if getattr(settings,prefix+'_effects_'+name)))


def effect_arguments(settings,prefix):
    if not getattr(settings,prefix+'_effects_enabled'):
        return []
    effects=[name for name in EFFECTS if getattr(settings,prefix+'_effects_'+name)]
    if not effects:
        raise ValueError('Choose at least one image effect.')
    result=['--variations-enabled','--variation-strength',getattr(settings,prefix+'_effects_strength'),
            '--variation-effects',','.join(effects),'--variation-copies',str(getattr(settings,prefix+'_effects_copies'))]
    if getattr(settings,prefix+'_effects_extra_copies'):result.append('--extra-copies')
    return result


def refresh_local_target(center):
    if not hasattr(center,'dataset_effects_target'):return
    mode=center.t('Image effects disabled') if not center.settings.dataset_effects_enabled else center.t(
        'Create extra copies' if center.settings.dataset_effects_extra_copies else 'Overwrite existing images')
    center.dataset_effects_target.setText(str(center.dataset_root_for_tools())+'\n'+mode)


def _context(center):
    fields = {key: value for key, value in asdict(center.settings).items()
              if key.startswith('dataset_') or key == 'model_path'}
    fields.update(
        model_identities=_model_identities(center.settings, 'dataset'),
        profile=str(getattr(center, '_active_profile_path', None)),
        owner_generation=getattr(center, '_start_intent_generation', 0),
        closing=bool(getattr(center, '_native_closing', False)),
    )
    return hashlib.sha256(json.dumps(fields,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def _model_identities(settings, prefix):
    identities = []
    for path in model_paths(settings, prefix):
        try:
            info = path.stat()
            identities.append((str(path), info.st_ino, info.st_size, info.st_mtime_ns))
        except OSError:
            identities.append((str(path), None))
    return identities


def _model_hashes(center, prefix):
    from annotation_model_identity import held_annotation_model_hashes
    paths = model_paths(center.settings, prefix)
    model_arguments(paths)
    with held_annotation_model_hashes(paths) as hashes:
        return list(hashes)


class WrappedPreviewPath(QTextEdit):
    """Copyable exact plain path; wrap unbroken components to the viewport."""
    def __init__(self,value):
        super().__init__();self.setReadOnly(True);self.setAcceptRichText(False)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        self.setStyleSheet('background:transparent; border:0; padding:0;')
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.setPlainText(str(value));self._fit()

    def _fit(self,*_args):
        height=max(self.fontMetrics().lineSpacing()+8,int(self.document().size().height()+9))
        if self.height()!=height:self.setFixedHeight(height)


def preview_dialog(center, preview, *, confirm=False):
    """Display local images and saved annotations in a native inspector."""
    dialog = QDialog(center)
    dialog.setWindowTitle(center.t('Representative effects preview'))
    dialog.resize(900,660);layout=QVBoxLayout(dialog)
    scroll=QScrollArea();scroll.setWidgetResizable(True);content=QWidget();body=QVBoxLayout(content)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    def text(value):
        label=QLabel(value);label.setTextFormat(Qt.TextFormat.PlainText);label.setWordWrap(True)
        label.setMinimumWidth(0);label.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse);body.addWidget(label)
    body.addWidget(WrappedPreviewPath(preview['target']))
    options=preview['options']
    mode=center.t('Image effects disabled') if not options.enabled else center.t('Create extra copies' if options.extra_copies else 'Overwrite existing images')
    text(mode+'\n'+center.tf('Seed: {seed} · Strength: {strength} · Copies per image: {copies}',
        seed=preview['seed'],strength=center.t(options.strength.title()),copies=options.copies if options.enabled and options.extra_copies else 0))
    titles={'blur':'Blur','colour':'Colour','exposure':'Brightness / contrast','noise':'Noise','compression':'JPEG compression'}
    text(center.t('Effects')+': '+', '.join(center.t(titles[name]) for name in options.effects))
    if options.enabled and options.extra_copies:text(center.t('Shows the first extra copy for each sampled image.'))
    text(center.tf('Up to {count} images. Empty or failed annotations receive no effects.', count=preview['sources']))
    if options.enabled and options.extra_copies:
        text(center.tf('Up to {count} additional images (estimate). Only accepted annotations receive copies.',
                       count=preview['copies']))
    text(center.t('Overlays show current saved labels. The next annotation run determines which images receive effects. Counts are estimates.'))
    text(center.t('Classes')+': '+(', '.join(preview['classes']) or center.t('No saved labels available')))
    chooser=QComboBox();chooser.setAccessibleName(center.t('Preview sample'))
    chooser.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    chooser.setMinimumContentsLength(12);chooser.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    for sample in preview['samples']:chooser.addItem(sample['name'])
    body.addWidget(chooser);panels=QWidget();columns=QVBoxLayout(panels);pictures=[]
    # Stack samples vertically; scroll instead of clipping at compact/200% DPI.
    for title in ('Before effects','After effects'):
        columns.addWidget(QLabel(center.t(title)));image=QLabel();image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        columns.addWidget(image);pictures.append(image)
    detail=QLabel();detail.setWordWrap(True);body.addWidget(panels);body.addWidget(detail)
    def show_sample(index):
        if not 0<=index<len(preview['samples']):return
        sample=preview['samples'][index]
        for label,key in zip(pictures,('before','after')):
            pixmap=QPixmap()
            if not pixmap.loadFromData(sample[key],'PNG'):raise ValueError('Invalid preview thumbnail.')
            label.setPixmap(pixmap)
        detail.setText(center.tf('Sample: {width} × {height} · {count} labels',width=sample['dimensions'][0],height=sample['dimensions'][1],count=sample['labelCount']))
    chooser.currentIndexChanged.connect(show_sample);show_sample(chooser.currentIndex())
    if not preview['samples'] or preview['unavailable']:text(center.t('Some preview samples or saved-label overlays are unavailable. Refresh the preview before continuing.'))
    body.addStretch(1);scroll.setWidget(content);layout.addWidget(scroll)
    buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel if confirm else QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    if confirm:
        title = 'Annotate and create copies' if options.extra_copies else 'Annotate and overwrite'
        accept=buttons.addButton(center.t(title),QDialogButtonBox.ButtonRole.AcceptRole)
        accept.setAutoDefault(False);accept.setEnabled(bool(preview['samples']) and not preview['unavailable'])
        accept.clicked.connect(dialog.accept)
        cancel=buttons.button(QDialogButtonBox.StandardButton.Cancel);cancel.setDefault(True);cancel.setFocus()
    layout.addWidget(buttons)
    return dialog


def _idle(center):
    from PySide6.QtCore import QProcess
    process=getattr(center,'_dataset_worker',None)
    return (native_injection() is None and not getattr(center,'_native_closing',False)
        and (process is None or process.state()==QProcess.ProcessState.NotRunning))


def inspect_local(center):
    if not _idle(center):return False
    from annotation_preview import local_preview,source_signature
    try:
        stamp=_context(center);root=center.dataset_root_for_tools()
        preview=local_preview(root,effect_options(center.settings,'dataset'))
        preview['modelSHA256s']=_model_hashes(center, 'dataset')
        preview_dialog(center,preview).exec()
        if (_idle(center) and _context(center)==stamp and source_signature(root)==preview['signature']
                and _model_hashes(center, 'dataset')==preview['modelSHA256s']):
            center._local_effect_preview={**preview,'context':stamp};return True
    except (ValueError,OSError):
        QMessageBox.warning(center,center.t('Random image effects'),center.t('Refresh the preview after changing the dataset or settings.'))
    return False


def confirm_local_effects(center,root):
    if not center.settings.dataset_effects_enabled:return True
    if not _idle(center):return False
    from annotation_preview import local_preview,source_signature
    try:
        stamp=_context(center);preview=getattr(center,'_local_effect_preview',None)
        if not preview or preview['context']!=stamp or source_signature(root)!=preview['signature']:
            preview={**local_preview(root,effect_options(center.settings,'dataset')),'context':stamp}
            preview['modelSHA256s']=_model_hashes(center, 'dataset')
        accepted=preview_dialog(center,preview,confirm=True).exec()==QDialog.DialogCode.Accepted
        if (accepted and _idle(center) and _context(center)==stamp and source_signature(root)==preview['signature']
                and _model_hashes(center, 'dataset')==preview['modelSHA256s']):
            center._local_effect_preview=preview;return True
    except (ValueError,OSError):
        QMessageBox.warning(center,center.t('Random image effects'),center.t('Refresh the preview after changing the dataset or settings.'))
    return False
