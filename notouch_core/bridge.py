"""The functions the UI can call. The desktop window calls them through pywebview,
the iPhone app through notouch_core.remote (only the ones in REMOTE_ALLOWED)."""

import json
import os
import threading
import time

from PIL import Image, ImageDraw, ImageFont

from .activity import build_report
from .ai import PROVIDERS, AIError
from .engine import Engine
from .store import LOG_DIR
from .osapi import list_windows, open_path, open_settings_pane


class Api:
    """Everything the window's JavaScript can call (window.pywebview.api.*).
    Attributes start with _ so pywebview doesn't expose them."""

    def __init__(self, engine: Engine):
        self._e = engine
        self._window = None

    # --- helpers
    def _call(self, fn, *args, timeout=15):
        """Run on the engine thread and wait for the result."""
        box, done = {}, threading.Event()

        def run():
            try:
                box["r"] = fn(*args)
            except Exception as e:  # noqa: BLE001
                box["e"] = str(e)
            done.set()

        self._e.do(run)
        done.wait(timeout)
        if "e" in box:
            raise RuntimeError(box["e"])
        return box.get("r")

    # --- state & settings
    def state(self):
        return json.loads(json.dumps(self._e.snapshot(), default=str))

    def set(self, key, value):
        self._call(self._e.set_setting, key, value)

    def windows(self):
        return list_windows()

    # --- agent
    def check(self):
        self._e.do(self._e.start_check, False, True)

    def alert_ack(self, aid=None):
        self._call(self._e.ack_alert, int(aid) if aid else None)

    def alert_test(self):
        self._call(self._e.test_alert)

    def mover(self, on):
        self._call(self._e.set_mover, bool(on), "from the app")

    def send(self, text):
        return self._call(self._e.send_to_agent, text)

    def draft(self, text):
        self._e.do(self._e.draft, text)

    def auto_start(self, goal, minutes=None):
        return self._call(self._e.start_session, goal, None if minutes in (None, "") else int(minutes), "you")

    def session_extend(self, minutes=30):
        return self._call(self._e.extend_session, int(minutes))

    def ask(self, text):
        self._e.ask(text, "pc")

    def cloud_sign_in(self, email, password, name):
        return self._e.cloud.sign_in(email, password, name)  # blocking network call, not on the engine thread

    def cloud_sign_out(self):
        self._e.cloud.sign_out()

    def open_panel(self):
        import webbrowser
        from .cloud import PANEL_URL
        webbrowser.open(PANEL_URL)

    def open_permission(self, which):
        """macOS: open the Privacy & Security pane where NoTouch must be switched on."""
        from .osapi import ask_permissions
        ask_permissions()
        open_settings_pane(which)

    def auto_stop(self):
        self._call(self._e.user_stop_auto)

    def auto_resume(self):
        self._call(self._e.resume_auto)

    # --- inbox, duties, people
    def inbox_act(self, iid, action, text=None):
        return self._call(self._e.inbox_act, int(iid), action, text)

    def duty_save(self, d):
        self._call(self._e.duty_save, d)

    def duty_delete(self, duty_id):
        self._call(self._e.duty_delete, duty_id)

    def duty_toggle(self, duty_id, on):
        self._call(self._e.duty_toggle, duty_id, bool(on))

    def duty_run(self, duty_id):
        self._call(self._e.run_duty, duty_id)

    def person_save(self, p):
        self._call(self._e.person_save, p)

    def person_delete(self, name):
        self._call(self._e.person_delete, name)

    # --- AI providers
    def providers(self):
        out = [None] * len(PROVIDERS)

        def info(i, cls):
            try:
                out[i] = cls(self._e.s).info()
            except Exception as e:  # noqa: BLE001
                p = cls(self._e.s)
                out[i] = {"id": p.id, "name": p.name, "vendor": p.vendor, "kind": p.kind,
                          "beta": p.beta, "blurb": p.blurb, "models": p.models(), "has_key": False,
                          "installed": False, "ready": False, "detail": f"Error: {e}"[:80]}

        threads = [threading.Thread(target=info, args=(i, c)) for i, c in enumerate(PROVIDERS.values())]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        return [o for o in out if o]

    def provider_select(self, pid):
        self._call(self._e.select_provider, pid)

    def provider_signin(self, pid):
        PROVIDERS[pid](self._e.s).sign_in()

    def provider_install(self, pid):
        PROVIDERS[pid](self._e.s).install()

    def provider_getkey(self, pid):
        url = PROVIDERS[pid].key_url
        if url:
            open_path(url)

    def provider_key(self, pid, key):
        self._call(self._e.set_key, pid, key)

    def provider_set_models(self, pid, fast, smart):
        self._call(self._e.set_models, pid, fast or "", smart or "")

    def provider_models(self, pid):
        try:
            return {"models": PROVIDERS[pid](self._e.s).list_models()}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)[:200]}

    def provider_test(self, pid):
        """Ask the AI to read a number from a generated image."""
        img = Image.new("RGB", (760, 160), "white")
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 64)
        except OSError:
            font = ImageFont.load_default()
        d.text((30, 40), "NoTouch 4711", fill="black", font=font)
        t = time.time()
        try:
            text = PROVIDERS[pid](self._e.s).ask(
                'What number is written in the image? Reply with ONLY this JSON: {"number": 0}',
                img, "fast")
            ok = "4711" in text
            return {"ok": ok, "ms": int((time.time() - t) * 1000),
                    "error": "" if ok else f"Unexpected answer: {text[:100]}"}
        except (AIError, Exception) as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)[:200]}

    # --- Telegram
    def telegram_connect(self, token):
        self._e.do(self._e.telegram_connect, token)

    def telegram_disconnect(self):
        self._call(self._e.telegram_disconnect)

    def telegram_test(self):
        self._e.do(self._e.reply, "<b>Test alert</b>\nPhone alerts are working.", None, True)

    def telegram_panel(self):
        self._e.do(self._e.send_panel)

    # --- memory
    def memory_graph(self):
        return self._e.mem.graph()

    def memory_stats(self):
        return self._e.mem.stats()

    def memory_search(self, q):
        return self._e.mem.search(q)

    def memory_forget(self, node_id):
        self._e.mem.forget(int(node_id))

    def memory_clear(self):
        self._e.mem.clear()

    # --- activity
    def activity(self):
        day = time.strftime("%Y-%m-%d")
        try:
            log = (LOG_DIR / f"{day}.txt").read_text(encoding="utf-8")
            log = "\n".join(log.splitlines()[-300:][::-1])  # newest first
        except OSError:
            log = ""
        return {"report": build_report(day), "log": log}

    def open_logs(self):
        self._e.do(self._e.open_logs)
