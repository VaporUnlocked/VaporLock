"""User-selected, session-local window identities."""
import ctypes
from ctypes import wintypes
from functools import cache
import os
import re
import sys


def windows_for_capture():
    if sys.platform != "win32":
        return []
    user = ctypes.WinDLL("user32", use_last_error=True)
    dwm = ctypes.WinDLL("dwmapi")
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    dwm.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD)
    rows = []

    @callback_type
    def visit(window, _):
        if not user.IsWindowVisible(window):
            return True
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if not owner.value or owner.value == os.getpid():
            return True
        cloaked = wintypes.DWORD()
        if dwm.DwmGetWindowAttribute(window, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
            return True
        title = ctypes.create_unicode_buffer(256)
        if user.GetWindowTextW(window, title, len(title)) and title.value.strip():
            rows.append((title.value.strip(), int(window), int(owner.value)))
        return len(rows) < 256

    user.EnumWindows(visit, 0)
    return sorted(rows, key=lambda row: (row[0].casefold(), row[2], row[1]))


@cache
def _window_frame_api():
    user = ctypes.WinDLL("user32")
    dwm = ctypes.WinDLL("dwmapi")
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    user.IsIconic.argtypes = (wintypes.HWND,)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    dwm.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD)
    return user, dwm


def window_frame_origin(target):
    """Return the visible captured window's physical screen origin."""
    if (sys.platform != "win32" or not isinstance(target, str)
            or not re.fullmatch(r"[0-9]{1,20}:[0-9]{1,10}", target)):
        return None
    window, pid = map(int, target.split(":"))
    if not (0 < window < (1 << (ctypes.sizeof(wintypes.HWND) * 8)) and 0 < pid < 2**32):
        return None
    user, dwm = _window_frame_api()
    owner = wintypes.DWORD()
    if (not user.GetWindowThreadProcessId(window, ctypes.byref(owner)) or owner.value != pid
            or not user.IsWindowVisible(window) or user.IsIconic(window)):
        return None
    cloaked = wintypes.DWORD()
    if dwm.DwmGetWindowAttribute(window, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
        return None
    rect = wintypes.RECT()
    if (dwm.DwmGetWindowAttribute(window, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0
            and not user.GetWindowRect(window, ctypes.byref(rect))):
        return None
    if rect.right <= rect.left or rect.bottom <= rect.top:
        return None
    return rect.left, rect.top
