<p align="center">
  <img src="ui/icon.png" width="112" alt="NoTouch icon">
</p>

<h1 align="center">NoTouch</h1>

<p align="center">
  <b>An AI assistant for your Mac or Windows PC that you run from your phone, from anywhere.</b><br>
  Tell it what you want in plain English. It drives your AI coding agent for hours, opens and reads
  apps like Teams and Thunderbird, acts on requests from people you trust, learns your habits,
  and only pulls you in when a decision is really yours.
</p>

<p align="center">
  <img src="docs/ui-home.png" width="820" alt="NoTouch home screen">
</p>

## Why

AI coding agents (Hermes, Claude Code, Codex...) do long stretches of work on their own, but they
still stop to ask questions, wait for approvals, or finish and sit idle. Meanwhile new requests keep
arriving in Teams. NoTouch sits in the middle: it reads the screen like you would, keeps the agent
going within limits you set, and only pulls you in when a decision is really yours.

## Web panel

Open **[piyushchandola2005.github.io/notouch](https://piyushchandola2005.github.io/notouch/)** on any
phone (add it to your Home Screen), create an account, then link your PC from NoTouch's **Phone** page.
The PC only makes outgoing connections to Supabase, so it works behind any home router, and Row Level
Security keeps every account's data private. [Try the demo](https://piyushchandola2005.github.io/notouch/?demo=1) without an account.

<p align="center"><img src="docs/panel-phone.png" width="820" alt="NoTouch web panel on a phone"></p>

## Features

- **Just tell it**: a chat with an agent that acts on the PC. *"Open Teams and tell me my unread messages."*
  *"Check Thunderbird for anything urgent."* *"Work with Hermes for an hour on the open issues, commit but
  don't push."* It opens apps, reads windows, presses buttons, types into the agent, starts work
  sessions and adds duties. Anything that reaches other people (typing a message in Teams, pressing
  Send or Delete) waits for your one-tap OK.
- **Work sessions**: standing instructions plus a time budget. The AI keeps the agent busy for as long
  as you set: when one task finishes it starts the next from your instructions, approves what you
  allowed in plain English, retries through errors, sends progress every 15 minutes, and asks you a
  yes/no question (one tap from the phone) only for things you didn't allow.
- **Learns your habits**: it notices what you ask repeatedly and when, uses that as context, and
  suggests turning repeats into scheduled duties.
- **Agent watcher**: reads your agent app and tells you whether it's working, waiting for you, or finished.
- **Emergency alerts**: incoming calls, meetings starting and urgent messages (your own keywords, or anyone you trust) ping your phone until you tap *Got it*, by default only when you're away from the PC. This reads system notifications and call pop-ups directly, so it's instant and free (no AI involved).
- **Reads text, not just pixels**: the accessibility interface screen readers use (UI Automation on Windows, Accessibility on macOS) gives the AI the exact text in a window and the agent's full last reply via its Copy button, pressed in the background with your clipboard put back.
- **Only asks the AI when something changed**: every look compares the window with the last one, so idle checks cost nothing. The Home page shows how many AI calls were used and skipped today.
- **Duties**: scheduled jobs in plain English, like *"every 4 minutes read Teams; work on requests from my lead; answer status questions from what you know."*
- **Trusted people**: requests from trusted people become work for the agent automatically. Everyone else's wait in your inbox with a suggested task or reply.
- **Safe replies**: replies to people always need your OK, and NoTouch checks the right chat is open before typing one.
- **Graph memory**: people, tasks, projects and messages are stored locally (SQLite) as a connected graph. The AI only gets the part around the current person and topic, which keeps prompts small and relevant.
- **Any AI**: Claude Code, Gemini CLI or Codex CLI with your own account sign-in (no API key), or the Claude, OpenAI or Gemini APIs. Keys are encrypted with Windows DPAPI, or kept in the macOS Keychain.
- **Phone control**: the web panel (chat, live status, screenshots, inbox, duties, settings), plus an optional Telegram bot for pop-up alerts.
- **Activity log and daily report**, plus an optional idle mouse mover.

## Screenshots

| Inbox | Duties |
|---|---|
| ![Inbox](docs/ui-inbox.png) | ![Duties](docs/ui-duties.png) |
| **Graph memory** | **Choose your AI** |
| ![Memory](docs/ui-memory.png) | ![AI providers](docs/ui-ai.png) |

## Get started

**Windows:** grab `NoTouch.exe` from [Releases](../../releases) and run it. Windows 10/11 with the
WebView2 runtime (built into Windows 11).

**Mac:** grab `NoTouch-mac-apple-silicon.zip` (M1 and newer) or `NoTouch-mac-intel.zip` from
[Releases](../../releases), unzip it and drag NoTouch into Applications. macOS 12 or newer.

1. The app isn't signed with a paid Apple certificate, so the first time macOS blocks it. Open
   System Settings > Privacy & Security, scroll down and click **Open Anyway** next to NoTouch
   (or run `xattr -dr com.apple.quarantine /Applications/NoTouch.app` in Terminal).
2. When asked, allow **Accessibility** (move the pointer, type, read apps) and **Screen Recording**
   (see other windows) for NoTouch, then reopen it. Home shows a reminder until both are on.
3. The first time it saves a sign-in, macOS asks to let NoTouch use the Keychain: click Always Allow.

**Or run from source:**

```
pip install -r requirements.txt
pythonw notouch.pyw          # Mac: python3 notouch.pyw
```

Then in the app:

1. **AI**: pick an AI and sign in (Claude Code works out of the box if it's installed and signed in).
2. **Settings**: set your agent app's name and window title (default: Hermes).
3. **People**: add the people you trust.
4. **Duties**: add a duty, for example from the "Teams messages" template.
5. **Phone**: create an account in the web panel, then sign in on this page to link the PC.
   Optionally also connect a Telegram bot made with @BotFather for pop-up alerts.

Windows that NoTouch reads can sit behind other windows, but not minimized.

**Use your own Supabase project instead:** create a free project, run `cloud/schema.sql` in its SQL
editor, set Authentication > URL Configuration to your panel's address, then enter the project URL and
publishable key under "Use your own Supabase project" in the panel. Fork the repo and GitHub Pages
publishes `web/` for you (`.github/workflows/pages.yml`).

## How it works

```
 window: screenshot + accessibility text ──► changed? ──► AI (vision, JSON answer) ──► engine ──► type into agent / inbox / Telegram
                                                                        ▲                  │
                                                                        └── graph memory ◄─┘
 notifications / call pop-ups ──────► urgent? ──► phone (repeats until acknowledged)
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
| `notouch_core/brain.py` | The agent you talk to: request -> actions -> reply, and habit learning |
| `notouch_core/apps.py` | Find and open apps (Start menu on Windows, Applications on Mac) |
| `notouch_core/cloud.py` | Supabase link: state, commands, events, screenshots |
| `web/` | The web panel (static PWA, Supabase JS, deployed to GitHub Pages) |
| `cloud/` | Database schema and the panel <-> PC protocol |
| `notouch_core/osapi.py` | Picks the Windows or Mac layer: window capture, typing, idle time, mouse |
| `notouch_core/_win.py`, `_mac.py` | That layer for each system (Win32 / Quartz) |
| `notouch_core/uia.py` | Window text, Copy button, message box focus, notifications and calls |
| `notouch_core/_win_uia.py`, `_mac_ax.py` | The same through UI Automation (Windows) / Accessibility (Mac) |
| `ui/` | The interface |
| `legacy/` | The first Tkinter version |

## Build it

Windows:

```
pip install pyinstaller
pyinstaller --noconfirm --onefile --noconsole --name NoTouch --icon notouch.ico --add-data "ui;ui" --collect-submodules webview --hidden-import clr --collect-all uiautomation notouch.pyw
```

Mac (or let GitHub do it: `.github/workflows/mac.yml` builds both Mac versions for every release):

```
pyinstaller --noconfirm --windowed --name NoTouch --icon notouch.icns --add-data "ui:ui" --collect-submodules webview --hidden-import keyring.backends.macOS notouch.pyw
```

Data lives in `%APPDATA%\NoTouch` (Windows) or `~/Library/Application Support/NoTouch` (Mac). To run a test copy next to your real one, set `NOTOUCH_INSTANCE=test` and a different `APPDATA`.

## Notes

- Trust is matched on the sender's display name as the chat app shows it.
- Gemini CLI, Codex CLI and the OpenAI/Gemini APIs are implemented but marked "Untested" in the app until verified with a real account.
- Use it where you're allowed to automate your own work.

## License

MIT
