"""Integration coverage for multi-model annotation on separate ONNX Runtime sessions."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

UI = Path(__file__).resolve().parents[1] / 'ui'


def write_detector(path, names, rows, *, side=16, batch=1):
    """A fixed-output ONNX detector with a real, typed image input and per-model metadata."""
    import onnx
    from onnx import TensorProto, helper

    image = helper.make_tensor_value_info('input', TensorProto.FLOAT, [batch, 3, side, side])
    shape = [batch, len(rows), 6]
    output = helper.make_tensor_value_info('detections', TensorProto.FLOAT, shape)
    tensor = helper.make_tensor('fixed_predictions', TensorProto.FLOAT, shape,
                                [value for _ in range(batch) for row in rows for value in row])
    graph = helper.make_graph([helper.make_node('Identity', ['fixed_predictions'], ['detections'])],
                              'annotation-fixture', [image], [output], [tensor])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid('', 13)], ir_version=9)
    helper.set_model_props(model, {'end2end': 'true', 'names': repr(names)})
    onnx.checker.check_model(model)
    onnx.save_model(model, path)
    return path


@unittest.skipUnless(sys.platform == 'win32' and all(importlib.util.find_spec(dep)
                     for dep in ('onnx', 'onnxruntime', 'PIL', 'numpy')), 'Windows ONNX annotation worker required')
class EnsembleWorkerTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dataset = self.root / 'dataset'
        self.images = self.dataset / 'images'
        self.images.mkdir(parents=True)
        self.labels = self.dataset / 'labels'
        for i in range(3):
            with Image.new('RGB', (16, 16), (i * 80, 50, 110)) as image:
                image.save(self.images / f'source-{i}.png')
        (self.dataset / 'classes.txt').write_text('vehicle\nperson\n', encoding='utf-8')
        self.primary = write_detector(self.root / 'first.onnx', ['person'], [[4, 4, 12, 12, .9, 0]])
        self.secondary = write_detector(self.root / 'second.onnx', ['vehicle', 'person'],
            [[8, 8, 24, 24, .8, 1]], side=32, batch=2)

    def job(self, models, *flags, returns=0):
        args = [sys.executable, '-B', str(UI / 'dataset_worker.py'), 'annotate', '--provider', 'cpu',
                '--dataset', str(self.dataset), '--model', str(models[0]), '--batch-size', '2']
        for model in models[1:]:
            args.extend(['--additional-model', str(model)])
        result = subprocess.run(args + list(flags), capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(result.returncode, returns, result.stdout + result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]

    def test_each_matching_run_votes_with_shared_class_names_and_different_shapes(self):
        # The third model finds a smaller object in the middle of the frame.
        third = write_detector(self.root / 'third.onnx', ['vehicle'], [[7, 1, 9, 3, .99, 0]])
        events = self.job([self.primary, self.secondary, third], '--passes', '12')
        self.assertEqual(len([event for event in events if event['type'] == 'provider']), 3)
        self.assertEqual([event['effective'] for event in events if event['type'] == 'annotation_batch'], [1, 2, 1])
        runs = [(event['current'], event['pass_current']) for event in events
                if event['type'] == 'annotation_stage' and event.get('stage') == 'annotating']
        self.assertEqual(runs, [(image, run) for image in (1, 3) for run in range(1, 37)])
        review = json.loads((self.dataset / '.vaporlock-review.json').read_text(encoding='utf-8'))
        for name in self.images.glob('*.png'):
            row = (self.labels / (name.stem + '.txt')).read_text().split()
            self.assertEqual(row, ['1', '0.500000', '0.500000', '0.500000', '0.500000'])
            evidence = review['annotation_evidence']['images/' + name.name]
            self.assertEqual(evidence['support'], [24])
            self.assertEqual(evidence['required'], 22)
            self.assertTrue(evidence['rejected'])
        self.assertEqual((self.dataset / 'classes.txt').read_text().splitlines(), ['vehicle', 'person'])

    def test_two_models_require_two_runs_each_and_reject_duplicate_copy(self):
        additional = write_detector(self.root / 'other.onnx', ['vehicle'], [[7, 1, 9, 3, .99, 0]])
        events = self.job([self.primary, additional], '--passes', '1')
        for counts in [event for event in events if event['type'] in ('started', 'complete')]:
            self.assertEqual((counts['requested_runs_per_model'], counts['runs_per_model'],
                              counts['passes_per_image'], counts['required_votes']), (1, 2, 4, 2))
        label = self.labels / 'source-0.txt'
        self.assertEqual({int(line.split()[0]) for line in label.read_text().splitlines()}, {0, 1})
        original_label = label.read_bytes()
        duplicate = self.root / 'renamed.onnx'
        shutil.copyfile(self.primary, duplicate)
        bad = self.job([self.primary, duplicate], '--passes', '1', '--replace', returns=1)
        self.assertIn('each model only once', bad[-1]['message'])
        self.assertEqual(label.read_bytes(), original_label)

    @unittest.skipUnless(importlib.util.find_spec('torch'), 'Requires the independent detector training runtime')
    def test_three_exported_vaporlock_detectors_record_nine_votes_per_box(self):
        import math
        import torch
        from unittest.mock import patch
        with patch.object(sys, 'path', [str(UI), *sys.path]):
            from independent_detector import Detector, STRIDES, export_onnx
        models = []
        for i in range(3):
            torch.manual_seed(10)
            model = Detector(2).eval()
            # Centered geometry is symmetric under the annotation worker's flipped pass.
            with torch.no_grad():
                for level, (stride, head) in enumerate(zip(STRIDES, model.heads)):
                    head[-1].weight.zero_()
                    head[-1].bias.zero_()
                    head[-1].bias[2:4].fill_(math.log(8/(4*stride)))
                    head[-1].bias[4:].fill_(-10.)
                    if level > 0:
                        head[-1].bias[4+(2-level)] = 7.+i
            models.append(export_onnx(model,self.root/f'vl-{i}.onnx',['person','vehicle'],32))
        digests = [sha256(path.read_bytes()).hexdigest() for path in models]
        self.assertEqual(len(set(digests)),3)
        events = self.job(models, '--passes','1','--confidence','.95','--expected-model-sha256',digests[0],
                          '--expected-additional-model-sha256',digests[1],'--expected-additional-model-sha256',digests[2])
        self.assertEqual(len([e for e in events if e['type']=='provider']),3)
        complete = next(e for e in events if e['type']=='complete')
        self.assertEqual((complete['runs_per_model'],complete['passes_per_image'],complete['required_votes']), (3,9,6))
        review = json.loads((self.dataset/'.vaporlock-review.json').read_text(encoding='utf-8'))
        self.assertEqual((self.dataset/'classes.txt').read_text().splitlines(),['vehicle','person'])
        for image in self.images.glob('*.png'):
            rows = [line.split() for line in (self.labels/(image.stem+'.txt')).read_text().splitlines()]
            geometry = {(int(cls), *map(float,coords)) for cls,*coords in rows}
            expected = {(0,x,y,.25,.25) for x in (.25,.75) for y in (.25,.75)}
            self.assertEqual(geometry,expected|{(1,.5,.5,.25,.25)})
            evidence = review['annotation_evidence']['images/'+image.name]
            self.assertEqual(evidence['support'],[9]*5)
            self.assertEqual(evidence['required'],6)
            self.assertFalse(evidence['rejected'])

    def test_three_models_accept_six_individual_hits_and_reject_five_at_minimum_runs(self):
        import onnx
        from onnx import TensorProto, helper
        from PIL import Image

        # A borderline-gray image clears confidence on runs 1 and 2. Run 3
        # reduces exposure and drops it below threshold. A white image clears
        # all three. Duplicate predictions from this model cannot add votes.
        for name, color in [('source-0', 142), ('source-1', 255), ('source-2', 0)]:
            with Image.new('RGB', (16, 16), (color, color, color)) as image:
                image.save(self.images / f'{name}.png')
        second = self.root / 'brightness.onnx'
        image = helper.make_tensor_value_info('input', TensorProto.FLOAT, [1, 3, 16, 16])
        output = helper.make_tensor_value_info('detections', TensorProto.FLOAT, [1, 2, 6])
        tensors = [helper.make_tensor('box', TensorProto.FLOAT, [4], [4, 4, 12, 12]),
                   helper.make_tensor('class', TensorProto.FLOAT, [1], [0]),
                   helper.make_tensor('shape', TensorProto.INT64, [3], [1, 1, 6])]
        nodes = [helper.make_node('ReduceMean', ['input'], ['score'], axes=[1, 2, 3], keepdims=0),
                 helper.make_node('Concat', ['box', 'score', 'class'], ['row'], axis=0),
                 helper.make_node('Reshape', ['row', 'shape'], ['first']),
                 helper.make_node('Concat', ['first', 'first'], ['detections'], axis=1)]
        model = helper.make_model(helper.make_graph(nodes, 'brightness', [image], [output], tensors),
                                  opset_imports=[helper.make_opsetid('', 13)], ir_version=9)
        helper.set_model_props(model, {'end2end': 'true', 'names': "['person']"})
        onnx.save_model(model, second)
        third = write_detector(self.root / 'third.onnx', ['person'], [[4, 4, 12, 12, .1, 0]])

        events = self.job([self.primary, second, third], '--passes', '1')
        for counts in [event for event in events if event['type'] in ('started', 'complete')]:
            self.assertEqual((counts['requested_runs_per_model'], counts['runs_per_model'],
                              counts['passes_per_image'], counts['required_votes']), (1, 3, 9, 6))
        for i in range(1, 4):
            self.assertEqual([event['pass_current'] for event in events if event['type'] == 'annotation_stage'
                              and event.get('current') == i], list(range(1, 10)))
        evidence = json.loads((self.dataset / '.vaporlock-review.json').read_text())['annotation_evidence']
        self.assertFalse((self.labels / 'source-0.txt').read_bytes())
        self.assertEqual([r['votes'] for r in evidence['images/source-0.png']['rejected']], [5])
        self.assertEqual(len((self.labels / 'source-1.txt').read_bytes().splitlines()), 1)
        self.assertEqual(evidence['images/source-1.png']['support'], [6])
        self.assertEqual(evidence['images/source-1.png']['rejected'], [])

    def test_cancelling_mid_job_leaves_originals_and_no_partial_labels(self):
        from unittest.mock import patch
        with patch.object(sys, 'path', [str(UI), *sys.path]):
            import dataset_worker
            from dataset_storage import dataset_lock
            args = dataset_worker.command_parser().parse_args(['annotate', '--provider', 'cpu', '--dataset',
                str(self.dataset), '--model', str(self.primary), '--additional-model', str(self.secondary),
                '--batch-size', '2', '--passes', '3'])
            cancelled = False

            def cancel_after_first_group(event, **payload):
                nonlocal cancelled
                if event == 'progress' and payload['current'] == 2:
                    cancelled = True

            def check_cancel():
                if cancelled:
                    raise InterruptedError('Stopped between image batches')

            args.check_cancel = check_cancel
            with patch.object(dataset_worker, 'emit', cancel_after_first_group), dataset_lock(self.dataset):
                with self.assertRaisesRegex(InterruptedError, 'between image batches'):
                    dataset_worker.run_annotation(args)
        self.assertFalse(self.labels.exists())
        self.assertFalse((self.dataset / '.vaporlock-review.json').exists())
        self.assertEqual((self.dataset / 'classes.txt').read_text().splitlines(), ['vehicle', 'person'])

    def test_external_onnx_weights_define_votes_and_preview_identity(self):
        import onnx
        from onnx import numpy_helper
        from unittest.mock import patch

        def external_model(directory, row):
            directory.mkdir()
            path = write_detector(directory / 'model.onnx', ['person'], [row])
            model = onnx.load(path)
            init = model.graph.initializer[0]
            init.CopyFrom(numpy_helper.from_array(numpy_helper.to_array(init), init.name))
            onnx.save_model(model, path, save_as_external_data=True, location='weights.bin', size_threshold=0)
            return path

        first = external_model(self.root / 'external-a', [4, 4, 12, 12, .9, 0])
        second = external_model(self.root / 'external-b', [6, 1, 10, 3, .95, 0])
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertNotEqual(first.with_name('weights.bin').read_bytes(), second.with_name('weights.bin').read_bytes())
        with patch.object(sys, 'path', [str(UI), *sys.path]):
            from annotation_model_identity import held_annotation_model_hashes
            with held_annotation_model_hashes([first, second]) as hashes:
                self.assertNotEqual(hashes[0], hashes[1])
                with self.assertRaises(PermissionError):
                    second.with_name('weights.bin').open('r+b').close()
        flags = ['--expected-model-sha256', hashes[0], '--expected-additional-model-sha256', hashes[1]]
        self.job([first, second], '--passes', '1', *flags)
        original = (self.labels / 'source-0.txt').read_bytes()
        self.assertEqual(len(original.splitlines()), 2)

        fresh = external_model(self.root / 'new-weights', [7, 1, 9, 3, .91, 0])
        shutil.copyfile(fresh.with_name('weights.bin'), second.with_name('weights.bin'))
        failed = self.job([first, second], '--passes', '1', '--replace', *flags, returns=1)
        self.assertIn('model changed', failed[-1]['message'])
        self.assertEqual((self.labels / 'source-0.txt').read_bytes(), original)

        shutil.copyfile(first.with_name('weights.bin'), second.with_name('weights.bin'))
        bad = self.job([first, second], '--passes', '1', '--replace', returns=1)
        self.assertIn('each model only once', bad[-1]['message'])

    def test_secondary_identity_failure_leaves_all_inputs_untouched(self):
        self.labels.mkdir()
        label = self.labels / 'source-0.txt'
        label.write_bytes(b'0 .5 .5 .25 .25\n')
        def dataset_contents():
            return {file: file.read_bytes() for file in self.dataset.rglob('*')
                    if file.is_file() and file.name != '.vaporlock-work.lock'}
        original = dataset_contents()
        bad = self.job([self.primary, self.secondary], '--passes', '2', '--replace',
                       '--expected-model-sha256', sha256(self.primary.read_bytes()).hexdigest(),
                       '--expected-additional-model-sha256', '0' * 64, returns=1)
        self.assertIn('second.onnx', bad[-1]['message'])
        self.assertEqual(original, dataset_contents())
        broken = self.root / 'broken.onnx'
        broken.write_bytes(b'bad model')
        self.job([self.primary, broken], '--passes', '2', '--replace', returns=1)
        self.assertEqual(original, dataset_contents())


if __name__ == '__main__':
    unittest.main()

