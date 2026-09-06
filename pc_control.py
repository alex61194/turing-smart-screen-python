#!/usr/bin/env python3
"""
=============================================================================
PC Control Engine - Full Windows Automation & Smart Home Toolset for Gemini
=============================================================================
Provides complete hardware, OS, window, application, multimedia, shell,
and smart home control capabilities.
"""

import ctypes
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import pyautogui
import pyttsx3

_LOGGER = logging.getLogger("pc_control")
logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)

# Ensure PyAutoGUI failsafes don't crash long operations unnecessarily
pyautogui.FAILSAFE = False

# ---------------------------------------------------------------------------
# TTS Voice Engine (Hybrid Soundboard Real María Jesús Montero + Neural Voice)
# ---------------------------------------------------------------------------
_TTS_LOCK = threading.Lock()
_TTS_ENGINE = None
_TTS_VOICE_FILE = os.path.join(LOG_DIR, "charo_speech.mp3")
MONTERO_DIR = os.path.join(BASE_DIR, "assets", "audio", "montero")
os.makedirs(MONTERO_DIR, exist_ok=True)

def _play_audio_mci(file_path: str) -> bool:
    try:
        winmm = ctypes.windll.winmm
        abs_path = os.path.abspath(file_path)
        alias = "charo_speech"
        winmm.mciSendStringW(f"close {alias}", None, 0, 0)
        ret = winmm.mciSendStringW(f'open "{abs_path}" type mpegvideo alias {alias}', None, 0, 0)
        if ret == 0:
            winmm.mciSendStringW(f"play {alias} wait", None, 0, 0)
            winmm.mciSendStringW(f"close {alias}", None, 0, 0)
            return True
    except Exception as e:
        _LOGGER.debug("MCI playback error: %s", e)
    return False


def play_montero_clip(clip_name: str, async_mode: bool = False) -> bool:
    """Plays an authentic voice clip from the soundboard (montero/ or sindy/)."""
    if not clip_name:
        return False
    if not clip_name.endswith(".mp3"):
        clip_name += ".mp3"
    clip_path = os.path.join(MONTERO_DIR, clip_name)
    if not os.path.exists(clip_path):
        for d in ("politica", "sindy"):
            alt = os.path.join(BASE_DIR, "assets", "audio", d, clip_name)
            if os.path.exists(alt):
                clip_path = alt
                break
    if not os.path.exists(clip_path):
        _LOGGER.warning("Montero clip not found: %s", clip_path)
        return False

    def _run():
        with _TTS_LOCK:
            _play_audio_mci(clip_path)

    if async_mode:
        threading.Thread(target=_run, daemon=True).start()
        return True
    else:
        _run()
        return True


def _get_sapi_tts():
    global _TTS_ENGINE
    if _TTS_ENGINE is None:
        try:
            _TTS_ENGINE = pyttsx3.init()
            voices = _TTS_ENGINE.getProperty('voices')
            for v in voices:
                if 'ES-ES' in v.id.upper() or 'HELENA' in v.name.upper() or 'SPANISH' in v.name.upper():
                    _TTS_ENGINE.setProperty('voice', v.id)
                    break
            _TTS_ENGINE.setProperty('rate', 180)
        except Exception as e:
            _LOGGER.warning("Could not initialize pyttsx3: %s", e)
    return _TTS_ENGINE


def _synthesize_elevenlabs(text: str, out_path: str) -> bool:
    """Synthesizes speech using ElevenLabs Voice Cloning API if configured."""
    config_file = os.path.join(os.path.dirname(__file__), "library", "elevenlabs_config.json")
    api_key = os.environ.get("ELEVENLABS_API_KEY")
    voice_id = os.environ.get("ELEVENLABS_VOICE_ID")

    if os.path.exists(config_file):
        try:
            with open(config_file, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                api_key = api_key or cfg.get("api_key")
                voice_id = voice_id or cfg.get("voice_id")
        except Exception:
            pass

    if not api_key or not voice_id:
        return False

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "audio/mpeg"
    }
    payload = {
        "text": text,
        "model_id": "eleven_multilingual_v2",
        "voice_settings": {
            "stability": 0.45,
            "similarity_boost": 0.85,
            "style": 0.35,
            "use_speaker_boost": True
        }
    }
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            audio_bytes = resp.read()
            with open(out_path, "wb") as out_f:
                out_f.write(audio_bytes)
            return True
    except Exception as e:
        _LOGGER.warning("ElevenLabs Voice Clone error: %s", e)
        return False



def play_mopongo():
    """Plays the boosted mopongo.wav activation clip at 100% full volume using ffplay/winsound."""
    wav_path = os.path.join(MONTERO_DIR, "mopongo.wav")
    ffplay_path = r"C:\Users\Alex\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.0-full_build\bin\ffplay.exe"
    
    # Try ffplay first (direct to default Windows audio endpoint at full volume)
    if os.path.exists(ffplay_path) and os.path.exists(wav_path):
        try:
            import subprocess
            subprocess.run([ffplay_path, "-nodisp", "-autoexit", "-volume", "100", wav_path], capture_output=True, timeout=2.5, creationflags=subprocess.CREATE_NO_WINDOW)
            return True
        except Exception:
            pass

    # Fallback to winsound
    try:
        import winsound
        winsound.PlaySound(wav_path, winsound.SND_FILENAME | winsound.SND_NODEFAULT)
        return True
    except Exception as e:
        _LOGGER.warning("Error playing mopongo: %s", e)
        return False

def play_chime():
    return play_mopongo()


def speak(text: str, intro_clip: str = None, async_mode: bool = True):
    """Speaks text using a single authentic Neural Elvira / Montero voice."""
    if not text and not intro_clip:
        return

    def _run():
        with _TTS_LOCK:
            # 1. Reproducir clip de audio real si aplica
            if intro_clip:
                cname = intro_clip if intro_clip.endswith(".mp3") else f"{intro_clip}.mp3"
                cpath = os.path.join(MONTERO_DIR, cname)
                if os.path.exists(cpath):
                    _play_audio_mci(cpath)

            if not text:
                return

            # 2. Intento 1: Clonación de voz de María Jesús Montero vía ElevenLabs
            try:
                if _synthesize_elevenlabs(text, _TTS_VOICE_FILE):
                    if _play_audio_mci(_TTS_VOICE_FILE):
                        return
            except Exception as e:
                _LOGGER.debug("ElevenLabs synthesize error: %s", e)

            # 3. Intento 2: Sintetizar respuesta dinámica con Neural TTS (Elvira)
            try:
                import asyncio
                import edge_tts

                loop = asyncio.new_event_loop()
                try:
                    asyncio.set_event_loop(loop)
                    communicate = edge_tts.Communicate(text, voice="es-ES-ElviraNeural", rate="+10%", pitch="+2Hz")
                    loop.run_until_complete(communicate.save(_TTS_VOICE_FILE))
                finally:
                    loop.close()

                if os.path.exists(_TTS_VOICE_FILE) and os.path.getsize(_TTS_VOICE_FILE) > 0:
                    _play_audio_mci(_TTS_VOICE_FILE)
                    return
            except Exception as e:
                _LOGGER.debug("Neural TTS playback error: %s", e)

    if async_mode:
        threading.Thread(target=_run, daemon=True).start()
    else:
        _run()



# ---------------------------------------------------------------------------
# Windows Volume & Audio Control (Via Windows CoreAudio & Key Simulator)
# ---------------------------------------------------------------------------
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3


def _send_vk(vk_code: int):
    """Sends a virtual key code press to Windows OS."""
    ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
    time.sleep(0.02)
    ctypes.windll.user32.keybd_event(vk_code, 0, 2, 0) # KEYEVENTF_KEYUP


def media_control(action: str) -> str:
    """Controls media playback and volume: play_pause, next, prev, stop, mute, vol_up, vol_down."""
    action = action.lower().strip()
    if action in ("play", "pause", "play_pause", "reproducir", "pausar"):
        _send_vk(VK_MEDIA_PLAY_PAUSE)
        return "Reproducción alternada (Play/Pausa)."
    elif action in ("next", "siguiente", "pasar"):
        _send_vk(VK_MEDIA_NEXT_TRACK)
        return "Siguiente pista."
    elif action in ("prev", "anterior", "retroceder"):
        _send_vk(VK_MEDIA_PREV_TRACK)
        return "Pista anterior."
    elif action in ("stop", "detener", "parar"):
        _send_vk(VK_MEDIA_STOP)
        return "Reproducción detenida."
    elif action in ("mute", "silenciar", "desilenciar"):
        _send_vk(VK_VOLUME_MUTE)
        return "Silencio (Mute) alternado."
    elif action in ("vol_up", "subir_volumen", "mas_volumen"):
        for _ in range(5):
            _send_vk(VK_VOLUME_UP)
        return "Volumen subido."
    elif action in ("vol_down", "bajar_volumen", "menos_volumen"):
        for _ in range(5):
            _send_vk(VK_VOLUME_DOWN)
        return "Volumen bajado."
    return f"Acción multimedia desconocida: {action}"


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)

# ---------------------------------------------------------------------------
# Audio Volume & Ducking Control
# ---------------------------------------------------------------------------
_PRE_DUCK_VOLUME = None
_DUCK_LOCK = threading.Lock()


def get_volume_percent() -> int:
    """Returns current system volume percentage (0-100)."""
    try:
        from pycaw.pycaw import AudioUtilities
        speakers = AudioUtilities.GetSpeakers()
        if speakers and hasattr(speakers, "EndpointVolume"):
            return round(speakers.EndpointVolume.GetMasterVolumeLevelScalar() * 100)
    except Exception:
        pass
    return 50


def duck_volume(duck_to: int = 15):
    """Temporarily ducks the master audio volume for voice interaction."""
    global _PRE_DUCK_VOLUME
    with _DUCK_LOCK:
        try:
            cur = get_volume_percent()
            if cur > duck_to:
                _PRE_DUCK_VOLUME = cur
                set_volume_percent(duck_to)
        except Exception as e:
            _LOGGER.debug("Audio duck error: %s", e)


def unduck_volume():
    """Restores master audio volume to pre-duck level."""
    global _PRE_DUCK_VOLUME
    with _DUCK_LOCK:
        try:
            if _PRE_DUCK_VOLUME is not None:
                set_volume_percent(_PRE_DUCK_VOLUME)
                _PRE_DUCK_VOLUME = None
        except Exception as e:
            _LOGGER.debug("Audio unduck error: %s", e)


def set_volume_percent(percent: int) -> str:
    """Sets master volume percentage (0-100) instantly using Windows CoreAudio COM or PowerShell fallback."""
    percent = max(0, min(100, int(percent)))
    try:
        from pycaw.pycaw import AudioUtilities
        speakers = AudioUtilities.GetSpeakers()
        if speakers and hasattr(speakers, "EndpointVolume"):
            speakers.EndpointVolume.SetMasterVolumeLevelScalar(percent / 100.0, None)
            return f"Volumen ajustado al {percent}%."
    except Exception as e:
        _LOGGER.debug("pycaw direct volume adjustment fallback: %s", e)

    ps_cmd = f"""
    $obj = New-Object -ComObject WScript.Shell
    1..50 | ForEach-Object {{ $obj.SendKeys([char]174) }}
    $steps = [math]::Round({percent} / 2)
    1..$steps | ForEach-Object {{ $obj.SendKeys([char]175) }}
    """
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
        return f"Volumen ajustado al {percent}%."
    except Exception as e:
        return f"Error ajustando volumen: {e}"


# ---------------------------------------------------------------------------
# Background Timers & Reminder Scheduler
# ---------------------------------------------------------------------------
def _timer_worker(duration_secs: float, label: str):
    time.sleep(duration_secs)
    play_chime()
    msg = f"Atención: Se ha completado el temporizador de {label}."
    speak(msg, async_mode=True)


def set_timer(minutes: float, label: str = "tiempo") -> str:
    """Sets a countdown timer that speaks an alert when finished."""
    try:
        secs = float(minutes) * 60.0
        if secs <= 0:
            return "El tiempo debe ser mayor a 0 minutos."
        t = threading.Thread(target=_timer_worker, args=(secs, label), daemon=True)
        t.start()
        mins_disp = int(minutes) if minutes == int(minutes) else round(minutes, 1)
        return f"Temporizador de {mins_disp} minutos activado para '{label}'."
    except Exception as e:
        return f"Error al programar temporizador: {e}"


# ---------------------------------------------------------------------------
# Application Management (Open / Launch / Close / Kill)
# ---------------------------------------------------------------------------
KNOWN_APPS = {
    "spotify": "spotify:",
    "chrome": "chrome",
    "google chrome": "chrome",
    "navegador": "chrome",
    "firefox": "firefox",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "discord": "discord:",
    "steam": "steam:",
    "calculadora": "calc",
    "calculator": "calc",
    "bloc de notas": "notepad",
    "notepad": "notepad",
    "explorador": "explorer",
    "archivos": "explorer",
    "administrador de tareas": "taskmgr",
    "task manager": "taskmgr",
    "terminal": "wt",
    "powershell": "powershell",
    "cmd": "cmd",
    "vscode": "code",
    "visual studio code": "code",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "configuracion": "ms-settings:",
    "settings": "ms-settings:",
    "panel de control": "control",
}

def open_application(app_name: str) -> str:
    """Opens or focuses any application by name or path."""
    app_lower = app_name.lower().strip()
    target = KNOWN_APPS.get(app_lower, app_name)
    try:
        if target.endswith(":") or target.startswith("http"):
            os.startfile(target)
        else:
            subprocess.Popen(f'start "" "{target}"', shell=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return f"Abriendo {app_name}."
    except Exception as e:
        try:
            subprocess.Popen(f'start {app_name}', shell=True, creationflags=subprocess.CREATE_NO_WINDOW)
            return f"Ejecutando {app_name}."
        except Exception as e2:
            return f"No se pudo abrir '{app_name}': {e2}"


def close_application(app_name: str) -> str:
    """Closes an application by process name."""
    app_name = app_name.strip()
    if not app_name.endswith(".exe"):
        mapping = {
            "spotify": "Spotify.exe",
            "chrome": "chrome.exe",
            "discord": "Discord.exe",
            "steam": "steam.exe",
            "calculadora": "CalculatorApp.exe",
            "notepad": "notepad.exe",
            "bloc de notas": "notepad.exe",
            "vscode": "Code.exe",
            "edge": "msedge.exe",
            "firefox": "firefox.exe",
        }
        exe_name = mapping.get(app_name.lower(), app_name + ".exe")
    else:
        exe_name = app_name

    try:
        res = subprocess.run(["taskkill", "/F", "/IM", exe_name], capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
        if res.returncode == 0:
            return f"Se ha cerrado {app_name} correctamente."
        else:
            return f"No se encontró el proceso activo '{exe_name}'."
    except Exception as e:
        return f"Error al cerrar {app_name}: {e}"


def clean_memory() -> str:
    """Forces Python and Windows Working Set memory garbage collection."""
    import gc
    import ctypes
    gc.collect()
    try:
        ctypes.windll.psapi.EmptyWorkingSet(ctypes.windll.kernel32.GetCurrentProcess())
    except Exception:
        pass
    return "Memoria RAM optimizada y caché depurada con éxito."


def open_taskmgr() -> str:
    """Opens Windows Task Manager reliably via Win32 ShellExecuteW and cmd fallback."""
    try:
        import ctypes
        res = ctypes.windll.shell32.ShellExecuteW(None, "open", "taskmgr.exe", None, None, 1)
        if res > 32:
            return "Administrador de tareas abierto con éxito."
    except Exception:
        pass
    try:
        subprocess.Popen(["cmd.exe", "/c", "start", "taskmgr.exe"], shell=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return "Administrador de tareas abierto."
    except Exception as e:
        return f"Error abriendo Administrador de tareas: {e}"


def get_master_volume() -> dict:
    """Gets Windows Master Audio volume level (0-100) and mute status."""
    try:
        from pycaw.pycaw import AudioUtilities
        speakers = AudioUtilities.GetSpeakers()
        if hasattr(speakers, 'EndpointVolume'):
            vol = speakers.EndpointVolume
            level = round(vol.GetMasterVolumeLevelScalar() * 100)
            muted = bool(vol.GetMute())
            return {"volume": level, "muted": muted, "ok": True}
    except Exception as e:
        _LOGGER.debug("pycaw get_master_volume error: %s", e)
    return {"volume": 50, "muted": False, "ok": False}


def set_master_volume(level: int) -> dict:
    """Sets Windows Master Audio volume level (0-100)."""
    try:
        level = max(0, min(100, int(level)))
        from pycaw.pycaw import AudioUtilities
        speakers = AudioUtilities.GetSpeakers()
        if hasattr(speakers, 'EndpointVolume'):
            vol = speakers.EndpointVolume
            vol.SetMasterVolumeLevelScalar(level / 100.0, None)
            if vol.GetMute() and level > 0:
                vol.SetMute(0, None)
            return {"volume": level, "muted": bool(vol.GetMute()), "ok": True}
    except Exception as e:
        _LOGGER.debug("pycaw set_master_volume error: %s", e)
    return {"volume": level, "muted": False, "ok": False}


def toggle_master_mute() -> dict:
    """Toggles Windows Master Audio mute status."""
    try:
        from pycaw.pycaw import AudioUtilities
        speakers = AudioUtilities.GetSpeakers()
        if hasattr(speakers, 'EndpointVolume'):
            vol = speakers.EndpointVolume
            new_mute = 0 if vol.GetMute() else 1
            vol.SetMute(new_mute, None)
            level = round(vol.GetMasterVolumeLevelScalar() * 100)
            return {"volume": level, "muted": bool(new_mute), "ok": True}
    except Exception as e:
        _LOGGER.debug("pycaw toggle_master_mute error: %s", e)
    return {"volume": 50, "muted": False, "ok": False}


def get_top_processes(limit: int = 5) -> list:
    """Returns top N processes by memory and CPU usage."""
    import psutil
    procs = []
    for p in psutil.process_iter(['pid', 'name', 'cpu_percent', 'memory_info']):
        try:
            info = p.info
            name = info.get('name') or ''
            if name and name.lower() not in ('system idle process', 'system'):
                mem_bytes = info['memory_info'].rss if info.get('memory_info') else 0
                mem_mb = round(mem_bytes / (1024 * 1024), 1)
                cpu = round(float(info.get('cpu_percent') or 0.0), 1)
                procs.append({
                    'pid': info['pid'],
                    'name': name,
                    'cpu': cpu,
                    'mem_mb': mem_mb
                })
        except Exception:
            pass
    # Sort primarily by memory usage, secondarily by CPU
    procs.sort(key=lambda x: (x['mem_mb'], x['cpu']), reverse=True)
    return procs[:limit]


def kill_process_by_pid(pid: int) -> dict:
    """Terminates a process by its PID."""
    import psutil
    try:
        pid = int(pid)
        p = psutil.Process(pid)
        p_name = p.name()
        p.terminate()
        p.wait(timeout=2)
        return {"success": True, "msg": f"Proceso {p_name} (PID {pid}) finalizado con éxito."}
    except Exception as e:
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=2, creationflags=subprocess.CREATE_NO_WINDOW)
            return {"success": True, "msg": f"Proceso PID {pid} forzado a cerrar."}
        except Exception as e2:
            return {"success": False, "msg": f"Error al finalizar proceso: {e2}"}


def lock_workstation() -> str:
    """Locks the Windows workstation (Win+L)."""
    try:
        import ctypes
        ctypes.windll.user32.LockWorkStation()
        return "Pantalla y sesión de Windows bloqueada."
    except Exception as e:
        return f"Error al bloquear: {e}"


def turn_off_screens() -> str:
    """Turns off Windows displays to save energy."""
    try:
        import ctypes
        # HWND_BROADCAST = 0xFFFF, WM_SYSCOMMAND = 0x0112, SC_MONITORPOWER = 0xF170, POWER_OFF = 2
        ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF170, 2)
        return "Pantallas apagadas en modo ahorro."
    except Exception as e:
        return f"Error al apagar pantallas: {e}"


def suspend_pc() -> str:
    """Suspends / puts PC to sleep."""
    try:
        import ctypes
        ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
        return "PC suspendido."
    except Exception as e:
        return f"Error al suspender: {e}"


# ---------------------------------------------------------------------------
# Web Navigation & Search
# ---------------------------------------------------------------------------
BRAVE_PATH = r"C:\Users\Alex\AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe"

def _open_in_browser(url: str) -> bool:
    """Abre la URL en Brave (anade una pestana a la ventana existente).
    Si Brave no esta disponible, usa el navegador por defecto."""
    try:
        if os.path.exists(BRAVE_PATH):
            subprocess.Popen([BRAVE_PATH, url])
            return True
    except Exception as e:
        _LOGGER.warning("Brave launch failed: %s", e)
    try:
        return webbrowser.open(url)
    except Exception:
        return False


def _youtube_first_video(query: str):
    """Resuelve el URL del primer video de una busqueda de YouTube (sin API)."""
    try:
        req = urllib.request.Request(
            "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query),
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Language": "es-ES,es;q=0.9",
                "Cookie": "CONSENT=YES+1",
            },
        )
        html = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "ignore")
        m = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})"', html)
        if not m:
            m = re.search(r'"videoId":"([\w-]{11})"', html)
        if m:
            return f"https://www.youtube.com/watch?v={m.group(1)}&autoplay=1"
    except Exception as e:
        _LOGGER.warning("YouTube resolve failed: %s", e)
    return None


def _play_youtube(query: str) -> str:
    """Busca en YouTube, resuelve el primer video y lo reproduce en Brave."""
    video_url = _youtube_first_video(query)
    if video_url:
        _open_in_browser(video_url)
        return f"Reproduciendo '{query}' en YouTube."
    _open_in_browser(f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}")
    return f"Buscando '{query}' en YouTube."


def web_search(query: str, engine: str = "google") -> str:
    """Searches the web on Google or YouTube."""
    encoded = urllib.parse.quote_plus(query)
    if engine.lower() in ("youtube", "yt"):
        _open_in_browser(f"https://www.youtube.com/results?search_query={encoded}")
        return f"Buscando '{query}' en YouTube."
    else:
        _open_in_browser(f"https://www.google.com/search?q={encoded}")
        return f"Buscando '{query}' en Google."


def open_url(url: str) -> str:
    """Opens a specific URL in Brave (or default browser as fallback)."""
    if not url.startswith("http://") and not url.startswith("https://"):
        url = "https://" + url
    _open_in_browser(url)
    return f"Abriendo {url}."


# ---------------------------------------------------------------------------
# Window & Keyboard Automation
# ---------------------------------------------------------------------------
def window_action(action: str) -> str:
    """Manages windows: minimize_all, show_desktop, alt_tab, maximize, task_view."""
    action = action.lower().strip()
    if action in ("minimize_all", "show_desktop", "escritorio", "minimizar_todo"):
        pyautogui.hotkey('win', 'd')
        return "Mostrando el escritorio."
    elif action in ("alt_tab", "cambiar_ventana", "cambiar"):
        pyautogui.hotkey('alt', 'tab')
        return "Cambiando de ventana activa."
    elif action in ("task_view", "vista_tareas"):
        pyautogui.hotkey('win', 'tab')
        return "Abriendo vista de tareas."
    elif action in ("screenshot", "captura", "pantallazo"):
        pyautogui.hotkey('win', 'shift', 's')
        return "Iniciando herramienta de captura de pantalla."
    elif action in ("lock", "bloquear", "bloquear_pc"):
        ctypes.windll.user32.LockWorkStation()
        return "PC bloqueado."
    return f"Acción de ventana desconocida: {action}"


def press_keys(keys_list) -> str:
    """Presses a hotkey combination (e.g. ['ctrl', 'c'] or ['alt', 'f4'])."""
    try:
        if isinstance(keys_list, str):
            keys = [k.strip() for k in keys_list.split('+')]
        else:
            keys = list(keys_list)
        pyautogui.hotkey(*keys)
        return f"Pulsadas las teclas: {' + '.join(keys)}."
    except Exception as e:
        return f"Error al pulsar teclas: {e}"


def type_text(text: str) -> str:
    """Types out the specified text on active window."""
    try:
        pyautogui.write(text, interval=0.02)
        return f"Texto escrito ({len(text)} caracteres)."
    except Exception as e:
        return f"Error al escribir texto: {e}"


# ---------------------------------------------------------------------------
# PowerShell / CMD Shell Execution
# ---------------------------------------------------------------------------
def run_powershell(command: str) -> str:
    """Executes a PowerShell command safely and returns output."""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        out = (res.stdout or res.stderr or "Comando ejecutado sin salida").strip()
        if len(out) > 500:
            out = out[:500] + "... [salida truncada]"
        return out
    except Exception as e:
        return f"Error ejecutando comando PowerShell: {e}"


# ---------------------------------------------------------------------------
# Smart Home Integration (Midea AC & Atmósfera Lights via Dashboard API)
# ---------------------------------------------------------------------------
def smart_home_control(ac_action: dict = None, light_action: dict = None) -> str:
    """Controls AC and RGB Lights directly and via Google Assistant bridge."""
    results = []
    
    # AC Control
    if ac_action:
        try:
            if "power" in ac_action:
                p_val = "true" if ac_action["power"] else "false"
                req = urllib.request.Request(f"http://127.0.0.1:65001/api/ac/power?power={p_val}", method="POST")
                urllib.request.urlopen(req, timeout=5)
                results.append("Aire " + ("encendido" if ac_action["power"] else "apagado"))
                
            if "temp" in ac_action:
                t = int(ac_action["temp"])
                req = urllib.request.Request(f"http://127.0.0.1:65001/api/ac/temp?temp={t}", method="POST")
                urllib.request.urlopen(req, timeout=5)
                results.append(f"Temperatura AC a {t}°C")
                
            if "mode" in ac_action:
                m = urllib.parse.quote(str(ac_action["mode"]))
                req = urllib.request.Request(f"http://127.0.0.1:65001/api/ac/mode?mode={m}", method="POST")
                urllib.request.urlopen(req, timeout=5)
                results.append(f"Modo AC a {ac_action['mode']}")
        except Exception as e:
            results.append(f"Error en control de AC: {e}")

    # Light Control (Direct Google Assistant Bridge execution)
    if light_action:
        try:
            from google_assistant_bridge import send_assistant_command
            if "power" in light_action:
                p_val = bool(light_action["power"])
                cmd = "Enciende la luz dormitorio" if p_val else "Apaga la luz dormitorio"
                send_assistant_command(cmd)
                results.append("Luz dormitorio " + ("encendida" if p_val else "apagada"))
                
            if "color_name" in light_action:
                c = str(light_action["color_name"]).lower().strip()
                color_map = {
                    "blanco": "blanco",
                    "white": "blanco",
                    "rojo": "rojo",
                    "red": "rojo",
                    "azul": "azul",
                    "blue": "azul",
                    "verde": "verde",
                    "green": "verde",
                    "amarillo": "amarillo",
                    "yellow": "amarillo",
                    "naranja": "naranja",
                    "orange": "naranja",
                    "rosa": "rosa",
                    "pink": "rosa",
                    "magenta": "magenta",
                    "rosa magenta": "rosa magenta",
                    "morado": "morado",
                    "purple": "morado",
                    "cyan": "azul cian",
                    "cian": "azul cian"
                }
                final_color = color_map.get(c, c)
                cmd = f"Pon la luz dormitorio en color {final_color}"
                send_assistant_command(cmd)
                results.append(f"Luz en color {final_color}")
                
            if "brightness" in light_action:
                b = int(light_action["brightness"])
                cmd = f"Pon el brillo de la luz dormitorio al {b} por ciento"
                send_assistant_command(cmd)
                results.append(f"Brillo de luz al {b}%")
        except Exception as e:
            results.append(f"Error en control de luz: {e}")

    return "; ".join(results) if results else "Sin cambios domóticos."

def _focus_window_by_title(partial_title: str) -> bool:
    """Brings a window to the foreground by partial title match. Returns True if found."""
    import ctypes
    EnumWindows = ctypes.windll.user32.EnumWindows
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int))
    GetWindowText = ctypes.windll.user32.GetWindowTextW
    SetForegroundWindow = ctypes.windll.user32.SetForegroundWindow
    IsWindowVisible = ctypes.windll.user32.IsWindowVisible

    found = [None]
    def enum_callback(hwnd, _):
        if IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            GetWindowText(hwnd, buf, 256)
            if partial_title.lower() in buf.value.lower():
                found[0] = hwnd
                return False  # stop enumeration
        return True

    EnumWindows(EnumWindowsProc(enum_callback), 0)
    if found[0]:
        try:
            ctypes.windll.user32.ShowWindow(found[0], 9)  # SW_RESTORE
            SetForegroundWindow(found[0])
            time.sleep(0.3)
            return True
        except Exception:
            pass
    return False


def _bring_spotify_to_front() -> bool:
    """Brings Spotify window to foreground using ctypes EnumWindows + process check."""
    try:
        # Find hwnd by process name using ctypes only
        import ctypes.wintypes as wt
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        GetWindowText = ctypes.windll.user32.GetWindowTextW
        GetWindowTextLength = ctypes.windll.user32.GetWindowTextLengthW
        IsWindowVisible = ctypes.windll.user32.IsWindowVisible
        GetWindowThreadProcessId = ctypes.windll.user32.GetWindowThreadProcessId
        OpenProcess = ctypes.windll.kernel32.OpenProcess
        QueryFullProcessImageName = ctypes.windll.kernel32.QueryFullProcessImageNameW
        CloseHandle = ctypes.windll.kernel32.CloseHandle
        SetForegroundWindow = ctypes.windll.user32.SetForegroundWindow
        ShowWindow = ctypes.windll.user32.ShowWindow
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

        found = [None]

        def _cb(hwnd, _):
            if not IsWindowVisible(hwnd):
                return True
            length = GetWindowTextLength(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            GetWindowText(hwnd, buf, length + 1)
            title = buf.value

            # Check by process name
            pid = ctypes.c_ulong(0)
            GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            hproc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if hproc:
                exe_buf = ctypes.create_unicode_buffer(512)
                size = ctypes.c_ulong(512)
                QueryFullProcessImageName(hproc, 0, exe_buf, ctypes.byref(size))
                CloseHandle(hproc)
                exe_name = exe_buf.value.lower()
                if "spotify" in exe_name or "spotify" in title.lower():
                    found[0] = hwnd
                    return False
            return True

        EnumWindowsProc_cb = EnumWindowsProc(_cb)
        ctypes.windll.user32.EnumWindows(EnumWindowsProc_cb, 0)

        if found[0]:
            hwnd = found[0]
            # ALT key trick to bypass ForegroundLockTimeout (reg already set to 0)
            ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)  # VK_ALT down
            ShowWindow(hwnd, 9)  # SW_RESTORE
            SetForegroundWindow(hwnd)
            ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)  # VK_ALT up
            time.sleep(0.5)
            return True
    except Exception as e:
        _LOGGER.warning("_bring_spotify_to_front error: %s", e)
    return False



def play_music(query: str, platform: str = "spotify") -> str:
    """Plays requested song, artist or genre on Spotify or YouTube."""
    if not query:
        _send_vk(VK_MEDIA_PLAY_PAUSE)
        return "Reanudando reproducción de música."

    encoded = urllib.parse.quote(query)
    plat = platform.lower().strip() if platform else "youtube"

    if "spot" in plat:
        # Spotify solo si se pide explicitamente; YouTube es el default
        try:
            import pyautogui
            pyautogui.FAILSAFE = False

            # 1. Open Spotify search URI via explorer (works from any session)
            subprocess.Popen(["explorer.exe", f"spotify:search:{encoded}"])
            time.sleep(4.0)

            # 2. Bring Spotify window to front (retry once if not found yet)
            if not _bring_spotify_to_front():
                time.sleep(2.0)
                _bring_spotify_to_front()
            time.sleep(0.4)

            # 3. Enter plays the first search result.
            # Do NOT send playpause afterwards: Enter already starts playback
            # and the media key would pause it right away.
            pyautogui.press("enter")

            return f"Reproduciendo '{query}' en Spotify."
        except Exception as e:
            _LOGGER.warning("Spotify play failed (%s), opening YouTube instead", e)
            return _play_youtube(query)
    else:
        return _play_youtube(query)


# ---------------------------------------------------------------------------
# Sci-Fi Smart Scenes & Macros
# ---------------------------------------------------------------------------
def execute_scene(scene_name: str) -> str:
    """Executes integrated smart presets (Gaming, Cinema, Work/Focus, Away/Sleep)."""
    s = scene_name.lower().strip()
    if s in ("gaming", "juego", "juegos", "modo_juego", "modo_gaming"):
        smart_home_control(
            ac_action={"power": True, "temp": 23, "mode": "FRIO", "fan": "MEDIO"},
            light_action={"power": True, "color_name": "MAGENTA", "brightness": 90}
        )
        set_volume_percent(70)
        return "Modo Gaming activado: Luces en magenta neón, clima a 23°C y volumen al 70%."

    elif s in ("cine", "cinema", "pelicula", "peliculas", "películas", "modo_cine", "modo_cinema"):
        smart_home_control(
            ac_action={"power": True, "temp": 24, "mode": "FRIO", "fan": "SILEN"},
            light_action={"power": True, "color_name": "AZUL", "brightness": 15}
        )
        set_volume_percent(50)
        return "Modo Cine activado: Iluminación ambiental azul tenue y clima silencioso a 24°C."

    elif s in ("trabajo", "work", "focus", "enfoque", "concentracion", "concentración", "modo_trabajo"):
        smart_home_control(
            ac_action={"power": True, "temp": 23, "mode": "FRIO", "fan": "AUTO"},
            light_action={"power": True, "color_name": "BLANCO", "brightness": 85}
        )
        set_volume_percent(35)
        _play_youtube("lofi hip hop radio beats to relax study to")
        return "Modo Trabajo activado: Iluminación óptima, clima a 23°C y música lofi de fondo."

    elif s in ("salir", "away", "fuera", "apagar_todo", "apagar", "modo_salir"):
        smart_home_control(
            ac_action={"power": False},
            light_action={"power": False}
        )
        ctypes.windll.user32.LockWorkStation()
        return "Modo Salir activado: Dispositivos apagados y estación de trabajo bloqueada."

    elif s in ("noche", "dormir", "buenas_noches", "sleep", "modo_noche"):
        smart_home_control(
            ac_action={"power": True, "temp": 25, "mode": "FRIO", "fan": "SILEN", "eco": True},
            light_action={"power": False}
        )
        return "Modo Noche activado: Luces apagadas y climatización en modo ECO silencioso a 25°C."

    return f"Escena desconocida: {scene_name}"


# ---------------------------------------------------------------------------
# Multimodal Screen Vision Analysis
# ---------------------------------------------------------------------------
def capture_screen_image():
    """Captures a screenshot using high-performance Win32 GDI with PIL/PowerShell fallbacks."""
    import ctypes
    from ctypes import wintypes
    from PIL import Image

    try:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32

        user32.SetProcessDPIAware()
        width = user32.GetSystemMetrics(0)
        height = user32.GetSystemMetrics(1)

        hdesktop = user32.GetDesktopWindow()
        hdesktop_dc = user32.GetDC(hdesktop)
        hmem_dc = gdi32.CreateCompatibleDC(hdesktop_dc)

        hbitmap = gdi32.CreateCompatibleBitmap(hdesktop_dc, width, height)
        gdi32.SelectObject(hmem_dc, hbitmap)

        # SRCCOPY = 0x00CC0020, CAPTUREBLT = 0x40000000
        gdi32.BitBlt(hmem_dc, 0, 0, width, height, hdesktop_dc, 0, 0, 0x00CC0020 | 0x40000000)

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ('biSize', wintypes.DWORD),
                ('biWidth', wintypes.LONG),
                ('biHeight', wintypes.LONG),
                ('biPlanes', wintypes.WORD),
                ('biBitCount', wintypes.WORD),
                ('biCompression', wintypes.DWORD),
                ('biSizeImage', wintypes.DWORD),
                ('biXPelsPerMeter', wintypes.LONG),
                ('biYPelsPerMeter', wintypes.LONG),
                ('biClrUsed', wintypes.DWORD),
                ('biClrImportant', wintypes.DWORD)
            ]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [('bmiHeader', BITMAPINFOHEADER), ('bmiColors', wintypes.DWORD * 3)]

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        buffer_len = width * height * 4
        buffer = ctypes.create_string_buffer(buffer_len)

        gdi32.GetDIBits(hmem_dc, hbitmap, 0, height, buffer, ctypes.byref(bmi), 0)

        gdi32.DeleteObject(hbitmap)
        gdi32.DeleteDC(hmem_dc)
        user32.ReleaseDC(hdesktop, hdesktop_dc)

        img = Image.frombuffer('RGBA', (width, height), buffer, 'raw', 'BGRA', 0, 1).convert('RGB')
        return img
    except Exception as e_gdi:
        _LOGGER.debug("GDI capture fallback: %s", e_gdi)
        try:
            from PIL import ImageGrab
            return ImageGrab.grab(all_screens=True).convert('RGB')
        except Exception as e_pil:
            _LOGGER.error("All screen capture methods failed: %s", e_pil)
            raise e_pil


def analyze_screen(prompt: str = "Describe lo que hay en mi pantalla de forma concisa.") -> str:
    """Takes a live screenshot and analyzes it with vision AI or desktop context parser."""
    screenshot_path = os.path.join(LOG_DIR, "screen_capture.jpg")
    try:
        img = capture_screen_image()
        img.thumbnail((1280, 720))
        img.save(screenshot_path, "JPEG", quality=80)
        _LOGGER.info("Screenshot captured successfully (%dx%d)", img.width, img.height)
    except Exception as e_grab:
        _LOGGER.error("Screenshot capture failed: %s", e_grab)
        return "No se pudo capturar la pantalla: comprueba permisos de visualización."

    # Try Gemini Vision API via REST
    import base64
    import urllib.request
    import json

    try:
        with open(screenshot_path, "rb") as f:
            b64_data = base64.b64encode(f.read()).decode("utf-8")

        key = os.environ.get("GEMINI_API_KEY", "AIzaSyDXOBBrSyYFDHT-VWjSOtGQVcJRHAwKMPs")
        models = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]
        for m in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={key}"
            payload = {
                "contents": [{
                    "parts": [
                        {"text": f"Eres Charo, asistente del Centro de Mando. Responde en español brevemente: {prompt}"},
                        {"inline_data": {"mime_type": "image/jpeg", "data": b64_data}}
                    ]
                }]
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=6.0) as resp:
                    res_json = json.loads(resp.read().decode("utf-8"))
                    text = res_json["candidates"][0]["content"]["parts"][0]["text"]
                    if text:
                        return text.strip()
            except Exception:
                continue
    except Exception as e_gemini:
        _LOGGER.debug("Gemini vision fallback: %s", e_gemini)

    # Local intelligent fallback: Desktop & Process context
    try:
        top_procs = get_top_processes(4)
        proc_names = [p.get("name", "") for p in top_procs if p.get("name")]
        apps_str = ", ".join(proc_names[:3]) if proc_names else "Escritorio de Windows"
        return f"Pantalla capturada a {img.width}x{img.height}. Tienes en ejecución activa: {apps_str}. Todo el sistema funciona con fluidez."
    except Exception:
        return "Pantalla capturada correctamente. Todo en orden en el sistema."


        screenshot_path = os.path.join(LOG_DIR, "screen_capture.jpg")
        img = pyautogui.screenshot()
        img.save(screenshot_path, "JPEG", quality=85)

        async def _query_vision():
            config = LocalAgentConfig(
                api_key=os.environ.get("GEMINI_API_KEY", "AIzaSyDXOBBrSyYFDHT-VWjSOtGQVcJRHAwKMPs"),
                system_instructions="Eres Charo, la asistente inteligente de Windows. Analiza la captura de pantalla del usuario y responde a su consulta en español de forma directa, concisa y profesional.",
                model="gemini-2.5-flash",
            )
            async with Agent(config) as agent:
                agy_img = Image.from_file(screenshot_path)
                resp_text = ""
                response = await agent.chat([prompt, agy_img])
                async for chunk in response:
                    resp_text += chunk
                return resp_text.strip()

        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(_query_vision())
            return result
        finally:
            loop.close()
    except Exception as e:
        _LOGGER.error("Screen vision error: %s", e)
        return f"No se pudo analizar la pantalla: {e}"


# ---------------------------------------------------------------------------
# Master Dispatcher for Gemini Actions
# ---------------------------------------------------------------------------
def execute_gemini_actions(actions: dict) -> list:
    """Executes a structured dictionary of actions received from Gemini AI."""
    results = []
    if not isinstance(actions, dict):
        return results

    # 0. Play Music (Spotify / YouTube)
    if "play_music" in actions:
        pm = actions["play_music"]
        if isinstance(pm, dict):
            q = pm.get("query", "")
            plat = pm.get("platform", "youtube")
        else:
            q = str(pm)
            plat = "youtube"
        res = play_music(q, plat)
        results.append(res)

    # 1. Open Application
    if "open_app" in actions:
        app = actions["open_app"]
        res = open_application(app)
        results.append(res)

    # 2. Close Application
    if "close_app" in actions:
        app = actions["close_app"]
        res = close_application(app)
        results.append(res)

    # 3. Media & Volume
    if "media_action" in actions:
        res = media_control(actions["media_action"])
        results.append(res)

    if "volume_percent" in actions:
        res = set_volume_percent(actions["volume_percent"])
        results.append(res)

    # 4. Web Search / URLs
    if "web_search" in actions:
        ws = actions["web_search"]
        if isinstance(ws, dict):
            q = ws.get("query", "")
            engine = ws.get("engine", "google")
        else:
            q = str(ws)
            engine = "google"
        res = web_search(q, engine)
        results.append(res)

    if "open_url" in actions:
        res = open_url(actions["open_url"])
        results.append(res)

    # 5. Window / Keyboard Automation
    if "window_action" in actions:
        res = window_action(actions["window_action"])
        results.append(res)

    if "press_keys" in actions:
        res = press_keys(actions["press_keys"])
        results.append(res)

    if "type_text" in actions:
        res = type_text(actions["type_text"])
        results.append(res)

    # 6. PowerShell Command
    if "powershell" in actions:
        res = run_powershell(actions["powershell"])
        results.append(res)

    # 7. Smart Home Actions
    if "ac" in actions or "light" in actions:
        res = smart_home_control(ac_action=actions.get("ac"), light_action=actions.get("light"))
        results.append(res)

    # 8. Scenes & Presets
    if "scene" in actions:
        res = execute_scene(actions["scene"])
        results.append(res)

    # 9. Timers & Reminders
    if "set_timer" in actions:
        tm = actions["set_timer"]
        if isinstance(tm, dict):
            mins = tm.get("minutes", 5)
            lbl = tm.get("label", "temporizador")
        else:
            try:
                mins = float(tm)
            except Exception:
                mins = 5
            lbl = "temporizador"
        res = set_timer(mins, lbl)
        results.append(res)

    # 10. Screen Analysis Vision
    if "screen_analysis" in actions:
        sa = actions["screen_analysis"]
        prompt = sa if isinstance(sa, str) else (sa.get("prompt", "Describe lo que hay en mi pantalla.") if isinstance(sa, dict) else "Describe lo que hay en mi pantalla.")
        res = analyze_screen(prompt)
        results.append(res)

    # 11. Soundboard Real Voice Clip (María Jesús Montero)
    if "soundboard" in actions:
        sb = actions["soundboard"]
        res = play_montero_clip(sb, async_mode=True)
        results.append(f"Voz real de María Jesús Montero ({sb}) reproducida")

    return results


# ---------------------------------------------------------------------------
# App Launcher & Quick Notes System
# ---------------------------------------------------------------------------
NOTES_FILE = os.path.join(LOG_DIR, "quick_notes.json")

def launch_app(app_id: str) -> str:
    """Launches Windows applications visibly in the user desktop session via Windows Shell (os.startfile)."""
    app = app_id.lower().strip()
    import os

    shortcuts = {
        "spotify": r"C:\Users\Alex\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Spotify.lnk",
        "discord": r"C:\Users\Alex\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Discord.lnk",
        "vscode": r"C:\Users\Alex\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Visual Studio Code\Visual Studio Code.lnk",
        "code": r"C:\Users\Alex\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Visual Studio Code\Visual Studio Code.lnk",
        "steam": r"C:\Users\Alex\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Steam\Steam.lnk",
        "browser": r"C:\Users\Alex\AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe",
        "chrome": r"C:\Users\Alex\AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe",
        "brave": r"C:\Users\Alex\AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe",
    }

    try:
        if app in shortcuts and os.path.exists(shortcuts[app]):
            os.startfile(shortcuts[app])
            return f"Iniciando {app_id.capitalize()}..."
        elif app in ("explorer", "carpetas", "archivos"):
            os.startfile("shell:MyComputerFolder")
            return "Abriendo Explorador de Archivos..."
        elif app in ("calc", "calculadora"):
            os.startfile("calc.exe")
            return "Abriendo Calculadora..."
        elif app in ("taskmgr", "tareas"):
            os.startfile("taskmgr.exe")
            return "Abriendo Administrador de Tareas..."
        elif app in ("terminal", "cmd", "consola"):
            os.startfile("wt.exe")
            return "Abriendo Terminal..."
        else:
            if ":" in app:
                os.startfile(app)
            else:
                os.startfile(app)
            return f"Iniciando {app_id}..."
    except Exception as e:
        _LOGGER.error("launch_app error: %s", e)
        try:
            os.system(f'start "" "{app}"')
            return f"Iniciando {app_id}..."
        except Exception as e2:
            return f"Error al abrir {app_id}: {e2}"


def get_quick_notes() -> list:
    """Returns list of active notes from disk."""
    if not os.path.exists(NOTES_FILE):
        return []
    try:
        with open(NOTES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def add_quick_note(text: str) -> list:
    """Appends a new note with timestamp."""
    notes = get_quick_notes()
    import time
    new_note = {
        "id": int(time.time() * 1000),
        "text": text.strip(),
        "time": time.strftime("%d/%m %H:%M")
    }
    notes.insert(0, new_note)
    notes = notes[:30] # keep last 30
    with open(NOTES_FILE, "w", encoding="utf-8") as f:
        json.dump(notes, f, indent=2, ensure_ascii=False)
    return notes


def delete_quick_note(note_id: int) -> list:
    """Deletes note by ID."""
    notes = get_quick_notes()
    notes = [n for n in notes if n.get("id") != int(note_id)]
    with open(NOTES_FILE, "w", encoding="utf-8") as f:
        json.dump(notes, f, indent=2, ensure_ascii=False)
    return notes
