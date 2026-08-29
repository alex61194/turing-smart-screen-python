#!/usr/bin/env python3
"""Solar bridge: keeps inverter WiFi alive, reads Modbus, serves HTTP."""
import os, sys, socket, struct, json, time, subprocess, threading
from http.server import HTTPServer, BaseHTTPRequestHandler

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)

if sys.stdout is None:
    sys.stdout = open(os.path.join(LOG_DIR, "solar_stdout.log"), "a", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.path.join(LOG_DIR, "solar_stderr.log"), "a", encoding="utf-8")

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

_CF = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

WLAN_PROFILE = "SUN2000-102090021088"
WLAN_IFACE = "Wi-Fi 2"

# --- Conexion WLAN nativa por perfil (wlanapi.dll) ---
# Windows 11 exige permiso de ubicacion para `netsh wlan connect` porque valida
# el perfil contra la lista de redes visibles (WlanGetAvailableNetworkList -> error 5).
# WlanConnect en modo perfil pide al servicio WLAN conectar con el perfil guardado
# sin escaneo de usuario, asi que no depende de ese permiso.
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
    _fields_ = [("wlanConnectionMode", wintypes.DWORD),  # 0 = perfil guardado
                ("strProfile", wintypes.LPCWSTR),
                ("pDot11Ssid", ctypes.c_void_p),
                ("pDesiredBssidList", ctypes.c_void_p),
                ("dot11BssType", wintypes.DWORD),        # 1 = any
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
                params.wlanConnectionMode = 0   # wlan_connection_mode_profile
                params.strProfile = profile_name
                params.dot11BssType = 1         # any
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
    except:
        pass

def wifi_ensure():
    try:
        r = subprocess.run(["netsh", "wlan", "show", "interfaces"],
                           capture_output=True, text=True, timeout=10, creationflags=_CF)
        if "conectado" in r.stdout and "SUN2000" in r.stdout:
            return
    except:
        pass
    # 1) Conexion nativa por perfil (no requiere permiso de ubicacion)
    ok, _detail = wlan_connect_profile(WLAN_PROFILE)
    if ok:
        time.sleep(6)
        return
    # 2) Fallback netsh (solo funciona con ubicacion activada en Windows 11)
    netsh("wlan", "connect", "name=" + WLAN_PROFILE, "interface=" + WLAN_IFACE)
    time.sleep(4)

def reader():
    global cache
    s = None
    while True:
        try:
            if s is None:
                wifi_ensure()
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(15)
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

            # PV1 V+I -> V, I, PV power (DC)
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

            if "ac_w" in d and "house_w" in d:
                d["surplus_w"] = d["ac_w"] - d["house_w"]

            with lock:
                cache = d

            time.sleep(INTERVAL)

        except Exception as e:
            with lock:
                cache = {
                    "state": "error", "error": str(e), "_ts": time.time(),
                    "pv_w": 0, "ac_w": 0, "grid_w": 0, "house_w": 0, "surplus_w": 0,
                    "total_kwh": cache.get("total_kwh", 0.0),
                    "daily_kwh": cache.get("daily_kwh", 0.0),
                    "v": 0.0, "i": 0.0
                }
            try:
                if s: s.close()
            except:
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
            if q.get("key", [""])[0] != "h4ck":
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
            except:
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
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    BIND_HOST = os.environ.get("BIND_HOST", "0.0.0.0")
    threading.Thread(target=keepalive, daemon=True).start()
    threading.Thread(target=reader, daemon=True).start()
    try:
        httpd = HTTPServer((BIND_HOST, HTTP_PORT), H)
        httpd.serve_forever()
    except Exception as e:
        sys.stderr.write(f"Server error: {e}\n")
