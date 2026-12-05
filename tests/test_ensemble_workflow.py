"""Multi-model preview, platform apply and display-only review evidence."""

import contextlib
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))


class EnsembleReviewTests(unittest.TestCase):
    def test_review_shows_only_geometry_for_the_current_image_and_labels(self):
        from dataset_review_priority import vote_review_boxes
        from annotation_review import content_approval

        label = b'0 .5 .5 .25 .25\n'
        image_hash = sha256(b'image').hexdigest()
        evidence = dict(content_approval(image_hash, label), mode='pass-vote', models=3, runs=3, required=6,
                        rejected=[dict(class_id=2, votes=5, box=[2, 4, 12, 16]),
                                  dict(class_id=0, votes=1, box=[0, 0, 18, 20])])
        self.assertEqual(vote_review_boxes(evidence, image_hash, label, 16, 16),
                         [(2, 5, 9, .125, .25, .75, 1.)])
        self.assertEqual(vote_review_boxes(evidence, image_hash, b'', 16, 16), [])
        self.assertEqual(vote_review_boxes(evidence, 'f' * 64, label, 16, 16), [])


@unittest.skipUnless(sys.platform == 'win32' and all(importlib.util.find_spec(m)
                     for m in ('onnxruntime', 'onnx', 'xxhash', 'PIL')),
                     'Local ONNX and annotation dependencies are unavailable')
class EnsemblePlatformTests(unittest.TestCase):
    def test_preview_and_apply_submit_only_boxes_with_enough_matching_runs(self):
        from argparse import Namespace
        from PIL import Image
        import xxhash
        from dataset_worker import command_parser, run_annotation
        from test_ensemble_worker import write_detector
        from ultralytics_annotation import apply_preview, preview

        with io.BytesIO() as buffer:
            Image.new('RGB', (16, 16)).save(buffer, 'PNG')
            frame = buffer.getvalue()

        class Platform:
            image_id = '1' * 24
            target = dict(owner='team', dataset='objects', id='2' * 24,
                          classNames=['mug', 'book'], task='detect')
            labels = []

            def dataset(self, owner, dataset):
                return self.target

            def images(self, target, limit):
                yield dict(id=self.image_id, imageUrl='fixture')

            def full_image(self, target, image_id):
                return (dict(hash=xxhash.xxh3_128_hexdigest(frame), width=16, height=16,
                             extension='png', split='train'), self.labels)

            def download(self, url):
                return frame

            def set_labels(self, image_id, labels, **kwargs):
                self.labels = labels
                return labels

            def close(self):
                pass

        platform = Platform()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mug = [4, 1, 12, 7, .9, 0]
            models = [
                write_detector(root / 'a.onnx', ['mug', 'book'], [mug]),
                write_detector(root / 'b.onnx', ['book', 'mug'], [[*mug[:4], .88, 1]]),
                write_detector(root / 'c.onnx', ['mug', 'book'], [[4, 10, 12, 15, .96, 1]]),
            ]
            args = command_parser().parse_args(['platform-preview', '--dataset', str(root),
                '--model', str(models[0]), '--additional-model', str(models[1]), '--additional-model',
                str(models[2]), '--owner', 'team', '--cloud-dataset', 'objects', '--options-fingerprint',
                'test-selection', '--provider', 'cpu', '--passes', '3'])
            with contextlib.redirect_stdout(io.StringIO()):
                folder = preview(args, '', run_annotation, client_factory=lambda _: platform)
            receipt = (folder / 'platform-preview.json').read_bytes()
            plan = json.loads(receipt)
            self.assertEqual(platform.labels, [])
            self.assertEqual(plan['modelSHA256s'], [sha256(p.read_bytes()).hexdigest() for p in models])
            self.assertEqual([plan['settings'][key] for key in ('runsPerModel', 'totalRuns', 'requiredVotes')],
                             [3, 9, 6])
            self.assertEqual(plan['records'][0]['labelCount'], 1)
            apply = Namespace(dataset=folder, options_fingerprint='test-selection',
                              plan_sha256=sha256(receipt).hexdigest())
            self.assertEqual(apply_preview(apply, '', client_factory=lambda _: platform), 0)
            self.assertEqual(platform.labels, [dict(classId=0, bbox=[.5, .25, .5, .375])])

    @unittest.skipUnless(importlib.util.find_spec('PySide6'), 'Requires the Control Desk')
    def test_review_of_a_missed_import_preserves_its_export_and_saved_label(self):
        from PIL import Image
        from dataset_worker import command_parser, run_annotation, run_package
        from test_control_desk import control_desk
        from test_ensemble_worker import write_detector

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dataset = root / 'dataset'
            for name in ('images', 'labels'):
                (dataset / name).mkdir(parents=True)
            image = dataset / 'images' / 'sample.png'
            Image.new('RGB', (16, 16)).save(image)
            label = dataset / 'labels' / 'sample.txt'
            imported = b'0 .75 .75 .125 .125\r\n'
            label.write_bytes(imported)
            (dataset / 'classes.txt').write_text('mug\n', encoding='utf-8')
            models = [write_detector(root / f'{i}.onnx', ['mug'], [[4, 1, 12, 7, score, 0]])
                      for i, score in enumerate((.9, .1, .2))]
            args = command_parser().parse_args(['annotate', '--dataset', str(dataset), '--model',
                str(models[0]), '--additional-model', str(models[1]), '--additional-model', str(models[2]),
                '--passes', '1', '--provider', 'cpu', '--replace'])
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_annotation(args), 0)
            manifest = json.loads((dataset / '.vaporlock-review.json').read_bytes())
            self.assertNotIn('images/sample.png', manifest.get('annotation_evidence', {}))
            self.assertEqual(manifest['annotation_observations']['images/sample.png']['rejected'][0]['votes'], 3)
            with control_desk(root) as (_app, desk), patch.object(desk, 'dataset_root_for_tools', return_value=dataset):
                desk.refresh_dataset_review(image)
                canvas = desk.dataset_review_preview
                self.assertEqual(len(canvas.annotations()), 1)
                self.assertEqual(len(canvas.vote_boxes), 1)
                self.assertEqual(canvas.vote_boxes[0][:3], (0, 3, 9))
                canvas.grab()  # Exercise the paint path with the disputed box visible.
                self.assertEqual(label.read_bytes(), imported)
            package = command_parser().parse_args(['package', '--dataset', str(dataset), '--output', str(root / 'exports')])
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(run_package(package), 0)
            receipt = json.loads(output.getvalue().splitlines()[-1])
            self.assertEqual(receipt['imported'], 1)
            with ZipFile(receipt['archive']) as archive:
                label_entry, = (name for name in archive.namelist() if name.startswith('labels/'))
                self.assertEqual(archive.read(label_entry), imported)
