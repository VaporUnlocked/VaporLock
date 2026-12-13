"""Closed, hash-pinned ABCurves runtime selection; no user models or recordings."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import stat

COMMIT = 'e197441f8d343d3b4a4069c7cae20764d0953d15'
RECEIPT_SHA256 = '095db70adfa54e3f2b306ee028021761de25998105c9686540579927448c53dd'
FILES = frozenset((
    'LICENSE', 'DATASET_LICENSE.md', 'models/manifest.json',
    'abcurves/__init__.py', 'abcurves/continuous.py', 'abcurves/model_store.py',
    'abcurves/_continuous/__init__.py', 'abcurves/_continuous/backend.py',
    'abcurves/_continuous/kernels.py', 'abcurves/_continuous/planner.py',
    'abcurves/_continuous/rng.py', 'abcurves/_continuous/runtime.py',
    'models/continuous/manifest.json', 'models/continuous/weights.npz',
    'models/continuous/motor.onnx', 'models/continuous/choice.onnx',
    'models/continuous/choice_split.onnx', 'models/continuous/events.onnx',
    'models/continuous/hazard.onnx', 'models/continuous/brake.onnx',
))
MEMBERS = FILES | {'UPSTREAM.json'}
SOURCE_MEMBERS = frozenset('third_party/abcurves/' + name for name in MEMBERS)


def _read(path):
    path = Path(path).absolute()
    for node in (path, *path.parents):
        info = node.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Linked ABCurves asset path rejected')
    if not path.is_file():
        raise ValueError('ABCurves asset is not a regular file')
    return path.read_bytes()


def receipt_assets(raw):
    """Return the closed identities from the unmodified upstream receipt."""
    if hashlib.sha256(raw).hexdigest() != RECEIPT_SHA256:
        raise ValueError('ABCurves pinned upstream receipt differs')
    receipt = json.loads(raw)
    if receipt['commit'] != COMMIT or receipt['license'] != 'MIT':
        raise ValueError('ABCurves upstream identity differs')
    rows = receipt['files']
    if len(rows) != len(FILES) or {row['path'] for row in rows} != FILES:
        raise ValueError('ABCurves runtime selection differs')
    result = {'UPSTREAM.json': {'bytes': len(raw), 'sha256': RECEIPT_SHA256}}
    for row in rows:
        result[row['path']] = {key: row[key] for key in ('bytes', 'sha256')}
    return result


def verified_assets(vendor):
    """Validate the fixed upstream receipt and every selected source/model byte."""
    vendor = Path(vendor)
    result = receipt_assets(_read(vendor / 'UPSTREAM.json'))
    for name, expected in result.items():
        row = {'path': name, **expected}
        data = _read(vendor / row['path'])
        if len(data) != row['bytes'] or hashlib.sha256(data).hexdigest() != row['sha256']:
            raise ValueError('ABCurves asset identity differs: ' + row['path'])
    return result
