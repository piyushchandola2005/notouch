"""The NoTouch engine. One loop thread owns all state; the UI and Telegram send it
requests (engine.do(...)), and slow work (AI calls, typing, uploads) runs in worker
threads that post their results back to the loop.

What it does:
  - Mouse mover: moves the cursor after N minutes without input.
  - Agent watcher: screenshots the AI agent app (Hermes by default) and asks the AI
    whether it is working, waiting for you, or finished.
  - Autopilot: the AI reads the agent and sends the next message toward a goal,
    pausing to ask you before anything risky.
  - Duties: scheduled jobs ("every 4 min read Teams, act on messages from my lead").
  - People: trusted senders' requests become work for the agent automatically;
    everyone else's go to your inbox first. Replies to people always need your OK.
  - Memory: everything learned goes into the local graph memory for context.
  - Telegram: alerts, a pinned control panel, and commands from your phone.
"""

import hashlib
import html as _html
import itertools
import os
import queue
import re
import threading
import time
import traceback
import uuid
from collections import deque

from . import prompts as P
from .activity import ActivityLog, build_report
from .ai import AI, PROVIDERS, AIError
from .memory import Memory
from .store import LOG_DIR, get_secret, load_settings, save_settings, set_secret
from .telegram import (BOT_COMMANDS, BOT_DESCRIPTION, BOT_SHORT_DESCRIPTION, BUTTON_COMMANDS,
                       HELP_HTML, MAIN_KEYBOARD, STATUS_LABELS, esc, inline_buttons, inline_rows,
                       telegram_api, telegram_find_chat, telegram_send, telegram_send_document,
                       telegram_send_photo)
from . import uia
from .brain import Brain
from .cloud import Cloud
from .osapi import (IS_MAC, WindowMissing, find_window, grab, idle_seconds, move_cursor_randomly, open_path,
                    permissions,
                     type_into_window)

AUTO_CHECK_SECONDS = 60
QUEUE_CHECK_SECONDS = 90
TICK = 1.0
MAX_STATUS_REUSE = 30 * 60   # ask the AI at least this often, even if nothing changed
ALERT_SCAN_SECONDS = 2   # Windows pop-ups stay about 5 seconds
ALERT_LABELS = {"call": "Incoming call", "meeting": "Meeting starting", "notice": "Urgent message"}


def _now_hm() -> str:
    return time.strftime("%H:%M")


def _words(name: str) -> list[str]:
    return re.findall(r"\w+", name.lower())


class Engine:
    def __init__(self):
        self.s = load_settings()
        self.s.setdefault("duties", [])
        self.s.setdefault("people", [])
        save_settings(self.s)
        self.ai = AI(self.s)
        self.mem = Memory()
        self.log = ActivityLog()
        self.q: queue.Queue = queue.Queue()
        self.ids = itertools.count(1)
        self.listeners: list = []          # UI callbacks: fn(kind, payload)

        # mover
        self.mover_on = bool(self.s.get("mover_on", True))
        self.moves = 0
        self.mover_detail = ""
        # agent watcher
        self.checking = False
        self.next_check_at = time.time() + 5 if self.s.get("watch_enabled") else 0.0
        self.last_status: str | None = None
        self.last_logged_status: str | None = None
        self.last_result: dict | None = None
        self.reply_after_check = False
        # autopilot
        self.auto: dict | None = None
        self.deciding = False
        self.auto_failures = 0
        # duties / messages / work
        self.duty_running: set[str] = set()
        self.work_queue: list[dict] = []
        self.inbox: dict[int, dict] = {}
        self.feed: deque = deque(maxlen=80)
        self.drafting = False
        # telegram
        self.tg_token = get_secret(self.s, "telegram_token")
        self.tg_offset = None
        self.tg_bot_name = ""
        self.cb_id = self.cb_text = None
        self._panel_due = 0.0
        # change detection: what each window looked like at the last check
        self.seen: dict[str, dict] = {}
        self.screen_version = 0
        self.stats = {"day": time.strftime("%Y-%m-%d"), "calls": 0, "skipped": 0}
        # emergency alerts
        self.alerts: dict[int, dict] = {}
        self._alert_seen: dict[str, float] = {}

        self.log.write("app_start", f"mouse mover {'on' if self.mover_on else 'off'}",
                       mover=self.mover_on)
        self.event("NoTouch started", "app")
        self.stopped = False
        self.brain = Brain(self)
        self.cloud = Cloud(self)
        threading.Thread(target=self._loop, daemon=True, name="engine").start()
        threading.Thread(target=self._telegram_loop, daemon=True, name="telegram").start()
        threading.Thread(target=self._alert_loop, daemon=True, name="alerts").start()

    # ================================================================ plumbing
    def do(self, fn, *args, **kw):
        """Run fn on the engine thread (from the UI or Telegram)."""
        self.q.put((fn, args, kw))

    def bg(self, work, done=None, fail=None):
        """Run slow work in a worker thread; done/fail run back on the engine thread."""
        def run():
            try:
                result = work()
            except Exception as e:  # noqa: BLE001 - every failure is reported to the user
                if not isinstance(e, (AIError, WindowMissing, RuntimeError, OSError)):
                    traceback.print_exc()
                if fail:
                    self.q.put((fail, (str(e) or e.__class__.__name__,), {}))
                return
            if done:
                self.q.put((done, (result,), {}))
        threading.Thread(target=run, daemon=True).start()

    def persist(self):
        save_settings(self.s)

    def changed(self):
        """Something the UIs show changed (they pick it up on their next refresh)."""
        self.update_panel()

    # ================================================================ talking to the brain
    def ask(self, text: str, source: str = "pc"):
        self.brain.ask(text, source)

    def chat(self, who: str, text: str, step: bool = False, source: str = ""):
        if not step:
            self.s["chat"].append({"who": who, "text": text[:4000], "t": time.time(), "hm": _now_hm()})
            del self.s["chat"][:-40]
            self.persist()
        self.cloud.post("chat", who, text, {"step": step})
        if who == "agent" and not step:
            self.event("NoTouch replied", "ai", text[:200])
            if source == "telegram" or (self.tg_token and not self.cloud.linked):
                self.reply(f"<b>NoTouch</b>\n{esc(text)}", cloud=False)
        self.notify_ui("chat", {"who": who, "text": text, "step": step})

    def cloud_snapshot(self) -> dict:
        s = self.snapshot()
        for k in ("feed",):
            s[k] = s[k][:40]
        s["patterns"] = self.s.get("patterns", [])
        s["brain"] = self.brain.state()
        s["pc"] = {"name": self.s.get("cloud", {}).get("device_name", ""), "version": "2.0"}
        return s

    def send_screen_cloud(self, window: str = ""):
        title = window.strip() or self.agent_title

        def work():
            try:
                return grab(title), title
            except WindowMissing:
                return grab(""), "Whole screen"

        self.bg(work, lambda r: self.cloud.upload_screen(*r),
                lambda e: self.cloud.post("feed", "Screenshot failed", e))

    def run_command(self, kind: str, a: dict) -> dict:
        """A command from the web panel (runs on the engine thread)."""
        ok = lambda m="Done": {"ok": True, "message": m}  # noqa: E731
        err = lambda m: {"ok": False, "message": m}  # noqa: E731
        if kind == "ask":
            self.ask(str(a.get("text", "")), "panel")
            return ok("Asked")
        if kind == "session_start":
            e = self.start_session(str(a.get("instructions", "")), int(a.get("minutes") or 0), "you via panel")
            return err(e) if e else ok("Session started")
        if kind == "session_stop":
            self.user_stop_auto()
            return ok("Stopped")
        if kind == "session_resume":
            return ok("Resumed") if self.resume_auto() else err("The session isn't paused")
        if kind == "session_extend":
            e = self.extend_session(int(a.get("minutes") or 30))
            return err(e) if e else ok("Extended")
        if kind == "send":
            e = self.send_to_agent(str(a.get("text", "")).strip())
            return err(e) if e else ok(f"Sent to {self.agent}")
        if kind == "check":
            self.start_check(force=True)
            return ok("Checking")
        if kind == "screen":
            self.send_screen_cloud(str(a.get("window", "")))
            return ok("Taking a screenshot")
        if kind == "open_app":
            from .apps import open_app
            self.bg(lambda: open_app(str(a.get("name", ""))),
                    lambda r: self.cloud.post("feed", ("Opened " if r[0] else "Couldn't open ") + str(a.get("name")), r[1]))
            return ok("Opening")
        if kind == "inbox_act":
            return ok(self.inbox_act(int(a.get("id", 0)), str(a.get("action", "")), a.get("text")))
        if kind == "alert_ack":
            n = self.ack_alert(int(a["id"]) if a.get("id") else None)
            return ok(f"{n} cleared")
        if kind == "duty_save":
            raw = dict(a.get("duty") or {})
            d = self.duty_save({k: raw[k] for k in ("id", "name", "instruction", "window", "app", "mode",
                                                    "every", "enabled") if k in raw})
            return ok(d.get("name", "Saved")) if isinstance(d, dict) else err(str(d))
        if kind == "duty_toggle":
            self.duty_toggle(str(a.get("id")), bool(a.get("on")))
            return ok()
        if kind == "duty_run":
            self.run_duty(str(a.get("id")))
            return ok("Running")
        if kind == "duty_delete":
            self.duty_delete(str(a.get("id")))
            return ok("Deleted")
        if kind == "person_save":
            self.person_save({"name": a.get("name", ""), "trusted": bool(a.get("trusted")), "note": a.get("note", "")})
            return ok()
        if kind == "person_delete":
            self.person_delete(str(a.get("name", "")))
            return ok()
        if kind == "mover":
            self.set_mover(bool(a.get("on")), "from the web panel")
            return ok()
        if kind == "set":
            self.set_setting(str(a.get("key", "")), a.get("value"))
            return ok("Saved")
        return err(f"Unknown command {kind}")

    # ================================================================ looking
    def _look(self, title: str):
        """Screenshot plus the exact text UI Automation can read from the window."""
        img = grab(title)
        hwnd = find_window(title) if title.strip() else None
        text = uia.read_window(hwnd)["text"] if hwnd else ""
        return img, text, hwnd

    def _changed(self, key: str, img, text: str) -> bool:
        """Did this window change since the last look? Text is exact; the image catches
        changes the text can't show. Unchanged windows don't need the AI again."""
        sig = img.convert("L").resize((64, 36)).tobytes()
        stable = re.sub(r"\d+", "#", text[-3000:])  # ignore timers and counters
        th = hashlib.sha1(stable.encode("utf-8", "ignore")).hexdigest() if len(text) > 40 else ""
        prev = self.seen.get(key)
        self.seen[key] = {**(prev or {}), "sig": sig, "th": th}
        if not prev:
            return True
        diff = sum(abs(a - b) for a, b in zip(sig, prev["sig"])) / len(sig)
        if th and prev.get("th"):
            return th != prev["th"] or diff > 6
        return diff > 1.5

    def _count(self, used_ai: bool):
        today = time.strftime("%Y-%m-%d")
        if self.stats["day"] != today:
            self.stats = {"day": today, "calls": 0, "skipped": 0}
        self.stats["calls" if used_ai else "skipped"] += 1

    def _full_reply(self, hwnd) -> str:
        if not hwnd or not self.s.get("read_full_replies", True):
            return ""
        return uia.copy_last(hwnd)[-6000:]

    def event(self, text: str, kind: str = "info", detail: str = ""):
        self.feed.appendleft({"t": time.time(), "hm": _now_hm(), "text": text,
                              "kind": kind, "detail": detail})

    def shutdown(self):
        if self.auto:
            self.log.write("auto_end", f"{self.auto['steps']} sent by the AI",
                           result="NoTouch was closed")
        self.log.write("app_stop")
        self.stopped = True

    def _loop(self):
        while not self.stopped:
            deadline = time.time() + TICK
            while True:
                try:
                    fn, args, kw = self.q.get(timeout=max(0.05, deadline - time.time()))
                except queue.Empty:
                    break
                try:
                    fn(*args, **kw)
                except Exception:  # noqa: BLE001 - keep the loop alive
                    traceback.print_exc()
                if time.time() >= deadline:
                    break
            try:
                self._tick()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _tick(self):
        self._mover_tick()
        self._maybe_daily_report()
        now = time.time()
        watching = self.s.get("watch_enabled") or self.auto_active() or self.work_queue
        if watching and not self.checking and not self.deciding and now >= self.next_check_at:
            self.start_check()
        for d in self.s["duties"]:
            if (d.get("enabled") and d["id"] not in self.duty_running
                    and now >= d.get("last_run", 0) + max(1, int(d.get("every", 5))) * 60):
                self.run_duty(d["id"])
        self._alert_tick(now)
        self._session_tick(now)
        if self._panel_due and now >= self._panel_due:
            self._panel_due = 0
            self._edit_panel()

    @property
    def agent(self) -> str:
        return self.s.get("agent_name") or "Hermes"

    @property
    def agent_title(self) -> str:
        return self.s.get("hermes_title") or "Hermes"

    # ================================================================ snapshot
    def snapshot(self) -> dict:
        now = time.time()
        prov = self.ai.provider()
        duties = []
        for d in self.s["duties"]:
            nxt = d.get("last_run", 0) + int(d.get("every", 5)) * 60 - now
            duties.append({**d, "running": d["id"] in self.duty_running,
                           "next_in": max(0, int(nxt)) if d.get("enabled") else None})
        next_check = None
        if (self.s.get("watch_enabled") or self.auto_active() or self.work_queue) and not self.checking:
            next_check = max(0, int(self.next_check_at - now))
        return {
            "agent": {"name": self.agent, "title": self.agent_title,
                      "status": (self.last_result or {}).get("status"),
                      "summary": (self.last_result or {}).get("summary", ""),
                      "at": (self.last_result or {}).get("at", ""),
                      "checking": self.checking, "next_check": next_check},
            "settings": {k: self.s.get(k) for k in (
                "move_minutes", "watch_enabled", "watch_minutes", "stop_mover_when_done",
                "hermes_title", "agent_name", "report_time", "auto_max_steps", "read_full_replies",
                "alerts_enabled", "alert_only_away", "alert_keywords", "alert_trusted", "alert_repeats",
                "session_minutes", "session_permissions", "report_every")},
            "cloud": self.cloud.info() if getattr(self, "cloud", None) else {},
            "chat": self.s.get("chat", [])[-30:],
            "brain": self.brain.state() if getattr(self, "brain", None) else {},
            "mover": {"on": self.mover_on, "detail": self.mover_detail, "moves": self.moves,
                      "idle": int(idle_seconds())},
            "auto": None if not self.auto else {
                k: self.auto.get(k) for k in ("goal", "steps", "limit", "paused", "source", "reason",
                                              "minutes", "started_at", "until", "tasks_done",
                                              "last_action", "last_message")},
            "session": None if not self.auto else {
                "instructions": self.auto["goal"], "report_every": int(self.s.get("report_every", 15)),
                **{k: self.auto.get(k) for k in ("minutes", "started_at", "until", "steps", "tasks_done",
                                                 "paused", "reason", "last_action", "last_message")}},
            "deciding": self.deciding,
            "queue": [{"goal": w["goal"], "source": w.get("source", "")} for w in self.work_queue],
            "inbox": sorted(self.inbox.values(), key=lambda i: -i["id"]),
            "duties": duties,
            "people": self.s["people"],
            "feed": list(self.feed)[:50],
            "telegram": {"connected": bool(self.tg_token and self.s.get("telegram_chat_id")),
                         "has_token": bool(self.tg_token), "bot": self.tg_bot_name},
            "ai": {"id": prov.id, "name": prov.name},
            "drafting": self.drafting,
            "ai_stats": {"calls": self.stats["calls"], "skipped": self.stats["skipped"]},
            "platform": "mac" if IS_MAC else "windows",
            "perms": permissions(),
            "alerts": sorted(({k: a[k] for k in ("id", "title", "app", "text", "hm", "sent")}
                              for a in self.alerts.values()), key=lambda a: -a["id"]),
        }

    # ================================================================ settings
    def set_setting(self, key: str, value):
        ints = {"move_minutes": (1, 240), "watch_minutes": (1, 240), "auto_max_steps": (1, 200),
                "alert_repeats": (1, 10), "session_minutes": (0, 1440), "report_every": (5, 240)}
        if key in ints:
            lo, hi = ints[key]
            try:
                value = min(hi, max(lo, int(value)))
            except (TypeError, ValueError):
                return
        elif key in ("watch_enabled", "stop_mover_when_done", "read_full_replies", "alerts_enabled",
                     "alert_only_away", "alert_trusted"):
            value = bool(value)
        elif key == "session_permissions":
            value = str(value).strip()[:1500]
        elif key == "alert_keywords":
            value = ", ".join(w.strip() for w in str(value).split(",") if w.strip())[:500]
        elif key in ("hermes_title", "agent_name"):
            value = str(value).strip() or "Hermes"
        elif key == "report_time":
            value = str(value).strip().lower()
            if value != "off" and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
                return
        else:
            return
        self.s[key] = value
        self.persist()
        if key == "watch_enabled":
            if value:
                self.last_status = None
                self.next_check_at = time.time()
            self.event(f"Automatic checks {'on' if value else 'off'}", "settings")
        self.update_panel()

    # ================================================================ mover
    def set_mover(self, on: bool, reason: str = "", log: bool = True):
        if log and on != self.mover_on:
            self.log.write("mover_on" if on else "mover_off", reason)
            self.event(f"Mouse mover {'on' if on else 'off'}", "mover", reason)
        self.mover_on = on
        if self.s.get("mover_on") != on:
            self.s["mover_on"] = on
            self.persist()
        if not on:
            self.mover_detail = "Stopped"
        self.update_panel()

    def _mover_tick(self):
        if not self.mover_on:
            return
        interval = int(self.s.get("move_minutes", 5)) * 60
        idle = idle_seconds()
        if idle >= interval:
            x, y = move_cursor_randomly()
            self.moves += 1
            self.mover_detail = f"Moved to {x}, {y}"
        else:
            m, sec = divmod(int(interval - idle), 60)
            self.mover_detail = f"Next move in {m}:{sec:02d}"

    # ================================================================ agent checks
    def auto_active(self) -> bool:
        return bool(self.auto) and not self.auto["paused"]

    def start_check(self, reply: bool = False, force: bool = False):
        if reply:
            self.reply_after_check = True
        if self.checking:
            return
        self.checking = True
        title, agent, last = self.agent_title, self.agent, self.last_result

        def work():
            try:
                img, text, _ = self._look(title)
            except WindowMissing as e:
                return {"status": "not_visible", "summary": str(e)}
            changed = self._changed("agent", img, text)
            if changed:
                self.screen_version += 1
            fresh = time.time() - self.seen["agent"].get("ai_at", 0) < MAX_STATUS_REUSE
            if (not changed and not force and fresh and last
                    and last.get("status") in P.VALID_STATUSES):
                self._count(False)
                return {"status": last["status"], "summary": last["summary"], "skipped": True}
            self._count(True)
            self.seen["agent"]["ai_at"] = time.time()
            r = self.ai.ask_json(P.with_text(P.STATUS_PROMPT.format(agent=agent), text, 3000),
                                 img, "fast")
            if r.get("status") not in P.VALID_STATUSES:
                return {"status": "error", "summary": f"Unexpected answer: {r}"[:150]}
            return {"status": r["status"], "summary": str(r.get("summary", ""))[:160]}

        self.bg(work, self._on_check,
                lambda e: self._on_check({"status": "error", "summary": e[:160]}))

    def _on_check(self, r: dict):
        self.checking = False
        if self.auto_active():
            wait = AUTO_CHECK_SECONDS
        elif self.work_queue:
            wait = QUEUE_CHECK_SECONDS
        else:
            wait = int(self.s.get("watch_minutes", 5)) * 60
        self.next_check_at = time.time() + wait
        status, summary = r["status"], r["summary"]
        r["at"] = _now_hm()
        self.last_result = r
        if status != "error" and status != self.last_logged_status:
            self.log.write("hermes", f"{STATUS_LABELS.get(status, status)}: {summary}", status=status)
            self.event(f"{self.agent}: {STATUS_LABELS.get(status, status).lower()}", "agent", summary)
            self.last_logged_status = status
        elif status == "error":
            self.event("Agent check failed", "error", summary)

        alerted = False
        if self.auto_active():
            self._auto_on_result(status, summary)
        elif status == "finished" and self.work_queue:
            self._start_next_work()
        elif status in ("waiting", "finished") and status != self.last_status:
            stopped = False
            if status == "finished" and self.s.get("stop_mover_when_done") and self.mover_on:
                self.set_mover(False, "automatically, the agent finished")
                stopped = True
            self._alert(status, summary, stopped)
            alerted = True
        if self.reply_after_check and not alerted:
            self.reply(f"<b>{esc(self.agent)}: {STATUS_LABELS.get(status, status)}</b>\n"
                       f"<blockquote>{esc(summary)}</blockquote>\n<i>Checked at {r['at']}"
                       f"{', no change on screen' if r.get('skipped') else ''}</i>",
                       inline_buttons(("Screen", "/screen"), ("Check again", "/check")))
        self.reply_after_check = False
        if status != "error":
            self.last_status = status
        self.update_panel()

    def _alert(self, status: str, summary: str, mover_stopped: bool = False):
        self.notify_ui("alert", {"status": status, "summary": summary})
        if status == "waiting":
            text = (f"<b>{esc(self.agent)} needs your input</b>\n<blockquote>{esc(summary)}</blockquote>\n"
                    "Type a reply and the AI will draft it, or use /send.")
        else:
            text = f"<b>{esc(self.agent)} finished</b>\n<blockquote>{esc(summary)}</blockquote>"
            if mover_stopped:
                text += "\nMouse mover stopped."
        self.reply(text, inline_buttons(("Screen", "/screen"), ("Check again", "/check")), loud=True)

    def notify_ui(self, kind: str, payload):
        for fn in list(self.listeners):
            try:
                fn(kind, payload)
            except Exception:  # noqa: BLE001
                pass

    # ================================================================ sending to the agent
    def send_to_agent(self, text: str, who: str = "user") -> str | None:
        """Type text into the agent window (blocking, so call from the engine thread only
        for short texts; it takes about a second)."""
        err = type_into_window(self.agent_title, text)
        if err:
            self.event("Couldn't type into the agent", "error", err)
            return err
        if who == "user":
            self.log.write("user_send", text)
            self.event(f"You -> {self.agent}", "send", text)
            if self.auto:
                self.auto["history"].append(f"User (manually): {text}")
        self.last_status = None
        self.next_check_at = time.time() + 60
        return None

    def user_send(self, text: str):
        text = text.strip()
        if not text:
            return
        err = self.send_to_agent(text)
        if err:
            self.reply(f"<b>Not sent</b>\n{esc(err)}")
            return
        self.reply(f"<b>Sent to {esc(self.agent)}</b>\n<blockquote>{esc(text)}</blockquote>\n"
                   "<i>Checking again in about a minute.</i>")
        self.reply_after_check = bool(self.tg_token)

    def draft(self, instruction: str):
        instruction = instruction.strip()
        if not instruction or self.drafting:
            return
        self.drafting = True
        self.event("Writing a draft for the agent", "ai", instruction)
        agent, title = self.agent, self.agent_title

        def work():
            img, text, hwnd = self._look(title)
            prompt = P.with_text(P.DRAFT_PROMPT.format(agent=agent, instruction=instruction), text)
            prompt = P.with_text(prompt, self._full_reply(hwnd), 6000,
                                 f"{agent}'s full last reply, copied with its Copy button")
            self._count(True)
            r = self.ai.ask_json(prompt, img, "smart")
            msg = str(r.get("message", "")).strip()
            if not msg:
                raise AIError("The AI returned an empty draft")
            return msg

        def done(msg):
            self.drafting = False
            self.add_inbox("draft", f"Draft for {self.agent}", msg,
                           actions=[("send", "Send"), ("dismiss", "Discard")],
                           data={"instruction": instruction}, loud=False)

        def fail(e):
            self.drafting = False
            self.event("Couldn't write a draft", "error", e)
            self.reply(f"<b>Couldn't write a draft</b>\n{esc(e)}")

        self.reply("<i>The AI is reading the agent and writing a draft...</i>")
        self.bg(work, done, fail)

    # ================================================================ work sessions (autopilot)
    def start_session(self, instructions: str, minutes: int | None = None, source: str = "you") -> str:
        """A work session: keep driving the agent along standing instructions for `minutes`
        (0 = until the instructions are done). Returns "" or an error."""
        if self.auto:
            return "A work session is already running. Stop it first."
        self.start_auto(instructions, source=source, minutes=minutes)
        return "" if self.auto else "Couldn't start the session"

    def start_auto(self, goal: str, source: str = "", first_message: str = "", minutes: int | None = None):
        goal = goal.strip()
        if not goal:
            return
        if self.auto:
            self.event("A work session is already running", "error")
            return
        if minutes is None:
            minutes = int(self.s.get("session_minutes", 60)) if not first_message else 0
        minutes = max(0, min(24 * 60, int(minutes)))
        now = time.time()
        self.auto = {"goal": goal, "steps": 0, "history": [], "paused": False, "source": source,
                     "limit": max(int(self.s.get("auto_max_steps", 20)), minutes * 2),
                     "reason": "", "minutes": minutes, "started_at": now,
                     "until": now + minutes * 60 if minutes else 0, "tasks_done": 0,
                     "last_action": "Starting", "last_message": "", "failures": 0,
                     "decide_failures": 0, "next_report": now + self._report_every()}
        self.log.write("auto_start", goal, source=source, minutes=minutes)
        self.event("Work session started", "auto", goal)
        self.last_status = None
        if first_message:
            err = self.send_to_agent(first_message, who="ai")
            if err:
                self.pause_auto(f"Couldn't type into {self.agent}: {err}")
                return
            self.auto["steps"] = 1
            self.auto["history"].append(f"AI: {first_message}")
            self.auto["last_message"] = first_message
            self.log.write("auto_send", first_message, reason="start of task")
            self.next_check_at = time.time() + 45
        else:
            self.next_check_at = time.time()
        length = f"for {minutes} min" if minutes else "until the work is done"
        src = f"\n<i>From {esc(source)}</i>" if source else ""
        self.reply(f"<b>Work session started</b> ({length}){src}\n<blockquote>{esc(goal)}</blockquote>\n"
                   f"The AI drives {esc(self.agent)}, approves what you allowed, and asks you only "
                   f"for anything else. Progress every {self._report_every() // 60} min.",
                   inline_buttons(("Stop session", "/stop")))
        self.update_panel()

    def _report_every(self) -> int:
        return max(5, int(self.s.get("report_every", 15))) * 60

    def extend_session(self, minutes: int) -> str:
        if not self.auto:
            return "No work session is running"
        minutes = max(1, int(minutes))
        base = max(self.auto["until"] or time.time(), time.time())
        self.auto["until"] = base + minutes * 60
        self.auto["minutes"] = int((self.auto["until"] - self.auto["started_at"]) / 60)
        self.auto["limit"] += minutes * 2
        self.event(f"Work session extended by {minutes} min", "auto")
        if self.auto["paused"] and "time is up" in self.auto["reason"].lower():
            self.resume_auto()
        self.update_panel()
        return ""

    def stop_auto(self, heading: str = "Work session stopped", detail: str = "") -> str:
        if not self.auto:
            return ""
        a = self.auto
        mins = int((time.time() - a["started_at"]) / 60)
        result = "Finished" if "finished" in heading.lower() else "Stopped"
        self.log.write("auto_end", f"{result}. {detail}".strip(), result=result)
        self.event(heading, "auto", detail)
        self._close_session_items()
        self.auto = None
        text = f"<b>{heading}</b>"
        if detail:
            text += f"\n<blockquote>{esc(detail)}</blockquote>"
        text += (f"\n<i>{mins} min, {a['steps']} message{'s' if a['steps'] != 1 else ''} to "
                 f"{esc(self.agent)}, {a['tasks_done']} task{'s' if a['tasks_done'] != 1 else ''} done.</i>")
        self.update_panel()
        return text

    def user_stop_auto(self):
        if self.auto:
            self.reply(self.stop_auto())

    def resume_auto(self):
        if not self.auto or not self.auto["paused"]:
            return False
        if self.auto["steps"] >= self.auto["limit"]:
            self.auto["limit"] += max(20, int(self.s.get("auto_max_steps", 20)))
        self.auto.update(paused=False, reason="", failures=0, decide_failures=0)
        self.auto.pop("decided_version", None)
        self._close_session_items()
        self.next_check_at = time.time()
        self.log.write("auto_resume")
        self.event("Work session resumed", "auto")
        self.update_panel()
        return True

    def pause_auto(self, reason: str, question: str = ""):
        a = self.auto
        a["paused"] = True
        a["reason"] = reason
        a["last_action"] = "Needs you"
        self.log.write("auto_pause", reason)
        self.event("Work session paused: needs you", "attention", reason)
        self.notify_ui("alert", {"status": "paused", "summary": reason})
        if question:  # a yes/no the user can answer with one tap
            self._close_session_items()
            self.add_inbox("session", question, reason,
                           [("allow", "Yes, allow"), ("deny", "No"), ("stop_session", "Stop session")],
                           {"question": question})
        else:
            self.reply(f"<b>Work session paused: needs you</b>\n<blockquote>{esc(reason)}</blockquote>\n"
                       f"Reply to {esc(self.agent)} (type a message here or in the panel), then Resume.",
                       inline_rows([("Screen", "/screen")],
                                   [("Resume", "/resume"), ("Stop session", "/stop")]), loud=True)
        self.update_panel()

    def _close_session_items(self):
        for item in [i for i in self.inbox.values() if i["kind"] == "session"]:
            self.inbox.pop(item["id"], None)

    def _session_tick(self, now: float):
        a = self.auto
        if not a:
            return
        if now >= a["next_report"]:
            a["next_report"] = now + self._report_every()
            if not a["paused"]:
                self._session_report()
        if a["until"] and now >= a["until"] + 30 * 60 and not a["paused"]:
            # time is up and the last task never wrapped up: stop for real
            self.reply(self.stop_auto("Work session finished", "Time is up."), loud=True)
            self._session_over_mover()

    def _session_report(self):
        a = self.auto
        mins = int((time.time() - a["started_at"]) / 60)
        total = f"/{a['minutes']}" if a["minutes"] else ""
        now_doing = (self.last_result or {}).get("summary", "")
        body = (f"{mins}{total} min, {a['steps']} messages, {a['tasks_done']} tasks done.\n"
                f"Now: {now_doing or a['last_action']}")
        self.cloud.post("progress", "Work session progress", body,
                        {"steps": a["steps"], "tasks_done": a["tasks_done"], "minutes": mins})
        self.reply(f"<b>Work session progress</b>\n<blockquote>{esc(body)}</blockquote>", cloud=False)

    def _session_over_mover(self):
        if self.s.get("stop_mover_when_done") and self.mover_on:
            self.set_mover(False, "automatically, the work session finished")

    def _auto_on_result(self, status: str, summary: str):
        a = self.auto
        if status == "working":
            a["failures"] = 0
            a["last_action"] = f"{self.agent} is working"
            return
        if status in ("not_visible", "error"):
            a["failures"] += 1
            a["last_action"] = f"Can't read {self.agent}, retrying"
            if a["failures"] >= 10:  # about 10 minutes of not being able to see the agent
                self.pause_auto(f"Can't read {self.agent} for about 10 minutes: {summary}")
            return
        a["failures"] = 0
        if self.deciding:
            return
        if a.get("decided_version") == self.screen_version:
            return  # nothing on screen changed since the last decision
        a["decided_version"] = self.screen_version
        self.deciding = True
        a["last_action"] = "Deciding the next step"
        agent, title = self.agent, self.agent_title
        hist = "\n".join(f"{i}. {h}" for i, h in enumerate(a["history"][-14:], 1)) or "(none yet)"
        names = [a["source"].split(" via ")[0]] if a.get("source") else []
        context = self.mem.context_for(names, a["goal"], limit=15)
        if self.s.get("patterns"):
            context += "\nHabits: " + "; ".join(self.s["patterns"][:6])
        now = time.time()
        elapsed = int((now - a["started_at"]) / 60)
        if a["until"]:
            left = int((a["until"] - now) / 60)
            time_left = (f", {left} min left of {a['minutes']}" if left > 0 else
                         ", TIME IS UP: don't start new tasks; let the current one finish, then choose done")
            done_rule = (" - and only once there is truly nothing left in the instructions; while time "
                         "remains, start the next task instead" if left > 0 else "")
        else:
            time_left, done_rule = ", no time limit (run until the instructions are complete)", ""
        prompt_args = dict(agent=agent, instructions=a["goal"], elapsed=elapsed, time_left=time_left,
                           tasks_done=a["tasks_done"], context=context, history=hist, done_rule=done_rule,
                           permissions=self.s.get("session_permissions") or P.DEFAULT_PERMISSIONS)

        def work():
            img, text, hwnd = self._look(title)
            prompt = P.with_text(P.SESSION_PROMPT.format(**prompt_args), text)
            prompt = P.with_text(prompt, self._full_reply(hwnd), 6000,
                                 f"{agent}'s full last reply, copied with its Copy button")
            self._count(True)
            r = self.ai.ask_json(prompt, img, "smart")
            action = r.get("action")
            if action not in ("send", "done", "escalate", "wait"):
                raise AIError(f"Unexpected answer: {r}"[:150])
            msg = str(r.get("message", "")).strip()
            if action == "send" and not msg:
                raise AIError("The AI chose to send but wrote no message")
            return {"action": action, "message": msg, "reason": str(r.get("reason", ""))[:200],
                    "outcome": str(r.get("outcome", ""))[:300], "task_done": bool(r.get("task_done")),
                    "question": str(r.get("question", ""))[:200]}

        def fail(e):
            self.deciding = False
            if not self.auto_active():
                return
            self.auto["decide_failures"] += 1
            self.auto.pop("decided_version", None)  # try again on the next check
            self.auto["last_action"] = "AI error, retrying"
            self.next_check_at = time.time() + 60
            if self.auto["decide_failures"] >= 5:
                self.pause_auto(f"The AI failed 5 times in a row: {e}")

        self.bg(work, self._on_decision, fail)

    def _on_decision(self, d: dict):
        self.deciding = False
        if not self.auto_active():
            return
        a = self.auto
        a["decide_failures"] = 0
        action, message, reason = d["action"], d["message"], d["reason"]
        if d.get("task_done"):
            a["tasks_done"] += 1
            if d.get("outcome"):
                self.event("Task done", "done", d["outcome"])
                self.cloud.post("progress", "Task done", d["outcome"], {"tasks_done": a["tasks_done"]})
        if action == "wait":
            a["last_action"] = f"{self.agent} is working"
            self.next_check_at = time.time() + 60
        elif action == "escalate":
            self.pause_auto(reason, d.get("question") or "")
        elif action == "done":
            auto = a
            text = self.stop_auto("Work session finished", d.get("outcome") or reason)
            self._task_finished(auto, d.get("outcome") or reason)
            if self.work_queue:
                self.next_check_at = time.time()
            else:
                self._session_over_mover()
            self.reply(text, inline_buttons(("Screen", "/screen")), loud=True)
        elif action == "send":
            if a["steps"] >= a["limit"]:
                self.pause_auto(f"Sent {a['limit']} messages. Check the work, then Resume to allow more.")
                return
            err = self.send_to_agent(message, who="ai")
            if err:
                a["failures"] += 1
                a["last_action"] = f"Couldn't type, retrying: {err}"
                a.pop("decided_version", None)
                self.next_check_at = time.time() + 60
                if a["failures"] >= 5:
                    self.pause_auto(f"Couldn't type into {self.agent}: {err}")
                return
            a["steps"] += 1
            a["history"].append(f"AI: {message}")
            a["last_message"] = message
            a["last_action"] = reason or "Sent the next step"
            self.log.write("auto_send", message, reason=reason)
            self.event(f"AI -> {self.agent}", "auto", message)
            self.next_check_at = time.time() + 45
            self.cloud.post("feed", f"AI -> {self.agent}", message, {"kind": "auto", "reason": reason})
            self.update_panel()

    # ================================================================ work queue
    def queue_work(self, goal: str, task: str, source: str = "", ref: dict | None = None):
        self.work_queue.append({"goal": goal, "task": task or goal, "source": source,
                                "ref": ref or {}})
        self.event("Queued for the agent", "work", f"{goal}" + (f"  (from {source})" if source else ""))
        self.last_status = None
        if not self.auto:
            self.next_check_at = min(self.next_check_at or time.time(), time.time() + 2)
        self.update_panel()

    def _start_next_work(self):
        if self.auto or not self.work_queue:
            return
        w = self.work_queue.pop(0)
        self.start_auto(w["goal"], source=w.get("source", ""), first_message=w["task"])
        if self.auto:
            self.auto["ref"] = w.get("ref", {})

    def _task_finished(self, auto: dict, outcome: str):
        """A task from a person is done: remember it and offer to tell them."""
        ref = auto.get("ref") or {}
        if ref.get("task_title"):
            self.mem.set_status("task", ref["task_title"], "done")
        if ref.get("sender"):
            sender = ref["sender"]
            self.add_inbox("reply", f"Tell {sender} it's done?",
                           f"Done: {outcome}",
                           actions=[("reply", "Send in " + ref.get("app", "chat")),
                                    ("dismiss", "Not now")],
                           data={**ref, "reply": f"Hi {sender.split()[0]}, done: {outcome}"})

    # ================================================================ duties
    def duty_save(self, d: dict) -> dict:
        d = dict(d)
        d["id"] = d.get("id") or uuid.uuid4().hex[:8]
        d["name"] = (d.get("name") or "Duty").strip()[:60]
        d["instruction"] = (d.get("instruction") or "").strip()[:2000]
        d["window"] = (d.get("window") or "").strip()[:120]
        d["app"] = (d.get("app") or d["window"].split("|")[-1].strip() or "the screen")[:40]
        d["mode"] = "messages" if d.get("mode") != "general" else "general"
        try:
            d["every"] = min(1440, max(1, int(d.get("every") or 5)))
        except (TypeError, ValueError):
            d["every"] = 5
        d["enabled"] = bool(d.get("enabled", True))
        for i, old in enumerate(self.s["duties"]):
            if old["id"] == d["id"]:
                d["last_run"] = old.get("last_run", 0)
                d["last_note"] = old.get("last_note", "")
                d["baseline"] = old.get("baseline", False) and old.get("window") == d["window"]
                self.s["duties"][i] = d
                break
        else:
            d.update(last_run=0, last_note="", baseline=False)
            self.s["duties"].append(d)
        self.persist()
        self.event(f"Duty saved: {d['name']}", "duty")
        return d

    def duty_delete(self, duty_id: str):
        self.s["duties"] = [d for d in self.s["duties"] if d["id"] != duty_id]
        self.persist()

    def duty_toggle(self, duty_id: str, on: bool):
        for d in self.s["duties"]:
            if d["id"] == duty_id:
                d["enabled"] = bool(on)
                if on:
                    d["last_run"] = 0
        self.persist()

    def _duty(self, duty_id: str) -> dict | None:
        return next((d for d in self.s["duties"] if d["id"] == duty_id), None)

    def run_duty(self, duty_id: str):
        d = self._duty(duty_id)
        if not d or duty_id in self.duty_running:
            return
        self.duty_running.add(duty_id)
        d["last_run"] = time.time()
        where = f'the "{d["app"]}" app window' if d["window"] else "the user's whole screen"
        agent = self.agent

        def work():
            img, text, _ = self._look(d["window"])
            if not self._changed(f"duty:{duty_id}", img, text) and d.get("baseline"):
                self._count(False)
                return img, None  # same screen as last time: nothing new to read
            self._count(True)
            if d["mode"] == "general":
                return img, self.ai.ask_json(P.with_text(P.GENERAL_DUTY_PROMPT.format(
                    where=where, instruction=d["instruction"], agent=agent), text), img, "smart")
            return img, self.ai.ask_json(P.with_text(P.READ_MESSAGES_PROMPT.format(
                where=where, instruction=d["instruction"]), text, 6000), img, "smart")

        def fail(e):
            self.duty_running.discard(duty_id)
            d["last_note"] = f"Failed: {e}"[:160]
            self.persist()
            self.event(f"Duty failed: {d['name']}", "error", e)

        self.bg(work, lambda res: self._on_duty(duty_id, *res), fail)

    def _on_duty(self, duty_id: str, img, r: dict):
        self.duty_running.discard(duty_id)
        d = self._duty(duty_id)
        if not d:
            return
        if r is None:
            d["last_note"] = f"No change since {time.strftime('%H:%M', time.localtime(d.get('changed_at', time.time())))}"
            return
        d["changed_at"] = time.time()
        d["last_note"] = str(r.get("note", ""))[:160]
        self.log.write("duty", f"{d['name']}: {d['last_note']}")
        if d["mode"] == "general":
            self._on_general_duty(d, r)
            self.persist()
            return

        self.mem.ingest(r.get("facts") or {})
        new = []
        for m in r.get("messages") or []:
            if not isinstance(m, dict):
                continue
            sender, text = str(m.get("sender", "")).strip(), str(m.get("text", "")).strip()
            if not sender or not text or self.mem.has_message(sender, text):
                continue
            msg_id = self.mem.add_message(sender, text, d["app"])
            new.append((sender, text, msg_id))
        first_run = not d.get("baseline")
        d["baseline"] = True
        self.persist()
        if first_run:
            # Don't act on the chat history already on screen, only on what arrives next.
            self.event(f"Duty ready: {d['name']}", "duty",
                       f"Remembered {len(new)} message(s) already on screen. New ones will be handled.")
            return
        self.event(f"Duty ran: {d['name']}", "duty",
                   f"{len(new)} new message(s). {d['last_note']}" if new else d["last_note"])
        for sender, text, msg_id in new[-5:]:  # cap per run
            self.log.write("message", f"{sender}: {text}", app=d["app"])
            self._handle_message(d, sender, text)

    def _on_general_duty(self, d: dict, r: dict):
        action, text = r.get("action"), str(r.get("text", "")).strip()
        if action == "notify" and text and text != d.get("last_text"):
            d["last_text"] = text
            self.event(d["name"], "duty", text)
            self.reply(f"<b>{esc(d['name'])}</b>\n<blockquote>{esc(text)}</blockquote>", loud=True)
        elif action == "work" and text and text != d.get("last_text"):
            d["last_text"] = text
            self.queue_work(text, text, source=f"duty {d['name']}")
        else:
            self.event(f"Duty ran: {d['name']}", "duty", d["last_note"])

    # ================================================================ people & messages
    def person(self, sender: str) -> dict | None:
        sw = _words(sender)
        for p in self.s["people"]:
            pw = _words(p.get("name", ""))
            # "Alex" matches "Alex Kim"; every word of the saved name must appear.
            if pw and all(w in sw for w in pw):
                return p
        return None

    def person_save(self, p: dict):
        name = (p.get("name") or "").strip()[:80]
        if not name:
            return
        entry = {"name": name, "trusted": bool(p.get("trusted")), "note": (p.get("note") or "")[:300]}
        self.s["people"] = [x for x in self.s["people"]
                            if x["name"].lower() != (p.get("old_name") or name).lower()]
        self.s["people"].append(entry)
        self.s["people"].sort(key=lambda x: (not x["trusted"], x["name"].lower()))
        self.persist()
        self.event(f"{name}: {'trusted' if entry['trusted'] else 'ask first'}", "people")

    def person_delete(self, name: str):
        self.s["people"] = [x for x in self.s["people"] if x["name"].lower() != name.lower()]
        self.persist()

    def _handle_message(self, d: dict, sender: str, text: str):
        p = self.person(sender)
        trusted = bool(p and p.get("trusted"))
        context = self.mem.context_for([sender], text, limit=20)
        agent, title = self.agent, self.agent_title
        prompt = P.HANDLE_MESSAGE_PROMPT.format(
            agent=agent, instruction=d["instruction"], app=d["app"], sender=sender,
            trust="someone the user trusts" if trusted else "NOT on the user's trusted list",
            text=text, context=context)

        def work():
            try:
                img = grab(title)
            except WindowMissing:
                img = grab(d["window"])  # the agent isn't open; decide from the chat alone
            return self.ai.ask_json(prompt, img, "smart")

        def done(r):
            self._on_message_decision(d, sender, text, trusted, r)

        def fail(e):
            self.add_inbox("message", f"{sender} in {d['app']}", text,
                           actions=[("dismiss", "Dismiss")],
                           data={"sender": sender, "app": d["app"], "window": d["window"],
                                 "note": f"The AI couldn't read this: {e}"[:200]})

        self.bg(work, done, fail)

    def _on_message_decision(self, d, sender, text, trusted, r):
        action = r.get("action")
        task = str(r.get("task", "")).strip()
        reply = str(r.get("reply", "")).strip()
        summary = str(r.get("summary", "")).strip() or text[:100]
        reason = str(r.get("reason", "")).strip()
        ref = {"sender": sender, "app": d["app"], "window": d["window"], "task_title": summary}
        if summary:
            tid = self.mem.node("task", summary, status="new")
            self.mem.link(self.mem.node("person", sender), "requested", tid)

        if action == "ignore":
            self.event(f"{sender}: nothing to do", "message", f"{text[:120]}  ({reason})")
            return
        if trusted and action == "work" and task:
            self.log.write("handled", f"{sender}: {summary}", task=task)
            self.event(f"Working on {sender}'s request", "work", summary)
            self.queue_work(summary, task, source=f"{sender} via {d['app']}", ref=ref)
            self.reply(f"<b>Working on a request from {esc(sender)}</b>\n"
                       f"<blockquote>{esc(text[:600])}</blockquote>\n"
                       f"Sent to {esc(self.agent)} as:\n<blockquote>{esc(task[:600])}</blockquote>",
                       inline_buttons(("Stop autopilot", "/stop")))
            return

        # Everything else waits for you: untrusted senders, replies to people, unclear asks.
        actions = []
        if action == "work" and task:
            actions.append(("agent", f"Hand to {self.agent}"))
        if reply:
            actions.append(("reply", f"Reply in {d['app']}"))
        if not trusted:
            actions.append(("trust", f"Always trust {sender.split()[0]}"))
        actions.append(("dismiss", "Dismiss"))
        title = {"reply": f"Reply to {sender}?", "work": f"{sender} asks for work"}.get(
            action, f"{sender} needs you")
        self.add_inbox("message", title, text, actions=actions,
                       data={**ref, "task": task, "reply": reply, "summary": summary,
                             "note": reason, "trusted": trusted})

    # ================================================================ inbox
    def add_inbox(self, kind: str, title: str, body: str, actions, data=None, loud=True) -> int:
        iid = next(self.ids)
        item = {"id": iid, "kind": kind, "title": title, "body": body, "hm": _now_hm(),
                "actions": [{"id": a, "label": label} for a, label in actions],
                "data": data or {}, "busy": False, "error": ""}
        self.inbox[iid] = item
        self.log.write("inbox", f"{title}: {body[:200]}")
        self.event(title, "attention", body[:200])
        self.notify_ui("inbox", item)
        self._send_inbox_item(item, loud)
        self.update_panel()
        return iid

    def _send_inbox_item(self, item: dict, loud: bool = True):
        dt = item["data"]
        text = f"<b>{esc(item['title'])}</b>\n<blockquote>{esc(item['body'][:1500])}</blockquote>"
        if dt.get("task"):
            text += f"\n<b>Task for {esc(self.agent)}</b>\n<blockquote>{esc(dt['task'][:800])}</blockquote>"
        if dt.get("reply") and item["kind"] == "message":
            text += f"\n<b>Suggested reply</b>\n<blockquote>{esc(dt['reply'][:800])}</blockquote>"
        if dt.get("note"):
            text += f"\n<i>{esc(dt['note'])}</i>"
        btns = [(a["label"], f"/act {item['id']} {a['id']}") for a in item["actions"]]
        rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        self.reply(text, inline_rows(*rows), loud=loud)

    def inbox_act(self, iid: int, action: str, text: str | None = None) -> str:
        item = self.inbox.get(int(iid))
        if not item:
            return "That item is gone"
        dt = item["data"]
        if text is not None and text.strip():
            if action == "agent" or (action == "send" and item["kind"] == "draft"):
                dt["task"] = text.strip()
                if item["kind"] == "draft":
                    item["body"] = text.strip()
            elif action == "reply":
                dt["reply"] = text.strip()
        if action == "dismiss":
            self._close_item(item, "Dismissed")
            return "Dismissed"
        if item["kind"] == "session":
            if action == "stop_session":
                self.inbox.pop(item["id"], None)
                self.user_stop_auto()
                return "Session stopped"
            if action in ("allow", "deny"):
                msg = ("Yes, go ahead." if action == "allow" else
                       "No, don't do that. Skip it and continue with the rest of the work.")
                err = self.send_to_agent(msg, who="ai")
                if err:
                    item["error"] = err
                    return err
                if self.auto:
                    self.auto["history"].append(f"User ({'allowed' if action == 'allow' else 'refused'}): "
                                                f"{dt.get('question', '')}")
                self.inbox.pop(item["id"], None)
                self.resume_auto()
                return "Allowed" if action == "allow" else "Refused"
        if action == "press" and item["kind"] == "press":
            from .uia import press
            hwnd = find_window(dt.get("window", ""))
            if not hwnd:
                return "That window is closed now"
            ok, info = press(hwnd, dt.get("button", ""))
            if not ok:
                item["error"] = info
                return info
            self._close_item(item, f"Pressed {info}")
            return f"Pressed {info}"
        if action == "type" and item["kind"] == "type":
            e = type_into_window(dt.get("window", ""), item["body"])
            if e:
                item["error"] = e
                return e
            self.log.write("reply_sent", f"typed into {dt.get('window')}: {item['body'][:200]}")
            self._close_item(item, f"Typed into {dt.get('window')}")
            return "Typed"
        if action == "create_duty" and item["kind"] == "suggest":
            d = self.duty_save({**(dt.get("duty") or {}), "enabled": True})
            self._close_item(item, "Duty created")
            return f"Duty created: {d.get('name', '') if isinstance(d, dict) else ''}"
        if action == "send" and item["kind"] == "draft":
            err = self.send_to_agent(item["body"])
            if err:
                item["error"] = err
                return err
            self._close_item(item, f"Sent to {self.agent}")
            self.reply_after_check = bool(self.tg_token)
            return "Sent"
        if action == "agent":
            task = dt.get("task") or item["body"]
            self.queue_work(dt.get("summary") or task[:100], task,
                            source=f"{dt.get('sender', 'you')} via {dt.get('app', 'NoTouch')}",
                            ref=dt)
            self._close_item(item, f"Handed to {self.agent}")
            return "Queued"
        if action == "trust":
            sender = dt.get("sender", "")
            first = sender.split()[0] if sender else ""
            if first:
                self.person_save({"name": first, "trusted": True})
            item["actions"] = [a for a in item["actions"] if a["id"] != "trust"]
            return f"{first} is now trusted"
        if action == "reply":
            reply = dt.get("reply", "").strip()
            if not reply:
                return "No reply text"
            item["busy"] = True
            self._send_reply(item)
            return "Sending..."
        return "Unknown action"

    def _send_reply(self, item: dict):
        """Type a reply into the chat app, but only after checking the right chat is open."""
        dt = item["data"]
        window, sender, reply = dt.get("window", ""), dt.get("sender", ""), dt["reply"]
        where = f'the "{dt.get("app", "chat")}" app window'

        def work():
            if not window:
                raise RuntimeError("This duty reads the whole screen, so NoTouch doesn't know "
                                   "which app to reply in. Reply yourself.")
            img = grab(window)
            r = self.ai.ask_json(P.CHAT_CHECK_PROMPT.format(where=where, sender=sender), img, "fast")
            if r.get("ok") is not True:
                raise RuntimeError(f"Open the chat with {sender} first, then try again. "
                                   f"({r.get('why', 'a different chat is open')})")
            err = type_into_window(window, reply)
            if err:
                raise RuntimeError(err)

        def done(_):
            self.log.write("reply_sent", f"to {sender}: {reply}")
            self.mem.add_message("Me", f"(to {sender}) {reply}", dt.get("app", ""))
            self._close_item(item, f"Replied to {sender}")

        def fail(e):
            item["busy"] = False
            item["error"] = e
            self.event("Reply not sent", "error", e)
            self.reply(f"<b>Reply not sent</b>\n{esc(e)}",
                       inline_buttons(("Try again", f"/act {item['id']} reply"),
                                      ("Dismiss", f"/act {item['id']} dismiss")))

        self.bg(work, done, fail)

    def _close_item(self, item: dict, outcome: str):
        self.inbox.pop(item["id"], None)
        self.event(outcome, "done", item["title"])
        self.update_panel()

    # ================================================================ AI provider
    def select_provider(self, pid: str):
        if pid in PROVIDERS:
            self.s["ai_provider"] = pid
            self.persist()
            self.log.write("ai", PROVIDERS[pid].name)
            self.event(f"AI: {PROVIDERS[pid].name}", "settings")

    def set_models(self, pid: str, fast: str, smart: str):
        self.s.setdefault("ai_models", {})[pid] = {"fast": fast.strip(), "smart": smart.strip()}
        self.persist()

    def set_key(self, pid: str, key: str):
        prov = PROVIDERS[pid](self.s)
        if prov.key_name:
            prov.set_key(key)
            self.persist()

    # ================================================================ Telegram
    def reply(self, html_text: str, markup: dict | None = None, loud: bool = False, cloud: bool = True):
        """Tell the user: web panel (if linked) and Telegram (if connected)."""
        if cloud and getattr(self, "cloud", None):
            plain = _html.unescape(re.sub(r"<[^>]+>", "", html_text)).strip()
            title, _, body = plain.partition("\n")
            self.cloud.post("alert" if loud else "feed", title.strip(), body.strip(),
                            {"loud": loud})
        token, chat = self.tg_token, self.s.get("telegram_chat_id")
        if not (token and chat):
            return

        def run():
            telegram_send(token, chat, html_text, markup, silent=not loud)

        threading.Thread(target=run, daemon=True).start()

    def notify(self, html_text: str, toast: str, markup=None):
        if self.cb_id:
            self.cb_text = toast
        elif html_text:
            self.reply(html_text, markup)

    def telegram_connect(self, token: str):
        token = token.strip()

        def work():
            chat_id, name = telegram_find_chat(token)
            me = telegram_api(token, "getMe").get("result", {})
            err = telegram_send(token, chat_id, "<b>NoTouch connected</b>\nAlerts and your inbox "
                                "will arrive here. Use the pinned panel, or send /help.", MAIN_KEYBOARD)
            if err:
                raise RuntimeError(err)
            return chat_id, me.get("username", "")

        def done(res):
            set_secret(self.s, "telegram_token", token)
            self.tg_token = token
            self.s["telegram_chat_id"], self.tg_bot_name = res
            self.s["panel_msg_id"] = None
            self.persist()
            self.event("Telegram connected", "settings", f"@{res[1]}")
            self.notify_ui("telegram", {"ok": True})
            self.send_panel()

        def fail(e):
            self.event("Telegram didn't connect", "error", e)
            self.notify_ui("telegram", {"ok": False, "error": e})

        self.bg(work, done, fail)

    def telegram_disconnect(self):
        set_secret(self.s, "telegram_token", "")
        self.tg_token = ""
        self.s["telegram_chat_id"] = ""
        self.s["panel_msg_id"] = None
        self.persist()
        self.event("Telegram disconnected", "settings")

    def update_panel(self):
        if not self._panel_due:
            self._panel_due = time.time() + 0.5

    def panel_content(self):
        watch = f"On, every {self.s.get('watch_minutes', 5)} min" if self.s.get("watch_enabled") else "Off"
        agent = "Not checked yet"
        if self.last_result:
            agent = f"{STATUS_LABELS.get(self.last_result['status'], '?')}, {self.last_result['at']}"
        auto = "Off"
        if self.auto:
            auto = f"{'Paused' if self.auto['paused'] else 'On'}, {self.auto['steps']}/{self.auto['limit']} sent"
        duties = [d for d in self.s["duties"] if d.get("enabled")]
        rows = [(self.agent[:12], agent), ("Autopilot", auto), ("Queue", str(len(self.work_queue))),
                ("Inbox", f"{len(self.inbox)} waiting"), ("Duties", f"{len(duties)} on"),
                ("Mouse mover", "On" if self.mover_on else "Off"), ("Auto checks", watch)]
        table = "\n".join(f"{k:<12} {v}" for k, v in rows)
        text = f"<b>NoTouch</b>\n<pre>{esc(table)}</pre>"
        if self.last_result:
            text += f"\n<blockquote>{esc(self.last_result['summary'])}</blockquote>"
        if self.auto:
            text += f"\n<b>Goal</b>  {esc(self.auto['goal'])}"
        text += f"\n<i>Updated {_now_hm()}</i>"
        buttons = [[("Refresh", "/refresh"), ("Check", "/check"), ("Screen", "/screen")]]
        if self.inbox:
            buttons.append([(f"Inbox ({len(self.inbox)})", "/inbox")])
        if self.auto:
            buttons.append([("Resume autopilot", "/resume"), ("Stop autopilot", "/stop")]
                           if self.auto["paused"] else [("Stop autopilot", "/stop")])
        buttons.append([("Mover off" if self.mover_on else "Mover on", "/off" if self.mover_on else "/on"),
                        ("Checks off" if self.s.get("watch_enabled") else "Checks on",
                         "/watchoff" if self.s.get("watch_enabled") else "/watchon")])
        return text, inline_rows(*buttons)

    def _edit_panel(self):
        token, chat, msg_id = self.tg_token, self.s.get("telegram_chat_id"), self.s.get("panel_msg_id")
        if not (token and chat and msg_id):
            return
        text, markup = self.panel_content()

        def work():
            try:
                telegram_api(token, "editMessageText", {
                    "chat_id": chat, "message_id": msg_id, "text": text, "parse_mode": "HTML",
                    "reply_markup": markup, "link_preview_options": {"is_disabled": True}})
            except Exception as e:  # noqa: BLE001
                if "not found" in str(e) or "can't be edited" in str(e):
                    return "gone"
            return None

        def done(res):
            if res == "gone" and self.s.get("panel_msg_id") == msg_id:
                self.s["panel_msg_id"] = None
                self.persist()

        self.bg(work, done)

    def send_panel(self):
        token, chat, old = self.tg_token, self.s.get("telegram_chat_id"), self.s.get("panel_msg_id")
        if not (token and chat):
            return
        text, markup = self.panel_content()

        def work():
            if old:
                try:
                    telegram_api(token, "deleteMessage", {"chat_id": chat, "message_id": old})
                except Exception:  # noqa: BLE001
                    pass
            msg = telegram_api(token, "sendMessage", {
                "chat_id": chat, "text": text, "parse_mode": "HTML", "reply_markup": markup,
                "disable_notification": True, "link_preview_options": {"is_disabled": True}})["result"]
            try:
                telegram_api(token, "unpinAllChatMessages", {"chat_id": chat})
                telegram_api(token, "pinChatMessage", {"chat_id": chat, "message_id": msg["message_id"],
                                                       "disable_notification": True})
            except Exception:  # noqa: BLE001
                pass
            return msg["message_id"]

        def done(mid):
            self.s["panel_msg_id"] = mid
            self.persist()

        self.bg(work, done)

    def send_screen(self):
        token, chat, title, agent = self.tg_token, self.s.get("telegram_chat_id"), self.agent_title, self.agent

        def run():
            try:
                telegram_send_photo(token, chat, grab(title),
                                    f"<b>{esc(agent)}</b>  <i>{_now_hm()}</i>")
            except Exception as e:  # noqa: BLE001
                telegram_send(token, chat, f"<b>Couldn't capture {esc(agent)}</b>\n{esc(e)}", silent=True)

        threading.Thread(target=run, daemon=True).start()

    def send_log_file(self, day: str):
        token, chat, path = self.tg_token, self.s.get("telegram_chat_id"), LOG_DIR / f"{day}.txt"

        def run():
            try:
                if not path.exists():
                    raise RuntimeError("Nothing has been logged on this day.")
                telegram_send_document(token, chat, path, f"<b>NoTouch activity log</b>  {esc(day)}")
            except Exception as e:  # noqa: BLE001
                telegram_send(token, chat, f"<b>Couldn't send the log</b>\n{esc(e)}", silent=True)

        threading.Thread(target=run, daemon=True).start()

    def _maybe_daily_report(self):
        when = self.s.get("report_time", "19:00")
        today = time.strftime("%Y-%m-%d")
        if (when == "off" or self.s.get("last_report_date") == today
                or _now_hm() < when or not self.s.get("telegram_chat_id")):
            return
        self.s["last_report_date"] = today
        self.persist()
        self.reply(build_report(today), inline_buttons(("Send log file", "/logfile")), loud=True)

    def _telegram_loop(self):
        active = None
        while not self.stopped:
            token, chat = self.tg_token, self.s.get("telegram_chat_id")
            if not (token and chat):
                time.sleep(3)
                continue
            try:
                if token != active:
                    old = telegram_api(token, "getUpdates", {"offset": -1}).get("result", [])
                    self.tg_offset = old[-1]["update_id"] + 1 if old else None
                    for method, payload in (("setMyCommands", {"commands": BOT_COMMANDS}),
                                            ("setMyShortDescription", {"short_description": BOT_SHORT_DESCRIPTION}),
                                            ("setMyDescription", {"description": BOT_DESCRIPTION})):
                        try:
                            telegram_api(token, method, payload)
                        except Exception:  # noqa: BLE001
                            pass
                    try:
                        self.tg_bot_name = telegram_api(token, "getMe")["result"].get("username", "")
                    except Exception:  # noqa: BLE001
                        pass
                    active = token
                payload = {"timeout": 25, "allowed_updates": ["message", "callback_query"]}
                if self.tg_offset is not None:
                    payload["offset"] = self.tg_offset
                for upd in telegram_api(token, "getUpdates", payload, timeout=40)["result"]:
                    self.tg_offset = upd["update_id"] + 1
                    if "callback_query" in upd:
                        cq = upd["callback_query"]
                        msg = cq.get("message") or {}
                        if str(msg.get("chat", {}).get("id")) != str(chat):
                            continue  # only you can control NoTouch
                        self.do(self._tg_command, cq.get("data", ""), cq["id"],
                                (chat, msg.get("message_id")))
                        continue
                    msg = upd.get("message") or {}
                    if str(msg.get("chat", {}).get("id")) != str(chat):
                        continue
                    text = (msg.get("text") or "").strip()
                    if text:
                        self.do(self._tg_command, text, None, None)
            except Exception:  # noqa: BLE001
                time.sleep(5)

    def _tg_command(self, text: str, cb_id, button_msg):
        self.cb_id, self.cb_text = cb_id, None
        try:
            self._handle_command(text, button_msg)
        finally:
            if self.cb_id:
                payload = {"callback_query_id": self.cb_id}
                if self.cb_text:
                    payload["text"] = self.cb_text[:190]
                token = self.tg_token
                threading.Thread(target=lambda: telegram_api(token, "answerCallbackQuery", payload),
                                 daemon=True).start()
            self.cb_id = self.cb_text = None

    def _clear_buttons(self, button_msg):
        if not button_msg or button_msg[1] == self.s.get("panel_msg_id"):
            return
        token = self.tg_token
        threading.Thread(target=lambda: telegram_api(token, "editMessageReplyMarkup", {
            "chat_id": button_msg[0], "message_id": button_msg[1],
            "reply_markup": {"inline_keyboard": []}}), daemon=True).start()

    def _handle_command(self, text: str, button_msg=None):
        text = BUTTON_COMMANDS.get(text.strip().lower(), text.strip())
        if not text.startswith("/"):
            text = "/ask " + text
        cmd, _, arg = text.partition(" ")
        cmd, arg = cmd.lower().split("@")[0], arg.strip()

        if cmd == "/start":
            self.reply(HELP_HTML, MAIN_KEYBOARD)
            self.send_panel()
        elif cmd == "/help":
            self.reply(HELP_HTML, MAIN_KEYBOARD)
        elif cmd in ("/panel", "/status"):
            self.send_panel()
        elif cmd == "/refresh":
            self.notify("", "Updated")
            self.update_panel()
        elif cmd == "/screen":
            self.notify("", "Sending the agent window...")
            self.send_screen()
        elif cmd == "/on":
            self.set_mover(True, "from Telegram")
            self.notify("<b>Mouse mover on</b>", "Mouse mover on")
        elif cmd == "/off":
            self.set_mover(False, "from Telegram")
            self.notify("<b>Mouse mover off</b>", "Mouse mover off")
        elif cmd == "/check":
            self.notify("<i>Checking...</i>", "Checking...")
            self.start_check(reply=not self.cb_id, force=True)
        elif cmd == "/watchon":
            self.set_setting("watch_enabled", True)
            self.reply_after_check = not self.cb_id
            self.notify(f"<b>Automatic checks on</b>\nEvery {self.s['watch_minutes']} min.",
                        "Automatic checks on")
        elif cmd == "/watchoff":
            self.set_setting("watch_enabled", False)
            self.notify("<b>Automatic checks off</b>", "Automatic checks off")
        elif cmd == "/send":
            if arg:
                self.user_send(arg)
            else:
                self.reply("<b>Usage</b>\n<code>/send your exact text</code>")
        elif cmd == "/ask":
            if not arg:
                self.reply("<b>Usage</b>\nJust type what you want.")
            else:
                self.brain.ask(arg, "telegram")
        elif cmd == "/draft":
            if not arg:
                self.reply("<b>Usage</b>\n<code>/draft what the agent should be told</code>")
            elif self.drafting:
                self.reply("<i>A draft is already being written.</i>")
            else:
                self.draft(arg)
        elif cmd == "/auto":
            if not arg:
                self.reply("<b>Usage</b>\n<code>/auto your goal</code>")
            elif self.auto:
                self.reply(f"<b>Autopilot is already running</b>\n<blockquote>{esc(self.auto['goal'])}"
                           "</blockquote>\nStop it first.", inline_buttons(("Stop autopilot", "/stop")))
            else:
                m = re.match(r"(\d+)\s*(?:m|min|mins|minutes)?\s+(.+)", arg, re.S)
                if m:
                    self.start_session(m.group(2), int(m.group(1)), "you via Telegram")
                else:
                    self.start_session(arg, None, "you via Telegram")
        elif cmd == "/stop":
            self._clear_buttons(button_msg)
            if not self.auto:
                self.notify("Autopilot isn't running.", "Autopilot isn't running")
            else:
                steps = self.auto["steps"]
                self.notify(self.stop_auto(), f"Autopilot stopped after {steps} message(s)")
        elif cmd == "/resume":
            self._clear_buttons(button_msg)
            if self.resume_auto():
                self.notify(f"<b>Autopilot resumed</b>\n<blockquote>{esc(self.auto['goal'])}</blockquote>",
                            "Autopilot resumed", inline_buttons(("Stop autopilot", "/stop")))
            else:
                self.notify("Autopilot isn't paused.", "Autopilot isn't paused")
        elif cmd == "/ack":
            self._clear_buttons(button_msg)
            n = self.ack_alert(int(arg)) if arg.isdigit() else self.ack_alert()
            self.notify("<b>Alert cleared</b>" if n else "No active alert.", "Got it" if n else "No active alert")
        elif cmd == "/inbox":
            if not self.inbox:
                self.notify("<b>Inbox empty</b>\nNothing is waiting for you.", "Inbox empty")
            else:
                self.notify("", f"{len(self.inbox)} waiting")
                for item in sorted(self.inbox.values(), key=lambda i: i["id"]):
                    self._send_inbox_item(item, loud=False)
        elif cmd == "/act":
            parts = arg.split()
            if len(parts) == 2 and parts[0].isdigit():
                result = self.inbox_act(int(parts[0]), parts[1])
                if result != "That item is gone" and parts[1] != "trust" and result != "Sending...":
                    self._clear_buttons(button_msg)
                if result == "That item is gone":
                    self._clear_buttons(button_msg)
                self.notify(esc(result), result)
        elif cmd == "/duties":
            if not self.s["duties"]:
                self.reply("<b>No duties yet</b>\nAdd them in the NoTouch app on your PC.")
            else:
                lines, rows = [], []
                for d in self.s["duties"]:
                    lines.append(f"<b>{esc(d['name'])}</b>  every {d['every']} min, "
                                 f"{'on' if d.get('enabled') else 'off'}\n"
                                 f"<i>{esc(d.get('last_note') or 'Not run yet')}</i>")
                    rows.append([(f"Run {d['name'][:20]}", f"/runduty {d['id']}"),
                                 ("Turn off" if d.get("enabled") else "Turn on",
                                  f"/dutytoggle {d['id']}")])
                self.reply("\n\n".join(lines), inline_rows(*rows))
        elif cmd == "/runduty":
            self.run_duty(arg)
            self.notify("<i>Running the duty...</i>", "Running the duty...")
        elif cmd == "/dutytoggle":
            d = self._duty(arg)
            if d:
                self.duty_toggle(arg, not d.get("enabled"))
                self.notify(f"{esc(d['name'])} {'on' if d['enabled'] else 'off'}",
                            f"{d['name']} {'on' if d['enabled'] else 'off'}")
        elif cmd == "/report":
            self.notify("", "Building today's report...")
            self.reply(build_report(time.strftime("%Y-%m-%d")),
                       inline_buttons(("Send log file", "/logfile")))
        elif cmd == "/logfile":
            self.notify("", "Sending the log file...")
            self.send_log_file(time.strftime("%Y-%m-%d"))
        elif cmd == "/reporttime":
            value = arg.lower()
            if value == "off" or re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
                self.set_setting("report_time", value)
                self.reply("<b>Daily report off</b>" if value == "off" else f"<b>Daily report at {value}</b>")
            else:
                self.reply("<b>Usage</b>\n<code>/reporttime 19:00</code> or <code>/reporttime off</code>")
        elif cmd in ("/yes", "/no"):  # buttons on messages from the old version
            self._clear_buttons(button_msg)
            self.notify("That draft is no longer active.", "No longer active")
        else:
            self.reply("Unknown command. Send /help to see what you can do.")

    # ================================================================ emergency alerts
    def _alert_loop(self):
        """Watch for call pop-ups and notifications (UI Automation, no AI, no screenshots)."""
        while not self.stopped:
            time.sleep(ALERT_SCAN_SECONDS)
            if not self.s.get("alerts_enabled", True):
                continue
            try:
                found = uia.scan_alerts()
            except Exception:  # noqa: BLE001
                continue
            now = time.time()
            for a in found:
                key = f"{a['app']}|{a['text']}"
                if now - self._alert_seen.get(key, 0) < 600:
                    continue  # the same pop-up is still on screen
                self._alert_seen[key] = now
                self.do(self._on_os_alert, a)
            if len(self._alert_seen) > 300:
                self._alert_seen = {k: v for k, v in self._alert_seen.items() if now - v < 600}

    def _alert_reason(self, a: dict) -> str:
        """Why this notification is urgent, or "" if it isn't."""
        if a["kind"] in ("call", "meeting"):
            return ALERT_LABELS[a["kind"]]
        low = a["text"].lower()
        words = [w.strip() for w in self.s.get("alert_keywords", "").split(",") if w.strip()]
        hit = next((w for w in words if w.lower() in low), None)
        if hit:
            return f'Urgent message ("{hit}")'
        sender = a["text"].split(",")[0] if "," in a["text"] else ""
        p = self.person(sender) if sender else None
        if p and p.get("trusted") and self.s.get("alert_trusted", True):
            return f"Message from {sender}"
        return ""

    def _on_os_alert(self, a: dict, test: bool = False):
        if "notouch" in a["app"].lower() and not test:
            return
        reason = self._alert_reason(a)
        if not reason:
            return
        idle = idle_seconds()
        self.log.write("alert", f"{reason} - {a['app']}: {a['text']}", alert=a["kind"])
        self.event(reason, "emergency", f"{a['app']}: {a['text']}")
        if self.s.get("alert_only_away", True) and idle < 60 and not test:
            return  # you're at the PC and can see it yourself
        aid = next(self.ids)
        self.alerts[aid] = {"id": aid, "title": reason, "app": a["app"], "text": a["text"],
                            "hm": _now_hm(), "sent": 0, "next": 0, "kind": a["kind"], "test": test, "away": idle >= 60}
        self.notify_ui("emergency", self.alerts[aid])
        self._alert_tick(time.time())

    def _alert_tick(self, now: float):
        if not self.alerts:
            return
        if idle_seconds() < 15:  # you're back at the PC
            for aid in [k for k, a in self.alerts.items() if a.get("away") and not a.get("test")]:
                self.ack_alert(aid, quiet=True)
        repeats = int(self.s.get("alert_repeats", 3))
        for a in list(self.alerts.values()):
            reps = 1 if a.get("test") else repeats
            if now < a["next"]:
                continue
            if a["sent"] >= reps:
                self.alerts.pop(a["id"], None)
                continue
            a["sent"] += 1
            a["next"] = now + (20 if a["kind"] == "call" else 45)
            head = a["title"] if a["sent"] == 1 else f"Still waiting: {a['title']}"
            mins = int(idle_seconds() // 60)
            self.reply(f"<b>{esc(head.upper() if a['kind'] == 'call' else head)}</b>  {esc(a['app'])}\n"
                       f"<blockquote>{esc(a['text'])}</blockquote>\n"
                       + ("<i>This is a test alert.</i>" if a.get("test") else f"<i>Your PC has been idle for {mins} min. ({a['sent']}/{repeats})</i>"),
                       inline_buttons(("Got it", f"/ack {a['id']}")), loud=True)

    def ack_alert(self, aid: int | None = None, quiet: bool = False) -> int:
        ids = [aid] if aid else list(self.alerts)
        n = 0
        for i in ids:
            if self.alerts.pop(i, None):
                n += 1
        if n and not quiet:
            self.event("Alert cleared", "done")
        return n

    def test_alert(self):
        self._on_os_alert({"app": "NoTouch test", "text": "Alex Kim, Incoming call", "kind": "call"}, test=True)

    def open_logs(self):
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        open_path(LOG_DIR)
