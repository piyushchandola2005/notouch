"""macOS helpers: idle time, mouse, keyboard, finding and capturing windows.

Same names as _win.py. Uses Quartz (CoreGraphics) for input, idle time and window
images, and the Accessibility API to raise windows and type.

macOS asks the user once for two permissions (System Settings > Privacy & Security):
  - Accessibility: move the pointer, type, read and press things in other apps
  - Screen Recording: see other apps' window titles and capture them
"""

import fcntl
import glob
import os
import random
import subprocess
import tempfile
import time
from pathlib import Path

import Quartz
from AppKit import NSRunningApplication, NSWorkspace
from ApplicationServices import (AXIsProcessTrusted, AXIsProcessTrustedWithOptions,
                                 AXUIElementCopyAttributeValue, AXUIElementCreateApplication,
                                 AXUIElementPerformAction, AXUIElementSetAttributeValue)
from PIL import Image, ImageGrab

CREATE_NO_WINDOW = 0  # Windows-only subprocess flag; 0 means "none" everywhere
_ANY_INPUT = getattr(Quartz, "kCGAnyInputEventType", 0xFFFFFFFF)
_ME = os.getpid()
_SKIP_OWNERS = {"Window Server", "Dock", "Control Center", "Notification Center", "SystemUIServer",
                "Spotlight", "WindowManager", "Wallpaper", "TextInputMenuAgent", "Screenshot"}


class WindowMissing(Exception):
    pass


# ---------------------------------------------------------------- idle + mouse

def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input anywhere on the system."""
    try:
        return float(Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateCombinedSessionState, _ANY_INPUT))
    except Exception:  # noqa: BLE001
        return 0.0


def _displays() -> list:
    err, ids, n = Quartz.CGGetActiveDisplayList(16, None, None)
    if err or not n:
        ids = [Quartz.CGMainDisplayID()]
    return [Quartz.CGDisplayBounds(d) for d in list(ids)[: n or 1]]


def move_cursor_randomly() -> tuple[int, int]:
    """Move the pointer to a random point on a random display, as a real mouse event
    (so the system, and time trackers, count it as activity)."""
    r = random.choice(_displays())
    x = int(r.origin.x + random.randint(0, max(int(r.size.width) - 1, 0)))
    y = int(r.origin.y + random.randint(0, max(int(r.size.height) - 1, 0)))
    ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
    return x, y


# ---------------------------------------------------------------- windows

class Win:
    """A window of another app. Truthy, compared by window number."""

    __slots__ = ("wid", "pid", "owner", "name", "onscreen", "bounds")

    def __init__(self, info: dict):
        self.wid = int(info.get(Quartz.kCGWindowNumber, 0))
        self.pid = int(info.get(Quartz.kCGWindowOwnerPID, 0))
        self.owner = str(info.get(Quartz.kCGWindowOwnerName) or "")
        self.name = str(info.get(Quartz.kCGWindowName) or "")
        self.onscreen = bool(info.get(Quartz.kCGWindowIsOnscreen, False))
        b = info.get(Quartz.kCGWindowBounds) or {}
        self.bounds = (int(b.get("X", 0)), int(b.get("Y", 0)), int(b.get("Width", 0)), int(b.get("Height", 0)))

    @property
    def title(self) -> str:
        """"Window title - App", so both the title and the app name can be searched."""
        if self.name and self.name != self.owner:
            return f"{self.name} - {self.owner}"
        return self.owner

    def __eq__(self, other):
        return isinstance(other, Win) and other.wid == self.wid

    def __hash__(self):
        return self.wid

    def __repr__(self):
        return f"<Win {self.wid} {self.title!r}>"


def _windows() -> list[Win]:
    """Normal app windows, front to back, including ones on other Spaces and minimized."""
    opts = Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements
    out = []
    for info in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
        w = Win(info)
        if info.get(Quartz.kCGWindowLayer, 0) != 0 or w.pid == _ME or w.owner in _SKIP_OWNERS:
            continue
        if w.bounds[2] < 120 or w.bounds[3] < 80:
            continue
        if not w.name and not w.onscreen:
            continue  # apps keep hidden helper windows; without a title they're noise
        if "notouch" in w.title.lower():
            continue
        out.append(w)
    return out


def find_window(title_part: str):
    """First window whose "title - app" contains title_part (any case). Visible ones first."""
    want = title_part.lower().strip()
    if not want:
        return None
    hits = [w for w in _windows() if want in w.title.lower()]
    hits.sort(key=lambda w: not w.onscreen)
    return hits[0] if hits else None


def list_windows() -> list[str]:
    """Titles of open windows, for choosing what a duty should read."""
    return sorted({w.title for w in _windows() if w.title}, key=str.lower)


def _cgimage_to_pil(cg):
    w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
    if not w or not h:
        return None
    bpr = Quartz.CGImageGetBytesPerRow(cg)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg))
    return Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", bpr, 1).convert("RGB")


def capture_window(win):
    """Image of just this window - works even if other windows are covering it."""
    img = None
    make = getattr(Quartz, "CGWindowListCreateImage", None)
    if make is not None:
        try:
            cg = make(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, win.wid,
                      Quartz.kCGWindowImageBoundsIgnoreFraming | Quartz.kCGWindowImageNominalResolution)
            img = _cgimage_to_pil(cg) if cg is not None else None
        except Exception:  # noqa: BLE001
            img = None
    if img is None:  # newer macOS: fall back to the screencapture tool
        path = Path(tempfile.gettempdir()) / f"notouch-{os.getpid()}-{win.wid}.png"
        try:
            subprocess.run(["screencapture", "-x", "-o", "-l", str(win.wid), str(path)],
                           capture_output=True, timeout=15)
            if path.exists():
                with Image.open(path) as im:
                    img = im.convert("RGB")
        except Exception:  # noqa: BLE001
            img = None
        finally:
            path.unlink(missing_ok=True)
    if img is not None and img.getbbox() is None:
        return None  # all black: nothing captured
    return img


def grab(title_part: str):
    """Image of the window whose title contains title_part, or the whole screen if empty."""
    if not title_part.strip():
        return ImageGrab.grab()
    win = find_window(title_part)
    if not win:
        raise WindowMissing(f'No window with "{title_part}" in its title is open')
    img = capture_window(win)
    if img is None:
        if not permissions()["screen"]:
            raise WindowMissing("NoTouch needs Screen Recording permission (System Settings > "
                                "Privacy & Security > Screen Recording)")
        raise WindowMissing(f'"{title_part}" is minimized or hidden. Restore it; it can stay behind other windows')
    return img


# ---------------------------------------------------------------- focus + typing

_AX_ERR_OK = 0


def _ax(el, attr):
    try:
        err, v = AXUIElementCopyAttributeValue(el, attr, None)
        return v if err == _AX_ERR_OK else None
    except Exception:  # noqa: BLE001
        return None


def ax_window(win):
    """Accessibility element for this window (matched by title), or the app's main window."""
    app = AXUIElementCreateApplication(win.pid)
    wins = _ax(app, "AXWindows") or []
    for w in wins:
        if win.name and (_ax(w, "AXTitle") or "") == win.name:
            return app, w
    return app, (_ax(app, "AXMainWindow") or _ax(app, "AXFocusedWindow") or (wins[0] if wins else None))


def _frontmost_pid() -> int:
    """The app in front right now. Asked through Accessibility, which is always current
    (NSWorkspace's answer only updates while an app's main loop is running)."""
    try:
        from ApplicationServices import AXUIElementCreateSystemWide, AXUIElementGetPid
        app = _ax(AXUIElementCreateSystemWide(), "AXFocusedApplication")
        if app is not None:
            err, pid = AXUIElementGetPid(app, None)
            if err == _AX_ERR_OK and pid:
                return int(pid)
    except Exception:  # noqa: BLE001
        pass
    try:  # the frontmost normal window's owner
        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        for info in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            if info.get(Quartz.kCGWindowLayer, 0) == 0:
                return int(info.get(Quartz.kCGWindowOwnerPID, 0))
    except Exception:  # noqa: BLE001
        pass
    return 0


def _wait_front(pid: int, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if _frontmost_pid() == pid:
            return True
        time.sleep(0.1)
    return _frontmost_pid() == pid


def _activate(win) -> bool:
    """Bring the window's app to the front and raise this window above its siblings."""
    try:
        app, w = ax_window(win)
        if w is not None:
            AXUIElementSetAttributeValue(w, "AXMinimized", False)
            AXUIElementPerformAction(w, "AXRaise")
        AXUIElementSetAttributeValue(app, "AXFrontmost", True)
    except Exception:  # noqa: BLE001
        pass
    ra = NSRunningApplication.runningApplicationWithProcessIdentifier_(win.pid)
    if ra is not None:
        ra.unhide()
        ra.activateWithOptions_(1 << 1)  # NSApplicationActivateIgnoringOtherApps
    if _wait_front(win.pid, 1.5):
        return True
    # Last resort: ask System Events (works even when the calls above are ignored).
    subprocess.run(["osascript", "-e", 'tell application "System Events" to set frontmost of '
                    f"(first process whose unix id is {win.pid}) to true"],
                   capture_output=True, timeout=10)
    return _wait_front(win.pid, 2.0)


def _post_key(code: int, down: bool, text: str | None = None):
    ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
    if text:
        Quartz.CGEventKeyboardSetUnicodeString(ev, len(text.encode("utf-16-le")) // 2, text)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def type_into_window(title_part: str, text: str) -> str | None:
    """Bring the window to the front, type text, press Return. Returns error or None."""
    if not AXIsProcessTrusted():
        return ("NoTouch needs Accessibility permission to type (System Settings > "
                "Privacy & Security > Accessibility)")
    win = find_window(title_part)
    if not win:
        return f'No window with "{title_part}" in its title is open'
    if not _activate(win):
        return "Couldn't bring the window to the front"
    try:  # put the cursor in the message box, so the text can't land anywhere else
        from ._mac_ax import focus_input
        focus_input(win)
    except Exception:  # noqa: BLE001
        pass
    time.sleep(0.35)

    text = " ".join(text.split())  # one line, so Return only fires once at the end
    for i in range(0, len(text), 16):  # macOS takes at most ~20 characters per key event
        chunk = text[i:i + 16]
        _post_key(0, True, chunk)
        _post_key(0, False, chunk)
        time.sleep(0.01)
    time.sleep(0.3)
    _post_key(36, True)   # 36 = Return
    _post_key(36, False)
    return None


def bring_to_front(title_part: str) -> bool:
    if title_part == "NoTouch":  # our own window: macOS shows it when the app is activated
        NSRunningApplication.currentApplication().activateWithOptions_(1 << 1)
        return True
    win = find_window(title_part)
    return bool(win) and _activate(win)


# ---------------------------------------------------------------- permissions

def permissions() -> dict:
    try:
        screen = bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:  # noqa: BLE001
        screen = True
    return {"accessibility": bool(AXIsProcessTrusted()), "screen": screen}


def ask_permissions() -> None:
    """Show macOS' own prompts for whatever is still missing (once each)."""
    p = permissions()
    if not p["accessibility"]:
        AXIsProcessTrustedWithOptions({"AXTrustedCheckOptionPrompt": True})
    if not p["screen"]:
        try:
            Quartz.CGRequestScreenCaptureAccess()
        except Exception:  # noqa: BLE001
            pass


def open_settings_pane(which: str) -> None:
    pane = "Privacy_Accessibility" if which == "accessibility" else "Privacy_ScreenCapture"
    subprocess.Popen(["open", f"x-apple.systempreferences:com.apple.preference.security?{pane}"])


# ---------------------------------------------------------------- app plumbing

_lock_file = None


def single_instance(name: str) -> bool:
    """True if this is the only copy running (a lock file held while the app runs)."""
    global _lock_file
    from .store import APP_DIR
    APP_DIR.mkdir(parents=True, exist_ok=True)
    _lock_file = open(APP_DIR / f".{name}.lock", "w")
    try:
        fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def open_path(target) -> None:
    """Open a file, folder or URL with its default app."""
    subprocess.Popen(["open", str(target)])


def open_console(command: str) -> None:
    """Run a command in Terminal so the user can follow a sign-in or install."""
    cmd = command.replace("\\", "\\\\").replace('"', '\\"')
    subprocess.Popen(["osascript", "-e", f'tell application "Terminal" to do script "{cmd}"',
                      "-e", 'tell application "Terminal" to activate'])


def fix_path() -> None:
    """Apps started from Finder get a bare PATH, so `claude`, `gemini` or `codex`
    installed through Homebrew or npm wouldn't be found. Add the usual places."""
    home = str(Path.home())
    extra = [p for p in (
        "/opt/homebrew/bin", "/usr/local/bin", f"{home}/.local/bin", f"{home}/.claude/local",
        f"{home}/.npm-global/bin", f"{home}/.bun/bin", f"{home}/.volta/bin",
        *sorted(glob.glob(f"{home}/.nvm/versions/node/*/bin"), reverse=True)[:1],
    ) if os.path.isdir(p)]
    try:  # whatever the user's login shell sets up
        shell = os.environ.get("SHELL", "/bin/zsh")
        out = subprocess.run([shell, "-lc", 'printf "%s" "$PATH"'], capture_output=True,
                             text=True, timeout=8).stdout.strip()
        extra += [p for p in out.split(":") if p]
    except Exception:  # noqa: BLE001
        pass
    have = os.environ.get("PATH", "").split(":")
    os.environ["PATH"] = ":".join(dict.fromkeys(extra + have))
