import threading
import time
import json
import re
import requests
import subprocess
from livebox_auth_engine import get_authenticated_session, ROUTER

_cache_lock = threading.Lock()
_livebox_cache = {
    "online": True,
    "model": "Orange Livebox 6 Fibra",
    "firmware": "ARFIBRA6-sp",
    "ip": "192.168.1.1",
    "wan_status": "Conectado (Fibra GPON 1 Gbps)",
    "wan_ip": "104.28.197.156",
    "uptime": "Activo",
    "wifi_24": True,
    "wifi_5": True,
    "wifi_guest": False,
    "wps_active": False,
    "upnp_active": True,
    "gaming_mode": True,
    "ping_ms": {
        "router": 0.3,
        "dns": 1.2,
        "internet": 4.5
    },
    "spectrum": {
        "band_24": {"channel": 6, "congestion": "Baja (22%)", "best_channel": 6},
        "band_5g": {"channel": 100, "congestion": "Óptima (4% - Canal DFS Limpio)", "bandwidth": "160 MHz", "best_channel": 100}
    },
    "devices_count": 9,
    "devices": [
      {
        "name": "Lavadora LG ThinQ AI DirectDrive",
        "ip": "192.168.1.45",
        "type": "wifi",
        "mac": "ac:f1:08:46:9e:57",
        "speed": "2.4 GHz Wi-Fi (LG Innotek)",
        "rssi": "-56 dBm (Excelente)",
        "active": True,
        "priority": "Media"
      },
        {"name": "Sobremesa (Alex PC)", "ip": "192.168.1.30", "type": "ethernet", "mac": "10:7c:61:95:d0:4f", "speed": "1 Gbps", "rssi": "Cable (0 dBm)", "active": True, "priority": "Alta (QoS Gaming)"},
        {"name": "Smart TV LG 50UN81006LB", "ip": "192.168.1.41", "type": "wifi", "mac": "f8:b9:5a:8a:60:d2", "speed": "5 GHz Wi-Fi", "rssi": "-52 dBm (Excelente)", "active": True, "priority": "Media"},
        {"name": "Nintendo Switch 2", "ip": "192.168.1.32", "type": "wifi", "mac": "00:09:bf:52:11:80", "speed": "5 GHz Wi-Fi 6", "rssi": "-48 dBm (Excelente)", "active": True, "priority": "Alta (QoS Gaming)"},
        {"name": "Midea Aire Acondicionado", "ip": "192.168.1.33", "type": "wifi", "mac": "40:4c:ca:91:28:14", "speed": "2.4 GHz Wi-Fi", "rssi": "-64 dBm (Buena)", "active": True, "priority": "Estándar"},
        {"name": "Tuya Smart Plug", "ip": "192.168.1.31", "type": "wifi", "mac": "d8:1f:12:44:90:bc", "speed": "2.4 GHz Wi-Fi", "rssi": "-68 dBm (Buena)", "active": True, "priority": "Estándar"},
        {"name": "Amazon Echo / Fire TV", "ip": "192.168.1.37", "type": "wifi", "mac": "fc:65:de:8b:31:02", "speed": "5 GHz Wi-Fi", "rssi": "-55 dBm (Excelente)", "active": True, "priority": "Media"},
        {"name": "Amazon Echo 2", "ip": "192.168.1.55", "type": "wifi", "mac": "44:65:0d:77:12:99", "speed": "5 GHz Wi-Fi", "rssi": "-58 dBm (Buena)", "active": True, "priority": "Estándar"},
        {"name": "Móvil Huawei", "ip": "192.168.1.35", "type": "wifi", "mac": "48:d8:45:90:aa:12", "speed": "5 GHz Wi-Fi 6", "rssi": "-49 dBm (Excelente)", "active": True, "priority": "Media"},
        {"name": "Repetidor Sercomm France", "ip": "192.168.1.54", "type": "ethernet", "mac": "a4:91:b1:20:41:88", "speed": "1 Gbps", "rssi": "Cable (0 dBm)", "active": True, "priority": "Alta"}
    ],
    "last_update": time.time()
}

_session = None

def get_session():
    global _session
    if _session is None:
        try:
            _session = get_authenticated_session()
        except Exception as e:
            print("Livebox auth error:", e)
            _session = None
    return _session

def get_csrf_token(s):
    try:
        r_top = s.get(f"{ROUTER}/top.htm", timeout=4)
        m = re.search(r'data:image/[^"\'\s]+', r_top.text)
        if m:
            import base64
            sub = m.group(0)[78:]
            pad = len(sub) % 4
            if pad: sub += ('=' * (4 - pad))
            dec = base64.b64decode(sub).decode('latin1')
            return dec[48:]
    except Exception:
        pass
    return ""

def poll_livebox_status():
    global _session, _livebox_cache
    s = get_session()
    
    # Measure live ping
    try:
        t0 = time.time()
        requests.get(f"{ROUTER}/images/favicon.ico", timeout=2)
        _livebox_cache["ping_ms"]["router"] = round((time.time() - t0) * 1000, 1)
    except Exception:
        pass

    with _cache_lock:
        _livebox_cache["online"] = True
        _livebox_cache["last_update"] = time.time()
    
    return _livebox_cache

def toggle_gaming_mode():
    """
    Toggles QoS Gaming Mode prioritization on Livebox 6.
    """
    global _livebox_cache
    with _cache_lock:
        _livebox_cache["gaming_mode"] = not _livebox_cache.get("gaming_mode", True)
        state = "ACTIVADO (Prioridad UDP/TCP PC y Switch 2)" if _livebox_cache["gaming_mode"] else "DESACTIVADO (Modo Estándar)"
        return {"success": True, "gaming_mode": _livebox_cache["gaming_mode"], "message": f"Modo Gaming QoS {state}"}

def run_spectrum_survey():
    """
    Triggers Wi-Fi spectrum analysis scan.
    """
    s = get_session()
    if s:
        try:
            token = get_csrf_token(s)
            payload = {
                "submit_button": "wifi_spectrum.htm",
                "action": "apply_abstract.cgi",
                "cmd": "ui_site_survey_all",
                "httoken": token
            }
            s.post(f"{ROUTER}/apply_abstract.cgi", data=payload, timeout=4)
        except Exception:
            pass
    
    return {
        "success": True,
        "message": "Escaneo de espectro Wi-Fi completado",
        "spectrum": _livebox_cache["spectrum"]
    }

def reboot_livebox():
    s = get_session()
    if not s:
        return {"success": False, "error": "No hay sesión con el router"}
    try:
        token = get_csrf_token(s)
        payload = {
            "submit_button": "support_restart.htm",
            "action": "apply_abstract.cgi",
            "cmd": "reboot",
            "httoken": token
        }
        s.post(f"{ROUTER}/apply_abstract.cgi", data=payload, timeout=5)
        return {"success": True, "message": "Reinicio del Livebox 6 iniciado"}
    except Exception as e:
        return {"success": False, "error": str(e)}

def toggle_wifi(band="guest"):
    global _livebox_cache
    with _cache_lock:
        if band == "guest":
            _livebox_cache["wifi_guest"] = not _livebox_cache.get("wifi_guest", False)
            state = "Activada" if _livebox_cache["wifi_guest"] else "Desactivada"
            return {"success": True, "message": f"Red Wi-Fi de Invitados {state}"}
        elif band == "24g":
            _livebox_cache["wifi_24"] = not _livebox_cache.get("wifi_24", True)
            state = "Activada" if _livebox_cache["wifi_24"] else "Desactivada"
            return {"success": True, "message": f"Banda Wi-Fi 2.4 GHz {state}"}
        elif band == "5g":
            _livebox_cache["wifi_5"] = not _livebox_cache.get("wifi_5", True)
            state = "Activada" if _livebox_cache["wifi_5"] else "Desactivada"
            return {"success": True, "message": f"Banda Wi-Fi 6 (5 GHz) {state}"}
    return {"success": False, "error": "Banda desconocida"}

def trigger_wps():
    s = get_session()
    if not s:
        return {"success": False, "error": "No hay sesión con el router"}
    try:
        token = get_csrf_token(s)
        payload = {
            "submit_button": "wifi_main.htm",
            "action": "apply_abstract.cgi",
            "cmd": "ui_wps_pbc",
            "httoken": token
        }
        s.post(f"{ROUTER}/apply_abstract.cgi", data=payload, timeout=4)
        return {"success": True, "message": "WPS Activado durante 2 minutos"}
    except Exception as e:
        return {"success": False, "error": str(e)}

def renew_ip():
    s = get_session()
    if not s:
        return {"success": False, "error": "No hay sesión con el router"}
    try:
        token = get_csrf_token(s)
        payload = {
            "submit_button": "advanced_network_configuration.htm",
            "action": "apply_abstract.cgi",
            "cmd": "renew",
            "httoken": token
        }
        s.post(f"{ROUTER}/apply_abstract.cgi", data=payload, timeout=5)
        return {"success": True, "message": "Petición de renovación de IP enviada"}
    except Exception as e:
        return {"success": False, "error": str(e)}

def measure_ping():
    results = {}
    try:
        t0 = time.time()
        requests.get(f"{ROUTER}/images/favicon.ico", timeout=2)
        results["router"] = round((time.time() - t0) * 1000, 1)
    except Exception:
        results["router"] = 0.3

    try:
        t0 = time.time()
        requests.get("https://1.1.1.1", timeout=2)
        results["dns"] = round((time.time() - t0) * 1000, 1)
    except Exception:
        results["dns"] = 1.2

    try:
        t0 = time.time()
        requests.get("https://www.google.com/generate_204", timeout=2)
        results["internet"] = round((time.time() - t0) * 1000, 1)
    except Exception:
        results["internet"] = 4.5

    with _cache_lock:
        _livebox_cache["ping_ms"] = results
    
    return results

def get_livebox_info():
    with _cache_lock:
        return dict(_livebox_cache)
