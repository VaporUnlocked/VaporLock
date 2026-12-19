"""Exercise the packaged engine contract with video pixels that determine the model's box."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest


def write_fixture(root):
    import cv2
    import numpy as np
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    video = root / 'lights.mp4'
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'mp4v'), 30., (64, 64))
    if not writer.isOpened():
        raise RuntimeError('Could not encode the test video.')
    try:
        for i in range(120):
            writer.write(np.full((64, 64, 3), 235 if i % 8 < 4 else 18, np.uint8))
    finally:
        writer.release()
    # Vary only X of the second box with scene brightness. That lets the test
    # detect labels paired to an earlier/later frame even on the GPU provider.
    def array(name, data):
        return numpy_helper.from_array(np.asarray(data, dtype=np.float32), name=name)
    rows = [[[4, 4, 20, 20, .95, 1], [28, 32, 36, 48, .99, 0], [4, 40, 16, 56, .949, 2]]]
    shifts = [[[0]*6, [16, 0, 16, 0, 0, 0], [0]*6]]
    ops = [helper.make_node('ReduceMean', ['input'], ['mean'], axes=[1, 2, 3], keepdims=0),
           helper.make_node('Greater', ['mean', 'threshold'], ['bright']),
           helper.make_node('Cast', ['bright'], ['float_bright'], to=TensorProto.FLOAT),
           helper.make_node('Mul', ['float_bright', 'shifts'], ['offsets']),
           helper.make_node('Add', ['boxes', 'offsets'], ['detections'])]
    graph = helper.make_graph(ops, 'brightness-and-box',
        [helper.make_tensor_value_info('input', TensorProto.FLOAT, [1, 3, 64, 64])],
        [helper.make_tensor_value_info('detections', TensorProto.FLOAT, [1, 3, 6])],
        [array('boxes', rows), array('shifts', shifts), array('threshold', [.5])])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid('', 13)], ir_version=9)
    helper.set_model_props(model, {'end2end': 'true', 'names': "{0:'lamp',1:'frame',2:'below'}"})
    onnx.checker.check_model(model)
    path = root / 'fixture.onnx'
    onnx.save(model, path)
    return video, path


@unittest.skipUnless(os.environ.get('VL_TRUE_CAPTURE_ENGINE') and
                     all(importlib.util.find_spec(dep) for dep in ('onnx','cv2','numpy','PIL')),
                     'Requires a native Windows engine and ONNX/video test tools')
class TrueCaptureReplayTests(unittest.TestCase):
    def command(self, model, video, dest):
        return [os.environ['VL_TRUE_CAPTURE_ENGINE'], '--headless', '--observe-only', '--no-dataset',
                '--no-preview', '--no-event-action', '--provider', os.environ.get('VL_TRUE_CAPTURE_PROVIDER','cpu'),
                '--model', str(model), '--video-file', str(video), '--confidence', '.999',
                '--require-native-pixels', '--true-capture', str(dest)]

    def test_native_video_detections_match_each_saved_image(self):
        from PIL import Image
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, model = write_fixture(root)
            dest = root/'captures'/'true detect'
            args = self.command(model, video, dest) + ['--privacy-masks', '7500 0 10000 2500']
            result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=45)
            self.assertEqual(result.returncode, 0, (result.stdout+result.stderr)[-2500:])
            images = sorted((dest/'images').glob('*.png'))
            self.assertGreaterEqual(len(images), 3, result.stdout[-3000:])
            self.assertLessEqual(len(images), 37)
            names = (dest/'classes.txt').read_text(encoding='utf-8-sig').splitlines()
            self.assertEqual({f.stem for f in images}, {f.stem for f in (dest/'labels').glob('*.txt')})
            seen = set()
            for path in images:
                with Image.open(path) as image:
                    self.assertEqual(image.size, (64,64))
                    pixels = np.asarray(image.convert('RGB')).astype(float)
                self.assertEqual(pixels[:16, 48:].max(), 0, 'hidden screen area leaked into the saved PNG')
                clean = pixels[16:, :]
                self.assertLess(float(clean.max()-clean.min()), 8., 'unexpected drawing on saved frame')
                bright = pixels.mean() > 128.
                seen.add(bright)
                rows = [(names[int(label)], tuple(map(float, box))) for label, *box in
                        (line.split() for line in (dest/'labels'/(path.stem+'.txt')).read_text().splitlines())]
                self.assertCountEqual([name for name, _ in rows], ['frame','lamp'])
                np.testing.assert_allclose(dict(rows)['frame'], np.array([12,12,16,16])/64., atol=1e-5)
                np.testing.assert_allclose(dict(rows)['lamp'], np.array([48 if bright else 32,40,8,16])/64., atol=1e-5)
            self.assertEqual(seen, {True,False})
            stats = [json.loads(line) for line in result.stdout.splitlines() if line.startswith(b'{')]
            self.assertTrue(any(row.get('true_capture_saved',0) for row in stats))
            self.assertFalse(any(row.get('true_capture_errors',0) for row in stats))

    def test_live_enable_and_disable_without_restarting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, model = write_fixture(root)
            dest = root/'captures'/'true detect'
            args = self.command(model, video, dest) + ['--true-capture-disabled']
            phase, settled, after = 'disabled', None, []
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace') as proc:
                timer = threading.Timer(45, proc.kill)
                timer.start()
                try:
                    for line in proc.stdout:
                        if not line.startswith('{'):
                            continue
                        row = json.loads(line)
                        count = row.get('true_capture_saved')
                        if count is None or not row.get('inference_total'):
                            continue
                        if phase == 'disabled':
                            self.assertEqual(count, 0)
                            self.assertFalse(dest.exists())
                            proc.stdin.write('true_capture_enabled\t1\t1\n')
                            proc.stdin.flush()
                            phase = 'enabled'
                        elif phase == 'enabled' and count >= 2:
                            proc.stdin.write('true_capture_enabled\t0\t2\n')
                            proc.stdin.flush()
                            phase = 'draining'
                            settled = row['uptime_seconds'] + .5
                        elif phase == 'draining' and row['uptime_seconds'] >= settled:
                            after.append(count)
                finally:
                    if proc.poll() is None:
                        proc.wait(timeout=5)
                    timer.cancel()
            self.assertEqual(proc.returncode, 0)
            self.assertGreaterEqual(len(after), 2)
            self.assertEqual(len(set(after)), 1)
            self.assertEqual(len(list((dest/'images').glob('*.png'))), after[-1])


if __name__ == '__main__':
    unittest.main()
