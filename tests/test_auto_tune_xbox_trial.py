"""Exercise the Xbox practice bridge with isolated Qt process/session fixtures."""

import json
from pathlib import Path
import sys
import threading
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
from auto_tune_xbox_trial import XboxTrial
from vapor_lock_gui import Settings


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
            current = root / "build" / f"controller-host-{gui.PRODUCT_VERSION}" / development.name
            current.parent.mkdir()
            current.touch()
            self.assertEqual(self.trial.manager._host_executable(), current)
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

    def running(self):
        """Admit one held physical controller and the signed session."""
        self.trial._bridge_ready(self.session)
        self.trial.reader.sample=Mock(return_value={2:self.pad()})
        self.assertTrue(self.trial.released_control())
        self.trial.reader.sample.return_value={2:self.pad(150)}
        self.assertTrue(self.trial.holding())
        self.trial.phase="running"
        self.trial.verified_exe=Path(sys.executable)
        self.trial.engine._controller_host_session=self.session

    def flags(self):
        return self.trial.engine.arguments_for(self.trial.settings,"cpu","",self.session,False,
                                               executable=self.trial.verified_exe)

    def test_focus_session_or_configuration_mismatch_prevents_native_launch(self):
        self.running()
        self.assertIn("--auto-tune-trial",self.flags())
        self.assertTrue(self.settings.controller_output_opt_in)
        self.trial.keys.focused.return_value=False
        with self.assertRaisesRegex(ValueError,"practice window"):
            self.flags()
        self.trial.keys.focused.return_value=True
        self.trial.engine._controller_host_session=None
        with self.assertRaisesRegex(ValueError,"admitted session"):
            self.flags()
        self.trial.engine._controller_host_session=self.session
        self.trial.settings.capture_source="window"
        self.trial.settings._capture_window="500:600"
        with self.assertRaisesRegex(ValueError,"capture source"):
            self.flags()

    def test_only_native_model_files_are_accepted(self):
        for name,accepted in (("test.onnx",True),("test.ONNX",True),("test.pt",False),("",False)):
            self.settings.model_path=name
            trial=XboxTrial(self.parent,self.settings,"123:456",Mock(),Mock())
            self.assertEqual(trial.valid_source,accepted,name)

    def test_native_messages_reach_the_score_after_every_owner_stops(self):
        samples=[{"type":"trial-sample","initial_error":70.,"frame":i,"track":1,"ms":i*80.,
                  "error":70. if not i else 1.5} for i in range(10)]
        end={"type":"trial-end","completed":True,"reason":"Trial completed.","writes":4,"failures":0,"last_age_ms":14.}
        script="print("+repr("\n".join(json.dumps(row) for row in [*samples,end]))+")"
        self.trial.phase="running"
        engine=self.trial.engine
        engine.process.blockSignals(True)
        engine.process.start(sys.executable,["-c",script])
        self.assertTrue(engine.process.waitForFinished(5000))
        try:
            engine._read_output()
            self.assertEqual(self.trial.phase,"stopping")
            with patch.object(self.trial.manager,"safely_stopped",return_value=False):
                self.trial._deliver_if_stopped()
                self.done.assert_not_called()
            with patch.object(self.trial.manager,"safely_stopped",return_value=True):
                self.trial._deliver_if_stopped()
            self.assertTrue(self.done.call_args.args[0]["verified"])
            self.assertEqual(self.done.call_args.args[0]["observed_frames"],len(samples))
        finally:
            engine.process.blockSignals(False)

    def test_cancel_discards_even_a_completed_result(self):
        self.trial.result={"verified":True}
        self.parent.cancel.set()
        self.trial.stop()
        with patch.object(self.trial.manager,"safely_stopped",return_value=True):
            self.trial._deliver_if_stopped()
        self.assertFalse(self.done.call_args.args[0]["verified"])

    def test_no_fallback_to_mouse_capability_for_xbox(self):
        self.assertFalse(self.trial.supported_guard({"auto_tune_trial":1}))
        self.assertTrue(self.trial.supported_guard({"auto_tune_trial":1,"auto_tune_xbox_trial":1}))


if __name__ == "__main__":
    unittest.main()
