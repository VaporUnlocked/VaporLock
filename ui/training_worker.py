"""Supervise local VaporLock detector training and its private runtime."""

from __future__ import annotations

import argparse
import json
import math
import yaml
import os
from pathlib import Path
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from datetime import datetime
from training_security import MAX_RECORD, Redactor, clean_environment, load_extra_arguments, scrub_environment

_redactor = Redactor()


def emit(event: str, **payload: object) -> None:
    print(json.dumps(_redactor.payload({"type": event, **payload}), separators=(",", ":")), flush=True)


RUNTIME_SCHEMA_VERSION = 1
RUNTIME_STATE_NAME = "runtime.json"
PYTORCH_CUDA_INDEX = "https://download.pytorch.org/whl/cu128"
PYTORCH_CUDA_VERSION = "2.11.0+cu128"
PYTORCH_CPU_VERSION = "2.11.0"
EMBEDDED_PYTHON_VERSION = "3.12.10"
EMBEDDED_PYTHON_URL = f"https://www.python.org/ftp/python/{EMBEDDED_PYTHON_VERSION}/python-{EMBEDDED_PYTHON_VERSION}-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"


def training_root(root: Path) -> Path:
    directory = root / "runtime" / "detector-training"
    from runtime_generations import plain
    plain(directory)
    return directory


def runtime_state_path(root: Path) -> Path:
    return training_root(root) / RUNTIME_STATE_NAME


def load_runtime_state(root: Path) -> dict[str, object] | None:
    state_path = runtime_state_path(root)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(state, dict) or state.get("schema_version") != RUNTIME_SCHEMA_VERSION:
        return None
    if state.get("backend", "independent") != "independent":
        return None
    runtime_name = state.get("python_home", state.get("packages"))
    if (not isinstance(runtime_name, str) or runtime_name in ('', '.', '..')
            or Path(runtime_name).name != runtime_name or ':' in runtime_name
            or '/' in runtime_name or '\\' in runtime_name):
        return None
    from runtime_generations import plain
    candidate = training_root(root) / runtime_name
    plain(candidate)
    if not candidate.resolve().is_relative_to(training_root(root).resolve()):
        raise RuntimeError('The training runtime leaves this installation.')
    return state


def package_root(root: Path) -> Path:
    state = load_runtime_state(root)
    base = training_root(root)
    if state is not None:
        if "python_home" in state:
            return base / str(state["python_home"]) / "python" / "Lib" / "site-packages"
        return base / str(state["packages"])
    # This legacy folder is intentionally not considered installed unless it
    # contains all required runtime modules. Older builds created it before pip
    # had completed, which made a failed install look healthy.
    return base / "python-packages"


def safe_remove_generated(path: Path, root: Path) -> None:
    """Remove only installer-owned staging/runtime folders inside this product."""
    base = training_root(root).resolve()
    candidate = path.resolve()
    allowed = ("python-packages-", "python-runtime-", "python-installing-")
    if candidate.parent != base or not candidate.name.startswith(allowed):
        raise RuntimeError("Refusing to remove a path outside the local training runtime.")
    shutil.rmtree(candidate, ignore_errors=True)


def runtime_modules_present(packages: Path) -> bool:
    if not packages.is_dir():
        return False
    modules = ("torch", "onnx", "onnxruntime", "PIL", "yaml", "numpy")
    return all((packages / name).is_dir() for name in modules)


def prepare_runtime(root: Path) -> Path:
    from runtime_generations import plain
    packages = package_root(root)
    plain(packages)
    # Optional packages run in the private interpreter only. They must never
    # precede bundled worker supervision modules on the trusted worker path.
    return packages


def runtime_python(root: Path) -> Path | None:
    state = load_runtime_state(root)
    if state is None or "python_home" not in state:
        return None
    executable = training_root(root) / str(state["python_home"]) / "python" / "python.exe"
    from runtime_generations import plain
    plain(executable)
    return executable if executable.is_file() else None


def training_runner_path() -> Path:
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return bundle_root / "training_runner.py"


def verify_embedded_runtime(python: Path, require_cuda: bool) -> tuple[bool, str]:
    script = (
        "import torch, onnx, onnxruntime, PIL, yaml, numpy; "
        "print(f'Torch {torch.__version__}; ONNX {onnx.__version__}; ORT {onnxruntime.__version__}'); "
    )
    if require_cuda:
        script += "assert torch.cuda.is_available(), 'CUDA is unavailable'"
    try:
        completed = subprocess.run(
            [str(python), "-I", "-c", script], capture_output=True, text=True, timeout=30,
            env=clean_environment(dict(os.environ)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"The private Python runtime could not start: {error}"
    if completed.returncode:
        detail = (completed.stderr or completed.stdout).strip().splitlines()
        return False, detail[-1] if detail else "The private Python runtime could not import its training packages."
    return True, completed.stdout.strip() or "The private training runtime is ready."


def pip_common_arguments() -> list[str]:
    return [
        "install", "--disable-pip-version-check", "--no-cache-dir", "--only-binary=:all:",
        "--progress-bar", "off", "--timeout", "30", "--retries", "2", "--no-warn-script-location", "--upgrade",
    ]


def download_file(url: str, destination: Path, phase: str) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "VaporLock-TrainingRuntime/1"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response, destination.open("wb") as output:
            expected = int(response.headers.get("Content-Length", "0") or 0)
            received = 0
            last_update = 0.0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                received += len(chunk)
                now = time.monotonic()
                if now - last_update >= 1.0:
                    if expected:
                        emit("install-progress", message=f"{phase} ({received * 100 // expected}% downloaded).")
                    else:
                        emit("install-progress", message=f"{phase} ({received // (1024 * 1024)} MB downloaded).")
                    last_update = now
    except Exception as error:
        destination.unlink(missing_ok=True)
        raise RuntimeError(f"{phase} failed: {error}") from error


def run_installer_command(command: list[str], phase: str) -> None:
    """Run the private runtime's installer with visible activity and a finite network policy."""
    environment = clean_environment(dict(os.environ))
    environment.update({"PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1", "PIP_DEFAULT_TIMEOUT": "30"})
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as error:
        raise RuntimeError(f"{phase} could not start: {error}") from error

    transcript: list[str] = []
    lines: queue.Queue[str | None] = queue.Queue()

    def read_output() -> None:
        assert process.stdout is not None
        for raw in process.stdout:
            lines.put(raw.rstrip())
        lines.put(None)

    reader = threading.Thread(target=read_output, name="VaporLockTrainingInstallLog", daemon=True)
    reader.start()
    started = time.monotonic()
    stream_finished = False
    while not stream_finished or process.poll() is None:
        try:
            line = lines.get(timeout=5)
        except queue.Empty:
            elapsed = int(time.monotonic() - started)
            emit("install-progress", message=f"{phase} ({elapsed}s elapsed).")
            continue
        if line is None:
            stream_finished = True
            continue
        if line:
            transcript.append(line)
            emit("install-progress", message=f"{phase}: {line[-220:]}")
    if process.wait() != 0:
        detail = transcript[-1] if transcript else "The installer ended without a diagnostic."
        raise RuntimeError(f"{phase} failed: {detail}")


def prepare_embedded_python(staging: Path) -> Path:
    archive = staging / "python-embed.zip"
    download_file(EMBEDDED_PYTHON_URL, archive, "Downloading the private Python runtime")
    python_home = staging / "python"
    python_home.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as package:
            base = python_home.resolve()
            for member in package.infolist():
                if not (base / member.filename).resolve().is_relative_to(base):
                    raise RuntimeError("The private Python runtime archive contains an unsafe path.")
            package.extractall(python_home)
    except (OSError, zipfile.BadZipFile) as error:
        raise RuntimeError(f"The private Python runtime archive is invalid: {error}") from error
    pth = python_home / "python312._pth"
    if not pth.is_file():
        raise RuntimeError("The private Python runtime is missing its module-path configuration.")
    pth.write_text("python312.zip\n.\nLib/site-packages\nimport site\n", encoding="utf-8")
    python = python_home / "python.exe"
    if not python.is_file():
        raise RuntimeError("The private Python runtime is missing python.exe.")
    get_pip = staging / "get-pip.py"
    download_file(GET_PIP_URL, get_pip, "Downloading the package installer")
    run_installer_command([str(python), str(get_pip), "--no-warn-script-location"], "Installing the package manager")
    return python_home


def nvidia_available() -> bool:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        return result.returncode == 0 and bool(result.stdout.strip())
    except (FileNotFoundError, subprocess.SubprocessError):
        return False


def install_runtime(root: Path) -> None:
    runtime = training_root(root)
    runtime.mkdir(parents=True, exist_ok=True)
    identity = secrets.token_hex(6)
    staging = runtime / f"python-installing-{identity}"
    staging.mkdir(exist_ok=False)
    temporary_state = runtime / f"{RUNTIME_STATE_NAME}.next-{identity}"
    destination = None
    use_cuda = nvidia_available()
    profile = "NVIDIA CUDA" if use_cuda else "CPU"
    emit("installing", message=f"Preparing the {profile} training runtime. This first install downloads several large packages.")
    try:
        python = prepare_embedded_python(staging) / "python.exe"
        emit("install-progress", message=f"Downloading {profile} PyTorch.")
        torch_version = PYTORCH_CUDA_VERSION if use_cuda else PYTORCH_CPU_VERSION
        torch_arguments = [str(python), "-m", "pip", *pip_common_arguments()]
        if use_cuda:
            torch_arguments.extend(["--index-url", "https://pypi.org/simple", "--extra-index-url", PYTORCH_CUDA_INDEX])
        run_installer_command([*torch_arguments, f"torch=={torch_version}"], f"Downloading {profile} PyTorch")

        # Resolve these separately so pip cannot replace the selected CUDA wheel.
        dependencies = ["numpy>=1.26,<3", "Pillow>=10,<14", "PyYAML>=6,<7", "onnx==1.23.1", "onnxruntime==1.30.0"]
        run_installer_command([str(python), "-m", "pip", *pip_common_arguments(), *dependencies], "Downloading training dependencies")

        verified, detail = verify_embedded_runtime(python, use_cuda)
        if not verified:
            raise RuntimeError(detail)
        flavor = "cuda" if use_cuda else "cpu"
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        candidate = runtime / f"python-runtime-{flavor}-{timestamp}-{identity}"
        staging.rename(candidate)
        destination = candidate
        state = {
            "schema_version": RUNTIME_SCHEMA_VERSION,
            "python_home": destination.name,
            "profile": profile,
            "torch": torch_version,
            "backend": "independent",
        }
        temporary_state.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(temporary_state, runtime_state_path(root))
    except Exception:
        temporary_state.unlink(missing_ok=True)
        if staging.exists():
            safe_remove_generated(staging, root)
        if destination is not None:
            safe_remove_generated(destination, root)
        raise
    emit("ready", location=str(destination), profile=profile, detail=detail)


def runtime_status(root: Path) -> None:
    packages = prepare_runtime(root)
    state = load_runtime_state(root) or {}
    python = runtime_python(root)
    if not runtime_modules_present(packages):
        verified, detail = False, "The selected training runtime is missing required packages."
    elif python is None:
        verified, detail = False, "The private Python runtime is missing."
    else:
        verified, detail = verify_embedded_runtime(python, state.get("profile") == "NVIDIA CUDA")
    emit("runtime", ready=verified, location=str(packages), profile=str(state.get("profile", "")), detail=detail)


def run_private_training(python: Path, runner: Path, configuration: dict[str, object], job_directory: Path) -> None:
    """Supervise a private-runtime training process and forward structured events."""
    if not python.is_file():
        raise RuntimeError("The private training Python runtime is missing. Repair the training runtime and try again.")
    if not runner.is_file():
        raise RuntimeError("The packaged training runner is missing. Repair or rebuild Vapor Lock.")
    job_directory.mkdir(parents=True, exist_ok=True)
    job_id = f"{os.getpid()}-{secrets.token_hex(6)}"
    configuration_path = job_directory / f"training-{job_id}.json"
    environment = clean_environment(dict(os.environ))
    working_directory = Path(str(configuration["root"])).resolve() / "training"
    working_directory.mkdir(parents=True, exist_ok=True)
    configuration_text = json.dumps(configuration, indent=2)
    with configuration_path.open("x", encoding="utf-8") as stream:
        try:
            stream.write(configuration_text)
            stream.flush()
        except OSError:
            stream.close()
            configuration_path.unlink(missing_ok=True)
            raise
    try:
        process = subprocess.Popen(
            [str(python), "-I", "-u", str(runner), "--config", str(configuration_path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            cwd=str(working_directory),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        configuration_path.unlink(missing_ok=True)
        raise RuntimeError('The private training process could not start.') from None

    lines: queue.Queue[str | None] = queue.Queue(maxsize=128)
    stopping = threading.Event()
    redactor = Redactor()

    def enqueue(line):
        while not stopping.is_set():
            try:
                lines.put(line, timeout=.1)
                return
            except queue.Full:
                pass

    def read_output() -> None:
        assert process.stdout is not None
        discarding = False
        try:
            while not stopping.is_set():
                raw = process.stdout.readline(MAX_RECORD + 1)
                if not raw:
                    break
                if len(raw) > MAX_RECORD or discarding:
                    discarding = not raw.endswith('\n')
                    if not discarding:
                        enqueue('[oversized training log omitted]')
                    continue
                enqueue(redactor.text(raw.rstrip('\r\n')))
        finally:
            enqueue(None)

    reader = threading.Thread(target=read_output, name="VaporLockTrainingOutput", daemon=True)
    reader.start()
    started = time.monotonic()
    last_heartbeat = started
    stream_finished = False
    last_detail = ""
    reported_error = ""
    completed = False
    try:
        while not stream_finished or process.poll() is None:
            try:
                line = lines.get(timeout=0.25)
            except queue.Empty:
                if process.poll() is not None:
                    continue
                now = time.monotonic()
                if now - last_heartbeat >= 5:
                    elapsed = int(now - started)
                    emit(
                        "training-heartbeat",
                        elapsed_seconds=elapsed,
                        message=f"Training is active ({elapsed}s elapsed).",
                    )
                    last_heartbeat = now
                continue
            if line is None:
                stream_finished = True
                continue
            clean = line.strip()
            if not clean:
                continue
            try:
                payload = json.loads(clean)
            except (ValueError, RecursionError):
                last_detail = clean[-500:]
                emit("training-log", message=last_detail)
                continue
            if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
                last_detail = clean[-500:]
                emit("training-log", message=last_detail)
                continue
            if payload["type"] == "error":
                reported_error = str(payload.get("message", "Training failed."))
            elif payload["type"] == "trained":
                completed = True
            print(json.dumps(redactor.payload(payload), separators=(",", ":")), flush=True)
        return_code = process.wait()
        if return_code:
            raise RuntimeError(reported_error or last_detail or f"The private training process exited with code {return_code}.")
        if not completed:
            raise RuntimeError("The private training process stopped without completing or reporting an error.")
    finally:
        stopping.set()
        cleanup_failed = False
        try:
            if process.poll() is None:
                if sys.platform == 'win32':
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=10, check=True)
                else:
                    process.kill()
                process.wait(timeout=10)
        except (OSError, subprocess.SubprocessError):
            cleanup_failed = True
            # The worker retains its kill-on-close Job until process teardown,
            # including descendants that still hold a pipe after this fallback.
            try:
                process.kill()
                process.wait(timeout=3)
            except (OSError, subprocess.SubprocessError):
                pass
        finally:
            reader.join(timeout=1)
            try:
                configuration_path.unlink(missing_ok=True)
                if not reader.is_alive() and process.stdout is not None:
                    process.stdout.close()
            except (OSError, ValueError):
                cleanup_failed = True
            if reader.is_alive():
                cleanup_failed = True
        if cleanup_failed:
            raise RuntimeError('Training cleanup could not complete; the owned worker process tree is stopping.') from None


def dataset_descriptor(data: Path) -> dict:
    value = yaml.safe_load(data.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("The dataset YAML must be a mapping.")
    return value


def configured_dataset_root(data: Path, descriptor: dict | None = None) -> Path:
    descriptor = dataset_descriptor(data) if descriptor is None else descriptor
    root_value = descriptor.get("path", ".")
    if not isinstance(root_value, str):
        raise ValueError("The dataset path must be text.")
    return (data.parent / root_value).resolve()


def dataset_images(data: Path, split: str, descriptor: dict | None = None) -> list[Path]:
    descriptor = dataset_descriptor(data) if descriptor is None else descriptor
    root = configured_dataset_root(data, descriptor)
    split_value = descriptor.get(split)
    if not split_value:
        raise ValueError(f"The dataset configuration does not define {split}:.")
    values = split_value if isinstance(split_value, list) else [split_value]
    images = set()
    extensions = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
    for value in values:
        if not isinstance(value, str):
            raise ValueError(f"The {split} split must contain paths.")
        location = (root / value).resolve()
        if location.is_dir():
            images.update(item.resolve() for item in location.rglob("*") if item.is_file() and item.suffix.lower() in extensions)
        elif location.is_file() and location.suffix.lower() == ".txt":
            for line in location.read_text(encoding="utf-8-sig").splitlines():
                if not line.strip():
                    continue
                value = line.strip()
                image = (location.parent / value[2:]).resolve() if value.startswith(("./", ".\\")) else (root / value).resolve()
                if not image.is_file() or image.suffix.lower() not in extensions:
                    raise ValueError(f"The {split} image list contains a missing or unsupported image: {image}")
                images.add(image)
        else:
            raise ValueError(f"The configured {split} images folder or list does not exist: {location}")
    return sorted(images)


def dataset_class_count(data: Path, descriptor: dict | None = None) -> int:
    descriptor = dataset_descriptor(data) if descriptor is None else descriptor
    names = descriptor.get("names")
    if isinstance(names, dict):
        if any(type(key) not in (str, int) or not str(key).isascii() or not str(key).isdigit() for key in names):
            raise ValueError("Dataset class IDs must be consecutive integers beginning at zero.")
        try:
            keys = sorted(int(key) for key in names)
        except (ValueError, TypeError) as exc:
            raise ValueError("Dataset class IDs must be integers.") from exc
        if keys != list(range(len(names))):
            raise ValueError("Dataset class IDs must be consecutive, beginning at zero.")
    if not isinstance(names, (dict, list)) or not 1 <= len(names) <= 1024:
        raise ValueError("data.yaml must name between 1 and 1024 classes.")
    values = names.values() if isinstance(names, dict) else names
    if any(not isinstance(name, str) or not name.strip() or len(name) > 128 or not name.isprintable() for name in values):
        raise ValueError("Each dataset class must have a printable name of 1 to 128 characters.")
    if "nc" in descriptor and (type(descriptor["nc"]) is not int or descriptor["nc"] != len(names)):
        raise ValueError("The data.yaml class count does not match its class names.")
    return len(names)


def image_label_path(image: Path) -> Path:
    parts = list(image.parts)
    indices = [index for index, value in enumerate(parts) if value.casefold() == "images"]
    if indices:
        parts[indices[-1]] = "labels"
    return Path(*parts).with_suffix(".txt")


def inspect_labels(label: Path, class_count: int) -> tuple[int, str | None]:
    if not label.is_file():
        return 0, None
    count = 0
    for line_number, raw in enumerate(label.read_text(encoding="utf-8-sig").splitlines(), 1):
        values = raw.split()
        if not values:
            continue
        where = f"{label.name}:{line_number}"
        if len(values) != 5:
            return count, f"{where} must contain one class and four box coordinates. Convert polygon labels first."
        try:
            class_id = int(values[0])
            x, y, width, height = map(float, values[1:])
        except ValueError:
            return count, f"{where} contains an invalid numeric value."
        if not 0 <= class_id < class_count:
            return count, f"{where} uses class {class_id}, outside the declared class range."
        if not (
            0 <= x <= 1 and 0 <= y <= 1 and 0 < width <= 1 and 0 < height <= 1
            and x - width / 2 >= -1e-5 and y - height / 2 >= -1e-5
            and x + width / 2 <= 1 + 1e-5 and y + height / 2 <= 1 + 1e-5
        ):
            return count, f"{where} must have a finite, positive-area box inside the image."
        count += 1
    return count, None


def nvidia_memory() -> tuple[int, int] | None:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        if result.returncode:
            return None
        first = result.stdout.splitlines()[0].split(",")
        return int(first[0].strip()), int(first[1].strip())
    except (FileNotFoundError, IndexError, ValueError, subprocess.SubprocessError):
        return None


def run_preflight(args: argparse.Namespace) -> dict[str, object]:
    data = Path(args.data).resolve()
    if not data.is_file() or data.name.lower() != "data.yaml":
        raise ValueError("Choose a prepared dataset build containing data.yaml.")
    descriptor = dataset_descriptor(data)
    train_images = dataset_images(data, "train", descriptor)
    validation_images = dataset_images(data, "val", descriptor)
    if not train_images:
        raise ValueError("The prepared dataset has no training images.")
    if not validation_images:
        raise ValueError("The prepared dataset has no validation images.")
    if set(train_images) & set(validation_images):
        raise ValueError("Training and validation splits overlap. Export separate splits before training.")
    class_count = dataset_class_count(data, descriptor)
    warnings: list[str] = []
    problems: list[str] = []
    labeled_counts = []
    for split_name, images in (("Training", train_images), ("Validation", validation_images)):
        labeled = 0
        for image in images:
            count, problem = inspect_labels(image_label_path(image), class_count)
            labeled += bool(count)
            if problem and len(problems) < 12:
                problems.append(problem)
        if not labeled:
            problems.append(f"{split_name} needs at least one image containing a labeled box.")
        labeled_counts.append(labeled)
    background_samples = len(train_images) - labeled_counts[0]
    if background_samples:
        warnings.append(f"{background_samples} training images have empty or missing labels and will be treated as backgrounds.")
    total_bytes = sum(item.stat().st_size for item in train_images + validation_images)
    free = shutil.disk_usage(data.parent).free
    recommended_free = max(2 * 1024**3, total_bytes * 3)
    if free < recommended_free:
        warnings.append("Available disk space is low for training checkpoints and exports.")
    gpu = nvidia_memory()
    recommendation = "Use automatic batch size first."
    if gpu:
        total, available = gpu
        recommendation = "Use automatic batch size first." if available >= 4096 else "Start with batch size 1 or a smaller image size."
        if available < 2048:
            warnings.append("Less than 2 GB of NVIDIA memory is currently free; close other GPU applications before training.")
    payload: dict[str, object] = {
        "train_images": len(train_images), "validation_images": len(validation_images), "labeled": sum(labeled_counts),
        "classes": class_count, "dataset_bytes": total_bytes, "free_bytes": free,
        "gpu_total_mb": gpu[0] if gpu else 0, "gpu_free_mb": gpu[1] if gpu else 0,
        "recommendation": recommendation, "warnings": warnings, "problems": problems,
    }
    emit("preflight", **payload)
    return payload


def run_training(args: argparse.Namespace) -> None:
    extra = load_extra_arguments(args.extra)
    root = Path(args.root).resolve()
    packages = prepare_runtime(root)
    python = runtime_python(root)
    if not runtime_modules_present(packages) or python is None:
        raise RuntimeError("Install or repair the local training runtime before starting a training run.")

    model_source = str(args.model).strip()
    if model_source != "scratch":
        model_path = Path(model_source).resolve()
        if not model_path.is_file() or model_path.suffix.lower() != ".vldet":
            raise ValueError("Choose a VaporLock .vldet checkpoint or train from scratch.")
        model_source = str(model_path)

    data = Path(args.data).resolve()
    preflight = run_preflight(args)
    problems = preflight["problems"]
    if problems:
        raise ValueError("Training preflight found label issues: " + " ".join(problems[:3]))
    output_name = "".join(character if character.isalnum() or character in "-_" else "-" for character in args.name.strip())[:64].strip("-_") or "training-run"
    batch = -1 if args.batch.strip().lower() == "auto" else int(args.batch)
    device = None if args.device.strip().lower() == "auto" else args.device
    train_args = {
        "epochs": args.epochs, "imgsz": args.imgsz, "batch": batch, "device": device,
        "workers": args.workers, "patience": args.patience, "optimizer": args.optimizer,
        "lr0": args.lr0, "lrf": args.lrf, "weight_decay": args.weight_decay,
        "warmup_epochs": args.warmup_epochs, "amp": args.amp, "cos_lr": args.cos_lr,
        "seed": args.seed, "deterministic": args.deterministic, "fraction": args.fraction,
        **extra,
    }
    configuration = {
        "schema_version": 1, "root": str(root), "model": model_source, "data": str(data),
        "name": output_name, "train_args": train_args, "imgsz": args.imgsz,
        "export_onnx": args.export_onnx, "dynamic_onnx": args.dynamic_onnx,
    }
    emit("training-phase", phase="runtime", message="Starting the verified private training runtime.")
    run_private_training(python, training_runner_path(), configuration, training_root(root) / "jobs")


def main() -> int:
    scrub_environment()
    from worker_process_tree import own_process_tree
    own_process_tree()
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("install")
    commands.add_parser("status")
    preflight = commands.add_parser("preflight")
    preflight.add_argument("--data", required=True)
    train = commands.add_parser("train")
    train.add_argument("--model", required=True)
    train.add_argument("--data", required=True)
    train.add_argument("--name", default="training-run")
    train.add_argument("--epochs", type=int, default=100)
    train.add_argument("--imgsz", type=int, default=640)
    train.add_argument("--batch", default="auto")
    train.add_argument("--device", default="0")
    train.add_argument("--workers", type=int, default=8)
    train.add_argument("--patience", type=int, default=100)
    train.add_argument("--optimizer", default="auto")
    train.add_argument("--lr0", type=float, default=0.01)
    train.add_argument("--lrf", type=float, default=0.01)
    train.add_argument("--weight-decay", type=float, default=0.0005)
    train.add_argument("--warmup-epochs", type=float, default=3.0)
    train.add_argument("--amp", action=argparse.BooleanOptionalAction, default=True)
    train.add_argument("--cos-lr", action=argparse.BooleanOptionalAction, default=False)
    train.add_argument("--seed", type=int, default=0)
    train.add_argument("--deterministic", action=argparse.BooleanOptionalAction, default=True)
    train.add_argument("--fraction", type=float, default=1.0)
    train.add_argument("--export-onnx", action=argparse.BooleanOptionalAction, default=True)
    train.add_argument("--dynamic-onnx", action=argparse.BooleanOptionalAction, default=True)
    train.add_argument("--extra", default="")
    arguments = parser.parse_args()
    root = Path(arguments.root).resolve()
    try:
        if arguments.command == "install":
            install_runtime(root)
        elif arguments.command == "status":
            runtime_status(root)
        elif arguments.command == "preflight":
            run_preflight(arguments)
        else:
            run_training(arguments)
    except Exception as error:
        emit("error", message=str(error))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
