"""Exercise the .cloud practice bridge with isolated Qt process/session fixtures."""

import json
import os
from pathlib import Path
import sys
import threading
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject, QProcess

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
from auto_tune_cloud_trial import CloudTrial, XboxTrial
from cloud_jobs import CloudLiveSession
from vapor_lock_gui import Settings


class CloudTrialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QCoreApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QObject()
        self.parent.cancel = threading.Event()
        self.settings = Settings(model_path="model.cloud",capture_source="window",output_transport="mouse",
                                 event_action_enabled=True,motion_compensation_enabled=True,dataset_enabled=True)
        self.done = Mock()
        self.trial = CloudTrial(self.parent,self.settings,"1000:2000",self.done,Mock())
        self.trial.keys = Mock()
        self.trial.keys.focused.return_value = True
        self.trial.keys.down.return_value = True
        self.trial.keys.stopped.return_value = False
        self.exe = Path(sys.executable)
        self.trial.verified_exe = self.exe
        self.trial.phase = "running"
        self.admitted = SimpleNamespace(ready={"pid":73},pipe="VaporLock.Cloud.premium."+"1"*32,
                                        active=True,_stopped=False,job=SimpleNamespace(child=SimpleNamespace(
                                            process=SimpleNamespace(pid=73))))
        self.trial.engine._cloud_session = self.admitted

    def tearDown(self):
        self.trial.engine._cloud_session = None
        self.trial.clock.stop()
        self.parent.deleteLater()

    def test_native_flags_bind_the_approved_window_and_preserve_profile(self):
        flags = self.trial.engine.arguments_for(self.trial.settings,"cpu",executable=self.exe)
        self.assertEqual(flags[flags.index("--auto-tune-trial")+1],f"1000:2000:{os.getpid()}")
        self.assertEqual(flags[flags.index("--capture-window")+1],"1000:2000")
        for flag in ["--no-event-action","--no-motion-compensation","--no-dataset","--no-preview","--movement","--overlay-metadata"]:
            self.assertIn(flag,flags)
        self.assertNotIn('--cloud-pipe',flags)  # Added subsequently by the normal authenticated provider launch.
        self.assertTrue(self.settings.dataset_enabled)
        self.assertTrue(self.settings.event_action_enabled)
        self.assertTrue(self.settings.motion_compensation_enabled)

    def test_admission_or_focus_or_configuration_mismatch_prevents_native_launch(self):
        for property, value in [("ready",None),("ready",{"pid":80}),("_stopped",True)]:
            with patch.object(self.admitted,property,value), self.assertRaises(ValueError):
                self.trial.engine.arguments_for(self.trial.settings,"cpu",executable=self.exe)
        self.trial.keys.focused.return_value = False
        with self.assertRaises(ValueError):
            self.trial.engine.arguments_for(self.trial.settings,"cpu",executable=self.exe)
        self.trial.keys.focused.return_value = True
        self.trial.settings._capture_window = "500:600"
        with self.assertRaises(ValueError):
            self.trial.engine.arguments_for(self.trial.settings,"cpu",executable=self.exe)

    def test_desktop_bounds_are_guarded_by_native_without_replacing_source(self):
        trial = CloudTrial(self.parent,Settings(model_path="model.cloud",capture_source="desktop"),
                           "1000:2000",Mock(),Mock())
        trial.keys,trial.verified_exe,trial.phase=self.trial.keys,self.exe,"running"
        trial.engine._cloud_session=self.admitted
        flags=trial.engine.arguments_for(trial.settings,"cpu",executable=self.exe)
        self.assertNotIn("--capture-window",flags)
        self.assertIn("--auto-tune-trial",flags)
        trial.engine._cloud_session=None

    def test_only_admitted_worker_can_launch_native_and_only_owned_client_is_admitted(self):
        import vapor_lock_gui as gui
        engine=self.trial.engine
        job=Mock()
        job.child.process.pid=73
        with patch("cloud_jobs.CloudJob",return_value=job), patch("cloud_access.edition",return_value=gui.EDITION):
            session=CloudLiveSession(engine,self.trial.settings,"cpu")
        engine._cloud_session=session
        ready=dict(type="ready",edition=gui.EDITION,pid=73,backend="ort",device="cpu",
                   model=dict(architecture="cloudvision_s1_v2",config={},bytes=1200,synthetic=True,tensors=1))
        with patch.object(engine,"_launch_provider") as launch:
            session.handle_event(ready)
            launch.assert_called_once()
        with patch.object(engine.process,"processId",return_value=367):
            session.native_started()
        job.child.send.assert_called_once_with({"command":"client","pid":367})

        # A different PID with an otherwise valid model summary cannot start a client.
        with patch("cloud_jobs.CloudJob",return_value=job), patch("cloud_access.edition",return_value=gui.EDITION):
            session=CloudLiveSession(engine,self.trial.settings,"cpu")
        engine._cloud_session=session
        with patch.object(engine,"_launch_provider") as launch:
            session.handle_event(dict(ready,pid=74))
            launch.assert_not_called()
        job.kill.assert_called_once()

    def test_native_messages_flow_through_real_bridge_and_cleanup_precedes_callback(self):
        samples = [{"type":"trial-sample","initial_error":70.,"frame":i,"track":1,"ms":i*80.,
                    "error":70. if not i else 1.5} for i in range(10)]
        end={"type":"trial-end","completed":True,"reason":"Trial completed.","writes":4,"failures":0,"last_age_ms":14.}
        # Feed the ordinary GUI stdout dispatcher from a local child that emits fixture telemetry only.
        script = "print("+repr("\n".join(json.dumps(r) for r in [*samples,end]))+")"
        engine = self.trial.engine
        engine.process.blockSignals(True)
        engine.process.start(sys.executable,["-c",script])
        self.assertTrue(engine.process.waitForFinished(5000))
        try:
            engine._read_output()
            self.assertEqual(self.trial.phase,"stopping")
            self.trial._deliver_if_stopped()
            self.done.assert_not_called()
            self.admitted.active=False
            self.trial._deliver_if_stopped()
            self.assertTrue(self.done.call_args.args[0]["verified"])
            self.assertEqual(self.done.call_args.args[0]["observed_frames"],len(samples))
        finally:
            engine.process.blockSignals(False)

    def test_cancel_discards_even_a_completed_result(self):
        self.trial.result={"verified":True}
        self.parent.cancel.set()
        self.admitted.active=False
        self.trial.stop()
        self.trial._deliver_if_stopped()
        self.assertFalse(self.done.call_args.args[0]["verified"])


class XboxTrialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QCoreApplication.instance() or QApplication([])

    def setUp(self):
        from vapor_lock_gui import ControllerHostSession
        self.parent=QObject()
        self.parent.cancel=threading.Event()
        self.done=Mock()
        self.settings=Settings(model_path="test.onnx",output_transport="virtual-xbox",controller_output_opt_in=True,
                               virtual_controller_mode="slot0-proxy",controller_slot=1,provider="cpu")
        self.trial=XboxTrial(self.parent,self.settings,"123:456",self.done,Mock())
        self.trial.keys=Mock()
        self.trial.keys.focused.return_value=True
        self.trial.keys.stopped.return_value=False
        self.folder=tempfile.TemporaryDirectory()
        path=Path(self.folder.name)
        self.session=ControllerHostSession("VaporLockController-"+"1"*32,path/"session.json",path/"session.stop",
                                           self.settings.virtual_controller_identity,0)
        self.record=dict(state="ready",profile=self.session.profile,virtual_slot=0,protocol_version=2,signed_usb_transport=True)
        self.session.status_file.write_text(json.dumps(self.record))
        self.trial.manager._session=self.session
        self.trial.phase="bridge"

    def tearDown(self):
        self.trial.clock.stop()
        self.trial.engine._cloud_session=None
        self.trial.manager._session=None
        self.parent.deleteLater()
        self.folder.cleanup()

    @staticmethod
    def pad(trigger=0,other=0,x=0):
        return SimpleNamespace(buttons=0,lx=0,ly=0,rx=x,ry=0,left_trigger=trigger,right_trigger=other)

    def test_requires_signed_verified_xbox_one_status_and_transport_opt_in(self):
        self.session.status_file.write_text(json.dumps(dict(self.record,signed_usb_transport=False)))
        self.trial._bridge_ready(self.session)
        self.assertEqual(self.trial.phase,"stopping")
        self.assertFalse(self.trial.result["verified"])
        self.assertIn("signed",self.trial.result["reason"])
        self.trial.phase="idle"
        self.trial.settings.controller_output_opt_in=False
        with patch.object(self.trial.manager,"start_session") as begin:
            self.trial.start()
            begin.assert_not_called()
        self.assertIn("Enable Xbox",self.trial.result["reason"])

    def test_legacy_bridge_status_points_to_install_repair(self):
        legacy = self.record.copy()
        del legacy["signed_usb_transport"]
        self.session.status_file.write_text(json.dumps(legacy))
        self.trial._bridge_ready(self.session)
        self.assertEqual(self.trial.phase, "stopping")
        self.assertFalse(self.trial.result["verified"])
        self.assertIn("Install controller support", self.trial.result["reason"])
        self.assertIn("Install / repair", self.trial.result["reason"])

    def test_incompatible_frame_protocol_never_reaches_trial(self):
        manager = self.trial.manager
        self.session.status_file.write_text(json.dumps(dict(self.record, protocol_version=1)))
        manager._operation = "session"
        manager._operation_started = time.monotonic()
        manager._status_file = self.session.status_file
        manager._pending_session = self.session
        with patch.object(manager, "_finish") as finish:
            manager._poll_status()
        successful, reason = finish.call_args.args
        self.assertFalse(successful)
        self.assertIn("Install controller support", reason)

    def test_source_host_precedes_bundled_copy_and_needs_release_receipt_for_setup(self):
        import vapor_lock_gui as gui
        root = Path(self.folder.name)
        component = root / "bundle"
        project = root / "controller_host" / "VaporLockControllerHost.csproj"
        project.parent.mkdir()
        project.touch()
        development = root / "build" / "controller-host" / "VaporLockControllerHost.exe"
        bundled = component / "controller-host" / development.name
        for host in (development, bundled):
            host.parent.mkdir(parents=True)
            host.touch()
        with patch.object(gui, "ROOT", root), patch.object(gui, "COMPONENT_ROOT", component):
            self.assertEqual(self.trial.manager._host_executable(), development)
            self.assertIn("tools/build_controller_host.ps1", self.trial.manager.install_package_error())
            development.with_name("CONTROLLER_BUILD.json").write_text("{}")
            self.assertEqual(self.trial.manager.install_package_error(), "")
            with patch.object(sys, "frozen", True, create=True):
                self.assertEqual(self.trial.manager._host_executable(), bundled)
                self.assertIn("Restore", self.trial.manager.install_package_error())

    def test_pins_distinct_physical_slot_and_held_release_after_mirror_renumber(self):
        self.trial._bridge_ready(self.session)
        self.assertEqual(self.trial.phase,"hold")
        self.trial.reader.sample=Mock(return_value={1:self.pad(100),2:self.pad(100)})
        self.assertFalse(self.trial.released_control())
        self.assertFalse(self.trial.holding())
        self.trial.reader.sample.return_value={1:self.pad(),2:self.pad()}
        self.assertTrue(self.trial.released_control())
        self.assertEqual(self.trial.released_slots,{2})
        self.trial.reader.sample.return_value={1:self.pad(150),2:self.pad()}
        self.assertFalse(self.trial.holding())
        self.trial.reader.sample.return_value={1:self.pad(150),2:self.pad(150)}
        self.assertTrue(self.trial.holding())
        self.assertEqual(self.trial.physical_slot,2)
        self.trial.phase="running"
        self.trial.verified_exe=Path(sys.executable)
        self.trial.engine._controller_host_session=self.session
        flags=self.trial.engine.arguments_for(self.trial.settings,"cpu","",self.session,False,executable=self.trial.verified_exe)
        for key,val in {"--controller-host-virtual-slot":"0","--auto-tune-xbox-slot":"1","--controller-slot":"2",
                         "--output-transport":"virtual-xbox","--controller-binding":"left_trigger",
                         "--controller-host-pipe":self.session.pipe_name}.items():
            self.assertEqual(flags[flags.index(key)+1],val)
        self.assertIn("--no-event-action",flags)
        self.trial.reader.sample.return_value={1:self.pad(150),2:self.pad(150,other=10)}
        self.assertFalse(self.trial.holding())
        self.trial.reader.sample.return_value={1:self.pad(150),2:self.pad(150,x=8000)}
        self.assertFalse(self.trial.holding())

    def test_cloud_xbox_requires_both_session_owners(self):
        self.settings.model_path="test.cloud"
        trial=XboxTrial(self.parent,self.settings,"123:456",self.done,Mock())
        trial.keys=self.trial.keys
        trial.manager._session=self.session
        trial.phase="bridge"
        trial._bridge_ready(self.session)
        trial.reader.sample=Mock(return_value={2:self.pad()})
        self.assertTrue(trial.released_control())
        trial.reader.sample.return_value={2:self.pad(55)}
        self.assertTrue(trial.holding())
        trial.phase="running"
        trial.verified_exe=Path(sys.executable)
        trial.engine._controller_host_session=self.session
        try:
            with self.assertRaisesRegex(ValueError,"admitted worker"):
                trial.engine.arguments_for(trial.settings,"cpu","",self.session,False,executable=trial.verified_exe)
            trial.engine._cloud_session=SimpleNamespace(ready={"pid":75},pipe="VaporLock.Cloud.premium."+"b"*32,
                                                       active=True,_stopped=False,job=SimpleNamespace(
                                                           child=SimpleNamespace(process=SimpleNamespace(pid=75))))
            flags=trial.engine.arguments_for(trial.settings,"cpu","",self.session,False,executable=trial.verified_exe)
            self.assertIn("--auto-tune-xbox-slot",flags)
            trial.engine._controller_host_session=None
            with self.assertRaisesRegex(ValueError,"admitted session"):
                trial.engine.arguments_for(trial.settings,"cpu","",self.session,False,executable=trial.verified_exe)
        finally:
            trial.manager._session=None
            trial.engine._cloud_session=None

    def test_service_only_opens_session_and_teardown_waits_for_virtual_device(self):
        self.trial.manager._session=None
        with patch.object(self.trial.manager,"_launch") as launch:
            with patch.object(self.trial.manager,"_session_directory",return_value=Path(self.folder.name)):
                self.trial.guard_ready()
        self.assertEqual(launch.call_args.args[1],"session")
        self.assertNotIn("--install-only",launch.call_args.args[0])
        self.trial.manager._session=self.session
        self.trial.stop()
        self.trial._deliver_if_stopped()
        self.done.assert_not_called()
        self.trial._stop_children()
        self.assertEqual(self.session.stop_file.read_text(),"stop\n")
        self.assertFalse(self.done.call_args.args[0]["verified"])

    def test_no_fallback_to_mouse_capability_for_xbox(self):
        self.assertFalse(self.trial.supported_guard({"auto_tune_trial":1}))
        self.assertTrue(self.trial.supported_guard({"auto_tune_trial":1,"auto_tune_xbox_trial":1}))


if __name__ == "__main__":
    unittest.main()
