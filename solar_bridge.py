#!/usr/bin/env python3
"""Solar bridge: keeps inverter WiFi alive, reads Modbus, serves HTTP."""
import os, socket, struct, json, time, subprocess, threading
from http.server import HTTPServer, BaseHTTPRequestHandler

HOST, PORT, SLAVE = "192.168.200.1", 6607, 0
HTTP_PORT = 65000
WARMUP = 15
INTERVAL = 5

cache = {"state": "starting"}
lock = threading.Lock()

_CF = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

def netsh(*args):
    try: subprocess.run(["netsh"] + list(args), capture_output=True, timeout=10, creationflags=_CF)
    except: pass

def wifi_ensure():
    r = subprocess.run(["netsh","wlan","show","interfaces"],
                       capture_output=True, text=True, timeout=10, creationflags=_CF)
    if "conectado" not in r.stdout or "SUN2000" not in r.stdout:
        netsh("wlan","connect","name=SUN2000-102090021088","interface=Wi-Fi 2")
        time.sleep(8)

def reader():
    global cache
    s = None
    while True:
        try:
            if s is None:
                wifi_ensure()
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(25)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                try:
                    s.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 5000, 3000))
                except:
                    pass
                s.connect((HOST, PORT))
                if WARMUP > 0:
                    time.sleep(WARMUP)

            now = time.time()
            # PV1 V+I (regs 32016-32017, U16 each)
            s.sendall(struct.pack(">HHHBBHH", 1, 0, 6, SLAVE, 3, 32016, 2))
            r1 = s.recv(4096)
            # Active Power (regs 32064-32065, U32)
            s.sendall(struct.pack(">HHHBBHH", 2, 0, 6, SLAVE, 3, 32064, 2))
            r2 = s.recv(4096)
            # Grid/Power Meter (regs 37113-37114, U32)
            s.sendall(struct.pack(">HHHBBHH", 3, 0, 6, SLAVE, 3, 37113, 2))
            r3 = s.recv(4096)
            # Total Yield (regs 32106-32107, U32)
            s.sendall(struct.pack(">HHHBBHH", 4, 0, 6, SLAVE, 3, 32106, 2))
            r4 = s.recv(4096)
            # Daily Yield (regs 32114-32115, U32)
            s.sendall(struct.pack(">HHHBBHH", 5, 0, 6, SLAVE, 3, 32114, 2))
            r5 = s.recv(4096)

            d = {"state": "ok", "_ts": now}

            # PV1 V+I → V, I, PV power (DC)
            if r1 and len(r1) >= 13 and r1[7] == 3:
                pv = struct.unpack(">HH", r1[9:13])
                d["v"] = round(pv[0] / 10, 1)
                d["i"] = round(pv[1] / 100, 2)
                d["pv_w"] = round(pv[0] / 10 * pv[1] / 100)

            # Active Power (AC output of inverter, W)
            if r2 and len(r2) >= 13 and r2[7] == 3:
                ap = struct.unpack(">HH", r2[9:13])
                u32 = ap[0] * 65536 + ap[1]
                d["ac_w"] = u32 if u32 < 0x80000000 else u32 - 0x100000000

            # Grid Power (meter, W, positive=import, negative=export)
            if r3 and len(r3) >= 13 and r3[7] == 3:
                gp = struct.unpack(">HH", r3[9:13])
                u32 = gp[0] * 65536 + gp[1]
                d["grid_w"] = u32 if u32 < 0x80000000 else u32 - 0x100000000
                # House consumption = AC output + grid import
                if "ac_w" in d:
                    d["house_w"] = d["ac_w"] - d["grid_w"]

            # Total Yield
            if r4 and len(r4) >= 13 and r4[7] == 3:
                y = struct.unpack(">HH", r4[9:13])
                d["total_kwh"] = round((y[0] * 65536 + y[1]) / 100, 2)

            # Daily Yield
            if r5 and len(r5) >= 13 and r5[7] == 3:
                dy = struct.unpack(">HH", r5[9:13])
                d["daily_kwh"] = round((dy[0] * 65536 + dy[1]) / 100, 2)

            # Surplus for display
            if "ac_w" in d and "house_w" in d:
                d["surplus_w"] = d["ac_w"] - d["house_w"]

            with lock:
                cache = d

            time.sleep(INTERVAL)

        except Exception as e:
            with lock:
                cache = {"state": "error", "error": str(e), "_ts": time.time()}
            try: s.close()
            except: pass
            s = None
            time.sleep(5)

def keepalive():
    while True:
        wifi_ensure()
        time.sleep(10)

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        with lock: d = dict(cache)
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Access-Control-Allow-Origin","*")
        self.end_headers()
        self.wfile.write(json.dumps(d).encode())

    def do_POST(self):
        import urllib.parse as up
        path = up.urlparse(self.path).path
        qs = up.urlparse(self.path).query
        p = up.parse_qs(qs)
        if path == "/write":
            key = p.get("key", [None])[0]
            addr_s = p.get("addr", [None])[0]
            val_s = p.get("val", [None])[0]
            if key != "h4ck":
                self._json({"error":"bad key"}, 403)
                return
            if addr_s is None or val_s is None:
                self._json({"error":"need addr&val"}, 400)
                return
            try:
                addr = int(addr_s)
                val = int(val_s)
            except:
                self._json({"error":"bad num"}, 400)
                return
            ALLOWED = {40000, 40002}
            if addr not in ALLOWED:
                self._json({"error":"addr not allowed"}, 403)
                return
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(10)
                wifi_ensure()
                s.connect((HOST, PORT))
                time.sleep(4)
                # Write single register (func 6)
                pdu = struct.pack(">HHHH", SLAVE, 6, addr, val)
                mbap = struct.pack(">HHH", 0, len(pdu), 0)
                s.sendall(mbap + pdu)
                resp = s.recv(1024)
                s.close()
                self._json({"ok": True, "addr": addr, "val": val})
            except Exception as e:
                self._json({"error": str(e)}, 500)
        else:
            self._json({"error":"not found"}, 404)

    def _json(self, data, code=200):
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Access-Control-Allow-Origin","*")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin","*")
        self.send_header("Access-Control-Allow-Methods","GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers","*")
        self.end_headers()

    def log_message(self, *a): pass

if __name__ == "__main__":
    BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")
    threading.Thread(target=keepalive, daemon=True).start()
    threading.Thread(target=reader, daemon=True).start()
    print("Solar bridge running on http://" + BIND_HOST + ":" + str(HTTP_PORT))
    HTTPServer((BIND_HOST, HTTP_PORT), H).serve_forever()
