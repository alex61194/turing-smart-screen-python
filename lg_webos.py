"""
LG Smart TV (webOS) Masterpiece Controller & Root Engine
=========================================================
Provides 0ms latency local WebSocket SSAP & Pointer control for webOS:
1. Power On (Wake-on-LAN magic packet) / Power Off
2. D-Pad, Volume, Mute, Channel +/- & Direct Channel selection
3. High-performance App & Input switching (Netflix, YouTube, Prime, Kodi, Moonlight, etc.)
4. Picture & Sound Modes (Filmmaker, Game Optimizer, Cinema, Soundbar ARC)
5. Screen Off (eco audio mode) & TV Toast Notifications
"""

import asyncio
import json
import logging
import os
import socket
import ssl
import threading
import websockets
from typing import Any, Dict, Optional

_LOGGER = logging.getLogger("LG_TV")
_LOGGER.setLevel(logging.INFO)

LG_IP = "192.168.1.42"
LG_MAC = "f8:b9:5a:8a:60:d2"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "lg_tv_key.json")

def discover_lg_ip() -> str:
    """Dynamically scans ARP table for LG TV MAC to handle DHCP changes automatically."""
    global LG_IP
    try:
        import subprocess
        res = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=2.0)
        clean_mac = LG_MAC.lower().replace(":", "-")
        for line in res.stdout.splitlines():
            if clean_mac in line.lower() or "f8-b9-5a-8a-60-d2" in line.lower():
                parts = line.split()
                if len(parts) >= 2 and parts[0].startswith("192.168.1."):
                    discovered_ip = parts[0]
                    if discovered_ip != LG_IP:
                        LG_IP = discovered_ip
                        _LOGGER.info("LG TV dynamically discovered at IP %s", LG_IP)
                    return LG_IP
    except Exception:
        pass
    return LG_IP

MANIFEST = {
    "manifestVersion": 1,
    "appVersion": "1.0",
    "signed": {
        "created": "20260822",
        "appId": "com.antigravity.centromando",
        "vendorId": "com.antigravity",
        "localizedAppNames": {"": "Centro de Mando 61194"},
        "permissions": [
            "LAUNCH", "LAUNCH_WEBAPP", "APP_TO_APP", "CLOSE", "TEST_OPEN", "TEST_PROTECTED",
            "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_JOYSTICK", "CONTROL_INPUT_MEDIA_RECORDING",
            "CONTROL_INPUT_MEDIA_PLAYBACK", "CONTROL_INPUT_TV", "CONTROL_POWER", "READ_APP_STATUS",
            "READ_CURRENT_CHANNEL", "READ_INPUT_DEVICE_LIST", "READ_NETWORK_STATUS", "READ_RUNNING_APPS",
            "READ_TV_CHANNEL_LIST", "WRITE_NOTIFICATION_TOAST", "READ_SETTINGS", "WRITE_SETTINGS",
            "CONTROL_MOUSE_AND_KEYBOARD", "READ_INSTALLED_APPS"
        ]
    },
    "permissions": [
        "LAUNCH", "LAUNCH_WEBAPP", "APP_TO_APP", "CLOSE", "TEST_OPEN", "TEST_PROTECTED",
        "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_JOYSTICK", "CONTROL_INPUT_MEDIA_RECORDING",
        "CONTROL_INPUT_MEDIA_PLAYBACK", "CONTROL_INPUT_TV", "CONTROL_POWER", "READ_APP_STATUS",
        "READ_CURRENT_CHANNEL", "READ_INPUT_DEVICE_LIST", "READ_NETWORK_STATUS", "READ_RUNNING_APPS",
        "READ_TV_CHANNEL_LIST", "WRITE_NOTIFICATION_TOAST", "READ_SETTINGS", "WRITE_SETTINGS",
        "CONTROL_MOUSE_AND_KEYBOARD", "READ_INSTALLED_APPS"
    ]
}

BUTTON_MAP = {
    "home": "HOME",
    "back": "BACK",
    "up": "UP",
    "down": "DOWN",
    "left": "LEFT",
    "right": "RIGHT",
    "ok": "ENTER",
    "enter": "ENTER",
    "menu": "MENU",
    "exit": "EXIT",
    "info": "INFO",
    "red": "RED",
    "green": "GREEN",
    "yellow": "YELLOW",
    "blue": "BLUE",
    "play": "PLAY",
    "pause": "PAUSE",
    "stop": "STOP",
    "rewind": "REWIND",
    "fastforward": "FASTFORWARD",
}

APP_MAP = {
    "netflix": "netflix",
    "youtube": "youtube.leanback.v4",
    "adfree": "youtube.leanback.v4",
    "prime": "amazon",
    "amazon": "amazon",
    "disney": "com.disney.disneyplus-prod",
    "kodi": "org.xbmc.kodi",
    "moonlight": "com.limelight.webos",
    "twitch": "twitch.adamffdev.v1",
    "spotify": "spotify-beehive",
    "apple": "com.apple.appletv",
    "appletv": "com.apple.appletv",
    "tivify": "com.tvup.app.tivify",
    "geforce": "com.geforcenow.play",
    "gfn": "com.geforcenow.play",
    "xcloud": "com.redphx.better-xcloud",
    "pluto": "com.plutotv.app",
    "hbchannel": "org.webosbrew.hbchannel",
    "homebrew": "org.webosbrew.hbchannel",
    "crunchyroll": "com.crunchyroll.webapp",
    "dazn": "dazn",
    "hdmi1": "com.webos.app.hdmi1",
    "hdmi2": "com.webos.app.hdmi2",
    "hdmi3": "com.webos.app.hdmi3",
    "livetv": "com.webos.app.livetv",
    "tv": "com.webos.app.livetv"
}


def load_client_key() -> str:
    if os.path.exists(KEY_FILE):
        try:
            with open(KEY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("client_key", "")
        except Exception:
            pass
    return ""


def send_wol(mac: str = LG_MAC):
    """Sends Wake-on-LAN magic packet to power ON the TV."""
    try:
        clean_mac = mac.replace(":", "").replace("-", "")
        data = bytes.fromhex("FF" * 6 + clean_mac * 16)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.sendto(data, ("255.255.255.255", 9))
            s.sendto(data, ("192.168.1.255", 9))
        _LOGGER.info("Wake-on-LAN enviado con éxito a LG TV (%s)", mac)
        return True
    except Exception as e:
        _LOGGER.error("Error enviando WoL: %s", e)
        return False


def _get_ssl_ctx():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def _send_button_via_pointer(button_name: str):
    try:
        key = load_client_key()
        ssl_ctx = _get_ssl_ctx()
        reg_payload = {
            "type": "register",
            "id": "reg_btn",
            "payload": {
                "forcePairing": False,
                "pairingType": "PROMPT",
                "client-key": key,
                "manifest": MANIFEST
            }
        }
        
        async with websockets.connect(f"wss://{discover_lg_ip()}:3001", ssl=ssl_ctx, ping_interval=None, open_timeout=2.0) as ws:
            await ws.send(json.dumps(reg_payload))
            await ws.recv()
            
            req = {"type": "request", "id": "ptr_cmd", "uri": "ssap://com.webos.service.networkinput/getPointerInputSocket"}
            await ws.send(json.dumps(req))
            resp = json.loads(await ws.recv())
            socket_path = resp.get("payload", {}).get("socketPath")
            
            if socket_path:
                async with websockets.connect(socket_path, ssl=ssl_ctx, ping_interval=None, open_timeout=2.0) as p_ws:
                    btn_str = f"type:button\nname:{button_name.upper()}\n\n"
                    await p_ws.send(btn_str)
                    _LOGGER.info("LG TV Pointer button '%s' sent successfully", button_name)
    except Exception as e:
        _LOGGER.debug("LG TV Pointer error (%s): %s", button_name, e)


async def _send_ssap_command(uri: str, payload: dict = None) -> dict:
    try:
        key = load_client_key()
        ssl_ctx = _get_ssl_ctx()
        reg_payload = {
            "type": "register",
            "id": "reg_ssap",
            "payload": {
                "forcePairing": False,
                "pairingType": "PROMPT",
                "client-key": key,
                "manifest": MANIFEST
            }
        }
        
        async with websockets.connect(f"wss://{discover_lg_ip()}:3001", ssl=ssl_ctx, ping_interval=None, open_timeout=2.0) as ws:
            await ws.send(json.dumps(reg_payload))
            await ws.recv()
            
            req = {
                "type": "request",
                "id": "cmd_ssap",
                "uri": uri,
                "payload": payload or {}
            }
            await ws.send(json.dumps(req))
            resp = await ws.recv()
            _LOGGER.info("LG TV SSAP command '%s' result: %s", uri, resp)
            return json.loads(resp)
    except Exception as e:
        _LOGGER.debug("LG TV SSAP command error (%s): %s", uri, e)
        return {"error": str(e)}


def send_lg_command(action: str, val: str = "") -> dict:
    """Non-blocking synchronous execution of LG TV action."""
    action_lower = action.lower().strip()
    val_lower = str(val).lower().strip()
    
    # 1. Pointer buttons (D-Pad, Home, Back, Colors, Media)
    if action_lower in BUTTON_MAP:
        btn = BUTTON_MAP[action_lower]
        threading.Thread(target=lambda: asyncio.run(_send_button_via_pointer(btn)), daemon=True).start()
        return {"status": "ok", "type": "pointer_button", "button": btn}
    
    # 2. Power Controls (Wake-on-LAN On, Standby Off)
    if action_lower == "power_on" or (action_lower == "power" and val_lower == "on"):
        send_wol(LG_MAC)
        return {"status": "ok", "action": "power_on", "method": "wol"}
    elif action_lower in ("power_off", "turn_off") or (action_lower == "power" and val_lower == "off"):
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://system/turnOff")), daemon=True).start()
        return {"status": "ok", "action": "power_off"}
    elif action_lower == "power":
        # Toggle power
        send_wol(LG_MAC)
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://system/turnOff")), daemon=True).start()
        return {"status": "ok", "action": "power_toggle"}

    # 3. Volume and Audio Controls
    if action_lower == "vol_up":
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://audio/volumeUp")), daemon=True).start()
        return {"status": "ok", "action": "vol_up"}
    elif action_lower == "vol_down":
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://audio/volumeDown")), daemon=True).start()
        return {"status": "ok", "action": "vol_down"}
    elif action_lower == "vol_set":
        v = int(val) if val else 18
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://audio/setVolume", {"volume": v})), daemon=True).start()
        return {"status": "ok", "action": "vol_set", "volume": v}
    elif action_lower == "mute":
        m = str(val).lower() in ("true", "1", "yes")
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://audio/setMute", {"mute": m})), daemon=True).start()
        return {"status": "ok", "action": "mute", "muted": m}
    elif action_lower == "sound_output":
        # Sound outputs: tv_speaker, external_arc, optical, bt_soundbar
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://audio/changeSoundOutput", {"output": val})), daemon=True).start()
        return {"status": "ok", "action": "sound_output", "output": val}

    # 4. Channels
    elif action_lower == "ch_up":
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://tv/channelUp")), daemon=True).start()
        return {"status": "ok", "action": "channel_up"}
    elif action_lower == "ch_down":
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://tv/channelDown")), daemon=True).start()
        return {"status": "ok", "action": "channel_down"}
    elif action_lower == "channel":
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://tv/openChannel", {"channelNumber": str(val)})), daemon=True).start()
        return {"status": "ok", "action": "set_channel", "channel": val}

    # 5. Apps / HDMI
    elif action_lower in ("app", "input"):
        app_id = APP_MAP.get(val_lower, val)
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://system.launcher/launch", {"id": app_id})), daemon=True).start()
        return {"status": "ok", "action": "launch_app", "id": app_id}

    # 6. Picture Modes & Eco Screen Off
    elif action_lower == "picture_mode":
        # Picture modes: game, cinema, filmmaker, expert1, vivid, standard
        mode_map = {"filmmaker": "filmMaker", "game": "game", "cinema": "cinema", "vivid": "vivid", "expert": "expert1"}
        m_val = mode_map.get(val_lower, val)
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://settings/setSystemSettings", {
            "category": "picture",
            "settings": {"pictureMode": m_val}
        })), daemon=True).start()
        return {"status": "ok", "action": "picture_mode", "mode": m_val}
    elif action_lower == "screen_off":
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://com.webos.service.tvpower/power/turnOffScreen")), daemon=True).start()
        return {"status": "ok", "action": "screen_off"}
    elif action_lower == "screen_on":
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://com.webos.service.tvpower/power/turnOnScreen")), daemon=True).start()
        return {"status": "ok", "action": "screen_on"}

    # 7. Toast Notifications
    elif action_lower == "toast":
        msg = str(val) or "Notificación desde Centro de Mando 61194"
        threading.Thread(target=lambda: asyncio.run(_send_ssap_command("ssap://system.notifications/createToast", {"message": msg})), daemon=True).start()
        return {"status": "ok", "action": "toast", "message": msg}

    # Fallback default pointer button
    threading.Thread(target=lambda: asyncio.run(_send_button_via_pointer("ENTER")), daemon=True).start()
    return {"status": "ok", "action": action}


def get_live_tv_status() -> dict:
    """Query live TV status (Volume, Mute, Running App)."""
    try:
        loop = asyncio.new_event_loop()
        res_vol = loop.run_until_complete(_send_ssap_command("ssap://audio/getVolume"))
        res_app = loop.run_until_complete(_send_ssap_command("ssap://com.webos.applicationManager/getForegroundAppInfo"))
        loop.close()
        
        st = res_vol.get("payload", {}).get("volumeStatus", {})
        app_info = res_app.get("payload", {})
        app_id = app_info.get("appId", "")
        
        # Friendly app name
        friendly_app = "TDT / HDMI"
        for k, v in APP_MAP.items():
            if v == app_id:
                friendly_app = k.capitalize()
                break

        return {
            "power": True,
            "volume": st.get("volume", 18),
            "muted": st.get("muteStatus", False),
            "sound_output": st.get("soundOutput", "tv_external_speaker"),
            "current_app": friendly_app,
            "app_id": app_id
        }
    except Exception:
        return {"power": False}
