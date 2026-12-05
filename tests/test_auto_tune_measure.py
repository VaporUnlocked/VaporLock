"""No game, desktop capture, physical controller or input injection required."""

from dataclasses import replace
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
import auto_tune_measure as measure


class CameraMeasurementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(420)
        cls.wall = rng.integers(0, 255, (240, 480), dtype=np.uint8)

    def test_scale_and_delay_from_unseen_motion(self):
        pulses = []
        times = np.arange(-.075, .201, .0125)
        for axis, counts in measure.PROBES:
            delta = -round(counts * (.72 if axis else .9))
            moved = np.roll(self.wall, delta, axis=1-axis)
            frames = [self.wall if t < .035 else moved for t in times]
            pulses.append(measure.analyze_pulse(axis, counts, 0., times, frames))
        result = measure.fit_measurements(pulses)
        self.assertAlmostEqual(result['delay_ms'], 37.5, places=2)
        self.assertAlmostEqual(result['input_units_per_pixel_x'], 14/13, places=2)
        self.assertAlmostEqual(result['input_units_per_pixel_y'], 1.4, places=2)
        self.assertEqual(result['heldout_samples'], 4)
        opposite = [replace(p, pixels=-p.pixels) if p.axis == 1 else p for p in pulses]
        inverted = measure.fit_measurements(opposite)
        self.assertTrue(inverted['inverted_y'])
        self.assertFalse(inverted['inverted_x'])
        self.assertEqual(inverted['input_units_per_pixel_y'], result['input_units_per_pixel_y'])
        invalid = pulses.copy()
        invalid[-1] = replace(invalid[-1], pixels=6)
        with self.assertRaisesRegex(measure.MeasurementError, 'independent Y'):
            measure.fit_measurements(invalid)

    def test_no_motion_and_featureless_wall_rejected(self):
        for image in (self.wall, np.zeros_like(self.wall)):
            times=np.linspace(-.1, .2, 16)
            with self.assertRaises(measure.MeasurementError):
                measure.analyze_pulse(0,14,0,times,[image]*len(times))

    def test_movement_on_wrong_axis_rejected(self):
        times = np.linspace(-.1, .2, 16)
        moved = np.roll(self.wall, (-13,-15),axis=(0,1))
        with self.assertRaisesRegex(measure.MeasurementError, 'other axis'):
            measure.analyze_pulse(0,14,0,times,[self.wall if t < .04 else moved for t in times])

    def test_pixel_reader_keeps_native_pixels_on_padded_scanlines(self):
        from PySide6.QtGui import QImage, QColor
        image = QImage(195, 128, QImage.Format.Format_RGB32)
        image.fill(QColor(100,100,100))
        image.setPixelColor(194,127,QColor(220,220,220))
        window = object.__new__(measure._PracticeWindow)
        with patch('crosshair_reference.capture_desktop_pixels',return_value=image) as capture:
            pixels = window.frame((-900,0,195,128))
        capture.assert_called_once_with(-900,0,195,128)
        self.assertEqual(pixels.shape, (128,195))
        self.assertEqual(int(pixels[-1,-1]),220)
        self.assertEqual(int(pixels[0,0]),100)

    def test_left_press_focus_loss_and_release_prevent_input(self):
        cancel = threading.Event()
        window = object.__new__(measure._PracticeWindow)
        window.hwnd = 473
        window.pid = 42
        window.user = Mock()
        def owner(window_handle, owner_pid):
            owner_pid._obj.value = window.pid
            return 71
        window.user.GetWindowThreadProcessId.side_effect = owner
        for front, held, left in ((473,True,True),(474,True,False),(473,False,False)):
            window.user.GetForegroundWindow.return_value = front
            window.user.GetAsyncKeyState.side_effect = lambda k: 0x8000 if {1:left,2:held}.get(k,False) else 0
            with self.assertRaises(measure.MeasurementError):
                window.move(0,14,cancel)
        cancel.set()
        with self.assertRaisesRegex(measure.MeasurementError,'cancelled'):
            window.move(0,14,cancel)
        window.user.SendInput.assert_not_called()

    def test_unsupported_transports_do_not_open_window_or_capture(self):
        with patch.object(measure, '_PracticeWindow') as window:
            with self.assertRaisesRegex(measure.MeasurementError,'no verified'):
                measure.run_measurement(SimpleNamespace(output_transport='virtual-mouse'),1,2,threading.Event(),print)
            window.assert_not_called()


class StickMeasurementTests(unittest.TestCase):
    def fixtures(self):
        ts = np.arange(0, 18., .0125)
        # Repeated horizontal and vertical sweeps separated by a neutral dwell.
        turn = ts % 4.0
        stick = np.zeros((len(ts),2))
        for axis in (0,1):
            t = turn - 2*axis
            mask = (t>0)&(t<1.7)
            stick[mask,axis]=.73*np.sin(2*np.pi*t[mask]/1.7)
        pair_t = np.arange(.23, 17.9, .05)
        response=np.column_stack([np.interp(pair_t-.05,ts,stick[:,axis]) for axis in (0,1)])
        speed=np.sign(response)*np.maximum(0.,(np.abs(response)-.15)/.85)*[310,220]
        return ts,stick,np.column_stack((pair_t,speed))

    def test_physical_stick_fit_verifies_separate_sweeps(self):
        ts,stick,pairs=self.fixtures()
        result=measure.fit_stick_measurements(ts,stick,pairs)
        self.assertEqual(result['type'],'physical-stick')
        self.assertEqual(result['controller_output_deadzone'], .15)
        self.assertAlmostEqual(result['turn_rate_x'],310.)
        self.assertAlmostEqual(result['turn_rate_y'],220.)
        self.assertAlmostEqual(result['delay_ms'],50.)
        self.assertLess(result['heldout_relative_error'],.01)
        self.assertNotIn('input_units_per_pixel_x',result)

    def test_inconsistent_holdout_or_one_axis_only_rejected(self):
        ts,stick,pairs=self.fixtures()
        broken=pairs.copy()
        broken[broken[:,0]>12,2]*=-.7
        with self.assertRaisesRegex(measure.MeasurementError, 'independent stick'):
            measure.fit_stick_measurements(ts,stick,broken)
        stick[:,1]=0
        with self.assertRaisesRegex(measure.MeasurementError, 'two sweeps'):
            measure.fit_stick_measurements(ts,stick,pairs)


if __name__ == "__main__":
    unittest.main()
