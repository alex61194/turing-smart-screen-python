# SPDX-License-Identifier: GPL-3.0-or-later
#
# turing-smart-screen-python - a Python system monitor and library for USB-C displays like Turing Smart Screen or XuanFang
# https://github.com/mathoudebine/turing-smart-screen-python/
#
# Copyright (C) 2021 Matthieu Houdebine (mathoudebine)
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

import copy
import math
import os
import platform
import queue
import sys
import threading
import time
from abc import ABC, abstractmethod
from enum import IntEnum
from typing import Tuple, List, Optional, Dict

import serial
from PIL import Image, ImageDraw, ImageFont

from library.log import logger
from library.lcd.color import Color, parse_color


class Orientation(IntEnum):
    PORTRAIT = 0
    LANDSCAPE = 2
    REVERSE_PORTRAIT = 1
    REVERSE_LANDSCAPE = 3


class LcdComm(ABC):
    def __init__(self, com_port: str = "AUTO", display_width: int = 320, display_height: int = 480,
                 update_queue: Optional[queue.Queue] = None):
        self.lcd_serial = None

        # String containing absolute path to serial port e.g. "COM3", "/dev/ttyACM1" or "AUTO" for auto-discovery
        # Ignored for USB HID screens
        self.com_port = com_port

        # Display always start in portrait orientation by default
        self.orientation = Orientation.PORTRAIT
        # Display width in default orientation (portrait)
        self.display_width = display_width
        # Display height in default orientation (portrait)
        self.display_height = display_height

        # Queue containing the serial requests to send to the screen. An external thread should run to process requests
        # on the queue. If you want serial requests to be done in sequence, set it to None
        self.update_queue = update_queue

        # Protect the serial connection itself, not just producers adding work to
        # the queue.  A re-entrant lock is required because a frame holds this
        # lock for its whole command/data sequence while WriteLine() locks again.
        self.serial_mutex = threading.RLock()
        self._serial_generation = 0
        self.text_bbox_cache = {}

        # Mutex to protect the queue in case a thread want to add multiple requests (e.g. image data) that should not be
        # mixed with other requests in-between
        self.update_queue_mutex = threading.Lock()

        # Create a cache to store opened images, to avoid opening and loading from the filesystem every time
        self.image_cache = {}  # { key=path, value=PIL.Image }

        # Create a cache to store opened fonts, to avoid opening and loading from the filesystem every time
        self.font_cache: Dict[
            Tuple[str, int],  # key=(font, size)
            ImageFont.FreeTypeFont # value= a loaded freetype font
        ] = {}

    def get_width(self) -> int:
        if self.orientation == Orientation.PORTRAIT or self.orientation == Orientation.REVERSE_PORTRAIT:
            return self.display_width
        else:
            return self.display_height

    def get_height(self) -> int:
        if self.orientation == Orientation.PORTRAIT or self.orientation == Orientation.REVERSE_PORTRAIT:
            return self.display_height
        else:
            return self.display_width

    def openSerial(self, max_retries: int = 15, retry_interval: float = 2.0) -> bool:
        with self.serial_mutex:
            return self._open_serial(max_retries, retry_interval)

    def _open_serial(self, max_retries: int, retry_interval: float) -> bool:
        target_port = self.com_port
        for attempt in range(1, max_retries + 1):
            current_port = target_port
            if current_port == 'AUTO':
                current_port = self.auto_detect_com_port()

            if current_port:
                opened = False
                last_err = None
                # Algunos clones CH340 fallan con rtscts=True; reintenta sin control de flujo
                for use_rtscts in (True, False):
                    try:
                        self.lcd_serial = serial.Serial(
                            current_port, 115200, timeout=1, write_timeout=1.5, rtscts=use_rtscts
                        )
                        self.com_port = current_port
                        self._serial_generation += 1
                        logger.info(f"Connected to LCD display on {current_port} (rtscts={use_rtscts})")
                        opened = True
                        break
                    except Exception as e:
                        last_err = e
                        try:
                            if self.lcd_serial is not None:
                                self.lcd_serial.close()
                        except Exception:
                            pass
                        self.lcd_serial = None
                if opened:
                    return True
                logger.warning(
                    f"Attempt {attempt}/{max_retries}: Cannot open COM port {current_port}: {last_err}. Retrying in {retry_interval}s..."
                )
            else:
                logger.warning(
                    f"Attempt {attempt}/{max_retries}: Waiting for LCD COM port to appear... Retrying in {retry_interval}s..."
                )
            time.sleep(retry_interval)

        logger.warning(
            f"Could not open COM port after {max_retries} attempts ({max_retries * retry_interval:.1f}s). Will retry on next request."
        )
        return False

    def closeSerial(self):
        with self.serial_mutex:
            self._serial_generation += 1
            if self.lcd_serial is not None:
                try:
                    self.lcd_serial.flush()
                except Exception:
                    pass
                try:
                    self.lcd_serial.close()
                except Exception:
                    pass
                self.lcd_serial = None

    def serial_write(self, data: bytes):
        with self.serial_mutex:
            if self.lcd_serial is None:
                self.openSerial(max_retries=2, retry_interval=0.5)
            if self.lcd_serial is None:
                raise serial.SerialException("LCD serial connection is unavailable")
            try:
                self.lcd_serial.write(data)
            except Exception as e:
                logger.warning(f"Serial write failed: {e}")
                self.closeSerial()
                raise

    def serial_read(self, size: int) -> bytes:
        with self.serial_mutex:
            if self.lcd_serial is None:
                self.openSerial(max_retries=2, retry_interval=0.5)
            if self.lcd_serial is not None:
                try:
                    return self.lcd_serial.read(size)
                except Exception as e:
                    logger.warning(f"Serial read failed: {e}")
                    self.closeSerial()
            return b""

    def serial_readall(self) -> bytes:
        with self.serial_mutex:
            if self.lcd_serial is not None:
                return self.lcd_serial.readall()
            return b""

    def serial_flush_input(self):
        with self.serial_mutex:
            if self.lcd_serial is not None:
                try:
                    self.lcd_serial.reset_input_buffer()
                    self.lcd_serial.reset_output_buffer()
                except Exception:
                    pass

    def WriteData(self, byteBuffer: bytearray):
        self.WriteLine(bytes(byteBuffer))

    def SendLine(self, line: bytes):
        if self.update_queue:
            # Queue the request. Mutex is locked by caller to queue multiple lines
            self.update_queue.put((self.WriteLine, [line]))
        else:
            # If no queue for async requests: do request now
            self.WriteLine(line)

    def WriteLine(self, line: bytes):
        # Keep failure, reconnect and the single retry under one re-entrant
        # serial lock.  Callers writing a multi-line frame can therefore abort
        # cleanly without another thread slipping a command into the sequence.
        with self.serial_mutex:
            try:
                self.serial_write(line)
                if platform.system() == "Darwin" and self.lcd_serial:
                    self.lcd_serial.flush()
                return
            except serial.SerialTimeoutException:
                logger.warning("(Write line) Timeout sending data to display, dropping frame")
                raise
            except Exception as e:
                logger.warning(
                    f"Serial write error: {e}. Reopening COM port and retrying once..."
                )

            try:
                self.closeSerial()
                time.sleep(0.5)
                self.openSerial(max_retries=5, retry_interval=1.0)
                if self.lcd_serial is None:
                    raise serial.SerialException("LCD serial reconnect failed")
                self.serial_write(line)
                if platform.system() == "Darwin" and self.lcd_serial:
                    self.lcd_serial.flush()
            except Exception as retry_err:
                logger.error(f"Failed to send serial data after reconnect retry: {retry_err}")
                raise

    def ReadData(self, readSize: int):
        try:
            return self.serial_read(readSize)
        except serial.SerialTimeoutException:
            logger.warning("(Read data) Timeout reading from display")
            return b""
        except Exception as e:
            logger.warning(
                f"Serial read error: {e}. Reopening COM port..."
            )
            try:
                self.closeSerial()
                time.sleep(0.5)
                self.openSerial(max_retries=5, retry_interval=1.0)
                if self.lcd_serial:
                    return self.serial_read(readSize)
            except Exception:
                pass
            return b""

    @staticmethod
    def auto_detect_com_port() -> Optional[str]:
        # To implement only for screens that use serial commands
        pass

    @abstractmethod
    def InitializeComm(self):
        pass

    @abstractmethod
    def Reset(self):
        pass

    @abstractmethod
    def Clear(self):
        pass

    @abstractmethod
    def ScreenOff(self):
        pass

    @abstractmethod
    def ScreenOn(self):
        pass

    @abstractmethod
    def SetBrightness(self, level: int):
        pass

    def SetBackplateLedColor(self, led_color: Tuple[int, int, int] = (255, 255, 255)):
        pass

    @abstractmethod
    def SetOrientation(self, orientation: Orientation):
        pass

    @abstractmethod
    def DisplayPILImage(
            self,
            image: Image.Image,
            x: int = 0, y: int = 0,
            image_width: int = 0,
            image_height: int = 0
    ):
        pass

    def DisplayBitmap(self, bitmap_path: str, x: int = 0, y: int = 0, width: int = 0, height: int = 0):
        image = self.open_image(bitmap_path)

        # Resize the picture if custom width/height provided
        if width != 0 and height != 0:
            if width != image.size[0] or height != image.size[1]:
                image = image.resize((width, height))

        self.DisplayPILImage(image, x, y, width, height)

    def DisplayText(
            self,
            text: str,
            x: int = 0,
            y: int = 0,
            width: int = 0,
            height: int = 0,
            font: str = "./res/fonts/roboto-mono/RobotoMono-Regular.ttf",
            font_size: int = 20,
            font_color: Color = (0, 0, 0),
            background_color: Color = (255, 255, 255),
            background_image: Optional[str] = None,
            align: str = 'left',
            anchor: str = 'la',
    ):
        # Convert text to bitmap using PIL and display it
        # Provide the background image path to display text with transparent background

        font_color = parse_color(font_color)
        background_color = parse_color(background_color)

        assert x <= self.get_width(), 'Text "' + text + '" X coordinate ' + str(x) + ' must be <= display width ' + str(
            self.get_width())
        assert y <= self.get_height(), 'Text "' + text + '" Y coordinate ' + str(y) + ' must be <= display height ' + str(
            self.get_height())
        assert len(text) > 0, 'Text must not be empty'
        assert font_size > 0, "Font size must be > 0"

        # If only width is specified, assume height based on font size (one-line text)
        if width > 0 and height == 0:
            height = font_size

        if background_image is None:
            # A text bitmap is created with max width/height by default : text with solid background
            text_image = Image.new(
                'RGB',
                (self.get_width(), self.get_height()),
                background_color
            )
        else:
            # The text bitmap is created from provided background image : text with transparent background
            text_image = self.open_image(background_image)

        # Get text bounding box
        ttfont = self.open_font(font, font_size)
        d = ImageDraw.Draw(text_image)

        # Compute exact bounding box for text using PIL textbbox
        t_left, t_top, t_right, t_bottom = d.textbbox((x, y), text, font=ttfont, align=align, anchor=anchor)

        if width > 0 and height > 0:
            a_h = anchor[0] if len(anchor) > 0 else 'l'
            a_v = anchor[1] if len(anchor) > 1 else 't'

            if a_h == 'm':
                b_left = x - width / 2.0
                b_right = x + width / 2.0
            elif a_h == 'r':
                b_left = x - width
                b_right = x
            else:
                b_left = x
                b_right = x + width

            if a_v == 'm':
                b_top = y - height / 2.0
                b_bottom = y + height / 2.0
            elif a_v in ('b', 's'):
                b_top = y - height
                b_bottom = y
            else:
                b_top = y
                b_bottom = y + height

            left = math.floor(min(t_left, b_left))
            top = math.floor(min(t_top, b_top))
            right = math.ceil(max(t_right, b_right))
            bottom = math.ceil(max(t_bottom, b_bottom))
        else:
            left, top = math.floor(t_left), math.floor(t_top)
            right, bottom = math.ceil(t_right), math.ceil(t_bottom)
            # Upstream #1070: repaint the previous extent when a value shrinks.
            # Preserve this fork's anchor-aware fixed slots above.
            key = (x, y, anchor)
            previous = self.text_bbox_cache.get(key)
            self.text_bbox_cache[key] = (left, top, right, bottom)
            if previous:
                left, top = min(left, previous[0]), min(top, previous[1])
                right, bottom = max(right, previous[2]), max(bottom, previous[3])
            if len(self.text_bbox_cache) > 1024:
                self.text_bbox_cache.pop(next(iter(self.text_bbox_cache)))

        # Draw text onto the background image with specified color & font
        d.text((x, y), text, font=ttfont, fill=font_color, align=align, anchor=anchor)

        # Restrict the dimensions if they overflow the display size
        left = max(left, 0)
        top = max(top, 0)
        right = min(right, self.get_width())
        bottom = min(bottom, self.get_height())

        if right <= left or bottom <= top:
            return

        # Crop text bitmap to keep full text slot container
        text_image = text_image.crop(box=(left, top, right, bottom))

        self.DisplayPILImage(text_image, left, top)

    def DisplayProgressBar(self, x: int, y: int, width: int, height: int, min_value: int = 0, max_value: int = 100,
                           value: int = 50,
                           bar_color: Color = (0, 0, 0),
                           bar_outline: bool = True,
                           background_color: Color = (255, 255, 255),
                           background_image: Optional[str] = None,
                           reverse_direction: Optional[bool] = False,
                           style: Optional[str] = None):
        # Generate a progress bar and display it
        # Provide the background image path to display progress bar with transparent background

        bar_color = parse_color(bar_color)
        background_color = parse_color(background_color)

        assert x <= self.get_width(), 'Progress bar X coordinate must be <= display width'
        assert y <= self.get_height(), 'Progress bar Y coordinate must be <= display height'
        assert x + width <= self.get_width(), 'Progress bar width exceeds display width'
        assert y + height <= self.get_height(), 'Progress bar height exceeds display height'

        # Don't let the set value exceed our min or max value, this is bad :)
        if value is None or (isinstance(value, float) and math.isnan(value)) or value < min_value:
            value = min_value
        elif max_value < value:
            value = max_value

        assert min_value <= value <= max_value, 'Progress bar value shall be between min and max'

        if background_image is None:
            # A bitmap is created with solid background
            bar_image = Image.new('RGB', (width, height), background_color)
        else:
            # A bitmap is created from provided background image
            bar_image = self.open_image(background_image)

            # Crop bitmap to keep only the progress bar background
            bar_image = bar_image.crop(box=(x, y, x + width, y + height))

        if style == "segmented_nexus":
            total_segments = 14
            gap = 2
            seg_w = (width - (gap * (total_segments - 1))) // total_segments
            span = (max_value - min_value) if (max_value - min_value) != 0 else 100
            active_count = max(0, min(total_segments, int(round(((value - min_value) / span) * total_segments))))
            draw = ImageDraw.Draw(bar_image)
            for i in range(total_segments):
                sx0 = i * (seg_w + gap)
                sx1 = sx0 + seg_w
                if i < active_count:
                    if i < 8:
                        seg_color = (0, 229, 255)
                    elif i < 11:
                        seg_color = (168, 85, 247)
                    else:
                        seg_color = (245, 158, 11)
                else:
                    seg_color = (25, 27, 55)
                draw.rectangle([sx0, 0, sx1, height - 1], fill=seg_color)
            self.DisplayPILImage(bar_image, x, y)
            return

        # Draw progress bar. Fill has to be computed from the offset
        # into [min_value, max_value], not the raw value; otherwise a
        # bar with min_value > 0 (e.g. a 25..95 temperature bar) is
        # filled by the wrong fraction. DisplayRadialProgressBar below
        # already does this correctly. See issue #954.
        if width > height:
            bar_filled_width = ((value - min_value) / (max_value - min_value) * width)
            bar_filled_height = 0
        else:
            bar_filled_height = ((value - min_value) / (max_value - min_value) * height)
            bar_filled_width = 0

        draw = ImageDraw.Draw(bar_image)

        fill_size = bar_filled_width if width > height else bar_filled_height
        # Under 1 px there is nothing to fill, and x2/y2 = fill - 1 would be
        # smaller than x1/y1: PIL raises "x1 must be greater than or equal to x0".
        if fill_size >= 1:
            x1, y1 = 0, 0
            x2, y2 = width - 1, height - 1
            if width > height:
                if reverse_direction is True:
                    x1 = width - bar_filled_width
                else:
                    x2 = bar_filled_width - 1
            else:
                if reverse_direction is True:
                    y2 = bar_filled_height - 1
                else:
                    y1 = height - bar_filled_height
            draw.rectangle([x1, y1, x2, y2], fill=bar_color, outline=bar_color)

        if bar_outline:
            # Draw outline
            draw.rectangle([0, 0, width - 1, height - 1], fill=None, outline=bar_color)

        self.DisplayPILImage(bar_image, x, y)

    def DisplayLineGraph(self, x: int, y: int, width: int, height: int,
                         values: List[float],
                         min_value: float = 0,
                         max_value: float = 100,
                         autoscale: bool = False,
                         line_color: Color = (0, 0, 0),
                         line_width: int = 2,
                         graph_axis: bool = True,
                         axis_color: Color = (0, 0, 0),
                         axis_font: str = "./res/fonts/roboto/Roboto-Black.ttf",
                         axis_font_size: int = 10,
                         background_color: Color = (255, 255, 255),
                         background_image: Optional[str] = None,
                         axis_minmax_format: str = "{:0.0f}",
                         fill: bool = False,
                         fill_color: Optional[Color] = None,
                         antialias: bool = False):
        # Generate a plot graph and display it
        # Provide the background image path to display plot graph with transparent background
        # fill: if True, fills the area under the line graph
        # fill_color: color for the fill area (with optional alpha for transparency)
        # antialias: if True, uses 2x supersampling for smoother lines

        line_color = parse_color(line_color)
        axis_color = parse_color(axis_color)
        background_color = parse_color(background_color)

        if fill_color is not None:
            fill_color = parse_color(fill_color, allow_alpha=True)

        assert x <= self.get_width(), 'Progress bar X coordinate must be <= display width'
        assert y <= self.get_height(), 'Progress bar Y coordinate must be <= display height'
        assert x + width <= self.get_width(), 'Progress bar width exceeds display width'
        assert y + height <= self.get_height(), 'Progress bar height exceeds display height'

        # Antialias: render at 2x size then downscale
        scale = 2 if antialias else 1
        render_width = width * scale
        render_height = height * scale

        if background_image is None:
            # A bitmap is created with solid background
            graph_image = Image.new('RGB', (render_width, render_height), background_color)
        else:
            # A bitmap is created from provided background image
            graph_image = self.open_image(background_image)
            # Crop bitmap to keep only the plot graph background
            graph_image = graph_image.crop(box=(x, y, x + width, y + height))
            if scale > 1:
                graph_image = graph_image.resize((render_width, render_height), Image.LANCZOS)

        # if autoscale is enabled, define new min/max value to "zoom" the graph
        if autoscale:
            trueMin = max_value
            trueMax = min_value
            for value in values:
                if not math.isnan(value):
                    if trueMin > value:
                        trueMin = value
                    if trueMax < value:
                        trueMax = value

            if trueMin != max_value and trueMax != min_value:
                min_value = max(trueMin - 5, min_value)
                max_value = min(trueMax + 5, max_value)

        step = render_width / len(values)
        # pre compute yScale multiplier value
        yScale = (render_height / (max_value - min_value)) if (max_value - min_value) != 0 else 0

        plotsX = []
        plotsY = []
        count = 0
        for value in values:
            if not math.isnan(value):
                # Don't let the set value exceed our min or max value, this is bad :)
                if value < min_value:
                    value = min_value
                elif max_value < value:
                    value = max_value

                assert min_value <= value <= max_value, 'Plot point value shall be between min and max'

                plotsX.append(count * step)
                plotsY.append(render_height - (value - min_value) * yScale)

                count += 1

        # Fill area under the line graph (drawn first so it does not cover the line).
        # An RGBA fill_color is alpha-blended over the background.
        if fill and len(plotsX) > 1:
            if fill_color is None:
                fill_color = line_color
            fill_points = list(zip(plotsX, plotsY))
            fill_points.append((plotsX[-1], render_height))
            fill_points.append((plotsX[0], render_height))
            if len(fill_color) == 4:
                overlay = Image.new('RGBA', graph_image.size, (0, 0, 0, 0))
                ImageDraw.Draw(overlay).polygon(fill_points, fill=fill_color)
                graph_image = Image.alpha_composite(graph_image.convert('RGBA'), overlay).convert('RGB')
            else:
                ImageDraw.Draw(graph_image).polygon(fill_points, fill=fill_color)

        # Draw plot graph
        draw = ImageDraw.Draw(graph_image)
        scaled_line_width = line_width * scale
        draw.line(list(zip(plotsX, plotsY)), fill=line_color, width=scaled_line_width)

        if graph_axis:
            # Draw axis
            draw.line([0, render_height - 1, render_width - 1, render_height - 1], fill=axis_color, width=scale)
            draw.line([0, 0, 0, render_height - 1], fill=axis_color, width=scale)

            # Draw Legend
            draw.line([0, 0, scale, 0], fill=axis_color, width=scale)
            text = axis_minmax_format.format(max_value)
            ttfont = self.open_font(axis_font, axis_font_size * scale)
            _, top, right, bottom = ttfont.getbbox(text)
            draw.text((2 * scale, 0 - top), text,
                      font=ttfont, fill=axis_color)

            text = axis_minmax_format.format(min_value)
            _, top, right, bottom = ttfont.getbbox(text)
            draw.text((render_width - 1 - right, render_height - 2 * scale - bottom), text,
                      font=ttfont, fill=axis_color)

        # Downscale for antialias if needed
        if antialias:
            graph_image = graph_image.resize((width, height), Image.LANCZOS)

        self.DisplayPILImage(graph_image, x, y)

    def DrawRadialDecoration(self, draw: ImageDraw.ImageDraw, angle: float, radius: float, width: float, color: Tuple[int, int, int] = (0, 0, 0)):
        i_cos = math.cos(angle*math.pi/180)
        i_sin = math.sin(angle*math.pi/180)
        x_f = (i_cos * (radius - width/2)) + radius
        if math.modf(x_f) == 0.5:
            if i_cos > 0:
                x_f = math.floor(x_f)
            else:
                x_f = math.ceil(x_f)
        else:
             x_f = math.floor(x_f + 0.5) 
            
        y_f = (i_sin * (radius - width/2)) + radius 
        if math.modf(y_f) == 0.5:
            if i_sin > 0:
                y_f = math.floor(y_f)
            else:
                y_f = math.ceil(y_f)
        else:
            y_f = math.floor(y_f + 0.5)            
        y0 = y_f - width/2
        y1 = max(y0, y_f - 1 + width/2 - 1)  # width < 2 would give y1 < y0 and make PIL raise
        draw.ellipse([x_f - width/2, y0, x_f + width/2, y1], outline=color, fill=color, width=1)
      

    def DisplayRadialProgressBar(self, xc: int, yc: int, radius: int, bar_width: int,
                                 min_value: int = 0,
                                 max_value: int = 100,
                                 angle_start: float = 0,
                                 angle_end: float = 360,
                                 angle_sep: int = 5,
                                 angle_steps: int = 10,
                                 clockwise: bool = True,
                                 value: int = 50,
                                 text: Optional[str] = None,
                                 with_text: bool = True,
                                 font: str = "./res/fonts/roboto/Roboto-Black.ttf",
                                 font_size: int = 20,
                                 font_color: Color = (0, 0, 0),
                                 bar_color: Color = (0, 0, 0),
                                 background_color: Color = (255, 255, 255),
                                 background_image: Optional[str] = None,
                                 custom_bbox: Tuple[int, int, int, int] = (0, 0, 0, 0),
                                 text_offset: Tuple[int, int] = (0,0),
                                 bar_background_color: Color = (0, 0, 0),
                                 draw_bar_background: bool = False,
                                 bar_decoration: str = ""):                                 
        # Generate a radial progress bar and display it
        # Provide the background image path to display progress bar with transparent background

        bar_color = parse_color(bar_color)
        background_color = parse_color(background_color)
        font_color = parse_color(font_color)
        bar_background_color = parse_color(bar_background_color)

        if angle_start % 361 == angle_end % 361:
            if clockwise:
                angle_start += 0.1
            else:
                angle_end += 0.1

        assert xc - radius >= 0 and xc + radius <= self.get_width(), 'Radial is out of screen (left/right)'
        assert yc - radius >= 0 and yc + radius <= self.get_height(), 'Radial is out of screen (up/down)'
        assert 0 < bar_width <= radius, f'Radial linewidth is {bar_width}, must be > 0 and <= radius'
        assert angle_end % 361 != angle_start % 361, f'Invalid angles values, start = {angle_start}, end = {angle_end}'
        assert isinstance(angle_steps, int), 'angle_steps value must be an integer'
        assert angle_sep >= 0, 'Provide an angle_sep value >= 0'
        assert angle_steps > 0, 'Provide an angle_step value > 0'
        assert angle_sep * angle_steps < 360, 'Given angle_sep and angle_steps values are not correctly set'

        # Don't let the set value exceed our min or max value, this is bad :)
        if value is None or (isinstance(value, float) and math.isnan(value)) or value < min_value:
            value = min_value
        elif max_value < value:
            value = max_value

        assert min_value <= value <= max_value, 'Radial value shall be between min and max'

        diameter = 2 * radius
        bbox = (xc - radius, yc - radius, xc + radius, yc + radius)
        #
        if background_image is None:
            # A bitmap is created with solid background
            bar_image = Image.new('RGB', (diameter, diameter), background_color)
        else:
            # A bitmap is created from provided background image
            bar_image = self.open_image(background_image)

            # Crop bitmap to keep only the progress bar background
            bar_image = bar_image.crop(box=bbox)

        # Draw progress bar
        pct = (value - min_value) / (max_value - min_value)
        draw = ImageDraw.Draw(bar_image)

        # PIL arc method uses angles with
        #  . 3 o'clock for 0
        #  . clockwise from angle start to angle end
        angle_start %= 361
        angle_end %= 361
        #
        if clockwise:
            if angle_end < angle_start:
                ecart = 360 - angle_start + angle_end
            else:
                ecart = angle_end - angle_start

            # draw bar background
            if draw_bar_background:
                if angle_end < angle_start:
                    angleE = angle_start + ecart
                    angleS = angle_start
                else:
                    angleS = angle_start
                    angleE = angle_start + ecart
                draw.arc([0, 0, diameter - 1, diameter - 1], angleS, angleE, fill=bar_background_color, width=bar_width) 
                
            # draw bar decoration
            if bar_decoration == "Ellipse":
                self.DrawRadialDecoration(draw = draw, angle = angle_end, radius = radius, width = bar_width, color = bar_background_color)
                self.DrawRadialDecoration(draw = draw, angle = angle_start, radius = radius, width = bar_width, color = bar_color)
                self.DrawRadialDecoration(draw = draw, angle = angle_start + pct * ecart, radius = radius, width = bar_width, color = bar_color)

            #
            # solid bar case
            if angle_sep == 0:
                if angle_end < angle_start:
                    angleE = angle_start + pct * ecart
                    angleS = angle_start
                else:
                    angleS = angle_start
                    angleE = angle_start + pct * ecart
                draw.arc([0, 0, diameter - 1, diameter - 1], angleS, angleE,
                         fill=bar_color, width=bar_width)
            # discontinued bar case
            else:
                angleE = angle_start + pct * ecart
                angle_complet = ecart / angle_steps
                etapes = int((angleE - angle_start) / angle_complet)
                for i in range(etapes):
                    draw.arc([0, 0, diameter - 1, diameter - 1],
                             angle_start + i * angle_complet,
                             angle_start + (i + 1) * angle_complet - angle_sep,
                             fill=bar_color,
                             width=bar_width)

                draw.arc([0, 0, diameter - 1, diameter - 1],
                         angle_start + etapes * angle_complet,
                         angleE,
                         fill=bar_color,
                         width=bar_width)
        else:
            if angle_end < angle_start:
                ecart = angle_start - angle_end
            else:
                ecart = 360 - angle_end + angle_start

            # draw bar background
            if draw_bar_background:
                if angle_end < angle_start:
                    angleE = angle_start
                    angleS = angle_start - ecart
                else:
                    angleS = angle_start - ecart
                    angleE = angle_start
                draw.arc([0, 0, diameter - 1, diameter - 1], angleS, angleE, fill=bar_background_color, width=bar_width) 


            # draw bar decoration
            if bar_decoration == "Ellipse":
                self.DrawRadialDecoration(draw = draw, angle = angle_end, radius = radius, width = bar_width, color = bar_background_color)
                self.DrawRadialDecoration(draw = draw, angle = angle_start, radius = radius, width = bar_width, color = bar_color)
                self.DrawRadialDecoration(draw = draw, angle = angle_start - pct * ecart, radius = radius, width = bar_width, color = bar_color)

            #      
            # solid bar case
            if angle_sep == 0:
                if angle_end < angle_start:
                    angleE = angle_start
                    angleS = angle_start - pct * ecart
                else:
                    angleS = angle_start - pct * ecart
                    angleE = angle_start
                draw.arc([0, 0, diameter - 1, diameter - 1], angleS, angleE,
                         fill=bar_color, width=bar_width)
            # discontinued bar case
            else:
                angleS = angle_start - pct * ecart
                angle_complet = ecart / angle_steps
                etapes = int((angle_start - angleS) / angle_complet)
                for i in range(etapes):
                    draw.arc([0, 0, diameter - 1, diameter - 1],
                             angle_start - (i + 1) * angle_complet + angle_sep,
                             angle_start - i * angle_complet,
                             fill=bar_color,
                             width=bar_width)

                draw.arc([0, 0, diameter - 1, diameter - 1],
                         angleS,
                         angle_start - etapes * angle_complet,
                         fill=bar_color,
                         width=bar_width)

        # Draw text
        if with_text:
            if text is None:
                text = f"{int(pct * 100 + .5)}%"
            ttfont = self.open_font(font, font_size)
            left, top, right, bottom = ttfont.getbbox(text)
            w, h = right - left, bottom - top
            draw.text((radius - w / 2 + text_offset[0], radius - top - h / 2 + text_offset[1]), text,
                      font=ttfont, fill=font_color)

        if custom_bbox[0] != 0 or custom_bbox[1] != 0 or custom_bbox[2] != 0 or custom_bbox[3] != 0:
            bar_image = bar_image.crop(box=custom_bbox)

        self.DisplayPILImage(bar_image, xc - radius + custom_bbox[0], yc - radius + custom_bbox[1])
       # self.DisplayPILImage(bar_image, xc - radius, yc - radius)

    # Load image from the filesystem, or get from the cache if it has already been loaded previously
    def open_image(self, bitmap_path: str) -> Image.Image:
        if bitmap_path not in self.image_cache:
            logger.debug("Bitmap " + bitmap_path + " is now loaded in the cache")
            self.image_cache[bitmap_path] = Image.open(bitmap_path)
        return copy.copy(self.image_cache[bitmap_path])

    def open_font(self, name: str, size: int) -> ImageFont.FreeTypeFont:
        if (name, size) not in self.font_cache:
            self.font_cache[(name, size)] = ImageFont.truetype(name, size)
        return self.font_cache[(name, size)]
