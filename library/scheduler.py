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
MAX_QUEUE_SIZE = 50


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


def _resolve_stat_interval(stat_name, default=1.0):
    try:
        stats_data = config.THEME_DATA.get('STATS', {})
        sub = stats_data.get(stat_name, {})
        if not isinstance(sub, dict):
            return default
        if "INTERVAL" in sub and sub["INTERVAL"] is not None and float(sub["INTERVAL"]) > 0:
            return float(sub["INTERVAL"])
        for k in ["PERCENTAGE", "USED", "LOAD", "TEMPERATURE"]:
            if k in sub and isinstance(sub[k], dict) and sub[k].get("INTERVAL") and float(sub[k]["INTERVAL"]) > 0:
                return float(sub[k]["INTERVAL"])
        return default
    except Exception:
        return default


def schedule(interval):
    """ wrapper to schedule asynchronous threads """

    def decorator(func):
        """ Decorator to extend periodic """

        def periodic(scheduler, periodic_interval, action, actionargs=()):
            """ Wrap the scheduler with our periodic interval """
            sec = periodic_interval() if callable(periodic_interval) else periodic_interval
            if not STOPPING and sec > 0:
                # If the program is not stopping: re-schedule the task for future execution
                scheduler.enter(sec, 1, periodic,
                                (scheduler, periodic_interval, action, actionargs))
            try:
                with config.theme_lock:
                    action(*actionargs)
            except Exception as e:
                logger.debug(f"Scheduler action exception: {e}")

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
@schedule(lambda: _resolve_stat_interval('CPU', default=1.0))
def CPUPercentage():
    """ Refresh the CPU Percentage """
    stats.CPU.percentage()


@async_job("CPU_Frequency")
@schedule(timedelta(seconds=config.THEME_DATA['STATS']['CPU']['FREQUENCY'].get("INTERVAL", 0)).total_seconds())
def CPUFrequency():
    """ Refresh the CPU Frequency """
    stats.CPU.frequency()


@async_job("CPU_Load")
@schedule(timedelta(seconds=config.THEME_DATA['STATS']['CPU'].get('LOAD', {}).get("INTERVAL", 0)).total_seconds())
def CPULoad():
    """ Refresh the CPU Load """
    stats.CPU.load()


@async_job("CPU_Temp")
@schedule(timedelta(seconds=config.THEME_DATA['STATS']['CPU']['TEMPERATURE'].get("INTERVAL", 0)).total_seconds())
def CPUTemperature():
    """ Refresh the CPU Temperature """
    stats.CPU.temperature()


@async_job("CPU_FanSpeed")
@schedule(timedelta(seconds=config.THEME_DATA['STATS']['CPU'].get('FAN_SPEED', {}).get("INTERVAL", 0)).total_seconds())
def CPUFanSpeed():
    """ Refresh the CPU Fan Speed """
    stats.CPU.fan_speed()


@async_job("CPU_Power")
@schedule(timedelta(seconds=config.THEME_DATA['STATS']['CPU'].get('POWER', {}).get("INTERVAL", 0)).total_seconds())
def CPUPower():
    """ Refresh the CPU Power """
    stats.CPU.power()


@async_job("GPU_Stats")
@schedule(lambda: _resolve_stat_interval('GPU', default=1.0))
def GpuStats():
    """ Refresh the GPU Stats """
    stats.Gpu.stats()


@async_job("Memory_Stats")
@schedule(lambda: _resolve_stat_interval('MEMORY', default=1.0))
def MemoryStats():
    stats.Memory.stats()


@async_job("Disk_Stats")
@schedule(lambda: _resolve_stat_interval('DISK', default=2.0))
def DiskStats():
    stats.Disk.stats()


@async_job("Net_Stats")
@schedule(lambda: _resolve_stat_interval('NET', default=1.0))
def NetStats():
    stats.Net.stats()


@async_job("Date_Stats")
@schedule(timedelta(seconds=config.THEME_DATA['STATS'].get('DATE', {}).get("INTERVAL", 0)).total_seconds())
def DateStats():
    stats.Date.stats()


@async_job("SystemUptime_Stats")
@schedule(timedelta(seconds=config.THEME_DATA['STATS'].get('UPTIME', {}).get("INTERVAL", 0)).total_seconds())
def SystemUptimeStats():
    stats.SystemUptime.stats()


@async_job("Custom_Stats")
@schedule(lambda: _resolve_stat_interval('CUSTOM', default=1.0))
def CustomStats():
    stats.Custom.stats()


@async_job("Weather_Stats")
@schedule(timedelta(seconds=max(300.0, config.THEME_DATA['STATS'].get('WEATHER', {}).get("INTERVAL", 0))).total_seconds())
def WeatherStats():
    stats.Weather.stats()


@async_job("Ping_Stats")
@schedule(timedelta(seconds=config.THEME_DATA['STATS'].get('PING', {}).get("INTERVAL", 0)).total_seconds())
def PingStats():
    stats.Ping.stats()


@async_job("Queue_Handler")
def QueueHandler():
    """Immortal worker thread that processes serial commands to the LCD display."""
    logger.info("Serial QueueHandler worker started")
    while not STOPPING:
        try:
            f, args = config.update_queue.get(timeout=0.2)
            if f:
                try:
                    f(*args)
                except Exception as call_err:
                    logger.warning(f"Error executing queued LCD action: {call_err}")
                finally:
                    try:
                        config.update_queue.task_done()
                    except Exception:
                        pass
        except queue.Empty:
            continue
        except Exception as q_err:
            logger.debug(f"QueueHandler loop notice: {q_err}")
            time.sleep(0.05)

    # Empty remaining queue on clean shutdown
    while not config.update_queue.empty():
        try:
            f, args = config.update_queue.get_nowait()
            if f:
                f(*args)
        except Exception:
            break


def is_queue_empty() -> bool:
    return config.update_queue.empty()
