// NoTouch web panel. Talks to the PC only through Supabase (see cloud/PROTOCOL.md).
// ?demo=1 runs on fake in-memory data so the UI can be previewed without an account.

const DEMO = new URLSearchParams(location.search).has("demo");
const BASE_URL = location.origin + location.pathname;          // for email links
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const isTouch = matchMedia("(pointer: coarse)").matches;

// ------------------------------------------------------------------ icons
const ICON = {
  home: '<path d="M12 3 2 11.5h3V21h5.5v-6h3v6H19v-9.5h3z"/>',
  chat: '<path d="M12 3C6.5 3 2 6.9 2 11.7c0 2.6 1.3 4.9 3.4 6.5L4.6 22l4.3-2.2c1 .3 2 .4 3.1.4 5.5 0 10-3.9 10-8.6S17.5 3 12 3z"/>',
  inbox: '<path d="M4 4h16l2 9v7H2v-7zm1.6 2-1.4 7H9a3 3 0 0 0 6 0h4.8l-1.4-7z"/>',
  clock: '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm1 10.4 3.6 2.1-1 1.7L11 13.5V6h2z"/>',
  pulse: '<path d="M2 13h4l2.5-7 4 13 3-9 1.5 3H22v2h-6.2l-.8-1.6-3.2 9.3L7.9 9.6 7.3 15H2z"/>',
  gear: '<path d="M19.4 13a7.7 7.7 0 0 0 0-2l2.1-1.6-2-3.5-2.5 1a7.6 7.6 0 0 0-1.7-1L15 3h-4l-.4 2.9c-.6.2-1.2.6-1.7 1l-2.5-1-2 3.5L6.6 11a7.7 7.7 0 0 0 0 2l-2.1 1.6 2 3.5 2.5-1c.5.4 1.1.7 1.7 1L11 21h4l.4-2.9c.6-.3 1.2-.6 1.7-1l2.5 1 2-3.5zM13 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7z"/>',
  refresh: '<path d="M17.7 6.3A8 8 0 1 0 20 12h-2.2a5.8 5.8 0 1 1-1.7-4.1L13 11h7V4z"/>',
  screen: '<path d="M3 4h18v12H3zm2 2v8h14V6zM8 19h8v2H8z"/>',
  mouse: '<path d="M12 2a6 6 0 0 0-6 6v8a6 6 0 0 0 12 0V8a6 6 0 0 0-6-6zm-1 2.1V9H8.1A4 4 0 0 1 11 4.1zm2 0A4 4 0 0 1 15.9 9H13z"/>',
  bell: '<path d="M12 2a6 6 0 0 0-6 6v4l-2 3v1h16v-1l-2-3V8a6 6 0 0 0-6-6zm0 20a2.5 2.5 0 0 0 2.4-2H9.6a2.5 2.5 0 0 0 2.4 2z"/>',
  up: '<path d="M12 4 5 11l1.4 1.4L11 7.8V20h2V7.8l4.6 4.6L19 11z"/>',
};
const svg = (n) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICON[n] || ""}</svg>`;

const PAGES = [
  { id: "home", label: "Home", icon: "home", color: "#0a84ff" },
  { id: "chat", label: "Chat", icon: "chat", color: "#30d158" },
  { id: "inbox", label: "Inbox", icon: "inbox", color: "#ff9f0a" },
  { id: "duties", label: "Duties", icon: "clock", color: "#40c8e0" },
  { id: "activity", label: "Activity", icon: "pulse", color: "#ff453a" },
  { id: "settings", label: "Settings", icon: "gear", color: "#8e8e93" },
];

// ------------------------------------------------------------------ app state
let api = null;            // backend (Supabase or demo)
let user = null;
let devices = [];
let dev = null;            // current device row {id, name, state, last_seen}
let S = {};                // dev.state
let events = [];           // ascending by id
let pending = [];          // optimistic chat bubbles {key, text, kind, cmdId, failed}
let unsub = null;
let page = localStorage.getItem("notouch.page") || "home";
let sessionMinutes = null;
let delArm = null;         // two-tap delete

// ------------------------------------------------------------------ helpers
let toastTimer;
function toast(msg, alert = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("alert", alert);
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), alert ? 5000 : 2600);
}
function online() {
  if (!dev) return false;
  return Date.now() - Date.parse(dev.last_seen) < 60000;
}
function ago(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s} s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h} h ${m % 60 ? (m % 60) + " min" : ""}`.trim();
  return `${Math.floor(h / 24)} days`;
}
function hm(d) { return new Date(d).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
function dayLabel(d) {
  const x = new Date(d), now = new Date();
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (x.toDateString() === now.toDateString()) return "Today";
  if (x.toDateString() === y.toDateString()) return "Yesterday";
  return x.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}
function fmtMin(sec) {
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min`;
}
// Only redraw a region if its HTML changed and you're not typing in it.
function put(el, html) {
  if (!el) return;
  if (el.contains(document.activeElement) && document.activeElement.matches("input, textarea")) return;
  if (el.__html !== html) { el.innerHTML = html; el.__html = html; }
}

// ------------------------------------------------------------------ commands
async function cmd(kind, args = {}, opts = {}) {
  if (!dev) return null;
  if (!online() && !opts.quiet) toast("Your PC is offline. It will run this when it's back.");
  try {
    const id = await api.command(dev.id, kind, args);
    api.watchCommand(id).then((r) => {
      if (!r) return;
      if (r.status === "error") toast((r.result && r.result.message) || "The PC couldn't do that", true);
      else if (opts.done && r.result && r.result.message) toast(r.result.message);
      opts.onDone && opts.onDone(r);
    });
    return id;
  } catch (e) {
    toast("Couldn't send: " + (e.message || e), true);
    return null;
  }
}

// ================================================================== backends
function loadConfig() {
  const own = JSON.parse(localStorage.getItem("notouch.config") || "null");
  return own && own.url && own.key ? own : window.NOTOUCH_CONFIG;
}

async function supabaseBackend() {
  const cfg = loadConfig();
  const { createClient } = await import("https://esm.sh/@supabase/supabase-js@2");
  const sb = createClient(cfg.url, cfg.key, { auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true } });
  const waiters = new Map();   // command id -> resolve

  return {
    sb,
    async session() { const { data } = await sb.auth.getSession(); return data.session; },
    onAuth(fn) { sb.auth.onAuthStateChange((ev, s) => fn(ev, s)); },
    async signIn(email, password) { const { error } = await sb.auth.signInWithPassword({ email, password }); if (error) throw error; },
    async signUp(email, password) {
      const { data, error } = await sb.auth.signUp({ email, password, options: { emailRedirectTo: BASE_URL } });
      if (error) throw error;
      return !!data.session;
    },
    async forgot(email) { const { error } = await sb.auth.resetPasswordForEmail(email, { redirectTo: BASE_URL }); if (error) throw error; },
    async setPassword(password) { const { error } = await sb.auth.updateUser({ password }); if (error) throw error; },
    async signOut() { await sb.auth.signOut(); },
    async devices() {
      const { data, error } = await sb.from("devices").select("id,name,state,last_seen").order("last_seen", { ascending: false });
      if (error) throw error;
      return data || [];
    },
    async device(id) {
      const { data } = await sb.from("devices").select("id,name,state,last_seen").eq("id", id).maybeSingle();
      return data;
    },
    async rename(id, name) { const { error } = await sb.from("devices").update({ name }).eq("id", id); if (error) throw error; },
    async events(id) {
      const { data, error } = await sb.from("events").select("id,kind,title,body,data,created_at").eq("device_id", id)
        .order("id", { ascending: false }).limit(200);
      if (error) throw error;
      return (data || []).reverse();
    },
    async command(device_id, kind, args) {
      const { data, error } = await sb.from("commands").insert({ device_id, kind, args }).select("id").single();
      if (error) throw error;
      return data.id;
    },
    watchCommand(id) {
      return new Promise((resolve) => {
        let done = false;
        const finish = (r) => { if (!done) { done = true; waiters.delete(id); resolve(r); } };
        waiters.set(id, finish);
        (async () => {   // poll as a fallback for realtime, up to 20 s
          for (let i = 0; i < 10 && !done; i++) {
            await sleep(2000);
            if (done) return;
            const { data } = await sb.from("commands").select("id,status,result").eq("id", id).maybeSingle();
            if (data && (data.status === "done" || data.status === "error")) finish(data);
          }
          finish(null);
        })();
      });
    },
    async screen(id) {
      const { data } = await sb.from("screens").select("image,title,taken_at").eq("device_id", id).maybeSingle();
      return data;
    },
    subscribe(id, h) {
      const ch = sb.channel("notouch-" + id)
        .on("postgres_changes", { event: "UPDATE", schema: "public", table: "devices", filter: `id=eq.${id}` }, (p) => h.device(p.new))
        .on("postgres_changes", { event: "INSERT", schema: "public", table: "events", filter: `device_id=eq.${id}` }, (p) => h.event(p.new))
        .on("postgres_changes", { event: "*", schema: "public", table: "screens", filter: `device_id=eq.${id}` }, () => h.screen())
        .on("postgres_changes", { event: "UPDATE", schema: "public", table: "commands", filter: `device_id=eq.${id}` }, (p) => {
          const w = waiters.get(p.new.id);
          if (w && (p.new.status === "done" || p.new.status === "error")) w(p.new);
        })
        .subscribe((status) => h.status && h.status(status));
      return () => sb.removeChannel(ch);
    },
  };
}

// ------------------------------------------------------------------ demo backend
function demoBackend() {
  const now = () => new Date().toISOString();
  const t0 = Date.now() / 1000;
  let eid = 100, cid = 1;
  const handlers = [];
  const state = {
    pc: { name: "Studio PC", version: "1.2.0" },
    agent: { name: "Atlas", title: "Atlas", status: "working", summary: "Running the test suite after fixing the date parser in invoices.py.", at: hm(Date.now() - 90000), checking: false, next_check: 74 },
    session: { instructions: "Run for at least 1 hour. Work through the open issues one by one, run the tests after each fix, commit but never push.", minutes: 60, started_at: t0 - 1560, until: t0 + 2040, steps: 9, tasks_done: 2, paused: false, reason: "", last_action: "Asked Atlas to run the tests for issue #42", last_message: "Run the full test suite and tell me what fails.", report_every: 15 },
    deciding: false,
    brain: { busy: false, step: "", task: "" },
    queue: [{ goal: "Update the README screenshots", source: "Alex Kim via Teams" }],
    inbox: [
      { id: 7, kind: "message", title: "Sam asked for something", body: "Can you send me the export from yesterday's run?", hm: "10:42", actions: [{ id: "agent", label: "Give to agent" }, { id: "reply", label: "Reply" }, { id: "trust", label: "Trust Sam" }, { id: "dismiss", label: "Dismiss" }], busy: false, error: "" },
      { id: 6, kind: "reply", title: "Tell Alex Kim it's done?", body: "Hi Alex, the invoice date bug is fixed and the tests pass.", hm: "10:15", actions: [{ id: "send", label: "Send" }, { id: "dismiss", label: "Not now" }], busy: false, error: "" },
    ],
    alerts: [{ id: 3, title: "Incoming call", app: "Microsoft Teams", text: "Alex Kim, Incoming call", hm: hm(Date.now() - 40000), sent: 1 }],
    duties: [
      { id: "d1", name: "Watch Teams", instruction: "Read Teams every 4 minutes. Work on requests from Alex Kim in Atlas. Ask me about everyone else.", app: "Teams", window: "Microsoft Teams", mode: "messages", every: 4, enabled: true, running: false, next_in: 140, last_note: "2 new messages, 1 handled" },
      { id: "d2", name: "Urgent mail", instruction: "Check Thunderbird for anything marked urgent and tell me.", app: "Thunderbird", window: "Mozilla Thunderbird", mode: "general", every: 15, enabled: false, running: false, next_in: null, last_note: "Nothing urgent" },
    ],
    people: [{ name: "Alex Kim", trusted: true, note: "Team lead" }, { name: "Sam", trusted: false, note: "Ops" }],
    feed: [
      { t: t0 - 60, hm: hm(Date.now() - 60000), text: "Atlas is working", kind: "working", detail: "Running the test suite" },
      { t: t0 - 400, hm: hm(Date.now() - 400000), text: "Duty ran: Watch Teams", kind: "duty", detail: "2 new messages, 1 handled" },
      { t: t0 - 900, hm: hm(Date.now() - 900000), text: "Session task done", kind: "done", detail: "Issue #41 fixed and committed" },
      { t: t0 - 1600, hm: hm(Date.now() - 1600000), text: "Work session started", kind: "session", detail: "60 min" },
    ],
    mover: { on: true, detail: "Next move in 3:12", moves: 14, idle: 48 },
    ai: { id: "claude_code", name: "Claude Code" }, ai_stats: { calls: 38, skipped: 112 },
    patterns: ["Most mornings you ask for the Teams summary around 9:30.", "Requests from Alex Kim usually become Atlas tasks.", "You never let it push to main without asking."],
    settings: { agent_name: "Atlas", hermes_title: "Atlas", watch_enabled: true, watch_minutes: 5, move_minutes: 5, alerts_enabled: true, alert_only_away: true, alert_keywords: "urgent, asap, emergency, call me", alert_repeats: 3, session_minutes: 60, session_permissions: "Approve reading and editing files and running tests. Commit is fine. Never push, deploy or delete without asking me.", report_every: 15 },
  };
  const device = { id: "demo", name: "Studio PC", state, last_seen: now() };
  const evs = [
    { id: 90, kind: "chat", title: "you", body: "Work with Atlas for 1 hour on the open issues", data: {}, created_at: new Date(Date.now() - 1620000).toISOString() },
    { id: 91, kind: "chat", title: "agent", body: "Looking at Atlas", data: { step: true }, created_at: new Date(Date.now() - 1610000).toISOString() },
    { id: 92, kind: "chat", title: "agent", body: "Started a 60 min work session. I'll go through the open issues one at a time, run the tests after each fix and commit, but I won't push. You'll get a progress note every 15 minutes.", data: {}, created_at: new Date(Date.now() - 1600000).toISOString() },
    { id: 93, kind: "progress", title: "15 min in", body: "1 task done (issue #41). Now on issue #42, the date parser.", data: {}, created_at: new Date(Date.now() - 700000).toISOString() },
    { id: 94, kind: "chat", title: "you", body: "Open Teams and tell me my unread messages", data: {}, created_at: new Date(Date.now() - 300000).toISOString() },
    { id: 95, kind: "chat", title: "agent", body: "Opened Microsoft Teams", data: { step: true }, created_at: new Date(Date.now() - 295000).toISOString() },
    { id: 96, kind: "chat", title: "agent", body: "Read the chat list", data: { step: true }, created_at: new Date(Date.now() - 290000).toISOString() },
    { id: 97, kind: "chat", title: "agent", body: "You have 2 unread chats:\n- Alex Kim: \"Can you check the invoice export before lunch?\"\n- Sam: \"Send me yesterday's export when you can.\"\nAlex is trusted, so I queued the invoice check for Atlas. Sam's is in your inbox.", data: {}, created_at: new Date(Date.now() - 280000).toISOString() },
  ];
  const emit = (fn) => handlers.forEach((h) => fn(h));
  const pushEvent = (kind, title, body, data = {}) => { const e = { id: ++eid, kind, title, body, data, created_at: now() }; evs.push(e); emit((h) => h.event(e)); };
  const touch = () => { device.last_seen = now(); emit((h) => h.device(structuredClone(device))); };
  setInterval(() => { device.last_seen = now(); state.agent.next_check = Math.max(0, (state.agent.next_check || 0) - 5); emit((h) => h.device(structuredClone(device))); }, 5000);

  async function act(kind, args) {
    await sleep(500);
    switch (kind) {
      case "ask": {
        pushEvent("chat", "you", args.text);
        state.brain = { busy: true, step: "Reading the screen", task: args.text }; touch();
        await sleep(1200); pushEvent("chat", "agent", "Looked at Atlas", { step: true });
        await sleep(1000); state.brain = { busy: false, step: "", task: "" };
        pushEvent("chat", "agent", "This is the demo, so nothing on a real PC happened. With your PC connected I'd do that now and report back here.");
        touch(); return { ok: true, message: "" };
      }
      case "send": pushEvent("chat", "agent", "Typed into Atlas: " + args.text, { step: true }); return { ok: true, message: "Sent to Atlas" };
      case "check": state.agent.at = hm(Date.now()); state.agent.next_check = 300; touch(); return { ok: true, message: "Checked" };
      case "screen": return { ok: true, message: "" };
      case "session_stop": state.session = null; touch(); return { ok: true, message: "Session stopped" };
      case "session_resume": if (state.session) state.session.paused = false; touch(); return { ok: true };
      case "session_extend": if (state.session) state.session.until += (args.minutes || 30) * 60; touch(); return { ok: true, message: `Added ${args.minutes} min` };
      case "session_start": {
        const t = Date.now() / 1000;
        state.session = { instructions: args.instructions, minutes: args.minutes, started_at: t, until: t + args.minutes * 60, steps: 0, tasks_done: 0, paused: false, reason: "", last_action: "Starting", last_message: "", report_every: 15 };
        touch(); pushEvent("chat", "agent", `Started a ${args.minutes} min work session.`); return { ok: true };
      }
      case "inbox_act": state.inbox = state.inbox.filter((i) => i.id !== args.id); touch(); return { ok: true, message: "Done" };
      case "alert_ack": state.alerts = args.id ? state.alerts.filter((a) => a.id !== args.id) : []; touch(); return { ok: true };
      case "duty_toggle": { const d = state.duties.find((x) => x.id === args.id); if (d) d.enabled = args.on; touch(); return { ok: true }; }
      case "duty_run": return { ok: true, message: "Running the duty" };
      case "duty_delete": state.duties = state.duties.filter((x) => x.id !== args.id); touch(); return { ok: true };
      case "duty_save": {
        const d = args.duty;
        if (d.id) Object.assign(state.duties.find((x) => x.id === d.id) || {}, d);
        else state.duties.push({ ...d, id: "d" + Date.now(), running: false, next_in: d.enabled ? d.every * 60 : null, last_note: "" });
        touch(); return { ok: true, message: "Duty saved" };
      }
      case "person_save": { const p = state.people.find((x) => x.name === args.name); if (p) Object.assign(p, args); else state.people.push({ ...args }); touch(); return { ok: true }; }
      case "person_delete": state.people = state.people.filter((x) => x.name !== args.name); touch(); return { ok: true };
      case "mover": state.mover.on = !!args.on; touch(); return { ok: true };
      case "set": state.settings[args.key] = args.value; touch(); return { ok: true };
      case "open_app": return { ok: true, message: "Opened " + args.name };
    }
    return { ok: false, message: "Unknown command" };
  }
  const results = new Map();
  return {
    demo: true,
    async session() { return { user: { email: "demo@example.com" } }; },
    onAuth() {},
    async signOut() { location.href = BASE_URL; },
    async devices() { return [structuredClone(device)]; },
    async device() { return structuredClone(device); },
    async rename(id, name) { device.name = name; touch(); },
    async events() { return structuredClone(evs); },
    async command(_d, kind, args) { const id = ++cid; results.set(id, act(kind, args)); return id; },
    async watchCommand(id) { const r = await results.get(id); return { id, status: r.ok ? "done" : "error", result: r }; },
    async screen() {
      const c = document.createElement("canvas"); c.width = 1280; c.height = 720;
      const g = c.getContext("2d");
      g.fillStyle = "#1e1e1e"; g.fillRect(0, 0, 1280, 720);
      g.fillStyle = "#2d2d30"; g.fillRect(0, 0, 1280, 40); g.fillRect(0, 40, 260, 680);
      g.fillStyle = "#d4d4d4"; g.font = "20px Segoe UI, sans-serif"; g.fillText("Atlas - working", 16, 27);
      ["Fix date parser", "Run tests", "Commit"].forEach((t, i) => g.fillText(t, 20, 90 + i * 36));
      g.fillStyle = "#3a7bd5"; g.fillRect(300, 80, 640, 90); g.fillStyle = "#fff"; g.fillText("Run the full test suite and tell me what fails.", 320, 130);
      g.fillStyle = "#2d2d30"; g.fillRect(300, 200, 900, 160); g.fillStyle = "#d4d4d4";
      g.fillText("Running 214 tests...  212 passed, 2 failed (test_dates.py)", 320, 250);
      return { image: c.toDataURL("image/jpeg", 0.8), title: "Atlas", taken_at: now() };
    },
    subscribe(_id, h) { handlers.push(h); h.status && h.status("SUBSCRIBED"); return () => handlers.splice(handlers.indexOf(h), 1); },
  };
}

// ================================================================== auth screens
let authMode = "signin";
function showAuth(msg = "", err = false) {
  $("#app").hidden = true; $("#recover").hidden = true; $("#auth").hidden = false;
  setAuthMode(authMode);
  authMsg(msg, err);
  const own = JSON.parse(localStorage.getItem("notouch.config") || "null");
  $("#sh-url").value = own?.url || ""; $("#sh-key").value = own?.key || "";
}
function authMsg(m, err = false) { const el = $("#auth-msg"); el.textContent = m; el.classList.toggle("err", err); }
function setAuthMode(m) {
  authMode = m;
  $("#auth-pass-row").hidden = m === "forgot";
  $("#auth-pass").required = m !== "forgot";
  $("#auth-pass").autocomplete = m === "signup" ? "new-password" : "current-password";
  $("#auth-go").textContent = { signin: "Sign in", signup: "Create account", forgot: "Send reset link" }[m];
  $("#auth-switch").textContent = m === "signin" ? "Create an account" : "I have an account";
  $("#auth-forgot").hidden = m !== "signin";
  $("#auth-sub").textContent = { signin: "Sign in to control your PC from anywhere.", signup: "Use the same email you'll sign in with on the PC.", forgot: "We'll email you a link to set a new password." }[m];
}
$("#auth-switch").onclick = () => { setAuthMode(authMode === "signin" ? "signup" : "signin"); authMsg(""); };
$("#auth-forgot").onclick = () => { setAuthMode("forgot"); authMsg(""); };
$("#auth-form").onsubmit = async (e) => {
  e.preventDefault();
  const email = $("#auth-email").value.trim(), pass = $("#auth-pass").value;
  const btn = $("#auth-go"); btn.disabled = true;
  authMsg(authMode === "forgot" ? "Sending..." : "One moment...");
  try {
    if (authMode === "signin") { await api.signIn(email, pass); authMsg(""); }
    else if (authMode === "signup") {
      const signedIn = await api.signUp(email, pass);
      if (!signedIn) { setAuthMode("signin"); authMsg("Check your email and tap the confirmation link, then sign in here."); }
    } else { await api.forgot(email); setAuthMode("signin"); authMsg("If that email has an account, a reset link is on its way."); }
  } catch (err) {
    authMsg(err.message || String(err), true);
  } finally { btn.disabled = false; }
};
$("#sh-save").onclick = () => {
  const url = $("#sh-url").value.trim().replace(/\/+$/, ""), key = $("#sh-key").value.trim();
  if (!/^https:\/\/.+/.test(url) || key.length < 20) return authMsg("Enter a https:// project URL and its publishable key.", true);
  localStorage.setItem("notouch.config", JSON.stringify({ url, key }));
  location.reload();
};
$("#sh-reset").onclick = () => { localStorage.removeItem("notouch.config"); location.reload(); };
$("#rec-go").onclick = async () => {
  const p = $("#rec-pass").value;
  if (p.length < 6) { $("#rec-msg").textContent = "At least 6 characters."; return; }
  try { await api.setPassword(p); history.replaceState(null, "", BASE_URL); $("#recover").hidden = true; toast("Password saved"); start(); }
  catch (e) { $("#rec-msg").textContent = e.message || String(e); }
};

// ================================================================== navigation
function buildNav() {
  const counts = { inbox: (S.inbox || []).length };
  put($("#side-nav"), PAGES.map((p) => `<button class="nav-item ${p.id === page ? "active" : ""}" data-go="${p.id}">
    <span class="nav-icon" style="background:${p.color}">${svg(p.icon)}</span>${p.label}
    ${counts[p.id] ? `<span class="badge">${counts[p.id]}</span>` : ""}</button>`).join(""));
  put($("#tabbar"), PAGES.filter((p) => p.id !== "settings").map((p) => `<button class="tab ${p.id === page ? "active" : ""}" data-go="${p.id}">
    ${svg(p.icon)}<span>${p.label}</span>${counts[p.id] ? `<span class="badge">${counts[p.id]}</span>` : ""}</button>`).join(""));
}
function go(p) {
  if (!PAGES.some((x) => x.id === p)) p = "home";
  page = p; localStorage.setItem("notouch.page", p);
  document.body.classList.toggle("on-chat", p === "chat");
  $$(".page").forEach((el) => el.classList.toggle("active", el.dataset.page === p));
  $("#top-title").textContent = PAGES.find((x) => x.id === p).label;
  $("#main").scrollTop = 0;
  render();
  if (p === "chat") { scrollChat(true); if (!isTouch) $("#msg").focus(); }
}
$("#main").addEventListener("scroll", () => $(".topbar").classList.toggle("scrolled", $("#main").scrollTop > 30));

// ================================================================== render
function render() {
  if (!dev) return;
  buildNav();
  const on = online();
  $("#online-dot").classList.toggle("on", on);
  $("#device-name").textContent = dev.name;
  $("#side-device").textContent = `${dev.name} · ${on ? "online" : "offline"}`;
  const ai = S.ai ? `AI: <b>${esc(S.ai.name)}</b><br>` : "";
  put($("#side-foot"), `<button class="device-btn" id="side-dev"><span class="dot ${on ? "on" : ""}"></span><span>${esc(dev.name)}</span></button><div style="margin-top:8px">${ai}${on ? "Online" : "Last seen " + esc(ago(Date.now() - Date.parse(dev.last_seen))) + " ago"}</div>`);
  const b = $("#banner");
  if (!on) { b.hidden = false; b.textContent = `Your PC is offline. Last seen ${ago(Date.now() - Date.parse(dev.last_seen))} ago. Commands will wait until it's back.`; }
  else b.hidden = true;

  if (page === "home") renderHome();
  if (page === "chat") renderChat();
  if (page === "inbox") renderInbox();
  if (page === "duties") renderDuties();
  if (page === "activity") renderActivity();
  if (page === "settings") renderSettings();
}

const STATUS = {
  working: ["Working", "working"], waiting: ["Needs you", "waiting"], finished: ["Finished", "finished"], idle: ["Idle", "idle"],
  error: ["Couldn't check", "error"], not_visible: ["Window not found", "not_visible"],
};
function renderHome() {
  const a = S.agent || {};
  const [label, cls] = STATUS[a.status] || ["Not checked yet", ""];
  const foot = [];
  if (a.checking) foot.push('<span><span class="spin"></span> Checking now</span>');
  else if (a.at) foot.push(`<span>Checked at ${esc(a.at)}</span>`);
  if (!a.checking && a.next_check != null && S.settings?.watch_enabled) foot.push(`<span>Next check in ${esc(fmtMin(a.next_check))}</span>`);
  if (S.deciding) foot.push("<span>The AI is choosing the next step</span>");
  const hero = $("#hero");
  hero.className = "hero " + cls;
  put(hero, `<div class="hero-tag"><i></i>${esc(a.name || S.settings?.agent_name || "Agent")}</div>
    <div class="hero-status">${esc(label)}</div>
    <div class="hero-summary">${esc(a.summary || (a.status ? "" : "Press Check now to see what it's doing."))}</div>
    <div class="hero-foot">${foot.join("")}</div>`);

  put($("#alerts"), (S.alerts || []).map((x) => `<div class="alert-card"><div class="ring">${svg("bell")}</div>
    <div class="a-main"><div class="a-title">${esc(x.title)}</div><div class="a-text">${esc(x.app)} · ${esc(x.text)} · ${esc(x.hm)}</div></div>
    <button class="btn small" data-ack="${esc(x.id)}">Got it</button></div>`).join(""));

  const m = S.mover || {};
  put($("#quick"), `
    <button class="qa" data-act="check"><span class="qa-icon" style="background:var(--blue)">${svg("refresh")}</span><b>Check now</b><span class="sub">${a.checking ? "Checking..." : "Ask the AI"}</span></button>
    <button class="qa" data-act="screen"><span class="qa-icon" style="background:var(--indigo)">${svg("screen")}</span><b>Screen</b><span class="sub">See the PC</span></button>
    <button class="qa toggle ${m.on ? "on" : ""}" data-act="mover"><span class="qa-icon" style="background:var(--gray)">${svg("mouse")}</span><b>Mouse mover</b><span class="sub">${m.on ? "On" : "Off"}</span></button>`);

  const s = S.session;
  if (s) {
    const now = Date.now() / 1000;
    const total = Math.max(1, s.until - s.started_at), done = Math.min(total, Math.max(0, now - s.started_at));
    const left = s.until - now;
    const state = s.paused ? "Paused" : S.deciding ? "Choosing the next step" : left > 0 ? "Running" : "Wrapping up";
    put($("#session"), `<div class="group session">
      <div class="session-head"><span class="session-state ${s.paused ? "paused" : ""}">${esc(state)}</span>
        <span class="session-time">${esc(fmtMin(done))} of ${esc(fmtMin(total))}${left > 0 ? ` · ${esc(fmtMin(left))} left` : ""}</span></div>
      ${s.paused && s.reason ? `<div class="card-err">${esc(s.reason)}</div>` : ""}
      <div class="session-instr">${esc(s.instructions)}</div>
      <div class="progress"><i style="width:${(done / total * 100).toFixed(1)}%"></i></div>
      <div class="session-stats"><span>${esc(s.steps || 0)} messages sent</span><span>${esc(s.tasks_done || 0)} tasks done</span>${s.report_every ? `<span>Report every ${esc(s.report_every)} min</span>` : ""}</div>
      ${s.last_action ? `<div class="session-last"><div class="sub">Last step</div>${esc(s.last_action)}</div>` : ""}
      <div class="session-actions">
        ${s.paused ? '<button class="btn primary" data-act="session_resume">Resume</button>' : ""}
        <button class="btn" data-act="session_extend">+30 min</button>
        <button class="btn danger" data-act="session_stop">Stop</button>
      </div></div>`);
  } else {
    if (sessionMinutes == null) sessionMinutes = Number(S.settings?.session_minutes) || 60;
    put($("#session"), `<div class="group session-form">
      <div class="sub">Give it instructions and a time. It keeps the agent busy until the time is up, and asks you only about risky steps.</div>
      <textarea id="s-instr" placeholder="Work through the open issues one by one. Run the tests after each fix. Commit, but never push."></textarea>
      <div class="chips">${[30, 60, 120, 240].map((n) => `<button class="chip ${n === sessionMinutes ? "sel" : ""}" data-min="${n}">${n < 60 ? n + " min" : n / 60 + " h"}</button>`).join("")}</div>
      <button class="btn primary wide" data-act="session_start">Start work session</button></div>`);
  }
  const st = S.ai_stats;
  $("#ai-stats").textContent = st && st.calls + st.skipped ? `AI today: ${st.calls} used, ${st.skipped} skipped because nothing changed.${S.queue?.length ? ` ${S.queue.length} waiting in the work queue.` : ""}` : "";
}

// ------------------------------------------------------------------ chat
function chatItems() {
  const items = events.filter((e) => e.kind === "chat" || e.kind === "progress");
  return items;
}
function renderChat() {
  const box = $("#chat");
  const items = chatItems();
  const nearBottom = box.__html == null || $("#main").scrollHeight - $("#main").scrollTop - $("#main").clientHeight < 140;
  let html = "", last = 0;
  if (!items.length && !pending.length) {
    html = `<div class="chat-empty"><h3>Tell NoTouch what to do</h3><p>It can drive your agent, open apps, read windows and learn your habits.</p>
      <div class="suggest">${["Open Teams and tell me my unread messages", "Work with " + (S.settings?.agent_name || "Hermes") + " for 1 hour on the open issues",
        "Check Thunderbird for anything urgent", "What did I do today?"].map((t) => `<button data-suggest="${esc(t)}">${esc(t)}</button>`).join("")}</div></div>`;
  }
  for (const e of items) {
    const t = Date.parse(e.created_at);
    if (t - last > 10 * 60 * 1000) html += `<div class="msg-time">${esc(dayLabel(t))} ${esc(hm(t))}</div>`;
    last = t;
    if (e.kind === "progress") html += `<div class="msg-progress"><b>${esc(e.title)}</b>${e.body ? " · " + esc(e.body) : ""}</div>`;
    else if (e.data && e.data.step) html += `<div class="msg-step">${esc(e.body)}</div>`;
    else html += `<div class="msg ${e.title === "you" ? "you" : "agent"}">${esc(e.body)}</div>`;
  }
  for (const p of pending) html += `<div class="msg you ${p.done ? "" : "pending"}">${esc(p.text)}</div>${p.failed ? '<div class="msg-step">Not delivered</div>' : p.kind === "send" && p.done ? '<div class="msg-step">Typed into the agent</div>' : ""}`;
  if (S.brain && S.brain.busy) html += `<div class="typing"><i></i><i></i><i></i></div>${S.brain.step ? `<div class="typing-note">${esc(S.brain.step)}</div>` : ""}`;
  else if (pending.some((p) => !p.done && p.kind === "ask")) html += `<div class="typing"><i></i><i></i><i></i></div><div class="typing-note">${online() ? "Sending to your PC" : "Waiting for your PC to come online"}</div>`;
  if (box.__html !== html) { box.innerHTML = html; box.__html = html; if (nearBottom) scrollChat(); }
  $("#send").disabled = !$("#msg").value.trim();
}
function scrollChat() { requestAnimationFrame(() => requestAnimationFrame(() => { const m = $("#main"); m.scrollTop = m.scrollHeight; })); }
async function sendChat(text) {
  text = (text || "").trim();
  if (!text) return;
  const kind = $("#direct").checked ? "send" : "ask";
  const p = { key: Math.random(), text, kind, done: false };
  pending.push(p);
  $("#msg").value = ""; autosize();
  renderChat(); scrollChat(true);
  const id = await cmd(kind, { text }, { quiet: true, onDone: (r) => {
    if (r.status === "error") p.failed = true;
    p.done = true;
    // an "ask" is echoed back as a chat event; a direct send isn't
    if (kind === "ask" && !p.failed) setTimeout(() => { pending = pending.filter((x) => x !== p); renderChat(); }, 4000);
    renderChat();
  } });
  if (!id) { p.failed = true; p.done = true; renderChat(); }
}
function autosize() { const t = $("#msg"); t.style.height = "auto"; t.style.height = Math.min(140, t.scrollHeight) + "px"; $("#send").disabled = !t.value.trim(); }
$("#msg").addEventListener("input", autosize);
$("#msg").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !isTouch && !e.isComposing) { e.preventDefault(); sendChat($("#msg").value); }
});
$("#send").onclick = () => sendChat($("#msg").value);
$("#send").innerHTML = svg("up");
$("#gear").innerHTML = svg("gear");

// ------------------------------------------------------------------ inbox
function renderInbox() {
  const items = S.inbox || [];
  put($("#inbox"), items.length ? items.map((i) => `<div class="card">
    <div class="card-head"><span class="kind-tag">${esc({ message: "Message", draft: "Draft", reply: "Reply" }[i.kind] || i.kind)}</span><span class="card-time">${esc(i.hm)}</span></div>
    <div class="card-title" style="margin-top:4px">${esc(i.title)}</div>
    ${i.body ? `<div class="card-body quote">${esc(i.body)}</div>` : ""}
    ${i.error ? `<div class="card-err">${esc(i.error)}</div>` : ""}
    <div class="card-actions">${i.busy ? '<span class="sub"><span class="spin"></span> Working on it</span>' :
      (i.actions || []).map((a, n) => `<button class="btn ${n === 0 ? "primary" : ""} small" data-inbox="${esc(i.id)}" data-action="${esc(a.id)}">${esc(a.label)}</button>`).join("")}</div>
  </div>`).join("") : '<div class="group empty"><b>All clear</b>Nothing is waiting for you.</div>');
}

// ------------------------------------------------------------------ duties + people + patterns
function renderDuties() {
  const ds = S.duties || [];
  put($("#duties"), ds.length ? ds.map((d) => `<div class="card duty">
    <div class="cell-main" data-edit="${esc(d.id)}">
      <div class="duty-name">${esc(d.name)}</div>
      <div class="duty-meta">Every ${esc(d.every)} min · ${esc(d.app || d.window || "Whole screen")} · ${d.mode === "general" ? "General" : "Messages"}${d.running ? " · running now" : d.enabled && d.next_in != null ? ` · next in ${esc(fmtMin(d.next_in))}` : ""}</div>
      ${d.last_note ? `<div class="duty-note">${esc(d.last_note)}</div>` : ""}
      <div class="duty-tools">
        <button class="btn small" data-run="${esc(d.id)}">${d.running ? '<span class="spin"></span>' : "Run now"}</button>
        <button class="btn small" data-edit="${esc(d.id)}">Edit</button>
        <button class="btn small danger" data-del-duty="${esc(d.id)}">${delArm === "duty:" + d.id ? "Tap to delete" : "Delete"}</button>
      </div>
    </div>
    <input type="checkbox" class="switch" data-duty-toggle="${esc(d.id)}" ${d.enabled ? "checked" : ""} aria-label="Duty on">
  </div>`).join("") : '<div class="group empty"><b>No duties yet</b>Add one to have the agent keep an eye on an app for you.</div>');

  const ps = S.people || [];
  put($("#people"), ps.length ? `<div class="group list">${ps.map((p) => `<div class="cell">
    <span class="person-avatar ${p.trusted ? "trusted" : ""}">${esc((p.name || "?").trim().charAt(0).toUpperCase())}</span>
    <div class="cell-main"><div>${esc(p.name)}</div><div class="sub">${p.trusted ? "Trusted: their requests become work automatically" : "Asks you first"}${p.note ? " · " + esc(p.note) : ""}</div></div>
    <input type="checkbox" class="switch" data-trust="${esc(p.name)}" ${p.trusted ? "checked" : ""} aria-label="Trusted">
    <button class="btn plain danger small" data-del-person="${esc(p.name)}">${delArm === "person:" + p.name ? "Sure?" : "Remove"}</button>
  </div>`).join("")}</div>` : '<div class="group empty">No people yet. Add the people whose messages the agent should know about.</div>');

  const pats = S.patterns || [];
  put($("#patterns"), pats.length ? `<div class="group">${pats.map((p) => `<div class="pattern">${esc(p)}</div>`).join("")}</div>`
    : '<div class="group empty">Nothing learned yet. The more you use it, the more it picks up your habits.</div>');
}

function dutySheet(d) {
  const isNew = !d;
  d = d ? { ...d } : { id: "", name: "", instruction: "", app: "", window: "", mode: "messages", every: 5, enabled: true };
  openSheet(`<div class="sheet-head"><button class="btn plain" data-close>Cancel</button><h3>${isNew ? "New duty" : "Edit duty"}</h3><button class="btn plain" id="dsave"><b>Save</b></button></div>
    <div class="group form">
      <label class="field"><span>Name</span><input id="d-name" value="${esc(d.name)}" placeholder="Watch Teams"></label>
      <label class="field"><span>App</span><input id="d-app" value="${esc(d.app)}" placeholder="Teams"></label>
      <label class="field"><span>Window</span><input id="d-win" value="${esc(d.window)}" placeholder="Part of the window title, empty = whole screen"></label>
    </div>
    <div class="group form"><label class="field stack"><span>What should it do?</span>
      <textarea id="d-instr" placeholder="Every few minutes read Teams. Work on requests from my lead. Ask me about everyone else.">${esc(d.instruction)}</textarea></label></div>
    <div class="group list">
      <div class="cell"><div class="cell-main">Kind<div class="sub">Messages reads chats and handles requests. General follows your instruction.</div></div>
        <div class="seg" id="d-mode"><button data-mode="messages" class="${d.mode !== "general" ? "sel" : ""}">Messages</button><button data-mode="general" class="${d.mode === "general" ? "sel" : ""}">General</button></div></div>
      <div class="cell"><div class="cell-main">Every</div><div class="stepper" id="d-every"><button data-s="-1">&minus;</button><span>${esc(d.every)} min</span><button data-s="1">+</button></div></div>
      <div class="cell"><div class="cell-main">On</div><input type="checkbox" class="switch" id="d-on" ${d.enabled ? "checked" : ""}></div>
    </div>
    ${isNew ? "" : `<div class="sheet-foot"><span></span><button class="btn danger" id="d-del">Delete duty</button></div>`}`);
  let every = Number(d.every) || 5, mode = d.mode || "messages";
  $("#d-every").onclick = (e) => { const s = e.target.dataset.s; if (!s) return; every = Math.max(1, Math.min(1440, every + Number(s))); $("#d-every span").textContent = every + " min"; };
  $("#d-mode").onclick = (e) => { const m = e.target.dataset.mode; if (!m) return; mode = m; $$("#d-mode button").forEach((b) => b.classList.toggle("sel", b.dataset.mode === m)); };
  $("#dsave").onclick = async () => {
    const duty = { id: d.id, name: $("#d-name").value.trim(), instruction: $("#d-instr").value.trim(), app: $("#d-app").value.trim(),
      window: $("#d-win").value.trim(), mode, every, enabled: $("#d-on").checked };
    if (!duty.instruction) return toast("Write what the duty should do");
    if (!duty.name) duty.name = duty.instruction.slice(0, 40);
    closeSheet();
    await cmd("duty_save", { duty }, { done: true });
  };
  const del = $("#d-del");
  if (del) del.onclick = async () => {
    if (del.dataset.armed) { closeSheet(); await cmd("duty_delete", { id: d.id }); }
    else { del.dataset.armed = "1"; del.textContent = "Tap again to delete"; }
  };
}

// ------------------------------------------------------------------ activity
function renderActivity() {
  const rows = [];
  for (const f of S.feed || []) rows.push({ t: (f.t || 0) * 1000, title: f.text, detail: f.detail, kind: f.kind });
  for (const e of events) {
    if (!["feed", "alert", "progress"].includes(e.kind)) continue;
    rows.push({ t: Date.parse(e.created_at), title: e.title, detail: e.body, kind: e.kind === "feed" ? (e.data?.kind || "info") : e.kind });
  }
  const seen = new Set();
  const list = rows.sort((a, b) => b.t - a.t).filter((r) => {
    const k = r.title + "|" + Math.round(r.t / 60000);
    if (seen.has(k)) return false;
    seen.add(k); return true;
  }).slice(0, 150);
  if (!list.length) return put($("#activity"), '<div class="group empty"><b>Nothing yet</b>Everything the agent does shows up here.</div>');
  let html = "", day = "";
  for (const r of list) {
    const d = dayLabel(r.t);
    if (d !== day) { if (day) html += "</div>"; html += `<h3 class="group-title">${esc(d)}</h3><div class="group">`; day = d; }
    html += `<div class="feed-item k-${esc(r.kind)}"><span class="feed-dot"></span><div style="min-width:0"><div class="t">${esc(r.title)}</div>${r.detail ? `<div class="d">${esc(r.detail)}</div>` : ""}</div><span class="hm">${esc(hm(r.t))}</span></div>`;
  }
  put($("#activity"), html + "</div>");
}

// ------------------------------------------------------------------ settings
const SET = {
  "set-agent": [
    ["agent_name", "text", "Agent name", "What your AI agent app is called"],
    ["hermes_title", "text", "Agent window", "Part of its window title"],
    ["watch_enabled", "bool", "Automatic checks", "Check the agent on a timer"],
    ["watch_minutes", "num", "Check every", "", 1, 240, 1, "min"],
  ],
  "set-session": [
    ["session_minutes", "num", "Default length", "", 15, 720, 15, "min"],
    ["report_every", "num", "Progress report every", "Sent to the chat while a session runs", 5, 120, 5, "min"],
    ["session_permissions", "area", "What it may approve on its own", "Everything else, and anything risky, it asks you first"],
  ],
  "set-alerts": [
    ["alerts_enabled", "bool", "Calls, meetings and urgent messages", "Read from notifications on the PC"],
    ["alert_only_away", "bool", "Only when I'm away", "After a minute without keyboard or mouse"],
    ["alert_keywords", "text", "Urgent words", "Comma separated"],
    ["alert_repeats", "num", "Ping me up to", "", 1, 10, 1, "times"],
  ],
  "set-mover": [["move_minutes", "num", "Move after idle", "", 1, 240, 1, "min"]],
};
function renderSettings() {
  const st = S.settings || {};
  for (const [box, rows] of Object.entries(SET)) {
    put($("#" + box), rows.map(([k, type, label, sub, lo, hi, step, unit]) => {
      const v = st[k];
      const main = `<div class="cell-main"><div>${esc(label)}</div>${sub ? `<div class="sub">${esc(sub)}</div>` : ""}</div>`;
      if (type === "bool") return `<div class="cell">${main}<input type="checkbox" class="switch" data-set="${k}" ${v ? "checked" : ""}></div>`;
      if (type === "num") return `<div class="cell">${main}<div class="stepper" data-num="${k}" data-lo="${lo}" data-hi="${hi}" data-step="${step}"><button data-d="-1">&minus;</button><span>${esc(v ?? "-")} ${esc(unit)}</span><button data-d="1">+</button></div></div>`;
      if (type === "area") return `<div class="cell" style="display:block">${main}</div><div class="cell-text"><textarea data-set="${k}" placeholder="Approve reading and editing files and running tests. Never push or deploy.">${esc(v ?? "")}</textarea></div>`;
      return `<div class="cell">${main}<input class="cell-input" data-set="${k}" value="${esc(v ?? "")}"></div>`;
    }).join(""));
  }
  const r = $("#dev-rename");
  if (document.activeElement !== r) r.value = dev.name;
  $("#acct-email").textContent = user?.email || "-";
}
function setSetting(k, v) {
  S.settings = { ...(S.settings || {}), [k]: v };
  cmd("set", { key: k, value: v });
}
document.addEventListener("change", (e) => {
  const t = e.target;
  if (t.dataset.set) setSetting(t.dataset.set, t.type === "checkbox" ? t.checked : t.value.trim());
  if (t.dataset.dutyToggle) cmd("duty_toggle", { id: t.dataset.dutyToggle, on: t.checked });
  if (t.dataset.trust) {
    const p = (S.people || []).find((x) => x.name === t.dataset.trust);
    cmd("person_save", { name: t.dataset.trust, trusted: t.checked, note: p?.note || "" });
  }
  if (t.id === "dev-rename") {
    const name = t.value.trim();
    if (name && name !== dev.name) api.rename(dev.id, name).then(() => { dev.name = name; render(); toast("Renamed"); }, (err) => toast(err.message, true));
  }
});

// ------------------------------------------------------------------ sheets & viewer
function openSheet(html) {
  $("#sheet").innerHTML = html;
  $("#sheet-wrap").hidden = false;
}
function closeSheet() { $("#sheet-wrap").hidden = true; $("#sheet").innerHTML = ""; }
$("#sheet-wrap").addEventListener("click", (e) => { if (e.target.id === "sheet-wrap" || e.target.closest("[data-close]")) closeSheet(); });

let screenWaitFrom = 0;
async function openScreen(request = true) {
  $("#viewer").hidden = false;
  if (request) {
    screenWaitFrom = Date.now();
    $("#viewer-wait").hidden = false;
    $("#viewer-wait").textContent = online() ? "Asking the PC for a screenshot..." : "Your PC is offline. Showing the last screenshot.";
    await cmd("screen", {}, { quiet: true });
    if (api.demo) setTimeout(showScreen, 900);
  }
  showScreen(true);
}
async function showScreen(initial = false) {
  if ($("#viewer").hidden) return;
  const s = await api.screen(dev.id);
  if (!s) { if (!online()) $("#viewer-wait").textContent = "No screenshot yet."; return; }
  const fresh = Date.parse(s.taken_at) >= screenWaitFrom - 2000;
  if (initial && !fresh && online()) { if (!$("#viewer-img").src) setImg(s, true); return; }
  setImg(s, !fresh);
  if (fresh) $("#viewer-wait").hidden = true;
}
function setImg(s, old) {
  $("#viewer-img").src = s.image;
  $("#viewer-title").textContent = `${s.title || "Whole screen"} · ${hm(s.taken_at)}${old ? " (old)" : ""}`;
}
$("#viewer-close").onclick = () => { $("#viewer").hidden = true; };
$("#viewer-refresh").onclick = () => openScreen(true);
$("#viewer-img").onclick = () => $("#viewer-img").classList.toggle("zoom");

function devicePicker() {
  openSheet(`<div class="sheet-head"><span></span><h3>Your PCs</h3><button class="btn plain" data-close>Done</button></div>
    <div class="group">${devices.map((d) => {
      const on = Date.now() - Date.parse(d.last_seen) < 60000;
      return `<button class="device-pick" data-device="${esc(d.id)}"><span class="dot ${on ? "on" : ""}"></span><span>${esc(d.name)}</span>
        <span class="sub">${d.id === dev?.id ? "Current" : on ? "Online" : "Seen " + esc(ago(Date.now() - Date.parse(d.last_seen))) + " ago"}</span></button>`;
    }).join("")}</div>`);
}

// ------------------------------------------------------------------ clicks
document.addEventListener("click", async (e) => {
  const t = e.target.closest("button, [data-edit], [data-go]");
  if (!t) return;
  if (t.dataset.go) return go(t.dataset.go);
  if (t.id === "gear") return go("settings");
  if (t.id === "device-btn" || t.id === "side-dev" || t.id === "dev-switch") { devices = await api.devices(); return devicePicker(); }
  if (t.dataset.device) { closeSheet(); return selectDevice(t.dataset.device); }
  if (t.dataset.suggest) { $("#msg").value = t.dataset.suggest; autosize(); return $("#msg").focus(); }
  if (t.dataset.ack) { S.alerts = (S.alerts || []).filter((a) => String(a.id) !== t.dataset.ack); render(); return cmd("alert_ack", { id: Number(t.dataset.ack) || t.dataset.ack }); }
  if (t.dataset.inbox) {
    const item = (S.inbox || []).find((i) => String(i.id) === t.dataset.inbox);
    if (item) { item.busy = true; renderInbox(); }
    return cmd("inbox_act", { id: Number(t.dataset.inbox), action: t.dataset.action }, { done: true });
  }
  if (t.dataset.run) { toast("Running the duty"); return cmd("duty_run", { id: t.dataset.run }); }
  if (t.dataset.edit) return dutySheet((S.duties || []).find((d) => d.id === t.dataset.edit));
  if (t.dataset.delDuty) {
    const key = "duty:" + t.dataset.delDuty;
    if (delArm === key) { delArm = null; S.duties = (S.duties || []).filter((d) => d.id !== t.dataset.delDuty); renderDuties(); return cmd("duty_delete", { id: t.dataset.delDuty }); }
    delArm = key; renderDuties(); setTimeout(() => { if (delArm === key) { delArm = null; renderDuties(); } }, 3000); return;
  }
  if (t.dataset.delPerson) {
    const key = "person:" + t.dataset.delPerson;
    if (delArm === key) { delArm = null; S.people = (S.people || []).filter((p) => p.name !== t.dataset.delPerson); renderDuties(); return cmd("person_delete", { name: t.dataset.delPerson }); }
    delArm = key; renderDuties(); setTimeout(() => { if (delArm === key) { delArm = null; renderDuties(); } }, 3000); return;
  }
  if (t.dataset.min) { sessionMinutes = Number(t.dataset.min); $$("[data-min]").forEach((c) => c.classList.toggle("sel", c === t)); return; }
  if (t.dataset.d) {
    const st = t.closest(".stepper"), k = st.dataset.num, step = Number(st.dataset.step);
    const v = Math.max(Number(st.dataset.lo), Math.min(Number(st.dataset.hi), (Number(S.settings?.[k]) || 0) + Number(t.dataset.d) * step));
    setSetting(k, v); return renderSettings();
  }
  switch (t.dataset.act || t.id) {
    case "check": if (S.agent) S.agent.checking = true; render(); return cmd("check");
    case "screen": return openScreen(true);
    case "mover": S.mover = { ...(S.mover || {}), on: !S.mover?.on }; render(); return cmd("mover", { on: S.mover.on });
    case "session_stop":
      if (t.dataset.armed) return cmd("session_stop", {}, { done: true });
      t.dataset.armed = "1"; t.textContent = "Tap again to stop"; return;
    case "session_resume": return cmd("session_resume", {}, { done: true });
    case "session_extend": return cmd("session_extend", { minutes: 30 }, { done: true });
    case "session_start": {
      const instr = ($("#s-instr")?.value || "").trim();
      if (!instr) return toast("Write the instructions first");
      return cmd("session_start", { instructions: instr, minutes: sessionMinutes || 60 }, { done: true });
    }
    case "duty-new": return dutySheet(null);
    case "p-add": {
      const name = $("#p-name").value.trim();
      if (!name) return toast("Type a name");
      const person = { name, trusted: $("#p-trusted").checked, note: $("#p-note").value.trim() };
      S.people = [...(S.people || []).filter((p) => p.name !== name), person]; renderDuties();
      $("#p-name").value = ""; $("#p-note").value = ""; $("#p-trusted").checked = false;
      return cmd("person_save", person, { done: true });
    }
    case "signout": if (unsub) unsub(); await api.signOut(); dev = null; return showAuth("Signed out.");
  }
});

// ================================================================== live data
function onDevice(row) {
  if (!dev || row.id !== dev.id) return;
  dev = { ...dev, ...row };
  S = dev.state || {};
  render();
}
function onEvent(e) {
  if (events.some((x) => x.id === e.id)) return;
  events.push(e);
  if (events.length > 400) events = events.slice(-300);
  if (e.kind === "chat" && e.title === "you") {
    const i = pending.findIndex((p) => p.text.trim() === (e.body || "").trim());
    if (i >= 0) pending.splice(i, 1);
  }
  if (e.kind === "alert") {
    toast(`${e.title}${e.body ? ": " + e.body : ""}`, true);
    if (document.visibilityState === "visible" && navigator.vibrate) navigator.vibrate([200, 100, 200]);
  } else if (e.kind === "progress" && page !== "chat") toast(e.title + (e.body ? ": " + e.body : ""));
  else if (e.kind === "chat" && e.title === "agent" && !(e.data && e.data.step) && page !== "chat") toast("NoTouch replied. Open Chat to read it.");
  render();
}
async function refreshAll() {
  if (!dev) return;
  try {
    const row = await api.device(dev.id);
    if (row) onDevice(row);
    const evs = await api.events(dev.id);
    const ids = new Set(events.map((x) => x.id));
    for (const e of evs) if (!ids.has(e.id)) events.push(e);
    events.sort((a, b) => a.id - b.id);
    render();
  } catch (e) { /* offline, try again later */ }
}

async function selectDevice(id) {
  if (unsub) { unsub(); unsub = null; }
  dev = devices.find((d) => d.id === id) || devices[0];
  if (!dev) return;
  localStorage.setItem("notouch.device", dev.id);
  S = dev.state || {};
  events = []; pending = [];
  $("#app").hidden = false; $("#auth").hidden = true;
  $("#main").querySelectorAll(".page").forEach((el) => { el.querySelectorAll("*").forEach((c) => { c.__html = null; }); });
  go(page);
  try { events = await api.events(dev.id); } catch (e) { toast("Couldn't load the chat: " + e.message, true); }
  unsub = api.subscribe(dev.id, { device: onDevice, event: onEvent, screen: () => showScreen(), status: (s) => { if (s === "CHANNEL_ERROR" || s === "TIMED_OUT") setTimeout(refreshAll, 3000); } });
  render(); if (page === "chat") scrollChat(true);
}

function showSetup() {
  $("#auth").hidden = true; $("#app").hidden = false;
  dev = null; S = {};
  $$(".page").forEach((el) => el.classList.toggle("active", el.dataset.page === "home"));
  $("#device-name").textContent = "No PC yet";
  $("#hero").className = "hero";
  put($("#hero"), `<div class="hero-tag"><i></i>Set up your PC</div><div class="hero-status">Connect NoTouch</div>
    <div class="hero-summary">1. Open NoTouch on your PC.<br>2. Go to the Phone page and find Web panel.<br>3. Sign in there with ${esc(user?.email || "this email")}.<br>This page updates by itself once the PC is connected.</div>`);
  ["#alerts", "#quick", "#session"].forEach((s) => put($(s), ""));
  $("#ai-stats").textContent = "";
  put($("#side-nav"), ""); put($("#tabbar"), "");
  put($("#side-foot"), `<button class="btn small" id="signout">Sign out</button>`);
}

// ================================================================== start
let starting = false;
async function start() {
  if (starting) return;
  starting = true;
  try { await startInner(); } finally { starting = false; }
}
async function startInner() {
  const s = await api.session();
  if (!s) return showAuth();
  user = s.user;
  try { devices = await api.devices(); }
  catch (e) { return showAuth("Couldn't load your PCs: " + (e.message || e), true); }
  if (!devices.length) {
    showSetup();
    clearInterval(start.poll);
    start.poll = setInterval(async () => { if (dev) return clearInterval(start.poll); devices = await api.devices().catch(() => []); if (devices.length) { clearInterval(start.poll); selectDevice(devices[0].id); } }, 5000);
    return;
  }
  const saved = localStorage.getItem("notouch.device");
  if (devices.length > 1 && !devices.some((d) => d.id === saved)) { await selectDevice(devices[0].id); return devicePicker(); }
  selectDevice(devices.some((d) => d.id === saved) ? saved : devices[0].id);
}

async function boot() {
  if ("serviceWorker" in navigator && !DEMO && (location.protocol === "https:" || location.hostname === "localhost")) {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  }
  // errors from email links come back in the URL hash
  const hash = new URLSearchParams(location.hash.slice(1));
  const linkError = hash.get("error_description");
  const recovering = hash.get("type") === "recovery";
  try { api = DEMO ? demoBackend() : await supabaseBackend(); }
  catch (e) { $("#auth").hidden = false; return authMsg("Couldn't load. Check your connection and reload. " + (e.message || ""), true); }
  api.onAuth((ev, session) => {
    if (ev === "PASSWORD_RECOVERY") { $("#auth").hidden = true; $("#app").hidden = true; $("#recover").hidden = false; return; }
    // don't call Supabase inside this callback (supabase-js can deadlock); defer it
    if (ev === "SIGNED_IN" && !dev && !starting && $("#recover").hidden) { user = session.user; setTimeout(start, 0); }
    if (ev === "SIGNED_OUT") { dev = null; showAuth(); }
  });
  if (linkError) { history.replaceState(null, "", BASE_URL); return showAuth(linkError.replace(/\+/g, " "), true); }
  if (recovering) return;   // the PASSWORD_RECOVERY event shows the form
  start();
}

// keep times fresh, and catch up after the phone wakes (iOS drops sockets in the background)
setInterval(() => { if (dev) render(); }, 5000);
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") refreshAll(); });
window.addEventListener("online", refreshAll);
setInterval(() => { if (dev && document.visibilityState === "visible") refreshAll(); }, 30000);

boot();
