#!/usr/bin/env python3
"""Lights bridge: serve Tuya/SmartLife device status and control via HTTP."""

import json, logging, os, threading, time
from http.server import HTTPServer, BaseHTTPRequestHandler
try:
    import tinytuya
    HAS_TINYTUYA = True
except ImportError:
    HAS_TINYTUYA = False

_LOGGER = logging.getLogger("lights")
HTTP_PORT = int(os.environ.get("LIGHTS_PORT", "65002"))
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lights_config.json")

cache = {"state": "starting", "devices": []}
lock = threading.Lock()
devices_cache = []


def load_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE) as f:
            return json.load(f)
    return {"devices": []}


def save_config(cfg):
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)


def poll_devices():
    global devices_cache
    cfg = load_config()
    devices = cfg.get("devices", [])
    result = []
    for d in devices:
        name = d.get("name", "?")
        dev_id = d.get("id", "")
        ip = d.get("ip", "")
        key = d.get("key", "")
        ver = d.get("ver", "3.3")
        status = "unknown"
        dps = {}
        if HAS_TINYTUYA and ip and dev_id:
            try:
                d = tinytuya.Device(dev_id, ip, key)
                d.set_version(float(ver))
                d.set_socketTimeout(3)
                data = d.status()
                if data and "dps" in data:
                    status = "ok"
                    dps = data["dps"]
                else:
                    status = "error"
            except Exception as e:
                status = f"error: {e}"
        result.append({
            "name": name, "id": dev_id, "ip": ip,
            "status": status, "dps": dps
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
        time.sleep(10)


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        from urllib.parse import urlparse
        path = urlparse(self.path).path
        if path == "/api/devices":
            with lock:
                d = dict(cache)
            self._json(d)
        elif path == "/api/scan":
            results = []
            if HAS_TINYTUYA:
                try:
                    found = tinytuya.scan() or []
                    if isinstance(found, list):
                        results = [{"ip": d.get("ip"), "id": d.get("id"), "ver": d.get("version"), "name": d.get("name", "?")} for d in found]
                except Exception as e:
                    results = {"error": str(e)}
            self._json({"devices": results})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        path = parsed.path
        if path == "/api/device/control":
            dev_id = qs.get("id", [None])[0]
            dp_id = qs.get("dp", ["1"])[0]
            val = qs.get("val", ["true"])[0]
            if not dev_id:
                self._json({"error": "need id"}, 400)
                return
            cfg = load_config()
            dev_cfg = None
            for d in cfg["devices"]:
                if d["id"] == dev_id:
                    dev_cfg = d
                    break
            if not dev_cfg:
                self._json({"error": "device not configured"}, 404)
                return
            if not HAS_TINYTUYA:
                self._json({"error": "tinytuya not installed"}, 500)
                return
            try:
                d = tinytuya.Device(dev_cfg["id"], dev_cfg["ip"], dev_cfg.get("key", ""))
                d.set_version(float(dev_cfg.get("ver", "3.3")))
                if val.lower() in ("true", "false"):
                    payload = {int(dp_id): val.lower() == "true"}
                else:
                    try:
                        payload = {int(dp_id): int(val)}
                    except:
                        payload = {int(dp_id): val}
                result = d.set_values(payload)
                self._json({"ok": True, "result": result})
            except Exception as e:
                self._json({"error": str(e)}, 500)
        elif path == "/api/device/add":
            name = qs.get("name", ["?"])[0]
            dev_id = qs.get("id", [""])[0]
            ip = qs.get("ip", [""])[0]
            key = qs.get("key", [""])[0]
            ver = qs.get("ver", ["3.3"])[0]
            if not dev_id or not ip:
                self._json({"error": "need id and ip"}, 400)
                return
            cfg = load_config()
            cfg["devices"].append({"name": name, "id": dev_id, "ip": ip, "key": key, "ver": ver})
            save_config(cfg)
            threading.Thread(target=poll_devices, daemon=True).start()
            self._json({"ok": True})
        else:
            self._json({"error": "not found"}, 404)

    def _json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")
    _LOGGER.info("Lights bridge on http://%s:%s/", BIND_HOST, HTTP_PORT)
    threading.Thread(target=start_poller, daemon=True).start()
    HTTPServer((BIND_HOST, HTTP_PORT), H).serve_forever()
