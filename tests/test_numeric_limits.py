"""Typed numeric settings must stay inside the limits the engine applies."""
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'ui'), str(ROOT / 'tests')]

from numeric_limits import ENGINE_LIMITS, TYPED_LIMITS


def engine_limits():
    source = (ROOT / 'app/Win32VaporLock.cpp').read_text(encoding='utf-8')
    start = source.index('bool applyLiveSetting(')
    body = source[start:re.compile(r'^}', re.M).search(source, start).start()]
    pattern = (r'field == L"(\w+)"\)(?: \{\s*if \(!| return )\s*'
               r'(integer|decimal|boundedDecimal)\(([^;]*?)\)(?:\)|;)')
    found = {}
    for field, kind, arguments in re.findall(pattern, body):
        values = [value.strip() for value in arguments.split(',')]
        found[field] = (0. if kind == 'boundedDecimal' else float(values[-2]), float(values[-1]))
    return found


class NumericLimitTests(unittest.TestCase):
    def test_table_matches_the_engine(self):
        engine = engine_limits()
        self.assertGreater(len(engine), 60)
        for field, limits in ENGINE_LIMITS.items():
            self.assertEqual(engine[field], limits, field)

    def test_no_numeric_control_accepts_a_value_the_engine_changes(self):
        from test_control_desk import control_desk
        import vapor_lock_gui as gui
        engine = {**engine_limits(), **TYPED_LIMITS}
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder).resolve()) as (_app, window):
            # The settings pages build their editors when first opened.
            for page in [name for name in window.pages if name.startswith('settings208')]:
                window.show_page(page)
                _app.processEvents()
            checked = 0
            for control in window.findChildren(gui.RangeControl):
                field = control.property('guideField')
                if field not in engine:
                    continue
                checked += 1
                low, high = engine[field]
                with self.subTest(field=field):
                    self.assertGreaterEqual(control.spin.minimum(), low)
                    self.assertLessEqual(control.spin.maximum(), high)
                    self.assertGreaterEqual(control.slider.minimum() / control.scale, low)
                    self.assertLessEqual(control.slider.maximum() / control.scale, high)
            self.assertGreater(checked, 60)


if __name__ == '__main__':
    unittest.main()
