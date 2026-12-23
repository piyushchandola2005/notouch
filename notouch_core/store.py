"""Settings on disk, plus secrets (API keys, bot token) encrypted with Windows DPAPI.

DPAPI ties the encryption to the current Windows user account, so the secrets in
settings.json can't be read if the file is copied to another account or PC.
"""

import base64
import ctypes
import json
import os
import threading
from ctypes import wintypes
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA", Path.home())) / "NoTouch"
SETTINGS_FILE = APP_DIR / "settings.json"
LOG_DIR = APP_DIR / "logs"
WORK_DIR = Path(os.environ.get("TEMP", APP_DIR)) / "NoTouch"

DEFAULTS = {
    "move_minutes": 5,
    "watch_enabled": False,
    "watch_minutes": 5,
    "telegram_chat_id": "",
    "stop_mover_when_done": True,
    "hermes_title": "Hermes",
    "mover_on": True,
    "auto_max_steps": 20,
    "panel_msg_id": None,
    "report_time": "19:00",  # daily Telegram report, or "off"
    "last_report_date": "",
    "agent_name": "Hermes",   # what the AI agent app is called (shown in messages)
    "duties": [],             # scheduled jobs, see engine.Engine.duty_save
    "people": [],             # [{"name", "trusted", "note"}]
    "read_full_replies": True,  # press the agent's Copy button to read its whole last reply
    "alerts_enabled": True,     # calls, meetings and urgent messages -> phone
    "alert_only_away": True,    # only when you've been away from the keyboard for a minute
    "alert_keywords": "urgent, asap, emergency, call me, right now, important",
    "alert_trusted": True,      # any notification from a trusted person counts as urgent
    "alert_repeats": 3,         # how many times to ping until you tap Got it
    "session_minutes": 60,      # default length of a work session (0 = until done)
    "session_permissions": "",  # what the AI may approve during sessions ("" = safe default)
    "report_every": 15,         # progress report during sessions, minutes
    "ai_provider": "claude_code",
    "ai_models": {},          # provider id -> {"fast": ..., "smart": ...}
    "secrets": {},            # name -> DPAPI-encrypted, base64
}

_lock = threading.Lock()


# ---------------------------------------------------------------- DPAPI

class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32")
_kernel32 = ctypes.WinDLL("kernel32")
_ENTROPY = b"NoTouch-secrets-v1"


def _blob(data: bytes) -> _BLOB:
    buf = ctypes.create_string_buffer(data, len(data))
    return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _dpapi(data: bytes, encrypt: bool) -> bytes:
    src, ent, out = _blob(data), _blob(_ENTROPY), _BLOB()
    fn = _crypt32.CryptProtectData if encrypt else _crypt32.CryptUnprotectData
    # 0x01 = CRYPTPROTECT_UI_FORBIDDEN: never pop up a prompt
    if not fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, 0x01, ctypes.byref(out)):
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _kernel32.LocalFree(out.pbData)


# ------------------------------------------------------------- settings

def load_settings() -> dict:
    s = json.loads(json.dumps(DEFAULTS))  # deep copy
    try:
        s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    s.pop("ntfy_topic", None)
    # Older versions kept the bot token in plain text: encrypt it now.
    plain = s.pop("telegram_token", "")
    if plain:
        set_secret(s, "telegram_token", plain)
        save_settings(s)
    return s


def save_settings(s: dict) -> None:
    with _lock:
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            tmp = SETTINGS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
            tmp.replace(SETTINGS_FILE)
        except Exception:
            pass


def get_secret(s: dict, name: str) -> str:
    enc = s.get("secrets", {}).get(name)
    if not enc:
        return ""
    try:
        return _dpapi(base64.b64decode(enc), encrypt=False).decode("utf-8")
    except Exception:
        return ""


def set_secret(s: dict, name: str, value: str) -> None:
    s.setdefault("secrets", {})
    if value:
        s["secrets"][name] = base64.b64encode(_dpapi(value.encode("utf-8"), True)).decode()
    else:
        s["secrets"].pop(name, None)
