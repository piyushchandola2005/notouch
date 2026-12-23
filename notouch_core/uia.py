"""Windows UI Automation: read what apps show as text, without screenshots or the mouse.

UI Automation is the accessibility interface screen readers use. Through it NoTouch can:
  - read a window's text (exact, and much cheaper to compare than an image)
  - press a button such as Hermes' "Copy" without moving the mouse
  - focus a message box before typing
  - see Windows notifications and call pop-ups (incoming calls, meetings, urgent messages)

Every function here is best effort: if an app doesn't expose something, it returns
empty and NoTouch falls back to screenshots.
"""

import ctypes
import re
import threading
import time

import uiautomation as auto

_local = threading.local()
CF_UNICODETEXT = 13
_user32 = ctypes.WinDLL("user32")


def _init_thread():
    """UI Automation is COM: each thread must initialize it once."""
    if not getattr(_local, "init", None):
        _local.init = auto.UIAutomationInitializerInThread(debug=False)


def _walk(control, max_depth=60, timeout=3.0):
    end = time.time() + timeout
    for c, depth in auto.WalkControl(control, maxDepth=max_depth):
        yield c
        if time.time() > end:
            return


def read_window(hwnd, max_chars: int = 6000, timeout: float = 3.0) -> dict:
    """Text, button names and input box of a window. The newest text is usually last,
    so long text keeps the end."""
    _init_thread()
    out = {"text": "", "buttons": [], "inputs": []}
    try:
        root = auto.ControlFromHandle(hwnd)
        lines, last = [], None
        for c in _walk(root, timeout=timeout):
            name = (c.Name or "").strip()
            kind = c.ControlTypeName
            if kind == "ButtonControl":
                if name:
                    out["buttons"].append(name)
            elif kind == "EditControl":
                out["inputs"].append(name)
            elif name and kind in ("TextControl", "ListItemControl", "DocumentControl",
                                   "HyperlinkControl", "DataItemControl"):
                if name != last:  # apps often repeat a label in nested elements
                    lines.append(name)
                    last = name
        text = "\n".join(lines)
        out["text"] = text[-max_chars:]
    except Exception:  # noqa: BLE001 - the app may not expose anything
        pass
    return out


# ------------------------------------------------------------------ clipboard

def _clipboard_is_text_only() -> bool:
    """True if the clipboard is empty or holds only text, so it can be put back exactly."""
    if not _user32.OpenClipboard(None):
        return False
    try:
        fmt, formats = 0, []
        while True:
            fmt = _user32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            formats.append(fmt)
        # 1 text, 7 OEM text, 13 unicode text, 16 locale: all produced from plain text
        return all(f in (1, 7, 13, 16) for f in formats)
    finally:
        _user32.CloseClipboard()


def copy_last(hwnd, button_name: str = "Copy", timeout: float = 3.0) -> str:
    """Press the last button with this name (Hermes puts "Copy" under each reply) and
    return what it copied. Your clipboard is restored afterwards. Returns "" if the
    clipboard holds something other than text (an image, files), so it's never lost."""
    _init_thread()
    try:
        buttons = [c for c in _walk(auto.ControlFromHandle(hwnd), timeout=timeout)
                   if c.ControlTypeName == "ButtonControl" and (c.Name or "").strip() == button_name]
        if not buttons or not _clipboard_is_text_only():
            return ""
        old = auto.GetClipboardText() or ""
        probe = f"__notouch_{time.time()}__"
        auto.SetClipboardText(probe)
        try:
            buttons[-1].GetInvokePattern().Invoke()
            got = ""
            for _ in range(10):
                time.sleep(0.1)
                got = auto.GetClipboardText() or ""
                if got != probe:
                    break
            return "" if got == probe else got
        finally:
            auto.SetClipboardText(old)
    except Exception:  # noqa: BLE001
        return ""


def focus_input(hwnd, timeout: float = 2.0) -> bool:
    """Put the keyboard focus in the window's message box (the last text input)."""
    _init_thread()
    try:
        edits = [c for c in _walk(auto.ControlFromHandle(hwnd), timeout=timeout)
                 if c.ControlTypeName == "EditControl"]
        if not edits:
            return False
        named = [e for e in edits if re.search(r"message|reply|type|chat|ask", e.Name or "", re.I)]
        (named or edits)[-1].SetFocus()
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ alerts

CALL_WORDS = ("incoming call", "is calling", "calling you", "incoming video call",
              "incoming audio call", "wants to call")
MEETING_WORDS = ("meeting started", "meeting has started", "is starting now", "starts now",
                 "starting in 1 minute", "starts in 1 minute", "starts in 5 minutes",
                 "starting in 5 minutes", "invited you to join", "join now", "reminder")
_TOAST_HEAD = re.compile(r"^New notification from (.+?), (.*?)(?:\.\. \d+ of \d+)?$", re.S)
CALL_APPS = re.compile(r"teams|zoom|meet|webex|skype|slack|whatsapp|discord|phone link", re.I)


def scan_alerts(timeout: float = 2.5) -> list[dict]:
    """Notification pop-ups and call windows on screen right now.
    Returns [{"app", "text", "kind": "call"|"meeting"|"notice"}]."""
    _init_thread()
    found = []
    end = time.time() + timeout
    try:
        for w in auto.GetRootControl().GetChildren():
            if time.time() > end:
                break
            name, cls = (w.Name or ""), (w.ClassName or "")
            # Windows notifications (toasts)
            if name == "New notification" or (cls == "Windows.UI.Core.CoreWindow" and "notification" in name.lower()):
                for c in _walk(w, max_depth=12, timeout=1.0):
                    m = _TOAST_HEAD.match((c.Name or "").strip())
                    if m:
                        app, text = m.group(1).strip(), m.group(2).strip().rstrip(".")
                        found.append({"app": app, "text": text, "kind": classify(text)})
                continue
            # Call pop-ups that are their own small window (Teams, Zoom...): Accept + Decline
            if CALL_APPS.search(name) or "call" in name.lower():
                r = w.BoundingRectangle
                if r.width() > 900 or r.height() > 700 or r.width() <= 0:
                    continue  # a call pop-up is small; skip the app's main window
                names = [(c.Name or "").strip() for c in _walk(w, max_depth=10, timeout=0.8)]
                low = " ".join(names).lower()
                if ("accept" in low or "answer" in low) and ("decline" in low or "reject" in low):
                    caller = next((n for n in names if n and not re.search(
                        r"accept|decline|answer|reject|video|audio|mute|close|minimi|maxim|restore", n, re.I)
                        and n != name), "")
                    found.append({"app": name, "text": f"Incoming call {('from ' + caller) if caller else ''}".strip(),
                                  "kind": "call"})
    except Exception:  # noqa: BLE001
        pass
    return found


def classify(text: str) -> str:
    low = text.lower()
    if any(w in low for w in CALL_WORDS):
        return "call"
    if any(w in low for w in MEETING_WORDS):
        return "meeting"
    return "notice"


RISKY_BUTTONS = re.compile(r"\b(send|delete|remove|discard|pay|buy|purchase|submit|post|publish|"
                           r"merge|deploy|accept|decline|sign out|log ?out|uninstall|reset|erase)\b", re.I)


def press(hwnd, name: str, timeout: float = 3.0) -> tuple[bool, str]:
    """Press a button, menu item, tab or link by its visible name (exact match first,
    then the closest partial match). Returns (ok, what was pressed or why not)."""
    _init_thread()
    want = name.strip().lower()
    if not want:
        return False, "No button name"
    try:
        hits = []
        for c in _walk(auto.ControlFromHandle(hwnd), timeout=timeout):
            if c.ControlTypeName not in ("ButtonControl", "MenuItemControl", "TabItemControl",
                                         "HyperlinkControl", "ListItemControl", "TreeItemControl",
                                         "SplitButtonControl", "CheckBoxControl"):
                continue
            label = (c.Name or "").strip()
            low = label.lower()
            if low == want:
                hits.insert(0, (c, label))
            elif want in low:
                hits.append((c, label))
        if not hits:
            return False, f'No "{name}" button in that window'
        c, label = hits[0]
        for pattern, call in ((auto.PatternId.InvokePattern, lambda: c.GetInvokePattern().Invoke()),
                              (auto.PatternId.SelectionItemPattern, lambda: c.GetSelectionItemPattern().Select()),
                              (auto.PatternId.TogglePattern, lambda: c.GetTogglePattern().Toggle()),
                              (auto.PatternId.ExpandCollapsePattern, lambda: c.GetExpandCollapsePattern().Expand())):
            if c.GetPattern(pattern):
                call()
                return True, label
        c.Click(simulateMove=False)
        return True, label
    except Exception as e:  # noqa: BLE001
        return False, f"Couldn't press it: {e}"
