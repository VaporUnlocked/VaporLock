"""Guarded GUI-engine practice checks for .cloud models and signed Xbox sessions."""

import json
import math
import os
from pathlib import Path
import re
import time

from PySide6.QtCore import QObject, QProcess, Qt, QTimer, Signal

from auto_tune_trial import _PracticeInput, _result, score_trial
from model_probe import inert_settings
from vapor_lock_gui import EngineBridge


class _PracticeTrialBridge(EngineBridge):
    practice_trial_record = Signal(dict)

    def arguments_for(self, settings, provider, *args, executable=None, **kwargs):
        owner = self.parent()
        session = self._cloud_session
        ready = session.ready if session else None
        if owner.is_cloud and (not ready or ready.get("pid") != session.job.child.process.pid or not session.active
                or not session.pipe or getattr(session, "_stopped", True)):
            raise ValueError("The guarded .cloud client lost its admitted worker.")
        if (not owner.is_cloud and session or owner.phase != "running" or owner.cancel.is_set()
                or not owner.holding() or Path(executable) != owner.verified_exe):
            raise ValueError("The guarded client lost its selected practice window or engine.")
        if (not settings.movement_enabled or settings.activation_mode != "hold" or self._observe_only
                or self._mouse_host_session or settings.event_action_enabled or settings.motion_compensation_enabled
                or settings.dataset_enabled or settings.preview_enabled or not settings.desktop_overlay_enabled):
            raise ValueError("Invalid practice output configuration.")
        if owner.manager is None:
            if (settings.output_transport!="mouse" or settings.activation_key!="right"
                    or settings.activation_source!="keyboard" or self._controller_host_session):
                raise ValueError("Invalid mouse practice transport or activation.")
        elif (not owner.session or self._controller_host_session is not owner.session
              or settings.output_transport!="virtual-xbox" or not settings.controller_output_opt_in
              or settings.activation_source!="controller" or settings.controller_binding!="left_trigger"):
            raise ValueError("The Xbox practice client has no admitted session or physical activation.")
        if settings.capture_source not in ("desktop", "window") or (settings.capture_source == "window"
                and getattr(settings,"_capture_window","") != owner.window):
            raise ValueError("The practice window does not match the capture source.")
        flags = super().arguments_for(settings, provider, *args, executable=executable, **kwargs)
        if owner.manager is not None:
            # Mirroring normally scans for a different physical controller at run time.
            # The trial must bind the single, explicitly held physical slot instead.
            flags[flags.index("--controller-slot")+1] = str(owner.physical_slot)
            flags.extend(("--auto-tune-xbox-slot", str(owner.physical_slot-1)))
        # The base launch path appends ONLY its own session pipe and checked worker PID.
        flags.extend(("--auto-tune-trial", f"{owner.window}:{os.getpid()}"))
        return flags


class CloudTrial(QObject):
    def __init__(self, parent, settings, window, completed, progress):
        super().__init__(parent)
        self.window = window
        self.completed = completed
        self.progress = progress
        self.cancel = parent.cancel
        self.is_cloud = Path(settings.model_path).suffix.lower()==".cloud"
        self.manager = self.session = None
        self.settings = inert_settings(settings)
        self.settings.movement_enabled = self.settings.desktop_overlay_enabled = True
        self.settings.activation_source = "keyboard"
        self.settings.activation_mode = "hold"
        self.settings.activation_key = "right"
        self.settings.manual_target_lock_enabled = False
        self.settings._capture_window = window if settings.capture_source == "window" else ""
        self.valid_source = (settings.output_transport == "mouse" and settings.capture_source in ("desktop","window")
                             and Path(settings.model_path).suffix.lower() == ".cloud")
        self.engine = _PracticeTrialBridge(self)
        self.engine.practice_trial_record.connect(self._record)
        self.engine.message.connect(self._message)
        self.engine.startup_rejected.connect(self._rejected)
        self.engine.state_changed.connect(self._state)
        self.probe = QProcess(self)
        self.probe.finished.connect(self._probed)
        self.probe.errorOccurred.connect(self._probe_error)
        self.probe.readyReadStandardOutput.connect(self._probe_output)
        self.probe.setStandardErrorFile(QProcess.nullDevice())
        self.clock = QTimer(self)
        self.clock.setTimerType(Qt.TimerType.PreciseTimer)
        self.clock.setInterval(15)
        self.clock.timeout.connect(self._tick)
        self.phase = "idle"
        self.deadline = 0.
        self.verified_exe = None
        self.keys = None
        self.released = False
        self.held_since = None
        self.probe_bytes = bytearray()
        self.samples = []
        self.result = None
        self.last_message = ""

    def start(self):
        if self.phase != "idle":
            return
        if (self.cancel.is_set() or not self.valid_source or os.name != "nt"
                or not isinstance(self.window,str) or not re.fullmatch(r"[1-9][0-9]{0,19}:[1-9][0-9]{0,9}", self.window)):
            self._finish("Choose a supported local model, an enabled output device and a practice window.")
            return
        try:
            hwnd,pid = map(int, self.window.split(":"))
            self.keys = _PracticeInput(hwnd, pid, self.settings.quick_release_key)
            provider = "cpu" if self.is_cloud else self.settings.provider
            exe, environment = self.engine.launch_for(provider, require_model=not self.is_cloud)
            if not exe:
                raise ValueError("The selected native inference engine is unavailable.")
            self.verified_exe = Path(exe)
            self.probe.setProcessEnvironment(environment)
            self.probe.setWorkingDirectory(str(self.verified_exe.parent))
            self.phase = "probe"
            self.deadline = time.monotonic()+8
            self.clock.start()
            self.probe.start(str(self.verified_exe), ["--headless","--capabilities"])
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            self._finish(str(error))

    def _probe_output(self):
        chunk = bytes(self.probe.read(4097-len(self.probe_bytes)))
        self.probe_bytes.extend(chunk)
        if len(self.probe_bytes)>4096 and self.phase=="probe":
            self._finish("Invalid capabilities response from the native engine.")

    def _probe_error(self, _error):
        if self.phase=="probe":
            self._finish("Could not check the native engine's practice capabilities.")

    def _probed(self, code, exit_status):
        if self.phase != "probe":
            return
        self._probe_output()
        if self.phase != "probe":
            return
        try:
            record = json.loads(self.probe_bytes)
        except (ValueError, UnicodeError):
            record = {}
        if (code != 0 or exit_status != QProcess.ExitStatus.NormalExit or not isinstance(record,dict)
                or record.get("type")!="capabilities" or not self.supported_guard(record)):
            self._finish("The native engine needs an update for guarded practice verification.")
            return
        self.guard_ready()

    def supported_guard(self, record):
        return record.get("auto_tune_trial")==1

    def guard_ready(self):
        self.phase = "hold"
        self.deadline = time.monotonic()+60
        self.progress("Release right mouse, aim 12–150 pixels beside a stationary dummy, then hold right mouse.")

    def holding(self):
        return self.keys.focused() and self.keys.down(0x02) and not self.keys.stopped()

    def released_control(self):
        return not self.keys.down(0x02)

    def _tick(self):
        if self.phase=="stopping":
            self._deliver_if_stopped()
            return
        if self.cancel.is_set():
            self.stop()
            return
        now = time.monotonic()
        if now >= self.deadline:
            reason = ("No held aim was detected in the selected practice window." if self.phase=="hold"
                      else "The guarded practice check timed out.")
            self._finish(reason)
            return
        if self.phase == "hold":
            if self.keys.stopped():
                self.stop()
                return
            if self.released_control():
                self.released = True
            if self.released and self.holding():
                if self.held_since is None:
                    self.held_since = now
                if now-self.held_since >= .15:
                    self.phase = "running"
                    self.deadline = now+60  # Includes cold .cloud model loading; the native trial itself is six seconds.
                    self.progress("Keep holding the practice control while the model loads and the dummy is checked.")
                    try:
                        self.engine.start(self.settings, controller_host_session=self.session)
                    except (RuntimeError, ValueError, OSError) as error:
                        self._finish(str(error))
            else:
                self.held_since = None
        elif self.phase=="running" and not self.holding():
            self._finish("The practice window, held aim button or pause control changed.")

    def _record(self, record):
        if self.phase != "running" or self.cancel.is_set():
            return
        if record.get("type")=="trial-sample":
            if len(self.samples)>=32768:
                self._finish("Too many observations in a six-second practice check.")
                return
            self.samples.append(record)
        elif record.get("type")=="trial-end":
            self.result = score_trial(self.samples, record)
            self._finish()

    def _message(self, detail):
        self.last_message = str(detail)[:360]

    def _rejected(self):
        if self.phase=="running":
            self._finish(self.last_message or "The native engine or model worker rejected the practice check.")

    def _state(self, state):
        if state=="Stopped" and self.phase=="running":
            self._finish(self.last_message or "The engine stopped before reporting a completed practice check.")

    def stop(self):
        self._finish("Practice verification was cancelled.")

    def _finish(self, reason=None):
        if self.phase in ("done","stopping"):
            return
        if reason is not None:
            self.result = _result(reason)
        self.phase = "stopping"
        if self.probe.state()!=QProcess.ProcessState.NotRunning:
            self.probe.kill()
        self.clock.start()
        # Leave the stdout batch or stateChanged call before stopping its source.
        QTimer.singleShot(0, self._stop_children)

    def _stop_children(self):
        if self.phase=="stopping":
            self.engine.stop()
            if self.manager is not None:
                self.manager.stop_session()
            self._deliver_if_stopped()

    def _deliver_if_stopped(self):
        if (self.phase!="stopping" or self.engine.active or self.probe.state()!=QProcess.ProcessState.NotRunning
                or self.manager is not None and not self.manager.safely_stopped()):
            return
        self.phase = "done"
        self.clock.stop()
        callback, self.completed = self.completed, None
        if callback:
            callback(self.result if not self.cancel.is_set() else _result("Practice verification was cancelled."))
        self.deleteLater()


class XboxTrial(CloudTrial):
    """A new session on the existing signed service, with a distinct physical input slot."""

    def __init__(self, parent, settings, window, completed, progress):
        super().__init__(parent,settings,window,completed,progress)
        from tuning_tools import ControllerReader
        from vapor_lock_gui import XboxCompatibleBridgeManager
        self.manager = XboxCompatibleBridgeManager(self)
        self.manager.session_ready.connect(self._bridge_ready)
        self.manager.completed.connect(self._bridge_completed)
        self.manager.status.connect(progress)
        self.reader = ControllerReader()
        self.physical_slot = None  # GUI and ControllerReader are one-based; trial wire is zero-based.
        self.released_slots = set()
        self.configured_slot = settings.controller_slot
        self.identity = settings.virtual_controller_identity
        self.settings.output_transport = "virtual-xbox"
        self.settings.activation_source = "controller"
        self.settings.controller_binding = "left_trigger"
        self.settings.virtual_controller_manual_priority = True
        self.valid_source = (settings.output_transport == "virtual-xbox" and settings.controller_output_opt_in
                             and self.identity=="vapor-lock-xbox-one-windows"
                             and settings.capture_source in ("desktop","window")
                             and Path(settings.model_path).suffix.lower() in (".cloud",".onnx"))

    def start(self):
        if self.phase!="idle":
            return
        if not self.settings.controller_output_opt_in:
            self._finish("Enable Xbox One output in this profile to verify the virtual controller.")
            return
        if not self.is_cloud and self.settings.provider=="auto":
            self._finish("The practice check requires the inference provider measured for this model.")
            return
        super().start()

    def supported_guard(self, record):
        return super().supported_guard(record) and record.get("auto_tune_xbox_trial")==1

    def guard_ready(self):
        if self.reader.get_state is None:
            self._finish("Physical Xbox input is unavailable for practice verification.")
            return
        self.phase = "bridge"
        self.deadline = time.monotonic()+40
        self.progress("Opening the installed Xbox One service for the practice check.")
        try:
            self.manager.start_session(self.identity)
        except (OSError, ValueError, RuntimeError) as error:
            self._finish(str(error))

    def _bridge_ready(self, session):
        if self.phase!="bridge" or self.cancel.is_set():
            self.stop()
            return
        if session is not self.manager._session or session.profile!=self.identity:
            self._finish("The Xbox One session identity could not be verified.")
            return
        try:
            with session.status_file.open("rb") as source:
                record = json.loads(source.read(8193))
        except (OSError, ValueError):
            record = {}
        slot = session.virtual_slot
        if (not isinstance(record,dict) or record.get("state")!="ready" or record.get("profile")!=self.identity
                or not re.fullmatch(r"VaporLockController-[0-9a-f]{32}", session.pipe_name)):
            self._finish("The Xbox One host reported a different or incomplete session. Stop the session and retry Auto-Tune.")
            return
        if record.get("protocol_version")!=self.manager.PROTOCOL_VERSION or record.get("signed_usb_transport") is not True:
            self._finish("This session did not confirm the signed Xbox One transport. Stop the session, open "
                         "Aim & Output → Xbox One controller settings in the updated VaporLock build, and choose "
                         "Install controller support, then Install / repair. Then retry Auto-Tune.")
            return
        if type(slot) is not int or slot not in range(4) or type(record.get("virtual_slot")) is not int or record["virtual_slot"]!=slot:
            self._finish("Windows could not identify the virtual controller slot. Stop the session, then retry "
                         "and move the physical stick when prompted to distinguish the two controllers.")
            return
        if self.settings.virtual_controller_mode=="slot0-proxy" and slot!=0:
            self._finish("Mirroring requires the virtual controller in slot 1. Choose New virtual controller or free slot 1.")
            return
        self.session=session
        self.phase="hold"
        self.deadline=time.monotonic()+60
        self.progress("Aim 12–150 pixels beside the dummy. Release both triggers, center both sticks, then hold only the physical left trigger.")

    def _bridge_completed(self, successful, reason):
        if self.phase not in ("done","stopping"):
            self._finish(reason or "The signed Xbox One session closed before verification.")

    def _eligible_pads(self):
        virtual_slot = self.session.virtual_slot+1
        # In mirrored mode creating the virtual device may displace the original slot.
        configured = self.configured_slot
        if self.settings.virtual_controller_mode=="slot0-proxy" and configured==virtual_slot:
            configured=0
        return {n:pad for n,pad in self.reader.sample().items()
                if n!=virtual_slot and configured in (0,n) and self.physical_slot in (None,n)}

    @staticmethod
    def _neutral(pad):
        return (not pad.buttons and pad.right_trigger==0
                and math.hypot(pad.lx,pad.ly)<=2400 and math.hypot(pad.rx,pad.ry)<=2400)

    def released_control(self):
        for slot,pad in self._eligible_pads().items():
            if self._neutral(pad) and pad.left_trigger<self.settings.controller_trigger_release:
                self.released_slots.add(slot)
        return bool(self.released_slots)

    def holding(self):
        if not self.session or not self.keys.focused() or self.keys.stopped():
            return False
        threshold = max(30,self.settings.controller_trigger_press)
        held=[n for n,pad in self._eligible_pads().items()
              if n in self.released_slots and self._neutral(pad) and pad.left_trigger>=threshold]
        if len(held)!=1:
            return False
        self.physical_slot=held[0]
        self.settings.controller_slot=self.physical_slot
        return True
