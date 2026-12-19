"""Native profile workflow for camera calibration, measured drills and verification."""
from copy import deepcopy
from dataclasses import replace
import math
import queue
import threading
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout)

from auto_tune_fields import field_report
from auto_tune_profiles import has_restore, restored_profile, save_copy
from batch4_guard import EditGuard, editable
from window_capture import windows_for_capture


def add_profile_actions(center, layout):
    from vapor_lock_gui import PROFILE_DIRECTORY
    start = QPushButton(center.t('Magic Auto-Tune'))
    start.setObjectName('magicAutoTune')
    start.setToolTip('Measure this profile in a practice window after a three-second countdown.')
    start.setProperty('missionPrimary', True)
    start.clicked.connect(lambda: open_tuner(center))
    layout.addWidget(center._tuning_lock.wrap(start))
    if has_restore(PROFILE_DIRECTORY, center._active_profile_path):
        recheck = QPushButton(center.t('Recheck camera response'))
        recheck.clicked.connect(lambda: open_tuner(center, camera_only=True))
        layout.addWidget(center._tuning_lock.wrap(recheck))
        undo = QPushButton(center.t('Restore before Auto-Tune'))
        undo.clicked.connect(lambda: restore(center))
        layout.addWidget(center._tuning_lock.wrap(undo))


def restore(center):
    from vapor_lock_gui import PROFILE_DIRECTORY
    if not editable(center, 'openProfile', stopped=True):
        center.log('INFO', 'Stop the active operation and unlock tuning to restore this profile.')
        return
    try:
        previous, path = restored_profile(PROFILE_DIRECTORY, center._active_profile_path, center.settings,
                                          center.portable_profile, center.prepare_profile_bytes)
        if not center.commit_profile_replacement(previous, path):
            raise ValueError('The current operation prevented restoring the profile.')
        center.log('INFO', 'Restored the settings from before Magic Auto-Tune.')
    except (OSError, ValueError, TypeError) as error:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(center, 'Magic Auto-Tune', str(error))


def open_tuner(center, *, camera_only=False):
    from vapor_lock_gui import _NATIVE_INJECTION
    previous = getattr(center, '_auto_tune_dialog', None)
    if previous is not None:
        previous.show()
        previous.raise_()
        return
    if (_NATIVE_INJECTION is not None or not editable(center, 'saveProfile', stopped=True)
            or center.relative_mouse_elevation.preparing):
        from PySide6.QtWidgets import QMessageBox
        message = 'Stop the active operation and unlock tuning before starting Magic Auto-Tune.'
        center.log('INFO', message)
        QMessageBox.information(center, 'Magic Auto-Tune', message)
        return
    dialog = TuneDialog(center, camera_only=camera_only)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    center._auto_tune_dialog = dialog
    dialog.finished.connect(lambda: setattr(center, '_auto_tune_dialog', None))
    dialog.open()
    if dialog.window_choice.currentData():
        dialog.start()


def drill_summary(result):
    first, second = result['baseline'], result['candidate']
    pairs = (('settle_ms', 'Settle time', ' ms', 1), ('overshoot_px', 'Stationary overshoot', ' px', 1),
             ('rms_error_px', 'Tracking error (RMS)', ' px', 1), ('wrong_fraction', 'Wrong dummy', '%', 100),
             ('coverage', 'Correct selections', '%', 100), ('missed', 'Missed acquisitions', '', 1))
    return '\n'.join(f'{label}: {first[key]*scale:.2f}{unit} → {second[key]*scale:.2f}{unit}'
                     for key, label, unit, scale in pairs if key in first and key in second)


class TuneDialog(QDialog):
    def __init__(self, center, *, camera_only=False):
        super().__init__(center)
        self.center = center
        self.camera_only = camera_only
        self.original = deepcopy(center.settings)
        self.guard = EditGuard(center, 'saveProfile')
        self.setWindowTitle(center.t('Magic Auto-Tune'))
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(630, 480)
        layout = QVBoxLayout(self)
        self.instructions = QLabel(self)
        self.instructions.setWordWrap(True)
        layout.addWidget(self.instructions)
        self.window_choice = QComboBox(self)
        self.window_choice.setProperty('_vaporlock_i18n_skip', True)
        self.window_choice.setAccessibleName('Practice window')
        self.window_choice.addItem('Choose your practice window…', None)
        capture_input = getattr(center, 'capture_input', None)
        selected = capture_input.window.currentData() if capture_input and self.original.capture_source == 'window' else None
        for title, hwnd, pid in windows_for_capture():
            key = f'{hwnd}:{pid}'
            self.window_choice.addItem(title, key)
            if key == selected:
                self.window_choice.setCurrentIndex(self.window_choice.count()-1)
        layout.addWidget(self.window_choice)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setAccessibleName('Auto-tune status')
        layout.addWidget(self.status)
        self.coverage_toggle = QPushButton('Review all profile settings', self)
        self.coverage_toggle.setCheckable(True)
        self.coverage_toggle.toggled.connect(lambda _: self.review(self.heading))
        layout.addWidget(self.coverage_toggle)
        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        self.details.setAccessibleName('Calibration results and profile setting coverage')
        layout.addWidget(self.details, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.action = QPushButton('Start countdown', self)
        self.action.clicked.connect(self.primary)
        self.close_button = QPushButton('Close', self)
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.action)
        actions.addStretch()
        actions.addWidget(self.close_button)
        self.events = queue.SimpleQueue()
        self.cancel = threading.Event()
        self.worker = self.probe = None
        self.measurement = {}
        self.result = {}
        self.accepted = {}
        self.checked = set()
        self.phase = 'ready'
        self.deadline = 0.
        self.close_pending = False
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        if self.original.output_transport == 'virtual-xbox':
            guidance = ('Face a textured wall with the usual optic. Hold the left trigger. Slowly sweep the selected '
                        'stick horizontally and vertically from neutral past halfway. Repeat both directions for 18 seconds.')
        else:
            guidance = ('Face a textured wall with your usual optic. During the countdown, switch to the practice window '
                        'and hold right mouse. Keep the mouse still while the camera makes small movements. '
                        'Release the button to end a movement test.')
        self.instructions.setText(guidance)
        self.review('These are the settings in the selected profile.')
        self.status.setText(f'Profile: {self.original.profile_name}')

    @property
    def busy(self):
        return self.phase in {'countdown', 'measuring', 'timing', 'drills', 'trial-countdown', 'trial', 'stopping'}

    def review(self, heading):
        self.heading = heading
        rows = field_report(self.original, self.accepted, self.checked)
        groups = []
        for status in ('tuned', 'verified', 'could not measure', 'kept by choice'):
            items = [row for row in rows if row['status'] == status]
            if items:
                if status != 'tuned' and not self.coverage_toggle.isChecked():
                    groups.append(f'{status.capitalize()}: {len(items)}')
                    continue
                lines = []
                for row in items:
                    field = row['field']
                    change = (f' ({getattr(self.original, field)} → {self.accepted[field]})'
                              if status == 'tuned' else '')
                    lines.append(f"{field.replace('_', ' ')}{change} — {row['reason']}")
                groups.append(f'{status.capitalize()} ({len(items)})\n'+'\n'.join(lines))
        self.details.setPlainText(heading+'\n\n'+'\n\n'.join(groups))

    def primary(self):
        if self.phase == 'ready':
            self.start()
        elif self.phase == 'verify':
            self.countdown('trial-countdown')
        elif self.phase == 'passed':
            self.save()

    def start(self):
        if self.phase != 'ready':
            return
        if self.original.response_curve == "abcurves":
            self.fail("Auto-Tune does not score ABCurves trajectories. Choose Linear or Quadratic to run it; this profile is unchanged.")
            return
        if not self.window_choice.currentData():
            self.status.setText('Choose the practice window to start its three-second countdown.')
            return
        if self.original.capture_source not in ('desktop', 'window'):
            self.fail('Camera calibration requires a desktop or selected-window capture with visible camera feedback.')
            return
        if self.original.output_transport not in ('mouse', 'virtual-xbox'):
            self.fail('This output device does not yet have a measured calibration routine.')
            return
        if (self.original.output_transport == 'virtual-xbox'
                and self.original.virtual_controller_mode == 'keyboard-mouse'):
            self.fail('Calibration needs a physical controller. Choose Mirror my controller or New virtual controller first.')
            return
        self.target = self.window_choice.currentData()
        self.hwnd, self.pid = map(int, self.target.split(':'))
        if self.original.capture_source == 'window':
            # The capture HWND is session-local. Use the same selection when
            # the user later starts a normal session from this workspace.
            capture = self.center.capture_input
            index = capture.window.findData(self.target)
            if index < 0:
                capture.refresh_windows()
                index = capture.window.findData(self.target)
            if index < 0:
                self.fail('The selected practice window has closed. Choose its current window under Capture.')
                return
            capture.window.setCurrentIndex(index)
        self.countdown('countdown')

    def countdown(self, phase):
        if not self.guard.current() or not editable(self.center, 'saveProfile', stopped=True):
            self.fail('The profile or active operation changed. Reopen Auto-Tune when the session is stopped.')
            return
        self.phase = phase
        self.deadline = time.monotonic() + 3.
        self.window_choice.setEnabled(False)
        self.action.setEnabled(False)
        self.close_button.setText('Cancel')
        self.center.set_start_enabled(False)
        self.tick()

    def launch(self, phase, function, *args, **kwargs):
        self.phase = phase
        self.action.setEnabled(False)
        self.close_button.setText('Cancel')
        self.center.set_start_enabled(False)
        events, cancel = self.events, self.cancel

        def run():
            try:
                value = function(*args, cancel, lambda msg: events.put(('message', str(msg))), **kwargs)
                events.put(('done', value))
            except Exception as error:
                events.put(('error', str(error) or type(error).__name__))
        self.worker = threading.Thread(target=run, name='VaporLock Auto-Tune', daemon=True)
        self.worker.start()

    def tick(self):
        if self.close_pending and not self.probe and not (self.worker and self.worker.is_alive()):
            self.timer.stop()
            self.phase = 'finished'
            self.center.set_start_enabled(not self.center.engine.active)
            super().reject()
            return
        if self.phase in ('countdown', 'trial-countdown'):
            remaining = math.ceil(self.deadline - time.monotonic())
            if remaining > 0:
                self.status.setText(f'Starting in {remaining}…')
            elif not self.guard.current():
                self.fail('The active profile changed. Reopen Auto-Tune on the current profile.')
            elif self.phase == 'countdown':
                from auto_tune_measure import run_measurement
                self.status.setText('Waiting for the practice window and held input…')
                self.launch('measuring', run_measurement, self.original, self.hwnd, self.pid)
            else:
                self.begin_trial()
        while not self.events.empty():
            kind, value = self.events.get()
            if self.cancel.is_set():
                continue
            if kind == 'message':
                self.status.setText(value[:400])
            elif kind == 'error':
                self.fail(value)
            elif self.phase == 'measuring':
                self.measured(value)
            elif self.phase == 'drills':
                self.scored(value)
            elif self.phase == 'trial':
                self.trial_finished(value)

    def measured(self, value):
        self.measurement = dict(value)
        if value.get('type') == 'physical-stick':
            self.summary = (f"Physical stick response: {value['turn_rate_x']:.1f} horizontal and "
                            f"{value['turn_rate_y']:.1f} vertical px/s. Dead zone {value['controller_output_deadzone']:.3f}.")
        else:
            self.summary = (f"Camera scale: {value['input_units_per_pixel_x']:.3f} horizontal and "
                            f"{value['input_units_per_pixel_y']:.3f} vertical counts/px. "
                            f"Visible response: {value['delay_ms']:.1f} ms. "
                            f"Held-out displacement error: {value['heldout_max_error_px']:.2f} px.")
        self.review(self.summary)
        if self.camera_only:
            if value.get('type') == 'physical-stick':
                comparisons = [('controller_output_deadzone', 'Stick dead zone')]
            else:
                comparisons = [('input_units_per_pixel_x', 'Horizontal counts/px'),
                               ('input_units_per_pixel_y', 'Vertical counts/px')]
            for key, label in comparisons:
                self.summary += f'\n{label}: saved {getattr(self.original,key):.3f}, measured {value[key]:.3f}.'
            self.fail('Camera recheck complete. Run full Auto-Tune to verify and save new settings.')
            return
        from vapor_lock_gui import resolve_product_path
        if not self.original.model_path or not resolve_product_path(self.original.model_path).is_file():
            self.fail('Camera measured. Select a local model in this profile to time it and verify a tuning candidate.')
            return
        from auto_tune_observe import ObserveProbe
        self.phase = 'timing'
        self.status.setText('Measuring fresh frames and inference time with your model and capture settings…')
        def ready():
            return self.check_window_geometry().focused(self.cancel)
        self.probe = ObserveProbe(self, self.original, self.target, self.timed, ready=ready)
        self.probe.start()

    def check_window_geometry(self):
        from auto_tune_measure import practice_window
        window = practice_window(self.original, self.hwnd, self.pid)
        patch = window.patch()
        if self.measurement.get('calibration_patch', patch) != patch:
            raise ValueError('The practice window moved or resized after calibration. Run Auto-Tune again.')
        return window

    def timed(self, measurement, reason):
        self.probe = None
        if self.cancel.is_set():
            return
        if not measurement:
            self.fail(f'Pipeline timing was inconclusive. {reason}')
            return
        from vapor_lock_gui import EngineBridge
        from auto_tune_drills import tune_profile
        self.measurement.update(measurement)
        self.checked.update(('model_path', 'provider'))
        exe, _ = EngineBridge.launch_for('cpu')
        if not exe:
            self.fail('The native engine for the practice drills is unavailable.')
            return
        self.measurement['drill_executable'] = str(exe)
        self.summary += (f"\nActual {measurement['provider_used']} pipeline: {measurement['inference_ms']:.2f} ms "
                         f"inference, {measurement['capture_interval_ms']:.2f} ms per fresh capture.")
        self.status.setText('Comparing the current profile and candidates on repeatable dummy drills…')
        self.launch('drills', tune_profile, self.original, self.measurement)

    def scored(self, result):
        self.result = result
        self.summary += '\n\nNative practice drills, simulated dummies (baseline → candidate)\n' + drill_summary(result)
        self.review(self.summary)
        if not result.get('verified') or not result.get('changes'):
            if result.get('verified'):
                self.checked.update(result.get('verified_fields', ()))
            self.fail(result.get('reason') or 'No candidate passed the independent drills.')
            return
        self.phase = 'verify'
        if self.original.output_transport == 'virtual-xbox':
            self.instructions.setText('Aim 12–150 pixels beside one stationary dummy. Switch to the practice window '
                                      'and release the left trigger. Once the Xbox One session is ready, hold the left '
                                      'trigger with both sticks centered and other buttons released.')
        else:
            self.instructions.setText('Aim 12–150 pixels beside one stationary dummy. Start the check, switch to '
                                      'the practice window, then release and hold right mouse again after the countdown. '
                                      'Keep the button held and the mouse still for the six-second check.')
        self.status.setText('Candidate passed the independent drills. Run the practice check before saving.')
        self.action.setText('Verify in practice')
        self.action.setEnabled(True)
        self.close_button.setText('Close')
        self.center.set_start_enabled(True)

    def begin_trial(self):
        from auto_tune_trial import run_trial
        from model_probe import inert_settings
        from vapor_lock_gui import EngineBridge
        if 'calibration_patch' in self.measurement:
            try:
                self.check_window_geometry()
            except (OSError, RuntimeError, ValueError) as error:
                self.fail(str(error))
                return
        candidate = replace(self.original, **self.result['changes'])
        provider = self.measurement['provider_used']
        if candidate.output_transport == 'virtual-xbox':
            from auto_tune_xbox_trial import XboxTrial
            self.phase = 'trial'
            self.probe = XboxTrial(self, replace(candidate, provider=provider), self.target,
                               self.owned_trial_finished, self.status.setText)
            self.probe.start()
            return
        exe, env = EngineBridge.launch_for(provider, require_model=True)
        if not exe:
            self.fail('The measured inference engine is unavailable.')
            return
        safe = inert_settings(candidate)
        safe.movement_enabled = True
        safe.activation_source, safe.activation_mode, safe.activation_key = 'keyboard', 'hold', 'right'
        safe.manual_target_lock_enabled = False
        safe._capture_window = self.target
        try:
            args = EngineBridge.arguments_for(safe, provider, api_observations=True, executable=exe)
            self.launch('trial', run_trial, safe, self.hwnd, self.pid, executable=exe,
                        arguments=args, environment={key:env.value(key) for key in env.keys()})
        except (ValueError, RuntimeError, OSError) as error:
            self.fail(str(error))

    def owned_trial_finished(self, trial):
        self.probe = None
        if not self.cancel.is_set():
            self.trial_finished(trial)

    def trial_finished(self, trial):
        if trial.get('verified'):
            detail = (f"Live practice check: {trial['initial_error_px']:.1f} → {trial['final_error_px']:.1f} px; "
                      f"settled in {trial['settle_ms']:.0f} ms.")
        else:
            self.phase = 'verify'
            self.status.setText(trial.get('reason') or 'The dummy check did not verify settling.')
            self.action.setText('Retry practice check')
            self.action.setEnabled(True)
            self.close_button.setText('Close')
            self.center.set_start_enabled(True)
            return
        self.accepted = self.result['changes']
        self.checked.update(self.result.get('verified_fields', ()))
        self.summary += '\n\n'+detail
        self.review(self.summary)
        self.phase = 'passed'
        self.status.setText('Verified. Save the result as a separate profile.')
        self.action.setText('Save tuned copy')
        self.action.setEnabled(True)
        self.close_button.setText('Close')
        self.center.set_start_enabled(True)

    def save(self):
        from vapor_lock_gui import PROFILE_DIRECTORY
        if not self.guard.current() or self.center.engine.active:
            self.fail('The source profile changed. Reopen Auto-Tune to calibrate the current settings.')
            return
        try:
            path = save_copy(PROFILE_DIRECTORY, self.original, self.accepted, self.center._active_profile_path,
                             self.center.portable_profile, self.center.prepare_profile_bytes, self.guard.current)
        except (OSError, TypeError, ValueError) as error:
            self.status.setText(str(error))
            return
        self.center._api_catalog_cache = None
        self.center.profile_cards.refresh()
        self.center.refresh_profile_quick_switch()
        self.phase = 'saved'
        self.action.setEnabled(False)
        self.status.setText(f'Saved {path.name}. Select it in Profiles to use it.')
        self.center.log('INFO', f'Magic Auto-Tune saved {path.name}.')

    def fail(self, message):
        self.phase = 'finished'
        self.status.setText(str(message)[:600])
        self.action.setEnabled(False)
        self.close_button.setText('Close')
        self.review(getattr(self, 'summary', '') or 'Auto-Tune finished without a verified profile.')
        self.center.set_start_enabled(True)

    def cancel_run(self):
        self.cancel.set()
        self.close_pending = True
        self.phase = 'stopping'
        self.status.setText('Stopping Auto-Tune…')
        self.action.setEnabled(False)
        if self.probe is not None:
            self.probe.stop()

    def reject(self):
        if self.busy:
            self.cancel_run()
            return
        self.timer.stop()
        super().reject()
