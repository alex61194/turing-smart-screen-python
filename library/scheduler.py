# SPDX-License-Identifier: GPL-3.0-or-later
#
# turing-smart-screen-python - a Python system monitor and library for USB-C displays like Turing Smart Screen or XuanFang
# https://github.com/mathoudebine/turing-smart-screen-python/
#
# Copyright (C) 2021 Matthieu Houdebine (mathoudebine)
# Copyright (C) 2022 Rollbacke
# Copyright (C) 2022 Ebag333
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import queue
import sched
import threading
import time
from datetime import timedelta
from functools import wraps

import library.config as config
import library.stats as stats
from library.log import logger

STOPPING = False
_last_error_log = {}  # job -> ultimo aviso (time.monotonic)
# This is a warning threshold, not a discard limit: individual queue items
# may be fragments of the same LCD image and must stay in order.
MAX_QUEUE_SIZE = 400


def async_job(threadname=None):
    """ wrapper to handle asynchronous threads """

    def decorator(func):
        """ Decorator to extend async_func """

        @wraps(func)
        def async_func(*args, **kwargs):
            """ create an asynchronous function to wrap around our thread """
            func_hl = threading.Thread(target=func, name=threadname, args=args, kwargs=kwargs, daemon=True)
            func_hl.start()
            return func_hl

        return async_func

    return decorator


def _resolve_stat_interval(stat_name, default=3.0):
    try:
        stats_data = config.THEME_DATA.get('STATS', {})
        sub = stats_data.get(stat_name, {})
        if not isinstance(sub, dict):
            return default
        if "INTERVAL" in sub and sub["INTERVAL"] is not None and float(sub["INTERVAL"]) > 0:
            return float(sub["INTERVAL"])
        for k in ["PERCENTAGE", "USED", "LOAD", "TEMPERATURE", "FREQUENCY", "FAN_SPEED", "POWER", "DAY", "HOUR", "TEXT", "LINE_GRAPH"]:
            if k in sub and isinstance(sub[k], dict) and sub[k].get("INTERVAL"):
                try:
                    if float(sub[k]["INTERVAL"]) > 0:
                        return float(sub[k]["INTERVAL"])
                except (TypeError, ValueError):
                    pass
        return default
    except Exception:
        return default


def _resolve_weather_interval(default=300.0):
    try:
        stats_data = config.THEME_DATA.get('STATS', {})
        sub = stats_data.get('WEATHER', {})
        if isinstance(sub, dict) and sub.get("INTERVAL"):
            try:
                return max(300.0, float(sub["INTERVAL"]))
            except (TypeError, ValueError):
                pass
        return default
    except Exception:
        return default


def schedule(interval):
    """ wrapper to schedule asynchronous threads """

    def decorator(func):
        """ Decorator to extend periodic """

        def periodic(scheduler, periodic_interval, action, actionargs=()):
            """ Wrap the scheduler with our periodic interval """
            if STOPPING:
                return
            sec = periodic_interval() if callable(periodic_interval) else periodic_interval
            if not STOPPING and sec > 0:
                # If the program is not stopping: re-schedule the task for future execution
                scheduler.enter(sec, 1, periodic,
                                (scheduler, periodic_interval, action, actionargs))
            try:
                with config.theme_lock:
                    if not STOPPING:
                        action(*actionargs)
            except Exception as e:
                # Visible pero sin inundar el log: un mismo job como mucho una vez por minuto
                name = getattr(action, "__qualname__", str(action))
                now = time.monotonic()
                if now - _last_error_log.get(name, 0.0) >= 60:
                    _last_error_log[name] = now
                    logger.warning(f"Scheduled job '{name}' failed, skipping this cycle: {e}")

        @wraps(func)
        def wrap(
                *args,
                **kwargs
        ):
            """ Wrapper to create our schedule and run it at the appropriate time """
            sec = interval() if callable(interval) else interval
            if sec == 0:
                return
            while not STOPPING:
                try:
                    scheduler = sched.scheduler(time.time, time.sleep)
                    periodic(scheduler, interval, func)
                    scheduler.run()
                except Exception as loop_e:
                    logger.debug(f"Scheduler loop restarted: {loop_e}")
                    time.sleep(1)

        return wrap

    return decorator


@async_job("CPU_Percentage")
@schedule(lambda: _resolve_stat_interval('CPU', default=3.0))
def CPUPercentage():
    """ Refresh the CPU Percentage """
    stats.CPU.percentage()


@async_job("CPU_Frequency")
@schedule(lambda: _resolve_stat_interval('CPU', default=3.0))
def CPUFrequency():
    """ Refresh the CPU Frequency """
    stats.CPU.frequency()


@async_job("CPU_Load")
@schedule(lambda: _resolve_stat_interval('CPU', default=5.0))
def CPULoad():
    """ Refresh the CPU Load """
    stats.CPU.load()


@async_job("CPU_Temp")
@schedule(lambda: _resolve_stat_interval('CPU', default=3.0))
def CPUTemperature():
    """ Refresh the CPU Temperature """
    stats.CPU.temperature()


@async_job("CPU_FanSpeed")
@schedule(lambda: _resolve_stat_interval('CPU', default=5.0))
def CPUFanSpeed():
    """ Refresh the CPU Fan Speed """
    stats.CPU.fan_speed()


@async_job("CPU_Power")
@schedule(lambda: _resolve_stat_interval('CPU', default=3.0))
def CPUPower():
    """ Refresh the CPU Power """
    stats.CPU.power()


@async_job("GPU_Stats")
@schedule(lambda: _resolve_stat_interval('GPU', default=3.0))
def GpuStats():
    """ Refresh the GPU Stats """
    stats.Gpu.stats()


@async_job("Memory_Stats")
@schedule(lambda: _resolve_stat_interval('MEMORY', default=3.0))
def MemoryStats():
    stats.Memory.stats()


@async_job("Disk_Stats")
@schedule(lambda: _resolve_stat_interval('DISK', default=5.0))
def DiskStats():
    stats.Disk.stats()


@async_job("Net_Stats")
@schedule(lambda: _resolve_stat_interval('NET', default=3.0))
def NetStats():
    stats.Net.stats()


@async_job("Date_Stats")
@schedule(lambda: _resolve_stat_interval('DATE', default=3.0))
def DateStats():
    stats.Date.stats()


@async_job("SystemUptime_Stats")
@schedule(lambda: _resolve_stat_interval('UPTIME', default=3.0))
def SystemUptimeStats():
    stats.SystemUptime.stats()


@async_job("Custom_Stats")
@schedule(lambda: _resolve_stat_interval('CUSTOM', default=3.0))
def CustomStats():
    stats.Custom.stats()


@async_job("Weather_Stats")
@schedule(lambda: _resolve_weather_interval(default=600.0))
def WeatherStats():
    stats.Weather.stats()


@async_job("Ping_Stats")
@schedule(lambda: _resolve_stat_interval('PING', default=5.0))
def PingStats():
    stats.Ping.stats()


@async_job("Queue_Handler")
def QueueHandler():
    """Immortal worker thread that processes serial commands to the LCD display."""
    logger.info("Serial QueueHandler worker started")
    backlog_warned = False
    while not STOPPING:
        try:
            qsize = config.update_queue.qsize()
            if qsize > MAX_QUEUE_SIZE and not backlog_warned:
                logger.warning(f"Serial queue backlog ({qsize}); preserving complete LCD commands")
                backlog_warned = True
            elif qsize < MAX_QUEUE_SIZE // 2:
                backlog_warned = False
            item = config.update_queue.get(timeout=0.2)
            try:
                f, args = item
                # Stop can be requested while get() is waiting or while the
                # preceding command is running. Never execute leftover work.
                if f and not STOPPING:
                    f(*args)
            except Exception as call_err:
                logger.warning(f"Error executing queued LCD action: {call_err}")
            finally:
                config.update_queue.task_done()
        except queue.Empty:
            continue
        except Exception as q_err:
            logger.debug(f"QueueHandler loop notice: {q_err}")
            time.sleep(0.05)

    discard_pending_queue()


def discard_pending_queue() -> int:
    """Discard waiting work atomically, keeping in-flight task accounting intact."""
    pending = config.update_queue
    with pending.mutex:
        discarded = len(pending.queue)
        pending.queue.clear()
        pending.unfinished_tasks -= discarded
        if pending.unfinished_tasks == 0:
            pending.all_tasks_done.notify_all()
        pending.not_full.notify_all()
        return discarded


def stop_queue() -> int:
    """Stop producers/consumer and discard commands that have not started."""
    global STOPPING
    STOPPING = True
    return discard_pending_queue()


def is_queue_empty() -> bool:
    """True only when neither waiting nor in-flight work remains."""
    with config.update_queue.all_tasks_done:
        return config.update_queue.unfinished_tasks == 0


_carousel = None


@async_job("Theme_Carousel")
@schedule(1.0)
def ThemeCarousel():
    """Rotate compatible existing themes; gaming retains priority."""
    global _carousel
    from library.theme_carousel import ThemeRotation
    from library.display import display
    from library import rtss_osd
    if _carousel is None:
        screen = config.THEME_DATA['display']
        _carousel = ThemeRotation(
            config.MAIN_DIRECTORY / 'carousel.yaml', config.MAIN_DIRECTORY / 'res/themes',
            screen.get('DISPLAY_SIZE', '3.5"'), screen.get('DISPLAY_ORIENTATION', 'portrait'),
            on_error=lambda message: logger.warning('Carousel configuration: %s', message))
    target = _carousel.tick(config.CONFIG_DATA['config']['THEME'], paused=rtss_osd.read_fps() > 0)
    if target and config.load_theme(target):
        display.display_static_images()
        display.display_static_text()
        stats.refresh_all(forced_refresh=True)
