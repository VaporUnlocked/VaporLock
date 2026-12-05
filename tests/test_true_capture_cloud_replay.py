"""Exercise actual .cloud inference, authenticated pipe and native dataset output on a synthetic video."""
import json
import os
from pathlib import Path
from queue import Empty
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def write_model(path):
    import numpy as np
    from cloud_sdk.config import ModelConfig, weight_shapes
    from cloud_sdk.format import _write_container

    config = ModelConfig(input_size=64, channels=16, vertices=16, roi_size=4)
    shapes = weight_shapes(config)
    weights = {name: np.zeros(shape, dtype='<f4') for name, shape in shapes.items()}
    # One channel copies a bright pixel through the detector's three strided convolutions.
    # Learned residuals and wrapper displacements are zero in this synthetic checkpoint.
    for name in ('conv1.weight', 'conv2.weight', 'conv3.weight'):
        weights[name][0, 0, 1, 1] = 1.
    weights['objectness.weight'][0, 0, 0, 0] = 10.
    weights['objectness.bias'][0] = -5.
    directory, parts, offset = [], [], 0
    for name, array in sorted(weights.items()):
        part = array.tobytes()
        directory.append(dict(name=name, shape=list(array.shape), dtype='<f4', offset=offset, nbytes=len(part)))
        parts.append(part)
        offset += len(part)
    _write_container(path, dict(architecture=config.architecture, config=config.to_dict(),
                                metadata=dict(synthetic=True), tensors=directory), parts)


def write_video(path):
    import cv2
    import numpy as np
    stream = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), 30., (64, 64))
    if not stream.isOpened():
        raise RuntimeError("The fixture video encoder could not open.")
    try:
        for i in range(120):
            phase = i // 10 % 3
            x = (16, 32, 40)[phase]
            pixels = np.full((64, 64, 3), 14, dtype=np.uint8)
            pixels[29:36, x-3:x+4] = (248, 170, 248)[phase]
            stream.write(pixels)
    finally:
        stream.release()


def worker_ready(child):
    deadline = time.monotonic() + 40.
    while time.monotonic() < deadline:
        try:
            event = child.events.get_nowait()
        except Empty:
            if child.poll() is not None:
                raise RuntimeError(child.failure or "Worker exited before .cloud model readiness.")
            time.sleep(.01)
            continue
        if event['type'] == 'ready':
            return event
        if event['type'] == 'error':
            raise RuntimeError(event['message'])
    raise RuntimeError("Timed out waiting for .cloud model readiness.")


@unittest.skipUnless(os.name == 'nt' and os.environ.get('VL_TRUE_CAPTURE_ENGINE'),
                     'Requires a compiled Windows engine and the source .cloud CPU runtime')
class CloudTrueCaptureReplayTests(unittest.TestCase):
    def test_real_worker_saves_only_eligible_paired_frames(self):
        import numpy as np
        from PIL import Image
        dependencies = [str(ROOT/'ui'), str(ROOT/'cloud_source'/'4.0.0'/'runtime_sdk')]
        with patch.object(sys, 'path', dependencies + sys.path), tempfile.TemporaryDirectory() as tmp:
            from cloud_access import edition
            from cloud_dependencies import command
            from cloud_process import OwnedChild
            root = Path(tmp)
            model, video, dest = root/'spot.cloud', root/'spot.mp4', root/'captures'/'true detect'
            # The production worker verifies the SDK's executable-file inventory on import.
            with patch.object(sys, 'dont_write_bytecode', True):
                write_model(model)
            write_video(video)
            pipe = f'VaporLock.Cloud.{edition()}.{secrets.token_hex(16)}'
            child = OwnedChild(command(), cwd=ROOT, wall_seconds=75)
            try:
                child.send(dict(operation='inference', model=str(model), device='cpu', backend='ort', native_pipe=pipe))
                ready = worker_ready(child)
                self.assertEqual(ready['pid'], child.process.pid)
                args = [os.environ['VL_TRUE_CAPTURE_ENGINE'], '--headless', '--observe-only', '--no-dataset',
                        '--no-preview', '--no-event-action', '--provider', 'cpu', '--model', str(model),
                        '--video-file', str(video), '--cloud-pipe', pipe, '--cloud-worker-pid', str(ready['pid']),
                        '--confidence', '.999', '--true-capture', str(dest)]
                with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT) as process:
                    try:
                        child.send(dict(command='client', pid=process.pid))
                        output = process.communicate(timeout=35)[0]
                    finally:
                        if process.poll() is None:
                            process.kill()
                            process.wait(5)
                    self.assertEqual(process.returncode, 0, output[-2400:])
                self.assertEqual(child.process.wait(timeout=10), 0)
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.process.wait(timeout=5)
                child.close()
            images = sorted((dest/'images').glob('*.png'))
            self.assertGreater(len(images), 2, output[-3000:])
            self.assertEqual((dest/'classes.txt').read_text().splitlines(), ['player'])
            self.assertEqual({p.stem for p in images}, {p.stem for p in (dest/'labels').glob('*.txt')})
            seen = set()
            for image in images:
                with Image.open(image) as saved:
                    pixels = np.asarray(saved.convert('RGB'))
                self.assertEqual(pixels.shape, (64, 64, 3))
                x = max((16, 32, 40), key=lambda at: int(pixels[32, at, 0]))
                # Confidence from the same saved RGB pixels; a medium mark is below the 95% gate.
                score = 1 / (1 + np.exp(-(float(pixels[32, x, 0])/255.*10.-5.)))
                self.assertGreaterEqual(score, .95)
                seen.add(x)
                lines = (dest/'labels'/(image.stem+'.txt')).read_text().splitlines()
                self.assertEqual(len(lines), 1)
                cls, *box = lines[0].split()
                self.assertEqual(cls, '0')
                np.testing.assert_allclose(list(map(float,box)), np.array([x+4,36,32,32])/64., atol=.001)
            self.assertEqual(seen, {16,40})
            stats = [json.loads(line) for line in output.splitlines() if line.startswith(b'{')]
            self.assertFalse(any(row.get('true_capture_errors',0) for row in stats))
            if os.environ.get('VL_PRINT_CAPTURE_EVIDENCE'):
                print(f'{len(images)} saved PNG/YOLO pairs, both spot positions, zero medium-confidence frames.')


if __name__ == '__main__':
    unittest.main()
