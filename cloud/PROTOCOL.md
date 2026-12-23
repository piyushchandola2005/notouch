# NoTouch cloud protocol

The PC and the web panel never talk directly. Both sign in to the same Supabase project as the
same user and meet in four tables (see `schema.sql`). Row Level Security keeps every user's rows private.

```
 phone / any browser  ──insert──►  commands  ──poll (2 s)──►  PC (NoTouch)
 web panel           ◄─realtime──  devices.state, events, screens  ◄──upsert/insert── PC
```

## devices
One row per PC. The PC creates it on first sign-in and stores its id. `state` is the live snapshot,
updated whenever it changes (at most every 2 s), and `last_seen` every 20 s. The PC is **online** if
`last_seen` is under 60 s old.

`state` fields (all optional, the panel must cope with missing ones):

| key | shape |
|---|---|
| `agent` | `{name, title, status, summary, at, checking, next_check}` status: working, waiting, finished, idle, error, not_visible, null |
| `session` | null or `{instructions, minutes, started_at, until, steps, tasks_done, paused, reason, last_action, last_message, report_every}` (epoch seconds) |
| `deciding` | bool, the AI is choosing the next step |
| `queue` | `[{goal, source}]` waiting work |
| `inbox` | `[{id, kind, title, body, hm, actions:[{id,label}], busy, error}]` newest first |
| `alerts` | `[{id, title, app, text, hm, sent}]` urgent things not yet acknowledged |
| `duties` | `[{id, name, instruction, app, window, mode, every, enabled, running, next_in, last_note}]` |
| `people` | `[{name, trusted, note}]` |
| `feed` | `[{t, hm, text, kind, detail}]` newest first, ≤ 50 |
| `mover` | `{on, detail, moves, idle}` |
| `ai` | `{id, name}` and `ai_stats` `{calls, skipped}` |
| `patterns` | `[string]` habits the agent learned |
| `brain` | `{busy, step, task}` the agent is working on something you asked |
| `settings` | `{agent_name, hermes_title, watch_enabled, watch_minutes, move_minutes, alerts_enabled, alert_only_away, alert_keywords, session_minutes, session_permissions, report_every, ...}` |
| `pc` | `{name, version, at}` |

## commands (panel → PC)
Insert `{device_id, kind, args}`. The PC sets `status` to `running`, then `done` or `error` with
`result = {ok, message}`. Kinds:

| kind | args | does |
|---|---|---|
| `ask` | `{text}` | Talk to the agent in plain language. It can answer, open apps, read windows, start a work session, add a duty, remember things. Replies arrive as `chat` events. |
| `session_start` | `{instructions, minutes}` | Start a work session driving the agent app |
| `session_stop` / `session_resume` | `{}` | |
| `session_extend` | `{minutes}` | |
| `send` | `{text}` | Type a message straight into the agent app |
| `check` | `{}` | Check the agent now |
| `screen` | `{window?}` | Upload a screenshot to `screens` (empty window = whole screen) |
| `open_app` | `{name}` | Open or focus an app on the PC |
| `inbox_act` | `{id, action}` | Press an inbox button |
| `alert_ack` | `{id?}` | Acknowledge alert(s) |
| `duty_save` | `{duty}` | Create/update (`duty.id` empty = new) fields: name, instruction, app, window, mode messages/general, every, enabled |
| `duty_toggle` | `{id, on}` · `duty_run` `{id}` · `duty_delete` `{id}` | |
| `person_save` | `{name, trusted, note}` · `person_delete` `{name}` | |
| `mover` | `{on}` | |
| `set` | `{key, value}` | One setting, same keys as `state.settings` |

## events (PC → panel)
`{kind, title, body, data, created_at}`

| kind | meaning |
|---|---|
| `chat` | conversation with the agent. `title` = `you` or `agent`; `data.step` marks progress lines (shown smaller) |
| `alert` | urgent: call, meeting, message, agent needs you. `data` = `{id, app, kind}` |
| `progress` | work-session progress report |
| `feed` | everything else worth a line in the activity list (`data.kind` = feed kind) |

## screens
One row per device: `{image: data URL jpeg, title, taken_at}`. Written after a `screen` command.
