import json
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'ui'))
from keyboard_mouse_settings import (CONTROLS, DEFAULT_BINDINGS, FIELDS, KEYS, NUMBERS, SWITCHES, calibrated, format_bindings,
                                     launch_arguments, parse_bindings, validate)
from test_control_desk import control_desk
import vapor_lock_gui as gui


class KeyboardMouseTests(unittest.TestCase):
    def test_names_and_defaults_match_the_native_engine(self):
        header = (ROOT / 'app/KeyboardMousePad.h').read_text(encoding='utf-8')
        native = ''.join(re.findall(r'L"([^"]*)"', header.split('kDefaultBindings', 1)[1].split('=', 1)[1].split(';\n', 1)[0]))
        self.assertEqual(native, DEFAULT_BINDINGS)
        names = re.findall(r'L"([^"]+)"', header.split('kControlNames', 1)[1].split('};', 1)[0])
        self.assertEqual(set(names), {name for name, _ in CONTROLS})
        keys = re.findall(r'\{L"([^"]+)",', header)
        self.assertTrue(set(keys) <= set(KEYS))
        self.assertEqual({key for key in KEYS if len(key) > 1 and not re.fullmatch(r'f\d+', key)}, set(keys))
        settings = gui.Settings()
        for name, (_low, _high, default, *_copy) in NUMBERS.items():
            self.assertEqual((type(getattr(settings, name)), getattr(settings, name)), (type(default), default))
        for name, (default, *_copy) in SWITCHES.items():
            self.assertIs(getattr(settings, name), default)

    def test_bindings_are_complete_or_rejected(self):
        self.assertEqual(format_bindings(parse_bindings(DEFAULT_BINDINGS)).count(';'), len(CONTROLS) - 1)
        self.assertEqual(parse_bindings('a=f12')['b'], 'none')
        self.assertEqual(parse_bindings('')['a'], 'none')
        for bad in ('a', 'a=', '=q', 'a=q;a=e', 'unknown=q', 'a=alt', 'a=f13', ';', 'a=q;;b=e', 'a=q\n', None):
            with self.subTest(bad), self.assertRaises(ValueError): parse_bindings(bad)

    def test_invalid_values_and_toggle_conflicts_are_rejected(self):
        for field, value in (('kbm_curve', float('nan')), ('kbm_curve', True), ('kbm_smoothing_ms', 16.0),
                             ('kbm_invert_y', 1),
                             ('kbm_toggle_key', 'mouse4'), ('kbm_toggle_key', 'none')):
            with self.subTest(field), self.assertRaises(ValueError): validate({field: value})
        validate({'kbm_smoothing_ms': 5000, 'kbm_deadzone': 6., 'kbm_sensitivity_x': -3, 'kbm_curve': 900.})
        with self.assertRaisesRegex(ValueError, 'also assigned'):
            validate({'kbm_toggle_key': 'q', 'kbm_bindings': DEFAULT_BINDINGS})

    def test_calibration_makes_camera_speed_proportional(self):
        result = {'deadzone': .2, 'full_ms': 1500., 'half_ms': 6000.}
        values = calibrated(result, 12000, 1., .5)
        self.assertEqual(values, {'kbm_deadzone': .2, 'kbm_curve': .5, 'kbm_sensitivity_x': 1., 'kbm_sensitivity_y': .5})
        for bad in ({'half_ms': 1500.}, {'full_ms': 5.}, {'half_ms': float('inf')}):
            with self.subTest(bad), self.assertRaises(ValueError): calibrated(result | bad, 12000, 1., 1.)

    def test_calibration_dialog_applies_only_its_own_finished_result(self):
        from keyboard_mouse_ui import STEPS
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            panel = center.keyboard_mouse_panel
            panel.open_calibration()
            dialog = panel.calibration
            dialog.begin()
            self.assertIn('Start a Control session', dialog.status.text())
            dialog.identity = 7
            done = {'id': 7, 'step': 9, 'deadzone': .2, 'full_ms': 1500., 'half_ms': 6000.}
            panel.refresh({'keyboard_mouse_calibration': done | {'id': 6}})
            self.assertEqual(center.settings.kbm_curve, 1.)
            panel.refresh({'keyboard_mouse_calibration': {'id': 7, 'step': 2}})
            self.assertEqual(dialog.status.text(), STEPS[2])
            panel.refresh({'keyboard_mouse_calibration': done})
            self.assertEqual((center.settings.kbm_deadzone, center.settings.kbm_curve), (.2, .5))
            self.assertIn('Calibration is applied', dialog.status.text())
            dialog.close()

    def test_mirror_preserves_chosen_physical_slot_unless_reserved(self):
        session = gui.ControllerHostSession('test', Path('status'), Path('stop'), 'xbox', 0)
        for selected, expected in ((0, 0), (1, 0), (2, 2), (3, 3), (4, 4)):
            settings = gui.Settings(output_transport='virtual-xbox', virtual_controller_mode='slot0-proxy',
                                    controller_slot=selected)
            args = gui.EngineBridge.arguments_for(settings, 'cpu', controller_host_session=session)
            self.assertEqual(int(args[args.index('--controller-slot') + 1]), expected)
            self.assertEqual(args[args.index('--controller-host-virtual-slot') + 1], '0')
            self.assertEqual(settings.controller_slot, selected)

    def test_launch_arguments_only_accompany_conversion(self):
        values = asdict(gui.Settings(output_transport='virtual-xbox'))
        self.assertEqual(launch_arguments(SimpleNamespace(**values)), [])
        values['virtual_controller_mode'] = 'keyboard-mouse'
        arguments = launch_arguments(SimpleNamespace(**values))
        self.assertEqual(arguments[::2], ['--aim-setting'] * len(FIELDS))
        self.assertEqual({value.split('=', 1)[0] for value in arguments[1::2]}, set(FIELDS))
        self.assertIn('kbm_block_input=1', arguments)

    def test_page_shows_validates_and_restores_conversion_settings(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            panel = center.keyboard_mouse_panel
            self.assertTrue(panel.isHidden())
            self.assertEqual(center.settings.output_transport, 'mouse')
            center.change('virtual_controller_mode', 'keyboard-mouse')
            self.assertEqual(center.settings.output_transport, 'virtual-xbox')
            self.assertEqual(center.output_transport_combo.currentData(), 'virtual-xbox')
            with patch.object(center, 'log') as log:
                center.change('output_transport', 'virtual-mouse')
            self.assertIn('needs the Xbox One output device', str(log.call_args_list))
            center.change('output_transport', 'virtual-xbox')
            self.assertFalse(panel.isHidden())
            panel.editors['kbm_deadzone'].setValue(22)
            self.assertAlmostEqual(center.settings.kbm_deadzone, .22)
            self.assertEqual(panel.editors['kbm_trigger_ramp_ms'].value(), 100)
            self.assertEqual(panel.editors['kbm_turn_ramp_ms'].value(), 0)
            panel.editors['kbm_smoothing_ms'].setValue(8)
            self.assertIs(type(center.settings.kbm_smoothing_ms), int)
            panel.toggle.setCurrentIndex(panel.toggle.findData('q'))
            self.assertEqual((center.settings.kbm_toggle_key, panel.toggle.currentData()), ('f8', 'f8'))
            self.assertIn('also assigned', panel.status.text())
            from keyboard_mouse_ui import BindingsDialog
            dialog = BindingsDialog(center)
            dialog.combos['a'].setCurrentIndex(dialog.combos['a'].findData('f8')); dialog.save()
            self.assertEqual(center.settings.kbm_bindings, DEFAULT_BINDINGS)
            dialog.combos['a'].setCurrentIndex(dialog.combos['a'].findData('g')); dialog.save()
            self.assertEqual(parse_bindings(center.settings.kbm_bindings)['a'], 'g')
            panel.refresh({'keyboard_mouse_converting': True})
            self.assertIn('conversion is on', panel.status.text())
            restored = center.prepare_profile_bytes(json.dumps(center.portable_profile(center.settings)).encode())
            self.assertEqual([getattr(restored, name) for name in FIELDS], [getattr(center.settings, name) for name in FIELDS])
            payload = asdict(center.settings) | {'kbm_bindings': 'a=nothing'}
            with self.assertRaises(ValueError): center.prepare_profile_bytes(json.dumps(payload).encode())
            page = center._settings208_pages
            self.assertEqual(page.control('kbm_bindings').text(), 'Edit key assignments')


if __name__ == '__main__':
    unittest.main()
