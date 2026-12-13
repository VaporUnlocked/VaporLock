"""Read-only projection of existing native edit authority for reference views.

The controls still call their native validators/mutation handlers. This helper
supplies disabled-state explanations and rechecks authority after a dialog; it
never starts/stops jobs, changes settings, displays a dialog or emits notices.
"""
from __future__ import annotations

from batch4_guard import editable
from batch6_settings import FIELDS as BATCH6_FIELDS
from batch7_settings import FIELDS as BATCH7_FIELDS
from cloud_recipe import MODEL_FIELDS as RECIPE_MODEL_FIELDS
from crosshair_reference import FIELDS as CROSSHAIR_FIELDS
from video_input_ui import VIDEO_FIELDS


STOPPED_FIELDS = frozenset((*BATCH6_FIELDS, *BATCH7_FIELDS, *CROSSHAIR_FIELDS,
    'dataset_annotation_replace', 'dataset_annotation_delete_unannotated',
    'exclusion_zones', 'capture_privacy_masks'))
RESUME_FIELDS = frozenset(('cloud_epochs', 'cloud_batch', 'cloud_patience',
                         'cloud_recipe_preset', 'cloud_recipe_overrides'))


def _message(center, text):
    translate = getattr(center, 't', None)
    return translate(text) if translate is not None else text


def _action(center, field):
    if field == 'profile_name':
        return 'setProfileName'
    value = getattr(center.settings, field, None)
    return 'setNumericSetting' if type(value) in (int, float) else 'setDiscreteSetting'


def edit_reason(center, field):
    """Return a user-facing native edit restriction, or None when editable."""
    if type(field) is not str or not field:
        return _message(center, 'This setting is unavailable.')
    if field != 'ui_language' and not field.startswith('recipe.') and not hasattr(center.settings, field):
        return _message(center, 'This setting is unavailable.')
    if getattr(center, '_tuning_locked', False):
        return _message(center, 'Unlock tuning to change settings.')
    if getattr(center, '_native_closing', False) or getattr(center, '_profile_transition_pending', False):
        return _message(center, 'Finish the current workspace transition first.')
    owner = getattr(center, '_live_owner', None)
    if owner is not None and getattr(owner, '_transition', None) is not None:
        return _message(center, 'Finish the current workspace transition first.')
    action = _action(center, field)
    if not editable(center, action):
        return _message(center, 'This edit is unavailable in the current workspace state.')
    if field == 'virtual_controller_identity':
        return _message(center, 'The Xbox One controller identity is managed by VaporLock.')

    if field.startswith('cloud_') or field.startswith('recipe.'):
        suite = getattr(center, '_cloud_suite', None)
        if suite is not None:
            reason = suite.reason()
            if reason:
                return str(reason)
            job = getattr(suite, 'job', None)
            if job is not None and getattr(job, 'done', True) is False:
                return _message(center, 'Finish or cancel the active .cloud operation first.')
        mode = getattr(center.settings, 'cloud_mode', 'fresh')
        if mode == 'resume' and (field in RESUME_FIELDS or field.startswith('recipe.')):
            return _message(center, 'Resume inherits the verified checkpoint recipe.')
        if field == 'cloud_initial_model' and mode != 'initialize':
            return _message(center, 'Choose Initialize from .cloud to select an initial model.')
        if field == 'cloud_checkpoint' and mode != 'resume':
            return _message(center, 'Choose Resume .cloudtrain to select a checkpoint.')
        if mode == 'initialize':
            if field.startswith('recipe.') and field[7:] in RECIPE_MODEL_FIELDS:
                return _message(center, 'Model dimensions are inherited from the initial .cloud file.')
            if field == 'cloud_recipe_overrides':
                return _message(center, 'Model dimensions are inherited. Edit the remaining values in .cloud tuning.')

    if field in VIDEO_FIELDS and (getattr(center.engine, 'active', False)
            or getattr(center, '_policy_start_pending', False)
            or getattr(center, '_pending_controller_start', None) is not None):
        return _message(center, 'Stop capture before changing the video source.')
    if field in STOPPED_FIELDS and not editable(center, action, stopped=True):
        return _message(center, 'Stop capture and finish or cancel background operations before changing this setting.')

    if field in ('confidence', 'use_model_confidence'):
        control = getattr(center, '_manual_confidence_editor' if field == 'confidence'
                          else 'model_confidence_choice', None)
        if control is not None and not control.isEnabled():
            return control.toolTip() or _message(center,
                'The selected model controls detection confidence.' if field == 'confidence' else
                'Choose a compatible model with saved confidence first.')
    return None
