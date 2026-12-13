"""Train VaporLock's detector on local YOLO box labels and export the best validation checkpoint."""

from __future__ import annotations

import csv
import math
import os
import random
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

import numpy as np
import torch
import yaml
from PIL import Image, ImageOps

FORMAT = "VaporLock-detector-v1"
IMAGE_TYPES = {".bmp", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
IOU_LEVELS = np.linspace(0.5, 0.95, 10)
MAP50 = "metrics/mAP50(B)"
MAP = "metrics/mAP50-95(B)"
PRECISION = "metrics/precision(B)"
RECALL = "metrics/recall(B)"


def _class_names(descriptor):
    names = descriptor.get("names")
    if isinstance(names, dict):
        if any(type(k) not in (str, int) or not str(k).isascii() or not str(k).isdigit() for k in names):
            raise ValueError("Dataset class IDs must be consecutive integers beginning at zero.")
        mapping = {int(k): v for k, v in names.items()}
        if set(mapping) != set(range(len(names))):
            raise ValueError("Dataset class IDs must be consecutive integers beginning at zero.")
        names = [mapping[i] for i in range(len(names))]
    if not isinstance(names, list) or not 1 <= len(names) <= 1024:
        raise ValueError("data.yaml must name between 1 and 1024 classes.")
    if any(not isinstance(s, str) or not s.strip() or len(s) > 128 or not s.isprintable() for s in names):
        raise ValueError("Each dataset class must have a printable name of 1 to 128 characters.")
    if "nc" in descriptor and (type(descriptor["nc"]) is not int or descriptor["nc"] != len(names)):
        raise ValueError("The data.yaml class count does not match its class names.")
    return names


def _split_images(root, descriptor, split):
    items = descriptor.get(split)
    if isinstance(items, str):
        items = [items]
    if (
        not isinstance(items, list)
        or not items
        or any(not isinstance(v, str) or not v.strip() for v in items)
    ):
        raise ValueError(f"data.yaml needs a local {split} image directory or image list.")
    images = set()
    for item in items:
        path = (root / item).resolve()
        if path.is_dir():
            images.update(
                p.resolve() for p in path.rglob("*") if p.suffix.lower() in IMAGE_TYPES and p.is_file()
            )
        elif path.suffix.lower() == ".txt" and path.is_file():
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line:
                    continue
                image = ((path.parent if line.startswith(("./", ".\\")) else root) / line).resolve()
                if image.suffix.lower() not in IMAGE_TYPES or not image.is_file():
                    raise ValueError(f"Missing or unsupported image in the {split} split: {image}")
                images.add(image)
        else:
            raise ValueError(f"The configured {split} directory or image list does not exist: {path}")
    if not images:
        raise ValueError(f"The {split} split has no images.")
    return sorted(images)


def _read_targets(image, class_count):
    parts = list(image.parts)
    index = next((i for i in range(len(parts) - 2, -1, -1) if parts[i].casefold() == "images"), None)
    if index is not None:
        parts[index] = "labels"
    path = Path(*parts).with_suffix(".txt")
    rows = []
    if path.is_file():
        for line_no, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            fields = line.split()
            if not fields:
                continue
            where = f"{path.name}, line {line_no}"
            if len(fields) != 5:
                raise ValueError(
                    f"{where}: expected one class and four YOLO box coordinates. Polygon labels need conversion first."
                )
            try:
                class_id = int(fields[0])
                x, y, w, h = map(float, fields[1:])
            except ValueError as error:
                raise ValueError(f"{where}: invalid numeric label.") from error
            if not 0 <= class_id < class_count:
                raise ValueError(f"{where}: class {class_id} is absent from data.yaml.")
            if not (
                0 <= x <= 1
                and 0 <= y <= 1
                and 0 < w <= 1
                and 0 < h <= 1
                and x - w / 2 >= -1e-5
                and y - h / 2 >= -1e-5
                and x + w / 2 <= 1 + 1e-5
                and y + h / 2 <= 1 + 1e-5
            ):
                raise ValueError(f"{where}: box must be finite, have positive area and lie inside the image.")
            rows.append((class_id, x, y, w, h))
    return torch.tensor(rows, dtype=torch.float32).reshape(-1, 5)


def _augment_sample(canvas, boxes, options):
    size = canvas.width
    scale, translate = options.get("scale", 0), options.get("translate", 0)
    if scale or translate:
        side = max(1, round(size * (1 + random.uniform(-scale, scale))))
        left = round((size - side) / 2 + size * random.uniform(-translate, translate))
        top = round((size - side) / 2 + size * random.uniform(-translate, translate))
        relative_size = side / size
        center = boxes[:, 1:3] * relative_size + boxes.new_tensor((left / size, top / size))
        half_extent = boxes[:, 3:5] * (relative_size / 2)
        lo, hi = (center - half_extent).clamp(0, 1), (center + half_extent).clamp(0, 1)
        extent = hi - lo
        keep = (extent > 0).all(dim=1)
        if not len(boxes) or keep.any():
            scaled = Image.new("RGB", (size, size), (114, 114, 114))
            scaled.paste(canvas.resize((side, side), Image.Resampling.BILINEAR), (left, top))
            canvas = scaled
            boxes = torch.cat((boxes[:, :1], (lo + hi) / 2, extent), dim=1)[keep]

    horizontal = options.get("fliplr", 0)
    if horizontal and random.random() < horizontal:
        canvas = ImageOps.mirror(canvas)
        boxes[:, 1] = 1 - boxes[:, 1]
    vertical = options.get("flipud", 0)
    if vertical and random.random() < vertical:
        canvas = ImageOps.flip(canvas)
        boxes[:, 2] = 1 - boxes[:, 2]

    hue, saturation, value = (options.get(name, 0) for name in ("hsv_h", "hsv_s", "hsv_v"))
    if hue or saturation or value:
        pixels = np.array(canvas.convert("HSV"))
        if hue:
            shift = round(random.uniform(-hue, hue) * 256)
            pixels[:, :, 0] = (pixels[:, :, 0].astype(np.int16) + shift) % 256
        for channel, strength in ((1, saturation), (2, value)):
            if strength:
                factor = 1 + random.uniform(-strength, strength)
                pixels[:, :, channel] = (pixels[:, :, channel] * factor).clip(0, 255)
        canvas = Image.frombytes("HSV", canvas.size, pixels.tobytes()).convert("RGB")
    return canvas, boxes


class BoxDataset(torch.utils.data.Dataset):
    def __init__(self, images, class_count, size, augmentation=None):
        self.images = images
        self.labels = [_read_targets(image, class_count) for image in images]
        self.size = size
        self.augmentation = {name: value for name, value in (augmentation or {}).items() if value}

    def __len__(self):
        return len(self.images)

    def __getitem__(self, index):
        path = self.images[index]
        try:
            with Image.open(path) as source:
                rgb = ImageOps.exif_transpose(source).convert("RGB")
        except (ValueError, OSError) as error:
            raise ValueError(f"Could not read training image {path.name}.") from error
        size = self.size
        scale = size / max(rgb.size)
        width, height = (max(1, round(s * scale)) for s in rgb.size)
        x, y = (size - width) // 2, (size - height) // 2
        canvas = Image.new("RGB", (size, size), (114, 114, 114))
        canvas.paste(rgb.resize((width, height), Image.Resampling.BILINEAR), (x, y))
        boxes = self.labels[index].clone()
        boxes[:, 1:5] *= boxes.new_tensor((width / size, height / size, width / size, height / size))
        boxes[:, 1:3] += boxes.new_tensor((x / size, y / size))
        if self.augmentation:
            canvas, boxes = _augment_sample(canvas, boxes, self.augmentation)
        pixels = torch.from_numpy(np.array(canvas)).permute(2, 0, 1).float().div_(255)
        return pixels, boxes


def _collate(samples):
    images, labels = zip(*samples)
    return torch.stack(images), list(labels)


def _xyxy(xywh):
    half = xywh[:, 2:] * 0.5
    return np.concatenate((xywh[:, :2] - half, xywh[:, :2] + half), axis=1).clip(0, 1)


def _overlap(box, boxes):
    lo = np.maximum(box[:2], boxes[:, :2])
    hi = np.minimum(box[2:], boxes[:, 2:])
    intersection = np.maximum(hi - lo, 0).prod(axis=1)
    areas = (boxes[:, 2:] - boxes[:, :2]).prod(axis=1)
    return intersection / np.maximum((box[2:] - box[:2]).prod() + areas - intersection, 1e-12)


class BoxMetrics:
    """101-point interpolated AP across represented classes, with 100 detections per image."""

    def __init__(self, classes):
        self.count = np.zeros(classes, dtype=np.int64)
        self.rows = [[] for _ in range(classes)]

    def record(self, raw, targets, size):
        if raw.ndim != 2 or raw.shape[0] != 4 + len(self.count) or not np.isfinite(raw).all():
            raise ValueError("Validation produced invalid detector output.")
        boxes = _xyxy(raw[:4].T / size)
        classes = raw[4:].argmax(axis=0)
        scores = raw[4:].max(axis=0)
        target_classes = targets[:, 0].astype(np.int64)
        truth = _xyxy(targets[:, 1:])
        self.count += np.bincount(target_classes, minlength=len(self.count))
        matched = np.zeros((len(IOU_LEVELS), len(truth)), dtype=bool)
        valid = np.flatnonzero((scores >= 0.001) & ((boxes[:, 2:] - boxes[:, :2]) > 0).all(axis=1))
        order = valid[np.argsort(-scores[valid], kind="stable")]
        for _ in range(min(100, len(order))):
            if not len(order):
                break
            i = order[0]
            cls = classes[i]
            overlap = _overlap(boxes[i], truth)
            hits = np.zeros(len(IOU_LEVELS), dtype=bool)
            for j, threshold in enumerate(IOU_LEVELS):
                eligible = np.flatnonzero((target_classes == cls) & ~matched[j] & (overlap >= threshold))
                if eligible.size:
                    matched[j, eligible[overlap[eligible].argmax()]] = hits[j] = True
            self.rows[cls].append((float(scores[i]), hits))
            rest = order[1:]
            order = rest[(classes[rest] != cls) | (_overlap(boxes[i], boxes[rest]) <= 0.5)]

    def result(self):
        areas, precision, recall = [], [], []
        for count, rows in zip(self.count, self.rows):
            if not count:
                continue
            if not rows:
                areas.append(np.zeros(len(IOU_LEVELS)))
                precision.append(0.0)
                recall.append(0.0)
                continue
            ordered = sorted(rows, key=lambda row: -row[0])
            tp = np.cumsum(np.stack([r[1] for r in ordered]), axis=0)
            p = tp / np.arange(1, len(rows) + 1)[:, None]
            r = tp / count
            envelope = np.maximum.accumulate(p[::-1], axis=0)[::-1]
            ap = []
            for j in range(len(IOU_LEVELS)):
                idx = np.searchsorted(r[:, j], np.linspace(0, 1, 101))
                ap.append(np.append(envelope[:, j], 0.0)[idx].mean())
            areas.append(ap)
            # Display precision/recall use a fixed 0.25 confidence at IoU 0.50.
            n = sum(row[0] >= 0.25 for row in ordered)
            precision.append(p[n - 1, 0] if n else 0.0)
            recall.append(r[n - 1, 0] if n else 0.0)
        if not areas:
            raise ValueError("Validation needs at least one labeled object to measure mAP.")
        matrix = np.asarray(areas)
        return {
            MAP50: float(matrix[:, 0].mean()),
            MAP: float(matrix.mean()),
            PRECISION: float(np.mean(precision)),
            RECALL: float(np.mean(recall)),
        }


def _device(value):
    name = str("auto" if value is None or value == "" else value).strip().lower()
    if name == "auto":
        return torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    if name == "-1":
        if not torch.cuda.is_available():
            return torch.device("cpu")
        free_memory = {}
        for index in range(torch.cuda.device_count()):
            try:
                free_memory[index] = torch.cuda.mem_get_info(index)[0]
            except RuntimeError:
                continue
        if not free_memory:
            raise ValueError(
                "CUDA reported devices but their free memory could not be read. Select a device or CPU."
            )
        return torch.device("cuda", max(free_memory, key=free_memory.get))
    if name == "cpu":
        return torch.device("cpu")
    if name.isdecimal():
        name = "cuda:" + name
    if name == "cuda":
        name = "cuda:0"
    if not re.fullmatch(r"cuda:[0-9]+", name):
        raise ValueError("Choose CPU, Auto, or one CUDA device index.")
    index = int(name.split(":")[1])
    if not torch.cuda.is_available() or index >= torch.cuda.device_count():
        raise ValueError(f"CUDA device {index} is unavailable in this training runtime.")
    return torch.device(name)


def _integer(value, name, low, high):
    if isinstance(value, str) and value.isdecimal():
        value = int(value)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}.")
    return value


def _finite(value, name, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be a finite number from {low} to {high}.")
    return float(value)


def _load_checkpoint(path, model, names):
    path = Path(path)
    if path.suffix.lower() != ".vldet" or not path.is_file():
        raise ValueError("Select scratch or an existing VaporLock .vldet detector checkpoint.")
    try:
        checkpoint = torch.load(path, map_location="cpu", weights_only=True)
        if not isinstance(checkpoint, dict) or checkpoint.get("format") != FORMAT:
            raise ValueError("The file is not a supported VaporLock detector checkpoint.")
        if checkpoint.get("names") != names:
            raise ValueError("The checkpoint class names and order must match data.yaml.")
        model.load_state_dict(checkpoint["state_dict"], strict=True)
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("The .vldet checkpoint could not be loaded as detector weights.") from error


def _save(path, model, names, epoch, metrics):
    temp = path.with_suffix(".partial")
    try:
        torch.save(
            {
                "format": FORMAT,
                "names": names,
                "epoch": epoch,
                "metrics": metrics,
                "state_dict": model.state_dict(),
            },
            temp,
        )
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _check_export(model, path, image):
    """Exercise the public ONNX file with a validation frame before publication."""
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    batch = image.unsqueeze(0)
    (result,) = session.run(None, {session.get_inputs()[0].name: batch.numpy()})
    with torch.inference_mode():
        expected = model(batch).numpy()
    if (
        result.shape != expected.shape
        or not np.isfinite(result).all()
        or not np.allclose(result, expected, rtol=2e-4, atol=2e-4)
    ):
        raise ValueError(
            "The exported ONNX detector disagrees with the trained checkpoint on a validation image."
        )


def run(configuration, emit):
    from independent_detector import Detector, detection_loss, export_onnx
    from training_security import AUGMENTATION_BOUNDS

    args = configuration["train_args"]
    allowed = {
        "epochs",
        "batch",
        "device",
        "workers",
        "patience",
        "optimizer",
        "lr0",
        "lrf",
        "weight_decay",
        "warmup_epochs",
        "amp",
        "cos_lr",
        "seed",
        "deterministic",
        "fraction",
        "imgsz",
        "data",
        "project",
        "name",
        "save",
        "exist_ok",
        *AUGMENTATION_BOUNDS,
    }
    unknown = sorted(set(args) - allowed)
    if unknown:
        raise ValueError(f"Unsupported independent training option: {unknown[0]}.")
    name = str(configuration["name"])
    if not 1 <= len(name) <= 64 or not all(c.isalnum() or c in "-_" for c in name):
        raise ValueError("Choose a training run name containing letters, digits, dashes or underscores.")
    size = _integer(args.get("imgsz", configuration.get("imgsz", 640)), "Image size", 32, 8192)
    epochs = _integer(args.get("epochs", 100), "Epochs", 1, 1000000)
    seed = _integer(args.get("seed", 0), "Seed", 0, 2**32 - 1)
    workers = _integer(args.get("workers", 0), "Workers", 0, 128)
    patience = _integer(args.get("patience", 0), "Patience", 0, 1000000)
    lr = _finite(args.get("lr0", 0.001), "Learning rate", 1e-12, 10)
    lrf = _finite(args.get("lrf", 0.01), "Final learning rate factor", 0, 1)
    warm = _finite(args.get("warmup_epochs", 0), "Warmup epochs", 0, 1000000)
    decay = _finite(args.get("weight_decay", 0.0005), "Weight decay", 0, 10)
    fraction = _finite(args.get("fraction", 1.0), "Training fraction", 1e-12, 1.0)
    for key in ("deterministic", "amp", "cos_lr"):
        if key in args and type(args[key]) is not bool:
            raise ValueError(f"{key} must be enabled or disabled.")
    optimizer_name = str(args.get("optimizer", "auto")).lower()
    optimizers = {
        "auto": torch.optim.AdamW,
        "adamw": torch.optim.AdamW,
        "adam": torch.optim.Adam,
        "sgd": torch.optim.SGD,
        "rmsprop": torch.optim.RMSprop,
    }
    if optimizer_name not in optimizers:
        raise ValueError("Choose Auto, Adam, AdamW, SGD or RMSProp.")
    deterministic = args.get("deterministic", True)
    if deterministic:
        os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    torch.use_deterministic_algorithms(deterministic)
    torch.backends.cudnn.benchmark = False
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    device = _device(args.get("device"))
    amp = device.type == "cuda" and args.get("amp", True)
    emit("training-phase", phase="model", message="Reading detector labels and preparing the training model.")
    data = Path(configuration["data"]).resolve()
    descriptor = yaml.safe_load(data.read_text(encoding="utf-8-sig"))
    if not isinstance(descriptor, dict) or not isinstance(descriptor.get("path", "."), str):
        raise TypeError("data.yaml must contain local training and validation paths.")
    names = _class_names(descriptor)
    source = (data.parent / descriptor.get("path", ".")).resolve()
    train = _split_images(source, descriptor, "train")
    val = _split_images(source, descriptor, "val")
    if set(train) & set(val):
        raise ValueError("The train and validation splits contain the same image.")
    if fraction < 1:
        train = sorted(random.Random(seed).sample(train, max(1, round(len(train) * fraction))))
    augmentation = {name: _finite(args[name], name, low, high)
                    for name, (low, high) in AUGMENTATION_BOUNDS.items() if name in args}
    training = BoxDataset(train, len(names), size, augmentation)
    validation = BoxDataset(val, len(names), size)
    if not all(any(len(rows) for rows in ds.labels) for ds in (training, validation)):
        raise ValueError("Both the selected training and validation splits need at least one labeled object.")
    raw_batch = args.get("batch", "auto")
    batch = (
        min(len(train), 4 if device.type == "cpu" else 8)
        if raw_batch in ("auto", -1, "-1")
        else _integer(raw_batch, "Batch size", 1, 1000000)
    )
    generator = torch.Generator().manual_seed(seed)
    loader_options = {
        "batch_size": batch,
        "num_workers": workers,
        "collate_fn": _collate,
        "pin_memory": device.type == "cuda",
    }
    train_loader = torch.utils.data.DataLoader(training, shuffle=True, generator=generator, **loader_options)
    val_loader = torch.utils.data.DataLoader(validation, shuffle=False, **loader_options)
    model = Detector(len(names))
    model_source = configuration.get("model", "scratch")
    if model_source != "scratch":
        _load_checkpoint(model_source, model, names)
    model.to(device)
    optimizer = optimizers[optimizer_name](
        model.parameters(),
        lr=lr,
        weight_decay=decay,
        **({"momentum": 0.9} if optimizer_name in ("sgd", "rmsprop") else {}),
    )
    scaler = torch.amp.GradScaler("cuda", enabled=amp)
    root = Path(configuration["root"]).resolve()
    stamp = f"{name}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}"
    runs, library = root / "training" / "runs", root / "models"
    runs.mkdir(parents=True, exist_ok=True)
    library.mkdir(parents=True, exist_ok=True)
    output_dir = runs / stamp
    started = time.monotonic()
    emit("training", name=name, dataset=data.parent.name)
    emit(
        "training-log",
        message=f"Independent detector on {device}, batch {batch}, {len(train)} training and {len(val)} validation images.",
    )
    published = []
    try:
        with tempfile.TemporaryDirectory(dir=runs, prefix=".training-") as temporary:
            stage = Path(temporary)
            weights = stage / "weights"
            weights.mkdir()
            best_score, best_epoch = (-1.0, -1.0), 0
            csv_path = stage / "results.csv"
            with csv_path.open("x", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(
                    stream, fieldnames=["epoch", "train/loss", PRECISION, RECALL, MAP50, MAP]
                )
                writer.writeheader()
                for epoch in range(1, epochs + 1):
                    model.train()
                    total_loss = 0.0
                    for step, (images, targets) in enumerate(train_loader):
                        position = epoch - 1 + step / len(train_loader)
                        progress = min(1.0, max(0.0, (position - warm) / max(1.0, epochs - 1 - warm)))
                        factor = (
                            (1 + math.cos(math.pi * progress)) / 2
                            if args.get("cos_lr", False)
                            else 1 - progress
                        )
                        rate = lr * (lrf + (1 - lrf) * factor)
                        if position < warm:
                            rate *= min(1.0, (position + 1 / len(train_loader)) / warm)
                        for group in optimizer.param_groups:
                            group["lr"] = rate
                        images = images.to(device, non_blocking=True)
                        optimizer.zero_grad(set_to_none=True)
                        with torch.autocast(device_type=device.type, enabled=amp):
                            loss = detection_loss(model, images, targets)
                        value = float(loss.detach())
                        if not math.isfinite(value):
                            raise ValueError(
                                "Training loss became non-finite. Check the learning rate and labels."
                            )
                        scaler.scale(loss).backward()
                        scaler.step(optimizer)
                        scaler.update()
                        total_loss += value * len(images)
                    train_loss = total_loss / len(training)
                    metrics = BoxMetrics(len(names))
                    model.eval()
                    with torch.inference_mode():
                        for images, targets in val_loader:
                            predictions = model(images.to(device, non_blocking=True)).float().cpu().numpy()
                            for raw, truth in zip(predictions, targets):
                                metrics.record(raw, truth.numpy(), size)
                    measured = metrics.result()
                    writer.writerow({"epoch": epoch, "train/loss": train_loss, **measured})
                    stream.flush()
                    score = (measured[MAP], measured[MAP50])
                    _save(weights / "last.vldet", model, names, epoch, measured)
                    if score >= best_score:
                        shutil.copyfile(weights / "last.vldet", weights / "best.vldet")
                    if score > best_score:
                        best_score, best_epoch = score, epoch
                    emit(
                        "training-progress",
                        phase="epoch",
                        current=epoch,
                        total=epochs,
                        loss=train_loss,
                        elapsed_seconds=int(time.monotonic() - started),
                        metrics=measured,
                        message=f"Epoch {epoch}/{epochs}: loss {train_loss:.4f}, validation mAP50–95 {measured[MAP]:.4f}.",
                    )
                    if patience and epoch - best_epoch >= patience:
                        break
            output = {"checkpoint": str(library / (stamp + ".vldet")), "run": str(output_dir)}
            with tempfile.TemporaryDirectory(dir=stage, prefix=".export-") as tmp_export:
                staged_model = Path(tmp_export) / (stamp + ".vldet")
                shutil.copyfile(weights / "best.vldet", staged_model)
                if configuration.get("export_onnx", True):
                    emit(
                        "training-phase",
                        phase="export",
                        message="Checking the best checkpoint and exporting it to ONNX.",
                    )
                    model.cpu()
                    _load_checkpoint(staged_model, model, names)
                    onnx_path = staged_model.with_suffix(".onnx")
                    export_onnx(
                        model.eval(), onnx_path, names, size, dynamic=configuration.get("dynamic_onnx", False)
                    )
                    if not onnx_path.is_file():
                        raise RuntimeError("The ONNX exporter did not produce a model.")
                    _check_export(model, onnx_path, validation[0][0])
                    output.update(onnx=str(library / onnx_path.name), onnx_validated=True)
                for item in Path(tmp_export).iterdir():
                    destination = library / item.name
                    os.rename(item, destination)
                    published.append(destination)
            os.rename(stage, output_dir)
        emit("trained", **output)
    except BaseException:
        for path in published:
            path.unlink(missing_ok=True)
        raise
