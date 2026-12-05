#!/usr/bin/env python
"""AC Midea Web Control - interfaz web para controlar el aire acondicionado via msmart-ng.

Seguridad:
  - Todas las mutaciones (power/mode/temp/fan) se hacen por POST (CSRF-safe).
  - Acceso protegido por token Bearer (variable de entorno AC_WEB_TOKEN).
    Si la variable no está definida, el servidor se niega a arrancar.
  - El bind por defecto es 127.0.0.1 (solo localhost). Para exponerlo a la LAN
    o a un tunel, define AC_WEB_HOST=0.0.0.0 — pero SIEMPRE con un token.
Credenciales del AC:
  - Se leen de library/midea_ac_credentials.json por defecto, o de variables de
    entorno (AC_IP, AC_PORT, AC_DEVICE_ID, AC_TOKEN, AC_KEY) si se prefieren.
"""

import json
import logging
import os
import secrets
import sys
import time
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from msmart.device import AirConditioner

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

from logging.handlers import RotatingFileHandler

# Sin consola: pythonw.exe (stdout None) o lanzado por el watchdog (stdout -> nul).
# En esos casos el log va a archivo; solo se escribe en pantalla si hay terminal.
# (En Windows "nul" dice ser una consola con isatty(), por eso se mira tambien pythonw.)
try:
    _running_hidden = (sys.stdout is None
                       or os.path.basename(sys.executable).lower() == "pythonw.exe"
                       or not sys.stdout.isatty())
except Exception:
    _running_hidden = True
if sys.stderr is None:
    sys.stderr = open(LOG_DIR / "ac_web_stderr.log", "a", encoding="utf-8")
if sys.stdout is None:
    # Los print() sueltos van al log de errores; el log principal lo gestiona
    # RotatingFileHandler (si stdout tuviera abierto ese mismo archivo, Windows
    # no dejaria rotarlo).
    sys.stdout = sys.stderr

if _running_hidden:
    # Antes el log crecia sin limite (272.000 lineas con el aire sin responder).
    _log_handler = RotatingFileHandler(LOG_DIR / "ac_web_stdout.log", maxBytes=2_000_000,
                                       backupCount=3, encoding="utf-8", delay=True)
else:
    _log_handler = logging.StreamHandler(sys.stdout)

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    handlers=[_log_handler]
)
_LOGGER = logging.getLogger("ac_web")
# msmart escribe una linea INFO por cada conexion nueva ("Creating new connection..."):
# solo nos interesan sus avisos y errores.
logging.getLogger("msmart").setLevel(logging.WARNING)

BASE_DIR = Path(__file__).resolve().parent
CREDS_PATH = BASE_DIR / "library" / "midea_ac_credentials.json"
TEMPLATE_PATH = BASE_DIR / "templates" / "ac_index.html"


async def _discover_midea_ac(known_device_id: int, timeout: int = 5):
    """Descubre en LAN un dispositivo Midea por device_id usando broadcast UDP.

    Returns (ip, port) o (None, None) si no se encuentra. Si se encuentra y el
    IP cambió, actualiza el JSON de credenciales para que quede persistido.
    """
    try:
        from msmart.discover import Discover
    except ImportError:
        _LOGGER.error("msmart library not installed, cannot discover")
        return None, None
    try:
        _LOGGER.info("Buscando Midea AC en LAN (timeout=%ds)...", timeout)
        devices = await Discover.discover(timeout=timeout, auto_connect=False)
        for dev in devices:
            if dev.id == known_device_id:
                new_ip, new_port = str(dev.ip), dev.port
                _LOGGER.info("Midea AC encontrado en %s:%d", new_ip, new_port)
                try:
                    with open(CREDS_PATH) as f:
                        creds = json.load(f)
                    if creds.get("ip") != new_ip:
                        creds["ip"] = new_ip
                        with open(CREDS_PATH, "w") as f:
                            json.dump(creds, f, indent=2)
                        _LOGGER.info("IP del AC actualizada en %s -> %s", CREDS_PATH, new_ip)
                except Exception as e:
                    _LOGGER.warning("No se pudo actualizar el JSON de credenciales: %s", e)
                return new_ip, new_port
        _LOGGER.warning("No se encontro Midea AC id=%d (se hallaron %d dispositivos)",
                        known_device_id, len(devices))
    except Exception as e:
        _LOGGER.error("Error en descubrimiento Midea AC: %s", e)
    return None, None


# --- Authentication ---------------------------------------------------------
# The token authorizes every API call. Reads env var or WEB_TOKEN.txt.
AUTH_TOKEN = os.environ.get("AC_WEB_TOKEN")
if not AUTH_TOKEN:
    _token_file = BASE_DIR / "WEB_TOKEN.txt"
    if _token_file.exists():
        AUTH_TOKEN = _token_file.read_text(encoding="utf-8").strip()
if not AUTH_TOKEN:
    _LOGGER.error(
        "AC_WEB_TOKEN no definido ni archivo WEB_TOKEN.txt encontrado."
    )

_security = HTTPBearer(auto_error=False)


def verify_token(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(_security),
) -> str:
    """Valida el token Bearer en cada peticion. Aplica a TODOS los endpoints."""
    if not AUTH_TOKEN:
        raise HTTPException(status_code=503, detail="Servidor sin token configurado")
    provided = creds.credentials if creds else None
    # secrets.compare_digest evata timing attacks y nunca lanza con None.
    if not provided or not secrets.compare_digest(provided, AUTH_TOKEN):
        raise HTTPException(status_code=401, detail="Token invalido o ausente")
    return AUTH_TOKEN


from contextlib import asynccontextmanager

_device = None
_device_lock = None  # asyncio.Lock se crea en startup (necesita loop)

@asynccontextmanager
async def lifespan(app: FastAPI):
    global _device_lock
    import asyncio
    _device_lock = asyncio.Lock()
    yield

app = FastAPI(title="AC Midea Control", lifespan=lifespan)

MODE_NAMES = {
    1: "AUTO", 2: "FRIO", 3: "SECO",
    4: "CALOR", 5: "VENT", 6: "S.DRY",
}
MODE_VALUES = {v: k for k, v in MODE_NAMES.items()}

FAN_NAMES = {
    20: "SILEN", 40: "BAJO", 60: "MEDIO",
    80: "ALTO", 100: "MÁX", 102: "AUTO",
}

def _load_creds() -> dict:
    """Carga credenciales del AC: primero variables de entorno, luego JSON."""
    env = {k: os.environ.get(k) for k in ("AC_IP", "AC_PORT", "AC_DEVICE_ID", "AC_TOKEN", "AC_KEY")}
    if all(env.values()):
        _LOGGER.debug("Credenciales AC cargadas desde variables de entorno")
        return {
            "ip": env["AC_IP"],
            "port": int(env["AC_PORT"]),
            "device_id": int(env["AC_DEVICE_ID"]),
            "token": env["AC_TOKEN"],
            "key": env["AC_KEY"],
        }
    try:
        with open(CREDS_PATH) as f:
            _LOGGER.debug("Credenciales AC cargadas desde %s", CREDS_PATH)
            return json.load(f)
    except FileNotFoundError:
        raise RuntimeError(
            f"No se encontraron credenciales del AC. Definelas por variables de entorno "
            f"(AC_IP, AC_PORT, AC_DEVICE_ID, AC_TOKEN, AC_KEY) o crea {CREDS_PATH}"
        )


async def _get_device() -> AirConditioner:
    global _device
    async with _device_lock:
        if _device is None:
            if time.time() < _next_attempt:
                raise RuntimeError("El aire no responde (en espera antes de reintentar)")
            creds = _load_creds()
            dev = AirConditioner(
                ip=creds["ip"],
                device_id=creds["device_id"],
                port=creds["port"],
            )
            try:
                await dev.authenticate(token=creds["token"], key=creds["key"])
            except Exception as e:
                _register_result(False)
                _LOGGER.debug("AC authenticate error: %s", e)
                raise
            dev.enable_energy_usage_requests = True
            _device = dev
            _LOGGER.info("AC autenticado exitosamente")
        return _device


_last_refresh_time = 0.0
_cached_status = None
_CACHE_TTL = 3.0

# --- Espera creciente cuando el aire no responde ------------------------------
# La pantalla pide /api/status cada pocos segundos. Si el aire no contesta
# (modulo WiFi colgado, sin corriente...), no tiene sentido intentarlo en cada
# peticion: se espera 5 s, 10 s, 20 s... hasta 5 min entre intentos, y mientras
# tanto se devuelve el ultimo estado conocido marcado como "online": False.
_BACKOFF_MIN = 5.0
_BACKOFF_MAX = 300.0
_offline_since = None     # time.time() del primer fallo seguido, o None si responde
_offline_failures = 0
_next_attempt = 0.0       # no volver a contactar con el aire antes de esta hora
_last_offline_log = 0.0
_OFFLINE_LOG_EVERY = 600.0  # recordatorio en el log cada 10 min mientras siga caido


def _register_result(online: bool):
    """Actualiza el estado de disponibilidad del aire tras cada intento."""
    global _offline_since, _offline_failures, _next_attempt, _last_offline_log
    now = time.time()
    if online:
        if _offline_since is not None:
            _LOGGER.info("El aire vuelve a responder tras %d s sin conexion (%d intentos fallidos)",
                         int(now - _offline_since), _offline_failures)
        _offline_since = None
        _offline_failures = 0
        _next_attempt = 0.0
        return
    _offline_failures += 1
    wait = min(_BACKOFF_MAX, _BACKOFF_MIN * (2 ** (_offline_failures - 1)))
    _next_attempt = now + wait
    if _offline_since is None:
        _offline_since = now
        _last_offline_log = now
        _LOGGER.warning("El aire no responde; se reintentara con espera creciente (hasta %d s)",
                        int(_BACKOFF_MAX))
    elif now - _last_offline_log >= _OFFLINE_LOG_EVERY:
        _last_offline_log = now
        _LOGGER.warning("El aire sigue sin responder desde hace %d min (%d intentos). Proximo intento en %d s",
                        int((now - _offline_since) / 60), _offline_failures, int(wait))


def _with_availability(status: Optional[dict]) -> Optional[dict]:
    if status is None:
        return None
    out = dict(status)
    out["online"] = _offline_since is None
    if _offline_since is not None:
        out["offline_since"] = int(_offline_since)
    return out


async def _refresh(force: bool = False):
    global _device, _last_refresh_time, _cached_status
    dev = await _get_device()
    now = time.time()
    if not force and _cached_status and (now - _last_refresh_time) < _CACHE_TTL:
        return dev
    if not force and now < _next_attempt:
        return dev  # en espera: no molestar al aire, se usa el ultimo estado
    async with _device_lock:
        try:
            await dev.refresh()
            _last_refresh_time = time.time()
            # msmart no lanza excepcion si no hay respuesta: lo indica con dev.online
            _register_result(bool(dev.online))
            if dev.online or _cached_status is None:
                _cached_status = _status_dict(dev)
        except Exception as e:
            _register_result(False)
            _LOGGER.debug("AC refresh error: %s", e)
    return dev


async def _apply():
    global _device, _last_refresh_time, _cached_status
    dev = await _get_device()
    async with _device_lock:
        try:
            await dev.apply()
        except Exception as e:
            _register_result(False)
            _LOGGER.warning("AC apply error: %s", e)
            raise
        _register_result(bool(dev.online))
        if not dev.online:
            raise RuntimeError("El aire no responde; la orden no se ha podido enviar")
        _last_refresh_time = time.time()
        _cached_status = _status_dict(dev)


def _status_dict(dev):
    return {
        "power": dev.power_state,
        "mode": MODE_NAMES.get(dev.operational_mode.value, str(dev.operational_mode.name)),
        "mode_code": dev.operational_mode.value,
        "target_temp": dev.target_temperature,
        "indoor_temp": dev.indoor_temperature,
        "outdoor_temp": dev.outdoor_temperature,
        "fan_speed": FAN_NAMES.get(dev.fan_speed if isinstance(dev.fan_speed, int) else dev.fan_speed.value, str(dev.fan_speed)),
        "fan_speed_code": dev.fan_speed if isinstance(dev.fan_speed, int) else dev.fan_speed.value,
        "eco": dev.eco,
        "turbo": dev.turbo,
        "swing": dev.swing_mode.name,
        "error": dev.error_code,
        "display_on": dev.display_on,
        "total_energy": dev.get_total_energy_usage(),
        "current_energy": dev.get_current_energy_usage(),
        "real_time_power": dev.get_real_time_power_usage(),
        "self_clean": bool(getattr(dev, "self_clean_active", False)),
        "filter_alert": bool(getattr(dev, "filter_alert", False)),
    }


@app.get("/", response_class=HTMLResponse)
async def index():
    """Devuelve la UI. El JS pide el token al usuario y lo envia como Bearer."""
    return HTMLResponse(TEMPLATE_PATH.read_text(encoding="utf-8"))


@app.get("/api/status", dependencies=[Depends(verify_token)])
async def api_status():
    try:
        dev = await _refresh()
        return {"status": _with_availability(_cached_status or _status_dict(dev))}
    except Exception as e:
        if _cached_status:
            return {"status": _with_availability(_cached_status)}
        return {"error": str(e)}


@app.post("/api/power", dependencies=[Depends(verify_token)])
async def api_power(on: bool = Query(...)):
    try:
        dev = await _get_device()
        dev.power_state = on
        await _apply()
        return {"status": _status_dict(dev)}
    except Exception as e:
        return {"error": str(e)}


MODE_MAP = {
    "AUTO": AirConditioner.OperationalMode.AUTO,
    "FRÍO": AirConditioner.OperationalMode.COOL,
    "FRIO": AirConditioner.OperationalMode.COOL,
    "COOL": AirConditioner.OperationalMode.COOL,
    "1": AirConditioner.OperationalMode.AUTO,
    "2": AirConditioner.OperationalMode.COOL,
    "CALOR": AirConditioner.OperationalMode.HEAT,
    "HEAT": AirConditioner.OperationalMode.HEAT,
    "4": AirConditioner.OperationalMode.HEAT,
    "SECO": AirConditioner.OperationalMode.DRY,
    "DRY": AirConditioner.OperationalMode.DRY,
    "DESHUMIDIFICAR": AirConditioner.OperationalMode.DRY,
    "3": AirConditioner.OperationalMode.DRY,
    "VENT": AirConditioner.OperationalMode.FAN_ONLY,
    "VENTILADOR": AirConditioner.OperationalMode.FAN_ONLY,
    "FAN": AirConditioner.OperationalMode.FAN_ONLY,
    "FAN_ONLY": AirConditioner.OperationalMode.FAN_ONLY,
    "5": AirConditioner.OperationalMode.FAN_ONLY,
}

FAN_MAP = {
    "AUTO": AirConditioner.FanSpeed.AUTO,
    "102": AirConditioner.FanSpeed.AUTO,
    "SILENCIOSO": AirConditioner.FanSpeed.SILENT,
    "SILENT": AirConditioner.FanSpeed.SILENT,
    "SILEN": AirConditioner.FanSpeed.SILENT,
    "MUTE": AirConditioner.FanSpeed.SILENT,
    "20": AirConditioner.FanSpeed.SILENT,
    "BAJO": AirConditioner.FanSpeed.LOW,
    "LOW": AirConditioner.FanSpeed.LOW,
    "40": AirConditioner.FanSpeed.LOW,
    "MEDIO": AirConditioner.FanSpeed.MEDIUM,
    "MED": AirConditioner.FanSpeed.MEDIUM,
    "MEDIUM": AirConditioner.FanSpeed.MEDIUM,
    "60": AirConditioner.FanSpeed.MEDIUM,
    "ALTO": AirConditioner.FanSpeed.HIGH,
    "HIGH": AirConditioner.FanSpeed.HIGH,
    "80": AirConditioner.FanSpeed.HIGH,
    "MAX": AirConditioner.FanSpeed.MAX,
    "MAXIMO": AirConditioner.FanSpeed.MAX,
    "100": AirConditioner.FanSpeed.MAX,
}


@app.post("/api/mode", dependencies=[Depends(verify_token)])
async def api_mode(mode: str = Query(...)):
    try:
        target_mode = MODE_MAP.get(str(mode).upper().strip())
        if target_mode is None:
            return {"error": f"Modo invalido: {mode}"}
        dev = await _get_device()
        dev.operational_mode = target_mode
        await _apply()
        return {"status": _status_dict(dev)}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/temp", dependencies=[Depends(verify_token)])
async def api_temp(temp: float = Query(...)):
    try:
        if temp < 0 or temp > 50:
            return {"error": "Temperatura fuera de rango (0-50)"}
        dev = await _get_device()
        dev.target_temperature = temp
        await _apply()
        return {"status": _status_dict(dev)}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/fan", dependencies=[Depends(verify_token)])
async def api_fan(speed: str = Query(...)):
    try:
        target_speed = FAN_MAP.get(str(speed).upper().strip())
        if target_speed is None:
            return {"error": f"Velocidad invalida: {speed}"}
        dev = await _get_device()
        dev.fan_speed = target_speed
        await _apply()
        return {"status": _status_dict(dev)}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/eco", dependencies=[Depends(verify_token)])
async def api_eco(enable: bool = Query(True)):
    try:
        dev = await _get_device()
        dev.eco = enable
        await _apply()
        return {"status": _status_dict(dev)}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/turbo", dependencies=[Depends(verify_token)])
async def api_turbo(enable: bool = Query(True)):
    try:
        dev = await _get_device()
        dev.turbo = enable
        await _apply()
        return {"status": _status_dict(dev)}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/clean", dependencies=[Depends(verify_token)])
async def api_clean():
    try:
        dev = await _get_device()
        await dev.start_self_clean()
        return {"status": _status_dict(dev), "message": "Modo autolimpieza i-Clean iniciado exitosamente"}
    except Exception as e:
        return {"error": str(e)}


SWING_MAP = {
    "OFF": AirConditioner.SwingMode.OFF,
    "FIJO": AirConditioner.SwingMode.OFF,
    "NONE": AirConditioner.SwingMode.OFF,
    "0": AirConditioner.SwingMode.OFF,
    "VERTICAL": AirConditioner.SwingMode.VERTICAL,
    "VERT": AirConditioner.SwingMode.VERTICAL,
    "1": AirConditioner.SwingMode.VERTICAL,
    "HORIZONTAL": AirConditioner.SwingMode.HORIZONTAL,
    "HORIZ": AirConditioner.SwingMode.HORIZONTAL,
    "2": AirConditioner.SwingMode.HORIZONTAL,
    "BOTH": AirConditioner.SwingMode.BOTH,
    "AMBAS": AirConditioner.SwingMode.BOTH,
    "3D": AirConditioner.SwingMode.BOTH,
    "3": AirConditioner.SwingMode.BOTH,
}


@app.post("/api/swing", dependencies=[Depends(verify_token)])
async def api_swing(mode: str = Query(...)):
    try:
        target_swing = SWING_MAP.get(str(mode).upper().strip())
        if target_swing is None:
            return {"error": f"Modo de oscilación inválido: {mode}"}
        dev = await _get_device()
        dev.swing_mode = target_swing
        await _apply()
        return {"status": _status_dict(dev)}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/display", dependencies=[Depends(verify_token)])
async def api_display(enable: Optional[bool] = Query(None)):
    try:
        dev = await _get_device()
        await dev.toggle_display()
        return {"status": _status_dict(dev)}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/toggle", dependencies=[Depends(verify_token)])
async def api_toggle():
    try:
        dev = await _get_device()
        dev.power_state = not dev.power_state
        await _apply()
        return {"status": _status_dict(dev)}
    except Exception as e:
        return {"error": str(e)}


if __name__ == "__main__":
    import sys
    if sys.platform == "win32":
        import ctypes
        _ac_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Global\\TuringACWeb_SingleInstance_Mutex")
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            sys.exit(0)

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if not AUTH_TOKEN:
        raise SystemExit(
            "AC_WEB_TOKEN no definido ni WEB_TOKEN.txt encontrado."
        )
    host = os.environ.get("AC_WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("AC_WEB_PORT", "8080"))
    _LOGGER.info("=== AC Midea Web Control ===")
    _LOGGER.info("Escuchando en http://%s:%d (requiere token Bearer)", host, port)
    # Eco-mode: sin access_log (antes 1 linea por request -> ac_web_stdout.log de 47 MB)
    uvicorn.run(app, host=host, port=port, log_config=None, access_log=False, log_level="warning")
