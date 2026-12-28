"""
NoTouch: an AI assistant for your PC.

Watches your AI agent app (Hermes by default), runs scheduled duties such as
reading Teams, acts on requests from people you trust, asks you about everything
else, remembers context in a local graph, and lets you control all of it from
your phone through Telegram. Works with Claude, Gemini or OpenAI models.

Windows and macOS. Run:  pythonw notouch.pyw   (macOS: python3 notouch.pyw)
"""

import json
import os
import sys
from pathlib import Path

import webview
from notouch_core.bridge import Api
from notouch_core.engine import Engine
from notouch_core.osapi import IS_MAC, ask_permissions, bring_to_front, fix_path, single_instance
from notouch_core.store import APP_DIR

APP_TITLE = "NoTouch"
UI_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "ui"


def main():
    # One copy only: two would fight over the Telegram bot. A second launch shows the first.
    # NOTOUCH_INSTANCE lets a test copy run next to your real one (use with a separate APPDATA).
    if not single_instance("NoTouchSingleInstance" + os.environ.get("NOTOUCH_INSTANCE", "")):
        bring_to_front(APP_TITLE)
        return
    fix_path()          # macOS: find claude / gemini / codex when started from Finder
    if IS_MAC:
        ask_permissions()  # macOS' own one-time prompts for Accessibility and Screen Recording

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

    engine.listeners.append(push)
    window.events.closing += lambda: engine.shutdown()
    webview.start(private_mode=False, storage_path=str(APP_DIR / "webview"))


if __name__ == "__main__":
    main()
