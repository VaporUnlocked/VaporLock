"""Exercise review policy through the real dataset worker and ZIP exporter."""

from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

UI = Path(__file__).resolve().parents[1] / 'ui'
POSITIVE = b'0 0.50 0.50 0.25 0.25\n'


@unittest.skipUnless(all(importlib.util.find_spec(m) for m in ('PIL', 'onnxruntime', 'numpy')),
                     'Local annotation worker dependencies are unavailable')
class AnnotationExportTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.dataset = self.root / 'dataset'
        (self.dataset / 'images').mkdir(parents=True)
        (self.dataset / 'labels').mkdir()
        (self.dataset / 'classes.txt').write_text('object\n', encoding='utf-8')
        self.manifest = self.dataset / '.vaporlock-review.json'

    def image(self, name, label=None, *, bright_right=False):
        from PIL import Image
        path = self.dataset / 'images' / f'{name}.png'
        with Image.new('RGB', (16, 16)) as image:
            if bright_right:
                image.paste((255, 255, 255), (8, 0, 16, 16))
            image.save(path)
        if label is not None:
            self.label(name).write_bytes(label)
        return path

    def label(self, name):
        return self.dataset / 'labels' / f'{name}.txt'

    def approval(self, name):
        return {
            'imageSHA256': sha256((self.dataset / 'images' / f'{name}.png').read_bytes()).hexdigest(),
            'labelSHA256': sha256(self.label(name).read_bytes()).hexdigest(),
        }

    def write_review(self, review):
        self.manifest.write_text(json.dumps(review), encoding='utf-8')

    def run_job(self, operation, *flags):
        command = [sys.executable, '-B', str(UI / 'dataset_worker.py'), operation,
                   '--dataset', str(self.dataset), *map(str, flags)]
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout.splitlines()[-1])

    def package(self, *flags):
        result = self.run_job('package', '--output', self.root / 'exports', *flags)
        with ZipFile(result['archive']) as packed:
            labels = {Path(path).stem: packed.read(path) for path in packed.namelist() if path.startswith('labels/')}
        return result, labels

    def test_only_current_approvals_authorize_background_and_imported_labels_export(self):
        for name in ('imported', 'changed_label', 'changed_image', 'legacy', 'rejected', 'stable', 'disagreement'):
            self.image(name, POSITIVE)
        self.image('blank', b'')
        self.image('approved_background', b'')
        self.image('unlabeled')
        self.image('malformed', b'0 NaN 0.5 0.1 0.1\n')
        approved = ('approved_background', 'changed_label', 'changed_image')
        self.write_review({
            'decisions': {'images/rejected.png': 'rejected',
                          **{f'images/{name}.png': 'accepted' for name in approved + ('legacy',)}},
            'approvals': {f'images/{name}.png': self.approval(name) for name in approved},
            'annotation_evidence': {
                'images/stable.png': dict(self.approval('stable'), signals=[], views=2, support=[2]),
                'images/disagreement.png': dict(self.approval('disagreement'), signals=['uncertain'], views=2, support=[1]),
            },
        })
        self.label('changed_label').write_bytes(b'')
        self.image('changed_image', bright_right=True)
        result, labels = self.package()
        self.assertEqual(labels, {'imported': POSITIVE, 'approved_background': b''})
        self.assertEqual((result['imported'], result['reviewed'], result['background']), (1, 1, 1))

        result, labels = self.package('--include-provisional')
        self.assertEqual(labels, {'imported': POSITIVE, 'approved_background': b'', 'stable': POSITIVE})
        self.assertEqual(result['provisional'], 1)
        self.label('stable').write_bytes(b'0 .4 .4 .2 .2\n')
        _, labels = self.package('--include-provisional')
        self.assertNotIn('stable', labels)


    @unittest.skipUnless(importlib.util.find_spec('onnx'), 'ONNX fixture tools are unavailable')
    def test_real_cpu_annotation_retains_later_view_and_never_removes_misses(self):
        import onnx
        from onnx import TensorProto, helper

        # The fixture's top-left red pixel sets confidence, so the asymmetric
        # sample produces a detection only when the annotation pass mirrors it.
        model_path = self.root / 'fixture.onnx'
        data = helper.make_tensor_value_info('image', TensorProto.FLOAT, [1, 3, 16, 16])
        result = helper.make_tensor_value_info('detections', TensorProto.FLOAT, [1, 1, 6])
        tensors = [
            helper.make_tensor('flat', TensorProto.INT64, [1], [768]),
            helper.make_tensor('index', TensorProto.INT64, [1], [0]),
            helper.make_tensor('box', TensorProto.FLOAT, [4], [2., 2., 8., 8.]),
            helper.make_tensor('class', TensorProto.FLOAT, [1], [0.]),
            helper.make_tensor('output', TensorProto.INT64, [3], [1, 1, 6]),
        ]
        nodes = [
            helper.make_node('Reshape', ['image', 'flat'], ['pixels']),
            helper.make_node('Gather', ['pixels', 'index'], ['score']),
            helper.make_node('Concat', ['box', 'score', 'class'], ['values'], axis=0),
            helper.make_node('Reshape', ['values', 'output'], ['detections']),
        ]
        graph = helper.make_graph(nodes, 'mirrored-view', [data], [result], tensors)
        model = helper.make_model(graph, opset_imports=[helper.make_opsetid('', 13)], ir_version=9)
        helper.set_model_props(model, {'end2end': 'true', 'names': '{0: "object"}'})
        onnx.checker.check_model(model)
        onnx.save_model(model, model_path)
        miss = self.image('miss')
        self.image('later', bright_right=True)
        self.image('imported', POSITIVE)
        self.image('reviewed', POSITIVE, bright_right=True)
        self.write_review({
            'decisions': {'images/reviewed.png': 'accepted'},
            'approvals': {'images/reviewed.png': self.approval('reviewed')},
        })

        outcome = self.run_job('annotate', '--replace', '--passes', '2', '--provider', 'cpu',
                               '--model', model_path, '--delete-unannotated')
        self.assertEqual(outcome['removed'], 0)
        self.assertTrue(miss.is_file())
        self.assertEqual(self.label('reviewed').read_bytes(), POSITIVE)
        self.assertEqual(self.label('imported').read_bytes(), POSITIVE)
        self.assertTrue(self.label('later').read_bytes().strip())
        review = json.loads(self.manifest.read_text(encoding='utf-8'))
        evidence = review['annotation_evidence']
        self.assertIn('disagreement', evidence['images/later.png']['signals'])
        self.assertEqual(evidence['images/later.png']['support'], [1])
        _, labels = self.package('--include-provisional')
        self.assertEqual(labels, {'imported': POSITIVE, 'reviewed': POSITIVE})

        review['decisions']['images/later.png'] = 'accepted'
        review['approvals']['images/later.png'] = self.approval('later')
        self.write_review(review)
        _, labels = self.package()
        self.assertIn('later', labels)
        self.label('later').write_bytes(b'')
        _, labels = self.package('--include-provisional')
        self.assertNotIn('later', labels)
