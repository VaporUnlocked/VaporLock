"""One local ABCurves numerical stream over bounded binary standard pipes."""
from __future__ import annotations

import math
import os
from pathlib import Path
import struct
import sys


VERSION = 1
RESET, STEP, CLOSE = 1, 2, 3
OK, ERROR, CLOSED = 0, 1, 2
REQUEST = struct.Struct('<IIQ6d')
RESPONSE = struct.Struct('<IIQdd')
MAX_GAP_US = 100_000
MAX_PERIOD_US = 1_000_000
MAX_TIMESTAMP_US = (1 << 63) - 1
VENDOR = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1])) / 'third_party' / 'abcurves'


def _pair(values, *, positive=False):
    pair = tuple(float(v) for v in values)
    if len(pair) != 2 or not all(math.isfinite(v) and (not positive or v > 0) for v in pair):
        raise ValueError('Expected a finite coordinate pair')
    return pair


class MotionStream:
    """Reconcile integer device execution with the planner's absolute path.

    The engine passes the previous accepted command exactly once. Proposed
    displacement is the current planned position minus actual accepted motion,
    so fractional rounding remains a debt instead of silently losing distance.
    Ordinary clipping keeps this absolute reference trajectory; the next actual
    receipt accounts for every unsent count. The upstream planner's own history
    remains its reference path, not a reconstruction of physical device motion.
    The engine must RESET after a rejected write, target replacement, release,
    a reached settle zone, or a disabled output interval. Resets discard every
    pending sample. Any extra motion combined into the accepted report must be
    included exactly once, using the same un-inverted coordinate convention.
    """

    def __init__(self, planner=None):
        if planner is None:
            # Set these before numerical libraries load. The helper owns one CPU
            # stream and should not create idle worker pools beside inference.
            for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
                os.environ[name] = '1'
            sys.path.insert(0, str(VENDOR))
            from abcurves import ContinuousPlanner
            planner = ContinuousPlanner(
                assets=VENDOR / 'models' / 'continuous', seed=7,
                backend='onnx', kernel_backend='numpy', prewarm=True,
            )
        self.planner = planner
        self.reset()

    def reset(self, expected_period_us=0):
        if type(expected_period_us) is not int or not 0 <= expected_period_us <= MAX_PERIOD_US:
            raise ValueError('Invalid nominal output period')
        self.planner.reset(initial_xy=(0., 0.), seed=7)
        self.expected_period_us = expected_period_us
        self.max_gap_us = max(MAX_GAP_US, 2 * expected_period_us)
        self.executed = (0., 0.)
        self.scales = None
        self.last_time_us = None
        self.origin_us = 0
        self.started = False

    @staticmethod
    def _common(point, scales):
        return _pair((point[0] * scales[0], -point[1] * scales[1]))

    def step(self, time_us, error, accepted, scales):
        if type(time_us) is not int or not 0 <= time_us <= MAX_TIMESTAMP_US:
            raise ValueError('Invalid stream timestamp')
        error, accepted = _pair(error), _pair(accepted)
        scales = _pair(scales, positive=True)
        if self.last_time_us is not None and time_us < self.last_time_us:
            raise ValueError('Stream clock moved backwards')
        if self.scales is not None and scales != self.scales:
            raise ValueError('Reset before changing the coordinate scale')
        if not self.started and accepted != (0., 0.):
            raise ValueError('A fresh stream cannot acknowledge prior output')

        # A stalled producer must never compress old movement into one command.
        # Rebase to this receipt and return stationary motion for the interval.
        if self.last_time_us is not None and time_us - self.last_time_us >= self.max_gap_us:
            self.reset(self.expected_period_us)
            self.origin_us = time_us
            accepted = (0., 0.)

        self.executed = _pair((self.executed[0] + accepted[0], self.executed[1] + accepted[1]))
        self.scales = scales
        local_us = time_us - self.origin_us
        target = self._common((self.executed[0] + error[0], self.executed[1] + error[1]), scales)
        # The first target was available at stream creation. Later receipts can
        # affect only future samples under the upstream causal timing contract.
        self.planner.update_target(target, timestamp_us=local_us)
        if not self.started:
            self.started = True
            self.last_time_us = time_us
            if local_us:
                self.origin_us = time_us
                self.planner.reset(initial_xy=(0., 0.), seed=7)
                self.planner.update_target(target, timestamp_us=0)
            return (0., 0.)
        points = self.planner.advance(local_us)['xy']
        self.last_time_us = time_us
        if not len(points):
            return (0., 0.)
        planned = points[-1]
        return _pair((planned[0] / scales[0] - self.executed[0],
                      -planned[1] / scales[1] - self.executed[1]))


def _read_request(stream):
    data = bytearray()
    while len(data) < REQUEST.size:
        chunk = stream.read(REQUEST.size - len(data))
        if not chunk:
            if data:
                raise ValueError('Incomplete motion request')
            return None
        data.extend(chunk)
    return REQUEST.unpack(data)


def _reply(stream, status, at=0, point=(0., 0.)):
    stream.write(RESPONSE.pack(VERSION, status, at, *point))
    stream.flush()


def serve(incoming, outgoing, *, factory=MotionStream):
    try:
        motion = factory()
        _reply(outgoing, OK)
        while True:
            request = _read_request(incoming)
            if request is None:
                return 0
            version, operation, at, x, y, ax, ay, sx, sy = request
            if version != VERSION:
                raise ValueError('Unsupported motion protocol')
            if operation == RESET:
                # Version 1 RESET's formerly unused timestamp optionally carries
                # the nominal output period. Zero keeps the original 100 ms
                # stale threshold; deliberately slow output must still advance.
                motion.reset(at)
                _reply(outgoing, OK)
            elif operation == STEP:
                _reply(outgoing, OK, at, motion.step(at, (x, y), (ax, ay), (sx, sy)))
            elif operation == CLOSE:
                _reply(outgoing, CLOSED)
                return 0
            else:
                raise ValueError('Unknown motion operation')
    except BrokenPipeError:
        return 1
    except Exception as error:
        try:
            _reply(outgoing, ERROR)
        except (BrokenPipeError, OSError):
            pass
        # Keep diagnostics outside the binary channel and do not expose paths.
        print('ABCurves motion stopped (' + type(error).__name__ + ').', file=sys.stderr, flush=True)
        return 1


def main():
    if len(sys.argv) != 1:
        return 2
    if os.name == 'nt':
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    return serve(sys.stdin.buffer, sys.stdout.buffer)


if __name__ == '__main__':
    raise SystemExit(main())
