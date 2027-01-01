"use strict";
/* ─────────────────────────────────────────────────────────────────────────────
   Notification system. One entry point for everything that wants your attention:

     notify("reply", { key, sid, title, body })     collapsed → colored card out of the notch, ring + aura
                                                    expanded  → inline toast (or a chat flash if you're looking at it)
     toast("Copied", { tone, icon })                small feedback inside the expanded window
     Notify.resolve(key)                            take a (sticky) notification back, e.g. approval answered

   To add a new kind, add ONE line to KINDS (and a tone colour in style.css if it needs its own).
   Rules: same `key` coalesces (×N), higher `prio` preempts, `sticky` stays until resolved,
   `quiet` skips the ring/aura (for ambient things like track changes).
   ───────────────────────────────────────────────────────────────────────────── */

const KINDS = {
  reply:    { kicker: "Reply",          tone: "reply",    icon: "chat",  ttl: 7000,  prio: 3 },
  approval: { kicker: "Needs approval", tone: "approval", icon: "warn",  sticky: true, prio: 9 },
  error:    { kicker: "Error",          tone: "error",    icon: "warn",  ttl: 8000,  prio: 7 },
  warning:  { kicker: "Heads up",       tone: "warning",  icon: "warn",  ttl: 7000,  prio: 6 },
  success:  { kicker: "Done",           tone: "success",  icon: "check", ttl: 5000,  prio: 4 },
  reminder: { kicker: "Reminder",       tone: "reminder", icon: "clock", ttl: 9000,  prio: 5 },
  progress: { kicker: "Working",        tone: "progress", icon: "spin",  ttl: 60000, prio: 2, quiet: true },
  music:    { kicker: "Now playing",    tone: "music",    icon: "note",  ttl: 3800,  prio: 1, quiet: true },
  info:     { kicker: "Notice",         tone: "info",     icon: "bell",  ttl: 4800,  prio: 2 },
};

function replay(el, cls) { if (!el) return; el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls); }

const Q = { active: null, list: [], holds: new Map(), t: 0, alertT: 0 };

function words(el, text) {
  el.textContent = "";
  String(text || "").split(/\s+/).filter(Boolean).slice(0, 36).forEach((w, i) => {
    const sp = document.createElement("span"); sp.textContent = w + " "; sp.style.animationDelay = 220 + i * 26 + "ms"; el.appendChild(sp);
  });
}

function notify(kind, d = {}) {
  const K = KINDS[kind] || KINDS.info;
  const n = { ...K, ...d, kind, key: d.key || kind + ":" + (d.sid || ""), count: 1, at: Date.now() };
  n.title = n.title || K.kicker;
  if (S.expanded && !n.force) {          // you're already looking: don't pop anything out of the notch
    if (n.sid && n.sid === S.cur) return;
    if (n.sid != null) S.flash.add(n.sid);
    toast(n.title + (n.body ? " · " + n.body : ""), { tone: n.tone, icon: n.icon, sid: n.sid, ttl: 4200 });
    if (n.sticky) Q.holds.set(n.key, n);
    return;
  }
  if (n.sticky) Q.holds.set(n.key, n);
  const a = Q.active;
  if (a && a.key === n.key) {            // same thing again → update in place
    n.count = n.update || kind === "progress" ? a.count : a.count + 1;
    return show(n, !!(n.update || kind === "progress"));
  }
  const dup = Q.list.findIndex((x) => x.key === n.key);
  if (dup >= 0) { n.count = Q.list[dup].count + 1; Q.list[dup] = n; return; }
  if (!a) return show(n);
  if (n.prio > a.prio) { if (!a.quiet && a.kind !== "progress") Q.list.unshift(a); return show(n); }
  Q.list.push(n); Q.list.sort((x, y) => y.prio - x.prio);
}

function show(n, inPlace) {
  Q.active = n; S.peek = n;
  const peek = $("#peek"), art = $("#peekArt");
  art.className = "peek-art" + (n.art ? " has-img" : ""); art.style.backgroundImage = n.art ? `url("${n.art}")` : "";
  $("#peekIcon").innerHTML = n.art ? "" : I[n.icon] || I.bell;
  $("#peekKicker").textContent = n.kicker;
  const cnt = $("#peekCount"); const t = n.count > 1 ? "×" + n.count : "";
  if (cnt.textContent !== t) { cnt.textContent = t; if (t) replay(cnt, "pop"); }
  $("#peekTitle").textContent = n.title;
  const pb = $("#peekBody");
  if (!inPlace) words(pb, n.body || ""); else if (pb.dataset.t !== (n.body || "")) pb.textContent = n.body || "";   // live updates swap text, no re-reveal
  pb.dataset.t = n.body || "";
  $("#peekBody").style.display = n.body ? "" : "none";
  const act = $("#peekActions"); act.innerHTML = "";
  (n.actions || []).forEach((a) => {
    const b = document.createElement("button"); b.className = "pill-btn" + (a.primary ? " primary" : ""); b.textContent = a.label;
    b.onclick = (e) => { e.stopPropagation(); a.run(); }; act.appendChild(b);
  });
  peek.classList.toggle("compact", !!n.compact);
  // timer / progress bar
  const bar = $("#peekTimer"), fill = bar.firstElementChild;
  bar.className = "peek-timer" + (n.sticky ? " hidden" : "") + (n.value != null ? " determinate" : "");
  clearTimeout(Q.t);
  if (n.value != null) { fill.style.animation = "none"; fill.style.transform = `scaleX(${Math.max(0.02, n.value)})`; }
  else if (!n.sticky) { fill.style.transform = ""; fill.style.setProperty("--ttl", n.ttl + "ms"); fill.style.animation = "none"; void fill.offsetWidth; fill.style.animation = ""; }
  if (!n.sticky) Q.t = setTimeout(dismiss, n.ttl);
  island.dataset.tone = n.tone;
  if (!inPlace) { replay(peek, "enter"); alertPulse(n); }
  else if (n.count > 1) alertPulse(n, true);
  render("grow");
}

function alertPulse(n, small) {
  if (n.quiet) return;
  island.classList.remove("alert"); void island.offsetWidth; island.classList.add("alert");
  replay($("#miniArt"), "bounce"); replay($("#badge"), "pop");
  clearTimeout(Q.alertT); Q.alertT = setTimeout(() => island.classList.remove("alert"), small ? 1600 : 2900);
}

function dismiss() {
  clearTimeout(Q.t);
  const a = Q.active; Q.active = null; S.peek = null;
  if (a && a.sticky) { /* stays in holds until resolved; shows again on next collapse */ }
  const nx = Q.list.shift();
  render(); sync();
  if (nx) setTimeout(() => { if (!S.expanded && !S.peek) show(nx); }, 560);
}

function resolve(key) {
  Q.holds.delete(key); Q.list = Q.list.filter((x) => x.key !== key);
  if (Q.active && Q.active.key === key) dismiss(); else sync();
}

const has = (key) => Q.holds.has(key) || (Q.active && Q.active.key === key) || Q.list.some((x) => x.key === key);
const held = (prefix) => [...Q.holds.keys()].filter((k) => k.startsWith(prefix));
const last = (key) => { const n = Q.holds.get(key) || (Q.active && Q.active.key === key && Q.active) || Q.list.find((x) => x.key === key); return n ? n.body : ""; };

function ambientTone() {
  if (S.peek) return S.peek.tone;
  if (Q.holds.size) return "approval";
  if (unreadCount() > 0) return "reply";
  return "";
}
function sync() {
  island.classList.toggle("hold", Q.holds.size > 0 && !S.expanded);
  const t = ambientTone(); if (t) island.dataset.tone = t; else delete island.dataset.tone;
}

function onExpand() {
  clearTimeout(Q.t); Q.active = null; S.peek = null;
  Q.list = Q.list.filter((x) => x.sticky);
  island.classList.remove("alert");
}
function onCollapse() {
  setTimeout(() => {
    if (S.expanded || S.peek || !Q.holds.size) return;
    const top = [...Q.holds.values()].sort((a, b) => b.prio - a.prio)[0];
    show({ ...top });
  }, 900);
}
function setArt(url) { const a = $("#peekArt"); a.classList.add("has-img"); a.style.backgroundImage = `url("${url}")`; $("#peekIcon").innerHTML = ""; if (S.peek) S.peek.art = url; }

/* click a card → open that chat */
$("#peek").addEventListener("click", () => { const sid = S.peek && S.peek.sid; S.unread.clear(); if (sid != null && sid >= 0) { selectSession(sid); openChat(sid); Notify.dismiss(); } else expand({ pin: true }); });

/* ─────────── toasts (feedback inside the expanded window) ─────────── */
function toast(text, o = {}) {
  const box = $("#toasts"), t = document.createElement("div");
  t.className = "toast"; t.dataset.tone = o.tone || "info";
  t.innerHTML = `<i class="ti">${I[o.icon || "bell"] || ""}</i><span></span>`; t.lastChild.textContent = text;
  if (o.sid != null && o.sid >= 0) t.onclick = () => openChat(o.sid);
  box.appendChild(t);
  while (box.children.length > 3) box.firstElementChild.remove();
  const ttl = o.ttl || 2600;
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 380); }, ttl);
}
/* feedback from anywhere, collapsed or expanded */
function feedback(text, tone = "info", icon) {
  if (S.expanded) toast(text, { tone, icon: icon || (tone === "success" ? "check" : tone === "error" ? "warn" : "bell") });
  else notify(tone === "error" ? "error" : tone === "success" ? "success" : "info", { key: "fb:" + text, title: text, compact: true, ttl: 2400 });
}

/* extra micro-interactions */
$("#btnPin").addEventListener("click", () => { replay($("#btnPin"), "pop"); toast(S.pinned ? "Pinned open · Esc to close" : "Unpinned", { icon: "pin", ttl: 1600 }); });

window.Notify = { onExpand, onCollapse, sync, resolve, setArt, dismiss, has, held, last };
window.notify = notify; window.toast = toast; window.feedback = feedback; window.replay = replay;

/* ─────────────────────────── demo / test harness ───────────────────────────
   notch.py --demo            full tour of every kind
   notch.py --demo <kind>     one kind        notch.py --notify <kind> "Title" "Body"                */
const SAMPLES = {
  reply:    { key: "reply:demo", sid: -1, title: "Daily summary", body: "Three things worth your attention: the backup finished, two chats are waiting for you, and your browser session is still signed in." },
  approval: { key: "approval:demo", sid: -1, title: "Run shell command?", body: "git push origin main", },
  error:    { title: "Provider unreachable", body: "GLM request timed out after 30s. I'll retry once automatically." },
  warning:  { title: "Budget at 80%", body: "Z.ai usage is $4.01 of your $5.00 monthly limit." },
  success:  { title: "Backup complete", body: "Vault and database saved to ~/Backups (42 MB)." },
  reminder: { title: "Standup in 10 min", body: "Team sync · 10:00 · Meet link ready" },
  progress: { key: "progress:demo", title: "Indexing vault", body: "128 of 412 notes", value: 0.3 },
  music:    { key: "music", title: "Midnight City", body: "M83 · Spotify" },
  info:     { title: "New version available", body: "Sanctuary 0.4 includes scheduled goals." },
};
const Demo = {
  timers: [],
  at(ms, fn) { this.timers.push(setTimeout(fn, ms)); },
  stop() { this.timers.forEach(clearTimeout); this.timers = []; },
  async ready() { if (S.expanded) { S.pinned = false; collapse(); await new Promise((r) => setTimeout(r, 750)); } },
  async run(name) {
    this.stop(); await this.ready();
    if (name && SAMPLES[name]) return this.one(name);
    return this.tour();
  },
  one(kind) {
    const s = { ...SAMPLES[kind] }; if (s.actions === undefined && kind === "approval") s.actions = this.approvalActions();
    if (kind === "music" && S.media) { s.title = S.media.title; s.body = [S.media.artist, S.media.source].join(" · "); s.art = S.art.get(S.media.key); }
    notify(kind, s);
    if (kind === "progress") this.animateProgress();
  },
  approvalActions() { return [{ label: "Approve", primary: true, run: () => { Notify.resolve("approval:demo"); feedback("Approved", "success"); } }, { label: "Deny", run: () => { Notify.resolve("approval:demo"); feedback("Denied", "info", "x"); } }]; },
  animateProgress() {
    let v = 0.3; const total = 412;
    const step = () => { v += 0.07 + Math.random() * 0.05; if (v >= 1) { notify("progress", { ...SAMPLES.progress, value: 1, body: `${total} of ${total} notes` }); return this.at(500, () => { Notify.resolve("progress:demo"); notify("success", { title: "Vault indexed", body: "412 notes searchable in 3.1s." }); }); }
      notify("progress", { ...SAMPLES.progress, value: v, body: `${Math.round(v * total)} of ${total} notes`, update: true }); this.at(420, step); };
    this.at(500, step);
  },
  tour() {
    const seq = [
      [0, () => this.one("reply")],
      [8200, () => this.one("music")],
      [12600, () => this.one("progress")],
      [19500, () => this.one("warning")],
      [27000, () => this.one("error")],
      [35500, () => this.one("reminder")],
      [45000, () => { // coalescing: three quick replies in a row
        notify("reply", { key: "reply:burst", title: "Research chat", body: "Found the first source." });
        this.at(1100, () => notify("reply", { key: "reply:burst", title: "Research chat", body: "Found a second source, comparing them." }));
        this.at(2200, () => notify("reply", { key: "reply:burst", title: "Research chat", body: "Done. Three sources agree. Summary is ready." }));
      }],
      [54000, () => this.one("approval")],
      [64000, () => { Notify.resolve("approval:demo"); this.at(900, () => feedback("Approved", "success")); }],
    ];
    seq.forEach(([ms, fn]) => this.at(ms, fn));
  },
};
window.Demo = Demo;

/* control messages from the CLI */
const _recv = window.notch.recv;
window.notch.recv = function (msg) {
  if (msg.type === "notify") return notify(msg.kind, { title: msg.title, body: msg.body, ...(msg.opts || {}) });
  if (msg.type === "demo") return Demo.run(msg.name);
  return _recv.call(this, msg);
};
