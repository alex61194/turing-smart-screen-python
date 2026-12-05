# SPDX-License-Identifier: GPL-3.0-or-later
"""System appearance for the configuration windows, adapted from upstream.

Optional styling dependencies have native fallbacks, so configuration still
opens with the existing Python installation.
"""
import sys


def system_is_dark():
    try:
        import darkdetect
        return bool(darkdetect.isDark())
    except (ImportError, OSError):
        if sys.platform == 'win32':
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
                    return winreg.QueryValueEx(key, 'AppsUseLightTheme')[0] == 0
            except OSError:
                pass
        return False


def apply_system_theme(window, sv_ttk, dark=None):
    dark = system_is_dark() if dark is None else bool(dark)
    if dark:
        sv_ttk.use_dark_theme()
    else:
        sv_ttk.use_light_theme()
    if sys.platform == 'win32':
        def titlebar():
            try:
                import ctypes
                from ctypes import wintypes
                window.update_idletasks()
                user32 = ctypes.WinDLL('user32', use_last_error=True)
                user32.GetParent.argtypes = [wintypes.HWND]
                user32.GetParent.restype = wintypes.HWND
                hwnd = user32.GetParent(window.winfo_id())
                dwm = ctypes.WinDLL('dwmapi')
                dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
                dwm.DwmSetWindowAttribute.restype = ctypes.c_long
                value = wintypes.BOOL(dark)
                for attribute in (20, 19):
                    if dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                        break
            except (OSError, AttributeError):
                pass
        window.after_idle(titlebar)
    return dark
