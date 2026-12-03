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
        for key in ('decisions', 'approvals', 'annotation_evidence')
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


def stable_positive(evidence, label_bytes: bytes, rows: int) -> bool:
    if not rows or not approval_label_matches(evidence, label_bytes) or evidence.get('signals') != []:
        return False
    views, support = evidence.get('views'), evidence.get('support')
    return (type(views) is int and 2 <= views <= 10 and type(support) is list
            and len(support) == rows and all(type(count) is int and count == views for count in support)
            and valid_digest(evidence.get('imageSHA256')))
