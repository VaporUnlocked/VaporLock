"""Content binding and provenance for reviewed YOLO annotations."""

from hashlib import sha256
import json

MANIFEST_NAME = '.vaporlock-review.json'
MAX_MANIFEST_BYTES = 32 * 1024 * 1024


def parse_manifest(data: bytes) -> dict:
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError('Dataset review metadata exceeds the supported size.')
    manifest = json.loads(data.decode('utf-8-sig'))
    if not isinstance(manifest, dict) or any(
        not isinstance(manifest.get(key, {}), dict)
        for key in ('decisions', 'approvals', 'annotation_evidence', 'annotation_observations')
    ):
        raise ValueError('Invalid dataset review metadata.')
    return manifest


def content_approval(image_sha256: str, label_bytes: bytes) -> dict:
    return {'imageSHA256': image_sha256, 'labelSHA256': sha256(label_bytes).hexdigest()}


def approval_label_matches(approval, label_bytes: bytes) -> bool:
    return isinstance(approval, dict) and approval.get('labelSHA256') == sha256(label_bytes).hexdigest()


def approval_matches(approval, image_sha256: str, label_bytes: bytes) -> bool:
    return approval_label_matches(approval, label_bytes) and approval.get('imageSHA256') == image_sha256


def valid_digest(value) -> bool:
    return type(value) is str and len(value) == 64 and all(char in '0123456789abcdef' for char in value)


def effective_runs_per_model(model_count: int, requested: int) -> int:
    if type(model_count) is not int or model_count < 1:
        raise ValueError('Select at least one annotation model.')
    if type(requested) is not int or not 1 <= requested <= 1_000_000:
        raise ValueError('Annotation runs per model must be between 1 and 1,000,000.')
    return max(model_count, requested)


def required_run_votes(model_count: int, runs_per_model: int) -> int:
    """Single-model stability requires all views; larger groups use run quorums."""
    runs = effective_runs_per_model(model_count, runs_per_model)
    total = model_count * runs
    return runs if model_count <= 2 else (3 * total + 4) // 5


def stable_positive(evidence, label_bytes: bytes, rows: int) -> bool:
    if (not rows or not approval_label_matches(evidence, label_bytes) or evidence.get('signals') != []
            or not valid_digest(evidence.get('imageSHA256'))):
        return False
    views, support = evidence.get('views'), evidence.get('support')
    if type(support) is not list or len(support) != rows:
        return False
    if evidence.get('mode') == 'pass-vote':
        models, required, runs = evidence.get('models'), evidence.get('required'), evidence.get('runs')
        return (type(models) is int and models >= 2 and type(runs) is int and models <= runs <= 1_000_000
                and type(required) is int and required == required_run_votes(models, runs)
                and evidence.get('rejected') == []
                and all(type(count) is int and required <= count <= models * runs for count in support))
    return ('mode' not in evidence and type(views) is int and 2 <= views <= 1_000_000
            and all(type(count) is int and count == views for count in support))
