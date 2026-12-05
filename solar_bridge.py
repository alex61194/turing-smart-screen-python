#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Solar bridge: keeps inverter WiFi alive, reads Modbus, serves HTTP."""

import json
import logging
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

logger = logging.getLogger("solar_bridge")
logger.setLevel(logging.INFO)
_handler = RotatingFileHandler(
    LOG_DIR / "solar_bridge.log", maxBytes=500_000, backupCount=2, encoding="utf-8"
)
_handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
logger.addHandler(_handler)

HOST, PORT, SLAVE = "192.168.200.1", 6607, 0
HTTP_PORT = 65000
WARMUP = 8
INTERVAL = 5

cache = {
    "state": "starting",
    "pv_w": 0, "ac_w": 0, "grid_w": 0, "house_w": 0, "surplus_w": 0,
    "total_kwh": 0.0, "daily_kwh": 0.0, "v": 0.0, "i": 0.0,
    "_ts": time.time()
}
lock = threading.Lock()


# --- Autenticacion para operaciones de escritura ---
# Mismo token que ac_web.py: variable de entorno AC_WEB_TOKEN o WEB_TOKEN.txt.
# Se envia en la cabecera "Authorization: Bearer <token>" (o "X-Auth-Token").
import hmac as _hmac


def _load_auth_token():
    tok = os.environ.get("AC_WEB_TOKEN", "").strip()
    if not tok:
        try:
            with open(os.path.join(str(BASE_DIR), "WEB_TOKEN.txt"), "r", encoding="utf-8") as f:
                tok = f.read().strip()
        except OSError:
            tok = ""
    return tok


AUTH_TOKEN = _load_auth_token()


def _is_authorized(handler):
    if not AUTH_TOKEN:
        return False  # sin token configurado, las escrituras quedan desactivadas
    provided = handler.headers.get("X-Auth-Token", "")
    auth = handler.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        provided = auth[7:].strip()
    return bool(provided) and _hmac.compare_digest(provided.encode(), AUTH_TOKEN.encode())

_CF = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

WLAN_PROFILE = "SUN2000-102090021088"
WLAN_IFACE = "Wi-Fi 2"

# --- Mutex de instancia unica ---
if sys.platform == "win32":
    import ctypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _solar_mutex = kernel32.CreateMutexW(None, False, "Global\\TuringSolarBridge_SingleInstance_Mutex")
    if ctypes.get_last_error() in (183, 5):  # ERROR_ALREADY_EXISTS or ACCESS_DENIED
        sys.exit(0)

# --- Conexion WLAN nativa por perfil (wlanapi.dll) ---
import ctypes
from ctypes import wintypes

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

class _WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [("InterfaceGuid", _GUID),
                ("strInterfaceDescription", ctypes.c_wchar * 256),
                ("isState", wintypes.DWORD)]

class _WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [("dwNumberOfItems", wintypes.DWORD),
                ("dwIndex", wintypes.DWORD),
                ("InterfaceInfo", _WLAN_INTERFACE_INFO * 1)]

class _WLAN_CONN_PARAMS(ctypes.Structure):
    _fields_ = [("wlanConnectionMode", wintypes.DWORD),
                ("strProfile", wintypes.LPCWSTR),
                ("pDot11Ssid", ctypes.c_void_p),
                ("pDesiredBssidList", ctypes.c_void_p),
                ("dot11BssType", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD)]

def wlan_connect_profile(profile_name):
    """Pide conectar con un perfil WLAN guardado; devuelve (ok, detalle)."""
    try:
        wl = ctypes.WinDLL("wlanapi.dll")
        wl.WlanOpenHandle.argtypes = [wintypes.DWORD, ctypes.c_void_p,
                                      ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.HANDLE)]
        wl.WlanEnumInterfaces.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                          ctypes.POINTER(ctypes.POINTER(_WLAN_INTERFACE_INFO_LIST))]
        wl.WlanConnect.argtypes = [wintypes.HANDLE, ctypes.POINTER(_GUID),
                                   ctypes.POINTER(_WLAN_CONN_PARAMS), ctypes.c_void_p]
        wl.WlanCloseHandle.argtypes = [wintypes.HANDLE, ctypes.c_void_p]

        h = wintypes.HANDLE()
        ver = wintypes.DWORD()
        if wl.WlanOpenHandle(2, None, ctypes.byref(ver), ctypes.byref(h)) != 0:
            return False, "WlanOpenHandle fallo"
        try:
            plist = ctypes.POINTER(_WLAN_INTERFACE_INFO_LIST)()
            if wl.WlanEnumInterfaces(h, None, ctypes.byref(plist)) != 0:
                return False, "WlanEnumInterfaces fallo"
            n = plist.contents.dwNumberOfItems
            infos = ctypes.cast(plist.contents.InterfaceInfo, ctypes.POINTER(_WLAN_INTERFACE_INFO))
            try:
                if n < 1:
                    return False, "sin interfaces WLAN"
                params = _WLAN_CONN_PARAMS()
                params.wlanConnectionMode = 0
                params.strProfile = profile_name
                params.dot11BssType = 1
                params.dwFlags = 0
                res = wl.WlanConnect(h, ctypes.byref(infos[0].InterfaceGuid), ctypes.byref(params), None)
                return (res == 0), ("WlanConnect enviado" if res == 0 else "WlanConnect error %d" % res)
            finally:
                wl.WlanFreeMemory(plist)
        finally:
            wl.WlanCloseHandle(h, None)
    except Exception as e:
        return False, "wlanapi: %s" % e

def netsh(*args):
    try:
        subprocess.run(["netsh"] + list(args), capture_output=True, timeout=10, creationflags=_CF)
    except Exception:
        pass

_last_wifi_detail = None

def wifi_ensure():
    try:
        r = subprocess.run(["netsh", "wlan", "show", "interfaces"],
                           capture_output=True, text=True, timeout=10, creationflags=_CF)
        if "conectado" in r.stdout and "SUN2000" in r.stdout:
            return
    except Exception:
        pass
    # 1) Conexion nativa por perfil
    global _last_wifi_detail
    ok, detail = wlan_connect_profile(WLAN_PROFILE)
    if detail != _last_wifi_detail:
        # Solo al cambiar, para no repetir el aviso cada 8s
        _last_wifi_detail = detail
        (logger.info if ok else logger.warning)(f"WiFi {WLAN_PROFILE}: {detail}")
    if ok:
        time.sleep(6)
        return
    # 2) Fallback netsh
    netsh("wlan", "connect", "name=" + WLAN_PROFILE, "interface=" + WLAN_IFACE)
    time.sleep(4)

def reader():
    global cache
    s = None
    logger.info("Solar reader thread started.")

    while True:
        try:
            if s is None:
                wifi_ensure()
                logger.info(f"Opening socket to Huawei inverter {HOST}:{PORT}...")
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(12)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                try:
                    s.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 5000, 3000))
                except Exception:
                    pass
                s.connect((HOST, PORT))
                logger.info(f"Connected to inverter. Waiting {WARMUP}s warmup before Modbus poll...")
                if WARMUP > 0:
                    time.sleep(WARMUP)
                logger.info("Warmup done. Polling Modbus registers.")

            now = time.time()

            def _read_modbus(trans_id, reg, count):
                s.sendall(struct.pack(">HHHBBHH", trans_id, 0, 6, SLAVE, 3, reg, count))
                time.sleep(0.08)
                data = s.recv(4096)
                if not data or len(data) < 9 or data[7] != 3:
                    raise ConnectionError(f"Bad Modbus resp for reg {reg}: len={len(data) if data else 0}")
                return data

            r1 = _read_modbus(1, 32016, 2)  # PV1 V+I
            r2 = _read_modbus(2, 32064, 2)  # Active Power (AC output)
            r3 = _read_modbus(3, 37113, 2)  # Grid Meter (positive=export, negative=import)
            r4 = _read_modbus(4, 32106, 2)  # Total Yield
            r5 = _read_modbus(5, 32114, 2)  # Daily Yield

            pv = struct.unpack(">HH", r1[9:13])
            v = round(pv[0] / 10, 1)
            i = round(pv[1] / 100, 2)
            pv_w = round(v * i)

            ap = struct.unpack(">HH", r2[9:13])
            u32_ac = ap[0] * 65536 + ap[1]
            ac_w = u32_ac if u32_ac < 0x80000000 else u32_ac - 0x100000000

            gp = struct.unpack(">HH", r3[9:13])
            u32_grid = gp[0] * 65536 + gp[1]
            grid_signed = u32_grid if u32_grid < 0x80000000 else u32_grid - 0x100000000

            house_w = max(0, ac_w - grid_signed)
            surplus_w = ac_w - house_w

            y = struct.unpack(">HH", r4[9:13])
            total_kwh = round((y[0] * 65536 + y[1]) / 100, 2)

            dy = struct.unpack(">HH", r5[9:13])
            daily_kwh = round((dy[0] * 65536 + dy[1]) / 100, 2)

            d = {
                "state": "ok",
                "pv_w": pv_w,
                "ac_w": ac_w,
                "grid_w": grid_signed,
                "house_w": house_w,
                "surplus_w": surplus_w,
                "total_kwh": total_kwh,
                "daily_kwh": daily_kwh,
                "v": v,
                "i": i,
                "_ts": now
            }

            with lock:
                cache = d

            time.sleep(INTERVAL)

        except Exception as e:
            logger.warning(f"Modbus reader exception: {e}")
            with lock:
                cache["state"] = "retrying"
                cache["_ts"] = time.time()
                cache["error"] = str(e)
                # At night time (no sun), solar generation is definitely 0
                hour = time.localtime().tm_hour
                if hour < 7 or hour >= 21:
                    cache["pv_w"] = 0
                    cache["ac_w"] = 0
                    cache["surplus_w"] = 0
            if s:
                try:
                    s.close()
                except Exception:
                    pass
                s = None
            time.sleep(4)

def keepalive():
    while True:
        wifi_ensure()
        time.sleep(8)

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        with lock:
            d = dict(cache)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(d).encode())

    def do_POST(self):
        import urllib.parse as up
        path = up.urlparse(self.path).path
        qs = up.urlparse(self.path).query
        q = up.parse_qs(qs)
        if path == "/write":
            if not _is_authorized(self):
                self._json({"error": "forbidden"}, 403)
                return
            addr_s = q.get("addr", [""])[0]
            val_s = q.get("val", [""])[0]
            if not addr_s or not val_s:
                self._json({"error": "need addr&val"}, 400)
                return
            try:
                addr = int(addr_s)
                val = int(val_s)
            except Exception:
                self._json({"error": "bad num"}, 400)
                return
            ALLOWED = {40000, 40002}
            if addr not in ALLOWED:
                self._json({"error": "addr not allowed"}, 403)
                return
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(10)
                wifi_ensure()
                s.connect((HOST, PORT))
                time.sleep(2)
                pdu = struct.pack(">HHHH", SLAVE, 6, addr, val)
                mbap = struct.pack(">HHH", 0, len(pdu), 0)
                s.sendall(mbap + pdu)
                resp = s.recv(1024)
                s.close()
                self._json({"ok": True, "addr": addr, "val": val})
            except Exception as e:
                self._json({"error": str(e)}, 500)
        else:
            self._json({"error": "not found"}, 404)

    def _json(self, data, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, X-Auth-Token, Content-Type")
        self.end_headers()

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    # Solo local por defecto (el unico consumidor es sensors_custom en 127.0.0.1).
    # Para exponerlo en la red: BIND_HOST=0.0.0.0
    BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")
    threading.Thread(target=keepalive, daemon=True, name="WiFiKeepalive").start()
    threading.Thread(target=reader, daemon=True, name="ModbusReader").start()
    logger.info(f"Solar HTTP server listening on {BIND_HOST}:{HTTP_PORT}")
    try:
        httpd = HTTPServer((BIND_HOST, HTTP_PORT), H)
        httpd.serve_forever()
    except Exception as e:
        logger.error(f"Solar HTTP server fatal error: {e}")
