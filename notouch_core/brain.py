"""The agent you talk to: turns a plain-language request into actions on the PC.

Each request runs as a short loop: the AI picks one action, NoTouch does it and feeds the result
back, until the AI replies. Anything that reaches other people (typing outside the agent app,
pressing send/delete-type buttons) goes to the inbox for the user's OK first.
"""

import json
import queue
import threading
import time
import traceback

from PIL import Image

from . import apps, uia
from . import prompts as P
from .osapi import IS_MAC, WindowMissing, find_window, list_windows

MAX_STEPS = 10
_BLANK = Image.new("RGB", (64, 64), "white")


class Brain:
    def __init__(self, engine):
        self.e = engine
        self.jobs: queue.Queue = queue.Queue()
        self.busy = False
        self.step = ""
        self.task = ""
        self.e.s.setdefault("chat", [])
        self.e.s.setdefault("ask_log", [])
        self.e.s.setdefault("patterns", [])
        threading.Thread(target=self._worker, daemon=True, name="brain").start()

    # ------------------------------------------------------------ public
    def ask(self, text: str, source: str = "panel"):
        text = text.strip()
        if not text:
            return
        self.e.chat("you", text)
        self.jobs.put((text, source))

    def state(self) -> dict:
        return {"busy": self.busy, "step": self.step, "task": self.task,
                "waiting": self.jobs.qsize()}

    # ------------------------------------------------------------ worker
    def _worker(self):
        while not self.e.stopped:
            try:
                text, source = self.jobs.get(timeout=1)
            except queue.Empty:
                continue
            self.busy, self.task, self.step = True, text, "Thinking"
            self.e.changed()
            try:
                answer = self._run(text)
            except Exception as ex:  # noqa: BLE001
                traceback.print_exc()
                answer = f"Something went wrong: {ex}"
            self.busy, self.task, self.step = False, "", ""
            self.e.chat("agent", answer, source=source)
            self._log_request(text)
            self.e.changed()

    def _call(self, fn, *args):
        """Run fn on the engine thread and wait for its result."""
        box, done = {}, threading.Event()

        def run():
            try:
                box["r"] = fn(*args)
            except Exception as ex:  # noqa: BLE001
                box["r"] = f"Failed: {ex}"
            done.set()
        self.e.do(run)
        done.wait(60)
        return box.get("r")

    def _context(self, text: str) -> dict:
        e = self.e
        sess = e.auto
        session = "none"
        if sess:
            left = ""
            if sess.get("until"):
                left = f", {max(0, int((sess['until'] - time.time()) / 60))} min left"
            session = (f"{'paused (' + sess.get('reason', '') + ')' if sess['paused'] else 'running'}{left}: "
                       f"{sess['goal'][:300]}")
        last = e.last_result or {}
        status = f"{last.get('status') or 'not checked'} - {last.get('summary', '')}"[:200]
        wins = [w for w in list_windows() if "notouch" not in w.lower()][:30]
        app_names = [a["name"] for a in apps.installed_apps()][:120]
        duties = "; ".join(f"{d['name']} (every {d['every']} min, {'on' if d.get('enabled') else 'off'})"
                           for d in e.s["duties"]) or "none"
        people = ", ".join(p["name"] for p in e.s["people"] if p.get("trusted")) or "none"
        conv = "\n".join(f"{c['who']}: {c['text'][:400]}" for c in e.s["chat"][-12:-1]) or "(new conversation)"
        return dict(agent=e.agent, agent_title=e.agent_title, agent_status=status, session=session,
                    windows=" | ".join(wins) or "none", apps=", ".join(app_names) or "unknown",
                    duties=duties, people=people, now=time.strftime("%A %H:%M"),
                    os_name="macOS" if IS_MAC else "Windows",
                    patterns="\n".join("- " + p for p in e.s["patterns"]) or "(none yet)",
                    context=e.mem.context_for([], text, limit=12), conversation=conv, request=text)

    def _run(self, text: str) -> str:
        ctx = self._context(text)
        steps: list[str] = []
        for n in range(MAX_STEPS):
            prompt = P.BRAIN_PROMPT.format(**ctx, steps="\n".join(steps) or "(none yet)")
            if n == MAX_STEPS - 1:
                prompt += "\n\nThis is your last step: you must use \"reply\" now."
            self.step = "Thinking"
            self.e.changed()
            d = self.e.ai.ask_json(prompt, _BLANK, "smart")
            self.e._count(True)
            action, args = d.get("action"), d.get("args") or {}
            if not isinstance(args, dict):
                args = {}
            say = str(d.get("say", "")).strip()
            if action not in P.BRAIN_ACTIONS:
                steps.append(f"{n + 1}. invalid action {action!r}: choose one from the list")
                continue
            if action == "reply":
                return str(args.get("text", "")).strip() or say or "Done."
            if say:
                self.e.chat("agent", say, step=True)
            self.step = say or action.replace("_", " ")
            self.e.changed()
            try:
                result = self._act(action, args)
            except WindowMissing as ex:
                result = f"error: {ex}"
            except Exception as ex:  # noqa: BLE001
                result = f"error: {ex}"
            steps.append(f"{n + 1}. {action} {json.dumps(args)[:300]} -> {str(result)[:1500]}")
        return "I ran out of steps before finishing. Tell me what to do next."

    # ------------------------------------------------------------ actions
    def _act(self, action: str, a: dict) -> str:
        e = self.e
        if action == "open_app":
            ok, info = apps.open_app(str(a.get("name", "")))
            return f"opened, window: {info}" if ok else f"error: {info}"

        if action == "read":
            window = str(a.get("window", "")).strip()
            title = self._resolve(window) if window else ""
            img, text, _ = e._look(title)
            where = f'the "{title}" window' if title else "the user's whole screen"
            prompt = P.with_text(P.READ_FOR_PROMPT.format(where=where, question=a.get("question") or
                                                          "What is shown?"), text, 6000)
            r = e.ai.ask_json(prompt, img, "smart")
            e._count(True)
            return str(r.get("answer", ""))[:1500]

        if action == "press":
            title = self._resolve(str(a.get("window", "")))
            button = str(a.get("button", "")).strip()
            if uia.RISKY_BUTTONS.search(button):
                iid = self._call(e.add_inbox, "press", f'Press "{button}" in {title}?',
                                 "The agent wants to press this button for your request.",
                                 [("press", "Press it"), ("dismiss", "Don't")],
                                 {"window": title, "button": button})
                return f"waiting for the user's OK in the inbox (item {iid})"
            ok, info = uia.press(find_window(title), button)
            time.sleep(1.2)
            return f"pressed {info}" if ok else f"error: {info}"

        if action == "type":
            title = self._resolve(str(a.get("window", "")))
            body = str(a.get("text", "")).strip()
            if not body:
                return "error: no text"
            if e.agent_title.lower() in title.lower():
                err = self._call(e.send_to_agent, body, "ai")
                return f"error: {err}" if err else "typed into the agent"
            iid = self._call(e.add_inbox, "type", f"Type this into {title}?", body,
                             [("type", "Type it"), ("dismiss", "Don't")],
                             {"window": title, "text": body})
            return f"shown to the user for approval in the inbox (item {iid}); not typed yet"

        if action == "send_agent":
            body = str(a.get("text", "")).strip()
            err = self._call(e.send_to_agent, body, "ai")
            return f"error: {err}" if err else f"sent to {e.agent}"

        if action == "start_session":
            instr = str(a.get("instructions", "")).strip()
            try:
                minutes = int(a.get("minutes", e.s.get("session_minutes", 60)))
            except (TypeError, ValueError):
                minutes = 60
            r = self._call(e.start_session, instr, minutes, "you via chat")
            return r or "session started"

        if action == "stop_session":
            self._call(e.user_stop_auto)
            return "session stopped"

        if action == "add_duty":
            d = self._call(e.duty_save, {
                "name": a.get("name") or "Duty", "instruction": a.get("instruction", ""),
                "window": a.get("window", ""), "app": a.get("app") or a.get("window") or "screen",
                "mode": a.get("mode") if a.get("mode") in ("messages", "general") else "general",
                "every": a.get("every", 10), "enabled": True})
            return f"duty added: {d.get('name') if isinstance(d, dict) else d}"

        if action == "remember":
            fact = str(a.get("fact", "")).strip()
            if fact:
                self._call(lambda: e.mem.node("note", fact[:200], source="user"))
            return "remembered"
        return "error: unknown action"

    def _resolve(self, window: str) -> str:
        """Find the open window the AI meant (it may say "Teams" for "Chat | Microsoft Teams")."""
        window = window.strip()
        if not window:
            raise WindowMissing("No window given")
        if find_window(window):
            return next((t for t in list_windows() if window.lower() in t.lower()), window)
        title = apps.open_window_for(window)
        if title:
            return title
        raise WindowMissing(f'No open window matches "{window}". Open the app first.')

    # ------------------------------------------------------------ learning habits
    def _log_request(self, text: str):
        log = self.e.s["ask_log"]
        log.append({"t": time.strftime("%a %Y-%m-%d %H:%M"), "text": text[:300]})
        del log[:-100]
        self.e.s["asks_since_learn"] = self.e.s.get("asks_since_learn", 0) + 1
        self.e.persist()
        if self.e.s["asks_since_learn"] >= 6:
            self.e.s["asks_since_learn"] = 0
            try:
                self.learn()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def learn(self):
        log = "\n".join(f"{x['t']}: {x['text']}" for x in self.e.s["ask_log"][-60:])
        known = "\n".join("- " + p for p in self.e.s["patterns"]) or "(none)"
        r = self.e.ai.ask_json(P.LEARN_PROMPT.format(log=log, known=known), _BLANK, "smart")
        pats = [str(p).strip()[:160] for p in (r.get("patterns") or []) if str(p).strip()][:10]
        if pats:
            self.e.s["patterns"] = pats
            for p in pats:
                self.e.mem.node("pattern", p[:200])
            self.e.persist()
            self.e.event("Learned your habits", "ai", "; ".join(pats[:3]))
        duty = r.get("duty")
        if isinstance(duty, dict) and duty.get("instruction"):
            self._call(self.e.add_inbox, "suggest", f"Make this a duty? {duty.get('name', '')}",
                       f"{duty.get('instruction')}\n\nWhy: {duty.get('why', '')}",
                       [("create_duty", "Create duty"), ("dismiss", "No thanks")], {"duty": duty})
        self.e.changed()
