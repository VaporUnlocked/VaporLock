"""Independent training checks using generated images and no network or pretrained weights."""

import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
try:
    import independent_training as training
    import numpy as np
    import torch
    import yaml
    from PIL import Image, ImageDraw
except ImportError as exc:
    raise unittest.SkipTest("Install the independent training runtime to exercise these tests.") from exc


def make_fixture(root, device="cpu"):
    source = root / "shapes"
    for split, count in [("train", 6), ("val", 2)]:
        images, labels = source / "images" / split, source / "labels" / split
        images.mkdir(parents=True)
        labels.mkdir(parents=True)
        for i in range(count):
            x = 8 + 4 * i + (1 if split == "val" else 0)
            image = Image.new("RGB", (80, 40))
            draw = ImageDraw.Draw(image)
            draw.rectangle((x, 8, x + 15, 23), fill="red")
            draw.ellipse((50, 17, 65, 32), fill="blue")
            image.save(images / f"{i}.png")
            (labels / f"{i}.txt").write_text(f"0 {(x + 8) / 80} .4 .2 .4\n1 .725 .625 .2 .4\n")
    manifest = source / "validation.txt"
    manifest.write_text("./images/val/0.png\n./images/val/1.png\n")
    data = source / "data.yaml"
    data.write_text(
        yaml.safe_dump(
            {
                "path": ".",
                "train": "images/train",
                "val": manifest.name,
                "names": {0: "square", 1: "circle"},
                "nc": 2,
            }
        )
    )
    return {
        "root": str(root),
        "name": "shapes",
        "data": str(data),
        "model": "scratch",
        "dynamic_onnx": True,
        "export_onnx": True,
        "train_args": {
            "imgsz": 64,
            "batch": 2,
            "workers": int(os.environ.get("VL_TRAIN_TEST_WORKERS", "0")),
            "device": device,
            "epochs": 2,
            "seed": 23,
        },
    }


def execute(config):
    events = []
    training.run(config, lambda kind, **data: events.append((kind, data)))
    assert events[-1][0] == "trained"
    return events[-1][1], events


class IndependentTrainingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.threads = torch.get_num_threads()
        torch.set_num_threads(1)

    @classmethod
    def tearDownClass(cls):
        torch.set_num_threads(cls.threads)

    def test_idle_gpu_selects_available_memory_and_cpu_fallback(self):
        with (
            patch.object(torch.cuda, "is_available", return_value=True),
            patch.object(torch.cuda, "device_count", return_value=3),
            patch.object(
                torch.cuda, "mem_get_info", side_effect=[(200, 400), RuntimeError("unavailable"), (300, 400)]
            ),
        ):
            self.assertEqual(training._device("-1"), torch.device("cuda:2"))
        with patch.object(torch.cuda, "is_available", return_value=False):
            self.assertEqual(training._device(-1), torch.device("cpu"))
            with self.assertRaisesRegex(ValueError, "unavailable"):
                training._device(0)

    def test_files_labels_and_letterbox(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cfg = make_fixture(root)
            data = Path(cfg["data"])
            descriptor = yaml.safe_load(data.read_text())
            names = training._class_names(descriptor)
            self.assertEqual(names, ["square", "circle"])
            val = training._split_images(data.parent, descriptor, "val")
            ds = training.BoxDataset(val, len(names), 64)
            frame, targets = ds[0]
            self.assertEqual(tuple(frame.shape), (3, 64, 64))
            self.assertAlmostEqual(float(frame[0, 0, 0]), 114 / 255, places=6)
            np.testing.assert_allclose(targets[0].numpy(), [0, 17 / 80, 0.45, 0.2, 0.2], atol=1e-6)
            label = data.parent / "labels/val/0.txt"
            for invalid in ["2 .5 .5 .2 .2", "0 nan .5 .2 .2", "0 .95 .5 .2 .2", "0 .5 .5 .2 .2 .3 .3 .4 .4"]:
                label.write_text(invalid)
                with self.assertRaises(ValueError):
                    training.BoxDataset(val, len(names), 64)
            label.unlink()
            self.assertEqual(training.BoxDataset(val, len(names), 64)[0][1].shape, (0, 5))

    def test_training_augmentation_moves_boxes_and_preserves_cached_labels(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(make_fixture(Path(folder))["data"])
            descriptor = yaml.safe_load(data.read_text())
            paths = training._split_images(data.parent, descriptor, "train")
            plain = training.BoxDataset(paths, 2, 64)
            flipped = training.BoxDataset(paths, 2, 64, {"fliplr": 1., "flipud": 1.})
            image, boxes = plain[0]
            mirror, mirrored_boxes = flipped[0]
            torch.testing.assert_close(mirror, image.flip((1, 2)))
            torch.testing.assert_close(mirrored_boxes[:, 1:3], 1 - boxes[:, 1:3])
            torch.testing.assert_close(mirrored_boxes[:, [0, 3, 4]], boxes[:, [0, 3, 4]])
            torch.testing.assert_close(flipped[0][1], mirrored_boxes)

    def test_augmentation_clips_visible_boxes_and_keeps_labeled_examples(self):
        canvas = Image.new("RGB", (64, 64), (200, 150, 100))
        target = torch.tensor([[0, .8, .5, .2, .2]], dtype=torch.float32)
        with patch.object(training.random, "uniform", side_effect=[0, .15625, 0]):
            shifted, clipped = training._augment_sample(canvas, target.clone(), {"translate": .25})
        torch.testing.assert_close(clipped, torch.tensor([[0, .928125, .5, .14375, .2]]))
        self.assertEqual(shifted.getpixel((2, 25)), (114, 114, 114))
        with patch.object(training.random, "uniform", side_effect=[0, .5, 0]):
            original, retained = training._augment_sample(canvas, target.clone(), {"translate": .5})
        self.assertIs(original, canvas)
        torch.testing.assert_close(retained, target)

    def test_validation_ap_is_ranked_and_class_aware(self):
        targets = np.array([[0, 0.5, 0.5, 0.25, 0.25]], dtype="float32")
        raw = np.array([[32], [32], [16], [16], [0.8], [0.1]], dtype="float32")
        metrics = training.BoxMetrics(2)
        metrics.record(raw, targets, 64)
        self.assertEqual(metrics.result()[training.MAP], 1.0)
        # A higher-confidence false positive appears on a separate background image.
        raw[4] = 0.95
        metrics.record(raw, np.empty((0, 5)), 64)
        self.assertEqual(metrics.result()[training.MAP], 0.5)
        metrics = training.BoxMetrics(2)
        raw[5] = 1.0
        metrics.record(raw, targets, 64)
        self.assertEqual(metrics.result()[training.MAP50], 0.0)
        # A smaller centered square matches at IoU .50 but misses stricter thresholds.
        raw[5] = 0.1
        raw[2:4] = 13
        metrics = training.BoxMetrics(2)
        metrics.record(raw, targets, 64)
        result = metrics.result()
        self.assertEqual(result[training.MAP50], 1.0)
        self.assertAlmostEqual(result[training.MAP], 0.4)

    def test_scratch_checkpoint_onnx_and_warm_start(self):
        import onnxruntime as ort

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = make_fixture(root, os.environ.get("VL_TRAIN_TEST_DEVICE", "cpu"))
            completed, events = execute(config)
            self.assertTrue(completed["onnx_validated"])
            epoch_events = [event for kind, event in events if kind == "training-progress"]
            self.assertEqual(len(epoch_events), 2)
            with (Path(completed["run"]) / "results.csv").open() as stream:
                results = list(csv.DictReader(stream))
            self.assertEqual(len(results), 2)
            self.assertEqual(float(results[-1][training.MAP]), epoch_events[-1]["metrics"][training.MAP])
            checkpoint = torch.load(completed["checkpoint"], weights_only=True, map_location="cpu")
            self.assertEqual(checkpoint["names"], ["square", "circle"])
            self.assertEqual(checkpoint["format"], training.FORMAT)
            self.assertTrue(checkpoint["state_dict"])
            model = ort.InferenceSession(completed["onnx"], providers=["CPUExecutionProvider"])
            (value,) = model.run(None, {"images": np.ones((1, 3, 96, 64), dtype=np.float32)})
            self.assertEqual(value.shape[:2], (1, 6))
            self.assertTrue(np.isfinite(value).all())
            config.update(model=completed["checkpoint"], export_onnx=False)
            config["train_args"]["epochs"] = 1
            second, _ = execute(config)
            self.assertNotIn("onnx", second)
            self.assertNotEqual(completed["checkpoint"], second["checkpoint"])
            changed = torch.load(second["checkpoint"], map_location="cpu", weights_only=True)["state_dict"]
            self.assertTrue(
                any(not torch.equal(changed[key], v) for key, v in checkpoint["state_dict"].items())
            )
            data = Path(config["data"])
            descriptor = yaml.safe_load(data.read_text())
            descriptor["names"] = ["circle", "square"]
            data.write_text(yaml.safe_dump(descriptor))
            with self.assertRaisesRegex(ValueError, "class names and order"):
                execute(config)

    def test_export_failure_does_not_publish_partial_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cfg = make_fixture(root)
            cfg["train_args"]["epochs"] = 1
            with (
                patch("independent_training._check_export", side_effect=ValueError("test failure")),
                self.assertRaisesRegex(ValueError, "test failure"),
            ):
                execute(cfg)
            self.assertEqual(list((root / "models").iterdir()), [])
            self.assertEqual(list((root / "training/runs").iterdir()), [])

    def test_seed_reproduces_cpu_weights_and_validation_metrics(self):
        with tempfile.TemporaryDirectory() as folder:
            config = make_fixture(Path(folder))
            config.update(export_onnx=False)
            config["train_args"].update(epochs=1, workers=0, fliplr=.5, hsv_v=.2, translate=.1, scale=.2)
            first, _ = execute(config)
            second, _ = execute(config)
            first_weights = torch.load(first["checkpoint"], map_location="cpu", weights_only=True)
            second_weights = torch.load(second["checkpoint"], map_location="cpu", weights_only=True)
            self.assertEqual(first_weights["metrics"], second_weights["metrics"])
            for name, value in first_weights["state_dict"].items():
                self.assertTrue(torch.equal(value, second_weights["state_dict"][name]), name)


if __name__ == "__main__":
    unittest.main()
