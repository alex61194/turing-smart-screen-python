#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Watchdog / Supervisor for Turing Monitor and local bridge services.

Runs silently in the background, checks process health every 60 seconds,
and automatically restarts any service that has stopped.
Aware of Windows Sleep/Suspend and Shutdown events to avoid restarting
services when the PC is powering down or sleeping.
"""
import os
import sys
import time
import subprocess
import logging
import threading
from pathlib import Path
from logging.handlers import RotatingFileHandler

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

logger = logging.getLogger("watchdog")
logger.setLevel(logging.INFO)
handler = RotatingFileHandler(
    LOG_DIR / "watchdog.log", maxBytes=500_000, backupCount=2, encoding="utf-8"
)
handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
logger.addHandler(handler)

PYTHON_EXE = sys.executable

import psutil

SERVICES = [
    {"name": "solar_bridge.py", "delay": 2},
    {"name": "lights_bridge.py", "delay": 2},
    {"name": "ac_web.py", "delay": 2, "requires_token": True},
    {"name": "main.py", "delay": 4},
]

_CREATE_NO_WINDOW = 0x08000000
_DETACHED_FLAGS = _CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP

# State flag: paused during sleep/suspend
is_sleeping = False


def _win32_power_listener():
    """Hidden window to listen for Windows broadcast events: Sleep, Resume, Shutdown."""
    global is_sleeping
    try:
        import win32gui
        import win32con
        import win32api
    except Exception as e:
        logger.warning(f"Could not import pywin32 in watchdog listener: {e}")
        return

    def wndproc(hwnd, msg, wparam, lparam):
        global is_sleeping
        if msg == win32con.WM_POWERBROADCAST:
            if wparam == win32con.PBT_APMSUSPEND:
                logger.info("Watchdog detected computer entering sleep/suspend. Pausing supervisor.")
                is_sleeping = True
                return 1
            elif wparam in (win32con.PBT_APMRESUMEAUTOMATIC, getattr(win32con, "PBT_APMRESUMESUSPEND", 0x0007)):
                logger.info("Watchdog detected computer resumed from sleep. Resuming supervisor in 10s...")
                def _wake():
                    time.sleep(10.0)
                    global is_sleeping
                    is_sleeping = False
                    logger.info("Watchdog supervisor resumed after sleep.")
                threading.Thread(target=_wake, daemon=True).start()
                return 1
        elif msg in (win32con.WM_QUERYENDSESSION, win32con.WM_ENDSESSION):
            logger.info(f"Watchdog detected system shutdown/logoff (msg={msg}). Exiting supervisor immediately.")
            os._exit(0)
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    try:
        wc = win32gui.WNDCLASS()
        hinst = win32api.GetModuleHandle(None)
        wc.hInstance = hinst
        wc.lpszClassName = "TuringWatchdogPowerWndClass"
        wc.lpfnWndProc = wndproc
        try:
            cls = win32gui.RegisterClass(wc)
        except Exception:
            cls = wc.lpszClassName

        hwnd = win32gui.CreateWindowEx(
            win32con.WS_EX_LEFT,
            cls,
            "TuringWatchdogPowerWnd",
            0, 0, 0, 0, 0,
            0, 0, hinst, None
        )
        logger.info("Watchdog power and shutdown listener initialized.")

        while True:
            try:
                win32gui.PumpWaitingMessages()
                time.sleep(0.2)
            except Exception:
                time.sleep(1.0)
    except Exception as e:
        logger.error(f"Error in watchdog power listener loop: {e}")


def get_running_scripts():
    """Return set of python script names currently running."""
    running = set()
    try:
        for proc in psutil.process_iter(['name', 'cmdline']):
            try:
                name = (proc.name() or "").lower()
                if 'python' not in name:
                    continue
                cmdline = proc.cmdline() or []
                # Compara el basename del script (argv[1]) para evitar falsos
                # positivos cuando la ruta aparece en otros argumentos.
                script_arg = ""
                if len(cmdline) >= 2:
                    try:
                        script_arg = os.path.basename(cmdline[1]).lower()
                    except Exception:
                        script_arg = ""
                cmdline_joined = " ".join(cmdline).lower()
                for svc in SERVICES:
                    target = svc["name"].lower()
                    if script_arg == target or (target in cmdline_joined and script_arg):
                        # exige que el script sea el ejecutado, no una mención casual
                        if script_arg == target:
                            running.add(svc["name"])
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
    except Exception as e:
        logger.warning(f"Error checking running processes: {e}")
    return running


def start_service(svc):
    script_path = str(BASE_DIR / svc["name"])
    env = os.environ.copy()
    if svc.get("requires_token"):
        token_file = BASE_DIR / "WEB_TOKEN.txt"
        if token_file.exists():
            try:
                env["AC_WEB_TOKEN"] = token_file.read_text(encoding="utf-8").strip()
            except Exception:
                pass

    logger.info(f"Watchdog starting service: {svc['name']}")
    try:
        subprocess.Popen(
            [PYTHON_EXE, script_path],
            cwd=str(BASE_DIR),
            env=env,
            creationflags=_DETACHED_FLAGS,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(svc.get("delay", 1))
    except Exception as e:
        logger.error(f"Failed to start {svc['name']}: {e}")


def main():
    logger.info("=== Turing Watchdog Supervisor started ===")
    if sys.platform == "win32":
        t = threading.Thread(target=_win32_power_listener, daemon=True, name="PowerListenerThread")
        t.start()

    shutdown_signal = BASE_DIR / ".shutdown_signal"
    # Parada manual: detener_turing_todo.bat crea .turing_stop para que el
    # supervisor NO resucite nada hasta el proximo arranque (los iniciar_*.ps1
    # lo borran). Sin esto, "cerrar" main.py a mano es inutil: reabre en 20s.
    stop_file = BASE_DIR / ".turing_stop"
    while True:
        try:
            if stop_file.exists():
                time.sleep(2.0)
                continue
            if not is_sleeping:
                # Si power_handler/main pidieron apagado elegante, no resucitar main.py
                # durante la ventana de gracia (el propio main.py borra el fichero al salir).
                if shutdown_signal.exists():
                    logger.info("Shutdown signal present, skipping restarts this cycle.")
                else:
                    running = get_running_scripts()
                    for svc in SERVICES:
                        if is_sleeping:
                            break
                        if shutdown_signal.exists():
                            break
                        if svc["name"] not in running:
                            logger.warning(f"Service {svc['name']} is NOT running! Restarting...")
                            start_service(svc)
        except Exception as e:
            logger.error(f"Watchdog main loop error: {e}")

        # Sleep in 1-second slices so we can react immediately if is_sleeping changes
        # Eco-mode: chequeo cada 60s en vez de 20s (menos despertares de CPU)
        for _ in range(60):
            if is_sleeping:
                break
            time.sleep(1)


if __name__ == "__main__":
    if sys.platform == "win32":
        import ctypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        _watchdog_mutex = kernel32.CreateMutexW(None, False, "Global\\TuringWatchdog_SingleInstance_Mutex")
        if ctypes.get_last_error() in (183, 5):  # ERROR_ALREADY_EXISTS or ACCESS_DENIED
            sys.exit(0)
    main()
