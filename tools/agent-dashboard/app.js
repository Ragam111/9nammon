"use strict";
// Agent Ops Dashboard front end. Same-origin only; every POST carries the per-process token.
let token = "";
let lastOk = 0;
const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) node.append(c instanceof Node ? c : document.createTextNode(String(c ?? "")));
  return node;
}
const badge = (text, state) => el("span", { class: `badge s-${state || text}` }, text);
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
const ago = (ts) => {
  const s = Math.max(0, Date.now() / 1000 - ts);
  return s < 60 ? `${Math.round(s)}s ago` : s < 3600 ? `${Math.round(s / 60)}m ago` : `${Math.round(s / 3600)}h ago`;
};

async function post(path, body = {}) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Dash-Token": token },
    body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) alert(data.error || `HTTP ${r.status}`);
  refresh();
  return data;
}

function showOutput(title, text) {
  $("output-title").textContent = title;
  $("output-body").textContent = text || "(no output)";
  $("output").showModal();
}

function renderPlan(plan, checks) {
  $("goal").textContent = plan.goal || plan.error || "";
  $("milestones").replaceChildren(...(plan.milestones || []).map((m) =>
    el("div", { class: "milestone" }, el("b", {}, m.id), badge(m.status), el("div", {}, m.title))));
  $("today").replaceChildren(...(plan.today || []).map((t) => {
    const check = checks[t.verify];
    const verify = check
      ? el("button", { type: "button", disabled: check.running, onclick: () => post(`/api/checks/${t.verify}`) },
          check.running ? "running…" : `run ${t.verify}`)
      : el("span", { class: "muted" }, t.verify || "");
    return el("tr", {}, el("td", {}, t.task), el("td", {}, t.owner), el("td", {}, badge(t.status)), el("td", {}, verify));
  }));
}

function renderChecks(checks) {
  $("checks").replaceChildren(...Object.entries(checks).map(([id, c]) => {
    const last = c.last;
    const state = c.running ? badge("running") : last ? badge(last.ok ? "pass" : "fail") : badge("never", "todo");
    const meta = last ? `${ago(last.ts)} · ${last.seconds}s · exit ${last.code}` : "not run yet";
    return el("li", {},
      el("div", { class: "row-main" }, c.label, el("small", {}, meta)),
      el("div", { class: "row-actions" }, state,
        last ? el("button", { type: "button", onclick: () => showOutput(c.label, last.output) }, "output") : "",
        el("button", { type: "button", disabled: c.running, onclick: () => post(`/api/checks/${id}`) }, "run")));
  }));
}

function renderQueue(actions, queue, flags) {
  const sel = $("action-select");
  if (!sel.options.length) {
    for (const [id, a] of Object.entries(actions)) sel.append(el("option", { value: id }, `${a.label} (${a.risk} risk)`));
  }
  [...sel.options].forEach((o) => {
    const flag = actions[o.value].flag;
    o.disabled = Boolean(flag && !flags[flag]?.value);
  });
  $("queue").replaceChildren(...(queue.length ? queue.slice(0, 12).map((q) => el("li", {},
    el("div", { class: "row-main" },
      el("span", { class: q.risk === "high" ? "risk-high" : "" }, q.label),
      el("small", {}, `${q.queued_by} · ${ago(q.queued_at)}${q.note ? " · " + q.note : ""}`)),
    el("div", { class: "row-actions" }, badge(q.state),
      q.state === "pending" ? [
        el("button", { type: "button", class: "approve", onclick: () => {
          if (q.risk !== "high" || confirm(`Run "${q.label}" now?`)) post(`/api/queue/${q.id}/approve`);
        } }, "approve"),
        el("button", { type: "button", class: "reject", onclick: () => post(`/api/queue/${q.id}/reject`) }, "reject"),
      ] : "",
      q.output ? el("button", { type: "button", onclick: () => showOutput(q.label, q.output) }, "output") : "")))
    : [el("li", { class: "muted" }, "Nothing queued.")]));
}

function renderActivity(items) {
  $("activity").replaceChildren(...items.map((a) => el("li", {},
    el("time", {}, clock(a.ts)), el("span", { class: "actor" }, a.actor), el("span", {}, a.message))));
}

function renderRepo(git) {
  $("branch").textContent = git.branch || "—";
  $("head").textContent = git.head || "";
  $("changes").textContent = git.changes_total ? `${git.changes_total} uncommitted change(s): ${git.changes.join(", ")}` : "Working tree clean";
  $("log").replaceChildren(...(git.log || []).map((line) => {
    const [sha, when, ...msg] = line.split("|");
    return el("li", { title: msg.join("|") }, `${sha}  ${when.padEnd(14)}  ${msg.join("|")}`);
  }));
}

function renderConfig(flags, config) {
  $("flags").replaceChildren(...Object.entries(flags).map(([name, f]) => el("li", {},
    el("label", { class: "switch" },
      el("input", { type: "checkbox", checked: f.value, onchange: (e) => post("/api/flags", { name, value: e.target.checked }) }),
      el("span", {}, f.label)))));
  const env = config.exists
    ? config.keys.map((k) => el("li", {}, el("span", { class: "mono" }, k.name), badge(k.set ? "set" : "empty", k.set ? "done" : "todo")))
    : [el("li", { class: "muted" }, "deploy/core/.env does not exist yet (copy .env.example)")];
  $("env").replaceChildren(...env);
}

async function refreshCi() {
  try {
    const ci = await (await fetch("/api/ci")).json();
    if (!ci.enabled) return $("ci").replaceChildren(el("li", { class: "muted" }, "CI polling is off (see flags)."));
    if (ci.error) return $("ci").replaceChildren(el("li", { class: "muted" }, `Cannot reach GitHub: ${ci.error}`));
    $("ci").replaceChildren(...ci.runs.map((r) => el("li", {},
      el("div", { class: "row-main" }, el("a", { href: r.url, target: "_blank", rel: "noopener noreferrer" }, r.name),
        el("small", {}, `${r.branch} · ${r.sha}`)),
      badge(r.conclusion || r.status, r.conclusion === "success" ? "pass" : r.conclusion ? "fail" : "running"))));
  } catch { /* offline */ }
}

async function refresh() {
  try {
    const s = await (await fetch("/api/state")).json();
    token = s.token;
    renderPlan(s.plan, s.checks);
    renderChecks(s.checks);
    renderQueue(s.actions, s.queue, s.flags);
    renderActivity(s.activity);
    renderRepo(s.git);
    renderConfig(s.flags, s.config);
    lastOk = Date.now();
  } catch { /* server stopped */ }
  $("live").classList.toggle("stale", Date.now() - lastOk > 10000);
  $("live").textContent = Date.now() - lastOk > 10000 ? "offline" : "live";
}

$("action-queue").addEventListener("click", () => {
  const action = $("action-select").value;
  const note = prompt("Note for this action (optional, no secrets):") ?? null;
  if (note !== null) post("/api/queue", { action, note });
});
refresh();
refreshCi();
setInterval(refresh, 3000);
setInterval(refreshCi, 60000);
