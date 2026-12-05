import ctypes
import importlib.util
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import Mock, patch


_library_module = types.ModuleType("library")
_library_module.__path__ = []
_log_module = types.ModuleType("library.log")
_log_module.logger = Mock()
_config_module = types.ModuleType("library.config")
_config_module.CONFIG_DATA = {}
_display_module = types.ModuleType("library.display")
_display_module.display = Mock()

_library_module.log = _log_module
_library_module.config = _config_module
_library_module.display = _display_module

_module_path = Path(__file__).resolve().parents[2] / "library" / "screen_sleep.py"
_module_spec = importlib.util.spec_from_file_location(
    "_screen_sleep_under_test", _module_path
)
screen_sleep = importlib.util.module_from_spec(_module_spec)
with patch.dict(
    sys.modules,
    {
        "library": _library_module,
        "library.log": _log_module,
        "library.config": _config_module,
        "library.display": _display_module,
    },
):
    _module_spec.loader.exec_module(screen_sleep)


class _WindowsFunction:
    def __init__(self, return_value):
        self.return_value = return_value
        self.restype = None

    def __call__(self, *args):
        return self.return_value


class _GetLastInputInfo:
    def __init__(self, dw_time):
        self.dw_time = dw_time

    def __call__(self, info_pointer):
        info = ctypes.cast(
            info_pointer, ctypes.POINTER(screen_sleep.LASTINPUTINFO)
        ).contents
        info.dwTime = self.dw_time
        return 1


class ScreenSleepIdleTimeTest(unittest.TestCase):
    def _idle_seconds(self, now_ms, last_input_ms):
        get_tick_count64 = _WindowsFunction(now_ms)
        fake_windll = types.SimpleNamespace(
            user32=types.SimpleNamespace(
                GetLastInputInfo=_GetLastInputInfo(last_input_ms)
            ),
            kernel32=types.SimpleNamespace(GetTickCount64=get_tick_count64),
        )

        with patch.object(screen_sleep.ctypes, "windll", fake_windll, create=True):
            idle_seconds = screen_sleep.ScreenSleepManager()._get_idle_seconds()

        self.assertIs(get_tick_count64.restype, ctypes.c_ulonglong)
        return idle_seconds

    def test_idle_time_before_32_bit_tick_wrap(self):
        now_ms = (1 << 32) - 100
        self.assertAlmostEqual(
            self._idle_seconds(now_ms, now_ms - 1500),
            1.5,
        )

    def test_idle_time_across_32_bit_tick_wrap(self):
        now_ms = (1 << 32) + 250
        last_input_ms = (1 << 32) - 750
        self.assertAlmostEqual(
            self._idle_seconds(now_ms, last_input_ms),
            1.0,
        )


class ScreenSleepStopTest(unittest.TestCase):
    def test_stop_is_idempotent_and_wait_is_bounded(self):
        manager = screen_sleep.ScreenSleepManager()
        worker = Mock()
        worker.is_alive.side_effect = [True, True, False]
        manager._running = True
        manager._thread = worker

        manager.stop(wait=False)
        manager.stop(timeout=0.25)

        self.assertFalse(manager._running)
        worker.join.assert_called_once_with(timeout=0.25)
        self.assertIsNone(manager._thread)

    def test_stop_does_not_join_current_thread(self):
        manager = screen_sleep.ScreenSleepManager()
        worker = Mock()
        manager._running = True
        manager._thread = worker

        with patch.object(screen_sleep.threading, "current_thread", return_value=worker):
            manager.stop()

        self.assertFalse(manager._running)
        worker.join.assert_not_called()

    def test_stop_interrupts_startup_grace_period(self):
        manager = screen_sleep.ScreenSleepManager()
        manager._stop_event.set()

        with patch.object(screen_sleep.platform, "system", return_value="Windows"):
            manager.start()

        self.assertFalse(manager._stop_event.is_set())
        worker = manager._thread
        started_at = time.monotonic()
        manager.stop(timeout=1.0)

        self.assertLess(time.monotonic() - started_at, 1.0)
        self.assertTrue(manager._stop_event.is_set())
        self.assertFalse(worker.is_alive())
        self.assertIsNone(manager._thread)


if __name__ == "__main__":
    unittest.main()
