"""Reference proxy edit restrictions preserve native operation boundaries."""
from dataclasses import asdict
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, PropertyMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))

from settings_208_guards import edit_reason, STOPPED_FIELDS
from vapor_lock_gui import Settings


class EditGuardTests(unittest.TestCase):
    def center(self):
        return SimpleNamespace(settings=Settings(), _tuning_locked=False,
            _native_closing=False, _profile_transition_pending=False,
            _policy_start_pending=False, _pending_controller_start=None,
            _live_owner=None, t=lambda text: text,
            engine=SimpleNamespace(active=False, _controller_host_session=None),
            xbox_compatible_bridge=SimpleNamespace(preparing=False, safely_stopped=lambda: True),
            model_probe_busy=lambda: False)

    def test_active_capture_blocks_native_stopped_fields_but_keeps_live_tuning(self):
        center = self.center()
        center.engine.active = True
        for field in STOPPED_FIELDS:
            self.assertIsNotNone(edit_reason(center, field), field)
        for field in ('gain', 'movement_smoothing', 'anchor_x', 'response_curve'):
            self.assertIsNone(edit_reason(center, field), field)
        for field in ('capture_source', 'video_device', 'video_file', 'video_full_frame'):
            self.assertIn('Stop capture', edit_reason(center, field))

    def test_all_pending_native_operations_are_respected(self):
        variants = (
            lambda c: setattr(c, '_policy_start_pending', True),
            lambda c: setattr(c, '_pending_controller_start', object()),
            lambda c: setattr(c.xbox_compatible_bridge, 'preparing', True),
            lambda c: setattr(c.xbox_compatible_bridge, 'safely_stopped', lambda: False),
            lambda c: setattr(c.engine, '_controller_host_session', object()),
            lambda c: setattr(c, 'model_probe_busy', lambda: True),
        )
        for change in variants:
            center = self.center()
            change(center)
            self.assertIsNotNone(edit_reason(center, 'crosshair_calibration'))

    def test_lock_transition_and_native_owner_deny_without_notifications(self):
        center = self.center()
        center._tuning_locked = True
        self.assertIn('Unlock', edit_reason(center, 'gain'))
        center._tuning_locked = False
        center._profile_transition_pending = True
        self.assertIn('transition', edit_reason(center, 'gain'))
        center._profile_transition_pending = False
        center._live_owner = SimpleNamespace(_transition=None, authorize=Mock(return_value=False))
        self.assertIsNotNone(edit_reason(center, 'gain'))
        center._live_owner.authorize.assert_called_once_with('setNumericSetting')
        center._live_owner._transition = object()
        self.assertIn('transition', edit_reason(center, 'gain'))

    def test_managed_identity_and_model_confidence_match_native_availability(self):
        center = self.center()
        self.assertIn('managed', edit_reason(center, 'virtual_controller_identity'))
        center._manual_confidence_editor = SimpleNamespace(isEnabled=lambda: False,
                                                          toolTip=lambda: 'Using saved model cutoff.')
        self.assertEqual(edit_reason(center, 'confidence'), 'Using saved model cutoff.')
        center._manual_confidence_editor.isEnabled = lambda: True
        self.assertIsNone(edit_reason(center, 'confidence'))

    def test_real_control_center_capture_guard_has_no_settings_side_effects(self):
        from test_control_desk import control_desk
        with tempfile.TemporaryDirectory() as folder, control_desk(Path(folder)) as (_, center):
            before = asdict(center.settings)
            with patch.object(type(center.engine), 'active', new_callable=PropertyMock, return_value=True):
                self.assertIsNotNone(edit_reason(center, 'inference_cuda_device'))
                self.assertIsNone(edit_reason(center, 'gain'))
            self.assertEqual(asdict(center.settings), before)


if __name__ == '__main__':
    unittest.main()
