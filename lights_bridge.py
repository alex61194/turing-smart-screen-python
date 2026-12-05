#!/usr/bin/env python3
"""Lights bridge: serve Tuya/SmartLife device status, RGB color, brightness and control via HTTP."""

import json
import logging
import os
import sys
import threading
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

if sys.platform == "win32":
    import ctypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _lights_mutex = kernel32.CreateMutexW(None, False, "Global\\TuringLightsBridge_SingleInstance_Mutex")
    if ctypes.get_last_error() in (183, 5):  # ERROR_ALREADY_EXISTS or ACCESS_DENIED
        sys.exit(0)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)

if sys.stdout is None:
    sys.stdout = open(os.path.join(LOG_DIR, "lights_stdout.log"), "a", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.path.join(LOG_DIR, "lights_stderr.log"), "a", encoding="utf-8")

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
_LOGGER = logging.getLogger("lights")

try:
    import tinytuya
    HAS_TINYTUYA = True
except ImportError:
    HAS_TINYTUYA = False

HTTP_PORT = int(os.environ.get("LIGHTS_PORT", "65002"))
CONFIG_FILE = os.path.join(BASE_DIR, "lights_config.json")

cache = {"state": "starting", "devices": []}
lock = threading.Lock()
devices_cache = []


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


def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("devices"):
                    return data
        except Exception:
            pass
    # Fallback with discovered LAN bulb
    default_cfg = {
        "devices": [
            {
                "name": "Luz Inteligente",
                "id": "9b9c2e2d02c0931f3a2jew",
                "ip": "192.168.1.31",
                "key": "",
                "ver": "3.5"
            }
        ]
    }
    save_config(default_cfg)
    return default_cfg


def save_config(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


def _get_bulb(dev_cfg):
    if not HAS_TINYTUYA:
        return None
    b = tinytuya.BulbDevice(dev_cfg["id"], dev_cfg["ip"], dev_cfg.get("key", ""))
    ver = float(dev_cfg.get("ver", "3.5"))
    b.set_version(ver)
    b.set_socketTimeout(2.5)
    return b


def poll_devices():
    global devices_cache
    cfg = load_config()
    devices = cfg.get("devices", [])
    result = []
    for d in devices:
        name = d.get("name", "Bombilla")
        dev_id = d.get("id", "")
        ip = d.get("ip", "")
        key = d.get("key", "")
        ver = d.get("ver", "3.5")
        status = "unknown"
        dps = {}
        state_data = {}
        if HAS_TINYTUYA and ip and dev_id:
            try:
                bulb = _get_bulb(d)
                data = bulb.status()
                if data and "dps" in data:
                    status = "ok"
                    dps = data["dps"]
                    # Extract standard bulb attributes
                    on = dps.get("20", dps.get("1", False))
                    brightness = dps.get("22", dps.get("2", 100))
                    mode = dps.get("21", "white")
                    color = dps.get("24", "")
                    state_data = {
                        "is_on": on,
                        "brightness": brightness,
                        "mode": mode,
                        "color": color
                    }
                else:
                    status = data.get("Error", "sin_clave" if not key else "error")
            except Exception as e:
                status = f"error: {e}"
        result.append({
            "name": name,
            "id": dev_id,
            "ip": ip,
            "key": key,
            "ver": ver,
            "status": status,
            "dps": dps,
            "state": state_data
        })
    with lock:
        devices_cache = result
        cache["state"] = "ok"
        cache["devices"] = result
        cache["_ts"] = time.time()


def start_poller():
    while True:
        try:
            poll_devices()
        except Exception as e:
            with lock:
                cache["state"] = "error"
                cache["error"] = str(e)
        time.sleep(8)


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/devices":
            with lock:
                d = dict(cache)
            self._json(d)
        elif path == "/api/scan":
            if not _is_authorized(self):
                self._json({"error": "forbidden"}, 403)
                return
            results = []
            if HAS_TINYTUYA:
                try:
                    found = tinytuya.deviceScan(False, 8) or {}
                    if isinstance(found, dict):
                        for k, v in found.items():
                            results.append({
                                "ip": v.get("ip"),
                                "id": v.get("id") or v.get("gwId"),
                                "ver": v.get("version"),
                                "name": v.get("name", "Tuya Device")
                            })
                except Exception as e:
                    results = {"error": str(e)}
            self._json({"devices": results})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not _is_authorized(self):
            self._json({"error": "forbidden"}, 403)
            return
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        path = parsed.path

        if path in ("/api/device/control", "/api/control"):
            dev_id = qs.get("id", [None])[0]
            val = qs.get("val", ["true"])[0]
            dp_id = qs.get("dp", [None])[0]

            cfg = load_config()
            dev_cfg = None
            for d in cfg["devices"]:
                if not dev_id or d["id"] == dev_id:
                    dev_cfg = d
                    break
            if not dev_cfg:
                self._json({"error": "device not configured"}, 404)
                return

            on = val.lower() in ("true", "1", "on")
            try:
                bulb = _get_bulb(dev_cfg)
                if not bulb:
                    self._json({"error": "tinytuya not ready"}, 500)
                    return
                
                # Send power command
                if dp_id:
                    res = bulb.set_value(int(dp_id), on)
                else:
                    if on:
                        res = bulb.turn_on()
                    else:
                        res = bulb.turn_off()
                
                threading.Thread(target=poll_devices, daemon=True).start()
                self._json({"ok": True, "result": res})
            except Exception as e:
                self._json({"error": str(e)}, 500)

        elif path == "/api/device/color":
            dev_id = qs.get("id", [None])[0]
            r = int(qs.get("r", [255])[0])
            g = int(qs.get("g", [255])[0])
            b = int(qs.get("b", [255])[0])
            hex_val = qs.get("hex", [None])[0]

            if hex_val:
                hex_clean = hex_val.lstrip("#")
                if len(hex_clean) == 6:
                    r = int(hex_clean[0:2], 16)
                    g = int(hex_clean[2:4], 16)
                    b = int(hex_clean[4:6], 16)

            cfg = load_config()
            dev_cfg = cfg["devices"][0] if cfg["devices"] else None
            if dev_id:
                for d in cfg["devices"]:
                    if d["id"] == dev_id:
                        dev_cfg = d
                        break

            if not dev_cfg:
                self._json({"error": "no device"}, 404)
                return

            try:
                bulb = _get_bulb(dev_cfg)
                # First ensure bulb is turned ON and set colour
                bulb.turn_on()
                res = bulb.set_colour(r, g, b)
                threading.Thread(target=poll_devices, daemon=True).start()
                self._json({"ok": True, "r": r, "g": g, "b": b, "res": res})
            except Exception as e:
                self._json({"error": str(e)}, 500)

        elif path == "/api/device/brightness":
            dev_id = qs.get("id", [None])[0]
            pct = int(qs.get("pct", [100])[0])
            cfg = load_config()
            dev_cfg = cfg["devices"][0] if cfg["devices"] else None
            if dev_id:
                for d in cfg["devices"]:
                    if d["id"] == dev_id:
                        dev_cfg = d
                        break
            if not dev_cfg:
                self._json({"error": "no device"}, 404)
                return
            try:
                bulb = _get_bulb(dev_cfg)
                res = bulb.set_brightness_percentage(pct)
                self._json({"ok": True, "pct": pct, "res": res})
            except Exception as e:
                self._json({"error": str(e)}, 500)

        elif path == "/api/device/white":
            dev_id = qs.get("id", [None])[0]
            brightness = int(qs.get("brightness", [100])[0])
            temp = int(qs.get("temp", [50])[0])
            cfg = load_config()
            dev_cfg = cfg["devices"][0] if cfg["devices"] else None
            if not dev_cfg:
                self._json({"error": "no device"}, 404)
                return
            try:
                bulb = _get_bulb(dev_cfg)
                bulb.turn_on()
                res = bulb.set_white_percentage(brightness, temp)
                self._json({"ok": True, "res": res})
            except Exception as e:
                self._json({"error": str(e)}, 500)

        elif path in ("/api/device/save", "/api/device/add"):
            name = qs.get("name", ["Luz Inteligente"])[0]
            dev_id = qs.get("id", [""])[0]
            ip = qs.get("ip", [""])[0]
            key = qs.get("key", [""])[0]
            ver = qs.get("ver", ["3.5"])[0]

            if not dev_id or not ip:
                self._json({"error": "need id and ip"}, 400)
                return

            cfg = load_config()
            found = False
            for d in cfg["devices"]:
                if d["id"] == dev_id:
                    d["name"] = name
                    d["ip"] = ip
                    if key:
                        d["key"] = key
                    d["ver"] = ver
                    found = True
                    break
            if not found:
                cfg["devices"].append({
                    "name": name,
                    "id": dev_id,
                    "ip": ip,
                    "key": key,
                    "ver": ver
                })
            save_config(cfg)
            threading.Thread(target=poll_devices, daemon=True).start()
            self._json({"ok": True, "saved": True})
        else:
            self._json({"error": "not found"}, 404)

    def _json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, X-Auth-Token, Content-Type")
        self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    # Solo local por defecto. Para usarlo desde otro dispositivo: BIND_HOST=0.0.0.0
    # (las ordenes POST y /api/scan exigen el token de WEB_TOKEN.txt en cualquier caso).
    BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")
    _LOGGER.info("Lights bridge on http://%s:%s/", BIND_HOST, HTTP_PORT)
    if not AUTH_TOKEN:
        _LOGGER.warning("Sin AC_WEB_TOKEN ni WEB_TOKEN.txt: las ordenes de control estan desactivadas")
    threading.Thread(target=start_poller, daemon=True).start()
    HTTPServer((BIND_HOST, HTTP_PORT), H).serve_forever()
