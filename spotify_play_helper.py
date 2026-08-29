import sys, time, ctypes, subprocess, pyautogui

pyautogui.FAILSAFE = False
query = sys.argv[1] if len(sys.argv) > 1 else ""
encoded_q = query  # already URL encoded passed as arg

# Open Spotify search
subprocess.Popen(["explorer.exe", f"spotify:search:{encoded_q}"])
time.sleep(2.5)

# Enumerate windows for Spotify using ctypes
import ctypes.wintypes as wt

EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
found = [None]

def _cb(hwnd, _):
    if not ctypes.windll.user32.IsWindowVisible(hwnd):
        return True
    length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    if length == 0:
        return True
    buf = ctypes.create_unicode_buffer(length + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
    title = buf.value

    pid = ctypes.c_ulong(0)
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    hproc = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if hproc:
        exe_buf = ctypes.create_unicode_buffer(512)
        size = ctypes.c_ulong(512)
        ctypes.windll.kernel32.QueryFullProcessImageNameW(hproc, 0, exe_buf, ctypes.byref(size))
        ctypes.windll.kernel32.CloseHandle(hproc)
        exe = exe_buf.value.lower()
        if "spotify" in exe or "spotify" in title.lower():
            found[0] = hwnd
            return False
    return True

ctypes.windll.user32.EnumWindows(EnumWindowsProc(_cb), 0)

print(f"Spotify HWND: {found[0]}")

if found[0]:
    hwnd = found[0]
    ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
    ctypes.windll.user32.ShowWindow(hwnd, 9)
    ctypes.windll.user32.SetForegroundWindow(hwnd)
    ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
    time.sleep(0.5)
    # Enter alone starts playback of the first result;
    # sending playpause right after would pause it again.
    pyautogui.press("enter")
    print("Done - playing!")
else:
    print("Spotify window not found - opening YouTube")
    import urllib.parse
    subprocess.Popen(["explorer.exe", f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"])
