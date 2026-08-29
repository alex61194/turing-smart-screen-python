import asyncio
import json
import logging
import os
from pathlib import Path
from msmart.device import AirConditioner

_LOGGER = logging.getLogger("midea_direct")

class MideaDirectController:
    def __init__(self, creds_path=None):
        if creds_path is None:
            creds_path = Path(__file__).resolve().parent.parent / "midea_ac_credentials.json"
        self.creds_path = creds_path
        self.device = None
        self.lock = asyncio.Lock()
        self.last_status = {}
        self._load_creds()

    def _load_creds(self):
        try:
            with open(self.creds_path, "r", encoding="utf-8") as f:
                self.creds = json.load(f)
        except Exception as e:
            _LOGGER.error("Error loading Midea credentials: %s", e)
            self.creds = {}

    async def get_device(self):
        if self.device is not None:
            return self.device

        ip = self.creds.get("ip", "192.168.1.33")
        port = int(self.creds.get("port", 6444))
        device_id = int(self.creds.get("device_id", 152832117870199))

        dev = AirConditioner(ip=ip, port=port, device_id=device_id)
        token = self.creds.get("token")
        key = self.creds.get("key")
        if token and key:
            try:
                await dev.authenticate(token=bytes.fromhex(token), key=bytes.fromhex(key))
            except Exception as e:
                _LOGGER.warning("Auth warning: %s", e)

        try:
            await dev.get_capabilities()
        except Exception as e:
            _LOGGER.warning("Get capabilities error: %s", e)

        self.device = dev
        return self.device

    async def get_status(self):
        async with self.lock:
            try:
                dev = await self.get_device()
                await dev.refresh()
                status = self._format_status(dev)
                self.last_status = status
                return status
            except Exception as e:
                _LOGGER.error("Error refreshing Midea AC status: %s", e)
                # Re-instantiate device on connection drop
                self.device = None
                return self.last_status or {"power": False, "target_temperature": 24, "indoor_temperature": 24, "mode": "cool"}

    async def set_power(self, power: bool):
        async with self.lock:
            dev = await self.get_device()
            dev.power_state = power
            await dev.apply()
            return self._format_status(dev)

    async def set_temperature(self, temp: float):
        async with self.lock:
            dev = await self.get_device()
            dev.target_temperature = float(temp)
            await dev.apply()
            return self._format_status(dev)

    async def set_mode(self, mode: str):
        async with self.lock:
            dev = await self.get_device()
            mode_map = {
                "auto": AirConditioner.OperationalMode.AUTO,
                "cool": AirConditioner.OperationalMode.COOL,
                "dry": AirConditioner.OperationalMode.DRY,
                "heat": AirConditioner.OperationalMode.HEAT,
                "fan": AirConditioner.OperationalMode.FAN_ONLY,
                "fan_only": AirConditioner.OperationalMode.FAN_ONLY,
            }
            op_mode = mode_map.get(mode.lower().strip(), AirConditioner.OperationalMode.COOL)
            dev.operational_mode = op_mode
            await dev.apply()
            return self._format_status(dev)

    async def set_fan_speed(self, speed: str):
        async with self.lock:
            dev = await self.get_device()
            speed_map = {
                "auto": AirConditioner.FanSpeed.AUTO,
                "low": AirConditioner.FanSpeed.LOW,
                "medium": AirConditioner.FanSpeed.MEDIUM,
                "high": AirConditioner.FanSpeed.HIGH,
                "mute": AirConditioner.FanSpeed.SILENT,
                "silent": AirConditioner.FanSpeed.SILENT,
            }
            fan_spd = speed_map.get(speed.lower().strip(), AirConditioner.FanSpeed.AUTO)
            dev.fan_speed = fan_spd
            await dev.apply()
            return self._format_status(dev)

    async def set_eco(self, eco: bool):
        async with self.lock:
            dev = await self.get_device()
            dev.eco = eco
            await dev.apply()
            return self._format_status(dev)

    async def set_turbo(self, turbo: bool):
        async with self.lock:
            dev = await self.get_device()
            dev.turbo = turbo
            await dev.apply()
            return self._format_status(dev)

    def _format_status(self, dev: AirConditioner):
        # Mode reverse mapping
        mode_str = "cool"
        try:
            if dev.operational_mode == AirConditioner.OperationalMode.AUTO: mode_str = "auto"
            elif dev.operational_mode == AirConditioner.OperationalMode.COOL: mode_str = "cool"
            elif dev.operational_mode == AirConditioner.OperationalMode.DRY: mode_str = "dry"
            elif dev.operational_mode == AirConditioner.OperationalMode.HEAT: mode_str = "heat"
            elif dev.operational_mode == AirConditioner.OperationalMode.FAN_ONLY: mode_str = "fan_only"
        except Exception:
            pass

        # Fan speed reverse mapping
        fan_str = "auto"
        try:
            if dev.fan_speed == AirConditioner.FanSpeed.AUTO: fan_str = "auto"
            elif dev.fan_speed == AirConditioner.FanSpeed.LOW: fan_str = "low"
            elif dev.fan_speed == AirConditioner.FanSpeed.MEDIUM: fan_str = "medium"
            elif dev.fan_speed == AirConditioner.FanSpeed.HIGH: fan_str = "high"
            elif dev.fan_speed == AirConditioner.FanSpeed.SILENT: fan_str = "silent"
        except Exception:
            pass

        return {
            "power": bool(dev.power_state),
            "target_temperature": float(dev.target_temperature or 24.0),
            "indoor_temperature": float(dev.indoor_temperature or 24.0),
            "outdoor_temperature": float(dev.outdoor_temperature or 28.0),
            "mode": mode_str,
            "fan_speed": fan_str,
            "eco": bool(getattr(dev, "eco", False)),
            "turbo": bool(getattr(dev, "turbo", False)),
            "display": bool(getattr(dev, "display_on", True)),
        }

# Global singleton
_midea_ctrl = None

def get_midea_controller():
    global _midea_ctrl
    if _midea_ctrl is None:
        _midea_ctrl = MideaDirectController()
    return _midea_ctrl

# Synchronous helper runners for dashboard.py
def sync_get_ac_status():
    ctrl = get_midea_controller()
    return asyncio.run(ctrl.get_status())

def sync_set_ac_power(power: bool):
    ctrl = get_midea_controller()
    return asyncio.run(ctrl.set_power(power))

def sync_set_ac_temp(temp: float):
    ctrl = get_midea_controller()
    return asyncio.run(ctrl.set_temperature(temp))

def sync_set_ac_mode(mode: str):
    ctrl = get_midea_controller()
    return asyncio.run(ctrl.set_mode(mode))

def sync_set_ac_fan(speed: str):
    ctrl = get_midea_controller()
    return asyncio.run(ctrl.set_fan_speed(speed))

def sync_set_ac_eco(eco: bool):
    ctrl = get_midea_controller()
    return asyncio.run(ctrl.set_eco(eco))

def sync_set_ac_turbo(turbo: bool):
    ctrl = get_midea_controller()
    return asyncio.run(ctrl.set_turbo(turbo))
