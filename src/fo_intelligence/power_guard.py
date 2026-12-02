"""Keep a live Windows recorder awake while allowing the display to lock or sleep."""
import ctypes
import sys
import time

_CONTINUOUS = 0x80000000
_SYSTEM_REQUIRED = 0x00000001


def _windows_request(flags):
    set_state = ctypes.windll.kernel32.SetThreadExecutionState
    set_state.argtypes = [ctypes.c_uint32]
    set_state.restype = ctypes.c_uint32
    return set_state(flags)


class RecordingPowerGuard:
    """Call update and release from the same long-lived recorder thread."""

    def __init__(self, request=None):
        self._request = request or (_windows_request if sys.platform == "win32" else None)
        self._held = False
        self._retry_after = 0.0
        self.status = "idle" if self._request else "unsupported"

    def update(self, active):
        if self._request is None:
            return
        if active == self._held:
            self.status = "active" if active else "idle"
            self._retry_after = 0.0
            return
        if time.monotonic() < self._retry_after:
            return
        try:
            succeeded = self._request(_CONTINUOUS | (_SYSTEM_REQUIRED if active else 0))
        except (OSError, AttributeError):
            succeeded = False
        if succeeded:
            self._held = active
            self._retry_after = 0.0
            self.status = "active" if active else "idle"
        else:
            self.status = "unavailable"
            self._retry_after = time.monotonic() + 30
