# SPDX-License-Identifier: GPL-3.0-or-later
#
# turing-smart-screen-python - a Python system monitor and library for USB-C displays like Turing Smart Screen or XuanFang
# https://github.com/mathoudebine/turing-smart-screen-python/
#
# Copyright (C) 2021 Matthieu Houdebine (mathoudebine)
# Copyright (C) 2022 Rollbacke
# Copyright (C) 2022 Ebag333
# Copyright (C) 2022 w1ld3r
# Copyright (C) 2022 Charles Ferguson (gerph)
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

import datetime
import locale
import math
import os
import platform
import sys
from typing import List

import babel.dates
import requests
from ping3 import ping
from psutil._common import bytes2human
from uptime import uptime

import library.config as config
from library.display import display
from library.log import logger

DEFAULT_HISTORY_SIZE = 10

ETH_CARD = config.CONFIG_DATA["config"].get("ETH", "")
WLO_CARD = config.CONFIG_DATA["config"].get("WLO", "")
HW_SENSORS = config.CONFIG_DATA["config"].get("HW_SENSORS", "AUTO")
CPU_FAN = config.CONFIG_DATA["config"].get("CPU_FAN", "AUTO")
PING_DEST = config.CONFIG_DATA["config"].get("PING", "127.0.0.1")

if HW_SENSORS == "PYTHON":
    if platform.system() == 'Windows':
        logger.warning("It is recommended to use LibreHardwareMonitor integration for Windows instead of Python "
                       "libraries (require admin. rights)")
    import library.sensors.sensors_python as sensors
elif HW_SENSORS == "LHM":
    if platform.system() == 'Windows':
        import library.sensors.sensors_librehardwaremonitor as sensors
    else:
        logger.error("LibreHardwareMonitor integration is only available on Windows")
        try:
            sys.exit(0)
        except:
            os._exit(0)
elif HW_SENSORS == "MAHM":
    if platform.system() == 'Windows':
        import library.sensors.sensors_mahm as sensors
    else:
        logger.error("MSI Afterburner MAHM integration is only available on Windows")
        try:
            sys.exit(0)
        except:
            os._exit(0)
elif HW_SENSORS == "STUB":
    logger.warning("Stub sensors, not real HW sensors")
    import library.sensors.sensors_stub_random as sensors
elif HW_SENSORS == "STATIC":
    logger.warning("Stub sensors, not real HW sensors")
    import library.sensors.sensors_stub_static as sensors
elif HW_SENSORS == "AUTO":
    if platform.system() == 'Windows':
        import library.sensors.sensors_mahm as sensors
    else:
        import library.sensors.sensors_python as sensors
else:
    logger.error("Unsupported HW_SENSORS value in config.yaml")
    try:
        sys.exit(0)
    except:
        os._exit(0)

import library.sensors.sensors_custom as sensors_custom


def get_theme_file_path(name):
    if name:
        return os.path.join(config.THEME_DATA['PATH'], name)
    else:
        return None


def display_themed_value(theme_data, value, min_size=0, unit='', font_color=None):
    if not theme_data.get("SHOW", False):
        return

    if value is None:
        return

    # overridable MIN_SIZE from theme with backward compatibility
    min_size = theme_data.get("MIN_SIZE", min_size)

    text = f"{{:>{min_size}}}".format(value)
    if theme_data.get("SHOW_UNIT", True) and unit and not str(value).endswith(str(unit)):
        text += str(unit)
    if not text:
        text = " "

    # Optional MAX_WIDTH (pixels): shorten long strings with an ellipsis so they never spill
    # over neighbouring elements. Themes without MAX_WIDTH are unaffected.
    max_width = theme_data.get("MAX_WIDTH", 0)
    if max_width:
        try:
            ttfont = display.lcd.open_font(
                config.FONTS_DIR + theme_data.get("FONT", "roboto-mono/RobotoMono-Regular.ttf"),
                theme_data.get("FONT_SIZE", 10))
            if ttfont.getlength(text) > max_width:
                while len(text) > 1 and ttfont.getlength(text.rstrip() + "…") > max_width:
                    text = text[:-1]
                text = text.rstrip() + "…"
        except Exception:
            pass

    if font_color is None:
        font_color = theme_data.get("FONT_COLOR", (0, 0, 0))

    display.lcd.DisplayText(
        text=text,
        x=theme_data.get("X", 0),
        y=theme_data.get("Y", 0),
        width=theme_data.get("WIDTH", 0),
        height=theme_data.get("HEIGHT", 0),
        font=config.FONTS_DIR + theme_data.get("FONT", "roboto-mono/RobotoMono-Regular.ttf"),
        font_size=theme_data.get("FONT_SIZE", 10),
        font_color=font_color,
        background_color=theme_data.get("BACKGROUND_COLOR", (255, 255, 255)),
        background_image=get_theme_file_path(theme_data.get("BACKGROUND_IMAGE", None)),
        align=theme_data.get("ALIGN", "left"),
        anchor=theme_data.get("ANCHOR", "lt"),
    )


def display_themed_percent_value(theme_data, value):
    min_size = theme_data.get("MIN_SIZE", 0)
    display_themed_value(
        theme_data=theme_data,
        value=int(value),
        min_size=min_size,
        unit="%"
    )


def display_themed_temperature_value(theme_data, value, font_color=None):
    if font_color is None:
        font_color = theme_data.get('FONT_COLOR', (255, 255, 255))
        if isinstance(value, (int, float)):
            if value >= 83:
                font_color = (239, 68, 68)   # Red for critical thermal (>83°C)
            elif value >= 75:
                font_color = (245, 158, 11)  # Amber for warning/high load (>75°C)
    min_size = theme_data.get("MIN_SIZE", 0)
    display_themed_value(
        theme_data=theme_data,
        value=int(value),
        min_size=min_size,
        unit="°C",
        font_color=font_color
    )


def display_themed_progress_bar(theme_data, value):
    if not theme_data.get("SHOW", False):
        return

    display.lcd.DisplayProgressBar(
        x=theme_data.get("X", 0),
        y=theme_data.get("Y", 0),
        width=theme_data.get("WIDTH", 0),
        height=theme_data.get("HEIGHT", 0),
        value=float(value),
        min_value=theme_data.get("MIN_VALUE", 0),
        max_value=theme_data.get("MAX_VALUE", 100),
        bar_color=theme_data.get("BAR_COLOR", (0, 0, 0)),
        bar_outline=theme_data.get("BAR_OUTLINE", False),
        background_color=theme_data.get("BACKGROUND_COLOR", (255, 255, 255)),
        background_image=get_theme_file_path(theme_data.get("BACKGROUND_IMAGE", None)),
        reverse_direction=theme_data.get("REVERSE_DIRECTION", False),
        style=theme_data.get("STYLE", None)
    )


def display_themed_radial_bar(theme_data, value, min_size=0, unit='', custom_text=None):
    if not theme_data.get("SHOW", False):
        return

    # overridable MIN_SIZE from theme (0 keeps the inner text centered)
    min_size = theme_data.get("MIN_SIZE", min_size)

    if theme_data.get("SHOW_TEXT", False):
        if custom_text:
            text = custom_text
        else:
            text = f"{{:>{min_size}}}".format(value)
            if theme_data.get("SHOW_UNIT", True) and unit:
                text += str(unit)
    else:
        text = ""

    display.lcd.DisplayRadialProgressBar(
        xc=theme_data.get("X", 0),
        yc=theme_data.get("Y", 0),
        radius=theme_data.get("RADIUS", 1),
        bar_width=theme_data.get("WIDTH", 1),
        min_value=theme_data.get("MIN_VALUE", 0),
        max_value=theme_data.get("MAX_VALUE", 100),
        angle_start=theme_data.get("ANGLE_START", 0),
        angle_end=theme_data.get("ANGLE_END", 360),
        angle_steps=theme_data.get("ANGLE_STEPS", 1),
        angle_sep=theme_data.get("ANGLE_SEP", 0),
        clockwise=theme_data.get("CLOCKWISE", False),
        value=value,
        bar_color=theme_data.get("BAR_COLOR", (0, 0, 0)),
        text=text,
        font=config.FONTS_DIR + theme_data.get("FONT", "roboto-mono/RobotoMono-Regular.ttf"),
        font_size=theme_data.get("FONT_SIZE", 10),
        font_color=theme_data.get("FONT_COLOR", (0, 0, 0)),
        background_color=theme_data.get("BACKGROUND_COLOR", (0, 0, 0)),
        background_image=get_theme_file_path(theme_data.get("BACKGROUND_IMAGE", None)),
        custom_bbox=theme_data.get("CUSTOM_BBOX", (0, 0, 0, 0)),
        text_offset=theme_data.get("TEXT_OFFSET", (0, 0)),
        bar_background_color=theme_data.get("BAR_BACKGROUND_COLOR", (0, 0, 0)),
        draw_bar_background=theme_data.get("DRAW_BAR_BACKGROUND", False),
        bar_decoration=theme_data.get("BAR_DECORATION", "")
    )


def display_themed_percent_radial_bar(theme_data, value):
    display_themed_radial_bar(
        theme_data=theme_data,
        value=int(value),
        unit="%",
        min_size=3
    )


def display_themed_temperature_radial_bar(theme_data, value):
    display_themed_radial_bar(
        theme_data=theme_data,
        value=int(value),
        min_size=3,
        unit="°C"
    )


def display_themed_line_graph(theme_data, values):
    if not theme_data.get("SHOW", False):
        return

    line_color = theme_data.get("LINE_COLOR", (0, 0, 0))

    display.lcd.DisplayLineGraph(
        x=theme_data.get("X", 0),
        y=theme_data.get("Y", 0),
        width=theme_data.get("WIDTH", 1),
        height=theme_data.get("HEIGHT", 1),
        values=values,
        min_value=theme_data.get("MIN_VALUE", 0),
        max_value=theme_data.get("MAX_VALUE", 100),
        autoscale=theme_data.get("AUTOSCALE", False),
        line_color=line_color,
        line_width=theme_data.get("LINE_WIDTH", 2),
        graph_axis=theme_data.get("AXIS", False),
        axis_color=theme_data.get("AXIS_COLOR", line_color),  # If no color specified, use line color for axis
        axis_font=config.FONTS_DIR + theme_data.get("AXIS_FONT", "roboto/Roboto-Black.ttf"),
        axis_font_size=theme_data.get("AXIS_FONT_SIZE", 10),
        background_color=theme_data.get("BACKGROUND_COLOR", (0, 0, 0)),
        background_image=get_theme_file_path(theme_data.get("BACKGROUND_IMAGE", None)),
        fill=theme_data.get("FILL", False),
        fill_color=theme_data.get("FILL_COLOR", None),
        antialias=theme_data.get("ANTIALIAS", False)
    )


def save_last_value(value: float, last_values: List[float], history_size: int):
    # Initialize last values list the first time with given size
    if len(last_values) != history_size:
        last_values[:] = last_values_list(size=history_size)
    # Store the value to the list that can then be used for line graph
    last_values.append(value)
    # Also remove the oldest value from list
    last_values.pop(0)


def last_values_list(size: int) -> List[float]:
    return [math.nan] * size


class CPU:
    last_values_cpu_percentage = []
    last_values_cpu_temperature = []
    last_values_cpu_fan_speed = []
    last_values_cpu_frequency = []
    last_values_cpu_power = []
    # Same rationale as Gpu.NAN_DISABLE_THRESHOLD: don't let one transient
    # NaN reading permanently hide CPU temperature/power.
    cpu_temp_nan_count = 0
    cpu_power_nan_count = 0
    NAN_DISABLE_THRESHOLD = 20

    @classmethod
    def percentage(cls, forced_refresh=False):
        theme_data = config.THEME_DATA.get('STATS', {}).get('CPU', {}).get('PERCENTAGE', {})
        cpu_percentage = sensors.Cpu.percentage(
            interval=theme_data.get("INTERVAL", None)
        )
        if math.isnan(cpu_percentage):
            cpu_percentage = 0

        lg = theme_data.get('LINE_GRAPH', {})
        save_last_value(cpu_percentage, cls.last_values_cpu_percentage,
                        lg.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(lg, dict) else DEFAULT_HISTORY_SIZE)

        need_refresh = True
        if not math.isnan(cls.last_values_cpu_percentage[-2]):
            if int(cpu_percentage) == int(cls.last_values_cpu_percentage[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_progress_bar(theme_data.get('GRAPH', {}), cpu_percentage)
            display_themed_percent_radial_bar(theme_data.get('RADIAL', {}), cpu_percentage)
            display_themed_percent_value(theme_data.get('TEXT', {}), cpu_percentage)
        display_themed_line_graph(theme_data.get('LINE_GRAPH', {}), cls.last_values_cpu_percentage)

    @classmethod
    def frequency(cls, forced_refresh=False):
        freq_ghz = sensors.Cpu.frequency() / 1000
        theme_data = config.THEME_DATA.get('STATS', {}).get('CPU', {}).get('FREQUENCY', {})

        if math.isnan(freq_ghz):
            freq_ghz = 0

        lg = theme_data.get('LINE_GRAPH', {})
        save_last_value(freq_ghz, cls.last_values_cpu_frequency,
                        lg.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(lg, dict) else DEFAULT_HISTORY_SIZE)

        need_refresh = True
        if freq_ghz == cls.last_values_cpu_frequency[-2]:
            need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_value(
                theme_data=theme_data.get('TEXT', {}),
                value=f'{freq_ghz:.2f}',
                unit=" GHz",
                min_size=4
            )
            display_themed_progress_bar(theme_data.get('GRAPH', {}), freq_ghz)
            display_themed_radial_bar(
                theme_data=theme_data.get('RADIAL', {}),
                value=f'{freq_ghz:.2f}',
                unit=" GHz",
                min_size=4
            )
        display_themed_line_graph(theme_data.get('LINE_GRAPH', {}), cls.last_values_cpu_frequency)

    @classmethod
    def load(cls):
        cpu_load = sensors.Cpu.load()
        # psutil/MAHM devuelven NaN si la carga no esta disponible: evita int(nan)
        cpu_load = tuple(
            0 if v is None or (isinstance(v, float) and math.isnan(v)) else v
            for v in cpu_load
        )
        # logger.debug(f"CPU Load: ({cpu_load[0]},{cpu_load[1]},{cpu_load[2]})")
        load_theme_data = config.THEME_DATA.get('STATS', {}).get('CPU', {}).get('LOAD', {})

        display_themed_percent_value(load_theme_data.get('ONE', {}).get('TEXT', {}), cpu_load[0])
        display_themed_percent_value(load_theme_data.get('FIVE', {}).get('TEXT', {}), cpu_load[1])
        display_themed_percent_value(load_theme_data.get('FIFTEEN', {}).get('TEXT', {}), cpu_load[2])

    @classmethod
    def temperature(cls, forced_refresh=False):
        temperature = sensors.Cpu.temperature()
        cpu_temp_theme = config.THEME_DATA.get('STATS', {}).get('CPU', {}).get('TEMPERATURE', {})
        cpu_lg = cpu_temp_theme.get('LINE_GRAPH', {})
        save_last_value(temperature, cls.last_values_cpu_temperature,
                        cpu_lg.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(cpu_lg, dict) else DEFAULT_HISTORY_SIZE)

        cpu_temp_text_data = cpu_temp_theme.get('TEXT', {})
        cpu_temp_radial_data = cpu_temp_theme.get('RADIAL', {})
        cpu_temp_graph_data = cpu_temp_theme.get('GRAPH', {})
        cpu_temp_line_graph_data = cpu_temp_theme.get('LINE_GRAPH', {})

        if math.isnan(temperature):
            cls.cpu_temp_nan_count += 1
            if cls.cpu_temp_nan_count >= cls.NAN_DISABLE_THRESHOLD:
                if cpu_temp_text_data.get('SHOW') or cpu_temp_radial_data.get('SHOW') or cpu_temp_graph_data.get(
                    'SHOW') or cpu_temp_line_graph_data.get('SHOW'):
                    logger.warning("Your CPU temperature is not supported yet")
                    cpu_temp_text_data['SHOW'] = False
                    cpu_temp_radial_data['SHOW'] = False
                    cpu_temp_graph_data['SHOW'] = False
                    cpu_temp_line_graph_data['SHOW'] = False
            prev = cls.last_values_cpu_temperature[-2]
            temperature = 0 if math.isnan(prev) else prev
        else:
            cls.cpu_temp_nan_count = 0

        need_refresh = True
        if not math.isnan(cls.last_values_cpu_temperature[-2]):
            if int(temperature) == int(cls.last_values_cpu_temperature[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_temperature_value(cpu_temp_text_data, temperature)
            display_themed_progress_bar(cpu_temp_graph_data, temperature)
            display_themed_temperature_radial_bar(cpu_temp_radial_data, temperature)
        display_themed_line_graph(cpu_temp_line_graph_data, cls.last_values_cpu_temperature)

    @classmethod
    def fan_speed(cls, forced_refresh=False):
        if CPU_FAN != "AUTO":
            fan_percent = sensors.Cpu.fan_percent(CPU_FAN)
        else:
            fan_percent = sensors.Cpu.fan_percent()

        cpu_fan_theme = config.THEME_DATA.get('STATS', {}).get('CPU', {}).get('FAN_SPEED', {})
        cpu_fan_lg = cpu_fan_theme.get('LINE_GRAPH', {})
        save_last_value(fan_percent, cls.last_values_cpu_fan_speed,
                        cpu_fan_lg.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(cpu_fan_lg, dict) else DEFAULT_HISTORY_SIZE)

        cpu_fan_text_data = cpu_fan_theme.get('TEXT', {})
        cpu_fan_radial_data = cpu_fan_theme.get('RADIAL', {})
        cpu_fan_graph_data = cpu_fan_theme.get('GRAPH', {})
        cpu_fan_line_graph_data = cpu_fan_theme.get('LINE_GRAPH', {})

        if math.isnan(fan_percent):
            fan_percent = 0
            if cpu_fan_text_data.get('SHOW') or cpu_fan_radial_data.get('SHOW') or cpu_fan_graph_data.get(
                'SHOW') or cpu_fan_line_graph_data.get('SHOW'):
                if sys.platform == "win32":
                    logger.warning("Your CPU Fan sensor could not be auto-detected")
                else:
                    logger.warning("Your CPU Fan sensor could not be auto-detected. Select it from Configuration UI.")
                cpu_fan_text_data['SHOW'] = False
                cpu_fan_radial_data['SHOW'] = False
                cpu_fan_graph_data['SHOW'] = False
                cpu_fan_line_graph_data['SHOW'] = False

        need_refresh = True
        if not math.isnan(cls.last_values_cpu_fan_speed[-2]):
            if int(fan_percent) == int(cls.last_values_cpu_fan_speed[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_percent_value(cpu_fan_text_data, fan_percent)
            display_themed_progress_bar(cpu_fan_graph_data, fan_percent)
            display_themed_percent_radial_bar(cpu_fan_radial_data, fan_percent)
        display_themed_line_graph(cpu_fan_line_graph_data, cls.last_values_cpu_fan_speed)

    @classmethod
    def power(cls, forced_refresh=False):
        cpu_power = sensors.Cpu.power()
        theme_data = config.THEME_DATA.get('STATS', {}).get('CPU', {}).get('POWER', {})

        if not theme_data:
            return

        line_graph_config = theme_data.get('LINE_GRAPH') or {}
        save_last_value(cpu_power, cls.last_values_cpu_power,
                        line_graph_config.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE))

        if math.isnan(cpu_power):
            cls.cpu_power_nan_count += 1
            cpu_power_text_data = theme_data.get('TEXT', {})
            if cls.cpu_power_nan_count >= cls.NAN_DISABLE_THRESHOLD:
                if cpu_power_text_data.get('SHOW'):
                    logger.warning("Your CPU power consumption is not supported yet")
                    cpu_power_text_data['SHOW'] = False
                    if 'LINE_GRAPH' in theme_data and isinstance(theme_data['LINE_GRAPH'], dict):
                        theme_data['LINE_GRAPH']['SHOW'] = False
            prev = cls.last_values_cpu_power[-2]
            cpu_power = 0 if math.isnan(prev) else prev
        else:
            cls.cpu_power_nan_count = 0

        display_themed_value(
            theme_data=theme_data.get('TEXT', {}),
            value=f'{cpu_power:.0f}',
            unit=" W",
            min_size=4
        )
        need_refresh = True
        if not math.isnan(cls.last_values_cpu_power[-2]):
            if int(cpu_power) == int(cls.last_values_cpu_power[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_line_graph(theme_data.get('LINE_GRAPH', {}), cls.last_values_cpu_power)


class Gpu:
    last_values_gpu_percentage = []
    last_values_gpu_mem_percentage = []
    last_values_gpu_temperature = []
    last_values_gpu_fps = []
    last_values_gpu_fan_speed = []
    last_values_gpu_frequency = []
    last_values_gpu_power = []
    # Consecutive-NaN counters: LibreHardwareMonitor/NVAPI sometimes report a
    # single momentary NaN for VRAM% or temperature (cold start, GPU waking
    # from an idle power state, driver hiccup) even though the sensor is
    # perfectly supported. The stock code disabled the stat forever on the
    # very first NaN; we now require several CONSECUTIVE misses before
    # concluding the sensor is genuinely unsupported.
    gpu_mem_nan_count = 0
    gpu_temp_nan_count = 0
    gpu_power_nan_count = 0
    NAN_DISABLE_THRESHOLD = 20

    @classmethod
    def stats(cls, forced_refresh=False):
        load, memory_percentage, memory_used_mb, total_memory_mb, temperature = sensors.Gpu.stats()
        fps = sensors.Gpu.fps()
        fan_percent = sensors.Gpu.fan_percent()
        freq_ghz = sensors.Gpu.frequency() / 1000
        gpu_power = sensors.Gpu.power()

        theme_gpu_data = config.THEME_DATA.get('STATS', {}).get('GPU', {})

        save_last_value(load, cls.last_values_gpu_percentage,
                        theme_gpu_data.get('PERCENTAGE', {}).get('LINE_GRAPH', {}).get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(theme_gpu_data.get('PERCENTAGE', {}).get('LINE_GRAPH'), dict) else DEFAULT_HISTORY_SIZE)
        save_last_value(memory_percentage, cls.last_values_gpu_mem_percentage,
                        theme_gpu_data.get('MEMORY_PERCENT', {}).get('LINE_GRAPH', {}).get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(theme_gpu_data.get('MEMORY_PERCENT', {}).get('LINE_GRAPH'), dict) else DEFAULT_HISTORY_SIZE)
        save_last_value(temperature, cls.last_values_gpu_temperature,
                        theme_gpu_data.get('TEMPERATURE', {}).get('LINE_GRAPH', {}).get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(theme_gpu_data.get('TEMPERATURE', {}).get('LINE_GRAPH'), dict) else DEFAULT_HISTORY_SIZE)
        save_last_value(fps, cls.last_values_gpu_fps,
                        theme_gpu_data.get('FPS', {}).get('LINE_GRAPH', {}).get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(theme_gpu_data.get('FPS', {}).get('LINE_GRAPH'), dict) else DEFAULT_HISTORY_SIZE)
        save_last_value(fan_percent, cls.last_values_gpu_fan_speed,
                        theme_gpu_data.get('FAN_SPEED', {}).get('LINE_GRAPH', {}).get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(theme_gpu_data.get('FAN_SPEED', {}).get('LINE_GRAPH'), dict) else DEFAULT_HISTORY_SIZE)
        save_last_value(freq_ghz, cls.last_values_gpu_frequency,
                        theme_gpu_data.get('FREQUENCY', {}).get('LINE_GRAPH', {}).get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(theme_gpu_data.get('FREQUENCY', {}).get('LINE_GRAPH'), dict) else DEFAULT_HISTORY_SIZE)
        if 'POWER' in theme_gpu_data and isinstance(theme_gpu_data['POWER'], dict):
            power_lg = theme_gpu_data['POWER'].get('LINE_GRAPH', {})
            save_last_value(gpu_power, cls.last_values_gpu_power,
                            power_lg.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(power_lg, dict) else DEFAULT_HISTORY_SIZE)

        ################################ for backward compatibility only
        if 'MEMORY' in theme_gpu_data and isinstance(theme_gpu_data['MEMORY'], dict):
            gpu_mem_graph_data = theme_gpu_data['MEMORY'].get('GRAPH', {})
            gpu_mem_radial_data = theme_gpu_data['MEMORY'].get('RADIAL', {})
            if math.isnan(memory_percentage):
                memory_percentage = 0
                if gpu_mem_graph_data.get('SHOW', False) or gpu_mem_radial_data.get('SHOW', False):
                    logger.warning("Your GPU memory relative usage (%) is not supported yet")
                    gpu_mem_graph_data['SHOW'] = False
                    gpu_mem_radial_data['SHOW'] = False

            gpu_mem_text_data = theme_gpu_data['MEMORY'].get('TEXT', {})
            if math.isnan(memory_used_mb):
                memory_used_mb = 0
                if gpu_mem_text_data.get('SHOW', False):
                    logger.warning("Your GPU memory absolute usage (M) is not supported yet")
                    gpu_mem_text_data['SHOW'] = False

            display_themed_progress_bar(gpu_mem_graph_data, memory_percentage)
            display_themed_percent_radial_bar(gpu_mem_radial_data, memory_percentage)
            display_themed_value(
                theme_data=gpu_mem_text_data,
                value=int(memory_used_mb),
                min_size=5,
                unit=" M"
            )
        ################################ end of backward compatibility only

        # GPU usage (%)
        gpu_percent_data = theme_gpu_data.get('PERCENTAGE', {})
        gpu_percent_graph_data = gpu_percent_data.get('GRAPH', {})
        gpu_percent_radial_data = gpu_percent_data.get('RADIAL', {})
        gpu_percent_text_data = gpu_percent_data.get('TEXT', {})
        gpu_percent_line_graph_data = gpu_percent_data.get('LINE_GRAPH', {})

        if math.isnan(load):
            load = 0
            if gpu_percent_graph_data.get('SHOW') or gpu_percent_text_data.get('SHOW') or gpu_percent_radial_data.get('SHOW') or \
                    gpu_percent_line_graph_data.get('SHOW'):
                logger.warning("Your GPU load is not supported yet")
                gpu_percent_graph_data['SHOW'] = False
                gpu_percent_text_data['SHOW'] = False
                gpu_percent_radial_data['SHOW'] = False
                gpu_percent_line_graph_data['SHOW'] = False

        need_refresh = True
        if not math.isnan(cls.last_values_gpu_percentage[-2]):
            if int(load) == int(cls.last_values_gpu_percentage[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_progress_bar(gpu_percent_graph_data, load)
            display_themed_percent_radial_bar(gpu_percent_radial_data, load)
            display_themed_percent_value(gpu_percent_text_data, load)
        display_themed_line_graph(gpu_percent_line_graph_data, cls.last_values_gpu_percentage)

        # GPU mem. usage (%)
        gpu_mem_percent_data = theme_gpu_data.get('MEMORY_PERCENT', {})
        gpu_mem_percent_graph_data = gpu_mem_percent_data.get('GRAPH', {})
        gpu_mem_percent_radial_data = gpu_mem_percent_data.get('RADIAL', {})
        gpu_mem_percent_text_data = gpu_mem_percent_data.get('TEXT', {})
        gpu_mem_percent_line_graph_data = gpu_mem_percent_data.get('LINE_GRAPH', {})

        if math.isnan(memory_percentage):
            cls.gpu_mem_nan_count += 1
            if cls.gpu_mem_nan_count >= cls.NAN_DISABLE_THRESHOLD:
                if gpu_mem_percent_graph_data.get('SHOW') or gpu_mem_percent_radial_data.get('SHOW') or gpu_mem_percent_text_data.get(
                    'SHOW') or gpu_mem_percent_line_graph_data.get('SHOW'):
                    logger.warning("Your GPU memory relative usage (%) is not supported yet")
                    gpu_mem_percent_graph_data['SHOW'] = False
                    gpu_mem_percent_radial_data['SHOW'] = False
                    gpu_mem_percent_text_data['SHOW'] = False
            # Transient miss: keep showing the last good value instead of a 0% flash
            prev = cls.last_values_gpu_mem_percentage[-2]
            memory_percentage = 0 if math.isnan(prev) else prev
        else:
            cls.gpu_mem_nan_count = 0

        need_refresh = True
        if not math.isnan(cls.last_values_gpu_mem_percentage[-2]):
            if int(memory_percentage) == int(cls.last_values_gpu_mem_percentage[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_progress_bar(gpu_mem_percent_graph_data, memory_percentage)
            display_themed_percent_radial_bar(gpu_mem_percent_radial_data, memory_percentage)
            display_themed_percent_value(gpu_mem_percent_text_data, memory_percentage)
        display_themed_line_graph(gpu_mem_percent_line_graph_data, cls.last_values_gpu_mem_percentage)

        # GPU mem. absolute usage (M)
        gpu_mem_used_text_data = theme_gpu_data.get('MEMORY_USED', {}).get('TEXT', {})
        if math.isnan(memory_used_mb):
            memory_used_mb = 0
            if gpu_mem_used_text_data.get('SHOW'):
                logger.warning("Your GPU memory absolute usage (M) is not supported yet")
                gpu_mem_used_text_data['SHOW'] = False

        display_themed_value(
            theme_data=gpu_mem_used_text_data,
            value=int(memory_used_mb),
            min_size=5,
            unit=" M"
        )

        # GPU mem. total memory (M)
        gpu_mem_total_text_data = theme_gpu_data.get('MEMORY_TOTAL', {}).get('TEXT', {})
        if math.isnan(total_memory_mb):
            total_memory_mb = 0
            if gpu_mem_total_text_data.get('SHOW'):
                logger.warning("Your GPU total memory capacity (M) is not supported yet")
                gpu_mem_total_text_data['SHOW'] = False

        display_themed_value(
            theme_data=gpu_mem_total_text_data,
            value=int(total_memory_mb),
            min_size=5,
            unit=" M"
        )

        # GPU temperature (°C)
        gpu_temp_data = theme_gpu_data.get('TEMPERATURE', {})
        gpu_temp_text_data = gpu_temp_data.get('TEXT', {})
        gpu_temp_radial_data = gpu_temp_data.get('RADIAL', {})
        gpu_temp_graph_data = gpu_temp_data.get('GRAPH', {})
        gpu_temp_line_graph_data = gpu_temp_data.get('LINE_GRAPH', {})

        if math.isnan(temperature):
            cls.gpu_temp_nan_count += 1
            if cls.gpu_temp_nan_count >= cls.NAN_DISABLE_THRESHOLD:
                if gpu_temp_text_data.get('SHOW') or gpu_temp_radial_data.get('SHOW') or gpu_temp_graph_data.get(
                    'SHOW') or gpu_temp_line_graph_data.get('SHOW'):
                    logger.warning("Your GPU temperature is not supported yet")
                    gpu_temp_text_data['SHOW'] = False
                    gpu_temp_radial_data['SHOW'] = False
                    gpu_temp_graph_data['SHOW'] = False
                    gpu_temp_line_graph_data['SHOW'] = False
            # Transient miss: keep showing the last good value instead of a 0deg flash
            prev = cls.last_values_gpu_temperature[-2]
            temperature = 0 if math.isnan(prev) else prev
        else:
            cls.gpu_temp_nan_count = 0

        need_refresh = True
        if not math.isnan(cls.last_values_gpu_temperature[-2]):
            if int(temperature) == int(cls.last_values_gpu_temperature[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_temperature_value(gpu_temp_text_data, temperature)
            display_themed_progress_bar(gpu_temp_graph_data, temperature)
            display_themed_temperature_radial_bar(gpu_temp_radial_data, temperature)
        display_themed_line_graph(gpu_temp_line_graph_data, cls.last_values_gpu_temperature)

        # GPU FPS
        gpu_fps_data = theme_gpu_data.get('FPS', {})
        gpu_fps_text_data = gpu_fps_data.get('TEXT', {})
        gpu_fps_radial_data = gpu_fps_data.get('RADIAL', {})
        gpu_fps_graph_data = gpu_fps_data.get('GRAPH', {})
        gpu_fps_line_graph_data = gpu_fps_data.get('LINE_GRAPH', {})

        if fps < 0:
            fps = 0
            if gpu_fps_text_data.get('SHOW') or gpu_fps_radial_data.get('SHOW') or gpu_fps_graph_data.get(
                'SHOW') or gpu_fps_line_graph_data.get('SHOW'):
                logger.debug("GPU FPS not available yet (will keep checking)")

        need_refresh = True
        if not math.isnan(cls.last_values_gpu_fps[-2]):
            if int(fps) == int(cls.last_values_gpu_fps[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_progress_bar(gpu_fps_graph_data, fps)
            display_themed_value(
                theme_data=gpu_fps_text_data,
                value=int(fps),
                min_size=4,
                unit=" FPS"
            )
            display_themed_radial_bar(
                theme_data=gpu_fps_radial_data,
                value=int(fps),
                min_size=4,
                unit=" FPS"
            )
        display_themed_line_graph(gpu_fps_line_graph_data, cls.last_values_gpu_fps)

        # GPU Fan Speed (%)
        gpu_fan_data = theme_gpu_data.get('FAN_SPEED', {})
        gpu_fan_text_data = gpu_fan_data.get('TEXT', {})
        gpu_fan_radial_data = gpu_fan_data.get('RADIAL', {})
        gpu_fan_graph_data = gpu_fan_data.get('GRAPH', {})
        gpu_fan_line_graph_data = gpu_fan_data.get('LINE_GRAPH', {})

        if math.isnan(fan_percent):
            fan_percent = 0
            if gpu_fan_text_data.get('SHOW') or gpu_fan_radial_data.get('SHOW') or gpu_fan_graph_data.get(
                'SHOW') or gpu_fan_line_graph_data.get('SHOW'):
                logger.warning("Your GPU Fan Speed is not supported yet")
                gpu_fan_text_data['SHOW'] = False
                gpu_fan_radial_data['SHOW'] = False
                gpu_fan_graph_data['SHOW'] = False
                gpu_fan_line_graph_data['SHOW'] = False

        need_refresh = True
        if not math.isnan(cls.last_values_gpu_fan_speed[-2]):
            if int(fan_percent) == int(cls.last_values_gpu_fan_speed[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_percent_value(gpu_fan_text_data, fan_percent)
            display_themed_progress_bar(gpu_fan_graph_data, fan_percent)
            display_themed_percent_radial_bar(gpu_fan_radial_data, fan_percent)
        display_themed_line_graph(gpu_fan_line_graph_data, cls.last_values_gpu_fan_speed)

        # GPU Frequency (Ghz)
        gpu_freq_data = theme_gpu_data.get('FREQUENCY', {})
        gpu_freq_text_data = gpu_freq_data.get('TEXT', {})
        gpu_freq_radial_data = gpu_freq_data.get('RADIAL', {})
        gpu_freq_graph_data = gpu_freq_data.get('GRAPH', {})
        gpu_freq_line_graph_data = gpu_freq_data.get('LINE_GRAPH', {})

        need_refresh = True
        if not math.isnan(cls.last_values_gpu_frequency[-2]):
            if int(freq_ghz * 100) == int(cls.last_values_gpu_frequency[-2] * 100):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_value(
                theme_data=gpu_freq_text_data,
                value=f'{freq_ghz:.2f}',
                unit=" GHz",
                min_size=4
            )
            display_themed_progress_bar(gpu_freq_graph_data, freq_ghz)
            display_themed_radial_bar(
                theme_data=gpu_freq_radial_data,
                value=f'{freq_ghz:.2f}',
                unit=" GHz",
                min_size=4
            )
        display_themed_line_graph(gpu_freq_line_graph_data, cls.last_values_gpu_frequency)

        # GPU Power (W)
        if 'POWER' in theme_gpu_data and isinstance(theme_gpu_data['POWER'], dict):
            gpu_power_text_data = theme_gpu_data['POWER'].get('TEXT', {})
            gpu_power_line_graph_data = theme_gpu_data['POWER'].get('LINE_GRAPH', {})

            if math.isnan(gpu_power):
                cls.gpu_power_nan_count += 1
                if cls.gpu_power_nan_count >= cls.NAN_DISABLE_THRESHOLD:
                    if gpu_power_text_data.get('SHOW'):
                        logger.warning("Your GPU power consumption is not supported yet")
                        gpu_power_text_data['SHOW'] = False
                        if isinstance(gpu_power_line_graph_data, dict):
                            gpu_power_line_graph_data['SHOW'] = False
                prev = cls.last_values_gpu_power[-2]
                gpu_power = 0 if math.isnan(prev) else prev
            else:
                cls.gpu_power_nan_count = 0

            display_themed_value(
                theme_data=gpu_power_text_data,
                value=f'{gpu_power:.0f}',
                unit=" W",
                min_size=4
            )
            need_refresh = True
            if not math.isnan(cls.last_values_gpu_power[-2]):
                if int(gpu_power) == int(cls.last_values_gpu_power[-2]):
                    need_refresh = False
            if need_refresh or forced_refresh:
                display_themed_line_graph(gpu_power_line_graph_data, cls.last_values_gpu_power)

    @staticmethod
    def is_available():
        return sensors.Gpu.is_available()


class Memory:
    last_values_memory_swap = []
    last_values_memory_virtual = []

    @classmethod
    def stats(cls, forced_refresh=False):
        memory_stats_theme_data = config.THEME_DATA.get('STATS', {}).get('MEMORY', {})
        if not memory_stats_theme_data:
            return

        swap_percent = sensors.Memory.swap_percent()
        swap_cfg = memory_stats_theme_data.get('SWAP', {})
        swap_lg = swap_cfg.get('LINE_GRAPH', {}) if isinstance(swap_cfg, dict) else {}
        save_last_value(swap_percent, cls.last_values_memory_swap,
                        swap_lg.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(swap_lg, dict) else DEFAULT_HISTORY_SIZE)

        need_refresh = True
        if math.isnan(swap_percent):
            # Lectura transitoria sin dato: conservar lo que ya hay en pantalla.
            need_refresh = False
            forced_refresh = False
        elif not math.isnan(cls.last_values_memory_swap[-2]):
            if int(swap_percent) == int(cls.last_values_memory_swap[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            if isinstance(swap_cfg, dict):
                display_themed_progress_bar(swap_cfg.get('GRAPH', {}), swap_percent)
                display_themed_percent_radial_bar(swap_cfg.get('RADIAL', {}), swap_percent)
        display_themed_line_graph(swap_lg, cls.last_values_memory_swap)

        # Support both VIRTUAL and PERCENTAGE schema structures seamlessly
        v_data = memory_stats_theme_data.get('VIRTUAL', {})
        p_data = memory_stats_theme_data.get('PERCENTAGE', {})

        graph_theme = v_data.get('GRAPH', {}) if v_data.get('GRAPH', {}).get('SHOW') else p_data.get('GRAPH', v_data.get('GRAPH', {}))
        radial_theme = v_data.get('RADIAL', {}) if v_data.get('RADIAL', {}).get('SHOW') else p_data.get('RADIAL', v_data.get('RADIAL', {}))
        percent_text_theme = v_data.get('PERCENT_TEXT', {}) if v_data.get('PERCENT_TEXT', {}).get('SHOW') else (p_data.get('PERCENT_TEXT', {}) if p_data.get('PERCENT_TEXT', {}).get('SHOW') else p_data.get('TEXT', v_data.get('PERCENT_TEXT', {})))
        lg_theme = v_data.get('LINE_GRAPH', {}) if v_data.get('LINE_GRAPH', {}).get('SHOW') else p_data.get('LINE_GRAPH', v_data.get('LINE_GRAPH', {}))

        virtual_percent = sensors.Memory.virtual_percent()
        save_last_value(virtual_percent, cls.last_values_memory_virtual,
                        lg_theme.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(lg_theme, dict) else DEFAULT_HISTORY_SIZE)

        need_refresh = True
        if math.isnan(virtual_percent):
            # Lectura transitoria sin dato: conservar lo que ya hay en pantalla.
            need_refresh = False
            forced_refresh = False
        elif not math.isnan(cls.last_values_memory_virtual[-2]):
            if int(virtual_percent) == int(cls.last_values_memory_virtual[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_progress_bar(graph_theme, virtual_percent)
            display_themed_percent_radial_bar(radial_theme, virtual_percent)
            display_themed_percent_value(percent_text_theme, virtual_percent)
        display_themed_line_graph(lg_theme, cls.last_values_memory_virtual)

        if 'USED' in v_data:
            display_themed_value(
                theme_data=v_data['USED'],
                value=int(sensors.Memory.virtual_used() / 1024 ** 2),
                min_size=5,
                unit=" M"
            )
        if 'FREE' in v_data:
            display_themed_value(
                theme_data=v_data['FREE'],
                value=int(sensors.Memory.virtual_free() / 1024 ** 2),
                min_size=5,
                unit=" M"
            )
        if 'TOTAL' in v_data:
            display_themed_value(
                theme_data=v_data['TOTAL'],
                value=int((sensors.Memory.virtual_free() + sensors.Memory.virtual_used()) / 1024 ** 2),
                min_size=5,
                unit=" M"
            )


class Disk:
    last_values_disk_usage = []

    @classmethod
    def stats(cls, forced_refresh=False):
        used = sensors.Disk.disk_used()
        free = sensors.Disk.disk_free()

        disk_theme_data = config.THEME_DATA.get('STATS', {}).get('DISK', {})
        if not disk_theme_data:
            return

        # Support both USED and PERCENTAGE schema structures seamlessly
        u_data = disk_theme_data.get('USED', {})
        p_data = disk_theme_data.get('PERCENTAGE', {})

        graph_theme = u_data.get('GRAPH', {}) if u_data.get('GRAPH', {}).get('SHOW') else p_data.get('GRAPH', u_data.get('GRAPH', {}))
        radial_theme = u_data.get('RADIAL', {}) if u_data.get('RADIAL', {}).get('SHOW') else p_data.get('RADIAL', u_data.get('RADIAL', {}))
        percent_text_theme = u_data.get('PERCENT_TEXT', {}) if u_data.get('PERCENT_TEXT', {}).get('SHOW') else (p_data.get('PERCENT_TEXT', {}) if p_data.get('PERCENT_TEXT', {}).get('SHOW') else p_data.get('TEXT', u_data.get('PERCENT_TEXT', {})))
        lg_theme = u_data.get('LINE_GRAPH', {}) if u_data.get('LINE_GRAPH', {}).get('SHOW') else p_data.get('LINE_GRAPH', u_data.get('LINE_GRAPH', {}))

        disk_usage_percent = sensors.Disk.disk_usage_percent()
        save_last_value(disk_usage_percent, cls.last_values_disk_usage,
                        lg_theme.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(lg_theme, dict) else DEFAULT_HISTORY_SIZE)

        need_refresh = True
        if not math.isnan(cls.last_values_disk_usage[-2]):
            if int(disk_usage_percent) == int(cls.last_values_disk_usage[-2]):
                need_refresh = False
        if need_refresh or forced_refresh:
            display_themed_progress_bar(graph_theme, disk_usage_percent)
            display_themed_percent_radial_bar(radial_theme, disk_usage_percent)
            display_themed_percent_value(percent_text_theme, disk_usage_percent)
        display_themed_line_graph(lg_theme, cls.last_values_disk_usage)

        if 'TEXT' in u_data:
            display_themed_value(
                theme_data=u_data['TEXT'],
                value=int(used / 1000000000),
                min_size=5,
                unit=" G"
            )
        if 'TOTAL' in disk_theme_data and 'TEXT' in disk_theme_data['TOTAL']:
            display_themed_value(
                theme_data=disk_theme_data['TOTAL']['TEXT'],
                value=int((free + used) / 1000000000),
                min_size=5,
                unit=" G"
            )
        if 'FREE' in disk_theme_data and 'TEXT' in disk_theme_data['FREE']:
            display_themed_value(
                theme_data=disk_theme_data['FREE']['TEXT'],
                value=int(free / 1000000000),
                min_size=5,
                unit=" G"
            )


class Net:
    last_values_wlo_upload = []
    last_values_wlo_download = []
    last_values_eth_upload = []
    last_values_eth_download = []

    @classmethod
    def stats(cls):
        net_theme_data = config.THEME_DATA.get('STATS', {}).get('NET', {})
        if not net_theme_data:
            return
        interval = net_theme_data.get("INTERVAL", None)
        Net._show_iface(
            net_theme_data.get('WLO', {}), WLO_CARD, interval,
            cls.last_values_wlo_upload, cls.last_values_wlo_download)
        Net._show_iface(
            net_theme_data.get('ETH', {}), ETH_CARD, interval,
            cls.last_values_eth_upload, cls.last_values_eth_download)

    @staticmethod
    def _show_iface(iface_data, if_name, interval, up_hist, down_hist):
        if not isinstance(iface_data, dict) or not iface_data:
            return
        upload, uploaded, download, downloaded = sensors.Net.stats(if_name, interval)

        up_data = iface_data.get('UPLOAD', {})
        save_last_value(upload, up_hist,
                        up_data.get('LINE_GRAPH', {}).get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(up_data.get('LINE_GRAPH'), dict) else DEFAULT_HISTORY_SIZE)
        Net._show_themed_tax_rate(up_data.get('TEXT', {}), upload)
        Net._show_themed_total_data(iface_data.get('UPLOADED', {}).get('TEXT', {}), uploaded)
        display_themed_line_graph(up_data.get('LINE_GRAPH', {}), up_hist)

        down_data = iface_data.get('DOWNLOAD', {})
        save_last_value(download, down_hist,
                        down_data.get('LINE_GRAPH', {}).get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(down_data.get('LINE_GRAPH'), dict) else DEFAULT_HISTORY_SIZE)
        Net._show_themed_tax_rate(down_data.get('TEXT', {}), download)
        Net._show_themed_total_data(iface_data.get('DOWNLOADED', {}).get('TEXT', {}), downloaded)
        display_themed_line_graph(down_data.get('LINE_GRAPH', {}), down_hist)

    @staticmethod
    def _show_themed_total_data(theme_data, amount):
        display_themed_value(
            theme_data=theme_data,
            value=f"{bytes2human(amount)}",
            min_size=6
        )

    @staticmethod
    def _show_themed_tax_rate(theme_data, rate):
        display_themed_value(
            theme_data=theme_data,
            value=f"{bytes2human(rate, '%(value).1f %(symbol)s/s')}",
            min_size=10
        )


class Date:
    @staticmethod
    def stats():
        if HW_SENSORS == "STATIC":
            # For static sensors, use predefined date/time
            date_now = datetime.datetime.fromtimestamp(1694014609)
        else:
            date_now = datetime.datetime.now()

        try:
            if platform.system() == "Windows":
                # Windows does not have LC_TIME environment variable, use deprecated getdefaultlocale() that returns language code following RFC 1766
                lc_time = locale.getdefaultlocale()[0]
            else:
                lc_time = babel.dates.LC_TIME
        except:
            lc_time = None

        if not lc_time:
            lc_time = "en_US"

        date_theme_data = config.THEME_DATA.get('STATS', {}).get('DATE', {})
        if not date_theme_data:
            return
        day_theme_data = date_theme_data.get('DAY', {}).get('TEXT', {})
        date_format = day_theme_data.get("FORMAT", 'medium')
        display_themed_value(
            theme_data=day_theme_data,
            value=f"{babel.dates.format_date(date_now, format=date_format, locale=lc_time)}"
        )

        hour_theme_data = date_theme_data.get('HOUR', {}).get('TEXT', {})
        time_format = hour_theme_data.get("FORMAT", 'medium')
        display_themed_value(
            theme_data=hour_theme_data,
            value=f"{babel.dates.format_time(date_now, format=time_format, locale=lc_time)}"
        )


class SystemUptime:
    @staticmethod
    def stats():
        systemuptime_theme_data = config.THEME_DATA.get('STATS', {}).get('UPTIME', {})
        if not systemuptime_theme_data:
            return

        if HW_SENSORS == "STATIC":
            # For static sensors, use predefined uptime
            uptimesec = 4294036
        else:
            uptimesec = int(uptime())

        systemuptime_sec_theme_data = systemuptime_theme_data.get('SECONDS', {}).get('TEXT', {})
        if systemuptime_sec_theme_data:
            display_themed_value(
                theme_data=systemuptime_sec_theme_data,
                value=uptimesec
            )

        systemuptime_formatted_theme_data = systemuptime_theme_data.get('FORMATTED', {}).get('TEXT', {})
        if systemuptime_formatted_theme_data:
            uptimeformatted = str(datetime.timedelta(seconds=uptimesec))
            display_themed_value(
                theme_data=systemuptime_formatted_theme_data,
                value=uptimeformatted
            )


class Custom:
    _last_custom_images = {}
    _last_custom_texts = {}
    _last_custom_colors = {}
    _last_custom_graphs = {}

    @classmethod
    def clear_cache(cls):
        cls._last_custom_images.clear()
        cls._last_custom_texts.clear()
        cls._last_custom_colors.clear()
        cls._last_custom_graphs.clear()

    @classmethod
    def stats(cls, forced_refresh=False):
        if forced_refresh:
            cls.clear_cache()
        custom_dict = config.THEME_DATA.get('STATS', {}).get('CUSTOM', {})
        for custom_stat in custom_dict:
            if custom_stat != "INTERVAL":

                # Load the custom sensor class from sensors_custom.py based on the class name
                try:
                    custom_stat_class = getattr(sensors_custom, str(custom_stat))()
                    numeric_value = custom_stat_class.as_numeric()
                    string_value = custom_stat_class.as_string()
                    last_values = custom_stat_class.last_values()
                except Exception as e:
                    logger.error(
                        "Error loading custom sensor class " + str(custom_stat) + " from sensors_custom.py : " + str(e))
                    continue

                if string_value is None:
                    string_value = str(numeric_value)

                # Display text
                custom_theme = custom_dict.get(custom_stat, {})
                theme_data = custom_theme.get("TEXT", None)
                if theme_data is not None and string_value is not None:
                    # Color condicional segun estado
                    override_color = None
                    if custom_stat == "MideaACMode":
                        if numeric_value == 2.0:  # FRIO
                            override_color = (139, 233, 253)
                        elif numeric_value == 4.0:  # CALOR
                            override_color = (255, 184, 108)
                        elif numeric_value == 3.0:  # SECO
                            override_color = (241, 250, 140)
                    elif custom_stat == "NetworkPing":
                        if numeric_value and numeric_value > 0:
                            if numeric_value < 35:
                                override_color = (80, 250, 123)   # Verde (<35ms)
                            elif numeric_value < 70:
                                override_color = (241, 250, 140)  # Amarillo (<70ms)
                            else:
                                override_color = (255, 85, 85)    # Rojo (>=70ms)
                    elif custom_stat == "MediaNowPlaying":
                        if numeric_value == 1.0:
                            override_color = (139, 233, 253)      # Cian neón cuando hay música
                        else:
                            override_color = (98, 114, 164)       # Gris tenue cuando no hay música
                    elif custom_stat == "HardwareBottleneck":
                        if numeric_value == 1.0:
                            override_color = (0, 240, 255)        # GPU BOUND (Cian neón)
                        elif numeric_value == 3.0:
                            override_color = (245, 158, 11)       # CPU BOUND (Ámbar)
                        else:
                            override_color = (16, 185, 129)       # BALANCED (Verde esmeralda)
                    elif custom_stat in ("MideaACFilterAlert", "MideaACFilterStatus"):
                        if numeric_value == 1.0:
                            override_color = (239, 68, 68)        # Rojo alerta de limpieza
                        else:
                            override_color = (16, 185, 129)       # Verde esmeralda OK
                    elif custom_stat == "RTSS_FPS":
                        if not numeric_value:
                            override_color = (100, 116, 139)      # Gris: sin juego
                        elif numeric_value < 30:
                            override_color = (239, 68, 68)        # Rojo (<30 FPS)
                        elif numeric_value < 60:
                            override_color = (245, 158, 11)       # Ambar (<60 FPS)
                    elif custom_stat == "FpsOnePercentLow":
                        if numeric_value and numeric_value < 30:
                            override_color = (239, 68, 68)
                        elif numeric_value and numeric_value < 60:
                            override_color = (245, 158, 11)
                    elif custom_stat == "FrametimeMs":
                        if numeric_value and numeric_value > 33.4:
                            override_color = (239, 68, 68)        # >33 ms = <30 FPS
                        elif numeric_value and numeric_value > 16.7:
                            override_color = (245, 158, 11)       # >16.7 ms = <60 FPS
                    elif custom_stat == "FpsStability":
                        if numeric_value and numeric_value < 70:
                            override_color = (239, 68, 68)
                        elif numeric_value and numeric_value < 85:
                            override_color = (245, 158, 11)
                    elif custom_stat in ("SolarSurplus", "SolarGridPower", "SolarBalanceArrow"):
                        if numeric_value and numeric_value < 0:
                            override_color = (239, 68, 68)        # Rojo: importando de la red
                        elif numeric_value and numeric_value > 0:
                            override_color = (16, 185, 129)       # Verde: exportando excedente

                    prev_t = Custom._last_custom_texts.get(custom_stat)
                    prev_c = Custom._last_custom_colors.get(custom_stat)
                    if forced_refresh or prev_t != string_value or prev_c != override_color:
                        Custom._last_custom_texts[custom_stat] = string_value
                        Custom._last_custom_colors[custom_stat] = override_color
                        display_themed_value(theme_data=theme_data, value=string_value,
                                             font_color=override_color)

                # Display graph from numeric value
                theme_data = custom_theme.get("GRAPH", None)
                if theme_data is not None and numeric_value is not None and not math.isnan(numeric_value):
                    prev_g = Custom._last_custom_graphs.get(custom_stat)
                    if forced_refresh or prev_g is None or abs(numeric_value - prev_g) >= 0.15:
                        Custom._last_custom_graphs[custom_stat] = numeric_value
                        display_themed_progress_bar(theme_data=theme_data, value=numeric_value)

                # Display radial from numeric and text value
                theme_data = custom_theme.get("RADIAL", None)
                if theme_data is not None and numeric_value is not None and not math.isnan(
                        numeric_value) and string_value is not None:
                    display_themed_radial_bar(
                        theme_data=theme_data,
                        value=numeric_value,
                        custom_text=string_value
                    )

                # Display plot graph from histo values
                theme_data = custom_theme.get("LINE_GRAPH", None)
                if theme_data is not None and last_values is not None:
                    display_themed_line_graph(theme_data=theme_data, values=last_values)

                # Display dynamic image (e.g. MediaAlbumArt)
                theme_data = custom_theme.get("IMAGE", None)
                if theme_data is not None and theme_data.get("SHOW", False):
                    x = theme_data.get("X", 0)
                    y = theme_data.get("Y", 0)
                    w = theme_data.get("WIDTH", 0)
                    h = theme_data.get("HEIGHT", 0)
                    raw_path = string_value if (numeric_value and numeric_value > 0) else ""
                    last_img = Custom._last_custom_images.get(custom_stat, None)
                    if (raw_path != last_img) or forced_refresh:
                        Custom._last_custom_images[custom_stat] = raw_path
                        img_path = raw_path.split('?')[0] if raw_path else ""
                        bg_name = theme_data.get("BACKGROUND_IMAGE", "background.png")
                        bg_path = get_theme_file_path(bg_name)
                        from PIL import Image
                        has_art = False
                        if img_path and os.path.exists(img_path):
                            try:
                                with Image.open(img_path) as src_art:
                                    src_art.load()
                                    art_img = src_art.convert("RGBA").resize((w, h), Image.Resampling.LANCZOS)
                                    base = Image.new("RGBA", (w, h), (10, 15, 26, 255))
                                    base.alpha_composite(art_img)
                                    has_art = True
                            except Exception as art_err:
                                logger.debug(f"Error compositing image: {art_err}")
                        if not has_art:
                            if bg_path and os.path.exists(bg_path):
                                with Image.open(bg_path) as bg_f:
                                    bg_full = bg_f.convert("RGBA")
                                    base = bg_full.crop((x, y, x + w, y + h))
                            else:
                                base = Image.new("RGBA", (w, h), (10, 14, 24, 255))
                        display.lcd.DisplayPILImage(base.convert("RGB"), x=x, y=y, image_width=w, image_height=h)


class Weather:
    @staticmethod
    def stats():
        WEATHER_UNITS = {'metric': '°C', 'imperial': '°F', 'standard': '°K'}

        weather_theme_data = config.THEME_DATA.get('STATS', {}).get('WEATHER', {})
        wtemperature_theme_data = weather_theme_data.get('TEMPERATURE', {}).get('TEXT', {})
        wfelt_theme_data = weather_theme_data.get('TEMPERATURE_FELT', {}).get('TEXT', {})
        wupdatetime_theme_data = weather_theme_data.get('UPDATE_TIME', {}).get('TEXT', {})
        wdescription_theme_data = weather_theme_data.get('WEATHER_DESCRIPTION', {}).get('TEXT', {})
        whumidity_theme_data = weather_theme_data.get('HUMIDITY', {}).get('TEXT', {})
        wicon_theme_data = weather_theme_data.get('ICON', {})

        activate = True if wtemperature_theme_data.get("SHOW") or wfelt_theme_data.get(
            "SHOW") or wupdatetime_theme_data.get("SHOW") or wdescription_theme_data.get(
            "SHOW") or whumidity_theme_data.get("SHOW") or wicon_theme_data.get("SHOW") else False

        if activate:
            temp = None
            feel = None
            time = None
            humidity = None
            icon_code = None
            if HW_SENSORS in ["STATIC", "STUB"]:
                temp = "17.5°C"
                feel = "(17.2°C)"
                desc = "Cloudy"
                time = "@15:33"
                humidity = "45%"
                icon_code = "03d"
            else:
                # API Parameters
                lat = config.CONFIG_DATA['config'].get('WEATHER_LATITUDE', "")
                lon = config.CONFIG_DATA['config'].get('WEATHER_LONGITUDE', "")
                # Permite no dejar la clave en disco: env manda sobre config.yaml
                api_key = (
                    os.environ.get("WEATHER_API_KEY", "")
                    or os.environ.get("OWM_KEY", "")
                    or config.CONFIG_DATA['config'].get('WEATHER_API_KEY', "")
                )
                if api_key in ("YOUR_OPENWEATHERMAP_API_KEY", "REPLACE_ME"):
                    api_key = ""
                units = config.CONFIG_DATA['config'].get('WEATHER_UNITS', "metric")
                lang = config.CONFIG_DATA['config'].get('WEATHER_LANGUAGE', "en")
                deg = WEATHER_UNITS.get(units, '°?')
                if api_key:
                    url = f'https://api.openweathermap.org/data/3.0/onecall?lat={lat}&lon={lon}&exclude=minutely,hourly,daily,alerts&appid={api_key}&units={units}&lang={lang}'
                    try:
                        response = requests.get(url, timeout=5.0)
                        if response.status_code == 200:
                            data = response.json()
                            temp = f"{data['current']['temp']:.1f}{deg}"
                            feel = f"({data['current']['feels_like']:.1f}{deg})"
                            desc = data['current']['weather'][0]['description'].capitalize()
                            humidity = f"{data['current']['humidity']:.0f}%"
                            try:
                                icon_code = data['current']['weather'][0]['icon']
                            except Exception:
                                icon_code = "01d"
                            now = datetime.datetime.now()
                            time = f"@{now.hour:02d}:{now.minute:02d}"
                        else:
                            logger.error(f"Error {response.status_code} fetching OpenWeatherMap API:")
                            desc = response.json().get('message')
                    except Exception as e:
                        logger.error(f"Error fetching OpenWeatherMap API: {str(e)}")
                        desc = "Error fetching OpenWeatherMap API"
                else:
                    temp = "--°C"
                    feel = "24°C"
                    humidity = "48%"
                    desc = ""

        if activate:
            # Display Temperature
            display_themed_value(theme_data=wtemperature_theme_data, value=temp)
            # Display Temperature Felt
            display_themed_value(theme_data=wfelt_theme_data, value=feel)
            # Display Update Time
            display_themed_value(theme_data=wupdatetime_theme_data, value=time)
            # Display Humidity
            display_themed_value(theme_data=whumidity_theme_data, value=humidity)
            # Display Weather Description (or error message)
            display_themed_value(theme_data=wdescription_theme_data, value=desc)
            # Display Weather Icon
            if wicon_theme_data.get("SHOW", False) and icon_code:
                try:
                    base_dir = getattr(config, 'MAIN_DIRECTORY', '.')
                    icon_path = os.path.join(base_dir, "res", "icons", "weather", f"{icon_code}.png")
                    if os.path.exists(icon_path):
                        x = wicon_theme_data.get("X", 0)
                        y = wicon_theme_data.get("Y", 0)
                        w = wicon_theme_data.get("WIDTH", 16)
                        h = wicon_theme_data.get("HEIGHT", 16)
                        bg_name = wicon_theme_data.get("BACKGROUND_IMAGE", "background.png")
                        bg_path = get_theme_file_path(bg_name)
                        from PIL import Image
                        if bg_path and os.path.exists(bg_path):
                            bg_full = Image.open(bg_path).convert("RGBA")
                            base = bg_full.crop((x, y, x + w, y + h))
                        else:
                            base = Image.new("RGBA", (w, h), (10, 14, 24, 255))
                        ico = Image.open(icon_path).convert("RGBA").resize((w, h), Image.Resampling.LANCZOS)
                        base.alpha_composite(ico)
                        display.lcd.DisplayPILImage(base.convert("RGB"), x=x, y=y, image_width=w, image_height=h)
                except Exception as e:
                    logger.debug(f"Error displaying weather icon: {e}")


class Ping:
    last_values_ping = []

    @classmethod
    def stats(cls):
        theme_data = config.THEME_DATA.get('STATS', {}).get('PING', {})
        if not theme_data:
            return

        try:
            delay_val = sensors_custom._PingMonitor.get_instance().get_latency()
            if delay_val <= 0.0:
                delay = ping(dest_addr=getattr(config, "PING_DEST", "1.1.1.1"), unit="ms")
                if delay is not None and not isinstance(delay, bool):
                    delay_val = float(delay)
        except Exception:
            delay_val = 0.0

        lg = theme_data.get('LINE_GRAPH', {})
        save_last_value(delay_val, cls.last_values_ping,
                        lg.get("HISTORY_SIZE", DEFAULT_HISTORY_SIZE) if isinstance(lg, dict) else DEFAULT_HISTORY_SIZE)

        display_themed_progress_bar(theme_data.get('GRAPH', {}), delay_val)
        display_themed_radial_bar(
            theme_data=theme_data.get('RADIAL', {}),
            value=int(delay_val),
            unit="ms",
            min_size=6
        )
        display_themed_value(
            theme_data=theme_data.get('TEXT', {}),
            value=int(delay_val),
            unit="ms",
            min_size=6
        )
        display_themed_line_graph(theme_data.get('LINE_GRAPH', {}), cls.last_values_ping)


def refresh_all(forced_refresh=True):
    """Force immediate refresh and redrawing of all stats on screen.

    Prevents stale/blank sensor areas when waking up from screen sleep,
    resuming from Windows sleep, or switching themes.
    """
    stats_sec = config.THEME_DATA.get('STATS', {})
    if not stats_sec:
        return

    try:
        if 'CPU' in stats_sec:
            CPU.percentage(forced_refresh=forced_refresh)
            CPU.frequency(forced_refresh=forced_refresh)
            CPU.temperature(forced_refresh=forced_refresh)
            CPU.fan_speed(forced_refresh=forced_refresh)
            CPU.power(forced_refresh=forced_refresh)
        if 'GPU' in stats_sec:
            Gpu.stats(forced_refresh=forced_refresh)
        if 'MEMORY' in stats_sec:
            Memory.stats(forced_refresh=forced_refresh)
        if 'DISK' in stats_sec:
            Disk.stats(forced_refresh=forced_refresh)
        if 'CUSTOM' in stats_sec:
            Custom.stats(forced_refresh=forced_refresh)
        if 'WEATHER' in stats_sec:
            Weather.stats()
        if 'DATE' in stats_sec:
            Date.stats()
        if 'UPTIME' in stats_sec:
            SystemUptime.stats()
        if 'NET' in stats_sec:
            Net.stats()
        if 'PING' in stats_sec:
            Ping.stats()
    except Exception as e:
        logger.debug(f"Error in stats.refresh_all: {e}")


class Stats:
    """Wrapper class for backwards compatibility."""
    @staticmethod
    def display_stats(forced_refresh=True):
        refresh_all(forced_refresh=forced_refresh)

