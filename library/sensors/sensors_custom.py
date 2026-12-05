# SPDX-License-Identifier: GPL-3.0-or-later
#
# turing-smart-screen-python - a Python system monitor and library for USB-C displays like Turing Smart Screen or XuanFang
# https://github.com/mathoudebine/turing-smart-screen-python/
#
# Copyright (C) 2021 Matthieu Houdebine (mathoudebine)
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

# This file allows to add custom data source as sensors and display them in System Monitor themes
# There is no limitation on how much custom data source classes can be added to this file
# See CustomDataExample theme for the theme implementation part

import math
import os
import platform
import time
from abc import ABC, abstractmethod
from typing import List
from urllib.parse import parse_qs, urlparse
from library.log import logger
from library import config



# Custom data classes must be implemented in this file, inherit the CustomDataSource and implement its 2 methods
class CustomDataSource(ABC):
    @abstractmethod
    def as_numeric(self) -> float:
        # Numeric value will be used for graph and radial progress bars
        # If there is no numeric value, keep this function empty
        pass

    @abstractmethod
    def as_string(self) -> str:
        # Text value will be used for text display and radial progress bar inner text
        # Numeric value can be formatted here to be displayed as expected
        # It is also possible to return a text unrelated to the numeric value
        # If this function is empty, the numeric value will be used as string without formatting
        pass

    @abstractmethod
    def last_values(self) -> List[float]:
        # List of last numeric values will be used for plot graph
        # If you do not want to draw a line graph or if your custom data has no numeric values, keep this function empty
        pass


# Example for a custom data class that has numeric and text values
class ExampleCustomNumericData(CustomDataSource):
    # This list is used to store the last 10 values to display a line graph
    last_val = [math.nan] * 10  # By default, it is filed with math.nan values to indicate there is no data stored

    def as_numeric(self) -> float:
        # Numeric value will be used for graph and radial progress bars
        # Here a Python function from another module can be called to get data
        # Example: self.value = my_module.get_rgb_led_brightness() / audio.system_volume() ...
        self.value = 75.845

        # Store the value to the history list that will be used for line graph
        self.last_val.append(self.value)
        # Also remove the oldest value from history list
        self.last_val.pop(0)

        return self.value

    def as_string(self) -> str:
        # Text value will be used for text display and radial progress bar inner text.
        # Numeric value can be formatted here to be displayed as expected
        # It is also possible to return a text unrelated to the numeric value
        # If this function is empty, the numeric value will be used as string without formatting
        # Example here: format numeric value: add unit as a suffix, and keep 1 digit decimal precision
        return f'{self.value:>5.1f}%'
        # Important note! If your numeric value can vary in size, be sure to display it with a default size.
        # E.g. if your value can range from 0 to 9999, you need to display it with at least 4 characters every time.
        # --> return f'{self.as_numeric():>4}%'
        # Otherwise, part of the previous value can stay displayed ("ghosting") after a refresh

    def last_values(self) -> List[float]:
        # List of last numeric values will be used for plot graph
        return self.last_val


# Example for a custom data class that only has text values
class ExampleCustomTextOnlyData(CustomDataSource):
    def as_numeric(self) -> float:
        # If there is no numeric value, keep this function empty
        pass

    def as_string(self) -> str:
        # If a custom data class only has text values, it won't be possible to display graph or radial bars
        return "Python: " + platform.python_version()

    def last_values(self) -> List[float]:
        # If a custom data class only has text values, it won't be possible to display line graph
        pass


# ---------------------------------------------------------------------------
# Midea AC Integration via msmart-ng
# ---------------------------------------------------------------------------
# Runs a background thread with asyncio event loop to periodically refresh
# AC data over LAN. Saved token/key used for local-only auth (no cloud login).
# ---------------------------------------------------------------------------

import asyncio
import json
import logging
import os
import platform
import socket
import threading
import time
import requests
from collections import deque

_AC_LOGGER = logging.getLogger(__name__)

_CREDS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "..", "midea_ac_credentials.json")


def _load_midea_creds() -> dict:
    """Carga credenciales del AC: variables de entorno primero, luego JSON.

    Prioriza AC_IP/AC_PORT/AC_DEVICE_ID/AC_TOKEN/AC_KEY; si faltan, usa el JSON.
    Asi se puede evitar dejar secretos en disco (y el JSON queda solo para dev).
    """
    env = {k: os.environ.get(k)
           for k in ("AC_IP", "AC_PORT", "AC_DEVICE_ID", "AC_TOKEN", "AC_KEY")}
    if all(env.values()):
        _AC_LOGGER.info("Midea AC: credenciales desde variables de entorno")
        return {
            "ip": env["AC_IP"],
            "port": int(env["AC_PORT"]),
            "device_id": int(env["AC_DEVICE_ID"]),
            "token": env["AC_TOKEN"],
            "key": env["AC_KEY"],
        }
    try:
        with open(_CREDS_PATH) as f:
            _AC_LOGGER.info("Midea AC: credenciales desde %s", _CREDS_PATH)
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}  # manejado por el llamador


class _MideaACMonitor:
    _instance = None
    _lock = threading.Lock()
    _CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "logs", "midea_cache.json")

    def __init__(self):
        self._loop = None
        self._thread = None
        self._running = False

        self._session = requests.Session()
        self._cache = {
            "power_state": False,
            "indoor_temperature": None,
            "outdoor_temperature": None,
            "target_temperature": None,
            "operational_mode": None,
            "fan_speed": None,
            "eco": False,
            "turbo": False,
            "error_code": 0,
            "total_energy": None,
            "current_energy": None,
            "real_time_power": None,
            "filter_alert": False,
            # Potencia instantanea calculada a partir del contador acumulado.
            # Muchos splits Midea no exponen real_time_power por LAN, asi que
            # derivamos los W midiendo cuánto sube total_energy entre lecturas.
            "derived_power_w": 0.0,
        }
        self._cache_lock = threading.Lock()
        self._ready = threading.Event()
        # Ring buffer de potencia instantanea por tick.
        self._tick_powers = deque(maxlen=3)
        self._last_total = None
        self._last_tick_ts = None
        self._power_w = 0.0
        self._zero_since = None  # timestamp: desde cuando el AC lleva en 0 W
        self._auth_token = ""
        self._load_disk_cache()

    def _load_disk_cache(self):
        try:
            if os.path.exists(self._CACHE_FILE):
                with open(self._CACHE_FILE, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    if isinstance(saved, dict) and "target_temperature" in saved:
                        with self._cache_lock:
                            self._cache.update(saved)
                        self._ready.set()
        except Exception as e:
            _AC_LOGGER.debug("Could not load midea disk cache: %s", e)

    def _save_disk_cache(self):
        try:
            os.makedirs(os.path.dirname(self._CACHE_FILE), exist_ok=True)
            with open(self._CACHE_FILE, "w", encoding="utf-8") as f:
                with self._cache_lock:
                    json.dump(self._cache, f)
        except Exception as e:
            _AC_LOGGER.debug("Could not save midea disk cache: %s", e)

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def _update_cache(self, device):
        with self._cache_lock:
            power_on = device.power_state
            self._cache["power_state"] = power_on
            self._cache["indoor_temperature"] = device.indoor_temperature
            self._cache["outdoor_temperature"] = device.outdoor_temperature
            self._cache["target_temperature"] = device.target_temperature
            self._cache["operational_mode"] = device.operational_mode
            self._cache["fan_speed"] = device.fan_speed
            self._cache["eco"] = device.eco
            self._cache["turbo"] = device.turbo
            self._cache["error_code"] = device.error_code
            total = device.get_total_energy_usage()
            self._cache["total_energy"] = total
            self._cache["current_energy"] = device.get_current_energy_usage()
            rt_power = device.get_real_time_power_usage()
            _AC_LOGGER.info("AC real_time_power raw: %s (total_energy=%s, current_energy=%s)",
                            rt_power, total, device.get_current_energy_usage())
            self._cache["real_time_power"] = rt_power
            self._cache["filter_alert"] = bool(getattr(device, "filter_alert", False))

            # --- Potencia derivada (W) por tick con buffer suavizador ---
            # El contador avanza en saltos de 0.01 kWh. En cada salto
            # calculamos la potencia instantanea del intervalo y la
            # promediamos con las ultimas N lecturas de tick para
            # obtener un valor estable que converge a la media real.
            now = time.time()
            if not power_on:
                self._cache["derived_power_w"] = 0.0
                self._power_w = 0.0
                self._zero_since = now
                self._tick_powers.clear()
                self._last_total = None
                self._last_tick_ts = None
            else:
                if total is not None and self._last_total is not None:
                    delta = total - self._last_total
                    if delta > 0 and self._last_tick_ts is not None:
                        dt = now - self._last_tick_ts
                        if dt > 0:
                            inst_w = max(0.0, round(
                                delta * 3600.0 * 1000.0 / dt))
                            self._tick_powers.append(inst_w)
                            self._power_w = round(
                                sum(self._tick_powers) / len(self._tick_powers))
                            self._zero_since = None
                        self._last_tick_ts = now
                elif total is not None and self._last_total is None:
                    self._last_tick_ts = now  # primera lectura: fijamos linea de base

                self._last_total = total

                # Si llevamos mas de 180s sin tick, el compresor se paro
                if (self._power_w > 0 and self._last_tick_ts is not None
                        and (now - self._last_tick_ts) > 180):
                    self._power_w = 0.0
                    self._zero_since = now
                    self._tick_powers.clear()

                if self._power_w > 0:
                    self._cache["derived_power_w"] = self._power_w
                else:
                    self._cache["derived_power_w"] = self._estimate_ac_power_w(device)

    def _estimate_ac_power_w(self, device) -> float:
        """Estimación 100% por software de la potencia instantánea (W) según estados inverter."""
        if not getattr(device, "power_state", False):
            return 0.0

        mode_val = getattr(device, "operational_mode", None)
        mode_code = mode_val.value if hasattr(mode_val, "value") else mode_val

        # Modo VENTILADOR únicamente
        if mode_code == 1:
            fan_val = getattr(device, "fan_speed", 40)
            fan_code = fan_val.value if hasattr(fan_val, "value") else fan_val
            if fan_code >= 80: return 50.0
            if fan_code >= 40: return 35.0
            return 20.0

        # Modo DESHUMIDIFICACIÓN
        if mode_code == 3:
            return 500.0

        # Modo FRÍO / CALOR / AUTO
        indoor = getattr(device, "indoor_temperature", 24) or 24
        target = getattr(device, "target_temperature", 24) or 24
        delta = abs(indoor - target)

        if delta >= 4:
            base_w = 1450.0  # Rampa fuerte de enfriamiento/calefacción
        elif delta >= 2:
            base_w = 880.0   # Trabajo moderado del compresor
        elif delta >= 1:
            base_w = 480.0   # Próximo a consigna
        else:
            base_w = 260.0   # Mantenimiento inverter crucero

        if getattr(device, "turbo", False):
            base_w += 200.0
        if getattr(device, "eco", False):
            base_w = min(base_w, 650.0)

        return base_w

    def get(self, key):
        with self._cache_lock:
            return self._cache.get(key)

    def _get_auth_token(self) -> str:
        auth_token = os.environ.get("AC_WEB_TOKEN", "")
        if not auth_token:
            for cand in [
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "WEB_TOKEN.txt"),
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "WEB_TOKEN.txt"),
                os.path.join(os.getcwd(), "WEB_TOKEN.txt"),
                "WEB_TOKEN.txt",
            ]:
                if os.path.exists(cand):
                    try:
                        with open(cand, "r", encoding="utf-8") as f:
                            tok = f.read().strip()
                            if tok:
                                auth_token = tok
                                break
                    except Exception:
                        pass
        return auth_token

    async def _refresh_loop(self):
        self._auth_token = self._get_auth_token()

        while self._running:
            if not self._auth_token:
                self._auth_token = self._get_auth_token()

            headers = {"Authorization": f"Bearer {self._auth_token}"} if self._auth_token else {}

            # Direct AC Web API (port 8080) with robust 6.0s timeout
            try:
                resp = self._session.get("http://127.0.0.1:8080/api/status", headers=headers, timeout=6.0)
                if resp.status_code == 200:
                    data = resp.json()
                    st = data.get("status", {})
                    if st:
                        with self._cache_lock:
                            power_on = bool(st.get("power", False))
                            self._cache["power_state"] = power_on
                            self._cache["indoor_temperature"] = st.get("indoor_temp")
                            self._cache["outdoor_temperature"] = st.get("outdoor_temp")
                            self._cache["target_temperature"] = st.get("target_temp")
                            raw_mode = st.get("mode")
                            if raw_mode:
                                self._cache["operational_mode"] = str(raw_mode).upper().replace("Í", "I").replace("Á", "A")
                            self._cache["fan_speed"] = st.get("fan_speed")
                            self._cache["eco"] = bool(st.get("eco", False))
                            self._cache["turbo"] = bool(st.get("turbo", False))
                            self._cache["error_code"] = st.get("error", 0)
                            self._cache["total_energy"] = st.get("total_energy")
                            self._cache["current_energy"] = st.get("current_energy")
                            self._cache["real_time_power"] = st.get("real_time_power")
                            self._cache["filter_alert"] = bool(st.get("filter_alert", False))
                            self._cache["derived_power_w"] = 480.0 if power_on else 0.0
                            self._power_w = 480.0 if power_on else 0.0
                        self._ready.set()
                        self._save_disk_cache()
                elif resp.status_code == 401:
                    _AC_LOGGER.warning("Midea AC returned 401 Unauthorized, re-fetching auth token...")
                    self._auth_token = self._get_auth_token()
            except Exception as e:
                _AC_LOGGER.debug("Midea AC poll via ac_web: %s", e)
                self._ready.set()

            await asyncio.sleep(3.0)
    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._refresh_loop())

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    @property
    def ready(self):
        return self._ready.is_set()


class _TimedHistory:
    """Historial de tamano fijo para LINE_GRAPH que guarda como mucho una muestra cada period_s."""

    def __init__(self, size: int, period_s: float):
        self._values = deque([math.nan] * size, maxlen=size)
        self._period_s = period_s
        self._last_t = 0.0

    def add(self, value: float):
        now = time.monotonic()
        if now - self._last_t >= self._period_s:
            self._last_t = now
            self._values.append(value)

    def values(self) -> List[float]:
        return list(self._values)


class _MideaACBase(CustomDataSource):
    _monitor_started = False

    def __init__(self):
        super().__init__()
        if not _MideaACBase._monitor_started:
            monitor = _MideaACMonitor.get_instance()
            monitor.start()
            _MideaACBase._monitor_started = True

    @property
    def _monitor(self):
        return _MideaACMonitor.get_instance()

    def last_values(self) -> List[float]:
        pass


class MideaACIndoorTemp(_MideaACBase):
    # Historial para LINE_GRAPH: una muestra por minuto, ultima hora.
    # Es de clase porque stats.py crea una instancia nueva en cada refresco.
    _history = _TimedHistory(size=60, period_s=60.0)

    def as_numeric(self) -> float:
        val = self._monitor.get("indoor_temperature")
        if val is not None:
            MideaACIndoorTemp._history.add(float(val))
        return val or 0.0

    def as_string(self) -> str:
        val = self._monitor.get("indoor_temperature")
        if val is None:
            return "--°C"
        return f"{val:.0f}°C"

    def last_values(self) -> List[float]:
        return MideaACIndoorTemp._history.values()


class MideaACOutdoorTemp(_MideaACBase):
    def as_numeric(self) -> float:
        val = self._monitor.get("outdoor_temperature")
        return float(val) if val is not None else 0.0

    def as_string(self) -> str:
        val = self._monitor.get("outdoor_temperature")
        if val is None:
            return "--°C"
        return f"{val:.0f}°C"

class MideaACTargetTemp(_MideaACBase):
    def as_numeric(self) -> float:
        return self._monitor.get("target_temperature") or 0.0

    def as_string(self) -> str:
        val = self._monitor.get("target_temperature")
        if val is None:
            return "--°C"
        return f"{val:.0f}°C"


class MideaACMode(_MideaACBase):
    _MODE_NAMES = {
        1: "AUTO", 2: "FRÍO", 3: "SECO",
        4: "CALOR", 5: "VENTILADOR", 6: "S.DRY",
    }

    def as_numeric(self) -> float:
        val = self._monitor.get("operational_mode")
        if hasattr(val, "value"):
            return float(val.value)
        return 2.0 if val else 0.0

    def as_string(self) -> str:
        val = self._monitor.get("operational_mode")
        if val is None:
            return "--"
        if isinstance(val, str):
            return val
        if hasattr(val, "value"):
            return self._MODE_NAMES.get(val.value, str(getattr(val, "name", val)))
        return str(val)


class MideaACPower(_MideaACBase):
    def as_numeric(self) -> float:
        return 1.0 if self._monitor.get("power_state") else 0.0

    def as_string(self) -> str:
        return "ENCENDIDO" if self._monitor.get("power_state") else "APAGADO"


class MideaACFanSpeed(_MideaACBase):
    _FAN_NAMES = {
        20: "SILENCIOSO", 40: "BAJA", 60: "MEDIA",
        80: "ALTA", 100: "MÁX", 102: "AUTO",
    }

    def as_numeric(self) -> float:
        val = self._monitor.get("fan_speed")
        if hasattr(val, "value"):
            return float(val.value)
        return 102.0 if val else 0.0

    def as_string(self) -> str:
        val = self._monitor.get("fan_speed")
        if val is None:
            return "--"
        if isinstance(val, str):
            return val
        if hasattr(val, "value"):
            return self._FAN_NAMES.get(val.value, str(getattr(val, "name", val)))
        return str(val)


class MideaACEco(_MideaACBase):
    def as_numeric(self) -> float:
        return 1.0 if self._monitor.get("eco") else 0.0

    def as_string(self) -> str:
        # Usamos el espacio ideográfico completo de ancho fijo que genera altura limpia e invisible
        return "ECO" if self._monitor.get("eco") else "\u3000"


class MideaACTurbo(_MideaACBase):
    def as_numeric(self) -> float:
        return 1.0 if self._monitor.get("turbo") else 0.0

    def as_string(self) -> str:
        # Usamos el espacio ideográfico completo de ancho fijo que genera altura limpia e invisible
        return "TURBO" if self._monitor.get("turbo") else "\u3000"


class MideaACFilterAlert(_MideaACBase):
    """Alerta de limpieza de filtros del aire acondicionado Midea."""

    def as_numeric(self) -> float:
        return 1.0 if self._monitor.get("filter_alert") else 0.0

    def as_string(self) -> str:
        if self._monitor.get("filter_alert"):
            return "LIMPIAR!"
        return "OK"


class MideaACFilterStatus(_MideaACBase):
    """Estado de texto completo de los filtros del aire acondicionado Midea."""

    def as_numeric(self) -> float:
        return 1.0 if self._monitor.get("filter_alert") else 0.0

    def as_string(self) -> str:
        if self._monitor.get("filter_alert"):
            return "LIMPIAR FILTRO"
        return "FILTROS OK"


class MideaACTotalEnergy(_MideaACBase):
    def as_numeric(self) -> float:
        return self._monitor.get("total_energy") or 0.0

    def as_string(self) -> str:
        val = self._monitor.get("total_energy")
        if val is None:
            return "-- kWh"
        return f"{val:.1f} kWh"


class MideaACCurrentEnergy(_MideaACBase):
    def as_numeric(self) -> float:
        return self._monitor.get("current_energy") or 0.0

    def as_string(self) -> str:
        val = self._monitor.get("current_energy")
        if val is None:
            return "-- kWh"
        return f"{val:.1f} kWh"


# Alias para compatibilidad con temas que usan MideaACTodayEnergy
MideaACTodayEnergy = MideaACTotalEnergy


class MideaACRealTimePower(_MideaACBase):
    """Potencia instantanea del AC en W.

    Este modelo de AC no expone potencia en tiempo real por LAN
    (get_real_time_power_usage() siempre devuelve 0). La calculamos a partir
    de cuánto avanza el contador acumulado (total_energy_usage) entre dos
    lecturas del monitor, que se actualiza cada ~30 s.
    """

    def as_numeric(self) -> float:
        # Preferimos la lectura nativa si el AC la soporta (distinta de 0);
        # si no, usamos la potencia derivada del contador.
        native = self._monitor.get("real_time_power")
        if native:
            return float(native)
        return float(self._monitor.get("derived_power_w") or 0.0)

    def as_string(self) -> str:
        w = self.as_numeric()
        if w <= 0:
            return "0 W"
        if w < 1000:
            return f"{w:.0f} W"
        return f"{w / 1000:.2f} kW"


# ---------------------------------------------------------------------------
# FusionSolar (Huawei SUN2000) Integration via internal REST API
# ---------------------------------------------------------------------------
_FUSION_CREDS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "..", "fusionsolar_credentials.json")


def _load_fusion_creds() -> dict:
    """Carga credenciales de FusionSolar: variables de entorno primero, luego JSON.

    Variables: FUSIONSOLAR_USER y FUSIONSOLAR_PASS. Si faltan, usa el JSON.
    """
    user = os.environ.get("FUSIONSOLAR_USER")
    password = os.environ.get("FUSIONSOLAR_PASS")
    if user and password:
        _AC_LOGGER.info("FusionSolar: credenciales desde variables de entorno")
        return {"username": user, "password": password}
    try:
        with open(_FUSION_CREDS_PATH) as f:
            _AC_LOGGER.info("FusionSolar: credenciales desde %s", _FUSION_CREDS_PATH)
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


class _FusionSolarMonitor:
    _instance = None
    _lock = threading.Lock()
    _CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "logs", "solar_cache.json")

    def __init__(self):
        self._running = False
        self._thread = None
        self._cache = {
            "generation_w": 0.0,
            "generation_today_kwh": 0.0,
            "generation_total_kwh": 0.0,
            "consumption_today_kwh": 0.0,
            "consumption_w": 0.0,
            "surplus_w": 0.0,
            "grid_w": 0.0,
            "v": 0.0,
            "i": 0.0,
            "source": "Iniciando...",
            "_ts": 0.0,
        }
        self._cache_lock = threading.Lock()
        self._ready = threading.Event()
        self._session = requests.Session()
        self._client = None
        self._last_cloud_poll = 0.0
        self._last_house_ts = 0.0
        self._load_disk_cache()

    def _get_client(self):
        if self._client is None:
            try:
                from library.sensors.fusionsolar_client import FusionSolarClient
                self._client = FusionSolarClient()
            except Exception as e:
                _AC_LOGGER.warning("Could not initialize FusionSolarClient: %s", e)
        return self._client

    def _load_disk_cache(self):
        try:
            if os.path.exists(self._CACHE_FILE):
                with open(self._CACHE_FILE, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    if isinstance(saved, dict) and saved.get("generation_w") is not None:
                        hour = time.localtime().tm_hour
                        cache_ts = float(saved.get("_ts", 0))
                        is_night = (hour < 7 or hour >= 21)
                        is_stale = (time.time() - cache_ts > 1800) if cache_ts else True
                        
                        if is_night:
                            saved["generation_w"] = 0.0
                            saved["surplus_w"] = 0.0
                        elif is_stale:
                            saved["generation_w"] = 0.0
                            saved["surplus_w"] = 0.0
                            
                        with self._cache_lock:
                            self._cache.update(saved)
                        if not is_stale or is_night:
                            self._ready.set()
        except Exception:
            pass

    def _save_disk_cache(self):
        try:
            os.makedirs(os.path.dirname(self._CACHE_FILE), exist_ok=True)
            with open(self._CACHE_FILE, "w", encoding="utf-8") as f:
                with self._cache_lock:
                    json.dump(self._cache, f)
        except Exception:
            pass

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def _accumulate_consumption(self, house_w, ts):
        """El Modbus no da consumo diario: se integra house_w y se reinicia a medianoche."""
        today = time.strftime("%Y-%m-%d", time.localtime(ts))
        with self._cache_lock:
            if self._cache.get("consumption_date") != today:
                self._cache["consumption_date"] = today
                self._cache["consumption_today_kwh"] = 0.0
                self._last_house_ts = 0.0
            dt = ts - self._last_house_ts
            # Huecos > 60s (bridge caido) no se estiman; dt == 0 es la misma lectura repetida
            if self._last_house_ts and 0 < dt <= 60:
                self._cache["consumption_today_kwh"] = (
                    float(self._cache.get("consumption_today_kwh") or 0.0) + house_w * dt / 3_600_000)
            if dt != 0:
                self._last_house_ts = ts

    def get(self, key):
        with self._cache_lock:
            return self._cache.get(key)

    def get_data(self):
        with self._cache_lock:
            return dict(self._cache)

    def _run(self):
        _AC_LOGGER.info("Starting FusionSolar dual-source monitor...")

        while self._running:
            hour = time.localtime().tm_hour
            is_night = (hour < 7 or hour >= 21)

            # 1. Direct local Modbus solar bridge on port 65000
            bridge_ok = False
            try:
                r_sb = self._session.get("http://127.0.0.1:65000", timeout=2.0)
                if r_sb.status_code == 200:
                    d_sb = r_sb.json()
                    if d_sb.get("state") == "ok" and "pv_w" in d_sb and 0 <= time.time() - float(d_sb.get("_ts", 0)) <= 30:
                        self._accumulate_consumption(float(d_sb.get("house_w") or 0), float(d_sb["_ts"]))
                        with self._cache_lock:
                            self._cache["generation_w"] = float(d_sb.get("pv_w") or 0)
                            self._cache["consumption_w"] = float(d_sb.get("house_w") or 0)
                            self._cache["surplus_w"] = float(d_sb.get("surplus_w") or 0)
                            self._cache["grid_w"] = -float(d_sb.get("grid_w") or 0)
                            self._cache["generation_today_kwh"] = float(d_sb.get("daily_kwh") or 0)
                            self._cache["generation_total_kwh"] = float(d_sb.get("total_kwh") or 0)
                            self._cache["v"] = float(d_sb.get("v") or 0.0)
                            self._cache["i"] = float(d_sb.get("i") or 0.0)
                            self._cache["source"] = "Modbus SUN2000"
                            self._cache["_ts"] = float(d_sb["_ts"])
                        self._ready.set()
                        self._save_disk_cache()
                        bridge_ok = True
                        time.sleep(3)
                        continue
            except Exception as sb_err:
                _AC_LOGGER.debug("Solar bridge poll notice: %s", sb_err)

            # 2. Local bridge not available; check FusionSolar Cloud fallback
            if not bridge_ok:
                if is_night:
                    with self._cache_lock:
                        self._cache["generation_w"] = 0.0
                        self._cache["surplus_w"] = 0.0
                    self._save_disk_cache()
                    time.sleep(10)
                    continue

                now = time.time()
                with self._cache_lock:
                    cache_age = now - float(self._cache.get("_ts", 0))

                # Poll cloud if > 120s since last poll or cache is older than 180s
                if (now - self._last_cloud_poll >= 120) or cache_age > 180:
                    self._last_cloud_poll = now
                    client = self._get_client()
                    if client:
                        try:
                            cloud_data = client.fetch_data()
                            if cloud_data and isinstance(cloud_data, dict):
                                with self._cache_lock:
                                    self._cache.update(cloud_data)
                                    self._cache["consumption_date"] = time.strftime("%Y-%m-%d")
                                self._ready.set()
                                self._save_disk_cache()
                                _AC_LOGGER.info("FusionSolar Cloud poll success: %s W PV", cloud_data.get("generation_w"))
                        except Exception as c_err:
                            _AC_LOGGER.warning("FusionSolar Cloud fetch error: %s", c_err)

            time.sleep(4)

        _AC_LOGGER.info("FusionSolar monitor stopped")

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    @property
    def ready(self):
        with self._cache_lock:
            ts = float(self._cache.get("_ts", 0))
            gen = self._cache.get("generation_w")
        if not self._ready.is_set():
            return False
        hour = time.localtime().tm_hour
        if hour < 7 or hour >= 21:
            # De noche el inversor se apaga: vale el ultimo dato, pero solo si es de hoy
            return time.strftime("%Y-%m-%d", time.localtime(ts)) == time.strftime("%Y-%m-%d")
        age = time.time() - ts
        return (0 <= age <= 1200) and (gen is not None)

    @property
    def fresh(self):
        """Dato instantaneo reciente (<20 min), tambien de noche."""
        with self._cache_lock:
            ts = float(self._cache.get("_ts", 0))
        return self._ready.is_set() and 0 <= time.time() - ts <= 1200


class _FusionSolarBase(CustomDataSource):
    _monitor_started = False

    def __init__(self):
        super().__init__()
        if not _FusionSolarBase._monitor_started:
            monitor = _FusionSolarMonitor.get_instance()
            monitor.start()
            _FusionSolarBase._monitor_started = True

    @property
    def _monitor(self):
        return _FusionSolarMonitor.get_instance()

    def last_values(self) -> List[float]:
        pass


class SolarGeneration(_FusionSolarBase):
    def as_numeric(self) -> float:
        return float(self._monitor.get("generation_w") or 0.0)

    def as_string(self) -> str:
        w = self._monitor.get("generation_w")
        if not self._monitor.ready or w is None:
            return "-- W"
        if w <= 0:
            return "0 W"
        if w < 1000:
            return f"{w:.0f} W"
        else:
            return f"{w / 1000:.2f} kW"


class SolarGenerationToday(_FusionSolarBase):
    def as_numeric(self) -> float:
        return float(self._monitor.get("generation_today_kwh") or 0.0)

    def as_string(self) -> str:
        kwh = self._monitor.get("generation_today_kwh")
        if not self._monitor.ready or kwh is None:
            return "-- kWh"
        return f"{float(kwh):.1f} kWh"


class HousePowerConsumption(_FusionSolarBase):
    def as_numeric(self) -> float:
        return float(self._monitor.get("consumption_today_kwh") or 0.0)

    def as_string(self) -> str:
        kwh = self._monitor.get("consumption_today_kwh")
        if not self._monitor.ready or kwh is None:
            return "-- kWh"
        return f"{float(kwh):.1f} kWh"


class SolarConsumption(_FusionSolarBase):
    def as_numeric(self) -> float:
        return float(self._monitor.get("consumption_w") or 0.0)

    def as_string(self) -> str:
        w = self._monitor.get("consumption_w")
        if not self._monitor.fresh or w is None:
            return "-- W"
        if w <= 0:
            return "0 W"
        if w < 1000:
            return f"{w:.0f} W"
        else:
            return f"{w / 1000:.2f} kW"


# Tarifas electricas (EUR/kWh): vertido a red (excedente) y consumo de red.
SURPLUS_PRICE = 0.06  # precio por kWh excedente exportado a la red
GRID_PRICE = 0.13     # precio por kWh importado de la red


class SolarSurplus(_FusionSolarBase):
    def as_numeric(self) -> float:
        return self._monitor.get("surplus_w") or 0.0

    def as_string(self) -> str:
        w = self._monitor.get("surplus_w")
        if not self._monitor.ready or w is None:
            return "--.-- €/h"
        surplus_kw = w / 1000.0
        if surplus_kw > 0:
            earn_ph = surplus_kw * SURPLUS_PRICE
            return f"+{earn_ph:.2f} €/h"
        elif surplus_kw < 0:
            cost_ph = abs(surplus_kw) * GRID_PRICE
            return f"-{cost_ph:.2f} €/h"
        return "0.00 €/h"


class SolarMoney(_FusionSolarBase):
    def as_numeric(self) -> float:
        return self._monitor.get("surplus_w")

    def as_string(self) -> str:
        mon = self._monitor
        if not mon.ready:
            return "--.--€"

        gen_w = mon.get("generation_w")
        load_w = mon.get("consumption_w")

        if gen_w is None or load_w is None:
            return "--.--€"

        surplus_kw = (gen_w - load_w) / 1000.0
        if surplus_kw > 0:
            earn_ph = surplus_kw * SURPLUS_PRICE
            return f"+{earn_ph:.2f}€/h"
        elif surplus_kw < 0:
            cost_ph = -surplus_kw * GRID_PRICE
            return f"-{cost_ph:.2f}€/h"
        return "0.00€/h"


class SolarGridPower(_FusionSolarBase):
    """Potencia intercambiada con la red, sin signo (el color y SolarGridDirection indican el sentido)."""

    def as_numeric(self) -> float:
        return float(self._monitor.get("surplus_w") or 0.0)

    def as_string(self) -> str:
        w = self._monitor.get("surplus_w")
        if not self._monitor.ready or w is None:
            return "-- W"
        w = abs(float(w))
        if w < 1000:
            return f"{w:.0f} W"
        return f"{w / 1000:.2f} kW"


class SolarGridDirection(_FusionSolarBase):
    def as_numeric(self) -> float:
        return float(self._monitor.get("surplus_w") or 0.0)

    def as_string(self) -> str:
        w = self._monitor.get("surplus_w") or 0.0
        if w > 0:
            return "A RED"
        if w < 0:
            return "DE RED"
        return "RED"


class SolarBalanceArrow(_FusionSolarBase):
    """Flecha del balance: ▲ exportando, ▼ importando (usar con una fuente que tenga los glifos, p. ej. JetBrains Mono)."""

    def as_numeric(self) -> float:
        return float(self._monitor.get("surplus_w") or 0.0)

    def as_string(self) -> str:
        w = self._monitor.get("surplus_w") or 0.0
        if w > 0:
            return "▲"
        if w < 0:
            return "▼"
        return "•"


class SolarSelfConsumption(_FusionSolarBase):
    """Porcentaje de la generacion solar que se consume en casa (autoconsumo)."""

    def as_numeric(self) -> float:
        gen = float(self._monitor.get("generation_w") or 0.0)
        house = float(self._monitor.get("consumption_w") or 0.0)
        if gen <= 0:
            return 0.0
        return min(100.0, house / gen * 100.0)

    def as_string(self) -> str:
        if not self._monitor.ready:
            return "--%"
        if float(self._monitor.get("generation_w") or 0.0) <= 0:
            return "--%"
        return f"{self.as_numeric():.0f}%"


# ---------------------------------------------------------------------------
# Network Ping / Latency Monitor (Real-time gaming latency in ms)
# ---------------------------------------------------------------------------
class _PingMonitor:
    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self._latency = 0.0
        self._target_host = "1.1.1.1"
        self._thread = None
        self._running = False

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def _loop(self):
        while self._running:
            success = False
            for target in (self._target_host, "8.8.8.8"):
                s = None
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(1.2)
                    t0 = time.perf_counter()
                    s.connect((target, 53))
                    lat = (time.perf_counter() - t0) * 1000.0
                    self._latency = round(lat, 1)
                    success = True
                    break
                except Exception:
                    pass
                finally:
                    if s is not None:
                        try:
                            s.close()
                        except Exception:
                            pass
            if not success:
                self._latency = 0.0
            time.sleep(4.0)

    def start(self):
        if not self._running:
            self._running = True
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def get_latency(self) -> float:
        return self._latency


class NetworkPing(CustomDataSource):
    def as_numeric(self) -> float:
        return _PingMonitor.get_instance().get_latency()

    def as_string(self) -> str:
        lat = _PingMonitor.get_instance().get_latency()
        if lat <= 0.0:
            return "-- ms"
        return f"{lat:.0f} ms"

    def last_values(self) -> List[float]:
        pass


class PingQuality(CustomDataSource):
    def as_numeric(self) -> float:
        return _PingMonitor.get_instance().get_latency()

    def as_string(self) -> str:
        lat = _PingMonitor.get_instance().get_latency()
        if lat <= 0.0:
            return "DESCONECTADO"
        elif lat < 30.0:
            return "EXCELENTE"
        elif lat < 60.0:
            return "BUENO"
        elif lat < 100.0:
            return "REGULAR"
        return "ALTO"

    def last_values(self) -> List[float]:
        pass


# ---------------------------------------------------------------------------
# Media & Song Playing Integration (Windows System Media Transport Controls)
# ---------------------------------------------------------------------------
class _MediaMonitor:
    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self._cached_media = "Sin reproducción"
        self._cached_artist = ""
        self._cached_title = ""
        self._cached_playing = False
        self._cached_progress_str = ""
        self._cached_progress_pct = 0.0
        self._cached_thumb_path = ""
        self._cached_pos_sec = 0.0
        self._cached_end_sec = 0.0
        self._cached_timestamp = 0.0
        self._thread = None
        self._running = False

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
                    cls._instance.start()
        elif not cls._instance._running:
            cls._instance.start()
        return cls._instance

    def _loop_func(self):
        if platform.system() != "Windows":
            return
        try:
            import asyncio
            from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as MediaManager
            from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status
        except ImportError:
            return

        async def _fetch():
            try:
                manager = await MediaManager.request_async()
                if not manager:
                    return "Sin reproducción", "", "", False, "", 0.0, ""
                sessions = manager.get_sessions() or []
                target_session = None
                is_playing = False
                for s in sessions:
                    try:
                        pb = s.get_playback_info()
                        if pb and pb.playback_status == Status.PLAYING:
                            props = await s.try_get_media_properties_async()
                            if props and (props.title or props.artist):
                                target_session = s
                                is_playing = True
                                break
                    except Exception:
                        pass
                if not target_session:
                    try:
                        curr = manager.get_current_session()
                        if curr:
                            props = await curr.try_get_media_properties_async()
                            if props and (props.title or props.artist):
                                target_session = curr
                                pb = curr.get_playback_info()
                                is_playing = (pb.playback_status == Status.PLAYING) if pb else False
                    except Exception:
                        pass
                if not target_session and sessions:
                    for s in sessions:
                        try:
                            props = await s.try_get_media_properties_async()
                            if props and (props.title or props.artist):
                                target_session = s
                                pb = s.get_playback_info()
                                is_playing = (pb.playback_status == Status.PLAYING) if pb else False
                                break
                        except Exception:
                            pass

                prog_str = ""
                prog_pct = 0.0
                thumb_path = ""
                pos_sec = 0.0
                end_sec = 0.0
                if target_session:
                    try:
                        tl = target_session.get_timeline_properties()
                        if tl and tl.position and tl.end_time:
                            p_sec = tl.position.total_seconds()
                            e_sec = tl.end_time.total_seconds()
                            if e_sec > 0:
                                if is_playing and tl.last_updated_time:
                                    from datetime import datetime, timezone
                                    elapsed = (datetime.now(timezone.utc) - tl.last_updated_time).total_seconds()
                                    p_sec = min(e_sec, max(0.0, p_sec + max(0.0, elapsed)))
                                pos_sec = p_sec
                                end_sec = e_sec
                                p_m, p_s = divmod(int(p_sec), 60)
                                e_m, e_s = divmod(int(e_sec), 60)
                                prog_str = f"{p_m:02d}:{p_s:02d} / {e_m:02d}:{e_s:02d}"
                                prog_pct = min(100.0, max(0.0, (p_sec / e_sec) * 100.0))
                    except Exception:
                        pass

                    props = await target_session.try_get_media_properties_async()
                    if props and props.thumbnail:
                        try:
                            stream = await props.thumbnail.open_read_async()
                            if stream and stream.size > 0:
                                from winsdk.windows.storage.streams import Buffer, InputStreamOptions
                                buf = Buffer(stream.size)
                                await stream.read_async(buf, stream.size, InputStreamOptions.NONE)
                                import winsdk.windows.security.cryptography as crypto
                                data = bytes(crypto.CryptographicBuffer.copy_to_byte_array(buf))
                                if data:
                                    base_dir = getattr(config, 'MAIN_DIRECTORY', '.')
                                    cache_dir = os.path.join(base_dir, "res", "cache")
                                    os.makedirs(cache_dir, exist_ok=True)
                                    thumb_file = os.path.join(cache_dir, "album_art.png")
                                    from io import BytesIO
                                    from PIL import Image, ImageDraw
                                    img = Image.open(BytesIO(data)).convert("RGBA")
                                    img = img.resize((108, 108), Image.Resampling.LANCZOS)
                                    mask = Image.new("L", (108, 108), 0)
                                    draw = ImageDraw.Draw(mask)
                                    draw.rounded_rectangle([0, 0, 107, 107], radius=12, fill=255)
                                    img.putalpha(mask)
                                    img.save(thumb_file, "PNG")
                                    thumb_path = thumb_file
                        except Exception as thumb_err:
                            logger.error(f"Thumbnail error: {thumb_err}")

                    artist = MediaNowPlaying._clean_text(props.artist)
                    title = MediaNowPlaying._clean_text(props.title)
                    icon = "▶ " if is_playing else "⏸ "
                    if artist and title:
                        return f"{icon}{artist} - {title}", artist, title, is_playing, prog_str, prog_pct, thumb_path, pos_sec, end_sec
                    elif title:
                        return f"{icon}{title}", "", title, is_playing, prog_str, prog_pct, thumb_path, pos_sec, end_sec
                    elif artist:
                        return f"{icon}{artist}", artist, "", is_playing, prog_str, prog_pct, thumb_path, pos_sec, end_sec
                return "Sin reproducción", "", "", False, "", 0.0, "", 0.0, 0.0
            except Exception as fetch_err:
                logger.debug(f"Media fetch error: {fetch_err}")
                return "Sin reproducción", "", "", False, "", 0.0, "", 0.0, 0.0

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        while self._running:
            try:
                full, art, tit, playing, p_str, p_pct, t_path, p_sec, e_sec = loop.run_until_complete(_fetch())
                self._cached_media = full
                self._cached_artist = art
                self._cached_title = tit
                self._cached_playing = playing
                self._cached_progress_str = p_str
                self._cached_progress_pct = p_pct
                self._cached_pos_sec = p_sec
                self._cached_end_sec = e_sec
                self._cached_timestamp = time.monotonic()
                if t_path:
                    self._cached_thumb_path = t_path
                elif not playing and not full.startswith("▶") and not full.startswith("⏸"):
                    self._cached_thumb_path = ""
            except Exception as loop_err:
                logger.debug(f"Media loop error: {loop_err}")
            time.sleep(0.5)

    def start(self):
        if not self._running:
            self._running = True
            self._thread = threading.Thread(target=self._loop_func, daemon=True)
            self._thread.start()

    def get_media(self) -> str:
        return self._cached_media

    def get_artist(self) -> str:
        return self._cached_artist

    def get_title(self) -> str:
        return self._cached_title

    def is_playing(self) -> bool:
        return self._cached_playing

    def get_progress_str(self) -> str:
        if self._cached_playing and self._cached_end_sec > 0:
            elapsed = time.monotonic() - self._cached_timestamp
            curr = min(self._cached_end_sec, max(0.0, self._cached_pos_sec + elapsed))
            p_m, p_s = divmod(int(curr), 60)
            e_m, e_s = divmod(int(self._cached_end_sec), 60)
            return f"{p_m:02d}:{p_s:02d} / {e_m:02d}:{e_s:02d}"
        return self._cached_progress_str

    def get_progress_pct(self) -> float:
        if self._cached_playing and self._cached_end_sec > 0:
            elapsed = time.monotonic() - self._cached_timestamp
            curr = min(self._cached_end_sec, max(0.0, self._cached_pos_sec + elapsed))
            return min(100.0, max(0.0, (curr / self._cached_end_sec) * 100.0))
        return self._cached_progress_pct

    def get_thumb_path(self) -> str:
        if self._cached_thumb_path and os.path.exists(self._cached_thumb_path):
            sig = f"{self._cached_artist}_{self._cached_title}".replace(" ", "_")
            return f"{self._cached_thumb_path}?t={sig}"
        return ""


class MediaNowPlaying(CustomDataSource):
    @staticmethod
    def _clean_text(text: str) -> str:
        if not text:
            return ""
        try:
            import unicodedata
            # Latin-1 y Latin Extended-A (ñ, tildes, ç, ł, ø...) estan en las fuentes de los temas:
            # se conservan. Solo se quitan los diacriticos de letras fuera de ese rango.
            out = []
            for c in unicodedata.normalize('NFC', text):
                if ord(c) < 0x180:
                    out.append(c)
                else:
                    out.append(''.join(d for d in unicodedata.normalize('NFD', c) if unicodedata.category(d) != 'Mn'))
            return ''.join(out).strip()
        except Exception:
            return text.strip()

    def as_numeric(self) -> float:
        return 1.0 if _MediaMonitor.get_instance().is_playing() else 0.0

    def as_string(self) -> str:
        text = _MediaMonitor.get_instance().get_media()
        if len(text) > 34:
            return text[:31] + "..."
        return text

    def last_values(self) -> List[float]:
        pass


class MediaProgress(CustomDataSource):
    def as_numeric(self) -> float:
        return _MediaMonitor.get_instance().get_progress_pct()

    def as_string(self) -> str:
        s = _MediaMonitor.get_instance().get_progress_str()
        return s if s else " "

    def last_values(self) -> List[float]:
        pass


class MediaProgressPercent(CustomDataSource):
    def as_numeric(self) -> float:
        return _MediaMonitor.get_instance().get_progress_pct()

    def as_string(self) -> str:
        pct = _MediaMonitor.get_instance().get_progress_pct()
        return f"{int(pct)}%" if pct > 0 else " "

    def last_values(self) -> List[float]:
        pass


class MediaArtist(CustomDataSource):
    def as_numeric(self) -> float:
        return 1.0 if _MediaMonitor.get_instance().is_playing() else 0.0

    def as_string(self) -> str:
        art = _MediaMonitor.get_instance().get_artist()
        if not art:
            return " "
        if len(art) > 30:
            return art[:27] + "..."
        return art

    def last_values(self) -> List[float]:
        pass


class MediaTitle(CustomDataSource):
    def as_numeric(self) -> float:
        return 1.0 if _MediaMonitor.get_instance().is_playing() else 0.0

    def as_string(self) -> str:
        tit = _MediaMonitor.get_instance().get_title()
        if not tit:
            return "Sin reproducción activa"
        if len(tit) > 38:
            return tit[:35] + "..."
        return tit

    def last_values(self) -> List[float]:
        pass


class MediaStatus(CustomDataSource):
    def as_numeric(self) -> float:
        return 1.0 if _MediaMonitor.get_instance().is_playing() else 0.0

    def as_string(self) -> str:
        return "REPRODUCIENDO" if _MediaMonitor.get_instance().is_playing() else "PAUSADO"

    def last_values(self) -> List[float]:
        pass


class MediaAlbumArt(CustomDataSource):
    def as_numeric(self) -> float:
        p = _MediaMonitor.get_instance().get_thumb_path()
        real_p = p.split('?')[0] if p else ''
        return 1.0 if (real_p and os.path.exists(real_p)) else 0.0

    def as_string(self) -> str:
        return _MediaMonitor.get_instance().get_thumb_path()

    def last_values(self) -> List[float]:
        pass


# ---------------------------------------------------------------------------
# Gaming Telemetry Sensors (Frametime, CPU Power, GPU Power, RTSS FPS)
# ---------------------------------------------------------------------------
class RTSS_FPS(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import library.rtss_osd as rtss
            return float(rtss.read_fps())
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import library.rtss_osd as rtss
            fps = rtss.read_fps()
            if fps > 0:
                return f"{int(fps)}"
        except Exception:
            pass
        return "0"

    def last_values(self) -> List[float]:
        pass


class FrametimeMs(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import library.rtss_osd as rtss
            return rtss.read_frametime_ms()
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import library.rtss_osd as rtss
            ms = rtss.read_frametime_ms()
            if ms > 0:
                return f"{ms:.1f} ms"
        except Exception:
            pass
        return "--.- ms"

    def last_values(self) -> List[float]:
        pass


class CpuPowerWatts(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            from library.sensors import sensors
            p = sensors.Cpu.power()
            if p and not math.isnan(p):
                return p
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        try:
            from library.sensors import sensors
            p = sensors.Cpu.power()
            if p and not math.isnan(p):
                return f"{p:.0f} W"
        except Exception:
            pass
        return "-- W"

    def last_values(self) -> List[float]:
        pass


def _get_active_hw_sensors():
    try:
        import library.config as cfg
        mode = getattr(cfg, 'HW_SENSORS', 'MAHM')
        if not mode and hasattr(cfg, 'CONFIG_DATA'):
            mode = cfg.CONFIG_DATA.get('config', {}).get('HW_SENSORS', 'MAHM')
        if mode in ('MAHM', 'AUTO'):
            import library.sensors.sensors_mahm as s
            return s
        elif mode == 'LHM':
            import library.sensors.sensors_librehardwaremonitor as s
            return s
        elif mode == 'PYTHON':
            import library.sensors.sensors_python as s
            return s
    except Exception:
        pass
    return None


_nvml_handle = None
_nvml_init_attempted = False

def _get_nvml_device():
    global _nvml_handle, _nvml_init_attempted
    if not _nvml_init_attempted:
        _nvml_init_attempted = True
        try:
            import pynvml
            pynvml.nvmlInit()
            _nvml_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        except Exception:
            _nvml_handle = None
    return _nvml_handle


class ActiveGameTitle(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import library.rtss_osd as rtss
            return float(rtss.read_fps())
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import library.rtss_osd as rtss
            title = rtss.read_active_process_name()
            if len(title) > 28:
                return title[:26] + ".."
            return title
        except Exception:
            return "DESKTOP - IDLE"

    def last_values(self) -> List[float]:
        pass


class HardwareBottleneck(CustomDataSource):
    def _compute(self):
        try:
            s = _get_active_hw_sensors()
            if s:
                gpu_load = s.Gpu.load()
                cpu_load = s.Cpu.stats()[0] if hasattr(s.Cpu, 'stats') else s.Cpu.percentage()
            else:
                import psutil
                cpu_load = psutil.cpu_percent()
                gpu_load = 0.0
            if gpu_load is None or math.isnan(gpu_load):
                gpu_load = 0.0
            if cpu_load is None or math.isnan(cpu_load):
                cpu_load = 0.0

            if gpu_load >= 90:
                return 1.0, "GPU BOUND"
            elif gpu_load < 80 and cpu_load >= 70:
                return 3.0, "CPU BOUND"
            else:
                return 2.0, "BALANCED"
        except Exception:
            return 2.0, "BALANCED"

    def as_numeric(self) -> float:
        val, _ = self._compute()
        return val

    def as_string(self) -> str:
        _, text = self._compute()
        return text

    def last_values(self) -> List[float]:
        pass


class GamingFrametimeGraph(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import library.rtss_osd as rtss
            return rtss.read_frametime_ms()
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import library.rtss_osd as rtss
            ms = rtss.read_frametime_ms()
            if ms > 0:
                return f"{ms:.1f} ms"
        except Exception:
            pass
        return "--.- ms"

    def last_values(self) -> List[float]:
        try:
            import library.rtss_osd as rtss
            return rtss.read_frametime_history(40)
        except Exception:
            return [0.0] * 40


class CpuWatts(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            s = _get_active_hw_sensors()
            if s:
                p = s.Cpu.power()
                if p and not math.isnan(p):
                    return float(p)
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        try:
            s = _get_active_hw_sensors()
            if s:
                p = s.Cpu.power()
                if p and not math.isnan(p) and p > 0:
                    return f"{p:.0f} W"
        except Exception:
            pass
        return "-- W"

    def last_values(self) -> List[float]:
        pass


class GpuWatts(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            s = _get_active_hw_sensors()
            if s:
                p = s.Gpu.power()
                if p and not math.isnan(p):
                    return float(p)
        except Exception:
            pass
        try:
            h = _get_nvml_device()
            if h is not None:
                import pynvml
                return float(pynvml.nvmlDeviceGetPowerUsage(h) / 1000.0)
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        try:
            p = self.as_numeric()
            if p > 0:
                return f"{p:.0f} W"
        except Exception:
            pass
        return "-- W"

    def last_values(self) -> List[float]:
        pass


class GpuVramSummary(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            s = _get_active_hw_sensors()
            if s:
                _, used_pct, _, _, _ = s.Gpu.stats()
                if used_pct is not None and not math.isnan(used_pct):
                    return float(used_pct)
        except Exception:
            pass
        try:
            h = _get_nvml_device()
            if h is not None:
                import pynvml
                mem = pynvml.nvmlDeviceGetMemoryInfo(h)
                return float(mem.used / mem.total * 100.0)
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        try:
            s = _get_active_hw_sensors()
            if s:
                _, _, used_mb, total_mb, _ = s.Gpu.stats()
                if total_mb and total_mb > 0 and not math.isnan(used_mb):
                    used_gb = used_mb / 1024.0
                    total_gb = total_mb / 1024.0
                    return f"{used_gb:.1f}/{total_gb:.0f} GB"
        except Exception:
            pass
        try:
            h = _get_nvml_device()
            if h is not None:
                import pynvml
                mem = pynvml.nvmlDeviceGetMemoryInfo(h)
                used_gb = mem.used / (1024.0 ** 3)
                total_gb = mem.total / (1024.0 ** 3)
                return f"{used_gb:.1f}/{total_gb:.0f} GB"
        except Exception:
            pass
        return "--.-/-- GB"

    def last_values(self) -> List[float]:
        pass


class GpuClockMhz(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            s = _get_active_hw_sensors()
            if s:
                sources, _ = s._read_sources()
                clk = s._find_gpu(sources, s._GPU_CORE_CLOCK)
                if clk and not math.isnan(clk) and clk > 0:
                    return float(clk)
        except Exception:
            pass
        try:
            h = _get_nvml_device()
            if h is not None:
                import pynvml
                return float(pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_GRAPHICS))
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        try:
            clk = self.as_numeric()
            if clk > 0:
                return f"{int(clk)} MHz"
        except Exception:
            pass
        return "-- MHz"

    def last_values(self) -> List[float]:
        pass


class GpuFanSpeed(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            s = _get_active_hw_sensors()
            if s:
                sources, _ = s._read_sources()
                fan = s._find_gpu(sources, s._GPU_FAN)
                if fan is not None and not math.isnan(fan):
                    return float(fan)
        except Exception:
            pass
        try:
            h = _get_nvml_device()
            if h is not None:
                import pynvml
                return float(pynvml.nvmlDeviceGetFanSpeed(h))
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        try:
            val = self.as_numeric()
            return f"{int(val)}%"
        except Exception:
            pass
        return "--%"

    def last_values(self) -> List[float]:
        pass


class GpuMemClockMhz(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            s = _get_active_hw_sensors()
            if s:
                sources, _ = s._read_sources()
                clk = s._find_gpu(sources, s._GPU_MEM_CLOCK)
                if clk and not math.isnan(clk) and clk > 0:
                    return float(clk)
        except Exception:
            pass
        try:
            h = _get_nvml_device()
            if h is not None:
                import pynvml
                return float(pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_MEM))
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        try:
            clk = self.as_numeric()
            if clk > 0:
                return f"{int(clk)} MHz"
        except Exception:
            pass
        return "-- MHz"

    def last_values(self) -> List[float]:
        pass


class CpuClockGhz(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            s = _get_active_hw_sensors()
            if s:
                freq = s.Cpu.frequency()
                if freq and not math.isnan(freq) and freq > 0:
                    return float(freq / 1000.0)
            import psutil
            f = psutil.cpu_freq()
            if f and f.current:
                return float(f.current / 1000.0)
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        try:
            val = self.as_numeric()
            if val > 0:
                return f"{val:.2f} GHz"
        except Exception:
            pass
        return "--.-- GHz"

    def last_values(self) -> List[float]:
        pass


class CpuTopCoreUsage(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            s = _get_active_hw_sensors()
            if s:
                sources, _ = s._read_sources()
                cpu_loads = [entry['data'] for name, entry in sources.items() if name.startswith('cpu') and name.endswith('usage') and name != 'cpu usage']
                if cpu_loads:
                    return float(max(cpu_loads))
            import psutil
            loads = psutil.cpu_percent(percpu=True)
            if loads:
                return float(max(loads))
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        val = self.as_numeric()
        return f"{int(val)}%" if val > 0 else "--%"

    def last_values(self) -> List[float]:
        pass


class CpuProcessCount(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import psutil
            return float(len(psutil.pids()))
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import psutil
            return f"{len(psutil.pids())} proc"
        except Exception:
            return "-- proc"

    def last_values(self) -> List[float]:
        pass


class CpuThreads(CustomDataSource):
    _last_check = 0.0
    _cached_threads = 0

    @classmethod
    def _get_live_thread_count(cls) -> int:
        now = time.time()
        if now - cls._last_check < 1.0 and cls._cached_threads > 0:
            return cls._cached_threads
        cls._last_check = now
        try:
            import ctypes
            from ctypes import wintypes
            ntdll = ctypes.WinDLL('ntdll.dll')
            buf_size = 1024 * 1024
            buf = ctypes.create_string_buffer(buf_size)
            ret_len = wintypes.ULONG()
            if ntdll.NtQuerySystemInformation(5, buf, buf_size, ctypes.byref(ret_len)) == 0:
                offset = 0
                total_threads = 0
                while True:
                    total_threads += ctypes.c_ulong.from_buffer(buf, offset + 4).value
                    next_offset = ctypes.c_ulong.from_buffer(buf, offset).value
                    if next_offset == 0:
                        break
                    offset += next_offset
                if total_threads > 0:
                    cls._cached_threads = total_threads
                    return total_threads
        except Exception:
            pass
        try:
            import psutil
            c = psutil.cpu_count(logical=True) or 0
            cls._cached_threads = c
            return c
        except Exception:
            return cls._cached_threads or 0

    def as_numeric(self) -> float:
        return float(self._get_live_thread_count())

    def as_string(self) -> str:
        count = self._get_live_thread_count()
        if count > 0:
            return f"{count}"
        return "--"

    def last_values(self) -> List[float]:
        pass


class RamSummary(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import psutil
            return float(psutil.virtual_memory().percent)
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import psutil
            vm = psutil.virtual_memory()
            used_gb = vm.used / (1024.0 ** 3)
            total_gb = vm.total / (1024.0 ** 3)
            return f"{used_gb:.1f}/{total_gb:.1f} GB ({int(vm.percent)}%)"
        except Exception:
            pass
        return "--.-/--.- GB"

    def last_values(self) -> List[float]:
        pass


class DiskSummary(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import shutil
            total, used, free = shutil.disk_usage("C:\\")
            return (used / total) * 100.0 if total > 0 else 0.0
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import shutil
            total, used, free = shutil.disk_usage("C:\\")
            if total > 0:
                free_gb = free / (1024.0 ** 3)
                total_gb = total / (1024.0 ** 3)
                return f"{free_gb:.0f}/{total_gb:.0f} GB"
        except Exception:
            pass
        return "---/--- GB"

    def last_values(self) -> List[float]:
        pass


class RamSummaryShort(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import psutil
            return float(psutil.virtual_memory().percent)
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import psutil
            vm = psutil.virtual_memory()
            used_gb = (vm.total - vm.available) / (1024.0 ** 3)
            total_gb = vm.total / (1024.0 ** 3)
            return f"{used_gb:.1f}/{total_gb:.0f} GB"
        except Exception:
            pass
        return "--.-/-- GB"

    def last_values(self) -> List[float]:
        pass


class FpsOnePercentLow(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import library.rtss_osd as rtss
            return rtss.read_1percent_low()
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import library.rtss_osd as rtss
            low = rtss.read_1percent_low()
            if low > 0:
                return f"{low:.0f} FPS"
        except Exception:
            pass
        return "-- FPS"

    def last_values(self) -> List[float]:
        pass


class FpsAvg(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import library.rtss_osd as rtss
            if rtss._fps_history:
                return float(sum(rtss._fps_history) / len(rtss._fps_history))
            fps = rtss.read_fps()
            return float(fps)
        except Exception:
            return 0.0

    def as_string(self) -> str:
        val = self.as_numeric()
        return f"{int(val)} FPS" if val > 0 else "-- FPS"

    def last_values(self) -> List[float]:
        pass


class FpsStability(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            import library.rtss_osd as rtss
            low = rtss.read_1percent_low()
            fps = rtss.read_fps()
            if fps > 0 and low > 0:
                return min(100.0, (low / fps) * 100.0)
        except Exception:
            pass
        return 0.0

    def as_string(self) -> str:
        val = self.as_numeric()
        return f"{int(val)}%" if val > 0 else "--%"

    def last_values(self) -> List[float]:
        pass


class _NetSpeedMonitor:
    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self._dl_str = "-- KB/s"
        self._ul_str = "-- KB/s"
        self._dl_rate = 0.0
        self._ul_rate = 0.0
        self._running = False
        self._thread = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @staticmethod
    def _format(bytes_sec: float) -> str:
        if bytes_sec < 1024:
            return f"{bytes_sec:.0f} B/s"
        elif bytes_sec < 1024 * 1024:
            return f"{bytes_sec / 1024.0:.1f} KB/s"
        elif bytes_sec < 1024 * 1024 * 1024:
            return f"{bytes_sec / (1024.0 ** 2):.1f} MB/s"
        else:
            return f"{bytes_sec / (1024.0 ** 3):.2f} GB/s"

    def _loop(self):
        import psutil
        last_io = None
        last_t = time.monotonic()
        while self._running:
            # psutil.net_io_counters() can fail transiently on Windows (e.g.
            # "GetAdaptersAddresses() syscall failed" when resuming from sleep).
            # An uncaught error here used to kill the thread and freeze the
            # speed values until the app was restarted.
            try:
                curr_io = psutil.net_io_counters()
            except Exception as e:
                logger.debug(f"net_io_counters failed, retrying: {e}")
                last_io = None
                time.sleep(2.0)
                continue
            now = time.monotonic()
            if last_io is None:
                last_io, last_t = curr_io, now
                time.sleep(1.0)
                continue
            dt = max(0.1, now - last_t)
            self._dl_rate = max(0.0, (curr_io.bytes_recv - last_io.bytes_recv) / dt)
            self._ul_rate = max(0.0, (curr_io.bytes_sent - last_io.bytes_sent) / dt)
            self._dl_str = self._format(self._dl_rate)
            self._ul_str = self._format(self._ul_rate)
            last_io = curr_io
            last_t = now
            time.sleep(1.0)

    def start(self):
        if not self._running:
            self._running = True
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def get_download(self) -> str:
        return self._dl_str

    def get_upload(self) -> str:
        return self._ul_str


class NetDownloadSpeed(CustomDataSource):
    # Historial en KB/s para LINE_GRAPH (una muestra por refresco, ~2 min)
    _history = _TimedHistory(size=40, period_s=2.0)

    def as_numeric(self) -> float:
        rate = _NetSpeedMonitor.get_instance()._dl_rate
        NetDownloadSpeed._history.add(rate / 1024.0)
        return rate

    def as_string(self) -> str:
        return _NetSpeedMonitor.get_instance().get_download()

    def last_values(self) -> List[float]:
        return NetDownloadSpeed._history.values()


class NetUploadSpeed(CustomDataSource):
    _history = _TimedHistory(size=40, period_s=2.0)

    def as_numeric(self) -> float:
        rate = _NetSpeedMonitor.get_instance()._ul_rate
        NetUploadSpeed._history.add(rate / 1024.0)
        return rate

    def as_string(self) -> str:
        return _NetSpeedMonitor.get_instance().get_upload()

    def last_values(self) -> List[float]:
        return NetUploadSpeed._history.values()


class DiskUsedSummary(CustomDataSource):
    """Espacio USADO/total de C: (DiskSummary devuelve libre/total, que junto a una barra de uso confunde)."""

    def as_numeric(self) -> float:
        try:
            import shutil
            total, used, free = shutil.disk_usage("C:\\")
            return (used / total) * 100.0 if total > 0 else 0.0
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            import shutil
            total, used, free = shutil.disk_usage("C:\\")
            if total > 0:
                return f"{used / (1024.0 ** 3):.0f}/{total / (1024.0 ** 3):.0f} GB"
        except Exception:
            pass
        return "---/--- GB"

    def last_values(self) -> List[float]:
        pass


def _ram_gb():
    import psutil
    vm = psutil.virtual_memory()
    return (vm.total - vm.available) / (1024.0 ** 3), vm.available / (1024.0 ** 3), vm.percent


def _disk_gb():
    import shutil
    total, used, free = shutil.disk_usage("C:\\")
    return used / (1024.0 ** 3), free / (1024.0 ** 3), (used / total * 100.0) if total else 0.0


class RamUsedGB(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            return _ram_gb()[2]
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            return f"{_ram_gb()[0]:.1f} GB usada"
        except Exception:
            return "-- GB usada"

    def last_values(self) -> List[float]:
        pass


class RamFreeGB(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            return _ram_gb()[1]
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            return f"{_ram_gb()[1]:.1f} GB libre"
        except Exception:
            return "-- GB libre"

    def last_values(self) -> List[float]:
        pass


class DiskUsedGB(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            return _disk_gb()[2]
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            return f"{_disk_gb()[0]:.0f} GB usado"
        except Exception:
            return "-- GB usado"

    def last_values(self) -> List[float]:
        pass


class DiskFreeGB(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            return _disk_gb()[1]
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            return f"{_disk_gb()[1]:.0f} GB libre"
        except Exception:
            return "-- GB libre"

    def last_values(self) -> List[float]:
        pass


class GameSessionTime(CustomDataSource):
    """Tiempo jugando a la partida actual: empieza al detectar FPS y se reinicia tras 2 min sin juego."""
    _start = None
    _last_seen = 0.0

    def as_numeric(self) -> float:
        try:
            import library.rtss_osd as rtss
            fps = rtss.read_fps()
        except Exception:
            fps = 0
        now = time.monotonic()
        if fps > 0:
            if GameSessionTime._start is None or now - GameSessionTime._last_seen > 120:
                GameSessionTime._start = now
            GameSessionTime._last_seen = now
        elif GameSessionTime._start is not None and now - GameSessionTime._last_seen > 120:
            GameSessionTime._start = None
        return 0.0 if GameSessionTime._start is None else now - GameSessionTime._start

    def as_string(self) -> str:
        secs = int(self.as_numeric())
        if GameSessionTime._start is None:
            return "SIN JUEGO"
        return f"{secs // 3600}h {(secs % 3600) // 60:02d}m"

    def last_values(self) -> List[float]:
        pass


class PcPowerTotal(CustomDataSource):
    """Consumo total aproximado del PC: CPU + GPU (W)."""

    def as_numeric(self) -> float:
        return CpuWatts().as_numeric() + GpuWatts().as_numeric()

    def as_string(self) -> str:
        w = self.as_numeric()
        return f"{w:.0f} W" if w > 0 else "-- W"

    def last_values(self) -> List[float]:
        pass


class SystemUptimeShort(CustomDataSource):
    def as_numeric(self) -> float:
        try:
            from uptime import uptime
            return float(uptime())
        except Exception:
            return 0.0

    def as_string(self) -> str:
        try:
            from uptime import uptime
            up = int(uptime())
            d = up // 86400
            h = (up % 86400) // 3600
            m = (up % 3600) // 60
            if d > 0:
                return f"{d}d {h:02d}h {m:02d}m"
            else:
                return f"{h}h {m:02d}m"
        except Exception:
            return "--h --m"

    def last_values(self) -> List[float]:
        pass


# Arrancar monitores al importar para que empiecen a obtener datos cuanto antes.
_MideaACMonitor.get_instance().start()
_FusionSolarMonitor.get_instance().start()
_PingMonitor.get_instance().start()
_MediaMonitor.get_instance().start()
_NetSpeedMonitor.get_instance().start()

