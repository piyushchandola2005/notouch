"""macOS Accessibility: read what apps show as text, without screenshots or the mouse.

The macOS counterpart of _win_uia.py, with the same functions. Needs the
Accessibility permission. Chrome, Edge and Electron apps (Teams, Slack, most
AI agent apps) only build their accessibility tree when asked, so the first read
of such an app can come back nearly empty; the next one is complete.
"""

import re
import threading
import time

from AppKit import NSPasteboard, NSWorkspace
from ApplicationServices import (AXUIElementCopyAttributeValue, AXUIElementCreateApplication,
                                 AXUIElementPerformAction, AXUIElementSetAttributeValue,
                                 AXValueGetValue, kAXValueCGSizeType)

from ._mac import ax_window
from .uia_common import CALL_APPS, classify

_prepared: set = set()
_lock = threading.Lock()
_CHROMIUM = re.compile(r"chrome|chromium|edge|brave|arc|vivaldi|opera", re.I)
_TEXT_TYPE = "public.utf8-plain-text"
_TEXT_TYPES = {"public.utf8-plain-text", "NSStringPboardType", "public.utf16-external-plain-text",
               "public.utf16-plain-text"}

TEXT_ROLES = {"AXStaticText", "AXHeading", "AXLink", "AXCell", "AXTextArea"}
PRESSABLE = {"AXButton", "AXMenuItem", "AXMenuBarItem", "AXRadioButton", "AXLink", "AXCheckBox",
             "AXPopUpButton", "AXMenuButton", "AXDisclosureTriangle", "AXRow", "AXTab"}
INPUTS = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}


def _ax(el, attr):
    try:
        err, v = AXUIElementCopyAttributeValue(el, attr, None)
        return v if err == 0 else None
    except Exception:  # noqa: BLE001
        return None


def _prepare(pid: int, owner: str):
    """Ask Chromium/Electron apps to expose their content to accessibility."""
    with _lock:
        if pid in _prepared:
            return
        _prepared.add(pid)
    app = AXUIElementCreateApplication(pid)
    try:
        AXUIElementSetAttributeValue(app, "AXManualAccessibility", True)  # Electron
        if _CHROMIUM.search(owner):
            AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", True)  # Chrome, Edge
        time.sleep(0.3)
    except Exception:  # noqa: BLE001
        pass


def _label(el, role) -> str:
    for attr in ("AXTitle", "AXDescription"):
        v = _ax(el, attr)
        if isinstance(v, str) and v.strip():
            return v.strip()
    if role in ("AXStaticText", "AXTextArea", "AXCell", "AXHeading"):
        v = _ax(el, "AXValue")
        if isinstance(v, str):
            return v.strip()
    return ""


def _walk(root, max_depth=60, timeout=3.0, limit=6000):
    """Depth-first, in screen order: yields (element, role, label)."""
    end = time.time() + timeout
    stack, seen = [(root, 0)], 0
    while stack and seen < limit and time.time() < end:
        el, depth = stack.pop()
        seen += 1
        role = _ax(el, "AXRole") or ""
        yield el, role, _label(el, role)
        if depth < max_depth:
            kids = _ax(el, "AXChildren") or []
            stack.extend((k, depth + 1) for k in reversed(list(kids)))


def _root(win):
    _prepare(win.pid, win.owner)
    return ax_window(win)[1]


def read_window(win, max_chars: int = 6000, timeout: float = 3.0) -> dict:
    """Text, button names and input boxes of a window. The newest text is usually last,
    so long text keeps the end."""
    out = {"text": "", "buttons": [], "inputs": []}
    try:
        root = _root(win)
        if root is None:
            return out
        lines, last = [], None
        for el, role, name in _walk(root, timeout=timeout):
            if role in PRESSABLE and role != "AXLink":
                if name:
                    out["buttons"].append(name)
            elif role in INPUTS and role != "AXTextArea":
                out["inputs"].append(name or (_ax(el, "AXPlaceholderValue") or ""))
            elif name and role in TEXT_ROLES:
                if role == "AXTextArea" and _ax(el, "AXFocused"):
                    out["inputs"].append(_ax(el, "AXPlaceholderValue") or "")
                    continue  # the box being typed in, not content
                if name != last:
                    lines.append(name)
                    last = name
        out["text"] = "\n".join(lines)[-max_chars:]
    except Exception:  # noqa: BLE001
        pass
    return out


# ------------------------------------------------------------------ clipboard

def _press_el(el, role) -> None:
    if role == "AXRow":
        AXUIElementSetAttributeValue(el, "AXSelected", True)
    else:
        AXUIElementPerformAction(el, "AXPress")


def copy_last(win, button_name: str = "Copy", timeout: float = 3.0) -> str:
    """Press the last button with this name (agent apps put "Copy" under each reply) and
    return what it copied. The clipboard is restored afterwards; if it holds anything but
    plain text (an image, files, formatted text), nothing is pressed, so it's never lost."""
    try:
        want = button_name.lower()
        buttons = [(el, role) for el, role, name in _walk(_root(win), timeout=timeout)
                   if role in PRESSABLE and name.lower() == want]
        if not buttons:
            return ""
        pb = NSPasteboard.generalPasteboard()
        types = set(pb.types() or [])
        if types - _TEXT_TYPES:
            return ""
        old = pb.stringForType_(_TEXT_TYPE) or ""
        probe = f"__notouch_{time.time()}__"
        pb.clearContents()
        pb.setString_forType_(probe, _TEXT_TYPE)
        try:
            _press_el(*buttons[-1])
            got = ""
            for _ in range(10):
                time.sleep(0.1)
                got = pb.stringForType_(_TEXT_TYPE) or ""
                if got != probe:
                    break
            return "" if got == probe else got
        finally:
            pb.clearContents()
            if old:
                pb.setString_forType_(old, _TEXT_TYPE)
    except Exception:  # noqa: BLE001
        return ""


def focus_input(win, timeout: float = 2.0) -> bool:
    """Put the keyboard focus in the window's message box (the last text input)."""
    try:
        edits = []
        for el, role, name in _walk(_root(win), timeout=timeout):
            if role in INPUTS and _ax(el, "AXEnabled") is not False:
                hint = " ".join(str(_ax(el, a) or "") for a in ("AXPlaceholderValue", "AXDescription", "AXTitle"))
                edits.append((el, hint))
        if not edits:
            return False
        named = [e for e, h in edits if re.search(r"message|reply|type|chat|ask|prompt", h, re.I)]
        el = (named or [e for e, _ in edits])[-1]
        AXUIElementSetAttributeValue(el, "AXFocused", True)
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ alerts

def _size(el) -> tuple[float, float]:
    v = _ax(el, "AXSize")
    try:
        ok, size = AXValueGetValue(v, kAXValueCGSizeType, None)
        return (size.width, size.height) if ok else (0, 0)
    except Exception:  # noqa: BLE001
        return 0, 0


def _running(bundle_or_name) -> list:
    return [a for a in NSWorkspace.sharedWorkspace().runningApplications()
            if bundle_or_name(str(a.bundleIdentifier() or ""), str(a.localizedName() or ""))]


def scan_alerts(timeout: float = 2.5) -> list[dict]:
    """Notification banners and call windows on screen right now.
    Returns [{"app", "text", "kind": "call"|"meeting"|"notice"}]."""
    found = []
    end = time.time() + timeout
    try:
        # Notification banners belong to the Notification Center process.
        for nc in _running(lambda b, n: b == "com.apple.notificationcenterui"):
            app_el = AXUIElementCreateApplication(nc.processIdentifier())
            for w in _ax(app_el, "AXWindows") or []:
                for el, role, name in _walk(w, max_depth=14, timeout=1.0, limit=400):
                    sub = _ax(el, "AXSubrole") or ""
                    if role != "AXGroup" or "Notification" not in sub:
                        continue
                    texts = [t for _, r, t in _walk(el, max_depth=6, timeout=0.5, limit=60)
                             if r == "AXStaticText" and t]
                    desc = (_ax(el, "AXDescription") or "").strip()
                    app = desc.split(",")[0].strip() if desc else (texts[0] if texts else "")
                    body = ", ".join(t for t in texts if t != app) or desc
                    if body:
                        found.append({"app": app, "text": body, "kind": classify(body)})
        # Call pop-ups that are their own small window (Teams, Zoom...): Accept + Decline
        for a in _running(lambda b, n: bool(CALL_APPS.search(n))):
            if time.time() > end:
                break
            app_el = AXUIElementCreateApplication(a.processIdentifier())
            for w in _ax(app_el, "AXWindows") or []:
                wd, ht = _size(w)
                if wd and (wd > 900 or ht > 700):
                    continue  # a call pop-up is small; skip the app's main window
                names = [n for _, r, n in _walk(w, max_depth=10, timeout=0.8, limit=300) if n]
                low = " ".join(names).lower()
                if ("accept" in low or "answer" in low) and ("decline" in low or "reject" in low):
                    caller = next((n for n in names if not re.search(
                        r"accept|decline|answer|reject|video|audio|mute|close|minimi|maxim|restore|zoom",
                        n, re.I)), "")
                    found.append({"app": str(a.localizedName()),
                                  "text": f"Incoming call {('from ' + caller) if caller else ''}".strip(),
                                  "kind": "call"})
    except Exception:  # noqa: BLE001
        pass
    return found


def press(win, name: str, timeout: float = 3.0) -> tuple[bool, str]:
    """Press a button, menu item, tab or link by its visible name (exact match first,
    then the closest partial match). Returns (ok, what was pressed or why not)."""
    want = name.strip().lower()
    if not want:
        return False, "No button name"
    if not win:
        return False, "That window is closed"
    try:
        hits = []
        for el, role, label in _walk(_root(win), timeout=timeout):
            if role not in PRESSABLE or not label:
                continue
            low = label.lower()
            if low == want:
                hits.insert(0, (el, role, label))
            elif want in low:
                hits.append((el, role, label))
        if not hits:
            return False, f'No "{name}" button in that window'
        el, role, label = hits[0]
        _press_el(el, role)
        return True, label
    except Exception as e:  # noqa: BLE001
        return False, f"Couldn't press it: {e}"
