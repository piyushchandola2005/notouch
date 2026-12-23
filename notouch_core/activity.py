"""Activity log (one readable + one machine file per day) and the daily report."""

import json
import time

from .store import LOG_DIR
from .telegram import esc

# -------------------------------------------------------------- activity log

LOG_LABELS = {
    "app_start": "NoTouch started", "app_stop": "NoTouch closed",
    "mover_on": "Mouse mover on", "mover_off": "Mouse mover off",
    "hermes": "Agent", "auto_start": "Autopilot started", "auto_send": "AI -> agent",
    "auto_pause": "Autopilot paused", "auto_resume": "Autopilot resumed",
    "auto_end": "Autopilot ended", "user_send": "You -> agent",
    "duty": "Duty ran", "message": "Message", "inbox": "Needs you",
    "handled": "Handled", "reply_sent": "Reply sent", "ai": "AI changed", "alert": "ALERT",
}


class ActivityLog:
    """One file pair per day in %APPDATA%\\NoTouch\\logs:
    YYYY-MM-DD.jsonl (for the reports) and YYYY-MM-DD.txt (readable, shareable)."""

    def write(self, kind: str, text: str = "", **data):
        now = time.time()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with open(LOG_DIR / f"{day}.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": now, "kind": kind, "text": text, **data}) + "\n")
            line = f"{time.strftime('%H:%M:%S', time.localtime(now))}  {LOG_LABELS.get(kind, kind):<18} {text}"
            with open(LOG_DIR / f"{day}.txt", "a", encoding="utf-8") as f:
                f.write(" ".join(line.split("\n")).rstrip() + "\n")
        except OSError:
            pass

    @staticmethod
    def events(day: str) -> list[dict]:
        try:
            with open(LOG_DIR / f"{day}.jsonl", encoding="utf-8") as f:
                return [json.loads(line) for line in f if line.strip()]
        except (OSError, ValueError):
            return []


def _fmt_duration(seconds: float) -> str:
    m = int(seconds // 60)
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def build_report(day: str) -> str:
    """Telegram HTML summary of one day's activity."""
    ev = ActivityLog.events(day)
    today = day == time.strftime("%Y-%m-%d")
    end_of_window = time.time() if today else None

    mover_secs = working_secs = 0.0
    mover_since = working_since = None
    ai_msgs = user_msgs = duties = messages = handled = 0
    runs, run = [], None
    for e in ev:
        t, k = e["t"], e["kind"]
        # Mouse mover on-time
        if k in ("mover_on", "mover_off", "app_start", "app_stop"):
            if mover_since is not None:
                mover_secs += t - mover_since
                mover_since = None
            if k == "mover_on" or (k == "app_start" and e.get("mover")):
                mover_since = t
        # Agent working time (from status checks, so approximate)
        if k in ("hermes", "app_start", "app_stop"):
            if working_since is not None:
                working_secs += t - working_since
                working_since = None
            if k == "hermes" and e.get("status") == "working":
                working_since = t
        if k == "auto_send":
            ai_msgs += 1
            if run:
                run["steps"] += 1
        elif k == "user_send":
            user_msgs += 1
        elif k == "duty":
            duties += 1
        elif k == "message":
            messages += 1
        elif k == "handled":
            handled += 1
        elif k == "auto_start":
            run = {"goal": e["text"], "start": t, "end": None, "result": "", "steps": 0}
            runs.append(run)
        elif k == "auto_end" and run:
            run["end"], run["result"] = t, e.get("result", "")
            run = None
        elif k == "app_stop" and run:
            run["end"], run["result"] = t, "NoTouch was closed"
            run = None
    last = end_of_window or (ev[-1]["t"] if ev else 0)
    if mover_since is not None:
        mover_secs += max(0, last - mover_since)
    if working_since is not None:
        working_secs += max(0, last - working_since)

    hm = lambda t: time.strftime("%H:%M", time.localtime(t))  # noqa: E731
    title = time.strftime("%a %d %b", time.strptime(day, "%Y-%m-%d"))
    table = "\n".join(f"{k:<15} {v}" for k, v in [
        ("Autopilot runs", str(len(runs))),
        ("AI sent", f"{ai_msgs} message{'s' if ai_msgs != 1 else ''}"),
        ("You sent", f"{user_msgs} message{'s' if user_msgs != 1 else ''}"),
        ("Agent working", f"about {_fmt_duration(working_secs)}"),
        ("Mouse mover on", _fmt_duration(mover_secs)),
        ("Duty runs", str(duties)),
        ("Messages read", str(messages)),
        ("Handled by AI", str(handled)),
    ])
    text = f"<b>{'Report so far' if today else 'Daily report'}</b>  {title}\n<pre>{esc(table)}</pre>"
    if runs:
        text += "\n<b>Autopilot runs</b>"
        for i, r in enumerate(runs, 1):
            span = f"{hm(r['start'])} to {hm(r['end'])}" if r["end"] else f"{hm(r['start'])}, still running"
            result = r["result"] or ("" if not r["end"] else "ended")
            text += (f"\n{i}. {span}  <i>{esc(r['goal'][:80])}</i>\n"
                     f"     {esc(result)}{', ' if result else ''}{r['steps']} sent by the AI")
    if not ev:
        text += "\n<i>No activity recorded.</i>"
    text += "\n<i>Agent working time is estimated from the periodic checks.</i>"
    return text

