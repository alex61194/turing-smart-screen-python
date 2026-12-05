# SPDX-License-Identifier: GPL-3.0-or-later
#
# turing-smart-screen-python - a Python system monitor and library for USB-C displays like Turing Smart Screen or XuanFang
# https://github.com/mathoudebine/turing-smart-screen-python/
#
# This file reads CPU / GPU / RAM data from MSI Afterburner's "MAHM" shared
# memory instead of LibreHardwareMonitor. This means:
#   - No administrator rights required (LHM needs elevation, MAHM doesn't).
#   - MSI Afterburner must be running in the background, with the desired
#     items checked in Settings -> Monitoring (Ctrl+S). Only checked items
#     are written to shared memory - anything unchecked will read as NaN.
#   - Coverage is narrower than LHM: no per-core CPU temps/clocks, no
#     motherboard/VRM sensors, no disk/network stats. Disk and Net below
#     fall back to psutil, same approach as sensors_python.py.
#   - The MAHM layout is not officially documented by MSI; it's reverse
#     engineered by the community and has been stable for years, but if a
#     future Afterburner build changes it, or if your language/version uses
#     different item names than the ones matched below, run
#     debug_dump_sources() once (see bottom of file) to print every
#     szSrcName your Afterburner session actually exposes, then adjust the
#     _NAME_CANDIDATES lists accordingly.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

import ctypes
import ctypes.wintypes
import math
import struct
import threading
import time
from typing import Optional, Tuple

import psutil

import library.sensors.sensors as sensors
from library.log import logger

try:
    from library.rtss_osd import read_fps as _read_rtss_fps
except ImportError:
    def _read_rtss_fps() -> int:
        return 0

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenFileMappingW.restype = ctypes.wintypes.HANDLE
_kernel32.OpenFileMappingW.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
_kernel32.MapViewOfFile.restype = ctypes.c_void_p
_kernel32.MapViewOfFile.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.DWORD, ctypes.wintypes.DWORD,
                                     ctypes.wintypes.DWORD, ctypes.c_size_t]
_kernel32.UnmapViewOfFile.restype = ctypes.wintypes.BOOL
_kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
_kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
_kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]

_MAHM_MAP_NAME = "MAHMSharedMemory"
_FILE_MAP_READ = 0x0004
_MAHM_SIGNATURE = 0x4D41484D  # 'MAHM'
_MAX_PATH = 260

# Cached mapping, same pattern as rtss_osd.py: open once, reuse, reopen only
# on failure (Afterburner restarted, etc).
_mapping_lock = threading.Lock()
_cached_h = None
_cached_p = None

# Per-process cache: _read_sources() is called 10+ times per stats cycle.
# We cache the result for a short TTL so all sensor reads in the same cycle
# use the same snapshot without re-reading shared memory.
_cache_lock = threading.Lock()
_cache_ts = 0.0
_cache_data = ({}, {})
_CACHE_TTL = 0.05  # 50ms — well under one 500ms stats cycle

# Frozen-source watchdog: si Afterburner deja de publicar (mapa zombie tras
# reiniciarlo con lectores abiertos, polling pausado...), todos los valores
# quedan clavados y la pantalla muestra datos viejos sin ningun error.
# Se detecta snapshot bit-identico prolongado y se avisa UNA vez en el log.
_frozen_lock = threading.Lock()
_frozen_last_sig = None
_frozen_same_count = 0
_frozen_warned = False
_FROZEN_READS_THRESHOLD = 600  # ~30s de lecturas frescas identicas


def _check_frozen_sources(sources: dict) -> None:
    global _frozen_last_sig, _frozen_same_count, _frozen_warned
    try:
        sig = tuple(sorted((k, round(float(v["data"]), 1)) for k, v in sources.items()))
    except Exception:
        return
    with _frozen_lock:
        if sig == _frozen_last_sig:
            _frozen_same_count += 1
        else:
            _frozen_last_sig = sig
            _frozen_same_count = 0
            _frozen_warned = False
            return
        if not _frozen_warned and _frozen_same_count >= _FROZEN_READS_THRESHOLD:
            _frozen_warned = True
            logger.warning(
                "MAHM data unchanged for %d consecutive reads: Afterburner may be stuck "
                "(zombie shared memory?). Fix: detener_turing_todo.bat, restart MSI Afterburner, "
                "then iniciar_turing_todo.bat", _frozen_same_count)


def _open_mahm():
    global _cached_h, _cached_p
    with _mapping_lock:
        if _cached_p:
            return _cached_h, _cached_p
        h = _kernel32.OpenFileMappingW(_FILE_MAP_READ, False, _MAHM_MAP_NAME)
        if not h:
            return None, None
        p = _kernel32.MapViewOfFile(h, _FILE_MAP_READ, 0, 0, 0)
        if not p:
            _kernel32.CloseHandle(h)
            return None, None
        _cached_h, _cached_p = h, p
        return h, p


def _invalidate_mapping():
    global _cached_h, _cached_p, _cache_ts, _cache_data
    with _mapping_lock:
        if _cached_p:
            _kernel32.UnmapViewOfFile(_cached_p)
        if _cached_h:
            _kernel32.CloseHandle(_cached_h)
        _cached_h, _cached_p = None, None
    with _cache_lock:
        _cache_ts = 0
        _cache_data = ({}, {})


def _read_cstr(base: int, offset: int) -> str:
    raw = ctypes.string_at(base + offset, _MAX_PATH)
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="ignore")


def _read_sources() -> Tuple[dict, dict]:
    """Reads the whole MAHM shared memory and returns:
       - sources: {szSrcName_lower: {"data": float, "gpu": int}}
       - gpus: {gpu_index: {"device": str, "mem_total_mb": int}}
       Results are cached for _CACHE_TTL seconds within the same stats cycle.
       Returns ({}, {}) if Afterburner / shared memory isn't available.
    """
    global _cache_ts, _cache_data
    now = time.monotonic()
    with _cache_lock:
        if now - _cache_ts < _CACHE_TTL and _cache_data[0]:
            return _cache_data

    h, p = _open_mahm()
    if not p:
        return {}, {}
    try:
        header = ctypes.string_at(p, 32)
        signature, version, header_size, num_entries, entry_size, _time, num_gpu, gpu_entry_size = \
            struct.unpack_from("<8I", header, 0)
        if signature != _MAHM_SIGNATURE:
            _invalidate_mapping()
            return {}, {}

        sources = {}
        for i in range(num_entries):
            base = p + header_size + i * entry_size
            name = _read_cstr(base, 0)
            data_off = _MAX_PATH * 5
            data, min_limit, max_limit = struct.unpack_from("<3f", ctypes.string_at(base + data_off, 12), 0)
            flags, gpu_idx, src_id = struct.unpack_from("<3I", ctypes.string_at(base + data_off + 12, 12), 0)
            if name:
                sources[name.lower()] = {"data": data, "gpu": gpu_idx, "src_id": src_id}

        gpus = {}
        gpu_array_base = p + header_size + num_entries * entry_size
        for g in range(num_gpu):
            base = gpu_array_base + g * gpu_entry_size
            device = _read_cstr(base, _MAX_PATH * 2)
            (mem_amount,) = struct.unpack_from("<I", ctypes.string_at(base + _MAX_PATH * 5, 4), 0)
            gpus[g] = {"device": device, "mem_total_mb": mem_amount}

        with _cache_lock:
            _cache_ts = now
            _cache_data = (sources, gpus)
        _check_frozen_sources(sources)
        return sources, gpus
    except Exception as e:
        logger.warning("MAHM read error (Afterburner closed/restarted?): %s", e)
        _invalidate_mapping()
        return {}, {}


def _find(sources: dict, candidates) -> float:
    """Returns the first matching source's value, trying each candidate name
    (case-insensitive exact match first, then substring), or NaN if none is found."""
    for cand in candidates:
        cand_l = cand.lower()
        for name, entry in sources.items():
            if cand_l == name:
                return float(entry["data"])
    for cand in candidates:
        cand_l = cand.lower()
        for name, entry in sources.items():
            if cand_l in name:
                return float(entry["data"])
    return math.nan


def _find_gpu(sources: dict, candidates) -> float:
    """Like _find but only matches sources whose gpu field is a real GPU index
    (0, 1, ...), not the sentinel 0xFFFFFFFF used for non-GPU entries."""
    for cand in candidates:
        cand_l = cand.lower()
        for name, entry in sources.items():
            if entry["gpu"] != 0xFFFFFFFF and cand_l == name:
                return float(entry["data"])
    for cand in candidates:
        cand_l = cand.lower()
        for name, entry in sources.items():
            if entry["gpu"] != 0xFFFFFFFF and cand_l in name:
                return float(entry["data"])
    return math.nan


# Candidate names: MSI Afterburner labels vary slightly by version/language,
# hence multiple alternatives per metric. Run debug_dump_sources() to see
# exactly what your install exposes if a value stays stuck at NaN.
_CPU_USAGE = ["CPU usage"]
_CPU_TEMP = ["CPU temperature"]
_CPU_CLOCK = ["CPU clock", "CPU Core Clock"]
_CPU_POWER = ["CPU power"]
_GPU_USAGE = ["GPU usage", "GPU1 usage"]
_GPU_TEMP = ["GPU temperature", "GPU1 temperature"]
_GPU_MEM_PCT = ["fb usage", "Memory usage", "GPU1 memory usage"]
_GPU_CORE_CLOCK = ["Core clock", "GPU1 core clock"]
# OJO orden: primero los especificos de GPU, el generico "Power" al final
# para no capturar "Power consumption %" / CPU antes que la GPU.
_GPU_POWER = ["GPU1 power", "Power consumption", "Power"]
_GPU_FAN = ["Fan speed", "GPU1 fan speed"]
_GPU_MEM_CLOCK = ["Memory clock", "GPU1 memory clock"]
_RAM_USAGE = ["RAM usage", "Physical memory usage"]


# Fallback VRAM totals when MAHM's GPU entry reports mem_total_mb=0.
# Keyed by substring of the device name (lowercase).
_KNOWN_VRAM_MB = {
    "rtx 4070": 12288,
    "rtx 4070 super": 12288,
    "rtx 4070 ti": 12288,
    "rtx 4080": 16384,
    "rtx 4090": 24576,
    "rtx 4060": 8192,
    "rtx 4060 ti": 8192,
    "rtx 3090": 24576,
    "rtx 3080": 10240,
    "rtx 3070": 8192,
    "rtx 3060": 12288,
    "rtx 3060 ti": 8192,
}


class Cpu(sensors.Cpu):
    @staticmethod
    def percentage(interval: float) -> float:
        sources, _ = _read_sources()
        return _find(sources, _CPU_USAGE)

    @staticmethod
    def frequency() -> float:
        sources, _ = _read_sources()
        return _find(sources, _CPU_CLOCK)

    @staticmethod
    def load() -> Tuple[float, float, float]:
        # Not tracked by Afterburner; psutil's 1/5/15min load avg is the
        # same fallback sensors_librehardwaremonitor.py already uses.
        try:
            return psutil.getloadavg()
        except Exception:
            return math.nan, math.nan, math.nan

    @staticmethod
    def temperature() -> float:
        sources, _ = _read_sources()
        return _find(sources, _CPU_TEMP)

    @staticmethod
    def fan_percent(fan_name: str = None) -> float:
        # Afterburner doesn't track case/CPU fan headers, only GPU fan(s).
        return math.nan

    @staticmethod
    def power() -> float:
        sources, _ = _read_sources()
        return _find(sources, _CPU_POWER)


class Gpu(sensors.Gpu):
    @staticmethod
    def stats() -> Tuple[float, float, float, float, float]:
        sources, gpus = _read_sources()
        if not sources:
            return math.nan, math.nan, math.nan, math.nan, math.nan

        load = _find_gpu(sources, _GPU_USAGE)
        mem_percent = _find_gpu(sources, _GPU_MEM_PCT)
        temp = _find_gpu(sources, _GPU_TEMP)

        # MAHM's GPU entry may report mem_total_mb=0 for some driver versions.
        # Fall back to a known lookup table keyed by device name.
        total_mem_mb = math.nan
        if gpus:
            g0 = gpus[min(gpus.keys())]
            total_mem_mb = float(g0["mem_total_mb"])
            if total_mem_mb == 0:
                dev_lower = g0.get("device", "").lower()
                for key, mb in _KNOWN_VRAM_MB.items():
                    if key in dev_lower:
                        total_mem_mb = float(mb)
                        break
        used_mem_mb = (mem_percent / 100.0 * total_mem_mb) if not math.isnan(mem_percent) and not math.isnan(
            total_mem_mb) else math.nan

        return load, mem_percent, used_mem_mb, total_mem_mb, temp

    @staticmethod
    def fps() -> int:
        # FPS still comes from RTSS's own shared memory - MAHM doesn't have it.
        try:
            return int(_read_rtss_fps())
        except Exception:
            return 0

    @staticmethod
    def fan_percent() -> float:
        sources, _ = _read_sources()
        return _find_gpu(sources, _GPU_FAN)

    @staticmethod
    def frequency() -> float:
        sources, _ = _read_sources()
        return _find_gpu(sources, _GPU_CORE_CLOCK)

    @staticmethod
    def power() -> float:
        sources, _ = _read_sources()
        val = _find_gpu(sources, _GPU_POWER)
        if not math.isnan(val) and (val < 0 or val > 1000):
            return math.nan
        return val

    @staticmethod
    def memory_clock() -> float:
        sources, _ = _read_sources()
        return _find_gpu(sources, _GPU_MEM_CLOCK)

    @staticmethod
    def is_available() -> bool:
        sources, gpus = _read_sources()
        return bool(sources) and bool(gpus)


class Memory(sensors.Memory):
    @staticmethod
    def swap_percent() -> float:
        # Not tracked by Afterburner; psutil fallback.
        try:
            return psutil.swap_memory().percent
        except Exception:
            return math.nan

    @staticmethod
    def virtual_percent() -> float:
        sources, _ = _read_sources()
        mb = _find(sources, _RAM_USAGE)
        if math.isnan(mb):
            # Afterburner no ha publicado el dato (arranque, reinicio de MAHM...):
            # usar psutil en vez de devolver NaN y dejar el bloque de RAM a 0.
            try:
                return float(psutil.virtual_memory().percent)
            except Exception:
                return math.nan
        # Afterburner suele exponer RAM en MB, pero segun version/idioma puede
        # ser % directo. Si el valor 0-100 no puede ser MB reales, es %.
        if 0 < mb <= 100:
            return float(mb)
        total_mb = psutil.virtual_memory().total / (1024 * 1024)
        return mb / total_mb * 100.0 if total_mb > 0 else math.nan

    @staticmethod
    def virtual_used() -> int:  # bytes
        percent = Memory.virtual_percent()
        if math.isnan(percent):
            return 0
        total = psutil.virtual_memory().total
        return int(total * percent / 100.0)

    @staticmethod
    def virtual_free() -> int:  # bytes
        total = psutil.virtual_memory().total
        return total - Memory.virtual_used()


# Disk and Net aren't part of Afterburner's hardware monitor: keep psutil,
# same as sensors_python.py's implementation.
def _disk_usage(path_candidates=("C:\\", "/")):
    for _p in path_candidates:
        try:
            return psutil.disk_usage(_p)
        except Exception:
            continue
    raise OSError("no disk path available")


class Disk(sensors.Disk):
    @staticmethod
    def disk_usage_percent() -> float:
        try:
            return _disk_usage().percent
        except Exception:
            return math.nan

    @staticmethod
    def disk_used() -> int:
        try:
            return _disk_usage().used
        except Exception:
            return 0

    @staticmethod
    def disk_free() -> int:
        try:
            return _disk_usage().free
        except Exception:
            return 0


class Net(sensors.Net):
    _last = {}
    _MAX_IFACES = 32

    @staticmethod
    def stats(if_name, interval) -> Tuple[int, int, int, int]:
        try:
            import time
            counters = psutil.net_io_counters(pernic=True).get(if_name)
            if not counters:
                return 0, 0, 0, 0
            now = time.time()
            prev = Net._last.get(if_name)
            Net._last[if_name] = (now, counters.bytes_sent, counters.bytes_recv)
            # Purga para no crecer sin limite si los nombres de interfaz cambian
            if len(Net._last) > Net._MAX_IFACES:
                try:
                    oldest = next(iter(Net._last))
                    Net._last.pop(oldest, None)
                except Exception:
                    pass
            if not prev:
                return 0, counters.bytes_sent, 0, counters.bytes_recv
            dt = max(now - prev[0], 0.001)
            up_rate = int((counters.bytes_sent - prev[1]) / dt)
            dl_rate = int((counters.bytes_recv - prev[2]) / dt)
            return up_rate, counters.bytes_sent, dl_rate, counters.bytes_recv
        except Exception:
            return 0, 0, 0, 0


def debug_dump_sources() -> None:
    """Run this once from a Python shell (with Afterburner running) to print
    every source name your install actually exposes, e.g.:
        python -c "import library.sensors.sensors_mahm as m; m.debug_dump_sources()"
    Use the printed names to adjust the _NAME_CANDIDATES lists above if a
    stat isn't showing up.
    """
    sources, gpus = _read_sources()
    if not sources:
        print("No data - is MSI Afterburner running with Hardware Monitor items checked?")
        return
    print(f"GPUs found: {gpus}")
    print(f"{len(sources)} sources:")
    for name, entry in sorted(sources.items()):
        print(f"  {name!r:45s} data={entry['data']:.2f} gpu={entry['gpu']} src_id={entry['src_id']}")
