"""Quick check of the macOS layer, run by the Mac build on GitHub's Mac machines.

Things that need Accessibility or Screen Recording permission are reported, not failed:
those permissions can't be granted on a build machine.
"""

import faulthandler
import json
import os
import threading
import sys
import tempfile
import time
from pathlib import Path

faulthandler.dump_traceback_later(300, exit=True)  # if anything hangs, show where and stop
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["HOME"] = tempfile.mkdtemp()  # keep settings out of the real home folder

from notouch_core import apps, osapi, uia  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    if not ok:
        fails.append(name)


def info(name, detail):
    print("INFO " + name + f"  ({detail})")


assert osapi.IS_MAC
perms = osapi.permissions()
info("permissions", perms)
idle = osapi.idle_seconds()
check("idle time", isinstance(idle, float) and idle >= 0, f"{idle:.1f}s")
x, y = osapi.move_cursor_randomly()
check("mouse move", isinstance(x, int) and isinstance(y, int), f"{x},{y}")
time.sleep(0.2)
info("idle after move", f"{osapi.idle_seconds():.2f}s")
img = osapi.grab("")
check("screenshot", img is not None and img.size[0] > 100, str(img.size))

found = apps.installed_apps()
names = [a["name"] for a in found]
check("installed apps", "Safari" in names and "TextEdit" in names, f"{len(found)} apps")
check("find app", (apps.find_app("text edit") or {}).get("name") == "TextEdit")

ok, title = apps.open_app("TextEdit", wait=25)
check("open app", ok, title)
time.sleep(2)
wins = osapi.list_windows()
check("list windows", any("TextEdit" in w for w in wins), "; ".join(wins)[:200])
win = osapi.find_window("TextEdit")
check("find window", bool(win), repr(win))
if win:
    shot = osapi.capture_window(win)
    info("window capture", shot.size if shot else "none (needs Screen Recording)")
    r = uia.read_window(win)
    info("read window", f"{len(r['text'])} chars, buttons {r['buttons'][:8]}, inputs {len(r['inputs'])}")
    err = osapi.type_into_window("TextEdit", "hello from NoTouch")
    info("type", err or "typed")
    if not err:
        time.sleep(1)
        after = uia.read_window(win)["text"]
        check("typed text arrived", "hello from notouch" in after.lower(), after[-120:].replace("\n", " | "))
    elif perms["accessibility"]:
        check("type", False, err)
    ok, what = uia.press(win, "Nonexistent Button Name")
    check("press missing button", not ok, what)
check("alert scan", isinstance(uia.scan_alerts(), list))
check("classify", uia.classify("Alex is calling you") == "call")

from notouch_core.store import APP_DIR, get_secret, set_secret  # noqa: E402
check("settings folder", "Application Support" in str(APP_DIR), str(APP_DIR))
s = {"secrets": {}}
result = []


def keychain():
    try:
        set_secret(s, "smoke", "value-1")
        result.append("round trip ok" if get_secret(s, "smoke") == "value-1" else "not available here")
        set_secret(s, "smoke", "")
    except Exception as e:  # noqa: BLE001
        result.append(f"not available here: {e}")


t = threading.Thread(target=keychain, daemon=True)
t.start()
t.join(15)
info("keychain", result[0] if result else "no answer in 15 s (a build machine can't answer Keychain prompts)")

from notouch_core.engine import Engine  # noqa: E402
e = Engine()
time.sleep(3)
snap = e.snapshot()
json.dumps(snap, default=str)
check("engine snapshot", snap["platform"] == "mac", f"windows seen: {len(snap.get('windows', []) or [])}")
threading.Thread(target=e.shutdown, daemon=True).start()
time.sleep(2)

print("\n" + ("All checks passed" if not fails else f"{len(fails)} failed: {', '.join(fails)}"))
sys.stdout.flush()
os._exit(1 if fails else 0)  # don't wait for the engine's background threads
