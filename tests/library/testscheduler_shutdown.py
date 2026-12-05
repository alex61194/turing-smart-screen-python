"""Queue/shutdown regressions with no sensor, network or serial imports."""

import ast
import importlib.util
import queue
from pathlib import Path
import sys
import threading
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]


def load_scheduler():
    library = ModuleType('library')
    library.__path__ = []
    config = ModuleType('library.config')
    config.update_queue = queue.Queue()
    config.theme_lock = threading.RLock()
    config.THEME_DATA = {}
    stats = ModuleType('library.stats')
    log = ModuleType('library.log')
    log.logger = Mock()
    library.config, library.stats, library.log = config, stats, log
    spec = importlib.util.spec_from_file_location('scheduler_under_test', ROOT / 'library/scheduler.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        'library': library, 'library.config': config,
        'library.stats': stats, 'library.log': log,
    }):
        spec.loader.exec_module(module)
    return module


class SchedulerShutdownTests(unittest.TestCase):
    def setUp(self):
        self.scheduler = load_scheduler()
        self.pending = self.scheduler.config.update_queue
        self.worker = None

    def tearDown(self):
        self.scheduler.stop_queue()
        if self.worker is not None:
            self.worker.join(2)
            self.assertFalse(self.worker.is_alive())

    def test_backlog_does_not_drop_fragments(self):
        sent = []
        finished = threading.Event()
        for index in range(self.scheduler.MAX_QUEUE_SIZE + 50):
            self.pending.put((sent.append, [index]))
        self.pending.put((finished.set, []))
        self.worker = self.scheduler.QueueHandler()
        self.assertTrue(finished.wait(2))
        self.assertEqual(sent, list(range(self.scheduler.MAX_QUEUE_SIZE + 50)))

    def test_shutdown_discards_waiting_work_but_tracks_in_flight(self):
        entered, release = threading.Event(), threading.Event()
        sent = []

        def current_write():
            entered.set()
            release.wait(2)
            sent.append('current')

        self.pending.put((current_write, []))
        self.worker = self.scheduler.QueueHandler()
        self.assertTrue(entered.wait(2))
        self.pending.put((sent.append, ['leftover']))
        try:
            self.assertEqual(self.scheduler.stop_queue(), 1)
            self.assertFalse(self.scheduler.is_queue_empty())
            self.assertEqual(self.pending.unfinished_tasks, 1)
        finally:
            release.set()
        self.worker.join(2)
        self.assertEqual(sent, ['current'])
        self.assertTrue(self.scheduler.is_queue_empty())
        self.assertEqual(self.pending.unfinished_tasks, 0)

    def test_stop_between_dequeue_and_execution_skips_command(self):
        taken, release = threading.Event(), threading.Event()

        class DelayedQueue(queue.Queue):
            def get(self, *args, **kwargs):
                item = super().get(*args, **kwargs)
                taken.set()
                release.wait(2)
                return item

        pending = DelayedQueue()
        self.scheduler.config.update_queue = pending
        command = Mock()
        pending.put((command, []))
        self.worker = self.scheduler.QueueHandler()
        self.assertTrue(taken.wait(2))
        try:
            self.assertEqual(self.scheduler.stop_queue(), 0)
            self.assertFalse(self.scheduler.is_queue_empty())
        finally:
            release.set()
        self.worker.join(2)
        command.assert_not_called()
        self.assertTrue(self.scheduler.is_queue_empty())

    def test_sentinel_and_failed_commands_finish_their_queue_tasks(self):
        finished = threading.Event()
        self.pending.put((None, []))
        self.pending.put((Mock(side_effect=RuntimeError('disconnected')), []))
        self.pending.put((finished.set, []))
        self.worker = self.scheduler.QueueHandler()
        self.assertTrue(finished.wait(2))
        self.scheduler.stop_queue()
        self.worker.join(2)
        self.assertEqual(self.pending.unfinished_tasks, 0)

    def test_discard_notifies_join_waiter(self):
        self.pending.put((Mock(), []))
        finished = threading.Event()

        def join():
            self.pending.join()
            finished.set()

        waiter = threading.Thread(target=join, daemon=True)
        waiter.start()
        self.assertEqual(self.scheduler.discard_pending_queue(), 1)
        self.assertTrue(finished.wait(2))
        waiter.join(2)
        self.assertEqual(self.scheduler.discard_pending_queue(), 0)

    def test_scheduled_action_waiting_for_theme_lock_does_not_run_after_stop(self):
        action = Mock()
        with self.scheduler.config.theme_lock:
            producer = threading.Thread(target=self.scheduler.schedule(0.01)(action), daemon=True)
            producer.start()
            self.scheduler.stop_queue()
        producer.join(2)
        self.assertFalse(producer.is_alive())
        action.assert_not_called()


def load_shutdown_functions(namespace):
    """Execute only shutdown functions, never main.py's startup/hardware code."""
    source = ast.parse((ROOT / 'main.py').read_text(encoding='utf-8'))
    names = {'wait_for_empty_queue', '_stop_display_workers', 'clean_stop'}
    selected = [node for node in ast.walk(source)
                if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=selected, type_ignores=[]), 'main_shutdown_only', 'exec'), namespace)


class MainShutdownTests(unittest.TestCase):
    def make_shutdown(self, idle=True, workers_stopped=True):
        events = []
        scheduler = SimpleNamespace(
            stop_queue=lambda: events.append('stop'),
            discard_pending_queue=lambda: events.append('discard'),
        )
        display = SimpleNamespace(
            turn_off=lambda **kwargs: events.append('off'),
            lcd=SimpleNamespace(closeSerial=lambda: events.append('close')),
        )
        namespace = {
            'scheduler': scheduler, 'display': display,
            '_clean_stop_lock': threading.Lock(), 'logger': Mock(),
            'threading': threading, 'time': SimpleNamespace(sleep=lambda seconds: None),
            'sys': SimpleNamespace(exit=Mock(side_effect=SystemExit)),
            'os': SimpleNamespace(_exit=Mock(side_effect=SystemExit)),
        }
        load_shutdown_functions(namespace)

        def wait(timeout):
            events.append('wait')
            return idle

        def stop_workers():
            events.append('workers')
            return workers_stopped

        namespace['wait_for_empty_queue'] = wait
        namespace['_stop_display_workers'] = stop_workers
        return namespace, events

    def test_off_and_close_happen_only_after_consumer_is_idle(self):
        namespace, events = self.make_shutdown()
        with self.assertRaises(SystemExit):
            namespace['clean_stop']()
        self.assertEqual(events, ['stop', 'workers', 'discard', 'wait', 'off', 'close', 'discard'])
        namespace['clean_stop']()  # A second Windows shutdown event is ignored.
        self.assertEqual(events.count('off'), 1)

    def test_shutdown_never_closes_port_over_an_active_write(self):
        namespace, events = self.make_shutdown(idle=False)
        with self.assertRaises(SystemExit):
            namespace['clean_stop']()
        self.assertNotIn('off', events)
        self.assertNotIn('close', events)

    def test_shutdown_never_closes_port_over_an_active_background_worker(self):
        namespace, events = self.make_shutdown(workers_stopped=False)
        with self.assertRaises(SystemExit):
            namespace['clean_stop']()
        self.assertNotIn('off', events)
        self.assertNotIn('close', events)

    def test_wait_counts_in_flight_work_and_reports_timeout(self):
        namespace = {'scheduler': SimpleNamespace(is_queue_empty=lambda: False),
                     'time': time, 'logger': Mock()}
        load_shutdown_functions(namespace)
        self.assertFalse(namespace['wait_for_empty_queue'](0.01))

    def test_worker_shutdown_uses_existing_instance_without_importing(self):
        worker = Mock()
        worker.is_alive.return_value = False
        manager = SimpleNamespace(stop=Mock(), _thread=worker)
        namespace = {
            'sys': SimpleNamespace(modules={
                'library.screen_sleep': SimpleNamespace(
                    ScreenSleepManager=SimpleNamespace(_instance=manager)),
            }),
            'time': time, 'threading': threading, 'logger': Mock(),
        }
        load_shutdown_functions(namespace)
        self.assertTrue(namespace['_stop_display_workers']())
        manager.stop.assert_called_once_with(wait=False)
        worker.join.assert_called_once()


if __name__ == '__main__':
    unittest.main()
