"""Regression coverage for the native Control Desk and its startup profile."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import PropertyMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))


@contextmanager
def control_desk(root):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication
    import vapor_lock_gui as gui

    environment = {"QT_QPA_PLATFORM": "offscreen", "LOCALAPPDATA": str(root), "APPDATA": str(root)}
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    if os.name == "nt":
        environment["QT_QPA_FONTDIR"] = str(fonts)
    with (patch.dict(os.environ, environment),
          patch.multiple(gui, ROOT=root, PROFILE_DIRECTORY=root / "profiles",
                         INITIALIZATION_DIRECTORY=root / "setup", load_preferred_language=lambda: "en"),
          patch.object(gui.ControlCenter, "register_global_hotkeys")):
        app = QApplication.instance() or QApplication([])
        if os.name == "nt":
            for filename in ("segoeui.ttf", "segoeuib.ttf"):
                QFontDatabase.addApplicationFont(str(fonts / filename))
        app.setFont(QFont("Segoe UI", 11))
        window = gui.ControlCenter()
        try:
            yield app, window
        finally:
            window.close()
            app.processEvents()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class ControlDeskTests(unittest.TestCase):
    def test_vl_model_discovery_keeps_existing_formats(self):
        from model_discovery import discover_local_models

        with tempfile.TemporaryDirectory() as folder:
            models = Path(folder)
            nested = models / 'local'
            nested.mkdir()
            supported = [models / 'first.onnx', nested / 'native.VL', models / 'last.cloud']
            for path in (*supported, models / 'checkpoint.pt'):
                path.touch()
            (models / 'directory.vl').mkdir()

            discovered, _aliases = discover_local_models(models)
            self.assertCountEqual(discovered, supported)

    def test_vl_model_inspection_and_start_route_to_directml(self):
        from model_probe import ProbeResult
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            models = root / 'models'
            models.mkdir()
            model = models / 'native.VL'
            model.touch()
            dml = root / 'engine' / 'dml'
            dml.mkdir(parents=True)
            executable = dml / 'VaporLockDml.exe'
            for path in (executable, dml / 'onnxruntime.dll', dml / 'DirectML.dll'):
                path.touch()

            with control_desk(root) as (_app, window):
                self.assertGreater(window.model_library.findData(str(model)), 0)
                with (patch.object(gui.QFileDialog, 'getOpenFileName', return_value=(str(model), '')) as picker,
                      patch.object(window, 'change') as change):
                    window.browse_model()
                    self.assertIn('*.vl', picker.call_args.args[3])
                    change.assert_called_once_with('model_path', str(model))

                settings = window.settings
                settings.model_path = str(model)
                settings.gpu_capture = True
                settings.capture_source = 'window'
                for provider in ('auto', 'dml', 'cpu', 'cuda', 'trt'):
                    with self.subTest(provider=provider):
                        settings.provider = provider
                        self.assertEqual(gui.EngineBridge.candidate_providers(settings), ['dml'])
                        self.assertTrue(gui.gpu_capture_route(settings, provider))

                settings.capture_source = 'file'
                self.assertFalse(gui.gpu_capture_route(settings, 'dml'))
                settings.capture_source = 'window'
                settings.provider = 'cpu'
                settings.use_model_confidence = True
                self.assertEqual(window._model_acceleration_provider(), 'dml')
                with patch.object(window.engine, '_launch_provider') as launch:
                    window.engine.start(settings, observe_only=True)
                    launch.assert_called_once_with()
                    self.assertEqual(window.engine._providers, ['dml'])

                with patch('model_probe.ModelProbe') as probe:
                    window.inspect_model()
                    probe.assert_called_once()
                    launched = probe.call_args.kwargs
                    self.assertEqual(launched['executable'], executable)
                    args = launched['arguments']
                    self.assertIn('--inspect-model', args)
                    self.assertEqual(args[args.index('--model') + 1], str(model))
                    self.assertEqual(args[args.index('--provider') + 1], 'dml')
                    self.assertIn('--use-model-confidence', args)
                    self.assertNotIn('--confidence', args)
                    self.assertNotIn('--gpu-capture', args)
                    probe.return_value.start.assert_called_once_with()
                    launched['completed'](ProbeResult(True, '', inspection='VL test model', saved_confidence=.31))
                    self.assertEqual(window.model_inspection.text(), 'VL test model\nConfidence saved in model: 0.31.')

                with patch.object(window, '_run_model_validation') as validate:
                    window.validate_model_runtime()
                    validate.assert_called_once()
                    validation_settings, providers, _errors = validate.call_args.args
                    self.assertEqual(validation_settings.model_path, str(model))
                    self.assertTrue(validation_settings.use_model_confidence)
                    self.assertEqual(providers, ['dml'])

                for suffix in ('onnx', 'cloud'):
                    settings.model_path = str(models / f'legacy.{suffix}')
                    self.assertEqual(gui.EngineBridge.candidate_providers(settings), ['cpu'])

    def test_saved_model_confidence_launch_updates_and_profile_round_trip(self):
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (_app, window):
            models = Path(folder) / 'models'
            native, onnx = models / 'native.VL', models / 'other.onnx'
            native.touch()
            onnx.touch()
            window.change('model_path', str(native))
            window.change('confidence', .42)
            self.assertTrue(window.model_confidence_choice.isEnabled())
            self.assertFalse(window.model_confidence_choice.isChecked())
            self.assertTrue(window._manual_confidence_editor.isEnabled())
            baseline = gui.EngineBridge.arguments_for(window.settings, 'dml')
            self.assertEqual(baseline[baseline.index('--confidence') + 1], '0.42')
            self.assertNotIn('--use-model-confidence', baseline)

            window.model_confidence_choice.click()
            self.assertTrue(window.settings.use_model_confidence)
            self.assertFalse(window._manual_confidence_editor.isEnabled())
            args = gui.EngineBridge.arguments_for(window.session_settings(), 'dml', observe_only=True)
            self.assertIn('--use-model-confidence', args)
            self.assertNotIn('--confidence', args)

            profile = window.portable_profile(window.settings)
            restored = window.prepare_profile_bytes(json.dumps(profile).encode())
            self.assertTrue(restored.use_model_confidence)
            self.assertEqual(restored.confidence, .42)
            del profile['use_model_confidence']
            self.assertFalse(window.prepare_profile_bytes(json.dumps(profile).encode()).use_model_confidence)

            engine = window.engine
            engine._settings = restored
            with (patch.object(gui.EngineBridge, 'active', new_callable=PropertyMock, return_value=True),
                  patch.object(engine.process, 'write') as write):
                self.assertFalse(engine.apply_live_setting('use_model_confidence', False))
                self.assertFalse(engine.apply_live_setting('confidence', .8))
                self.assertTrue(engine._settings.use_model_confidence)
                self.assertEqual(engine._settings.confidence, .42)
                write.assert_not_called()
                engine._has_telemetry = True
                window._last_output_data = {'confidence_source': 'model', 'confidence_threshold': .31}
                window.refresh_target_confidence_summary()
                self.assertIn('Model confidence 0.31', window.target_confidence_summary.text())
            engine._settings = None

            window.change('model_path', str(onnx))
            self.assertFalse(window.model_confidence_choice.isEnabled())
            self.assertFalse(window.model_confidence_choice.isChecked())
            self.assertTrue(window._manual_confidence_editor.isEnabled())
            for path in (str(onnx), str(models / 'worker.cloud'), ''):
                with self.subTest(model=path):
                    window.settings.model_path = path
                    args = gui.EngineBridge.arguments_for(window.settings, 'cpu')
                    self.assertEqual(args[args.index('--confidence') + 1], '0.42')
                    self.assertNotIn('--use-model-confidence', args)
            window.change('model_path', str(native))
            self.assertTrue(window.model_confidence_choice.isChecked())

    def test_targeting_sample_centers_its_visible_pixels_on_the_ranges(self):
        import numpy as np
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QTest
        import vapor_lock_gui as gui
        from visual_geometry_ui import TargetingSample

        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)):
            settings = gui.Settings(capture_source='file', aim_reference='crosshair-offset',
                                    aim_reference_x=36, aim_reference_y=-20,
                                    anchor_mode='center', anchor_x=0, anchor_y=0,
                                    snap_radius=42, near_radius=65, acquisition_radius=88, retention_radius=113)
            sample = TargetingSample(settings)
            sample.resize(410, 328)
            alpha = sample.artwork.convertToFormat(QImage.Format.Format_RGBA8888)
            pixels = np.frombuffer(alpha.constBits(), np.uint8).reshape(alpha.height(), alpha.bytesPerLine())
            y, x = np.nonzero(pixels[:, 3:alpha.width()*4:4] >= 128)
            # Use the PNG's visible pixels as an independent oracle, including asymmetric transparent margins.
            center_x = (int(x.min()) + int(x.max()) + 1) / (2*alpha.width())
            center_y = (int(y.min()) + int(y.max()) + 1) / (2*alpha.height())
            picked = []
            sample.picked.connect(lambda x, y: picked.append((x, y)))
            for fit in (False, True):
                sample.set_fit_capture(fit)
                frame, art, box, reference, scale = sample.geometry_for_sample()
                with self.subTest(fit=fit):
                    self.assertEqual(art.width(), art.height())
                    self.assertAlmostEqual(art.x()+art.width()*center_x, reference.x())
                    self.assertAlmostEqual(art.y()+art.height()*center_y, reference.y())
                    self.assertAlmostEqual(box.left(), art.x()+art.width()*x.min()/alpha.width())
                    self.assertAlmostEqual(box.bottom(), art.y()+art.height()*(y.max()+1)/alpha.height())
                    self.assertAlmostEqual(scale, min(sample.width(),sample.height())/640 if fit else 1/sample.devicePixelRatioF())

                    # Measure the actual painted green snap ring in physical display pixels.
                    image = sample.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
                    rgba = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(),image.bytesPerLine()//4,4)
                    snap_pixels = np.abs(rgba[:,:,:3].astype(np.int16) - [179,239,136]).max(axis=2) < 26
                    ys, xs = np.nonzero(snap_pixels)
                    dpr = image.devicePixelRatio()
                    for low, high, center in ((xs.min(), xs.max(), reference.x()), (ys.min(), ys.max(), reference.y())):
                        self.assertAlmostEqual((high-low+1)/2, settings.snap_radius*scale*dpr, delta=2)
                        self.assertAlmostEqual((low+high+1)/2, center*dpr, delta=1.5)
                    point = sample.point(box, .75, .25).toPoint()
                    QTest.mouseClick(sample,Qt.MouseButton.LeftButton,pos=point)
                    self.assertAlmostEqual(picked[-1][0], .25, delta=1/box.width())
                    self.assertAlmostEqual(picked[-1][1], -.25, delta=1/box.height())
            settings.aim_reference = 'screen-center'
            sample.set_video_geometry(dict(capture_backend='window',capture_width=640,capture_height=480,
                                           reference_x=210,reference_y=190))
            frame, art, box, reference, scale = sample.geometry_for_sample()
            self.assertAlmostEqual(reference.x(), frame.left()+210*scale)
            self.assertAlmostEqual(reference.y(), frame.top()+190*scale)
            self.assertAlmostEqual(box.center().x(), reference.x())
            self.assertAlmostEqual(box.center().y(), reference.y())
            sample.close()

    def test_gpu_capture_profile_control_and_launch_routes(self):
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            settings = window.settings
            settings.capture_source, settings.monitor = "desktop", 1
            settings.model_path, settings.provider = "model.onnx", "dml"
            window.refresh_gpu_capture_control()
            control = window.gpu_capture_control
            self.assertTrue(control.isEnabled())
            self.assertFalse(control.isChecked())
            self.assertNotIn("--gpu-capture", gui.EngineBridge.arguments_for(settings, "dml"))
            self.assertFalse(gui.ControlCenter.prepare_profile_bytes(None, b"{}").gpu_capture)
            self.assertNotIn("gpu_capture", gui.EngineBridge.LIVE_NATIVE_SETTINGS)
            control.click()
            self.assertTrue(settings.gpu_capture)
            destination = Path(directory) / "test.json"
            self.assertTrue(window.write_profile(destination))
            restored = gui.ControlCenter.prepare_profile_bytes(None, destination.read_bytes())
            self.assertTrue(restored.gpu_capture)
            for source, monitor, provider, model, supported in (
                ("desktop", 1, "dml", "m.onnx", True), ("window", 0, "trt", "m.ONNX", True),
                ("desktop", 1, "cuda", "m.onnx", False), ("desktop", 1, "cpu", "m.onnx", False),
                ("desktop", 0, "dml", "m.onnx", False), ("file", 1, "trt", "m.onnx", False),
                ("device", 1, "dml", "m.onnx", False), ("window", 1, "dml", "m.cloud", False),
            ):
                with self.subTest(source=source, monitor=monitor, provider=provider, model=model):
                    restored.capture_source, restored.monitor, restored.model_path = source, monitor, model
                    restored._capture_window = "123:12"
                    restored.preview_enabled = restored.dataset_enabled = True
                    args = gui.EngineBridge.arguments_for(restored, provider)
                    self.assertEqual("--gpu-capture" in args, supported)
                    self.assertIn("--preview", args)
                    self.assertIn("--dataset", args)

            settings.preview_enabled = settings.dataset_enabled = True
            window.refresh_gpu_capture_control()
            self.assertIn("Preview and training collection", window.gpu_capture_hint.text())
            settings.capture_privacy_masks = [[0, 0, 8, 8]]
            window.refresh_gpu_capture_control()
            self.assertIn("standard capture", window.gpu_capture_hint.text())
            settings.capture_privacy_masks = []
            with patch("native_engine_layout.supports_gpu_capture", return_value=False):
                messages = []
                args = gui.EngineBridge.arguments_for(settings, "dml", executable=Path("legacy.exe"), notify=messages.append)
                self.assertNotIn("--gpu-capture", args)
                self.assertTrue(messages)
            settings.capture_source = "file"
            window.refresh_gpu_capture_control()
            self.assertFalse(control.isEnabled())
            self.assertTrue(control.isChecked())

    def test_native_tensorrt_replay_control_launch_and_diagnostics(self):
        from unittest.mock import PropertyMock
        from PySide6.QtWidgets import QCheckBox
        from session_diagnostics import SessionReportCache, TRT_NATIVE_REPLAY_LABELS
        from support_bundle import make_snapshot
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            window.settings.provider = "trt"
            control = window.findChild(QCheckBox, "trtNativeGraphChoice")
            self.assertIsNotNone(control)
            self.assertIn("--no-cuda-graph-replay", gui.EngineBridge.arguments_for(window.settings, "trt"))

            # A TensorRT engine can support replay without CUDA preprocessing.
            with patch.object(window.engine_capabilities, "request", return_value="unavailable"):
                window.engine_capabilities.trt_native_graph_replay = True
                window.refresh_cuda_preprocess_controls()
                self.assertTrue(control.isEnabled())
                control.click()
                self.assertTrue(window.settings.trt_native_graph_replay)
                self.assertIn("--cuda-graph-replay", gui.EngineBridge.arguments_for(window.settings, "trt"))
                window.settings.cuda_graph_replay = False
                self.assertIn("--no-cuda-graph-replay", gui.EngineBridge.arguments_for(window.settings, "cuda"))
                window.settings.model_path = "model.cloud"
                window.refresh_cuda_preprocess_controls()
                self.assertFalse(control.isEnabled())
                self.assertTrue(control.isChecked())

            data = dict(fps=30.0, capture_fps=30.0, inference_fps=30.0, emitted_tick_ms=1000, model="loaded")
            cache = SessionReportCache()
            with (patch.object(gui.EngineBridge, "session_running", new_callable=PropertyMock, return_value=True),
                  patch.object(gui.EngineBridge, "active_provider", new_callable=PropertyMock, return_value="trt"),
                  patch("engine_stream.native_tick_ms", return_value=1000)):
                for status, caption in TRT_NATIVE_REPLAY_LABELS.items():
                    stats = dict(data, trt_native_graph_status=status, trt_native_graph_requested=status != "off")
                    window.apply_telemetry(stats)
                    self.assertIn(caption, window.pipeline_diagnostics.text())
                    cache.record(stats, "trt", 1)
                    report = json.loads(make_snapshot({"version": "2.0.5", "edition": "free"}, cache.snapshot()))
                    self.assertEqual(report["session"]["metrics"]["trt_native_graph_status"], status)
                    self.assertEqual(report["session"]["metrics"]["trt_native_graph_requested"], status != "off")

    def test_live_cloud_breakdown_handles_older_workers_and_ordinary_models(self):
        from unittest.mock import PropertyMock
        import vapor_lock_gui as gui

        sample = dict(count=4, p50_ms=1.0, p95_ms=2.0)
        model_stages = dict.fromkeys(("preprocess", "model", "postprocess"), sample)
        cloud_stages = dict.fromkeys(("cloud_round_trip", "cloud_native_decode"), sample)
        detailed = dict.fromkeys(("cloud_worker_prediction", "cloud_result_preparation", "cloud_transport"), sample)
        data = dict(fps=30.0, capture_fps=30.0, inference_fps=30.0, emitted_tick_ms=1000)
        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            with (patch.object(gui.EngineBridge, "session_running", new_callable=PropertyMock, return_value=True),
                  patch("engine_stream.native_tick_ms", return_value=1000)):
                window.apply_telemetry(dict(data, timing={**model_stages, **cloud_stages, **detailed}))
                current = window.pipeline_diagnostics.text()
                for label in ("Native detector round trip", "Worker prediction total", "Worker preprocessing",
                              "Worker model execution", "Worker postprocessing", "Worker result and mask preparation",
                              "Native result and mask decoding", "Remaining pipe, scheduling and header work"):
                    self.assertIn(f"{label}: 1.0 ms median", current)

                window.apply_telemetry(dict(data, timing={**model_stages, **cloud_stages}))
                self.assertIn("Worker model execution", window.pipeline_diagnostics.text())
                self.assertNotIn("Worker result and mask preparation", window.pipeline_diagnostics.text())

                window.apply_telemetry(dict(data, timing=model_stages))
                self.assertIn("Model execution", window.pipeline_diagnostics.text())
                self.assertNotIn(".cloud timing", window.pipeline_diagnostics.text())

    def test_capture_diagnostics_follow_current_backend_and_clear_after_stop(self):
        from unittest.mock import PropertyMock
        import vapor_lock_gui as gui

        data = {
            "fps": 117.5, "capture_fps": 117.5, "inference_fps": 114.2,
            "capture_source": "desktop", "capture_backend": "dxgi", "capture_recovery_reason": "none",
            "capture_dxgi_update_fps": 120.0, "capture_dxgi_coalesced_fps": 2.5,
            "emitted_tick_ms": 1000,
        }
        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            with (patch.object(gui.EngineBridge, "session_running", new_callable=PropertyMock) as running,
                  patch("engine_stream.native_tick_ms", return_value=1000)):
                running.return_value = True
                window.apply_telemetry(data)
                source = window._desk_pipeline_status["capture_source"]
                self.assertEqual(source.text(), "Desktop display · DXGI Desktop Duplication")
                self.assertIn("Fresh frames: 117.5", window.pipeline_diagnostics.text())
                self.assertIn("Completed inferences: 114.2", window.pipeline_diagnostics.text())
                self.assertIn("DXGI desktop updates: 120.0/s · DXGI updates combined before acquisition: 2.5/s",
                              window.pipeline_diagnostics.text())

                window.apply_telemetry(dict(data, capture_backend="gdi", capture_recovery_reason="dxgi-access-lost"))
                self.assertEqual(source.text(), "Desktop display · GDI screen capture")
                self.assertIn("DXGI lost access to the desktop", window.pipeline_diagnostics.text())
                self.assertNotIn("DXGI desktop updates", window.pipeline_diagnostics.text())

                window.apply_telemetry(dict(data, capture_source="video-device", capture_backend="video-device"))
                self.assertEqual(source.text(), "Capture card or camera · Media Foundation")
                running.return_value = False
                window.refresh_pipeline_diagnostics()
                self.assertEqual(source.text(), "—")
                self.assertNotIn("120.0/s", window.pipeline_diagnostics.text())

    def test_window_interval_follows_live_backend_and_support_export(self):
        from unittest.mock import PropertyMock
        from zipfile import ZipFile
        import vapor_lock_gui as gui
        from session_diagnostics import WGC_MIN_UPDATE_INTERVAL_MS as key
        from support_bundle import make_snapshot, save_snapshot

        product = {"edition": "free", "version": "2.0.5"}
        missing = object()
        cases = [
            ("window", "window", 3.9062, "3.9062 ms"),
            ("window", "wgc", 0.0, "0 ms"),
            ("window", "window", None, "Unavailable"),
            ("desktop", "dxgi", 3.9062, None),
            ("video-device", "video-device", 3.9062, None),
            ("window", "none", 3.9062, None),
            ("window", "window", missing, None),
            ("window", "window", False, None),
            ("window", "window", -1.0, None),
            ("window", "window", "private text", None),
        ]
        label = "Windows minimum capture interval"
        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            with (patch.object(gui.EngineBridge, "session_running", new_callable=PropertyMock, return_value=True),
                  patch.object(gui.EngineBridge, "active_provider", new_callable=PropertyMock, return_value="dml"),
                  patch("engine_stream.native_tick_ms", return_value=1000)):
                for source, backend, value, display in cases:
                    with self.subTest(source=source, backend=backend, value=value):
                        stats = dict(fps=90.0, capture_fps=90.0, inference_fps=90.0, emitted_tick_ms=1000,
                                     capture_source=source, capture_backend=backend)
                        if value is not missing:
                            stats[key] = value
                        window.apply_telemetry(stats)
                        cached = window.session_report_cache.snapshot()
                        destination = Path(directory) / "support.zip"
                        save_snapshot(destination, make_snapshot(product, cached, live=True))
                        with ZipFile(destination) as bundle:
                            exported = json.loads(bundle.read("support.json"))["session"]["metrics"]
                        # Also exercise the export filter independently of the live cache.
                        raw_export = json.loads(make_snapshot(product, {"metrics": stats}))["session"]["metrics"]
                        for record in (cached["metrics"], exported, raw_export):
                            if display is None:
                                self.assertNotIn(key, record)
                            else:
                                self.assertEqual(record[key], value)
                        if display is None:
                            self.assertNotIn(label, window.pipeline_diagnostics.text())
                        else:
                            self.assertIn(f"{label}: {display}", window.pipeline_diagnostics.text())

    def test_window_capture_stages_and_gpu_status_match_reported_work(self):
        from unittest.mock import PropertyMock
        from session_diagnostics import STAGES
        from support_bundle import make_snapshot
        import vapor_lock_gui as gui

        sample = dict(count=14, mean_ms=1.0, p50_ms=1.0, p95_ms=1.0, p99_ms=1.0, max_ms=1.0)
        timing = dict.fromkeys((*STAGES, "capture_wall", "capture_wgc_dequeue"), sample)
        timing.update(schema_version=1, scope="session-after-2s", bucket_ms=.25)
        stats = dict(fps=90.0, capture_fps=90.0, inference_fps=90.0, emitted_tick_ms=1000,
                     capture_source="window", capture_backend="window", inference_total=20,
                     capture_wgc_discarded_frames=2, capture_wgc_acquired_frames=28,
                     capture_wgc_replaced_frames=5, capture_wgc_retired_frames=1,
                     capture_wgc_acquisition_fps=120.5, gpu_capture_requested=True)
        product = {"edition": "free", "version": "2.0.5"}
        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            with (patch.object(gui.EngineBridge, "session_running", new_callable=PropertyMock, return_value=True),
                  patch.object(gui.EngineBridge, "active_provider", new_callable=PropertyMock, return_value="dml"),
                  patch("engine_stream.native_tick_ms", return_value=1000)):
                def observe(**changes):
                    window.apply_telemetry({**stats, **changes})
                    recorded = window.session_report_cache.snapshot()
                    exported = json.loads(make_snapshot(product, recorded))["session"]["metrics"]
                    return window.pipeline_diagnostics.text(), exported

                text, report = observe(timing=timing, gpu_capture_active=True, gpu_capture_frames=10)
                for label in ("GPU capture active", "Frames processed with GPU capture: 10",
                              "Older window frames skipped by VaporLock: 7", "Window capture total",
                              "Window frame dequeue and surface access"):
                    self.assertIn(label, text)
                self.assertNotIn("Window staging copy", text)
                self.assertNotIn("capture_wgc_readback", report["timing"])
                self.assertNotIn("capture_wgc_cpu_copy", report["timing"])
                self.assertEqual(report["timing"]["capture_wgc_dequeue"]["count"], 14)
                self.assertEqual(report["capture_wgc_discarded_frames"], 2)
                self.assertEqual(report["capture_wgc_replaced_frames"], 5)
                self.assertEqual(report["capture_wgc_retired_frames"], 1)
                self.assertEqual(report["capture_wgc_acquired_frames"], 28)
                self.assertEqual(report["capture_wgc_acquisition_fps"], 120.5)
                self.assertEqual(report["capture_fps"], 90.0)
                self.assertEqual(report["gpu_capture_frames"], 10)
                self.assertIs(report["gpu_capture_active"], True)
                self.assertIs(report["gpu_capture_requested"], True)

                cpu = dict(timing, capture_wgc_readback=sample, capture_wgc_cpu_copy=sample)
                text, report = observe(timing=cpu, gpu_capture_active=False, gpu_capture_frames=0)
                self.assertIn("Window staging copy and GPU wait", text)
                self.assertIn("Window CPU pixel copy", text)
                self.assertIn("Last inference used CPU pixels", text)
                self.assertIs(report["gpu_capture_active"], False)
                self.assertEqual(report["timing"]["capture_wgc_cpu_copy"]["count"], 14)

                text, report = observe(timing=cpu, capture_source="desktop", capture_backend="dxgi",
                                       gpu_capture_requested=False, gpu_capture_active=False, gpu_capture_frames=0)
                self.assertIn("GPU capture off", text)
                self.assertNotIn("Window capture total", text)
                self.assertNotIn("Older window frames", text)
                self.assertNotIn("capture_wgc_discarded_frames", report)
                self.assertNotIn("capture_wgc_acquired_frames", report)
                self.assertNotIn("capture_wgc_replaced_frames", report)
                self.assertNotIn("capture_wgc_retired_frames", report)
                self.assertNotIn("capture_wgc_acquisition_fps", report)
                self.assertFalse(any(key.startswith("capture_wgc_") for key in report["timing"]))

    def test_support_bundle_retains_only_known_capture_diagnostics(self):
        from zipfile import ZipFile
        from session_diagnostics import SessionReportCache
        from support_bundle import make_snapshot, save_snapshot

        cache = SessionReportCache()
        product = {"version": "2.0.5", "edition": "free"}
        for source, backend, reason in (
            ("desktop", "dxgi", "none"), ("desktop", "gdi", "dxgi-access-lost"),
            ("window", "window", "none"), ("window", "wgc", "none"),
            ("video-device", "video-device", "none"), ("video-file", "video-file", "none"),
        ):
            with self.subTest(source=source, backend=backend):
                cache.record(dict(capture_source=source, capture_backend=backend, capture_recovery_reason=reason,
                    capture_fps=47.7, inference_fps=47.0, capture_dxgi_update_fps=120.0,
                    capture_dxgi_coalesced_fps=72.3), "dml", 1)
                snapshot = make_snapshot(product, cache.snapshot(), live=True)
                with tempfile.TemporaryDirectory() as directory:
                    destination = Path(directory) / "support.zip"
                    save_snapshot(destination, snapshot)
                    with ZipFile(destination) as bundle:
                        session = json.loads(bundle.read("support.json"))["session"]
                self.assertEqual(session["availability"], "live")
                self.assertEqual(session["metrics"], {
                    "capture_source": source, "capture_backend": backend, "capture_recovery_reason": reason,
                    "capture_fps": 47.7, "inference_fps": 47.0,
                    "capture_dxgi_update_fps": 120.0, "capture_dxgi_coalesced_fps": 72.3,
                })

        unsupported = {"capture_source": "C:/private/file.mp4",
                       "capture_backend": True, "capture_recovery_reason": "private device name"}
        cache.record(unsupported, "dml", 2)
        self.assertEqual(cache.snapshot()["metrics"], {})
        snapshot = make_snapshot(product, {"metrics": unsupported})
        self.assertEqual(json.loads(snapshot)["session"]["metrics"], {})

    def test_overview_reflows_and_preserves_access_to_session_controls(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QBoxLayout, QLabel, QLineEdit
        from mission_layout import MetricGrid, TaskColumns

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (app, window):
            window.show()
            window.show_page("overview")
            window._settings208_pages.toggle_preview(True)
            page = window.pages["overview"]
            viewport = page.viewport()
            for width, height, portrait, overview_fits in (
                (1920, 1009, False, True), (1078, 1870, True, True), (862, 1496, True, True),
                (719, 1247, True, True), (1920, 1009, False, True),
            ):
                with self.subTest(width=width, height=height):
                    window.resize(width, height)
                    for _ in range(6):
                        app.processEvents()
                    navigation = window._settings208_layout.navigation
                    compact_navigation = portrait
                    self.assertTrue(navigation.isVisible())
                    self.assertEqual(navigation._compact, compact_navigation)
                    self.assertEqual(navigation.body.isVisible(), not compact_navigation)
                    self.assertEqual(navigation.compact.isVisible(), compact_navigation)
                    if not compact_navigation:
                        self.assertEqual(navigation.width(), round(142 * min(width / 1100, height / 650)))
                    self.assertEqual(len(navigation.buttons), 20)
                    self.assertEqual(window._workspace_shell_layout.direction(),
                                     QBoxLayout.Direction.TopToBottom if compact_navigation else QBoxLayout.Direction.LeftToRight)
                    layout = page.findChild(TaskColumns).layout()
                    expected = QBoxLayout.Direction.TopToBottom if portrait else QBoxLayout.Direction.LeftToRight
                    self.assertEqual(layout.direction(), expected)
                    expected_metrics = 2 if width == 1078 else 4
                    self.assertEqual(page.findChild(MetricGrid).columns, expected_metrics)
                    self.assertEqual(page.horizontalScrollBar().maximum(), 0)
                    if overview_fits:
                        self.assertEqual(page.verticalScrollBar().maximum(), 0)
                    action = window.testing_suite_button
                    action_rect = QRect(action.mapTo(viewport, QPoint()), action.size())
                    self.assertTrue(viewport.rect().contains(action_rect))
                    preview = window._settings208_pages.preview
                    self.assertTrue(preview.isVisible())
                    self.assertGreaterEqual(preview.height(), 100)
                    self.assertTrue(preview.rect().contains(preview.plot_rect().toRect()))
                    self.assertFalse(window._shared_preview_shell.isVisible())
                    self.assertTrue(window.community_link.isVisible())
                    footer = window._settings208_layout.footer_actions
                    links = [label for label in footer.findChildren(QLabel) if "href=" in label.text()]
                    self.assertEqual(links, [window.community_link])
                    self.assertIn("https://discord.gg/", window.community_link.text())
                    self.assertGreaterEqual(page.findChild(QLabel, "pageTitle").font().pixelSize(), 22)
                    self.assertGreaterEqual(window._desk_overview.rates["capture_fps"].font().pixelSize(), 14)
            self.assertEqual(window.local_api_token.echoMode(), QLineEdit.EchoMode.Password)

    def test_short_overview_keeps_all_cards_accessible_without_scroll(self):
        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (app, window):
            window.show()
            window.show_page('overview')
            window._settings208_pages.toggle_preview(True)
            page = window.pages['overview']
            overview = window._desk_overview
            for width, height in ((1100, 650), (900, 620), (620, 900)):
                window.resize(width, height)
                for index, controls in ((1, (overview._checks_card, overview._status_card)),
                                        (2, (overview.source, overview.provider, *overview.rates.values())),
                                        (0, (window.testing_suite_button, window._settings208_pages.preview))):
                    for _ in range(6): app.processEvents()
                    button = overview._tabs.button(index)
                    self.assertTrue(button.isVisible())
                    button.click()
                    for _ in range(6): app.processEvents()
                    self.assertTrue(all(control.isVisible() for control in controls))
                    self.assertEqual(page.horizontalScrollBar().maximum(), 0)
                    self.assertEqual(page.verticalScrollBar().maximum(), 0)

    def test_startup_applies_the_remembered_profile_before_building_pages(self):
        import vapor_lock_gui as gui

        build_pages = gui.ControlCenter.build_pages
        rendered = []

        def record_build(window):
            rendered.append((window.settings.profile_name, window.settings.capture_fps))
            return build_pages(window)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            profiles = root / "profiles"
            profiles.mkdir()
            preferred = profiles / "previous.json"
            preferred.write_text(json.dumps({"profile_name": "Previous", "capture_fps": 640}), encoding="utf-8")
            (profiles / "default.json").write_text(json.dumps({"profile_name": "Preset"}), encoding="utf-8")
            selection = root / "selection.json"
            selection.write_text(json.dumps({"schema_version": 1, "product_root": str(root),
                                             "profile_path": str(preferred)}), encoding="utf-8")
            with (patch.object(gui.ControlCenter, "build_pages", record_build),
                  patch.object(gui.ControlCenter, "profile_selection_file", return_value=selection),
                  control_desk(root) as (_app, window)):
                self.assertEqual(rendered, [("Previous", 640)])
                self.assertEqual(window._active_profile_path, preferred)
                self.assertEqual(window._desk_overview.rates["capture_fps"].value(), 640)
                self.assertFalse(window.dirty)


class TrainingCollectionTests(unittest.TestCase):
    def test_sample_dimensions_edit_and_round_trip_independently_of_detection(self):
        from PySide6.QtWidgets import QSpinBox
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with control_desk(root) as (_app, window):
                width = window.pages["dataset"].findChild(QSpinBox, "dataset_capture_width")
                height = window.pages["dataset"].findChild(QSpinBox, "dataset_capture_height")
                self.assertEqual((width.value(), height.value()), (0, 0))
                self.assertEqual(width.specialValueText(), "Match detection")
                width.lineEdit().setText("1024 px")
                width.interpretText()
                height.setValue(1536)
                self.assertEqual((window.settings.dataset_capture_width, window.settings.dataset_capture_height), (1024, 1536))
                self.assertEqual((window.settings.region_width, window.settings.region_height), (640, 640))

                path = root / "custom.json"
                self.assertTrue(window.write_profile(path))
                settings = window.prepare_profile_bytes(path.read_bytes())
                args = gui.EngineBridge.arguments_for(settings, "cpu")
                self.assertEqual(args[args.index("--dataset-capture-width") + 1], "1024")
                self.assertEqual(args[args.index("--dataset-capture-height") + 1], "1536")
                self.assertEqual(args[args.index("--region") + 1].split(",")[2:], ["640", "640"])
                self.assertIn("--dataset-capture-confidence", args)

                status = dict.fromkeys(("collection_pending", "collection_encoding", "collection_root_ready",
                                       "collection_cleanup_pending", "collection_retirement_pending",
                                       "collection_qualification_unavailable"), False)
                status.update(dict.fromkeys(("collection_saved", "collection_dropped",
                                             "collection_owned_bgra_bytes", "collection_highwater_bgra_bytes"), 0))
                status.update(collection_status_known=True, collection_error="sample-size-unavailable")
                window.apply_collection_status(status)
                self.assertIn("Choose smaller dimensions", window.dataset_status.text())

    def test_legacy_profiles_and_inert_probes_use_the_detection_size(self):
        from model_probe import inert_settings
        import vapor_lock_gui as gui

        settings = gui.ControlCenter.prepare_profile_bytes(None, b"{}")
        args = gui.EngineBridge.arguments_for(settings, "cpu")
        self.assertNotIn("--dataset-capture-width", args)
        self.assertNotIn("--dataset-capture-height", args)

        settings = gui.ControlCenter.prepare_profile_bytes(None, b'{"dataset_capture_width": 1024}')
        args = gui.EngineBridge.arguments_for(settings, "cpu")
        self.assertEqual(args[args.index("--dataset-capture-height") + 1], "0")
        self.assertNotIn("--dataset-capture-width", gui.EngineBridge.arguments_for(inert_settings(settings), "cpu"))

        for width in (-1, 16_385, True, 1.5):
            with self.subTest(width=width), self.assertRaises(ValueError):
                gui.ControlCenter.prepare_profile_bytes(None, json.dumps({"dataset_capture_width": width}).encode())


@unittest.skipUnless(os.name == "nt", "Review writes use Windows file identity")
class AnnotationReviewFlowTests(unittest.TestCase):
    def make_image(self, path, rgb="#345678"):
        from PySide6.QtGui import QColor, QImage

        image = QImage(12, 12, QImage.Format.Format_RGB32)
        image.fill(QColor(rgb))
        self.assertTrue(image.save(str(path)))

    def test_review_approval_tracks_exact_label_and_image_and_preserves_evidence(self):
        from hashlib import sha256

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "datasets"
            for name in ("images", "labels"):
                (dataset / name).mkdir(parents=True)
            image = dataset / "images" / "sample.png"
            label = dataset / "labels" / "sample.txt"
            self.make_image(image)
            label.write_bytes(b"0 .5 .5 .5 .5\r\n")
            key = "images/sample.png"
            evidence = {"signals": ["disagreement", "uncertain"], "views": 2, "support": [1],
                        "revision": [image.stat().st_size, image.stat().st_mtime_ns]}
            manifest = dataset / ".vaporlock-review.json"
            manifest.write_text(json.dumps({"decisions": {key: "accepted"},
                                "annotation_evidence": {key: evidence}, "custom": "preserve"}), encoding="utf-8")
            with control_desk(root) as (_app, window), patch.object(window, "dataset_root_for_tools", return_value=dataset):
                window.refresh_dataset_review(image)
                line = window.dataset_review_list.item(0).text()
                self.assertIn("Approval expired", line)
                self.assertIn("Predictions disagree", line)
                window.set_dataset_review_status("accepted")
                reviewed = json.loads(manifest.read_bytes())
                self.assertEqual(reviewed["approvals"][key], {
                    "imageSHA256": sha256(image.read_bytes()).hexdigest(),
                    "labelSHA256": sha256(label.read_bytes()).hexdigest(),
                })
                self.assertEqual(reviewed["annotation_evidence"], {key: evidence})
                self.assertEqual(reviewed["custom"], "preserve")
                self.assertEqual(window.dataset_review_decisions, {key: "accepted"})

                # Re-saving the same rows preserves their CRLF bytes and approval.
                self.assertTrue(window.save_dataset_review_annotations(window.dataset_review_preview.annotations()))
                self.assertEqual(label.read_bytes(), b"0 .5 .5 .5 .5\r\n")
                self.assertEqual(json.loads(manifest.read_bytes())["approvals"], reviewed["approvals"])

                # An editor save changes the content, retires approval atomically,
                # and leaves the original automatic evidence available for review.
                self.assertTrue(window.save_dataset_review_annotations([
                    {"kind": "box", "class_id": 0, "x": .15, "y": .15, "w": .4, "h": .4},
                ]))
                edited = json.loads(manifest.read_bytes())
                self.assertEqual(edited["decisions"][key], "accepted")
                self.assertNotIn(key, edited["approvals"])
                self.assertEqual(edited["annotation_evidence"], {key: evidence})
                self.assertIn("Approval expired", window.dataset_review_list.item(0).text())

                window.set_dataset_review_status("accepted")
                self.assertEqual(window.dataset_review_decisions, {key: "accepted"})
                label.write_bytes(b"")
                window.refresh_dataset_review(image)
                self.assertIn("Approval expired", window.dataset_review_list.item(0).text())
                label.write_bytes(b"0 .5 .5 .5 .5\n")
                self.make_image(image, "#f2a349")
                window.refresh_dataset_review(image)
                self.assertIn("Approval expired", window.dataset_review_list.item(0).text())

    def test_review_requires_explicit_background_and_export_opt_in(self):
        from hashlib import sha256
        from PySide6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "datasets"
            (dataset / "images").mkdir(parents=True)
            image = dataset / "images" / "background.png"
            label = dataset / "labels" / "background.txt"
            self.make_image(image)
            manifest = dataset / ".vaporlock-review.json"
            with control_desk(root) as (_app, window), patch.object(window, "dataset_root_for_tools", return_value=dataset):
                window.refresh_dataset_review(image)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                    window.set_dataset_review_status("accepted")
                self.assertFalse(label.exists())
                self.assertFalse(manifest.exists())

                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    window.set_dataset_review_status("accepted")
                self.assertEqual(label.read_bytes(), b"")
                self.assertEqual(json.loads(manifest.read_bytes())["approvals"]["images/background.png"]["labelSHA256"],
                                 sha256(b"").hexdigest())

                with patch.object(window, "start_dataset_worker") as start:
                    window.package_dataset()
                    self.assertNotIn("--include-provisional", start.call_args.args[0])
                    window.dataset_include_provisional.setChecked(True)
                    window.package_dataset()
                    self.assertIn("--include-provisional", start.call_args.args[0])


class DesktopOverlayTests(unittest.TestCase):
    def test_all_capture_sources_request_overlay_at_start_and_when_toggled(self):
        from dataclasses import replace
        from unittest.mock import PropertyMock
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            engine = window.engine
            for source in ("desktop", "window", "device", "file"):
                with self.subTest(source=source):
                    settings = replace(window.settings, capture_source=source, preview_enabled=False,
                                       desktop_overlay_enabled=True)
                    settings._capture_window = "102:103"
                    self.assertIn("--overlay-metadata", engine.arguments_for(settings, "cpu"))
                    settings.desktop_overlay_enabled = False
                    self.assertNotIn("--overlay-metadata", engine.arguments_for(settings, "cpu"))
                    self.assertIn("--overlay-metadata", engine.arguments_for(settings, "cpu", api_observations=True))

                    engine._settings = settings
                    engine._visual_epoch = 0
                    with (patch.object(gui.EngineBridge, "active", new_callable=PropertyMock, return_value=True),
                          patch.object(engine.process, "write", side_effect=len) as write):
                        self.assertFalse(engine.overlay_metadata_active)
                        engine.apply_live_setting("desktop_overlay_enabled", True)
                        self.assertTrue(engine.overlay_metadata_active)
                        engine.apply_live_setting("desktop_overlay_enabled", False)
                        self.assertFalse(engine.overlay_metadata_active)
                        self.assertEqual([call.args[0] for call in write.call_args_list],
                                         [b"overlay_metadata\t1\t1\n", b"overlay_metadata\t0\t2\n"])

    def test_window_overlay_follows_the_owned_window_with_crop_offsets(self):
        from dataclasses import replace
        from unittest.mock import PropertyMock
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            window.settings.capture_source = "window"
            window.settings.desktop_overlay_enabled = True
            window.engine._settings = replace(window.settings)
            window.engine._settings._capture_window = "102:103"
            overlay = window.desktop_overlay
            frame = dict(capture_left=60, capture_top=30, width=180, height=90)

            with (patch.object(gui.EngineBridge, "active", new_callable=PropertyMock, return_value=True),
                  patch("window_capture.window_frame_origin", return_value=(-240, 50)) as origin):
                try:
                    window.update_desktop_overlay()
                    self.assertFalse(overlay.isVisible())
                    window.apply_desktop_overlay(frame)
                    self.assertTrue(overlay.isVisible())
                    self.assertEqual(overlay._native_capture_geometry, (-180, 80, 180, 90))
                    origin.assert_called_with("102:103")

                    origin.return_value = (160, 80)
                    overlay._maintain_topmost()
                    self.assertEqual(overlay._native_capture_geometry, (220, 110, 180, 90))
                    origin.return_value = None
                    overlay._maintain_topmost()
                    self.assertFalse(overlay.isVisible())
                    self.assertTrue(overlay._topmost_timer.isActive())
                    origin.return_value = (160, 80)
                    overlay._maintain_topmost()
                    self.assertTrue(overlay.isVisible())
                finally:
                    overlay.apply_settings(window.settings, False)
                    self.assertFalse(overlay._topmost_timer.isActive())

    def test_video_source_overlays_fit_and_center_on_the_display(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QGuiApplication
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            overlay = window.desktop_overlay
            primary = SimpleNamespace(geometry=lambda: QRect(0, 0, 800, 600), devicePixelRatio=lambda: 1)
            secondary = SimpleNamespace(geometry=lambda: QRect(-1400, 0, 700, 450), devicePixelRatio=lambda: 2)
            with patch.object(QGuiApplication, "screens", return_value=[primary, secondary]):
                for source in ("device", "file"):
                    with self.subTest(source=source):
                        settings = gui.Settings(capture_source=source, monitor=2, desktop_overlay_enabled=True)
                        overlay.apply_settings(settings, True)
                        self.assertFalse(overlay.isVisible())
                        overlay.set_payload(dict(capture_left=72, capture_top=36, width=1920, height=1080))
                        self.assertTrue(overlay.isVisible())
                        self.assertEqual(overlay._native_capture_geometry, (-1400, 56, 1400, 788))
                        overlay.set_payload(dict(capture_left=80, capture_top=40, width=640, height=360))
                        self.assertEqual(overlay._native_capture_geometry, (-1020, 270, 640, 360))
                overlay.apply_settings(settings, False)

    def test_malformed_window_selection_never_reaches_windows(self):
        import window_capture

        with (patch.object(window_capture.sys, "platform", "win32"),
              patch.object(window_capture, "_window_frame_api") as api):
            for selection in (None, 10, "", "123", "3:4:5", "-2:30", "20:0",
                              "18446744073709551616:2", "1:4294967296"):
                with self.subTest(selection=selection):
                    self.assertIsNone(window_capture.window_frame_origin(selection))
            api.assert_not_called()

    def test_switch_and_shortcut_control_the_same_live_overlay(self):
        from dataclasses import replace
        from unittest.mock import PropertyMock
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            window.show_page("overlay")
            switch = window.desktop_overlay_switch
            for field in ("desktop_overlay_enabled", "desktop_overlay_visible"):
                self.assertIs(window._discrete_registry.target(f"discrete.{field}.1"), switch)

            engine = window.engine
            engine._settings = replace(window.settings)
            with (patch.object(gui.EngineBridge, "active", new_callable=PropertyMock, return_value=True),
                  patch.object(engine.process, "write", side_effect=len) as write):
                window.update_desktop_overlay()
                self.assertTrue(window.desktop_overlay.isVisible())
                window.hotkey_toggle_overlay()
                self.assertFalse(switch.isChecked())
                self.assertEqual(switch.text(), "Off")
                self.assertFalse(window.settings.desktop_overlay_enabled)
                self.assertFalse(window.settings.desktop_overlay_visible)
                self.assertFalse(window.desktop_overlay.isVisible())
                write.assert_called_once_with(b"overlay_metadata\t0\t1\n")

                write.reset_mock()
                switch.click()
                self.assertEqual(switch.text(), "On")
                self.assertTrue(window.desktop_overlay.isVisible())
                write.assert_called_once_with(b"overlay_metadata\t1\t2\n")

                write.reset_mock()
                engine._api_observations = True
                window.change("desktop_overlay_visible", False)
                self.assertFalse(switch.isChecked())
                self.assertFalse(window.desktop_overlay.isVisible())
                write.assert_called_once_with(b"overlay_metadata\t1\t3\n")

    def test_old_profiles_keep_their_effective_overlay_state(self):
        import vapor_lock_gui as gui

        for enabled in (True, False):
            for visible in (True, False):
                with self.subTest(enabled=enabled, visible=visible):
                    profile = json.dumps({"desktop_overlay_enabled": enabled,
                                          "desktop_overlay_visible": visible}).encode()
                    settings = gui.ControlCenter.prepare_profile_bytes(None, profile)
                    self.assertIs(settings.desktop_overlay_enabled, enabled and visible)
                    self.assertIs(settings.desktop_overlay_visible, enabled and visible)

    def test_fixed_guide_survives_an_idle_screen_but_tracks_and_measured_references_expire(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPixmap
        import vapor_lock_gui as gui

        with tempfile.TemporaryDirectory() as directory, control_desk(Path(directory)) as (_app, window):
            overlay = window.desktop_overlay
            settings = gui.Settings(desktop_overlay_enabled=True, desktop_overlay_status=False,
                                    desktop_overlay_labels=False, overlay_fov=True, snap_radius=16,
                                    near_radius=0, acquisition_radius=0, region_width=96, region_height=96)
            frame = dict(capture_left=0, capture_top=0, width=96, height=96, reference_x=48, reference_y=48,
                         emitted_tick_ms=10000, observation_age_ms=0, reference_inside=True,
                         crosshair_detected=False, selected_track=0,
                         tracks=[dict(id=1, x=8, y=12, w=14, h=14, observation_age_ms=0)])

            def screen(tick):
                with patch.object(gui, "native_tick_ms", return_value=tick):
                    canvas = QPixmap(overlay.size())
                    canvas.fill(Qt.GlobalColor.transparent)
                    overlay.render(canvas)
                    return canvas.toImage()

            with patch.object(gui, "native_tick_ms", return_value=10000):
                try:
                    overlay.apply_settings(settings, True)
                    overlay.set_payload(frame)
                    fresh = screen(10000)
                    self.assertGreater(fresh.pixelColor(64, 48).alpha(), 0)
                    self.assertGreater(fresh.pixelColor(8, 20).alpha(), 0)
                    idle = screen(10151)
                    self.assertGreater(idle.pixelColor(64, 48).alpha(), 0)
                    self.assertEqual(idle.pixelColor(8, 20).alpha(), 0)

                    overlay.set_payload(dict(frame, source_boundary=True, reference_inside=False, tracks=[]))
                    self.assertEqual(screen(10000).pixelColor(64, 48).alpha(), 0)

                    settings.crosshair_enabled = True
                    overlay.apply_settings(settings, True)
                    overlay.set_payload(dict(frame, crosshair_detected=True, crosshair_age_ms=0))
                    self.assertGreater(screen(10000).pixelColor(64, 48).alpha(), 0)
                    self.assertEqual(screen(10101).pixelColor(64, 48).alpha(), 0)
                finally:
                    overlay.hide()
