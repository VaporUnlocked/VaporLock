"""Verify selected annotation model bytes while the preview or inference reads them."""
from contextlib import contextmanager, ExitStack
from hashlib import sha256
import json

from annotation_output import held_directory, plain
from dataset_paths import display_path
from dataset_transaction import HeldFile


@contextmanager
def held_annotation_model_hashes(paths, *, check_cancel=lambda: None):
    """Pin ensemble graphs and external weights for the whole job, checking the identity of each selected model."""
    from pipeline_tools import model_identity

    hashes = []
    directories = set()
    files = {}
    with ExitStack() as guards:
        def guard_file(path):
            path = plain(path)
            if path not in files:
                if path.parent not in directories:
                    guards.enter_context(held_directory(path.parent))
                    directories.add(path.parent)
                files[path] = guards.enter_context(HeldFile(path, read_only=True))
            return files[path]

        def cancelled():
            check_cancel()
            return False

        for path in paths:
            check_cancel()
            path = plain(path)
            if not path.is_file() or path.suffix.lower() != '.onnx':
                raise ValueError(f'The annotation model is not an existing .onnx file: {path.name}')
            held = guard_file(path)
            if len(paths) == 1:
                # Existing single-model previews bind the graph file itself.
                info = held.info()
                if ((info.size_high << 32) | info.size_low) > 1024**3:
                    raise ValueError('Annotation model exceeds the supported byte limit.')
                digest = sha256()
                for block in held.blocks():
                    check_cancel()
                    digest.update(block)
                value = digest.hexdigest()
            else:
                # Dependencies are discovered from ONNX tensor references and
                # held before they are hashed or opened by ONNX Runtime.
                _, _, value, weights = model_identity(display_path(path), cancelled=cancelled,
                    max_bytes=1024**3, seconds=float('inf'), guard_dependency=guard_file)
                if weights:
                    identity = json.dumps(['onnx-external-v1', value, weights], separators=(',', ':')).encode()
                    value = sha256(identity).hexdigest()
            if value in hashes:
                raise ValueError(f'{path.name} has already been selected. Choose each model only once.')
            hashes.append(value)
        yield hashes

