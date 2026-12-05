#!/usr/bin/env python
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
# Copyright (C) 2022 Russ Nelson (RussNelson)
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

# This file is the system monitor main program to display HW sensors on your screen using themes (see README)

from library.pythoncheck import check_python_version
check_python_version()

import os
import sys

try:
    import atexit
    import locale
    import platform
    import signal
    import subprocess
    import time
    from pathlib import Path
    from PIL import Image

    from library.log import logger

    if platform.system() == 'Windows':
        import win32api
        import win32con
        import win32gui
        import win32event
        import winerror

        # Single-instance application guard to prevent duplicate tray icons / COM port conflicts
        _instance_mutex = win32event.CreateMutex(None, False, "Global\\TuringSmartScreen_SingleInstance_Mutex")
        if win32api.GetLastError() in (winerror.ERROR_ALREADY_EXISTS, 5):  # 5 = ACCESS_DENIED (otra instancia con mas privilegios)
            logger.warning("Another instance of Turing Smart Screen is already running. Exiting cleanly.")
            sys.exit(0)
    import library.scheduler as scheduler
    from library.display import display
    import library.rtss_osd as rtss
    import library.config as config
    import traceback
    import threading

    def _global_exception_handler(exctype, value, tb):
        logger.critical("UNCAUGHT EXCEPTION:\n" + "".join(traceback.format_exception(exctype, value, tb)))

    sys.excepthook = _global_exception_handler
    if hasattr(threading, 'excepthook'):
        threading.excepthook = lambda args: logger.critical(f"UNCAUGHT THREAD EXCEPTION in {args.thread.name}:\n" + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))

except Exception as e:
    print("""Import error: %s
Please follow start guide to install required packages: https://github.com/mathoudebine/turing-smart-screen-python/wiki/System-monitor-:-how-to-start
Or the troubleshooting page: https://github.com/mathoudebine/turing-smart-screen-python/wiki/Troubleshooting#all-os-tkinter-dependency-not-installed""" % str(
        e))
    try:
        sys.exit(1)
    except Exception:
        os._exit(1)

try:
    import pystray
except Exception:
    # If pystray cannot be loaded do not stop the program, just ignore it. The tray icon will not be displayed.
    pass

MAIN_DIRECTORY = Path(__file__).resolve().parent

if __name__ == "__main__":
    if sys.platform == "win32":
        import ctypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        # OJO: nombre DISTINTO al _instance_mutex de arriba a proposito.
        # CreateMutex con el mismo nombre en el MISMO proceso devuelve
        # ERROR_ALREADY_EXISTS (por eso unificarlos mataba cada arranque).
        _main_mutex = kernel32.CreateMutexW(None, False, "Global\\TuringMain_SingleInstance_Mutex")
        if ctypes.get_last_error() in (183, 5):  # ERROR_ALREADY_EXISTS or ACCESS_DENIED
            logger.warning("Another instance of Turing main.py is already running. Exiting.")
            sys.exit(0)

    # Apply system locale to this program
    locale.setlocale(locale.LC_ALL, '')

    logger.debug("Using Python %s" % sys.version)


    def wait_for_empty_queue(timeout: float = 1.5):
        logger.info("Waiting for LCD work to finish (%.1fs max)..." % timeout)
        deadline = time.monotonic() + timeout
        while not scheduler.is_queue_empty():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.05, remaining))
        return True

    _clean_stop_lock = threading.Lock()

    def _stop_display_workers(timeout: float = 2.5) -> bool:
        """Stop existing display workers without creating/importing new instances."""
        workers = []
        stopped = True
        for module_name, class_name in (
                ('library.screen_sleep', 'ScreenSleepManager'),
                ('library.rgb_dynamic', 'DynamicRgbManager')):
            module = sys.modules.get(module_name)
            manager_type = getattr(module, class_name, None)
            manager = getattr(manager_type, '_instance', None)
            if manager is not None:
                try:
                    stop = getattr(manager, 'stop', None)
                    if callable(stop):
                        stop(wait=False)
                    else:
                        manager._running = False
                except Exception as e:
                    stopped = False
                    logger.warning(f"Could not stop {class_name}: {e}")
                worker = getattr(manager, '_thread', None)
                if worker is not None:
                    workers.append(worker)
        deadline = time.monotonic() + timeout
        for worker in workers:
            if worker is not threading.current_thread():
                worker.join(max(0.0, deadline - time.monotonic()))
        return stopped and all(not worker.is_alive() for worker in workers)

    def clean_stop(tray_icon=None):
        # Windows may deliver several shutdown events at once.
        if not _clean_stop_lock.acquire(blocking=False):
            return
        scheduler.stop_queue()
        workers_stopped = _stop_display_workers()
        scheduler.discard_pending_queue()
        serial_idle = wait_for_empty_queue(3.0)
        if workers_stopped and serial_idle:
            try:
                display.turn_off(bypass_queue=True)
                time.sleep(0.08)
            except Exception as e:
                logger.debug(f"clean_stop display turn-off exception: {e}")
            finally:
                try:
                    display.lcd.closeSerial()
                except Exception as e:
                    logger.debug(f"clean_stop serial close exception: {e}")
                scheduler.discard_pending_queue()
        else:
            # Exiting releases the port. Closing it while a write is still
            # running would race that write and could trigger a reconnect.
            logger.warning("LCD worker did not stop in time; exiting without racing an active write")

        # Remove tray icon just before exit
        if tray_icon:
            try:
                tray_icon.visible = False
            except Exception:
                pass

        # Force exit
        try:
            sys.exit(0)
        except BaseException:
            os._exit(0)

    def on_signal_caught(signum, frame=None):
        logger.info("Caught signal %d, exiting" % signum)
        clean_stop()

    def on_configure_tray(tray_icon, item):
        logger.info("Configure from tray icon")

        try:
            # Load Python file with local python interpreter (useful for venvs)
            candidates = sorted(MAIN_DIRECTORY.glob("configure.py"))
            if candidates:
                subprocess.Popen([sys.executable, str(candidates[0])])
            else:
                # Load binary (for releases) or Python file with system interpreter
                fallbacks = sorted(MAIN_DIRECTORY.glob("configure*"))
                if not fallbacks:
                    logger.error("Configure entry not found (configure.py missing)")
                    return
                if platform.system() == "Windows":
                    subprocess.Popen([str(fallbacks[0])], shell=False)
                else:
                    subprocess.Popen([str(fallbacks[0])])
        except Exception as cfg_err:
            logger.error(f"Could not open configurator: {cfg_err}")
            return

        clean_stop(tray_icon)

    def on_exit_tray(tray_icon, item):
        logger.info("Exit from tray icon")
        clean_stop(tray_icon)


    def on_clean_exit(*args):
        logger.info("Program will now exit")
        clean_stop()


    if platform.system() == "Windows":
        def on_win32_ctrl_event(event):
            """Handle Windows console control events (like Ctrl-C, shutdown, logoff)."""
            ctrl_events = (
                win32con.CTRL_C_EVENT,
                win32con.CTRL_BREAK_EVENT,
                win32con.CTRL_CLOSE_EVENT,
                getattr(win32con, "CTRL_LOGOFF_EVENT", 5),
                getattr(win32con, "CTRL_SHUTDOWN_EVENT", 6),
            )
            if event in ctrl_events:
                logger.info(f"Caught Windows control event {event}, turning off display and exiting")
                clean_stop()
                return 1
            return 0


        def on_win32_wm_event(hWnd, msg, wParam, lParam):
            """Handle Windows window message events (like ENDSESSION, CLOSE, DESTROY, POWERBROADCAST)."""
            logger.debug("Caught Windows window message event %s (wParam=%s)" % (msg, wParam))
            if msg == win32con.WM_POWERBROADCAST:
                # WM_POWERBROADCAST is used to detect computer going to/resuming from sleep
                if wParam == win32con.PBT_APMSUSPEND:
                    logger.info("Computer is going to sleep: turning off display and closing COM port")
                    try:
                        display.turn_off(bypass_queue=True)
                        time.sleep(0.08)
                    except Exception as e:
                        logger.warning(f"Error turning off display on suspend: {e}")
                    finally:
                        display.lcd.closeSerial()
                    return 1
                elif wParam in (win32con.PBT_APMRESUMEAUTOMATIC, getattr(win32con, "PBT_APMRESUMESUSPEND", 0x0007), getattr(win32con, "PBT_APMRESUMECRITICAL", 0x0006)):
                    logger.info("Computer is resuming from sleep: reconnecting display in background...")
                    def _resume_display():
                        time.sleep(2.5)
                        with config.theme_lock:
                            if display.lcd.openSerial(max_retries=10, retry_interval=1.0):
                                display.turn_on()
                                display.display_static_images()
                                display.display_static_text()
                                try:
                                    import library.stats as stats
                                    stats.refresh_all(forced_refresh=True)
                                except Exception as re:
                                    logger.warning(f"Error refreshing stats on resume: {re}")
                    threading.Thread(target=_resume_display, daemon=True).start()
                    return 1
            elif msg in (win32con.WM_QUERYENDSESSION, win32con.WM_ENDSESSION):
                logger.info(f"Windows shutdown/logoff requested (msg={msg}): turning off screen immediately...")
                clean_stop()
                return 1
            elif msg in (win32con.WM_CLOSE, win32con.WM_DESTROY, win32con.WM_QUIT):
                logger.info("Window close/destroy event, exiting")
                clean_stop()
                return 0
            return win32gui.DefWindowProc(hWnd, msg, wParam, lParam)

    # Create a tray icon for the program, with an Exit entry in menu
    try:
        tray_icon = pystray.Icon(
            name='Turing System Monitor',
            title='Turing System Monitor',
            icon=Image.open(MAIN_DIRECTORY / "res/icons/monitor-icon-17865/64.png"),
            menu=pystray.Menu(
                pystray.MenuItem(
                    text='Configure',
                    action=on_configure_tray),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    text='Exit',
                    action=on_exit_tray)
            )
        )

        # For platforms != macOS, display the tray icon now with non-blocking function
        if platform.system() != "Darwin":
            tray_icon.run_detached()
            logger.info("Tray icon has been displayed")
    except Exception:
        tray_icon = None
        logger.warning("Tray icon is not supported on your platform")

    # Set the different stopping event handlers, to send a complete frame to the LCD before exit
    atexit.register(on_clean_exit)
    signal.signal(signal.SIGINT, on_signal_caught)
    signal.signal(signal.SIGTERM, on_signal_caught)
    is_posix = os.name == 'posix'
    if is_posix:
        signal.signal(signal.SIGQUIT, on_signal_caught)
    if platform.system() == "Windows":
        win32api.SetConsoleCtrlHandler(on_win32_ctrl_event, True)

    # Initialize the display
    logger.info("Initialize display")
    # If the screen is unplugged at startup, InitializeComm() raises. Exiting
    # here made the watchdog relaunch main.py in a crash loop, so wait for the
    # display to show up instead (with backoff, and logging only now and then).
    _init_attempt = 0
    while True:
        try:
            display.initialize_display()
            if _init_attempt:
                logger.info(f"Display initialized after {_init_attempt + 1} attempts")
            break
        except Exception as init_err:
            _init_attempt += 1
            _wait = min(30, 2 * _init_attempt)
            if _init_attempt == 1 or _init_attempt % 10 == 0:
                logger.warning(f"Could not initialize display ({init_err}); "
                               f"retrying every {_wait}s (attempt {_init_attempt})")
            time.sleep(_wait)

    # Start serial queue handler
    scheduler.QueueHandler()

    # Create all static images
    display.display_static_images()

    # Create all static texts
    display.display_static_text()

    # Wait for static images/text to be displayed before starting monitoring (to avoid filling the queue while waiting)
    wait_for_empty_queue(3)

    # Start sensor scheduled reading. Stagger rapidly so all metrics appear instantly
    logger.info("Starting system monitoring")
    import library.stats as stats

    scheduler.CPUPercentage(); time.sleep(0.03)
    scheduler.CPUFrequency(); time.sleep(0.03)
    scheduler.CPULoad(); time.sleep(0.03)
    scheduler.CPUTemperature(); time.sleep(0.03)
    scheduler.CPUFanSpeed(); time.sleep(0.03)
    scheduler.CPUPower(); time.sleep(0.03)
    if stats.Gpu.is_available():
        scheduler.GpuStats(); time.sleep(0.03)
    scheduler.MemoryStats(); time.sleep(0.03)
    scheduler.DiskStats(); time.sleep(0.03)
    scheduler.NetStats(); time.sleep(0.03)
    scheduler.DateStats(); time.sleep(0.03)
    scheduler.SystemUptimeStats(); time.sleep(0.03)
    scheduler.CustomStats(); time.sleep(0.03)
    scheduler.WeatherStats(); time.sleep(0.03)
    scheduler.PingStats(); time.sleep(0.03)
    scheduler.ThemeCarousel()

    # Start dynamic reactive RGB LED controller
    try:
        from library.rgb_dynamic import DynamicRgbManager
        DynamicRgbManager.get_instance().start()
    except Exception as rgb_err:
        logger.debug(f"Could not start Dynamic RGB: {rgb_err}")

    # Start automatic screen sleep on inactivity
    try:
        from library.screen_sleep import ScreenSleepManager
        ScreenSleepManager.get_instance().start()
    except Exception as sleep_err:
        logger.debug(f"Could not start Screen Sleep Manager: {sleep_err}")

    # OS-specific tasks
    if tray_icon and platform.system() == "Darwin":  # macOS-specific
        from AppKit import NSBundle, NSApp, NSApplicationActivationPolicyProhibited

        # Hide Python Launcher icon from macOS dock
        info = NSBundle.mainBundle().infoDictionary()
        info["LSUIElement"] = "1"
        NSApp.setActivationPolicy_(NSApplicationActivationPolicyProhibited)

        # For macOS: display the tray icon now with blocking function
        tray_icon.run()

    elif platform.system() == "Windows":  # Windows-specific
        import threading
        SHUTDOWN_SIGNAL_FILE = os.path.join(MAIN_DIRECTORY, ".shutdown_signal")
        # NOTA: el cambio de tema en runtime se protege con config.theme_lock
        # (mismo lock que usa el scheduler). No crear otro lock local aqui.

        # Create a hidden window just to be able to receive window message events (for shutdown/logoff clean stop)
        hinst = win32api.GetModuleHandle(None)
        wndclass = win32gui.WNDCLASS()
        wndclass.hInstance = hinst
        wndclass.lpszClassName = "turingEventWndClass"
        messageMap = {win32con.WM_QUERYENDSESSION: on_win32_wm_event,
                      win32con.WM_ENDSESSION: on_win32_wm_event,
                      win32con.WM_QUIT: on_win32_wm_event,
                      win32con.WM_DESTROY: on_win32_wm_event,
                      win32con.WM_CLOSE: on_win32_wm_event,
                      win32con.WM_POWERBROADCAST: on_win32_wm_event}

        wndclass.lpfnWndProc = messageMap

        try:
            try:
                myWindowClass = win32gui.RegisterClass(wndclass)
            except Exception:
                myWindowClass = wndclass.lpszClassName
            hwnd = win32gui.CreateWindowEx(win32con.WS_EX_LEFT,
                                           myWindowClass,
                                           "turingEventWnd",
                                           0,
                                           0,
                                           0,
                                           win32con.CW_USEDEFAULT,
                                           win32con.CW_USEDEFAULT,
                                           0,
                                           0,
                                           hinst,
                                           None)
            game_mode = False
            game_check_counter = 0
            no_game_counter = 0
            ORIGINAL_THEME = config.CONFIG_DATA['config']['THEME']
            GAMING_THEME = "GamingOverlayHybrid"
            AUTO_SWITCH_ENABLED = (ORIGINAL_THEME != GAMING_THEME)

            while True:
                try:
                    # Receive and dispatch window messages
                    win32gui.PumpWaitingMessages()

                    # Check if power_handler requested shutdown (suspend/shutdown)
                    if os.path.isfile(SHUTDOWN_SIGNAL_FILE):
                        logger.info("Shutdown requested by power handler")
                        try:
                            os.remove(SHUTDOWN_SIGNAL_FILE)
                        except Exception:
                            pass
                        clean_stop()

                    # Game detection via RTSS: when FPS > 0 a game is running
                    if AUTO_SWITCH_ENABLED:
                        try:
                            fps_val = rtss.read_fps()
                            if fps_val > 0:
                                game_check_counter += 1
                                no_game_counter = 0
                                if game_check_counter >= 3 and not game_mode:
                                    game_mode = True
                                    logger.info(f"Game detected - switching to {GAMING_THEME}")
                                    # El lock evita que los hilos del scheduler lean THEME_DATA
                                    # a medias durante el cambio de tema.
                                    with config.theme_lock:
                                        config.CONFIG_DATA['config']['THEME'] = GAMING_THEME
                                        config.load_theme()
                                        display.display_static_images()
                                        display.display_static_text()
                                        stats.refresh_all(forced_refresh=True)
                            elif game_mode:
                                no_game_counter += 1
                                game_check_counter = 0
                                if no_game_counter >= 6:
                                    game_mode = False
                                    logger.info(f"Game ended - switching back to normal theme ({ORIGINAL_THEME})")
                                    with config.theme_lock:
                                        config.CONFIG_DATA['config']['THEME'] = ORIGINAL_THEME
                                        config.load_theme()
                                        display.display_static_images()
                                        display.display_static_text()
                                        stats.refresh_all(forced_refresh=True)
                        except Exception as ge:
                            logger.error(f"Error during theme auto-switch: {ge}")

                    time.sleep(0.5)

                except Exception as loop_err:
                    logger.error(f"Error in main event loop: {loop_err}")
                    time.sleep(1)

        except Exception as e:
            logger.error("Exception in event window initialization: %s" % str(e))
