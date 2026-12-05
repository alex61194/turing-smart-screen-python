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

from library.log import logger
import library.config as config
from library.display import display


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_uint), ('dwTime', ctypes.c_uint)]


_TICK_COUNT_WRAP = 1 << 32


class ScreenSleepManager:
    _instance = None
    _lock = threading.Lock()

    def __init__(self, timeout_sec=600):
        self.timeout_sec = timeout_sec
        self._is_sleeping = False
        self._running = False
        self._thread = None
        self._stop_event = threading.Event()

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
            self._stop_event.clear()
            self._running = True
            self._thread = threading.Thread(target=self._loop, name="ScreenSleep_Worker", daemon=True)
            self._thread.start()
            logger.info(f"Screen Sleep Monitor started (idle timeout: {self.timeout_sec}s)")

    def stop(self, wait=True, timeout=3.0):
        """Stop monitoring and optionally wait a bounded time for its worker."""
        self._running = False
        self._stop_event.set()
        thread = self._thread
        if thread is None or thread is threading.current_thread():
            return

        if wait and thread.is_alive():
            thread.join(timeout=max(0.0, float(timeout)))

        if not thread.is_alive():
            self._thread = None

    def _get_idle_seconds(self) -> float:
        try:
            lii = LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
            if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                try:
                    get_tick_count64 = ctypes.windll.kernel32.GetTickCount64
                    get_tick_count64.restype = ctypes.c_ulonglong
                    now_ms = int(get_tick_count64())

                    # LASTINPUTINFO.dwTime is still a 32-bit tick count. Place it
                    # in the most recent 64-bit epoch so input immediately before
                    # a 32-bit wrap is measured correctly immediately after it.
                    last_input_ms = (now_ms & ~(_TICK_COUNT_WRAP - 1)) | int(lii.dwTime)
                    if last_input_ms > now_ms:
                        last_input_ms -= _TICK_COUNT_WRAP
                    millis = now_ms - last_input_ms
                except Exception:
                    get_tick_count = ctypes.windll.kernel32.GetTickCount
                    get_tick_count.restype = ctypes.c_ulong
                    now_ms = int(get_tick_count())
                    millis = (now_ms - int(lii.dwTime)) & (_TICK_COUNT_WRAP - 1)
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
        if self._stop_event.wait(5.0):  # Initial grace period after startup
            return

        while self._running:
            try:
                idle_sec = self._get_idle_seconds()
                busy = self._is_system_busy()

                if not busy and idle_sec >= self.timeout_sec:
                    if not self._is_sleeping:
                        self._is_sleeping = True
                        logger.info(f"User idle for {idle_sec:.0f}s. Putting Turing display to sleep.")
                        try:
                            import inspect
                            sig = inspect.signature(display.turn_off)
                            if "bypass_queue" in sig.parameters:
                                display.turn_off(bypass_queue=True)
                            else:
                                display.turn_off()
                        except Exception as e:
                            logger.debug(f"Error turning off display: {e}")
                else:
                    if self._is_sleeping:
                        self._is_sleeping = False
                        logger.info("User activity detected. Waking up Turing display.")
                        try:
                            import library.stats as stats
                            # Same lock as the game/normal theme switch in main.py:
                            # otherwise THEME_DATA can change mid-redraw (KeyError
                            # on keys like 'HARDWARE_BADGE').
                            with config.theme_lock:
                                display.turn_on()
                                display.display_static_images()
                                display.display_static_text()
                                stats.refresh_all(forced_refresh=True)
                        except Exception as e:
                            logger.warning(f"Error restoring display after sleep: {e}")

            except Exception as loop_err:
                logger.debug(f"ScreenSleepManager loop exception: {loop_err}")

            if self._stop_event.wait(2.0):
                break
