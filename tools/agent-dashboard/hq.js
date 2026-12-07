// Agent HQ front end. Same-origin only; every POST carries the per-process dashboard token.
// Renders the floor in 3D (Three.js, vendored) when WebGL is there and fast enough, else in 2D.
// All data goes into the page with textContent, never innerHTML.

let token = "";
let snap = null;
let renderer = null;
let rendererKind = "";
let autoFellBack = "";
let selected = "";
const $ = (id) => document.getElementById(id);
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---------------------------------------------------------------- data helpers
async function post(path, body = {}) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Dash-Token": token },
    body: JSON.stringify(body),
  });
  let data = {};
  try { data = await r.json(); } catch { /* empty body */ }
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "text") n.textContent = v;
    else if (k === "on") for (const [ev, fn] of Object.entries(v)) n.addEventListener(ev, fn);
    else if (k === "style") for (const [sk, sv] of Object.entries(v)) n.style.setProperty(sk, sv);
    else n.setAttribute(k, v);
  }
  for (const kid of kids) if (kid != null) n.append(kid);
  return n;
}

// ---------------------------------------------------------------- shared floor layout
// World units: four 6x6 zones in a 2x2 grid with a 1-unit aisle. x right, y toward viewer.
export const ZONES = { infra: [0, 0], dev: [7, 0], ops: [0, 7], dcu: [7, 7] };
const SPOTS = {
  3: [[1.4, 2.4], [3, 2.4], [4.6, 2.4]],
  5: [[2, 1.6], [4, 1.6], [1.2, 3.8], [3, 3.8], [4.8, 3.8]],
};

export function layout(agents) {
  const byDept = {};
  for (const a of agents) (byDept[a.dept] ||= []).push(a);
  const out = [];
  for (const [dept, list] of Object.entries(byDept)) {
    const [zx, zy] = ZONES[dept];
    const spots = SPOTS[list.length] || list.map((_, i) => [1 + i, 2.5]);
    list.forEach((a, i) => out.push({ ...a, x: zx + spots[i][0], y: zy + spots[i][1] }));
  }
  return out;
}

export function agentState(s, a) {
  const d = s?.departments?.[a.dept];
  if (!d || !d.alive) return { state: "off", task: null };
  return d.agents[a.id] || { state: "idle", task: null };
}

// ---------------------------------------------------------------- 2D isometric renderer
function create2D(stage, onSelect) {
  const canvas = el("canvas", { role: "img", "aria-label": "Agent HQ floor (2D)" });
  stage.replaceChildren(canvas);
  const ctx = canvas.getContext("2d");
  let W = 0, H = 0, S = 20, CX = 0, CY = 0, raf = 0, data = null, hits = [];
  const placed = () => (data ? layout(data.agents) : []);

  function resize() {
    const dpr = Math.min(devicePixelRatio || 1, 2);
    W = stage.clientWidth; H = stage.clientHeight;
    canvas.width = W * dpr; canvas.height = H * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    S = Math.min(W / 28, H / 15.5);
    CX = W / 2; CY = H / 2 - 6.5 * S;
  }
  const P = (x, y, z = 0) => [CX + (x - y) * S, CY + (x + y) * S * 0.5 - z * S];

  function poly(pts, fill, stroke) {
    ctx.beginPath();
    pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
    if (fill) { ctx.fillStyle = fill; ctx.fill(); }
    if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = 1; ctx.stroke(); }
  }

  function box(x, y, w, d, h, top, side) {
    const a = P(x, y, h), b = P(x + w, y, h), c = P(x + w, y + d, h), e = P(x, y + d, h);
    const b0 = P(x + w, y), c0 = P(x + w, y + d), e0 = P(x, y + d);
    poly([e, c, c0, e0], side);
    poly([c, b, b0, c0], shade(side, -18));
    poly([a, b, c, e], top);
  }

  function zone(dept, d) {
    const [zx, zy] = ZONES[dept];
    const on = d.alive;
    poly([P(zx, zy), P(zx + 6, zy), P(zx + 6, zy + 6), P(zx, zy + 6)], hexA(d.color, on ? 0.28 : 0.1), hexA(d.color, 0.8));
    // resource gauges in the zone's front corner: memory and queue, as iso columns
    const mem = Math.min(1, (d.rss_kb || 0) / 102400);
    const q = Math.min(1, (d.counts?.queued || 0) / 10);
    box(zx + 5.0, zy + 5.2, 0.35, 0.35, 0.1 + 1.6 * mem, d.color, shade(d.color, -40));
    box(zx + 5.5, zy + 5.2, 0.35, 0.35, 0.1 + 1.6 * q, "#fb7185", "#be123c");
    // label on a dark pill at the zone's back corner
    const label = d.name + (d.paused ? " · paused" : on ? "" : " · stopped");
    const [lx, ly] = P(zx + 0.6, zy + 0.6);
    ctx.font = `600 ${Math.max(10, S * 0.4)}px system-ui`;
    const w = ctx.measureText(label).width + 12;
    ctx.fillStyle = "rgba(15,18,22,.75)";
    roundRect(lx - w / 2, ly - S * 0.9, w, S * 0.62, 6); ctx.fill();
    ctx.fillStyle = "#e6e9ee"; ctx.textAlign = "center";
    ctx.fillText(label, lx, ly - S * 0.45);
  }

  function chibi(a, st, t) {
    const k = S * 0.95;
    const working = st.state === "working";
    const bob = reduceMotion ? 0 : working ? Math.sin(t * 9 + a.x) * k * 0.05 : Math.sin(t * 2 + a.x) * k * 0.02;
    let [x, y] = P(a.x, a.y);
    ctx.save();
    if (st.state === "off") { ctx.globalAlpha = 0.4; ctx.filter = "grayscale(1)"; }
    // shadow
    ctx.fillStyle = "rgba(0,0,0,.3)";
    ctx.beginPath(); ctx.ellipse(x, y, k * 0.32, k * 0.13, 0, 0, Math.PI * 2); ctx.fill();
    y += bob;
    const color = snap?.departments?.[a.dept]?.color || "#888";
    // body
    ctx.fillStyle = color;
    roundRect(x - k * 0.26, y - k * 0.62, k * 0.52, k * 0.6, k * 0.16); ctx.fill();
    ctx.fillStyle = "rgba(255,255,255,.85)";
    roundRect(x - k * 0.08, y - k * 0.58, k * 0.16, k * 0.22, k * 0.04); ctx.fill();
    // head
    const hy = y - k * 0.98, hr = k * 0.34;
    const hair = a.look.hair;
    if (a.look.style === "long") { ctx.fillStyle = hair; roundRect(x - hr * 1.05, hy - hr * 0.3, hr * 2.1, hr * 1.9, hr * 0.5); ctx.fill(); }
    if (a.look.style === "twin") {
      ctx.fillStyle = hair;
      for (const s of [-1, 1]) { ctx.beginPath(); ctx.arc(x + s * hr * 1.15, hy + hr * 0.2, hr * 0.42, 0, Math.PI * 2); ctx.fill(); }
    }
    ctx.fillStyle = "#ffe2c6"; ctx.beginPath(); ctx.arc(x, hy, hr, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = hair;
    ctx.beginPath(); ctx.arc(x, hy - hr * 0.1, hr * 1.04, Math.PI * 1.02, Math.PI * 1.98); ctx.closePath(); ctx.fill();
    if (a.look.style === "spiky") {
      for (let i = -2; i <= 2; i++) {
        poly([[x + i * hr * 0.4 - hr * 0.25, hy - hr * 0.6], [x + i * hr * 0.45, hy - hr * 1.45], [x + i * hr * 0.4 + hr * 0.25, hy - hr * 0.6]], hair);
      }
    }
    if (a.look.style === "bob") { ctx.fillStyle = hair; ctx.fillRect(x - hr * 1.02, hy - hr * 0.2, hr * 0.3, hr * 1.0); ctx.fillRect(x + hr * 0.72, hy - hr * 0.2, hr * 0.3, hr * 1.0); }
    // eyes (blink every few seconds)
    const blink = !reduceMotion && (t + a.x * 0.37) % 4 < 0.12;
    for (const s of [-1, 1]) {
      const ex = x + s * hr * 0.38, ey = hy + hr * 0.18;
      if (blink || st.state === "paused") {
        ctx.strokeStyle = "#1b1f24"; ctx.lineWidth = Math.max(1, k * 0.03);
        ctx.beginPath(); ctx.moveTo(ex - hr * 0.14, ey); ctx.lineTo(ex + hr * 0.14, ey); ctx.stroke();
      } else {
        ctx.fillStyle = "#1b1f24"; ctx.beginPath(); ctx.ellipse(ex, ey, hr * 0.13, hr * 0.2, 0, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(ex + hr * 0.04, ey - hr * 0.08, hr * 0.05, 0, Math.PI * 2); ctx.fill();
      }
    }
    ctx.fillStyle = "rgba(244,114,182,.45)";
    for (const s of [-1, 1]) { ctx.beginPath(); ctx.ellipse(x + s * hr * 0.62, hy + hr * 0.45, hr * 0.13, hr * 0.07, 0, 0, Math.PI * 2); ctx.fill(); }
    // accessory
    ctx.lineWidth = Math.max(1, k * 0.03);
    if (a.look.acc === "glasses") {
      ctx.strokeStyle = "#1b1f24";
      for (const s of [-1, 1]) { ctx.beginPath(); ctx.arc(x + s * hr * 0.38, hy + hr * 0.18, hr * 0.24, 0, Math.PI * 2); ctx.stroke(); }
    } else if (a.look.acc === "headset") {
      ctx.strokeStyle = "#111827"; ctx.beginPath(); ctx.arc(x, hy, hr * 1.12, Math.PI * 1.1, Math.PI * 1.9); ctx.stroke();
      ctx.fillStyle = "#111827"; ctx.fillRect(x + hr * 0.95, hy - hr * 0.1, hr * 0.22, hr * 0.45);
    } else if (a.look.acc === "goggles") {
      ctx.fillStyle = "#0f172a"; ctx.fillRect(x - hr, hy - hr * 0.55, hr * 2, hr * 0.18);
      ctx.fillStyle = "#67e8f9";
      for (const s of [-1, 1]) { ctx.beginPath(); ctx.arc(x + s * hr * 0.38, hy - hr * 0.46, hr * 0.2, 0, Math.PI * 2); ctx.fill(); }
    }
    // status bubble
    if (working) {
      const bx = x + k * 0.35, by = hy - hr * 1.7;
      ctx.fillStyle = "rgba(255,255,255,.92)"; roundRect(bx - k * 0.05, by - k * 0.28, k * 0.95, k * 0.34, k * 0.1); ctx.fill();
      ctx.fillStyle = "#1d4ed8"; ctx.font = `600 ${Math.max(9, k * 0.2)}px ui-monospace, monospace`; ctx.textAlign = "left";
      const dots = ".".repeat(1 + (Math.floor(t * 3) % 3));
      ctx.fillText("</>" + (reduceMotion ? "" : dots), bx + k * 0.03, by - k * 0.05);
      ctx.textAlign = "center";
    } else if (st.state === "paused") {
      ctx.fillStyle = "#cbd5e1"; ctx.font = `600 ${Math.max(9, k * 0.24)}px system-ui`;
      ctx.fillText("z" + (reduceMotion ? "" : "z".repeat(Math.floor(t) % 3)), x + k * 0.45, hy - hr * 1.2);
    }
    if (selected === a.id) {
      ctx.strokeStyle = "#fde047"; ctx.lineWidth = 2; ctx.filter = "none";
      ctx.beginPath(); ctx.ellipse(x, y - bob, k * 0.42, k * 0.18, 0, 0, Math.PI * 2); ctx.stroke();
    }
    ctx.restore();
    // name tag
    ctx.fillStyle = "#e6e9ee"; ctx.font = `${Math.max(9, k * 0.22)}px system-ui`; ctx.textAlign = "center";
    ctx.fillText(a.name, x, y - bob + k * 0.3);
    hits.push({ id: a.id, x, y: hy, r: k * 0.6 });
  }

  function roundRect(x, y, w, h, r) {
    ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }

  function frame(ms) {
    const t = ms / 1000;
    ctx.clearRect(0, 0, W, H);
    hits = [];
    if (data) {
      for (const [dept, d] of Object.entries(data.departments)) zone(dept, d);
      const items = placed().sort((p, q) => p.x + p.y - (q.x + q.y));
      for (const a of items) {
        box(a.x - 0.5, a.y + 0.45, 1, 0.5, 0.45, "#cbd5e1", "#64748b");  // desk
        const st = agentState(data, a);
        const [mx, my] = P(a.x, a.y + 0.7, 0.45);
        ctx.fillStyle = st.state === "working" ? "#38bdf8" : "#334155"; ctx.fillRect(mx - S * 0.18, my - S * 0.36, S * 0.36, S * 0.24);  // screen
        chibi(a, st, t);
      }
    }
    raf = requestAnimationFrame(frame);
  }

  const onClick = (ev) => {
    const r = canvas.getBoundingClientRect();
    const px = ev.clientX - r.left, py = ev.clientY - r.top;
    const hit = hits.filter((h) => Math.hypot(h.x - px, h.y - py) < h.r).pop();
    onSelect(hit ? hit.id : "");
  };
  canvas.addEventListener("click", onClick);
  const ro = new ResizeObserver(resize);
  ro.observe(stage);
  resize();
  raf = requestAnimationFrame(frame);
  return {
    update(s) { data = s; },
    destroy() { cancelAnimationFrame(raf); ro.disconnect(); canvas.remove(); },
  };
}

function hexA(hex, a) {
  const n = Number.parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
}
function shade(hex, d) {
  const n = Number.parseInt(hex.slice(1), 16);
  const c = (v) => Math.max(0, Math.min(255, v + d)).toString(16).padStart(2, "0");
  return `#${c(n >> 16)}${c((n >> 8) & 255)}${c(n & 255)}`;
}

// ---------------------------------------------------------------- view switching
function webglOk() {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch { return false; }
}

function getPref() { try { return localStorage.getItem("hq.view") || "auto"; } catch { return "auto"; } }
function setPref(v) { try { localStorage.setItem("hq.view", v); } catch { /* private mode */ } }

async function mountView() {
  const pref = getPref();
  for (const b of document.querySelectorAll("[data-view]")) b.setAttribute("aria-pressed", String(b.dataset.view === pref));
  let want = pref === "2d" ? "2d" : "3d";
  let why = "";
  if (want === "3d" && !webglOk()) { want = "2d"; why = "WebGL not available"; }
  if (pref === "auto" && autoFellBack) { want = "2d"; why = autoFellBack; }
  if (renderer && rendererKind === want) return;
  renderer?.destroy();
  renderer = null;
  const stage = $("stage");
  if (want === "3d") {
    try {
      const mod = await import("/hq3d.js");
      renderer = mod.create3D(stage, select, { layout, agentState, ZONES, reduceMotion, getSelected: () => selected },
        (fps) => onFps(fps));
      rendererKind = "3d";
      $("mode").textContent = "3D (WebGL)";
    } catch (e) {
      why = `3D failed: ${e.message}`.slice(0, 80);
      want = "2d";
    }
  }
  if (want === "2d") {
    renderer = create2D(stage, select);
    rendererKind = "2d";
    $("mode").textContent = why ? `2D (${why})` : "2D";
  }
  if (snap) renderer.update(snap);
}

let slow = 0;
function onFps(fps) {
  if (document.hidden || getPref() !== "auto" || rendererKind !== "3d") return;
  slow = fps < 20 ? slow + 1 : 0;
  if (slow >= 3) {
    autoFellBack = `low FPS: ${Math.round(fps)}`;
    mountView();
  }
}

for (const b of document.querySelectorAll("[data-view]")) {
  b.addEventListener("click", () => { setPref(b.dataset.view); slow = 0; mountView(); });
}

// ---------------------------------------------------------------- selection
function select(id) {
  selected = id;
  const a = snap?.agents.find((x) => x.id === id);
  if (!a) { $("selected").textContent = "Click an agent to see what it is doing."; return; }
  const st = agentState(snap, a);
  const dept = snap.departments[a.dept].name;
  const doing = st.state === "working" ? `working on ${st.task}` : st.state === "off" ? "department stopped" : st.state;
  $("selected").textContent = `${a.name} · ${a.role} · ${dept} · ${doing}`;
}

// ---------------------------------------------------------------- department cards
const cards = {};

function buildCard(dept, d) {
  const g = (label) => {
    const fill = el("i");
    const val = el("span");
    return { row: el("div", { class: "gauge" }, el("span", { text: label }), el("div", { class: "bar" }, fill), val), fill, val };
  };
  const mem = g("Memory"), cpu = g("CPU time"), queue = g("Queue");
  const state = el("span", { class: "pill" });
  const kindSel = el("select", { "aria-label": `Task for ${d.name}` });
  for (const [k, v] of Object.entries(snap.kinds)) {
    if (v.depts.includes(dept)) kindSel.append(el("option", { value: k, text: v.label }));
  }
  const act = (op) => async () => {
    try { await post(`/api/hq/${dept}/${op}`); await refresh(); } catch (e) { msg.textContent = e.message; }
  };
  const msg = el("p", { class: "muted", role: "status" });
  const startBtn = el("button", { type: "button", text: "Start", on: { click: act("start") } });
  const stopBtn = el("button", { type: "button", text: "Stop", on: { click: act("stop") } });
  const pauseBtn = el("button", { type: "button", text: "Pause", on: { click: act("toggle") } });
  const sendBtn = el("button", {
    type: "button", text: "Dispatch",
    on: {
      click: async () => {
        try {
          await post(`/api/hq/${dept}/dispatch`, { kind: kindSel.value });
          msg.textContent = d.process === "running" || cards[dept].running ? "Queued." : "Queued. Start the department to work on it.";
          await refresh();
        } catch (e) { msg.textContent = e.message; }
      },
    },
  });
  const agents = el("ul", { class: "agents" });
  const recent = el("ul", { class: "recent" });
  const card = el("article", { class: "card dept", style: { "--dept": d.color }, "aria-label": d.name },
    el("h2", {}, el("span", { text: d.name }), state),
    el("div", { class: "btns" }, startBtn, stopBtn, pauseBtn),
    el("div", { class: "gauges" }, mem.row, cpu.row, queue.row),
    el("div", { class: "dispatch" }, kindSel, sendBtn), msg,
    el("h3", { text: "Agents" }), agents, el("h3", { text: "Recent tasks" }), recent);
  $("depts").append(card);
  cards[dept] = { state, mem, cpu, queue, agents, recent, startBtn, stopBtn, pauseBtn, running: false };
}

function updateCard(dept, d) {
  if (!cards[dept]) buildCard(dept, d);
  const c = cards[dept];
  c.running = d.process === "running";
  c.state.textContent = !c.running ? "stopped" : !d.alive ? "starting…" : d.paused ? "paused" : "running";
  c.state.className = `pill ${!c.running ? "" : d.paused ? "s-pending" : "s-done"}`;
  c.startBtn.disabled = c.running;
  c.stopBtn.disabled = !c.running;
  c.pauseBtn.textContent = d.paused ? "Resume" : "Pause";
  const mb = (d.rss_kb || 0) / 1024;
  c.mem.fill.style.width = `${Math.min(100, (mb / 100) * 100)}%`;
  c.mem.val.textContent = d.rss_kb ? `${mb.toFixed(0)} MB` : "—";
  c.cpu.fill.style.width = `${Math.min(100, (d.cpu_s || 0) * 2)}%`;
  c.cpu.val.textContent = d.cpu_s != null ? `${d.cpu_s}s` : "—";
  const q = d.counts?.queued || 0;
  c.queue.fill.style.width = `${Math.min(100, q * 10)}%`;
  c.queue.val.textContent = `${q} · ${d.counts?.done || 0} done`;
  c.agents.replaceChildren(...snap.agents.filter((a) => a.dept === dept).map((a) => {
    const st = agentState(snap, a);
    return el("li", {}, el("span", {}, el("b", { text: a.name }), " ", el("small", { text: a.role })),
      el("span", { class: `st-${st.state}`, text: st.state === "working" ? st.task : st.state }));
  }));
  c.recent.replaceChildren(...(d.recent.length ? d.recent.slice(0, 5).map((r) =>
    el("li", {}, el("span", { text: `${r.kind} · ${r.agent || "—"}` }),
      el("span", { class: `pill s-${r.state}`, text: r.state }))) : [el("li", { class: "muted", text: "None yet." })]));
}

// ---------------------------------------------------------------- templates and LAN
function renderTemplates() {
  const list = $("templates");
  if (!snap.templates.length) { list.replaceChildren(el("li", { class: "muted", text: "None yet: dispatch a template task." })); return; }
  list.replaceChildren(...snap.templates.map((t) => el("li", {},
    el("span", {}, el("code", { text: `${t.dept}/${t.name}` }), " ", el("small", { class: "muted", text: `${t.bytes} B` })),
    el("button", { type: "button", text: "View", on: { click: () => viewTemplate(t.dept, t.name) } }))));
}

async function viewTemplate(dept, name) {
  const r = await fetch(`/api/hq/template?dept=${encodeURIComponent(dept)}&name=${encodeURIComponent(name)}`);
  const data = await r.json();
  $("tpl-view").hidden = false;
  $("tpl-name").textContent = `${dept}/${name}`;
  $("tpl-text").textContent = data.text ?? data.error;
}

$("tpl-copy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("tpl-text").textContent); $("tpl-copy").textContent = "Copied"; } catch {
    $("tpl-copy").textContent = "Select and copy";
  }
  setTimeout(() => { $("tpl-copy").textContent = "Copy"; }, 1500);
});

$("lan-build").addEventListener("click", async () => {
  try {
    await post("/api/hq/dcu/dispatch", { kind: "lan_payload" });
    $("lan-msg").textContent = cards.dcu?.running ? "Building the payload…" : "Queued. Start the Data Center Unit to build it.";
  } catch (e) { $("lan-msg").textContent = e.message; }
});
$("lan-preview").addEventListener("click", async () => {
  const data = await (await fetch("/api/hq/lan-preview")).json();
  $("lan-out").hidden = false;
  $("lan-out").textContent = JSON.stringify(data, null, 2);
  $("lan-msg").textContent = data.ok ? `Would send ${data.bytes} bytes to ${data.target || "(LCA_LAN_RECEIVER_URL not set)"}; key ${data.key}.` : data.error;
});
$("lan-sync").addEventListener("click", async () => {
  try {
    await post("/api/hq/lan-sync", { note: "from Agent HQ" });
    $("lan-msg").textContent = "Queued. Approve it in Agent Ops → Approval queue.";
  } catch (e) { $("lan-msg").textContent = e.message; }
});
for (const [id, op] of [["start-all", "start"], ["stop-all", "stop"]]) {
  $(id).addEventListener("click", async () => { try { await post(`/api/hq/all/${op}`); await refresh(); } catch (e) { $("selected").textContent = e.message; } });
}

// ---------------------------------------------------------------- polling
async function refresh() {
  snap = await (await fetch("/api/hq")).json();
  for (const [dept, d] of Object.entries(snap.departments)) updateCard(dept, d);
  renderTemplates();
  renderer?.update(snap);
  if (selected) select(selected);
}

async function boot() {
  token = (await (await fetch("/api/state")).json()).token;
  await refresh();
  await mountView();
  setInterval(() => refresh().catch(() => { $("mode").textContent = "offline"; }), 2000);
}
boot();
