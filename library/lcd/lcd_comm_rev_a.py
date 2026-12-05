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

import time
from enum import Enum
from typing import Optional

from serial.tools.list_ports import comports

from library.lcd.lcd_comm import *
from library.lcd.serialize import image_to_RGB565, chunked
from library.log import logger
from library.lcd.partial_update import RegionFrameBuffer


class Command(IntEnum):
    RESET = 101  # Resets the display
    CLEAR = 102  # Clears the display to a white screen
    TO_BLACK = 103  # Makes the screen go black. NOT TESTED
    SCREEN_OFF = 108  # Turns the screen off
    SCREEN_ON = 109  # Turns the screen on
    SET_BRIGHTNESS = 110  # Sets the screen brightness
    SET_ORIENTATION = 121  # Sets the screen orientation
    DISPLAY_BITMAP = 197  # Displays an image on the screen

    # Commands below are only supported by next generation Turing Smart screens
    LCD_28 = 40  # ?
    LCD_29 = 41  # ?
    HELLO = 69  # Asks the screen for its model: 3.5", 5" or 7"
    SET_MIRROR = 122  # Mirrors the rendering on the screen
    DISPLAY_PIXELS = 195  # Displays a list of pixels than can be non-contiguous in one command, useful for line charts


class SubRevision(Enum):
    TURING_3_5 = 0  # Official Turing 3.5 do not answer to HELLO command
    USBMONITOR_3_5 = bytearray([0x01, 0x01, 0x01, 0x01, 0x01, 0x01])
    USBMONITOR_5 = bytearray([0x02, 0x02, 0x02, 0x02, 0x02, 0x02])
    USBMONITOR_7 = bytearray([0x03, 0x03, 0x03, 0x03, 0x03, 0x03])

# This class is for Turing Smart Screen (rev. A) 3.5" and UsbMonitor screens (all sizes)
class LcdCommRevA(LcdComm):
    def __init__(self, com_port: str = "AUTO", display_width: int = 320, display_height: int = 480,
                 update_queue: Optional[queue.Queue] = None):
        logger.debug("HW revision: A")
        LcdComm.__init__(self, com_port, display_width, display_height, update_queue)
        self.partial_updates = False  # Opt-in for direct library users; application enables it.
        self.partial_band_height = 20
        self._partial_buffer = None
        self._partial_key = None
        self.openSerial()

    def __del__(self):
        self.closeSerial()

    @staticmethod
    def auto_detect_com_port() -> Optional[str]:
        com_ports = comports()

        for com_port in com_ports:
            if com_port.serial_number == "USB35INCHIPSV2":
                return com_port.device
            if com_port.vid == 0x1a86 and com_port.pid == 0x5722:
                return com_port.device

        return None

    @staticmethod
    def _build_command(cmd: Command, x: int, y: int, ex: int, ey: int) -> bytearray:
        byteBuffer = bytearray(6)
        byteBuffer[0] = (x >> 2)
        byteBuffer[1] = (((x & 3) << 6) + (y >> 4))
        byteBuffer[2] = (((y & 15) << 4) + (ex >> 6))
        byteBuffer[3] = (((ex & 63) << 2) + (ey >> 8))
        byteBuffer[4] = (ey & 255)
        byteBuffer[5] = cmd
        return byteBuffer

    def SendCommand(self, cmd: Command, x: int, y: int, ex: int, ey: int, bypass_queue: bool = False):
        byteBuffer = self._build_command(cmd, x, y, ex, ey)

        writer = self._write_state_command if cmd in (Command.CLEAR, Command.RESET, Command.TO_BLACK) else self.WriteData
        # If no queue for async requests, or if asked explicitly to do the request sequentially: do request now
        if not self.update_queue or bypass_queue:
            writer(byteBuffer)
        else:
            # Lock queue mutex then queue the request
            with self.update_queue_mutex:
                self.update_queue.put((writer, [byteBuffer]))

    def _write_bitmap_frame(self, command: bytearray, chunks):
        """Write one complete bitmap without allowing direct serial writes in-between."""
        with self.serial_mutex:
            self.WriteData(command)
            for chunk in chunks:
                self.WriteLine(chunk)

    def _write_partial_image(self, image, x, y, orientation):
        # Compare on the consumer, against successfully painted pixels, never
        # against optimistic queued snapshots. This also handles overlapping widgets.
        with self.serial_mutex:
            if orientation != self.orientation:
                self._partial_buffer = None
                return
            key = (self.get_width(), self.get_height(), self.orientation, self._serial_generation)
            if self._partial_buffer is None or self._partial_key != key:
                self._partial_buffer = RegionFrameBuffer(key[:2], self.partial_band_height)
                self._partial_key = key
            buffer = self._partial_buffer
            generation = self._serial_generation
            try:
                for left, top, right, bottom in buffer.regions(image, x, y):
                    patch = image.crop((left, top, right, bottom))
                    command = self._build_command(Command.DISPLAY_BITMAP, x+left, y+top, x+right-1, y+bottom-1)
                    chunks = tuple(chunked(image_to_RGB565(patch, "little"), self.get_width()*8))
                    self._write_bitmap_frame(command, chunks)
            except Exception:
                buffer.invalidate()
                raise
            if self._serial_generation == generation:
                buffer.commit(image, x, y)
            else:
                buffer.invalidate()  # Reconnect during transmission: panel state is unknown.

    def _write_state_command(self, byte_buffer):
        with self.serial_mutex:
            self._partial_buffer = None
            self.text_bbox_cache.clear()
            self.WriteData(byte_buffer)

    def _hello(self):
        hello = bytearray([Command.HELLO, Command.HELLO, Command.HELLO, Command.HELLO, Command.HELLO, Command.HELLO])

        # This command reads LCD answer on serial link, so it bypasses the queue
        self.WriteData(hello)
        response = self.serial_read(6)
        self.serial_flush_input()

        if response == SubRevision.USBMONITOR_3_5.value:
            self.sub_revision = SubRevision.USBMONITOR_3_5
            self.display_width = 320
            self.display_height = 480
        elif response == SubRevision.USBMONITOR_5.value:
            self.sub_revision = SubRevision.USBMONITOR_5
            self.display_width = 480
            self.display_height = 800
        elif response == SubRevision.USBMONITOR_7.value:
            self.sub_revision = SubRevision.USBMONITOR_7
            self.display_width = 600
            self.display_height = 1024
        else:
            self.sub_revision = SubRevision.TURING_3_5
            self.display_width = 320
            self.display_height = 480

        logger.debug("HW sub-revision: %s" % (str(self.sub_revision)))

    def InitializeComm(self):
        self._hello()

    def Reset(self):
        logger.info("Display reset (COM port may change)...")
        # Reset command bypasses queue because it is run when queue threads are not yet started
        self.SendCommand(Command.RESET, 0, 0, 0, 0, bypass_queue=True)
        self.closeSerial()
        # Wait for display reset then reconnect
        time.sleep(5)
        self.openSerial()

    def Clear(self):
        if self.update_queue is None:
            self._clear_screen()
        else:
            with self.update_queue_mutex:
                self.update_queue.put((self._clear_screen, []))

    def _clear_screen(self):
        # REV A requires portrait for Clear; restore the actual previous orientation.
        # One queue transaction prevents images appearing between these commands.
        with self.serial_mutex:
            previous = self.orientation
            self._set_orientation_locked(Orientation.PORTRAIT)
            self.WriteData(self._build_command(Command.CLEAR, 0, 0, 0, 0))
            self._set_orientation_locked(previous)

    def ScreenOff(self, bypass_queue: bool = False):
        self.SendCommand(Command.SCREEN_OFF, 0, 0, 0, 0, bypass_queue=bypass_queue)

    def ScreenOn(self, bypass_queue: bool = False):
        self.SendCommand(Command.SCREEN_ON, 0, 0, 0, 0, bypass_queue=bypass_queue)

    def ToBlack(self, bypass_queue: bool = False):
        self.SendCommand(Command.TO_BLACK, 0, 0, 0, 0, bypass_queue=bypass_queue)

    def SetBrightness(self, level: int = 25, bypass_queue: bool = False):
        assert 0 <= level <= 100, 'Brightness level must be [0-100]'

        # Display scales from 0 to 255, with 0 being the brightest and 255 being the darkest.
        # Convert our brightness % to an absolute value.
        level_absolute = int(255 - ((level / 100) * 255))

        # Level : 0 (brightest) - 255 (darkest)
        self.SendCommand(Command.SET_BRIGHTNESS, level_absolute, 0, 0, 0, bypass_queue=bypass_queue)

    def SetOrientation(self, orientation: Orientation = Orientation.PORTRAIT):
        with self.update_queue_mutex:
            with self.serial_mutex:
                self._set_orientation_locked(orientation)

    def _set_orientation_locked(self, orientation):
        self.orientation = orientation
        self._partial_buffer = None
        self.text_bbox_cache.clear()
        width = self.get_width()
        height = self.get_height()
        x = 0
        y = 0
        ex = 0
        ey = 0
        byteBuffer = bytearray(16)
        byteBuffer[0] = (x >> 2)
        byteBuffer[1] = (((x & 3) << 6) + (y >> 4))
        byteBuffer[2] = (((y & 15) << 4) + (ex >> 6))
        byteBuffer[3] = (((ex & 63) << 2) + (ey >> 8))
        byteBuffer[4] = (ey & 255)
        byteBuffer[5] = Command.SET_ORIENTATION
        byteBuffer[6] = (orientation + 100)
        byteBuffer[7] = (width >> 8)
        byteBuffer[8] = (width & 255)
        byteBuffer[9] = (height >> 8)
        byteBuffer[10] = (height & 255)
        self.serial_write(bytes(byteBuffer))

    def DisplayPILImage(
            self,
            image: Image.Image,
            x: int = 0, y: int = 0,
            image_width: int = 0,
            image_height: int = 0
    ):
        width, height = self.get_width(), self.get_height()

        # If the image height/width isn't provided, use the native image size
        if not image_height:
            image_height = image.size[1]
        if not image_width:
            image_width = image.size[0]

        # Intersect the requested destination rectangle with the display before
        # cropping.  This handles every edge, including negative x/y, without
        # producing an invalid PIL crop or shifting the visible source pixels.
        if image_width <= 0 or image_height <= 0:
            logger.debug(f"Ignoring out-of-bounds image at ({x},{y}) {image_width}x{image_height}")
            return

        dest_left = max(0, x)
        dest_top = max(0, y)
        dest_right = min(width, x + image_width)
        dest_bottom = min(height, y + image_height)
        if dest_left >= dest_right or dest_top >= dest_bottom:
            logger.debug(f"Ignoring out-of-bounds image at ({x},{y}) {image_width}x{image_height}")
            return

        source_left = dest_left - x
        source_top = dest_top - y
        visible_width = dest_right - dest_left
        visible_height = dest_bottom - dest_top
        source_right = source_left + visible_width
        source_bottom = source_top + visible_height

        if (source_left, source_top, source_right, source_bottom) != (0, 0, image.size[0], image.size[1]):
            image = image.crop((source_left, source_top, source_right, source_bottom))

        x = dest_left
        y = dest_top
        image_width = visible_width
        image_height = visible_height

        (x0, y0) = (x, y)
        (x1, y1) = (x + image_width - 1, y + image_height - 1)

        if self.partial_updates:
            image = image.convert("RGB").copy()  # Caller may reuse/mutate its PIL image.
            args = [image, x, y, self.orientation]
            if self.update_queue is None:
                self._write_partial_image(*args)
            else:
                with self.update_queue_mutex:
                    self.update_queue.put((self._write_partial_image, args))
            return

        rgb565le = image_to_RGB565(image, "little")
        command = self._build_command(Command.DISPLAY_BITMAP, x0, y0, x1, y1)
        # Materialize the chunks before enqueueing so the whole frame is one
        # indivisible queue task (header + all pixel data).
        chunks = tuple(chunked(rgb565le, width * 8))

        if not self.update_queue:
            self._write_bitmap_frame(command, chunks)
        else:
            with self.update_queue_mutex:
                self.update_queue.put((self._write_bitmap_frame, [command, chunks]))
