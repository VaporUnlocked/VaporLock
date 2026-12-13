"""Offline ABCurves inference, execution feedback, and pipe contract checks."""
from hashlib import sha256
from io import BytesIO, StringIO
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'ui'))
import abcurves_worker as worker


class ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import numpy
            import onnxruntime
        except ImportError:
            raise unittest.SkipTest('NumPy and CPU ONNX Runtime are required')
        cls.motion = worker.MotionStream()

    def setUp(self):
        self.motion.reset()

    def path(self, goal, ticks=48, scales=(1., 1.)):
        actual = [0., 0.]
        accepted = (0., 0.)
        result = []
        self.motion.step(0, goal, accepted, scales)
        for index in range(1, ticks + 1):
            target = goal if index < ticks // 2 else (goal[0] + 20., goal[1] - 12.)
            point = self.motion.step(index * 8000, (target[0] - actual[0], target[1] - actual[1]),
                                     accepted, scales)
            self.assertTrue(all(map(math.isfinite, point)))
            accepted = tuple(float(round(v)) for v in point)
            for axis in (0, 1):
                actual[axis] += accepted[axis]
            result.append(point)
        return result

    def test_vendored_runtime_and_models_match_the_pinned_upstream(self):
        provenance = json.loads((worker.VENDOR / 'UPSTREAM.json').read_text(encoding='utf-8'))
        self.assertEqual(provenance['commit'], 'e197441f8d343d3b4a4069c7cae20764d0953d15')
        self.assertEqual(provenance['license'], 'MIT')
        for entry in provenance['files']:
            data = (worker.VENDOR / entry['path']).read_bytes()
            self.assertEqual(len(data), entry['bytes'])
            self.assertEqual(sha256(data).hexdigest(), entry['sha256'])

    def test_actual_model_retains_state_for_changing_targets_and_resets_reproducibly(self):
        first = self.path((120., 35.))
        self.assertTrue(any(x or y for x, y in first))
        self.motion.reset()
        self.assertEqual(first, self.path((120., 35.)))
        self.motion.reset()
        second = self.path((-90., -40.), scales=(1.4, .8))
        self.assertNotEqual(first, second)

    def test_gap_and_cancel_discard_old_pending_output(self):
        self.path((400., -150.), ticks=20)
        stopped = self.motion.step(500_000, (-90., 50.), (8., -4.), (1., 1.))
        self.assertEqual(stopped, (0., 0.))
        self.assertEqual(self.motion.executed, (0., 0.))
        self.assertEqual(self.motion.planner.current_xy.tolist(), [0., 0.])
        self.motion.reset()
        self.assertEqual(self.motion.step(0, (0., 0.), (0., 0.), (1., 1.)), (0., 0.))
        for time in (8000, 16000, 24000):
            self.assertEqual(self.motion.step(time, (0., 0.), (0., 0.), (1., 1.)), (0., 0.))

    def test_clipped_and_combined_receipts_track_one_absolute_reference(self):
        # The real upstream model keeps its numerical reference path. Bounded
        # execution and other combined motion alter only the outstanding debt,
        # and must not restart the model's learned initial stationary interval.
        reference = worker.MotionStream()
        goal = (350., -120.)
        actual = [0., 0.]
        accepted = (0., 0.)
        nonzero = 0
        self.motion.step(0, goal, accepted, (1., 1.))
        reference.step(0, goal, (0., 0.), (1., 1.))
        for index in range(1, 129):
            point = self.motion.step(index * 8000,
                                     (goal[0] - actual[0], goal[1] - actual[1]),
                                     accepted, (1., 1.))
            planned = reference.step(index * 8000, goal, (0., 0.), (1., 1.))
            self.assertEqual(tuple(self.motion.executed), tuple(actual))
            for axis in (0, 1):
                self.assertAlmostEqual(point[axis] + actual[axis], planned[axis], places=9)
            # Native max-step clipping and integer quantization, with occasional
            # extra accepted vertical motion such as a separate compensation.
            accepted = (float(max(-1, min(1, round(point[0])))),
                        float(max(-1, min(1, round(point[1])))) + (1. if index % 7 == 0 else 0.))
            nonzero += bool(point[0] or point[1])
            for axis in (0, 1):
                actual[axis] += accepted[axis]
        self.assertGreater(nonzero, 0)
        self.assertGreater(abs(actual[0]), 0)
        self.motion.reset()
        self.assertEqual(self.motion.step(0, (-30., 10.), (0., 0.), (1., 1.)), (0., 0.))
        self.assertEqual(self.motion.executed, (0., 0.))

    def test_invalid_or_stale_step_is_rejected(self):
        self.motion.step(0, (100., 20.), (0., 0.), (1., 1.))
        self.motion.step(8000, (100., 20.), (0., 0.), (1., 1.))
        for at, error, accepted, scale in (
            (0, (100., 20.), (0., 0.), (1., 1.)),
            (9000, (float('nan'), 20.), (0., 0.), (1., 1.)),
            (9000, (100., 20.), (float('inf'), 0.), (1., 1.)),
            (9000, (100., 20.), (0., 0.), (0., 1.)),
            (9000, (100., 20.), (0., 0.), (2., 1.)),
            (2**64 - 1, (100., 20.), (0., 0.), (1., 1.)),
        ):
            with self.subTest(at=at, scale=scale), self.assertRaises(ValueError):
                self.motion.step(at, error, accepted, scale)

    def test_one_hertz_stream_advances_and_preserves_its_configured_stale_budget(self):
        self.motion.reset(1_000_000)
        self.assertEqual(self.motion.max_gap_us, 2_000_000)
        goal = (200., 50.)
        self.motion.step(0, goal, (0., 0.), (1., 1.))
        point = self.motion.step(1_000_000, goal, (0., 0.), (1., 1.))
        self.assertTrue(all(map(math.isfinite, point)))
        self.assertTrue(any(point), 'A valid 1 Hz stream kept restarting before movement')
        self.assertEqual(self.motion.planner.now_us, 1_000_000)
        self.assertEqual(self.motion.step(3_000_000, (-50., 20.), (2., 1.), (1., 1.)), (0., 0.))
        self.assertEqual(self.motion.max_gap_us, 2_000_000)
        self.assertEqual(self.motion.executed, (0., 0.))
        self.motion.step(4_000_000, (-50., 20.), (0., 0.), (1., 1.))
        self.assertEqual(self.motion.planner.now_us, 1_000_000)
        for period in (-1, 1_000_001, 1.5, True):
            with self.subTest(period=period), self.assertRaises(ValueError):
                self.motion.reset(period)

    def test_binary_handshake_steps_and_close(self):
        request = lambda operation, at=0: worker.REQUEST.pack(1, operation, at, 100., 20., 0., 0., 1., 1.)
        incoming = BytesIO(request(worker.RESET) + request(worker.STEP) + request(worker.STEP, 8000)
                           + request(worker.CLOSE))
        outgoing = BytesIO()
        self.assertEqual(worker.serve(incoming, outgoing, factory=lambda: self.motion), 0)
        replies = list(worker.RESPONSE.iter_unpack(outgoing.getvalue()))
        self.assertEqual([(r[0], r[1], r[2]) for r in replies],
                         [(1, 0, 0), (1, 0, 0), (1, 0, 0), (1, 0, 8000), (1, 2, 0)])
        self.assertTrue(all(math.isfinite(v) for reply in replies for v in reply[3:]))

    def test_reset_wire_period_is_validated_and_does_not_change_reply_timestamp(self):
        frame = lambda period: worker.REQUEST.pack(1, worker.RESET, period, *([0.] * 6))
        outgoing = BytesIO()
        self.assertEqual(worker.serve(BytesIO(frame(1_000_000)), outgoing, factory=lambda: self.motion), 0)
        self.assertEqual(list(worker.RESPONSE.iter_unpack(outgoing.getvalue())),
                         [(1, worker.OK, 0, 0., 0.), (1, worker.OK, 0, 0., 0.)])
        self.assertEqual(self.motion.max_gap_us, 2_000_000)
        outgoing = BytesIO()
        with patch('sys.stderr', StringIO()):
            self.assertEqual(worker.serve(BytesIO(frame(1_000_001)), outgoing, factory=lambda: self.motion), 1)
        self.assertEqual(list(worker.RESPONSE.iter_unpack(outgoing.getvalue()))[-1],
                         (1, worker.ERROR, 0, 0., 0.))

    def test_actual_helper_process_uses_only_binary_stdout(self):
        frames = [worker.REQUEST.pack(1, worker.RESET, 0, *([0.] * 6))]
        for stamp in range(0, 513_000, 8000):
            frames.append(worker.REQUEST.pack(1, worker.STEP, stamp, 100., 25., 0., 0., 1., 1.))
        frames.append(worker.REQUEST.pack(1, worker.CLOSE, 0, *([0.] * 6)))
        process = subprocess.run([sys.executable, '-B', str(ROOT / 'ui' / 'abcurves_worker.py')],
                                 input=b''.join(frames), capture_output=True, timeout=30)
        self.assertEqual(process.returncode, 0, process.stderr.decode(errors='replace'))
        replies = list(worker.RESPONSE.iter_unpack(process.stdout))
        self.assertEqual(len(replies), len(frames) + 1)
        self.assertEqual(replies[0], (1, worker.OK, 0, 0., 0.))
        self.assertEqual(replies[-1], (1, worker.CLOSED, 0, 0., 0.))
        self.assertTrue(any(x or y for _, status, at, x, y in replies if status == worker.OK))

    def test_bad_frame_exits_with_an_error_and_zero_motion(self):
        for frame in (b'partial', worker.REQUEST.pack(1, 99, 0, *([0.] * 6)),
                      worker.REQUEST.pack(2, worker.STEP, 0, *([0.] * 6))):
            incoming, outgoing = BytesIO(frame), BytesIO()
            with patch('sys.stderr', StringIO()):
                code = worker.serve(incoming, outgoing, factory=lambda: self.motion)
            self.assertEqual(code, 1)
            replies = list(worker.RESPONSE.iter_unpack(outgoing.getvalue()))
            self.assertEqual(replies[-1], (1, worker.ERROR, 0, 0., 0.))

    def test_missing_or_changed_assets_never_return_ready(self):
        with tempfile.TemporaryDirectory() as temp:
            absent = Path(temp) / 'missing'
            incoming, outgoing, error = BytesIO(), BytesIO(), StringIO()
            with patch.object(worker, 'VENDOR', absent), patch('sys.stderr', error):
                self.assertEqual(worker.serve(incoming, outgoing), 1)
            self.assertEqual(list(worker.RESPONSE.iter_unpack(outgoing.getvalue())), [(1, worker.ERROR, 0, 0., 0.)])
            self.assertNotIn(str(absent), error.getvalue())
            assets = Path(temp) / 'continuous'
            shutil.copytree(worker.VENDOR / 'models' / 'continuous', assets)
            weights = assets / 'weights.npz'
            weights.write_bytes(b'changed')
            from abcurves import ContinuousPlanner
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                ContinuousPlanner(assets=assets, backend='onnx', kernel_backend='numpy')


if __name__ == '__main__':
    unittest.main()
