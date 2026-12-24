"""The page of the web panel. Kept in Python so the standalone .exe needs no extra files."""

HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Inferni App Manager</title><link rel="stylesheet" href="/style.css"><link rel="icon" href="data:,"></head>
<body>
<form id="login" hidden><h1>Inferni App Manager</h1>
<p>No password? Press <b>Open web page</b> in App Manager.</p>
<label for="password">Password</label>
<input id="password" type="password" autocomplete="current-password" required>
<button class="main">Sign in</button><p id="login-error" role="alert"></p></form>
<div id="panel" hidden>
<header><h1>Inferni App Manager</h1><span id="summary"></span><button id="logout">Sign out</button></header>
<p id="notice" role="status" hidden></p>
<main>
<section><h2>This PC</h2><div id="apps" class="grid"></div></section>
<section id="amp-part" hidden><h2>AMP</h2><p id="amp-problem" class="problem" hidden></p><div id="amp" class="grid"></div></section>
<aside><h2 id="side-title">Events</h2><button id="close-log" hidden>Back to events</button><pre id="side" tabindex="0"></pre></aside>
</main></div>
<script src="/app.js"></script></body></html>
"""

CSS = """
:root{color-scheme:dark;--bg:#121212;--card:#1e1e1e;--line:#3a3a3a;--text:#f0f0f0;--dim:#b0b0b0;--accent:#ff6a00}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.4 "Segoe UI",system-ui,sans-serif}
h1{font-size:20px;margin:0}h2{font-size:16px;margin:0 0 8px}
button{font:inherit;color:var(--text);background:#2c2c2c;border:1px solid var(--line);border-radius:6px;padding:6px 12px;cursor:pointer}
button:hover:enabled{border-color:var(--accent)}button:disabled{opacity:.4;cursor:default}
button.main{background:var(--accent);color:#111;font-weight:600}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
#login{max-width:340px;margin:15vh auto;padding:24px;background:var(--card);border-radius:10px;display:grid;gap:12px}
input{font:inherit;padding:8px;color:var(--text);background:#111;border:1px solid var(--line);border-radius:6px;width:100%}
#login-error,.problem{color:#ff8a80;margin:0}
header{display:flex;gap:16px;align-items:center;padding:10px 16px;border-bottom:1px solid var(--line)}
#summary{color:var(--dim);flex:1}
#notice{margin:10px 16px 0;padding:8px 12px;background:var(--card);border-left:4px solid #66bb6a}
#notice.bad{border-color:#ff5252}
main{display:grid;gap:16px;padding:12px 16px;grid-template-columns:minmax(0,1fr) minmax(320px,38%);grid-template-rows:auto 1fr;align-items:start}
section{grid-column:1}aside{grid-column:2;grid-row:1/span 2;position:sticky;top:12px}
.grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(270px,1fr))}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px}
.card h3{margin:0;font-size:16px;overflow-wrap:anywhere}
.state{font-weight:600;color:var(--dim)}.state.good{color:#66bb6a}.state.busy{color:#ffb74d}.state.bad{color:#ff5252}
.facts{color:var(--dim);font-size:14px;min-height:20px;margin:2px 0 8px}
.buttons{display:flex;flex-wrap:wrap;gap:6px}
pre{margin:8px 0 0;height:calc(100vh - 210px);min-height:200px;overflow:auto;background:#0c0c0c;border:1px solid var(--line);border-radius:8px;padding:10px;font:13px/1.45 Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
@media(max-width:900px){main{grid-template-columns:minmax(0,1fr);grid-template-rows:none}aside{grid-column:1;grid-row:auto;position:static}pre{height:50vh}}
"""

JS = r"""
"use strict";
const $ = id => document.getElementById(id);
let openLog = null, timer = null, busy = new Set(), noticeTimer = null, round = 0;

async function call(path, body) {
  const answer = await fetch(path, body === undefined ? {} :
    {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const data = await answer.json();
  if (answer.status === 401) { showLogin(); throw new Error("Sign in first"); }
  if (!answer.ok) throw new Error(data.error || "Something went wrong");
  return data;
}
function showLogin() {
  clearTimeout(timer); round++;
  $("panel").hidden = true; $("login").hidden = false; $("password").focus();
}
function notice(text, ok) {
  $("notice").textContent = text; $("notice").className = ok ? "" : "bad"; $("notice").hidden = false;
  clearTimeout(noticeTimer); noticeTimer = setTimeout(() => $("notice").hidden = true, 8000);
}
function el(tag, cls, text) {
  const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e;
}
function duration(s) {
  s = Math.max(0, Math.floor(s)); const d = Math.floor(s / 86400), h = Math.floor(s / 3600) % 24, m = Math.floor(s / 60) % 60;
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : m ? `${m}m` : `${s}s`;
}
function look(state) {
  state = String(state || "unknown").toLowerCase();
  if (state === "running") return "good";
  if (/crash|fail|error|invalid|missing/.test(state)) return "bad";
  return /ing/.test(state) ? "busy" : "";
}
function off(state) { return !/running|ing\b|waiting/.test(String(state).toLowerCase()); }

function card(kind, item, facts, control) {
  const box = el("div", "card"), key = kind + ":" + item.name, title = item.title || item.name;
  box.append(el("h3", "", title), el("div", "state " + look(item.state), item.state || "unknown"),
             el("div", "facts", facts.filter(Boolean).join(" · ")));
  const row = el("div", "buttons");
  const add = (text, fn, disabled) => {
    const b = el("button", "", text); b.dataset.key = key + ":" + text; b.disabled = disabled;
    b.setAttribute("aria-label", text + " " + title); b.onclick = fn; row.append(b);
  };
  if (control) {
    const wait = busy.has(key), stopped = off(item.state);
    add("Start", () => act(kind, "start", item.name, title), wait || !stopped);
    add("Stop", () => act(kind, "stop", item.name, title), wait || stopped);
    add("Restart", () => act(kind, "restart", item.name, title), wait || stopped);
  } else row.append(el("span", "facts", "View only"));
  if (kind === "app") add("Log", () => { openLog = item.name; refreshLog(true); }, false);
  box.append(row); return box;
}
function fill(id, cards, empty) {
  const key = document.activeElement && document.activeElement.dataset.key;
  $(id).replaceChildren(...(cards.length ? cards : [el("p", "facts", empty)]));
  if (key) for (const b of $(id).querySelectorAll("button")) if (b.dataset.key === key) b.focus();
}
async function act(kind, action, name, title) {
  if (action !== "start" && !confirm(`${action === "stop" ? "Stop" : "Restart"} ${title}?`)) return;
  const key = kind + ":" + name; busy.add(key);
  for (const b of document.querySelectorAll("button")) if ((b.dataset.key || "").startsWith(key + ":")) b.disabled = true;
  try { const r = await call("/api/action", {kind, action, name}); notice(`${title}: ${r.message}`, r.ok); }
  catch (e) { notice(e.message, false); }
  finally { busy.delete(key); if ($("login").hidden) refresh(); }
}
async function refreshLog(jump) {
  if (openLog === null) return;
  const name = openLog, side = $("side");
  const data = await call("/api/log?name=" + encodeURIComponent(name)).catch(e => ({text: e.message}));
  if (openLog !== name) return;
  const end = jump || side.scrollHeight - side.scrollTop - side.clientHeight < 30;
  $("side-title").textContent = "Log: " + name; $("close-log").hidden = false;
  if (side.textContent !== data.text) side.textContent = data.text || "The log is empty.";
  if (end) side.scrollTop = side.scrollHeight;
}
function showEvents(data) {
  if (openLog !== null) return;
  $("side-title").textContent = "Events"; $("close-log").hidden = true;
  const text = data.events.map(e => `${new Date(e.ts * 1000).toLocaleString("en-GB")}  ${e.bot}: ${e.message}`).join("\n");
  if ($("side").textContent !== text) $("side").textContent = text || "Nothing yet.";
}
async function showAmp(mine) {
  const amp = await call("/api/amp").catch(() => null);
  if (!amp || mine !== round) return;
  $("amp-part").hidden = !amp.set_up;
  $("amp-problem").hidden = !amp.problem; $("amp-problem").textContent = amp.problem || "";
  fill("amp", amp.instances.map(i => card("amp", i, [i.memory_bytes && Math.round(i.memory_bytes / 1048576) + " MB",
    i.users && i.users + " users"], i.can_control)), amp.problem ? "" : "This AMP user sees no instances.");
}
async function refresh() {
  clearTimeout(timer); const mine = ++round;
  try {
    const data = await call("/api/apps");
    if (mine !== round) return;
    $("login").hidden = true; $("panel").hidden = false;
    const up = data.apps.filter(a => !off(a.state)).length;
    $("summary").textContent = data.alive ? `${up} of ${data.apps.length} running` : "App Manager is not answering";
    fill("apps", data.apps.map(a => card("app", a, [!off(a.state) && a.started && "up " + duration(data.now - a.started),
      a.cpu_percent !== null && a.cpu_percent + "% CPU", a.memory_bytes && Math.round(a.memory_bytes / 1048576) + " MB",
      a.restarts && a.restarts + " restarts"], data.alive)), "No apps yet. Add them in App Manager.");
    showEvents(data); refreshLog(false); showAmp(mine);
  } catch (e) {
    if (!$("login").hidden) return;
    $("summary").textContent = "No connection to App Manager";
  }
  if (mine === round) timer = setTimeout(refresh, 3000);
}
$("login").onsubmit = async ev => {
  ev.preventDefault(); $("login-error").textContent = "";
  try { await call("/api/login", {password: $("password").value}); $("password").value = ""; $("login").hidden = true; refresh(); }
  catch (e) { $("login-error").textContent = e.message; }
};
$("logout").onclick = async () => { await call("/api/logout", {}).catch(() => {}); openLog = null; showLogin(); };
$("close-log").onclick = () => { openLog = null; refresh(); };
refresh();
"""
