import unittest
from unittest.mock import Mock, patch

from fo_intelligence.power_guard import RecordingPowerGuard


class RecordingPowerTests(unittest.TestCase):
    def test_system_only_request_is_released_once(self):
        request = Mock(return_value=1)
        guard = RecordingPowerGuard(request)
        for desired in (False, True, True, False, False):
            guard.update(desired)
        self.assertEqual([call.args for call in request.call_args_list], [(0x80000001,), (0x80000000,)])
        self.assertEqual(guard.status, "idle")

    def test_failed_request_can_recover(self):
        request = Mock(side_effect=[0, 1])
        guard = RecordingPowerGuard(request)
        with patch("fo_intelligence.power_guard.time.monotonic", return_value=100):
            guard.update(True)
            guard.update(True)
        self.assertEqual(guard.status, "unavailable")
        with patch("fo_intelligence.power_guard.time.monotonic", return_value=131):
            guard.update(True)
        self.assertEqual(guard.status, "active")

    def test_unsupported_host_never_calls_windows(self):
        with patch("fo_intelligence.power_guard.sys.platform", "linux"):
            guard = RecordingPowerGuard()
            guard.update(True)
            self.assertEqual(guard.status, "unsupported")
