"""Graph memory, stored locally in %APPDATA%\\NoTouch\\memory.db (SQLite).

Everything NoTouch learns becomes a node (person, task, project, message, ...) and
the relations between them become edges ("Alex -requested-> Fix login bug").
Nodes are de-duplicated by type + name, so a fact is stored once no matter how
often it's mentioned, and old raw messages are pruned while the facts drawn from
them stay. To give the AI context, NoTouch starts at the people and topics in a
new message and walks the graph a couple of steps out, instead of re-reading
everything.
"""

import json
import re
import sqlite3
import threading
import time

from .store import APP_DIR

DB_PATH = APP_DIR / "memory.db"
MESSAGES_KEPT_PER_PERSON = 40
STOPWORDS = set("""a an the and or but to of in on for with at by from is are was were be been
it this that these those i you he she we they me my your our their please can could would
should will just about what whats what's hi hello hey thanks thank ok okay update status""".split())


def _norm(label: str) -> str:
    return re.sub(r"\s+", " ", label.strip().lower())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9_\-]{2,}", text.lower()) if w not in STOPWORDS}


class Memory:
    def __init__(self, path=DB_PATH):
        APP_DIR.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock, self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS nodes (
                    id INTEGER PRIMARY KEY, type TEXT NOT NULL, key TEXT UNIQUE NOT NULL,
                    label TEXT NOT NULL, props TEXT NOT NULL DEFAULT '{}',
                    created REAL NOT NULL, updated REAL NOT NULL, mentions INTEGER DEFAULT 1);
                CREATE TABLE IF NOT EXISTS edges (
                    src INTEGER NOT NULL, dst INTEGER NOT NULL, rel TEXT NOT NULL,
                    weight REAL DEFAULT 1, updated REAL NOT NULL,
                    PRIMARY KEY (src, dst, rel));
                CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst);
                CREATE INDEX IF NOT EXISTS nodes_type ON nodes(type, updated);
            """)

    # ------------------------------------------------------------ writing
    def node(self, type_: str, label: str, **props) -> int | None:
        label = (label or "").strip()
        if not label:
            return None
        key, now = f"{type_}:{_norm(label)}", time.time()
        props = {k: v for k, v in props.items() if v not in (None, "")}
        with self.lock, self.db:
            row = self.db.execute("SELECT id, props FROM nodes WHERE key=?", (key,)).fetchone()
            if row:
                merged = {**json.loads(row["props"]), **props}
                self.db.execute("UPDATE nodes SET props=?, updated=?, mentions=mentions+1 "
                                "WHERE id=?", (json.dumps(merged), now, row["id"]))
                return row["id"]
            cur = self.db.execute("INSERT INTO nodes(type, key, label, props, created, updated) "
                                  "VALUES (?,?,?,?,?,?)",
                                  (type_, key, label[:200], json.dumps(props), now, now))
            return cur.lastrowid

    def link(self, src: int | None, rel: str, dst: int | None) -> None:
        if not src or not dst or src == dst:
            return
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO edges(src, dst, rel, updated) VALUES (?,?,?,?) "
                "ON CONFLICT(src, dst, rel) DO UPDATE SET weight=weight+1, updated=excluded.updated",
                (src, dst, rel, time.time()))

    def has_message(self, sender: str, text: str) -> bool:
        key = f"message:{_norm(f'{sender}: {text[:90]}')}"
        with self.lock:
            return self.db.execute("SELECT 1 FROM nodes WHERE key=?", (key,)).fetchone() is not None

    def add_message(self, sender: str, text: str, app: str) -> int | None:
        person = self.node("person", sender)
        msg = self.node("message", f"{sender}: {text[:90]}", text=text[:1000], sender=sender.strip(),
                        app=app, at=time.strftime("%Y-%m-%d %H:%M"))
        self.link(person, "sent", msg)
        self._prune_messages(person)
        return msg

    def ingest(self, facts: dict, message_id: int | None = None) -> None:
        """Store facts the AI extracted: people, projects, tasks and how they relate."""
        if not isinstance(facts, dict):
            return
        for p in facts.get("people") or []:
            if isinstance(p, dict):
                self.node("person", p.get("name", ""), role=p.get("role"))
        for p in facts.get("projects") or []:
            if isinstance(p, dict):
                pid = self.node("project", p.get("name", ""))
                self.link(message_id, "mentions", pid)
        for t in facts.get("tasks") or []:
            if not isinstance(t, dict):
                continue
            tid = self.node("task", t.get("title", ""), status=t.get("status"))
            self.link(message_id, "about", tid)
            self.link(self.node("person", t.get("requested_by", "")), "requested", tid)
            self.link(self.node("person", t.get("owner", "")), "owns", tid)
            self.link(tid, "part_of", self.node("project", t.get("project", "")))

    def set_status(self, type_: str, label: str, status: str) -> None:
        self.node(type_, label, status=status)

    def _prune_messages(self, person_id: int | None) -> None:
        if not person_id:
            return
        with self.lock, self.db:
            old = self.db.execute(
                "SELECT n.id FROM edges e JOIN nodes n ON n.id=e.dst "
                "WHERE e.src=? AND e.rel='sent' AND n.type='message' "
                "ORDER BY n.updated DESC LIMIT -1 OFFSET ?",
                (person_id, MESSAGES_KEPT_PER_PERSON)).fetchall()
            for r in old:
                self._delete(r["id"])

    def _delete(self, node_id: int) -> None:
        self.db.execute("DELETE FROM edges WHERE src=? OR dst=?", (node_id, node_id))
        self.db.execute("DELETE FROM nodes WHERE id=?", (node_id,))

    def forget(self, node_id: int) -> None:
        with self.lock, self.db:
            self._delete(node_id)

    def clear(self) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM edges")
            self.db.execute("DELETE FROM nodes")

    # ------------------------------------------------------------ reading
    def _neighbors(self, ids: set[int]) -> list[sqlite3.Row]:
        if not ids:
            return []
        q = ",".join("?" * len(ids))
        return self.db.execute(
            f"SELECT * FROM edges WHERE src IN ({q}) OR dst IN ({q}) "
            "ORDER BY updated DESC LIMIT 200", (*ids, *ids)).fetchall()

    def context_for(self, names: list[str], text: str = "", limit: int = 30) -> str:
        """A compact text summary of the part of the graph around these people/topics."""
        with self.lock:
            start: set[int] = set()
            for n in names:
                row = self.db.execute("SELECT id FROM nodes WHERE key=?",
                                      (f"person:{_norm(n)}",)).fetchone()
                if row:
                    start.add(row["id"])
            words = _words(text)
            if words:
                for row in self.db.execute("SELECT id, label FROM nodes WHERE type IN "
                                           "('task','project') ORDER BY updated DESC LIMIT 400"):
                    if words & _words(row["label"]):
                        start.add(row["id"])
            if not start:
                return "(nothing known yet)"
            seen, frontier, edges = set(start), set(start), []
            for _ in range(2):  # walk two steps out
                found = self._neighbors(frontier)
                edges += found
                frontier = {e["src"] for e in found} | {e["dst"] for e in found}
                frontier -= seen
                seen |= frontier
            nodes = {r["id"]: r for r in self.db.execute(
                f"SELECT * FROM nodes WHERE id IN ({','.join('?' * len(seen))})", tuple(seen))}

        def show(nid):
            n = nodes.get(nid)
            if not n:
                return "?"
            props = json.loads(n["props"])
            extra = ", ".join(f"{k}: {v}" for k, v in props.items()
                              if k in ("role", "status", "at"))
            label = n["label"] if n["type"] != "message" else props.get("text", n["label"])[:160]
            return f'{label} ({n["type"]}{", " + extra if extra else ""})'

        lines, done = [], set()
        for e in sorted(edges, key=lambda e: -e["updated"]):
            k = (e["src"], e["rel"], e["dst"])
            if k in done:
                continue
            done.add(k)
            lines.append(f"- {show(e['src'])} -{e['rel']}-> {show(e['dst'])}")
            if len(lines) >= limit:
                break
        for nid in start:  # people/topics with no links yet still count
            if not any(nid in (e["src"], e["dst"]) for e in edges):
                lines.append(f"- {show(nid)}")
        return "\n".join(lines) or "(nothing known yet)"

    def graph(self, limit: int = 300) -> dict:
        with self.lock:
            nodes = [dict(r) for r in self.db.execute(
                "SELECT id, type, label, props, updated, mentions FROM nodes "
                "ORDER BY updated DESC LIMIT ?", (limit,))]
            ids = {n["id"] for n in nodes}
            edges = [dict(r) for r in self.db.execute(
                "SELECT src, dst, rel, weight FROM edges ORDER BY updated DESC LIMIT ?",
                (limit * 3,)) if r["src"] in ids and r["dst"] in ids]
        for n in nodes:
            n["props"] = json.loads(n["props"])
        return {"nodes": nodes, "edges": edges}

    def search(self, q: str, limit: int = 40) -> list[dict]:
        like = f"%{q.strip().lower()}%"
        with self.lock:
            rows = self.db.execute("SELECT id, type, label, props, updated FROM nodes "
                                   "WHERE lower(label) LIKE ? OR lower(props) LIKE ? "
                                   "ORDER BY updated DESC LIMIT ?", (like, like, limit)).fetchall()
        return [{**dict(r), "props": json.loads(r["props"])} for r in rows]

    def stats(self) -> dict:
        with self.lock:
            counts = {r["type"]: r["c"] for r in self.db.execute(
                "SELECT type, COUNT(*) c FROM nodes GROUP BY type")}
            edges = self.db.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        size = DB_PATH.stat().st_size if DB_PATH.exists() else 0
        return {"counts": counts, "edges": edges, "bytes": size}
