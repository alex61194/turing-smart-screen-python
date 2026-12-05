import ctypes
import ctypes.wintypes
import atexit
import struct
import threading

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenFileMappingW.restype = ctypes.wintypes.HANDLE
_kernel32.OpenFileMappingW.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
_kernel32.MapViewOfFile.restype = ctypes.c_void_p
_kernel32.MapViewOfFile.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.DWORD, ctypes.wintypes.DWORD, ctypes.wintypes.DWORD, ctypes.c_size_t]
_kernel32.UnmapViewOfFile.restype = ctypes.wintypes.BOOL
_kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
_kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
_kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]

from collections import deque
import time

_last_fps = 0
_fps_history = deque(maxlen=60)
_last_active_fps_time = 0.0

# Mapping cacheado: se abre una vez y se reutiliza entre llamadas (read_fps se
# invita cada 500 ms). Se reabre solo si se invalida (RTSS reiniciado, etc.).
_mapping_lock = threading.Lock()
_cached_h = None
_cached_p = None

_RTSS_MAP_NAME = "RTSSSharedMemoryV2"
_FILE_MAP_READ = 0x0004


def _open_rtss():
    """Devuelve (handle, ptr) al mapping RTSS, abriéndolo si era necesario."""
    global _cached_h, _cached_p
    with _mapping_lock:
        if _cached_p:
            return _cached_h, _cached_p
        h = _kernel32.OpenFileMappingW(_FILE_MAP_READ, False, _RTSS_MAP_NAME)
        if not h:
            return None, None
        p = _kernel32.MapViewOfFile(h, _FILE_MAP_READ, 0, 0, 0)
        if not p:
            _kernel32.CloseHandle(h)
            return None, None
        _cached_h, _cached_p = h, p
        return h, p


def _invalidate_mapping():
    """Cierra y descarta el mapping cacheado (tras un error de lectura)."""
    global _cached_h, _cached_p
    with _mapping_lock:
        if _cached_p:
            _kernel32.UnmapViewOfFile(_cached_p)
        if _cached_h:
            _kernel32.CloseHandle(_cached_h)
        _cached_h, _cached_p = None, None


def _close_rtss(h, p):
    # Compat: antes era no-op y el mapping quedaba abierto hasta error.
    # Ahora el mapping es cacheado y se libera en _invalidate_mapping / atexit.
    pass


def _cleanup_mapping_at_exit():
    try:
        _invalidate_mapping()
    except Exception:
        pass


atexit.register(_cleanup_mapping_at_exit)


_last_process_name = ""
_frametime_history = deque(maxlen=40)

# Minimum FPS to qualify as an active interactive game (filters out static windows/idling apps)
MIN_GAME_FPS = 15

# Known games lookup (normalized name -> display title)
_KNOWN_GAMES = {
    "cyberpunk2077": "CYBERPUNK 2077",
    "witcher3": "THE WITCHER 3",
    "bg3": "BALDUR'S GATE 3",
    "bg3_dx11": "BALDUR'S GATE 3",
    "eldenring": "ELDEN RING",
    "starfield": "STARFIELD",
    "cs2": "COUNTER-STRIKE 2",
    "valorant": "VALORANT",
    "rdr2": "RED DEAD REDEMPTION 2",
    "gta5": "GRAND THEFT AUTO V",
    "gtav": "GRAND THEFT AUTO V",
    "forzahorizon5": "FORZA HORIZON 5",
    "forzahorizon4": "FORZA HORIZON 4",
    "doomzero": "DOOM ETERNAL",
    "doom": "DOOM",
    "cod": "CALL OF DUTY",
    "overwatch": "OVERWATCH 2",
    "rocketleague": "ROCKET LEAGUE",
    "helldivers2": "HELLDIVERS 2",
    "blackmythwukong": "BLACK MYTH: WUKONG",
    "genshinimpact": "GENSHIN IMPACT",
    "yuanshen": "GENSHIN IMPACT",
    "honkaistarrail": "HONKAI: STAR RAIL",
    "zenlesszonezero": "ZENLESS ZONE ZERO",
    "wutheringwaves": "WUTHERING WAVES",
    "apex": "APEX LEGENDS",
    "r5apex": "APEX LEGENDS",
    "fortniteclient-win64-shipping": "FORTNITE",
    "league of legends": "LEAGUE OF LEGENDS",
    "leagueclient": "LEAGUE OF LEGENDS",
    "dota2": "DOTA 2",
    "minecraft": "MINECRAFT",
    "javaw": "MINECRAFT",
    "destiny2": "DESTINY 2",
    "monsterhunterwilds": "MONSTER HUNTER WILDS",
    "mhrise": "MONSTER HUNTER RISE",
    "mhw": "MONSTER HUNTER WORLD",
    "palworld-win64-shipping": "PALWORLD",
    "deadbydaylight": "DEAD BY DAYLIGHT",
    "rainbowsix": "RAINBOW SIX SIEGE",
    "rainbowsix_vulkan": "RAINBOW SIX SIEGE",
    "pubg": "PUBG: BATTLEGROUNDS",
    "tslgame": "PUBG: BATTLEGROUNDS",
    "eurotrucks2": "EURO TRUCK SIMULATOR 2",
    "flightsimulator": "MS FLIGHT SIMULATOR",
}

# Processes that RTSS might hook but are definitely NOT games (launchers, utilities, browsers, etc.)
_IGNORED_PROCESS_NAMES = {
    # Network / VPN / System tools
    "cloudflare warp.exe", "warp.exe", "warp-svc.exe", "wireguard.exe", "openvpn.exe", "tailscale.exe",
    # Launchers & Store Clients
    "launcher.exe", "hyp.exe", "hoyoplay.exe", "genshinimpactlauncher.exe",
    "steam.exe", "steamwebhelper.exe", "gameoverlayui.exe",
    "epicgameslauncher.exe", "epicwebhelper.exe",
    "eadesktop.exe", "ealauncher.exe", "eaconnect_microsoft.exe", "origin.exe",
    "battle.net.exe", "agent.exe",
    "riotclientservices.exe", "riotclientux.exe",
    "ubisoftconnect.exe", "upc.exe",
    "rockstargameslauncher.exe", "socialclubhelper.exe",
    "gog galaxy.exe", "galaxyclient.exe",
    "bethesdanetlauncher.exe", "paradoxlauncher.exe", "2klauncher.exe",
    # Browsers
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe",
    "vivaldi.exe", "zen.exe", "tor.exe",
    # Communication / Media
    "discord.exe", "spotify.exe", "telegram.exe", "whatsapp.exe", "slack.exe", "teams.exe",
    "zoom.exe", "obs64.exe", "obs32.exe", "streamlabs obs.exe",
    # Hardware / RGB / Monitoring
    "signalrgb.exe", "signalrgblauncher.exe", "icue.exe", "icue launcher.exe",
    "razer synapse.exe", "razer central.exe", "rzsynapse.exe",
    "armourycreate.exe", "armourycrate.userhub.exe", "l-connect.exe", "nzxt cam.exe",
    "logioptionsplus.exe", "lghub.exe", "msiafterburner.exe", "rtss.exe",
    # Nvidia / AMD Utilities
    "nvidia broadcast.exe", "nvcontainer.exe", "nvidia share.exe", "geforceexperience.exe",
    "nvidia overlay.exe", "amdsoftware.exe", "radeonsoftware.exe",
    # Development / Shell / System
    "antigravity.exe", "code.exe", "cursor.exe", "devenv.exe",
    "explorer.exe", "taskmgr.exe", "dwm.exe", "searchhost.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "applicationframehost.exe", "systemsettings.exe",
    "windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe",
    "python.exe", "pythonw.exe",
    "wallpaper32.exe", "wallpaper64.exe", "translucenttb.exe",
}

# Substring patterns in executable name to ignore
_IGNORED_SUBSTRINGS = (
    "launcher",
    "updater",
    "patcher",
    "installer",
    "setup",
    "crashreport",
    "crashpad",
    "report",
    "helper",
    "service",
    "daemon",
    "tray",
    "overlay",
    "webview",
    "electron",
    "opencode",
    "windhawk",
    "cursor",
    "antigravity",
)


def is_game_process(raw_path: str) -> bool:
    """Check if the given executable path is an actual game (and not a launcher/utility)."""
    if not raw_path:
        return False
    import os
    base = os.path.basename(raw_path).lower()
    name_no_ext, _ = os.path.splitext(base)

    # 1. Whitelist: If it's a recognized game, always accept it
    if name_no_ext in _KNOWN_GAMES:
        return True

    # 2. Blacklist: Direct match against ignored executables
    if base in _IGNORED_PROCESS_NAMES:
        return False

    # 3. User configuration in config.yaml
    try:
        from library import config
        user_ignores = config.CONFIG_DATA.get('config', {}).get('GAME_DETECTION_IGNORE', [])
        for user_pat in user_ignores:
            if user_pat and user_pat.lower() in base:
                return False
    except Exception:
        pass

    # 4. Blacklist: Substring patterns
    for pat in _IGNORED_SUBSTRINGS:
        if pat in base:
            return False

    # 5. Must be a Windows executable
    if not base.endswith(".exe"):
        return False

    return True


def _format_process_title(raw_path: str) -> str:
    if not raw_path:
        return ""
    import os
    base = os.path.basename(raw_path)
    name, _ = os.path.splitext(base)
    lower = name.lower()
    if lower in _KNOWN_GAMES:
        return _KNOWN_GAMES[lower]
    import re
    s = re.sub(r'([a-z])([A-Z])', r'\1 \2', name)
    s = s.replace('_', ' ').replace('-', ' ')
    return s.upper()


def read_fps() -> int:
    global _last_fps, _last_active_fps_time, _last_process_name
    h, p = _open_rtss()
    if not p:
        if time.time() - _last_active_fps_time > 4.0:
            _fps_history.clear()
            _frametime_history.clear()
            _last_process_name = ""
        _last_fps = 0
        return 0
    try:
        entry_size = struct.unpack_from("<I", ctypes.string_at(p + 8, 4))[0]
        arr_offset = struct.unpack_from("<I", ctypes.string_at(p + 12, 4))[0]
        arr_count = struct.unpack_from("<I", ctypes.string_at(p + 16, 4))[0]
        # Validacion: si RTSS se cerro a medias los headers pueden ser basura.
        # OJO: RTSSAPP_ENTRY real mide ~12416 bytes y arr_count llega a 256,
        # no invalidar por tamano legitimo (eso dejaba fps siempre en 0).
        if entry_size == 0 or entry_size > 65536 or arr_count == 0 or arr_count > 512:
            _invalidate_mapping()
            _last_fps = 0
            return 0
        best_fps = 0.0
        best_proc = ""
        for i in range(arr_count):
            eb = p + arr_offset + i * entry_size
            pid = struct.unpack_from("<I", ctypes.string_at(eb, 4))[0]
            if pid == 0:
                continue

            # Check process name before calculating FPS
            try:
                name_raw = ctypes.string_at(eb + 4, 260)
                proc_name = name_raw.split(b'\x00')[0].decode('utf-8', errors='ignore')
            except Exception:
                proc_name = ""

            # Filter out non-games (launchers, utilities, browsers)
            if not is_game_process(proc_name):
                continue

            t0 = struct.unpack_from("<I", ctypes.string_at(eb + 268, 4))[0]
            t1 = struct.unpack_from("<I", ctypes.string_at(eb + 272, 4))[0]
            frames = struct.unpack_from("<I", ctypes.string_at(eb + 276, 4))[0]
            dt = t1 - t0
            if dt > 0 and frames > 0:
                fps = float(int(frames * 1000.0 / dt))
                if fps >= MIN_GAME_FPS and fps > best_fps:
                    best_fps = fps
                    best_proc = proc_name

        if best_fps > 0:
            _last_fps = int(best_fps)
            _fps_history.append(_last_fps)
            ft = round(1000.0 / best_fps, 1)
            _frametime_history.append(ft)
            _last_active_fps_time = time.time()
            if best_proc:
                _last_process_name = _format_process_title(best_proc)
            return _last_fps
    except Exception:
        _invalidate_mapping()
        _last_fps = 0
        return 0

    if time.time() - _last_active_fps_time > 4.0:
        _fps_history.clear()
        _frametime_history.clear()
        _last_process_name = ""
    _last_fps = 0
    return 0


def read_active_process_name() -> str:
    read_fps()
    if _last_fps > 0 and _last_process_name:
        return _last_process_name
    return "DESKTOP - IDLE"


def read_frametime_ms() -> float:
    fps = read_fps()
    if fps > 0:
        return round(1000.0 / fps, 1)
    return 0.0


def read_frametime_history(size: int = 40) -> list:
    read_fps()
    res = list(_frametime_history)
    if not res:
        return [0.0] * size
    if len(res) < size:
        # Pad left with the earliest known value or 0.0
        pad_val = res[0]
        res = [pad_val] * (size - len(res)) + res
    return res[-size:]


def read_1percent_low() -> float:
    fps = read_fps()
    if not _fps_history:
        return float(fps) if fps > 0 else 0.0
    sorted_fps = sorted(_fps_history)
    idx = max(0, int(len(sorted_fps) * 0.05))
    return float(sorted_fps[idx])


def write_osd(text: str) -> bool:
    h, p = _open_rtss()
    if not p:
        return False
    try:
        osd_entry_size = struct.unpack_from("<I", ctypes.string_at(p + 20, 4))[0]
        osd_array_offset = struct.unpack_from("<I", ctypes.string_at(p + 24, 4))[0]
        osd_array_count = struct.unpack_from("<I", ctypes.string_at(p + 28, 4))[0]

        if osd_array_count == 0 or osd_entry_size < 8:
            return False

        entry = p + osd_array_offset
        pid_bytes = struct.pack("<I", 0)
        ctypes.memmove(entry, pid_bytes, 4)

        encoded = text.encode("utf-16-le") + b"\x00\x00"
        max_bytes = osd_entry_size - 4
        if len(encoded) > max_bytes:
            encoded = encoded[:max_bytes]
        ctypes.memmove(entry + 4, encoded, len(encoded))
        return True
    except Exception:
        _invalidate_mapping()
        return False


def clear_osd() -> bool:
    return write_osd("")


def is_running() -> bool:
    h, p = _open_rtss()
    return bool(p)
