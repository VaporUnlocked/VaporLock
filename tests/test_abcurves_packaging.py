"""Verify licensed asset boundaries and a self-contained numerical helper."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import abcurves_assets as assets
import build_community_bundle as builder
import export_public_source as exporter
import package_community_release as packager


class AssetBoundaryTests(unittest.TestCase):
    def vendor(self, root):
        target = root / 'third_party/abcurves'
        shutil.copytree(ROOT / 'third_party/abcurves', target,
                        ignore=shutil.ignore_patterns('__pycache__'))
        return target

    def test_source_export_includes_exact_pinned_models_but_no_extra_models_or_recordings(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            vendor = self.vendor(root)
            for name in ('models/continuous/private.onnx', 'data/customer.csv', 'sample/demo.json'):
                path = vendor / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'not distributable')
            selected = dict(exporter.select_files(root))
            self.assertEqual(set(selected), assets.SOURCE_MEMBERS)
            self.assertEqual(len([name for name in selected if name.endswith(('.onnx', '.npz'))]), 7)
            self.assertFalse(exporter.allowed('models/customer.onnx'))

    def test_changed_model_and_self_rewritten_receipt_are_rejected(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            vendor = self.vendor(root)
            model = vendor / 'models/continuous/motor.onnx'
            model.write_bytes(b'replaced')
            with self.assertRaisesRegex(exporter.ExportError, 'asset identity differs'):
                exporter.select_files(root)
            receipt = json.loads((vendor / 'UPSTREAM.json').read_bytes())
            entry = next(row for row in receipt['files'] if row['path'] == 'models/continuous/motor.onnx')
            entry.update(bytes=8, sha256=hashlib.sha256(b'replaced').hexdigest())
            (vendor / 'UPSTREAM.json').write_text(json.dumps(receipt))
            with self.assertRaisesRegex(exporter.ExportError, 'pinned upstream receipt differs'):
                exporter.select_files(root)

    def test_asset_stage_is_an_independent_verified_snapshot(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            vendor = self.vendor(root)
            output = root / 'work'
            with patch.object(builder, 'ROOT', root):
                target, rows = builder.stage_motion_assets(output)
            self.assertEqual(assets.verified_assets(target), rows)
            (vendor / 'models/continuous/brake.onnx').write_bytes(b'changed later')
            self.assertEqual(assets.verified_assets(target), rows)
            with patch.object(builder, 'ROOT', root), self.assertRaisesRegex(ValueError, 'asset identity'):
                builder.stage_motion_assets(root / 'second')

    def test_release_rejects_changed_helper_or_missing_notices(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'app').mkdir()
            helper = root / 'app/VaporLockMotionTools.exe'
            helper.write_bytes(b'inert package fixture')
            upstream = root / 'information/third-party/abcurves'
            upstream.mkdir(parents=True)
            for name in ('UPSTREAM.json', 'LICENSE', 'DATASET_LICENSE.md'):
                shutil.copyfile(ROOT / 'third_party/abcurves' / name, upstream / name)
            notices = root / 'information/third-party/motion-licenses'
            for name in ('numpy/LICENSE.txt', 'onnxruntime/LICENSE', 'onnxruntime/ThirdPartyNotices.txt'):
                path = notices / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'notice fixture')
            receipt = {'schema_version': 1, 'upstream_commit': assets.COMMIT,
                       'assets': assets.verified_assets(ROOT / 'third_party/abcurves'),
                       'executable': builder.record(helper)}
            (root / 'app/MOTION_BUILD.json').write_text(json.dumps(receipt))
            packager.verify_motion_package(root)
            helper.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'helper build identity'):
                packager.verify_motion_package(root)
            helper.write_bytes(b'inert package fixture')
            (upstream / 'LICENSE').write_bytes(b'altered notice')
            with self.assertRaisesRegex(ValueError, 'upstream notice'):
                packager.verify_motion_package(root)


class FrozenMotionTests(unittest.TestCase):
    def test_frozen_helper_advances_with_one_second_nominal_output_period(self):
        helper = ROOT / 'build/abcurves-motion/VaporLockMotionTools.exe'
        if not helper.is_file():
            self.skipTest('Build the optional motion helper to run its frozen protocol test')
        request = struct.Struct('<IIQ6d')
        response = struct.Struct('<IIQdd')
        frames = [request.pack(1, 1, 1_000_000, *([0.] * 6))]
        frames += [request.pack(1, 2, at, 100., 25., 0., 0., 1., 1.)
                   for at in (0, 1_000_000, 2_000_000, 3_000_000)]
        frames.append(request.pack(1, 3, 0, *([0.] * 6)))
        with TemporaryDirectory() as temp:
            run = subprocess.run([str(helper)], input=b''.join(frames), capture_output=True,
                                 cwd=temp, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr.decode(errors='replace'))
        self.assertEqual(run.stderr, b'')
        replies = list(response.iter_unpack(run.stdout))
        self.assertEqual(len(replies), len(frames) + 1)
        self.assertEqual([row[2] for row in replies[2:-1]], [0, 1_000_000, 2_000_000, 3_000_000])
        self.assertTrue(all(row[:2] == (1, 0) for row in replies[:-1]))
        self.assertEqual(replies[-1], (1, 2, 0, 0., 0.))
        self.assertTrue(all(math.isfinite(v) for row in replies for v in row[3:]))
        self.assertTrue(any(x or y for _, _, at, x, y in replies if at >= 1_000_000))

    def test_frozen_helper_runs_without_python_or_repository_in_working_directory(self):
        helper = ROOT / 'build/abcurves-motion/VaporLockMotionTools.exe'
        if not helper.is_file():
            self.skipTest('Build the optional motion helper to run its frozen protocol test')
        request = struct.Struct('<IIQ6d')
        response = struct.Struct('<IIQdd')
        frames = [request.pack(1, 1, 0, *([0.] * 6))]
        frames += [request.pack(1, 2, at, 100., 25., 0., 0., 1., 1.)
                   for at in range(0, 513_000, 8_000)]
        frames += [request.pack(1, 1, 0, *([0.] * 6)),
                   request.pack(1, 2, 0, 0., 0., 0., 0., 1., 1.),
                   request.pack(1, 3, 0, *([0.] * 6))]
        environment = {key: value for key, value in os.environ.items()
                       if key.upper() not in ('PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV')}
        environment['PATH'] = str(Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32')
        with TemporaryDirectory() as temp:
            run = subprocess.run([str(helper)], input=b''.join(frames), capture_output=True,
                                 cwd=temp, env=environment, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr.decode(errors='replace'))
        self.assertEqual(run.stderr, b'')
        replies = list(response.iter_unpack(run.stdout))
        self.assertEqual(len(replies), len(frames) + 1)
        self.assertEqual(replies[0], (1, 0, 0, 0., 0.))
        self.assertEqual(replies[-1], (1, 2, 0, 0., 0.))
        self.assertEqual(replies[-2], (1, 0, 0, 0., 0.))
        self.assertTrue(all(math.isfinite(v) for row in replies for v in row[3:]))
        self.assertTrue(any(x or y for _, status, _, x, y in replies if status == 0))


if __name__ == '__main__':
    unittest.main()
