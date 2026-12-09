"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const rm = (x) => (x === null || x === undefined) ? "–" : "RM " + Math.round(x).toLocaleString("en-MY");
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const COLORS = ["#4C78A8", "#59A14F", "#B07AA1", "#E15759", "#9C755F", "#76B7B2", "#D4A72C", "#F28E2B", "#6F5BB5", "#2F6F8F"];
const ICON = {
  check: '<svg viewBox="0 0 24 24"><path d="m5 12 4.5 4.5L19 7"/></svg>',
  alert: '<svg viewBox="0 0 24 24"><path d="M12 4 2.5 20h19zM12 10v4M12 17.5v.01"/></svg>',
  box: '<svg viewBox="0 0 24 24"><path d="M12 3 4 7v10l8 4 8-4V7zM4 7l8 4 8-4M12 11v10"/></svg>',
  clock: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/></svg>',
  shield: '<svg viewBox="0 0 24 24"><path d="M12 3 5 6v6c0 4 3 7 7 9 4-2 7-5 7-9V6z"/></svg>',
  wrench: '<svg viewBox="0 0 24 24"><path d="M14.5 5.5a4 4 0 0 0 5 5L12 18l-3 3-3-3 3-3 7.5-7.5z"/></svg>',
  cart: '<svg viewBox="0 0 24 24"><path d="M4 5h2l2 10h10l2-7H7M9 19.5v.01M17 19.5v.01"/></svg>',
  plus: '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
  edit: '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg>',
  msg: '<svg viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg>',
  send: '<svg viewBox="0 0 24 24"><path d="m4 12 16-7-6 15-3-6z"/></svg>',
};
const S = {state: null, snap: null, cmp: null, pinned: null, role: "viewer", view: "today", filters: {orders: "all", mats: "short", q: ""}, msgs: null, hist: {a: null, b: null}};

async function api(path, body) {
  const opt = body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json", "X-Kenari": "1"}, body: JSON.stringify(body)};
  const r = await fetch(path, opt);
  if (r.status === 401) { location.href = "/login"; throw new Error("Please sign in again"); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok || j.error) throw new Error(j.error || r.statusText);
  return j;
}
function toast(t) { const el = $("toast"); el.textContent = t; el.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.remove("show"), 3200); }
function prodColor(p) { const i = (S.state?.products || []).indexOf(p); return COLORS[(i < 0 ? 0 : i) % COLORS.length]; }
const prod = (p) => `<span class="prod"><i style="background:${prodColor(p)}"></i>${esc(p)}</span>`;

async function refresh(opts = {}) {
  const st = await api("/api/state");
  S.state = st; S.role = st.user.role;
  $("who").textContent = `${st.user.name} · ${st.user.role === "planner" ? "Planner" : "Viewer"} · ${st.mode === "autopilot" ? "Autopilot" : "Supervised"}`;
  const ok = st.status.sim === "connected";
  $("connDot").className = "dot " + (ok ? "on" : "off");
  $("connText").textContent = !ok ? "Factory not reachable" : st.status.worker === "planning" ? "Re-planning…" : (st.metrics.llm_enabled ? "Live · AI reading on" : "Live · rules only");
  $("banner").hidden = ok; if (!ok) $("banner").textContent = "The factory simulator is not answering. The last plan stays visible; new plans start when it is back.";
  const snaps = st.snapshots;
  if (!snaps.length) { $("view").innerHTML = `<div class="card"><h2>Preparing the first plan…</h2><p class="muted">This takes a second once the factory is connected.</p></div>`; return; }
  const idx = S.pinned ?? snaps.length - 1;
  fillPlanSelect(snaps, idx);
  const sameDay = snaps.filter((s) => s.day === snaps[idx].day && s.index < idx);
  const cidx = sameDay.length ? sameDay[sameDay.length - 1].index : (idx > 0 ? idx - 1 : null);
  const [s, c] = await Promise.all([api(`/api/snapshot/${idx}`), cidx !== null ? api(`/api/snapshot/${cidx}`) : Promise.resolve(null)]);
  S.snap = s; S.cmp = c;
  if (S.view === "messages" || opts.messages) S.msgs = await api("/api/messages").catch(() => []);
  renderAll(opts.fresh);
}
function fillPlanSelect(snaps, idx) {
  const latest = snaps.length - 1;
  $("snap").innerHTML = snaps.map((s) => `<option value="${s.index}">${s.index === latest ? "Latest plan" : "Plan #" + s.index} · Day ${s.day}${s.submitted ? " · sent" : ""}</option>`).reverse().join("");
  $("snap").value = String(idx);
}

function renderAll(fresh) {
  const s = S.snap, st = S.state;
  $("dayTitle").textContent = `Day ${s.day}${s.date ? " · " + s.date.replace(/ \d{4}$/, "") : ""}`;
  const latest = s.index === st.snapshots.length - 1;
  $("daySub").textContent = `${latest ? "Latest plan" : "Older plan #" + s.index}, made ${timeAgo(s.made_at)} for: ${friendlyReason(s.reason)}${s.submitted ? " · submitted" : ""}`;
  const pending = s.approvals.filter((a) => a.status === "pending").length;
  const planner = S.role === "planner";
  $("submit").disabled = !planner || s.submitted || !latest;
  $("submitText").textContent = s.submitted ? "Submitted" : pending ? `Submit plan (${pending} open)` : "Submit plan";
  $("replan").disabled = !planner;
  badge("navDecisions", pending); badge("navRisk", s.risks.filter((r) => r.at_risk).length);
  badge("navShort", (s.materials || []).filter((m) => m.first_shortage !== null).length);
  badge("navMsg", (s.messages || []).length);
  document.querySelectorAll(".side a").forEach((a) => a.classList.toggle("active", a.dataset.view === S.view));
  const views = {today: viewToday, orders: viewOrders, line: viewLine, materials: viewMaterials, messages: viewMessages, history: viewHistory};
  $("view").innerHTML = (views[S.view] || viewToday)();
  bindView();
  if (fresh) document.querySelectorAll(".brief, .decisions").forEach((el) => { el.classList.remove("fresh"); void el.offsetWidth; el.classList.add("fresh"); });
}
function badge(id, n) { const el = $(id); el.hidden = !n; el.textContent = n; }
function timeAgo(t) { const s = Math.max(0, Date.now() / 1000 - t); return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`; }
function friendlyReason(r) {
  return (r || "").split(", ").map((x) => x.replace("day_started", "new day").replace("startup", "start-up").replace(/event_injected \((\w+)\)/, "new $1 message")
    .replace("re-plan requested by", "re-plan by").replace("poll: briefing changed", "briefing changed").replace("_", " ")).join(", ");
}

function viewToday() {
  const s = S.snap, c = S.cmp;
  const risks = s.risks, late = risks.filter((r) => r.at_risk);
  const pending = s.approvals.filter((a) => a.status === "pending");
  const causes = {};
  late.forEach((r) => { const m = (r.cause || "").match(/waiting for ([^,]+)/); const k = m ? m[1] : "capacity"; causes[k] = (causes[k] || 0) + 1; });
  const top = Object.entries(causes).sort((a, b) => b[1] - a[1])[0];
  const down = (s.stations || []).filter((x) => x.status !== "UP");
  let story = late.length
    ? `<b class="r">${late.length} of ${risks.length} orders</b> are projected late${top ? `, mostly ${top[0] === "capacity" ? "because of capacity" : "waiting for <b>" + esc(top[0]) + "</b>"}` : ""}.`
    : `<b class="g">All ${risks.length} open orders</b> are projected on time.`;
  if (down.length) story += " " + down.map((x) => `<b>${x.station}</b> is ${x.status === "DOWN" ? "down" : "running reduced"}${x.return_day ? ` until Day ${x.return_day}` : ""}`).join(", ") + ".";
  story += pending.length ? ` <b class="a">${plural(pending.length, "decision")}</b> ${pending.length === 1 ? "needs" : "need"} you before you submit.` : " Nothing needs your decision.";
  const exp = s.plan.purchases.filter((p) => p.expedite);
  const ot = Object.values(s.plan.overtime).reduce((a, b) => a + b, 0);
  const delta = c && c.day === s.day && c.projected_cost != null && s.projected_cost != null ? s.projected_cost - c.projected_cost : null;
  const onTime = risks.length - late.length;
  return `
  <section class="card brief">
    <div class="story"><h2>Today at a glance</h2><p>${story}</p></div>
    <div class="kpis">
      <div class="kpi"><span>Cost so far</span><strong>${rm(s.cost_so_far)}</strong></div>
      <div class="kpi"><span>Projected to end of run</span><strong>${rm(s.projected_cost)}</strong>${delta !== null && Math.abs(delta) >= 1 ? `<em class="${delta > 0 ? "up" : "down"}">${delta > 0 ? "+" : "−"}${rm(Math.abs(delta))} vs previous plan</em>` : ""}</div>
      <div class="kpi"><span>On time outlook</span><strong>${onTime} / ${risks.length}</strong></div>
      <div class="kpi"><span>Spending today</span><strong>${exp.length ? plural(exp.length, "expedite") : "No expedites"}</strong><em>${ot ? ot + " min overtime" : "no overtime"}</em></div>
    </div>
  </section>
  <div class="grid2" style="margin-top:18px">
    <section class="card decisions">
      <div class="card-head"><div><h2>Decisions for you</h2><p>Only what needs a person. Everything else is planned.</p></div></div>
      ${decisionsHtml(s)}
    </section>
    <section class="card">
      <div class="card-head"><div><h2>What changed</h2><p>${c ? "Since plan #" + c.index : "Since the start"}</p></div></div>
      ${changesHtml(s, c)}
    </section>
  </div>
  <section class="card" style="margin-top:18px">
    <div class="card-head"><div><h2>Today's plan by station</h2><p>Each block is one order run, in the order it will be made. Click a block for the order.</p></div>
      <a class="btn small" href="#line">Station details</a></div>
    ${ganttHtml(s)}
  </section>
  <section class="card" style="margin-top:18px">
    <div class="card-head"><div><h2>Orders most at risk</h2><p>Sorted by late penalty exposure</p></div><a class="btn small" href="#orders">All orders</a></div>
    ${late.length ? ordersTable(late.slice().sort((a, b) => b.late_days * b.penalty - a.late_days * a.penalty).slice(0, 6), c) : `<div class="allclear">${ICON.check}<span>No order is projected late.</span></div>`}
  </section>
  <section class="card" style="margin-top:18px">
    <div class="card-head"><div><h2>Why this plan</h2><p>The reasoning behind today's decisions, in plain words</p></div></div>
    <ul class="feed">${s.explanation.map(explainLine).join("")}</ul>
  </section>`;
}

function explainLine(l) {
  const m = l.match(/^(Change|Risk|Shortage|Expedite|Overtime|Purchases|Effect on orders|Projected cost|Sequencing rule)/);
  const k = m ? m[1] : "";
  const icon = k === "Change" ? ICON.msg : k === "Risk" || k === "Shortage" ? ICON.alert : k === "Expedite" || k === "Purchases" ? ICON.cart : k === "Overtime" ? ICON.clock : ICON.check;
  const cls = k === "Risk" || k === "Shortage" ? "risk" : k === "Expedite" || k === "Overtime" ? "attn" : "";
  const text = l.replace(/^(Change|Risk|Shortage): /, "");
  return `<li><span class="fi ${cls}">${icon}</span><span>${esc(text)}</span></li>`;
}

function decisionsHtml(s) {
  if (!s.approvals.length) return `<div class="allclear">${ICON.check}<span>All clear. You can submit the plan.</span></div>`;
  const planner = S.role === "planner";
  const title = {expedite: "Approve air freight?", expedite_total: "Expedite budget exceeded", overtime: "Overtime above guideline", message: "Check this message",
    rush_late: "Rush order will be late", validation: "Plan check", purchase_value: "Large purchase", shortage: "Shortage not fixed", fallback: "Backup plan in use"};
  return s.approvals.map((a) => {
    const risky = ["rush_late", "message", "fallback"].includes(a.kind);
    const icon = a.kind === "message" ? ICON.shield : a.kind.startsWith("expedite") || a.kind === "purchase_value" ? ICON.cart : a.kind === "overtime" ? ICON.clock : ICON.alert;
    const yes = a.kind === "shortage" ? "Keep as is" : a.kind === "message" ? "Mark as checked" : "Approve";
    const no = a.kind === "shortage" ? "Expedite it" : a.kind === "message" ? "Flag" : "Reject";
    const acts = a.status !== "pending" ? `<div class="state">${a.status === "approved" ? "✓ " + esc(yes) : "✗ " + esc(no)} · ${esc(a.by || "")}</div>`
      : planner && !s.submitted ? `<div class="acts"><button class="btn small primary" data-dec="approved" data-id="${esc(a.id)}">${yes}</button><button class="btn small" data-dec="rejected" data-id="${esc(a.id)}">${no}</button></div>`
      : `<div class="state">Waiting for a planner</div>`;
    return `<div class="decision"><div class="ico ${risky ? "risk" : ""}">${icon}</div><div><h3>${esc(title[a.kind] || a.kind)}</h3><p>${esc(a.text)}</p>
      ${a.quote ? `<blockquote>${esc(a.quote)}</blockquote>` : ""}${acts}</div></div>`;
  }).join("");
}

function changesHtml(s, c) {
  const since = c ? c.made_at : 0;
  const ev = S.state.events.filter((e) => e.t > since && e.t <= s.made_at + 0.5 && !["plan"].includes(e.type)).reverse().slice(0, 14);
  if (!ev.length) return `<div class="empty">No changes. The plan was refreshed with the same information.</div>`;
  return `<ul class="feed">${ev.map((e) => {
    let icon = ICON.msg, cls = "", label = "";
    if (e.type === "new_order") { icon = ICON.plus; label = /RUSH/.test(e.text) ? "Rush order" : "New order"; cls = /RUSH/.test(e.text) ? "risk" : ""; }
    else if (e.type === "changed_order") { icon = ICON.edit; label = "Order changed"; }
    else if (e.type === "closed_order") { icon = ICON.edit; label = "Order closed"; }
    else if (e.type === "decision") { icon = ICON.check; label = "Decision"; }
    else if (e.type === "submitted") { icon = ICON.send; label = "Submitted"; }
    else if (e.type === "message") {
      const d = e.detail || {}; label = d.quarantined ? "Message held back" : "Message understood"; cls = d.quarantined ? "attn" : "";
      icon = d.quarantined ? ICON.shield : /down|reduced/.test(e.text) ? ICON.wrench : ICON.msg;
    }
    return `<li><span class="fi ${cls}">${icon}</span><span><small>${esc(label)} · Day ${e.day}</small>${esc(e.text)}</span></li>`;
  }).join("")}</ul>`;
}

function ganttHtml(s) {
  const span = Math.max(...(s.stations || []).map((x) => x.nominal + 120), 600);
  const pct = (m) => (100 * m / span).toFixed(2) + "%";
  const ticks = [0, 120, 240, 360, 480, 600, 720].filter((t) => t <= span);
  const rows = (s.stations || []).map((x) => {
    const capEnd = x.capacity_today, nominal = x.nominal;
    const lost = nominal > capEnd ? `<div class="lost" style="left:${pct(capEnd)};width:${pct(nominal - capEnd)}" title="Not available today: ${nominal - capEnd} min"></div>` : "";
    const ot = x.overtime ? `<div class="ot" style="left:${pct(capEnd)};width:${pct(x.overtime)}" title="Overtime ${x.overtime} min"></div>` : "";
    const blocks = (x.timeline || []).map((b) => {
      const w = Math.max(0.4, 100 * (b.end - b.start) / span);
      const su = b.setup ? `<span class="su" style="width:${(100 * b.setup / (b.end - b.start)).toFixed(1)}%"></span>` : "";
      return `<div class="blk ${b.rush ? "rush" : ""}" data-order="${esc(b.order)}" style="left:${pct(b.start)};width:${w.toFixed(2)}%;background:${prodColor(b.product)}"
        title="${esc(b.order)} · ${esc(b.product)} × ${b.qty} · ${Math.round(b.start)}–${Math.round(b.end)} min${b.setup ? " (incl. " + b.setup + " min setup)" : ""}">${su}<span style="position:relative">${esc(b.order)} ×${b.qty}</span></div>`;
    }).join("");
    const used = Math.round(Math.min(x.planned_load, capEnd + x.overtime));
    return `<div class="lbl"><strong>${x.station} · ${esc(x.name)}</strong><span>${statusWord(x.status)}${x.setups ? " · " + plural(x.setups, "changeover") : ""}</span></div>
      <div class="lane">${lost}${ot}<div class="capline" style="left:${pct(capEnd)}"></div>${blocks}</div>
      <div class="gstat"><strong>${used} / ${capEnd + x.overtime} min</strong>${capEnd + x.overtime ? Math.round(100 * used / (capEnd + x.overtime)) + "% loaded" : "not running"}</div>`;
  }).join("");
  const prods = [...new Set((s.stations || []).flatMap((x) => (x.timeline || []).map((b) => b.product)))];
  return `<div class="gantt">${rows}<div></div><div class="axis">${ticks.map((t) => `<span style="left:${pct(t)}">${t === 0 ? "start" : t / 60 + " h"}</span>`).join("")}</div><div></div></div>
    <div class="legend">${prods.map((p) => `<span><i style="background:${prodColor(p)}"></i>${esc(p)}</span>`).join("")}
      <span><i style="background:rgba(0,0,0,.35)"></i>changeover</span><span><i style="background:repeating-linear-gradient(135deg,#DCE2E6 0 3px,#EEF1F3 3px 6px)"></i>unavailable</span>
      <span><i style="background:repeating-linear-gradient(135deg,rgba(178,107,18,.35) 0 3px,transparent 3px 6px)"></i>overtime</span></div>`;
}
function statusWord(st) { return st === "UP" ? "Running" : st === "DOWN" ? "Down" : "Reduced"; }

function viewOrders() {
  const s = S.snap, f = S.filters;
  const planned = new Set(s.plan.runs.filter((r) => !r.fill).map((r) => r.order));
  const counts = {all: s.risks.length, risk: s.risks.filter((r) => r.at_risk).length, rush: s.risks.filter((r) => r.rush).length, today: s.risks.filter((r) => planned.has(r.order)).length};
  let rows = s.risks.filter((r) => f.orders === "all" || (f.orders === "risk" && r.at_risk) || (f.orders === "rush" && r.rush) || (f.orders === "today" && planned.has(r.order)));
  if (f.q) rows = rows.filter((r) => (r.order + " " + r.product).toLowerCase().includes(f.q.toLowerCase()));
  const chip = (k, l) => `<button class="chip" data-f="orders" data-v="${k}" aria-pressed="${f.orders === k}">${l}<b>${counts[k]}</b></button>`;
  return `<section class="card">
    <div class="card-head"><div><h2>Job order queue</h2><p>Rush orders first, then by due date. Click an order for details.</p></div></div>
    <div class="toolbar"><div class="chips">${chip("all", "All")}${chip("risk", "At risk")}${chip("rush", "Rush")}${chip("today", "Planned today")}</div>
      <input type="search" id="q" placeholder="Search order or product" value="${esc(f.q)}" aria-label="Search orders"></div>
    ${rows.length ? ordersTable(rows, S.cmp) : `<div class="empty">No orders match this filter.</div>`}
  </section>`;
}
function ordersTable(rows, c) {
  const before = {}; if (c) c.risks.forEach((r) => (before[r.order] = r));
  const runs = {}; S.snap.plan.runs.filter((r) => !r.fill).forEach((r) => (runs[r.order] = runs[r.order] || []).push(r));
  return `<div style="overflow:auto"><table><thead><tr><th>Order</th><th>Product</th><th class="r">Qty</th><th>Due</th><th>Progress through its stations</th><th>Outlook</th><th>Today</th></tr></thead><tbody>
  ${rows.map((r) => {
    const b = before[r.order]; const moved = b && b.late_days !== r.late_days;
    const steps = Object.entries(r.progress);
    const out = r.at_risk ? `<span class="pill risk">${r.late_days} day${r.late_days > 1 ? "s" : ""} late</span>` : `<span class="pill ok">On time</span>`;
    const was = moved ? `<span class="was">${b.late_days ? b.late_days + "d late" : "on time"}</span>` : "";
    const tr = (runs[r.order] || []).map((x) => x.station).join(" → ");
    return `<tr data-order="${esc(r.order)}"><td><span class="oid">${esc(r.order)}</span> ${r.rush ? '<span class="pill risk">Rush</span>' : ""}</td><td>${prod(r.product)}</td>
      <td class="r">${r.qty}</td><td>Day ${r.due}<span class="why">${rm(r.penalty)}/day late</span></td>
      <td><div class="steps">${steps.map(([st, p]) => `<div class="${p >= 100 ? "done" : ""}" title="${st}: ${p}%"><i style="width:${p}%"></i></div>`).join("")}</div>
        <div class="stepnames">${steps.map(([st]) => `<span>${st}</span>`).join("")}</div></td>
      <td>${was}${out}<span class="why">${r.at_risk ? esc(r.cause || "") : r.projected_done ? "Done Day " + r.projected_done : ""}</span></td>
      <td>${tr ? `<span class="muted">${esc(tr)}</span>` : '<span class="muted">–</span>'}</td></tr>`;
  }).join("")}</tbody></table></div>`;
}
function orderDrawer(id) {
  const s = S.snap, r = s.risks.find((x) => x.order === id); if (!r) return;
  const runs = s.plan.runs.filter((x) => x.order === id && !x.fill);
  const b = S.cmp && S.cmp.risks.find((x) => x.order === id);
  openDrawer(`${id} · ${r.product}`, `
    <p>${r.rush ? '<span class="pill risk">Rush order</span> ' : ""}${r.at_risk ? `<span class="pill risk">${r.late_days} day${r.late_days > 1 ? "s" : ""} late</span>` : '<span class="pill ok">On time</span>'}</p>
    <dl><dt>Quantity</dt><dd>${r.qty} pcs</dd><dt>Due</dt><dd>Day ${r.due}</dd><dt>Late penalty</dt><dd>${rm(r.penalty)} per day</dd>
      <dt>Projected finish</dt><dd>${r.projected_done ? "Day " + r.projected_done : "After the last planned day"}</dd>
      ${r.at_risk ? `<dt>Why late</dt><dd>${esc(r.cause)}</dd><dt>Exposure</dt><dd>${rm(r.late_days * r.penalty)}</dd>` : ""}
      ${b && b.late_days !== r.late_days ? `<dt>Previous plan</dt><dd>${b.late_days ? b.late_days + " days late" : "on time"}</dd>` : ""}</dl>
    <h3>Route</h3>
    <div class="route">${Object.entries(r.progress).map(([st, p]) => `<div class="${p >= 100 ? "done" : p > 0 ? "part" : ""}"><strong>${st}</strong>${p}%</div>`).join("")}</div>
    <h3>Planned today</h3>
    ${runs.length ? `<ul>${runs.map((x) => `<li>${x.station}: ${x.qty} pcs</li>`).join("")}</ul>` : `<p class="muted">Nothing planned today${r.at_risk ? ", waiting for material or capacity" : ""}.</p>`}`);
}

function viewLine() {
  const s = S.snap;
  return `<section class="card"><div class="card-head"><div><h2>Today's plan by station</h2><p>Hover a block for details. Hatched areas are lost capacity or overtime.</p></div></div>${ganttHtml(s)}</section>
  <div class="stations" style="margin-top:18px">${(s.stations || []).map((x) => {
    const tot = x.capacity_today + x.overtime;
    const use = tot ? Math.min(100, 100 * x.planned_load / tot) : 0;
    const week = Object.entries(x.capacity_next).map(([d, cap]) => `<div title="Day ${d}: ${cap} of ${x.nominal} min"><b class="${cap === 0 ? "zero" : cap < x.nominal ? "lost" : ""}" style="height:${Math.max(3, 30 * cap / x.nominal)}px"></b><span>D${d}</span></div>`).join("");
    const pill = x.status === "UP" ? '<span class="pill ok">Running</span>' : x.status === "DOWN" ? '<span class="pill risk">Down</span>' : '<span class="pill warn">Reduced</span>';
    return `<section class="card st"><div class="st-top"><div><div class="id">${x.station}</div><div class="nm">${esc(x.name)}</div></div>${pill}</div>
      <div class="meter"><i style="width:${use.toFixed(1)}%" class="${x.overtime ? "ot" : ""}"></i></div>
      <div class="muted num">${Math.round(x.planned_load)} of ${tot} min planned${x.overtime ? ` · <b style="color:var(--attn)">+${x.overtime} min overtime</b>` : ""}${x.setups ? ` · ${plural(x.setups, "changeover")}` : ""}</div>
      <div class="week">${week}</div>
      ${x.return_day ? `<div class="ret">Back to full capacity on Day ${x.return_day}</div>` : ""}
      ${x.cause.length ? `<div class="note">${esc(x.cause[0])}</div>` : ""}
      <div class="muted" style="margin-top:10px;font-size:12.5px">Last product on this station: ${esc(x.last_product || "none")}</div></section>`;
  }).join("")}</div>`;
}

function viewMaterials() {
  const s = S.snap, f = S.filters, all = s.materials || [];
  const is = {short: (m) => m.first_shortage !== null, buy: (m) => m.buy.length > 0, late: (m) => m.on_order.some((p) => p.delayed > 0), all: () => true};
  let rows = all.filter(is[f.mats]);
  if (f.q) rows = rows.filter((m) => (m.material + " " + m.name).toLowerCase().includes(f.q.toLowerCase()));
  const chip = (k, l) => `<button class="chip" data-f="mats" data-v="${k}" aria-pressed="${f.mats === k}">${l}<b>${all.filter(is[k]).length}</b></button>`;
  return `<section class="card">
    <div class="card-head"><div><h2>Material needs</h2><p>Stock, deliveries with their real arrival day, the next 10 days of need, and what we buy today. Click a row for the chart.</p></div></div>
    <div class="toolbar"><div class="chips">${chip("short", "Will run short")}${chip("buy", "Buying today")}${chip("late", "Delayed deliveries")}${chip("all", "All")}</div>
      <input type="search" id="q" placeholder="Search material" value="${esc(f.q)}" aria-label="Search materials"></div>
    ${rows.length ? `<div style="overflow:auto"><table><thead><tr><th>Material</th><th class="r">In stock</th><th>Arriving</th><th>Projected stock, next 10 days</th><th>Buying today</th><th>Status</th></tr></thead><tbody>
    ${rows.map((m) => `<tr data-mat="${esc(m.material)}"><td><span class="oid">${esc(m.material)}</span><span class="why">${esc(m.name)}</span></td>
      <td class="r">${Math.round(m.stock).toLocaleString()}</td>
      <td>${m.on_order.map((p) => `<span class="po ${p.delayed > 0 ? "late" : ""}" title="${esc(p.id)} from ${esc(p.supplier)}${p.delayed > 0 ? ", promised Day " + p.promised : ""}">${p.qty.toLocaleString()} · Day ${p.expected}${p.delayed > 0 ? " (+" + p.delayed + ")" : ""}</span>`).join("") || '<span class="muted">–</span>'}</td>
      <td>${spark(Object.values(m.projected), 170, 30)}</td>
      <td>${m.buy.map((b) => `<span class="buy ${b.expedite ? "exp" : ""}">${b.expedite ? "Air · " : ""}${b.qty.toLocaleString()} ${esc(b.supplier)}</span>`).join("") || '<span class="muted">–</span>'}</td>
      <td>${m.first_shortage !== null ? `<span class="pill risk">Short from Day ${m.first_shortage}</span>` : '<span class="pill ok">Covered</span>'}
        ${m.holds.length ? '<span class="pill attn">On hold</span>' : ""}${m.ecn.length ? '<span class="pill info">ECN</span>' : ""}</td></tr>`).join("")}
    </tbody></table></div>` : `<div class="empty">Nothing in this view. ${f.mats === "short" ? "No material is projected to run short." : ""}</div>`}
  </section>`;
}
function spark(vals, w, h) {
  if (!vals.length) return "";
  const max = Math.max(1, ...vals.map(Math.abs)), mid = h / 2, bw = w / vals.length;
  return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="img" aria-label="projected stock">
    <line x1="0" x2="${w}" y1="${mid}" y2="${mid}" stroke="#C9D2D8"/>
    ${vals.map((v, i) => { const bh = Math.max(1, (mid - 1) * Math.abs(v) / max); return `<rect x="${(i * bw + 1).toFixed(1)}" y="${(v >= 0 ? mid - bh : mid).toFixed(1)}" width="${Math.max(1, bw - 2).toFixed(1)}" height="${bh.toFixed(1)}" rx="1.5" fill="${v < 0 ? "#C0392B" : "#0F6B6E"}" opacity="${v < 0 ? 1 : .55}"><title>Day ${i}: ${Math.round(v)}</title></rect>`; }).join("")}</svg>`;
}
function matDrawer(id) {
  const s = S.snap, m = (s.materials || []).find((x) => x.material === id); if (!m) return;
  const days = Object.keys(m.projected).map(Number);
  const proj = days.map((d) => m.projected[d]), need = days.map((d) => (m.need[d] || 0) + (m.forecast[d] || 0));
  const W = 500, H = 190, pad = 28, lo = Math.min(0, ...proj), hi = Math.max(1, ...proj, ...need);
  const x = (i) => pad + i * (W - pad - 10) / Math.max(1, days.length - 1), y = (v) => H - 22 - (H - 40) * (v - lo) / (hi - lo || 1);
  const line = proj.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
  const bars = need.map((v, i) => `<rect x="${(x(i) - 6).toFixed(1)}" y="${y(Math.max(v, lo) + 0).toFixed(1)}" width="12" height="${Math.max(0, y(lo) - y(v)).toFixed(1)}" fill="#D7E2E6"><title>Day ${days[i]} need ${Math.round(v)}</title></rect>`).join("");
  const arr = m.on_order.map((p) => { const i = days.indexOf(p.expected); return i < 0 ? "" : `<g><line x1="${x(i)}" x2="${x(i)}" y1="12" y2="${H - 22}" stroke="#B26B12" stroke-dasharray="3 3"/><text x="${x(i) + 3}" y="20" font-size="10" fill="#B26B12">+${p.qty}</text></g>`; }).join("");
  openDrawer(`${m.material} · ${m.name}`, `
    <p>${m.first_shortage !== null ? `<span class="pill risk">Runs short from Day ${m.first_shortage}</span>` : '<span class="pill ok">Covered for the next 10 days</span>'}</p>
    <svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Projected stock chart">
      <line x1="${pad}" x2="${W - 10}" y1="${y(0)}" y2="${y(0)}" stroke="#9AA8B2" stroke-width="1"/>${bars}${arr}
      <path d="${line}" fill="none" stroke="#0F6B6E" stroke-width="2.5"/>
      ${proj.map((v, i) => `<circle cx="${x(i)}" cy="${y(v)}" r="3.5" fill="${v < 0 ? "#C0392B" : "#0F6B6E"}"><title>Day ${days[i]}: ${Math.round(v)}</title></circle>`).join("")}
      ${days.map((d, i) => `<text x="${x(i)}" y="${H - 6}" font-size="10" text-anchor="middle" fill="#8A98A3">D${d}</text>`).join("")}
    </svg>
    <p class="muted" style="font-size:12.5px">Line: projected stock at end of day. Grey bars: expected use. Dashed lines: deliveries on their real arrival day.</p>
    <dl><dt>In stock</dt><dd>${Math.round(m.stock).toLocaleString()}</dd>
      <dt>Deliveries</dt><dd>${m.on_order.map((p) => `${p.qty.toLocaleString()} from ${esc(p.supplier)} on Day ${p.expected}${p.delayed > 0 ? ` (promised Day ${p.promised}, delayed)` : ""}`).join("<br>") || "none"}</dd>
      <dt>Buying today</dt><dd>${m.buy.map((b) => `${b.qty.toLocaleString()} from ${esc(b.supplier)}${b.expedite ? " by air freight" : ""}`).join("<br>") || "nothing"}</dd>
      <dt>Used by orders</dt><dd>${esc(m.used_by.join(", ") || "none open")}</dd>
      ${m.holds.length ? `<dt>Quality hold</dt><dd>${m.holds.map((h) => `${h.qty} pcs on Day ${h.day}`).join(", ")}</dd>` : ""}
      ${m.ecn.length ? `<dt>Engineering change</dt><dd>${m.ecn.map((e) => `${esc(e.product)}: ${esc(e.remove)} → ${esc(e.add)} ×${e.add_qty} from Day ${e.effective_day}`).join("<br>")}</dd>` : ""}</dl>`);
}

function viewMessages() {
  const msgs = S.msgs;
  if (!msgs) return `<div class="card">Loading messages…</div>`;
  if (!msgs.length) return `<div class="card"><h2>No messages yet</h2><p class="muted">WhatsApp, email and machine alerts appear here with what the system understood from each one.</p></div>`;
  const how = (m) => m.quarantined ? '<span class="pill attn">Held back</span>' : /llm\+rules/.test(m.method) ? '<span class="pill info">AI + rules agree-checked</span>' : /suspicious/.test(m.method) ? '<span class="pill attn">AI doubted, rules used</span>' : '<span class="pill grey">Rules</span>';
  return `<div class="card-head"><div><h2>Messages and what the system understood</h2><p>Left: the original text. Right: the facts the planner uses. Held-back messages are never used.</p></div></div>
  <div class="stack">${msgs.map((m) => `<section class="card msg ${m.quarantined ? "held" : ""}">
    <div class="orig"><div class="meta"><b>${esc(m.sender || "Unknown")}</b><span>${esc(m.channel || "")}</span><span>Day ${m.day}</span></div><div class="text">${esc(m.text)}</div></div>
    <div class="read"><div class="meta">${how(m)}${m.facts.some((f) => (f.confidence ?? 1) < .7) ? '<span class="pill warn">Uncertain</span>' : ""}</div>
      ${m.quarantined ? `<p>This message contains instruction-like text, so it was not used. A planner can read it under Decisions.</p>`
        : m.summary.length ? `<ul>${m.summary.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : `<p class="muted">No planning fact in this message.</p>`}
      ${m.facts.flatMap((f) => f.assumptions || []).slice(0, 3).map((a) => `<div class="assume">Assumption: ${esc(a)}</div>`).join("")}
    </div></section>`).join("")}</div>`;
}

function viewHistory() {
  const snaps = S.state.snapshots;
  const a = S.hist.a ?? (snaps.length > 1 ? snaps.length - 2 : 0), b = S.hist.b ?? snaps.length - 1;
  const opt = (v) => snaps.map((s) => `<option value="${s.index}" ${s.index === v ? "selected" : ""}>Plan #${s.index} · Day ${s.day} · ${esc(friendlyReason(s.reason)).slice(0, 40)}</option>`).reverse().join("");
  return `<div class="grid2">
    <section class="card"><div class="card-head"><div><h2>All plans</h2><p>Every daily plan and re-plan, newest first</p></div></div>
      <ul class="timeline">${snaps.slice().reverse().map((s) => `<li><span class="num">Plan #${s.index}<span class="why">Day ${s.day}</span></span>
        <span>${esc(friendlyReason(s.reason))}<span class="why">${rm(s.projected)} projected · ${s.late} late · ${(s.ms / 1000).toFixed(2)} s</span></span>
        <span>${s.submitted ? '<span class="pill ok">Sent</span>' : s.pending ? `<span class="pill attn">${s.pending} open</span>` : ""}</span></li>`).join("")}</ul></section>
    <section class="card"><div class="card-head"><div><h2>Compare two plans</h2><p>See exactly what a re-plan changed</p></div></div>
      <div class="toolbar"><select id="hA" aria-label="Before">${opt(a)}</select><span class="muted">→</span><select id="hB" aria-label="After">${opt(b)}</select></div>
      <div id="diff"><div class="empty">Loading…</div></div></section></div>`;
}
async function renderDiff() {
  const el = $("diff"); if (!el) return;
  const a = +$("hA").value, b = +$("hB").value;
  const [A, B] = await Promise.all([api(`/api/snapshot/${a}`), api(`/api/snapshot/${b}`)]);
  const lateA = A.risks.filter((r) => r.at_risk).length, lateB = B.risks.filter((r) => r.at_risk).length;
  const ra = {}; A.risks.forEach((r) => (ra[r.order] = r));
  const moved = B.risks.filter((r) => ra[r.order] && ra[r.order].late_days !== r.late_days);
  const buys = (p) => p.plan.purchases.map((x) => `${x.expedite ? "Air " : ""}${x.qty} ${x.material}`);
  const added = buys(B).filter((x) => !buys(A).includes(x)), removed = buys(A).filter((x) => !buys(B).includes(x));
  const otA = Object.values(A.plan.overtime).reduce((s, v) => s + v, 0), otB = Object.values(B.plan.overtime).reduce((s, v) => s + v, 0);
  const d = (B.projected_cost ?? 0) - (A.projected_cost ?? 0);
  el.innerHTML = `<div class="diffgrid">
      <div><span>Projected cost</span><strong style="color:${d > 0 ? "var(--risk)" : d < 0 ? "var(--ok)" : "inherit"}">${d >= 0 ? "+" : "−"}${rm(Math.abs(d))}</strong></div>
      <div><span>Late orders</span><strong>${lateA} → ${lateB}</strong></div>
      <div><span>Overtime</span><strong>${otA} → ${otB} min</strong></div>
      <div><span>Re-plan time</span><strong>${(B.ms / 1000).toFixed(2)} s</strong></div></div>
    <h3>Orders whose outlook changed</h3>
    ${moved.length ? `<ul class="feed">${moved.map((r) => `<li><span class="fi ${r.late_days > ra[r.order].late_days ? "risk" : ""}">${ICON.alert}</span><span><b>${esc(r.order)}</b> ${esc(r.product)}: ${ra[r.order].late_days ? ra[r.order].late_days + " days late" : "on time"} → ${r.late_days ? r.late_days + " days late" : "on time"}<small>${esc(r.cause || "")}</small></span></li>`).join("")}</ul>` : '<div class="empty">No order outlook changed.</div>'}
    <h3>Purchases</h3>
    ${added.length || removed.length ? `<p>${added.map((x) => `<span class="buy">+ ${esc(x)}</span>`).join("")}${removed.map((x) => `<span class="po">− ${esc(x)}</span>`).join("")}</p>` : '<div class="empty">Same purchases.</div>'}
    <h3>Why the newer plan</h3><ul class="feed">${B.explanation.slice(0, 6).map(explainLine).join("")}</ul>`;
}

function bindView() {
  document.querySelectorAll("[data-dec]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    try { await api("/api/approve", {index: S.snap.index, id: b.dataset.id, decision: b.dataset.dec}); toast(b.dataset.dec === "approved" ? "Noted" : "Done. The plan was updated."); refresh(); }
    catch (e) { toast(e.message); b.disabled = false; }
  }));
  document.querySelectorAll("[data-order]").forEach((el) => el.addEventListener("click", () => orderDrawer(el.dataset.order)));
  document.querySelectorAll("[data-mat]").forEach((el) => el.addEventListener("click", () => matDrawer(el.dataset.mat)));
  document.querySelectorAll(".chip[data-f]").forEach((b) => b.addEventListener("click", () => { S.filters[b.dataset.f] = b.dataset.v; renderAll(); }));
  const q = $("q"); if (q) q.addEventListener("input", () => { S.filters.q = q.value; const pos = q.selectionStart; renderAll(); const n = $("q"); n.focus(); n.setSelectionRange(pos, pos); });
  if ($("hA")) { ["hA", "hB"].forEach((id) => $(id).addEventListener("change", () => { S.hist.a = +$("hA").value; S.hist.b = +$("hB").value; renderDiff(); })); renderDiff(); }
}
function openDrawer(title, html) { $("drawerTitle").textContent = title; $("drawerBody").innerHTML = html; $("drawer").classList.add("open"); $("drawer").setAttribute("aria-hidden", "false"); $("scrim").hidden = false; $("drawerClose").focus(); }
function closeDrawer() { $("drawer").classList.remove("open"); $("drawer").setAttribute("aria-hidden", "true"); $("scrim").hidden = true; }
$("drawerClose").addEventListener("click", closeDrawer); $("scrim").addEventListener("click", closeDrawer);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

function route() { S.view = (location.hash || "#today").slice(1); S.filters.q = ""; if (S.view === "messages") api("/api/messages").then((m) => { S.msgs = m; S.snap && renderAll(); }).catch(() => {}); if (S.snap) renderAll(); $("view").focus({preventScroll: true}); window.scrollTo(0, 0); }
window.addEventListener("hashchange", route);
$("snap").addEventListener("change", (e) => { const v = +e.target.value; S.pinned = v === S.state.snapshots.length - 1 ? null : v; refresh(); });
$("replan").addEventListener("click", async () => { try { await api("/api/replan", {}); toast("Re-planning with the latest information…"); } catch (e) { toast(e.message); } });
$("submit").addEventListener("click", async () => {
  const pend = S.snap.approvals.filter((a) => a.status === "pending").length;
  if (pend && !window.confirm(`${plural(pend, "decision")} still open. Submit the plan anyway?`)) return;
  try { await api("/api/submit", {index: S.snap.index}); toast(`Plan for Day ${S.snap.day} submitted`); refresh(); } catch (e) { toast(e.message); }
});
$("logout").addEventListener("click", async () => { await api("/api/logout", {}).catch(() => {}); location.href = "/login"; });

function connect() {
  const es = new EventSource("/api/stream");
  es.addEventListener("plan", (e) => { const d = JSON.parse(e.data); toast(`New plan for Day ${d.day} ready in ${(d.ms / 1000).toFixed(1)} s`); refresh({fresh: true, messages: true}); });
  ["decision", "submitted", "finished"].forEach((n) => es.addEventListener(n, () => refresh()));
  es.onerror = () => { $("connDot").className = "dot off"; $("connText").textContent = "Reconnecting…"; };
  es.onopen = () => refresh();
}
S.view = (location.hash || "#today").slice(1);
refresh().catch((e) => toast(e.message));
connect();
setInterval(() => refresh().catch(() => {}), 20000);
