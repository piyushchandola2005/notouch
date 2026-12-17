"""
NoTouch: an AI assistant for your PC.

Watches your AI agent app (Hermes by default), runs scheduled duties such as
reading Teams, acts on requests from people you trust, asks you about everything
else, remembers context in a local graph, and lets you control all of it from
your phone through Telegram. Works with Claude, Gemini or OpenAI models.

Windows only. Run:  pythonw notouch.pyw
"""

import ctypes
import json
import os
import sys
from pathlib import Path

import webview
from notouch_core.bridge import Api
from notouch_core.engine import Engine
from notouch_core.winapi import bring_to_front, kernel32

APP_TITLE = "NoTouch"
UI_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "ui"


def main():
    # One copy only: two would fight over the Telegram bot. A second launch shows the first.
    # NOTOUCH_INSTANCE lets a test copy run next to your real one (use with a separate APPDATA).
    kernel32.CreateMutexW(None, False, "Local\\NoTouchSingleInstance" + os.environ.get("NOTOUCH_INSTANCE", ""))
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        bring_to_front(APP_TITLE)
        return

    engine = Engine()
    api = Api(engine)
    window = webview.create_window(APP_TITLE, url=str(UI_DIR / "index.html"), js_api=api,
                                   width=1180, height=800, min_size=(900, 620),
                                   background_color="#F2F2F7", text_select=False)
    api._window = window

    def push(kind, payload):
        try:
            window.evaluate_js(f"window.notouch && window.notouch.{kind}({json.dumps(payload, default=str)})")
        except Exception:  # noqa: BLE001 - window may be closing
            pass
        if kind in ("alert", "inbox"):
            try:
                window.restore()
            except Exception:  # noqa: BLE001
                pass

    engine.listeners.append(push)
    window.events.closing += lambda: engine.shutdown()
    webview.start(private_mode=False, storage_path=str(Path(os.environ.get("APPDATA", ".")) / "NoTouch" / "webview"))


if __name__ == "__main__":
    main()
