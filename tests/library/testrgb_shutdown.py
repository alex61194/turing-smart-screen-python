"""RGB lifecycle tests, without sensors or display hardware."""

import ast
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from tests.library.testscheduler_shutdown import load_shutdown_functions


ROOT = Path(__file__).resolve().parents[2]


def make_rgb_manager():
    parsed = ast.parse((ROOT / 'library/rgb_dynamic.py').read_text(encoding='utf-8'))
    manager_class = next(node for node in parsed.body
                         if isinstance(node, ast.ClassDef) and node.name == 'DynamicRgbManager')
    namespace = {'threading': threading, 'logger': Mock()}
    exec(compile(ast.Module(body=[manager_class], type_ignores=[]), 'rgb_lifecycle_only', 'exec'), namespace)
    manager = namespace['DynamicRgbManager']()
    manager._compute_target_color = Mock(return_value=(1, 2, 3))
    manager._set_color = Mock()
    return manager


class RgbShutdownTests(unittest.TestCase):
    def test_shutdown_interrupts_startup_grace_instead_of_skipping_display_off(self):
        manager = make_rgb_manager()
        entered = threading.Event()

        class GraceEvent(threading.Event):
            def wait(self, timeout=None):
                entered.set()
                return super().wait(timeout)

        manager._stop_event = GraceEvent()
        manager.start()
        worker = manager._thread
        self.assertTrue(entered.wait(1))
        namespace = {
            'sys': SimpleNamespace(modules={
                'library.rgb_dynamic': SimpleNamespace(
                    DynamicRgbManager=SimpleNamespace(_instance=manager)),
            }),
            'time': time, 'threading': threading, 'logger': Mock(),
        }
        load_shutdown_functions(namespace)
        try:
            self.assertTrue(namespace['_stop_display_workers'](timeout=0.5))
            self.assertFalse(worker.is_alive())
            manager._set_color.assert_not_called()
        finally:
            manager.stop()

    def test_stop_during_sensor_read_does_not_send_a_late_color(self):
        manager = make_rgb_manager()
        entered, release = threading.Event(), threading.Event()

        class NoGraceEvent(threading.Event):
            def wait(self, timeout=None):
                return self.is_set() if timeout == 3.0 else super().wait(timeout)

        def compute():
            entered.set()
            release.wait(2)
            return (1, 2, 3)

        manager._stop_event = NoGraceEvent()
        manager._compute_target_color = compute
        manager.start()
        worker = manager._thread
        try:
            self.assertTrue(entered.wait(1))
            manager.stop(wait=False)
        finally:
            release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        manager._set_color.assert_not_called()
        manager.stop()
        manager.stop()  # Idempotent after termination.

    def test_restart_clears_stopped_state_and_color_cache(self):
        manager = make_rgb_manager()
        manager.stop()
        manager._last_color = (1, 2, 3)
        manager.start()
        try:
            self.assertTrue(manager._running)
            self.assertFalse(manager._stop_event.is_set())
            self.assertIsNone(manager._last_color)
        finally:
            manager.stop()
        self.assertIsNone(manager._thread)


if __name__ == '__main__':
    unittest.main()
