# SPDX-License-Identifier: GPL-3.0-or-later
import sys
import threading
import types
import unittest
from unittest.mock import Mock, patch

import library
from tests.library.testscheduler_shutdown import load_scheduler


class SchedulerUpdateTests(unittest.TestCase):
    def test_backlog_preserves_complete_widget_updates(self):
        scheduler = load_scheduler()
        config = scheduler.config
        painted = []
        def bitmap(value):
            painted.append(value)
        bitmap.__name__ = '_write_bitmap_frame'
        for value in range(250):
            config.update_queue.put((bitmap, [value]))
        config.update_queue.put((lambda: setattr(scheduler, 'STOPPING', True), []))
        worker = threading.Thread(target=scheduler.QueueHandler.__wrapped__)
        worker.start()
        worker.join(timeout=2)
        if worker.is_alive():
            scheduler.STOPPING = True
            worker.join(timeout=1)
            self.fail('Queue worker did not finish')
        self.assertEqual(painted, list(range(250)))
        self.assertEqual(config.update_queue.unfinished_tasks, 0)

    def test_carousel_uses_existing_renderer(self):
        scheduler = load_scheduler()
        config = scheduler.config
        config.CONFIG_DATA = {'config':{'THEME':'Home'}}
        config.load_theme = Mock(return_value=True)
        scheduler.stats.refresh_all = Mock()
        scheduler._carousel = Mock()
        scheduler._carousel.tick.return_value = 'PC'
        screen = types.ModuleType('library.display')
        screen.display = Mock()
        rtss = types.ModuleType('library.rtss_osd')
        rtss.read_fps = Mock(return_value=0)
        action = scheduler.ThemeCarousel.__wrapped__.__wrapped__
        with patch.dict(sys.modules, {'library.display':screen,'library.rtss_osd':rtss}), patch.object(library, 'rtss_osd',rtss,create=True):
            action()
        scheduler._carousel.tick.assert_called_once_with('Home',paused=False)
        config.load_theme.assert_called_once_with('PC')
        screen.display.display_static_images.assert_called_once()
        screen.display.display_static_text.assert_called_once()
        scheduler.stats.refresh_all.assert_called_once_with(forced_refresh=True)

    def test_disabled_carousel_does_not_change_theme(self):
        scheduler = load_scheduler()
        config = scheduler.config
        config.CONFIG_DATA = {'config':{'THEME':'Home'}}
        config.load_theme = Mock()
        scheduler._carousel = Mock()
        scheduler._carousel.tick.return_value = None
        screen = types.ModuleType('library.display')
        screen.display = Mock()
        rtss = types.ModuleType('library.rtss_osd')
        rtss.read_fps = Mock(return_value=0)
        with patch.dict(sys.modules, {'library.display':screen,'library.rtss_osd':rtss}), patch.object(library,'rtss_osd',rtss,create=True):
            scheduler.ThemeCarousel.__wrapped__.__wrapped__()
        config.load_theme.assert_not_called()
        screen.display.display_static_images.assert_not_called()
