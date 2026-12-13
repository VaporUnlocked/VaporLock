"""Time the selected profile with the normal engine running in Observe mode."""
import math

from PySide6.QtCore import QObject, QTimer

from model_discovery import reported_model_confidence, uses_saved_model_confidence
from model_probe import inert_settings
from tuning_tools import InferenceMeasurement


class PipelineSample:
    def __init__(self, *, require_model_confidence=False):
        self.work = InferenceMeasurement()
        self.first = None
        self.geometry = None
        self.require_model_confidence = require_model_confidence
        self.model_confidence = None

    def observe(self, stats):
        if self.require_model_confidence:
            confidence = reported_model_confidence(stats)
            if confidence is None:
                raise ValueError('The native engine did not confirm the saved .vl confidence.')
            if self.model_confidence is not None and confidence != self.model_confidence:
                raise ValueError('The saved .vl confidence changed during pipeline timing.')
            self.model_confidence = confidence
        geometry = (stats.get('capture_width'), stats.get('capture_height'))
        if all(type(v) is int and 0 < v <= 65536 for v in geometry):
            if self.geometry and geometry != self.geometry:
                raise ValueError('The capture size changed during pipeline timing. Run Auto-Tune at one window size.')
            self.geometry = geometry
        self.work.observe(stats)
        captures, uptime = stats.get('capture_total'), stats.get('uptime_seconds')
        if (type(captures) is not int or captures < 0 or type(uptime) not in (int, float)
                or not math.isfinite(uptime) or uptime < 0 or self.work.baseline is None):
            return None
        if self.first is None:
            self.first = captures, uptime
            return None
        work = self.work.result()
        count = captures - self.first[0]
        seconds = uptime - self.first[1]
        if not work or count < 8 or seconds < 2:
            return None
        result = {'inference_ms': work['inference_ms'], 'model_ms': work['model_ms'],
                  'capture_interval_ms': 1000 * seconds / count, 'frames': work['frames'],
                  'capture_frames': count, 'seconds': round(seconds, 2)}
        if self.geometry:
            result.update(capture_width=self.geometry[0], capture_height=self.geometry[1])
        if self.model_confidence is not None:
            result['confidence_threshold'] = self.model_confidence
        return result


class ObserveProbe(QObject):
    """Own the benchmark and its child processes independently of the user's session."""
    def __init__(self, parent, settings, window, completed, ready=None):
        from vapor_lock_gui import EngineBridge
        super().__init__(parent)
        self.engine = EngineBridge(self)
        self.settings = inert_settings(settings)
        if self.settings.capture_source == 'window':
            self.settings._capture_window = window
        self.completed = completed
        self.ready = ready
        self.sample = PipelineSample(require_model_confidence=uses_saved_model_confidence(
            self.settings.model_path, self.settings.use_model_confidence))
        self.result = None
        self.reason = 'The selected model did not produce enough fresh frames.'
        self.stopping = False
        self.failed = False
        self.engine.telemetry.connect(self._stats)
        self.engine.message.connect(self._message)
        self.engine.state_changed.connect(self._state)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.stop)

    def start(self):
        self.timer.start(45000)
        try:
            self.engine.start(self.settings, observe_only=True)
        except (OSError, ValueError, RuntimeError) as error:
            self.reason = str(error)
            self.stop()

    def _message(self, msg):
        if msg and not self.failed:
            self.reason = str(msg)[:400]

    def _stats(self, stats):
        if self.stopping or self.failed or self.result is not None:
            return
        try:
            if self.ready is not None and not self.ready():
                raise ValueError('The selected practice window lost focus during pipeline timing.')
            self.result = self.sample.observe(stats)
        except (OSError, RuntimeError, ValueError) as error:
            self.failed, self.reason = True, str(error)
            QTimer.singleShot(0, self.stop)
            return
        if self.result:
            self.result['provider_used'] = self.engine.active_provider
            # Leave the QProcess stdout handler before stopping its child.
            QTimer.singleShot(0, self.stop)

    def _state(self, state):
        if state == 'Stopped' and not self.stopping:
            QTimer.singleShot(0, self.stop)

    def stop(self):
        if not self.stopping:
            self.stopping = True
            self.timer.stop()
            self.engine.stop()
        if self.engine.active:
            QTimer.singleShot(50, self.stop)
        elif self.completed:
            done, self.completed = self.completed, None
            done(self.result, self.reason)
            self.deleteLater()
