import queue
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image

from library.lcd.lcd_comm_rev_a import Command, LcdCommRevA, Orientation
from library.lcd.serialize import image_to_RGB565

from .serial_mock import new_testing_serial
from .sample_image import generate_sample_image


class MockedLcdCommRevA(LcdCommRevA):
    def openSerial(self, *args, **kwargs):
        self.lcd_serial = new_testing_serial()

    def expect_golden(self, tc: unittest.TestCase, fn: str):
        self.lcd_serial.expect_golden(tc, fn)

sample_img_portrait = generate_sample_image(320, 480)
sample_img_landscape = generate_sample_image(480, 320)

class TestLcdCommRevA(unittest.TestCase):
    def test_set_brightness(self):
        lcd = MockedLcdCommRevA()
        lcd.SetBrightness()

        lcd.expect_golden(self, "rev_a_set_brightness")

    # display_pil_image_<orientation> : display a full-screen image

    def test_display_pil_image_portrait(self):
        lcd = MockedLcdCommRevA()
        lcd.SetOrientation(orientation=Orientation.PORTRAIT)
        lcd.DisplayPILImage(sample_img_portrait)

        lcd.expect_golden(self, "rev_a_display_pil_image_portrait")

    def test_display_pil_image_landscape(self):
        lcd = MockedLcdCommRevA()
        lcd.SetOrientation(orientation=Orientation.LANDSCAPE)
        lcd.DisplayPILImage(sample_img_landscape)

        lcd.expect_golden(self, "rev_a_display_pil_image_landscape")

    def test_display_pil_image_reverse_portrait(self):
        lcd = MockedLcdCommRevA()
        lcd.SetOrientation(orientation=Orientation.REVERSE_PORTRAIT)
        lcd.DisplayPILImage(sample_img_portrait)

        lcd.expect_golden(self, "rev_a_display_pil_image_reverse_portrait")

    def test_display_pil_image_reverse_landscape(self):
        lcd = MockedLcdCommRevA()
        lcd.SetOrientation(orientation=Orientation.REVERSE_LANDSCAPE)
        lcd.DisplayPILImage(sample_img_landscape)

        lcd.expect_golden(self, "rev_a_display_pil_image_reverse_landscape")

    # display_pil_image_patch_<orientation> : display a less-than-full-screen image at a given location

    def test_display_pil_image_patch_portrait(self):
        lcd = MockedLcdCommRevA()
        lcd.SetOrientation(orientation=Orientation.PORTRAIT)
        lcd.DisplayPILImage(sample_img_portrait, x=10, y=20, image_width=100, image_height=200)

        lcd.expect_golden(self, "rev_a_display_pil_image_patch_portrait")

    def test_display_pil_image_patch_landscape(self):
        lcd = MockedLcdCommRevA()
        lcd.SetOrientation(orientation=Orientation.LANDSCAPE)
        lcd.DisplayPILImage(sample_img_landscape, x=10, y=20, image_width=100, image_height=200)

        lcd.expect_golden(self, "rev_a_display_pil_image_patch_landscape")

    def test_display_pil_image_patch_reverse_portrait(self):
        lcd = MockedLcdCommRevA()
        lcd.SetOrientation(orientation=Orientation.REVERSE_PORTRAIT)
        lcd.DisplayPILImage(sample_img_portrait, x=10, y=20, image_width=100, image_height=200)

        lcd.expect_golden(self, "rev_a_display_pil_image_patch_reverse_portrait")

    def test_display_pil_image_patch_reverse_landscape(self):
        lcd = MockedLcdCommRevA()
        lcd.SetOrientation(orientation=Orientation.REVERSE_LANDSCAPE)
        lcd.DisplayPILImage(sample_img_landscape, x=10, y=20, image_width=100, image_height=200)

        lcd.expect_golden(self, "rev_a_display_pil_image_patch_reverse_landscape")

    def test_display_pil_image_is_one_queue_task(self):
        updates = queue.Queue()
        lcd = MockedLcdCommRevA(update_queue=updates)
        image = Image.new("RGB", (4, 4), (255, 0, 0))

        lcd.DisplayPILImage(image, x=3, y=5)

        self.assertEqual(updates.qsize(), 1)
        write_frame, args = updates.get_nowait()
        self.assertIs(write_frame.__self__, lcd)
        self.assertIs(write_frame.__func__, LcdCommRevA._write_bitmap_frame)

        write_frame(*args)
        writes = [call.args[0] for call in lcd.lcd_serial.mock_calls if call[0] == "write"]
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[0][-1], Command.DISPLAY_BITMAP)
        self.assertEqual(writes[1], image_to_RGB565(image, "little"))

    def test_display_pil_image_clips_negative_coordinates(self):
        image = Image.new("RGB", (4, 4))
        image.putdata([
            (x * 50, y * 50, (x + y) * 25)
            for y in range(4)
            for x in range(4)
        ])
        lcd = MockedLcdCommRevA()

        lcd.DisplayPILImage(image, x=-2, y=-1)

        writes = [call.args[0] for call in lcd.lcd_serial.mock_calls if call[0] == "write"]
        self.assertEqual(writes[0], bytes.fromhex("0000000402c5"))
        self.assertEqual(writes[1], image_to_RGB565(image.crop((2, 1, 4, 4)), "little"))

    def test_display_pil_image_ignores_fully_outside_rectangle(self):
        lcd = MockedLcdCommRevA()

        lcd.DisplayPILImage(Image.new("RGB", (4, 4)), x=-5, y=0)

        writes = [call for call in lcd.lcd_serial.mock_calls if call[0] == "write"]
        self.assertEqual(writes, [])

    def test_direct_write_cannot_split_bitmap_frame(self):
        class BlockingSerial:
            def __init__(self):
                self.writes = []
                self.frame_started = threading.Event()
                self.release_frame = threading.Event()

            def write(self, data):
                self.writes.append(data)
                if len(data) == 6 and data[-1] == Command.DISPLAY_BITMAP:
                    self.frame_started.set()
                    if not self.release_frame.wait(timeout=2):
                        raise TimeoutError("test did not release bitmap write")

            def flush(self):
                pass

            def close(self):
                pass

        updates = queue.Queue()
        lcd = MockedLcdCommRevA(update_queue=updates)
        blocking_serial = BlockingSerial()
        lcd.lcd_serial = blocking_serial
        lcd.DisplayPILImage(Image.new("RGB", (2, 2), (255, 0, 0)))
        write_frame, args = updates.get_nowait()

        frame_thread = threading.Thread(target=write_frame, args=args)
        frame_thread.start()
        self.assertTrue(blocking_serial.frame_started.wait(timeout=1))

        orientation_thread = threading.Thread(
            target=lcd.SetOrientation,
            args=(Orientation.LANDSCAPE,),
        )
        orientation_thread.start()
        time.sleep(0.05)
        self.assertTrue(orientation_thread.is_alive())
        self.assertEqual(len(blocking_serial.writes), 1)

        blocking_serial.release_frame.set()
        frame_thread.join(timeout=1)
        orientation_thread.join(timeout=1)
        self.assertFalse(frame_thread.is_alive())
        self.assertFalse(orientation_thread.is_alive())
        self.assertEqual([len(data) for data in blocking_serial.writes], [6, 8, 16])
        self.assertEqual(blocking_serial.writes[-1][5], Command.SET_ORIENTATION)

    def test_failed_bitmap_header_is_retried_then_aborts_frame(self):
        attempts = []

        class FailingSerial:
            def write(self, data):
                attempts.append(data)
                raise OSError("disconnected")

            def flush(self):
                pass

            def close(self):
                pass

        lcd = MockedLcdCommRevA()
        lcd.lcd_serial = FailingSerial()

        def reconnect(*args, **kwargs):
            lcd.lcd_serial = FailingSerial()
            return True

        lcd.openSerial = reconnect
        header = bytearray.fromhex("0000000402c5")
        with patch("library.lcd.lcd_comm.time.sleep", return_value=None):
            with self.assertRaises(OSError):
                lcd._write_bitmap_frame(header, (b"pixel data must not be sent",))

        self.assertEqual(attempts, [bytes(header), bytes(header)])
