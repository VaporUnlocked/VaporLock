"""Normal Stop drains accepted samples while Emergency Stop keeps its immediate path."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
from vapor_lock_gui import EngineBridge, Settings


class CaptureStopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate(), "Timed out waiting for engine state")

    def child(self, script, supported=True):
        bridge = EngineBridge(None, true_capture_directory=Path.cwd())
        bridge._capture_stop_supported = supported
        self.addCleanup(bridge.stop)
        bridge.process.start(sys.executable, ["-u", "-c", script])
        self.assertTrue(bridge.process.waitForStarted(3000))
        return bridge

    def test_slow_drain_after_neutral_with_final_counts_before_first_stats(self):
        bridge = self.child(
            "import sys,time; assert sys.stdin.readline()=='STOP_CAPTURE\\n'; "
            "print('{\"type\":\"capture-stopping\"}'); time.sleep(1.2); "
            "print('{\"type\":\"capture-stopped\",\"true_capture_saved\":2,"
            "\"true_capture_dropped\":0,\"true_capture_errors\":0}')")
        receipts, stats = [], []
        bridge.true_capture_finished.connect(receipts.append)
        bridge.telemetry.connect(stats.append)
        bridge.stop(graceful=True)
        self.wait_for(lambda: not bridge.active)
        self.assertEqual(bridge.process.exitCode(), 0)
        self.assertEqual([row["true_capture_saved"] for row in receipts], [2])
        self.assertFalse(stats)

    def test_force_stop_for_unresponsive_older_and_emergency_sessions(self):
        for supported, graceful in [(True, True), (False, True), (True, False)]:
            with self.subTest(supported=supported, graceful=graceful):
                bridge = self.child("import time; time.sleep(30)", supported)
                notices = []
                bridge.message.connect(notices.append)
                bridge.stop(graceful=graceful)
                if not supported or not graceful:
                    self.assertFalse(bridge.active)
                self.wait_for(lambda: not bridge.active, 3)
                self.assertEqual(any("did not finish" in text for text in notices), supported and graceful)

    @unittest.skipUnless(os.name == "nt" and os.environ.get("VL_TRUE_CAPTURE_ENGINE"),
                         "Requires the native Windows build and ONNX video test tools")
    def test_real_video_with_queued_pairs_and_catalog_lock(self):
        from unittest.mock import patch
        from test_true_capture_replay import write_fixture
        from native_engine_layout import supports_capture_stop
        engine = Path(os.environ["VL_TRUE_CAPTURE_ENGINE"]).resolve()
        provider = os.environ.get("VL_TRUE_CAPTURE_PROVIDER", "cpu")
        self.assertTrue(supports_capture_stop(engine))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video, model = write_fixture(root)
            dest = root / "captures" / "true detect"
            dest.mkdir(parents=True)
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            create = kernel.CreateFileW
            create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            create.restype = wintypes.HANDLE
            close = kernel.CloseHandle
            close.argtypes = [wintypes.HANDLE]
            close.restype = wintypes.BOOL
            lock = create(str(dest / ".vl-true-write.lock"), 0x80000000, 0, None, 4, 0x80, None)
            self.assertNotIn(lock, (None, ctypes.c_void_p(-1).value))
            bridge = EngineBridge(None, true_capture_directory=dest)
            receipts, stats = [], []
            bridge.telemetry.connect(stats.append)
            bridge.true_capture_finished.connect(receipts.append)
            settings = Settings(model_path=str(model), provider=provider, capture_source="file",
                                video_file=str(video), video_full_frame=True, region_width=64,
                                region_height=64, preview_enabled=False, dataset_enabled=False,
                                confidence=.999, require_native_pixels=True)
            try:
                with patch.object(bridge,"launch_for",return_value=(engine,bridge.process_environment(provider))):
                    bridge.start(settings, observe_only=True)
                # Queue holds two accepted pairs; a skipped capture proves both slots are occupied.
                self.wait_for(lambda: any(s.get("true_capture_dropped", 0) > 0 for s in stats), 12)
                self.assertFalse(list((dest / "images").glob("*.png")))
                bridge.stop(graceful=True)
                self.wait_for(lambda: bridge._stop_timer.isActive() and bridge._stop_timer.interval() == 25000, 1.1)
                self.assertTrue(bridge.active)
                self.assertTrue(close(lock))
                lock = None
                self.wait_for(lambda: not bridge.active)
                self.assertEqual(bridge.process.exitCode(), 0)
                self.assertEqual(len(receipts), 1)
                self.assertEqual(receipts[0]["true_capture_saved"], 2)
                self.assertEqual(receipts[0]["true_capture_errors"], 0)
                images = {f.stem for f in (dest / "images").glob("*.png")}
                labels = {f.stem for f in (dest / "labels").glob("*.txt")}
                self.assertEqual(len(images), 2)
                self.assertEqual(labels, images)
            finally:
                if lock is not None:
                    close(lock)
                bridge.stop()


if __name__ == "__main__":
    unittest.main()
