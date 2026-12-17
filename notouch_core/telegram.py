"""Telegram Bot API helpers, the bot's commands, buttons and help text."""

import html
import io
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

BOT_COMMANDS = [
    {"command": "panel", "description": "Control panel"},
    {"command": "inbox", "description": "Things waiting for your OK"},
    {"command": "screen", "description": "See the agent window"},
    {"command": "check", "description": "Check the agent now"},
    {"command": "ask", "description": "AI drafts a reply to the agent"},
    {"command": "send", "description": "Type your exact text into the agent"},
    {"command": "auto", "description": "AI drives the agent toward a goal"},
    {"command": "stop", "description": "Stop the autopilot"},
    {"command": "resume", "description": "Resume a paused autopilot"},
    {"command": "duties", "description": "Scheduled duties"},
    {"command": "report", "description": "Today's activity report"},
    {"command": "on", "description": "Start the mouse mover"},
    {"command": "off", "description": "Stop the mouse mover"},
    {"command": "watchon", "description": "Turn automatic checks on"},
    {"command": "watchoff", "description": "Turn automatic checks off"},
    {"command": "help", "description": "How to use NoTouch"},
]

# Persistent buttons under the chat box; tapping one sends its label as a message.
MAIN_KEYBOARD = {
    "keyboard": [[{"text": "Panel"}, {"text": "Inbox"}, {"text": "Screen"}],
                 [{"text": "Check agent"}, {"text": "Duties"}, {"text": "Help"}]],
    "resize_keyboard": True,
    "is_persistent": True,
    "input_field_placeholder": "Message for the agent, or /auto goal",
}
BUTTON_COMMANDS = {"panel": "/panel", "status": "/panel", "screen": "/screen",
                   "check agent": "/check", "check hermes": "/check", "help": "/help",
                   "inbox": "/inbox", "duties": "/duties",
                   "mover on": "/on", "mover off": "/off"}

BOT_SHORT_DESCRIPTION = "Your PC's AI assistant: watches your agent, runs duties, asks you when needed."
BOT_DESCRIPTION = ("NoTouch watches the AI agent on your PC, runs scheduled duties like reading "
                   "your team chat, acts on messages from people you trust, and asks you first "
                   "about everything else.")

STATUS_LABELS = {
    "working": "Working", "waiting": "Waiting for you", "finished": "Finished",
    "not_visible": "Not visible", "error": "Check failed",
}

HELP_HTML = """<b>NoTouch</b>
Watches your AI agent, runs duties, and lets you reply from here.

<b>Control panel</b>
The pinned panel at the top of this chat shows live status and updates itself.
/panel  Fresh panel    /screen  See the agent window    /check  Check now

<b>Inbox</b>
Messages from people you haven't marked as trusted, reply drafts and anything risky wait here for your OK.
/inbox  Show what's waiting

<b>Reply to the agent</b>
Type any message and the AI turns it into a draft. Nothing is sent until you tap <b>Send</b>.
/send <i>text</i>  Type your exact text

<b>Autopilot</b>
/auto <i>goal</i>  The AI reads the agent and decides what to send next until the goal is done. It stops and asks you before pushing, deploying, deleting, or anything outside the goal.
/stop  /resume

<b>Duties</b>
Scheduled jobs set up in the app, like "every 4 minutes read Teams; work on tasks from my lead".
/duties  List them and run one now

<b>Mouse mover</b>  /on  /off
<b>Automatic checks</b>  /watchon  /watchoff

<b>Activity log</b>
/report  Today so far
/reporttime <i>HH:MM</i>  Daily report time, or /reporttime off"""


def esc(text) -> str:
    return html.escape(str(text), quote=False)


def inline_buttons(*buttons: tuple[str, str]) -> dict:
    """One row of tap buttons attached to a message: (label, command)."""
    return inline_rows(list(buttons))


def inline_rows(*rows: list[tuple[str, str]]) -> dict:
    """Several rows of tap buttons."""
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row]
                                for row in rows if row]}


def telegram_api(token: str, method: str, payload: dict | None = None,
                 timeout: float = 20) -> dict:
    """Call the Telegram Bot API and return the JSON reply (raises on failure)."""
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(payload or {}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            reply = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            reply = json.loads(e.read().decode("utf-8"))
        except Exception:
            raise RuntimeError(f"HTTP {e.code}") from None
    if not reply.get("ok"):
        raise RuntimeError(reply.get("description", "Telegram error"))
    return reply


def telegram_find_chat(token: str) -> tuple[str, str]:
    """Find the chat of whoever last messaged the bot. Returns (chat_id, name)."""
    updates = telegram_api(token, "getUpdates").get("result", [])
    for upd in reversed(updates):
        msg = upd.get("message") or upd.get("edited_message")
        if msg and "chat" in msg:
            chat = msg["chat"]
            name = chat.get("first_name") or chat.get("title") or chat.get("username") or "you"
            return str(chat["id"]), name
    raise RuntimeError("No messages found - open your bot in Telegram, send /start, then try again")


def telegram_send(token: str, chat_id: str, html_text: str,
                  markup: dict | None = None, silent: bool = False) -> str | None:
    """Send an HTML-formatted message to Telegram. Returns an error string or None."""
    if not token or not chat_id:
        return "Telegram not connected yet"
    payload = {"chat_id": chat_id, "text": html_text, "parse_mode": "HTML",
               "link_preview_options": {"is_disabled": True},
               "disable_notification": silent}
    if markup:
        payload["reply_markup"] = markup
    try:
        telegram_api(token, "sendMessage", payload)
        return None
    except Exception as e:
        return f"Telegram: {e}"


def telegram_send_photo(token: str, chat_id: str, img, caption_html: str) -> None:
    """Upload an image (silently) with a caption. Raises on failure."""
    buf = io.BytesIO()
    img = img.copy()
    img.thumbnail((2000, 2000))
    img.convert("RGB").save(buf, "JPEG", quality=88)
    _telegram_upload(token, chat_id, "sendPhoto", "photo", "hermes.jpg", "image/jpeg",
                     buf.getvalue(), caption_html)


def telegram_send_document(token: str, chat_id: str, path: Path, caption_html: str) -> None:
    """Upload a file (silently) with a caption. Raises on failure."""
    _telegram_upload(token, chat_id, "sendDocument", "document", path.name, "text/plain",
                     path.read_bytes(), caption_html)


def _telegram_upload(token, chat_id, method, field, filename, content_type, data, caption_html):
    boundary = "notouch" + os.urandom(12).hex()
    parts = []
    for name, value in (("chat_id", chat_id), ("caption", caption_html),
                        ("parse_mode", "HTML"), ("disable_notification", "true")):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                     f"{value}\r\n".encode("utf-8"))
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
                 f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'.encode()
                 + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}", data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            reply = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        reply = json.loads(e.read().decode("utf-8") or "{}")
    if not reply.get("ok"):
        raise RuntimeError(reply.get("description", "Telegram error"))


