"""Release labels: X.Y.Z, then X.Y.Z-1, X.Y.Z-2 for bug-fix releases."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'ui'))
VALID = ('2.0.9', '2.0.9-1', '2.0.9-12', '2.0.9+1', '2.0.9+12', '2.1.0-beta.1', '2.1.0-beta.1+3')
INVALID = ('', '2.0', '2.0.9+', '2.0.9+0', '2.0.9+01', '2.0.9+a', '2.0.9+1.2', '2.0.9 +1', 'v2.0.9')


class ReleaseVersionTests(unittest.TestCase):
    def test_interface_accepts_only_release_labels(self):
        import vapor_lock_gui as gui
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(gui, '_READ_ONLY_PRODUCT_ROOT', root), patch.object(gui, 'BUILD_PRODUCT_VERSION', ''):
                for label in VALID:
                    (root / 'product_version.txt').write_text(label + '\n')
                    self.assertEqual(gui.product_version(), label)
                for label in INVALID:
                    (root / 'product_version.txt').write_text(label + '\n')
                    with self.subTest(label=label), self.assertRaises(ValueError):
                        gui.product_version()

    @unittest.skipUnless(shutil.which('cmake'), 'CMake')
    def test_native_build_accepts_the_same_labels(self):
        source = (ROOT / 'CMakeLists.txt').read_text(encoding='utf-8')
        pattern = re.search(r'VAPORLOCK_RELEASE_VERSION MATCHES (".*?")\)', source)[1]
        checks = ''.join(f'if(NOT "{label}" MATCHES {pattern})\nmessage(FATAL_ERROR "refused {label}")\nendif()\n' for label in VALID)
        checks += ''.join(f'if("{label}" MATCHES {pattern})\nmessage(FATAL_ERROR "accepted {label}")\nendif()\n' for label in INVALID)
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'check.cmake'
            script.write_text(checks)
            result = subprocess.run(['cmake', '-P', str(script)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_project_version_matches_the_label(self):
        label = (ROOT / 'product_version.txt').read_text().strip()
        number = re.match(r'[0-9.]+', label)[0]
        self.assertIn(f'VERSION {number}\n', (ROOT / 'CMakeLists.txt').read_text(encoding='utf-8'))
        self.assertIn(f'VERSION {number} ', (ROOT / 'aim-testing-suite/CMakeLists.txt').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
