# SPDX-License-Identifier: GPL-3.0-or-later
import queue
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageFont
import serial

from library.lcd.partial_update import RegionFrameBuffer
from library.lcd.lcd_comm_rev_a import Command, Orientation
from library.lcd.serialize import image_to_RGB565
from .test_lcd_comm_rev_a import MockedLcdCommRevA


def writes(lcd):
    return [call.args[0] for call in lcd.lcd_serial.mock_calls if call[0] == 'write']


class PartialUpdateTests(unittest.TestCase):
    def lcd(self, updates=None):
        lcd = MockedLcdCommRevA(update_queue=updates)
        lcd.partial_updates = True
        return lcd

    def test_identical_patch_sends_no_bytes(self):
        lcd = self.lcd()
        image = Image.new('RGB', (10, 10), 'red')
        lcd.DisplayPILImage(image, 4, 5)
        first = len(writes(lcd))
        lcd.DisplayPILImage(image, 4, 5)
        self.assertEqual(len(writes(lcd)), first)

    def test_single_changed_pixel_uses_eight_bytes(self):
        lcd = self.lcd()
        image = Image.new('RGB', (100, 100), 'red')
        lcd.DisplayPILImage(image)
        lcd.lcd_serial.reset_mock()
        image.putpixel((35, 74), (0, 255, 0))
        lcd.DisplayPILImage(image)
        packets = writes(lcd)
        self.assertEqual(sum(map(len, packets)), 8)
        self.assertEqual(packets[0], lcd._build_command(Command.DISPLAY_BITMAP, 35, 74, 35, 74))
        self.assertEqual(packets[1], image_to_RGB565(Image.new('RGB', (1, 1), 'lime'), 'little'))

    def test_overlapping_widget_is_restored(self):
        lcd = self.lcd()
        red = Image.new('RGB', (10, 10), 'red')
        lcd.DisplayPILImage(red)
        lcd.DisplayPILImage(Image.new('RGB', (2, 2), 'blue'), 3, 4)
        lcd.lcd_serial.reset_mock()
        lcd.DisplayPILImage(red)
        self.assertEqual(writes(lcd)[0], lcd._build_command(Command.DISPLAY_BITMAP, 3, 4, 4, 5))
        self.assertIsNone(ImageChops.difference(lcd._partial_buffer.image.crop((0, 0, 10, 10)), red).getbbox())

    def test_queue_uses_a_snapshot_and_one_transaction(self):
        updates = queue.Queue()
        lcd = self.lcd(updates)
        image = Image.new('RGB', (2, 2), 'red')
        lcd.DisplayPILImage(image)
        image.paste('blue', (0, 0, 2, 2))
        self.assertEqual(updates.qsize(), 1)
        action, args = updates.get_nowait()
        action(*args)
        self.assertEqual(writes(lcd)[1], image_to_RGB565(Image.new('RGB', (2, 2), 'red'), 'little'))

    def test_serial_failure_forces_retry_of_identical_image(self):
        lcd = self.lcd()
        image = Image.new('RGB', (4, 4), 'red')
        lcd.DisplayPILImage(image)
        changed = Image.new('RGB', (4, 4), 'blue')
        with patch.object(lcd, '_write_bitmap_frame', side_effect=serial.SerialException('disconnected')):
            with self.assertRaises(serial.SerialException):
                lcd.DisplayPILImage(changed)
        self.assertEqual(lcd._partial_buffer.valid.getextrema(), (0, 0))
        lcd.lcd_serial.reset_mock()
        lcd.DisplayPILImage(image)
        self.assertEqual(sum(map(len, writes(lcd))), 6+4*4*2)

    def test_reconnect_does_not_commit_an_optimistic_shadow(self):
        lcd = self.lcd()
        image = Image.new('RGB', (4, 4), 'red')
        original = lcd._write_bitmap_frame
        def reconnect(*args):
            original(*args)
            lcd._serial_generation += 1
        with patch.object(lcd, '_write_bitmap_frame', side_effect=reconnect):
            lcd.DisplayPILImage(image)
        self.assertEqual(lcd._partial_buffer.valid.getextrema(), (0, 0))
        lcd.lcd_serial.reset_mock()
        lcd.DisplayPILImage(image)
        self.assertTrue(writes(lcd))

    def test_unknown_area_is_not_skipped_even_when_black(self):
        buffer = RegionFrameBuffer((20, 20))
        black = Image.new('RGB', (3, 3))
        self.assertEqual(buffer.regions(black, 5, 5), [(0, 0, 3, 3)])
        buffer.commit(black, 5, 5)
        self.assertEqual(buffer.regions(black, 5, 5), [])
        self.assertEqual(buffer.regions(Image.new('RGB', (4, 4)), 5, 5), [(0, 0, 4, 4)])

    def test_clear_restores_each_orientation(self):
        for orientation in Orientation:
            with self.subTest(orientation=orientation):
                lcd = self.lcd()
                lcd.SetOrientation(orientation)
                lcd.lcd_serial.reset_mock()
                lcd.Clear()
                self.assertEqual(lcd.orientation, orientation)
                self.assertEqual([packet[5] for packet in writes(lcd)], [Command.SET_ORIENTATION, Command.CLEAR, Command.SET_ORIENTATION])
                self.assertEqual(writes(lcd)[-1][6], orientation+100)

    def test_clear_is_one_ordered_queue_action(self):
        updates = queue.Queue()
        lcd = self.lcd(updates)
        lcd.SetOrientation(Orientation.LANDSCAPE)
        lcd.lcd_serial.reset_mock()
        lcd.Clear()
        self.assertEqual(updates.qsize(), 1)
        self.assertEqual(writes(lcd), [])
        action, args = updates.get_nowait()
        action(*args)
        self.assertEqual(lcd.orientation, Orientation.LANDSCAPE)

    def test_black_command_invalidates_pixel_cache(self):
        lcd = self.lcd()
        image = Image.new('RGB', (4, 4), 'red')
        lcd.DisplayPILImage(image)
        lcd.ToBlack()
        lcd.lcd_serial.reset_mock()
        lcd.DisplayPILImage(image)
        self.assertEqual(sum(map(len, writes(lcd))), 38)

    def test_startup_clear_keeps_a_later_orientation_change(self):
        updates = queue.Queue()
        lcd = self.lcd(updates)
        lcd.Clear()
        lcd.SetOrientation(Orientation.LANDSCAPE)
        action, args = updates.get_nowait()
        action(*args)
        self.assertEqual(lcd.orientation, Orientation.LANDSCAPE)


class TextExtentTests(unittest.TestCase):
    def painter(self):
        lcd = MockedLcdCommRevA(display_width=120, display_height=70)
        lcd.open_font = lambda *_: ImageFont.load_default()
        canvas = Image.new('RGB', (120, 70), 'white')
        lcd.DisplayPILImage = lambda image, x=0, y=0, *args: canvas.paste(image, (x, y))
        return lcd, canvas

    def test_shorter_value_erases_previous_glyphs(self):
        for anchor, x in [('lt', 10), ('mt', 60), ('rt', 110)]:
            with self.subTest(anchor=anchor):
                lcd, canvas = self.painter()
                lcd.DisplayText('88888', x=x, y=20, anchor=anchor)
                lcd.DisplayText('1', x=x, y=20, anchor=anchor)
                reference, expected = self.painter()
                reference.DisplayText('1', x=x, y=20, anchor=anchor)
                self.assertIsNone(ImageChops.difference(canvas, expected).getbbox())

    def test_different_text_fields_do_not_erase_each_other(self):
        lcd, canvas = self.painter()
        lcd.DisplayText('CPU', x=5, y=5, anchor='lt')
        label = canvas.crop((0, 0, 40, 15))
        lcd.DisplayText('100%', x=5, y=30, anchor='lt')
        lcd.DisplayText('1%', x=5, y=30, anchor='lt')
        self.assertIsNone(ImageChops.difference(label, canvas.crop((0, 0, 40, 15))).getbbox())

    def test_offscreen_text_is_ignored(self):
        lcd, canvas = self.painter()
        lcd.DisplayText('hidden', x=-100, y=-100, anchor='lt')
        self.assertIsNone(ImageChops.difference(canvas, Image.new('RGB', canvas.size, 'white')).getbbox())
