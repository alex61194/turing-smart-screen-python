#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dynamic Reactive RGB Backplate LED Controller for Turing Monitor.

Monitors environmental solar status in RoomStatus (Emerald on surplus, Amber on grid)
and thermal/gaming telemetry in GamingOverlay (Neon Red on high temp, Cyan/Purple in normal).
"""

import threading
import time
import math
from library.log import logger
import library.config as config
from library.display import display


class DynamicRgbManager:
    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self._running = False
        self._thread = None
        self._last_color = None
        self._stop_event = threading.Event()

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        if not self._running:
            self._stop_event.clear()
            self._last_color = None
            self._running = True
            self._thread = threading.Thread(target=self._loop, name="DynamicRGB_Worker", daemon=True)
            self._thread.start()
            logger.info("Dynamic Reactive RGB LED Controller started")

    def stop(self, wait=True, timeout=3.0):
        """Disarm RGB updates and wake the worker from its grace/idle waits."""
        self._running = False
        self._stop_event.set()
        worker = self._thread
        if worker is None or worker is threading.current_thread():
            return
        if wait and worker.is_alive():
            worker.join(timeout=max(0.0, float(timeout)))
        if not worker.is_alive():
            self._thread = None

    def _loop(self):
        if self._stop_event.wait(3.0):  # Wait for startup and sensors
            return
        while self._running:
            try:
                target_color = self._compute_target_color()
                if self._stop_event.is_set():
                    break
                if target_color and target_color != self._last_color:
                    self._set_color(target_color)
                    self._last_color = target_color
            except Exception as e:
                logger.debug(f"Dynamic RGB error: {e}")
            if self._stop_event.wait(2.0):
                break

    def _compute_target_color(self):
        current_theme = config.CONFIG_DATA.get('config', {}).get('THEME', 'RoomStatus')

        if 'Gaming' in current_theme:
            # Check thermal and GPU load
            try:
                from library.sensors import sensors
                from library.sensors.sensors_custom import _get_active_hw_sensors
                s = _get_active_hw_sensors()
                if s:
                    _, _, _, _, gpu_temp = s.Gpu.stats()
                    cpu_temp = s.Cpu.temperature()
                    gpu_load = s.Gpu.load()
                else:
                    _, _, _, _, gpu_temp = sensors.Gpu.stats()
                    cpu_temp = sensors.Cpu.temperature()
                    gpu_load, _, _, _, _ = sensors.Gpu.stats()

                # Thermal alert: GPU > 75°C or CPU > 80°C -> Neon Red
                if (gpu_temp and not math.isnan(gpu_temp) and gpu_temp >= 75) or \
                   (cpu_temp and not math.isnan(cpu_temp) and cpu_temp >= 80):
                    return (244, 63, 94)  # Red Alert

                # High performance load -> Cyber Purple
                if gpu_load and not math.isnan(gpu_load) and gpu_load >= 85:
                    return (168, 85, 247)  # Cyber Purple

                # Standard gaming -> Electric Cyan
                return (0, 240, 255)
            except Exception:
                return (0, 240, 255)

        else:
            # RoomStatus mode: Solar & Energy reactive
            try:
                from library.sensors.sensors_custom import _FusionSolarMonitor, _MideaACMonitor
                solar_data = _FusionSolarMonitor.get_instance().get_data()
                surplus = solar_data.get("surplus_w", 0)
                grid = solar_data.get("grid_w", 0)

                # If generating surplus (> 50 W) -> Emerald Green
                if surplus > 50:
                    return (16, 185, 129)

                # If consuming from grid (> 50 W) -> Solar Amber
                if grid > 50 or surplus < -50:
                    return (245, 158, 11)

                # If AC is cooling -> Cyan Blue
                ac_power = _MideaACMonitor.get_instance().get_power()
                if ac_power:
                    return (0, 240, 255)

                # Normal resting state -> Electric Cyan
                return (0, 240, 255)
            except Exception:
                return (0, 240, 255)

    def _set_color(self, color):
        try:
            if hasattr(display, 'lcd') and display.lcd:
                display.lcd.SetBackplateLedColor(color)
                logger.debug(f"Dynamic RGB backplate LED set to {color}")
        except Exception as e:
            logger.debug(f"Error setting RGB backplate LED: {e}")
