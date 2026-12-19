"""People can type any number; the engine uses the nearest value it can."""
from dataclasses import asdict
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'ui'), str(ROOT / 'tests')]

from numeric_limits import ENGINE_LIMITS


def engine_limits():
    source = (ROOT / 'app/Win32VaporLock.cpp').read_text(encoding='utf-8')
    start = source.index('bool applyLiveSetting(')
    body = source[start:re.compile(r'^}', re.M).search(source, start).start()]
    pattern = (r'field == L"(\w+)"\)(?: \{\s*if \(!| return )\s*'
               r'(integer|decimal)\(([^;]*?)\)(?:\)|;)')
    found = {}
    for field, _kind, arguments in re.findall(pattern, body):
        values = [value.strip() for value in arguments.split(',')]
        found[field] = (float(values[-2]), float(values[-1]))
    return found


class NumericLimitTests(unittest.TestCase):
    def test_table_matches_the_engine(self):
        engine = engine_limits()
        self.assertGreater(len(engine), 60)
        for field, limits in ENGINE_LIMITS.items():
            self.assertEqual(engine[field], limits, field)

    def test_every_number_field_keeps_any_typed_value(self):
        """Typed numbers are neither clamped nor lost when the profile reloads."""
        from test_control_desk import control_desk
        import vapor_lock_gui as gui
        from PySide6.QtWidgets import QDoubleSpinBox
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder).resolve()) as (app, window):
            for page in [name for name in window.pages if name.startswith('settings208')]:
                window.show_page(page)
                app.processEvents()
            checked = set()
            for control in window.findChildren(gui.RangeControl):
                field = control.property('guideField')
                if not field or field in checked or field in gui.FRAME_RATE_FIELDS or field.startswith(('inference_', 'dataset_capture_')) or not hasattr(window.settings, field):
                    continue
                checked.add(field)
                with self.subTest(field=field):
                    for value in (-987_654, 987_654_321):
                        control.spin.setValue(value)
                        self.assertEqual(control.spin.value(), value)
                        self.assertEqual(getattr(window.settings, field), value)
            self.assertGreater(len(checked), 60)
            for field in ('kbm_sensitivity_x', 'kbm_curve', 'kbm_deadzone', 'kbm_smoothing_ms'):
                editor = window.keyboard_mouse_panel.editors[field]
                editor.setValue(4321)
                self.assertEqual(editor.value(), 4321)
            window.findChild(QDoubleSpinBox, 'assistance_x_value').setValue(250)
            self.assertEqual(window.settings.assistance_x, 250)
            saved = json.dumps(asdict(window.settings)).encode()
            self.assertEqual(window.prepare_profile_bytes(saved), window.settings)


if __name__ == '__main__':
    unittest.main()
