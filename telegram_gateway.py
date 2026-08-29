#!/usr/bin/env python3
"""
=============================================================================
Charo Telegram Gateway - Secure Remote Control for Centro de mando61194
=============================================================================
Allows remote smartphone control of Windows PC, Solar telemetry, AC climate,
and full Gemini 3.7 conversational assistant actions via Telegram.
"""

import json
import logging
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

# Safe background stdout/stderr
if sys.stdout is None:
    sys.stdout = open(LOG_DIR / "telegram_stdout.log", "a", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(LOG_DIR / "telegram_stderr.log", "a", encoding="utf-8")

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout if sys.stdout is not None else sys.stderr),
        logging.FileHandler(LOG_DIR / "telegram_gateway.log", encoding="utf-8"),
    ]
)
_LOGGER = logging.getLogger("telegram_gateway")

sys.path.insert(0, str(BASE_DIR))
import pc_control

CONFIG_FILE = BASE_DIR / "library" / "telegram_config.json"


def _load_config() -> dict:
    default_cfg = {
        "bot_token": os.environ.get("TELEGRAM_BOT_TOKEN", ""),
        "allowed_chat_id": os.environ.get("TELEGRAM_CHAT_ID", ""),
        "enabled": False,
    }
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                default_cfg.update(data)
        except Exception as e:
            _LOGGER.warning("Could not read telegram config: %s", e)
    else:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(default_cfg, f, indent=2)
    return default_cfg


def _api_call(token: str, method: str, params: dict = None, files: dict = None) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    if files:
        import mimetypes
        boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
        body = bytearray()
        for k, v in (params or {}).items():
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
        for field, (fname, fbytes) in files.items():
            mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{fname}\"\r\nContent-Type: {mime}\r\n\r\n".encode())
            body.extend(fbytes)
            body.extend(b"\r\n")
        body.extend(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(url, data=bytes(body), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    else:
        data = json.dumps(params).encode("utf-8") if params else None
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})

    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        _LOGGER.debug("Telegram API call %s failed: %s", method, e)
        return {"ok": False, "error": str(e)}


def send_telegram_message(token: str, chat_id: str, text: str):
    return _api_call(token, "sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "Markdown"})


def send_telegram_photo(token: str, chat_id: str, photo_path: str, caption: str = ""):
    if not os.path.exists(photo_path):
        return
    with open(photo_path, "rb") as f:
        pbytes = f.read()
    return _api_call(token, "sendPhoto", {"chat_id": chat_id, "caption": caption}, files={"photo": (os.path.basename(photo_path), pbytes)})


def get_dashboard_summary() -> str:
    try:
        req = urllib.request.Request("http://127.0.0.1:65001/api/data")
        with urllib.request.urlopen(req, timeout=2) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        pc_w = d.get("pc", {}).get("pc_total_power_w", 0)
        gpu_t = d.get("pc", {}).get("gpu_temp", 0)
        pv_w = d.get("solar", {}).get("pv_w", 0)
        house_w = d.get("solar", {}).get("house_power_w", 0)
        ac_p = "ENCENDIDO" if d.get("ac", {}).get("power") else "APAGADO"
        ac_t = d.get("ac", {}).get("target_temp", 24)
        return (
            f"⚡ *Centro de Mando - Estado*\n"
            f"• *Solar PV:* `{pv_w} W` | *Casa:* `{house_w} W`\n"
            f"• *Consumo PC:* `{pc_w} W` | *GPU:* `{gpu_t} °C`\n"
            f"• *Clima AC:* `{ac_p}` a `{ac_t} °C`\n"
        )
    except Exception as e:
        return f"Error consultando dashboard: {e}"


def run_telegram_loop():
    cfg = _load_config()
    token = cfg.get("bot_token", "").strip()
    allowed_chat = str(cfg.get("allowed_chat_id", "")).strip()

    if not token or token.startswith("TU_") or not cfg.get("enabled", False):
        _LOGGER.info("Telegram Gateway deshabilitado o sin token configurado en %s", CONFIG_FILE)
        return

    _LOGGER.info("Telegram Gateway ACTIVO. Escuchando mensajes...")
    offset = 0

    while True:
        try:
            res = _api_call(token, "getUpdates", {"offset": offset, "timeout": 20})
            if res.get("ok") and "result" in res:
                for update in res["result"]:
                    offset = update["update_id"] + 1
                    msg = update.get("message", {})
                    chat_id = str(msg.get("chat", {}).get("id", ""))
                    text = msg.get("text", "").strip()

                    if allowed_chat and chat_id != allowed_chat:
                        _LOGGER.warning("Unauthorized access attempt from chat_id: %s", chat_id)
                        send_telegram_message(token, chat_id, "⛔ Acceso no autorizado a Centro de Mando.")
                        continue

                    if not text:
                        continue

                    _LOGGER.info("Telegram command received from %s: %s", chat_id, text)

                    if text.startswith("/status") or text.lower() == "estado":
                        summary = get_dashboard_summary()
                        send_telegram_message(token, chat_id, summary)

                    elif text.startswith("/screenshot") or text.lower() == "pantalla":
                        import pyautogui
                        p = str(LOG_DIR / "tg_screen.jpg")
                        pyautogui.screenshot().save(p, "JPEG", quality=80)
                        send_telegram_photo(token, chat_id, p, "🖥️ Captura actual del escritorio")

                    elif text.startswith("/scene") or text.startswith("/modo"):
                        parts = text.split(maxsplit=1)
                        if len(parts) > 1:
                            res_s = pc_control.execute_scene(parts[1])
                            send_telegram_message(token, chat_id, f"🎭 {res_s}")
                        else:
                            send_telegram_message(token, chat_id, "Uso: `/scene gaming | cine | trabajo | salir`")

                    else:
                        try:
                            from gemini_voice_daemon import ask_charo
                            import asyncio
                            loop = asyncio.new_event_loop()
                            try:
                                charo_res = loop.run_until_complete(ask_charo(text))
                            finally:
                                loop.close()

                            reply = charo_res.get("reply", "Orden ejecutada.")
                            actions = charo_res.get("actions", {})
                            if actions:
                                exec_res = pc_control.execute_gemini_actions(actions)
                                send_telegram_message(token, chat_id, f"🤖 *Charo:* {reply}\n\n⚙️ *Acciones:* `{exec_res}`")
                            else:
                                send_telegram_message(token, chat_id, f"🤖 *Charo:* {reply}")
                        except Exception as e:
                            send_telegram_message(token, chat_id, f"Error en Charo: {e}")

        except Exception as e:
            _LOGGER.warning("Telegram loop error: %s", e)
            time.sleep(3)


if __name__ == "__main__":
    run_telegram_loop()
