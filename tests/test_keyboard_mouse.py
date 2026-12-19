import json
import re
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'ui'))
from keyboard_mouse_settings import (CONTROLS, DEFAULT_BINDINGS, FIELDS, KEYS, NUMBERS, SWITCHES, format_bindings,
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
                             ('kbm_smoothing_ms', 101), ('kbm_deadzone', .6), ('kbm_invert_y', 1),
                             ('kbm_toggle_key', 'mouse4'), ('kbm_toggle_key', 'none')):
            with self.subTest(field), self.assertRaises(ValueError): validate({field: value})
        with self.assertRaisesRegex(ValueError, 'also assigned'):
            validate({'kbm_toggle_key': 'q', 'kbm_bindings': DEFAULT_BINDINGS})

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
            center.change('virtual_controller_mode', 'keyboard-mouse')
            self.assertFalse(panel.isHidden())
            panel.editors['kbm_deadzone'].setValue(22)
            self.assertAlmostEqual(center.settings.kbm_deadzone, .22)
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
