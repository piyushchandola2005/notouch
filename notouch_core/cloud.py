"""Link to the web panel through Supabase (see cloud/PROTOCOL.md).

The PC only makes outgoing HTTPS requests, so it works behind any home router:
  - signs in as the user (the refresh token is stored encrypted, never the password)
  - pushes the engine snapshot to devices.state when it changes
  - polls commands every 2 seconds and hands them to the engine
  - posts events (chat, alerts, progress) and screenshots
"""

import base64
import hashlib
import io
import json
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .store import get_secret, set_secret

DEFAULT_URL = "https://qdmxeitzhephydamzfxw.supabase.co"
DEFAULT_KEY = "sb_publishable_taGPAu_43TedH0xHKp-jeg_01XvYQei"
PANEL_URL = "https://piyushchandola2005.github.io/notouch/"
POLL = 2.0
HEARTBEAT = 20.0
VERSION = "2.0"


class CloudError(Exception):
    pass


class Cloud:
    def __init__(self, engine):
        self.e = engine
        self.s = engine.s
        c = self.s.setdefault("cloud", {})
        c.setdefault("url", DEFAULT_URL)
        c.setdefault("key", DEFAULT_KEY)
        self.access = ""
        self.access_exp = 0.0
        self.error = ""
        self.online = False
        self.outbox: queue.Queue = queue.Queue(maxsize=500)
        self._last_state = ""
        self._last_beat = 0.0
        self._last_clean = 0.0
        threading.Thread(target=self._loop, daemon=True, name="cloud").start()

    # ------------------------------------------------------------ config
    @property
    def cfg(self) -> dict:
        return self.s["cloud"]

    @property
    def linked(self) -> bool:
        return bool(self.cfg.get("device_id") and get_secret(self.s, "cloud_refresh"))

    def info(self) -> dict:
        return {"linked": self.linked, "online": self.online, "email": self.cfg.get("email", ""),
                "device": self.cfg.get("device_name", ""), "error": self.error,
                "panel": PANEL_URL, "url": self.cfg.get("url", "")}

    # ------------------------------------------------------------ http
    def _req(self, method: str, path: str, body=None, auth=True, headers=None, timeout=20):
        url = self.cfg["url"].rstrip("/") + path
        h = {"apikey": self.cfg["key"], "Content-Type": "application/json"}
        if auth:
            h["Authorization"] = "Bearer " + self._token()
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read() or b"{}")
                msg = detail.get("msg") or detail.get("message") or detail.get("error_description") \
                    or detail.get("error") or str(detail)
            except ValueError:
                msg = e.reason
            raise CloudError(f"{e.code}: {msg}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise CloudError(f"No connection: {getattr(e, 'reason', e)}") from None

    def _save_session(self, r: dict):
        self.access = r["access_token"]
        self.access_exp = time.time() + int(r.get("expires_in", 3600)) - 120
        set_secret(self.s, "cloud_refresh", r["refresh_token"])
        self.cfg["user_id"] = r.get("user", {}).get("id", self.cfg.get("user_id", ""))

    def _token(self) -> str:
        if self.access and time.time() < self.access_exp:
            return self.access
        refresh = get_secret(self.s, "cloud_refresh")
        if not refresh:
            raise CloudError("Not signed in")
        r = self._req("POST", "/auth/v1/token?grant_type=refresh_token",
                      {"refresh_token": refresh}, auth=False)
        self._save_session(r)
        self.e.persist()
        return self.access

    # ------------------------------------------------------------ linking
    def sign_in(self, email: str, password: str, device_name: str, url: str = "", key: str = "") -> str:
        """Blocking. Returns "" on success or an error message."""
        if url.strip():
            self.cfg["url"] = url.strip().rstrip("/")
        if key.strip():
            self.cfg["key"] = key.strip()
        try:
            r = self._req("POST", "/auth/v1/token?grant_type=password",
                          {"email": email.strip(), "password": password}, auth=False)
        except CloudError as e:
            msg = str(e)
            if "Email not confirmed" in msg:
                return "Confirm your email first: open the link Supabase sent you, then sign in again."
            if "Invalid login" in msg:
                return "Wrong email or password. Create the account in the web panel first."
            return msg
        self._save_session(r)
        self.cfg["email"] = email.strip()
        name = device_name.strip() or "My PC"
        try:
            existing = self._req("GET", "/rest/v1/devices?select=id,name&name=eq."
                                 + urllib.parse.quote(name)) or []
            if existing:
                dev = existing[0]
            else:
                dev = self._req("POST", "/rest/v1/devices", {"name": name},
                                headers={"Prefer": "return=representation"})[0]
        except CloudError as e:
            return f"Signed in, but couldn't register this PC: {e}"
        self.cfg.update(device_id=dev["id"], device_name=dev["name"])
        self.e.persist()
        self._last_state = ""
        self.error = ""
        self.post("feed", "PC linked to the web panel", name)
        return ""

    def sign_out(self):
        self.cfg.pop("device_id", None)
        self.cfg.pop("email", None)
        set_secret(self.s, "cloud_refresh", "")
        self.access = ""
        self.online = False
        self.e.persist()

    # ------------------------------------------------------------ outgoing
    def post(self, kind: str, title: str, body: str = "", data: dict | None = None):
        if not self.linked:
            return
        try:
            self.outbox.put_nowait(("event", {"kind": kind, "title": title[:300], "body": body[:8000],
                                              "data": data or {}}))
        except queue.Full:
            pass

    def upload_screen(self, img, title: str):
        if not self.linked:
            return
        im = img.convert("RGB")
        im.thumbnail((1400, 1400))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=70, optimize=True)
        url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        self.outbox.put(("screen", {"image": url, "title": title}))

    # ------------------------------------------------------------ loop
    def _loop(self):
        while not self.e.stopped:
            time.sleep(POLL)
            if not self.linked:
                self.online = False
                continue
            try:
                self._sync()
                self.online, self.error = True, ""
            except CloudError as e:
                self.online, self.error = False, str(e)
                if "refresh" in str(e).lower() or "401" in str(e):
                    self.access = ""
                time.sleep(5)
            except Exception as e:  # noqa: BLE001 - never kill the thread
                self.online, self.error = False, f"{type(e).__name__}: {e}"
                time.sleep(5)

    def _sync(self):
        dev = self.cfg["device_id"]
        # 1) outgoing events and screenshots
        while True:
            try:
                kind, item = self.outbox.get_nowait()
            except queue.Empty:
                break
            try:
                if kind == "event":
                    self._req("POST", "/rest/v1/events", {**item, "device_id": dev},
                              headers={"Prefer": "return=minimal"})
                else:
                    self._req("POST", "/rest/v1/screens?on_conflict=device_id",
                              {**item, "device_id": dev, "taken_at": _iso()},
                              headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
            except CloudError:
                self.outbox.put((kind, item))
                raise
        # 2) state, when it changed (heartbeat otherwise)
        snap = self.e.cloud_snapshot()
        blob = json.dumps(snap, sort_keys=True, default=str)
        digest = hashlib.sha1(blob.encode()).hexdigest()
        now = time.time()
        if digest != self._last_state:
            self._req("PATCH", f"/rest/v1/devices?id=eq.{dev}",
                      {"state": json.loads(blob), "last_seen": _iso()},
                      headers={"Prefer": "return=minimal"})
            self._last_state, self._last_beat = digest, now
        elif now - self._last_beat > HEARTBEAT:
            self._req("PATCH", f"/rest/v1/devices?id=eq.{dev}", {"last_seen": _iso()},
                      headers={"Prefer": "return=minimal"})
            self._last_beat = now
        # 3) new commands
        rows = self._req("GET", f"/rest/v1/commands?select=id,kind,args&device_id=eq.{dev}"
                                "&status=eq.new&order=id.asc&limit=20") or []
        for row in rows:
            self._req("PATCH", f"/rest/v1/commands?id=eq.{row['id']}", {"status": "running"},
                      headers={"Prefer": "return=minimal"})
            box: dict = {}
            done = threading.Event()

            def run(row=row, box=box, done=done):
                try:
                    box["r"] = self.e.run_command(row["kind"], row.get("args") or {})
                except Exception as ex:  # noqa: BLE001
                    box["r"] = {"ok": False, "message": str(ex)}
                done.set()

            self.e.do(run)
            done.wait(30)
            r = box.get("r") or {"ok": True, "message": "Started"}
            self._req("PATCH", f"/rest/v1/commands?id=eq.{row['id']}",
                      {"status": "done" if r.get("ok", True) else "error", "result": r, "done_at": _iso()},
                      headers={"Prefer": "return=minimal"})
        # 4) housekeeping
        if now - self._last_clean > 3600:
            self._last_clean = now
            try:
                self._req("POST", "/rest/v1/rpc/notouch_cleanup", {})
            except CloudError:
                pass


def _iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
