"""Low-level Windows helpers: idle time, mouse, keyboard, finding and capturing windows."""

import ctypes
import random
import time
from ctypes import wintypes

from PIL import Image, ImageGrab

# ---------------------------------------------------------------- Win32 bits

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

try:
    ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
CREATE_NO_WINDOW = 0x08000000


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
kernel32.GetTickCount64.restype = ctypes.c_ulonglong


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input anywhere on the system."""
    info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    now = kernel32.GetTickCount64() & 0xFFFFFFFF
    return ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0


def move_cursor_randomly() -> tuple[int, int]:
    """Move the cursor to a random point on the desktop via SendInput."""
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    x = random.randint(vx, vx + vw - 1)
    y = random.randint(vy, vy + vh - 1)
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(
        dx=(x - vx) * 65535 // max(vw - 1, 1),
        dy=(y - vy) * 65535 // max(vh - 1, 1),
        mouseData=0,
        dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
        time=0,
        dwExtraInfo=0,
    )
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    return x, y


# ------------------------------------------------- typing into Hermes window

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_RETURN, VK_MENU, VK_F24 = 0x0D, 0x12, 0x87
SW_RESTORE = 9
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _window_title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def find_window(title_part: str):
    """First visible top-level window whose title contains title_part (any case)."""
    want = title_part.lower()
    found = []

    @WNDENUMPROC
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            t = _window_title(hwnd)
            if want in t.lower() and "notouch" not in t.lower():
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(cb, 0)
    return found[0] if found else None


gdi32 = ctypes.WinDLL("gdi32")
_H = wintypes.HANDLE
for fn, res, args in [
    (user32.GetWindowDC, _H, [wintypes.HWND]),
    (user32.ReleaseDC, ctypes.c_int, [wintypes.HWND, _H]),
    (user32.PrintWindow, wintypes.BOOL, [wintypes.HWND, _H, wintypes.UINT]),
    (gdi32.CreateCompatibleDC, _H, [_H]),
    (gdi32.CreateCompatibleBitmap, _H, [_H, ctypes.c_int, ctypes.c_int]),
    (gdi32.SelectObject, _H, [_H, _H]),
    (gdi32.DeleteObject, wintypes.BOOL, [_H]),
    (gdi32.DeleteDC, wintypes.BOOL, [_H]),
    (gdi32.GetDIBits, ctypes.c_int, [_H, _H, wintypes.UINT, wintypes.UINT,
                                     ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]),
]:
    fn.restype, fn.argtypes = res, args


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


def capture_window(hwnd):
    """Image of just this window - works even if other windows are covering it."""
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None

    img = None
    hdc = user32.GetWindowDC(hwnd)
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(mdc, bmp)
    try:
        if user32.PrintWindow(hwnd, mdc, 2):  # 2 = PW_RENDERFULLCONTENT (GPU apps)
            bih = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w,
                                   biHeight=-h, biPlanes=1, biBitCount=32, biCompression=0)
            buf = ctypes.create_string_buffer(w * h * 4)
            if gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bih), 0):
                img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    finally:
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(hwnd, hdc)

    if img is None or img.getbbox() is None:  # failed or all black: grab that screen area
        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        full = ImageGrab.grab(all_screens=True)
        img = full.crop((rect.left - vx, rect.top - vy, rect.right - vx, rect.bottom - vy))
    return img


def _key(vk=0, scan=0, flags=0) -> INPUT:
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def type_into_window(title_part: str, text: str) -> str | None:
    """Bring the window to the front, type text, press Enter. Returns error or None."""
    hwnd = find_window(title_part)
    if not hwnd:
        return f'No window with "{title_part}" in its title is open'
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    if user32.GetForegroundWindow() != hwnd:
        # Windows only lets the app that got the last input take the foreground. Tapping F24
        # (a key no app uses) gives us that right. Alt works too, but web apps swallow the
        # next keystroke after an Alt tap.
        tap = (INPUT * 2)(_key(VK_F24), _key(VK_F24, flags=KEYEVENTF_KEYUP))
        user32.SendInput(2, tap, ctypes.sizeof(INPUT))
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.4)
        if user32.GetForegroundWindow() != hwnd:
            alt = (INPUT * 2)(_key(VK_MENU), _key(VK_MENU, flags=KEYEVENTF_KEYUP))
            user32.SendInput(2, alt, ctypes.sizeof(INPUT))
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.5)
    if user32.GetForegroundWindow() != hwnd:
        return "Couldn't bring the window to the front"
    try:  # put the cursor in the message box, so the text can't land anywhere else
        from .uia import focus_input
        focus_input(hwnd)
    except Exception:  # noqa: BLE001
        pass
    time.sleep(0.35)  # let the app settle its focus before the first key

    text = " ".join(text.split())  # one line, so Enter only fires once at the end
    units = text.encode("utf-16-le")
    keys = []
    for i in range(0, len(units), 2):
        code = int.from_bytes(units[i:i + 2], "little")
        keys += [_key(scan=code, flags=KEYEVENTF_UNICODE),
                 _key(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
    arr = (INPUT * len(keys))(*keys)
    user32.SendInput(len(keys), arr, ctypes.sizeof(INPUT))
    time.sleep(0.3)
    enter = (INPUT * 2)(_key(VK_RETURN), _key(VK_RETURN, flags=KEYEVENTF_KEYUP))
    user32.SendInput(2, enter, ctypes.sizeof(INPUT))
    return None


def list_windows() -> list[str]:
    """Titles of visible top-level windows, for choosing what a duty should read."""
    titles = []

    @WNDENUMPROC
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):  # 4 = GW_OWNER
            t = _window_title(hwnd).strip()
            if t and "notouch" not in t.lower() and t not in ("Program Manager", "Settings"):
                titles.append(t)
        return True

    user32.EnumWindows(cb, 0)
    return sorted(set(titles), key=str.lower)


class WindowMissing(Exception):
    pass


def grab(title_part: str):
    """Image of the window whose title contains title_part, or the whole screen if empty."""
    if not title_part.strip():
        return ImageGrab.grab(all_screens=True)
    hwnd = find_window(title_part)
    if not hwnd:
        raise WindowMissing(f'No window with "{title_part}" in its title is open')
    if user32.IsIconic(hwnd):
        raise WindowMissing(f'"{title_part}" is minimized. Restore it; it can stay behind other windows')
    img = capture_window(hwnd)
    if img is None:
        raise WindowMissing(f'Couldn\'t capture "{title_part}"')
    return img


def bring_to_front(title_part: str) -> bool:
    hwnd = user32.FindWindowW(None, title_part)
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    return True


# ------------------------------------------------------------ app plumbing

CREATE_NEW_CONSOLE = 0x00000010


def single_instance(name: str) -> bool:
    """True if this is the only copy running. The mutex lives as long as the process."""
    kernel32.CreateMutexW(None, False, "Local\\" + name)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def open_path(target) -> None:
    """Open a file, folder or URL with its default app."""
    import os
    os.startfile(str(target))


def open_console(command: str) -> None:
    """Run a command in a visible terminal so the user can follow a sign-in or install."""
    import subprocess
    subprocess.Popen(["cmd", "/k", command], creationflags=CREATE_NEW_CONSOLE)


def fix_path() -> None:
    """Nothing to do on Windows: apps inherit the user's PATH."""


def permissions() -> dict:
    """macOS asks for Accessibility and Screen Recording. Windows needs neither."""
    return {"accessibility": True, "screen": True}


def ask_permissions() -> None:
    pass


def open_settings_pane(which: str) -> None:
    pass
