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
import platform
import time
from abc import ABC, abstractmethod
from typing import List
from urllib.parse import parse_qs, urlparse
from library.log import logger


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

    def __init__(self):
        self._loop = None
        self._thread = None
        self._running = False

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
            # Potencia instantanea calculada a partir del contador acumulado.
            # Muchos splits Midea no exponen real_time_power por LAN, asi que
            # derivamos los W midiendo cuánto sube total_energy entre lecturas.
            "derived_power_w": 0.0,
        }
        self._cache_lock = threading.Lock()
        self._ready = threading.Event()
        # Ring buffer de potencia instantanea por tick.
        # Cada vez que el contador salta, calculamos W = delta_kWh * 3.6e6 / delta_s
        # y guardamos en un buffer de las ultimas N lecturas para suavizar.
        self._tick_powers = deque(maxlen=3)
        self._last_total = None
        self._last_tick_ts = None
        self._power_w = 0.0
        self._zero_since = None  # timestamp: desde cuando el AC lleva en 0 W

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

    async def _refresh_loop(self):
        try:
            from msmart.device import AirConditioner
            from msmart.discover import Discover
        except ImportError as e:
            _AC_LOGGER.error("msmart library not installed: %s", e)
            self._ready.set()
            return

        creds = _load_midea_creds()
        if not creds or not all(creds.get(k) for k in ("ip", "port", "device_id", "token", "key")):
            _AC_LOGGER.error("Midea AC credentials not found (define env vars "
                             "AC_IP/AC_PORT/AC_DEVICE_ID/AC_TOKEN/AC_KEY or create %s)", _CREDS_PATH)
            self._ready.set()
            return

        device_id = creds["device_id"]
        current_ip = creds["ip"]
        port = creds["port"]
        token = creds["token"]
        key = creds["key"]

        device = None
        authenticated = False

        while self._running:
            if not authenticated:
                try:
                    device = AirConditioner(ip=current_ip, device_id=device_id, port=port)
                    await device.authenticate(token=token, key=key)
                    device.enable_energy_usage_requests = True
                    authenticated = True
                    self._ready.set()
                    await device.refresh()
                    self._update_cache(device)
                    _AC_LOGGER.info("Midea AC authenticated (%s): indoor=%.1fC, total=%.1fkWh",
                                    current_ip,
                                    device.indoor_temperature,
                                    device.get_total_energy_usage() or 0)
                except Exception as e:
                    _AC_LOGGER.warning("Midea AC auth failed at %s: %s. Intentando autodescubrir en LAN...", current_ip, e)
                    try:
                        discovered = await Discover.discover()
                        found_ip = None
                        for d in discovered:
                            d_id = getattr(d, "id", None) or getattr(d, "device_id", None)
                            if d_id == device_id or str(d_id) == str(device_id):
                                found_ip = getattr(d, "ip", None)
                                break
                        if found_ip and found_ip != current_ip:
                            _AC_LOGGER.info("Midea AC re-descubierto en nueva IP: %s (antes: %s)", found_ip, current_ip)
                            current_ip = found_ip
                            creds["ip"] = found_ip
                            try:
                                with open(_CREDS_PATH, "w") as f:
                                    json.dump(creds, f, indent=2)
                            except Exception:
                                pass
                    except Exception as disc_err:
                        _AC_LOGGER.warning("Midea AC discovery error: %s", disc_err)

                    self._ready.set()
                    await asyncio.sleep(15)
                    continue

            try:
                await device.refresh()
                self._update_cache(device)
            except Exception as e:
                _AC_LOGGER.warning("Midea AC refresh error: %s", e)
                authenticated = False

            await asyncio.sleep(5)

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
    def as_numeric(self) -> float:
        return self._monitor.get("indoor_temperature") or 0.0

    def as_string(self) -> str:
        val = self._monitor.get("indoor_temperature")
        if val is None:
            return "--°C"
        return f"{val:.0f}°C"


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
        return float(val.value) if val else 0.0

    def as_string(self) -> str:
        val = self._monitor.get("operational_mode")
        if val is None:
            return "--"
        return self._MODE_NAMES.get(val.value, str(val.name))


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
        return float(val.value) if val else 0.0

    def as_string(self) -> str:
        val = self._monitor.get("fan_speed")
        if val is None:
            return "--"
        return self._FAN_NAMES.get(val.value, str(val.name))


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

    def __init__(self):
        self._running = False
        self._cache = {
            "generation_w": 0,
            "generation_today_kwh": 0,
            "generation_total_kwh": 0,
            "consumption_today_kwh": 0,
            "consumption_w": 0,
            "surplus_w": 0,
        }
        self._cache_lock = threading.Lock()
        self._ready = threading.Event()
        self._station_dn = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def get(self, key):
        with self._cache_lock:
            return self._cache.get(key)

    def _update_cache_from_kpi(self, data):
        with self._cache_lock:
            kw = float(data.get("currentPower") or 0)
            self._cache["generation_w"] = kw * 1000
            self._cache["generation_today_kwh"] = float(data.get("dailyEnergy") or 0)
            self._cache["generation_total_kwh"] = float(data.get("cumulativeEnergy") or 0)
            self._cache["consumption_today_kwh"] = float(data.get("dailyUseEnergy") or 0)

    def _update_cache_from_eflow(self, data):
        flow_data = data["flow"]
        load_w = 0
        pv_w = 0
        for node in flow_data.get("nodes", []):
            nid = node.get("id")
            val = node.get("value")
            if nid == "5" and val is not None:
                load_w = float(val) * 1000
            elif nid == "0" and val is not None:
                pv_w = float(val) * 1000
        with self._cache_lock:
            self._cache["consumption_w"] = load_w
            self._cache["surplus_w"] = pv_w - load_w

    def _try_requests_login(self, username, password):
        """Intenta login via requests HTTP directo. Devuelve (session, station_dn) o (None, None)."""
        base = "https://eu5.fusionsolar.huawei.com"

        session = requests.Session()
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Content-Type": "application/json",
        })

        # GET inicial para obtener cookies
        session.get(base, timeout=15)

        # Intentar login via API interna
        endpoints = [
            "/rest/pvms/web/account/v1/login",
            "/rest/pvms/web/account/v1/loginByTenant",
            "/thirdData/login",
        ]
        logged_in = False
        for ep in endpoints:
            try:
                if "thirdData" in ep:
                    body = {"userName": username, "systemCode": password}
                else:
                    body = {"userName": username, "password": password}
                r = session.post(f"{base}{ep}", json=body, timeout=10)
                if r.status_code == 200:
                    j = r.json()
                    if j.get("success") or "login" not in r.url.lower():
                        logged_in = True
                        _AC_LOGGER.info("FusionSolar login requests OK via %s", ep)
                        break
            except Exception:
                continue

        if not logged_in:
            return None, None

        # Obtener station list
        try:
            r = session.post(f"{base}/rest/pvms/web/station/v1/station/station-list", json={}, timeout=10)
            j = r.json()
            if j.get("success") and j.get("data", {}).get("list"):
                dn = j["data"]["list"][0]["dn"]
                _AC_LOGGER.info("FusionSolar station DN (requests): %s", dn)
                return session, dn
        except Exception as e:
            _AC_LOGGER.warning("FusionSolar station-list via requests falló: %s", e)

        return session, None

    def _poll_requests(self, session, station_dn):
        """Bucle de polling via requests. Devuelve False si hay que reconectar."""
        base = "https://eu5.fusionsolar.huawei.com"

        try:
            r = session.post(
                f"{base}/rest/pvms/web/station/v1/overview/station-real-kpi",
                params={"stationDn": station_dn, "_": int(time.time() * 1000)},
                json={}, timeout=10
            )
            resp = r.json()
            if resp.get("success") and resp.get("data"):
                self._update_cache_from_kpi(resp["data"])
            else:
                return False
        except Exception:
            return False

        try:
            r = session.post(
                f"{base}/rest/pvms/web/station/v3/overview/energy-flow",
                params={"stationDn": station_dn, "featureId": "aifc", "_": int(time.time() * 1000)},
                json={}, timeout=10
            )
            eflow = r.json()
            if eflow.get("success") and eflow.get("data"):
                self._update_cache_from_eflow(eflow["data"])
        except Exception:
            pass

        return True

    def _run(self):
        creds = _load_fusion_creds()
        if not creds:
            _AC_LOGGER.warning("FusionSolar credentials not found (define env vars "
                               "FUSIONSOLAR_USER/FUSIONSOLAR_PASS o crea %s)", _FUSION_CREDS_PATH)
            self._ready.set()
            return

        username = creds.get("username", "")
        password = creds.get("password", "")
        if not username or not password:
            _AC_LOGGER.error("FusionSolar credentials incomplete")
            self._ready.set()
            return

        _AC_LOGGER.info("Starting FusionSolar monitor...")

        # Intentar primero con requests (rápido, ~2-3s)
        session, station_dn = self._try_requests_login(username, password)
        if session is not None and station_dn:
            _AC_LOGGER.info("FusionSolar: usando requests HTTP (rápido)")
            self._station_dn = station_dn
            self._ready.set()
            # Primer poll inmediato
            self._poll_requests(session, station_dn)
            while self._running:
                if not self._poll_requests(session, station_dn):
                    _AC_LOGGER.warning("FusionSolar requests poll falló, reintentando login...")
                    break
                time.sleep(30)
            session.close()

        # Fallback: Playwright si requests no funciona
        _AC_LOGGER.info("FusionSolar: requests no disponible, usando Playwright...")
        while self._running:
            browser = None
            pw = None
            try:
                from playwright.sync_api import sync_playwright
                pw = sync_playwright().start()
                browser = pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
                context = browser.new_context(
                    viewport={"width": 1280, "height": 800}, 
                    locale="es-ES",
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                )
                page = context.new_page()

                def _block_heavy_resources(route):
                    if route.request.resource_type in ["image", "media", "font"]:
                        route.abort()
                    else:
                        route.continue_()

                page.route("**/*", _block_heavy_resources)
                station_dn = self._station_dn

                def _capture_dn(response):
                    nonlocal station_dn
                    if 'station-real-kpi' in response.url and station_dn is None:
                        from urllib.parse import urlparse, parse_qs
                        parsed = urlparse(response.url)
                        params = parse_qs(parsed.query)
                        dn = params.get('stationDn', [None])[0]
                        if dn:
                            station_dn = dn
                            _AC_LOGGER.info("FusionSolar station DN: %s", station_dn)

                page.on("response", _capture_dn)
                page.goto("https://eu5.fusionsolar.huawei.com", timeout=45000)
                page.wait_for_load_state("networkidle", timeout=20000)

                inputs = page.locator("input.right_name_textfield").all()
                if len(inputs) < 2:
                    raise Exception("No se encontraron los campos de Login en el portal")
                inputs[0].fill(username)
                inputs[1].fill(password)
                page.wait_for_timeout(1000)
                page.locator("div.loginBtn:has-text('Iniciar sesión')").first.click()
                page.wait_for_timeout(5000)
                page.wait_for_load_state("networkidle", timeout=25000)

                if "login" in page.url.lower():
                    _AC_LOGGER.error("FusionSolar login fallido en credenciales")
                    self._ready.set()
                    break

                _AC_LOGGER.info("FusionSolar login exitoso (Playwright), obteniendo estación...")
                page.wait_for_timeout(3000)

                if not station_dn:
                    try:
                        sl = page.evaluate("""
                            async () => {
                                const r = await fetch(
                                    '/rest/pvms/web/station/v1/station/station-list',
                                    { credentials: 'include' }
                                );
                                return await r.json();
                            }
                        """)
                        if sl and sl.get("data") and sl["data"].get("list"):
                            station_dn = sl["data"]["list"][0]["dn"]
                            _AC_LOGGER.info("FusionSolar station DN (list): %s", station_dn)
                    except Exception as e:
                        _AC_LOGGER.warning("station-list API falló de inicio: %s", e)

                self._station_dn = station_dn
                self._ready.set()

                while self._running:
                    if not station_dn:
                        break

                    resp = page.evaluate("""
                        async (dn) => {
                            const r = await fetch(
                                '/rest/pvms/web/station/v1/overview/station-real-kpi?stationDn='
                                + encodeURIComponent(dn) + '&_=' + Date.now(),
                                { credentials: 'include' }
                            );
                            return await r.json();
                        }
                    """, station_dn)

                    if resp and resp.get("success") and resp.get("data"):
                        self._update_cache_from_kpi(resp["data"])
                    else:
                        break

                    try:
                        eflow = page.evaluate("""
                            async (dn) => {
                                const r = await fetch(
                                    '/rest/pvms/web/station/v3/overview/energy-flow?stationDn='
                                    + encodeURIComponent(dn) + '&featureId=aifc&_=' + Date.now(),
                                    { credentials: 'include' }
                                );
                                return await r.json();
                            }
                        """, station_dn)
                        if eflow and eflow.get("success") and eflow.get("data"):
                            self._update_cache_from_eflow(eflow["data"])
                    except Exception:
                        pass

                    time.sleep(30)

            except Exception as e:
                _AC_LOGGER.error("Error crítico en monitor FusionSolar: %s. Reabriendo instancia...", e)
                if not self._ready.is_set():
                    self._ready.set()
            finally:
                try:
                    if browser:
                        browser.close()
                    if pw:
                        pw.stop()
                except Exception:
                    pass

            time.sleep(10)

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
        return self._ready.is_set()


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
        return self._monitor.get("generation_w")

    def as_string(self) -> str:
        w = self._monitor.get("generation_w")
        if not self._monitor.ready:
            return "-- W"
        if w <= 0:
            return "0 W"
        if w < 1000:
            return f"{w:.0f} W"
        else:
            return f"{w / 1000:.2f} kW"


class SolarGenerationToday(_FusionSolarBase):
    def as_numeric(self) -> float:
        return self._monitor.get("generation_today_kwh")

    def as_string(self) -> str:
        kwh = self._monitor.get("generation_today_kwh")
        if not self._monitor.ready:
            return "-- kWh"
        return f"{kwh:.1f} kWh"


class HousePowerConsumption(_FusionSolarBase):
    def as_numeric(self) -> float:
        return self._monitor.get("consumption_today_kwh")

    def as_string(self) -> str:
        kwh = self._monitor.get("consumption_today_kwh")
        if not self._monitor.ready:
            return "-- kWh"
        return f"{kwh:.1f} kWh"


class SolarConsumption(_FusionSolarBase):
    def as_numeric(self) -> float:
        return self._monitor.get("consumption_w")

    def as_string(self) -> str:
        w = self._monitor.get("consumption_w")
        if not self._monitor.ready:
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
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(1.2)
                t0 = time.perf_counter()
                s.connect((self._target_host, 53))
                lat = (time.perf_counter() - t0) * 1000.0
                s.close()
                self._latency = round(lat, 1)
            except Exception:
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(1.2)
                    t0 = time.perf_counter()
                    s.connect(("8.8.8.8", 53))
                    lat = (time.perf_counter() - t0) * 1000.0
                    s.close()
                    self._latency = round(lat, 1)
                except Exception:
                    self._latency = 0.0
            time.sleep(1.5)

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
        self._thread = None
        self._running = False

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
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
                    return "Sin reproducción", "", "", False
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
                if target_session:
                    props = await target_session.try_get_media_properties_async()
                    artist = MediaNowPlaying._clean_text(props.artist)
                    title = MediaNowPlaying._clean_text(props.title)
                    if artist and title:
                        return f"{artist} - {title}", artist, title, is_playing
                    elif title:
                        return title, "", title, is_playing
                    elif artist:
                        return artist, artist, "", is_playing
                return "Sin reproducción", "", "", False
            except Exception:
                return "Sin reproducción", "", "", False

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        while self._running:
            try:
                full, art, tit, playing = loop.run_until_complete(_fetch())
                self._cached_media = full
                self._cached_artist = art
                self._cached_title = tit
                self._cached_playing = playing
            except Exception:
                pass
            time.sleep(1.0)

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


class MediaNowPlaying(CustomDataSource):
    @staticmethod
    def _clean_text(text: str) -> str:
        if not text:
            return ""
        try:
            import unicodedata
            charmap = {'ł': 'l', 'Ł': 'L', 'ø': 'o', 'Ø': 'O', 'ß': 'ss', 'æ': 'ae', 'Æ': 'AE', 'œ': 'oe', 'Œ': 'OE'}
            for k, v in charmap.items():
                text = text.replace(k, v)
            text = ''.join(c for c in unicodedata.normalize('NFD', text) if unicodedata.category(c) != 'Mn')
            return text.strip()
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


class MediaArtist(CustomDataSource):
    def as_numeric(self) -> float:
        return 1.0 if _MediaMonitor.get_instance().is_playing() else 0.0

    def as_string(self) -> str:
        art = _MediaMonitor.get_instance().get_artist()
        return art or "Sin artista"

    def last_values(self) -> List[float]:
        pass


class MediaTitle(CustomDataSource):
    def as_numeric(self) -> float:
        return 1.0 if _MediaMonitor.get_instance().is_playing() else 0.0

    def as_string(self) -> str:
        tit = _MediaMonitor.get_instance().get_title()
        return tit or "Sin pista"

    def last_values(self) -> List[float]:
        pass


class MediaStatus(CustomDataSource):
    def as_numeric(self) -> float:
        return 1.0 if _MediaMonitor.get_instance().is_playing() else 0.0

    def as_string(self) -> str:
        return "REPRODUCIENDO" if _MediaMonitor.get_instance().is_playing() else "PAUSADO"

    def last_values(self) -> List[float]:
        pass


# Arrancar monitores al importar para que empiecen a obtener datos cuanto antes.
_MideaACMonitor.get_instance().start()
_FusionSolarMonitor.get_instance().start()
_PingMonitor.get_instance().start()
_MediaMonitor.get_instance().start()