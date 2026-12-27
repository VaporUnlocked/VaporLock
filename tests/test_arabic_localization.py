"""Arabic UI and bundled guide regression checks."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ui"))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from localization import (AR_ROWS, LANGUAGE_OPTIONS, _ROWS, apply_qt_language,
                          normalize_language, translate_text)
from settings_guide import guide_path


class ArabicLocalizationTests(unittest.TestCase):
    def test_catalog_and_format_tokens(self):
        self.assertIn(("العربية", "ar"), LANGUAGE_OPTIONS)
        self.assertEqual(normalize_language("ar-SA"), "ar")
        self.assertEqual(set(_ROWS) - set(AR_ROWS), set())
        self.assertEqual(translate_text("Aim assist", "ar"), "مساعدة التصويب")
        for source in _ROWS:
            with self.subTest(source=source[:70]):
                self.assertEqual(sorted(re.findall(r"\{[^{}]+\}", source)),
                                 sorted(re.findall(r"\{[^{}]+\}", translate_text(source, "ar"))))

    def test_direction_changes_with_language(self):
        app = QApplication.instance() or QApplication([])
        apply_qt_language(app, "ar")
        self.assertEqual(app.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        apply_qt_language(app, "en")
        self.assertEqual(app.layoutDirection(), Qt.LayoutDirection.LeftToRight)

    def test_arabic_guide_is_bundled_and_script_authorized(self):
        text = guide_path(ROOT, "ar").read_text(encoding="utf-8")
        self.assertIn('<html lang="ar" dir="rtl">', text)
        self.assertIn('VaporLock_Settings_Guide_ar.html', text)
        self.assertIn('id="controller-activation"', text)
        script = re.search(r"<script>(.*?)</script>", text, re.S).group(1)
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        self.assertIn("script-src 'sha256-" + digest + "'", text)

    def test_embedded_renderer_has_complete_arabic_copy(self):
        runtime = ROOT / "ui_system" / "runtime"
        for name in ("annotation-translations.json", "annotation-native-copy.json",
                     "bundled/native-component-copy.json"):
            data = json.loads((runtime / name).read_text(encoding="utf-8"))
            self.assertEqual(set(data["en"]), set(data["ar"]))
        adapter = (runtime / "live-adapter.js").read_text(encoding="utf-8")
        live = json.loads(re.search(r"^const LIVE_COPY=(\{.*\});$", adapter, re.M).group(1))
        self.assertEqual(set(live["en"]), set(live["ar"]))
        self.assertIn("document.documentElement.dir=committed.locale==='ar'?'rtl':'ltr'", adapter)
        renderer = (runtime / "native-component-renderer-014.js").read_text(encoding="utf-8")
        self.assertIn('app.dir=currentLanguage==="ar"?"rtl":"ltr"', renderer)

    def test_control_center_switches_arabic_without_losing_selection(self):
        sys.path.insert(0, str(ROOT / "tests"))
        from test_control_desk import control_desk
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (app, center):
            choice = center.language_choice
            choice.setCurrentIndex(choice.findData("ar"))
            app.processEvents()
            self.assertEqual(center.ui_language, "ar")
            self.assertEqual(app.layoutDirection(), Qt.LayoutDirection.RightToLeft)
            self.assertEqual(choice.currentData(), "ar")
            choice.setCurrentIndex(choice.findData("en"))
            app.processEvents()
            self.assertEqual(app.layoutDirection(), Qt.LayoutDirection.LeftToRight)


if __name__ == "__main__":
    unittest.main()
