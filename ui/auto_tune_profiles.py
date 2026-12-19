"""Save verified tuning separately and keep a small, local undo record."""
from dataclasses import replace
import json
from pathlib import Path
import re
from uuid import uuid4

from auto_tune_fields import field_report
from profile_library import ProfileLibrary, checked_path, read_bounded, unique_json


def _bytes(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')


def _receipt(root, path):
    path = ProfileLibrary(root).profile(path)
    return checked_path(root, '.auto-tune', path.name)


def has_restore(root, path):
    if path is None:
        return False
    try:
        return _receipt(root, path).is_file()
    except (ValueError, OSError):
        return False


def save_copy(root, settings, changes, original_path, serialize, validate, guard):
    rows = field_report(settings, changes)
    changed = [r['field'] for r in rows if r['status'] == 'tuned']
    if not changed:
        raise ValueError('The profile already uses these values.')
    root = Path(root).absolute()
    root.mkdir(parents=True, exist_ok=True)
    library = ProfileLibrary(root)
    # The prefix keeps Windows device names out of the filename.
    label = re.sub(r'[^\w .()-]', '', settings.profile_name).strip(' .')[:45] or 'Profile'
    title = f'{label} - Auto-Tuned'
    path = library.profile(root / f'Auto-Tune {label} {uuid4().hex[:12]}.json')
    candidate = replace(settings, profile_name=title, **changes)
    payload = _bytes(serialize(candidate))
    if serialize(validate(payload)) != serialize(candidate):
        raise ValueError('The profile loader did not preserve the calibrated settings.')
    previous = {name: getattr(settings, name) for name in changed}
    current = {name: getattr(candidate, name) for name in changed}
    original = Path(original_path).absolute() if original_path else None
    receipt = dict(version=1, before=previous, after=current, name=settings.profile_name,
                   source=original.name if original and original.parent == root else None)
    checked_path(root, '.auto-tune').mkdir(exist_ok=True)
    record = _receipt(root, path)
    if record.exists() or path.exists():
        raise FileExistsError('That profile name is already in use. Try saving again.')
    library.atomic(record, _bytes(receipt), guard)
    try:
        library.atomic(path, payload, lambda: guard() and not path.exists())
    except BaseException:
        record.unlink(missing_ok=True)
        raise
    return path


def restored_profile(root, path, settings, serialize, validate):
    """Undo only the calibrated values. Preserve unrelated edits and the tuned file."""
    record = unique_json(read_bounded(_receipt(root, path), 65536))
    if not isinstance(record, dict) or record.get('version') != 1:
        raise ValueError('The original settings record is unavailable.')
    before, after = record.get('before'), record.get('after')
    if not isinstance(before, dict) or not isinstance(after, dict) or not before or before.keys() != after.keys():
        raise ValueError('Invalid original settings record.')
    if any(getattr(settings, name, None) != value for name, value in after.items()):
        raise ValueError('A calibrated setting has since been edited. Use Compare profiles to review it.')
    field_report(settings, before)
    label = record.get('name')
    if not isinstance(label, str) or not label.strip():
        raise ValueError('Missing original profile name.')
    restored = replace(settings, **before, profile_name=label)
    restored = validate(_bytes(serialize(restored)))
    source = None
    if record.get('source'):
        original = checked_path(root, record['source'])
        if original.suffix.lower() == '.json' and original.is_file():
            if serialize(validate(read_bounded(original, 1048576))) == serialize(restored):
                source = original
    return restored, source
