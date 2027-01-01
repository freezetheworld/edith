"use strict";
const post = (o) => window.webkit.messageHandlers.notch.postMessage(o);
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

/* ───────────────────────── icons ───────────────────────── */
const I = {
  play: '<svg viewBox="0 0 24 24"><path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.4-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5Z"/></svg>',
  pause: '<svg viewBox="0 0 24 24"><rect x="6" y="5" width="4.2" height="14" rx="1.4"/><rect x="13.8" y="5" width="4.2" height="14" rx="1.4"/></svg>',
  next: '<svg viewBox="0 0 24 24"><path d="M5 6.4v11.2a.9.9 0 0 0 1.4.76l8.3-5.6a.9.9 0 0 0 0-1.52L6.4 5.64A.9.9 0 0 0 5 6.4Z"/><rect x="16" y="5" width="3" height="14" rx="1.2"/></svg>',
  prev: '<svg viewBox="0 0 24 24"><path d="M19 6.4v11.2a.9.9 0 0 1-1.4.76l-8.3-5.6a.9.9 0 0 1 0-1.52l8.3-5.6A.9.9 0 0 1 19 6.4Z"/><rect x="5" y="5" width="3" height="14" rx="1.2"/></svg>',
  note: '<svg viewBox="0 0 24 24"><path d="M9 17.5V6.6a1 1 0 0 1 .76-.97l8-2A1 1 0 0 1 19 4.6V15"/><circle cx="6.5" cy="17.5" r="2.5"/><circle cx="16.5" cy="15" r="2.5"/></svg>'.replace("<svg", '<svg fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"'),
  send: '<svg viewBox="0 0 24 24"><path d="M12 19V6m0 0-5.5 5.5M12 6l5.5 5.5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  pin: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m15 4 5 5-3 1-3.5 3.5.5 4-1.5 1.5-3.5-3.5L5 20.5M9.5 9l-2 .5L6 8l3-3 1.5 1.5Z"/></svg>',
  open: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6m0-6-9 9M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4"/></svg>',
  close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="m6 9 6 6 6-6"/></svg>',
  plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
  bell: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M6 17V11a6 6 0 1 1 12 0v6l1.5 2h-15L6 17ZM10 21h4"/></svg>',
  warn: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4 2.8 19.5h18.4L12 4ZM12 10v4.5M12 17.2v.1"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>',
  x: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="m6.5 6.5 11 11m0-11-11 11"/></svg>',
  clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>',
  spin: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M12 3.5a8.5 8.5 0 1 1-8.5 8.5"/></svg>',
  sparkle: '<svg viewBox="0 0 24 24"><path d="M12 2.5c.6 4.8 2.7 6.9 7.5 7.5-4.8.6-6.9 2.7-7.5 7.5-.6-4.8-2.7-6.9-7.5-7.5 4.8-.6 6.9-2.7 7.5-7.5Z"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v7a2.5 2.5 0 0 1-2.5 2.5H11l-4.5 4v-4A2.5 2.5 0 0 1 4 13.5Z"/></svg>',
};
$("#cPrev").innerHTML = I.prev; $("#cNext").innerHTML = I.next; $("#cPlay").innerHTML = I.play;
$("#btnPin").innerHTML = I.pin; $("#btnOpen").innerHTML = I.open; $("#btnClose").innerHTML = I.close;
$("#btnSend").innerHTML = I.send; $("#artEmpty").innerHTML = I.note;
$("#askIcon").innerHTML = I.sparkle; $("#askMark").innerHTML = I.sparkle; $("#btnAskClose").innerHTML = I.x;

/* ───────────────────────── springs ───────────────────────── */
// Real damped-spring curves, baked into CSS linear() easings: expanding overshoots slightly, collapsing is critically damped.
function spring(zeta, omega, T) {
  const pts = [], n = 64, wd = omega * Math.sqrt(Math.max(1e-6, 1 - zeta * zeta));
  for (let i = 0; i <= n; i++) {
    const t = (i / n) * T;
    const v = zeta < 1 ? 1 - Math.exp(-zeta * omega * t) * (Math.cos(wd * t) + (zeta * omega / wd) * Math.sin(wd * t))
                       : 1 - Math.exp(-omega * t) * (1 + omega * t);
    pts.push((i === n ? 1 : v).toFixed(4));
  }
  return `linear(${pts.join(",")})`;
}
const SPRING_OPEN = spring(0.62, 11, 0.85), SPRING_SOFT = spring(0.78, 13, 0.7), SPRING_CLOSE = spring(1, 16, 0.55);

/* ───────────────────────── state ───────────────────────── */
const S = {
  W: 780, H: 480, app: "http://localhost:3100", prefs: {},
  sessions: [], cur: null, online: false, events: [], day: 0, asking: false, askNew: false, askH: 60, askOpenedAt: 0,
  media: null, mediaAt: 0, art: new Map(), seenTrack: null, firstMedia: true,
  decided: new Set(), running: new Set(), runTimers: new Map(), unread: new Map(), lastReply: new Map(), flash: new Set(), lastKey: null, lastPlaying: null,
  expanded: false, pinned: false, hover: false, peek: null,
  view: "idle", shapeTimer: 0, hoverTimer: 0, leaveTimer: 0, peekTimer: 0, toggled: false,
};
const island = $("#island"), input = $("#input");
const apiWait = new Map(); let apiId = 1;
function api(method, path, body) {
  return new Promise((res) => { const id = apiId++; apiWait.set(id, res); post({ cmd: "api", id, method, path, body }); });
}

/* ───────────────────────── sizing / view state machine ───────────────────────── */
const working = () => S.sessions.some((s) => s.status === "running");
const unreadCount = () => [...S.unread.values()].reduce((a, b) => a + b, 0);
const playing = () => !!(S.media && S.media.playing);
const isLive = () => playing() || working() || unreadCount() > 0;

function sizeOf(view) {
  switch (view) {
    case "full": return [620, 300, 34];
    case "ask": return [540, S.askH, 30];
    case "peek": return [460, S.peek && S.peek.actions ? 132 : S.peek && S.peek.compact ? 68 : 98, 26];
    case "live": return [playing() ? 300 : 232, 36, 17];
    default: return [170, 30, 13];
  }
}
function computeView() { return S.asking ? "ask" : S.expanded ? "full" : S.peek ? "peek" : isLive() ? "live" : "idle"; }

function render(force) {
  const next = computeView(), prev = S.view;
  const [w, h, r] = sizeOf(next);
  const rank = { idle: 0, live: 1, peek: 2, full: 3, ask: 3 };
  const growing = rank[next] > rank[prev] || (next === prev && force === "grow") || (next === "full" && prev === "ask");
  island.style.setProperty("--ease", growing ? (next === "full" || next === "ask" ? SPRING_OPEN : SPRING_SOFT) : SPRING_CLOSE);
  island.style.setProperty("--dur", growing ? (next === "full" || next === "ask" ? ".8s" : ".7s") : ".5s");
  island.style.setProperty("--w", w + "px"); island.style.setProperty("--h", h + "px"); island.style.setProperty("--r", r + "px");
  island.dataset.view = next; S.view = next;
  island.classList.toggle("working", working());
  island.classList.toggle("playing", playing());
  island.classList.toggle("unread", unreadCount() > 0);
  $("#badge").textContent = Math.min(99, unreadCount());
  $("#miniArt").className = "mini-art" + (S.media ? "" : " logo");
  // window hit-testing follows the island so the rest of the screen stays clickable
  const rect = { x: (S.W - w) / 2 - 14, y: 0, w: w + 28, h: h + 14 };
  clearTimeout(S.shapeTimer);
  const send = () => post({ cmd: "shape", rects: [rect] });
  growing || next === prev ? send() : (S.shapeTimer = setTimeout(send, 560));
  if (next !== "ask") input.blur();
  window.Notify && Notify.sync();
}

function expand(opts = {}) {
  clearTimeout(S.leaveTimer);
  if (!S.expanded) {
    S.expanded = true;
    Notify.onExpand();
    S.unread.clear(); S.day = 0;
    renderMedia(); renderCal();
  }
  if (opts.pin) setPinned(true);
  render();
  if (opts.ask) openAsk();
  else if (opts.focus) post({ cmd: "focus" });
}
function collapse() {
  clearTimeout(S.hoverTimer);
  if (!S.expanded) return;
  S.expanded = false; S.pinned = false; $("#btnPin").classList.remove("on");
  render(); Notify.onCollapse();
}
function setPinned(v) { S.pinned = v; $("#btnPin").classList.toggle("on", v); }
const typing = () => S.asking;

function scheduleCollapse(ms = 380) {
  clearTimeout(S.leaveTimer);
  S.leaveTimer = setTimeout(() => { if (!S.hover && !S.pinned && !typing()) collapse(); }, ms);
}
function setHover(v) {
  if (v === S.hover) return;
  S.hover = v; clearTimeout(S.hoverTimer); clearTimeout(S.leaveTimer);
  // A card with buttons (an approval) must stay put under the pointer: expanding would swallow the Approve/Deny you're reaching for.
  const holdingCard = () => !!(S.peek && S.peek.actions && S.peek.actions.length);
  if (v) { if (!S.expanded && !S.asking && !holdingCard()) S.hoverTimer = setTimeout(() => S.hover && !holdingCard() && expand(), 140); }
  else { scheduleCollapse(); }
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { S.asking ? closeAsk("back") : collapse(); } });
$("#btnClose").onclick = collapse;
$("#btnPin").onclick = () => setPinned(!S.pinned);
$("#btnOpen").onclick = () => openChat(S.cur);
function openChat(sid) { post({ cmd: "open", url: sid != null && sid >= 0 ? `${S.app}/agent?session=${sid}` : S.app }); }
$("#island").addEventListener("mousedown", () => { if (S.expanded || S.asking) post({ cmd: "focus" }); });
$(".layer.idle").addEventListener("click", () => expand({ pin: true }));
$("#live").addEventListener("click", () => expand({ pin: true }));

/* ───────────────────────── media ───────────────────────── */
const fmt = (s) => { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
function curPos() { const m = S.media; if (!m) return 0; const p = m.pos + (m.playing ? ((performance.now() - S.mediaAt) / 1000) * m.rate : 0); return m.length ? Math.min(p, m.length) : p; }

function renderMedia() {
  const m = S.media, card = $("#mediaCard");
  card.classList.toggle("empty", !m); card.classList.toggle("playing", playing());
  const art = m && S.art.get(m.key);
  card.classList.toggle("has-art", !!art);
  $("#art").style.backgroundImage = art ? `url("${art}")` : ""; $("#mediaGlow").style.backgroundImage = art ? `url("${art}")` : "";
  $("#miniArt").style.backgroundImage = art && m ? `url("${art}")` : "";
  if (m && S.lastKey !== m.key) { S.lastKey = m.key; replay($(".meta"), "swap"); replay($("#art"), "swap"); }
  if (m && S.lastPlaying !== m.playing) { S.lastPlaying = m.playing; replay($("#cPlay"), "pop"); }
  if (m) {
    $("#mTitle").textContent = m.title; $("#mArtist").textContent = m.artist || m.album || ""; $("#mSource").textContent = m.source;
    $("#tLen").textContent = m.length ? fmt(m.length) : "live";
    $("#cPlay").innerHTML = m.playing ? I.pause : I.play;
    $("#cPrev").disabled = !m.can_prev; $("#cNext").disabled = !m.can_next;
    $("#progress").style.pointerEvents = m.can_seek && m.length ? "auto" : "none";
  }
  tickProgress();
}
function tickProgress() {
  if (!S.media) return;
  const p = curPos(), len = S.media.length;
  const f = len ? (p / len) * 100 : 0;
  $("#pFill").style.width = f + "%"; $("#pKnob").style.left = f + "%"; $("#tNow").textContent = fmt(p);
}
setInterval(() => { if (S.expanded && S.media && S.media.playing) tickProgress(); }, 250);
$("#cPlay").onclick = () => post({ cmd: "media", action: "PlayPause" });
$("#cNext").onclick = () => post({ cmd: "media", action: "Next" });
$("#cPrev").onclick = () => post({ cmd: "media", action: "Previous" });
$("#progress").addEventListener("click", (e) => {
  const r = $(".track").getBoundingClientRect(), f = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
  if (!S.media || !S.media.length) return;
  S.media.pos = f * S.media.length; S.mediaAt = performance.now(); tickProgress();
  post({ cmd: "media", action: "Seek", to: f * S.media.length });
});

function onMedia(msg) {
  const prevKey = S.media && S.media.key, wasPlaying = playing();
  S.media = msg.media; S.mediaAt = performance.now();
  if (S.media && !S.art.has(S.media.key) && prevKey !== S.media.key) { /* art arrives separately */ }
  const m = S.media;
  if (m && m.playing && m.key !== S.seenTrack) {
    const first = S.firstMedia; S.seenTrack = m.key;
    if (!first && !S.expanded && !S.peek) setTimeout(() => announceTrack(m.key), 350);
  }
  S.firstMedia = false;
  if (m && !m.playing && wasPlaying === false) { /* paused: keep card, drop ears */ }
  renderMedia(); render();
}
function announceTrack(key) {
  const m = S.media; if (!m || m.key !== key || !m.playing || S.expanded) return;
  notify("music", { key: "music", title: m.title, body: [m.artist, m.source].filter(Boolean).join(" · "), art: S.art.get(m.key) });
}
function onArt(msg) {
  if (!msg.url) return;
  S.art.set(msg.key, msg.url); S.art.size > 30 && S.art.delete(S.art.keys().next().value);
  if (S.media && S.media.key === msg.key) {
    renderMedia(); document.documentElement.style.setProperty("--accent", "#1b5dff");
    replay($("#art"), "swap"); replay($("#miniArt"), "swap");
    if (S.peek && S.peek.kind === "music") Notify.setArt(msg.url);
    else if (!S.expanded && !S.peek && S.media.playing && S.seenTrack === msg.key) announceTrack(msg.key);
    accentFrom(msg.url);
  }
}
function accentFrom(url) { // tint the island's working-glow with the cover's dominant colour
  const img = new Image(); img.onload = () => {
    const c = document.createElement("canvas"); c.width = c.height = 8; const x = c.getContext("2d"); x.drawImage(img, 0, 0, 8, 8);
    const d = x.getImageData(0, 0, 8, 8).data; let best = [27, 93, 255], bs = -1;
    for (let i = 0; i < d.length; i += 4) { const mx = Math.max(d[i], d[i + 1], d[i + 2]), mn = Math.min(d[i], d[i + 1], d[i + 2]), sat = (mx - mn) * (mx / 255); if (sat > bs) { bs = sat; best = [d[i], d[i + 1], d[i + 2]]; } }
    document.documentElement.style.setProperty("--accent", `rgb(${best.join(",")})`);
  }; img.src = url;
}

/* ───────────────────────── agent: sessions + chat ───────────────────────── */
const sessionOf = (id) => S.sessions.find((s) => s.id === id);
const statusText = (s) => !s ? "" : s.status === "running" ? (s.goal && s.goal_state === "active" ? `Working on goal · ${s.goal_cycles}/${s.goal_max_cycles}` : "Working…") : s.status === "waiting" ? "Needs your approval" : s.status === "error" ? "Error" : s.goal_state === "done" ? "Goal done" : "";

async function loadSessions() {
  const r = await api("GET", "/agent/sessions");
  setOnline(r.ok);
  if (!r.ok) return;
  S.sessions = r.data.data;
  if (!S.cur || !sessionOf(S.cur)) S.cur = (sessionOf(S.prefs.cur) || S.sessions[0] || {}).id || null;
  render();
  syncApprovals();
}
/* The event stream has no replay, so anything that happened while it was down (a new approval, one that expired in a
   restart) is missed. After every (re)connect, ask the backend what is really pending and make the cards match. */
let syncing = false;
async function syncApprovals() {
  if (syncing) return; syncing = true;
  try {
    const pending = new Map();
    for (const s of S.sessions.filter((x) => x.status === "waiting")) {
      const r = await api("GET", `/agent/sessions/${s.id}?limit=40`);
      if (!r.ok) return;   // can't tell: leave the cards alone rather than drop a real approval
      for (const m of r.data.data.messages || []) if (m.kind === "approval" && m.data && m.data.state === "pending") pending.set("approval:" + m.id, m);
    }
    for (const [key, m] of pending) if (!Notify.has(key)) onNewMessage(m);
    for (const key of Notify.held("approval:")) if (!pending.has(key)) { Notify.resolve(key); feedback("That approval expired", "info"); }
  } finally { syncing = false; }
}
function setOnline(v) { S.online = v; $("#conn").classList.toggle("off", !v); input.placeholder = v ? "Ask Sanctuary…" : "Sanctuary is offline: run make dev"; }

function selectSession(id) { S.cur = id; S.unread.delete(id); post({ cmd: "pref", key: "cur", value: id }); render(); }

/* ───────────────────────── calendar ───────────────────────── */
const sod = (d) => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; };
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const hhmm = (ms) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
function eventsOn(day) {
  const a = +sod(day), b = +addDays(sod(day), 1);
  return S.events.filter((e) => e.start * 1000 < b && Math.max(e.end * 1000, e.start * 1000 + 1) > a);
}
function renderCal() {
  const today = sod(new Date()); if (!S.day) S.day = +today;
  $("#calMonth").textContent = today.toLocaleDateString([], { month: "long" });
  const strip = $("#weekStrip"); strip.replaceChildren();
  for (let i = 0; i < 7; i++) {
    const d = addDays(today, i), b = document.createElement("button");
    b.className = "day" + (i === 0 ? " today" : "") + (+d === S.day ? " sel" : "") + (eventsOn(d).length ? " has" : "");
    b.innerHTML = `<span class="dow">${d.toLocaleDateString([], { weekday: "short" }).slice(0, 3)}</span><span class="num">${d.getDate()}</span><i></i>`;
    b.onclick = () => { S.day = +d; renderCal(); };
    strip.appendChild(b);
  }
  const sel = new Date(S.day), evs = eventsOn(sel), now = Date.now();
  const rel = +sel === +today ? "Today" : +sel === +addDays(today, 1) ? "Tomorrow" : sel.toLocaleDateString([], { weekday: "long" });
  $("#calCount").textContent = `${rel} · ${evs.length ? evs.length + (evs.length > 1 ? " events" : " event") : "free"}`;
  const box = $("#agenda"); box.replaceChildren();
  if (!evs.length) { box.innerHTML = '<div class="free"><b>Nothing planned</b>Enjoy the open space.</div>'; return; }
  let nextMarked = false;
  for (const e of evs) {
    const r = document.createElement("div"), done = e.end * 1000 < now && +sel === +today;
    const isNext = !done && !nextMarked && +sel === +today && (nextMarked = true);
    r.className = "ev" + (done ? " done" : "") + (isNext ? " next" : "");
    r.style.setProperty("--c", /^#?[0-9a-f]{3,8}$/i.test(e.color || "") ? (e.color[0] === "#" ? e.color : "#" + e.color) : "var(--brand)");
    r.innerHTML = `<span class="et">${e.allDay ? "All day" : hhmm(e.start * 1000)}</span><i></i><span class="en">${esc(e.title || "(no title)")}</span>`;
    box.appendChild(r);
  }
}

/* ───────────────────────── ask: the island becomes the input ───────────────────────── */
function openAsk() {
  if (S.asking) return;
  clearTimeout(S.leaveTimer); clearTimeout(S.hoverTimer);
  Notify.onExpand();
  S.asking = true; S.expanded = false; S.askOpenedAt = Date.now(); S.askNew = false;
  $("#btnNewChat").classList.remove("on"); autosize();
  render("grow");
  post({ cmd: "focus" }); setTimeout(() => input.focus(), 90);
}
function closeAsk(to) { // "back" → return to the dashboard, "away" → fully collapse
  if (!S.asking) return;
  S.asking = false; input.blur(); S.askH = 60;
  if (to === "back") { S.expanded = true; Notify.onExpand(); renderMedia(); renderCal(); render(); }
  else { S.pinned = false; $("#btnPin").classList.remove("on"); render(); Notify.onCollapse(); }
}
function autosize() {
  input.style.height = "auto";
  const h = Math.min(84, input.scrollHeight); input.style.height = h + "px";
  const next = 60 + Math.max(0, h - 22);
  if (next !== S.askH) { S.askH = next; if (S.asking) render("grow"); }
}
$("#btnAsk").onclick = openAsk;
$("#btnAskClose").onclick = () => closeAsk("back");
$("#btnNewChat").onclick = () => { S.askNew = !S.askNew; $("#btnNewChat").classList.toggle("on", S.askNew); input.focus(); };
input.addEventListener("input", autosize);
input.addEventListener("focus", () => post({ cmd: "focus" }));
input.addEventListener("blur", () => { // clicking away from an empty prompt quietly puts the island back
  setTimeout(() => { if (S.asking && Date.now() - S.askOpenedAt > 700 && document.activeElement !== input && !input.value.trim()) closeAsk("away"); }, 250);
});
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#askForm").requestSubmit(); } });
$("#askForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = input.value.trim(); if (!text) return;
  if (!S.online) { toast("Sanctuary is offline", { tone: "error", icon: "warn" }); return; }
  let id = S.askNew ? null : S.cur;
  if (!id) { const r = await api("POST", "/agent/sessions", {}); if (!r.ok) return toast("Couldn't start a chat", { tone: "error", icon: "warn" }); const s = r.data.data; S.sessions.unshift(s); id = S.cur = s.id; post({ cmd: "pref", key: "cur", value: id }); }
  replay($("#btnSend"), "sent");
  const r = await api("POST", `/agent/sessions/${id}/messages`, { text });
  if (!r.ok) return toast((r.data && r.data.error && r.data.error.message) || "Couldn't send that", { tone: "error", icon: "warn" });
  input.value = ""; autosize(); closeAsk("away");
  notify("info", { key: "sent", title: "Sent to Sanctuary", body: snippet(text), compact: true });
});

/* live events from the backend */
function onEvent(ev) {
  if (ev.type === "message") {
    onNewMessage(ev.message);
  } else if (ev.type === "session") {
    const s = ev.session, old = sessionOf(s.id), i = S.sessions.findIndex((x) => x.id === s.id);
    if (i >= 0) S.sessions[i] = s; else S.sessions.unshift(s);
    S.sessions.sort((a, b) => (b.updated_at || "").localeCompare(a.updated_at || ""));
    if (!S.cur) S.cur = s.id;
    onSessionChange(old, s); render();
  } else if (ev.type === "deleted") {
    S.sessions = S.sessions.filter((s) => s.id !== ev.session_id); S.unread.delete(ev.session_id);
    if (S.cur === ev.session_id) S.cur = S.sessions[0] ? S.sessions[0].id : null;
    render();
  }
}
function viewing() { return false; } // there is no chat history view; replies always surface as a peek
function snippet(t) { return String(t || "").split(/\n\s*-{3,}\s*(?:\n|$)/)[0].replace(/```[\s\S]*?```/g, " code ").replace(/[*_`#>|]/g, "").replace(/\s+/g, " ").trim().slice(0, 220); }
function onNewMessage(m) {
  const s = sessionOf(m.session_id), title = s ? s.title : "Sanctuary";
  if (m.kind === "assistant" && m.content && !(m.data && m.data.streaming)) {
    S.lastReply.set(m.session_id, m.content);
    if (s && s.status === "running") return; // announce once the run finishes
    notifyReply(m.session_id);
  } else if (m.kind === "approval" && (!m.data || !m.data.state || m.data.state === "pending")) {
    notify("approval", { key: "approval:" + m.id, sid: m.session_id, title, body: m.content, actions: [
      { label: "Approve", primary: true, run: () => decide(m.session_id, m.id, true) }, { label: "Deny", run: () => decide(m.session_id, m.id, false) }] });
  } else if (m.kind === "approval") {
    // answered elsewhere (web app), cancelled by a new message, or expired in a restart. Our own answers are handled in decide().
    const key = "approval:" + m.id;
    if (Notify.has(key) && !S.decided.has(m.id)) {
      Notify.resolve(key);
      feedback(m.data && m.data.state === "approved" ? "Approved elsewhere" : "Approval declined or cancelled", "info");
    }
  } else if (m.kind === "tool" && S.running.has(m.session_id)) {
    // the action we approved has finished: replace "Running…" with what actually happened
    S.running.delete(m.session_id); Notify.resolve("run:" + m.session_id);
    const bad = m.data && m.data.status !== "ok";
    feedback(snippet(m.content) || (bad ? "That didn't work" : "Done"), bad ? "error" : "success");
  } else if (m.kind === "error") notify("error", { key: "error:" + m.session_id, sid: m.session_id, title: "Something went wrong", body: m.content });
}
/* Approve / Deny from the notch card. The card goes away at once; if the backend refuses (already answered, expired
   by a restart) say so instead of failing silently. */
async function decide(sid, mid, approve) {
  S.decided.add(mid);
  const held = Notify.last("approval:" + mid);   // read before resolving: resolve forgets the card
  Notify.resolve("approval:" + mid);
  const r = await api("POST", `/agent/sessions/${sid}/approvals/${mid}`, { approve });
  if (!r.ok) return feedback(r.status === 409 ? "Already answered or expired" : "Couldn't send your answer", "error");
  if (!approve) return feedback("Denied", "info", "x");
  // 200 only means the answer arrived. The action runs now and may take a while, so show that it is running until its result lands.
  S.running.add(sid);
  notify("progress", { key: "run:" + sid, sid, title: "Approved", body: "Running" + (held ? ": " + held.replace(/^Run in a shell:\s*/, "") : "…"), compact: true, ttl: 130000 });
  clearTimeout(S.runTimers.get(sid));
  S.runTimers.set(sid, setTimeout(() => { if (S.running.delete(sid)) { Notify.resolve("run:" + sid); feedback("Still no result: check the chat", "warning"); } }, 125000));
}
function notifyReply(sid) {
  const s = sessionOf(sid), text = S.lastReply.get(sid); if (!text) return;
  S.lastReply.delete(sid);
  S.unread.set(sid, (S.unread.get(sid) || 0) + 1);
  notify("reply", { key: "reply:" + sid, sid, title: s ? s.title : "Sanctuary", body: snippet(text) });
  render();
}
function onSessionChange(old, s) {
  if (!old) return;
  if (s.status !== "running" && S.running.delete(s.id)) { Notify.resolve("run:" + s.id); clearTimeout(S.runTimers.get(s.id)); }
  if (old.status === "running" && s.status === "idle" && S.lastReply.has(s.id)) notifyReply(s.id);
  if (old.goal_state !== "done" && s.goal_state === "done") notify("success", { key: "goal:" + s.id, sid: s.id, title: "Goal complete", body: s.title });
}

/* clock */
let lastDay = 0;
function tickClock() {
  const d = new Date();
  $("#clockTime").textContent = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  $("#clockDate").textContent = d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
  const day = +sod(d); if (day !== lastDay) { lastDay = day; S.day = 0; renderCal(); }
}
tickClock(); setInterval(tickClock, 5000);

/* ───────────────────────── bridge from Python ───────────────────────── */
window.notch = {
  recv(msg) {
    switch (msg.type) {
      case "init": Object.assign(S, { prefs: msg.prefs || {}, app: msg.app, W: msg.w, H: msg.h }); S.cur = S.prefs.cur || null; loadSessions(); render(); break;
      case "cal": S.events = msg.events || []; renderCal(); break;
      case "api": { const r = apiWait.get(msg.id); apiWait.delete(msg.id); r && r(msg); break; }
      case "event": onEvent(msg.event); break;
      case "conn": setOnline(msg.ok); if (msg.ok) loadSessions(); break;
      case "media": onMedia(msg); break;
      case "art": onArt(msg); break;
      case "hover": setHover(msg.in); break;
      case "toggle": S.asking ? closeAsk("away") : S.expanded ? collapse() : expand({ pin: true, focus: true }); break;
    }
  },
};
render();
post({ cmd: "ready" });
