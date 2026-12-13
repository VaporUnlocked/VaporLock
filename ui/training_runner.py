"""Run one local detector training job inside VaporLock's private Python runtime."""
from __future__ import annotations

import argparse
import json
import multiprocessing
from pathlib import Path
import sys

# The embedded interpreter deliberately omits script directories. Use only
# this extracted bundle directory to resolve the sibling training modules.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from training_security import Redactor, SafeLogStream, pairs_unique, scrub_environment

_redactor = Redactor()
_transport = None


def emit(event: str, **payload: object) -> None:
    print(json.dumps(_redactor.payload({"type": event, **payload}), separators=(",", ":")),
          file=_transport or sys.stdout, flush=True)


def load_configuration(path: Path) -> dict[str, object]:
    with path.open("r", encoding="utf-8") as stream:
        text = stream.read(65537)
    if len(text) > 65536:
        raise ValueError("The training job configuration is too large.")
    payload = json.loads(text, object_pairs_hook=pairs_unique)
    if type(payload) is not dict or payload.get("schema_version") != 1:
        raise ValueError("The training job configuration is invalid.")
    return payload


def run(configuration: dict[str, object]) -> None:
    if configuration.get("backend", "independent") != "independent" or configuration.get("platform_project"):
        raise ValueError("This trainer accepts local VaporLock jobs only.")
    from independent_training import run as train_detector
    train_detector(configuration, emit)


def main() -> int:
    global _transport
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    arguments = parser.parse_args()
    scrub_environment()
    stdout, stderr = sys.stdout, sys.stderr
    _transport = stdout
    streams = [SafeLogStream(lambda line: emit("training-log", message=line), _redactor) for _ in range(2)]
    try:
        sys.stdout, sys.stderr = streams
        run(load_configuration(Path(arguments.config).resolve()))
    except Exception as error:
        message = (str(error).splitlines() or ["Training failed."])[0][:360]
        emit("error", message=message)
        return 1
    finally:
        for stream in streams:
            stream.finish()
        sys.stdout, sys.stderr = stdout, stderr
        _transport = None
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
