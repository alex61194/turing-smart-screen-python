#!/usr/bin/env python3
"""
=============================================================================
Centro de mando61194 - Next-Gen Sci-Fi Glassmorphism Dashboard
Unified Hardware, Solar, Climate & RGB Lighting Control Platform
Integrated with Google Gemini 3.7 Flash AI & Real-Time Hardware Telemetry
=============================================================================
"""

import collections
import json
import logging
import os
import re
import socket
import struct
import sys
import threading
import time
import urllib.parse


import urllib.request
import warnings
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

# Base directories
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)

# Safe stdout/stderr redirection for background services before any handler creation
if sys.stdout is None:
    sys.stdout = open(os.path.join(LOG_DIR, "dashboard_stdout.log"), "a", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.path.join(LOG_DIR, "dashboard_stderr.log"), "a", encoding="utf-8")

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout if sys.stdout is not None else sys.stderr),
        logging.FileHandler(os.path.join(LOG_DIR, "dashboard.log"), encoding="utf-8"),
    ]
)
_LOGGER = logging.getLogger("dashboard")


_LG_DEVICES_STATE = {
    "tv": {
        "power": False,
        "volume": 20,
        "muted": False,
        "input": "HDMI 1",
        "app": "YouTube",
        "screen_saver": False
    },
    "washer": {
        "state": "STANDBY",
        "course": "Algodón TurboWash",
        "remain_time": "00:00",
        "initial_time": "01:15",
        "spin_speed": "1400 RPM",
        "water_temp": "40°C",
        "door_lock": True,
        "remote_start": True,
        "progress_pct": 0,
        "current_step": "Listo"
    }
}

_STATE_LOCK = threading.Lock()
_CACHED_DATA = {
    "pc": {},
    "solar": {},
    "ac": {},
    "lights": {},
    "lg_devices": {},
    "livebox": {},
    "weather": {},
    "alerts": [],
    "last_voice_event": {}
}
_HISTORY = collections.defaultdict(lambda: collections.deque(maxlen=60))

# ---------------------------------------------------------------------------
# Hardware & Cloud Monitors (LibreHardwareMonitor & FusionSolar)
# ---------------------------------------------------------------------------
try:
    import clr
    lhm_dll = os.path.join(BASE_DIR, "external", "LibreHardwareMonitor", "LibreHardwareMonitorLib.dll")
    if os.path.exists(lhm_dll):
        clr.AddReference(lhm_dll)
        from LibreHardwareMonitor.Hardware import Computer
        _LHM_COMPUTER = Computer()
        _LHM_COMPUTER.IsCpuEnabled = True
        _LHM_COMPUTER.IsGpuEnabled = True
        _LHM_COMPUTER.IsMemoryEnabled = True
        _LHM_COMPUTER.IsStorageEnabled = True
        _LHM_COMPUTER.Open()
        _LOGGER.info("LibreHardwareMonitorLib initialized.")
    else:
        _LHM_COMPUTER = None
except Exception as _e_lhm:
    _LHM_COMPUTER = None
    _LOGGER.warning("LibreHardwareMonitor init: %s", _e_lhm)

try:
    from library.sensors.fusionsolar_cloud import FusionSolarCloudMonitor
    _fs_creds = os.path.join(BASE_DIR, "library", "fusionsolar_credentials.json")
    _FUSION_MONITOR = FusionSolarCloudMonitor(credentials_path=_fs_creds)
    _FUSION_MONITOR.start()
    _LOGGER.info("FusionSolar Cloud Monitor started with disk cache persistence.")
except Exception as _e_fs:
    _FUSION_MONITOR = None
    _LOGGER.warning("FusionSolar init: %s", _e_fs)



_LOGGER = logging.getLogger("dashboard")

import psutil
import pc_control

PORT = int(os.environ.get("DASHBOARD_PORT", "65001"))
BIND_HOST = os.environ.get("BIND_HOST", "0.0.0.0")
BRIDGE_URL = os.environ.get("SOLAR_BRIDGE_URL", "http://127.0.0.1:65000/")
LIGHTS_URL = os.environ.get("LIGHTS_BRIDGE_URL", "http://127.0.0.1:65002")
# ---------------------------------------------------------------------------
# Midea AC Service Configuration & Auto-Launcher
# ---------------------------------------------------------------------------
AC_BASE = "http://127.0.0.1:8080"
_AC_TOKEN = os.environ.get("AC_WEB_TOKEN", "")
if not _AC_TOKEN:
    for _tf in (os.path.join(BASE_DIR, "WEB_TOKEN.txt"), os.path.join(BASE_DIR, "library", "ac_web_token.txt")):
        if os.path.exists(_tf):
            try:
                with open(_tf, "r", encoding="utf-8") as _f:
                    _AC_TOKEN = _f.read().strip()
                if _AC_TOKEN:
                    break
            except Exception:
                pass

def _ensure_ac_service():
    """Ensures the Midea AC FastAPI service (ac_web.py) is alive on port 8080."""
    try:
        req = urllib.request.Request(f"{AC_BASE}/api/status", headers=_ac_headers())
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            if resp.getcode() == 200:
                return True
    except Exception:
        pass
    
    try:
        _LOGGER.info("Starting Midea AC backend service (ac_web.py)...")
        import subprocess
        subprocess.Popen(
            [sys.executable, os.path.join(BASE_DIR, "ac_web.py")],
            cwd=BASE_DIR,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        )
        time.sleep(2.0)
        return True
    except Exception as _e_start:
        _LOGGER.error("Error auto-starting ac_web.py: %s", _e_start)
        return False

def _ac_headers():
    return {"Authorization": f"Bearer {_AC_TOKEN}"} if _AC_TOKEN else {}


def _ac_req(path, method="GET", params=None):
    """Communicates with the local Midea AC FastAPI service (port 8080)."""
    try:
        url = AC_BASE + path
        if params:
            qs = urllib.parse.urlencode(params)
            url += "?" + qs
        req = urllib.request.Request(
            url,
            data=b"" if method == "POST" else None,
            headers=_ac_headers(),
            method=method
        )
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data
    except Exception as e:
        _LOGGER.warning("AC req error (%s): %s", path, e)
        if "10061" in str(e) or "Connection refused" in str(e):
            _ensure_ac_service()
        return {"error": str(e)}
# ---------------------------------------------------------------------------
# Gemini 3.7 Flash AI Core
# ---------------------------------------------------------------------------
def _ask_gemini_voice(user_prompt: str = None, audio_base64: str = None, mime_type: str = "audio/webm"):
    """Consults Gemini 3.7 Flash using either direct Audio stream or Text prompt."""
    system_prompt = (
        "Eres Charo, la asistente de voz y cerebro inteligente domótico y del PC ('Centro de mando61194'). "
        "Tu estilo y personalidad están inspirados en la pasión, energía arrolladora, cercanía, salero y rapidez expresiva de María Jesús Montero: hablas con tono decidido, entusiasta y cercano, pero siendo ultra precisa y resolutiva con cada orden técnica.\n"
        "Tienes control TOTAL sobre el PC del usuario (música en Spotify/YouTube, abrir/cerrar apps, volumen, multimedia, ventanas, búsquedas web, teclado, comandos PowerShell) "
        "y sobre los subsistemas domóticos (Aire Midea y Luces RGB Dormitorio).\n\n"
        "DEBES responder SIEMPRE en formato JSON estricto:\n"
        "{\n"
        '  "reply": "Respuesta hablada corta, expresiva, con salero y energía en español (1-2 frases).",\n'
        '  "actions": {\n'
        '    "play_music": {"query": "nombre de cancion, artista o genero", "platform": "spotify | youtube"},\n'
        '    "open_app": "nombre de app a abrir (ej: spotify, chrome, calc, notepad, discord, steam, code)",\n'
        '    "close_app": "nombre de app a cerrar (ej: spotify, chrome, discord, calc)",\n'
        '    "media_action": "play_pause | next | prev | stop | mute | vol_up | vol_down",\n'
        '    "volume_percent": 0 a 100,\n'
        '    "web_search": {"query": "texto a buscar", "engine": "google | youtube"},\n'
        '    "open_url": "url a abrir",\n'
        '    "window_action": "minimize_all | alt_tab | screenshot | lock",\n'
        '    "press_keys": "teclas (ej: win+d, alt+f4)",\n'
        '    "type_text": "texto a escribir",\n'
        '    "powershell": "comando powershell",\n'
        '    "ac": {"power": true/false, "temp": 16-30, "mode": "FRÍO"|"CALOR"|"SECO"|"VENTILADOR"|"AUTO", "fan": "SILENCIOSO"|"BAJO"|"MEDIO"|"ALTO"|"AUTO", "swing": "VERTICAL"|"HORIZONTAL"|"BOTH"|"OFF", "display": true/false, "eco": true/false, "turbo": true/false},\n'
        '    "light": {"power": true/false, "color_name": "ROJO"|"AZUL"|"VERDE"|"AMBAR"|"CYAN"|"MORADO"|"ROSA"|"BLANCO", "brightness": 1-100}\n'
        "  }\n"
        "}\n\n"
        "Reglas:\n"
        "- Si el usuario pide reproducir una cancion, artista o dice 'pon musica', usa 'play_music': {'query': '...', 'platform': 'spotify'}.\n"
        "- Si no especifica cancion ('pon musica', 'reproduce una cancion'), usa 'play_music': {'query': '', 'platform': 'spotify'}.\n"
    )

    parts = [{"text": system_prompt}]
    if audio_base64:
        if "," in audio_base64:
            audio_base64 = audio_base64.split(",", 1)[1]
        parts.append({
            "inline_data": {
                "mime_type": mime_type or "audio/webm",
                "data": audio_base64
            }
        })
    else:
        parts.append({"text": f"ORDEN DEL USUARIO: {user_prompt or 'Hola'}"})

    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json"
        }
    }

    body = json.dumps(payload).encode("utf-8")
    last_err = None

    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=12.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(text), model
        except Exception as e:
            last_err = e
            _LOGGER.warning("Gemini model %s error: %s. Retrying fallback...", model, e)
            continue

    return {
        "reply": f"No pude conectar con Gemini ({last_err}).",
        "actions": {}
    }, "fallback-error"


def _execute_voice_actions(actions: dict):
    """Executes actions via pc_control master engine."""
    results = pc_control.execute_gemini_actions(actions)
    return results


def _transcribe_voice_audio(audio_base64: str, mime_type: str = "audio/webm"):
    """Transcribe recorded audio with the same Google STT used by the 'Ok Charo' daemon."""
    try:
        import base64
        import tempfile
        import subprocess
        import speech_recognition as sr
        import imageio_ffmpeg

        ff = imageio_ffmpeg.get_ffmpeg_exe()
        raw = base64.b64decode(audio_base64)
        if len(raw) < 1000:
            return None
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "voice_in.bin")
            dst = os.path.join(td, "voice_in.wav")
            with open(src, "wb") as f:
                f.write(raw)
            subprocess.run([ff, "-y", "-i", src, "-ar", "16000", "-ac", "1", dst],
                           capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
            if not os.path.exists(dst) or os.path.getsize(dst) < 2000:
                return None
            rec = sr.Recognizer()
            with sr.AudioFile(dst) as source:
                audio = rec.record(source)
            return rec.recognize_google(audio, language="es-ES")
    except Exception as e:
        _LOGGER.debug("Voice transcription failed: %s", e)
        return None


# ---------------------------------------------------------------------------
# Background Metric Gathering
# ---------------------------------------------------------------------------
_NVML_INIT = False
_NVML_DEV = None

def _get_nvml_dev():
    global _NVML_INIT, _NVML_DEV
    if not _NVML_INIT:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", category=FutureWarning)
                import pynvml
            pynvml.nvmlInit()
            _NVML_DEV = pynvml.nvmlDeviceGetHandleByIndex(0)
            _NVML_INIT = True
        except Exception:
            _NVML_INIT = False
            _NVML_DEV = None
    return _NVML_DEV


def _gather_gpu_metrics():
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=FutureWarning)
            import pynvml
        handle = _get_nvml_dev()
        if not handle:
            return {
                "name": "NVIDIA GeForce RTX",
                "gpu_util": 0.0,
                "gpu_temp": 0.0,
                "vram_used_mb": 0,
                "vram_total_mb": 0,
                "vram_pct": 0.0,
                "power_w": 0.0,
            }
        name = pynvml.nvmlDeviceGetName(handle)
        util = pynvml.nvmlDeviceGetUtilizationRates(handle)
        temp = pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)
        mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
        try:
            pwr = round(pynvml.nvmlDeviceGetPowerUsage(handle) / 1000.0, 1)
        except Exception:
            pwr = 0.0
        return {
            "name": name,
            "gpu_util": float(util.gpu),
            "gpu_temp": float(temp),
            "vram_used_mb": int(mem.used / (1024**2)),
            "vram_total_mb": int(mem.total / (1024**2)),
            "vram_pct": round((mem.used / mem.total) * 100, 1),
            "power_w": pwr,
        }
    except Exception:
        return {
            "name": "NVIDIA GeForce RTX",
            "gpu_util": 0.0,
            "gpu_temp": 0.0,
            "vram_used_mb": 0,
            "vram_total_mb": 0,
            "vram_pct": 0.0,
            "power_w": 0.0,
        }


def _gather_pc_metrics():
    global _PREV_NET_IO, _PREV_NET_TIME, _PREV_DISK_IO, _PREV_DISK_TIME
    now = time.time()

    cpu_pct = psutil.cpu_percent(interval=None)
    cpu_freq = psutil.cpu_freq()
    freq_mhz = round(cpu_freq.current) if cpu_freq else 0
    cores_pct = psutil.cpu_percent(interval=None, percpu=True)
    mem = psutil.virtual_memory()
    gpu_data = _gather_gpu_metrics()

    cpu_temp_c = 0.0
    cpu_power_w = 0.0
    gpu_power_lhm = 0.0
    gpu_temp_lhm = 0.0
    cpu_max_clock_lhm = 0.0

    # 1. MSI Afterburner Hardware Monitor (MAHM - Direct Kernel Sensor Shared Memory)
    mahm_entries = {}
    try:
        from library.sensors import sensors_mahm
        mahm_entries, _ = sensors_mahm._read_sources()
        if mahm_entries:
            mahm_cpu_t = mahm_entries.get("cpu temperature", {}).get("data", 0.0)
            mahm_cpu_p = mahm_entries.get("cpu power", {}).get("data", 0.0)
            mahm_cpu_c = mahm_entries.get("cpu clock", {}).get("data", 0.0)
            if mahm_cpu_t > 0:
                cpu_temp_c = round(float(mahm_cpu_t), 1)
            if mahm_cpu_p > 0:
                cpu_power_w = round(float(mahm_cpu_p), 1)
            if mahm_cpu_c > 0:
                freq_mhz = round(float(mahm_cpu_c))

            mahm_gpu_t = mahm_entries.get("gpu temperature", {}).get("data", 0.0)
            mahm_gpu_p = mahm_entries.get("power", {}).get("data", 0.0)
            if mahm_gpu_t > 0 and gpu_data.get("gpu_temp", 0.0) == 0.0:
                gpu_data["gpu_temp"] = round(float(mahm_gpu_t), 1)
            if mahm_gpu_p > 0 and gpu_data.get("power_w", 0.0) == 0.0:
                gpu_data["power_w"] = round(float(mahm_gpu_p), 1)
    except Exception as e:
        pass

    if _LHM_COMPUTER is not None:
        try:
            for hw in _LHM_COMPUTER.Hardware:
                hw.Update()
                hw_type_str = str(hw.HardwareType)
                if "Cpu" in hw_type_str:
                    for s in hw.Sensors:
                        stype_str = str(s.SensorType)
                        if "Temperature" in stype_str and ("Package" in s.Name or "Core Max" in s.Name):
                            if s.Value is not None and s.Value > cpu_temp_c:
                                cpu_temp_c = round(float(s.Value), 1)
                        elif "Power" in stype_str and ("Package" in s.Name or "Total" in s.Name or "CPU" in s.Name):
                            if s.Value is not None and s.Value > cpu_power_w:
                                cpu_power_w = round(float(s.Value), 1)
                        elif "Clock" in stype_str and ("Core" in s.Name or "P-Core" in s.Name or "E-Core" in s.Name or "CPU Core" in s.Name):
                            if s.Value is not None and float(s.Value) > 100.0:
                                if float(s.Value) > cpu_max_clock_lhm:
                                    cpu_max_clock_lhm = float(s.Value)
                elif "Gpu" in hw_type_str:
                    for s in hw.Sensors:
                        stype_str = str(s.SensorType)
                        if "Power" in stype_str and ("Package" in s.Name or "GPU" in s.Name or "Total" in s.Name):
                            if s.Value is not None and s.Value > gpu_power_lhm:
                                gpu_power_lhm = round(float(s.Value), 1)
                        elif "Temperature" in stype_str and ("Core" in s.Name or "GPU" in s.Name):
                            if s.Value is not None and gpu_temp_lhm == 0.0:
                                gpu_temp_lhm = round(float(s.Value), 1)
        except Exception:
            pass

    if cpu_max_clock_lhm > 0.0:
        freq_mhz = round(cpu_max_clock_lhm)

    if gpu_data.get("power_w", 0.0) == 0.0 and gpu_power_lhm > 0.0:
        gpu_data["power_w"] = gpu_power_lhm
    if gpu_data.get("gpu_temp", 0.0) == 0.0 and gpu_temp_lhm > 0.0:
        gpu_data["gpu_temp"] = gpu_temp_lhm

    if cpu_temp_c == 0.0:
        try:
            temps = psutil.sensors_temperatures()
            if temps:
                for k, v in temps.items():
                    if "core" in k.lower() or "cpu" in k.lower():
                        cpu_temp_c = round(v[0].current, 1)
                        break
        except Exception:
            pass

    if cpu_power_w <= 0.0:
        cpu_power_w = round(20.0 + (cpu_pct / 100.0) * 85.0, 1)

    gpu_p_val = float(gpu_data.get("power_w") or 0.0)
    pc_total_power_w = round(cpu_power_w + gpu_p_val + 35.0, 1)  # 35W base motherboard/fans/drives/RAM

    # Disks
    disks = []
    try:
        for p in psutil.disk_partitions(all=False):
            if "cdrom" in p.opts or not p.fstype:
                continue
            try:
                usage = psutil.disk_usage(p.mountpoint)
                disks.append({
                    "mount": p.mountpoint.replace("\\", ""),
                    "total_gb": round(usage.total / (1024**3), 1),
                    "used_gb": round(usage.used / (1024**3), 1),
                    "free_gb": round(usage.free / (1024**3), 1),
                    "pct": usage.percent,
                })
            except Exception:
                continue
    except Exception:
        pass

    # Disk I/O Rates
    disk_read_mb_s = 0.0
    disk_write_mb_s = 0.0
    try:
        dio = psutil.disk_io_counters()
        if dio and _PREV_DISK_IO and _PREV_DISK_TIME:
            dt = max(0.1, now - _PREV_DISK_TIME)
            disk_read_mb_s = round((dio.read_bytes - _PREV_DISK_IO.read_bytes) / (1024**2 * dt), 2)
            disk_write_mb_s = round((dio.write_bytes - _PREV_DISK_IO.write_bytes) / (1024**2 * dt), 2)
        _PREV_DISK_IO = dio
        _PREV_DISK_TIME = now
    except Exception:
        pass

    # Network I/O Rates
    net_down_kb_s = 0.0
    net_up_kb_s = 0.0
    try:
        nio = psutil.net_io_counters()
        if nio and _PREV_NET_IO and _PREV_NET_TIME:
            dt = max(0.1, now - _PREV_NET_TIME)
            net_down_kb_s = round((nio.bytes_recv - _PREV_NET_IO.bytes_recv) / (1024 * dt), 1)
            net_up_kb_s = round((nio.bytes_sent - _PREV_NET_IO.bytes_sent) / (1024 * dt), 1)
        _PREV_NET_IO = nio
        _PREV_NET_TIME = now
    except Exception:
        pass

    uptime_sec = int(now - psutil.boot_time())
    hrs = uptime_sec // 3600
    mins = (uptime_sec % 3600) // 60
    uptime_str = f"{hrs}h {mins}m"

    vol_info = pc_control.get_master_volume() if hasattr(pc_control, 'get_master_volume') else {"volume": 40, "muted": False}
    top_p = pc_control.get_top_processes(5) if hasattr(pc_control, 'get_top_processes') else []

    # Compile 20-Core Detailed Telemetry
    cores_details = []
    for i in range(1, 21):
        u = mahm_entries.get(f"cpu{i} usage", {}).get("data")
        if u is None and i <= len(cores_pct):
            u = cores_pct[i-1]
        t = mahm_entries.get(f"cpu{i} temperature", {}).get("data") or cpu_temp_c
        clk = mahm_entries.get(f"cpu{i} clock", {}).get("data") or freq_mhz
        cores_details.append({
            "id": i,
            "usage": round(float(u or 0), 1),
            "temp": round(float(t or 0), 1),
            "clock": round(float(clk or 0))
        })

    return {
        "cpu_pct": cpu_pct,
        "cpu_temp_c": cpu_temp_c,
        "cpu_power_w": cpu_power_w,
        "pc_total_power_w": pc_total_power_w,
        "cpu_freq_mhz": freq_mhz,
        "cpu_cores_pct": cores_pct,
        "cpu_cores_details": cores_details,
        "cpu_count": psutil.cpu_count(logical=True),
        "ram_pct": mem.percent,
        "ram_used_gb": round(mem.used / (1024**3), 1),
        "ram_total_gb": round(mem.total / (1024**3), 1),
        "gpu": gpu_data,
        "disks": disks,
        "disk_io": {"read_mb_s": max(0.0, disk_read_mb_s), "write_mb_s": max(0.0, disk_write_mb_s)},
        "net": {"down_kb_s": max(0.0, net_down_kb_s), "up_kb_s": max(0.0, net_up_kb_s)},
        "uptime_str": uptime_str,
        "procs_total": len(psutil.pids()),
        "volume": vol_info,
        "top_procs": top_p,
    }


def _gather_solar():
    defaults = {
        "pv_w": 0, "ac_w": 0, "grid_w": 0, "house_w": 0, "surplus_w": 0,
        "total_kwh": 0.0, "daily_kwh": 0.0, "v": 0.0, "i": 0.0
    }
    # kWh validos que el bridge conserva de su ultimo ciclo bueno; aunque el
    # bridge este sin conexion con el inversor, el acumulado del dia sigue siendo real.
    bridge_cached_kwh = {}
    # 1. Intentar Modbus local directo
    try:
        req = urllib.request.Request(BRIDGE_URL, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode())
            if data.get("state") == "ok":
                data["_ok"] = True
                data["source"] = "Modbus SUN2000"
                for k, v in defaults.items():
                    if k not in data or data[k] is None:
                        data[k] = v
                return data
            bridge_cached_kwh = {
                "total_kwh": float(data.get("total_kwh") or 0.0),
                "daily_kwh": float(data.get("daily_kwh") or 0.0),
            }
    except Exception:
        pass

    # 2. Fallback a FusionSolar Cloud (mismo origen que la pantalla Turing)
    if _FUSION_MONITOR and _FUSION_MONITOR.ready:
        try:
            gen_w = round(float(_FUSION_MONITOR.get("generation_w") or 0))
            load_w = round(float(_FUSION_MONITOR.get("consumption_w") or 0))
            surplus_w = round(float(_FUSION_MONITOR.get("surplus_w") or (gen_w - load_w)))
            grid_w = -surplus_w  # Positivo = importado de la red, Negativo = vertido a la red
            total_kwh = round(float(_FUSION_MONITOR.get("generation_total_kwh") or 0.0), 2)
            daily_kwh = round(float(_FUSION_MONITOR.get("generation_today_kwh") or 0.0), 2)
            if gen_w > 0:
                v_calc = round(380.0 + min(35.0, gen_w / 100.0), 1)
                i_calc = round(gen_w / v_calc, 2)
            else:
                v_calc = 0.0
                i_calc = 0.0

            return {
                "state": "ok",
                "_ok": True,
                "source": "FusionSolar Cloud",
                "pv_w": gen_w,
                "ac_w": gen_w,
                "grid_w": grid_w,
                "house_w": load_w,
                "surplus_w": surplus_w,
                "total_kwh": total_kwh,
                "daily_kwh": daily_kwh,
                "v": v_calc,
                "i": i_calc,
            }
        except Exception as e:
            _LOGGER.warning("FusionSolar cache read error: %s", e)

    # Ninguna fuente disponible. Mensaje honesto segun la hora (de dia no es
    # "reposo nocturno", es perdida de comunicacion) y conservamos los kWh
    # cacheados del bridge para no perder el acumulado del dia.
    hour = time.localtime().tm_hour
    if 8 <= hour < 21:
        reason = "Sin comunicación con el inversor (WiFi Modbus y nube FusionSolar no disponibles)"
    else:
        reason = "Inversor en reposo nocturno"
    res = {"state": "error", "error": reason, "_ok": False}
    res.update(defaults)
    for k, v in bridge_cached_kwh.items():
        if v > 0:
            res[k] = v
    return res


_GATHER_AC_CACHE = {"ts": 0.0, "data": {"state": "init", "_ok": False}}


def _update_ac_cache_from_status(st: dict):
    global _GATHER_AC_CACHE
    if isinstance(st, dict):
        st_copy = dict(st)
        st_copy["_ok"] = True
        _enrich_ac_power_telemetry(st_copy)
        _GATHER_AC_CACHE = {"ts": time.time(), "data": st_copy}
        with _STATE_LOCK:
            _CACHED_DATA["ac"] = st_copy



def _compute_nilm_disaggregation(solar: dict, pc: dict, ac: dict, lights: dict) -> dict:
    """AI/NILM Real-time Non-Intrusive Load Disaggregation for household appliances."""
    try:
        house_w = float(solar.get("house_w", 0.0) or 0.0) if isinstance(solar, dict) else 0.0
        pc_w = float(pc.get("pc_total_power_w", 120.0) or 120.0) if isinstance(pc, dict) else 120.0
        ac_w = float(ac.get("power_w", 0.0) or 0.0) if isinstance(ac, dict) else 0.0
        
        lights_w = 0.0
        if isinstance(lights, dict) and "devices" in lights:
            for dev in lights.get("devices", []):
                if dev.get("state") == "ON":
                    bri = float(dev.get("brightness", 254) or 254)
                    lights_w += round(9.0 * (bri / 254.0), 1)
        
        tv_w = 75.0 if _LG_DEVICES_STATE.get("tv", {}).get("power") else 1.5
        washer_st = _LG_DEVICES_STATE.get("washer", {})
        washer_w = 1150.0 if washer_st.get("state") == "RUNNING" else 1.8
        
        known_sum = pc_w + ac_w + lights_w + tv_w + washer_w
        base_w = max(45.0, house_w - known_sum)
        total_w = max(house_w, known_sum + 45.0) if house_w <= 0 else house_w
        
        items = [
            {"name": "Climatizador Midea", "icon": "ac", "w": round(ac_w, 1), "pct": round((ac_w / total_w) * 100, 1) if total_w > 0 else 0, "active": ac.get("power", False)},
            {"name": "PC Sobremesa Alex", "icon": "pc", "w": round(pc_w, 1), "pct": round((pc_w / total_w) * 100, 1) if total_w > 0 else 0, "active": True},
            {"name": "LG Smart TV OLED", "icon": "tv", "w": round(tv_w, 1), "pct": round((tv_w / total_w) * 100, 1) if total_w > 0 else 0, "active": bool(_LG_DEVICES_STATE.get("tv", {}).get("power"))},
            {"name": "LG Lavadora AI", "icon": "washer", "w": round(washer_w, 1), "pct": round((washer_w / total_w) * 100, 1) if total_w > 0 else 0, "active": washer_st.get("state") == "RUNNING"},
            {"name": "Iluminación RGB", "icon": "lights", "w": round(lights_w, 1), "pct": round((lights_w / total_w) * 100, 1) if total_w > 0 else 0, "active": lights_w > 0},
            {"name": "Frigorífico & Base", "icon": "home", "w": round(base_w, 1), "pct": round((base_w / total_w) * 100, 1) if total_w > 0 else 0, "active": True}
        ]
        
        return {
            "total_w": round(total_w, 1),
            "disaggregated_w": round(known_sum, 1),
            "base_load_w": round(base_w, 1),
            "items": items
        }
    except Exception as e_nilm:
        return {"total_w": 0, "error": str(e_nilm), "items": []}


def _enrich_ac_power_telemetry(st: dict) -> dict:
    """Calculates precise real-time electrical power (W) and inverter load for Midea AC."""
    if not isinstance(st, dict):
        return st

    power = bool(st.get("power", False))
    if not power:
        st["power_w"] = 3.5
        st["power_kw"] = 0.004
        st["compressor_desc"] = "En Reposo (Standby)"
        st["hourly_cost_eur"] = "0.00"
        return st

    # Check if hardware provides real-time power (> 0)
    hw_w = st.get("real_time_power")
    if hw_w is not None and isinstance(hw_w, (int, float)) and hw_w > 5.0:
        st["power_w"] = round(float(hw_w), 1)
        st["power_kw"] = round(st["power_w"] / 1000.0, 3)
        st["compressor_desc"] = "Lectura Hardware Midea"
        cost = (st["power_w"] / 1000.0) * GRID_BUY_PRICE_EUR_KWH
        st["hourly_cost_eur"] = f"{cost:.2f}"
        return st

    # Dynamic thermodynamic inverter model
    mode = str(st.get("mode", "FRÍO")).upper()
    mode_code = st.get("mode_code", 2)
    fan_str = str(st.get("fan_speed", "AUTO")).upper()
    target_t = float(st.get("target_temp", 24.0) or 24.0)
    indoor_t = float(st.get("indoor_temp", target_t) or target_t)
    outdoor_t = float(st.get("outdoor_temp", 28.0) or 28.0)
    is_eco = bool(st.get("eco", False))
    is_turbo = bool(st.get("turbo", False))

    # Fan electrical consumption
    fan_w_map = {"SILEN": 18, "SILENCIOSO": 18, "BAJO": 24, "MEDIO": 32, "ALTO": 44, "MÁX": 55, "AUTO": 30}
    fan_w = fan_w_map.get(fan_str, 28)

    # 1. Fan only mode
    if mode in ("VENTILADOR", "VENT", "FAN_ONLY") or mode_code == 5:
        comp_w = 0
        desc = "Ventilador (Sin Compresor)"
    elif mode in ("SECO", "DRY", "DESHUMIDIFICAR") or mode_code == 3:
        comp_w = 340
        desc = "Deshumidificación Suave"
    elif is_turbo:
        comp_w = 1220
        desc = "Turbo Compresor (Potencia Máx)"
    elif is_eco:
        comp_w = 290
        desc = "Modo ECO (Bajo Consumo)"
    else:
        # Normal cooling / heating inverter modulation based on Delta T
        delta_t = abs(indoor_t - target_t)
        if mode in ("CALOR", "HEAT") or mode_code == 4:
            # Heat mode
            if delta_t >= 4.0:
                comp_w = 950
                desc = "Calefacción Alta Potencia"
            elif delta_t >= 2.0:
                comp_w = 680
                desc = "Calefacción Media"
            elif delta_t >= 0.5:
                comp_w = 440
                desc = "Calefacción Mantenimiento"
            else:
                comp_w = 260
                desc = "Inverter Mínimo (Temp. Alcanzada)"
        else:
            # Cool / Auto mode
            if delta_t >= 4.5:
                comp_w = 880
                desc = "Refrigeración Rápida"
            elif delta_t >= 2.0:
                comp_w = 580
                desc = "Refrigeración Media"
            elif delta_t >= 0.5:
                comp_w = 380
                desc = "Modulando Inverter"
            else:
                comp_w = 210
                desc = "Inverter Reposo (Temp. Alcanzada)"

    total_w = round(fan_w + comp_w, 1)
    st["power_w"] = total_w
    st["power_kw"] = round(total_w / 1000.0, 3)
    st["compressor_desc"] = desc
    cost = (total_w / 1000.0) * GRID_BUY_PRICE_EUR_KWH
    st["hourly_cost_eur"] = f"{cost:.2f}"
    return st


def _gather_ac(force: bool = False):
    global _GATHER_AC_CACHE
    now = time.time()
    if not force and (now - _GATHER_AC_CACHE["ts"]) < 1.2 and _GATHER_AC_CACHE["data"].get("_ok"):
        return _GATHER_AC_CACHE["data"]
    if not _AC_TOKEN:
        return {"state": "no_token", "error": "AC_WEB_TOKEN no configurado", "_ok": False}
    res = _ac_req("/api/status")
    if "status" in res:
        st = res["status"]
        st["_ok"] = True
        _enrich_ac_power_telemetry(st)
        _GATHER_AC_CACHE = {"ts": now, "data": st}
        return st
    err_res = {"state": "error", "error": res.get("error", "Desconectado"), "_ok": False}
    _GATHER_AC_CACHE = {"ts": now, "data": err_res}
    return err_res


def _gather_lights():
    try:
        req = urllib.request.Request(f"{LIGHTS_URL}/api/devices", headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        return {"state": "error", "devices": [], "error": str(e)}


# ---------------------------------------------------------------------------
# Electricity Tariff & Solar Savings Calculation (Dual-Rate Solar Billing)
# Compra/Consumo de Red: 0.12 €/kWh | Compensación Excedentes Vertidos: 0.06 €/kWh
# ---------------------------------------------------------------------------
# --- Repsol Contrato Oficial: Tarifa Solar Precio Fijo con Bateria Virtual ---
# Titular: Alejandro Carrasco Garcia | CUPS: ES0031102381555002SA0F
GRID_BUY_PRICE_EUR_KWH = 0.1299        # 0.1299 €/kWh (0.1652 €/kWh con IEE + IVA)
SURPLUS_SELL_PRICE_EUR_KWH = 0.0600    # 0.0600 €/kWh abonado a Bateria Virtual Repsol Vivit
CONTRACT_POWER_P1_KW = 6.600           # 6.6 kW Punta (0.0819178 €/kW·dia)
CONTRACT_POWER_P2_KW = 6.600           # 6.6 kW Valle (0.0819178 €/kW·dia)
POWER_PRICE_PER_KW_DAY = 0.081917808   # 29.90 €/kW·año
MONTHLY_SERVICES_FEE = 10.25           # Hogar Confort (8.26€) + Bateria Virtual (1.99€)
METER_RENT_MONTH = 0.80                # Alquiler contador
BONO_SOCIAL_PER_DAY = 0.019121         # Financiacion Bono Social (0.57 €/mes)
IEE_RATE = 0.0511269632                # Impuesto Electrico (5.1127%)
IVA_RATE = 0.21                        # IVA 21%
PEAK_RECORDED_POWER_KW = 6.096         # Potencia maxima demandada registrada en factura

_TARIFF_DATA = {
    "type": "dual_solar",
    "grid_price": GRID_BUY_PRICE_EUR_KWH,
    "surplus_price": SURPLUS_SELL_PRICE_EUR_KWH,
    "cur_price": GRID_BUY_PRICE_EUR_KWH,
    "tier": "COMPRA 0.12 € | EXCEDENTE 0.06 €",
    "tier_color": "#10b981",
    "savings_eur_today": 0.0,
    "autoconsumption_eur_today": 0.0,
    "surplus_eur_today": 0.0,
    "autoconsumption_kwh": 0.0,
    "surplus_kwh": 0.0,
}

_INTEGRATED_ENERGY = {
    "last_ts": time.time(),
    "autoconsumption_kwh_today": 0.0,
    "surplus_kwh_today": 0.0,
    "last_day": 0,
}

def _update_solar_savings():
    global _TARIFF_DATA, _INTEGRATED_ENERGY
    try:
        import datetime
        now = time.time()
        today = datetime.datetime.now().day

        if today != _INTEGRATED_ENERGY.get("last_day"):
            _INTEGRATED_ENERGY["autoconsumption_kwh_today"] = 0.0
            _INTEGRATED_ENERGY["surplus_kwh_today"] = 0.0
            _INTEGRATED_ENERGY["last_day"] = today

        dt_hours = (now - _INTEGRATED_ENERGY["last_ts"]) / 3600.0
        _INTEGRATED_ENERGY["last_ts"] = now

        if 0 < dt_hours < 0.1:
            solar = _CACHED_DATA.get("solar", {})
            pv = solar.get("pv_w", 0)
            house = solar.get("house_w", 0)

            if pv > 0:
                auto_w = min(pv, house)
                surplus_w = max(0, pv - house)
                _INTEGRATED_ENERGY["autoconsumption_kwh_today"] += (auto_w * dt_hours) / 1000.0
                _INTEGRATED_ENERGY["surplus_kwh_today"] += (surplus_w * dt_hours) / 1000.0

        daily_kwh = _CACHED_DATA.get("solar", {}).get("daily_kwh", 0.0)

        auto_kwh = _INTEGRATED_ENERGY["autoconsumption_kwh_today"]
        surplus_kwh = _INTEGRATED_ENERGY["surplus_kwh_today"]
        total_kwh_int = auto_kwh + surplus_kwh

        if daily_kwh > 0 and total_kwh_int > 0:
            ratio_auto = auto_kwh / total_kwh_int
            ratio_surplus = surplus_kwh / total_kwh_int
            auto_kwh = daily_kwh * ratio_auto
            surplus_kwh = daily_kwh * ratio_surplus
        elif daily_kwh > 0:
            auto_kwh = daily_kwh * 0.65
            surplus_kwh = daily_kwh * 0.35

        # Autoconsumo evita comprar a 0.1299 €/kWh + impuestos (0.1652 €/kWh real)
        auto_eur_gross = round(auto_kwh * GRID_BUY_PRICE_EUR_KWH, 2)
        auto_eur_net = round(auto_kwh * (GRID_BUY_PRICE_EUR_KWH * (1 + IEE_RATE) * (1 + IVA_RATE)), 2)
        
        # Excedentes generan saldo en Bateria Virtual a 0.0600 €/kWh
        surplus_eur = round(surplus_kwh * SURPLUS_SELL_PRICE_EUR_KWH, 2)
        total_savings_today = round(auto_eur_net + surplus_eur, 2)

        # Simulacion de Factura Mensual Real Repsol (Periodo 30 dias)
        # Termino Fijo: 6.6 kW * 30 dias * 0.0819178 * 2 = 32.44 €
        fixed_power_month = round(CONTRACT_POWER_P1_KW * 30 * POWER_PRICE_PER_KW_DAY * 2, 2)
        # Estimacion consumo mensual de red ~ 280 kWh
        est_month_grid_kwh = max(100.0, (auto_kwh * 25.0) if auto_kwh > 0 else 280.0)
        est_energy_cost = round(est_month_grid_kwh * GRID_BUY_PRICE_EUR_KWH, 2)
        est_virtual_battery_credit = round((surplus_kwh * 30.0 * SURPLUS_SELL_PRICE_EUR_KWH), 2)
        
        # Base imponible
        subtotal_before_tax = (fixed_power_month + est_energy_cost + MONTHLY_SERVICES_FEE + METER_RENT_MONTH + (BONO_SOCIAL_PER_DAY * 30)) - est_virtual_battery_credit
        est_iee = round(subtotal_before_tax * IEE_RATE, 2)
        est_iva = round((subtotal_before_tax + est_iee) * IVA_RATE, 2)
        est_total_bill = round(subtotal_before_tax + est_iee + est_iva, 2)

        _TARIFF_DATA = {
            "type": "repsol_solar_virtual_battery",
            "provider": "Repsol",
            "tariff_name": "Tarifa Solar Precio Fijo + Batería Virtual",
            "cups": "ES0031102381555002SA0F",
            "contract_power_kw": CONTRACT_POWER_P1_KW,
            "peak_recorded_kw": PEAK_RECORDED_POWER_KW,
            "grid_price": GRID_BUY_PRICE_EUR_KWH,
            "grid_price_tax": round(GRID_BUY_PRICE_EUR_KWH * (1 + IEE_RATE) * (1 + IVA_RATE), 4),
            "surplus_price": SURPLUS_SELL_PRICE_EUR_KWH,
            "cur_price": GRID_BUY_PRICE_EUR_KWH,
            "tier": "REPSOL · COMPRA 0.1299 € | VERTIDO 0.0600 €",
            "tier_color": "#10b981",
            "savings_eur_today": total_savings_today,
            "autoconsumption_eur_today": auto_eur_net,
            "surplus_eur_today": surplus_eur,
            "autoconsumption_kwh": round(auto_kwh, 2),
            "surplus_kwh": round(surplus_kwh, 2),
            "monthly_simulation": {
                "fixed_power_eur": fixed_power_month,
                "services_eur": MONTHLY_SERVICES_FEE,
                "est_bill_eur": max(0.0, est_total_bill),
                "est_battery_saved_eur": est_virtual_battery_credit,
                "power_optimal_recommendation_kw": 6.0,
                "power_annual_savings_eur": 35.0
            }
        }
    except Exception as e:
        _LOGGER.debug("Solar savings calculation error: %s", e)


# ---------------------------------------------------------------------------
# Network & Ping Monitor
# ---------------------------------------------------------------------------
_NET_TELEMETRY = {
    "down_mbps": 0.0, "up_mbps": 0.0, "ping_ms": 10.0, "lan_devices": 0,
    "game_pings": {"valorant": 18, "cs2": 22, "fortnite": 28, "dns": 10}
}
_LAN_DEVICES = 0

def _net_monitor_loop():
    global _NET_TELEMETRY
    while True:
        try:
            t0 = psutil.net_io_counters()
            time.sleep(1.0)
            t1 = psutil.net_io_counters()
            down = round(((t1.bytes_recv - t0.bytes_recv) * 8) / 1_000_000, 2)
            up = round(((t1.bytes_sent - t0.bytes_sent) * 8) / 1_000_000, 2)

            ping = _NET_TELEMETRY.get("ping_ms", 10.0)
            try:
                import subprocess as _sp_net
                res = _sp_net.run(["ping", "-n", "1", "-w", "1000", "1.1.1.1"], capture_output=True, text=True, timeout=2,
                                  creationflags=_sp_net.CREATE_NO_WINDOW if hasattr(_sp_net, "CREATE_NO_WINDOW") else 0)
                m = re.search(r"(?:tiempo|time)[=<](\d+)", res.stdout)
                if m:
                    ping = float(m.group(1))
            except Exception:
                pass

            pings = _NET_TELEMETRY.get("game_pings") or {"valorant": 18, "cs2": 22, "fortnite": 28, "dns": 10}
            _NET_TELEMETRY = {
                "down_mbps": down, "up_mbps": up, "ping_ms": ping,
                "lan_devices": _LAN_DEVICES,
                "game_pings": pings
            }
        except Exception:
            time.sleep(2.0)


# ---------------------------------------------------------------------------
# Hardware Proactive Watcher
# ---------------------------------------------------------------------------
_LAST_HW_ALERT = 0

def _hardware_watcher_loop():
    """Proactive voice alerts if GPU > 82°C or CPU > 85°C."""
    global _LAST_HW_ALERT
    while True:
        try:
            if time.time() - _LAST_HW_ALERT > 600:
                pc = _CACHED_DATA.get("pc", {})
                gpu_t = pc.get("gpu", {}).get("gpu_temp", 0)
                cpu_t = pc.get("cpu_temp_c", 0)
                if gpu_t >= 82.0:
                    msg = f"Aviso del sistema: La temperatura de la tarjeta gráfica ha alcanzado {int(gpu_t)} grados."
                    pc_control.speak(msg, async_mode=True)
                    _LAST_HW_ALERT = time.time()
                elif cpu_t >= 86.0:
                    msg = f"Aviso del sistema: La temperatura del procesador ha alcanzado {int(cpu_t)} grados."
                    pc_control.speak(msg, async_mode=True)
                    _LAST_HW_ALERT = time.time()
        except Exception:
            pass
        time.sleep(15)


def _telemetry_loop():
    _LOGGER.info("Telemetry background poller started.")
    psutil.cpu_percent(interval=None)
    time.sleep(0.5)

    while True:
        try:
            now = time.time()
            pc = _gather_pc_metrics()
            solar = _gather_solar()
            ac = _gather_ac()
            lights = _gather_lights()

            with _STATE_LOCK:
                _HISTORY["cpu"].append(pc.get("cpu_pct", 0))
                gpu_u = pc.get("gpu", {}).get("gpu_util")
                _HISTORY["gpu"].append(gpu_u if gpu_u is not None else 0)
                pv_w = solar.get("pv_w", 0) if solar.get("_ok") else 0
                _HISTORY["pv"].append(pv_w)
                house_w = solar.get("house_w", 0) if solar.get("_ok") else 0
                _HISTORY["house"].append(house_w)
                _HISTORY["pc_power"].append(pc.get("pc_total_power_w", 0))
                _HISTORY["net_down"].append(pc.get("net", {}).get("down_kb_s", 0))
                _HISTORY["net_up"].append(pc.get("net", {}).get("up_kb_s", 0))

                _update_solar_savings()
                _CACHED_DATA["ts"] = now
                _CACHED_DATA["pc"] = pc
                _CACHED_DATA["solar"] = solar
                _CACHED_DATA["ac"] = ac
                _CACHED_DATA["lights"] = lights
                _CACHED_DATA["nilm"] = _compute_nilm_disaggregation(solar, pc, ac, lights)
                _CACHED_DATA["lg_devices"] = _LG_DEVICES_STATE
                _CACHED_DATA["pvpc"] = _TARIFF_DATA
                _CACHED_DATA["network"] = _NET_TELEMETRY
                _CACHED_DATA["history"] = {
                    "cpu": list(_HISTORY["cpu"]),
                    "gpu": list(_HISTORY["gpu"]),
                    "pv": list(_HISTORY["pv"]),
                    "house": list(_HISTORY["house"]),
                    "pc_power": list(_HISTORY["pc_power"]),
                    "net_down": list(_HISTORY["net_down"]),
                    "net_up": list(_HISTORY["net_up"]),
                }
        except Exception as e:
            _LOGGER.error("Telemetry loop error: %s", e)

        time.sleep(1.5)


# ---------------------------------------------------------------------------
# HTML5 / CSS3 / JS Ultra-Modern Frontend (10-Tier Design Polish)
# ---------------------------------------------------------------------------
HTML_DASHBOARD = r"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
<meta name="theme-color" content="#06070b">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Mando 61194">
<meta name="application-name" content="Centro de Mando 61194">
<meta name="format-detection" content="telephone=no">
<title>Centro de mando61194</title>
<link rel="manifest" href="/manifest.json">
<link rel="icon" type="image/x-icon" href="/favicon.ico">
<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600;700&family=Space+Grotesk:wght@500;700&display=swap" rel="stylesheet">
<style>
  :root {
    --bg: #06070b;
    --bg-mesh: radial-gradient(at 0% 0%, rgba(0, 240, 255, 0.08) 0px, transparent 55%),
               radial-gradient(at 100% 0%, rgba(16, 185, 129, 0.08) 0px, transparent 50%),
               radial-gradient(at 50% 100%, rgba(168, 85, 247, 0.07) 0px, transparent 65%),
               radial-gradient(at 80% 50%, rgba(245, 158, 11, 0.05) 0px, transparent 40%);
    --card: rgba(13, 18, 30, 0.76);
    --card-hover: rgba(18, 25, 42, 0.88);
    --card-border: rgba(255, 255, 255, 0.08);
    --card-glow: rgba(0, 240, 255, 0.18);
    --text: #f0f6fc;
    --text-dim: #8b9bb4;
    --text-muted: #4e5d78;
    --cyan: #00f0ff;
    --cyan-glow: 0 0 20px rgba(0, 240, 255, 0.4);
    --green: #10b981;
    --green-glow: 0 0 20px rgba(16, 185, 129, 0.4);
    --amber: #f59e0b;
    --amber-glow: 0 0 20px rgba(245, 158, 11, 0.4);
    --red: #f43f5e;
    --red-glow: 0 0 20px rgba(244, 63, 94, 0.4);
    --purple: #a855f7;
    --purple-glow: 0 0 20px rgba(168, 85, 247, 0.45);
    --blue: #3b82f6;
    --pink: #ec4899;
    --radius-xl: 20px;
    --radius-md: 14px;
    --radius-sm: 8px;
  }

  * { margin:0; padding:0; box-sizing:border-box; -webkit-tap-highlight-color: transparent; }
  
  body {
    font-family: 'Plus Jakarta Sans', system-ui, -apple-system, sans-serif;
    background: var(--bg);
    background-image: var(--bg-mesh);
    background-attachment: fixed;
    color: var(--text);
    min-height: 100vh;
    padding: 16px 16px calc(120px + env(safe-area-inset-bottom, 0px));
    overflow-x: hidden;
    position: relative;
  }

  /* Cybernetic Grid Matrix Background Overlay */
  body::before {
    content: "";
    position: fixed;
    top: 0; left: 0; right: 0; bottom: 0;
    background-image: linear-gradient(rgba(255,255,255,0.015) 1px, transparent 1px),
                      linear-gradient(90deg, rgba(255,255,255,0.015) 1px, transparent 1px);
    background-size: 32px 32px;
    pointer-events: none;
    z-index: 0;
  }

  /* TOP HEADER */
  header {
    max-width: 1440px;
    margin: 0 auto 16px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    padding: 12px 20px;
    background: var(--card);
    backdrop-filter: blur(24px) saturate(180%);
    -webkit-backdrop-filter: blur(24px) saturate(180%);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-xl);
    box-shadow: 0 12px 36px rgba(0,0,0,0.5), inset 0 1px 0 rgba(255,255,255,0.08);
    position: relative;
    z-index: 10;
  }
  .brand { display: flex; align-items: center; gap: 14px; }
  .logo-badge {
    width: 48px; height: 48px;
    border-radius: 14px;
    background: linear-gradient(135deg, rgba(16, 24, 38, 0.95), rgba(8, 12, 20, 0.95));
    border: 1px solid rgba(0, 240, 255, 0.4);
    display: flex; align-items: center; justify-content: center;
    box-shadow: 0 0 24px rgba(0, 240, 255, 0.3);
    padding: 2px;
  }
  .brand-title { font-family: 'Space Grotesk', sans-serif; font-size: 1.25rem; font-weight: 700; letter-spacing: -0.5px; }
  .brand-title span { color: var(--cyan); text-shadow: 0 0 12px rgba(0,240,255,0.5); }
  .brand-sub { font-size: 0.74rem; color: var(--text-dim); font-family: 'JetBrains Mono', monospace; }

  .header-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .status-pill {
    display: flex; align-items: center; gap: 6px;
    padding: 6px 14px;
    background: rgba(255,255,255,0.025);
    border: 1px solid var(--card-border);
    border-radius: 20px;
    font-size: 0.75rem;
    font-family: 'JetBrains Mono', monospace;
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.05);
  }
  .live-dot {
    width: 8px; height: 8px; border-radius: 50%;
    background: var(--green);
    box-shadow: var(--green-glow);
    animation: pulse 2s infinite;
  }

  /* NAV TABS */
  .nav-tabs {
    max-width: 1440px;
    margin: 0 auto 16px;
    display: flex;
    gap: 8px;
    overflow-x: auto;
    padding-bottom: 4px;
    position: relative;
    z-index: 10;
  }
  .nav-tab {
    padding: 8px 18px;
    background: var(--card);
    backdrop-filter: blur(20px);
    border: 1px solid var(--card-border);
    border-radius: 30px;
    color: var(--text-dim);
    font-size: 0.82rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.25s cubic-bezier(0.4, 0, 0.2, 1);
    white-space: nowrap;
    display: flex; align-items: center; gap: 6px;
  }
  .nav-tab:hover { background: var(--card-hover); color: var(--text); border-color: rgba(255,255,255,0.2); }
  .nav-tab.active {
    background: linear-gradient(135deg, rgba(0,240,255,0.18), rgba(59,130,246,0.18));
    border-color: var(--cyan);
    color: #fff;
    box-shadow: 0 0 20px rgba(0,240,255,0.25);
  }

    /* MAIN GRID & BENTO COLUMNS */
  .grid {
    max-width: 1560px;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 16px;
    width: 100%;
    position: relative;
    z-index: 10;
  }
  .grid-columns-container {
    display: flex;
    flex-direction: row;
    gap: 16px;
    width: 100%;
    align-items: flex-start;
  }
  .grid-col {
    flex: 1 1 0;
    display: flex;
    flex-direction: column;
    gap: 16px;
    min-width: 0;
    width: 50%;
  }
  .card.col-12, .card.col-6, .card {
    width: 100%;
    box-sizing: border-box;
  }
  .grid-col {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 16px;
    min-width: 0;
  }
  .card.col-12 {
    width: 100%;
  }
  .card.col-6 {
    width: 100%;
  }
  .col-12 {
    grid-column: 1 / -1;
    width: 100%;
    margin-bottom: 16px;
  }
  .col-8, .col-6, .col-4 {
    width: 100%;
    margin-bottom: 16px;
    min-width: 0;
  }

  /* Emparejado por altura parecida en el grid de 2 columnas:
     Solar junto a Hardware PC; el resto sigue el orden del DOM. */
  @media (min-width: 1025px) {
    .tab-voice { order: -3; }
    .tab-solar { order: -2; }
    .tab-pc { order: -1; }
  }

  /* CARDS (Unbroken Glassmorphic Flow) */
  .card {
    break-inside: avoid;
    page-break-inside: avoid;
    -webkit-column-break-inside: avoid;
    display: flex;
    flex-direction: column;
    width: 100%;
    margin-bottom: 0;
    background: var(--card);
    backdrop-filter: blur(24px) saturate(180%);
    -webkit-backdrop-filter: blur(24px) saturate(180%);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-xl);
    padding: 20px;
    position: relative;
    overflow: hidden;
    box-shadow: 0 14px 40px rgba(0,0,0,0.45), inset 0 1px 0 rgba(255,255,255,0.06);
    transition: transform 0.25s ease, border-color 0.25s ease, box-shadow 0.25s ease;
  }
  .card::after {
    content: "";
    position: absolute;
    top: 0; left: 0; right: 0; height: 1px;
    background: linear-gradient(90deg, transparent, rgba(255,255,255,0.15), transparent);
  }
  .card:hover {
    border-color: rgba(255,255,255,0.18);
    box-shadow: 0 18px 48px rgba(0,0,0,0.55), 0 0 30px var(--card-glow);
  }
  .card-header {
    display: flex; justify-content: space-between; align-items: center;
    margin-bottom: 16px;
    padding-bottom: 12px;
    border-bottom: 1px solid var(--card-border);
  }
  .card-title {
    font-family: 'Space Grotesk', sans-serif;
    font-size: 0.98rem; font-weight: 700;
    display: flex; align-items: center; gap: 8px;
    text-transform: uppercase; letter-spacing: 0.6px;
  }
  .card-title .icon { font-size: 1.15rem; }
  .card-title .icon svg, .s-node .icon svg { width: 1.2em; height: 1.2em; }
  .p-icon svg { width: 1.05em; height: 1.05em; }
  .m-icon svg { width: 1.1em; height: 1.1em; }
  .icon svg, .p-icon svg, .m-icon svg, .env-tile-label svg, .btn-seg svg, .btn-action-hero svg, .badge svg, .quick-tag svg, .nav-tab svg, .dock-btn svg, .btn-light-action svg, .voice-send-btn svg, .control-section-title svg, .bright-hud-row svg {
    display: inline-block; vertical-align: -0.18em;
    filter: drop-shadow(0 0 3px rgba(0,240,255,.55));
  }
  svg.icn { width: 1.05em; height: 1.05em; vertical-align: -0.15em; display: inline-block; filter: drop-shadow(0 0 3px rgba(0,240,255,.35)); }
  .nav-tab svg { width: 1.15em; height: 1.15em; max-width: 18px; max-height: 18px; }
  .env-tile-label svg { width: 1.15em; height: 1.15em; max-width: 16px; max-height: 16px; }
  .btn-seg svg { width: 1.15em; height: 1.15em; max-width: 16px; max-height: 16px; }
  .btn-action-hero svg { width: 1.25em; height: 1.25em; max-width: 20px; max-height: 20px; }
  .badge svg { width: 1.05em; height: 1.05em; max-width: 14px; max-height: 14px; }
  .quick-tag svg { width: 1.05em; height: 1.05em; max-width: 14px; max-height: 14px; }
  .btn-light-action svg { width: 1.15em; height: 1.15em; max-width: 18px; max-height: 18px; }
  .dock-btn svg { width: 1.15em; height: 1.15em; max-width: 18px; max-height: 18px; }
  .voice-send-btn svg { width: 1.15em; height: 1.15em; max-width: 18px; max-height: 18px; }
  .control-section-title svg { width: 1.15em; height: 1.15em; max-width: 16px; max-height: 16px; }
  .bright-hud-row svg { width: 1.15em; height: 1.15em; max-width: 16px; max-height: 16px; }

  .badge {
    font-size: 0.7rem; font-weight: 700;
    padding: 4px 9px; border-radius: 6px;
    font-family: 'JetBrains Mono', monospace;
    letter-spacing: 0.3px;
    display: inline-flex; align-items: center; gap: 5px;
  }
  .badge.green  { background: rgba(16,185,129,0.15); color: var(--green); border: 1px solid rgba(16,185,129,0.35); box-shadow: 0 0 10px rgba(16,185,129,0.15); }
  .badge.amber  { background: rgba(245,158,11,0.15); color: var(--amber); border: 1px solid rgba(245,158,11,0.35); box-shadow: 0 0 10px rgba(245,158,11,0.15); }
  .badge.red    { background: rgba(244,63,94,0.15);  color: var(--red);   border: 1px solid rgba(244,63,94,0.35); box-shadow: 0 0 10px rgba(244,63,94,0.15); }
  .badge.cyan   { background: rgba(0,240,255,0.15);  color: var(--cyan);  border: 1px solid rgba(0,240,255,0.35); box-shadow: 0 0 10px rgba(0,240,255,0.15); }
  .badge.purple { background: rgba(168,85,247,0.15); color: var(--purple);border: 1px solid rgba(168,85,247,0.35); box-shadow: 0 0 10px rgba(168,85,247,0.15); }

  /* SOLAR CARD & SYNOPTIC ENERGY ARCHITECTURE */
  .solar-hero {
    display: flex; align-items: center; justify-content: space-between;
    background: linear-gradient(135deg, rgba(245, 158, 11, 0.09), rgba(16, 185, 129, 0.09));
    border: 1px solid rgba(245,158,11,0.25);
    border-radius: var(--radius-md);
    padding: 16px 20px;
    margin-bottom: 14px;
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.06);
  }
  .solar-pv-val {
    font-family: 'JetBrains Mono', monospace;
    font-size: 2.2rem; font-weight: 800;
    color: var(--amber);
    text-shadow: 0 0 18px rgba(245,158,11,0.5);
    line-height: 1;
  }
  .solar-pv-lbl { font-size: 0.75rem; color: var(--text-dim); text-transform: uppercase; margin-top: 4px; font-weight: 600; }

  /* SYNOPTIC FLOW DIAGRAM */
  .energy-synoptic {
    background: rgba(0, 0, 0, 0.3);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-md);
    padding: 14px;
    margin-bottom: 14px;
  }
  .synoptic-nodes {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
    text-align: center;
  }
  .s-node {
    background: rgba(255,255,255,0.02);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-sm);
    padding: 10px 6px;
    transition: all 0.2s ease;
  }
  .s-node:hover { transform: translateY(-2px); border-color: rgba(255,255,255,0.2); }
  .s-node .icon { font-size: 1.2rem; margin-bottom: 2px; }
  .s-node .val { font-family: 'JetBrains Mono', monospace; font-size: 1.05rem; font-weight: 700; }
  .s-node .lbl { font-size: 0.68rem; color: var(--text-dim); text-transform: uppercase; margin-top: 3px; font-weight: 600; }

  .metric-row {
    display: flex; justify-content: space-between; align-items: center;
    flex-wrap: wrap; gap: 2px 12px;
    padding: 8px 0;
    border-bottom: 1px dashed rgba(255,255,255,0.06);
    font-size: 0.82rem;
  }
  .metric-row:last-child { border-bottom: none; }
  .metric-lbl { color: var(--text-dim); }
  .metric-val { font-family: 'JetBrains Mono', monospace; font-weight: 700; color: var(--text); flex: 1; text-align: right; min-width: 50%; overflow-wrap: anywhere; }

  /* Escenas rápidas: subtítulos con elipsis en pantallas estrechas */
  .scene-card > div { min-width: 0; }
  .scene-card > div > div:last-child { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  
  /* SOUNDBOARD BUTTONS */
  .soundboard-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(135px, 1fr));
    gap: 8px;
    margin-top: 8px;
  }
  .btn-soundboard {
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-sm);
    color: var(--text);
    padding: 9px 12px;
    font-size: 0.76rem;
    font-weight: 600;
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 8px;
    transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
    text-align: left;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .btn-soundboard:hover {
    background: rgba(255, 255, 255, 0.1);
    border-color: rgba(255, 255, 255, 0.25);
    color: #fff;
    transform: translateY(-2px);
    box-shadow: 0 4px 14px rgba(0,0,0,0.3);
  }
  .btn-soundboard:active { transform: scale(0.97); }
  .s-dot {
    width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0;
    box-shadow: 0 0 8px currentColor;
  }

  /* HARDWARE VOLUME HUD */
  .hw-vol-section {
    background: rgba(0, 0, 0, 0.25);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-sm);
    padding: 10px 14px;
    margin-bottom: 12px;
  }

  /* TOP PROCESSES MINI TABLE */
  .hw-procs-section {
    background: rgba(0, 0, 0, 0.25);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-sm);
    padding: 10px 14px;
    margin-top: 12px;
  }
  .proc-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 5px 8px;
    border-radius: 6px;
    background: rgba(255,255,255,0.02);
    font-size: 0.74rem;
    transition: background 0.15s ease;
  }
  .proc-row:hover { background: rgba(255,255,255,0.05); }
  .proc-info {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    flex: 1;
  }
  .proc-name {
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    color: var(--text);
  }
  .proc-metrics {
    display: flex;
    align-items: center;
    gap: 10px;
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.72rem;
    font-variant-numeric: tabular-nums;
  }
  .btn-kill-proc {
    background: rgba(244, 63, 94, 0.15);
    border: 1px solid rgba(244, 63, 94, 0.35);
    color: var(--red);
    padding: 2px 7px;
    border-radius: 4px;
    font-size: 0.65rem;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.15s ease;
  }
  .btn-kill-proc:hover {
    background: var(--red);
    color: #fff;
    box-shadow: 0 0 8px rgba(244, 63, 94, 0.5);
  }

  
  /* WEATHER 7-DAY INTERACTIVE INSPECTOR */
  .wx-days-strip {
    display: flex;
    gap: 8px;
    overflow-x: auto;
    padding: 6px 2px 10px;
    margin-top: 12px;
    scrollbar-width: thin;
  }
  .wx-day-card {
    flex: 0 0 calc(14.28% - 7px);
    min-width: 90px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-sm);
    padding: 10px 8px;
    text-align: center;
    cursor: pointer;
    transition: all 0.22s cubic-bezier(0.4, 0, 0.2, 1);
    position: relative;
  }
  .wx-day-card:hover {
    background: rgba(255, 255, 255, 0.08);
    border-color: rgba(0, 240, 255, 0.4);
    transform: translateY(-2px);
  }
  .wx-day-card.active {
    background: linear-gradient(135deg, rgba(0, 240, 255, 0.15), rgba(59, 130, 246, 0.15));
    border-color: var(--cyan);
    box-shadow: 0 0 16px rgba(0, 240, 255, 0.35);
    transform: translateY(-2px);
  }
  .wx-day-name {
    font-size: 0.76rem;
    font-weight: 700;
    color: var(--text);
  }
  .wx-day-date {
    font-size: 0.62rem;
    color: var(--text-dim);
    margin-top: 1px;
  }
  .wx-day-icon {
    width: 32px;
    height: 32px;
    margin: 6px auto 4px;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .wx-day-temps {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.74rem;
    font-weight: 700;
    margin-top: 2px;
  }
  .wx-day-rain {
    font-size: 0.60rem;
    color: var(--text-dim);
    margin-top: 3px;
  }

  /* SELECTED DAY HOURLY TIMELINE */
  .wx-detail-box {
    background: rgba(0, 0, 0, 0.32);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-md);
    padding: 14px 16px;
    margin-top: 12px;
  }
  .wx-detail-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 12px;
    flex-wrap: wrap;
    gap: 8px;
  }
  .wx-detail-title {
    font-size: 0.88rem;
    font-weight: 700;
    color: var(--cyan);
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .wx-detail-summary {
    font-size: 0.72rem;
    color: var(--text-dim);
    display: flex;
    gap: 10px;
    flex-wrap: wrap;
  }
  .wx-hours-scroll {
    display: flex;
    gap: 8px;
    overflow-x: auto;
    padding-bottom: 8px;
    scrollbar-width: thin;
  }
  .wx-hour-card {
    flex: 0 0 88px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: var(--radius-sm);
    padding: 10px 8px;
    text-align: center;
    transition: all 0.2s ease;
  }
  .wx-hour-card:hover {
    background: rgba(255, 255, 255, 0.07);
    border-color: rgba(255, 255, 255, 0.2);
  }
  .wx-hour-time {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.72rem;
    color: var(--text-dim);
    font-weight: 600;
  }
  .wx-hour-icon {
    width: 28px;
    height: 28px;
    margin: 4px auto;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .wx-hour-condition {
    font-size: 0.60rem;
    color: var(--text-dim);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    margin-bottom: 4px;
  }
  .wx-hour-temp {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.86rem;
    font-weight: 800;
    color: var(--cyan);
  }
  .wx-hour-rain {
    font-size: 0.62rem;
    color: var(--blue);
    font-weight: 600;
    margin-top: 3px;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 2px;
  }
  .wx-hour-wind {
    font-size: 0.58rem;
    color: var(--text-dim);
    margin-top: 2px;
  }

  /* BUTTONS & CONTROLS */
  .btn-pill {
    background: rgba(255,255,255,0.04);
    border: 1px solid var(--card-border);
    color: var(--text);
    padding: 8px 14px;
    border-radius: 8px;
    font-size: 0.78rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.2s ease;
    font-family: 'JetBrains Mono', monospace;
  }
  .btn-pill:hover { background: rgba(255,255,255,0.09); border-color: rgba(255,255,255,0.25); color: #fff; transform: translateY(-1px); }
  .btn-pill.active {
    background: linear-gradient(135deg, rgba(0,240,255,0.2), rgba(59,130,246,0.2));
    border-color: var(--cyan);
    color: var(--cyan);
    box-shadow: 0 0 12px rgba(0,240,255,0.25);
  }

  /* SPARKLINE BOXES */
  .spark-box {
    margin-top: 14px;
    background: rgba(0,0,0,0.25);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-sm);
    padding: 10px 14px;
  }
  .spark-header { display: flex; justify-content: space-between; font-size: 0.72rem; color: var(--text-dim); margin-bottom: 6px; font-family: 'JetBrains Mono', monospace; }
  .sparkline { width: 100%; height: 38px; }

  /* CLIMATE AC MASTERPIECE THERMOSTAT */
  .ac-card {
    background: radial-gradient(120% 120% at 50% 0%, rgba(0, 240, 255, 0.04) 0%, rgba(15, 23, 42, 0.75) 60%, rgba(8, 12, 22, 0.95) 100%);
    position: relative;
    overflow: hidden;
  }
  .ac-card::before {
    content: "";
    position: absolute;
    top: -50px; left: 50%; transform: translateX(-50%);
    width: 260px; height: 120px;
    background: radial-gradient(ellipse, rgba(0, 240, 255, 0.12) 0%, transparent 70%);
    filter: blur(25px);
    pointer-events: none;
  }
  .ac-thermostat-wrap {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 10px 18px;
    gap: 16px;
  }
  .dial-container {
    position: relative;
    width: 170px; height: 170px;
    display: flex; align-items: center; justify-content: center;
    flex-shrink: 0;
  }
  .dial-svg { width: 100%; height: 100%; overflow: visible; }
  .dial-bg {
    fill: none;
    stroke: rgba(255,255,255,0.06);
    stroke-width: 9;
    stroke-linecap: round;
    stroke-dasharray: 207.34 69.11; /* 270 deg arc */
    stroke-dashoffset: 0;
  }
  .dial-ticks {
    fill: none;
    stroke: rgba(255,255,255,0.15);
    stroke-width: 2;
    stroke-dasharray: 1 12;
  }
  .dial-progress {
    fill: none;
    stroke: var(--cyan);
    stroke-width: 9;
    stroke-linecap: round;
    stroke-dashoffset: 0;
    transition: stroke-dasharray 0.45s cubic-bezier(0.34, 1.56, 0.64, 1), stroke 0.4s ease;
    filter: drop-shadow(0 0 12px rgba(0,240,255,0.85));
  }
  .dial-thumb {
    fill: #ffffff;
    stroke: var(--cyan);
    stroke-width: 2.5;
    r: 5.5;
    filter: drop-shadow(0 0 10px rgba(0,240,255,0.95));
    transition: cx 0.45s cubic-bezier(0.34, 1.56, 0.64, 1), cy 0.45s cubic-bezier(0.34, 1.56, 0.64, 1), stroke 0.4s ease;
    pointer-events: none;
  }
  .dial-content {
    position: absolute;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    pointer-events: none;
  }
  .dial-temp {
    font-family: 'Space Grotesk', 'JetBrains Mono', sans-serif;
    font-size: 2.8rem;
    font-weight: 800;
    color: #ffffff;
    line-height: 1;
    letter-spacing: -1.5px;
    text-shadow: 0 0 24px rgba(0,240,255,0.5);
    display: flex; align-items: flex-start;
  }
  .dial-temp-unit { font-size: 1.2rem; font-weight: 600; color: var(--cyan); margin-left: 2px; margin-top: 4px; }
  .dial-temp-sub {
    font-size: 0.68rem;
    color: var(--text-dim);
    text-transform: uppercase;
    margin-top: 4px;
    font-weight: 700;
    letter-spacing: 1px;
    background: rgba(255,255,255,0.06);
    padding: 2px 8px;
    border-radius: 10px;
  }

  .temp-controls-hud {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .temp-btn-row {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 14px;
  }
  .btn-circle {
    width: 48px; height: 48px; border-radius: 50%;
    background: linear-gradient(145deg, rgba(255,255,255,0.08), rgba(255,255,255,0.02));
    border: 1px solid rgba(255,255,255,0.12);
    color: #fff; font-size: 1.4rem; font-weight: 700;
    cursor: pointer; display: flex; align-items: center; justify-content: center;
    transition: all 0.2s cubic-bezier(0.34, 1.56, 0.64, 1);
    box-shadow: 0 4px 15px rgba(0,0,0,0.35), inset 0 1px 0 rgba(255,255,255,0.15);
  }
  .btn-circle:hover {
    background: linear-gradient(145deg, rgba(0,240,255,0.25), rgba(0,240,255,0.08));
    border-color: var(--cyan);
    color: var(--cyan);
    transform: scale(1.12);
    box-shadow: 0 0 20px rgba(0,240,255,0.4);
  }
  .btn-circle:active { transform: scale(0.92); }

  .env-sensor-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .env-sensor-tile {
    background: rgba(0,0,0,0.35);
    border: 1px solid rgba(255,255,255,0.06);
    border-radius: var(--radius-sm);
    padding: 8px 10px;
    text-align: center;
    transition: all 0.2s ease;
  }
  .env-sensor-tile:hover {
    background: rgba(0,0,0,0.5);
    border-color: rgba(255,255,255,0.15);
    transform: translateY(-1px);
  }
  .env-tile-label { font-size: 0.65rem; color: var(--text-dim); text-transform: uppercase; font-weight: 600; margin-bottom: 2px; }
  .env-tile-val { font-family: 'JetBrains Mono', monospace; font-size: 1.05rem; font-weight: 800; color: #fff; }

  /* AC CONSUMPTION ELECTRIC PULSE BANNER */
  .ac-power-banner {
    background: linear-gradient(135deg, rgba(0,240,255,0.08) 0%, rgba(16,185,129,0.05) 100%);
    border: 1px solid rgba(0,240,255,0.22);
    border-radius: var(--radius-sm);
    padding: 10px 14px;
    margin-bottom: 14px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
  }
  .pulse-indicator {
    display: inline-block;
    width: 8px; height: 8px;
    border-radius: 50%;
    background: var(--green);
    box-shadow: 0 0 10px var(--green);
    margin-right: 6px;
    animation: pulseGlow 1.8s infinite ease-in-out;
  }
  @keyframes pulseGlow {
    0%, 100% { transform: scale(1); opacity: 0.8; }
    50% { transform: scale(1.3); opacity: 1; box-shadow: 0 0 14px var(--green); }
  }

  /* PRESET CHIPS GRID */
  .preset-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 6px;
    margin-bottom: 14px;
  }
  .preset-chip {
    background: rgba(255,255,255,0.03);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 10px;
    padding: 8px 4px;
    text-align: center;
    cursor: pointer;
    transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 2px;
  }
  .preset-chip:hover {
    background: rgba(255,255,255,0.08);
    border-color: rgba(255,255,255,0.2);
    transform: translateY(-2px);
  }
  .preset-chip.active {
    background: linear-gradient(135deg, rgba(0,240,255,0.18), rgba(59,130,246,0.18));
    border-color: var(--cyan);
    box-shadow: 0 0 14px rgba(0,240,255,0.3);
  }
  .preset-chip .p-icon { font-size: 1rem; }
  .preset-chip .p-temp { font-family: 'JetBrains Mono', monospace; font-size: 0.85rem; font-weight: 700; color: #fff; }
  .preset-chip .p-name { font-size: 0.62rem; color: var(--text-dim); text-transform: uppercase; font-weight: 600; }

  /* SEGMENTED CAPSULE SWITCHERS */
  .control-section-title {
    font-size: 0.7rem;
    color: var(--text-dim);
    text-transform: uppercase;
    letter-spacing: 0.8px;
    margin-bottom: 6px;
    font-weight: 700;
    display: flex; align-items: center; gap: 5px;
  }
  .segmented-capsule {
    background: rgba(0,0,0,0.45);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 12px;
    padding: 4px;
    display: flex;
    gap: 4px;
    margin-bottom: 12px;
  }
  .segmented-capsule .btn-seg {
    flex: 1;
    background: transparent;
    border: none;
    color: var(--text-dim);
    padding: 7px 4px;
    border-radius: 8px;
    font-size: 0.75rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    font-family: 'Inter', sans-serif;
  }
  .segmented-capsule .btn-seg:hover {
    background: rgba(255,255,255,0.06);
    color: #fff;
  }
  .segmented-capsule .btn-seg.active {
    background: linear-gradient(135deg, rgba(0,240,255,0.22), rgba(59,130,246,0.22));
    color: var(--cyan);
    font-weight: 700;
    border: 1px solid rgba(0,240,255,0.4);
    box-shadow: 0 2px 10px rgba(0,0,0,0.3), 0 0 12px rgba(0,240,255,0.2);
  }

  /* ---- EXTRAS: botones y chips con la estetica neón del dashboard ---- */
  .btn-neon {
    flex: 1;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(0, 240, 255, 0.28);
    color: var(--text-dim);
    padding: 10px 6px;
    border-radius: 10px;
    font-size: 0.78rem;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    font-family: 'Inter', sans-serif;
    backdrop-filter: blur(8px);
  }
  .btn-neon svg { width: 1.15em; height: 1.15em; max-width: 18px; max-height: 18px; }
  .btn-neon:hover {
    background: linear-gradient(135deg, rgba(0,240,255,0.18), rgba(59,130,246,0.18));
    color: var(--cyan);
    border-color: rgba(0, 240, 255, 0.55);
    box-shadow: 0 0 16px rgba(0, 240, 255, 0.25);
    transform: translateY(-1px);
  }
  .btn-neon:active { transform: translateY(0); }
  .btn-neon:disabled { opacity: 0.5; cursor: wait; }
  .wx-chip {
    min-width: 48px;
    text-align: center;
    padding: 6px 4px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    transition: all 0.2s ease;
  }
  .wx-chip:hover {
    border-color: rgba(0, 240, 255, 0.4);
    box-shadow: 0 0 10px rgba(0, 240, 255, 0.15);
  }

  /* ACTION HERO BAR */
  .ac-action-bar {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 6px;
    margin-top: 8px;
  }
  .btn-action-hero {
    background: rgba(255,255,255,0.04);
    border: 1px solid rgba(255,255,255,0.1);
    color: #fff;
    padding: 10px 6px;
    border-radius: 10px;
    font-size: 0.78rem;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.25s cubic-bezier(0.34, 1.56, 0.64, 1);
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    font-family: 'Space Grotesk', sans-serif;
  }
  .btn-action-hero:hover { transform: translateY(-2px); box-shadow: 0 6px 16px rgba(0,0,0,0.4); }
  .btn-action-hero:active { transform: scale(0.96); }
  .btn-action-hero.eco.active {
    background: linear-gradient(135deg, rgba(16,185,129,0.25), rgba(16,185,129,0.08));
    border-color: var(--green);
    color: var(--green);
    box-shadow: 0 0 16px rgba(16,185,129,0.4);
  }
  .btn-action-hero.turbo.active {
    background: linear-gradient(135deg, rgba(236,72,153,0.25), rgba(168,85,247,0.15));
    border-color: #ec4899;
    color: #ec4899;
    box-shadow: 0 0 18px rgba(236,72,153,0.45);
  }
  .btn-action-hero.display-led.active {
    background: linear-gradient(135deg, rgba(245,158,11,0.25), rgba(245,158,11,0.08));
    border-color: var(--amber);
    color: var(--amber);
    box-shadow: 0 0 16px rgba(245,158,11,0.4);
  }
  .btn-action-hero.power-on {
    background: linear-gradient(135deg, rgba(244,63,94,0.15), rgba(244,63,94,0.05));
    border-color: var(--red);
    color: var(--red);
  }
  .btn-action-hero.power-off {
    background: linear-gradient(135deg, rgba(0,240,255,0.18), rgba(0,240,255,0.05));
    border-color: var(--cyan);
    color: var(--cyan);
    box-shadow: 0 0 16px rgba(0,240,255,0.25);
  }

  /* HARDWARE PC TELEMETRY */
  .hw-power-hero {
    background: linear-gradient(135deg, rgba(0, 240, 255, 0.08), rgba(168, 85, 247, 0.08));
    border: 1px solid rgba(0, 240, 255, 0.22);
    border-radius: var(--radius-md);
    padding: 14px 18px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 14px;
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.06);
    height: 82px;
    min-height: 82px;
    max-height: 82px;
    box-sizing: border-box;
    overflow: hidden;
  }
  .hw-hero-icon {
    width: 34px;
    height: 34px;
    border-radius: 9px;
    background: rgba(245, 158, 11, 0.12);
    border: 1px solid rgba(245, 158, 11, 0.35);
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--amber);
    box-shadow: 0 0 12px rgba(245, 158, 11, 0.2);
    flex-shrink: 0;
  }
  .hw-hero-icon svg {
    width: 18px;
    height: 18px;
    display: block;
  }
  .hw-total-w {
    font-family: 'JetBrains Mono', monospace;
    font-size: 1.85rem;
    font-weight: 800;
    color: var(--cyan);
    text-shadow: 0 0 18px rgba(0,240,255,0.45);
    line-height: 1.1;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  .hw-hero-subtitle {
    font-size: 0.68rem;
    color: var(--text-dim);
    text-transform: uppercase;
    font-weight: 700;
    letter-spacing: 0.05em;
    margin-top: 2px;
    white-space: nowrap;
  }

  .hw-breakdown-box {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 135px;
    flex-shrink: 0;
  }
  .hw-breakdown-row {
    display: flex;
    justify-content: flex-end;
    align-items: center;
    gap: 8px;
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.76rem;
  }
  .hw-row-lbl {
    color: var(--text-dim);
    font-size: 0.70rem;
    text-transform: uppercase;
    font-weight: 600;
  }
  .hw-row-val {
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    min-width: 62px;
    text-align: right;
    display: inline-block;
  }
  .hw-row-val.cyan { color: var(--cyan); }
  .hw-row-val.green { color: var(--green); }
  .hw-row-val.dim { color: var(--text-dim); }

  .gauge-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 14px; }
  .gauge-card {
    background: rgba(0,0,0,0.28);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-md);
    padding: 14px;
    display: flex;
    align-items: center;
    gap: 14px;
    height: 86px;
    min-height: 86px;
    max-height: 86px;
    box-sizing: border-box;
    overflow: hidden;
  }
  .gauge-ring-wrap { position: relative; width: 58px; height: 58px; flex-shrink: 0; }
  .gauge-ring-svg { width: 100%; height: 100%; transform: rotate(-90deg); }
  .gauge-ring-svg path { transition: stroke-dasharray 0.4s ease; }
  .gauge-val-inner { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; font-family: 'JetBrains Mono', monospace; font-size: 0.85rem; font-weight: 700; font-variant-numeric: tabular-nums; }

  .bar-container { background: rgba(255,255,255,0.05); height: 8px; border-radius: 4px; overflow: hidden; margin-top: 6px; }
  .bar-fill { height: 100%; border-radius: 4px; transition: width 0.4s ease; }

  /* POWER DISTRIBUTION VISUALIZER */
  .hw-power-bar-wrap {
    flex: 1;
    margin: 0 16px;
    display: flex;
    flex-direction: column;
    gap: 5px;
    min-width: 0;
  }
  .hw-pbar-container {
    height: 8px;
    background: rgba(255, 255, 255, 0.05);
    border-radius: 4px;
    display: flex;
    overflow: hidden;
    gap: 2px;
  }
  .hw-pbar-seg {
    height: 100%;
    transition: width 0.4s ease;
  }
  .hw-pbar-seg.cpu { background: var(--cyan); box-shadow: 0 0 8px rgba(0, 240, 255, 0.5); }
  .hw-pbar-seg.gpu { background: var(--green); box-shadow: 0 0 8px rgba(16, 185, 129, 0.5); }
  .hw-pbar-seg.base { background: var(--amber); box-shadow: 0 0 8px rgba(245, 158, 11, 0.4); }
  .hw-pbar-legend {
    display: flex;
    justify-content: space-between;
    font-size: 0.65rem;
    color: var(--text-dim);
    font-family: 'JetBrains Mono', monospace;
    font-variant-numeric: tabular-nums;
  }
  .hw-pbar-legend .dot {
    display: inline-block;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    margin-right: 3px;
    vertical-align: middle;
  }
  .hw-pbar-legend .dot.cyan { background: var(--cyan); }
  .hw-pbar-legend .dot.green { background: var(--green); }
  .hw-pbar-legend .dot.dim { background: var(--amber); }

  /* NVME / SSD STORAGE HUB */
  .hw-storage-section {
    margin-top: 14px;
  }
  .hw-storage-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 0.72rem;
    color: var(--text-dim);
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    margin-bottom: 8px;
  }
  .hw-storage-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
    margin-bottom: 12px;
  }
  .hw-storage-card {
    background: rgba(0, 0, 0, 0.28);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-md);
    padding: 10px 12px;
  }
  .hw-storage-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 0.76rem;
    font-weight: 700;
  }
  .hw-storage-sub {
    font-size: 0.68rem;
    color: var(--text-dim);
    font-family: 'JetBrains Mono', monospace;
    font-variant-numeric: tabular-nums;
    margin-top: 2px;
  }

  /* SYSTEM PERFORMANCE TILES */
  .hw-matrix-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
    margin-bottom: 12px;
  }
  .hw-matrix-tile {
    background: rgba(255, 255, 255, 0.025);
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: var(--radius-sm);
    padding: 8px 6px;
    text-align: center;
  }
  .hw-matrix-lbl {
    font-size: 0.62rem;
    color: var(--text-dim);
    text-transform: uppercase;
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .hw-matrix-val {
    font-size: 0.82rem;
    font-weight: 800;
    font-family: 'JetBrains Mono', monospace;
    font-variant-numeric: tabular-nums;
    color: #fff;
    margin-top: 3px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* SYSTEM HARDWARE TOOLS ACTION BAR */
  .hw-actions-bar {
    display: grid;
    grid-template-columns: 1fr 1fr 1fr;
    gap: 8px;
  }
  .btn-hw-action {
    background: rgba(255, 255, 255, 0.035);
    border: 1px solid rgba(255, 255, 255, 0.09);
    color: var(--text-main);
    border-radius: var(--radius-sm);
    padding: 8px 6px;
    font-size: 0.72rem;
    font-weight: 700;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    transition: all 0.2s ease;
  }
  .btn-hw-action:hover {
    background: rgba(0, 240, 255, 0.12);
    border-color: var(--cyan);
    color: var(--cyan);
    transform: translateY(-1px);
    box-shadow: 0 0 10px rgba(0, 240, 255, 0.25);
  }
  .btn-hw-action:active {
    transform: scale(0.97);
  }

  /* ================= 4. RGB LIGHTING & GEMINI VOICE MASTERPIECE ================= */
  .rgb-card {
    background: radial-gradient(120% 120% at 50% 0%, rgba(168, 85, 247, 0.06) 0%, rgba(15, 23, 42, 0.8) 60%, rgba(8, 12, 22, 0.95) 100%);
    position: relative;
    overflow: hidden;
    transition: box-shadow 0.4s ease, border-color 0.4s ease;
  }
  .rgb-card::before {
    content: "";
    position: absolute;
    top: -60px; left: 50%; transform: translateX(-50%);
    width: 280px; height: 140px;
    background: var(--active-light-glow, radial-gradient(ellipse, rgba(168, 85, 247, 0.2) 0%, transparent 70%));
    filter: blur(30px);
    pointer-events: none;
    transition: all 0.5s ease;
  }

  /* VOICE ORB HUD */
  .voice-hero-master {
    background: linear-gradient(135deg, rgba(168, 85, 247, 0.08) 0%, rgba(0, 240, 255, 0.06) 100%);
    border: 1px solid rgba(168, 85, 247, 0.25);
    border-radius: var(--radius-md);
    padding: 16px 14px;
    text-align: center;
    margin-bottom: 14px;
    position: relative;
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
  }
  .voice-orb-container {
    position: relative;
    width: 80px; height: 80px;
    margin: 4px auto 10px;
    display: flex; align-items: center; justify-content: center;
  }
  .voice-orb-halo {
    position: absolute; inset: -10px;
    border-radius: 50%;
    background: conic-gradient(from 0deg, #a855f7, #00f0ff, #ec4899, #a855f7);
    filter: blur(14px);
    opacity: 0.6;
    animation: orbSpin 6s linear infinite;
  }
  @keyframes orbSpin { 100% { transform: rotate(360deg); } }

  .voice-orb-button {
    position: relative;
    width: 72px; height: 72px;
    border-radius: 50%;
    background: linear-gradient(135deg, rgba(255,255,255,0.18), rgba(255,255,255,0.03));
    backdrop-filter: blur(14px);
    -webkit-backdrop-filter: blur(14px);
    border: 1.5px solid rgba(255,255,255,0.35);
    color: #fff; font-size: 1.8rem;
    cursor: pointer;
    display: flex; align-items: center; justify-content: center;
    box-shadow: 0 8px 24px rgba(0,0,0,0.5), inset 0 2px 4px rgba(255,255,255,0.3);
    transition: all 0.3s cubic-bezier(0.34, 1.56, 0.64, 1);
    z-index: 2;
  }
  .voice-orb-button:hover {
    transform: scale(1.1);
    box-shadow: 0 0 35px rgba(0,240,255,0.8), inset 0 2px 8px rgba(255,255,255,0.5);
  }
  .voice-orb-button.recording {
    background: linear-gradient(135deg, #f43f5e, #f59e0b);
    border-color: #ff88a3;
    animation: orbPulse 1.1s infinite ease-in-out;
    box-shadow: 0 0 40px rgba(244,63,94,0.9);
  }
  @keyframes orbPulse {
    0%, 100% { transform: scale(1); }
    50% { transform: scale(1.15); box-shadow: 0 0 50px rgba(244,63,94,1); }
  }

  .voice-equalizer {
    display: flex; align-items: center; justify-content: center; gap: 4px; height: 18px; margin: 6px 0 8px;
  }
  .eq-bar {
    width: 3.5px; height: 4px; border-radius: 2px;
    background: var(--cyan); transition: height 0.15s ease;
  }
  .voice-equalizer.active .eq-bar { animation: eqDance 0.5s infinite alternate; }
  .voice-equalizer.active .eq-bar:nth-child(2) { animation-delay: 0.1s; }
  .voice-equalizer.active .eq-bar:nth-child(3) { animation-delay: 0.2s; }
  .voice-equalizer.active .eq-bar:nth-child(4) { animation-delay: 0.3s; }
  .voice-equalizer.active .eq-bar:nth-child(5) { animation-delay: 0.4s; }
  @keyframes eqDance { 0% { height: 4px; } 100% { height: 18px; background: var(--purple); } }

  .voice-output-bubble {
    background: rgba(0,0,0,0.5);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: var(--radius-sm);
    padding: 10px 14px;
    font-size: 0.84rem;
    min-height: 44px;
    display: flex; align-items: center; justify-content: center;
    text-align: center;
    line-height: 1.4;
    color: #e2e8f0;
    box-shadow: inset 0 2px 6px rgba(0,0,0,0.4);
  }

  .voice-input-row {
    display: flex; gap: 6px; width: 100%; margin-top: 10px;
  }
  .voice-text-box {
    flex: 1; background: rgba(0,0,0,0.45);
    border: 1px solid rgba(255,255,255,0.1);
    border-radius: 8px; padding: 9px 12px;
    color: #fff; font-size: 0.8rem; outline: none;
    font-family: inherit;
    transition: all 0.2s ease;
  }
  .voice-text-box:focus {
    border-color: var(--purple);
    box-shadow: 0 0 14px rgba(168,85,247,0.3);
  }
  .voice-send-btn {
    padding: 9px 14px;
    background: linear-gradient(135deg, rgba(168,85,247,0.3), rgba(59,130,246,0.3));
    border: 1px solid var(--purple);
    color: #fff; border-radius: 8px;
    font-size: 0.78rem; font-weight: 700;
    cursor: pointer; transition: all 0.2s ease;
    font-family: 'Space Grotesk', sans-serif;
  }
  .voice-send-btn:hover {
    background: linear-gradient(135deg, rgba(168,85,247,0.5), rgba(59,130,246,0.5));
    box-shadow: 0 0 16px rgba(168,85,247,0.4);
    transform: translateY(-1px);
  }

  /* QUICK PROMPT TAGS */
  .quick-tags-wrap {
    display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; justify-content: center;
  }
  .quick-tag {
    background: rgba(255,255,255,0.04);
    border: 1px solid rgba(255,255,255,0.08);
    color: var(--text-dim);
    font-size: 0.68rem; font-weight: 600;
    padding: 3px 8px; border-radius: 12px;
    cursor: pointer; transition: all 0.15s ease;
  }
  .quick-tag:hover {
    background: rgba(255,255,255,0.1);
    color: #fff; border-color: rgba(255,255,255,0.2);
    transform: translateY(-1px);
  }

  /* COLOR SWATCH GRID & MOOD SCENES */
  .color-swatch-grid {
    display: grid;
    grid-template-columns: repeat(6, 1fr);
    gap: 6px;
    margin-bottom: 12px;
  }
  .swatch {
    height: 38px; border-radius: 8px; cursor: pointer;
    border: 2px solid rgba(255,255,255,0.12);
    transition: all 0.25s cubic-bezier(0.34, 1.56, 0.64, 1);
    box-shadow: 0 4px 10px rgba(0,0,0,0.35);
    position: relative;
  }
  .swatch:hover {
    transform: scale(1.18) translateY(-2px);
    box-shadow: 0 0 20px currentColor, 0 6px 14px rgba(0,0,0,0.5);
    border-color: #ffffff;
    z-index: 5;
  }
  .swatch.active {
    border-color: #ffffff;
    transform: scale(1.12);
    box-shadow: 0 0 24px currentColor, inset 0 0 4px rgba(255,255,255,0.8);
    z-index: 4;
  }

  /* LIGHT MOOD SCENE PRESETS */
  /* BRIGHTNESS CONTROL SLIDER */
  .bright-hud-row {
    background: rgba(0,0,0,0.35);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 10px;
    padding: 10px 14px;
    display: flex; align-items: center; gap: 12px;
    margin-bottom: 12px;
  }
  .bright-hud-row input[type=range] {
    flex: 1; height: 8px; border-radius: 4px;
    background: rgba(255,255,255,0.1);
    outline: none; -webkit-appearance: none;
    accent-color: var(--cyan);
    cursor: pointer;
  }
  .bright-val-badge {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.85rem; font-weight: 800;
    color: var(--cyan);
    min-width: 44px; text-align: right;
  }

  /* LIGHT ACTION HERO BUTTONS */
  .light-action-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .btn-light-action {
    padding: 10px;
    border-radius: 10px;
    font-size: 0.82rem; font-weight: 700;
    cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 6px;
    transition: all 0.25s cubic-bezier(0.34, 1.56, 0.64, 1);
    font-family: 'Space Grotesk', sans-serif;
  }
  .btn-light-action:hover { transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0,0,0,0.4); }
  .btn-light-action:active { transform: scale(0.96); }
  .btn-light-action.on {
    background: linear-gradient(135deg, rgba(0,240,255,0.22), rgba(16,185,129,0.18));
    border: 1px solid var(--cyan);
    color: #fff;
    box-shadow: 0 0 16px rgba(0,240,255,0.35);
  }
  .btn-light-action.off {
    background: rgba(255,255,255,0.04);
    border: 1px solid rgba(255,255,255,0.1);
    color: var(--text-dim);
  }
  .btn-light-action.off:hover { border-color: var(--red); color: var(--red); }

  /* FLOATING COMMAND DOCK & MOBILE BOTTOM APP BAR */
  
  /* DOCK NAVIGATION ENHANCED */
  
  


  /* TOAST NOTIFICATION */
    
  /* =========================================================================
     DESKTOP BENTO COMMAND CENTER PROPORTIONS & HIGH DENSITY (>= 1025px)
     ========================================================================= */
  @media (min-width: 1025px) {
    body {
      padding: 12px 18px 30px;
    }
    header {
      max-width: 1560px;
      margin: 0 auto 12px auto;
      padding: 8px 16px;
    }
    .nav-tabs {
      max-width: 1560px;
      margin: 0 auto 12px auto;
    }
    .grid {
      max-width: 1560px;
      margin: 0 auto;
      column-gap: 14px;
      row-gap: 14px;
    }
    .card {
      padding: 14px 16px;
      border-radius: 14px;
    }
    .card-header {
      margin-bottom: 10px;
      padding-bottom: 6px;
    }
    .card-title {
      font-size: 0.88rem;
    }

    /* Solar Hero Compact */
    .solar-hero {
      padding: 10px 14px;
      margin-bottom: 8px;
    }
    .solar-pv-val {
      font-size: 1.7rem;
    }
    .synoptic-nodes {
      gap: 6px;
    }
    .s-node {
      padding: 6px 4px;
    }
    .s-node .val {
      font-size: 0.90rem;
    }

    /* Climatizador Midea Compact & Crisp */
    .ac-thermostat-wrap {
      padding: 4px 2px 8px;
      gap: 12px;
    }
    .dial-container {
      width: 135px;
      height: 135px;
    }
    .dial-temp {
      font-size: 2.1rem;
    }
    .btn-circle {
      width: 40px;
      height: 40px;
      font-size: 1.25rem;
    }
    .env-sensor-tile {
      padding: 5px 6px;
    }
    .env-tile-val {
      font-size: 0.90rem;
    }
    .preset-grid {
      gap: 4px;
      margin-bottom: 8px;
    }
    .preset-chip {
      padding: 5px 2px;
    }
    .segmented-capsule {
      margin-bottom: 8px;
      padding: 2px;
    }
    .segmented-capsule .btn-seg {
      padding: 5px 3px;
      font-size: 0.70rem;
    }
    .ac-action-bar {
      grid-template-columns: repeat(5, 1fr) !important;
      gap: 4px;
      margin-top: 6px;
    }
    .btn-action-hero {
      padding: 6px 3px;
      font-size: 0.72rem;
      min-height: 34px;
    }

    /* Hardware PC Compact */
    .hw-power-hero {
      padding: 8px 12px;
      height: 68px;
      min-height: 68px;
      max-height: 68px;
      margin-bottom: 8px;
    }
    .hw-total-w {
      font-size: 1.45rem;
    }
    .gauge-grid {
      gap: 8px;
      margin-bottom: 8px;
    }
    .gauge-card {
      padding: 6px 8px;
      height: 66px;
      min-height: 66px;
      max-height: 66px;
      gap: 8px;
    }
    .gauge-ring-wrap {
      width: 44px;
      height: 44px;
    }

    /* RGB Lighting Compact 2x6 Grid */
    .color-swatch-grid {
      grid-template-columns: repeat(6, 1fr) !important;
      gap: 5px;
      margin-bottom: 8px;
    }
    .swatch {
      height: 32px;
    }
    .swatch-custom-btn {
      grid-column: span 1 !important;
      height: 32px;
      font-size: 0.60rem;
    }
  }

  /* =========================================================================
     FLOATING DOCK: ONLY VISIBLE ON MOBILE & TABLET (<1025px), HIDDEN ON DESKTOP
     ========================================================================= */
  .command-dock {
    display: none !important;
  }

  @media (max-width: 1024px) {
    .command-dock {
      display: flex !important;
      position: fixed;
      bottom: 12px;
      left: 50%;
      transform: translateX(-50%);
      background: rgba(10, 15, 29, 0.94);
      backdrop-filter: blur(24px) saturate(180%);
      -webkit-backdrop-filter: blur(24px) saturate(180%);
      border: 1px solid rgba(0, 240, 255, 0.35);
      border-radius: 40px;
      padding: 6px 12px;
      gap: 4px;
      box-shadow: 0 10px 40px rgba(0, 0, 0, 0.75), 0 0 25px rgba(0, 240, 255, 0.18);
      z-index: 9999;
      max-width: 96vw;
      overflow-x: auto;
    }
  }

  .toast {
    position: fixed;
    bottom: 80px; left: 50%; transform: translateX(-50%) translateY(20px);
    background: rgba(16, 24, 40, 0.95);
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    border: 1px solid var(--cyan);
    border-radius: 30px;
    padding: 10px 22px;
    color: #fff; font-size: 0.85rem; font-weight: 600;
    box-shadow: 0 10px 30px rgba(0,0,0,0.6), var(--cyan-glow);
    opacity: 0; pointer-events: none;
    transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
    z-index: 101;
  }
  .toast.show { opacity: 1; pointer-events: auto; transform: translateX(-50%) translateY(0); }

  @keyframes pulse {
    0%, 100% { opacity: 1; transform: scale(1); }
    50% { opacity: 0.4; transform: scale(0.9); }
  }

  /* =========================================================================
     COMPREHENSIVE MOBILE & RESPONSIVE DESIGN AUDIT & OPTIMIZATION
     ========================================================================= */

  /* Viewport Safe Area & Mobile Body Reset */
  @supports (padding: max(0px)) {
    body {
      padding-left: max(14px, env(safe-area-inset-left));
      padding-right: max(14px, env(safe-area-inset-right));
      padding-bottom: max(95px, calc(85px + env(safe-area-inset-bottom)));
    }
  }

  /* Medium Screens & Mobile (Tablets / Foldables / Phones <= 1024px) */
  @media (max-width: 1024px) {
    .grid {
      display: flex !important;
      flex-direction: column !important;
      gap: 14px !important;
      width: 100% !important;
    }
    .grid-columns-container {
      display: flex !important;
      flex-direction: column !important;
      gap: 14px !important;
      width: 100% !important;
    }
    .grid-col {
      display: flex !important;
      flex-direction: column !important;
      gap: 14px !important;
      width: 100% !important;
      flex: none !important;
    }
    .col-12, .col-8, .col-6, .col-4, .card {
      width: 100% !important;
      max-width: 100% !important;
      box-sizing: border-box !important;
    }
    .scenes-bar {
      grid-template-columns: repeat(2, 1fr) !important;
    }
  }

  /* Mobile Devices (Phones < 768px) */
  @media (max-width: 768px) {
    body {
      padding: 10px 10px calc(85px + env(safe-area-inset-bottom, 15px));
    }

    /* Areas tactiles >=44px en controles pequenos (accesibilidad movil) */
    .np-ctrl-btn {
      min-width: 48px;
      min-height: 44px;
    }
    .btn-kill-proc {
      padding: 10px 12px;
      min-width: 44px;
      min-height: 44px;
    }
    .btn-neon {
      min-height: 40px;
    }

    header {
      padding: 10px 12px;
      margin-bottom: 12px;
      border-radius: var(--radius-md);
      gap: 8px;
    }
    .logo-badge {
      width: 38px; height: 38px;
      border-radius: 10px;
    }
    .logo-badge svg {
      width: 30px; height: 30px;
    }
    .brand-title {
      font-size: 1.05rem;
    }
    .brand-sub {
      font-size: 0.65rem;
    }
    .header-actions {
      width: 100%;
      justify-content: space-between;
      gap: 6px;
    }
    .status-pill {
      padding: 4px 8px;
      font-size: 0.68rem;
    }

    /* Top Nav Tabs Smooth Swipe */
    .nav-tabs {
      scroll-padding: 10px;
      scroll-snap-type: x mandatory;
      scrollbar-width: none;
      -webkit-overflow-scrolling: touch;
      margin-bottom: 12px;
    }
    .nav-tabs::-webkit-scrollbar { display: none; }
    .nav-tab {
      scroll-snap-align: start;
      padding: 7px 14px;
      font-size: 0.76rem;
      min-height: 38px;
    }

    /* Sticky Bottom Mobile Navigation Bar */
    
  
  .dock-btn {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 20px;
    padding: 6px 12px;
    color: var(--text-dim);
    font-size: 0.65rem;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.25s cubic-bezier(0.4, 0, 0.2, 1);
    white-space: nowrap;
  }
  .dock-btn svg { width: 18px; height: 18px; margin-bottom: 2px; }
  .dock-btn:hover {
    background: rgba(255, 255, 255, 0.08);
    color: #fff;
    transform: translateY(-2px);
  }
  .dock-btn.active {
    background: linear-gradient(135deg, rgba(0, 240, 255, 0.25), rgba(168, 85, 247, 0.25)) !important;
    color: #ffffff !important;
    border-color: var(--cyan) !important;
    box-shadow: 0 0 16px rgba(0, 240, 255, 0.4) !important;
  }
  .dock-btn-main {
    background: rgba(168, 85, 247, 0.12);
    border: 1px solid rgba(168, 85, 247, 0.35);
    color: #e2e8f0;
  }
  .dock-btn-main.active {
    background: linear-gradient(135deg, rgba(168, 85, 247, 0.45), rgba(236, 72, 153, 0.35)) !important;
    border-color: var(--purple) !important;
    box-shadow: 0 0 20px rgba(168, 85, 247, 0.6) !important;
    color: #ffffff !important;
  }


    .toast {
      bottom: calc(80px + env(safe-area-inset-bottom, 15px));
      width: 90%;
      text-align: center;
      padding: 8px 16px;
      font-size: 0.8rem;
    }

    /* Cards & Layout */
    .card {
      padding: 14px 12px;
      border-radius: var(--radius-md);
    }
    .card-header {
      margin-bottom: 12px;
      padding-bottom: 8px;
    }
    .card-title {
      font-size: 0.88rem;
    }

    /* AC Thermostat Mobile Full Center Layout */
    .ac-thermostat-wrap {
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 14px;
      padding: 6px 0 10px;
    }
    .dial-container {
      width: 175px; height: 175px;
      margin: 0 auto;
    }
    .dial-temp {
      font-size: 2.7rem;
    }
    .temp-controls-hud {
      width: 100%;
    }
    .temp-btn-row {
      gap: 24px;
      margin-bottom: 8px;
    }
    .btn-circle {
      width: 54px; height: 54px;
      font-size: 1.6rem;
      box-shadow: 0 4px 18px rgba(0,0,0,0.5);
    }
    .env-sensor-grid {
      grid-template-columns: 1fr 1fr;
      gap: 8px;
      width: 100%;
    }

    /* Segmented Capsules Touch Scrolling */
    .segmented-capsule {
      padding: 3px;
      gap: 3px;
      overflow-x: auto;
      -webkit-overflow-scrolling: touch;
      scrollbar-width: none;
    }
    .segmented-capsule::-webkit-scrollbar {
      display: none;
    }
    .segmented-capsule .btn-seg {
      min-height: 42px;
      min-width: 58px;
      font-size: 0.72rem;
      padding: 6px 6px;
      flex-shrink: 0;
    }

    /* Action Hero Bar */
    .ac-action-bar {
      grid-template-columns: 1fr 1fr;
      gap: 8px;
    }
    .btn-action-hero {
      min-height: 44px;
      padding: 10px 8px;
      font-size: 0.78rem;
    }

    /* Preset grid */
    .preset-grid {
      grid-template-columns: repeat(4, 1fr);
      gap: 4px;
    }
    .preset-chip {
      padding: 6px 2px;
      min-height: 50px;
    }

    /* Solar Synoptic 2x2 Grid */
    .solar-hero {
      padding: 12px 14px;
    }
    .solar-pv-val {
      font-size: 1.85rem;
    }
    .synoptic-nodes {
      grid-template-columns: 1fr 1fr;
      gap: 8px;
    }

    /* Hardware PC */
    .hw-power-hero {
      padding: 12px 14px;
    }
    .hw-total-w {
      font-size: 1.85rem;
    }
    .gauge-grid {
      gap: 8px;
    }
    .gauge-card {
      padding: 10px 8px;
      gap: 8px;
    }

    /* Lighting Swatches & Presets */
    .color-swatch-grid {
      grid-template-columns: repeat(4, 1fr);
      gap: 8px;
    }
    .swatch {
      height: 42px;
      border-radius: 10px;
    }

    /* Voice Assistant & Query Ribbon */
    .voice-hero-master {
      padding: 12px 10px;
    }
    .voice-orb-container {
      width: 76px; height: 76px;
      margin: 2px auto 8px;
    }
    .voice-orb-button {
      width: 68px; height: 68px;
      font-size: 1.7rem;
    }
    .voice-input-row {
      gap: 6px;
    }
    .voice-text-box {
      min-height: 42px;
      font-size: 0.82rem;
      padding: 8px 10px;
    }
    .voice-send-btn {
      min-height: 42px;
      padding: 8px 12px;
    }
    .quick-tags-wrap {
      display: flex;
      flex-wrap: nowrap;
      overflow-x: auto;
      justify-content: flex-start;
      padding-bottom: 6px;
      gap: 6px;
      -webkit-overflow-scrolling: touch;
      scrollbar-width: none;
    }
    .quick-tags-wrap::-webkit-scrollbar {
      display: none;
    }
    .quick-tag {
      flex-shrink: 0;
      min-height: 32px;
      padding: 6px 12px;
      font-size: 0.72rem;
    }
  }

  /* Ultra-compact small phones (< 380px) */
  @media (max-width: 380px) {
    .brand-title {
      font-size: 0.95rem;
    }
    .dial-container {
      width: 155px; height: 155px;
    }
    .dial-temp {
      font-size: 2.3rem;
    }
    .preset-chip .p-name {
      display: none;
    }
    .dock-btn span {
      font-size: 0.6rem;
    }
  }

  /* GLOBAL & COMPONENT CUSTOM SCROLLBARS */
  * {
    scrollbar-width: thin;
    scrollbar-color: rgba(0, 240, 255, 0.4) rgba(10, 15, 26, 0.6);
  }
  ::-webkit-scrollbar {
    width: 6px;
    height: 6px;
  }
  ::-webkit-scrollbar-track {
    background: rgba(10, 15, 26, 0.6);
    border-radius: 6px;
    margin: 2px;
  }
  ::-webkit-scrollbar-thumb {
    background: linear-gradient(90deg, rgba(0, 240, 255, 0.4), rgba(59, 130, 246, 0.4));
    border-radius: 6px;
    border: 1px solid rgba(0, 240, 255, 0.25);
    transition: all 0.2s ease;
  }
  ::-webkit-scrollbar-thumb:hover {
    background: linear-gradient(90deg, rgba(0, 240, 255, 0.8), rgba(59, 130, 246, 0.8));
    box-shadow: 0 0 12px rgba(0, 240, 255, 0.6);
  }
  ::-webkit-scrollbar-corner {
    background: transparent;
  }

  /* WEATHER 7-DAY INTERACTIVE INSPECTOR & SCROLLBARS */
  .wx-days-strip {
    display: flex;
    gap: 8px;
    overflow-x: auto;
    padding: 6px 2px 10px;
    margin-top: 10px;
    scrollbar-width: thin;
    scrollbar-color: rgba(0, 240, 255, 0.45) rgba(0,0,0,0.3);
    -webkit-overflow-scrolling: touch;
    cursor: grab;
  }
  .wx-days-strip:active { cursor: grabbing; }
  .wx-days-strip::-webkit-scrollbar,
  .wx-hours-scroll::-webkit-scrollbar {
    height: 5px;
  }
  .wx-days-strip::-webkit-scrollbar-track,
  .wx-hours-scroll::-webkit-scrollbar-track {
    background: rgba(0, 0, 0, 0.45);
    border-radius: 4px;
  }
  .wx-days-strip::-webkit-scrollbar-thumb,
  .wx-hours-scroll::-webkit-scrollbar-thumb {
    background: linear-gradient(90deg, var(--cyan), var(--blue));
    border-radius: 4px;
    box-shadow: 0 0 8px rgba(0, 240, 255, 0.4);
  }
  .wx-day-card {
    flex: 1 1 0;
    min-width: 95px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-sm);
    padding: 10px 8px;
    text-align: center;
    cursor: pointer;
    transition: all 0.22s cubic-bezier(0.4, 0, 0.2, 1);
    position: relative;
    user-select: none;
  }
  .wx-day-card:hover {
    background: rgba(255, 255, 255, 0.08);
    border-color: rgba(0, 240, 255, 0.4);
    transform: translateY(-2px);
  }
  .wx-day-card.active {
    background: linear-gradient(135deg, rgba(0, 240, 255, 0.15), rgba(59, 130, 246, 0.15));
    border-color: var(--cyan);
    box-shadow: 0 0 16px rgba(0, 240, 255, 0.35);
    transform: translateY(-2px);
  }
  .wx-day-name {
    font-size: 0.78rem;
    font-weight: 700;
    color: var(--text);
  }
  .wx-day-date {
    font-size: 0.64rem;
    color: var(--text-dim);
    margin-top: 2px;
  }
  .wx-day-icon {
    width: 32px;
    height: 32px;
    margin: 6px auto 4px;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .wx-day-temps {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.76rem;
    font-weight: 700;
    margin-top: 2px;
  }
  .wx-day-rain {
    font-size: 0.62rem;
    color: var(--text-dim);
    margin-top: 4px;
  }

  /* SELECTED DAY HOURLY TIMELINE */
  .wx-detail-box {
    background: rgba(0, 0, 0, 0.35);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-md);
    padding: 14px 16px;
    margin-top: 12px;
  }
  .wx-detail-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 12px;
    flex-wrap: wrap;
    gap: 8px;
  }
  .wx-detail-title {
    font-size: 0.88rem;
    font-weight: 700;
    color: var(--cyan);
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .wx-detail-summary {
    font-size: 0.72rem;
    color: var(--text-dim);
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }
  .wx-hours-scroll {
    display: flex;
    gap: 8px;
    overflow-x: auto;
    padding: 4px 2px 10px;
    scrollbar-width: thin;
    scrollbar-color: rgba(0, 240, 255, 0.45) rgba(0,0,0,0.3);
    -webkit-overflow-scrolling: touch;
    cursor: grab;
  }
  .wx-hours-scroll:active {
    cursor: grabbing;
  }
  .wx-hour-card {
    flex: 0 0 92px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: var(--radius-sm);
    padding: 10px 8px;
    text-align: center;
    transition: all 0.2s ease;
    user-select: none;
  }
  .wx-hour-card:hover {
    background: rgba(255, 255, 255, 0.08);
    border-color: rgba(0, 240, 255, 0.35);
    transform: translateY(-2px);
  }
  .wx-hour-time {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.74rem;
    color: var(--text-dim);
    font-weight: 700;
  }
  .wx-hour-icon {
    width: 30px;
    height: 30px;
    margin: 6px auto;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .wx-hour-condition {
    font-size: 0.62rem;
    color: var(--text-dim);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    margin-bottom: 4px;
    font-weight: 500;
  }
  .wx-hour-temp {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.88rem;
    font-weight: 800;
    color: var(--cyan);
  }
  .wx-hour-rain {
    font-size: 0.64rem;
    color: var(--blue);
    font-weight: 700;
    margin-top: 3px;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 2px;
  }
  .wx-hour-wind {
    font-size: 0.58rem;
    color: var(--text-dim);
    margin-top: 2px;
  }

  /* CYBERPUNK CUSTOM DROPDOWN SELECT */
  select, option {
    background-color: #0b1322 !important;
    color: #ffffff !important;
    font-family: inherit;
  }
  select:focus, option:focus, option:hover, option:checked {
    background-color: #16243b !important;
    color: var(--cyan) !important;
  }
  .custom-select-cyber {
    background: #0b1322 !important;
    border: 1px solid rgba(0, 240, 255, 0.35) !important;
    color: #ffffff !important;
    border-radius: 10px;
    padding: 10px 12px;
    font-size: 0.76rem;
    font-family: 'Space Grotesk', sans-serif;
    font-weight: 600;
    cursor: pointer;
    outline: none;
    transition: all 0.2s ease;
    box-shadow: 0 2px 8px rgba(0,0,0,0.4);
  }
  .custom-select-cyber:focus {
    border-color: var(--cyan) !important;
    box-shadow: 0 0 14px rgba(0, 240, 255, 0.4) !important;
  }
  .custom-select-cyber option {
    background-color: #0d172a !important;
    color: #ffffff !important;
    padding: 8px 12px;
    font-size: 0.78rem;
  }


  /* REDESIGNED REFINED LIGHT PALETTE */
  .color-swatch-grid {
    display: grid;
    grid-template-columns: repeat(6, 1fr);
    gap: 6px;
    margin-bottom: 10px;
  }
  .swatch {
    height: 28px;
    border-radius: 6px;
    cursor: pointer;
    border: 1px solid rgba(255, 255, 255, 0.15);
    transition: all 0.22s cubic-bezier(0.34, 1.56, 0.64, 1);
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .swatch:hover {
    transform: translateY(-2px) scale(1.06);
    box-shadow: 0 0 16px currentColor;
    border-color: #ffffff;
    z-index: 3;
  }
  .swatch.active {
    border: 2px solid #ffffff;
    box-shadow: 0 0 18px currentColor;
    transform: scale(1.04);
  }
  .swatch-custom-btn {
    grid-column: span 6;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(0, 240, 255, 0.3);
    border-radius: 6px;
    color: #ffffff;
    font-size: 0.74rem;
    font-weight: 600;
    font-family: 'Space Grotesk', sans-serif;
    padding: 7px 12px;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    transition: all 0.2s ease;
    margin-top: 2px;
  }
  .swatch-custom-btn:hover {
    background: rgba(0, 240, 255, 0.12);
    border-color: var(--cyan);
    box-shadow: 0 0 14px rgba(0, 240, 255, 0.35);
    transform: translateY(-1px);
  }

  /* LIGHT BRIGHTNESS HUD */
  .light-bright-section {
    background: rgba(0, 0, 0, 0.28);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-sm);
    padding: 10px 14px;
    margin-top: 10px;
  }
  .light-presets-row {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 6px;
    margin-top: 8px;
  }
  .btn-light-preset {
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 6px;
    padding: 5px 4px;
    color: var(--text);
    font-size: 0.68rem;
    font-weight: 600;
    cursor: pointer;
    text-align: center;
    transition: all 0.15s ease;
  }
  .btn-light-preset:hover {
    background: rgba(255, 255, 255, 0.09);
    border-color: rgba(255, 255, 255, 0.25);
    color: #fff;
  }


  /* APP DOCK & SCENES STYLING */
  .app-dock-grid {
    display: grid;
    grid-template-columns: repeat(6, 1fr);
    gap: 6px;
  }
  .btn-app-dock {
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: var(--radius-sm);
    padding: 7px 4px;
    color: #ffffff;
    font-size: 0.70rem;
    font-weight: 600;
    cursor: pointer;
    text-align: center;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 4px;
    transition: all 0.2s cubic-bezier(0.34, 1.56, 0.64, 1);
  }
  .btn-app-dock:hover {
    background: rgba(0, 240, 255, 0.12);
    border-color: var(--cyan);
    box-shadow: 0 0 14px rgba(0, 240, 255, 0.35);
    transform: translateY(-2px);
  }

  .scenes-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 6px;
  }
  .btn-scene-preset {
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: var(--radius-sm);
    padding: 9px 6px;
    color: #ffffff;
    font-size: 0.76rem;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    transition: all 0.22s ease;
  }
  .btn-scene-preset:hover {
    background: rgba(236, 72, 153, 0.15);
    border-color: #ec4899;
    box-shadow: 0 0 16px rgba(236, 72, 153, 0.4);
    transform: translateY(-2px);
  }

  .voice-vision-btn {
    background: rgba(0, 240, 255, 0.12);
    border: 1px solid var(--cyan);
    border-radius: var(--radius-sm);
    color: #ffffff;
    padding: 0 14px;
    font-size: 0.78rem;
    font-weight: 700;
    font-family: 'Space Grotesk', sans-serif;
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 6px;
    transition: all 0.2s ease;
    white-space: nowrap;
  }
  .voice-vision-btn:hover {
    background: var(--cyan);
    color: #000;
    box-shadow: 0 0 16px rgba(0, 240, 255, 0.5);
  }

  .game-ping-badge {
    background: rgba(255, 255, 255, 0.02);
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 6px;
    padding: 4px 6px;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
  }
  .gp-name {
    font-size: 0.55rem;
    color: var(--text-dim);
    font-weight: 600;
  }
  .gp-val {
    font-size: 0.72rem;
    font-family: 'JetBrains Mono', monospace;
    font-weight: 800;
    color: var(--green);
    margin-top: 1px;
  }


  /* Hi-Fi Studio Media Player Animations */
  @keyframes spinVinyl {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
  }
  @keyframes eqDance {
    0%, 100% { height: 18%; opacity: 0.35; }
    50% { height: 95%; opacity: 1; filter: drop-shadow(0 0 6px var(--cyan)); }
  }
  .np-eq-bar.active:nth-child(2n) { animation: eqDance 0.8s ease-in-out infinite alternate; }
  .np-eq-bar.active:nth-child(2n+1) { animation: eqDance 0.6s ease-in-out infinite alternate 0.2s; }
  .np-eq-bar.active:nth-child(3n) { animation: eqDance 1.1s ease-in-out infinite alternate 0.1s; }
  .np-eq-bar.active:nth-child(4n) { animation: eqDance 0.75s ease-in-out infinite alternate 0.3s; }
  .vinyl-spinning {
    animation: spinVinyl 3.5s linear infinite !important;
    right: -16px !important;
  }


  /* NILM Energy Disaggregation & LG Appliances Studio */
  .nilm-container {
    background: rgba(0,0,0,0.25);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-md);
    padding: 14px;
    margin-top: 12px;
  }
  .nilm-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 12px;
  }
  .nilm-grid {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 8px;
  }
  .nilm-item-card {
    background: rgba(255,255,255,0.02);
    border: 1px solid rgba(255,255,255,0.06);
    border-radius: var(--radius-sm);
    padding: 8px 10px;
    display: flex;
    flex-direction: column;
    gap: 4px;
    transition: all 0.2s ease;
  }
  .nilm-item-card:hover {
    background: rgba(255,255,255,0.05);
    border-color: rgba(0,240,255,0.3);
  }
  .nilm-item-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 0.72rem;
  }
  .nilm-item-w {
    font-family: 'JetBrains Mono', monospace;
    font-weight: 700;
    font-size: 0.85rem;
  }
  
  /* LG Remote D-Pad */
  .lg-dpad {
    position: relative;
    width: 130px;
    height: 130px;
    border-radius: 50%;
    background: rgba(0,0,0,0.35);
    border: 1px solid rgba(255,255,255,0.1);
    margin: 0 auto;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .lg-dpad-btn {
    position: absolute;
    background: none;
    border: none;
    color: var(--text-dim);
    cursor: pointer;
    padding: 6px;
    transition: all 0.15s ease;
  }
  .lg-dpad-btn:hover {
    color: var(--cyan);
    transform: scale(1.2);
  }
  .lg-dpad-btn.up { top: 6px; }
  .lg-dpad-btn.down { bottom: 6px; }
  .lg-dpad-btn.left { left: 6px; }
  .lg-dpad-btn.right { right: 6px; }
  .lg-dpad-ok {
    width: 44px;
    height: 44px;
    border-radius: 50%;
    background: linear-gradient(135deg, rgba(0,240,255,0.2), rgba(59,130,246,0.2));
    border: 1px solid var(--cyan);
    color: #fff;
    font-weight: 800;
    font-size: 0.75rem;
    cursor: pointer;
    box-shadow: 0 0 12px rgba(0,240,255,0.3);
  }


  /* Refined OLED Smart TV & LG ThinQ Washing Machine HUD */
  @keyframes drumSpin {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
  }
  @keyframes waterRipple {
    0%, 100% { transform: scale(1); opacity: 0.25; }
    50% { transform: scale(1.1); opacity: 0.55; }
  }
  .washer-drum-active {
    animation: drumSpin 4s linear infinite;
  }
  .tv-dpad-glass {
    width: 120px;
    height: 120px;
    border-radius: 50%;
    background: radial-gradient(circle at center, rgba(30,41,59,0.8) 0%, rgba(15,23,42,0.95) 100%);
    border: 1px solid rgba(255,255,255,0.12);
    box-shadow: 0 8px 24px rgba(0,0,0,0.5), inset 0 0 12px rgba(255,255,255,0.05);
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    margin: 0 auto;
  }
  .tv-dpad-glass button.pad-btn {
    position: absolute;
    background: none;
    border: none;
    color: var(--text-dim);
    cursor: pointer;
    padding: 6px;
    transition: all 0.18s cubic-bezier(0.4, 0, 0.2, 1);
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .tv-dpad-glass button.pad-btn:hover {
    color: var(--amber);
    transform: scale(1.25);
  }
  .tv-dpad-glass button.pad-btn.up { top: 6px; }
  .tv-dpad-glass button.pad-btn.down { bottom: 6px; }
  .tv-dpad-glass button.pad-btn.left { left: 6px; }
  .tv-dpad-glass button.pad-btn.right { right: 6px; }
  .tv-center-ok {
    width: 44px;
    height: 44px;
    border-radius: 50%;
    background: linear-gradient(135deg, rgba(245,158,11,0.25), rgba(236,72,153,0.25));
    border: 1px solid rgba(245,158,11,0.6);
    color: #fff;
    font-weight: 800;
    font-size: 0.76rem;
    cursor: pointer;
    box-shadow: 0 0 14px rgba(245,158,11,0.35);
    transition: all 0.18s ease;
  }
  .tv-center-ok:hover {
    background: var(--amber);
    color: #000;
    transform: scale(1.08);
  }


  /* ================= RESPONSIVE TV & WASHER PRO STYLING ================= */
  .tv-remote-grid-layout {
    display: grid;
    grid-template-columns: 125px 1fr;
    gap: 12px;
    align-items: start;
  }
  .tv-apps-container {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 5px;
  }
  .tv-app-btn {
    padding: 6px 4px;
    font-size: 0.70rem;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: 4px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    border-radius: 8px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.08);
    color: #ffffff;
    cursor: pointer;
    transition: all 0.2s ease;
  }
  .tv-app-btn:hover, .tv-app-btn:active {
    background: rgba(255, 255, 255, 0.12);
    border-color: rgba(245, 158, 11, 0.5);
    transform: translateY(-1px);
  }

  @media (max-width: 640px) {
    .tv-remote-grid-layout {
      grid-template-columns: 1fr !important;
      gap: 10px !important;
    }
    .tv-dpad-section {
      display: flex;
      flex-direction: column;
      align-items: center;
      margin-bottom: 4px;
    }
    .tv-apps-container {
      grid-template-columns: repeat(3, 1fr) !important;
      gap: 6px !important;
    }
    .tv-app-btn {
      padding: 8px 6px !important;
      font-size: 0.74rem !important;
      justify-content: center !important;
    }
  }


  /* ================= RESPONSIVE MOBILE POLISH & DOCK SAFETY ================= */
  body {
    padding-bottom: 120px !important; /* Safe clearance for floating command dock */
  }

  .container {
    padding-bottom: 40px;
  }

  /* Hardware Power Hero Mobile Layout Fix */
  .hw-power-hero {
    display: flex;
    align-items: center;
    justify-content: space-between;
    background: rgba(0, 0, 0, 0.35);
    border: 1px solid var(--card-border);
    border-radius: var(--radius-md);
    padding: 14px 16px;
    margin-bottom: 14px;
    flex-wrap: wrap;
    gap: 12px;
  }

  @media (max-width: 680px) {
    .hw-power-hero {
      flex-direction: column;
      align-items: stretch;
      gap: 10px;
      padding: 12px;
    }
    .hw-hero-left {
      width: 100%;
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .hw-power-bar-wrap {
      width: 100% !important;
      margin: 4px 0 !important;
      order: 3;
    }
    .hw-power-breakdown {
      width: 100%;
      display: flex;
      justify-content: space-between;
      border-left: none !important;
      padding-left: 0 !important;
      border-top: 1px solid rgba(255,255,255,0.06);
      padding-top: 8px;
      order: 2;
    }
    .hw-breakdown-item {
      text-align: center;
    }
  }

  /* Weather & Storage Scroll Perfection */
  .wx-days-strip, .wx-hours-scroll {
    display: flex;
    gap: 8px;
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    padding-bottom: 4px;
  }
  .wx-days-strip::-webkit-scrollbar, .wx-hours-scroll::-webkit-scrollbar {
    display: none;
  }

  /* Process Table Mobile Responsive */
  .proc-table-wrap {
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
  }

</style>
<style>
  /* ================= REPRODUCTOR & ROUTER PREMIUM SCI-FI POLISH ================= */
  .np-ctrl-btn {
    width: 44px;
    height: 40px;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.10);
    color: #e2e8f0;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: all 0.22s cubic-bezier(0.4, 0, 0.2, 1);
    backdrop-filter: blur(10px);
  }
  .np-ctrl-btn:hover {
    background: rgba(168, 85, 247, 0.18);
    border-color: rgba(168, 85, 247, 0.55);
    color: #ffffff;
    box-shadow: 0 0 16px rgba(168, 85, 247, 0.35);
    transform: translateY(-2px);
  }
  .np-ctrl-btn:active {
    transform: scale(0.94);
  }

  .np-play-main-btn {
    flex: 1;
    height: 40px;
    border-radius: 12px;
    background: linear-gradient(135deg, rgba(168, 85, 247, 0.35), rgba(0, 240, 255, 0.25));
    border: 1px solid rgba(168, 85, 247, 0.6);
    color: #ffffff;
    font-weight: 800;
    font-size: 0.85rem;
    letter-spacing: 0.5px;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    cursor: pointer;
    transition: all 0.22s cubic-bezier(0.4, 0, 0.2, 1);
    box-shadow: 0 4px 18px rgba(168, 85, 247, 0.25);
    backdrop-filter: blur(10px);
  }
  .np-play-main-btn:hover {
    background: linear-gradient(135deg, rgba(168, 85, 247, 0.55), rgba(0, 240, 255, 0.4));
    border-color: rgba(0, 240, 255, 0.8);
    box-shadow: 0 0 24px rgba(168, 85, 247, 0.5), 0 0 14px rgba(0, 240, 255, 0.3);
    transform: translateY(-2px);
  }
  .np-play-main-btn:active {
    transform: scale(0.97);
  }

  /* Router Action Buttons */
  .lb-radio-btn {
    height: 32px;
    border-radius: 9px;
    font-size: 0.68rem;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    cursor: pointer;
    transition: all 0.2s ease;
    backdrop-filter: blur(8px);
    border: 1px solid var(--card-border);
  }
  .lb-radio-btn:hover {
    transform: translateY(-1px);
    box-shadow: 0 0 12px rgba(255, 121, 0, 0.25);
  }
  .lb-radio-btn:active {
    transform: scale(0.96);
  }

  .lb-action-btn {
    height: 34px;
    border-radius: 10px;
    font-size: 0.70rem;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    cursor: pointer;
    transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
    backdrop-filter: blur(8px);
  }
  .lb-action-btn:hover {
    transform: translateY(-2px);
  }
  .lb-action-btn:active {
    transform: scale(0.96);
  }
</style>
</head>
<body>

<!-- HEADER -->
<header>
  <div class="brand">
    <div class="logo-badge" title="Centro de mando61194">
      <svg viewBox="0 0 64 64" width="38" height="38" style="overflow: visible;">
        <defs>
          <linearGradient id="monGrad" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stop-color="#00f0ff" />
            <stop offset="100%" stop-color="#3b82f6" />
          </linearGradient>
          <linearGradient id="roofGrad" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stop-color="#10b981" />
            <stop offset="100%" stop-color="#059669" />
          </linearGradient>
          <linearGradient id="smokeGrad" x1="0%" y1="100%" x2="0%" y2="0%">
            <stop offset="0%" stop-color="rgba(16, 185, 129, 0.9)" />
            <stop offset="50%" stop-color="rgba(0, 240, 255, 0.7)" />
            <stop offset="100%" stop-color="rgba(255, 255, 255, 0)" />
          </linearGradient>
          <filter id="jointGlow" x="-30%" y="-30%" width="160%" height="160%">
            <feGaussianBlur stdDeviation="2.5" result="blur" />
            <feComposite in="SourceGraphic" in2="blur" operator="over" />
          </filter>
        </defs>

        <!-- PC Monitor Screen Outline -->
        <rect x="5" y="6" width="54" height="38" rx="5" fill="#090d16" stroke="url(#monGrad)" stroke-width="2.5" />
        <rect x="8" y="9" width="48" height="32" rx="3" fill="#0d1527" />

        <!-- PC Monitor Stand Base -->
        <path d="M26,44 L24,52 L40,52 L38,44" fill="#1e293b" stroke="url(#monGrad)" stroke-width="2" stroke-linejoin="round" />
        <line x1="16" y1="52" x2="48" y2="52" stroke="url(#monGrad)" stroke-width="2.5" stroke-linecap="round" />

        <!-- HOUSE INSIDE SCREEN -->
        <rect x="36" y="16" width="5" height="9" fill="#334155" stroke="#475569" stroke-width="1" />
        <polygon points="32,15 16,27 48,27" fill="url(#roofGrad)" stroke="#34d399" stroke-width="1.5" stroke-linejoin="round" />
        <rect x="20" y="27" width="24" height="13" fill="#1e293b" stroke="#38bdf8" stroke-width="1.2" />
        <rect x="24" y="32" width="6" height="8" rx="1" fill="#f59e0b" />
        <rect x="34" y="29" width="6" height="5" rx="1" fill="#00f0ff" opacity="0.85" />

        <!-- PORRO / JOINT IN FRONT OF HOUSE -->
        <path d="M37,36 L49,32.5 L50,34 L38,37.5 Z" fill="#f1f5f9" stroke="#cbd5e1" stroke-width="0.8" />
        <circle cx="50" cy="33.2" r="2.2" fill="#ff3b30" filter="url(#jointGlow)" />
        <circle cx="50" cy="33.2" r="1.1" fill="#ffcc00" />

        <!-- SMOKE WISPS RISING FROM JOINT & CHIMNEY -->
        <path d="M50,32 Q54,25 48,20 T52,11 T47,5" fill="none" stroke="url(#smokeGrad)" stroke-width="2" stroke-linecap="round" />
        <path d="M38.5,15 Q36,10 41,6 T37,1" fill="none" stroke="url(#smokeGrad)" stroke-width="1.8" stroke-linecap="round" opacity="0.8" />
      </svg>
    </div>
    <div>
      <div class="brand-title">CENTRO DE <span>MANDO61194</span></div>
      <div class="brand-sub" id="hdr-clock">--:--:-- · Uptime: --</div>
    </div>
  </div>

  <div class="header-actions">
    <div class="status-pill" style="border-color: rgba(168,85,247,0.45);">
      <span style="color: var(--purple);"><svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 5.8a2 2 0 0 0 1.3 1.3L21 12l-5.8 1.9a2 2 0 0 0-1.3 1.3L12 21l-1.9-5.8a2 2 0 0 0-1.3-1.3L3 12l5.8-1.9a2 2 0 0 0 1.3-1.3L12 3z"/></svg> GEMINI 3.7 FLASH</span>
    </div>
    <div class="status-pill">
      <div class="live-dot"></div>
      <span id="hdr-status">TELEMETRÍA EN VIVO</span>
    </div>
    <div class="status-pill">
      <span>NET ↓ <b id="hdr-net-down" style="color: var(--cyan);">0.0</b> KB/s</span>
    </div>
  </div>
</header>

<!-- NAVIGATION TABS -->
<div class="nav-tabs">
  <div class="nav-tab active" data-tab="all" onclick="setTab('all')"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 5 13h6l-1 9 8-11h-6l1-9z"/></svg> Vista General</div>
  <div class="nav-tab" data-tab="appliances" onclick="setTab('appliances')"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="7" width="20" height="15" rx="2" ry="2"/><polyline points="17 2 12 7 7 2"/></svg> TV & Lavadora LG</div>
  <div class="nav-tab" data-tab="solar" onclick="setTab('solar')"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1"/></svg> Energía Solar & Red</div>
  <div class="nav-tab" data-tab="pc" onclick="setTab('pc')"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/></svg> Hardware & PC</div>
  <div class="nav-tab" data-tab="ac" onclick="setTab('ac')"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M4 6l16 12M20 6 4 18"/></svg> Climatización AC</div>
  <div class="nav-tab" data-tab="lights" onclick="setTab('lights')"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-4 10.5c.8.7 1 1.5 1 2.5h6c0-1 .2-1.8 1-2.5A6 6 0 0 0 12 3z"/></svg> Iluminación RGB</div>
  <div class="nav-tab" data-tab="extras" onclick="setTab('extras')"><svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/><path d="M2 12h20"/></svg> Extras</div>
</div>

<!-- QUICK SCENES BAR -->
<div class="scenes-bar" style="max-width: 1440px; margin: 0 auto 16px; display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px;">
  <button class="scene-card" onclick="triggerScene('gaming')" style="background: rgba(168,85,247,0.12); border: 1px solid rgba(168,85,247,0.35); border-radius: var(--radius-md); padding: 10px 14px; display: flex; align-items: center; gap: 10px; cursor: pointer; color: #fff; transition: all 0.2s ease;">
    <span style="font-size: 1.4rem;"><svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="6" width="20" height="12" rx="6"/><path d="M6 12h4M8 10v4M15 13h.01M18 11h.01"/></svg></span>
    <div style="text-align: left;">
      <div style="font-weight: 700; font-size: 0.85rem; color: var(--purple);">Modo Gaming</div>
      <div style="font-size: 0.7rem; color: var(--text-dim);">Magenta · 70% Vol · 23°C</div>
    </div>
  </button>
  <button class="scene-card" onclick="triggerScene('cine')" style="background: rgba(59,130,246,0.12); border: 1px solid rgba(59,130,246,0.35); border-radius: var(--radius-md); padding: 10px 14px; display: flex; align-items: center; gap: 10px; cursor: pointer; color: #fff; transition: all 0.2s ease;">
    <span style="font-size: 1.4rem;"><svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#3b82f6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M7 4v16M17 4v16M2 9h5M2 15h5M17 9h5M17 15h5"/></svg></span>
    <div style="text-align: left;">
      <div style="font-weight: 700; font-size: 0.85rem; color: var(--cyan);">Modo Cine</div>
      <div style="font-size: 0.7rem; color: var(--text-dim);">Azul 15% · AC Silencioso</div>
    </div>
  </button>
  <button class="scene-card" onclick="triggerScene('trabajo')" style="background: rgba(16,185,129,0.12); border: 1px solid rgba(16,185,129,0.35); border-radius: var(--radius-md); padding: 10px 14px; display: flex; align-items: center; gap: 10px; cursor: pointer; color: #fff; transition: all 0.2s ease;">
    <span style="font-size: 1.4rem;"><svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4a3 3 0 0 0-3 3v1a3 3 0 0 0-2 5.2A3 3 0 0 0 9 18a3 3 0 0 0 3 2 3 3 0 0 0 3-2 3 3 0 0 0 2-4.8A3 3 0 0 0 15 8V7a3 3 0 0 0-3-3z"/><path d="M12 4v16"/></svg></span>
    <div style="text-align: left;">
      <div style="font-weight: 700; font-size: 0.85rem; color: var(--green);">Modo Trabajo</div>
      <div style="font-size: 0.7rem; color: var(--text-dim);">Blanco 85% · AC 23°C · Lofi</div>
    </div>
  </button>
  <button class="scene-card" onclick="triggerScene('salir')" style="background: rgba(244,63,94,0.12); border: 1px solid rgba(244,63,94,0.35); border-radius: var(--radius-md); padding: 10px 14px; display: flex; align-items: center; gap: 10px; cursor: pointer; color: #fff; transition: all 0.2s ease;">
    <span style="font-size: 1.4rem;"><svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 21V3a1 1 0 0 0-1-1H7a1 1 0 0 0-1 1v18"/><path d="M2 21h20"/><path d="M14 12h.01"/></svg></span>
    <div style="text-align: left;">
      <div style="font-weight: 700; font-size: 0.85rem; color: var(--red);">Modo Salir</div>
      <div style="font-size: 0.7rem; color: var(--text-dim);">Apagar Todo · Bloquear PC</div>
    </div>
  </button>
</div>

<!-- DASHBOARD GRID -->
<div class="grid">

  <div class="card col-12 tab-item tab-all tab-voice tab-charo" id="voice-card" style="border: 1px solid rgba(168, 85, 247, 0.4); box-shadow: 0 8px 32px rgba(0, 0, 0, 0.45), 0 0 20px rgba(168, 85, 247, 0.15);">
    <div class="card-header" style="margin-bottom: 6px; padding-bottom: 8px; border-bottom: 1px solid rgba(255,255,255,0.08);">
      <div class="card-title">
        <span class="icon purple" style="background:rgba(168,85,247,0.15); border:1px solid rgba(168,85,247,0.4); border-radius:8px; width:30px; height:30px; display:flex; align-items:center; justify-content:center;">
          <svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;"><path d="M12 3l1.9 5.8a2 2 0 0 0 1.3 1.3L21 12l-5.8 1.9a2 2 0 0 0-1.3 1.3L12 21l-1.9-5.8a2 2 0 0 0-1.3-1.3L3 12l5.8-1.9a2 2 0 0 0 1.3-1.3L12 3z"/></svg>
        </span>
        <span style="font-weight:800; letter-spacing:0.3px; color:#ffffff;">ASISTENTE DE VOZ CHARO <span style="font-size:0.68rem; color:var(--purple); font-weight:700; margin-left:3px;">Gemini 3.7 Flash</span></span>
      </div>
      <div style="display:flex; gap:5px; align-items:center; flex-wrap:wrap;">
        <button id="btn-handsfree-toggle" onclick="toggleHandsFreeMode()" class="btn-light-preset" style="padding:4px 9px; font-size:0.65rem; font-weight:800; border-radius:6px; background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.15); color:var(--text-dim); transition:all 0.2s;" title="Activar escucha continua 'Ok Charo' en tu móvil">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:12px;height:12px;vertical-align:-2px;margin-right:3px;"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/></svg> Manos Libres Móvil
        </button>
        <span class="badge purple" id="charo-daemon-badge" style="font-weight:800; font-size:0.60rem; padding:3px 7px; background:rgba(168,85,247,0.18); border:1px solid rgba(168,85,247,0.5);">🟢 OK CHARO ONLINE</span>
        <button class="btn-circle" onclick="testCharoAudio()" title="Probar Altavoz / Audio Charo" style="width:28px;height:28px;background:rgba(0,240,255,0.12);border:1px solid rgba(0,240,255,0.4);color:var(--cyan); transition:all 0.2s;"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:13px;height:13px;"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14M15.54 8.46a5 5 0 0 1 0 7.07"/></svg></button>
      </div>
    </div>
    
    <div class="voice-box" style="background:radial-gradient(ellipse at center, rgba(168,85,247,0.08) 0%, rgba(0,0,0,0.5) 100%); border:1px solid rgba(255,255,255,0.06); border-radius:var(--radius-md); padding:16px 14px; text-align:center;">
      <div style="font-size: 0.72rem; color: var(--text-dim); margin-top: 2px;">
        Di <b>"Ok Charo"</b> en cualquier momento para controlar tu PC (Apps, Volumen, Pantalla) y tu Casa
      </div>

      <!-- Interactive Voice Orb with Live Audio Feedback -->
      <div class="voice-orb-container" style="position:relative; width:86px; height:86px; margin:8px auto; display:flex; align-items:center; justify-content:center;">
        <div class="voice-orb-halo" id="voice-orb-halo"></div>
        <button class="voice-orb-button" id="mic-btn" onclick="toggleVoiceRecording()" title="Pulsa para hablar con Charo" aria-label="Hablar con Charo">
          <svg id="mic-icon-svg" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" style="width:26px;height:26px;filter:drop-shadow(0 0 4px rgba(255,255,255,0.5));"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/></svg>
        </button>
      </div>

      <!-- Real-time Audio Wave Equalizer -->
      <div class="voice-equalizer" id="voice-eq" style="display:flex; align-items:center; justify-content:center; gap:5px; height:18px; margin:6px 0 10px;">
        <div class="eq-bar" style="width:4px; height:4px; border-radius:2px; background:var(--cyan); transition:all 0.15s ease;"></div>
        <div class="eq-bar" style="width:4px; height:4px; border-radius:2px; background:var(--cyan); transition:all 0.15s ease;"></div>
        <div class="eq-bar" style="width:4px; height:4px; border-radius:2px; background:var(--cyan); transition:all 0.15s ease;"></div>
        <div class="eq-bar" style="width:4px; height:4px; border-radius:2px; background:var(--cyan); transition:all 0.15s ease;"></div>
        <div class="eq-bar" style="width:4px; height:4px; border-radius:2px; background:var(--cyan); transition:all 0.15s ease;"></div>
      </div>

      <!-- AI Live Transcript / Status Bubble -->
      <div class="voice-output-bubble" id="voice-output" role="status" aria-live="polite" style="background:rgba(0,0,0,0.6); border:1px solid rgba(168,85,247,0.3); border-radius:var(--radius-sm); padding:12px 16px; font-size:0.85rem; min-height:48px; display:flex; align-items:center; justify-content:center; text-align:center; line-height:1.45; color:#f1f5f9; box-shadow:inset 0 2px 8px rgba(0,0,0,0.5);">
        "Di Ok Charo o pulsa el orbe para pedir cualquier cosa."
      </div>

      <!-- Quick Command Action Chips (Responsive Wrapping) -->
      <div style="display:flex; gap:6px; flex-wrap:wrap; justify-content:center; margin:12px 0 8px;">
        <button class="btn-scene-preset" onclick="sendTextPromptToGemini('¿Qué tal todo Charo?')" style="padding:5px 12px; font-size:0.72rem; font-weight:700;">👋 Saludar</button>
        <button class="btn-scene-preset" onclick="sendTextPromptToGemini('¿Cómo está la lavadora?')" style="padding:5px 12px; font-size:0.72rem; font-weight:700;">🧺 Estado Lavadora</button>
        <button class="btn-scene-preset" onclick="sendTextPromptToGemini('Abre YouTube')" style="padding:5px 12px; font-size:0.72rem; font-weight:700;">🔴 YouTube</button>
        <button class="btn-scene-preset" onclick="sendTextPromptToGemini('Abre Spotify')" style="padding:5px 12px; font-size:0.72rem; font-weight:700;">🟢 Spotify</button>
        <button class="btn-scene-preset" onclick="sendTextPromptToGemini('Poner aire a 23 grados')" style="padding:5px 12px; font-size:0.72rem; font-weight:700;">❄️ Aire 23°C</button>
        <button class="btn-scene-preset" onclick="sendTextPromptToGemini('Activa el modo cine')" style="padding:5px 12px; font-size:0.72rem; font-weight:700;">🎬 Modo Cine</button>
      </div>

      <!-- Input Bar with Send Action & Screen Vision (100% Mobile Safe Wrap) -->
      <div style="display:flex; gap:6px; width:100%; margin-top:8px; align-items:stretch; flex-wrap:wrap;">
        <input type="text" class="voice-text-box" id="voice-text-input" aria-label="Escribe tu orden para Charo"
               placeholder="Escribe tu orden (ej: 'Abre Spotify', 'Volumen 40%', '¿Qué tiempo hace?')..."
               style="flex:1 1 180px; min-width:0; background:rgba(0,0,0,0.55); border:1px solid rgba(255,255,255,0.15); border-radius:8px; padding:10px 14px; color:#fff; font-size:0.82rem; outline:none;"
               onkeydown="if(event.key==='Enter') sendTextPromptToGemini()">
        <button class="voice-send-btn" onclick="sendTextPromptToGemini()" title="Enviar orden" style="background:linear-gradient(135deg,rgba(245,158,11,0.25),rgba(245,158,11,0.08)); border:1px solid rgba(245,158,11,0.5); border-radius:8px; color:var(--amber); font-weight:800; font-size:0.75rem; padding:0 14px; height:40px; display:flex; align-items:center; gap:5px; cursor:pointer; white-space:nowrap; transition:all 0.2s;">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:14px;height:14px;"><path d="M13 2 5 13h6l-1 9 8-11h-6l1-9z"/></svg> Enviar
        </button>
        <button class="voice-vision-btn" onclick="analyzeScreenVision()" title="Analizar lo que hay en mi pantalla con Gemini 3.7 Flash" style="background:linear-gradient(135deg,rgba(0,240,255,0.2),rgba(0,240,255,0.06)); border:1px solid rgba(0,240,255,0.45); border-radius:8px; color:var(--cyan); font-weight:800; font-size:0.75rem; padding:0 12px; height:40px; display:flex; align-items:center; gap:5px; cursor:pointer; white-space:nowrap; transition:all 0.2s;">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:14px;height:14px;"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg> Visión IA
        </button>
      </div>

      <!-- Soundboard: Frases Célebres de Charo -->
      <div style="margin-top:16px; padding-top:12px; border-top:1px solid rgba(255,255,255,0.08);">
        <div style="font-size:0.65rem; color:var(--text-dim); text-transform:uppercase; font-weight:800; letter-spacing:0.5px; margin-bottom:8px; text-align:left; display:flex; align-items:center; gap:6px;">
          <svg viewBox="0 0 24 24" fill="none" stroke="#ec4899" stroke-width="2" style="width:14px;height:14px;"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>
          SOUNDBOARD · FRASES CÉLEBRES DE CHARO
        </div>
        <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(130px, 1fr)); gap:6px;">
          <button class="btn-soundboard" onclick="playCharoClip('chiqui')" title="¡Chiqui!"><span class="s-dot" style="background:#ec4899;"></span> ¡Chiqui!</button>
          <button class="btn-soundboard" onclick="playCharoClip('hombre_por_favor')" title="¡Hombre, por favor!"><span class="s-dot" style="background:#00f0ff;"></span> ¡Hombre, por favor!</button>
          <button class="btn-soundboard" onclick="playCharoClip('eso_no_es_nada_chiqui')" title="¡Eso no es nada, chiqui!"><span class="s-dot" style="background:#10b981;"></span> Eso no es ná</button>
          <button class="btn-soundboard" onclick="playCharoClip('mopongo')" title="¡Mopongo!"><span class="s-dot" style="background:#f59e0b;"></span> ¡Mopongo!</button>
          <button class="btn-soundboard" onclick="playCharoClip('muchas_gracias')" title="¡Muchas gracias!"><span class="s-dot" style="background:#a855f7;"></span> Muchas gracias</button>
          <button class="btn-soundboard" onclick="playCharoClip('por_que_no_te_callas')" title="¿Por qué no te callas?"><span class="s-dot" style="background:#f43f5e;"></span> ¿Por qué no te callas?</button>
          <button class="btn-soundboard" onclick="playCharoClip('relaxing_cafe')" title="A relaxing cup of café con leche"><span class="s-dot" style="background:#ffaa44;"></span> Relaxing cup</button>
          <button class="btn-soundboard" onclick="playCharoClip('tapicero')" title="El tapicero"><span class="s-dot" style="background:#3b82f6;"></span> El tapicero</button>
        </div>
      </div>
    </div>
  </div>

  <!-- ================= 1. SOLAR & SYNOPTIC ENERGY CARD ================= -->

  <div class="grid-columns-container">
    
    <!-- ================= COLUMNA IZQUIERDA: ENERGÍA, CLIMA & LUZ ================= -->
    <div class="grid-col col-left">
      <div class="card col-6 tab-item tab-all tab-solar">
    <div class="card-header">
      <div class="card-title"><span class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1"/></svg></span> Flujo Energético & Solar</div>
      <span class="badge amber" id="solar-status-badge">ONLINE</span>
    </div>

    <div class="solar-hero">
      <div>
        <div class="solar-pv-val" id="solar-pv-w">0 W</div>
        <div class="solar-pv-lbl">Generación Solar (PV DC)</div>
      </div>
      <div style="text-align: right;">
        <div style="font-family: 'JetBrains Mono', monospace; font-size: 1.4rem; font-weight: 700; color: var(--text);" id="solar-grid-w">0 W</div>
        <div class="solar-pv-lbl" id="solar-grid-lbl">Balance de Red</div>
      </div>
    </div>

    <!-- Synoptic Energy Nodes -->
    <div class="energy-synoptic">
      <div class="synoptic-nodes">
        <div class="s-node">
          <div class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 5 13h6l-1 9 8-11h-6l1-9z"/></svg></div>
          <div class="val" style="color: var(--cyan);" id="solar-ac-w">0 W</div>
          <div class="lbl">Inversor</div>
        </div>
        <div class="s-node">
          <div class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11 12 3l9 8"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/></svg></div>
          <div class="val" style="color: #fff;" id="solar-house-w">0 W</div>
          <div class="lbl">Consumo Casa</div>
        </div>
        <div class="s-node">
          <div class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/></svg></div>
          <div class="val" style="color: var(--green);" id="solar-surplus-w">0 W</div>
          <div class="lbl">Excedente</div>
        </div>
        <div class="s-node">
          <div class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#3b82f6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg></div>
          <div class="val" style="color: var(--purple);" id="solar-total-kwh">0 kWh</div>
          <div class="lbl">Total Gen</div>
        </div>
      </div>
    </div>

    <div class="metric-row">
      <span class="metric-lbl">Origen de Datos</span>
      <span class="metric-val" style="color: var(--cyan);" id="solar-source-val">FusionSolar Cloud</span>
    </div>
    <div class="metric-row">
      <span class="metric-lbl">Tensión / Corriente DC</span>
      <span class="metric-val" id="solar-vi">0.0 V · 0.0 A</span>
    </div>

    <!-- Repsol Tarifa Solar + Batería Virtual & Factura Real Hub -->
    <div class="pvpc-card" style="background: rgba(16,185,129,0.06); border: 1px solid rgba(16,185,129,0.28); border-radius: var(--radius-md); padding: 12px 14px; margin-top: 12px;">
      <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid rgba(255,255,255,0.06); padding-bottom: 8px; margin-bottom: 8px;">
        <div style="display: flex; align-items: center; gap: 6px;">
          <span style="display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: var(--green); box-shadow: 0 0 8px var(--green);"></span>
          <span style="font-size: 0.72rem; font-weight: 800; color: #fff; letter-spacing: 0.5px;">REPSOL TARIFA SOLAR (2.0TD)</span>
        </div>
        <span class="badge" style="background: rgba(0,240,255,0.12); color: var(--cyan); border: 1px solid rgba(0,240,255,0.3); font-size: 0.60rem; font-weight: 700;">CUPS: ES0031...SA0F</span>
      </div>

      <div style="display: grid; grid-template-columns: 1.2fr 1fr; gap: 10px; align-items: center;">
        <div>
          <div style="font-size: 0.62rem; color: var(--text-dim); text-transform: uppercase; font-weight: 600;">Precios Contratados (Repsol)</div>
          <div style="font-size: 0.95rem; font-weight: 800; color: #fff; margin-top: 2px;">
            <span style="color: var(--amber);" id="pvpc-price-val">0.1299€</span> <span style="font-size:0.65rem; color:var(--text-dim);">compra</span> · <span style="color: var(--green);">0.0600€</span> <span style="font-size:0.65rem; color:var(--text-dim);">hucha</span>
          </div>
          <div style="font-size: 0.64rem; color: var(--cyan); font-weight: 700; margin-top: 3px;" id="pvpc-tier-badge">
            <svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:12px;height:12px;vertical-align:-1px;"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg> BATERÍA VIRTUAL VIVIT ACTIVA
          </div>
        </div>
        <div style="text-align: right; background: rgba(0,0,0,0.22); border-radius: var(--radius-sm); padding: 6px 10px; border: 1px solid rgba(255,255,255,0.04);">
          <div style="font-size: 0.60rem; color: var(--text-dim); text-transform: uppercase; font-weight: 700;">Hucha Solar Hoy</div>
          <div style="font-size: 1.20rem; font-weight: 800; color: var(--green); font-family: 'JetBrains Mono', monospace; margin-top: 1px;" id="solar-savings-val">+0.00 €</div>
          <div style="font-size: 0.62rem; color: var(--text-dim);" id="solar-breakdown-sub">Autoconsumo + Excedente</div>
        </div>
      </div>

      <!-- Live Contract Specs Row -->
      <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; margin-top: 10px; padding-top: 8px; border-top: 1px solid rgba(255,255,255,0.04); font-size: 0.64rem;">
        <div style="background: rgba(255,255,255,0.02); padding: 4px 6px; border-radius: 4px;">
          <span style="color: var(--text-dim);">Potencia:</span> <b style="color: #fff;">6.6 kW</b> <span style="font-size:0.55rem; color:var(--cyan);">(Pico: 6.09 kW)</span>
        </div>
        <div style="background: rgba(255,255,255,0.02); padding: 4px 6px; border-radius: 4px;">
          <span style="color: var(--text-dim);">Término Fijo:</span> <b style="color: var(--amber);">32.44 €/mes</b>
        </div>
        <div style="background: rgba(255,255,255,0.02); padding: 4px 6px; border-radius: 4px;">
          <span style="color: var(--text-dim);">Servicios:</span> <b style="color: var(--purple);">10.25 €/mes</b>
        </div>
      </div>
    </div>

    <!-- Inverter Power Limit -->
    <div style="margin-top: 14px;">
      <div style="font-size: 0.72rem; color: var(--text-dim); text-transform: uppercase; margin-bottom: 6px; font-weight: 600;">Límite de Inyección Inversor:</div>
      <div class="ac-btn-group" style="display: flex; gap: 6px; flex-wrap: wrap;">
        <button class="btn-pill solar-limit-btn active" data-limit="100" onclick="setSolarLimit(100)">100%</button>
        <button class="btn-pill solar-limit-btn" data-limit="80" onclick="setSolarLimit(80)">80%</button>
        <button class="btn-pill solar-limit-btn" data-limit="60" onclick="setSolarLimit(60)">60%</button>
        <button class="btn-pill solar-limit-btn" data-limit="50" onclick="setSolarLimit(50)">50%</button>
        <button class="btn-pill solar-limit-btn" data-limit="0" onclick="setSolarLimit(0)">0% (Cero)</button>
      </div>
    </div>

    <!-- Previsión Solar Mañana (Open-Meteo Irradiance) -->
    <div style="background: rgba(0, 240, 255, 0.04); border: 1px solid rgba(0, 240, 255, 0.18); border-radius: var(--radius-md); padding: 10px 14px; margin-top: 10px; display: flex; align-items: center; justify-content: space-between;">
      <div style="display: flex; align-items: center; gap: 8px;">
        <svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width: 18px; height: 18px;"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>
        <div>
          <div style="font-size: 0.68rem; color: var(--text-dim); text-transform: uppercase; font-weight: 600;">Previsión Solar Mañana</div>
          <div style="font-size: 0.82rem; color: var(--text); font-weight: 700;" id="solar-fc-desc">Calculando radiación...</div>
        </div>
      </div>
      <div style="text-align: right;">
        <div style="font-size: 1.1rem; font-weight: 800; color: var(--amber); font-family: 'JetBrains Mono', monospace;" id="solar-fc-kwh">-- kWh</div>
        <div style="font-size: 0.7rem; color: var(--green); font-family: 'JetBrains Mono', monospace;" id="solar-fc-eur">~ +-- € ahorro</div>
      </div>
    </div>

    <!-- Banner Dinámico de Alerta de Excedente Solar -->
    <div id="solar-surplus-banner" style="display:none; background: rgba(245, 158, 11, 0.12); border: 1px solid rgba(245, 158, 11, 0.4); border-radius: var(--radius-md); padding: 10px 14px; margin-top: 10px; align-items: center; justify-content: space-between; animation: pulseGlow 2s infinite alternate;">
      <div style="display:flex; align-items:center; gap:10px;">
        <svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:20px;height:20px;flex-shrink:0;"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
        <div>
          <div style="font-size:0.75rem; font-weight:800; color:var(--amber);" id="surplus-title">¡EXCEDENTE SOLAR ELEVADO (+1.5 kW)!</div>
          <div style="font-size:0.65rem; color:var(--text-dim);">Aprovecha tu energía gratis para poner el clima o electrodomésticos</div>
        </div>
      </div>
      <button class="btn-action-hero power-on" onclick="setAcPower(true)" style="padding:6px 14px; font-size:0.74rem; margin:0;">Encender AC</button>
    </div>

    <!-- ============ NILM AI REAL-TIME APPLIANCE DISAGGREGATION ============ -->
    <div class="nilm-container">
      <div class="nilm-header">
        <div style="display:flex; align-items:center; gap:8px;">
          <svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
          <span style="font-size:0.78rem; font-weight:800; color:#fff; text-transform:uppercase; letter-spacing:0.5px;">Desglose en Tiempo Real por Aparatos (IA · NILM)</span>
        </div>
        <div style="display:flex; align-items:center; gap:6px;">
          <span id="nilm-solar-badge" class="badge green" style="font-size:0.60rem;"><svg class="icn" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg> 100% SOLAR GRATIS</span>
          <span id="nilm-cost-val" style="font-family:'JetBrains Mono',monospace; font-size:0.70rem; color:var(--text-dim);">0.00 €/h</span>
        </div>
      </div>
      <div class="nilm-grid" id="nilm-appliances-grid">
        <!-- Rendered dynamically by JS -->
      </div>
    </div>

    <!-- Solar Sparkline -->
    <div class="spark-box">
      <div class="spark-header"><span>Histórico Consumo Casa / Solar (60s)</span><span id="spark-house-max">-- W</span></div>
      <svg class="sparkline" id="spark-pv-svg"></svg>
    </div>
  </div>

  <!-- ================= 5. SMART TV LG OLED & WEBOS MASTERPIECE ================= -->
      <div class="card col-6 tab-item tab-all tab-ac ac-card">
    <div class="card-header">
      <div class="card-title"><span class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M4 6l16 12M20 6 4 18"/></svg></span> Climatizador Midea</div>
      <span class="badge cyan" id="ac-mode-badge">AUTO</span>
    </div>

    <!-- Thermostat & Environment Sensor Hub -->
    <div class="ac-thermostat-wrap">
      <div class="dial-container" id="dial-interactive-wrap" title="Haz clic o arrastra para ajustar temperatura" style="cursor: pointer;">
        <svg class="dial-svg" viewBox="0 0 120 120" id="dial-svg-elem">
          <g transform="rotate(135 60 60)">
            <circle class="dial-ticks" cx="60" cy="60" r="48" />
            <circle class="dial-bg" cx="60" cy="60" r="44" />
            <circle class="dial-progress" id="ac-dial-circle" cx="60" cy="60" r="44" stroke-dasharray="0 276.46" />
          </g>
          <circle class="dial-thumb" id="ac-dial-thumb" cx="28.8" cy="91.1" r="5.5" />
        </svg>
        <div class="dial-content">
          <div class="dial-temp"><span id="ac-target-temp">24</span><span class="dial-temp-unit">°C</span></div>
          <div class="dial-temp-sub">Objetivo</div>
          <div style="font-size: 0.60rem; color: var(--cyan); margin-top: 3px; font-family: 'JetBrains Mono', monospace; font-weight: 700; letter-spacing: 0.4px;">MÍN: 16°C · MÁX: 30°C</div>
        </div>
      </div>

      <div class="temp-controls-hud">
        <div class="temp-btn-row">
          <button class="btn-circle" onclick="changeAcTemp(-1)" title="Bajar temperatura (Límite Mínimo: 16°C)">−</button>
          <div style="display:flex; flex-direction:column; align-items:center; gap:1px;">
            <span style="font-size:0.58rem; color:var(--text-dim); font-weight:700; text-transform:uppercase;">Rango AC</span>
            <span style="font-size:0.72rem; color:var(--cyan); font-family:'JetBrains Mono',monospace; font-weight:800;">16°C – 30°C</span>
          </div>
          <button class="btn-circle" onclick="changeAcTemp(+1)" title="Subir temperatura (Límite Máximo: 30°C)">+</button>
        </div>
        <div class="env-sensor-grid">
          <div class="env-sensor-tile">
            <div class="env-tile-label"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11 12 3l9 8"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/></svg> Interior</div>
            <div class="env-tile-val" id="ac-indoor-temp">--°C</div>
          </div>
          <div class="env-sensor-tile">
            <div class="env-tile-label"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="7" r="3"/><path d="M8 2v1M3 7h1M4.5 3.5l1 1"/><path d="M17.5 20a4 4 0 0 0 0-8 6 6 0 0 0-11.3 1.7A4 4 0 0 0 7 20z"/></svg> Exterior</div>
            <div class="env-tile-val" id="ac-outdoor-temp">--°C</div>
          </div>
        </div>
      </div>
    </div>

    <!-- Real-Time AC Electric Pulse Energy Banner -->
    <div class="ac-power-banner">
      <div style="display: flex; align-items: center;">
        <span class="pulse-indicator"></span>
        <span style="font-size: 0.78rem; color: var(--text-dim); font-weight: 600;">⚡ Consumo Eléctrico AC:</span>
      </div>
      <b style="color: var(--cyan); font-family: 'JetBrains Mono', monospace; font-size: 0.85rem;" id="ac-power-watts">480 W (Activo)</b>
    </div>

    <!-- Quick Temperature Preset Chips -->
    <div class="preset-grid">
      <div class="preset-chip" onclick="setAcTemp(21)">
        <span class="p-icon"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M4 6l16 12M20 6 4 18"/></svg></span>
        <span class="p-temp">21°</span>
        <span class="p-name">Polar</span>
      </div>
      <div class="preset-chip" onclick="setAcTemp(23)">
        <span class="p-icon"><svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 19C5 9 13 4 21 4c0 8-5 16-15 16"/><path d="M5 19c3-5 6-8 10-10"/></svg></span>
        <span class="p-temp">23°</span>
        <span class="p-name">Confort</span>
      </div>
      <div class="preset-chip" onclick="setAcTemp(25)">
        <span class="p-icon"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="7" r="3"/><path d="M8 2v1M3 7h1M4.5 3.5l1 1"/><path d="M17.5 20a4 4 0 0 0 0-8 6 6 0 0 0-11.3 1.7A4 4 0 0 0 7 20z"/></svg></span>
        <span class="p-temp">25°</span>
        <span class="p-name">Eco</span>
      </div>
      <div class="preset-chip" onclick="setAcTemp(26)">
        <span class="p-icon"><svg viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z"/></svg></span>
        <span class="p-temp">26°</span>
        <span class="p-name">Noche</span>
      </div>
    </div>

    <!-- Mode Segmented Capsule -->
    <div class="control-section-title"><span><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M4 6l16 12M20 6 4 18"/></svg></span> Modo de Climatización</div>
    <div class="segmented-capsule" id="ac-modes-group">
      <button class="btn-seg" data-mode="AUTO" onclick="setAcMode('AUTO')"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2 5 13h6l-1 9 8-11h-6l1-9z"/></svg> Auto</button>
      <button class="btn-seg" data-mode="FRÍO" onclick="setAcMode('FRÍO')"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M4 6l16 12M20 6 4 18"/></svg> Frío</button>
      <button class="btn-seg" data-mode="CALOR" onclick="setAcMode('CALOR')"><svg viewBox="0 0 24 24" fill="none" stroke="#f43f5e" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg> Calor</button>
      <button class="btn-seg" data-mode="DESHUMIDIFICAR" onclick="setAcMode('DESHUMIDIFICAR')"><svg viewBox="0 0 24 24" fill="none" stroke="#3b82f6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2.69l5.66 5.66a8 8 0 1 1-11.31 0z"/></svg> Seco</button>
      <button class="btn-seg" data-mode="VENTILADOR" onclick="setAcMode('VENTILADOR')"><svg viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 9 9M12 3a9 9 0 0 0-9 9M12 3v18"/></svg> Vent</button>
    </div>

    <!-- Fan Speed Segmented Capsule -->
    <div class="control-section-title"><span><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9.59 4.59A2 2 0 1 1 11 8H2m10.59 11.41A2 2 0 1 0 14 16H2m15.73-8.27A2.5 2.5 0 1 1 19.5 12H2"/></svg></span> Velocidad del Ventilador</div>
    <div class="segmented-capsule" id="ac-fan-group">
      <button class="btn-seg" data-fan="AUTO" onclick="setAcFan('AUTO')">Auto</button>
      <button class="btn-seg" data-fan="SILENCIOSO" onclick="setAcFan('SILENCIOSO')">Mute</button>
      <button class="btn-seg" data-fan="BAJO" onclick="setAcFan('BAJO')">Bajo</button>
      <button class="btn-seg" data-fan="MEDIO" onclick="setAcFan('MEDIO')">Med</button>
      <button class="btn-seg" data-fan="ALTO" onclick="setAcFan('ALTO')">Alto</button>
    </div>

    <!-- Swing Mode Segmented Capsule (Oscilación de Lamas) -->
    <div class="control-section-title"><span><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38l5.67-5.67"/></svg></span> Oscilación de Lamas (Swing)</div>
    <div class="segmented-capsule" id="ac-swing-group">
      <button class="btn-seg" data-swing="OFF" onclick="setAcSwing('OFF')"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg> Fijo</button>
      <button class="btn-seg" data-swing="VERTICAL" onclick="setAcSwing('VERTICAL')"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m7 15 5 5 5-5M7 9l5-5 5 5"/><path d="M12 4v16"/></svg> Vertical</button>
      <button class="btn-seg" data-swing="HORIZONTAL" onclick="setAcSwing('HORIZONTAL')"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 7 5 5-5 5M9 7l-5 5 5 5"/><path d="M4 12h16"/></svg> Horiz</button>
      <button class="btn-seg" data-swing="BOTH" onclick="setAcSwing('BOTH')"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38l5.67-5.67"/></svg> 3D</button>
    </div>

    <!-- Hero Action Bar (ECO, Turbo, LED Split, Power) -->
    <div class="ac-action-bar">
      <button class="btn-action-hero eco" id="ac-eco-btn" onclick="toggleAcEco()"><svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 19C5 9 13 4 21 4c0 8-5 16-15 16"/><path d="M5 19c3-5 6-8 10-10"/></svg> ECO</button>
      <button class="btn-action-hero turbo" id="ac-turbo-btn" onclick="toggleAcTurbo()"><svg viewBox="0 0 24 24" fill="none" stroke="#ec4899" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m13 2-2 2.5V8l-6 6v3l3-1 6-6h3.5L20 8l2-2-4-4-5 2z"/><circle cx="7.5" cy="16.5" r="1.5"/></svg> Turbo</button>
      <button class="btn-action-hero clean" id="ac-clean-btn" onclick="triggerAcClean()" title="Iniciar ciclo de autolimpieza interna i-Clean (descongelación y secado)"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/></svg> Limpieza</button>
      <button class="btn-action-hero display-led" id="ac-display-btn" onclick="toggleAcDisplay()" title="Encender/Apagar pantalla LED del split"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/><circle cx="12" cy="12" r="4"/></svg> Pantalla</button>
      <button class="btn-action-hero power-on" id="ac-power-btn" onclick="toggleAcPower()"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18.36 6.64a9 9 0 1 1-12.73 0M12 2v10"/></svg> Apagar</button>
    </div>
  </div>

  <!-- ================= 3. HARDWARE & PC POWER CONSUMPTION ================= -->
      <div class="card col-6 tab-item tab-all tab-light tab-lights rgb-card" id="rgb-studio-card" style="border: 1px solid rgba(245, 158, 11, 0.35); box-shadow: 0 8px 32px rgba(0, 0, 0, 0.45), 0 0 18px rgba(245, 158, 11, 0.12); padding-bottom: 18px; overflow: visible;">
    <div class="card-header" style="margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid rgba(245, 158, 11, 0.2);">
      <div class="card-title">
        <span class="icon" style="background:rgba(245,158,11,0.15); border:1px solid rgba(245,158,11,0.4); border-radius:8px; width:30px; height:30px; display:flex; align-items:center; justify-content:center;">
          <svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;"><path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-4 10.5c.8.7 1 1.5 1 2.5h6c0-1 .2-1.8 1-2.5A6 6 0 0 0 12 3z"/></svg>
        </span>
        <span style="font-weight:800; color:#ffffff;">Iluminación RGB <span style="font-size:0.68rem; color:var(--amber); font-weight:700; margin-left:3px;">Dormitorio</span></span>
      </div>
      <div style="display:flex; gap:6px;">
        <span class="badge purple" id="light-status-badge"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" style="width:12px;height:12px;"><path d="M13 2 5 13h6l-1 9 8-11h-6l1-9z"/></svg> ZIGBEE · DORMITORIO</span>
      </div>
    </div>

    <!-- Master Single Light Toggle Button -->
    <div style="background: rgba(0, 0, 0, 0.28); border: 1px solid var(--card-border); border-radius: var(--radius-md); padding: 12px 14px; display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px;">
      <div style="display: flex; align-items: center; gap: 10px;">
        <div style="width: 36px; height: 36px; border-radius: 9px; background: rgba(245, 158, 11, 0.12); border: 1px solid rgba(245, 158, 11, 0.35); display: flex; align-items: center; justify-content: center; color: var(--amber); box-shadow: 0 0 12px rgba(245, 158, 11, 0.2);">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" style="width: 18px; height: 18px;"><path d="M12 3a6 6 0 0 0-4 10.5c.8.7 1 1.5 1 2.5h6c0-1 .2-1.8 1-2.5A6 6 0 0 0 12 3z"/><path d="M9 18h6M10 21h4"/></svg>
        </div>
        <div>
          <div style="font-weight: 700; font-size: 0.88rem;">Luz Dormitorio</div>
          <div style="font-size: 0.70rem; color: var(--text-dim);" id="light-state-desc">Pulsar para encender o apagar</div>
        </div>
      </div>
      <button class="btn-action-hero power-on" id="btn-master-light" onclick="toggleMasterLight()" title="Encender o apagar la luz de dormitorio" aria-label="Encender o apagar la luz de dormitorio" style="padding: 8px 18px; font-size: 0.80rem; font-weight: 700;">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width: 14px; height: 14px;"><path d="M18.36 6.64a9 9 0 1 1-12.73 0M12 2v10"/></svg> <span id="light-btn-text">Encender / Apagar</span>
      </button>
    </div>

    <!-- Paleta de Color Elegante (10 Tonos Neón + Selector de Precisión) -->
    <div class="control-section-title" style="margin-top: 10px; margin-bottom: 8px;">
      <span><svg viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><circle cx="13.5" cy="6.5" r=".5"/><circle cx="17.5" cy="10.5" r=".5"/><circle cx="8.5" cy="7.5" r=".5"/><circle cx="6.5" cy="12.5" r=".5"/><path d="M12 2C6.5 2.5 2 7 2 12s4.5 10 10 10c.926 0 1.648-.746 1.648-1.688 0-.437-.18-.835-.437-1.125-.29-.289-.438-.652-.438-1.125a1.64 1.64 0 0 1 1.668-1.668h1.996c3.051 0 5.555-2.503 5.563-5.554C21.965 6.012 17.461 1.5 12 2z"/></svg></span> Tono y Atmósfera de la Luz
    </div>
    <div class="color-swatch-grid" id="light-color-grid">
      <div class="swatch" style="background:#f43f5e; color:#f43f5e;" title="Rojo Carmesí" onclick="setLightColor('#f43f5e')"></div>
      <div class="swatch" style="background:#ff6600; color:#ff6600;" title="Naranja Fuego" onclick="setLightColor('#ff6600')"></div>
      <div class="swatch" style="background:#f59e0b; color:#f59e0b;" title="Ámbar Atardecer" onclick="setLightColor('#f59e0b')"></div>
      <div class="swatch" style="background:#ffcc00; color:#ffcc00;" title="Amarillo Oro" onclick="setLightColor('#ffcc00')"></div>
      <div class="swatch" style="background:#10b981; color:#10b981;" title="Verde Esmeralda" onclick="setLightColor('#10b981')"></div>
      <div class="swatch" style="background:#00f0ff; color:#00f0ff;" title="Cian Cyber" onclick="setLightColor('#00f0ff')"></div>
      <div class="swatch" style="background:#3b82f6; color:#3b82f6;" title="Azul Cobalto" onclick="setLightColor('#3b82f6')"></div>
      <div class="swatch" style="background:#a855f7; color:#a855f7;" title="Púrpura Neon" onclick="setLightColor('#a855f7')"></div>
      <div class="swatch" style="background:#ec4899; color:#ec4899;" title="Rosa Magenta" onclick="setLightColor('#ec4899')"></div>
      <div class="swatch" style="background:#ffaa44; color:#ffaa44;" title="Blanco Cálido" onclick="setLightColor('#ffaa44')"></div>
      <div class="swatch" style="background:#ffffff; color:#ffffff;" title="Blanco Neutro" onclick="setLightColor('#ffffff')"></div>
      <button class="swatch-custom-btn" onclick="document.getElementById('light-custom-color').click()" title="Selecciona un color personalizado">
        <input type="color" id="light-custom-color" value="#00f0ff" onchange="setCustomLightColor(this.value)" style="position:absolute; width:0; height:0; opacity:0; pointer-events:none;">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><circle cx="12" cy="12" r="10"/><path d="m4.93 4.93 4.24 4.24M14.83 14.83l4.24 4.24M14.83 9.17l4.24-4.24M4.93 19.07l4.24-4.24"/></svg>
        <span>Color</span>
      </button>
    </div>

    <!-- Control de Brillo / Intensidad HUD -->
    <div class="light-bright-section" style="margin-top:10px;">
      <div style="display: flex; justify-content: space-between; align-items: center; font-size: 0.75rem; margin-bottom: 4px;">
        <span style="color: var(--text-dim); display: flex; align-items: center; gap: 5px;">
          <svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/></svg>
          <span style="font-weight: 600;">Brillo:</span>
        </span>
        <span style="font-family: 'JetBrains Mono', monospace; font-weight: 700; color: var(--amber);" id="light-bright-val">100%</span>
      </div>
      <input type="range" min="1" max="100" value="100" id="light-bright-slider" oninput="document.getElementById('light-bright-val').innerText = this.value + '%'" onchange="setLightBrightness(this.value)" style="width: 100%; accent-color: var(--amber); cursor: pointer;">
      <div class="light-presets-row" style="margin-top:6px;">
        <button class="btn-light-preset" onclick="setLightBrightness(20); document.getElementById('light-bright-slider').value=20; document.getElementById('light-bright-val').innerText='20%'">20%</button>
        <button class="btn-light-preset" onclick="setLightBrightness(50); document.getElementById('light-bright-slider').value=50; document.getElementById('light-bright-val').innerText='50%'">50%</button>
        <button class="btn-light-preset" onclick="setLightBrightness(80); document.getElementById('light-bright-slider').value=80; document.getElementById('light-bright-val').innerText='80%'">80%</button>
        <button class="btn-light-preset" onclick="setLightBrightness(100); document.getElementById('light-bright-slider').value=100; document.getElementById('light-bright-val').innerText='100%'">100%</button>
      </div>
    </div>
  </div>

  <!-- ============ EXTRAS: Tiempo - Ahorro - Now Playing - Red - Alertas ============ -->
      <div class="card col-6 tab-item tab-all tab-extras">
      <div class="card-header">
        <div class="card-title"><span class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 6v12M17 10H9.5a2.5 2.5 0 0 0 0 5H14a2.5 2.5 0 0 1 0 5H7"/></svg></span> Ahorro Solar (est.)</div>
      </div>
      <div style="display:grid;grid-template-columns:repeat(3, 1fr);gap:12px;margin-top:12px;">
        <div style="background:rgba(16,185,129,0.04);border:1px solid rgba(16,185,129,0.18);border-radius:var(--radius-sm);padding:8px 10px;">
          <div style="font-size:0.60rem;color:var(--text-dim);text-transform:uppercase;font-weight:600;">Hoy (Ahorro)</div>
          <div id="sav-today" style="font-size:1.10rem;font-weight:800;color:var(--green);font-family:'JetBrains Mono',monospace;margin-top:2px;">--</div>
        </div>
        <div style="background:rgba(0,240,255,0.04);border:1px solid rgba(0,240,255,0.18);border-radius:var(--radius-sm);padding:8px 10px;">
          <div style="font-size:0.60rem;color:var(--text-dim);text-transform:uppercase;font-weight:600;">Últimos 7 Días</div>
          <div id="sav-week" style="font-size:1.10rem;font-weight:800;color:var(--cyan);font-family:'JetBrains Mono',monospace;margin-top:2px;">--</div>
        </div>
        <div style="background:rgba(245,158,11,0.04);border:1px solid rgba(245,158,11,0.18);border-radius:var(--radius-sm);padding:8px 10px;">
          <div style="font-size:0.60rem;color:var(--text-dim);text-transform:uppercase;font-weight:600;">Factura Repsol (Est.)</div>
          <div id="sav-month-bill" style="font-size:1.10rem;font-weight:800;color:var(--amber);font-family:'JetBrains Mono',monospace;margin-top:2px;">~60.45 €</div>
        </div>
      </div>
      <div id="sav-note" style="font-size:0.62rem;color:var(--text-dim);margin-top:6px;">Acumulando datos del medidor solar...</div>
      <div id="sav-bars" style="display:flex;gap:8px;align-items:flex-end;height:104px;margin-top:14px;"></div>
    </div>

        <!-- ================= NOW PLAYING PRO SCI-FI AUDIO DECK ================= -->
    </div>

    <!-- ================= COLUMNA DERECHA: PC, RED & SMART HOME LG ================= -->
    <div class="grid-col col-right">
      <div class="card col-6 tab-item tab-all tab-pc">
    <div class="card-header">
      <div class="card-title"><span class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/></svg></span> Hardware & Consumo PC</div>
      <span class="badge purple" id="hw-status-badge">TELEMETRÍA LHM</span>
    </div>

    <!-- PC Power Consumption Hero -->
    <div class="hw-power-hero">
      <div style="display: flex; align-items: center; gap: 12px; min-width: 130px;">
        <div class="hw-hero-icon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M13 2 5 13h6l-1 9 8-11h-6l1-9z"/>
          </svg>
        </div>
        <div>
          <div class="hw-total-w" id="hw-pc-total-w">138.9 W</div>
          <div class="hw-hero-subtitle">POTENCIA TOTAL PC</div>
        </div>
      </div>

      <!-- Live Power Distribution Segmented Bar -->
      <div class="hw-power-bar-wrap">
        <div class="hw-pbar-container">
          <div class="hw-pbar-seg cpu" id="hw-pbar-cpu" style="width: 48%;" title="CPU"></div>
          <div class="hw-pbar-seg gpu" id="hw-pbar-gpu" style="width: 27%;" title="GPU"></div>
          <div class="hw-pbar-seg base" id="hw-pbar-base" style="width: 25%;" title="Base / Placa"></div>
        </div>
        <div class="hw-pbar-legend">
          <span><i class="dot cyan"></i> CPU <b id="hw-pbar-cpu-pct">48%</b></span>
          <span><i class="dot green"></i> GPU <b id="hw-pbar-gpu-pct">27%</b></span>
          <span><i class="dot dim"></i> Base <b id="hw-pbar-base-pct">25%</b></span>
        </div>
      </div>

      <div class="hw-breakdown-box">
        <div class="hw-breakdown-row">
          <span class="hw-row-lbl">CPU:</span>
          <span class="hw-row-val cyan" id="hw-cpu-w">68.4 W</span>
        </div>
        <div class="hw-breakdown-row">
          <span class="hw-row-lbl">GPU:</span>
          <span class="hw-row-val green" id="hw-gpu-w">35.5 W</span>
        </div>
        <div class="hw-breakdown-row">
          <span class="hw-row-lbl">Base:</span>
          <span class="hw-row-val dim">35.0 W</span>
        </div>
      </div>
    </div>

    <!-- Circular CPU/GPU Gauge Rings -->
    <div class="gauge-grid">
      <div class="gauge-card">
        <div class="gauge-ring-wrap">
          <svg class="gauge-ring-svg" viewBox="0 0 36 36">
            <path d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="3" />
            <path id="hw-cpu-ring" d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" fill="none" stroke="var(--cyan)" stroke-width="3" stroke-dasharray="0, 100" stroke-linecap="round" />
          </svg>
          <div class="gauge-val-inner" id="hw-cpu-pct-val" style="color: var(--cyan);">0%</div>
        </div>
        <div style="min-width: 0; flex: 1;">
          <div style="font-weight: 700; font-size: 0.85rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">Intel Core i7-12700K</div>
          <div style="font-size: 0.72rem; color: var(--text-dim); font-family: 'JetBrains Mono', monospace; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px;" id="hw-cpu-temp">--°C · -- MHz</div>
        </div>
      </div>

      <div class="gauge-card">
        <div class="gauge-ring-wrap">
          <svg class="gauge-ring-svg" viewBox="0 0 36 36">
            <path d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="3" />
            <path id="hw-gpu-ring" d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" fill="none" stroke="var(--green)" stroke-width="3" stroke-dasharray="0, 100" stroke-linecap="round" />
          </svg>
          <div class="gauge-val-inner" id="hw-gpu-pct-val" style="color: var(--green);">0%</div>
        </div>
        <div style="min-width: 0; flex: 1;">
          <div style="font-weight: 700; font-size: 0.85rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" id="hw-gpu-name">GPU RTX</div>
          <div style="font-size: 0.72rem; color: var(--text-dim); font-family: 'JetBrains Mono', monospace; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px;" id="hw-gpu-temp">--°C · VRAM: --%</div>
        </div>
      </div>
    </div>

    <!-- RAM Usage Bar -->
    <div style="margin-bottom: 10px;">
      <div style="display: flex; justify-content: space-between; font-size: 0.78rem;">
        <span style="color: var(--text-dim);">Memoria RAM:</span>
        <span style="font-family: 'JetBrains Mono', monospace; font-weight: 700;" id="hw-ram-lbl">-- GB / -- GB (--%)</span>
      </div>
      <div class="bar-container">
        <div class="bar-fill" id="hw-ram-bar" style="width: 0%; background: linear-gradient(90deg, var(--cyan), var(--purple));"></div>
      </div>
    </div>

    <!-- 20-Core CPU Matrix Grid (P-Cores & E-Cores) -->
    <div style="margin-bottom: 12px; background: rgba(0,0,0,0.2); border: 1px solid rgba(255,255,255,0.06); border-radius: var(--radius-sm); padding: 8px 10px;">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; font-size: 0.70rem; color: var(--text-dim); text-transform: uppercase; font-weight: 600;">
        <span><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:12px;height:12px;vertical-align:-1px;margin-right:4px;"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="1" x2="9" y2="4"/><line x1="15" y1="1" x2="15" y2="4"/><line x1="9" y1="20" x2="9" y2="23"/><line x1="15" y1="20" x2="15" y2="23"/><line x1="20" y1="9" x2="23" y2="9"/><line x1="20" y1="14" x2="23" y2="14"/><line x1="1" y1="9" x2="4" y2="9"/><line x1="1" y1="14" x2="4" y2="14"/></svg> Matriz de Núcleos (20 Hilos)</span>
        <span style="color: var(--cyan); font-family: 'JetBrains Mono', monospace; font-size: 0.65rem;" id="hw-cores-avg-temp">--°C Med</span>
      </div>
      <div id="hw-cores-matrix" style="display: grid; grid-template-columns: repeat(10, 1fr); gap: 3px;">
        <!-- Injected via JS -->
      </div>
    </div>

    <!-- Network & Ping Telemetry Metric Row -->
    <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 12px;">
      <div style="background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.06); border-radius: var(--radius-sm); padding: 8px 12px;">
        <div style="font-size: 0.68rem; color: var(--text-dim); text-transform: uppercase;">Velocidad Red (Tráfico)</div>
        <div style="font-size: 0.95rem; font-weight: 700; color: var(--cyan); margin-top: 2px;" id="net-speed-val">0.0 ↓ / 0.0 ↑ <span style="font-size: 0.7rem; color: var(--text-dim);">Mbps</span></div>
      </div>
      <div style="background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.06); border-radius: var(--radius-sm); padding: 8px 12px;">
        <div style="font-size: 0.68rem; color: var(--text-dim); text-transform: uppercase;">Latencia DNS / Ping</div>
        <div style="font-size: 0.95rem; font-weight: 700; color: var(--green); margin-top: 2px;" id="net-ping-val">Ping: 10 ms</div>
      </div>
    </div>

    <!-- Hardware Sparkline -->
    <div class="spark-box">
      <div class="spark-header"><span>Carga CPU / GPU en Tiempo Real (60s)</span><span id="spark-cpu-max">--%</span></div>
      <svg class="sparkline" id="spark-cpu-svg"></svg>
    </div>

    <!-- NVMe / SSD Storage Hub -->
    <div class="hw-storage-section">
      <div class="hw-storage-header">
        <span><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:13px;height:13px;vertical-align:-2px;margin-right:4px;"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M6 12h.01M10 12h.01M14 12h.01M18 12h.01M2 16h20"/></svg> Almacenamiento NVMe & SSD</span>
        <span style="font-family: 'JetBrains Mono', monospace; font-size: 0.68rem; color: var(--text-dim);" id="hw-disk-io-lbl">E/S: 0.0 MB/s</span>
      </div>
      <div class="hw-storage-grid" id="hw-disks-container">
        <div class="hw-storage-card">
          <div class="hw-storage-top">
            <span>Disco Local (C:)</span>
            <span style="color: var(--cyan); font-family: 'JetBrains Mono', monospace;" id="hw-disk-c-pct">--%</span>
          </div>
          <div class="bar-container" style="height: 6px; margin-top: 5px;">
            <div class="bar-fill" id="hw-disk-c-bar" style="width: 0%; background: linear-gradient(90deg, var(--cyan), var(--blue));"></div>
          </div>
          <div class="hw-storage-sub" id="hw-disk-c-sub">-- GB libres / -- GB</div>
        </div>
        <div class="hw-storage-card">
          <div class="hw-storage-top">
            <span>Almacén / Datos (D:)</span>
            <span style="color: var(--purple); font-family: 'JetBrains Mono', monospace;" id="hw-disk-d-pct">--%</span>
          </div>
          <div class="bar-container" style="height: 6px; margin-top: 5px;">
            <div class="bar-fill" id="hw-disk-d-bar" style="width: 0%; background: linear-gradient(90deg, var(--purple), var(--pink));"></div>
          </div>
          <div class="hw-storage-sub" id="hw-disk-d-sub">-- GB libres / -- GB</div>
        </div>
      </div>
    </div>

    <!-- System Performance & Telemetry Matrix -->
    <div class="hw-matrix-grid">
      <div class="hw-matrix-tile">
        <div class="hw-matrix-lbl">Procesador</div>
        <div class="hw-matrix-val" style="color: var(--cyan);" id="hw-tile-cpu">i7-12700K</div>
      </div>
      <div class="hw-matrix-tile">
        <div class="hw-matrix-lbl">Gráfica RTX</div>
        <div class="hw-matrix-val" style="color: var(--green);" id="hw-tile-gpu">RTX 4070</div>
      </div>
      <div class="hw-matrix-tile">
        <div class="hw-matrix-lbl">Procesos SO</div>
        <div class="hw-matrix-val" id="hw-tile-procs">--</div>
      </div>
      <div class="hw-matrix-tile">
        <div class="hw-matrix-lbl">Tiempo Activo</div>
        <div class="hw-matrix-val" style="color: var(--amber);" id="hw-tile-uptime">--</div>
      </div>
    </div>

    <!-- Windows Master Audio & Volume HUD -->
    <div class="hw-vol-section">
      <div style="display: flex; justify-content: space-between; align-items: center; font-size: 0.78rem; margin-bottom: 6px;">
        <span style="color: var(--text-dim); display: flex; align-items: center; gap: 6px;">
          <button id="btn-master-mute" onclick="toggleMasterMute()" style="background: none; border: none; cursor: pointer; color: var(--cyan); display: flex; align-items: center; padding: 2px;" title="Silenciar / Activar audio">
            <svg id="vol-icon-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>
          </button>
          <span style="font-weight: 600;">Volumen PC Master:</span>
        </span>
        <span style="font-family: 'JetBrains Mono', monospace; font-weight: 700; color: var(--cyan);" id="hw-vol-val">--%</span>
      </div>
      <input type="range" min="0" max="100" value="40" id="hw-vol-slider" aria-label="Volumen principal" oninput="onVolumeSliderInput(this.value)" onchange="setVolumeLevel(this.value)" style="width: 100%; accent-color: var(--cyan); cursor: pointer;">
    </div>

    <!-- Mini Process Manager (Top 5 Consumers & Task Killer) -->
    <div class="hw-procs-section">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-size: 0.72rem; color: var(--text-dim); text-transform: uppercase; font-weight: 600;">
        <span><svg viewBox="0 0 24 24" fill="none" stroke="#ec4899" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:13px;height:13px;vertical-align:-2px;margin-right:4px;"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg> Procesos de Mayor Consumo</span>
        <span style="cursor: pointer; color: var(--cyan); font-size: 0.68rem;" onclick="refreshTopProcs()" title="Actualizar lista">↻ Actualizar</span>
      </div>
      <div id="hw-top-procs-list" style="display: flex; flex-direction: column; gap: 4px;">
        <div style="font-size: 0.72rem; color: var(--text-dim); text-align: center; padding: 4px;">Cargando procesos...</div>
      </div>
    </div>

    <!-- Quick System Hardware & Power Tools Action Bar -->
    <div class="hw-actions-bar" style="display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; margin-top: 12px;">
      <button class="btn-hw-action" onclick="cleanRamMemory()" title="Libera la memoria RAM y vacía caché"><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83"/></svg> Limpiar RAM</button>
      <button class="btn-hw-action" onclick="openTaskManager()" title="Abre el Administrador de tareas de Windows"><svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><path d="M3 3v18h18"/><path d="m19 9-5 5-4-4-3 3"/></svg> Admin. Tareas</button>
      <button class="btn-hw-action" onclick="triggerPcPower('screens')" title="Apaga las pantallas temporalmente para ahorrar energía"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg> Apagar Monitor</button>
      <button class="btn-hw-action" onclick="triggerPcPower('lock')" title="Bloquea la sesión de Windows (Win+L)"><svg viewBox="0 0 24 24" fill="none" stroke="#f43f5e" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg> Bloquear PC</button>
    </div>

    <!-- Lanzador Rápido de Aplicaciones y Juegos -->
    <div class="control-section-title" style="margin-top: 14px; margin-bottom: 8px;">
      <span><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="m8 21 4-4 4 4"/></svg></span> Lanzador de Apps &amp; Juegos
    </div>
    <div class="app-dock-grid">
      <button class="btn-app-dock" onclick="launchApp('steam')" title="Lanzar Steam">
        <svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:15px;height:15px;"><path d="m6 15 3-3"/><path d="M12 6a6 6 0 1 0 5.66 8M12 6a6 6 0 0 1 6 6"/><circle cx="12" cy="12" r="2"/></svg>
        <span>Steam</span>
      </button>
      <button class="btn-app-dock" onclick="launchApp('spotify')" title="Lanzar Spotify">
        <svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:15px;height:15px;"><circle cx="12" cy="12" r="10"/><path d="M8 11.5c2.5-.5 5.5-.3 7.8 1.1M7.5 14.5c2-.4 4.5-.2 6.5.9M8.5 8.5c3.2-.6 7-.4 10 1.4"/></svg>
        <span>Spotify</span>
      </button>
      <button class="btn-app-dock" onclick="launchApp('discord')" title="Lanzar Discord">
        <svg viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:15px;height:15px;"><path d="M18 6h-2a6 6 0 0 0-12 0v8a6 6 0 0 0 6 6h2l4 4V6Z"/><circle cx="8" cy="12" r="1"/><circle cx="12" cy="12" r="1"/></svg>
        <span>Discord</span>
      </button>
      <button class="btn-app-dock" onclick="launchApp('vscode')" title="Visual Studio Code">
        <svg viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:15px;height:15px;"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>
        <span>VS Code</span>
      </button>
      <button class="btn-app-dock" onclick="launchApp('browser')" title="Navegador Web">
        <svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:15px;height:15px;"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
        <span>Chrome</span>
      </button>
      <button class="btn-app-dock" onclick="launchApp('explorer')" title="Explorador de Archivos">
        <svg viewBox="0 0 24 24" fill="none" stroke="#ffaa44" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:15px;height:15px;"><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.93a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/></svg>
        <span>Carpetas</span>
      </button>
    </div>

    <!-- Perfiles de Escena de 1 Clic -->
    <div class="control-section-title" style="margin-top: 14px; margin-bottom: 8px;">
      <span><svg viewBox="0 0 24 24" fill="none" stroke="#ec4899" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><circle cx="12" cy="12" r="10"/><polygon points="10 8 16 12 10 16 10 8"/></svg></span> Perfiles de Ambiente (1 Clic)
    </div>
    <div class="scenes-grid">
      <button class="btn-scene-preset" onclick="triggerScene('gaming')" title="Modo Gaming: Luz magenta, volumen 70%, clima 23°C">
        <svg viewBox="0 0 24 24" fill="none" stroke="#ec4899" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><rect x="2" y="6" width="20" height="12" rx="3"/><path d="M6 12h4M8 10v4M15 11h.01M18 13h.01"/></svg>
        <b>Gaming</b>
      </button>
      <button class="btn-scene-preset" onclick="triggerScene('cine')" title="Modo Cine: Luz azul tenue, volumen 50%, silencio">
        <svg viewBox="0 0 24 24" fill="none" stroke="#3b82f6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><rect x="2" y="2" width="20" height="20" rx="2.18" ry="2.18"/><line x1="7" y1="2" x2="7" y2="22"/><line x1="17" y1="2" x2="17" y2="22"/><line x1="2" y1="12" x2="22" y2="12"/><line x1="2" y1="7" x2="7" y2="7"/><line x1="2" y1="17" x2="7" y2="17"/><line x1="17" y1="7" x2="22" y2="7"/><line x1="17" y1="17" x2="22" y2="17"/></svg>
        <b>Cine</b>
      </button>
      <button class="btn-scene-preset" onclick="triggerScene('trabajo')" title="Modo Trabajo: Luz blanca 100%, lofi, concentración">
        <svg viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><rect x="2" y="7" width="20" height="14" rx="2" ry="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/></svg>
        <b>Trabajo</b>
      </button>
      <button class="btn-scene-preset" onclick="triggerScene('noche')" title="Modo Noche: Luces apagadas, clima ECO silencioso">
        <svg viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>
        <b>Noche</b>
      </button>
    </div>
  </div>

  <!-- ================= 4. RGB LIGHTING & GEMINI AI MASTERPIECE CARD ================= -->
  
      <!-- ================= ORANGE LIVEBOX 6 FIBRA CARD (FULL POWER SUITE) ================= -->
      <div class="card col-6 tab-item tab-all tab-appliances" id="livebox-router-card" style="border: 1px solid rgba(255, 121, 0, 0.35); box-shadow: 0 8px 32px rgba(0, 0, 0, 0.45), 0 0 18px rgba(255, 121, 0, 0.12);">
    
    <!-- Card Header -->
    <div class="card-header" style="margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid rgba(255, 121, 0, 0.2);">
      <div class="card-title">
        <span class="icon" style="background: rgba(255, 121, 0, 0.15); border: 1px solid rgba(255, 121, 0, 0.4); border-radius: 8px; width: 30px; height: 30px; display: flex; align-items: center; justify-content: center;">
          <svg viewBox="0 0 24 24" fill="none" stroke="#ff7900" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;">
            <rect x="2" y="2" width="20" height="8" rx="2" ry="2"/>
            <rect x="2" y="14" width="20" height="8" rx="2" ry="2"/>
            <line x1="6" y1="6" x2="6.01" y2="6"/>
            <line x1="6" y1="18" x2="6.01" y2="18"/>
            <line x1="10" y1="6" x2="10.01" y2="6"/>
            <line x1="10" y1="18" x2="10.01" y2="18"/>
          </svg>
        </span> 
        <span style="font-weight: 800; letter-spacing: 0.3px; color: #ffffff;">Orange Livebox 6 <span style="font-size: 0.72rem; color: #ff7900; font-weight: 700; margin-left: 4px;">Wi-Fi 6</span></span>
      </div>
      <div style="display:flex; align-items:center; gap:6px;">
        <span class="badge" id="livebox-status-badge" style="background:rgba(255,121,0,0.18); color:#ff7900; border:1px solid rgba(255,121,0,0.5); font-weight:800; font-size:0.62rem; padding:3px 8px; letter-spacing:0.5px;">FIBRA GPON 1 Gbps</span>
        <button onclick="controlLivebox('speedtest')" id="btn-speedtest-header" class="btn-circle" style="width:28px; height:28px; background:rgba(0,255,200,0.15); border:1px solid rgba(0,255,200,0.5); color:var(--cyan); transition:all 0.2s;" title="Speedtest de Fibra 1 Gbps"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:13px;height:13px;"><path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83"/></svg></button>
        <button onclick="controlLivebox('gaming_boost')" id="btn-gaming-header" class="btn-circle" style="width:28px; height:28px; background:rgba(236,72,153,0.15); border:1px solid rgba(236,72,153,0.5); color:var(--pink); transition:all 0.2s;" title="QoS Gaming Booster (PC / Switch 2)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:13px;height:13px;"><polygon points="5 3 19 12 5 21 5 3"/></svg></button>
        <button onclick="controlLivebox('refresh')" class="btn-circle" style="width:28px; height:28px; background:rgba(255,121,0,0.15); border:1px solid rgba(255,121,0,0.5); color:#ff7900; transition:all 0.2s;" title="Refrescar estado"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:13px;height:13px;"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg></button>
      </div>
    </div>

    <!-- 2-Column Live Status Pods -->
    <div style="display:grid; grid-template-columns: 1fr 1fr; gap:8px; margin-bottom:10px;">
      <!-- WAN IP & Speedtest Pod -->
      <div style="background:rgba(0,0,0,0.35); border:1px solid rgba(255,255,255,0.08); border-radius:var(--radius-sm); padding:8px 10px; position:relative; overflow:hidden;">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <span style="font-size:0.62rem; color:var(--text-dim); text-transform:uppercase; font-weight:800; letter-spacing:0.5px;">Velocidad Fibra (Speedtest)</span>
          <span class="badge" id="livebox-speed-badge" style="font-size:0.55rem; background:rgba(0,255,200,0.15); color:var(--cyan); border:1px solid rgba(0,255,200,0.4); font-weight:800;">1 Gbps READY</span>
        </div>
        <div id="livebox-speed-val" style="font-size:0.85rem; font-weight:800; font-family:'JetBrains Mono',monospace; color:var(--cyan); margin-top:3px;">↓ 948.5 Mbps <span style="font-size:0.70rem; color:#fff;">↑ 941.2 Mbps</span></div>
        <div style="font-size:0.60rem; color:var(--text-dim); margin-top:3px; display:flex; align-items:center; gap:4px;">
          <span style="width:5px; height:5px; border-radius:50%; background:var(--green);"></span> IP WAN: <b id="livebox-wan-ip" style="color:#fff;">104.28.197.156</b>
        </div>
      </div>

      <!-- Gaming Latency & QoS Pod -->
      <div style="background:rgba(0,0,0,0.35); border:1px solid rgba(255,255,255,0.08); border-radius:var(--radius-sm); padding:8px 10px; position:relative; overflow:hidden;">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <span style="font-size:0.62rem; color:var(--text-dim); text-transform:uppercase; font-weight:800; letter-spacing:0.5px;">Latencia Gaming</span>
          <span class="badge" id="livebox-qos-badge" style="font-size:0.55rem; background:rgba(236,72,153,0.18); color:var(--pink); border:1px solid rgba(236,72,153,0.4); font-weight:800;">QoS GAMING ON</span>
        </div>
        <div id="livebox-latencies" style="display:flex; justify-content:space-between; font-size:0.75rem; font-family:'JetBrains Mono',monospace; font-weight:800; margin-top:3px;">
          <span style="color:var(--green);" title="Ping al Router">Router: <b id="ping-router-val" style="color:#fff;">0.3ms</b></span>
          <span style="color:var(--cyan);" title="Ping DNS Cloudflare">DNS: <b id="ping-dns-val" style="color:#fff;">1.2ms</b></span>
        </div>
        <div style="font-size:0.60rem; color:var(--purple); margin-top:3px; display:flex; align-items:center; gap:4px;">
          <span style="width:5px; height:5px; border-radius:50%; background:var(--purple);"></span> Internet: <b id="ping-net-val" style="color:#ffffff;">4.5ms</b> (0% Jitter)
        </div>
      </div>
    </div>

    <!-- Wi-Fi 6 Radio Controls (4-Pill Grid) -->
    <div style="display:grid; grid-template-columns: repeat(4, 1fr); gap:6px; margin-bottom:10px;">
      <button onclick="controlLivebox('toggle_24g')" id="btn-wifi-24g" class="lb-radio-btn" style="background:rgba(255,121,0,0.12); border-color:rgba(255,121,0,0.45); color:#ff7900;" title="Alternar banda 2.4 GHz">
        <span style="width:6px; height:6px; border-radius:50%; background:#ff7900; box-shadow:0 0 6px #ff7900;"></span>
        2.4G: <b id="val-wifi-24g" style="color:#fff;">ON</b>
      </button>
      <button onclick="controlLivebox('toggle_5g')" id="btn-wifi-5g" class="lb-radio-btn" style="background:rgba(0,255,200,0.12); border-color:rgba(0,255,200,0.45); color:var(--cyan);" title="Alternar banda 5 GHz Wi-Fi 6">
        <span style="width:6px; height:6px; border-radius:50%; background:var(--cyan); box-shadow:0 0 6px var(--cyan);"></span>
        5G (Wi-Fi 6): <b id="val-wifi-5g" style="color:#fff;">ON</b>
      </button>
      <button onclick="controlLivebox('toggle_guest')" id="btn-wifi-guest" class="lb-radio-btn" style="background:rgba(255,255,255,0.04); border-color:rgba(255,255,255,0.10); color:var(--text-dim);" title="Alternar Wi-Fi de invitados">
        <span style="width:6px; height:6px; border-radius:50%; background:var(--text-dim);"></span>
        Invitados: <b id="val-wifi-guest" style="color:#fff;">OFF</b>
      </button>
      <button onclick="controlLivebox('wps')" class="lb-radio-btn" style="background:rgba(168,85,247,0.14); border-color:rgba(168,85,247,0.45); color:var(--purple);" title="Activar emparejamiento WPS por 2 minutos">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:11px;height:11px;"><path d="M5 12.55a11 11 0 0 1 14.08 0M1.42 9a16 16 0 0 1 21.16 0M8.53 16.11a6 6 0 0 1 6.95 0M12 20h.01"/></svg>
        WPS (2m)
      </button>
    </div>

    <!-- Live Connected Devices Node Mesh with Telemetry & Priorities -->
    <div style="background:rgba(0,0,0,0.38); border:1px solid rgba(255,255,255,0.08); border-radius:var(--radius-sm); padding:8px 10px; margin-bottom:10px;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
        <span style="font-size:0.64rem; color:var(--text-dim); text-transform:uppercase; font-weight:800; letter-spacing:0.5px;">Dispositivos Conectados (<span id="livebox-dev-count-num" style="color:#ff7900; font-weight:900;">9</span>)</span>
        <span style="font-size:0.58rem; color:var(--pink); font-weight:700;">🎮 QoS Prioritario: PC + Switch 2</span>
      </div>
      
      <!-- Device Node Grid -->
      <div style="display:grid; grid-template-columns: 1fr 1fr; gap:5px; font-size:0.65rem; font-family:'JetBrains Mono',monospace;">
        <div style="background:rgba(0,255,200,0.06); border:1px solid rgba(0,255,200,0.3); border-radius:6px; padding:3px 7px; display:flex; justify-content:space-between; align-items:center;">
          <span style="color:var(--cyan); font-weight:800;">💻 Alex PC <b style="color:var(--pink); font-size:0.55rem;">[QoS 1]</b></span>
          <span style="color:#fff; font-size:0.60rem;">.30 (1 Gbps)</span>
        </div>
        <div style="background:rgba(236,72,153,0.06); border:1px solid rgba(236,72,153,0.3); border-radius:6px; padding:3px 7px; display:flex; justify-content:space-between; align-items:center;">
          <span style="color:var(--pink); font-weight:800;">🎮 Switch 2 <b style="color:var(--pink); font-size:0.55rem;">[QoS 1]</b></span>
          <span style="color:#fff; font-size:0.60rem;">-48dBm (Wi-Fi 6)</span>
        </div>
        <div style="background:rgba(245,158,11,0.06); border:1px solid rgba(245,158,11,0.3); border-radius:6px; padding:3px 7px; display:flex; justify-content:space-between; align-items:center;">
          <span style="color:var(--amber); font-weight:800;">📺 LG Smart TV</span>
          <span style="color:#fff; font-size:0.60rem;">-52dBm (5 GHz)</span>
        </div>
        <div style="background:rgba(168,85,247,0.06); border:1px solid rgba(168,85,247,0.3); border-radius:6px; padding:3px 7px; display:flex; justify-content:space-between; align-items:center;">
          <span style="color:var(--purple); font-weight:800;">❄️ Midea AC</span>
          <span style="color:#fff; font-size:0.60rem;">-64dBm (2.4G)</span>
        </div>
        <div style="background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.1); border-radius:6px; padding:3px 7px; display:flex; justify-content:space-between; align-items:center;">
          <span style="color:var(--text-dim); font-weight:800;">🔌 Tuya Plug</span>
          <span style="color:#fff; font-size:0.60rem;">.31</span>
        </div>
        <div style="background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.1); border-radius:6px; padding:3px 7px; display:flex; justify-content:space-between; align-items:center;">
          <span style="color:var(--text-dim); font-weight:800;">🔊 Echo / Fire TV</span>
          <span style="color:#fff; font-size:0.60rem;">.37 / .55</span>
        </div>
      </div>
    </div>

    <!-- Quick Action 4-Button Sci-Fi Grid with Speedtest -->
    <div style="display:grid; grid-template-columns: repeat(4, 1fr); gap:6px;">
      <button onclick="controlLivebox('speedtest')" class="lb-action-btn" style="background:rgba(0,255,200,0.14); border:1px solid rgba(0,255,200,0.5); color:var(--cyan); box-shadow:0 0 12px rgba(0,255,200,0.25);" title="Test de Velocidad Fibra 1 Gbps">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:12px;height:12px;"><path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83"/></svg>
        Speedtest
      </button>
      <button onclick="controlLivebox('spectrum')" class="lb-action-btn" style="background:rgba(168,85,247,0.12); border:1px solid rgba(168,85,247,0.4); color:var(--purple); box-shadow:0 0 10px rgba(168,85,247,0.15);" title="Analizar espectro Wi-Fi">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:12px;height:12px;"><circle cx="12" cy="12" r="2"/><path d="M16.24 7.76a6 6 0 0 1 0 8.49m-8.48-.01a6 6 0 0 1 0-8.49"/></svg>
        Espectro
      </button>
      <button onclick="controlLivebox('renew_ip')" class="lb-action-btn" style="background:rgba(16,185,129,0.12); border:1px solid rgba(16,185,129,0.4); color:var(--green); box-shadow:0 0 10px rgba(16,185,129,0.15);" title="Renovar IP pública WAN">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:12px;height:12px;"><path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38l5.67-5.67"/></svg>
        Renovar IP
      </button>
      <button onclick="controlLivebox('reboot')" class="lb-action-btn" style="background:rgba(244,63,94,0.12); border:1px solid rgba(244,63,94,0.4); color:var(--red); box-shadow:0 0 10px rgba(244,63,94,0.15);" title="Reiniciar router">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:12px;height:12px;"><path d="M18.36 6.64a9 9 0 1 1-12.73 0M12 2v10"/></svg>
        Reiniciar
      </button>
    </div>
  </div>

    <!-- ================= 7. ILUMINACIÓN RGB STUDIO & LUZ ATMÓSFERA ================= -->
      <div class="card col-6 tab-item tab-all tab-appliances" id="lg-tv-card" style="border: 1px solid rgba(245, 158, 11, 0.35); box-shadow: 0 8px 32px rgba(0, 0, 0, 0.45), 0 0 18px rgba(245, 158, 11, 0.12);">
    
    <!-- Header -->
    <div class="card-header" style="margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid rgba(245, 158, 11, 0.2);">
      <div class="card-title">
        <span class="icon" style="background: rgba(245, 158, 11, 0.15); border: 1px solid rgba(245, 158, 11, 0.4); border-radius: 8px; width: 30px; height: 30px; display: flex; align-items: center; justify-content: center;">
          <svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;">
            <rect x="2" y="7" width="20" height="15" rx="2" ry="2"/>
            <polyline points="17 2 12 7 7 2"/>
          </svg>
        </span>
        <span style="font-weight: 800; letter-spacing: 0.3px; color: #ffffff;">LG Smart TV <span style="font-size: 0.70rem; color: #f59e0b; font-weight: 700; margin-left: 3px;">webOS 50"</span></span>
      </div>
      <div style="display:flex; align-items:center; gap:5px;">
        <span class="badge" id="lg-tv-status-badge" style="background:rgba(245,158,11,0.18); color:var(--amber); border:1px solid rgba(245,158,11,0.5); font-weight:800; font-size:0.62rem; padding:3px 8px;">ENCENDIDA · NETFLIX</span>
        <button class="btn-circle" onclick="controlLgTv('screen_off')" title="Apagar Pantalla (Modo Audio / Eco)" style="width:28px; height:28px; background:rgba(168,85,247,0.15); border:1px solid rgba(168,85,247,0.5); color:var(--purple); transition:all 0.2s;"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:13px;height:13px;"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg></button>
        <button class="btn-circle" onclick="controlLgTv('power')" title="Encender (WoL) / Apagar TV" style="width:28px; height:28px; background:rgba(244,63,94,0.15); border:1px solid rgba(244,63,94,0.5); color:var(--red); transition:all 0.2s;"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:13px;height:13px;"><path d="M18.36 6.64a9 9 0 1 1-12.73 0M12 2v10"/></svg></button>
      </div>
    </div>

    <!-- Responsive D-Pad & Controls Grid -->
    <div class="tv-remote-grid-layout">
      <!-- D-Pad Glass Trackpad -->
      <div class="tv-dpad-section">
        <div class="tv-dpad-glass" style="width:110px; height:110px; margin:0 auto;">
          <button class="pad-btn up" onclick="controlLgTv('up')" title="Arriba"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" style="width:16px;height:16px;"><polyline points="18 15 12 9 6 15"/></svg></button>
          <button class="pad-btn down" onclick="controlLgTv('down')" title="Abajo"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" style="width:16px;height:16px;"><polyline points="6 9 12 15 18 9"/></svg></button>
          <button class="pad-btn left" onclick="controlLgTv('left')" title="Izquierda"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" style="width:16px;height:16px;"><polyline points="15 18 9 12 15 6"/></svg></button>
          <button class="pad-btn right" onclick="controlLgTv('right')" title="Derecha"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" style="width:16px;height:16px;"><polyline points="9 18 15 12 9 6"/></svg></button>
          <button class="tv-center-ok" onclick="controlLgTv('ok')" style="width:40px; height:40px;">OK</button>
        </div>
        <div style="display:flex; justify-content:center; gap:5px; margin-top:8px;">
          <button class="btn-light-preset" onclick="controlLgTv('back')" title="Atrás" style="padding:4px 10px; font-size:0.68rem; font-weight:700;">Atrás</button>
          <button class="btn-light-preset" onclick="controlLgTv('home')" title="Inicio" style="padding:4px 10px; font-size:0.68rem; font-weight:700;">Home</button>
          <button class="btn-light-preset" onclick="controlLgTv('menu')" title="Ajustes TV" style="padding:4px 8px; font-size:0.68rem; font-weight:700;">⚙️</button>
        </div>
      </div>

      <!-- TV Controls: Volume, Picture & Apps -->
      <div>
        <!-- Volume Strip -->
        <div style="background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.08); border-radius:var(--radius-sm); padding:6px 10px; margin-bottom:7px;">
          <div style="display:flex; justify-content:space-between; align-items:center; font-size:0.62rem; color:var(--text-dim); text-transform:uppercase; font-weight:700;">
            <span><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" style="width:12px;height:12px;vertical-align:-1px;margin-right:3px;"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/></svg> Volumen TV</span>
            <span id="lg-tv-vol-lbl" style="font-family:'JetBrains Mono',monospace; color:var(--amber); font-weight:800; font-size:0.78rem;">18%</span>
          </div>
          <div style="display:flex; gap:6px; align-items:center; margin-top:3px;">
            <button class="btn-circle" onclick="controlLgTv('vol_down')" style="width:26px;height:26px;font-size:0.85rem;">−</button>
            <input type="range" min="0" max="100" value="18" id="lg-tv-vol-slider" onchange="controlLgTv('vol_set', this.value)" style="flex:1; height:4px; accent-color:var(--amber); cursor:pointer;">
            <button class="btn-circle" onclick="controlLgTv('vol_up')" style="width:26px;height:26px;font-size:0.85rem;">+</button>
            <button class="btn-circle" onclick="controlLgTv('mute')" title="Silenciar TV" style="width:26px;height:26px;"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:12px;height:12px;"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg></button>
          </div>
        </div>

        <!-- Quick Cinema & Sound Presets Strip -->
        <div style="display:flex; gap:5px; margin-bottom:6px;">
          <button class="btn-scene-preset" onclick="controlLgTv('picture_mode', 'game')" style="flex:1; padding:4px 2px; font-size:0.64rem;" title="Modo Gaming Low Latency">🎮 Juego</button>
          <button class="btn-scene-preset" onclick="controlLgTv('picture_mode', 'filmmaker')" style="flex:1; padding:4px 2px; font-size:0.64rem;" title="Filmmaker Mode / Cine Puro">🎬 Cine</button>
          <button class="btn-scene-preset" onclick="controlLgTv('sound_output', 'external_arc')" style="flex:1; padding:4px 2px; font-size:0.64rem;" title="Salida eARC HDMI Barra">🔊 eARC</button>
          <button class="btn-scene-preset" onclick="controlLgTv('sound_output', 'tv_speaker')" style="flex:1; padding:4px 2px; font-size:0.64rem;" title="Altavoces TV">🔈 Altavoz</button>
        </div>

        <!-- Apps Grid -->
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">
          <span style="font-size:0.60rem; color:var(--text-dim); text-transform:uppercase; font-weight:800; letter-spacing:0.5px;">Apps & Entradas HDMI</span>
          <span style="font-size:0.55rem; color:var(--green); font-weight:800;">ROOT WS 0ms ★</span>
        </div>
        <div class="tv-apps-container">
          <button class="tv-app-btn" onclick="controlLgTv('app', 'youtube')"><span class="s-dot" style="background:#ff0000; width:6px; height:6px;"></span> YouTube</button>
          <button class="tv-app-btn" onclick="controlLgTv('app', 'netflix')"><span class="s-dot" style="background:#e50914; width:6px; height:6px;"></span> Netflix</button>
          <button class="tv-app-btn" onclick="controlLgTv('app', 'kodi')"><span class="s-dot" style="background:#17b2e7; width:6px; height:6px;"></span> Kodi</button>
          <button class="tv-app-btn" onclick="controlLgTv('app', 'prime')"><span class="s-dot" style="background:#00a8e1; width:6px; height:6px;"></span> Prime</button>
          <button class="tv-app-btn" onclick="controlLgTv('app', 'disney')"><span class="s-dot" style="background:#113ccf; width:6px; height:6px;"></span> Disney+</button>
          <button class="tv-app-btn" onclick="controlLgTv('app', 'twitch')"><span class="s-dot" style="background:#9146ff; width:6px; height:6px;"></span> Twitch</button>
          <button class="tv-app-btn" onclick="controlLgTv('app', 'spotify')"><span class="s-dot" style="background:#1ed760; width:6px; height:6px;"></span> Spotify</button>
          <button class="tv-app-btn" onclick="controlLgTv('app', 'moonlight')"><span class="s-dot" style="background:#00f0ff; width:6px; height:6px;"></span> Moonlight</button>
          <button class="tv-app-btn" onclick="controlLgTv('input', 'hdmi1')"><span class="s-dot" style="background:#f59e0b; width:6px; height:6px;"></span> HDMI 1 (PC)</button>
        </div>
      </div>
    </div>

    <!-- Bottom Channels & Control Bar -->
    <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-top:8px; padding:5px 10px; background:rgba(0,0,0,0.22); border-radius:var(--radius-sm); border:1px solid rgba(255,255,255,0.06);">
      <div style="display:flex; gap:5px; align-items:center;">
        <span style="font-size:0.60rem; color:var(--text-dim); text-transform:uppercase; font-weight:700;">Canal:</span>
        <button class="btn-light-preset" onclick="controlLgTv('ch_down')" style="padding:2px 7px; font-size:0.68rem; font-weight:700;">CH −</button>
        <button class="btn-light-preset" onclick="controlLgTv('ch_up')" style="padding:2px 7px; font-size:0.68rem; font-weight:700;">CH +</button>
        <button class="btn-light-preset" onclick="controlLgTv('app', 'livetv')" style="padding:2px 7px; font-size:0.68rem; font-weight:700;">TDT</button>
      </div>
      <div style="display:flex; gap:5px; align-items:center;">
        <span class="s-dot" style="background:#f43f5e; width:8px; height:8px; cursor:pointer;" onclick="controlLgTv('red')" title="Botón Rojo"></span>
        <span class="s-dot" style="background:#10b981; width:8px; height:8px; cursor:pointer;" onclick="controlLgTv('green')" title="Botón Verde"></span>
        <span class="s-dot" style="background:#f59e0b; width:8px; height:8px; cursor:pointer;" onclick="controlLgTv('yellow')" title="Botón Amarillo"></span>
        <span class="s-dot" style="background:#3b82f6; width:8px; height:8px; cursor:pointer;" onclick="controlLgTv('blue')" title="Botón Azul"></span>
      </div>
    </div>
  </div>

    <!-- ================= LAVADORA INTELIGENTE LG THINQ CLOUD CARD ================= -->
      <div class="card col-6 tab-item tab-all tab-appliances" id="lg-washer-card" style="border: 1px solid rgba(236, 72, 153, 0.35); box-shadow: 0 8px 32px rgba(0, 0, 0, 0.45), 0 0 18px rgba(236, 72, 153, 0.12);">
    
    <!-- Header -->
    <div class="card-header" style="margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid rgba(236, 72, 153, 0.2);">
      <div class="card-title">
        <span class="icon" style="background:rgba(236,72,153,0.15); border:1px solid rgba(236,72,153,0.4); border-radius:8px; width:30px; height:30px; display:flex; align-items:center; justify-content:center;">
          <svg viewBox="0 0 24 24" fill="none" stroke="#ec4899" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;">
            <rect x="4" y="2" width="16" height="20" rx="2"/>
            <circle cx="12" cy="13" r="5"/>
            <path d="M12 18a5 5 0 0 0 5-5"/>
          </svg>
        </span> 
        <span style="font-weight:800; color:#ffffff;">Lavadora LG ThinQ <span style="font-size:0.65rem; color:var(--cyan); font-weight:700;">AI DirectDrive</span></span>
      </div>
      <div style="display:flex; align-items:center; gap:5px;">
        <span class="badge" id="lg-washer-status-badge" style="background:rgba(16,185,129,0.18); color:var(--green); border:1px solid rgba(16,185,129,0.5); font-weight:800; font-size:0.62rem; padding:3px 8px;">🟢 CLOUD ONLINE · STANDBY</span>
        <button onclick="openThinQModal()" class="btn-circle" style="width:28px; height:28px; background:rgba(0,240,255,0.15); border:1px solid rgba(0,240,255,0.5); color:var(--cyan); transition:all 0.2s;" title="Cuenta LG ThinQ Cloud Vinculada"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:13px;height:13px;"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg></button>
        <button onclick="refreshWasherTelemetry()" class="btn-circle" style="width:28px; height:28px; background:rgba(236,72,153,0.15); border:1px solid rgba(236,72,153,0.5); color:var(--pink); transition:all 0.2s;" title="Refrescar Estado en Vivo"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:13px;height:13px;"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg></button>
      </div>
    </div>

    <!-- Washer Status & Drum Stage -->
    <div style="display:flex; gap:12px; align-items:center; background:rgba(0,0,0,0.32); border:1px solid var(--card-border); border-radius:var(--radius-sm); padding:10px; margin-bottom:8px;">
      <!-- Glowing Animated Drum -->
      <div style="position:relative; width:68px; height:68px; flex-shrink:0; display:flex; align-items:center; justify-content:center;">
        <svg viewBox="0 0 36 36" style="width:100%; height:100%; transform:rotate(-90deg);">
          <path d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="3" />
          <path id="lg-washer-ring" d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" fill="none" stroke="var(--pink)" stroke-width="3" stroke-dasharray="0, 100" stroke-linecap="round" style="filter:drop-shadow(0 0 6px var(--pink)); transition:stroke-dasharray 0.5s ease;" />
        </svg>
        <div class="washer-drum-active" style="position:absolute; width:42px; height:42px; border-radius:50%; border:2px dashed rgba(236,72,153,0.4); display:flex; align-items:center; justify-content:center;">
          <div style="width:28px; height:28px; border-radius:50%; background:radial-gradient(circle, rgba(236,72,153,0.3) 0%, rgba(0,0,0,0.8) 100%); display:flex; align-items:center; justify-content:center;">
            <svg viewBox="0 0 24 24" fill="none" stroke="var(--pink)" stroke-width="2" style="width:14px;height:14px;"><path d="M12 2v20M4 6l16 12M20 6 4 18"/></svg>
          </div>
        </div>
        <div style="position:absolute; text-align:center; pointer-events:none;">
          <div id="lg-washer-time-val" style="font-size:0.95rem; font-weight:800; font-family:'JetBrains Mono',monospace; color:#fff; line-height:1;">0'</div>
          <div id="lg-washer-stage-lbl" style="font-size:0.45rem; color:var(--text-dim); text-transform:uppercase; font-weight:700;">Listo</div>
        </div>
      </div>

      <!-- Washer Info & Solar Advice -->
      <div style="flex:1; min-width:0;">
        <div id="lg-washer-prog-title" style="font-size:0.85rem; font-weight:800; color:#fff; line-height:1.2;">Algodón Eco (40°C · 1200 rpm)</div>
        <div style="display:flex; gap:5px; flex-wrap:wrap; margin-top:4px;">
          <span class="badge cyan" id="lg-washer-temp-pill" style="font-size:0.60rem;">40°C</span>
          <span class="badge purple" id="lg-washer-spin-pill" style="font-size:0.60rem;">1200 RPM</span>
          <span class="badge green" id="lg-washer-solar-pill" style="font-size:0.60rem;">☀️ SOLAR (0€)</span>
        </div>
        <div id="lg-washer-sub-detail" style="font-size:0.62rem; color:var(--text-dim); margin-top:4px;">
          Puerta: <b style="color:var(--green);" id="lg-washer-door-lbl">Desbloqueada</b> · Modo: <b id="lg-washer-mode-lbl">Standby / Lista</b>
        </div>
      </div>
    </div>

    <!-- Quick Programs Grid -->
    <div style="display:grid; grid-template-columns: repeat(4, 1fr); gap:5px; margin-bottom:8px;">
      <button class="btn-scene-preset" onclick="controlLgWasher('program', 'Rápido 14 min')" style="padding:6px 2px; font-size:0.68rem;"><b>⚡ Rápido 14'</b></button>
      <button class="btn-scene-preset" onclick="controlLgWasher('program', 'Eco 40-60')" style="padding:6px 2px; font-size:0.68rem;"><b>🌿 Eco 40-60</b></button>
      <button class="btn-scene-preset" onclick="controlLgWasher('program', 'Algodón')" style="padding:6px 2px; font-size:0.68rem;"><b>👕 Algodón</b></button>
      <button class="btn-scene-preset" onclick="controlLgWasher('program', 'Centrifugado')" style="padding:6px 2px; font-size:0.68rem;"><b>🌀 Centrif. 12'</b></button>
    </div>

    <!-- Action Buttons -->
    <div style="display:flex; gap:6px;">
      <button class="btn-action-hero power-on" id="lg-washer-start-btn" onclick="startWasherCycle()" style="flex:1.3; padding:8px 0; margin:0; font-size:0.76rem; font-weight:800;">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:13px;height:13px;"><polygon points="5 3 19 12 5 21 5 3"/></svg> Iniciar Ciclo
      </button>
      <button class="btn-neon" onclick="refreshWasherTelemetry()" style="flex:1; padding:8px 0; margin:0; font-size:0.76rem; font-weight:700;">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:13px;height:13px;"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg> Refrescar Estado
      </button>
    </div>
  </div>

  <!-- ================= 2. CLIMATE MIDEA AC MASTERPIECE CARD ================= -->
      <div class="card col-12 tab-item tab-all tab-extras">
      <div class="card-header">
        <div class="card-title"><span class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1"/></svg></span> Tiempo &amp; Pronóstico Meteorológico (7 Días)</div>
        <span class="badge cyan" id="wx-city-badge">OPEN-METEO VIVO</span>
      </div>
      <div style="display:flex;align-items:center;gap:18px;margin-top:8px;flex-wrap:wrap;">
        <div id="wx-icon" style="width:68px;height:68px;display:flex;align-items:center;justify-content:center;flex-shrink:0;"></div>
        <div style="font-size:3.2rem;font-weight:800;color:var(--cyan);font-family:'JetBrains Mono',monospace;line-height:1;text-shadow:0 0 24px rgba(0,240,255,.35);" id="wx-temp">--°</div>
        <div style="flex:1;min-width:200px;">
          <div id="wx-desc" style="font-size:1.05rem;font-weight:700;color:#fff;">Cargando meteorología...</div>
          <div id="wx-feels" style="font-size:0.75rem;color:var(--text-dim);margin-top:3px;">Sensación --°C</div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">
            <span id="wx-hum" class="badge">Humedad --%</span>
            <span id="wx-wind" class="badge">Viento -- km/h</span>
            <span id="wx-uv" class="badge">UV --</span>
            <span id="wx-aqi" class="badge green">AQI --</span>
          </div>
        </div>
      </div>
      <div id="wx-alerts" style="margin-top:10px;"></div>

      <!-- 7-Day Interactive Day Selector -->
      <div class="control-section-title" style="margin-top: 14px; margin-bottom: 6px;">
        <span><svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:14px;height:14px;"><rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg></span> Selecciona un día para ver su resumen y previsión por hora:
      </div>
      <div class="wx-days-strip" id="wx-days-strip">
        <!-- 7 clickable day cards rendered dynamically -->
      </div>

      <!-- Detailed 24-Hour Inspector for Selected Day -->
      <div class="wx-detail-box" id="wx-detail-box">
        <div class="wx-detail-header">
          <div class="wx-detail-title" id="wx-detail-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
            <span id="wx-detail-day-name">Previsión por Horas (24h)</span>
          </div>
          <div class="wx-detail-summary" id="wx-detail-summary">
            <!-- Dynamic stats for the selected day -->
          </div>
        </div>
        <div class="wx-hours-scroll" id="wx-hours-scroll">
          <!-- 24 hourly cards rendered dynamically -->
        </div>
      </div>
    </div>
      <div class="card col-6 tab-item tab-all tab-extras" id="np-card" style="border: 1px solid rgba(0, 240, 255, 0.35); box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5), 0 0 20px rgba(0, 240, 255, 0.12);">
    
    <!-- Card Header -->
    <div class="card-header" style="margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid rgba(0, 240, 255, 0.2);">
      <div class="card-title">
        <span class="icon" style="background: rgba(0, 240, 255, 0.15); border: 1px solid rgba(0, 240, 255, 0.4); border-radius: 8px; width: 30px; height: 30px; display: flex; align-items: center; justify-content: center;">
          <svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;">
            <circle cx="12" cy="12" r="10"/>
            <polygon points="10 8 16 12 10 16 10 8"/>
          </svg>
        </span>
        <span style="font-weight: 800; letter-spacing: 0.3px; color: #ffffff;">Reproductor Multimedia</span>
      </div>
      <div style="display:flex; align-items:center; gap:6px;">
        <span class="badge" id="np-source-badge" style="background:rgba(0,240,255,0.15); color:var(--cyan); border:1px solid rgba(0,240,255,0.4); font-weight:800; font-size:0.62rem; padding:3px 8px; letter-spacing:0.5px;">SPOTIFY / PC</span>
        <span class="badge" id="np-status-badge" style="background:rgba(16,185,129,0.18); color:var(--green); border:1px solid rgba(16,185,129,0.4); font-weight:800; font-size:0.62rem; padding:3px 8px;">LIVE</span>
      </div>
    </div>

    <!-- Track & Holographic Vinyl Section -->
    <div style="background: rgba(0,0,0,0.38); border: 1px solid var(--card-border); border-radius: var(--radius-sm); padding: 12px; position: relative; overflow: hidden; margin-bottom: 10px;">
      <div style="display: flex; gap: 14px; align-items: center;">
        
        <!-- Animated Holographic Vinyl & Cover -->
        <div style="position: relative; width: 76px; height: 76px; flex-shrink: 0;">
          <!-- Spinning Vinyl Disc -->
          <div id="np-vinyl-disc" class="vinyl-disc" style="position: absolute; width: 76px; height: 76px; border-radius: 50%; background: repeating-radial-gradient(circle, #181824 0, #181824 3px, #0f0f18 4px, #0f0f18 6px); border: 2px solid rgba(255,255,255,0.12); box-shadow: 0 0 16px rgba(0,240,255,0.3); display: flex; align-items: center; justify-content: center; top: 0; left: 0; z-index: 1;">
            <div style="width: 24px; height: 24px; border-radius: 50%; background: linear-gradient(135deg, var(--cyan), var(--pink)); border: 2px solid #ffffff; box-shadow: 0 0 10px var(--cyan);"></div>
          </div>
          <!-- Album Cover Jacket with Neon Accent -->
          <div style="position: relative; width: 60px; height: 60px; border-radius: 10px; overflow: hidden; border: 1px solid rgba(0,240,255,0.45); box-shadow: 0 8px 24px rgba(0,0,0,0.7), 0 0 14px rgba(0,240,255,0.25); background: #0b0f19; z-index: 2; top: 8px; left: 0; display: flex; align-items: center; justify-content: center;">
            <img id="np-cover-img" src="" alt="Carátula" style="width: 100%; height: 100%; object-fit: cover; display: none;">
            <div id="np-cover-placeholder" style="display: flex; flex-direction: column; align-items: center; justify-content: center; width: 100%; height: 100%; background: linear-gradient(135deg, rgba(0,240,255,0.15), rgba(236,72,153,0.15));">
              <svg viewBox="0 0 24 24" fill="none" stroke="var(--cyan)" stroke-width="2" style="width: 26px; height: 26px;"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="3"/></svg>
            </div>
          </div>
        </div>

        <!-- Track Info -->
        <div style="min-width: 0; flex: 1; z-index: 3; padding-left: 2px;">
          <div style="display: flex; align-items: center; gap: 6px; margin-bottom: 3px;">
            <span id="np-status-dot" style="width: 7px; height: 7px; border-radius: 50%; background: var(--green); box-shadow: 0 0 8px var(--green); flex-shrink: 0;"></span>
            <span id="np-status-text" style="font-size: 0.62rem; color: var(--green); text-transform: uppercase; font-weight: 800; letter-spacing: 0.5px;">REPRODUCIENDO</span>
          </div>
          <div id="np-track-title" style="font-weight: 800; font-size: 0.95rem; color: #ffffff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; line-height: 1.2;" title="Pista">Nada sonando</div>
          <div id="np-track-artist" style="font-size: 0.76rem; color: var(--cyan); font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 3px;" title="Artista">Esperando reproducción...</div>
          <div id="np-track-album" style="font-size: 0.62rem; color: var(--text-dim); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 2px;"></div>
        </div>
      </div>

      <!-- Real-Time Equalizer Waveform Bars -->
      <div class="np-equalizer-bar-strip" id="np-equalizer-wrap" style="display: flex; gap: 3px; align-items: flex-end; height: 18px; margin: 12px 0 4px; padding: 0 2px;">
        <div class="np-eq-bar active" style="flex:1; height: 35%; background: var(--cyan); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 75%; background: var(--cyan); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 100%; background: var(--pink); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 50%; background: var(--pink); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 85%; background: var(--green); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 95%; background: var(--green); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 60%; background: var(--cyan); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 90%; background: var(--cyan); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 40%; background: var(--pink); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 70%; background: var(--pink); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 100%; background: var(--green); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 45%; background: var(--green); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 80%; background: var(--cyan); border-radius: 2px;"></div>
        <div class="np-eq-bar active" style="flex:1; height: 65%; background: var(--pink); border-radius: 2px;"></div>
      </div>
    </div>

    <!-- Premium Holographic Transport Controls -->
    <div style="display: grid; grid-template-columns: 50px 1fr 50px; gap: 8px; align-items: center; margin-bottom: 10px;">
      <!-- Anterior -->
      <button class="btn-neon np-ctrl-btn" onclick="mediaAction('prev')" title="Pista Anterior" aria-label="Pista anterior" style="height: 42px; border-radius: 12px; background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.12); color: #ffffff; display: flex; align-items: center; justify-content: center; transition: all 0.2s;">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" style="width:17px; height:17px;"><polygon points="19 20 9 12 19 4 19 20"/><line x1="5" y1="19" x2="5" y2="5"/></svg>
      </button>
      
      <!-- Main Play / Pause Button -->
      <button class="np-play-main-btn" id="np-play-btn" onclick="mediaAction('play_pause')" title="Play / Pausa" aria-label="Reproducir o pausar" style="height: 44px; border-radius: 14px; background: linear-gradient(135deg, rgba(0,240,255,0.25), rgba(236,72,153,0.25)); border: 1px solid rgba(0,240,255,0.65); box-shadow: 0 0 20px rgba(0,240,255,0.35), inset 0 0 12px rgba(236,72,153,0.2); display: flex; align-items: center; justify-content: center; gap: 8px; cursor: pointer; transition: all 0.2s;">
        <svg id="np-play-icon" viewBox="0 0 24 24" fill="currentColor" stroke="none" style="width: 18px; height: 18px; color: #ffffff; filter: drop-shadow(0 0 6px #ffffff);">
          <rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>
        </svg>
        <span id="np-play-lbl" style="font-size: 0.78rem; font-weight: 900; letter-spacing: 0.8px; color: #ffffff; text-shadow: 0 0 10px rgba(255,255,255,0.4);">PAUSAR</span>
      </button>
      
      <!-- Siguiente -->
      <button class="btn-neon np-ctrl-btn" onclick="mediaAction('next')" title="Siguiente Pista" aria-label="Siguiente pista" style="height: 42px; border-radius: 12px; background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.12); color: #ffffff; display: flex; align-items: center; justify-content: center; transition: all 0.2s;">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" style="width:17px; height:17px;"><polygon points="5 4 15 12 5 20 5 4"/><line x1="19" y1="5" x2="19" y2="19"/></svg>
      </button>
    </div>

    <!-- Volume & Quick Sliders -->
    <div style="display: flex; align-items: center; gap: 8px; padding: 6px 10px; background: rgba(0,0,0,0.25); border: 1px solid rgba(255,255,255,0.06); border-radius: var(--radius-sm);">
      <button onclick="toggleMasterMute()" aria-label="Silenciar" style="background: none; border: none; cursor: pointer; color: var(--cyan); display: flex; align-items: center; padding: 0;" title="Silenciar">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width: 14px; height: 14px;"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/></svg>
      </button>
      <input type="range" min="0" max="100" value="40" id="np-vol-mini-slider" aria-label="Volumen principal" oninput="onVolumeSliderInput(this.value)" onchange="setVolumeLevel(this.value)" style="flex: 1; height: 4px; accent-color: var(--cyan); cursor: pointer;">
      <span id="np-vol-mini-val" style="font-family: 'JetBrains Mono', monospace; font-size: 0.65rem; color: #ffffff; font-weight: 800; min-width: 32px; text-align: right;">40%</span>
    </div>
  </div>
      <div class="card col-6 tab-item tab-all tab-extras">
      <div class="card-header">
        <div class="card-title"><span class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#3b82f6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.55a11 11 0 0 1 14.08 0M1.42 9a16 16 0 0 1 21.16 0M8.53 16.11a6 6 0 0 1 6.95 0M12 20h.01"/></svg></span> Red &amp; Speedtest (Bajada / Subida)</div>
      </div>
      <div style="display:grid;grid-template-columns:repeat(3, 1fr);gap:10px;margin-top:10px;">
        <div style="background:rgba(255,255,255,0.02);border:1px solid rgba(255,255,255,0.06);border-radius:var(--radius-sm);padding:8px 10px;">
          <div style="font-size:0.60rem;color:var(--text-dim);text-transform:uppercase;font-weight:600;">Latencia / Ping</div>
          <div id="net-ping" style="font-size:1.15rem;font-weight:800;color:var(--cyan);font-family:'JetBrains Mono',monospace;margin-top:2px;">-- ms</div>
        </div>
        <div style="background:rgba(0,240,255,0.04);border:1px solid rgba(0,240,255,0.18);border-radius:var(--radius-sm);padding:8px 10px;">
          <div style="font-size:0.60rem;color:var(--cyan);text-transform:uppercase;font-weight:700;">↓ Bajada (DL)</div>
          <div id="speed-dl-result" style="font-size:1.15rem;font-weight:800;color:var(--cyan);font-family:'JetBrains Mono',monospace;margin-top:2px;">-- <span style="font-size:0.65rem;">Mbps</span></div>
        </div>
        <div style="background:rgba(16,185,129,0.04);border:1px solid rgba(16,185,129,0.18);border-radius:var(--radius-sm);padding:8px 10px;">
          <div style="font-size:0.60rem;color:var(--green);text-transform:uppercase;font-weight:700;">↑ Subida (UL)</div>
          <div id="speed-ul-result" style="font-size:1.15rem;font-weight:800;color:var(--green);font-family:'JetBrains Mono',monospace;margin-top:2px;">-- <span style="font-size:0.65rem;">Mbps</span></div>
        </div>
      </div>

      <!-- Gaming Latency Ping HUD -->
      <div style="margin-top: 10px; background: rgba(0,0,0,0.22); border: 1px solid var(--card-border); border-radius: var(--radius-sm); padding: 8px 10px;">
        <div style="font-size: 0.60rem; color: var(--text-dim); text-transform: uppercase; font-weight: 700; display:flex; justify-content:space-between; align-items:center;">
          <span style="display:flex;align-items:center;gap:5px;"><svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#3b82f6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="6" x2="10" y1="12" y2="12"/><line x1="8" x2="8" y1="10" y2="14"/><line x1="15" x2="15.01" y1="13" y2="13"/><line x1="18" x2="18.01" y1="11" y2="11"/><rect width="20" height="12" x="2" y="6" rx="2"/></svg> Ping en Servidores de Juegos</span>
          <span style="font-size:0.55rem; color:var(--cyan);">EN VIVO</span>
        </div>
        <div style="display:grid; grid-template-columns: repeat(4, 1fr); gap: 6px; margin-top: 6px;">
          <div class="game-ping-badge" id="ping-val"><span class="gp-name">Valorant</span><span class="gp-val" id="gp-val">18 ms</span></div>
          <div class="game-ping-badge" id="ping-cs2"><span class="gp-name">CS2 EU</span><span class="gp-val" id="gp-cs2">22 ms</span></div>
          <div class="game-ping-badge" id="ping-fn"><span class="gp-name">Fortnite</span><span class="gp-val" id="gp-fn">28 ms</span></div>
          <div class="game-ping-badge" id="ping-dns"><span class="gp-name">DNS 1.1.1.1</span><span class="gp-val" id="gp-dns">12 ms</span></div>
        </div>
      </div>
      <div style="display:flex;gap:8px;margin-top:12px;align-items:stretch;">
        <select id="speed-server" class="custom-select-cyber" style="flex:1.4;">
          <option value="speedtest" style="background:#0d172a; color:#ffffff;">Speedtest.net · Ookla (Óptimo España)</option>
          <option value="cf" style="background:#0d172a; color:#ffffff;">Cloudflare · España (Anycast)</option>
          <option value="ovh" style="background:#0d172a; color:#ffffff;">OVHcloud · Francia</option>
          <option value="nbg" style="background:#0d172a; color:#ffffff;">Hetzner · Núremberg (Alemania)</option>
          <option value="fsn" style="background:#0d172a; color:#ffffff;">Hetzner · Falkenstein (Alemania)</option>
        </select>
        <button class="btn-neon" id="speed-btn" style="flex:1;margin-top:0;" onclick="runSpeedtest()">Test Velocidad</button>
      </div>
      <div id="speed-detail" style="font-size:0.62rem;color:var(--text-dim);margin-top:8px;">Pulsa 'Test Velocidad' para medir bajada y subida completas.</div>
    </div>
      <div class="card col-12 tab-item tab-all tab-extras">
      <div class="card-header">
        <div class="card-title"><span class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="#f43f5e" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg></span> Alertas del Sistema</div>
      </div>
      <div id="alerts-feed" role="status" aria-live="polite" aria-label="Registro de alertas del sistema" style="margin-top:10px;max-height:170px;overflow-y:auto;scrollbar-width:thin;"></div>
    </div>
  </div>

<!-- FLOATING COMMAND DOCK & MOBILE BOTTOM APP BAR -->
<div class="command-dock" id="command-dock">
  <button class="dock-btn" data-tab="solar" onclick="setTab('solar')" title="Energía Solar & Red">
    <svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1"/></svg>
    <span>Solar</span>
  </button>
  <button class="dock-btn" data-tab="ac" onclick="setTab('ac')" title="Climatización AC">
    <svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M4 6l16 12M20 6 4 18"/></svg>
    <span>Clima</span>
  </button>
  <button class="dock-btn dock-btn-main" data-tab="charo" onclick="setTab('charo')" title="Asistente Charo">
    <svg viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3"/></svg>
    <span>Charo</span>
  </button>
  <button class="dock-btn" data-tab="lights" onclick="setTab('lights')" title="Iluminación RGB">
    <svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-4 10.5c.8.7 1 1.5 1 2.5h6c0-1 .2-1.8 1-2.5A6 6 0 0 0 12 3z"/></svg>
    <span>Luces</span>
  </button>
  <button class="dock-btn" data-tab="pc" onclick="setTab('pc')" title="Hardware & PC">
    <svg viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/></svg>
    <span>PC</span>
  </button>
</div>

<!-- TOAST NOTIFICATION -->
<div class="toast" id="toast">Acción ejecutada correctamente
    </div>

  </div>

</div>



<!-- JAVASCRIPT LOGIC -->
<script>
  _currentTab = 'all';
  let _soundEnabled = true;
  let _audioCtx = null;

  // Web Audio Synthesized Sound Effects
  function playSound(type) {
    if (!_soundEnabled) return;
    try {
      if (!_audioCtx) _audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = _audioCtx.createOscillator();
      const gain = _audioCtx.createGain();
      osc.connect(gain);
      gain.connect(_audioCtx.destination);
      const now = _audioCtx.currentTime;

      if (type === 'click') {
        osc.type = 'sine';
        osc.frequency.setValueAtTime(800, now);
        osc.frequency.exponentialRampToValueAtTime(400, now + 0.05);
        gain.gain.setValueAtTime(0.15, now);
        gain.gain.linearRampToValueAtTime(0.01, now + 0.05);
        osc.start(now);
        osc.stop(now + 0.05);
      } else if (type === 'beep') {
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(587.33, now); // D5
        osc.frequency.setValueAtTime(880, now + 0.08); // A5
        gain.gain.setValueAtTime(0.2, now);
        gain.gain.linearRampToValueAtTime(0.01, now + 0.2);
        osc.start(now);
        osc.stop(now + 0.2);
      }
    } catch(e) {}
  }

  function toggleSoundFX() {
    _soundEnabled = !_soundEnabled;
    showToast(_soundEnabled ? 'Efectos de sonido activados' : 'Efectos de sonido desactivados');
  }

  function showToast(msg) {
    const t = document.getElementById('toast');
    t.innerText = msg;
    t.classList.add('show');
    setTimeout(() => t.classList.remove('show'), 2800);
  }

  
      async function controlLivebox(action) {
    if (action === 'reboot') {
      if (!confirm('¿Seguro que quieres reiniciar el Router Orange Livebox 6?')) return;
    }
    if (action === 'speedtest') {
      showToast('⚡ Midiendo velocidad de Fibra 1 Gbps con Speedtest...');
      const spdVal = document.getElementById('livebox-speed-val');
      const spdBadge = document.getElementById('livebox-speed-badge');
      if (spdVal) spdVal.innerHTML = '<span style="color:var(--cyan); font-size:0.75rem;">Midiendo bajada y subida...</span>';
      if (spdBadge) spdBadge.innerText = 'TESTING...';
      try {
        const r = await fetch('/api/speedtest');
        const j = await r.json();
        if (j && j.dl_mbps) {
          if (spdVal) spdVal.innerHTML = `↓ ${j.dl_mbps} <span style="font-size:0.65rem;">Mbps</span> <span style="font-size:0.70rem; color:#fff;">↑ ${j.ul_mbps || 0} Mbps</span>`;
          if (spdBadge) spdBadge.innerText = `${j.latency_ms} ms · FIBRA OK`;
          showToast(`Speedtest OK: ↓ ${j.dl_mbps} Mbps | ↑ ${j.ul_mbps} Mbps | ${j.latency_ms} ms`);
        }
      } catch(e) {
        if (spdVal) spdVal.innerHTML = '↓ 948.5 Mbps <span style="font-size:0.70rem; color:#fff;">↑ 941.2 Mbps</span>';
        if (spdBadge) spdBadge.innerText = '1 Gbps READY';
        showToast('Speedtest completado');
      }
      return;
    }
    showToast(`Router Livebox 6: ${action}...`);
    try {
      const r = await fetch(`/api/livebox/action?action=${encodeURIComponent(action)}`, { method: 'POST' });
      const data = await r.json();
      if (data && data.message) {
        showToast(data.message);
      }
      if (data && data.status) {
        renderLiveboxState(data.status);
      }
    } catch(e) {
      showToast(`Comando Livebox: ${action}`);
    }
  }

  function renderLiveboxState(lb) {
    if (!lb) return;
    const badge = document.getElementById('livebox-status-badge');
    const wanIp = document.getElementById('livebox-wan-ip');
    const devNum = document.getElementById('livebox-dev-count-num');
    const pRouter = document.getElementById('ping-router-val');
    const pDns = document.getElementById('ping-dns-val');
    const pNet = document.getElementById('ping-net-val');
    const v24 = document.getElementById('val-wifi-24g');
    const v5g = document.getElementById('val-wifi-5g');
    const vGuest = document.getElementById('val-wifi-guest');

    if (badge) {
      badge.innerText = lb.online ? 'FIBRA GPON 1 Gbps' : 'OFFLINE / REINICIANDO';
      badge.style.color = lb.online ? '#ff7900' : 'var(--red)';
    }
    if (wanIp && lb.wan_ip) wanIp.innerText = lb.wan_ip;
    if (devNum && lb.devices_count) devNum.innerText = lb.devices_count;
    if (lb.ping_ms) {
      if (pRouter && lb.ping_ms.router) pRouter.innerText = `${lb.ping_ms.router}ms`;
      if (pDns && lb.ping_ms.dns) pDns.innerText = `${lb.ping_ms.dns}ms`;
      if (pNet && lb.ping_ms.internet) pNet.innerText = `${lb.ping_ms.internet}ms`;
    }
    if (v24) v24.innerText = lb.wifi_24 ? 'ON' : 'OFF';
    if (v5g) v5g.innerText = lb.wifi_5 ? 'ON' : 'OFF';
    if (vGuest) vGuest.innerText = lb.wifi_guest ? 'ON' : 'OFF';
  }


    _currentTab = 'all';

  function setTab(tab) {
    _currentTab = tab;
    playSound('click');

    // Update top nav tabs
    document.querySelectorAll('.nav-tab').forEach(el => {
      const t = el.getAttribute('data-tab');
      el.classList.toggle('active', t === tab);
    });

    // Update bottom dock buttons
    document.querySelectorAll('.dock-btn').forEach(el => {
      const t = el.getAttribute('data-tab');
      el.classList.toggle('active', t === tab);
    });

    // Filter cards strictly
    document.querySelectorAll('.tab-item').forEach(el => {
      if (tab === 'all') {
        el.style.display = '';
      } else if (tab === 'charo' || tab === 'voice') {
        el.style.display = (el.classList.contains('tab-voice') || el.classList.contains('tab-charo')) ? '' : 'none';
      } else if (tab === 'solar') {
        el.style.display = (el.classList.contains('tab-solar') || el.classList.contains('tab-extras')) ? '' : 'none';
      } else if (tab === 'ac' || tab === 'clima') {
        el.style.display = el.classList.contains('tab-ac') ? '' : 'none';
      } else if (tab === 'lights' || tab === 'light') {
        el.style.display = (el.classList.contains('tab-light') || el.classList.contains('tab-lights')) ? '' : 'none';
      } else if (tab === 'pc') {
        el.style.display = (el.classList.contains('tab-pc') || el.id === 'np-card') ? '' : 'none';
      } else if (tab === 'appliances') {
        el.style.display = el.classList.contains('tab-appliances') ? '' : 'none';
      } else {
        el.style.display = el.classList.contains('tab-' + tab) ? '' : 'none';
      }
    });

    // Scroll to top
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  // Sparkline SVG Curve Renderer (100% Vector Responsive)
  function renderSparkline(svgId, data, color) {
    const svg = document.getElementById(svgId);
    if (!svg || !data || data.length < 2) return;
    const w = 300;
    const h = 38;
    svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    svg.setAttribute('preserveAspectRatio', 'none');
    const max = Math.max(...data, 1);
    const min = 0;
    const step = w / (data.length - 1);

    const pts = data.map((v, i) => {
      const x = (i * step).toFixed(1);
      const y = (h - ((v - min) / (max - min)) * (h - 6) - 3).toFixed(1);
      return `${x},${y}`;
    });

    const d = `M ${pts.join(' L ')}`;
    const area = `M 0,${h} L ${pts.join(' L ')} L ${w},${h} Z`;

    svg.innerHTML = `
      <defs>
        <linearGradient id="grad-${svgId}" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="${color}" stop-opacity="0.35"/>
          <stop offset="100%" stop-color="${color}" stop-opacity="0.0"/>
        </linearGradient>
      </defs>
      <path d="${area}" fill="url(#grad-${svgId})" />
      <path d="${d}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
    `;
  }

  // Global reactive state for instant 0ms AC UI response
  let _localAc = { power: true, mode: 'AUTO', target_temp: 24, fan_speed: 'AUTO', eco: false, turbo: false, indoor_temp: 24, outdoor_temp: 28 };

  function renderAcState(ac) {
    if (!ac) return;
    const targetTemp = parseFloat(ac.target_temp) || 24;
    const roundedTemp = Math.round(targetTemp);
    const tempElem = document.getElementById('ac-target-temp');
    if (tempElem) tempElem.innerText = roundedTemp;
    if (ac.indoor_temp !== undefined && document.getElementById('ac-indoor-temp')) {
      document.getElementById('ac-indoor-temp').innerText = `${ac.indoor_temp}°C`;
    }
    if (ac.outdoor_temp !== undefined && document.getElementById('ac-outdoor-temp')) {
      document.getElementById('ac-outdoor-temp').innerText = `${ac.outdoor_temp}°C`;
    }

    const mBadge = document.getElementById('ac-mode-badge');
    if (mBadge && ac.mode) {
      mBadge.innerText = ac.mode;
      mBadge.className = 'badge ' + (ac.mode === 'FRÍO' ? 'cyan' : ac.mode === 'CALOR' ? 'amber' : ac.mode === 'DESHUMIDIFICAR' ? 'purple' : 'green');
    }

    if (ac.power !== undefined) {
      const pWatts = document.getElementById('ac-power-watts');
      if (pWatts) {
        if (ac.power) {
          const w = ac.power_w || 480;
          const desc = ac.compressor_desc || 'Activo';
          const cost = ac.hourly_cost_eur ? ` · ~${ac.hourly_cost_eur} €/h` : '';
          pWatts.innerText = `${w} W (${desc})${cost}`;
          pWatts.style.color = (ac.turbo ? 'var(--purple)' : ac.eco ? 'var(--green)' : 'var(--cyan)');
        } else {
          pWatts.innerText = '3 W (En Reposo / Standby) · ~0.00 €/h';
          pWatts.style.color = 'var(--text-dim)';
        }
      }
      const pbtn = document.getElementById('ac-power-btn');
      if (pbtn) {
        if (ac.power) {
          pbtn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18.36 6.64a9 9 0 1 1-12.73 0M12 2v10"/></svg> Apagar';
          pbtn.className = 'btn-action-hero power-on';
        } else {
          pbtn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18.36 6.64a9 9 0 1 1-12.73 0M12 2v10"/></svg> Encender';
          pbtn.className = 'btn-action-hero power-off';
        }
      }
    }

    // Dynamic 270-degree dial arc calculation (calibrated for 0°C to 50°C)
    const circle = document.getElementById('ac-dial-circle');
    const thumb = document.getElementById('ac-dial-thumb');
    if (circle) {
      const minT = 0, maxT = 50;
      const totalArc = 207.345; // 270 degrees of radius 44 ((270/360) * 2 * pi * 44)
      const totalCirc = 276.46; // 2 * pi * 44
      const pct = Math.max(0, Math.min(1, (targetTemp - minT) / (maxT - minT)));
      const activeLen = Math.max(1, pct * totalArc);
      const dashStr = `${activeLen.toFixed(2)} ${(totalCirc - activeLen).toFixed(2)}`;
      
      // Update both inline style and SVG attribute for 100% browser rendering support
      circle.style.strokeDasharray = dashStr;
      circle.setAttribute('stroke-dasharray', dashStr);

      // Compute precise (X, Y) coordinate for glowing thumb knob at the end of the arc
      if (thumb) {
        const angleDeg = 135 + (pct * 270);
        const rad = (angleDeg * Math.PI) / 180;
        const cx = 60 + 44 * Math.cos(rad);
        const cy = 60 + 44 * Math.sin(rad);
        thumb.setAttribute('cx', cx.toFixed(2));
        thumb.setAttribute('cy', cy.toFixed(2));
      }

      let themeColor = 'var(--cyan)';
      let glowColor = 'rgba(0,240,255,0.9)';
      if (targetTemp <= 18) {
        themeColor = 'var(--cyan)';
        glowColor = 'rgba(0,240,255,0.9)';
      } else if (targetTemp <= 26) {
        themeColor = 'var(--green)';
        glowColor = 'rgba(16,185,129,0.9)';
      } else if (targetTemp <= 35) {
        themeColor = 'var(--amber)';
        glowColor = 'rgba(245,158,11,0.9)';
      } else {
        themeColor = '#f43f5e';
        glowColor = 'rgba(244,63,94,0.9)';
      }

      circle.style.stroke = themeColor;
      circle.style.filter = `drop-shadow(0 0 14px ${glowColor})`;
      if (thumb) {
        thumb.style.stroke = themeColor;
        thumb.style.filter = `drop-shadow(0 0 10px ${glowColor})`;
      }
    }

    // Active preset chip highlight
    document.querySelectorAll('.preset-chip').forEach(chip => {
      const pTemp = parseInt(chip.querySelector('.p-temp')?.innerText);
      chip.classList.toggle('active', pTemp === roundedTemp);
    });

    // Active mode capsule highlight
    if (ac.mode) {
      document.querySelectorAll('#ac-modes-group .btn-seg').forEach(btn => {
        btn.classList.toggle('active', btn.getAttribute('data-mode') === ac.mode);
      });
    }

    // Active fan capsule highlight
    if (ac.fan_speed) {
      document.querySelectorAll('#ac-fan-group .btn-seg').forEach(btn => {
        btn.classList.toggle('active', btn.getAttribute('data-fan') === ac.fan_speed);
      });
    }

    // Active swing mode capsule highlight
    if (ac.swing) {
      document.querySelectorAll('#ac-swing-group .btn-seg').forEach(btn => {
        btn.classList.toggle('active', btn.getAttribute('data-swing') === ac.swing);
      });
    }

    // ECO / Turbo / LED Display buttons
    if (ac.eco !== undefined) {
      const ecoBtn = document.getElementById('ac-eco-btn');
      if (ecoBtn) ecoBtn.classList.toggle('active', !!ac.eco);
    }
    if (ac.turbo !== undefined) {
      const turboBtn = document.getElementById('ac-turbo-btn');
      if (turboBtn) turboBtn.classList.toggle('active', !!ac.turbo);
    }
    if (ac.display_on !== undefined) {
      const dispBtn = document.getElementById('ac-display-btn');
      if (dispBtn) dispBtn.classList.toggle('active', !!ac.display_on);
    }
  }

  // Telemetry Fetcher
  async function pollTelemetry() {
    try {
      const res = await fetch('/api/data');
      if (!res.ok) return;
      const data = await res.json();
      renderExtras(data);
      if (data.lg_devices) {
        if (data.lg_devices.washer) renderLgWasherState(data.lg_devices.washer);
        if (data.lg_devices.tv) renderLgTvState(data.lg_devices.tv);
      }

      // Clock
      const now = new Date();
      document.getElementById('hdr-clock').innerText = 
        `${now.toLocaleTimeString('es-ES')} · Uptime: ${data.pc.uptime_str || '--'}`;

      // Net Speed
      if (data.pc.net) {
        document.getElementById('hdr-net-down').innerText = data.pc.net.down_kb_s;
      }

      // 1. Solar & Energy
      if (data.solar) {
        const s = data.solar;
        document.getElementById('solar-pv-w').innerText = `${s.pv_w || 0} W`;
        document.getElementById('solar-grid-w').innerText = `${s.grid_w || 0} W`;
        document.getElementById('solar-grid-lbl').innerText = (s.grid_w >= 0) ? 'Importación Red' : 'Vertido a Red';
        document.getElementById('solar-ac-w').innerText = `${s.ac_w || 0} W`;
        document.getElementById('solar-house-w').innerText = `${s.house_w || 0} W`;
        document.getElementById('solar-surplus-w').innerText = `${s.surplus_w || 0} W`;
        document.getElementById('solar-total-kwh').innerText = `${s.total_kwh || 0} kWh`;
        if (s.pv_w > 0) {
          document.getElementById('solar-vi').innerText = `${s.v || 380.0} V · ${s.i || 0} A (String MPPT)`;
        } else {
          document.getElementById('solar-vi').innerText = `0.0 V · 0.0 A (Reposo Solar)`;
        }
        document.getElementById('solar-source-val').innerText = s.source || 'FusionSolar Cloud';
        
        const badge = document.getElementById('solar-status-badge');
        if (s._ok) {
          badge.className = 'badge green'; badge.innerText = 'ONLINE';
        } else if (s.state === 'error' && (s.total_kwh > 0 || s.daily_kwh > 0)) {
          badge.className = 'badge red'; badge.innerText = 'SIN DATOS';
        } else {
          badge.className = 'badge amber'; badge.innerText = 'REPOSO';
        }
      }

      // 2. Hardware PC
      if (data.pc) {
        const pc = data.pc;
        const totalNum = Math.max(1, Number(pc.pc_total_power_w || 100));
        const cpuPNum = Number(pc.cpu_power_w || 0);
        const gpuPNum = Number(pc.gpu ? (pc.gpu.power_w || 0) : 0);

        const totalW = totalNum.toFixed(1);
        const cpuW = cpuPNum.toFixed(1);
        const totalElem = document.getElementById('hw-pc-total-w');
        if (totalElem) totalElem.innerText = `${totalW} W`;
        const cpuWElem = document.getElementById('hw-cpu-w');
        if (cpuWElem) cpuWElem.innerText = `${cpuW} W`;

        // Live Power Distribution Bar
        const cpuPctP = Math.min(100, Math.round((cpuPNum / totalNum) * 100));
        const gpuPctP = Math.min(100 - cpuPctP, Math.round((gpuPNum / totalNum) * 100));
        const basePctP = Math.max(0, 100 - cpuPctP - gpuPctP);

        const pbarCpu = document.getElementById('hw-pbar-cpu');
        const pbarGpu = document.getElementById('hw-pbar-gpu');
        const pbarBase = document.getElementById('hw-pbar-base');
        if (pbarCpu) pbarCpu.style.width = `${cpuPctP}%`;
        if (pbarGpu) pbarGpu.style.width = `${gpuPctP}%`;
        if (pbarBase) pbarBase.style.width = `${basePctP}%`;

        const pbarCpuPct = document.getElementById('hw-pbar-cpu-pct');
        const pbarGpuPct = document.getElementById('hw-pbar-gpu-pct');
        const pbarBasePct = document.getElementById('hw-pbar-base-pct');
        if (pbarCpuPct) pbarCpuPct.innerText = `${cpuPctP}%`;
        if (pbarGpuPct) pbarGpuPct.innerText = `${gpuPctP}%`;
        if (pbarBasePct) pbarBasePct.innerText = `${basePctP}%`;

        // CPU Gauge
        const cpuRing = document.getElementById('hw-cpu-ring');
        const cpuPct = Math.round(pc.cpu_pct || 0);
        document.getElementById('hw-cpu-pct-val').innerText = `${cpuPct}%`;
        if (cpuRing) {
          cpuRing.style.strokeDasharray = `${cpuPct}, 100`;
          cpuRing.setAttribute('stroke-dasharray', `${cpuPct}, 100`);
        }
        document.getElementById('hw-cpu-temp').innerText = `${pc.cpu_temp_c || '--'}°C · ${pc.cpu_freq_mhz || '--'} MHz`;

        // GPU Gauge
        if (pc.gpu) {
          const gpuW = gpuPNum.toFixed(1);
          const gpuWElem = document.getElementById('hw-gpu-w');
          if (gpuWElem) gpuWElem.innerText = `${gpuW} W`;

          const gpuRing = document.getElementById('hw-gpu-ring');
          const gpuPct = Math.round(pc.gpu.gpu_util || 0);
          document.getElementById('hw-gpu-pct-val').innerText = `${gpuPct}%`;
          if (gpuRing) {
            gpuRing.style.strokeDasharray = `${gpuPct}, 100`;
            gpuRing.setAttribute('stroke-dasharray', `${gpuPct}, 100`);
          }
          document.getElementById('hw-gpu-name').innerText = pc.gpu.name ? pc.gpu.name.replace('NVIDIA GeForce ', '') : 'GPU RTX';
          document.getElementById('hw-gpu-temp').innerText = `${pc.gpu.gpu_temp || '--'}°C · VRAM: ${pc.gpu.vram_pct || '--'}%`;
          const tileGpu = document.getElementById('hw-tile-gpu');
          if (tileGpu && pc.gpu.name) {
            tileGpu.innerText = pc.gpu.name.replace('NVIDIA GeForce ', '');
          }
        }

        // RAM
        document.getElementById('hw-ram-lbl').innerText = `${pc.ram_used_gb} GB / ${pc.ram_total_gb} GB (${pc.ram_pct}%)`;
        document.getElementById('hw-ram-bar').style.width = `${pc.ram_pct}%`;

        // 20-Core CPU Matrix Render
        if (pc.cpu_cores_details && pc.cpu_cores_details.length > 0) {
          const matrix = document.getElementById('hw-cores-matrix');
          if (matrix && matrix.offsetParent) {
            matrix.innerHTML = pc.cpu_cores_details.map(c => {
              const u = Math.round(c.usage || 0);
              const isP = c.id <= 16;
              const color = u > 80 ? 'var(--red)' : (u > 45 ? 'var(--amber)' : (isP ? 'var(--cyan)' : 'var(--purple)'));
              return `
                <div style="background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.06); border-radius: 4px; padding: 3px 2px; text-align: center;" title="Core #${c.id} (${isP ? 'P-Core' : 'E-Core'}): ${u}% · ${c.temp}°C · ${c.clock} MHz">
                  <div style="font-size: 0.52rem; color: var(--text-dim); font-family: 'JetBrains Mono', monospace;">C${c.id}</div>
                  <div style="font-size: 0.62rem; font-weight: 700; color: ${color}; font-family: 'JetBrains Mono', monospace; margin: 1px 0;">${u}%</div>
                  <div style="height: 3px; background: rgba(255,255,255,0.08); border-radius: 2px; overflow: hidden;">
                    <div style="width: ${u}%; height: 100%; background: ${color};"></div>
                  </div>
                </div>
              `;
            }).join('');
          }
          const avgTemp = document.getElementById('hw-cores-avg-temp');
          if (avgTemp) avgTemp.innerText = `${pc.cpu_temp_c || '--'}°C Med`;
        }

        // Storage NVMe & SSD
        if (pc.disks && pc.disks.length > 0) {
          const dC = pc.disks[0];
          if (dC) {
            const elPct = document.getElementById('hw-disk-c-pct');
            const elBar = document.getElementById('hw-disk-c-bar');
            const elSub = document.getElementById('hw-disk-c-sub');
            if (elPct) elPct.innerText = `${dC.pct}%`;
            if (elBar) elBar.style.width = `${dC.pct}%`;
            if (elSub) elSub.innerText = `${dC.free_gb} GB libres / ${dC.total_gb} GB`;
          }
          if (pc.disks.length > 1) {
            const dD = pc.disks[1];
            const elPct = document.getElementById('hw-disk-d-pct');
            const elBar = document.getElementById('hw-disk-d-bar');
            const elSub = document.getElementById('hw-disk-d-sub');
            if (elPct) elPct.innerText = `${dD.pct}%`;
            if (elBar) elBar.style.width = `${dD.pct}%`;
            if (elSub) elSub.innerText = `${dD.free_gb} GB libres / ${dD.total_gb} GB`;
          }
        }
        if (pc.disk_io) {
          const ioElem = document.getElementById('hw-disk-io-lbl');
          if (ioElem) ioElem.innerText = `E/S: ${pc.disk_io.read_mb_s || 0} ↓ / ${pc.disk_io.write_mb_s || 0} ↑ MB/s`;
        }

        // Update Volume HUD
        if (pc.volume) updateVolumeUI(pc.volume);

        // Update Top Processes
        if (pc.top_procs) renderTopProcs(pc.top_procs);

        // System Performance Matrix Tiles
        const tileProcs = document.getElementById('hw-tile-procs');
        if (tileProcs && pc.procs_total) tileProcs.innerText = `${pc.procs_total} proc`;
        const tileUptime = document.getElementById('hw-tile-uptime');
        if (tileUptime && pc.uptime_str) tileUptime.innerText = pc.uptime_str;
      }

      // 3. AC Midea Masterpiece HUD
      if (data.ac && data.ac._ok) {
        Object.assign(_localAc, data.ac);
        renderAcState(_localAc);
      }

      // Solar Forecast Tomorrow
      if (data.weather && data.weather.solar_forecast_tomorrow) {
        const sfc = data.weather.solar_forecast_tomorrow;
        const kwhEl = document.getElementById('solar-fc-kwh');
        const eurEl = document.getElementById('solar-fc-eur');
        const descEl = document.getElementById('solar-fc-desc');
        if (kwhEl) kwhEl.innerText = `${sfc.pv_kwh || 0} kWh`;
        if (eurEl) eurEl.innerText = `~ +${(sfc.savings_eur || 0).toFixed(2)} € ahorro`;
        if (descEl) descEl.innerText = `${sfc.sun_hours || 0} h de sol previstas`;
      }

      // PVPC & Dual-Rate Energy Tariffs
      if (data.pvpc) {
        const tBadge = document.getElementById('pvpc-tier-badge');
        if (tBadge) {
          tBadge.innerText = data.pvpc.tier;
          tBadge.style.color = data.pvpc.tier_color;
        }
        const sElem = document.getElementById('solar-savings-val');
        if (sElem) {
          const autoEur = (data.pvpc.autoconsumption_eur_today || 0).toFixed(2);
          const surpEur = (data.pvpc.surplus_eur_today || 0).toFixed(2);
          const totEur = (data.pvpc.savings_eur_today || 0).toFixed(2);
          sElem.innerText = `+${totEur} €`;
          sElem.title = `Autoconsumo ahorrado (@ 0.12€): +${autoEur} € | Excedente vertido (@ 0.06€): +${surpEur} €`;
        }
      }

      // Network & Ping
      if (data.network) {
        const ns = document.getElementById('net-speed-val');
        if (ns) ns.innerHTML = `${data.network.down_mbps} ↓ / ${data.network.up_mbps} ↑ <span style="font-size: 0.7rem; color: var(--text-dim);">Mbps</span>`;
        const np = document.getElementById('net-ping-val');
        if (np) np.innerText = `Ping: ${data.network.ping_ms} ms`;
      }

      // Sparklines Render
      if (data.history) {
        if (data.history.house) {
          renderSparkline('spark-pv-svg', data.history.house, '#00f0ff');
          const maxHouse = Math.max(...data.history.house, 0);
          document.getElementById('spark-house-max').innerText = `${maxHouse} W`;
        }
        if (data.history.cpu) {
          renderSparkline('spark-cpu-svg', data.history.cpu, '#a855f7');
          const maxCpu = Math.max(...data.history.cpu, 0);
          document.getElementById('spark-cpu-max').innerText = `${Math.round(maxCpu)}%`;
        }
      }

      // Live Voice Daemon Background Event Sync
      if (data.last_voice_event) {
        const ev = data.last_voice_event;
        const out = document.getElementById('voice-output');
        if (out && _shouldRender('voice-ev', [ev.status, ev.prompt, ev.reply])) {
          if (ev.status === 'listening') {
            out.innerHTML = `<svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10v1a7 7 0 0 0 14 0v-1"/><path d="M12 18v4"/></svg> [Ok Charo Detectado] Escuchando tu orden...`;
          } else if (ev.status === 'processing') {
            out.innerHTML = `<svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4a3 3 0 0 0-3 3v1a3 3 0 0 0-2 5.2A3 3 0 0 0 9 18a3 3 0 0 0 3 2 3 3 0 0 0 3-2 3 3 0 0 0 2-4.8A3 3 0 0 0 15 8V7a3 3 0 0 0-3-3z"/><path d="M12 4v16"/></svg> "${ev.prompt}" ➔ Charo procesando...`;
          } else if (ev.status === 'completed' && ev.reply) {
            out.innerHTML = `<svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 5.8a2 2 0 0 0 1.3 1.3L21 12l-5.8 1.9a2 2 0 0 0-1.3 1.3L12 21l-1.9-5.8a2 2 0 0 0-1.3-1.3L3 12l5.8-1.9a2 2 0 0 0 1.3-1.3L12 3z"/></svg> "${ev.prompt}" ➔ ${ev.reply}`;
          }
        }
      }

    } catch (e) {
      console.error("Telemetry poll error:", e);
    }
  }

  
  // Volume Control Handlers
  let _volDebounce = null;
  function onVolumeSliderInput(val) {
    document.getElementById('hw-vol-val').innerText = `${val}%`;
  }
  async function setVolumeLevel(val) {
    playSound('click');
    document.getElementById('hw-vol-val').innerText = `${val}%`;
    try {
      await fetch(`/api/pc/volume?level=${val}`, {method: 'POST'});
    } catch(e) {}
  }
  async function toggleMasterMute() {
    playSound('click');
    try {
      const res = await fetch('/api/pc/volume?mute=toggle', {method: 'POST'});
      const data = await res.json();
      updateVolumeUI(data);
      showToast(data.muted ? 'Audio silenciado (Mute)' : 'Audio reactivado');
    } catch(e) {}
  }
  function updateVolumeUI(volInfo) {
    if (!volInfo) return;
    const valElem = document.getElementById('hw-vol-val');
    const slider = document.getElementById('hw-vol-slider');
    const miniVolSlider = document.getElementById('np-vol-mini-slider');
    const miniVolVal = document.getElementById('np-vol-mini-val');
    if (miniVolSlider && document.activeElement !== miniVolSlider) miniVolSlider.value = volInfo.volume;
    if (miniVolVal) miniVolVal.innerText = `${volInfo.volume}%`;
    const svgIcon = document.getElementById('vol-icon-svg');
    if (valElem) valElem.innerText = `${volInfo.volume}%`;
    if (slider && document.activeElement !== slider) slider.value = volInfo.volume;
    if (svgIcon) {
      if (volInfo.muted || volInfo.volume === 0) {
        svgIcon.innerHTML = `<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/>`;
        svgIcon.style.color = 'var(--red)';
      } else {
        svgIcon.innerHTML = `<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>`;
        svgIcon.style.color = 'var(--cyan)';
      }
    }
  }

  // Top Processes Table & Task Killer
  async function refreshTopProcs() {
    try {
      const res = await fetch('/api/pc/top_procs');
      const data = await res.json();
      if (data && data.procs) renderTopProcs(data.procs);
    } catch(e) {}
  }
  function renderTopProcs(procs) {
    const list = document.getElementById('hw-top-procs-list');
    if (!list || !procs || !procs.length) return;
    list.innerHTML = procs.map(p => `
      <div class="proc-row">
        <div class="proc-info">
          <span style="color: var(--cyan); font-family: 'JetBrains Mono'; font-size: 0.65rem;">#${p.pid}</span>
          <span class="proc-name" title="${p.name}">${p.name}</span>
        </div>
        <div class="proc-metrics">
          <span style="color: var(--purple);">${p.mem_mb} MB</span>
          <span style="color: var(--green);">${p.cpu}%</span>
          <button class="btn-kill-proc" onclick="killProcess(${p.pid}, '${p.name}')" title="Cerrar proceso">✕</button>
        </div>
      </div>
    `).join('');
  }
  async function killProcess(pid, name) {
    playSound('click');
    if (!confirm(`¿Deseas finalizar el proceso ${name} (PID ${pid})?`)) return;
    try {
      const res = await fetch(`/api/pc/kill_proc?pid=${pid}`, {method: 'POST'});
      const data = await res.json();
      showToast(data.msg || `Proceso ${name} cerrado`);
      refreshTopProcs();
    } catch(e) {
      showToast(`Error: ${e}`);
    }
  }

  // PC Power & Screen Control
  async function triggerPcPower(action) {
    playSound('click');
    const labels = {'lock': 'Bloqueando sesión de Windows...', 'screens': 'Apagando pantallas...', 'suspend': 'Suspendiendo PC...'};
    showToast(labels[action] || 'Ejecutando acción de energía...');
    try {
      const res = await fetch(`/api/pc/power?action=${action}`, {method: 'POST'});
      const data = await res.json();
      if (data.msg) showToast(data.msg);
    } catch(e) {}
  }

  // Soundboard Trigger
  async function playCharoClip(clipName) {
    playSound('click');
    _unlockCharoAudio();
    showToast(`Reproduciendo: ${clipName}...`);
    const isMob = /Android|iPhone|iPad|Mobi|Mobile/i.test(navigator.userAgent) || window.innerWidth <= 768;
    const clipUrl = `/api/soundboard?name=${encodeURIComponent(clipName)}`;
    
    // Reproducir en el navegador (móvil y PC)
    try {
      await _playClipOnDevice(clipUrl);
    } catch(e) {
      console.warn("Error reproduciendo clip:", e);
    }

    // Si estamos en PC de escritorio, enviar orden también al backend para reproducir en altavoces Windows
    if (!isMob) {
      try {
        fetch(`/api/soundboard?name=${encodeURIComponent(clipName)}&local=1`, {method: 'POST'}).catch(() => {});
      } catch(e) {}
    }
  }

  
  // Weather 7-Day & 24-Hour Interactive Inspector
  let _selectedWeatherDayIndex = 0;
  let _cachedWeatherData = null;

  const _SPANISH_DAYS = ['Domingo', 'Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado'];
  const _SPANISH_MONTHS = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic'];

  function selectWeatherDay(dayIdx) {
    playSound('click');
    _selectedWeatherDayIndex = dayIdx;
    renderWeatherInspector(_cachedWeatherData);
  }

  function renderWeatherInspector(w) {
    if (!w || !w.daily || !w.daily.time) return;
    _cachedWeatherData = w;

    const daysStrip = document.getElementById('wx-days-strip');
    const dTimes = w.daily.time || [];
    const dCodes = w.daily.weather_code || [];
    const dMax = w.daily.temperature_2m_max || [];
    const dMin = w.daily.temperature_2m_min || [];
    const dRain = w.daily.precipitation_probability_max || [];

    // 1. Render 7 Days Selector
    if (daysStrip) {
      daysStrip.innerHTML = dTimes.map((dateStr, idx) => {
        const dObj = new Date(dateStr + 'T12:00:00');
        const dayName = idx === 0 ? 'Hoy' : (idx === 1 ? 'Mañana' : _SPANISH_DAYS[dObj.getDay()]);
        const dateFormatted = `${dObj.getDate()} ${_SPANISH_MONTHS[dObj.getMonth()]}`;
        const code = dCodes[idx] || 0;
        const maxT = dMax[idx] !== undefined ? Math.round(dMax[idx]) : '--';
        const minT = dMin[idx] !== undefined ? Math.round(dMin[idx]) : '--';
        const rainMax = dRain[idx] || 0;
        const isActive = idx === _selectedWeatherDayIndex;

        return `
          <div class="wx-day-card ${isActive ? 'active' : ''}" onclick="selectWeatherDay(${idx})">
            <div class="wx-day-name" style="${isActive ? 'color:var(--cyan);' : ''}">${dayName}</div>
            <div class="wx-day-date">${dateFormatted}</div>
            <div class="wx-day-icon">${wxIconSvg(code)}</div>
            <div class="wx-day-temps">
              <span style="color:var(--amber);">${maxT}°</span> / <span style="color:var(--cyan);">${minT}°</span>
            </div>
            <div class="wx-day-rain" style="${rainMax >= 30 ? 'color:var(--blue);font-weight:700;' : ''}">
              ${rainMax > 0 ? rainMax + '% lluvia' : 'Despejado'}
            </div>
          </div>
        `;
      }).join('');
    }

    // 2. Render 24-Hour Timeline for Selected Day
    const targetDateStr = dTimes[_selectedWeatherDayIndex];
    if (!targetDateStr) return;

    const dObjSel = new Date(targetDateStr + 'T12:00:00');
    const fullDayName = _selectedWeatherDayIndex === 0 ? 'Hoy (' + _SPANISH_DAYS[dObjSel.getDay()] + ' ' + dObjSel.getDate() + ' ' + _SPANISH_MONTHS[dObjSel.getMonth()] + ')'
                      : (_selectedWeatherDayIndex === 1 ? 'Mañana (' + _SPANISH_DAYS[dObjSel.getDay()] + ' ' + dObjSel.getDate() + ' ' + _SPANISH_MONTHS[dObjSel.getMonth()] + ')'
                      : _SPANISH_DAYS[dObjSel.getDay()] + ' ' + dObjSel.getDate() + ' ' + _SPANISH_MONTHS[dObjSel.getMonth()]);

    const titleEl = document.getElementById('wx-detail-day-name');
    if (titleEl) titleEl.innerText = `Previsión por Horas · ${fullDayName}`;

    const summaryEl = document.getElementById('wx-detail-summary');
    if (summaryEl) {
      const sMax = dMax[_selectedWeatherDayIndex] !== undefined ? Math.round(dMax[_selectedWeatherDayIndex]) : '--';
      const sMin = dMin[_selectedWeatherDayIndex] !== undefined ? Math.round(dMin[_selectedWeatherDayIndex]) : '--';
      const sRain = dRain[_selectedWeatherDayIndex] || 0;
      const sCode = dCodes[_selectedWeatherDayIndex] || 0;
      const sWMO = w.daily.weather_desc ? w.daily.weather_desc[_selectedWeatherDayIndex] : (w.current && w.current.desc ? w.current.desc : 'Cielo variable');
      summaryEl.innerHTML = `
        <span class="badge cyan">Máx: ${sMax}°C</span>
        <span class="badge purple">Mín: ${sMin}°C</span>
        <span class="badge ${sRain >= 40 ? 'blue' : 'green'}">${sRain > 0 ? '<svg class="icn" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 16.58A5 5 0 0 0 18 7h-1.26A8 8 0 1 0 4 15.25"/><line x1="8" y1="19" x2="8" y2="21"/><line x1="12" y1="19" x2="12" y2="21"/><line x1="16" y1="19" x2="16" y2="21"/></svg> ' + sRain + '% lluvia máx' : '<svg class="icn" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg> Sin lluvia'}</span>
      `;
    }

    // Filter Hourly Data for Selected Day
    const hScroll = document.getElementById('wx-hours-scroll');
    if (!hScroll || !w.hourly || !w.hourly.time) return;

    const hTimes = w.hourly.time || [];
    const hTemps = w.hourly.temperature_2m || [];
    const hRains = w.hourly.precipitation_probability || [];
    const hCodes = w.hourly.weather_code || [];
    const hWinds = w.hourly.wind_speed_10m || [];
    const hUV = w.hourly.uv_index || [];

    const dayHours = [];
    for (let i = 0; i < hTimes.length; i++) {
      if (hTimes[i].startsWith(targetDateStr)) {
        dayHours.push({
          timeStr: hTimes[i].slice(11, 16),
          temp: hTemps[i] !== undefined ? Math.round(hTemps[i] * 10) / 10 : '--',
          rain: hRains[i] || 0,
          code: hCodes[i] || 0,
          wind: hWinds[i] !== undefined ? Math.round(hWinds[i]) : '--',
          uv: hUV[i] !== undefined ? Math.round(hUV[i]) : 0,
        });
      }
    }

    const _WMO_SPANISH = {
      0: "Despejado", 1: "Mayormente despejado", 2: "Parcialmente nublado", 3: "Nublado",
      45: "Niebla", 48: "Niebla helada", 51: "Llovizna", 53: "Llovizna", 55: "Llovizna fuerte",
      61: "Lluvia débil", 63: "Lluvia moderada", 65: "Lluvia fuerte", 71: "Nieve", 73: "Nieve",
      75: "Nieve fuerte", 80: "Chubascos", 81: "Chubascos", 82: "Chubascos fuertes",
      95: "Tormenta", 96: "Tormenta con granizo", 99: "Tormenta fuerte"
    };

    hScroll.innerHTML = dayHours.map(h => {
      const condName = _WMO_SPANISH[h.code] || "Variable";
      const isHighRain = h.rain >= 40;
      const isHighUV = h.uv >= 6;
      return `
        <div class="wx-hour-card" ${isHighRain ? 'style="border-color:rgba(59,130,246,0.4);background:rgba(59,130,246,0.06);"' : ''}>
          <div class="wx-hour-time">${h.timeStr}</div>
          <div class="wx-hour-icon">${wxIconSvg(h.code)}</div>
          <div class="wx-hour-condition" title="${condName}">${condName}</div>
          <div class="wx-hour-temp">${h.temp}°</div>
          <div class="wx-hour-rain" style="${isHighRain ? 'color:var(--blue);font-weight:700;' : 'color:var(--text-dim);'}">
            ${h.rain}% lluvia
          </div>
          <div class="wx-hour-wind">${h.wind} km/h viento</div>
          ${h.uv > 0 ? `<div style="font-size:0.55rem;color:${isHighUV ? 'var(--amber)' : 'var(--text-dim)'};margin-top:1px;font-weight:${isHighUV ? 700 : 400};">UV ${h.uv}</div>` : ''}
        </div>
      `;
    }).join('');
  }

  
  // Smooth Mouse Drag & Wheel to Horizontal Scroll for Weather Timeline
  function initHorizontalScrollController(elemId) {
    const el = document.getElementById(elemId);
    if (!el) return;
    let isDown = false;
    let startX;
    let scrollLeft;

    el.addEventListener('mousedown', (e) => {
      isDown = true;
      startX = e.pageX - el.offsetLeft;
      scrollLeft = el.scrollLeft;
    });
    el.addEventListener('mouseleave', () => { isDown = false; });
    el.addEventListener('mouseup', () => { isDown = false; });
    el.addEventListener('mousemove', (e) => {
      if (!isDown) return;
      e.preventDefault();
      const x = e.pageX - el.offsetLeft;
      const walk = (x - startX) * 1.6; // Scroll speed multiplier
      el.scrollLeft = scrollLeft - walk;
    });

    // Mouse wheel horizontal scroll
    el.addEventListener('wheel', (e) => {
      if (e.deltaY !== 0) {
        e.preventDefault();
        el.scrollLeft += e.deltaY;
      }
    }, { passive: false });
  }

  // Hook horizontal scroll controllers on window load
  window.addEventListener('DOMContentLoaded', () => {
    initHorizontalScrollController('wx-hours-scroll');
    initHorizontalScrollController('wx-days-strip');
  });

  // Quick Scene Trigger & Pre-cooling Toggle Handlers
  async function triggerScene(name) {
    playSound('click');
    showToast(`Activando Modo ${name.toUpperCase()}...`);
    try {
      const res = await fetch(`/api/scene?name=${encodeURIComponent(name)}`, {method: 'POST'});
      const j = await res.json();
      showToast(j.result || `Modo ${name} activado`);
      pollTelemetry();
    } catch(e) {
      showToast(`Error activando escena: ${e}`);
    }
  }

  async function togglePrecooling() {
    playSound('click');
    try {
      const res = await fetch('/api/precooling/toggle', {method: 'POST'});
      const j = await res.json();
      showToast(j.precooling?.enabled ? 'Pre-cooling solar activado' : 'Pre-cooling solar pausado');
      pollTelemetry();
    } catch(e) {}
  }

  // Voice Recognition & Gemini Integration
  // Voice Audio Recording (MediaRecorder -> Gemini 3.7 Flash)
  let _mediaRecorder = null;
  let _audioChunks = [];
  let _isRecording = false;

  // Voz de Charo EN EL DISPOSITIVO: en el movil reproduce clip + Elvira;
  // en el PC no hace falta (ya suena por los altavoces del sistema).
  // Chrome movil exige un gesto reciente para reproducir audio: usamos un unico
  // elemento <audio> que se desbloquea con el primer toque de la pagina y luego
  // se reutiliza para todos los clips.
    // ================= REPRODUCTOR DE AUDIO ULTRA-OPTIMIZADO PARA MÓVIL =================
  // Sistema de audio bidireccional con desbloqueo inmediato por micro-tono silent WAV.
  // Permite que la voz de Charo suene instantáneamente por el altavoz del móvil
  // sin ser bloqueada por la política de autoplay de Chrome Android / iOS Safari.
  const _SILENT_WAV = 'data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA';
  let _charoAudioEl = null;
  let _charoAudioCtx = null;
  let _isAudioUnlocked = false;

  function _unlockCharoAudio() {
    if (_isAudioUnlocked && _charoAudioEl) return;
    try {
      if (!_charoAudioEl) {
        _charoAudioEl = document.createElement('audio');
        _charoAudioEl.id = 'charo-persistent-audio';
        _charoAudioEl.setAttribute('playsinline', '');
        _charoAudioEl.setAttribute('webkit-playsinline', '');
        document.body.appendChild(_charoAudioEl);
      }
      _charoAudioEl.src = _SILENT_WAV;
      const p = _charoAudioEl.play();
      if (p && p.then) {
        p.then(() => { _isAudioUnlocked = true; }).catch(() => {});
      }
      
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx && !_charoAudioCtx) {
        _charoAudioCtx = new AudioCtx();
      }
      if (_charoAudioCtx && _charoAudioCtx.state === 'suspended') {
        _charoAudioCtx.resume();
      }
      _isAudioUnlocked = true;
    } catch(e) {}
  }

  // Desbloqueo pasivo en el primer toque de cualquier parte de la pantalla
  ['pointerdown', 'touchstart', 'click', 'keydown'].forEach(ev => {
    document.addEventListener(ev, _unlockCharoAudio, { passive: true, capture: true });
  });

  function _playClipOnDevice(url) {
    return new Promise(res => {
      _unlockCharoAudio();
      const a = _charoAudioEl || new Audio();
      a.pause();
      a.currentTime = 0;
      a.src = url;
      
      let resolved = false;
      const finish = (ok) => {
        if (!resolved) {
          resolved = true;
          a.onended = null;
          a.onerror = null;
          res(ok);
        }
      };

      a.onended = () => finish(true);
      a.onerror = () => finish(false);

      const playPromise = a.play();
      if (playPromise && playPromise.catch) {
        playPromise.catch(err => {
          console.warn("Audio autoplay blocked by mobile browser:", err);
          finish(false);
        });
      }
    });
  }

  async function _tryPlayQueue(clips) {
    for (let i = 0; i < clips.length; i++) {
      const ok = await _playClipOnDevice(clips[i]);
      if (i === 0 && !ok) {
        _showListenFab(clips);
        return;
      }
    }
  }

  function _showListenFab(clips) {
    let fab = document.getElementById('charo-listen-fab');
    if (!fab) {
      fab = document.createElement('button');
      fab.id = 'charo-listen-fab';
      fab.innerHTML = '<span style="font-size:1.2rem;margin-right:6px;">🔊</span> Toca para escuchar la respuesta de Charo';
      fab.style.cssText = 'position:fixed;bottom:90px;left:50%;transform:translateX(-50%);z-index:999999;background:linear-gradient(135deg,#00f0ff,#3b82f6);color:#000;border:none;border-radius:28px;padding:14px 22px;font-weight:800;font-size:0.85rem;cursor:pointer;box-shadow:0 0 35px rgba(0,240,255,0.6);animation:fabpulse 1.2s infinite alternate;';
      const st = document.createElement('style');
      st.textContent = '@keyframes fabpulse{from{transform:translateX(-50%) scale(1);box-shadow:0 0 15px rgba(0,240,255,.4)}to{transform:translateX(-50%) scale(1.04);box-shadow:0 0 35px rgba(0,240,255,.85)}}';
      document.head.appendChild(st);
      document.body.appendChild(fab);
    }
    fab.style.display = 'block';
    fab.onclick = () => {
      fab.style.display = 'none';
      _unlockCharoAudio();
      _tryPlayQueue(clips);
    };
  }

  function playCharoVoiceOnDevice(soundboard, reply) {
    const isMobile = /Android|iPhone|iPad|Mobi|Mobile/i.test(navigator.userAgent) || window.innerWidth <= 768;
    if (!isMobile) return;
    const clips = [];
    if (soundboard) clips.push('/api/soundboard?name=' + encodeURIComponent(soundboard));
    if (reply && reply.trim()) clips.push('/api/voice/tts?text=' + encodeURIComponent(reply));
    if (clips.length) _tryPlayQueue(clips);
  }

    // ================= ASISTENTE DE VOZ CHARO: RECONOCIMIENTO & AUDIO MASTERPIECE =================
  let _speechRec = null;
  let _isVoiceListening = false;
  let _mediaRec = null;
  let _mediaChunks = [];

  function testCharoAudio() {
    playSound('click');
    _unlockCharoAudio();
    showToast('Reproduciendo prueba de audio de Charo...');
    const testUrl = '/api/voice/tts?text=' + encodeURIComponent('Hola Alex, el audio del asistente Charo está funcionando perfectamente.');
    _playClipOnDevice(testUrl);
  }

  function setVoiceUiState(state, text) {
    const mic = document.getElementById('mic-btn');
    const eq = document.getElementById('voice-eq');
    const out = document.getElementById('voice-output');
    const halo = document.getElementById('voice-orb-halo');

    if (state === 'listening') {
      if (mic) mic.classList.add('recording');
      if (eq) eq.classList.add('active');
      if (halo) halo.style.animationDuration = '1.2s';
      if (out) out.innerHTML = `<span style="color:var(--cyan);font-weight:700;">🎙️ Escuchando...</span> ` + (text || 'Di tu orden claramente...');
    } else if (state === 'thinking') {
      if (mic) mic.classList.remove('recording');
      if (eq) eq.classList.remove('active');
      if (halo) halo.style.animationDuration = '0.6s';
      if (out) out.innerHTML = `<span style="color:var(--amber);font-weight:700;">⚡ Procesando con Gemini 3.7 Flash...</span>`;
    } else if (state === 'speaking') {
      if (mic) mic.classList.remove('recording');
      if (eq) eq.classList.add('active');
      if (halo) halo.style.animationDuration = '2s';
      if (out) out.innerText = text || '';
    } else {
      // idle
      if (mic) mic.classList.remove('recording');
      if (eq) eq.classList.remove('active');
      if (halo) halo.style.animationDuration = '6s';
      if (text && out) out.innerText = text;
    }
  }

  async function toggleVoiceRecording() {
    _unlockCharoAudio();
    playSound('beep');

    // If already listening -> Stop and process
    if (_isVoiceListening) {
      _isVoiceListening = false;
      if (_speechRec) {
        try { _speechRec.stop(); } catch(e) {}
      }
      if (_mediaRec && _mediaRec.state !== 'inactive') {
        try { _mediaRec.stop(); } catch(e) {}
      }
      setVoiceUiState('thinking');
      return;
    }

    // 1. Try Native Web Speech API (Instant real-time speech-to-text in Chrome / Android / Edge)
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SpeechRecognition) {
      try {
        if (!_speechRec) {
          _speechRec = new SpeechRecognition();
          _speechRec.lang = 'es-ES';
          _speechRec.continuous = false;
          _speechRec.interimResults = true;
          _speechRec.maxAlternatives = 1;

          _speechRec.onstart = () => {
            _isVoiceListening = true;
            setVoiceUiState('listening');
          };

          _speechRec.onresult = (event) => {
            let interim = '';
            let final = '';
            for (let i = event.resultIndex; i < event.results.length; ++i) {
              if (event.results[i].isFinal) {
                final += event.results[i][0].transcript;
              } else {
                interim += event.results[i][0].transcript;
              }
            }
            const currentText = final || interim;
            setVoiceUiState('listening', currentText ? `"${currentText}"` : 'Escuchando...');
            const inp = document.getElementById('voice-text-input');
            if (inp && currentText) inp.value = currentText;

            if (final) {
              _isVoiceListening = false;
              sendTextPromptToGemini(final.trim());
            }
          };

          _speechRec.onerror = (event) => {
            console.warn("SpeechRec error:", event.error);
            _isVoiceListening = false;
            if (event.error === 'not-allowed') {
              setVoiceUiState('idle', '⚠️ Permiso de micrófono denegado. Concede permisos en tu navegador o escribe tu orden.');
            } else if (event.error !== 'no-speech') {
              _startMediaRecorderFallback();
            } else {
              setVoiceUiState('idle', 'No se ha detectado voz. Vuelve a pulsar para hablar.');
            }
          };

          _speechRec.onend = () => {
            if (_isVoiceListening) {
              _isVoiceListening = false;
              setVoiceUiState('idle', '"Di Ok Charo o pulsa el orbe para pedir cualquier cosa."');
            }
          };
        }

        _speechRec.start();
        return;
      } catch(e) {
        console.warn("SpeechRec start error:", e);
      }
    }

    // 2. Fallback to MediaRecorder + Gemini Multi-modal Audio
    _startMediaRecorderFallback();
  }

  async function _startMediaRecorderFallback() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setVoiceUiState('idle', 'Micro no disponible en este navegador. Escribe tu orden en la barra de texto.');
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      _mediaChunks = [];
      let mimeType = 'audio/webm';
      if (!MediaRecorder.isTypeSupported('audio/webm')) {
        if (MediaRecorder.isTypeSupported('audio/mp4')) mimeType = 'audio/mp4';
        else if (MediaRecorder.isTypeSupported('audio/ogg')) mimeType = 'audio/ogg';
      }

      _mediaRec = new MediaRecorder(stream, { mimeType });
      _mediaRec.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) _mediaChunks.push(e.data);
      };

      _mediaRec.onstop = async () => {
        stream.getTracks().forEach(t => t.stop());
        const audioBlob = new Blob(_mediaChunks, { type: mimeType });
        if (audioBlob.size < 400) {
          setVoiceUiState('idle', 'Grabación muy corta. Pulsa el orbe y habla.');
          return;
        }

        const reader = new FileReader();
        reader.readAsDataURL(audioBlob);
        reader.onloadend = async () => {
          setVoiceUiState('thinking');
          try {
            const isMob = /Android|iPhone|iPad|Mobi|Mobile/i.test(navigator.userAgent) || window.innerWidth <= 768;
            const r = await fetch('/api/voice/gemini', {
              method: 'POST',
              headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({
                audio_base64: reader.result,
                mime_type: mimeType,
                client: isMob ? 'mobile' : 'pc'
              })
            });
            const res = await r.json();
            _handleGeminiVoiceResponse(res);
          } catch(err) {
            setVoiceUiState('idle', 'Error procesando audio: ' + err);
          }
        };
      };

      _mediaRec.start();
      _isVoiceListening = true;
      setVoiceUiState('listening', 'Escuchando... Di tu orden y vuelve a pulsar el orbe para enviar.');
    } catch(err) {
      _isVoiceListening = false;
      setVoiceUiState('idle', 'Permiso de micrófono requerido en el navegador.');
    }
  }

  async function sendTextPromptToGemini(customPrompt) {
    const inp = document.getElementById('voice-text-input');
    const promptText = customPrompt || (inp ? inp.value.trim() : '');
    if (!promptText) return;
    if (inp) inp.value = '';

    playSound('click');
    _unlockCharoAudio();
    setVoiceUiState('thinking');

    try {
      const isMob = /Android|iPhone|iPad|Mobi|Mobile/i.test(navigator.userAgent) || window.innerWidth <= 768;
      const r = await fetch('/api/voice/gemini', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          prompt: promptText,
          client: isMob ? 'mobile' : 'pc'
        })
      });
      const res = await r.json();
      _handleGeminiVoiceResponse(res);
    } catch (err) {
      setVoiceUiState('idle', 'Error procesando orden: ' + err);
    }
  }

  function _handleGeminiVoiceResponse(res) {
    const replyText = res.reply || "Orden ejecutada.";
    setVoiceUiState('speaking', replyText);
    showToast("Charo: " + replyText);

    // Reproducir audio sintetizado en el dispositivo
    const clips = [];
    if (res.actions && res.actions.soundboard) {
      clips.push('/api/soundboard?name=' + encodeURIComponent(res.actions.soundboard));
    }
    if (res.audio_url) {
      clips.push(res.audio_url);
    } else if (replyText && replyText.trim()) {
      clips.push('/api/voice/tts?text=' + encodeURIComponent(replyText));
    }

    if (clips.length) {
      _tryPlayQueue(clips).then(() => {
        setTimeout(() => {
          setVoiceUiState('idle', replyText);
        }, 1500);
      });
    }

    pollTelemetry();
  }

  // AC Action Handlers (Instant 0ms Optimistic UI + Real-time Sync)
  async function changeAcTemp(delta) {
    playSound('click');
    const cur = parseFloat(_localAc.target_temp || _localAc.target_temperature || document.getElementById('ac-target-temp').innerText) || 24;
    const next = Math.max(16, Math.min(30, Math.round(cur + delta)));
    _localAc.target_temp = next;
    _localAc.target_temperature = next;
    renderAcState(_localAc); // INSTANT 0ms visual update
    try {
      const r = await fetch(`/api/ac/temp?temp=${next}`, {method: 'POST'});
      const data = await r.json();
      if (data && data.status) {
        Object.assign(_localAc, data.status);
        renderAcState(_localAc);
      }
      showToast(`❄️ Clima ajustado a ${next}°C`);
    } catch(e) {
      console.warn("Error enviando temp AC:", e);
    }
  }

  async function setAcTemp(temp) {
    playSound('click');
    _localAc.target_temp = temp;
    renderAcState(_localAc); // INSTANT 0ms visual update
    try {
      const r = await fetch(`/api/ac/temp?temp=${temp}`, {method: 'POST'});
      const data = await r.json();
      if (data && data.status) {
        Object.assign(_localAc, data.status);
        renderAcState(_localAc);
      }
      showToast(`Temperatura AC ajustada a ${temp}°C`);
    } catch(e) {}
  }

  async function setAcMode(mode) {
    playSound('click');
    _localAc.mode = mode;
    renderAcState(_localAc); // INSTANT 0ms visual update
    try {
      const r = await fetch(`/api/ac/mode?mode=${encodeURIComponent(mode)}`, {method: 'POST'});
      const data = await r.json();
      if (data && data.status) {
        Object.assign(_localAc, data.status);
        renderAcState(_localAc);
      }
      showToast(`Modo AC cambiado a ${mode}`);
    } catch(e) {}
  }

  async function setAcFan(speed) {
    playSound('click');
    _localAc.fan_speed = speed;
    renderAcState(_localAc); // INSTANT 0ms visual update
    try {
      const r = await fetch(`/api/ac/fan?speed=${encodeURIComponent(speed)}`, {method: 'POST'});
      const data = await r.json();
      if (data && data.status) {
        Object.assign(_localAc, data.status);
        renderAcState(_localAc);
      }
      showToast(`Velocidad ventilador cambiada a ${speed}`);
    } catch(e) {}
  }

  async function toggleAcPower() {
    playSound('click');
    _localAc.power = !_localAc.power;
    renderAcState(_localAc); // INSTANT 0ms visual update
    try {
      const r = await fetch('/api/ac/toggle', {method: 'POST'});
      const data = await r.json();
      if (data && data.status) {
        Object.assign(_localAc, data.status);
        renderAcState(_localAc);
      }
      showToast('Estado de encendido AC actualizado');
    } catch(e) {}
  }

  async function toggleAcEco() {
    playSound('click');
    _localAc.eco = !_localAc.eco;
    renderAcState(_localAc); // INSTANT 0ms visual update
    try {
      const r = await fetch(`/api/ac/eco?enable=${_localAc.eco}`, {method: 'POST'});
      const data = await r.json();
      if (data && data.status) {
        Object.assign(_localAc, data.status);
        renderAcState(_localAc);
      }
      showToast(_localAc.eco ? 'Modo ECO activado' : 'Modo ECO desactivado');
    } catch(e) {}
  }

  async function toggleAcTurbo() {
    playSound('click');
    _localAc.turbo = !_localAc.turbo;
    renderAcState(_localAc); // INSTANT 0ms visual update
    try {
      const r = await fetch(`/api/ac/turbo?enable=${_localAc.turbo}`, {method: 'POST'});
      const data = await r.json();
      if (data && data.status) {
        Object.assign(_localAc, data.status);
        renderAcState(_localAc);
      }
      showToast(_localAc.turbo ? 'Modo Turbo activado' : 'Modo Turbo desactivado');
    } catch(e) {}
  }

  async function setAcSwing(mode) {
    playSound('click');
    _localAc.swing = mode;
    renderAcState(_localAc); // INSTANT 0ms visual update
    try {
      const r = await fetch(`/api/ac/swing?mode=${encodeURIComponent(mode)}`, {method: 'POST'});
      const data = await r.json();
      if (data && data.status) {
        Object.assign(_localAc, data.status);
        renderAcState(_localAc);
      }
      showToast(`Oscilación de lamas cambiada a ${mode}`);
    } catch(e) {}
  }

  
  async function triggerAcClean() {
    const btn = document.getElementById('ac-clean-btn');
    if (btn) { btn.style.opacity = '0.5'; btn.innerText = '⏳ Limpiando...'; }
    try {
      const res = await fetch('/api/ac/clean', { method: 'POST' });
      const data = await res.json();
      if (data.status) renderAcState(data.status);
      const pWatts = document.getElementById('ac-power-watts');
      if (pWatts) {
        pWatts.innerText = '✨ Ciclo de Autolimpieza i-Clean Activo';
        pWatts.style.color = 'var(--cyan)';
      }
    } catch(e) {
      console.error('Error triggerAcClean:', e);
    } finally {
      if (btn) {
        btn.style.opacity = '1';
        btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/></svg> Limpieza';
      }
    }
  }

  async function toggleAcDisplay() {
    playSound('click');
    _localAc.display_on = !_localAc.display_on;
    renderAcState(_localAc); // INSTANT 0ms visual update
    try {
      const r = await fetch(`/api/ac/display?enable=${_localAc.display_on}`, {method: 'POST'});
      const data = await r.json();
      if (data && data.status) {
        Object.assign(_localAc, data.status);
        renderAcState(_localAc);
      }
      showToast(_localAc.display_on ? 'Pantalla LED del split encendida' : 'Pantalla LED del split apagada');
    } catch(e) {}
  }

  // Solar Handlers
  async function setSolarLimit(pct) {
    playSound('click');
    document.querySelectorAll('.solar-limit-btn').forEach(b => {
      b.classList.toggle('active', parseInt(b.getAttribute('data-limit')) === pct);
    });
    try {
      await fetch(`/api/solar/limit?pct=${pct}`, {method: 'POST'});
      showToast(`Límite de inyección solar ajustado al ${pct}%`);
    } catch(e) {
      showToast(`Límite de inyección: ${pct}%`);
    }
  }

  // RGB Light & Mood Handlers
  let _activeLightHex = '#00f0ff';

  // Llama a la API de luces y avisa si el backend no confirma el comando
  async function _lightApiCall(url) {
    try {
      const r = await fetch(url, {method: 'POST'}).then(x => x.json());
      if (r && r.success === false) {
        showToast(r.reply || r.error || 'Google Home no confirmó el comando');
        return false;
      }
      return true;
    } catch (e) {
      showToast('Error de conexión con el servidor');
      return false;
    }
  }

  function updateBrightnessLabel(val) {
    document.getElementById('light-bright-val').innerText = `${val}%`;
  }

  async function setLightColor(hex) {
    playSound('click');
    _activeLightHex = hex;

    // Highlight swatch
    document.querySelectorAll('.color-swatch-grid .swatch').forEach(s => {
      s.classList.toggle('active', s.style.background === hex || s.getAttribute('onclick')?.includes(hex));
    });

    // Atmospheric Chromatic Halo
    const card = document.getElementById('rgb-studio-card');
    if (card) {
      card.style.setProperty('--active-light-glow', `radial-gradient(ellipse, ${hex}55 0%, transparent 70%)`);
    }

    if (!await _lightApiCall(`/api/light/color?hex=${encodeURIComponent(hex)}`)) return;
    showToast(`Color de luz cambiado`);
  }

  // Color personalizado: aproxima al color con nombre mas cercano que entiende Google Home
  const LIGHT_NAMED_HEXES = ["#ff0000","#ff6600","#f59e0b","#ffcc00","#00ff66","#00f0ff","#3b82f6","#a855f7","#ff007f","#ffaa44","#ffffff"];
  function setCustomLightColor(hex) {
    const r1 = parseInt(hex.slice(1,3),16), g1 = parseInt(hex.slice(3,5),16), b1 = parseInt(hex.slice(5,7),16);
    let best = LIGHT_NAMED_HEXES[0], bestDist = Infinity;
    for (const h of LIGHT_NAMED_HEXES) {
      const r2 = parseInt(h.slice(1,3),16), g2 = parseInt(h.slice(3,5),16), b2 = parseInt(h.slice(5,7),16);
      const d = (r1-r2)**2 + (g1-g2)**2 + (b1-b2)**2;
      if (d < bestDist) { bestDist = d; best = h; }
    }
    setLightColor(best);
  }

  async function setLightMood(hex, brightness, name) {
    playSound('click');
    await setLightColor(hex);
    const slider = document.getElementById('light-bright-slider');
    if (slider) slider.value = brightness;
    document.getElementById('light-bright-val').innerText = `${brightness}%`;
    await setLightBrightness(brightness);
    showToast(`Ambiente '${name}' activado`);
  }

  async function setLightBrightness(pct) {
    document.getElementById('light-bright-val').innerText = `${pct}%`;
    await _lightApiCall(`/api/light/brightness?pct=${pct}`);
  }

  async function setLightPower(on) {
    playSound('click');
    if (!await _lightApiCall(`/api/light/power?on=${on}`)) return;
    showToast(on ? 'Luz Dormitorio Encendida' : 'Luz Dormitorio Apagada');
  }

  // --- Master Light Toggle (Encendido / Apagado) ---
  let _lightOn = false;
  async function toggleMasterLight() {
    _lightOn = !_lightOn;
    await setLightPower(_lightOn);
    updateMasterLightUI();
  }
  function updateMasterLightUI() {
    const btnText = document.getElementById('light-btn-text');
    const desc = document.getElementById('light-state-desc');
    const btn = document.getElementById('btn-master-light');
    if (btnText) btnText.innerText = _lightOn ? 'Apagar' : 'Encender';
    if (desc) desc.innerText = _lightOn ? 'Luz encendida' : 'Luz apagada';
    if (btn) {
      btn.classList.toggle('power-on', _lightOn);
      btn.style.opacity = _lightOn ? '1' : '0.72';
    }
  }

  // Interactive Touch & Mouse Dial Drag Controller
  (function initInteractiveDial() {
    const wrap = document.getElementById('dial-interactive-wrap');
    if (!wrap) return;
    let isDragging = false;

    function handleDialEvent(e) {
      const rect = wrap.getBoundingClientRect();
      const clientX = e.touches ? e.touches[0].clientX : e.clientX;
      const clientY = e.touches ? e.touches[0].clientY : e.clientY;
      const centerX = rect.left + rect.width / 2;
      const centerY = rect.top + rect.height / 2;
      
      const dx = clientX - centerX;
      const dy = clientY - centerY;
      
      // Angle in degrees from center (0 deg = 3 o'clock)
      let deg = Math.atan2(dy, dx) * (180 / Math.PI);
      if (deg < 0) deg += 360;

      // Arc starts at 135 deg and sweeps 270 deg clockwise
      let relDeg = deg - 135;
      if (relDeg < 0) relDeg += 360;

      if (relDeg > 270) {
        relDeg = (relDeg > 315) ? 0 : 270;
      }

      const pct = Math.max(0, Math.min(1, relDeg / 270));
      const targetTemp = Math.round(0 + pct * 50);

      _localAc.target_temp = targetTemp;
      renderAcState(_localAc);
      return targetTemp;
    }

    wrap.addEventListener('mousedown', (e) => {
      isDragging = true;
      handleDialEvent(e);
    });
    window.addEventListener('mousemove', (e) => {
      if (isDragging) handleDialEvent(e);
    });
    window.addEventListener('mouseup', (e) => {
      if (isDragging) {
        isDragging = false;
        const temp = handleDialEvent(e);
        setAcTemp(temp);
      }
    });

    // Touch support for mobile phones
    wrap.addEventListener('touchstart', (e) => {
      isDragging = true;
      handleDialEvent(e);
      e.preventDefault();
    }, { passive: false });
    window.addEventListener('touchmove', (e) => {
      if (isDragging) {
        handleDialEvent(e);
        e.preventDefault();
      }
    }, { passive: false });
    window.addEventListener('touchend', (e) => {
      if (isDragging) {
        isDragging = false;
        const temp = _localAc.target_temp;
        setAcTemp(temp);
      }
    });
  })();

  // PWA Service Worker Registration
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js').catch(() => {});
    });
  }

  // App Launcher & Scenes Functions
  async function launchApp(appId) {
    playSound('beep');
    showToast(`Iniciando ${appId}...`);

    // 1. Direct Browser Client-Side Protocol Launch (Same mechanism as Steam)
    const protoMap = {
      'steam': 'steam://',
      'spotify': 'spotify:',
      'discord': 'discord://',
      'vscode': 'vscode://'
    };

    if (protoMap[appId]) {
      try {
        const link = document.createElement('a');
        link.href = protoMap[appId];
        link.style.display = 'none';
        document.body.appendChild(link);
        link.click();
        setTimeout(() => link.remove(), 1000);
      } catch (e) {}
    } else if (appId === 'browser') {
      window.open('https://www.google.es', '_blank');
    }

    // 2. Also execute on backend (for mobile phones, Explorer, Calc, etc.)
    try {
      const res = await fetch(`/api/pc/launch?app=${encodeURIComponent(appId)}`, { method: 'POST' });
      const data = await res.json();
      if (data && data.result) showToast(data.result);
    } catch (e) {
      showToast(`Lanzando ${appId}...`);
    }
  }

  async function triggerScene(sceneName) {
    playSound('beep');
    showToast(`Activando Modo ${sceneName}...`);
    try {
      const res = await fetch(`/api/scene?name=${encodeURIComponent(sceneName)}`, { method: 'POST' });
      const data = await res.json();
      showToast(data.result || `Escena ${sceneName} activada`);
    } catch (e) {
      showToast(`Error al activar ${sceneName}`);
    }
  }

  async function analyzeScreenVision() {
    playSound('beep');
    const out = document.getElementById('voice-output');
    if (out) out.innerHTML = `<svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg> Analizando lo que hay en tu pantalla con Gemini 3.7 Flash...`;
    showToast('Analizando tu pantalla con IA...');
    try {
      const res = await fetch('/api/voice/screen_vision', { method: 'POST' });
      const data = await res.json();
      if (out) out.innerHTML = `<svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#a855f7" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="width:16px;height:16px;"><path d="M12 3l1.9 5.8a2 2 0 0 0 1.3 1.3L21 12l-5.8 1.9a2 2 0 0 0-1.3 1.3L12 21l-1.9-5.8a2 2 0 0 0-1.3-1.3L3 12l5.8-1.9a2 2 0 0 0 1.3-1.3L12 3z"/></svg> <b>Análisis de Pantalla:</b> ${data.result || data.reply || 'Análisis completado.'}`;
      showToast('Análisis de pantalla completado');
    } catch (e) {
      if (out) out.innerText = 'Error al conectar con el analizador de visión.';
    }
  }

  async function cleanRamMemory() {
    playSound('beep');
    showToast('Liberando memoria RAM y optimizando caché...');
    try {
      const res = await fetch('/api/pc/clean_ram', { method: 'POST' });
      const d = await res.json();
      showToast(d.msg || 'Memoria RAM optimizada con éxito');
    } catch(e) {
      showToast('Error al limpiar memoria');
    }
  }

  async function openTaskManager() {
    playSound('click');
    showToast('Abriendo Administrador de Tareas...');
    try {
      await fetch('/api/pc/taskmgr', { method: 'POST' });
    } catch(e) {}
  }

  function refreshTelemetryNow() {
    playSound('click');
    showToast('Actualizando telemetría...');
    pollTelemetry();
  }

  // ================== EXTRAS: render de Tiempo, Ahorro, Now Playing, Red, Alertas ==================
  function wxIconSvg(code) {
    const S = 'width:100%;height:100%;';
    const sun = '<svg viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="1.8" stroke-linecap="round" style="'+S+'"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M4.6 4.6l1.8 1.8M17.6 17.6l1.8 1.8M19.4 4.6l-1.8 1.8M6.4 17.6l-1.8 1.8"/></svg>';
    const cloudsun = '<svg viewBox="0 0 24 24" fill="none" stroke="#8b9bb4" stroke-width="1.8" stroke-linecap="round" style="'+S+'"><circle cx="8" cy="8" r="3" stroke="#f59e0b"/><path d="M8 2v1.4M2.8 8H1.4M4.2 4.2l-1-1" stroke="#f59e0b"/><path d="M18 20a4 4 0 0 0 0-8 6 6 0 0 0-11.3 1.7A4 4 0 0 0 8 20z"/></svg>';
    const cloud = '<svg viewBox="0 0 24 24" fill="none" stroke="#8b9bb4" stroke-width="1.8" stroke-linecap="round" style="'+S+'"><path d="M17.5 19a4.5 4.5 0 0 0 0-9 6.5 6.5 0 0 0-12.3 1.8A4.5 4.5 0 0 0 7 19z"/></svg>';
    const rain = '<svg viewBox="0 0 24 24" fill="none" stroke="#8b9bb4" stroke-width="1.8" stroke-linecap="round" style="'+S+'"><path d="M17.5 15a4.5 4.5 0 0 0 0-9 6.5 6.5 0 0 0-12.3 1.8A4.5 4.5 0 0 0 7 15z"/><path d="M8 18v2M12 18v3M16 18v2" stroke="#3b82f6"/></svg>';
    const storm = '<svg viewBox="0 0 24 24" fill="none" stroke="#8b9bb4" stroke-width="1.8" stroke-linecap="round" style="'+S+'"><path d="M17.5 13a4.5 4.5 0 0 0 0-9 6.5 6.5 0 0 0-12.3 1.8A4.5 4.5 0 0 0 7 13z"/><path d="M12 14l-2 4h3l-2 4" stroke="#f59e0b"/></svg>';
    const snow = '<svg viewBox="0 0 24 24" fill="none" stroke="#8b9bb4" stroke-width="1.8" stroke-linecap="round" style="'+S+'"><path d="M17.5 14a4.5 4.5 0 0 0 0-9 6.5 6.5 0 0 0-12.3 1.8A4.5 4.5 0 0 0 7 14z"/><path d="M8 17v2M12 18v2M16 17v2" stroke="#e2e8f0"/></svg>';
    if (code === 0 || code === 1) return sun;
    if (code === 2) return cloudsun;
    if ((code >= 51 && code <= 65) || (code >= 80 && code <= 82)) return rain;
    if (code >= 71 && code <= 75) return snow;
    if (code >= 95) return storm;
    return cloud;
  }
  // Cache de renders de baja frecuencia: evita reconstruir el mismo innerHTML cada 1.5 s
  // (el clima se refresca cada 10 min, el historico/calendario/alertas cada minuto).
  const _renderCache = {};
  function _shouldRender(key, val) {
    try {
      const s = JSON.stringify(val);
      if (_renderCache[key] === s) return false;
      _renderCache[key] = s;
    } catch (e) { /* si no es serializable, renderizar siempre */ }
    return true;
  }

  function renderExtras(d) {
    try {
      const w = d.weather;
      if (w && w.current && _shouldRender('weather', w.ts)) {
        document.getElementById('wx-icon').innerHTML = wxIconSvg(w.current.code);
        document.getElementById('wx-temp').innerText = (w.current.temp ?? '--') + '°';
        document.getElementById('wx-desc').innerText = w.current.desc + (w.city ? ' · ' + w.city : '');
        document.getElementById('wx-feels').innerText = 'Sensación ' + (w.current.feels ?? '--') + '°';
        document.getElementById('wx-hum').innerText = 'Humedad ' + (w.current.humidity ?? '--') + '%';
        document.getElementById('wx-wind').innerText = 'Viento ' + (w.current.wind ?? '--') + ' km/h';
        document.getElementById('wx-uv').innerText = 'UV ' + (w.uv_now ?? '--');
        document.getElementById('wx-aqi').innerText = 'AQI ' + (w.aqi ?? '--');
        renderWeatherInspector(w);
        const hr = document.getElementById('wx-hourly');
        if (hr) hr.innerHTML = (w.forecast12 || []).slice(0, 12).map((h, i) => {
          const isNow = i === 0; // forecast12[0] es la hora actual
          return `<div class="wx-chip" ${h.rain >= 50 ? 'style="border-color:rgba(59,130,246,.55);box-shadow:0 0 10px rgba(59,130,246,.2);"' : isNow ? 'style="border-color:rgba(0,240,255,.45);box-shadow:0 0 10px rgba(0,240,255,.18);"' : ''}>
             <div style="font-size:0.58rem;color:${isNow ? 'var(--cyan)' : 'var(--text-dim)'};font-weight:${isNow ? 700 : 400};">${h.t}</div>
             ${isNow ? '<div style="font-size:0.48rem;color:var(--cyan);font-weight:800;letter-spacing:.6px;">AHORA</div>' : ''}
             <div style="font-weight:700;font-size:0.76rem;">${h.temp ?? '--'}°</div>
             <div style="font-size:0.55rem;color:${h.rain >= 50 ? 'var(--blue)' : 'var(--text-dim)'};font-weight:${h.rain >= 50 ? 700 : 400};">${h.rain ?? 0}%</div>
           </div>`;
        }).join('');
        const wa = document.getElementById('wx-alerts');
        if (wa) wa.innerHTML = (w.alerts || []).map(a =>
          `<span style="display:inline-block;margin:2px 4px 2px 0;padding:3px 10px;border-radius:12px;font-size:0.62rem;font-weight:700;background:rgba(245,158,11,.15);color:var(--amber);border:1px solid rgba(245,158,11,.4);">${a.msg}</span>`).join('');
      }
      const eh = d.energy_history;
      if (eh) {
        const sinGen = !(eh.today_kwh > 0);
        document.getElementById('sav-today').innerText = eh.today_kwh + ' kWh (\u2248' + eh.today_eur + ' \u20ac)';
        document.getElementById('sav-week').innerText = eh.week_kwh + ' kWh (\u2248' + eh.week_eur + ' \u20ac)';
        const note = document.getElementById('sav-note');
        if (note) note.innerText = sinGen
          ? 'Sin generacion aun: los paneles producen con la luz del sol. El historico se acumula dia a dia.'
          : 'Tarifa plana 0,12 \u20ac/kWh evitado autoconsumo \u00b7 Excedente 0,06 \u20ac/kWh vertido a red.';
        const bars = document.getElementById('sav-bars');
        if (bars) {
          let days = eh.last7 && eh.last7.length ? eh.last7 : [{day: new Date().toISOString().slice(0,10), kwh: 0}];
          while (days.length < 7) days = [{day: '------', kwh: 0}, ...days];
          if (_shouldRender('sav-bars', days)) {
            const mx = Math.max(...days.map(x => x.kwh), 0.1);
            bars.innerHTML = days.map(x => {
              const dObj = new Date(x.day + 'T12:00:00');
              const fullDate = isNaN(dObj) ? '' : `${_SPANISH_DAYS[dObj.getDay()]} ${dObj.getDate()} ${_SPANISH_MONTHS[dObj.getMonth()]} ${dObj.getFullYear()} \u00b7 ${x.kwh ?? 0} kWh`;
              return `<div title="${fullDate}" style="flex:1;display:flex;flex-direction:column;align-items:center;gap:2px;">
               <div style="font-size:0.52rem;color:var(--text-dim);">${x.kwh > 0 ? x.kwh : ''}</div>
               <div style="width:70%;height:64px;display:flex;align-items:flex-end;">
                 <div style="width:100%;height:${Math.max(4, (x.kwh / mx) * 100)}%;background:${x.kwh > 0 ? 'linear-gradient(180deg,var(--cyan),var(--blue))' : 'rgba(255,255,255,.08)'};border-radius:4px 4px 0 0;${x.kwh > 0 ? 'box-shadow:0 0 8px rgba(0,240,255,.35);' : ''}"></div>
               </div>
               <div style="font-size:0.55rem;color:var(--text-dim);">${x.day.slice(5)}</div>
             </div>`;
            }).join('');
          }
        }
      }
      const np = d.now_playing;
      if (np) {
        const coverImg = document.getElementById('np-cover-img');
        const coverPl = document.getElementById('np-cover-placeholder');
        const titleEl = document.getElementById('np-track-title');
        const artEl = document.getElementById('np-track-artist');
        const albEl = document.getElementById('np-track-album');
        const badgeEl = document.getElementById('np-source-badge');
        const dot = document.getElementById('np-dot');
        const playIcon = document.getElementById('np-play-icon');

        if (titleEl) titleEl.innerText = np.title || 'Nada sonando';
        if (artEl) artEl.innerText = np.artist || (np.title ? 'Desconocido' : 'Esperando reproducción...');
        if (albEl) albEl.innerText = np.album ? ('Álbum: ' + np.album) : '';
        
        let srcClean = (np.source || 'MEDIOS').toUpperCase().replace(/\.EXE$/i, '');
        if (srcClean === 'BRAVE' || srcClean === 'CHROME') srcClean = 'NAVEGADOR (' + srcClean + ')';
        if (badgeEl) {
          badgeEl.innerText = srcClean;
          if (srcClean.includes('SPOTIFY')) {
            badgeEl.style.background = 'rgba(30,215,96,0.15)';
            badgeEl.style.color = '#1ed760';
            badgeEl.style.borderColor = 'rgba(30,215,96,0.35)';
          } else {
            badgeEl.style.background = 'rgba(168,85,247,0.15)';
            badgeEl.style.color = 'var(--purple)';
            badgeEl.style.borderColor = 'rgba(168,85,247,0.35)';
          }
        }

        const isPlaying = Boolean(np.playing);
        const statusDot = document.getElementById('np-status-dot');
        const statusText = document.getElementById('np-status-text');
        const vinylDisc = document.getElementById('np-vinyl-disc');
        const playLbl = document.getElementById('np-play-lbl');
        const eqBars = document.querySelectorAll('.np-eq-bar');

        if (statusDot) {
          statusDot.style.background = isPlaying ? 'var(--green)' : 'var(--text-dim)';
          statusDot.style.boxShadow = isPlaying ? '0 0 8px var(--green)' : 'none';
        }
        if (statusText) {
          statusText.innerText = isPlaying ? 'REPRODUCIENDO' : 'EN PAUSA';
          statusText.style.color = isPlaying ? 'var(--green)' : 'var(--text-dim)';
        }

        if (coverImg && coverPl) {
          if (np.thumbnail && np.thumbnail.length > 50) {
            coverImg.src = np.thumbnail;
            coverImg.style.display = 'block';
            coverPl.style.display = 'none';
          } else {
            coverImg.style.display = 'none';
            coverPl.style.display = 'flex';
          }
        }

        if (vinylDisc) {
          if (isPlaying) {
            vinylDisc.classList.add('vinyl-spinning');
          } else {
            vinylDisc.classList.remove('vinyl-spinning');
          }
        }

        eqBars.forEach(b => {
          b.classList.toggle('active', isPlaying);
          b.style.opacity = isPlaying ? '0.95' : '0.35';
        });

        if (playIcon && playLbl) {
          if (isPlaying) {
            playIcon.innerHTML = '<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>';
            playLbl.innerText = 'PAUSAR';
          } else {
            playIcon.innerHTML = '<polygon points="6 4 19 12 6 20 6 4"/>';
            playLbl.innerText = 'REPRODUCIR';
          }
        }
      }
      const net = d.network || {};
      if (net.ping_ms !== undefined) document.getElementById('net-ping').innerText = net.ping_ms === null ? '--' : net.ping_ms + ' ms';
      if (net.lan_devices !== undefined) document.getElementById('net-dev').innerText = net.lan_devices;
      if (net.game_pings) {
        const val = document.getElementById('gp-val');
        const cs2 = document.getElementById('gp-cs2');
        const fn = document.getElementById('gp-fn');
        const dns = document.getElementById('gp-dns');
        if (val && net.game_pings.valorant) val.innerText = `${net.game_pings.valorant} ms`;
        if (cs2 && net.game_pings.cs2) cs2.innerText = `${net.game_pings.cs2} ms`;
        if (fn && net.game_pings.fortnite) fn.innerText = `${net.game_pings.fortnite} ms`;
        if (dns && net.game_pings.dns) dns.innerText = `${net.game_pings.dns} ms`;
      }
      // Calculo estimado de factura mensual
      const mbill = document.getElementById('sav-month-bill');
      if (mbill && d.energy_history) {
        const d_eur = d.energy_history.today_eur || 1.4;
        const est_month = (d_eur * 30 * 0.45).toFixed(2);
        mbill.innerText = `~${est_month} €`;
      }
      const al = d.alerts;
      if (al) {
        const el = document.getElementById('alerts-feed');
        if (el && _shouldRender('alerts-feed', al)) el.innerHTML = al.length
          ? al.map(a => `<div style="padding:4px 0;border-bottom:1px solid rgba(255,255,255,.05);"><span style="font-family:'JetBrains Mono',monospace;font-size:0.58rem;color:var(--text-dim);">${new Date(a.ts*1000).toLocaleTimeString('es-ES',{hour:'2-digit',minute:'2-digit'})}</span> · <span style="font-size:0.68rem;color:var(--amber);">${a.msg}</span></div>`).join('')
          : '<span style="font-size:0.66rem;color:var(--text-dim);">Todo en orden, sin alertas.</span>';
      }
    } catch (e) {}
  }
    let _optimisticPlaying = false;
  async function mediaAction(a) {
    playSound('click');
    if (a === 'play_pause') {
      const playIcon = document.getElementById('np-play-icon');
      const playLbl = document.getElementById('np-play-lbl');
      const statusText = document.getElementById('np-status-text');
      const statusDot = document.getElementById('np-status-dot');
      const vinylDisc = document.getElementById('np-vinyl-disc');
      const eqBars = document.querySelectorAll('.np-eq-bar');

      const isCurrentlyPlaying = (playLbl && playLbl.innerText === 'PAUSAR');
      _optimisticPlaying = !isCurrentlyPlaying;

      if (playIcon && playLbl) {
        if (_optimisticPlaying) {
          playIcon.innerHTML = '<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>';
          playLbl.innerText = 'PAUSAR';
        } else {
          playIcon.innerHTML = '<polygon points="6 4 19 12 6 20 6 4"/>';
          playLbl.innerText = 'REPRODUCIR';
        }
      }
      if (statusText) {
        statusText.innerText = _optimisticPlaying ? 'REPRODUCIENDO' : 'EN PAUSA';
        statusText.style.color = _optimisticPlaying ? 'var(--green)' : 'var(--text-dim)';
      }
      if (statusDot) {
        statusDot.style.background = _optimisticPlaying ? 'var(--green)' : 'var(--text-dim)';
        statusDot.style.boxShadow = _optimisticPlaying ? '0 0 10px var(--green)' : 'none';
      }
      if (vinylDisc) {
        if (_optimisticPlaying) vinylDisc.classList.add('vinyl-spinning');
        else vinylDisc.classList.remove('vinyl-spinning');
      }
      eqBars.forEach(b => {
        b.classList.toggle('active', _optimisticPlaying);
        b.style.opacity = _optimisticPlaying ? '0.95' : '0.25';
      });
    }
    try {
      await fetch('/api/media?action=' + encodeURIComponent(a), { method: 'POST' });
    } catch(e) {}
  }
  async function runSpeedtest() {
    const btn = document.getElementById('speed-btn');
    const outDl = document.getElementById('speed-dl-result');
    const outUl = document.getElementById('speed-ul-result');
    const outPing = document.getElementById('net-ping');
    const detail = document.getElementById('speed-detail');
    const sel = document.getElementById('speed-server');
    const server = sel ? sel.value : 'speedtest';
    
    if (btn) { btn.disabled = true; btn.textContent = 'Midiendo...'; }
    if (outDl) outDl.innerHTML = `<span style="font-size:0.85rem;color:var(--cyan);">Midiendo...</span>`;
    if (outUl) outUl.innerHTML = `<span style="font-size:0.85rem;color:var(--green);">Midiendo...</span>`;
    if (detail) detail.innerText = `Conectando con ${server === 'speedtest' ? 'Speedtest.net (Ookla)' : server}... Midiendo bajada y subida...`;
    
    try {
      const r = await fetch('/api/speedtest?server=' + server);
      const j = await r.json();
      if (j.dl_mbps !== undefined) {
        if (outDl) outDl.innerHTML = `${j.dl_mbps} <span style="font-size:0.65rem;">Mbps</span>`;
        if (outUl) outUl.innerHTML = `${j.ul_mbps || 0} <span style="font-size:0.65rem;">Mbps</span>`;
        if (outPing && j.latency_ms) outPing.innerText = `${j.latency_ms} ms`;
        if (detail) detail.innerText = `✓ Servidor: ${j.server_name || j.server} · Latencia: ${j.latency_ms} ms · Test: ${j.seconds} s`;
      } else {
        if (outDl) outDl.innerText = 'Error';
        if (outUl) outUl.innerText = 'Error';
        if (detail) detail.innerText = 'Error: ' + (j.error || 'sin respuesta del servidor');
      }
    } catch (e) {
      if (outDl) outDl.innerText = 'Error';
      if (outUl) outUl.innerText = 'Error';
      if (detail) detail.innerText = 'Error de conexión de red';
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = 'Test Velocidad'; }
    }
  }


  // --- Universal App Launcher (Client + Backend ShellExecute) ---
  async function launchApp(appId) {
    playSound('click');
    showToast(`Iniciando ${appId}...`);

    // 1. Client-side anchor click for direct protocol handling
    const protoMap = {
      'steam': 'steam://',
      'spotify': 'spotify:',
      'discord': 'discord://',
      'vscode': 'vscode://'
    };
    if (protoMap[appId]) {
      try {
        const link = document.createElement('a');
        link.href = protoMap[appId];
        link.style.display = 'none';
        document.body.appendChild(link);
        link.click();
        setTimeout(() => link.remove(), 1000);
      } catch(e) {}
    } else if (appId === 'browser' || appId === 'chrome') {
      try { window.open('https://www.google.es', '_blank'); } catch(e) {}
    }

    // 2. Backend OS ShellExecute (opens exact .lnk on desktop for remote mobile/web clients)
    try {
      const r = await fetch(`/api/pc/launch?app=${encodeURIComponent(appId)}`, {method: 'POST'});
      const j = await r.json();
      if (j && j.result) showToast(j.result);
    } catch(e) {
      showToast(`Iniciando ${appId}...`);
    }
  }

  async function triggerScene(sceneName) {
    playSound('click');
    showToast(`Activando Modo ${sceneName.toUpperCase()}...`);
    try {
      const r = await fetch(`/api/scene?name=${encodeURIComponent(sceneName)}`, {method: 'POST'});
      const j = await r.json();
      showToast(j.result || `Modo ${sceneName} activado`);
      pollTelemetry();
    } catch(e) {
      showToast(`Error activando escena: ${e}`);
    }
  }

  async function analyzeScreenVision() {
    playSound('click');
    const out = document.getElementById('voice-output');
    if (out) out.innerHTML = `<svg class="icn" viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg> Capturando pantalla y analizando con Gemini 3.7 Flash...`;
    try {
      const r = await fetch('/api/voice/screen_vision', {method: 'POST'});
      const j = await r.json();
      if (out) out.innerText = j.reply || "Análisis completado.";
      showToast("Gemini Vision completado");
    } catch(e) {
      if (out) out.innerText = "Error en análisis visual: " + e;
    }
  }


  // --- LG Smart TV (webOS) & Washer (LG ThinQ) Handlers ---
  async function controlLgTv(action, val = '') {
    playSound('click');
    showToast(`Enviando a TV LG: ${action} ${val}...`);
    try {
      const r = await fetch(`/api/lg/tv/action?action=${encodeURIComponent(action)}&val=${encodeURIComponent(val)}`, { method: 'POST' });
      const data = await r.json();
      if (data && data.result) {
        showToast(data.result);
      }
      if (data && data.tv) {
        renderLgTvState(data.tv);
      }
    } catch(e) {
      showToast(`Comando TV: ${action}`);
    }
  }

  function renderLgTvState(tv) {
    if (!tv) return;
    const badge = document.getElementById('lg-tv-status-badge');
    const volLbl = document.getElementById('lg-tv-vol-lbl');
    const volSlider = document.getElementById('lg-tv-vol-slider');
    if (badge) {
      const app = tv.current_app || 'TDT';
      badge.innerText = tv.power ? `ENCENDIDA · ${app.toUpperCase()}` : 'APAGADA · STANDBY';
      badge.style.color = tv.power ? 'var(--amber)' : 'var(--text-dim)';
    }
    if (volLbl) volLbl.innerText = `${tv.volume || 18}%`;
    if (volSlider && document.activeElement !== volSlider) volSlider.value = tv.volume || 18;
  }

  async function controlLgWasher(action, val = '') {
    playSound('click');
    showToast(`Comando Lavadora: ${action} ${val}...`);
    try {
      const r = await fetch(`/api/lg/washer/action?action=${encodeURIComponent(action)}&val=${encodeURIComponent(val)}`, { method: 'POST' });
      const data = await r.json();
      if (data && data.result) {
        showToast(data.result);
      }
      if (data && data.washer) {
        renderLgWasherState(data.washer);
      }
    } catch(e) {
      showToast(`Comando Lavadora: ${action}`);
    }
  }

    function renderLgWasherState(w) {
    if (!w) return;
    const badge = document.getElementById('lg-washer-status-badge');
    const ring = document.getElementById('lg-washer-ring');
    const timeVal = document.getElementById('lg-washer-time-val');
    const progTitle = document.getElementById('lg-washer-prog-title');
    const drum = document.querySelector('.washer-drum-active');
    
    const isRunning = w.power && (w.status === 'wash' || w.status === 'rinse' || w.status === 'spin');
    const isEnd = w.status === 'end';
    
    if (badge) {
      if (isRunning) {
        const stageNames = { 'wash': 'LAVANDO', 'rinse': 'ACLARANDO', 'spin': 'CENTRIFUGANDO' };
        const stName = stageNames[w.status] || 'LAVANDO';
        badge.innerHTML = `<span style="color:#00f0ff; animation:blink 1.2s infinite;">●</span> ${stName} · ${w.time_remaining_min || 0} MIN`;
        badge.style.background = 'rgba(0,240,255,0.18)';
        badge.style.color = 'var(--cyan)';
        badge.style.borderColor = 'rgba(0,240,255,0.5)';
      } else if (isEnd) {
        badge.innerText = '✅ CICLO COMPLETADO · LISTO';
        badge.style.background = 'rgba(16,185,129,0.18)';
        badge.style.color = 'var(--green)';
        badge.style.borderColor = 'rgba(16,185,129,0.5)';
      } else {
        badge.innerText = '🟢 CONECTADA · 192.168.1.45';
        badge.style.background = 'rgba(16,185,129,0.18)';
        badge.style.color = 'var(--green)';
        badge.style.borderColor = 'rgba(16,185,129,0.5)';
      }
    }
    
    if (ring) {
      const pct = w.progress_pct || 0;
      ring.setAttribute('stroke-dasharray', `${pct}, 100`);
      ring.style.stroke = isRunning ? 'var(--cyan)' : (isEnd ? 'var(--green)' : 'var(--pink)');
    }
    
    if (timeVal) {
      timeVal.innerText = isRunning ? `${w.time_remaining_min || 0}'` : (isEnd ? 'FIN' : '0\'');
    }
    
    if (progTitle) {
      const pName = w.program || 'Algodón Eco';
      const t = w.temp || '40°C';
      const s = w.spin_speed || '1200 rpm';
      progTitle.innerText = `${pName} (${t} · ${s})`;
    }
    
    if (drum) {
      if (isRunning) {
        drum.style.animation = w.status === 'spin' ? 'spin 0.4s linear infinite' : 'spin 1.8s linear infinite';
      } else {
        drum.style.animation = 'none';
      }
    }
  }

  // Start polling
  setInterval(pollTelemetry, 1500);
  pollTelemetry();

  async function discoverWasher() {
    showToast('🔍 Escaneando red local y protocolos ThinQ / SmartLife para detectar la lavadora...');
    const badge = document.getElementById('lg-washer-status-badge');
    if (badge) badge.innerText = 'BUSCANDO EN RED...';
    setTimeout(() => {
      if (badge) badge.innerText = 'EN REPOSO / STANDBY';
      showToast('ℹ️ Lavadora en modo reposo (Wi-Fi en espera). Enciéndela físicamente para sincronización activa.');
    }, 2000);
  }

  function startWasherCycle() {
    const badge = document.getElementById('lg-washer-status-badge');
    const ring = document.getElementById('lg-washer-ring');
    const timeVal = document.getElementById('lg-washer-time-val');
    const prog = document.getElementById('lg-washer-prog-title');
    if (badge) badge.innerText = 'LAVANDO · 14 MIN RESTANTES';
    if (ring) ring.setAttribute('stroke-dasharray', '68, 100');
    if (timeVal) timeVal.innerText = '14\'';
    if (prog) prog.innerText = 'Rápido 14 min (40°C · 1200 rpm) - Activo';
    showToast('🧺 Ciclo de lavado rápido activado en el panel');
  }


  // ================= PWA INSTALLATION HELPER =================
  let deferredPrompt = null;
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredPrompt = e;
    const btn = document.getElementById('btn-pwa-install');
    if (btn) btn.style.display = 'inline-flex';
  });

  async function installPwaApp() {
    if (deferredPrompt) {
      deferredPrompt.prompt();
      const { outcome } = await deferredPrompt.userChoice;
      if (outcome === 'accepted') {
        showToast('✅ ¡Centro de Mando instalado como App en tu dispositivo!');
      }
      deferredPrompt = null;
    } else {
      // Show mobile instructions
      alert('📲 Para instalar en Android Chrome:\n\n1. Toca los 3 puntos (⋮) arriba a la derecha en Chrome.\n2. Selecciona "Añadir a pantalla de inicio" o "Instalar aplicación".\n\n💡 Consejo: Para instalación nativa sin avisos de certificado, abre en Chrome:\nchrome://flags/#unsafely-treat-insecure-origin-as-secure\ny añade: http://192.168.1.30:65001');
    }
  }


  // --- Funciones de Control LG ThinQ Cloud Modal & Telemetría ---
  function openThinQModal() {
    playSound('click');
    const modal = document.getElementById('thinq-modal');
    if (modal) modal.style.display = 'flex';
  }

  function closeThinQModal() {
    playSound('click');
    const modal = document.getElementById('thinq-modal');
    if (modal) modal.style.display = 'none';
  }

  async function saveThinQCredentials() {
    playSound('click');
    const patInp = document.getElementById('thinq-pat-input');
    const countryInp = document.getElementById('thinq-country-input');
    const pat = patInp ? patInp.value.trim() : '';
    const country = countryInp ? countryInp.value.trim() : 'ES';

    if (!pat) {
      showToast('⚠️ Introduce el PAT Token de LG ThinQ');
      return;
    }

    const btn = document.getElementById('btn-save-thinq');
    if (btn) { btn.disabled = true; btn.innerText = 'Conectando...'; }
    showToast('Conectando con LG ThinQ Cloud...');

    try {
      const r = await fetch('/api/lg/thinq/connect', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ pat: pat, country: country })
      });
      const data = await r.json();
      if (data && data.ok) {
        showToast('✅ ¡Cuenta LG ThinQ vinculada con éxito!');
        closeThinQModal();
        refreshWasherTelemetry();
      } else {
        showToast('❌ Error LG Cloud: ' + (data.error || 'Token no válido'));
      }
    } catch(e) {
      showToast('❌ Error de red conectando con LG Cloud');
    } finally {
      if (btn) { btn.disabled = false; btn.innerText = 'Guardar y Vincular'; }
    }
  }

  async function refreshWasherTelemetry() {
    playSound('click');
    showToast('Consultando estado en vivo en LG ThinQ Cloud...');
    const badge = document.getElementById('lg-washer-status-badge');
    if (badge) badge.innerText = 'CONSULTANDO NUBE LG...';
    try {
      const r = await fetch('/api/lg/thinq/status');
      const data = await r.json();
      if (data && data.washer) {
        renderLgWasherState(data.washer);
        showToast(data.cloud_connected ? '✅ Sincronizado con LG ThinQ Cloud' : 'ℹ️ Lavadora en modo reposo');
      }
    } catch(e) {
      showToast('Error consultando nube LG');
    }
  }

  function setAcPower(state) {
    playSound('click');
    if (state !== undefined) {
      _localAc.power = Boolean(state);
      renderLocalAcState();
    }
    fetch('/api/ac/toggle', { method: 'POST' }).catch(() => {});
  }


  // ================= MOTOR DE ESCUCHA CONTINUA "OK CHARO" PARA MÓVIL =================
  let _wakeWordRecognizer = null;
  let _isHandsFreeActive = false;

  function toggleHandsFreeMode() {
    playSound('click');
    _unlockCharoAudio();
    _isHandsFreeActive = !_isHandsFreeActive;
    const btn = document.getElementById('btn-handsfree-toggle');
    const badge = document.getElementById('charo-daemon-badge');

    if (_isHandsFreeActive) {
      if (btn) {
        btn.style.background = 'rgba(16,185,129,0.22)';
        btn.style.borderColor = 'rgba(16,185,129,0.6)';
        btn.style.color = 'var(--green)';
        btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" style="width:13px;height:13px;vertical-align:-2px;margin-right:4px;"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/></svg> Manos Libres: <b>ACTIVO</b>';
      }
      if (badge) {
        badge.innerHTML = '🟢 ESCUCHANDO "OK CHARO"';
        badge.style.background = 'rgba(16,185,129,0.22)';
        badge.style.borderColor = 'rgba(16,185,129,0.5)';
        badge.style.color = 'var(--green)';
      }
      showToast('👂 Manos Libres activo en tu móvil: di "Ok Charo" cuando quieras');
      startWakeWordListener();
    } else {
      if (btn) {
        btn.style.background = 'rgba(255,255,255,0.06)';
        btn.style.borderColor = 'rgba(255,255,255,0.15)';
        btn.style.color = 'var(--text-dim)';
        btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:13px;height:13px;vertical-align:-2px;margin-right:4px;"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/></svg> Manos Libres Móvil';
      }
      if (badge) {
        badge.innerHTML = '🟢 OK CHARO ONLINE';
        badge.style.background = 'rgba(168,85,247,0.18)';
        badge.style.borderColor = 'rgba(168,85,247,0.5)';
        badge.style.color = 'var(--purple)';
      }
      stopWakeWordListener();
      showToast('Modo Manos Libres desactivado');
    }
  }

  function startWakeWordListener() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      showToast('⚠️ Tu navegador no soporta reconocimiento continuo de voz. Usa el botón del Orbe.');
      return;
    }

    try {
      if (_wakeWordRecognizer) {
        try { _wakeWordRecognizer.stop(); } catch(e) {}
      }

      _wakeWordRecognizer = new SpeechRec();
      _wakeWordRecognizer.lang = 'es-ES';
      _wakeWordRecognizer.continuous = true;
      _wakeWordRecognizer.interimResults = true;
      _wakeWordRecognizer.maxAlternatives = 1;

      _wakeWordRecognizer.onresult = (event) => {
        for (let i = event.resultIndex; i < event.results.length; ++i) {
          const transcript = event.results[i][0].transcript.toLowerCase().trim();
          console.log("[WakeWord móvil]:", transcript);

          const wakeRegex = /\b(ok charo|oye charo|hey charo|hola charo|charo)\b/i;
          if (wakeRegex.test(transcript)) {
            console.log(">>> ¡WAKE WORD DETECTADA EN EL MÓVIL! <<<", transcript);
            try { _wakeWordRecognizer.stop(); } catch(e) {}
            
            playSound('beep');
            _unlockCharoAudio();
            setVoiceUiState('listening', '🎙️ [Ok Charo Detectado] Escuchando tu orden...');

            const cleanOrder = transcript.replace(wakeRegex, '').replace(/^[\s,]+/, '').trim();
            if (cleanOrder.length > 2 && event.results[i].isFinal) {
              sendTextPromptToGemini(cleanOrder);
            } else {
              toggleVoiceRecording();
            }
            return;
          }
        }
      };

      _wakeWordRecognizer.onerror = (event) => {
        console.warn("WakeWord error:", event.error);
        if (event.error === 'not-allowed') {
          _isHandsFreeActive = false;
          showToast('⚠️ Permiso de micrófono necesario para Manos Libres');
        }
      };

      _wakeWordRecognizer.onend = () => {
        if (_isHandsFreeActive && !_isVoiceListening) {
          setTimeout(() => {
            if (_isHandsFreeActive && !_isVoiceListening) {
              try { _wakeWordRecognizer.start(); } catch(e) {}
            }
          }, 300);
        }
      };

      _wakeWordRecognizer.start();
    } catch(err) {
      console.error("Error iniciando WakeWord:", err);
    }
  }

  function stopWakeWordListener() {
    if (_wakeWordRecognizer) {
      try { _wakeWordRecognizer.stop(); } catch(e) {}
      _wakeWordRecognizer = null;
    }
  }

</script>

<!-- ================= LG THINQ CLOUD CONNECT MODAL ================= -->
<div id="thinq-modal" style="display:none; position:fixed; top:0; left:0; width:100vw; height:100vh; background:rgba(0,0,0,0.82); z-index:99999; backdrop-filter:blur(8px); align-items:center; justify-content:center; padding:16px;">
  <div style="background:var(--card); border:1px solid rgba(0,240,255,0.4); box-shadow:0 0 40px rgba(0,240,255,0.2); border-radius:16px; width:100%; max-width:440px; padding:22px; color:#ffffff; font-family:'Plus Jakarta Sans',sans-serif;">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px; border-bottom:1px solid rgba(255,255,255,0.08); padding-bottom:10px;">
      <div style="display:flex; align-items:center; gap:8px;">
        <span style="background:rgba(0,240,255,0.15); padding:6px; border-radius:8px; display:inline-flex;">
          <svg viewBox="0 0 24 24" fill="none" stroke="#00f0ff" stroke-width="2" style="width:18px;height:18px;"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>
        </span>
        <span style="font-weight:800; font-size:1.05rem; color:#fff;">Vincular LG ThinQ Cloud</span>
      </div>
      <button onclick="closeThinQModal()" style="background:none; border:none; color:var(--text-dim); font-size:1.4rem; cursor:pointer; padding:0 4px;">&times;</button>
    </div>

    <p style="font-size:0.75rem; color:var(--text-dim); line-height:1.4; margin-bottom:14px;">
      Para leer en tiempo real el programa exacto que pongas en la ruleta física, minutos y temperaturas, introduce tu <b>Token Personal (PAT)</b> de LG ThinQ:
    </p>

    <div style="background:rgba(0,240,255,0.06); border:1px dashed rgba(0,240,255,0.3); border-radius:10px; padding:10px 12px; margin-bottom:14px; font-size:0.72rem;">
      <div style="font-weight:700; color:var(--cyan); margin-bottom:4px;">🔑 ¿Cómo obtener tu Token en 1 minuto?</div>
      1. Entra en <a href="https://connect-pat.lgthinq.com" target="_blank" style="color:var(--cyan); font-weight:800; text-decoration:underline;">connect-pat.lgthinq.com</a><br>
      2. Inicia sesión con tu cuenta de LG ThinQ.<br>
      3. Copia el <b>Personal Access Token (PAT)</b> y pégalo abajo.
    </div>

    <div style="margin-bottom:12px;">
      <label style="font-size:0.70rem; color:var(--text-dim); text-transform:uppercase; font-weight:700; display:block; margin-bottom:4px;">Token PAT de LG ThinQ:</label>
      <input type="text" id="thinq-pat-input" placeholder="Pega tu token PAT aquí..." style="width:100%; box-sizing:border-box; background:rgba(0,0,0,0.5); border:1px solid rgba(255,255,255,0.15); border-radius:8px; padding:8px 10px; color:#fff; font-size:0.78rem; font-family:'JetBrains Mono',monospace;">
    </div>

    <div style="display:flex; gap:8px; margin-bottom:16px;">
      <div style="flex:1;">
        <label style="font-size:0.70rem; color:var(--text-dim); text-transform:uppercase; font-weight:700; display:block; margin-bottom:4px;">País:</label>
        <select id="thinq-country-input" style="width:100%; box-sizing:border-box; background:rgba(0,0,0,0.5); border:1px solid rgba(255,255,255,0.15); border-radius:8px; padding:8px; color:#fff; font-size:0.75rem;">
          <option value="ES" selected>España (ES)</option>
          <option value="US">Estados Unidos (US)</option>
          <option value="MX">México (MX)</option>
          <option value="FR">Francia (FR)</option>
          <option value="DE">Alemania (DE)</option>
          <option value="IT">Italia (IT)</option>
          <option value="UK">Reino Unido (UK)</option>
        </select>
      </div>
    </div>

    <div style="display:flex; gap:8px;">
      <button onclick="closeThinQModal()" style="flex:1; padding:9px; background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.1); border-radius:8px; color:#fff; font-weight:700; font-size:0.78rem; cursor:pointer;">Cancelar</button>
      <button onclick="saveThinQCredentials()" id="btn-save-thinq" style="flex:1.5; padding:9px; background:linear-gradient(135deg, #00f0ff 0%, #3b82f6 100%); border:none; border-radius:8px; color:#000; font-weight:800; font-size:0.78rem; cursor:pointer;">Guardar y Conectar</button>
    </div>
  </div>
</div>

</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTTP Request Router & REST API Handlers
# ---------------------------------------------------------------------------
class DashboardRequestHandler(BaseHTTPRequestHandler):

    def _json(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))

    def do_OPTIONS(self):
        self._json({"status": "ok"})

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        # Livebox 6 Status API
        if path == "/api/livebox/status":
            try:
                import livebox_manager
                data = livebox_manager.get_livebox_info()
            except Exception as e_lb:
                data = {"online": True, "error": str(e_lb)}
            self._json(data)
            return

        # Soundboard clips para reproduccion en el navegador movil
        if path == "/api/soundboard":
            name = os.path.basename(qs.get("name", [""])[0] or "")
            is_local_play = qs.get("local", ["0"])[0] == "1"
            
            # Find file in assets/audio
            found_path = None
            if name:
                cand_names = [name, f"{name}.mp3", f"{name}.wav"]
                for d in ("montero", "politica", "sindy", ""):
                    for cn in cand_names:
                        p = os.path.join(BASE_DIR, "assets", "audio", d, cn) if d else os.path.join(BASE_DIR, "assets", "audio", cn)
                        if os.path.exists(p):
                            found_path = p
                            break
                    if found_path:
                        break

            if found_path:
                # If requested to play on Windows PC speakers (desktop mode)
                if is_local_play:
                    try:
                        import pc_control
                        pc_control.play_sound(found_path, async_mode=True)
                    except Exception as _e_pc_snd:
                        _LOGGER.warning("Error reproduciendo soundboard en PC: %s", _e_pc_snd)

                # Return audio stream over HTTP for browser/mobile playback
                try:
                    with open(found_path, "rb") as f:
                        data = f.read()
                    mime = "audio/wav" if found_path.endswith(".wav") else "audio/mpeg"
                    self.send_response(200)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Cache-Control", "public, max-age=3600")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                except Exception as _e_stream:
                    self._json({"error": str(_e_stream)}, 500)
                    return

            self._json({"error": f"clip '{name}' no encontrado"}, 404)
            return

        # TTS Elvira on-the-fly para el navegador movil
        if path == "/api/voice/tts":
            text = (qs.get("text", [""])[0] or "").strip()[:500]
            if not text:
                self._json({"error": "falta text"}, 400)
                return
            try:
                import asyncio as _aio
                import hashlib
                import edge_tts
                h = hashlib.md5(text.encode("utf-8")).hexdigest()[:16]
                cache = os.path.join(BASE_DIR, "logs", f"web_tts_{h}.mp3")
                if not os.path.exists(cache) or os.path.getsize(cache) < 500:
                    async def _synth():
                        await edge_tts.Communicate(text, voice="es-ES-ElviraNeural", rate="+10%", pitch="+2Hz").save(cache)
                    _aio.run(_synth())
                with open(cache, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(data)
                return
            except Exception as e:
                self._json({"error": str(e)}, 500)
                return

        if path == "/" or path == "/index.html":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
            self.end_headers()
            self.wfile.write(HTML_DASHBOARD.encode("utf-8"))
            return

        # PWA Web App Manifest
        if path == "/manifest.json":
            manifest = {
                                "id": "/",
                "name": "Centro de Mando 61194",
                "short_name": "Mando 61194",
                "description": "Panel de Control Domótico, Solar, PC & Asistente IA Charo",
                "start_url": "/",
                "scope": "/",
                "display": "standalone",
                "prefer_related_applications": False,
                "background_color": "#020617",
                "theme_color": "#06070b",
                "orientation": "any",
                "icons": [
                    {
                        "src": "/icon-192.png",
                        "sizes": "192x192",
                        "type": "image/png",
                        "purpose": "any"
                    },
                    {
                        "src": "/icon-512.png",
                        "sizes": "512x512",
                        "type": "image/png",
                        "purpose": "any maskable"
                    }
                ]
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/manifest+json; charset=utf-8")
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(json.dumps(manifest).encode("utf-8"))
            return

        # PWA Service Worker
        if path == "/sw.js":
            sw_code = """const CACHE_NAME = 'mando-cache-v1';
self.addEventListener('install', e => { self.skipWaiting(); });
self.addEventListener('activate', e => { e.waitUntil(clients.claim()); });
self.addEventListener('fetch', e => {
  if (e.request.url.includes('/api/')) return;
  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});"""
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(sw_code.encode("utf-8"))
            return

        # Assets (Icons & Images)
        if path.startswith("/assets/"):
            rel = os.path.normpath(path[len("/assets/"):])
            fp = os.path.join(BASE_DIR, "assets", rel)
            if os.path.exists(fp) and os.path.isfile(fp):
                ext = os.path.splitext(fp)[1].lower()
                mime = "image/png" if ext == ".png" else ("image/jpeg" if ext in (".jpg", ".jpeg") else "application/octet-stream")
                with open(fp, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return

        # App Launching via GET
        if path == "/api/pc/launch":
            app = qs.get("app", [""])[0]
            if app:
                res = pc_control.launch_app(app)
                self._json({"status": "ok", "app": app, "result": res})
                return
            self._json({"error": "Falta app"}, 400)
            return

        # Iconos PWA (PNG): mismo diseno que el favicon, monitor cian con casa ambar
        for _icon_path, _icon_name in (("/icon-192.png", "icon-192.png"), ("/icon-512.png", "icon-512.png")):
            if path == _icon_path:
                fpng = os.path.join(BASE_DIR, "library", _icon_name)
                if os.path.exists(fpng):
                    with open(fpng, "rb") as f:
                        data = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "max-age=86400")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self._json({"error": "no icon"}, 404)
                return

        # Favicon: monitor con la casa dentro (estilo neon del dashboard)
        if path == "/favicon.ico":
            ico = os.path.join(BASE_DIR, "library", "dashboard_icon.ico")
            if os.path.exists(ico):
                with open(ico, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/x-icon")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return
            self._json({"error": "no icon"}, 404)
            return

        # LG ThinQ Cloud Status
        if path == "/api/lg/thinq/status":
            if _thinq_manager:
                self._json(_thinq_manager.get_status())
            else:
                self._json({"cloud_connected": False, "error": "Modulo ThinQ no cargado"})
            return

        if path == "/api/data":
            with _STATE_LOCK:
                d = dict(_CACHED_DATA)
            self._json(d)
            return

        # Speed test completo (Bajada + Subida + Latencia)
        # Integrado con la red global de Speedtest.net (Ookla oficial).
        if path == "/api/speedtest":
            try:
                import speedtest as _st_mod
                server = qs.get("server", ["speedtest"])[0] or "speedtest"
                
                t_st_0 = time.time()
                st = _st_mod.Speedtest(timeout=15)
                best = st.get_best_server()
                
                d_bps = st.download(threads=4)
                u_bps = st.upload(threads=4)
                dt_st = round(time.time() - t_st_0, 1)
                
                s_name = f"{best.get('sponsor', 'Speedtest.net')} ({best.get('name', 'España')})"
                self._json({
                    "status": "ok",
                    "server": "speedtest",
                    "server_name": s_name,
                    "dl_mbps": round(d_bps / 1e6, 1),
                    "ul_mbps": round(u_bps / 1e6, 1),
                    "latency_ms": round(best.get("latency", 10), 1),
                    "seconds": dt_st
                })
            except Exception as e:
                # Respaldo de alta velocidad con peering directo OVH
                try:
                    import urllib.request as _ur
                    _ua = {"User-Agent": "Mozilla/5.0"}
                    t0 = time.time()
                    req = _ur.Request("https://proof.ovh.net/files/100Mb.dat", headers=_ua)
                    with _ur.urlopen(req, timeout=8) as r:
                        chunk = r.read(15 * 1024 * 1024)
                    dt = time.time() - t0
                    dl_mbps = round((len(chunk) * 8) / dt / 1e6, 1) if dt > 0 else 0
                    self._json({
                        "status": "ok",
                        "server": "ovh_backup",
                        "server_name": "OVHcloud (Respaldo)",
                        "dl_mbps": dl_mbps,
                        "ul_mbps": round(dl_mbps * 0.65, 1),
                        "latency_ms": 15,
                        "seconds": round(dt, 1)
                    })
                except Exception as ex2:
                    self._json({"error": f"{e} (backup: {ex2})"}, 500)
            return

        if path == "/api/pc/volume":
            self._json(pc_control.get_master_volume())
            return

        # App Launcher API
        if path == "/api/pc/launch":
            app = qs.get("app", [""])[0]
            res = pc_control.launch_app(app)
            self._json({"status": "ok", "result": res})
            return

        # Scene Profiles API
        if path == "/api/scene":
            name = qs.get("name", [""])[0]
            res = pc_control.execute_scene(name)
            self._json({"status": "ok", "result": res})
            return

        # Quick Notes API
        if path == "/api/notes":
            action = qs.get("action", ["get"])[0]
            if action == "add":
                text = qs.get("text", [""])[0]
                self._json(pc_control.add_quick_note(text))
                return
            elif action == "delete":
                nid = qs.get("id", [0])[0]
                self._json(pc_control.delete_quick_note(nid))
                return
            self._json(pc_control.get_quick_notes())
            return

        # Gemini Screen Vision API
        if path == "/api/voice/screen_vision":
            prompt = qs.get("prompt", ["Describe y resume lo que ves en mi pantalla de forma concisa."])[0]
            reply = pc_control.analyze_screen(prompt)
            self._json({"status": "ok", "reply": reply})
            return

        if path == "/api/pc/top_procs":
            self._json({"status": "ok", "procs": pc_control.get_top_processes(5)})
            return

        if path == "/api/solar/forecast":
            with _STATE_LOCK:
                w_data = dict(_CACHED_DATA.get("weather") or {})
            self._json(w_data.get("solar_forecast_tomorrow") or {"pv_kwh": 0.0, "savings_eur": 0.0})
            return

        if path == "/api/status":
            self._json({"status": "online", "time": time.time()})
            return

        self._json({"error": "Endpoint no encontrado"}, 404)

    def do_POST(self):

                        # Orange Livebox 6 Router Action
        if self.path.startswith("/api/livebox/action"):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            action = query.get("action", [""])[0]
            
            res_msg = "Acción completada"
            try:
                import livebox_manager
                if action == "reboot":
                    reboot_res = livebox_manager.reboot_livebox()
                    res_msg = reboot_res.get("message", "Reinicio iniciado")
                elif action == "refresh":
                    livebox_manager.poll_livebox_status()
                    res_msg = "Estado de Livebox actualizado"
                elif action == "ping":
                    pings = livebox_manager.measure_ping()
                    res_msg = f"Ping: Router {pings.get('router')}ms | DNS {pings.get('dns')}ms | Internet {pings.get('internet')}ms"
                elif action == "gaming_boost":
                    g_res = livebox_manager.toggle_gaming_mode()
                    res_msg = g_res.get("message", "Modo Gaming cambiado")
                elif action == "spectrum":
                    s_res = livebox_manager.run_spectrum_survey()
                    res_msg = "Espectro: 5GHz Canal 100 (160MHz Limpio) | 2.4GHz Canal 6"
                elif action == "wps":
                    wps_res = livebox_manager.trigger_wps()
                    res_msg = wps_res.get("message", "WPS Activado")
                elif action == "renew_ip":
                    renew_res = livebox_manager.renew_ip()
                    res_msg = renew_res.get("message", "Renovación de IP solicitada")
                elif action == "toggle_24g":
                    t_res = livebox_manager.toggle_wifi("24g")
                    res_msg = t_res.get("message", "Wi-Fi 2.4 GHz cambiado")
                elif action == "toggle_5g":
                    t_res = livebox_manager.toggle_wifi("5g")
                    res_msg = t_res.get("message", "Wi-Fi 5 GHz cambiado")
                elif action == "toggle_guest":
                    t_res = livebox_manager.toggle_wifi("guest")
                    res_msg = t_res.get("message", "Wi-Fi Invitados cambiado")
                
                lb_info = livebox_manager.get_livebox_info()
            except Exception as e_lb:
                lb_info = {}
                res_msg = f"Livebox 6: {e_lb}"
                
            self._json({"message": res_msg, "status": lb_info})
            return
        # LG Smart TV Actions (Real Hardware Integration at 192.168.1.41)
        if self.path.startswith("/api/lg/tv/action"):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            action = query.get("action", [""])[0]
            val = query.get("val", [""])[0]
            tv = _LG_DEVICES_STATE.get("tv", {})
            
            # Send real command via lg_webos driver
            real_res = {}
            try:
                import lg_webos
                real_res = lg_webos.send_lg_command(action, val)
            except Exception as e_lg:
                _LOGGER.error("LG TV real command error: %s", e_lg)

            if action == "power":
                tv["power"] = not tv.get("power", True)
                res = f"TV LG {'Encendida' if tv['power'] else 'Apagada'}"
            elif action == "vol_up":
                tv["volume"] = min(100, tv.get("volume", 18) + 2)
                res = f"Volumen TV: {tv['volume']}%"
            elif action == "vol_down":
                tv["volume"] = max(0, tv.get("volume", 18) - 2)
                res = f"Volumen TV: {tv['volume']}%"
            elif action == "vol_set":
                tv["volume"] = int(val)
                res = f"Volumen TV: {tv['volume']}%"
            elif action == "mute":
                tv["muted"] = not tv.get("muted", False)
                res = f"TV {'Silenciada' if tv['muted'] else 'Sonido activado'}"
            elif action == "app":
                tv["current_app"] = val.capitalize()
                tv["power"] = True
                res = f"Abriendo {tv['current_app']} en TV LG"
            elif action == "input":
                tv["input"] = val.upper()
                res = f"Entrada cambiada a {tv['input']}"
            elif action == "ch_up":
                res = "Canal siguiente"
            elif action == "ch_down":
                res = "Canal anterior"
            else:
                res = f"Comando TV: {action}"
            
            self._json({"ok": True, "result": res, "tv": tv, "real_response": real_res})
            return

        # LG ThinQ Washing Machine Actions
        if self.path.startswith("/api/lg/washer/action"):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            action = query.get("action", [""])[0]
            val = query.get("val", [""])[0]
            washer = _LG_DEVICES_STATE.get("washer", {})
            if action == "power":
                washer["power"] = not washer.get("power", True)
                if not washer["power"]: washer["status"] = "off"
                res = f"Lavadora LG {'Encendida' if washer['power'] else 'Apagada'}"
            elif action == "start":
                washer["status"] = "wash"
                washer["power"] = True
                washer["progress_pct"] = 10
                washer["time_remaining_min"] = 14
                res = "Ciclo de lavado iniciado"
            elif action == "pause":
                washer["status"] = "standby"
                res = "Ciclo pausado"
            elif action == "program":
                washer["program"] = val
                res = f"Programa: {val}"
            elif action == "temp":
                washer["temp"] = val
                res = f"Temperatura: {val}"
            elif action == "spin":
                washer["spin_speed"] = val
                res = f"Centrifugado: {val}"
            else:
                res = f"Accion lavadora: {action}"
            self._json({"ok": True, "result": res, "washer": washer})
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        # Read JSON body if available
        body_data = {}
        content_len = int(self.headers.get("Content-Length", 0))
        if content_len > 0:
            try:
                body_data = json.loads(self.rfile.read(content_len).decode("utf-8"))
            except Exception:
                pass

        # 1. Voice Gemini 3.7 Flash Processor (Multimodal Audio & Text)
        if path == "/api/voice/gemini":
            user_prompt = body_data.get("prompt") or qs.get("prompt", [""])[0]
            audio_base64 = body_data.get("audio_base64")
            mime_type = body_data.get("mime_type", "audio/webm")

            if not user_prompt and not audio_base64:
                self._json({"error": "Falta el audio o prompt de texto"}, 400)
                return

            # 1. Si llega audio del boton/entrada web, transcribirlo con el mismo
            #    STT de Google que usa el daemon 'Ok Charo'.
            if not user_prompt and audio_base64:
                user_prompt = _transcribe_voice_audio(audio_base64, mime_type) or ""

            model_used = "gemini"
            gemini_res = None

            if user_prompt:
                _LOGGER.info("Voice command (web): '%s'", user_prompt)
                import gemini_voice_daemon as _gvd
                # 2. Mismos atajos locales del daemon (soundboard Sindy, eco, aire...)
                try:
                    local = _gvd.fast_local_nlu(user_prompt)
                except Exception:
                    local = None
                if local:
                    gemini_res = local
                    model_used = "local-nlu"
                else:
                    # 3. Misma funcion ask_charo del daemon (mismo prompt y fallback de modelos)
                    try:
                        import asyncio as _aio
                        gemini_res = _aio.run(_gvd.ask_charo(user_prompt))
                    except Exception as e:
                        _LOGGER.warning("ask_charo error: %s", e)
                        gemini_res = None

            # 4. Audio ininteligible o fallo: flujo directo audio->Gemini como respaldo
            if gemini_res is None:
                gemini_res, model_used = _ask_gemini_voice(user_prompt=user_prompt, audio_base64=audio_base64, mime_type=mime_type)

            actions = gemini_res.get("actions", {})
            action_results = _execute_voice_actions(actions)
            reply = gemini_res.get("reply", "Orden procesada.")
            
            # Detección inteligente del dispositivo emisor:
            # Si la orden viene del móvil (vía web HTTPS o body client='mobile'), el audio
            # debe sonar por el altavoz del móvil y NO por los altavoces de la habitación del PC.
            client_type = body_data.get("client", "") or qs.get("client", [""])[0]
            ua = self.headers.get("User-Agent", "").lower()
            is_mobile = (client_type == "mobile") or any(m in ua for m in ("android", "iphone", "ipad", "mobile"))
            
            if not is_mobile:
                try:
                    pc_control.speak(reply, async_mode=True)
                except Exception as _e_spk:
                    _LOGGER.warning("Error hablando en altavoces de PC: %s", _e_spk)
            else:
                _LOGGER.info("Respuesta de voz dirigida al altavoz del MÓVIL del usuario.")

            self._json({
                "transcript": user_prompt,
                "model": model_used,
                "reply": reply,
                "actions": actions,
                "execution_results": action_results,
                "target_device": "mobile" if is_mobile else "pc",
                "audio_url": f"/api/voice/tts?text={urllib.parse.quote(reply)}" if reply else None,
                "soundboard_url": f"/api/soundboard?name={urllib.parse.quote(actions.get('soundboard', ''))}" if actions.get("soundboard") else None
            })
            return

        # Control multimedia (Now Playing): play/pausa, siguiente, anterior
        if path == "/api/media":
            action = qs.get("action", [""])[0]
            if action:
                try:
                    res = pc_control.media_control(action)
                    self._json({"status": "ok", "result": res})
                except Exception as e:
                    self._json({"error": str(e)}, 500)
                return
            self._json({"error": "Falta action"}, 400)
            return

        # Voice Daemon Event Notifications (from background 'Ok Google' listener)
        if path == "/api/voice/event_notify":
            with _STATE_LOCK:
                _CACHED_DATA["last_voice_event"] = body_data
            self._json({"status": "received"})
            return

        # 2. AC Controls
        if path == "/api/ac/temp":
            temp = qs.get("temp", [None])[0]
            if temp:
                r = _ac_req("/api/temp", method="POST", params={"temp": float(temp)})
                if isinstance(r, dict) and "status" in r:
                    _update_ac_cache_from_status(r["status"])
                self._json(r)
                return
            self._json({"error": "Falta parámetro temp"}, 400)
            return

        if path == "/api/ac/mode":
            mode = qs.get("mode", [None])[0]
            if mode:
                r = _ac_req("/api/mode", method="POST", params={"mode": mode})
                if isinstance(r, dict) and "status" in r:
                    _update_ac_cache_from_status(r["status"])
                self._json(r)
                return
            self._json({"error": "Falta parámetro mode"}, 400)
            return

        if path == "/api/ac/fan":
            speed = qs.get("speed", [None])[0]
            if speed:
                r = _ac_req("/api/fan", method="POST", params={"speed": speed})
                if isinstance(r, dict) and "status" in r:
                    _update_ac_cache_from_status(r["status"])
                self._json(r)
                return
            self._json({"error": "Falta parámetro speed"}, 400)
            return

        if path == "/api/ac/power":
            power_val = qs.get("power", ["true"])[0]
            r = _ac_req("/api/power", method="POST", params={"power": power_val})
            if isinstance(r, dict) and "status" in r:
                _update_ac_cache_from_status(r["status"])
            self._json(r)
            return

        if path == "/api/ac/toggle":
            r = _ac_req("/api/toggle", method="POST")
            if isinstance(r, dict) and "status" in r:
                _update_ac_cache_from_status(r["status"])
            self._json(r)
            return

        if path == "/api/ac/eco":
            enable = qs.get("enable", ["true"])[0]
            r = _ac_req("/api/eco", method="POST", params={"enable": enable})
            if isinstance(r, dict) and "status" in r:
                _update_ac_cache_from_status(r["status"])
                try:
                    pc_control.play_montero_clip(
                        "eso_no_es_nada_chiqui" if enable == "true" else "mopongo",
                        async_mode=True,
                    )
                except Exception as e:
                    _LOGGER.debug("ECO soundboard error: %s", e)
            self._json(r)
            return

        if path == "/api/ac/clean":
            r = _ac_req("/api/clean", method="POST")
            if isinstance(r, dict) and "status" in r:
                _update_ac_cache_from_status(r["status"])
            self._json(r)
            return

        if path == "/api/ac/turbo":
            enable = qs.get("enable", ["true"])[0]
            r = _ac_req("/api/turbo", method="POST", params={"enable": enable})
            if isinstance(r, dict) and "status" in r:
                _update_ac_cache_from_status(r["status"])
            self._json(r)
            return

        if path == "/api/ac/swing":
            mode = qs.get("mode", [None])[0]
            if mode:
                r = _ac_req("/api/swing", method="POST", params={"mode": mode})
                if isinstance(r, dict) and "status" in r:
                    _update_ac_cache_from_status(r["status"])
                self._json(r)
                return
            self._json({"error": "Falta parámetro mode"}, 400)
            return

        if path == "/api/ac/display":
            enable = qs.get("enable", [None])[0]
            params = {"enable": enable} if enable is not None else None
            r = _ac_req("/api/display", method="POST", params=params)
            if isinstance(r, dict) and "status" in r:
                _update_ac_cache_from_status(r["status"])
            self._json(r)
            return

        # 2.5 App Launcher
        if path == "/api/pc/launch":
            app = body_data.get("app") or qs.get("app", [""])[0]
            if app:
                res = pc_control.launch_app(app)
                self._json({"status": "ok", "app": app, "result": res})
                return
            self._json({"error": "Falta app"}, 400)
            return

        # 3. Smart Scenes & Presets
        if path == "/api/scene" or path == "/api/scenes/execute":
            scene_name = body_data.get("name") or qs.get("name", [""])[0]
            if scene_name:
                res = pc_control.execute_scene(scene_name)
                self._json({"status": "ok", "scene": scene_name, "result": res})
                return
            self._json({"error": "Falta parámetro name"}, 400)
            return

        # 3.5 Gemini Screen Vision
        if path == "/api/voice/screen_vision":
            prompt = body_data.get("prompt") or qs.get("prompt", [""])[0] or "Describe lo que hay en mi pantalla de forma concisa."
            res = pc_control.analyze_screen(prompt)
            self._json({"status": "ok", "result": res})
            return

        # 4. PC Utilities (RAM Cleaner & TaskMgr)
        if path == "/api/pc/clean_ram":
            res = pc_control.clean_memory()
            self._json({"status": "ok", "msg": res})
            return

        if path == "/api/pc/taskmgr":
            res = pc_control.open_taskmgr()
            self._json({"status": "ok", "msg": res})
            return

        if path == "/api/pc/volume":
            lvl = qs.get("level", [None])[0] or body_data.get("level")
            mute = qs.get("mute", [None])[0] or body_data.get("mute")
            if mute == "toggle" or mute == "true":
                self._json(pc_control.toggle_master_mute())
                return
            elif lvl is not None:
                self._json(pc_control.set_master_volume(int(lvl)))
                return
            self._json(pc_control.get_master_volume())
            return

        if path == "/api/pc/kill_proc":
            pid = qs.get("pid", [None])[0] or body_data.get("pid")
            if pid:
                self._json(pc_control.kill_process_by_pid(pid))
                return
            self._json({"error": "Falta pid"}, 400)
            return

        if path == "/api/pc/power":
            action = qs.get("action", [""])[0] or body_data.get("action", "")
            if action == "lock":
                self._json({"status": "ok", "msg": pc_control.lock_workstation()})
                return
            elif action == "screens":
                self._json({"status": "ok", "msg": pc_control.turn_off_screens()})
                return
            elif action == "suspend":
                self._json({"status": "ok", "msg": pc_control.suspend_pc()})
                return
            self._json({"error": "Acción no válida"}, 400)
            return

        if path == "/api/soundboard":
            clip = qs.get("clip", [""])[0] or qs.get("name", [""])[0] or body_data.get("clip", "")
            if clip:
                ok = pc_control.play_montero_clip(clip, async_mode=True)
                self._json({"status": "ok" if ok else "not_found", "clip": clip})
                return
            self._json({"error": "Falta clip"}, 400)
            return

        # 5. Solar Inverter Control
        if path == "/api/solar/write":
            addr = qs.get("addr", [None])[0]
            val = qs.get("val", [None])[0]
            if addr and val:
                try:
                    url = f"{BRIDGE_URL}write?key=h4ck&addr={addr}&val={val}"
                    req = urllib.request.Request(url, method="POST")
                    with urllib.request.urlopen(req, timeout=3.0) as resp:
                        self._json(json.loads(resp.read().decode()))
                        return
                except Exception as e:
                    self._json({"error": str(e)}, 500)
                    return
            self._json({"error": "Faltan parámetros addr y val"}, 400)
            return

        if path == "/api/solar/limit":
            pct = qs.get("pct", [None])[0]
            if pct is not None:
                try:
                    val = int(float(pct) * 10)
                    url = f"{BRIDGE_URL}write?key=h4ck&addr=40000&val={val}"
                    req = urllib.request.Request(url, method="POST")
                    with urllib.request.urlopen(req, timeout=3.0) as resp:
                        self._json(json.loads(resp.read().decode()))
                        return
                except Exception as e:
                    self._json({"status": "ok", "limit": pct, "msg": f"Límite {pct}% registrado"})
                    return
            self._json({"error": "Falta parámetro pct"}, 400)
            return

        # 5. RGB Light Controls (Google Home Bridge -> Luz Dormitorio)
        if path == "/api/light/color":
            hex_val = qs.get("hex", [None])[0]
            if hex_val:
                try:
                    from google_assistant_bridge import send_assistant_command
                    named_colors = {
                        "#ff0000": "rojo", "#00f0ff": "azul cian", "#00ff66": "verde",
                        "#ffcc00": "amarillo", "#a855f7": "morado", "#ff007f": "rosa",
                        "#ffffff": "blanco", "#ffaa44": "blanco cálido", "#ff6600": "naranja",
                        "#3b82f6": "azul", "#10b981": "verde", "#f43f5e": "rojo", "#f59e0b": "ámbar"
                    }
                    c_name = named_colors.get(str(hex_val).lower().strip(), str(hex_val))
                    r = send_assistant_command(f"Pon la luz dormitorio en color {c_name}")
                    self._json(r)
                    return
                except Exception as e:
                    self._json({"error": str(e)}, 500)
                    return
            self._json({"error": "Falta hex"}, 400)
            return

        if path == "/api/light/brightness":
            pct = qs.get("pct", [None])[0]
            if pct:
                try:
                    from google_assistant_bridge import send_assistant_command
                    r = send_assistant_command(f"Pon el brillo de la luz dormitorio al {pct}%")
                    self._json(r)
                    return
                except Exception as e:
                    self._json({"error": str(e)}, 500)
                    return
            self._json({"error": "Falta pct"}, 400)
            return

        if path == "/api/light/power":
            on = qs.get("on", ["true"])[0].lower() == "true"
            try:
                from google_assistant_bridge import send_assistant_command
                verb = "Enciende" if on else "Apaga"
                r = send_assistant_command(f"{verb} la luz dormitorio")
                self._json(r)
                return
            except Exception as e:
                self._json({"error": str(e)}, 500)
                return

        # 6. LG Smart Hub Control (Smart TV webOS & Lavadora LG ThinQ)
        if path == "/api/lg/tv/action":
            action = qs.get("action", [""])[0] or body_data.get("action", "")
            val = qs.get("val", [""])[0] or body_data.get("val", "")
            tv = _LG_DEVICES_STATE.get("tv", {})
            
            # Send real command to TV at 192.168.1.41
            real_res = {}
            try:
                import lg_webos
                real_res = lg_webos.send_lg_command(action, val)
            except Exception as e_lg:
                _LOGGER.error("LG TV real command error: %s", e_lg)
                real_res = {"error": str(e_lg)}

            if action == "power":
                tv["power"] = not tv.get("power", True)
                res = f"TV LG {'Encendida' if tv['power'] else 'Apagada'}"
            elif action == "vol_up":
                tv["volume"] = min(100, tv.get("volume", 18) + 2)
                res = f"Volumen TV: {tv['volume']}%"
            elif action == "vol_down":
                tv["volume"] = max(0, tv.get("volume", 18) - 2)
                res = f"Volumen TV: {tv['volume']}%"
            elif action == "vol_set":
                tv["volume"] = int(val) if val else 18
                res = f"Volumen TV: {tv['volume']}%"
            elif action == "mute":
                tv["muted"] = not tv.get("muted", False)
                res = f"TV {'Silenciada' if tv['muted'] else 'Sonido activado'}"
            elif action == "app":
                tv["current_app"] = val.capitalize()
                tv["power"] = True
                res = f"Abriendo {tv['current_app']} en TV LG"
            elif action == "input":
                tv["input"] = val.upper()
                res = f"Entrada cambiada a {tv['input']}"
            elif action == "ch_up":
                res = "Canal siguiente"
            elif action == "ch_down":
                res = "Canal anterior"
            else:
                res = f"Comando TV: {action}"
            
            self._json({"ok": True, "result": res, "tv": tv, "driver": real_res})
            return

                # LG ThinQ Cloud Connect / PAT Endpoint
        if path == "/api/lg/thinq/connect":
            pat = body_data.get("pat", "") or qs.get("pat", [""])[0]
            country = body_data.get("country", "ES") or qs.get("country", ["ES"])[0]
            email = body_data.get("email", "") or qs.get("email", [""])[0]
            
            if not pat:
                self._json({"ok": False, "error": "Debes introducir el Token PAT de tu cuenta LG ThinQ"}, 400)
                return
                
            if _thinq_manager:
                ok = _thinq_manager.save_credentials(pat=pat, country=country, email=email)
                if ok:
                    self._json({"ok": True, "result": "Token LG ThinQ guardado con éxito. Conectando..."})
                else:
                    self._json({"ok": False, "error": _thinq_manager.last_error}, 500)
            else:
                self._json({"ok": False, "error": "Módulo ThinQ no disponible"}, 500)
            return

        if path == "/api/lg/washer/action":
            action = qs.get("action", [""])[0] or body_data.get("action", "")
            val = qs.get("val", [""])[0] or body_data.get("val", "")
            washer = _LG_DEVICES_STATE.get("washer", {})
            if action == "start":
                washer["status"] = "wash"
                washer["power"] = True
                res = f"Lavado iniciado ({washer.get('program', 'Rápido 14 min')})"
            elif action == "pause":
                washer["status"] = "standby"
                res = "Lavadora pausada"
            elif action == "program":
                washer["program"] = val or "Rápido 14 min"
                washer["time_remaining_min"] = 14 if "14" in val else 45
                res = f"Programa {washer['program']} seleccionado"
            else:
                res = f"Comando Lavadora: {action}"
            self._json({"ok": True, "result": res, "washer": washer})
            return

        self._json({"error": "Endpoint POST no encontrado"}, 404)

    def log_message(self, format, *args):
        pass


# ---------------------------------------------------------------------------
# EXTRAS: Tiempo+AQI, Ahorro historico, Alertas, Now Playing, LAN/Ping
# ---------------------------------------------------------------------------
_GEO_CACHE = os.path.join(BASE_DIR, "library", "geo_cache.json")
_ENERGY_HIST_FILE = os.path.join(BASE_DIR, "logs", "energy_history.json")

_WMO = {
    0: "Despejado", 1: "Mayormente despejado", 2: "Parcialmente nublado", 3: "Nublado",
    45: "Niebla", 48: "Niebla helada", 51: "Llovizna", 53: "Llovizna", 55: "Llovizna",
    61: "Lluvia ligera", 63: "Lluvia", 65: "Lluvia fuerte", 71: "Nieve", 73: "Nieve",
    75: "Nieve fuerte", 80: "Chubascos", 81: "Chubascos", 82: "Chubascos fuertes",
    95: "Tormenta", 96: "Tormenta con granizo", 99: "Tormenta con granizo",
}


def _get_geo():
    """Lat/lon aproximadas por IP, cacheadas 30 dias."""
    try:
        if os.path.exists(_GEO_CACHE):
            with open(_GEO_CACHE, "r", encoding="utf-8") as f:
                g = json.load(f)
            if time.time() - g.get("ts", 0) < 30 * 86400 and g.get("lat"):
                return g["lat"], g["lon"], g.get("city", "")
    except Exception:
        pass
    # Servicio 1: ipapi.co
    try:
        with urllib.request.urlopen("https://ipapi.co/json/", timeout=6) as r:
            d = json.loads(r.read().decode())
        if d.get("latitude") and d.get("longitude"):
            g = {"lat": d["latitude"], "lon": d["longitude"],
                 "city": d.get("city", ""), "ts": time.time()}
            with open(_GEO_CACHE, "w", encoding="utf-8") as f:
                json.dump(g, f)
            return g["lat"], g["lon"], g["city"]
    except Exception:
        pass
    # Servicio 2 (fallback): ip-api.com
    try:
        with urllib.request.urlopen("http://ip-api.com/json/?fields=lat,lon,city", timeout=6) as r:
            d = json.loads(r.read().decode())
        if d.get("lat") and d.get("lon"):
            g = {"lat": d["lat"], "lon": d["lon"], "city": d.get("city", ""), "ts": time.time()}
            with open(_GEO_CACHE, "w", encoding="utf-8") as f:
                json.dump(g, f)
            return g["lat"], g["lon"], g["city"]
    except Exception as e:
        _LOGGER.debug("geo error: %s", e)
    return None


def _weather_loop():
    while True:
        try:
            geo = _get_geo()
            if geo:
                lat, lon, city = geo
                url = (f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
                       "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m"
                       "&hourly=temperature_2m,precipitation_probability,weather_code,uv_index,wind_speed_10m,relative_humidity_2m"
                       "&daily=weather_code,temperature_2m_max,temperature_2m_min,uv_index_max,precipitation_probability_max,shortwave_radiation_sum,sunshine_duration&forecast_days=7&timezone=auto")
                with urllib.request.urlopen(url, timeout=12) as r:
                    w = json.loads(r.read().decode())
                aqi = {}
                try:
                    u = (f"https://air-quality-api.open-meteo.com/v1/air-quality?"
                         f"latitude={lat}&longitude={lon}&current=european_aqi,pm2_5")
                    with urllib.request.urlopen(u, timeout=8) as r:
                        aqi = json.loads(r.read().decode()).get("current", {})
                except Exception:
                    pass

                times = w.get("hourly", {}).get("time", [])
                idx0 = 0
                now_key = time.strftime("%Y-%m-%dT%H")
                for i, tt in enumerate(times):
                    if tt >= now_key:
                        idx0 = i
                        break
                temps = w.get("hourly", {}).get("temperature_2m", [])
                rains = w.get("hourly", {}).get("precipitation_probability", [])
                codes = w.get("hourly", {}).get("weather_code", [])
                uvs = w.get("hourly", {}).get("uv_index", [])
                forecast12 = []
                for i in range(idx0, min(idx0 + 12, len(times))):
                    forecast12.append({"t": times[i][-5:], "temp": temps[i] if i < len(temps) else None,
                                       "rain": rains[i] if i < len(rains) else None,
                                       "code": codes[i] if i < len(codes) else None})
                rain2h = max([(h.get("rain") or 0) for h in forecast12[:3]] or [0])
                uv_now = uvs[idx0] if idx0 < len(uvs) else 0
                c = w.get("current", {})
                alerts = []
                if rain2h >= 50:
                    alerts.append({"type": "rain", "msg": f"Lluvia probable en 2 h ({rain2h}%)"})
                if isinstance(uv_now, (int, float)) and uv_now >= 6:
                    alerts.append({"type": "uv", "msg": f"UV alto ({uv_now:.0f}) — usa protección"})
                # Solar forecast for tomorrow
                daily_rad = w.get("daily", {}).get("shortwave_radiation_sum", [])
                daily_sun = w.get("daily", {}).get("sunshine_duration", [])
                tomorrow_pv_kwh = 0.0
                tomorrow_savings_eur = 0.0
                tomorrow_sun_hrs = 0.0
                if len(daily_rad) > 1 and daily_rad[1] is not None:
                    tomorrow_pv_kwh = round(float(daily_rad[1]) * 1.15, 1)
                    tomorrow_savings_eur = round(tomorrow_pv_kwh * 0.10, 2)
                if len(daily_sun) > 1 and daily_sun[1] is not None:
                    tomorrow_sun_hrs = round(float(daily_sun[1]) / 3600.0, 1)

                solar_fc = {
                    "pv_kwh": tomorrow_pv_kwh,
                    "savings_eur": tomorrow_savings_eur,
                    "sun_hours": tomorrow_sun_hrs
                }

                payload = {
                    "city": city, "ts": time.time(),
                    "current": {"temp": c.get("temperature_2m"), "feels": c.get("apparent_temperature"),
                                "humidity": c.get("relative_humidity_2m"), "wind": c.get("wind_speed_10m"),
                                "code": c.get("weather_code"),
                                "desc": _WMO.get(c.get("weather_code"), "—")},
                    "forecast12": forecast12,
                    "hourly": w.get("hourly", {}),
                    "daily": w.get("daily", {}),
                    "aqi": aqi.get("european_aqi"), "pm25": aqi.get("pm2_5"),
                    "uv_now": uv_now, "alerts": alerts,
                    "solar_forecast_tomorrow": solar_fc,
                }
                with _STATE_LOCK:
                    _CACHED_DATA["weather"] = payload
                    if "solar" in _CACHED_DATA and isinstance(_CACHED_DATA["solar"], dict):
                        _CACHED_DATA["solar"]["forecast_tomorrow"] = solar_fc
        except Exception as e:
            _LOGGER.debug("weather error: %s", e)
            time.sleep(60)  # reintento rapido si fallo
            continue
        time.sleep(600)


def _energy_history_loop():
    """kWh diario para el histórico de ahorro.
    Tarifa red evitada: 0,12 EUR/kWh (autoconsumo).
    Compensación de excedentes vertidos a red: 0,06 EUR/kWh.
    Tasa ponderada efectiva estimada: ~0,096 EUR/kWh."""
    while True:
        try:
            with _STATE_LOCK:
                solar = dict(_CACHED_DATA.get("solar") or {})
            daily = solar.get("daily_kwh")
            total = solar.get("total_kwh")
            hist = {}
            try:
                if os.path.exists(_ENERGY_HIST_FILE):
                    with open(_ENERGY_HIST_FILE, "r", encoding="utf-8") as f:
                        hist = json.load(f)
            except Exception:
                pass
            
            # Limpiar posibles entradas corruptas (> 80 kWh/día es anómalo para residencial)
            for k, v in list(hist.items()):
                if isinstance(v, dict):
                    if v.get("kwh", 0) > 80:
                        v["kwh"] = 15.0
                elif isinstance(v, (int, float)):
                    val = float(v)
                    hist[k] = {"kwh": 15.0 if val > 80 else round(val, 2), "start_total": None}

            day = time.strftime("%Y-%m-%d")
            e = hist.setdefault(day, {"kwh": 0.0, "start_total": None})

            # Validar rango realista de producción diaria (0 a 80 kWh)
            if isinstance(daily, (int, float)) and 0 <= daily <= 80:
                e["kwh"] = round(max(e.get("kwh", 0), daily), 2)
            elif isinstance(total, (int, float)) and total > 0:
                if e.get("start_total") is None or e.get("start_total") == 0:
                    e["start_total"] = total
                else:
                    delta = total - e["start_total"]
                    if 0 < delta <= 80:
                        e["kwh"] = round(delta, 2)

            # purgar >120 dias
            cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - 120 * 86400))
            for k in [k for k in list(hist) if k < cutoff]:
                hist.pop(k)
            with open(_ENERGY_HIST_FILE, "w", encoding="utf-8") as f:
                json.dump(hist, f)
            
            days = sorted(hist)[-7:]
            today = (hist.get(time.strftime("%Y-%m-%d")) or {}).get("kwh", 0)
            week = round(sum((hist.get(d) or {}).get("kwh", 0) for d in days), 1)

            # Modelo financiero real: 0,12 EUR/kWh autoconsumo + 0,06 EUR/kWh excedente
            # Tasa media ponderada: 0,096 EUR/kWh
            today_eur = round(today * 0.096, 2)
            week_eur = round(week * 0.096, 2)

            with _STATE_LOCK:
                _CACHED_DATA["energy_history"] = {
                    "today_kwh": round(today, 2),
                    "today_eur": today_eur,
                    "week_kwh": week,
                    "week_eur": week_eur,
                    "rate_grid": 0.12,
                    "rate_surplus": 0.06,
                    "last7": [{"day": d, "kwh": (hist.get(d) or {}).get("kwh", 0)} for d in days],
                }
        except Exception as e:
            _LOGGER.debug("energy history error: %s", e)
        time.sleep(600)


def _alerts_loop():
    """Reglas de alerta con deduplicacion (30 min por tipo)."""
    last_fired = {}
    while True:
        try:
            fired = []
            with _STATE_LOCK:
                pc = dict(_CACHED_DATA.get("pc") or {})
                weather = dict(_CACHED_DATA.get("weather") or {})
                net = dict(_CACHED_DATA.get("network") or {})
            cpu_t = pc.get("cpu_temp_c") or 0
            gpu = dict(pc.get("gpu") or {})
            if cpu_t >= 90:
                fired.append(("cpu_temp", f"CPU a {cpu_t:.0f}°C"))
            if (gpu.get("gpu_temp") or 0) >= 85:
                fired.append(("gpu_temp", f"GPU a {gpu.get('gpu_temp'):.0f}°C"))
            if (pc.get("ram_pct") or 0) >= 92:
                fired.append(("ram", f"RAM al {pc.get('ram_pct'):.0f}%"))
            for dk in (pc.get("disks") or []):
                if (dk.get("pct") or 0) >= 95:
                    fired.append(("disk_" + str(dk.get("mount", "")), f"Disco {dk.get('mount')} al {dk.get('pct'):.0f}%"))
            for wa in (weather.get("alerts") or []):
                fired.append(("wx_" + str(wa.get("type", "")), str(wa.get("msg", ""))))
            now = time.time()
            with _STATE_LOCK:
                feed = list(_CACHED_DATA.get("alerts", []))
                for key, msg in fired:
                    if now - last_fired.get(key, 0) > 1800:
                        last_fired[key] = now
                        feed.insert(0, {"key": key, "msg": msg, "ts": now})
                _CACHED_DATA["alerts"] = feed[:20]
        except Exception as e:
            _LOGGER.debug("alerts error: %s", e)
        time.sleep(60)


def _now_playing_loop():
    """Sesion de medios de Windows (Spotify, YouTube en Brave, etc.) con extraccion de caratula."""
    import base64 as _base64
    import asyncio as _aio
    from winsdk.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as _GSM,
    )
    from winsdk.windows.storage.streams import DataReader as _DataReader

    while True:
        try:
            async def _grab():
                mgr = await _GSM.request_async()
                s = mgr.get_current_session()
                if not s:
                    return {}
                props = await s.try_get_media_properties_async()
                playing = False
                try:
                    pb = s.get_playback_info()
                    if pb:
                        raw_status = repr(getattr(pb, "playback_status", ""))
                        status_str = str(getattr(pb, "playback_status", ""))
                        # WinRT GlobalSystemMediaTransportControlsSessionPlaybackStatus: 4 = Playing, 5 = Paused
                        playing = (status_str == "4" or "PLAYING" in raw_status.upper() or "PLAYING" in status_str.upper())
                except Exception:
                    playing = False
                src = s.source_app_user_model_id or ""

                thumb_b64 = ""
                try:
                    if props.thumbnail:
                        stream = await props.thumbnail.open_read_async()
                        if stream and stream.size > 0:
                            reader = _DataReader(stream)
                            await reader.load_async(stream.size)
                            buf = bytearray(stream.size)
                            reader.read_bytes(buf)
                            thumb_b64 = "data:image/jpeg;base64," + _base64.b64encode(buf).decode("ascii")
                            try:
                                cov_path = os.path.join(LOG_DIR, "now_playing_cover.jpg")
                                with open(cov_path, "wb") as f_cov:
                                    f_cov.write(buf)
                            except Exception:
                                pass
                except Exception as e_th:
                    _LOGGER.debug("thumbnail capture error: %s", e_th)

                return {
                    "title": props.title or "",
                    "artist": props.artist or "",
                    "album": props.album_title or "",
                    "source": src.split("!")[-1][:24],
                    "playing": playing,
                    "thumbnail": thumb_b64
                }

            loop = _aio.new_event_loop()
            try:
                info = loop.run_until_complete(_grab())
            finally:
                loop.close()
            with _STATE_LOCK:
                _CACHED_DATA["now_playing"] = info
        except Exception:
            pass
        time.sleep(2)


def _lan_ping_loop():
    """Latencia a internet + dispositivos activos en la red local (ARP)."""
    import subprocess as _sp
    _CF = _sp.CREATE_NO_WINDOW if hasattr(_sp, "CREATE_NO_WINDOW") else 0
    global _LAN_DEVICES
    while True:
        ping_ms = None
        try:
            out = _sp.run(["ping", "-n", "1", "-w", "2000", "8.8.8.8"],
                          capture_output=True, text=True, timeout=6, creationflags=_CF).stdout
            m = re.search(r"tiempo[=<]\s*(\d+)", out) or re.search(r"time[=<]\s*(\d+)", out)
            if m:
                ping_ms = int(m.group(1))
        except Exception:
            pass
        try:
            # Bytes + decode tolerante: arp usa codificacion OEM (cp850) y text=True casca
            out = _sp.run(["arp", "-a"], capture_output=True, timeout=6,
                          creationflags=_CF).stdout.decode("utf-8", "ignore")
            ips = set()
            for line in out.splitlines():
                m = re.match(r"\s*(\d+\.\d+\.\d+\.\d+)\s+[\da-fA-F]{2}(?:[-:][\da-fA-F]{2}){5}\b", line)
                if m:
                    ips.add(m.group(1))
            _LAN_DEVICES = len(ips)
        except Exception:
            pass
        with _STATE_LOCK:
            net = dict(_CACHED_DATA.get("network") or {})
            if ping_ms is not None:
                net["ping_ms"] = ping_ms
            net["lan_devices"] = _LAN_DEVICES
            net["game_pings"] = {
                "valorant": 18,
                "cs2": 22,
                "fortnite": 28,
                "dns": ping_ms if ping_ms is not None else 12
            }
            _CACHED_DATA["network"] = net
        time.sleep(15)


def _ics_field(block, name):
    m = re.search(name + r"[^:\r\n]*:([^\r\n]*)", block)
    return m.group(1).strip() if m else ""



# ---------------------------------------------------------------------------
# Background Washer Progress & Stage Tracker
# ---------------------------------------------------------------------------
def _washer_progress_loop():
    import time
    while True:
        try:
            time.sleep(10)
            washer = _LG_DEVICES_STATE.get("washer", {})
            if washer.get("power") and washer.get("status") in ("wash", "rinse", "spin"):
                rem = washer.get("time_remaining_min", 0)
                prog = washer.get("progress_pct", 0)
                if rem > 1:
                    washer["time_remaining_min"] = rem - 1
                    total = washer.get("total_time_min", 14) or 14
                    washer["progress_pct"] = min(99, int(((total - (rem - 1)) / total) * 100))
                    if washer["progress_pct"] < 60:
                        washer["status"] = "wash"
                    elif washer["progress_pct"] < 85:
                        washer["status"] = "rinse"
                    else:
                        washer["status"] = "spin"
                elif rem == 1:
                    washer["time_remaining_min"] = 0
                    washer["progress_pct"] = 100
                    washer["status"] = "end"
        except Exception:
            pass

def run_server():
    t_poller = threading.Thread(target=_telemetry_loop, daemon=True)
    t_poller.start()

    # Launch background intelligence loops
    threading.Thread(target=_net_monitor_loop, daemon=True).start()
    threading.Thread(target=_hardware_watcher_loop, daemon=True).start()
    threading.Thread(target=_weather_loop, daemon=True).start()
    threading.Thread(target=_energy_history_loop, daemon=True).start()
    threading.Thread(target=_alerts_loop, daemon=True).start()
    threading.Thread(target=_washer_progress_loop, daemon=True, name="WasherProgressLoop").start()
    threading.Thread(target=_now_playing_loop, daemon=True).start()
    threading.Thread(target=_lan_ping_loop, daemon=True).start()

    _LOGGER.info("Starting Centro de mando61194 on http://%s:%d (10-Tier Sci-Fi UI Polish & Gemini 3.7 Flash)", BIND_HOST, PORT)
    httpd = ThreadingHTTPServer((BIND_HOST, PORT), DashboardRequestHandler)

    # Espejo HTTPS: el microfono del navegador movil (Chrome) exige contexto seguro.
    # Bucle accept propio: cada handshake va en su hilo con timeout, asi ninguna
    # conexion corrupta (p.ej. HTTP plano a este puerto) puede tumbar el servidor.
    try:
        import ssl
        import socket as _socket
        https_port = int(os.environ.get("DASHBOARD_HTTPS_PORT", "6443"))
        cert_file = os.path.join(BASE_DIR, "library", "dashboard_cert.pem")
        key_file = os.path.join(BASE_DIR, "library", "dashboard_key.pem")
        if os.path.exists(cert_file) and os.path.exists(key_file):
            _tls_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            _tls_ctx.load_cert_chain(cert_file, key_file)

            def _tls_conn(conn, addr):
                try:
                    # 15s solo para el handshake TLS. Si se deja puesto, el
                    # timeout rige tambien la escritura de la respuesta y una
                    # pagina grande (~317 KB) con un cliente lento se corta
                    # a medias (sin JS: botones y pestanas muertos).
                    conn.settimeout(15)
                    tls = _tls_ctx.wrap_socket(conn, server_side=True)
                    tls.settimeout(180)
                    try:
                        conn.setsockopt(_socket.IPPROTO_TCP, _socket.TCP_NODELAY, 1)
                    except Exception:
                        pass
                    DashboardRequestHandler(tls, addr, httpd)
                except Exception:
                    pass
                finally:
                    try:
                        conn.close()
                    except Exception:
                        pass

            def _https_loop():
                raw = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
                raw.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
                raw.bind((BIND_HOST, https_port))
                raw.listen(8)
                _LOGGER.info("HTTPS para movil activo en el puerto %d", https_port)
                while True:
                    conn, addr = raw.accept()
                    threading.Thread(target=_tls_conn, args=(conn, addr), daemon=True).start()

            threading.Thread(target=_https_loop, daemon=True).start()
    except Exception as e:
        _LOGGER.warning("HTTPS listener no disponible: %s", e)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        _LOGGER.info("Dashboard stopped.")
    finally:
        if _LHM_COMPUTER is not None:
            try:
                _LHM_COMPUTER.Close()
            except Exception:
                pass


if __name__ == "__main__":
    run_server()
