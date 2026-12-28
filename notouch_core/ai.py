"""AI providers. NoTouch asks an AI to look at a screenshot and answer in JSON.

Two kinds of provider:
  - "cli":  an AI coding tool installed on the PC that the user signs in to with
            their own account (Claude Code, Gemini CLI, Codex). No API key, and the
            usage counts against that account's plan.
  - "api":  a direct API call with a key (or, for Claude, the `ant auth login` sign-in).

Every provider has two model slots: "fast" (cheap, frequent status checks) and
"smart" (decisions and drafts that someone will act on).
"""

import base64
import io
import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from .store import WORK_DIR, get_secret, set_secret
from .osapi import CREATE_NO_WINDOW, IS_MAC, open_console, open_path

TIMEOUT = 180


class AIError(Exception):
    pass


def _which(*names: str) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def _open_console(command: str) -> None:
    """Run a command in a visible terminal window so the user can follow a sign-in."""
    open_console(command)


def _open_url(url: str) -> None:
    open_path(url)


# Shown after an install command finishes in the terminal window.
_DONE = " && echo && echo Done. You can close this window." if IS_MAC else \
    " && echo. && echo Done. Close this window."


def _png(img, max_side: int = 1600) -> bytes:
    img = img.copy()
    img.thumbnail((max_side, max_side))  # enough to read text, keeps requests light
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def _run(args: list[str], cwd: Path, stdin: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, cwd=cwd, input=stdin, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=TIMEOUT,
                              creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise AIError(f"The AI took longer than {TIMEOUT // 60} minutes") from None
    except FileNotFoundError:
        raise AIError(f"{Path(args[0]).name} isn't installed") from None


def _http_json(url: str, payload: dict | None = None, headers: dict | None = None,
               timeout: float = TIMEOUT) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            err = json.loads(body).get("error", {})
            msg = err.get("message") if isinstance(err, dict) else str(err)
        except ValueError:
            msg = body[:200]
        raise AIError(f"HTTP {e.code}: {msg or 'request failed'}") from None
    except urllib.error.URLError as e:
        raise AIError(f"Network error: {e.reason}") from None


class Provider:
    id = ""
    name = ""
    vendor = ""
    kind = "cli"
    beta = False
    blurb = ""
    default_models = {"fast": "", "smart": ""}
    key_name = ""            # secret name for API-key providers
    key_url = ""             # where to create a key

    def __init__(self, settings: dict):
        self.s = settings

    # ---- shared
    def models(self) -> dict:
        saved = self.s.get("ai_models", {}).get(self.id, {})
        return {t: saved.get(t) or self.default_models[t] for t in ("fast", "smart")}

    def info(self) -> dict:
        st = self.status()
        return {"id": self.id, "name": self.name, "vendor": self.vendor, "kind": self.kind,
                "beta": self.beta, "blurb": self.blurb, "models": self.models(),
                "has_key": bool(self.key_name and get_secret(self.s, self.key_name)),
                "key_url": self.key_url, **st}

    def set_key(self, key: str) -> None:
        set_secret(self.s, self.key_name, key.strip())

    def list_models(self) -> list[str]:
        return []

    # ---- per provider
    def status(self) -> dict:
        raise NotImplementedError

    def ask(self, prompt: str, img, tier: str) -> str:
        raise NotImplementedError

    def sign_in(self) -> None:
        raise NotImplementedError

    def install(self) -> None:
        raise NotImplementedError


# ================================================================ CLI tools

class _CLIProvider(Provider):
    kind = "cli"
    exe_names: tuple = ()

    def exe(self) -> str | None:
        return _which(*self.exe_names)

    def _workdir(self, prompt: str, img) -> Path:
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        d = Path(tempfile.mkdtemp(prefix="ask-", dir=WORK_DIR))  # one folder per question
        (d / "screen.png").write_bytes(_png(img))
        (d / "prompt.md").write_text(prompt, encoding="utf-8")
        return d

    @staticmethod
    def _cleanup(d: Path) -> None:
        shutil.rmtree(d, ignore_errors=True)  # don't leave screenshots lying around


class ClaudeCode(_CLIProvider):
    id = "claude_code"
    name = "Claude Code"
    vendor = "Anthropic"
    blurb = "Uses the Claude Code app on this PC and your Claude account (Pro or Max). No API key."
    exe_names = ("claude",)
    default_models = {"fast": "haiku", "smart": "sonnet"}

    def exe(self):
        found = super().exe()
        if found:
            return found
        for fallback in (Path.home() / ".local" / "bin" / "claude.exe",
                         Path.home() / ".local" / "bin" / "claude",
                         Path.home() / ".claude" / "local" / "claude"):
            if fallback.exists():
                return str(fallback)
        return None

    def status(self) -> dict:
        exe = self.exe()
        if not exe:
            return {"installed": False, "ready": False, "detail": "Claude Code isn't installed"}
        p = _run([exe, "auth", "status"], cwd=Path.home())
        try:
            info = json.loads(p.stdout)
        except ValueError:
            return {"installed": True, "ready": False, "detail": "Couldn't read sign-in status"}
        if not info.get("loggedIn"):
            return {"installed": True, "ready": False, "detail": "Not signed in"}
        plan = (info.get("subscriptionType") or info.get("authMethod") or "").title()
        return {"installed": True, "ready": True,
                "detail": f"Signed in{f' ({plan} plan)' if plan else ''}"}

    def ask(self, prompt, img, tier):
        exe = self.exe()
        if not exe:
            raise AIError("Claude Code isn't installed")
        d = self._workdir(prompt, img)
        try:
            p = _run([exe, "-p", "Read the image file screen.png in the current directory. "
                      + prompt, "--model", self.models()[tier], "--allowedTools", "Read",
                      "--output-format", "json"], cwd=d)
            try:
                outer = json.loads(p.stdout)
            except ValueError:
                raise AIError((p.stderr or p.stdout or "No reply from Claude Code")[:200]) from None
            if outer.get("is_error"):
                raise AIError(str(outer.get("result"))[:200])
            return outer.get("result", "")
        finally:
            self._cleanup(d)

    def sign_in(self):
        _open_console(f'"{self.exe() or "claude"}" auth login')

    def install(self):
        _open_url("https://code.claude.com/docs/en/setup")


class GeminiCLI(_CLIProvider):
    id = "gemini_cli"
    name = "Gemini CLI"
    vendor = "Google"
    beta = True
    blurb = "Uses Google's Gemini CLI and your Google account. No API key."
    exe_names = ("gemini",)

    def status(self) -> dict:
        if not self.exe():
            return {"installed": False, "ready": False, "detail": "Gemini CLI isn't installed"}
        creds = Path.home() / ".gemini" / "oauth_creds.json"
        if creds.exists() or os.environ.get("GEMINI_API_KEY"):
            return {"installed": True, "ready": True, "detail": "Signed in"}
        return {"installed": True, "ready": False, "detail": "Not signed in"}

    def ask(self, prompt, img, tier):
        exe = self.exe()
        if not exe:
            raise AIError("Gemini CLI isn't installed")
        d = self._workdir(prompt, img)
        try:
            # The prompt goes in a file: Windows' command shell would mangle its symbols.
            args = [exe, "-p", "Follow the instructions in @prompt.md. The image they refer "
                    "to is @screen.png", "--output-format", "json"]
            if self.models()[tier]:
                args += ["-m", self.models()[tier]]
            p = _run(args, cwd=d)
            try:
                return json.loads(p.stdout).get("response", "")
            except ValueError:
                raise AIError((p.stderr or p.stdout or "No reply from Gemini CLI")[:200]) from None
        finally:
            self._cleanup(d)

    def sign_in(self):
        _open_console("gemini")  # first run walks through "Sign in with Google"

    def install(self):
        _open_console("npm install -g @google/gemini-cli" + _DONE)


class CodexCLI(_CLIProvider):
    id = "codex_cli"
    name = "Codex CLI"
    vendor = "OpenAI"
    beta = True
    blurb = "Uses OpenAI's Codex CLI and your ChatGPT account. No API key."
    exe_names = ("codex",)

    def status(self) -> dict:
        exe = self.exe()
        if not exe:
            return {"installed": False, "ready": False, "detail": "Codex CLI isn't installed"}
        p = _run([exe, "login", "status"], cwd=Path.home())
        out = (p.stdout + p.stderr).strip()
        if p.returncode == 0 and "not" not in out.lower():
            return {"installed": True, "ready": True, "detail": out.splitlines()[0][:60] or "Signed in"}
        return {"installed": True, "ready": False, "detail": "Not signed in"}

    def ask(self, prompt, img, tier):
        exe = self.exe()
        if not exe:
            raise AIError("Codex CLI isn't installed")
        d = self._workdir(prompt, img)
        try:
            args = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only",
                    "-i", "screen.png", "--output-last-message", "reply.txt"]
            if self.models()[tier]:
                args += ["-m", self.models()[tier]]
            p = _run(args + ["-"], cwd=d, stdin="The image is attached. " + prompt)
            out = d / "reply.txt"
            if out.exists():
                return out.read_text(encoding="utf-8")
            if p.returncode != 0:
                raise AIError((p.stderr or p.stdout or "Codex failed")[:200])
            return p.stdout
        finally:
            self._cleanup(d)

    def sign_in(self):
        _open_console("codex login")  # opens "Sign in with ChatGPT" in the browser

    def install(self):
        _open_console("npm install -g @openai/codex" + _DONE)


# ===================================================================== APIs

class ClaudeAPI(Provider):
    id = "claude_api"
    name = "Claude API"
    vendor = "Anthropic"
    kind = "api"
    blurb = ("Direct Claude API. Sign in with `ant auth login` (Claude Console account) "
             "or paste an API key. Billed per use to that Console account.")
    key_name = "anthropic_api_key"
    key_url = "https://platform.claude.com/settings/keys"
    default_models = {"fast": "claude-haiku-5-5", "smart": "claude-opus-5-5"}
    # Models that accept the server-side refusal fallback ("default" routing).
    FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2",
                       "claude-fable-5-1", "claude-opus-5"}

    def _client(self):
        import anthropic
        key = get_secret(self.s, self.key_name)
        # No key: the SDK falls back to ANTHROPIC_API_KEY or an `ant auth login` profile.
        return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()

    def _ant_signed_in(self) -> bool:
        ant = _which("ant")
        if not ant:
            return False
        p = _run([ant, "auth", "status"], cwd=Path.home())
        return "(active) *" in p.stdout

    def status(self) -> dict:
        if get_secret(self.s, self.key_name):
            return {"installed": True, "ready": True, "detail": "API key saved"}
        if os.environ.get("ANTHROPIC_API_KEY"):
            return {"installed": True, "ready": True, "detail": "Using ANTHROPIC_API_KEY"}
        if self._ant_signed_in():
            return {"installed": True, "ready": True, "detail": "Signed in with ant"}
        return {"installed": True, "ready": False, "detail": "Sign in or add an API key"}

    def ask(self, prompt, img, tier):
        import anthropic
        model = self.models()[tier]
        request = dict(
            model=model, max_tokens=4000,
            output_config={"effort": "low" if tier == "fast" else "medium"},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                             "data": base64.standard_b64encode(_png(img)).decode()}},
                {"type": "text", "text": prompt},
            ]}],
        )
        try:
            client = self._client()
            if model in self.FALLBACK_MODELS:
                # If a safety check declines, the API retries on a fallback model itself.
                response = client.beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **request)
            else:
                response = client.messages.create(**request)
        except anthropic.AuthenticationError:
            raise AIError("Claude API: sign-in or API key was rejected") from None
        except anthropic.NotFoundError:
            raise AIError(f"Claude API: model {model} not found") from None
        except anthropic.RateLimitError:
            raise AIError("Claude API: rate limited, try again shortly") from None
        except anthropic.APIStatusError as e:
            raise AIError(f"Claude API error {e.status_code}: {e.message}"[:200]) from None
        except anthropic.APIConnectionError:
            raise AIError("Claude API: network error") from None
        if response.stop_reason == "refusal":
            raise AIError("Claude declined this request")
        return "".join(b.text for b in response.content if b.type == "text")

    def list_models(self):
        try:
            return [m.id for m in self._client().models.list()]
        except Exception as e:
            raise AIError(f"Couldn't list models: {e}"[:200]) from None

    def sign_in(self):
        if _which("ant"):
            _open_console("ant auth login")
        else:
            _open_url(self.key_url)


class OpenAIAPI(Provider):
    id = "openai_api"
    name = "OpenAI API"
    vendor = "OpenAI"
    kind = "api"
    blurb = "Direct OpenAI API with your API key. Pick models after adding the key."
    key_name = "openai_api_key"
    key_url = "https://platform.openai.com/api-keys"

    def _key(self):
        k = get_secret(self.s, self.key_name) or os.environ.get("OPENAI_API_KEY", "")
        if not k:
            raise AIError("Add your OpenAI API key first")
        return k

    def status(self):
        if not (get_secret(self.s, self.key_name) or os.environ.get("OPENAI_API_KEY")):
            return {"installed": True, "ready": False, "detail": "Add an API key"}
        m = self.models()
        if not (m["fast"] and m["smart"]):
            return {"installed": True, "ready": False, "detail": "Choose models"}
        return {"installed": True, "ready": True, "detail": "API key saved"}

    def ask(self, prompt, img, tier):
        model = self.models()[tier]
        if not model:
            raise AIError("Choose an OpenAI model first")
        data_url = "data:image/png;base64," + base64.b64encode(_png(img)).decode()
        r = _http_json("https://api.openai.com/v1/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}}]}],
        }, {"Authorization": f"Bearer {self._key()}"})
        return r["choices"][0]["message"].get("content") or ""

    def list_models(self):
        r = _http_json("https://api.openai.com/v1/models", None,
                       {"Authorization": f"Bearer {self._key()}"}, timeout=30)
        return sorted(m["id"] for m in r.get("data", []))

    def sign_in(self):
        _open_url(self.key_url)


class GeminiAPI(Provider):
    id = "gemini_api"
    name = "Gemini API"
    vendor = "Google"
    kind = "api"
    blurb = "Direct Gemini API with a Google AI Studio key. Pick models after adding the key."
    key_name = "gemini_api_key"
    key_url = "https://aistudio.google.com/apikey"

    def _key(self):
        k = get_secret(self.s, self.key_name) or os.environ.get("GEMINI_API_KEY", "")
        if not k:
            raise AIError("Add your Gemini API key first")
        return k

    def status(self):
        if not (get_secret(self.s, self.key_name) or os.environ.get("GEMINI_API_KEY")):
            return {"installed": True, "ready": False, "detail": "Add an API key"}
        m = self.models()
        if not (m["fast"] and m["smart"]):
            return {"installed": True, "ready": False, "detail": "Choose models"}
        return {"installed": True, "ready": True, "detail": "API key saved"}

    def ask(self, prompt, img, tier):
        model = self.models()[tier]
        if not model:
            raise AIError("Choose a Gemini model first")
        r = _http_json(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            {"contents": [{"parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/png",
                                 "data": base64.b64encode(_png(img)).decode()}}]}]},
            {"x-goog-api-key": self._key()})
        try:
            parts = r["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError):
            raise AIError("Gemini returned no answer") from None
        return "".join(p.get("text", "") for p in parts)

    def list_models(self):
        r = _http_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                       None, {"x-goog-api-key": self._key()}, timeout=30)
        return sorted(m["name"].removeprefix("models/") for m in r.get("models", [])
                      if "generateContent" in m.get("supportedGenerationMethods", []))

    def sign_in(self):
        _open_url(self.key_url)


PROVIDERS = {p.id: p for p in (ClaudeCode, GeminiCLI, CodexCLI, ClaudeAPI, OpenAIAPI, GeminiAPI)}


class AI:
    """Whichever provider the user picked."""

    def __init__(self, settings: dict):
        self.s = settings

    def provider(self, pid: str | None = None) -> Provider:
        cls = PROVIDERS.get(pid or self.s.get("ai_provider")) or ClaudeCode
        return cls(self.s)

    def ask_json(self, prompt: str, img, tier: str) -> dict:
        text = self.provider().ask(prompt, img, tier)
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end < start:
            raise AIError(f"The AI didn't answer in the expected format: {text[:120]}")
        try:
            return json.loads(text[start:end + 1])
        except ValueError:
            raise AIError(f"The AI's answer wasn't valid JSON: {text[:120]}") from None
