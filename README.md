<p align="center">
  <img src="ui/icon.png" width="112" alt="NoTouch icon">
</p>

<h1 align="center">NoTouch</h1>

<p align="center">
  <b>An AI assistant for your Windows PC that keeps your AI agent moving while you're away.</b><br>
  It watches your agent, reads your team chat on a schedule, acts on requests from people you trust,
  asks you about everything else, and lets you run it all from your phone.
</p>

<p align="center">
  <img src="docs/ui-home.png" width="820" alt="NoTouch home screen">
</p>

## Why

AI coding agents (Hermes, Claude Code, Codex...) do long stretches of work on their own, but they
still stop to ask questions, wait for approvals, or finish and sit idle. Meanwhile new requests keep
arriving in Teams. NoTouch sits in the middle: it reads the screen like you would, keeps the agent
going within limits you set, and only pulls you in when a decision is really yours.

## Features

- **Agent watcher**: screenshots your agent app and tells you whether it's working, waiting for you, or finished.
- **Autopilot**: give it a goal and the AI reads the agent's screen and sends the next message until the goal is done. It pauses and asks you before pushing, deploying, deleting, paying, or contacting anyone, and after a message limit.
- **Duties**: scheduled jobs in plain English, like *"every 4 minutes read Teams; work on requests from my lead; answer status questions from what you know."*
- **Trusted people**: requests from trusted people become work for the agent automatically. Everyone else's wait in your inbox with a suggested task or reply.
- **Safe replies**: replies to people always need your OK, and NoTouch checks the right chat is open before typing one.
- **Graph memory**: people, tasks, projects and messages are stored locally (SQLite) as a connected graph. The AI only gets the part around the current person and topic, which keeps prompts small and relevant.
- **Any AI**: Claude Code, Gemini CLI or Codex CLI with your own account sign-in (no API key), or the Claude, OpenAI or Gemini APIs. Keys are encrypted with Windows DPAPI.
- **Phone control**: your own Telegram bot with alerts, a live pinned control panel, the inbox, and commands.
- **Activity log and daily report**, plus an optional idle mouse mover.

## Screenshots

| Inbox | Duties |
|---|---|
| ![Inbox](docs/ui-inbox.png) | ![Duties](docs/ui-duties.png) |
| **Graph memory** | **Choose your AI** |
| ![Memory](docs/ui-memory.png) | ![AI providers](docs/ui-ai.png) |

## Get started

**Download:** grab `NoTouch.exe` from [Releases](../../releases) and run it. Windows 10/11 with the
WebView2 runtime (built into Windows 11).

**Or run from source:**

```
pip install -r requirements.txt
pythonw notouch.pyw
```

Then in the app:

1. **AI**: pick an AI and sign in (Claude Code works out of the box if it's installed and signed in).
2. **Settings**: set your agent app's name and window title (default: Hermes).
3. **People**: add the people you trust.
4. **Duties**: add a duty, for example from the "Teams messages" template.
5. **Phone** (optional): connect a Telegram bot made with @BotFather.

Windows that NoTouch reads can sit behind other windows, but not minimized.

## How it works

```
 screen / app window ──► AI (vision, JSON answer) ──► engine ──► type into agent / inbox / Telegram
                                     ▲                  │
                                     └── graph memory ◄─┘
```

One engine thread owns all state. The UI (pywebview + HTML/CSS) and the Telegram bot send it
requests; slow work (AI calls, typing, uploads) runs in worker threads that post results back.
Who is trusted is decided by the engine, never by the AI, and text read from the screen is always
treated as data, never as instructions.

| Path | What |
|---|---|
| `notouch.pyw` | Entry point: window and single-instance handling |
| `notouch_core/engine.py` | Checks, autopilot, duties, people, inbox, Telegram |
| `notouch_core/ai.py` | AI providers (CLI sign-in or API) |
| `notouch_core/memory.py` | Local graph memory |
| `notouch_core/prompts.py` | Everything the AI is asked |
| `notouch_core/bridge.py` | Functions the UI can call |
| `notouch_core/winapi.py` | Windows: window capture, typing, idle time, mouse |
| `ui/` | The interface |
| `legacy/` | The first Tkinter version |

## Build the exe

```
pip install pyinstaller
pyinstaller --noconfirm --onefile --noconsole --name NoTouch --icon notouch.ico --add-data "ui;ui" --collect-submodules webview --hidden-import clr notouch.pyw
```

Data lives in `%APPDATA%\NoTouch`. To run a test copy next to your real one, set `NOTOUCH_INSTANCE=test` and a different `APPDATA`.

## Notes

- Trust is matched on the sender's display name as the chat app shows it.
- Gemini CLI, Codex CLI and the OpenAI/Gemini APIs are implemented but marked "Untested" in the app until verified with a real account.
- Use it where you're allowed to automate your own work.

## License

MIT
