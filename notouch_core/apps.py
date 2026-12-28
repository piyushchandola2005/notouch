"""Open and find apps on the computer: Start menu apps on Windows (including Store apps
like Teams), the Applications folders on macOS."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .osapi import bring_to_front, find_window, list_windows

_cache: dict = {"at": 0.0, "apps": []}
_NO_WINDOW = 0x08000000


IS_MAC = sys.platform == "darwin"
_SKIP = re.compile(r"uninstall|readme|help|documentation|release notes|website|license", re.I)


def _mac_apps() -> list[dict]:
    """.app bundles in the Applications folders (one folder level deep, like Microsoft Office)."""
    apps = {}
    for base in ("/Applications", "/Applications/Utilities", "/System/Applications",
                 "/System/Applications/Utilities", str(Path.home() / "Applications")):
        root = Path(base)
        if not root.is_dir():
            continue
        for p in list(root.glob("*.app")) + list(root.glob("*/*.app")):
            apps.setdefault(p.stem, str(p))
    return [{"name": n, "id": i} for n, i in apps.items() if not _SKIP.search(n)]


def installed_apps(max_age: float = 600) -> list[dict]:
    """[{"name", "id"}] from the Start menu (Windows) or Applications (macOS). Cached 10 minutes."""
    if time.time() - _cache["at"] < max_age and _cache["apps"]:
        return _cache["apps"]
    if IS_MAC:
        try:
            _cache.update(at=time.time(), apps=sorted(_mac_apps(), key=lambda a: a["name"].lower()))
        except Exception:  # noqa: BLE001
            pass
        return _cache["apps"]
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=30, creationflags=_NO_WINDOW,
            encoding="utf-8", errors="replace").stdout
        data = json.loads(out or "[]")
        if isinstance(data, dict):
            data = [data]
        apps = [{"name": a["Name"], "id": a["AppID"]} for a in data if a.get("Name") and a.get("AppID")]
        apps = [a for a in apps if not _SKIP.search(a["name"])]
        _cache.update(at=time.time(), apps=sorted(apps, key=lambda a: a["name"].lower()))
    except Exception:  # noqa: BLE001 - not fatal, the agent just can't list apps
        pass
    return _cache["apps"]


def _score(query: str, name: str) -> float:
    q, n = query.lower().strip(), name.lower()
    if q == n:
        return 100
    if n.startswith(q):
        return 80
    if q in n or q.replace(" ", "") in n.replace(" ", ""):  # "text edit" finds TextEdit
        return 60
    qw, nw = set(re.findall(r"\w+", q)), set(re.findall(r"\w+", n))
    return 40 * len(qw & nw) / max(1, len(qw))


def find_app(query: str) -> dict | None:
    best = max(installed_apps(), key=lambda a: _score(query, a["name"]), default=None)
    return best if best and _score(query, best["name"]) >= 30 else None


def open_window_for(query: str) -> str | None:
    """Title of an open window that belongs to this app, if any."""
    q = query.lower().strip()
    words = [w for w in re.findall(r"\w+", q) if len(w) > 2]
    for title in list_windows():
        low = title.lower()
        if q in low or (words and all(w in low for w in words)):
            return title
    return None


def open_app(query: str, wait: float = 20) -> tuple[bool, str]:
    """Focus the app if it's open, otherwise start it. Returns (ok, window title or error)."""
    query = query.strip()
    if not query:
        return False, "No app name"
    title = open_window_for(query)
    if title:
        bring_to_front(title)
        return True, title
    app = find_app(query)
    if not app:
        return False, f'No app called "{query}" in {"Applications" if IS_MAC else "the Start menu"}'
    before = set(list_windows())
    try:
        if IS_MAC:
            subprocess.run(["open", app["id"]], check=True, capture_output=True, timeout=30)
        else:
            os.startfile("shell:AppsFolder\\" + app["id"])
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"Couldn't start {app['name']}: {e}"
    end = time.time() + wait
    while time.time() < end:
        time.sleep(0.8)
        title = open_window_for(app["name"]) or open_window_for(query)
        new = [t for t in list_windows() if t not in before]
        if title or new:
            title = title or new[0]
            time.sleep(1.5)  # let it finish drawing
            if find_window(title):
                bring_to_front(title)
            return True, title
    return True, f"{app['name']} was started but no window showed up yet"
