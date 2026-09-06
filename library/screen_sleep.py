#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Automatic Screen Sleep Monitor for Turing Smart Screen.

Powers off the LCD display backlight and backplate LEDs when the PC has been
idle for an extended period (default: 10 minutes), provided no media is playing
and no game is actively running. Automatically wakes the screen and restores
the full display as soon as mouse or keyboard input is detected.
"""

import ctypes
import os
import platform
import threading
import time

from library.log import logger
import library.config as config
from library.display import display


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_uint), ('dwTime', ctypes.c_uint)]


class ScreenSleepManager:
    _instance = None
    _lock = threading.Lock()

    def __init__(self, timeout_sec=600):
        self.timeout_sec = timeout_sec
        self._is_sleeping = False
        self._running = False
        self._thread = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    timeout = config.CONFIG_DATA.get('config', {}).get('AUTO_SLEEP_TIMEOUT', 600)
                    cls._instance = cls(timeout_sec=timeout)
        return cls._instance

    def start(self):
        enabled = config.CONFIG_DATA.get('config', {}).get('AUTO_SLEEP', True)
        if not enabled:
            logger.info("Automatic screen sleep is disabled in configuration")
            return

        if not self._running and platform.system() == "Windows":
            self._running = True
            self._thread = threading.Thread(target=self._loop, name="ScreenSleep_Worker", daemon=True)
            self._thread.start()
            logger.info(f"Screen Sleep Monitor started (idle timeout: {self.timeout_sec}s)")

    def _get_idle_seconds(self) -> float:
        try:
            lii = LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
            if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                millis = ctypes.windll.kernel32.GetTickCount() - lii.dwTime
                return max(0.0, millis / 1000.0)
        except Exception:
            pass
        return 0.0

    def _is_system_busy(self) -> bool:
        """Don't sleep if user is listening to music or playing a game."""
        try:
            from library.sensors.sensors_custom import _MediaMonitor
            if _MediaMonitor.get_instance().is_playing():
                return True
        except Exception:
            pass

        try:
            from library import rtss_osd
            if rtss_osd.read_fps() > 0:
                return True
        except Exception:
            pass

        return False

    def _loop(self):
        time.sleep(5.0)  # Initial grace period after startup
        while self._running:
            try:
                idle_sec = self._get_idle_seconds()
                busy = self._is_system_busy()

                if not busy and idle_sec >= self.timeout_sec:
                    if not self._is_sleeping:
                        self._is_sleeping = True
                        logger.info(f"User idle for {idle_sec:.0f}s. Putting Turing display to sleep.")
                        try:
                            display.turn_off()
                        except Exception as e:
                            logger.debug(f"Error turning off display: {e}")
                else:
                    if self._is_sleeping:
                        self._is_sleeping = False
                        logger.info("User activity detected. Waking up Turing display.")
                        try:
                            display.turn_on()
                            display.display_static_images()
                            display.display_static_text()
                            import library.stats as stats
                            stats.refresh_all(forced_refresh=True)
                        except Exception as e:
                            logger.warning(f"Error restoring display after sleep: {e}")

            except Exception as loop_err:
                logger.debug(f"ScreenSleepManager loop exception: {loop_err}")

            time.sleep(2.0)
