"""Bound training settings, process environments, and diagnostic records."""
from __future__ import annotations

import json
import math
import os
import re
import threading

MAX_RECORD = 16384
MAX_EXTRA_ARGUMENTS = 4096
_TOKEN = re.compile(r'ul_[a-fA-F0-9]{40}')
_AUTH = re.compile(r'(?i)(authorization\s*[:=]\s*(?:bearer\s+)?|bearer\s+)[^\s,;"\x27]+')
AUGMENTATION_BOUNDS = dict.fromkeys(('fliplr', 'flipud', 'translate', 'scale', 'hsv_h', 'hsv_s', 'hsv_v'), (0, 1))


def authentication_environment(name: str) -> bool:
    name = name.upper()
    return any(word in name for word in ('API_KEY', 'APIKEY', 'TOKEN', 'SECRET', 'PASSWORD', 'CREDENTIAL'))


def clean_environment(environment: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in environment.items() if not authentication_environment(key)}


def scrub_environment() -> None:
    for name in list(os.environ):
        if authentication_environment(name):
            del os.environ[name]


def pairs_unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate training setting.')
        result[key] = value
    return result


def _parse_extra_arguments(text):
    if type(text) is not str or len(text) > MAX_EXTRA_ARGUMENTS:
        raise ValueError('Additional training settings exceed the allowed size.')
    try:
        values = json.loads(text, object_pairs_hook=pairs_unique) if text.strip() else {}
    except (ValueError, RecursionError):
        raise ValueError('Additional training settings must be a JSON object with unique keys.') from None
    if type(values) is not dict or len(values) > 32:
        raise ValueError('Additional training settings must be a small JSON object.')
    return values


def load_extra_arguments(text: str) -> dict[str, float]:
    values = _parse_extra_arguments(text)
    for key, value in values.items():
        if key not in AUGMENTATION_BOUNDS:
            raise ValueError('Additional training settings accept only the local image augmentation options.')
        low, high = AUGMENTATION_BOUNDS[key]
        if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
            raise ValueError(f'Training setting "{key}" requires a number from {low} to {high}.')
    return values


def migrate_extra_arguments(text: str) -> str:
    values = _parse_extra_arguments(text)
    local = {key: value for key, value in values.items() if key in AUGMENTATION_BOUNDS}
    result = json.dumps(local, separators=(',', ':'), sort_keys=True) if local else ''
    load_extra_arguments(result)
    return result


class Redactor:
    def text(self, value: object) -> str:
        text = _TOKEN.sub('[redacted]', str(value))
        text = _AUTH.sub(r'\1[redacted]', text)
        return ''.join(c for c in text if c in '\n\t' or ord(c) >= 32)[:MAX_RECORD]

    def payload(self, value: object, depth: int = 0):
        if depth > 6:
            return '[omitted]'
        if isinstance(value, dict):
            return {
                self.text(key): '[redacted]' if authentication_environment(str(key)) else self.payload(item, depth + 1)
                for key, item in list(value.items())[:64]
            }
        if isinstance(value, list):
            return [self.payload(item, depth + 1) for item in value[:64]]
        return self.text(value) if isinstance(value, str) else value


class SafeLogStream:
    """Relay complete records and bound partial writes."""
    encoding = 'utf-8'
    errors = 'replace'

    def __init__(self, sink, redactor: Redactor):
        self.sink, self.redactor = sink, redactor
        self.pending = ''
        self.discarding = False
        self.lock = threading.RLock()

    def write(self, value: str) -> int:
        with self.lock:
            for part in re.split('(\n|\r)', value):
                if part in ('\n', '\r'):
                    if self.discarding:
                        self.sink('[oversized training log omitted]')
                    elif self.pending:
                        self.sink(self.redactor.text(self.pending))
                    self.pending, self.discarding = '', False
                elif not self.discarding:
                    if len(self.pending) + len(part) > MAX_RECORD:
                        self.pending, self.discarding = '', True
                    else:
                        self.pending += part
        return len(value)

    def flush(self):
        pass

    def finish(self):
        self.write('\n')

    def isatty(self):
        return False
