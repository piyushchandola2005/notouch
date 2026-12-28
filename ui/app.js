"use strict";
let api = null;
let S = null;              // latest engine snapshot
let page = "home";
let providersCache = null;
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ------------------------------------------------------------------ icons
const ICON = {
  home: '<path d="M12 3 2.5 11h2.7v9h5.3v-6h3v6h5.3v-9h2.7z"/>',
  inbox: '<path d="M4 4h16l2 9v7H2v-7zm1.7 2-1.4 7H9a3 3 0 0 0 6 0h4.7l-1.4-7z"/>',
  duties: '<path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm1 5v5.4l3.8 2.3-1 1.6L11 13V7z"/>',
  people: '<path d="M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zm8 0a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM1 20c0-3.3 3.6-6 8-6s8 2.7 8 6zm16.5 0c0-1.9-.8-3.6-2.2-4.9 3.6.2 6.7 2.1 6.7 4.9z"/>',
  memory: '<path d="M6 3a3 3 0 0 0-1 5.8v6.4A3 3 0 1 0 8.8 19h6.4a3 3 0 1 0 3.8-3.8V8.8A3 3 0 1 0 15.2 5H8.8A3 3 0 0 0 6 3zm2.8 4h6.4a3 3 0 0 0 1.8 1.8v6.4a3 3 0 0 0-1.8 1.8H8.8A3 3 0 0 0 7 15.2V8.8A3 3 0 0 0 8.8 7z"/>',
  ai: '<path d="M12 2l1.9 5.6L19.5 9l-5.6 1.9L12 16.5l-1.9-5.6L4.5 9l5.6-1.4zM19 14l.9 2.6 2.6.9-2.6.9L19 21l-.9-2.6-2.6-.9 2.6-.9z"/>',
  phone: '<path d="M7 1h10a2 2 0 0 1 2 2v18a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V3a2 2 0 0 1 2-2zm0 3v15h10V4zm5 16.2a1 1 0 1 0 0 .1z"/>',
  activity: '<path d="M3 13h4l3-8 4 14 3-6h4v2h-2.8L14 21 10 9l-1.6 6H3z"/>',
  settings: '<path d="m19.4 13 .1-1-.1-1 2.1-1.6-2-3.5-2.5 1a7 7 0 0 0-1.7-1L15 3.3h-4l-.4 2.6a7 7 0 0 0-1.7 1l-2.5-1-2 3.5L6.6 11l-.1 1 .1 1-2.1 1.6 2 3.5 2.5-1a7 7 0 0 0 1.7 1l.4 2.6h4l.4-2.6a7 7 0 0 0 1.7-1l2.5 1 2-3.5zM13 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7z" transform="translate(-1 0)"/>',
  mouse: '<path d="M12 2a6 6 0 0 0-6 6v8a6 6 0 0 0 12 0V8a6 6 0 0 0-6-6zm-1 2.1V10H8V8a4 4 0 0 1 3-3.9z"/>',
  auto: '<path d="M8 5v14l11-7z"/>',
  chat: '<path d="M4 3h16a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H8l-5 4V5a2 2 0 0 1 2-2z"/>',
  bell: '<path d="M12 2a6 6 0 0 0-6 6v4l-2 3v1h16v-1l-2-3V8a6 6 0 0 0-6-6zm0 20a2.5 2.5 0 0 0 2.4-2H9.6a2.5 2.5 0 0 0 2.4 2z"/>',
  eye: '<path d="M12 5C6 5 2 12 2 12s4 7 10 7 10-7 10-7-4-7-10-7zm0 11a4 4 0 1 1 0-8 4 4 0 0 1 0 8z"/>',
};
const svg = (name) => `<svg viewBox="0 0 24 24">${ICON[name] || ""}</svg>`;
const icon = (name, color) => `<span class="nav-icon" style="background:var(--${color})">${svg(name)}</span>`;

const PAGES = [
  ["home", "Home", "blue"], ["inbox", "Inbox", "orange"], ["duties", "Duties", "teal"],
  ["people", "People", "green"], ["memory", "Memory", "purple"], "-",
  ["ai", "AI", "indigo"], ["phone", "Phone", "pink"], ["activity", "Activity", "red"], ["settings", "Settings", "gray"],
];

function buildNav() {
  $("#nav").innerHTML = PAGES.map((p) => p === "-" ? '<div class="nav-sep"></div>' :
    `<div class="nav-item" data-page="${p[0]}">${icon(p[0], p[2])}<span>${p[1]}</span><span class="badge" id="badge-${p[0]}" hidden></span></div>`).join("");
  $$(".nav-item").forEach((el) => el.addEventListener("click", () => go(el.dataset.page)));
}

function go(p) {
  page = p;
  $$(".nav-item").forEach((el) => el.classList.toggle("active", el.dataset.page === p));
  $$(".page").forEach((el) => el.classList.toggle("active", el.id === "page-" + p));
  document.querySelector("main").scrollTop = 0;
  if (p === "ai") loadProviders();
  if (p === "memory") loadMemory();
  if (p === "activity") loadActivity();
  if (p === "settings") fillSettings();
  render();
}

// ------------------------------------------------------------------ helpers
let toastTimer;
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 2600);
}
function safeHTML(el, html) {  // don't redraw a region while you're typing in it
  if (!el) return;
  const a = document.activeElement;
  if (a && el.contains(a) && a.matches("textarea, input, select")) return;
  if (el._last !== html) { el.innerHTML = html; el._last = html; }
}
const fmtSecs = (s) => s == null ? "" : s >= 3600 ? `${Math.floor(s / 3600)}h ${Math.floor(s % 3600 / 60)}m` : s >= 60 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${s}s`;
const COLORS = ["blue", "green", "orange", "purple", "pink", "teal", "indigo", "red"];
const colorFor = (name) => COLORS[[...String(name)].reduce((a, c) => a + c.charCodeAt(0), 0) % COLORS.length];

// ------------------------------------------------------------------ render
const STATUS = {
  working: ["Working", "It's busy. NoTouch will tell you when it stops."],
  waiting: ["Needs you", ""], finished: ["Finished", ""], not_visible: ["Not visible", ""],
  error: ["Check failed", ""],
};

function render() {
  if (!S) return;
  const agent = S.agent.name;
  $$(".agent-name").forEach((e) => (e.textContent = agent));
  const n = S.inbox.length;
  const b = $("#badge-inbox"); b.hidden = !n; b.textContent = n;
  const active = (S.duties || []).filter((d) => d.enabled).length;
  $("#brand-sub").textContent = S.auto ? (S.auto.paused ? "Session needs you" : "Work session running") : `${active} dut${active === 1 ? "y" : "ies"} on`;
  safeHTML($("#ai-chip"), `AI: <b>${esc(S.ai.name)}</b><br>Phone: ${S.cloud && S.cloud.linked ? (S.cloud.online ? "web panel online" : "web panel offline") : S.telegram.connected ? "Telegram" : "not set up"}`);

  if (page === "home") renderHome();
  if (page === "inbox") renderInbox();
  if (page === "duties") renderDuties();
  if (page === "people") renderPeople();
  if (page === "phone") renderPhone();
}

function renderPerms() {
  const p = S.perms || {}, need = [];
  if (p.accessibility === false) need.push(["accessibility", "Accessibility", "move the pointer, type into apps and read them"]);
  if (p.screen === false) need.push(["screen", "Screen Recording", "see other apps' windows"]);
  safeHTML($("#perms"), need.length ? `<div class="group list" style="margin-bottom:16px">${need.map(([id, name, why]) => `
    <div class="cell"><div class="cell-main"><div><b>Allow ${name}</b></div>
      <div class="sub">macOS needs this so NoTouch can ${why}. Switch NoTouch on in the list, then reopen NoTouch.</div></div>
      <button class="btn filled small" data-act="perm" data-which="${id}">Open settings</button></div>`).join("")}</div>` : "");
}

function renderHome() {
  renderPerms();
  const a = S.agent, st = a.status || "none";
  const [label, sub] = STATUS[st] || ["Not checked yet", ""];
  const next = a.checking ? '<span class="spin"></span> Checking now' : a.next_check != null ? `Next check in ${fmtSecs(a.next_check)}` : "Automatic checks off";
  safeHTML($("#hero"), `
    <div class="hero-top"><span class="pulse ${a.checking ? "on" : ""}"></span>${esc(a.name)}</div>
    <h2>${esc(label)}</h2>
    <p>${esc(a.summary || sub || "Press Check now to see what it's doing.")}</p>
    <div class="hero-foot"><span>${a.at ? "Checked at " + esc(a.at) : ""}</span><span>${next}</span>
      <span class="saved">${S.ai_stats.calls + S.ai_stats.skipped ? `AI today: ${S.ai_stats.calls} used, ${S.ai_stats.skipped} skipped (no change)` : ""}</span></div>`);
  $("#hero").className = "hero " + st;

  const au = S.auto;
  const mins = au ? Math.floor((Date.now() / 1000 - au.started_at) / 60) : 0;
  const autoTile = au ? `
      <div class="tile-value">${au.paused ? "Needs you" : `${mins}${au.minutes ? "/" + au.minutes : ""} min`}</div>
      <div class="tile-sub">${esc(au.paused && au.reason ? au.reason : (au.last_action || au.goal))}</div>
      <div class="row-actions">${au.paused ? '<button class="btn small filled" data-act="resume">Resume</button>' : '<button class="btn small" data-act="extend">+30 min</button>'}
        <button class="btn small destructive" data-act="stopauto">Stop</button><span class="spacer"></span><span class="pill blue">${au.tasks_done || 0} done</span></div>`
    : `<div class="tile-value">Off</div><div class="tile-sub">Start a work session below and the AI keeps ${esc(a.name)} working for as long as you set.</div>`;
  const b = S.brain || {};
  const chat = (S.chat || []).slice(-6);
  safeHTML($("#chat"), chat.length || b.busy ? chat.map((c) => `<div class="cell"><div class="cell-main"><div class="sub">${c.who === "you" ? "You" : "NoTouch"} &middot; ${esc(c.hm || "")}</div><div style="white-space:pre-wrap">${esc(c.text)}</div></div></div>`).join("")
    + (b.busy ? `<div class="cell"><div class="cell-main"><div class="sub"><span class="spin"></span> ${esc(b.step || "Thinking")}</div></div></div>` : "")
    : '<div class="empty">Ask anything: open apps, read Teams or Thunderbird, run Hermes for an hour, add a duty. Same as the web panel chat.</div>');
  const m = S.mover;
  safeHTML($("#tiles"), `
    <div class="tile"><div class="tile-head">${icon("auto", "blue")}Work session ${S.deciding ? '<span class="spin" style="margin-left:auto"></span>' : ""}</div>${autoTile}</div>
    <div class="tile"><div class="tile-head">${icon("mouse", "green")}Mouse mover<input type="checkbox" class="switch" data-act="mover" ${m.on ? "checked" : ""}></div>
      <div class="tile-value">${m.on ? "On" : "Off"}</div><div class="tile-sub">${esc(m.on ? m.detail : "Keeps your PC awake while the agent works")}</div></div>
    <div class="tile" data-go="inbox"><div class="tile-head">${icon("inbox", "orange")}Inbox</div>
      <div class="tile-value">${S.inbox.length}</div><div class="tile-sub">${S.inbox.length ? esc(S.inbox[0].title) : "Nothing waiting for you"}</div></div>
    <div class="tile" data-go="duties"><div class="tile-head">${icon("duties", "teal")}Duties</div>
      <div class="tile-value">${S.duties.filter((d) => d.enabled).length} on</div>
      <div class="tile-sub">${S.duties.length ? esc(S.duties.map((d) => d.name).join(", ")) : "Schedule jobs like reading Teams"}</div></div>`);

  safeHTML($("#queue-wrap"), S.queue.length ? `<h3 class="group-title">Waiting for ${esc(a.name)} to be free</h3>
    <div class="group list">${S.queue.map((w) => `<div class="cell"><div class="cell-main"><div>${esc(w.goal)}</div><div class="sub">${esc(w.source)}</div></div></div>`).join("")}</div>` : "");

  safeHTML($("#feed"), S.feed.length ? S.feed.slice(0, 25).map((f) => `
    <div class="feed-item k-${esc(f.kind)}"><span class="feed-dot"></span><div class="feed-body">
      <div class="feed-text">${esc(f.text)}</div>${f.detail ? `<div class="feed-detail">${esc(f.detail)}</div>` : ""}</div>
      <span class="feed-time">${esc(f.hm)}</span></div>`).join("") : '<div class="empty">Nothing yet.</div>');
  $("[data-act=draft]").disabled = S.drafting;
}

function renderInbox() {
  if (!S.inbox.length) {
    return safeHTML($("#inbox"), `<div class="group empty"><div style="font-size:40px">&#10003;</div><b>All clear</b><br>Nothing is waiting for you.</div>`);
  }
  safeHTML($("#inbox"), S.inbox.map((it) => {
    const d = it.data || {};
    let extra = "";
    if (it.kind === "draft") extra = `<div class="label-sm">Message for ${esc(S.agent.name)}</div><textarea data-edit="${it.id}" data-field="send">${esc(it.body)}</textarea>`;
    else {
      extra = `<div class="quote">${esc(it.body)}</div>`;
      if (d.task) extra += `<div class="label-sm">Task for ${esc(S.agent.name)}</div><textarea data-edit="${it.id}" data-field="agent">${esc(d.task)}</textarea>`;
      if (d.reply) extra += `<div class="label-sm">Reply to ${esc(d.sender || "them")}</div><textarea data-edit="${it.id}" data-field="reply">${esc(d.reply)}</textarea>`;
    }
    const btns = it.actions.map((a, i) => `<button class="btn ${i === 0 ? "filled" : ""} ${a.id === "dismiss" ? "destructive" : ""}"
        data-inbox="${it.id}" data-action="${esc(a.id)}" ${it.busy ? "disabled" : ""}>${it.busy && a.id === "reply" ? '<span class="spin"></span> Sending' : esc(a.label)}</button>`).join("");
    return `<div class="card k-${esc(it.kind)}">
      <div class="card-head"><span class="card-title">${esc(it.title)}</span><span class="card-time">${esc(it.hm)}</span></div>
      ${extra}${d.note ? `<div class="note">${esc(d.note)}</div>` : ""}${it.error ? `<div class="error">${esc(it.error)}</div>` : ""}
      <div class="row-actions">${btns}</div></div>`;
  }).join(""));
}

function renderDuties() {
  if (!S.duties.length) {
    return safeHTML($("#duties"), `<div class="group empty"><div style="font-size:15px;font-weight:600;color:var(--label)">No duties yet</div>
      Add one to have the AI keep an eye on an app for you.<br><br><button class="btn filled" data-act="newduty">New duty</button></div>`);
  }
  safeHTML($("#duties"), `<div class="group list">${S.duties.map((d) => `
    <div class="duty">
      <div class="duty-icon" style="background:var(--${d.mode === "general" ? "indigo" : "teal"})">${svg(d.mode === "general" ? "eye" : "chat")}</div>
      <div class="duty-main">
        <div class="duty-name">${esc(d.name)}</div>
        <div class="duty-meta">Every ${d.every} min &middot; ${esc(d.window ? d.app : "whole screen")} &middot; ${d.mode === "general" ? "watch" : "messages"}</div>
        <div class="duty-instr">${esc(d.instruction)}</div>
        <div class="duty-note">${d.running ? '<span class="spin"></span> Running now' : esc(d.last_note || "Not run yet")}</div>
      </div>
      <div class="duty-side">
        <input type="checkbox" class="switch" data-duty-toggle="${d.id}" ${d.enabled ? "checked" : ""}>
        ${d.enabled && d.next_in != null && !d.running ? `<span class="pill">in ${fmtSecs(d.next_in)}</span>` : ""}
        <div class="row-actions"><button class="btn small" data-duty-run="${d.id}" ${d.running ? "disabled" : ""}>Run now</button>
        <button class="btn small" data-duty-edit="${d.id}">Edit</button></div>
      </div>
    </div>`).join("")}</div>`);
}

function renderPeople() {
  safeHTML($("#people"), S.people.length ? S.people.map((p) => `
    <div class="person"><div class="avatar" style="background:var(--${colorFor(p.name)})">${esc(p.name[0].toUpperCase())}</div>
      <div class="cell-main"><div style="font-weight:600">${esc(p.name)}</div><div class="sub">${esc(p.note || (p.trusted ? "Requests go straight to the agent" : "Asks you first"))}</div></div>
      <span class="pill ${p.trusted ? "green" : "orange"}">${p.trusted ? "Trusted" : "Ask first"}</span>
      <input type="checkbox" class="switch" data-person-trust="${esc(p.name)}" ${p.trusted ? "checked" : ""}>
      <button class="btn small destructive" data-person-del="${esc(p.name)}">Remove</button></div>`).join("")
    : '<div class="empty">No one yet. Everyone who messages you is treated as "ask first" until you add them as trusted.</div>');
}

function renderCloud() {
  const c = S.cloud || {};
  safeHTML($("#cloud"), c.linked ? `
    <div class="group pad"><div class="status-line" style="margin:0 0 6px"><span class="dot ${c.online ? "ok" : "bad"}"></span><b>${c.online ? "Online" : "Offline"}</b>&nbsp;as ${esc(c.email)} &middot; this PC is "${esc(c.device)}"</div>
      <div class="muted">${c.error ? esc(c.error) : "Open the panel on your phone and sign in with the same account. Commands reach this PC within a couple of seconds."}</div>
      <div class="row-actions" style="margin-top:14px"><button class="btn filled" data-act="openpanel">Open the web panel</button><span class="muted">${esc(c.panel)}</span>
      <span class="spacer"></span><button class="btn destructive" data-act="cloudout">Unlink</button></div></div>` : `
    <div class="group steps">
      <div class="step"><div>Open the web panel (<a href="#" data-act="openpanel">${esc(c.panel || "")}</a>) and create your account. Confirm it from the email you get.</div></div>
      <div class="step" style="flex-wrap:wrap"><div style="flex:1">Sign in here with the same email and password to link this PC. Only a sign-in token is kept, encrypted; never the password.</div>
        <div class="form-row" style="width:100%;padding:8px 0 0;gap:8px;display:flex;flex-wrap:wrap">
          <input id="cl-email" type="email" placeholder="Email" autocomplete="username">
          <input id="cl-pass" type="password" placeholder="Password" autocomplete="current-password">
          <input id="cl-name" placeholder="PC name, e.g. Home laptop">
          <button class="btn filled" data-act="cloudin">Link this PC</button></div></div>
    </div>`);
}

function renderPhone() {
  renderCloud();
  const t = S.telegram;
  safeHTML($("#phone"), t.connected ? `
    <div class="group pad"><div class="status-line" style="margin:0 0 6px"><span class="dot ok"></span><b>Connected</b>${t.bot ? `&nbsp;to @${esc(t.bot)}` : ""}</div>
      <div class="muted">Open the bot in Telegram. Its pinned panel shows live status; type a message to have the AI draft a reply to ${esc(S.agent.name)}, or send /help.</div>
      <div class="row-actions" style="margin-top:14px"><button class="btn filled" data-act="tgtest">Send a test alert</button><button class="btn" data-act="tgpanel">Send the panel</button>
      <span class="spacer"></span><button class="btn destructive" data-act="tgdisconnect">Disconnect</button></div></div>` : `
    <div class="group steps">
      <div class="step"><div>In Telegram, open <b>@BotFather</b>, send <code>/newbot</code> and follow the steps. It gives you a token.</div></div>
      <div class="step"><div>Open your new bot and press <b>Start</b> (or send <code>/start</code>).</div></div>
      <div class="step" style="flex-wrap:wrap"><div style="flex:1">Paste the token here and connect.</div>
        <div class="form-row" style="width:100%;padding:8px 0 0"><input id="tgtoken" type="password" placeholder="123456789:AA..."><button class="btn filled" data-act="tgconnect">Connect</button></div></div>
    </div>`);
}

// ------------------------------------------------------------------ duty sheet
const TEMPLATES = [
  ["Teams messages", "messages", "Read new Teams chat messages. Work on tasks people send me in the agent. If someone asks for an update on a task, answer from what you know.", "Teams"],
  ["Lead's requests", "messages", "Look for messages from my lead. Turn each request into a clear task for the agent; ask me before anything that involves other people.", "Teams"],
  ["Watch for errors", "general", "If the agent shows an error or a failed build or test run, tell it to investigate and fix it.", ""],
  ["Email check", "messages", "Read new emails in the inbox that are addressed to me and need action.", "Outlook"],
];

async function openDuty(d) {
  const isNew = !d;
  d = d || { name: "", instruction: "", window: "", every: 4, mode: "messages", enabled: true };
  const windows = await api.windows();
  const opts = ['<option value="">Whole screen</option>'].concat(windows.map((w) => `<option value="${esc(w)}" ${w === d.window ? "selected" : ""}>${esc(w.length > 70 ? w.slice(0, 70) + "..." : w)}</option>`));
  if (d.window && !windows.includes(d.window)) opts.push(`<option value="${esc(d.window)}" selected>${esc(d.window)} (not open now)</option>`);
  $("#sheet").innerHTML = `
    <div class="sheet-head"><button class="btn" data-sheet="cancel">Cancel</button><h2>${isNew ? "New duty" : "Edit duty"}</h2><button class="btn filled" data-sheet="save">Save</button></div>
    <div class="sheet-body">
      ${isNew ? `<h3 class="group-title">Start from</h3><div class="chips">${TEMPLATES.map((t, i) => `<span class="chip" data-tpl="${i}">${esc(t[0])}</span>`).join("")}</div>` : ""}
      <h3 class="group-title">Name</h3><input class="field" id="d-name" value="${esc(d.name)}" placeholder="e.g. Teams check">
      <h3 class="group-title">Look at</h3><select class="field" id="d-window">${opts.join("")}</select>
      <div class="footnote" style="margin:6px 4px">The app's window must be open, not minimized. It can sit behind other windows. Pick a window rather than the whole screen so the AI can also reply in it.</div>
      <h3 class="group-title">Kind</h3>
      <div class="segmented" id="d-mode"><button data-mode="messages" class="${d.mode !== "general" ? "on" : ""}">Read messages</button><button data-mode="general" class="${d.mode === "general" ? "on" : ""}">Watch for something</button></div>
      <h3 class="group-title">Every</h3><div class="stepper" id="d-every" data-unit="min"></div>
      <h3 class="group-title">Instructions for the AI</h3>
      <textarea id="d-instr" rows="5" placeholder="What to look for and what to do. For example: read new Teams messages; work on tasks from Alex; if someone asks for an update, answer from what you know.">${esc(d.instruction)}</textarea>
      <div class="footnote" style="margin:6px 4px">Who is trusted is set on the People page, not here. The AI never deploys, deletes, pays or messages people on its own.</div>
      ${isNew ? "" : `<div class="row-actions" style="margin-top:18px"><span class="spacer"></span><button class="btn destructive" data-sheet="delete">Delete duty</button></div>`}
    </div>`;
  let every = d.every || 4, mode = d.mode || "messages";
  const stepper = $("#d-every");
  const drawStep = () => (stepper.innerHTML = `<button data-s="-1">&minus;</button><span>${every} min</span><button data-s="1">+</button>`);
  drawStep();
  stepper.onclick = (e) => { const s = e.target.dataset.s; if (s) { every = Math.max(1, Math.min(1440, every + Number(s))); drawStep(); } };
  $("#d-mode").onclick = (e) => { const m = e.target.dataset.mode; if (m) { mode = m; $$("#d-mode button").forEach((b) => b.classList.toggle("on", b.dataset.mode === m)); } };
  $$("[data-tpl]").forEach((c) => (c.onclick = () => {
    const t = TEMPLATES[c.dataset.tpl];
    $("#d-name").value = t[0]; $("#d-instr").value = t[2]; mode = t[1];
    $$("#d-mode button").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
    if (t[3]) { const o = $$("#d-window option").find((o) => o.value.toLowerCase().includes(t[3].toLowerCase())); if (o) $("#d-window").value = o.value; }
  }));
  $("#sheet").onclick = async (e) => {
    const a = e.target.dataset.sheet;
    if (a === "cancel") closeSheet();
    if (a === "delete") { await api.duty_delete(d.id); closeSheet(); toast("Duty deleted"); }
    if (a === "save") {
      const instr = $("#d-instr").value.trim();
      if (!instr) return toast("Write what the AI should do");
      const win = $("#d-window").value;
      const app = win ? (win.split("|").pop().trim() || win) : "the screen";
      await api.duty_save({ id: d.id, name: $("#d-name").value.trim() || "Duty", window: win, app, every, mode, instruction: instr, enabled: d.enabled ?? true });
      closeSheet(); toast(isNew ? "Duty added. It runs for the first time now." : "Duty saved");
    }
  };
  $("#sheet-backdrop").classList.add("open");
}
function closeSheet() { $("#sheet-backdrop").classList.remove("open"); }

// ------------------------------------------------------------------ AI page
const LOGO = { claude_code: ["#d97757", "C"], claude_api: ["#c15f3c", "A"], gemini_cli: ["#4285f4", "G"], gemini_api: ["#1a73e8", "G"], codex_cli: ["#10a37f", "O"], openai_api: ["#0d8c6d", "O"] };

async function loadProviders(force) {
  if (providersCache && !force) drawProviders(providersCache);
  providersCache = await api.providers();
  drawProviders(providersCache);
}

function drawProviders(list) {
  const el = $("#providers");
  if (el.contains(document.activeElement) && document.activeElement.matches("input")) return;
  el.innerHTML = list.map((p) => {
    const [bg, ch] = LOGO[p.id] || ["#888", "?"];
    const cur = S && S.ai.id === p.id;
    const dot = p.ready ? "ok" : p.installed ? "warn" : "";
    const acts = [];
    if (!p.installed) acts.push(`<button class="btn filled" data-pv="install" data-id="${p.id}">Install</button>`);
    if (p.installed && !p.ready && p.kind === "cli") acts.push(`<button class="btn filled" data-pv="signin" data-id="${p.id}">Sign in</button>`);
    if (p.kind === "api" && p.id === "claude_api" && !p.ready) acts.push(`<button class="btn" data-pv="signin" data-id="${p.id}">Sign in with ant</button>`);
    if (p.kind === "cli" && p.ready) acts.push(`<button class="btn" data-pv="signin" data-id="${p.id}">Switch account</button>`);
    if (p.ready) acts.push(`<button class="btn" data-pv="test" data-id="${p.id}">Test</button>`);
    acts.push('<span class="spacer"></span>');
    acts.push(cur ? '<span class="pill blue">In use</span>' : `<button class="btn ${p.ready ? "filled" : ""}" data-pv="use" data-id="${p.id}" ${p.ready ? "" : "disabled"}>Use this AI</button>`);
    const key = p.kind === "api" ? `<div class="form-row" style="padding:0;margin-top:8px"><input type="password" id="key-${p.id}" placeholder="${p.has_key ? "Key saved. Paste a new one to replace it" : "Paste API key"}">
        <button class="btn" data-pv="key" data-id="${p.id}">Save key</button><button class="btn" data-pv="getkey" data-id="${p.id}">Get a key</button></div>` : "";
    const models = `<div class="provider-grid">
        <div><label>Quick checks model</label><input class="field" list="ml-${p.id}" id="mf-${p.id}" value="${esc(p.models.fast)}" placeholder="${p.kind === "cli" ? "Default" : "Choose"}"></div>
        <div><label>Decisions model</label><input class="field" list="ml-${p.id}" id="ms-${p.id}" value="${esc(p.models.smart)}" placeholder="${p.kind === "cli" ? "Default" : "Choose"}"></div>
        <datalist id="ml-${p.id}"></datalist></div>
        <div class="row-actions">${p.kind === "api" ? `<button class="btn small" data-pv="listmodels" data-id="${p.id}">Load model list</button>` : ""}<button class="btn small" data-pv="models" data-id="${p.id}">Save models</button></div>`;
    return `<div class="group provider ${cur ? "current" : ""}">
      <div class="provider-head"><div class="logo" style="background:${bg}">${ch}</div>
        <div style="flex:1"><div class="provider-name">${esc(p.name)} <span class="pill">${p.kind === "cli" ? "App" : "API"}</span>${p.beta ? '<span class="pill purple">Untested</span>' : ""}</div>
        <div class="provider-blurb">${esc(p.vendor)} &middot; ${esc(p.blurb)}</div></div></div>
      <div class="status-line"><span class="dot ${dot}"></span>${esc(p.detail)}</div>
      ${key}
      <details><summary class="muted" style="font-size:12.5px;margin:8px 0">Models</summary>${models}</details>
      <div class="row-actions" style="margin-top:10px">${acts.join("")}</div></div>`;
  }).join("") + `<p class="footnote">Sign-in and install open a window on your PC. After finishing there, press Refresh. "Untested" means this connection hasn't been tried on a real account yet: press Test after signing in.</p>`;
}

async function providerAction(btn) {
  const id = btn.dataset.id, a = btn.dataset.pv;
  if (a === "use") { await api.provider_select(id); toast("AI switched"); await refresh(); drawProviders(providersCache); }
  if (a === "install") { await api.provider_install(id); toast("Installing in a new window. Press Refresh when it's done."); }
  if (a === "signin") { await api.provider_signin(id); toast("Finish signing in in the window that opened, then press Refresh."); }
  if (a === "getkey") await api.provider_getkey(id);
  if (a === "key") { const v = $("#key-" + id).value.trim(); if (!v) return toast("Paste the key first"); await api.provider_key(id, v); toast("Key saved, encrypted"); loadProviders(true); }
  if (a === "models") { await api.provider_set_models(id, $("#mf-" + id).value, $("#ms-" + id).value); toast("Models saved"); loadProviders(true); }
  if (a === "listmodels") {
    btn.disabled = true; const r = await api.provider_models(id); btn.disabled = false;
    if (r.error) return toast(r.error);
    $("#ml-" + id).innerHTML = r.models.map((m) => `<option value="${esc(m)}">`).join("");
    toast(`${r.models.length} models loaded. Pick them in the boxes.`);
  }
  if (a === "test") {
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Testing';
    const r = await api.provider_test(id);
    btn.disabled = false; btn.textContent = "Test";
    toast(r.ok ? `Works. Read the test image in ${(r.ms / 1000).toFixed(1)}s` : `Failed: ${r.error}`);
  }
}

// ------------------------------------------------------------------ memory graph
const NODE_COLOR = { person: "--green", task: "--orange", project: "--blue", message: "--purple" };
let G = { nodes: [], edges: [], byId: {} }, sel = null, drag = null, anim = 0;

async function loadMemory() {
  const [g, st] = await Promise.all([api.memory_graph(), api.memory_stats()]);
  const c = st.counts || {};
  $("#memstats").innerHTML = [["People", c.person], ["Tasks", c.task], ["Projects", c.project], ["Messages", c.message], ["Links", st.edges], ["Size", `${Math.max(1, Math.round(st.bytes / 1024))} KB`]]
    .map(([k, v]) => `<div class="tile"><div class="tile-head">${k}</div><div class="tile-value">${v || 0}</div></div>`).join("");
  $("#legend").innerHTML = Object.entries(NODE_COLOR).map(([k, v]) => `<span><i style="background:var(${v})"></i>${k}</span>`).join("");
  const cv = $("#graph"), W = cv.clientWidth, H = cv.clientHeight;
  const old = G.byId;
  G.nodes = g.nodes.map((n) => ({ ...n, x: old[n.id]?.x ?? W / 2 + (Math.random() - .5) * W * .4, y: old[n.id]?.y ?? H / 2 + (Math.random() - .5) * H * .4, vx: 0, vy: 0 }));
  G.byId = Object.fromEntries(G.nodes.map((n) => [n.id, n]));
  G.edges = g.edges.filter((e) => G.byId[e.src] && G.byId[e.dst]);
  G.nodes.forEach((n) => (n.deg = 0)); G.edges.forEach((e) => { G.byId[e.src].deg++; G.byId[e.dst].deg++; });
  anim = 300; requestAnimationFrame(step);
}

function step() {
  const cv = $("#graph"); if (!cv || page !== "memory") return;
  const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  if (cv.width !== W * dpr) { cv.width = W * dpr; cv.height = H * dpr; }
  const N = G.nodes;
  if (anim > 0) {
    anim--;
    for (let i = 0; i < N.length; i++) for (let j = i + 1; j < N.length; j++) {
      const a = N[i], b = N[j]; let dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy + .01;
      if (d2 > 25000) continue; const f = 420 / d2; a.vx += dx * f; a.vy += dy * f; b.vx -= dx * f; b.vy -= dy * f;
    }
    G.edges.forEach((e) => { const a = G.byId[e.src], b = G.byId[e.dst]; const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, f = (d - 60) * .02;
      a.vx += dx / d * f; a.vy += dy / d * f; b.vx -= dx / d * f; b.vy -= dy / d * f; });
    N.forEach((n) => { n.vx += (W / 2 - n.x) * .006; n.vy += (H / 2 - n.y) * .006;
      if (n !== drag) { n.x += n.vx *= .82; n.y += n.vy *= .82; } n.x = Math.max(40, Math.min(W - 40, n.x)); n.y = Math.max(30, Math.min(H - 40, n.y)); });
  }
  const ctx = cv.getContext("2d"), css = getComputedStyle(document.documentElement);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
  const near = sel ? new Set(G.edges.filter((e) => e.src === sel.id || e.dst === sel.id).flatMap((e) => [e.src, e.dst])) : null;
  ctx.lineWidth = 1;
  G.edges.forEach((e) => { const a = G.byId[e.src], b = G.byId[e.dst];
    ctx.strokeStyle = near && (e.src === sel.id || e.dst === sel.id) ? css.getPropertyValue("--blue") : css.getPropertyValue("--sep");
    ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke(); });
  ctx.font = "11.5px Segoe UI, system-ui"; ctx.textAlign = "center";
  N.forEach((n) => {
    const r = n.type === "message" ? 3.5 : 5 + Math.min(7, n.deg);
    ctx.globalAlpha = near && !near.has(n.id) && n !== sel ? .25 : 1;
    ctx.fillStyle = css.getPropertyValue(NODE_COLOR[n.type] || "--gray");
    ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, 7); ctx.fill();
    if (n === sel) { ctx.strokeStyle = css.getPropertyValue("--label"); ctx.lineWidth = 2; ctx.stroke(); ctx.lineWidth = 1; }
    if (n.type !== "message" && (n.deg > 1 || n === sel || (near && near.has(n.id)) || N.length < 40)) {
      ctx.fillStyle = css.getPropertyValue("--label2"); ctx.fillText(n.label.length > 26 ? n.label.slice(0, 25) + "..." : n.label, n.x, n.y - r - 4);
    }
  });
  ctx.globalAlpha = 1;
  if (anim > 0 || drag) requestAnimationFrame(step);
}

function nodeAt(ev) { const r = $("#graph").getBoundingClientRect(), x = ev.clientX - r.left, y = ev.clientY - r.top;
  return G.nodes.find((n) => Math.hypot(n.x - x, n.y - y) < 10); }

function showNode(n) {
  sel = n; requestAnimationFrame(step);
  const rels = G.edges.filter((e) => e.src === n.id || e.dst === n.id).map((e) => {
    const out = e.src === n.id, o = G.byId[out ? e.dst : e.src];
    return `<div class="rel">${out ? "" : `<b>${esc(o.label)}</b> `}<span class="muted">${esc(e.rel.replace("_", " "))}</span>${out ? ` <b>${esc(o.label)}</b>` : " this"}</div>`;
  }).join("");
  const props = Object.entries(n.props || {}).filter(([k]) => k !== "text").map(([k, v]) => `<span class="pill">${esc(k)}: ${esc(v)}</span>`).join(" ");
  $("#memdetail").innerHTML = `<div class="pill" style="margin-bottom:6px">${esc(n.type)}</div><div style="font-weight:650;font-size:15px">${esc(n.label)}</div>
    ${n.props?.text ? `<div class="quote">${esc(n.props.text)}</div>` : ""}<div style="margin:8px 0">${props}</div>
    <div class="label-sm">Connections</div>${rels || '<div class="muted">None</div>'}
    <div class="row-actions" style="margin-top:12px"><button class="btn small destructive" data-forget="${n.id}">Forget this</button></div>`;
}

// ------------------------------------------------------------------ activity & settings
async function loadActivity() {
  const r = await api.activity();
  $("#report").innerHTML = r.report.replace(/\n/g, "<br>").replace(/<pre>([\s\S]*?)<\/pre>/g, (m, a) => `<pre>${a.replace(/<br>/g, "\n")}</pre>`);
  $("#logtext").textContent = r.log || "Nothing logged today yet.";
}

function fillSettings() {
  if (!S) return;
  $$("[data-set]").forEach((el) => {
    const k = el.dataset.set, v = S.settings[k];
    if (el.classList.contains("stepper")) {
      el.innerHTML = `<button data-step="-1">&minus;</button><span>${v}${el.dataset.unit ? " " + el.dataset.unit : ""}</span><button data-step="1">+</button>`;
    } else if (el.type === "checkbox") el.checked = !!v;
    else if (document.activeElement !== el) el.value = v ?? "";
  });
}

// ------------------------------------------------------------------ events
document.addEventListener("click", async (e) => {
  const t = e.target.closest("button, a[data-act], [data-go], .chip, input[type=checkbox]");
  if (!t) return;
  if (t.dataset.go) return go(t.dataset.go);
  if (t.dataset.pv) return providerAction(t);
  if (t.dataset.inbox) {
    const id = Number(t.dataset.inbox), action = t.dataset.action;
    const ta = $(`textarea[data-edit="${id}"][data-field="${action}"]`);
    const r = await api.inbox_act(id, action, ta ? ta.value : null);
    toast(r); return refresh();
  }
  if (t.dataset.alertAck) { await api.alert_ack(t.dataset.alertAck); return refresh(); }
  if (t.dataset.dutyRun) { await api.duty_run(t.dataset.dutyRun); toast("Running the duty"); return refresh(); }
  if (t.dataset.dutyEdit) return openDuty(S.duties.find((d) => d.id === t.dataset.dutyEdit));
  if (t.dataset.dutyToggle) { await api.duty_toggle(t.dataset.dutyToggle, t.checked); return refresh(); }
  if (t.dataset.personTrust) { const p = S.people.find((x) => x.name === t.dataset.personTrust); await api.person_save({ ...p, trusted: t.checked }); return refresh(); }
  if (t.dataset.personDel) { await api.person_delete(t.dataset.personDel); return refresh(); }
  if (t.dataset.forget) { await api.memory_forget(Number(t.dataset.forget)); sel = null; $("#memdetail").innerHTML = ""; return loadMemory(); }
  if (t.dataset.step) {
    const st = t.closest(".stepper"), k = st.dataset.set;
    await api.set(k, Number(S.settings[k]) + Number(t.dataset.step)); await refresh(); return fillSettings();
  }
  const a = t.dataset.act; if (!a) return;
  const text = () => $("#composer").value.trim();
  switch (a) {
    case "check": await api.check(); toast("Checking " + S.agent.name); break;
    case "mover": await api.mover(t.checked); break;
    case "perm": await api.open_permission(t.dataset.which); break;
    case "resume": await api.auto_resume(); toast("Autopilot resumed"); break;
    case "stopauto": await api.auto_stop(); toast("Autopilot stopped"); break;
    case "draft": if (!text()) return toast("Type what you want first"); await api.draft(text()); $("#composer").value = ""; toast("Writing a draft. It'll appear in your inbox."); break;
    case "send": if (!text()) return toast("Type a message first"); { const r = await api.send(text()); if (r) toast(r); else { $("#composer").value = ""; toast("Sent to " + S.agent.name); } } break;
    case "autostart": { if (!text()) return toast("Type the instructions first"); if (S.auto) return toast("A work session is already running");
      const r = await api.auto_start(text(), $("#sessmins").value); if (r) return toast(r); $("#composer").value = ""; toast("Work session started"); break; }
    case "ask": if (!text()) return toast("Type what you want first"); await api.ask(text()); $("#composer").value = ""; await refresh(); break;
    case "extend": await api.session_extend(30); toast("Added 30 minutes"); break;
    case "cloudin": { const em = $("#cl-email").value.trim(), pw = $("#cl-pass").value, nm = $("#cl-name").value.trim();
      if (!em || !pw) return toast("Email and password");
      t.disabled = true; t.innerHTML = '<span class="spin"></span>';
      const r = await api.cloud_sign_in(em, pw, nm); $("#cl-pass").value = ""; t.disabled = false; t.textContent = "Link this PC";
      toast(r || "Linked. Open the web panel on your phone."); await refresh(); break; }
    case "cloudout": await api.cloud_sign_out(); toast("Unlinked"); await refresh(); break;
    case "openpanel": api.open_panel(); break;
    case "newduty": openDuty(null); break;
    case "addperson": {
      const name = $("#person-name").value.trim(); if (!name) return toast("Type a name");
      await api.person_save({ name, note: $("#person-note").value.trim(), trusted: $("#person-trusted").checked });
      $("#person-name").value = ""; $("#person-note").value = ""; toast(name + " added"); break;
    }
    case "memrefresh": loadMemory(); break;
    case "memclear": if (t.dataset.confirm) { await api.memory_clear(); toast("Memory erased"); loadMemory(); delete t.dataset.confirm; t.textContent = "Erase all memory"; }
      else { t.dataset.confirm = 1; t.textContent = "Tap again to erase everything"; setTimeout(() => { delete t.dataset.confirm; t.textContent = "Erase all memory"; }, 4000); } break;
    case "airefresh": $("#providers").innerHTML = '<div class="group pad muted"><span class="spin"></span> Checking...</div>'; loadProviders(true); break;
    case "tgconnect": { const v = $("#tgtoken").value.trim(); if (!v) return toast("Paste the token"); t.disabled = true; t.innerHTML = '<span class="spin"></span>'; await api.telegram_connect(v); break; }
    case "tgdisconnect": await api.telegram_disconnect(); toast("Disconnected"); break;
    case "tgtest": await api.telegram_test(); toast("Test alert sent"); break;
    case "tgpanel": await api.telegram_panel(); toast("Panel sent"); break;
    case "openlogs": api.open_logs(); break;
    case "alerttest": await api.alert_test(); toast(S.telegram.connected ? "Test alert sent to your phone" : "Connect your phone on the Phone page first"); break;
  }
  refresh();
});

document.addEventListener("change", async (e) => {
  const el = e.target;
  if (el.dataset.set && !el.classList.contains("stepper")) {
    await api.set(el.dataset.set, el.type === "checkbox" ? el.checked : el.value);
    await refresh(); fillSettings(); toast("Saved");
  }
});
$("#composer").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.ctrlKey) $("[data-act=draft]").click(); });
$("#sheet-backdrop").addEventListener("mousedown", (e) => { if (e.target.id === "sheet-backdrop") closeSheet(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });

let searchTimer;
$("#memsearch").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const q = e.target.value.trim(); if (!q) return;
    const hits = await api.memory_search(q);
    $("#memdetail").innerHTML = hits.length ? hits.map((h) => `<div class="rel" data-node="${h.id}"><span class="pill">${esc(h.type)}</span> ${esc(h.label)}</div>`).join("") : '<p class="muted">Nothing found.</p>';
  }, 250);
});
$("#memdetail").addEventListener("click", (e) => { const r = e.target.closest("[data-node]"); if (r && G.byId[r.dataset.node]) showNode(G.byId[r.dataset.node]); });
const cv = $("#graph");
cv.addEventListener("mousedown", (e) => { const n = nodeAt(e); if (n) { drag = n; showNode(n); requestAnimationFrame(step); } });
window.addEventListener("mousemove", (e) => { if (!drag) return; const r = cv.getBoundingClientRect(); drag.x = e.clientX - r.left; drag.y = e.clientY - r.top; });
window.addEventListener("mouseup", () => { if (drag) { drag = null; anim = 60; requestAnimationFrame(step); } });

// events pushed from Python
window.notouch = {
  // Alerts go to your phone only. The app just updates quietly, no pop-ups or sounds.
  alert() { refresh(); },
  inbox() { refresh(); },
  emergency() { refresh(); },
  telegram(p) { toast(p.ok ? "Telegram connected" : "Telegram: " + p.error); refresh(); },
};

// ------------------------------------------------------------------ boot
async function refresh() {
  try { S = await api.state(); render(); } catch (err) { console.error(err); }
}
window.addEventListener("pywebviewready", async () => {
  api = window.pywebview.api;
  buildNav();
  await refresh();
  go("home");
  setInterval(refresh, 1000);
});
