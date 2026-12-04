"use strict";
/* Gold Signals desktop window. Talks to Python through window.pywebview.api (see desktop/app.py: Bridge). */

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const price = (n) => (n == null ? "—" : Number(n).toFixed(2));
const money = (n) => "$" + Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const pct = (n) => `${Number(n).toFixed(1)}%`;
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const COPY_ICON = '<svg><use href="#i-copy"/></svg>';
const CHECK_ICON = '<svg><use href="#i-check"/></svg>';

let api = null;
let S = null; // last state from Python
let selected = null; // selected signal id
const autoSelected = new Set(); // new signals already auto-opened once (never again)
let sheet = null; // "messages" | "results" | "ea" | "eas" | "ea-group" | "settings" | "setup" | "order" | "guide" | "ea-guide" | null
let setupStep = "keys";
let groups = [];
const ALERT_SECONDS = 15; // how long a new signal's alert card stays
let alertSeq = 0;
const trd = { data: null, timer: null, only: "all" }; // the Trades page: every order, marked with its group
const gr = { adding: false, loading: false, list: [], error: "", busy: false }; // the Groups page and its picker
let busy = false; // a setup / order call is running
let lastListKey = "";
let lastDetailKey = "";
let geminiNote = ""; // the result of saving the Gemini key, for Settings
let geminiBusy = false;
let fillResult = "";
let takenNote = ""; // why "I didn't take it" / "I took it after all" was refused, for the selected signal
let exportResult = null;
let backupResult = "";
let eaInstalling = ""; // the GoldZoneSignals EA is being added, updated or removed: "Adding…", "Updating…", "Removing…"
let eaInstallNote = ""; // its progress or result, for Settings and the GoldZoneSignals guide
const copied = {}; // copy-button key -> time it was clicked

/* ---------- formatting ---------- */

function fmtTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const now = new Date();
  const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = (day(now) - day(d)) / 86400000;
  if (diff === 0) return hm;
  if (diff === 1) return `Yesterday ${hm}`;
  return `${d.toLocaleDateString([], { day: "numeric", month: "short" })} ${hm}`;
}
function ago(iso) {
  const min = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
  if (min < 60) return `${min} min`;
  const h = Math.floor(min / 60);
  return h < 48 ? `${h} h ${min % 60} min` : `${Math.floor(h / 24)} days`;
}
const entryText = (s) => (s.entry_low === s.entry_high ? price(s.entry_low) : `${price(s.entry_low)} – ${price(s.entry_high)}`);
function tpText(s) {
  const parts = s.tps.map(price);
  if (s.tp_open) parts.push("Open");
  return parts.length ? parts.join(", ") : "—";
}
const STATE_NOTE = { closed: "Closed by the group", cancelled: "Cancelled by the group", deleted: "Deleted by the group" };

/* ---------- left column ---------- */

function statusPill() {
  if (S.mode === "practice") return '<span class="dot"></span>Practice mode';
  const st = S.status || {};
  switch (st.state) {
    case "reading": return `<span class="dot green"></span>Reading ${esc(st.group || "group")}`;
    case "catching_up": return `<span class="dot green pulse"></span>${esc(st.detail || "Catching up…")}`;
    case "connecting": return '<span class="dot pulse"></span>Connecting…';
    case "offline": return '<span class="dot pulse"></span>Offline · reconnecting';
    case "paused": return '<span class="dot"></span>Paused for setup';
    case "error": return '<span class="dot red"></span>Problem · open Settings';
    default: return '<span class="dot"></span>Not set up';
  }
}

function itemHtml(s) {
  const cls = ["item", s.id === selected ? "sel" : "", s.status !== "open" || s.not_taken ? "done" : ""].join(" ");
  const lot = s.lot ? `<span><b>${s.lot.lots.toFixed(2)}</b> lots</span>` : "";
  const note = STATE_NOTE[s.status] ? `<div class="fu" style="color:var(--muted)">${STATE_NOTE[s.status]}</div>` : "";
  const placed = s.orders && s.orders.length ? '<span class="pill grey">PLACED</span>' : s.not_taken ? '<span class="pill grey">NOT TAKEN</span>' : "";
  return `<button class="${cls}" data-id="${s.id}">
    <div class="row"><div><span class="pill ${s.direction}">${s.direction.toUpperCase()}</span><span class="sym">XAUUSD</span>
      ${s.is_new ? '<span class="pill new">NEW</span>' : ""} ${placed}</div><span class="time num">${fmtTime(s.posted_at)}</span></div>
    <div class="entry num">${entryText(s)}</div>
    <div class="meta num"><span>SL <b>${price(s.sl)}</b></span><span>TP <b>${esc(tpText(s))}</b></span>${lot}</div>
    ${s.latest_update ? `<div class="fu num">${esc(s.latest_update.text)} · ${fmtTime(s.latest_update.at)}</div>` : ""}${note}
  </button>`;
}

const groupDot = (g) => g.state === "reading" ? "green" : g.state === "catching_up" ? "green pulse" : g.state === "error" ? "red" : "pulse";
const groupWord = (g) => g.state === "reading" ? "Reading" : g.state === "catching_up" ? (g.detail || "Catching up…")
  : g.state === "error" ? (g.detail || "Can't open this group") : S.mode === "practice" ? "Not read in Practice mode" : "Connecting…";

// One tab per group the app reads, and a button to add another. Only in Live mode, once Telegram is set up.
function groupTabsHtml() {
  const list = S.groups || [];
  if (S.mode !== "live" || !list.length) return "";
  const tabs = list.map((g) => `<button class="gtab ${g.viewing ? "on" : ""}" data-action="view-group" data-gid="${esc(g.group)}" title="${esc(g.name)} · ${esc(groupWord(g))}">
    <span class="dot ${groupDot(g)}"></span><span class="name">${esc(g.name)}</span>${!g.viewing && g.new ? `<span class="count">${g.new}</span>` : ""}</button>`).join("");
  return `${list.length > 1 ? tabs : ""}<button class="gtab add" data-action="open-groups" title="Read more than one group at the same time">${list.length > 1 ? "Groups" : "+ Add another group"}</button>`;
}

const signedMoney = (n) => (n == null ? "—" : `${n > 0 ? "+" : n < 0 ? "−" : ""}${money(Math.abs(n))}`);
const tone = (n) => (n == null || n === 0 ? "" : n > 0 ? "gain" : "loss");

function tradeResult(t) {
  if (t.state === "closed") return `${t.exit === "tp" ? "TP hit" : t.exit === "sl" ? "SL hit" : "Closed"}`;
  if (t.state === "open") return "Open now";
  if (t.state === "waiting") return "Limit waiting";
  if (t.state === "none") return "Not filled";
  return "Open MT5 to see";
}

// Every order placed from the groups' signals, each marked with the group (the strategy) it came from, and each
// group's score above them: the page to compare groups on a demo account.
function renderTrades() {
  if (sheet !== "trades") return;
  const d = trd.data;
  if (!d) { $("sheet").innerHTML = `${head("Trades")}<p class="hint">Loading…</p>`; return; }
  const scores = d.groups.map((g) => `<tr><td>${esc(g.name)}</td><td>${g.orders}</td><td>${g.won}</td><td>${g.lost}</td>
      <td>${g.win_pct == null ? "—" : `${g.win_pct}%`}</td><td>${g.open}${g.open && g.floating ? ` <span class="${tone(g.floating)}">(${signedMoney(g.floating)})</span>` : ""}</td>
      <td class="${tone(g.profit)}"><b>${g.won + g.lost ? signedMoney(g.profit) : "—"}</b></td></tr>`).join("");
  const many = d.groups.length > 1;
  const pick = many ? `<div class="btns"><button class="chip ${trd.only === "all" ? "on" : ""}" data-action="trades-only" data-gid="all">All groups</button>${
    d.groups.map((g) => `<button class="chip ${trd.only === g.group ? "on" : ""}" data-action="trades-only" data-gid="${esc(g.group)}">${esc(g.name)}</button>`).join("")}</div>` : "";
  const shown = d.trades.filter((t) => trd.only === "all" || t.group === trd.only);
  const when = (iso) => new Date(iso).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const rows = shown.map((t) => `<tr><td>${when(t.at)}</td><td class="strategy" title="${esc(t.group_name)}">${esc(t.group_name)}</td>
      <td>#${t.signal_id} ${t.direction ? `<span class="pill ${t.direction}">${t.direction.toUpperCase()}</span>` : ""}</td>
      <td>${Number(t.lots).toFixed(2)}</td><td>${price(t.price)}</td><td>${price(t.sl)}</td><td>${t.tp == null ? "Open" : price(t.tp)}</td>
      <td title="${t.auto ? "Placed by the app's Auto trade" : "Placed by you"}">${t.auto ? "Auto" : "You"}</td><td>${tradeResult(t)}</td>
      <td class="${tone(t.profit)}">${t.state === "closed" || t.state === "open" ? signedMoney(t.profit) : "—"}</td></tr>`).join("");
  const scroll = $("trade-scroll") ? $("trade-scroll").scrollTop : 0;
  $("sheet").innerHTML = `${head("Trades")}
    <p class="hint">Every order placed from a signal, by the app's Auto trade or by you, marked with the group it came from. Use it on a demo account to see which group does better. Profit is what MT5 paid, in ${esc(d.currency || "your account's money")}, after swap and commission.</p>
    ${d.mt5_ready ? "" : '<p class="hint bad">MT5 isn\'t open: results that already came in are shown, the rest appear when MT5 is open and logged in.</p>'}
    <table class="res-table trade-table num"><thead><tr><th>Group</th><th>Orders</th><th>Won</th><th>Lost</th><th>Win rate</th><th>Open now</th><th>Profit</th></tr></thead>
      <tbody>${scores || '<tr><td colspan="7">No group yet.</td></tr>'}</tbody></table>
    ${pick}
    ${shown.length ? `<div id="trade-scroll" class="trade-scroll"><table class="res-table trade-table num"><thead><tr><th>Placed</th><th>Group</th><th>Signal</th><th>Lot</th><th>Entry</th><th>SL</th><th>TP</th><th>By</th><th>Result</th><th>Profit</th></tr></thead>
      <tbody>${rows}</tbody></table></div>` : '<div class="empty">No orders yet.<br>They appear here once Auto trade, or you, place one from a signal.</div>'}
    <p class="hint">Won and lost count closed orders; a signal with three TPs is three orders. Trades an EA places in MT5 by itself are on the EA page.</p>`;
  if ($("trade-scroll")) $("trade-scroll").scrollTop = scroll;
}

async function loadTrades() {
  clearTimeout(trd.timer);
  if (sheet !== "trades") return;
  try { trd.data = await api.trades(); } catch (err) { /* keep what's shown */ }
  renderTrades();
  trd.timer = setTimeout(loadTrades, 5000);
}

// A new signal's alert: a card at the top right with what to trade, which closes by itself. Click it to open the
// signal (in its group); the sound comes from the app itself (Settings can turn it off).
function showAlert(a) {
  const box = $("alerts");
  if (!box) return;
  const id = `alert-${++alertSeq}`;
  const range = a.entry_low === a.entry_high ? price(a.entry_low) : `${price(a.entry_low)} – ${price(a.entry_high)}`;
  const tps = a.tps.length ? a.tps.map(price).join(", ") + (a.tp_open ? ", Open" : "") : "Open";
  const el = document.createElement("div");
  el.id = id;
  el.className = `alert-card ${a.direction}`;
  el.dataset.action = "alert-open";
  if (a.signal_id != null) el.dataset.mid = a.signal_id;
  if (a.group) el.dataset.gid = a.group;
  el.innerHTML = `<div class="top"><span class="pill ${a.direction}">${a.direction.toUpperCase()}</span><b>${a.test ? "TEST ALERT" : "NEW SIGNAL"}</b><span>XAUUSD · ${a.market ? "now" : "limit"}</span></div>
    <div class="entry num">${range}</div>
    <div class="levels num"><span>SL <b>${price(a.sl)}</b></span><span>TP <b>${esc(tps)}</b></span></div>
    ${a.group_name && !a.test ? `<div class="from">${esc(a.group_name)}</div>` : a.test ? '<div class="from">This is how a new signal looks and sounds.</div>' : ""}
    <button class="x" data-action="alert-close" title="Close">✕</button>
    <span class="life" style="animation-duration:${ALERT_SECONDS}s"></span>`;
  box.prepend(el);
  while (box.children.length > 4) box.lastChild.remove();
  setTimeout(() => closeAlert(el), ALERT_SECONDS * 1000);
}

function closeAlert(el) {
  if (!el || !el.isConnected || el.classList.contains("out")) return;
  el.classList.add("out");
  setTimeout(() => el.remove(), 260);
}

async function openAlert(el) {
  const mid = el.dataset.mid ? Number(el.dataset.mid) : null;
  const gid = el.dataset.gid;
  closeAlert(el);
  if (mid == null) return;
  if (gid && (S.groups || []).some((g) => g.group === gid && !g.viewing)) {
    const r = await api.view_group(gid);
    if (!r.ok) return;
    asked.turns = []; asked.error = "";
  }
  if (sheet) closeSheet();
  selected = mid;
  autoSelected.add(mid);
  lastListKey = lastDetailKey = "";
  await refresh();
}

function renderGroupsSheet() {
  const list = S.groups || [];
  const full = list.length >= (S.max_groups || 6);
  const auto = S.auto_place && S.auto_place.on;
  const rows = list.map((g) => `<div class="group-row">
      <div class="who"><b>${esc(g.name)}</b><span class="sub"><span class="dot ${groupDot(g)}"></span>${esc(groupWord(g))}${g.viewing ? " · on screen" : ""}</span></div>
      <div class="acts">
        <label class="check" title="The app's Auto trade places this group's signals"><input type="checkbox" data-action="group-auto" data-gid="${esc(g.group)}" ${g.auto ? "checked" : ""} ${gr.busy ? "disabled" : ""}> Auto trade</label>
        ${g.viewing ? "" : `<button class="btn" data-action="view-group" data-gid="${esc(g.group)}" ${gr.busy ? "disabled" : ""}>Show</button>`}
        ${list.length > 1 ? `<button class="btn" data-action="stop-group" data-gid="${esc(g.group)}" ${gr.busy ? "disabled" : ""}>Stop reading</button>` : ""}
      </div></div>`).join("");
  let picker = "";
  if (gr.adding) {
    const f = ($("groups-filter") ? $("groups-filter").value : "").trim().toLowerCase();
    const have = new Set(list.map((g) => g.group));
    const shown = gr.list.filter((g) => !have.has(String(g.id)) && g.name.toLowerCase().includes(f));
    picker = gr.loading ? '<p class="hint">Loading your Telegram groups…</p>'
      : `<input id="groups-filter" placeholder="Search your Telegram groups" value="${esc($("groups-filter") ? $("groups-filter").value : "")}">
        <div class="group-pick">${shown.length
          ? shown.map((g) => `<button class="group-option" data-action="add-group" data-gid="${g.id}" data-name="${esc(g.name)}" ${gr.busy ? "disabled" : ""}><span>${esc(g.name)}</span><span class="hint">Add ›</span></button>`).join("")
          : '<div class="empty">No groups match.</div>'}</div>`;
  }
  const add = gr.adding ? `<button class="btn" data-action="add-group-cancel" ${gr.busy ? "disabled" : ""}>Cancel</button>`
    : full ? `<span class="hint">The app reads up to ${S.max_groups || 6} groups at once.</span>`
    : S.mode !== "live" ? '<span class="hint">Switch to Live mode in Settings to add a group.</span>'
    : `<button class="btn primary" data-action="add-group-open">+ Add a group</button>`;
  $("sheet").innerHTML = `${head("Groups")}
    <p class="hint">The app reads all of these at the same time. Each has its own tab on the main screen: click a tab to see that group's signals, Messages, Results and Ask. A notification says which group it's from, and clicking it opens that group.</p>
    <div class="group-rows">${rows}</div>
    ${gr.error ? `<p class="hint bad">${esc(gr.error)}</p>` : ""}
    ${picker}
    <div class="row">${add}<span></span></div>
    <p class="hint">${auto ? "Auto trade is on: it places the signals of every group ticked above. " : "Auto trade (on the EA page) places the signals of every group ticked above. "}When two groups post the same trade within 30 minutes, only the first is placed. Stopping a group keeps what the app saved of it.</p>`;
  const box = $("groups-filter");
  if (box && gr.focus) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
}

async function viewGroup(gid) {
  const r = await api.view_group(gid);
  if (!r.ok) return;
  selected = null;
  lastListKey = lastDetailKey = "";
  asked.turns = []; asked.error = ""; // a conversation is about one group
  await refresh();
  if (sheet === "groups") renderGroupsSheet();
}

async function groupsAct(work) {
  gr.busy = true; gr.error = "";
  renderGroupsSheet();
  let r;
  try { r = await work(); } catch (err) { r = { ok: false, error: String(err) }; }
  gr.busy = false;
  if (!r.ok) gr.error = r.error || "That didn't work.";
  selected = null;
  lastListKey = lastDetailKey = "";
  await refresh();
  if (sheet === "groups") renderGroupsSheet();
  return r;
}

async function groupsPickerOpen() {
  gr.adding = true; gr.loading = true; gr.error = ""; gr.list = [];
  renderGroupsSheet();
  let r;
  try { r = await api.setup_groups(); } catch (err) { r = { ok: false, error: String(err) }; }
  gr.loading = false;
  if (!r.ok) { gr.adding = false; gr.error = r.error || "Couldn't load your Telegram groups."; api.setup_cancel(); }
  else gr.list = r.groups;
  gr.focus = true;
  if (sheet === "groups") renderGroupsSheet();
}

async function groupsPickerCancel() {
  if (!gr.adding) return;
  gr.adding = false;
  await api.setup_cancel(); // the picker paused the reader: read on
  if (sheet === "groups") renderGroupsSheet();
}

function renderLeft() {
  $("status").innerHTML = statusPill();
  const tabs = groupTabsHtml();
  $("group-tabs").classList.toggle("hidden", !tabs);
  if ($("group-tabs").dataset.key !== tabs) { $("group-tabs").dataset.key = tabs; $("group-tabs").innerHTML = tabs; }
  $("practice").classList.toggle("hidden", S.mode !== "practice");
  const g = S.gemini || {};
  const n = (g.to_check || 0) + (g.waiting || 0);
  $("messages-banner").classList.toggle("hidden", n === 0);
  const look = g.to_check ? `${plural(g.to_check, "message")} ${g.to_check === 1 ? "needs" : "need"} a look` : "";
  const wait = g.waiting ? (look ? `${g.waiting} waiting for Gemini` : `${plural(g.waiting, "message")} waiting for Gemini`) : "";
  $("messages-banner-text").textContent = [look, wait].filter(Boolean).join(" · ");
  const t = S.today;
  $("today").innerHTML = `<div class="label">Today</div><div class="big num">${plural(t.signals, "signal")}</div>
    <div class="sub num">${plural(t.updates, "update")}${t.last_message_at ? ` · last message ${fmtTime(t.last_message_at)}` : ""}</div>`;
  const key = JSON.stringify([S.signals.map((s) => [s.id, s.is_new, s.status, s.lot, s.latest_update, s.orders.length, s.not_taken]), selected]);
  if (key !== lastListKey) {
    lastListKey = key;
    $("list").innerHTML = S.signals.length
      ? S.signals.map(itemHtml).join("")
      : `<div class="empty">${S.mode === "practice" ? "No signals yet.<br>Paste a message above to try the app." : "No signals yet.<br>They'll appear here as the group posts them."}</div>`;
  }
  const st = S.settings;
  $("settings-summary").textContent = `Risk ${pct(st.risk_pct)} · balance ${st.balance != null ? money(st.balance) : "not set"} · MT5 ${mt5Short()}`;
  $("open-messages").innerHTML = `Messages${n ? `<span class="count">${n}</span>` : ""}`;
  $("ea-choice-chip").innerHTML = eaChoiceChip();
}

function mt5Short() {
  const m = S.mt5 || {};
  if (m.state === "ready") return m.account && m.account.demo ? "ready (demo)" : "ready (REAL)";
  return { not_logged_in: "not logged in", not_running: "not open", not_installed: "not installed", no_symbol: "no gold symbol", checking: "checking…" }[m.state] || "—";
}

/* ---------- right column: the selected signal ---------- */

function copyButton(key, value, label = "Copy") {
  if (value == null) return `<button class="copy" disabled>${COPY_ICON}${label}</button>`;
  const done = copied[key] && Date.now() - copied[key] < 1500;
  return `<button class="copy ${done ? "done" : ""}" data-copy="${esc(value)}" data-key="${key}">${done ? CHECK_ICON + "Copied" : COPY_ICON + label}</button>`;
}

function priceBar(d) {
  const m = S.mt5 || {};
  if (d.status !== "open" || d.not_taken) return "";
  if (m.state !== "ready") return `<div class="pricebar"><span class="muted">Live price: ${esc(m.detail || "open MetaTrader 5 and log in to see it")}</span></div>`;
  const c = d.check;
  if (!c) return '<div class="pricebar"><span class="muted">Waiting for gold\'s price from MT5…</span></div>';
  const text = {
    in_range: '<span class="ok">✓ Inside the entry range</span>',
    late: `<span class="bad">⚠ $${c.distance.toFixed(2)} past the entry range (late)</span>`,
    better: `<span class="muted">$${c.distance.toFixed(2)} outside the range, on the side closer to the SL</span>`,
    past_sl: '<span class="bad">✕ Price is past the SL: this signal no longer works</span>',
  }[c.state];
  return `<div class="pricebar num"><span class="muted">Live ${d.direction === "buy" ? "ask" : "bid"}</span><span class="px">${price(c.price)}</span>${text}
    ${c.state !== "past_sl" ? `<span class="muted">· $${c.to_sl.toFixed(2)} to SL</span>` : ""}</div>`;
}

function actions(d) {
  const takenError = takenNote ? `<span class="hint bad">${esc(takenNote)}</span>` : "";
  if (d.not_taken) {
    return `<div class="actions"><span class="pill grey">NOT TAKEN</span>
      <span class="hint">You didn't take this one: no notifications for its updates, and the EA data export marks it "not taken".</span>
      <button class="btn" data-action="took-it">I took it after all</button>${takenError}</div>`;
  }
  const m = S.mt5 || {};
  const label = `Place ${d.direction.toUpperCase()} in MT5`;
  const why = d.status !== "open" ? "This signal has ended."
    : d.copier && d.copier.active ? "The copier EA has placed it in MT5: manage that trade there."
    : m.state !== "ready" ? (m.detail || "MT5 isn't ready.") : !d.lot ? "Set your balance in Settings first." : "";
  const placed = (d.orders || []).map((o) => `<span class="placed num">✓ Placed #${o.ticket} · ${o.lots.toFixed(2)} lots at ${price(o.price)}</span>`).join("");
  // Only for a signal not placed from here: one placed from Gold Signals was taken.
  const skip = (d.orders || []).length ? "" : `<button class="btn" data-action="not-taken" title="Mutes this signal's updates and marks it &quot;not taken&quot; in the EA data export">I didn't take it</button>`;
  return `<div class="actions"><button class="btn ${d.direction === "buy" ? "buy-btn" : "sell-btn"}" data-action="order" ${why ? `disabled title="${esc(why)}"` : ""}>${label}</button>
    ${skip}${why && d.status === "open" ? `<span class="hint">${esc(why)}</span>` : ""}${placed}${takenError}</div>`;
}

function detailHtml(d) {
  const sl = d.current_sl;
  const slMoved = sl.breakeven || sl.value !== d.sl;
  const slValue = sl.breakeven ? null : sl.value;
  const lot = d.lot;
  const firstTp = d.tps.length ? d.tps[0] : null;
  const moreTps = d.tps.slice(1).map((tp, i) => copyButton(`tp${i + 1}`, price(tp), price(tp))).join("");
  const late = d.status === "open" && !d.not_taken && (Date.now() - new Date(d.posted_at).getTime()) / 60000 > (S.settings.late_after_minutes ?? 5);
  // The risk warning is for a trade you could still take: not for a signal that ended, or a "now" signal too old to enter
  const fresh = d.status === "open" && !d.not_taken && !(late && d.market);
  return `
    <div class="dhead"><span class="pill ${d.direction}" style="font-size:12px;padding:3px 10px">${d.direction.toUpperCase()} · XAUUSD</span>
      ${late ? `<span class="pill grey">LATE · ${ago(d.posted_at)}</span>` : ""}
      <span class="subtitle num">Group signal · ${fmtTime(d.posted_at)} · ${d.market ? 'market order ("now")' : "pending order"}${d.edited ? " · edited" : ""}</span></div>
    <div class="hero num">${entryText(d)}</div>
    ${d.source === "ai" ? `<div class="state-note">Read by <b>Gemini</b> (the rules couldn't read this one). Check it against what the group wrote. <a class="link" data-action="open-message" data-mid="${d.id}">Fix the reading ›</a></div>`
      : d.source === "manual" ? `<div class="state-note">You typed in this reading. <a class="link" data-action="open-message" data-mid="${d.id}">Change it ›</a></div>` : ""}
    ${STATE_NOTE[d.status] ? `<div class="state-note">${STATE_NOTE[d.status]}</div>` : ""}
    ${priceBar(d)}
    <div class="copygrid num">
      <div class="cbox"><span class="k">Lot size</span><span class="v">${lot ? lot.lots.toFixed(2) : "—"}</span>
        <span class="sub">${lot ? `risk ≈ ${money(lot.risk_amount)} (${pct(lot.risk_pct)})` : "set your balance in Settings"}</span>
        ${copyButton("lot", lot ? lot.lots.toFixed(2) : null)}</div>
      <div class="cbox"><span class="k">Stop loss</span><span class="v">${sl.breakeven ? "Breakeven" : price(slValue)}</span>
        <span class="sub">${sl.breakeven ? "use your entry price" : slMoved ? `moved · was ${price(d.sl)}` : ""}</span>
        ${copyButton("sl", slValue == null ? null : price(slValue))}</div>
      <div class="cbox"><span class="k">Take profit</span><span class="v">${firstTp != null ? price(firstTp) : d.tp_open ? "Open" : "—"}</span>
        <span class="sub">${firstTp == null && d.tp_open ? "follow the group's updates" : d.tp_open ? "then open" : ""}</span>
        <span class="pair">${copyButton("tp0", firstTp != null ? price(firstTp) : null)}${moreTps}</span></div>
      <div class="cbox"><span class="k">Entry range</span><span class="v small">${entryText(d)}</span>
        <span class="sub">${d.market ? "for pending orders" : "pending order prices"}</span>
        <span class="pair">${copyButton("lo", price(d.entry_low), "Low")}${d.entry_high !== d.entry_low ? copyButton("hi", price(d.entry_high), "High") : ""}</span></div>
    </div>
    ${lot && !lot.fits && fresh ? `<div class="warn">⚠ Even ${lot.lots.toFixed(2)} lots risks ${money(lot.risk_amount)} (${pct(lot.risk_pct)}), over your ${pct(S.settings.risk_pct)} limit.</div>` : ""}
    ${actions(d)}
    ${copierBlock(d)}
    ${d.not_taken ? "" : `<div class="fillcalc num">Filled at a different price?<input id="fill-price" placeholder="e.g. ${price(d.entry_high)}"><button class="chip" data-action="fill">Check risk</button><span id="fill-result">${esc(fillResult)}</span></div>`}
    <div class="twocol">
      <div><div class="sect" style="margin-bottom:8px">Updates from the group</div>
        <div class="tl num"><div><span>Signal posted</span><span>${fmtTime(d.posted_at)}</span></div>
          ${d.updates.map((u) => `<div><span>${esc(u.text)}</span><span>${fmtTime(u.at)}</span></div>`).join("")}</div></div>
      <div><div class="sect" style="margin-bottom:8px">What the group wrote</div><div class="quote">${esc(d.group_text)}</div></div>
    </div>`;
}

async function renderDetail(force = false) {
  if (selected === null) {
    const msg = S.mode === "practice" ? "Paste a message on the left to see how a signal looks here." : "Waiting for the group's next signal.";
    if (lastDetailKey !== "empty") $("detail").innerHTML = `<div class="empty" style="margin-top:80px">${msg}</div>`;
    lastDetailKey = "empty";
    return;
  }
  const d = await api.signal_detail(selected);
  if (!d) return;
  const lateBucket = Math.floor((Date.now() - new Date(d.posted_at).getTime()) / 60000);
  const key = JSON.stringify([d, S.settings, S.mt5 && S.mt5.state, lateBucket, fillResult, Object.keys(copied).map((k) => Date.now() - copied[k] < 1500)]);
  if (!force && key === lastDetailKey) return;
  const fillInput = $("fill-price");
  if (!force && fillInput && document.activeElement === fillInput) return; // don't redraw while typing a fill price
  lastDetailKey = key;
  $("detail").innerHTML = detailHtml(d);
}

/* ---------- sheets ---------- */

function openSheet(name) {
  sheet = name;
  $("overlay").classList.remove("hidden");
  $("sheet").classList.toggle("wide", ["ea-guide", "messages", "results", "ea", "eas", "ea-group", "ask", "trades"].includes(name));
  $("sheet").classList.toggle("trades", name === "trades");
  if (name === "messages") renderMessages();
  if (name === "results") renderResults();
  if (name === "ea") renderEa();
  if (name === "eas") renderEas(true);
  if (name === "ea-group") renderEaGroup(true);
  if (name === "settings") renderSettings();
  if (name === "ask") renderAsk();
  if (name === "trades") { renderTrades(); loadTrades(); }
  if (name === "groups") { gr.adding = false; gr.error = ""; gr.busy = false; renderGroupsSheet(); }
  if (name === "setup") {
    const st = S.setup;
    setupStep = !st.has_keys ? "keys" : !st.logged_in ? "phone" : "group";
    groups = [];
    renderSetup();
  }
  if (name === "order") openOrder();
  if (name === "guide") { guideNote = ""; guideNoteStep = null; renderGuide(true); }
  if (name === "ea-guide") { if (!eaInstalling) eaInstallNote = ""; renderEaGuide(true); }
}
function closeSheet() {
  if (busy || gr.busy) return;
  if (sheet === "setup" && setupStep !== "done") api.setup_cancel();
  if (sheet === "groups" && gr.adding) { gr.adding = false; api.setup_cancel(); }
  sheet = null;
  msg.from = null;
  clearTimeout(res.timer);
  clearTimeout(ea.timer);
  clearTimeout(trd.timer);
  $("overlay").classList.add("hidden");
  $("sheet").classList.remove("wide", "trades");
  $("sheet").innerHTML = "";
}
const head = (title) => `<div class="row"><h2>${title}</h2><button class="close" data-action="close">✕</button></div>`;

/* ---------- Messages: every group message, how it was read, fixing a reading, examples for Gemini ---------- */

const MSG_FILTERS = [["all", "All"], ["signal", "Signals"], ["followup", "Updates"], ["ignored", "Not a trade"],
  ["check", "Needs a look"], ["waiting", "Waiting for Gemini"], ["unreadable", "Couldn't read"], ["example", "Examples"]];
const SOURCE_NAME = { rules: "the rules", ai: "Gemini", manual: "you" };
const UPDATE_KINDS = [["tp_hit", "TP hit"], ["sl_hit", "SL hit"], ["close", "Close"], ["partial_close", "Close part"],
  ["move_sl", "Move SL"], ["cancel", "Cancel"]];
const msg = { query: "", kind: "all", items: [], more: false, open: null, draft: null, note: "", busy: "", from: null }; // from: "results" | "ea"
let msgSearchTimer = null;

function msgPill(m) {
  if (m.waiting) return '<span class="pill grey">WAITING FOR GEMINI</span>';
  if (m.kind === "signal") return `<span class="pill ${m.summary.startsWith("SELL") ? "sell" : "buy"}">SIGNAL</span>`;
  if (m.kind === "followup") return '<span class="pill grey">UPDATE</span>';
  if (m.kind === "unreadable") return `<span class="pill ${m.source === "ai" ? "sell" : "grey"}">${m.source === "ai" ? "NEEDS A LOOK" : "COULDN'T READ"}</span>`;
  return '<span class="pill grey">NOT A TRADE</span>';
}

function geminiLine() {
  const g = S.gemini || {};
  const waiting = g.waiting ? ` ${plural(g.waiting, "message")} ${g.waiting === 1 ? "is" : "are"} waiting.` : "";
  if (!g.configured) return `<div class="state-note">Gemini isn't set up, so messages the rules can't read wait.${waiting} <a data-action="open-settings">Add your free key in Settings ›</a></div>`;
  if (g.waiting) return `<div class="state-note">${esc(g.problem || "Gemini couldn't answer.")}${waiting} They're asked again every few minutes.</div>`;
  return "";
}

async function loadMessages(more = false) {
  const before = more && msg.items.length ? msg.items[msg.items.length - 1].id : null;
  const r = await api.messages(msg.query, msg.kind, before);
  msg.items = more ? msg.items.concat(r.items) : r.items;
  msg.more = r.more;
}

async function openMessages(kind = null, messageId = null) {
  if (kind) msg.kind = kind;
  msg.open = null;
  msg.note = "";
  if (sheet !== "messages") openSheet("messages");
  await loadMessages();
  if (messageId) return openMessage(messageId);
  renderMessages();
}

async function openMessage(id) {
  const d = await api.message_detail(id);
  if (!d) return renderMessages();
  msg.open = d;
  msg.draft = JSON.parse(JSON.stringify(d.reading || { kind: d.kind === "unreadable" ? "signal" : "not_trade",
    direction: "buy", order: "market", entry_low: null, entry_high: null, sl: null, tps: [], tp_open: false,
    update_kinds: [], new_sl: null, to_breakeven: false, tp_index: null, pips: null }));
  if (msg.draft.direction === "none") msg.draft.direction = "buy";
  if (msg.draft.order === "none") msg.draft.order = "market";
  renderMessages();
}

function renderMessages() {
  if (sheet !== "messages") return;
  if (msg.open) return renderMessage();
  const rows = msg.items.map((m) => `<button class="msg ${m.deleted ? "gone" : ""}" data-msg="${m.id}">
      <div class="row"><span class="tags">${msgPill(m)}${m.example ? '<span class="pill grey">EXAMPLE</span>' : ""}${m.deleted ? '<span class="pill grey">DELETED</span>' : ""}</span>
        <span class="time num">${fmtTime(m.posted_at)}</span></div>
      <div class="msg-text">${esc(m.text)}</div>
      <div class="msg-sum num">${esc(m.waiting ? "Waiting for Gemini" : m.summary)}${m.source !== "rules" && !m.waiting ? ` · read by ${SOURCE_NAME[m.source]}` : ""}</div>
    </button>`).join("");
  const empty = msg.query || msg.kind !== "all" ? "No messages match." : "No messages yet.";
  $("sheet").innerHTML = `${head("Messages")}
    <p>Every message from the group and how it was read. The rules read the group's usual format; <b>Gemini</b> reads the messages they can't. Open one to fix its reading or use it as an example for Gemini.</p>
    ${geminiLine()}
    <div class="msg-tools"><input id="msg-q" placeholder="Search the group's messages" value="${esc(msg.query)}">
      <div class="filters">${MSG_FILTERS.map(([k, label]) => `<button class="chip ${msg.kind === k ? "on" : ""}" data-msg-filter="${k}">${label}</button>`).join("")}</div></div>
    <div class="scroll">${rows || `<div class="empty">${empty}</div>`}
      ${msg.more ? '<button class="btn" data-action="msg-more">Show older messages</button>' : ""}</div>`;
}

const numVal = (id) => { const el = $(id); if (!el) return null; const v = el.value.trim().replace(/,/g, ""); return v === "" ? null : Number(v); };

function readDraft() {
  const d = msg.draft;
  if (!d || !$("msg-editor")) return;
  if (d.kind === "signal") {
    d.entry_low = numVal("rd-low");
    d.entry_high = numVal("rd-high");
    d.sl = numVal("rd-sl");
    d.tps = ($("rd-tps").value || "").split(/[,\s;/]+/).map((x) => x.trim()).filter(Boolean);
  }
  if (d.kind === "update") {
    d.new_sl = numVal("rd-new-sl");
    d.tp_index = numVal("rd-tp-index");
    d.pips = numVal("rd-pips");
  }
}

function editorHtml() {
  const d = msg.draft;
  const seg = (attr, value, options) => `<span class="seg">${options.map(([v, label]) => `<button class="${value === v ? "on" : ""}" ${attr}="${v}">${label}</button>`).join("")}</span>`;
  const field = (id, label, value, ph = "") => `<div class="field"><label for="${id}">${label}</label><input id="${id}" class="num" value="${value ?? ""}" placeholder="${ph}"></div>`;
  let fields = "";
  if (d.kind === "signal") {
    fields = `<div class="form-row">${seg("data-rd-dir", d.direction, [["buy", "Buy"], ["sell", "Sell"]])}
        ${seg("data-rd-order", d.order, [["market", "Now (market)"], ["limit", "Limit"], ["stop", "Stop"]])}</div>
      <div class="form-grid">${field("rd-low", "Entry (low)", d.entry_low, "e.g. 4180")}${field("rd-high", "Entry (high)", d.entry_high, "same as low if one price")}
        ${field("rd-sl", "Stop loss", d.sl)}${field("rd-tps", "Take profits", (d.tps || []).join(", "), "e.g. 4195, 4210")}</div>
      <div class="setlist"><div class="it"><span>TP open (follow the group's updates)</span><button class="toggle ${d.tp_open ? "on" : ""}" data-action="rd-tp-open"></button></div></div>`;
  } else if (d.kind === "update") {
    const has = (k) => (d.update_kinds || []).includes(k);
    fields = `<div class="kinds">${UPDATE_KINDS.map(([k, label]) => `<button class="chip ${has(k) ? "on" : ""}" data-rd-kind="${k}">${label}</button>`).join("")}</div>
      ${has("move_sl") ? `<div class="form-row">${seg("data-rd-be", d.to_breakeven ? "be" : "price", [["price", "New SL at a price"], ["be", "To breakeven"]])}
        ${d.to_breakeven ? "" : field("rd-new-sl", "New stop loss", d.new_sl)}</div>` : ""}
      <div class="form-grid">${has("tp_hit") ? field("rd-tp-index", "Which TP (1, 2, 3…)", d.tp_index) : ""}${field("rd-pips", "Pips (if it says)", d.pips)}</div>`;
  }
  return `<div id="msg-editor" class="editor">
      ${seg("data-rd-kind-main", d.kind, [["signal", "Signal"], ["update", "Update"], ["not_trade", "Not a trade"]])}
      ${fields}</div>`;
}

function renderMessage() {
  const m = msg.open;
  const how = m.waiting ? `Waiting for Gemini: ${esc(m.waiting_reason || "")}`
    : m.kind === "unreadable" ? `${m.source === "ai" ? "Gemini's reading doesn't add up" : "The rules couldn't read it"}: ${esc(m.reason)}.`
    : `Read by ${SOURCE_NAME[m.source]} as <b>${esc(m.summary)}</b>${m.in_list ? " (it's in the signal list)" : ""}.`;
  const back = msg.from === "results" ? '<button class="chip" data-action="msg-back-results">‹ Results</button>'
    : msg.from === "ea" ? '<button class="chip" data-action="msg-back-ea">‹ EA</button>'
    : '<button class="chip" data-action="msg-back">‹ All messages</button>';
  $("sheet").innerHTML = `<div class="row">${back}<button class="close" data-action="close">✕</button></div>
    <div class="scroll">
      <div class="row"><span class="tags">${msgPill(m)}${m.example ? '<span class="pill grey">EXAMPLE</span>' : ""}</span><span class="time num">${fmtTime(m.posted_at)}${m.edited ? " · edited" : ""}</span></div>
      <div class="quote">${esc(m.text)}</div>
      ${m.reply_text ? `<div class="hint">In reply to:</div><div class="quote reply">${esc(m.reply_text)}</div>` : ""}
      <div class="state-note">${how}</div>
      ${m.deleted ? '<p class="hint">The group deleted this message, so its reading can\'t be changed.</p>' : `
      <div class="sect">Its reading</div>
      ${editorHtml()}
      <div class="btns"><button class="btn primary" data-action="msg-save" ${msg.busy ? "disabled" : ""}>${msg.busy === "save" ? "Saving…" : "Save this reading"}</button>
        <button class="btn" data-action="msg-ask" ${msg.busy ? "disabled" : ""}>${msg.busy === "ask" ? "Asking Gemini…" : "Ask Gemini"}</button></div>
      <p class="hint">Saving doesn't send a notification. A message saved as a signal joins the signal list.</p>
      <div class="setlist"><div class="it"><span>Use as an example for Gemini<span class="sub">Gemini sees this message and its saved reading every time it reads one, so it learns the group's style.</span></span>
        <button class="toggle ${m.example ? "on" : ""}" data-action="msg-example"></button></div></div>`}
      ${msg.note ? `<div class="hint note ${msg.noteBad ? "bad" : ""}">${esc(msg.note)}</div>` : ""}
    </div>`;
}

async function messagesClick(t) {
  if (t.dataset.msg) return openMessage(Number(t.dataset.msg));
  if (t.dataset.msgFilter) { msg.kind = t.dataset.msgFilter; await loadMessages(); return renderMessages(); }
  const d = msg.draft;
  if (t.dataset.rdKindMain) { readDraft(); d.kind = t.dataset.rdKindMain; return renderMessage(); }
  if (t.dataset.rdDir) { readDraft(); d.direction = t.dataset.rdDir; return renderMessage(); }
  if (t.dataset.rdOrder) { readDraft(); d.order = t.dataset.rdOrder; return renderMessage(); }
  if (t.dataset.rdBe) { readDraft(); d.to_breakeven = t.dataset.rdBe === "be"; return renderMessage(); }
  if (t.dataset.rdKind) {
    readDraft();
    const k = t.dataset.rdKind;
    d.update_kinds = d.update_kinds.includes(k) ? d.update_kinds.filter((x) => x !== k) : [...d.update_kinds, k];
    return renderMessage();
  }
  switch (t.dataset.action) {
    case "msg-back": msg.open = null; msg.note = ""; await loadMessages(); return renderMessages();
    case "msg-back-results": msg.open = null; msg.note = ""; msg.from = null; return openResults();
    case "msg-back-ea": msg.open = null; msg.note = ""; msg.from = null; return openEa();
    case "msg-more": await loadMessages(true); return renderMessages();
    case "rd-tp-open": readDraft(); d.tp_open = !d.tp_open; return renderMessage();
    case "msg-save": case "msg-ask": {
      if (msg.busy) return;
      readDraft();
      msg.busy = t.dataset.action === "msg-save" ? "save" : "ask";
      msg.note = "";
      renderMessage();
      let r;
      try {
        r = msg.busy === "save" ? await api.save_reading(msg.open.id, d) : await api.ask_gemini(msg.open.id);
      } catch (err) {
        r = { ok: false, error: String(err) };
      }
      const asked = msg.busy === "ask";
      msg.busy = "";
      if (r.ok) {
        const id = msg.open.id;
        await openMessage(id);
        msg.note = asked ? `Gemini read it as: ${r.message.summary}.` : "Saved.";
        msg.noteBad = false;
        lastListKey = lastDetailKey = "";
        await refresh();
      } else {
        msg.note = r.error;
        msg.noteBad = true;
      }
      return renderMessage();
    }
    case "msg-example": {
      const r = await api.set_message_example(msg.open.id, !msg.open.example);
      if (r.ok) msg.open.example = r.example;
      msg.note = r.ok ? (r.example ? "Gemini will see this message as an example." : "No longer an example.") : r.error;
      msg.noteBad = !r.ok;
      return renderMessage();
    }
  }
  return false;
}

/* ---------- Results: how the group's signals did, replayed on real gold prices ---------- */

const RES_PERIODS = [["all", "All"], ["90", "Last 3 months"], ["30", "Last 30 days"]];
const res = { period: "all", entry: "market", no_tp: "fixed", data: null, shown: 50, table: false, timer: null };
const MINUS = "−";
const signedNum = (n, digits = 0) => (n == null ? "—"
  : `${n > 0 ? "+" : n < 0 ? MINUS : ""}${Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`);
const pips = (n) => `${signedNum(n)} pips`;
const plTone = (n) => (n > 0 ? "pl-up" : n < 0 ? "pl-down" : "");
const monthName = (m, withYear) => new Date(`${m}-01T00:00:00Z`).toLocaleDateString("en-US",
  { month: "short", year: withYear ? "2-digit" : undefined, timeZone: "UTC" }).replace(" ", " ’");
const dayText = (iso) => new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
const RES_ENTRY_HINT = {
  market: "In at the market price the minute it's posted, like the app's one-click order.",
  limit: "A limit order at the near end of their range. Skipped if the price doesn't come there within an hour.",
};
const RES_NOTP_HINT = {
  fixed: "Half closes at 1× the risk (entry to SL) and the SL moves to entry; the rest closes at 2× the risk. The group's \"close\" messages still count.",
  theirs: "Only the group's messages (\"TP1 hit\", \"close\"). If none comes, it's closed after 24 hours.",
};

async function openResults() {
  res.shown = 50;
  openSheet("results");
  refreshGroupCheck();
  await api.refresh_results();
  return loadResults();
}

async function loadResults() {
  clearTimeout(res.timer);
  if (sheet !== "results") return;
  const was = res.data && res.data.running;
  res.data = await api.results(res.period, res.entry, res.no_tp);
  renderResults();
  if (res.data.running && sheet === "results") res.timer = setTimeout(loadResults, 700);
  else if (was) refreshGroupCheck(); // Results may have just saved the gold prices the check needs
}

/* Results' "Can this group's strategy be copied?" (groupcheck.py): hints from the group's history, not proof */

const gc = { data: null, open: true, timer: null };
const GC_MARK = { true: ["sys", "✓", "Looks like a program"], false: ["per", "✗", "Looks like a person"], null: ["", "–", "Not checked"] };

async function refreshGroupCheck() {
  await api.refresh_group_check();
  return loadGroupCheck();
}

async function loadGroupCheck() {
  clearTimeout(gc.timer);
  if (sheet !== "results") return;
  gc.data = await api.group_check();
  renderResults();
  if (gc.data.running && sheet === "results") gc.timer = setTimeout(loadGroupCheck, 700);
}

function groupCheckBox() {
  const g = gc.data;
  if (!g || g.state === "no_group") return "";
  const ready = g.state === "ready" && g.enough;
  let body;
  if (g.state === "loading" || g.state === "none") body = `<div class="state-note">${esc(g.progress || "Checking…")}</div>`;
  else if (g.state === "error") body = `<div class="warn">${esc(g.error)}</div>`;
  else if (!g.enough) body = `<div class="state-note">${esc(g.verdict_text)}</div>`;
  else {
    const signs = g.signs.map((s) => {
      const [cls, mark, tip] = GC_MARK[s.system];
      return `<div class="it"><span><span class="gc-mark ${cls}" title="${tip}">${mark}</span>${esc(s.title)}<span class="sub">${esc(s.text)}</span></span>
        <span class="v num">${plural(s.weight, "point")}</span></div>`;
    }).join("");
    body = `${g.error ? `<div class="warn">${esc(g.error)}</div>` : ""}
      <div class="gc-verdict ${g.verdict}"><b>${esc(g.verdict_text)}</b>
        <span class="sub num">${g.score} of ${g.checked} points look like a system, from all ${g.signals} signals. Hints
          from the group's history, not proof.${g.running ? " Checking again…" : ""}</span></div>
      ${gc.open ? `<div class="setlist">${signs}</div>
        <p class="hint">✓ looks like a program posting, ✗ like a person deciding, – not checked. A system's rules might be
          found and traded by an EA on its own; a person's judgement can only be copied signal by signal, with the
          copier.</p>` : ""}`;
  }
  return `<div class="gc"><div class="row"><div class="sect">Can this group's strategy be copied?</div>
      ${ready ? `<button class="link" data-action="gc-toggle">${gc.open ? "Hide why" : "Show why"}</button>` : ""}</div>${body}</div>`;
}

function resControls() {
  const seg = (attr, value, options) => `<span class="seg">${options.map(([v, label]) => `<button class="${value === v ? "on" : ""}" ${attr}="${v}">${label}</button>`).join("")}</span>`;
  return `<div class="res-controls">
    <div class="filters">${RES_PERIODS.map(([k, label]) => `<button class="chip ${res.period === k ? "on" : ""}" data-res-period="${k}">${label}</button>`).join("")}</div>
    <div class="res-choice"><span class="label">Entry</span>${seg("data-res-entry", res.entry, [["market", "At the market when posted"], ["limit", "At their price"]])}
      <span class="hint">${RES_ENTRY_HINT[res.entry]}</span></div>
    <div class="res-choice"><span class="label">Signals with no TP</span>${seg("data-res-notp", res.no_tp, [["fixed", "Fixed targets (recommended)"], ["theirs", "Their messages only"]])}
      <span class="hint">${RES_NOTP_HINT[res.no_tp]}</span></div>
  </div>`;
}

function resTiles(d, wonNote = "") {
  const t = d.totals;
  const risk = S.settings.risk_pct;
  const skipped = t.signals - t.traded;
  return `<div class="tiles">
    <div class="tile"><div class="label">Won</div><div class="big num">${t.win_rate == null ? "—" : `${t.win_rate}%`}</div>
      <div class="sub num">${t.won} of ${plural(t.traded, "trade")}${wonNote}${skipped ? ` · ${skipped} not traded or not finished` : ""}</div></div>
    <div class="tile"><div class="label">Result</div><div class="big num">${signedNum(t.pips)} <small>pips</small></div>
      <div class="sub num">${signedNum(t.avg_pips, 1)} a trade on average</div></div>
    <div class="tile"><div class="label">At your ${pct(risk)} risk</div><div class="big num">${signedNum(t.r * risk, 1)}%</div>
      <div class="sub">of your balance, not compounded</div></div>
    <div class="tile"><div class="label">Worst run</div><div class="big num">${t.streak} <small>${t.streak === 1 ? "loss" : "losses"} in a row</small></div>
      <div class="sub num">deepest drop ${t.drawdown.toLocaleString("en-US")} pips</div></div>
  </div>`;
}

function resSplit(d) {
  const line = (x) => (x.signals ? `${x.win_rate == null ? "—" : `${x.win_rate}%`} won · ${pips(x.pips)}` : "none");
  const other = res.no_tp === "fixed" ? "their messages only" : "fixed targets";
  return `<div class="setlist">
    <div class="it"><span>With TP1 and TP2<span class="sub">${plural(d.with_tps.signals, "signal")}</span></span><span class="v num">${line(d.with_tps)}</span></div>
    <div class="it"><span>TP open (no TP given)<span class="sub">${plural(d.tp_open.signals, "signal")}${d.tp_open.signals
      ? `. With ${other} instead: ${line(d.tp_open_other)}` : ""}</span></span><span class="v num">${line(d.tp_open)}</span></div>
  </div>`;
}

function niceStep(span) {
  for (const step of [50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000]) if (span / step <= 4) return step;
  return 50000;
}

function monthsChart(months) {
  const W = 680, H = 200, L = 54, R = 6, T = 20, B = 26;
  const hi = Math.max(0, ...months.map((m) => m.pips));
  const lo = Math.min(0, ...months.map((m) => m.pips));
  const step = niceStep(Math.max(1, hi - lo));
  const top = Math.max(step, Math.ceil(hi / step) * step);
  const bottom = lo < 0 ? Math.floor(lo / step) * step : 0;
  const y = (v) => T + ((top - v) / (top - bottom)) * (H - T - B);
  const slot = (W - L - R) / months.length;
  const bw = Math.max(4, Math.min(24, slot - 8));
  const y0 = y(0);
  const best = months.reduce((a, m) => (m.pips > a.pips ? m : a), months[0]);
  const worst = months.reduce((a, m) => (m.pips < a.pips ? m : a), months[0]);
  const every = months.length > 16 ? 2 : 1;
  let grid = "";
  for (let v = bottom; v <= top + 0.001; v += step) {
    grid += `<line class="${v === 0 ? "zero" : "grid"}" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>
      <text class="axis" x="${L - 8}" y="${y(v) + 3.5}" text-anchor="end">${signedNum(v)}</text>`;
  }
  const bars = months.map((m, i) => {
    const cx = L + slot * (i + 0.5);
    const x0 = cx - bw / 2, x1 = cx + bw / 2;
    const y1 = y(m.pips);
    const h = Math.abs(y0 - y1);
    const r = Math.min(4, h, bw / 2);
    const up = m.pips >= 0;
    // rounded at the data end, square at the zero line
    const path = h < 0.5 ? "" : up
      ? `M${x0},${y0}V${y1 + r}Q${x0},${y1} ${x0 + r},${y1}H${x1 - r}Q${x1},${y1} ${x1},${y1 + r}V${y0}Z`
      : `M${x0},${y0}V${y1 - r}Q${x0},${y1} ${x0 + r},${y1}H${x1 - r}Q${x1},${y1} ${x1},${y1 - r}V${y0}Z`;
    const label = months.length <= 2 || m === best || m === worst
      ? `<text class="val" x="${cx}" y="${up ? y1 - 6 : y1 + 13}" text-anchor="middle">${signedNum(m.pips)}</text>` : "";
    const tick = i % every === 0
      ? `<text class="axis" x="${cx}" y="${H - 8}" text-anchor="middle">${monthName(m.month, i === 0 || m.month.endsWith("-01"))}</text>` : "";
    return `<path class="bar ${up ? "up" : "down"}" data-mi="${i}" d="${path}"/>${label}${tick}
      <rect class="hit" data-mi="${i}" x="${L + slot * i}" y="${T}" width="${slot}" height="${H - T - B}"/>`;
  }).join("");
  return `<div class="chart" data-chart="months"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Pips each month">${grid}${bars}</svg><div class="tip hidden"></div></div>`;
}

function monthsTable(months) {
  return `<table class="res-table num"><thead><tr><th>Month</th><th>Trades</th><th>Won</th><th>Pips</th></tr></thead><tbody>
    ${months.map((m) => `<tr><td>${monthName(m.month, true)}</td><td>${m.traded}</td><td>${m.win_rate == null ? "—" : `${m.win_rate}%`}</td>
      <td class="${plTone(m.pips)}">${signedNum(m.pips)}</td></tr>`).join("")}</tbody></table>`;
}

function resSignals(d) {
  const rows = d.signals.slice(0, res.shown).map((s) => `<button class="res-row" data-action="open-message" data-mid="${s.id}">
      <span class="when num">${dayText(s.at)}</span><span><span class="pill ${s.direction}">${s.direction.toUpperCase()}</span></span>
      <span class="what num" title="${entryText(s)} · SL ${price(s.sl)} · ${s.tps.length ? `TP ${s.tps.map(price).join(", ")}` : "TP open"}">${entryText(s)} · SL ${price(s.sl)} · ${s.tps.length ? `TP ${s.tps.map(price).join(", ")}` : "TP open"}</span>
      <span class="out">${esc(s.outcome)}</span><span class="pips num ${plTone(s.pips)}">${s.pips == null ? "—" : signedNum(s.pips)}</span></button>`).join("");
  const more = d.signals.length > res.shown
    ? `<button class="btn" data-action="res-more">Show ${Math.min(100, d.signals.length - res.shown)} more</button>` : "";
  return `<div class="setlist res-list">${rows}</div>${more}`;
}

function renderResults() {
  if (sheet !== "results") return;
  const d = res.data || { state: "loading", progress: "Starting…" };
  const box = $("sheet").querySelector(".scroll");
  const scrollTop = box ? box.scrollTop : 0;
  let body;
  if (d.state === "no_group") {
    body = `<div class="empty">Connect your signal group first: Results replays its signals.<br><a data-action="open-settings">Open Settings ›</a></div>`;
  } else if (d.state === "loading" || d.state === "none") {
    body = `${groupCheckBox()}<div class="empty"><span class="dot green pulse" style="display:inline-block"></span> ${esc(d.progress || "Starting…")}<br>
      The first time, it downloads the gold prices since the group's first signal, which takes a few minutes. After that it's quick.</div>`;
  } else if (d.state === "error") {
    body = `${groupCheckBox()}<div class="warn">${esc(d.error)}</div><div class="btns"><button class="btn" data-action="res-refresh">Try again</button></div>`;
  } else if (d.state === "empty") {
    body = `${groupCheckBox()}${resControls()}<div class="empty">No signals in this period.</div>`;
  } else {
    const c = d.claims;
    body = `${groupCheckBox()}${resControls()}
      ${d.running ? `<div class="state-note">Updating: ${esc(d.progress || "")}</div>` : ""}
      ${d.warning ? `<div class="warn">${esc(d.warning)}</div>` : ""}
      ${d.error ? `<div class="warn">${esc(d.error)}</div>` : ""}
      ${resTiles(d)}
      ${resSplit(d)}
      ${d.months.length ? `<div class="row"><div class="sect">Pips each month</div>
        <button class="link" data-action="res-table">${res.table ? "Show the chart" : "Show as a table"}</button></div>
        ${res.table ? monthsTable(d.months) : monthsChart(d.months)}` : ""}
      <div class="sect">How they ended</div>
      <div class="setlist">${d.outcomes.map(([what, n]) => `<div class="it"><span>${esc(what)}</span><span class="v num">${n}</span></div>`).join("")}</div>
      ${c ? `<p class="hint">Their "+X pips running" messages (${c.count}): typically +${c.typical_claim} pips, while the price had
        moved about ${signedNum(c.typical_real)} from the first price in their range. ${c.too_big} (${c.too_big_pct}%) claimed more than
        the price ever moved, even from the best end of their range.</p>` : ""}
      <div class="sect">Every signal, newest first</div>
      ${resSignals(d)}
      <p class="hint">Replayed on real one-minute gold prices (Dukascopy, up to ${esc(d.prices_to)}) with a $0.30 spread, each
        signal on its own. Your broker's prices, fills and slippage differ, and past results don't promise future ones.
        1 pip = $0.10. <a data-action="res-refresh">Refresh</a></p>`;
  }
  $("sheet").innerHTML = `${head("Results")}
    <p>How the group's signals did, replayed on real gold prices: each one followed with its SL, TP1 and TP2 (half at
      TP1, then the SL moves to entry) and the group's "TP hit" and "close" messages. Click a signal to see its message.</p>
    <div class="scroll res">${body}</div>`;
  const again = $("sheet").querySelector(".scroll");
  if (again) again.scrollTop = scrollTop;
}

async function resultsClick(t) {
  if (t.dataset.resPeriod) { res.period = t.dataset.resPeriod; res.shown = 50; return loadResults(); }
  if (t.dataset.resEntry) { res.entry = t.dataset.resEntry; res.shown = 50; return loadResults(); }
  if (t.dataset.resNotp) { res.no_tp = t.dataset.resNotp; res.shown = 50; return loadResults(); }
  switch (t.dataset.action) {
    case "res-refresh": await api.refresh_results(); return loadResults();
    case "gc-toggle": gc.open = !gc.open; return renderResults();
    case "res-more": res.shown += 100; return renderResults();
    case "res-table": res.table = !res.table; return renderResults();
  }
  return false;
}

// The month chart's hover: the bar under the pointer stays bright, with its numbers above it.
document.addEventListener("mouseover", (e) => {
  const chart = e.target.closest && e.target.closest(".chart[data-chart=months]");
  const shown = sheet === "ea" ? ea.data : res.data;
  if (!chart || !shown || !shown.months) return;
  const hit = e.target.closest(".hit");
  const tip = chart.querySelector(".tip");
  chart.querySelectorAll(".bar.hot").forEach((b) => b.classList.remove("hot"));
  if (!hit) { chart.classList.remove("hovering"); tip.classList.add("hidden"); return; }
  const i = Number(hit.dataset.mi);
  const m = shown.months[i];
  chart.classList.add("hovering");
  const bar = chart.querySelector(`.bar[data-mi="${i}"]`);
  if (bar) bar.classList.add("hot");
  tip.innerHTML = `<b>${monthName(m.month, true)}</b> · ${pips(m.pips)}<br><span class="sub">${plural(m.traded, "trade")} · ${m.win_rate == null ? "—" : `${m.win_rate}%`} won</span>`;
  const box = chart.getBoundingClientRect();
  const r = hit.getBoundingClientRect();
  tip.style.left = `${Math.min(box.width - 70, Math.max(70, r.left - box.left + r.width / 2))}px`;
  tip.style.top = `${Math.max(34, (bar ? bar.getBoundingClientRect().top : r.top) - box.top - 6)}px`;
  tip.classList.remove("hidden");
});
document.addEventListener("mouseout", (e) => {
  const chart = e.target.closest && e.target.closest(".chart[data-chart=months]");
  if (!chart || (e.relatedTarget && chart.contains(e.relatedTarget))) return;
  chart.classList.remove("hovering");
  chart.querySelectorAll(".bar.hot").forEach((b) => b.classList.remove("hot"));
  chart.querySelector(".tip").classList.add("hidden");
});

/* ---------- EA: every signal the GoldZoneSignals EA would have given, replayed on real gold prices ---------- */

const ea = { period: "all", data: null, shown: 50, table: false, timer: null };
const EA_PERIOD_TEXT = { all: "over the whole replay", 90: "in the last 3 months", 30: "in the last 30 days" };
const EA_PATTERN = { "bullish engulfing": "engulfing candle", "bearish engulfing": "engulfing candle", "rejection wick": "rejection wick" };
const utcHm = (h, m) => new Date(Date.UTC(2026, 0, 5, h, m)).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const dayTime = (iso) => new Date(iso).toLocaleString([], { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

async function openEa() {
  ea.shown = 50;
  openSheet("ea");
  await api.refresh_ea_results();
  return loadEa();
}

async function loadEa() {
  clearTimeout(ea.timer);
  if (sheet !== "ea") return;
  ea.data = await api.ea_results(ea.period);
  renderEa();
  if (ea.data.running && sheet === "ea") ea.timer = setTimeout(loadEa, 700);
}

function eaVerdict(d) {
  const t = d.totals;
  if (!t.traded) return "";
  const when = EA_PERIOD_TEXT[d.period] || "";
  const need = d.needed == null ? "" : ` With its exits, it needs to win about ${d.needed}% just to break even.`;
  return t.pips < 0
    ? `<div class="warn"><b>It lost money ${when}.</b> It won ${t.win_rate}% of its trades and lost ${Math.abs(t.pips).toLocaleString("en-US")} pips.${need}</div>`
    : `<div class="verdict-up"><b>It made money ${when}.</b> It won ${t.win_rate}% of its trades and made ${pips(t.pips)}.${need}</div>`;
}

function eaGroup(d) {
  const g = d.group;
  if (!g) return `<p class="hint">Connect your signal group (Settings › Set up Telegram) to see the EA next to the group's signals.</p>`;
  if (!g.signals) return "";
  const line = (x) => `${x.win_rate == null ? "—" : `${x.win_rate}%`} won · ${pips(x.pips)}`;
  return `<div class="sect">Next to the group</div>
    <div class="setlist">
      <div class="it"><span>The EA's signals<span class="sub">${plural(d.totals.signals, "signal")}, with its exits</span></span><span class="v num">${line(d.totals)}</span></div>
      <div class="it"><span>The group's signals, with the same exits<span class="sub">${plural(g.signals, "signal")}: in at the market when posted, with the group's SL</span></span><span class="v num">${line(g.same_exits)}</span></div>
      <div class="it"><span>The same trade as the group<span class="sub">The group gave a signal the same way within an hour. That's
        ${g.caught_pct == null ? "—" : `${g.caught_pct}%`} of the group's signals. ${plural(g.opposite, "other EA signal")} went against a group signal.</span></span><span class="v num">${g.same} of ${d.totals.signals}${g.same_pct == null ? "" : ` (${g.same_pct}%)`}</span></div>
    </div>`;
}

function eaSplits(d) {
  return `<div class="splits">${d.splits.map((s) => `<table class="res-table num"><thead><tr><th>${esc(s.title)}</th><th>Signals</th><th>Won</th><th>Pips</th></tr></thead><tbody>
    ${s.rows.map((r) => `<tr><td>${esc(r.name)}</td><td>${r.signals}</td><td>${r.win_rate == null ? "—" : `${r.win_rate}%`}</td>
      <td class="${plTone(r.pips)}">${signedNum(r.pips)}</td></tr>`).join("")}</tbody></table>`).join("")}</div>`;
}

function eaSignals(d) {
  const rows = d.signals.slice(0, ea.shown).map((s) => {
    const why = `${s.zone_tf} ${esc(s.zone.toLowerCase())} zone · ${EA_PATTERN[s.pattern] || esc(s.pattern)}`;
    const full = `${price(s.entry)} · SL ${price(s.sl)} · ${why} · zone ${price(s.zone_lo)}–${price(s.zone_hi)} · H1 structure ${esc(s.structure)}` +
      (s.best_pips == null ? "" : ` · at best ${signedNum(s.best_pips)} pips, at worst ${signedNum(s.worst_pips)}`);
    const group = s.group_id != null ? '<span class="sub same">The group called it too ›</span>'
      : s.opposite ? '<span class="sub">The group called the other way</span>' : "";
    const inner = `<span class="when num">${dayTime(s.at)}</span><span><span class="pill ${s.direction}">${s.direction.toUpperCase()}</span></span>
      <span class="what num" title="${full}">${price(s.entry)} · SL ${price(s.sl)}<span class="sub">${why}</span></span>
      <span class="out">${esc(s.outcome)}${group}</span><span class="pips num ${plTone(s.pips)}">${s.pips == null ? "—" : signedNum(s.pips)}</span>`;
    return s.group_id != null
      ? `<button class="res-row ea-row" data-action="open-message" data-mid="${s.group_id}">${inner}</button>`
      : `<div class="res-row ea-row">${inner}</div>`;
  }).join("");
  const more = d.signals.length > ea.shown
    ? `<button class="btn" data-action="ea-more">Show ${Math.min(100, d.signals.length - ea.shown)} more</button>` : "";
  return `<div class="setlist res-list">${rows}</div>${more}`;
}

function eaMt5Line() {
  const z = S.zone_ea;
  if (!z) return "";
  const installed = !eaInMt5() ? "not added yet" : z.install_state === "old" ? "added, but not this app's version" : "added";
  return `<div class="state-note">In MT5: ${installed} · ${eaStatusText()}</div>
    <div class="btns"><a data-action="open-eas">‹ EA</a><button class="btn" data-action="ea-guide">Open the guide</button></div>`;
}

function renderEa() {
  if (sheet !== "ea") return;
  const d = ea.data || { state: "loading", progress: "Starting…" };
  const box = $("sheet").querySelector(".scroll");
  const scrollTop = box ? box.scrollTop : 0;
  const controls = `<div class="res-controls"><div class="filters">${RES_PERIODS.map(([k, label]) =>
    `<button class="chip ${ea.period === k ? "on" : ""}" data-ea-period="${k}">${label}</button>`).join("")}</div></div>`;
  let body;
  if (d.state === "loading" || d.state === "none") {
    body = `<div class="empty"><span class="dot green pulse" style="display:inline-block"></span> ${esc(d.progress || "Starting…")}<br>
      The first time, it downloads the gold prices it needs, which takes a few minutes. After that it's quick.</div>`;
  } else if (d.state === "error") {
    body = `<div class="warn">${esc(d.error)}</div><div class="btns"><button class="btn" data-action="ea-refresh">Try again</button></div>`;
  } else if (d.state === "empty") {
    body = `${controls}${d.warning ? `<div class="warn">${esc(d.warning)}</div>` : ""}<div class="empty">The EA gave no signals in this period.</div>`;
  } else {
    body = `${controls}
      ${d.running ? `<div class="state-note">Updating: ${esc(d.progress || "")}</div>` : ""}
      ${d.warning ? `<div class="warn">${esc(d.warning)}</div>` : ""}
      ${d.error ? `<div class="warn">${esc(d.error)}</div>` : ""}
      ${eaVerdict(d)}
      ${resTiles(d, d.needed == null ? "" : ` · needs ${d.needed}% to break even`)}
      ${eaGroup(d)}
      ${d.months.length ? `<div class="row"><div class="sect">Pips each month</div>
        <button class="link" data-action="ea-table">${ea.table ? "Show the chart" : "Show as a table"}</button></div>
        ${ea.table ? monthsTable(d.months) : monthsChart(d.months)}` : ""}
      <div class="sect">Where it did better and worse</div>
      ${eaSplits(d)}
      <p class="hint">Some of these do better than the whole, but they were found by looking at these same results, so they
        may be luck. They'd need testing on months they weren't picked from.</p>
      <div class="sect">How they ended</div>
      <div class="setlist">${d.outcomes.map(([what, n]) => `<div class="it"><span>${esc(what)}</span><span class="v num">${n}</span></div>`).join("")}</div>
      <div class="sect">Every signal, newest first</div>
      ${eaSignals(d)}
      <p class="hint">Replayed by a Python copy of the EA's rules on Dukascopy's one-minute gold prices (up to ${esc(d.prices_to)}),
        with a $0.30 spread. MT5's Strategy Tester and your broker's prices differ a little, and past results don't promise
        future ones. 1 pip = $0.10. <a data-action="ea-refresh">Refresh</a></p>`;
  }
  $("sheet").innerHTML = `${head("GoldZoneSignals EA")}
    <p>Every signal the EA would have given${d.since ? ` since ${dayText(d.since)}` : ""}, replayed on real gold prices with its own
      rules: an M15 engulfing or rejection-wick candle at a supply or demand zone, 12:00–15:30 UTC (${utcHm(12, 0)}–${utcHm(15, 30)}
      your time). Each trade is followed with
      its exits: half closed at +$12 with the SL moved to entry, the rest at +$25, or all of it at 17:00 UTC (${utcHm(17, 0)}).
      <a data-action="ea-guide">How the EA works ›</a></p>
    ${eaMt5Line()}
    <div class="scroll res">${body}</div>`;
  const again = $("sheet").querySelector(".scroll");
  if (again) again.scrollTop = scrollTop;
}

async function eaClick(t) {
  if (t.dataset.eaPeriod) { ea.period = t.dataset.eaPeriod; ea.shown = 50; return loadEa(); }
  switch (t.dataset.action) {
    case "ea-refresh": await api.refresh_ea_results(); return loadEa();
    case "ea-more": ea.shown += 100; return renderEa();
    case "ea-table": ea.table = !ea.table; return renderEa();
  }
  return false;
}

/* ---------- Ask: questions about the group's signals, their results and gold's price ---------- */

const ASK_IDEAS = ["How many gold signals does the group send per day?", "What is the group's win rate?",
  "How did the last 10 signals do?", "Which days and hours do they post most?", "What is gold doing right now?"];
const asked = { turns: [], busy: false, error: "" };

function renderAsk() {
  const typed = $("ask-q") ? $("ask-q").value : "";
  const turns = asked.turns.map((t) => `<div class="ask-turn ${t.role}"><span class="label">${t.role === "user" ? "You" : "Gold Signals"}</span><div class="ask-text">${esc(t.text)}</div></div>`).join("");
  const ideas = asked.turns.length ? "" : `<p>Ask about the group you read: how often it posts, how its signals did on real prices, what gold's price is doing. The answers come from this app's own figures, worded by Gemini.</p>
    <div class="ask-ideas">${ASK_IDEAS.map((q) => `<button class="chip" data-action="ask-idea">${esc(q)}</button>`).join("")}</div>`;
  $("sheet").innerHTML = `${head("Ask")}
    <div class="scroll ask-list" id="ask-list">${ideas}${turns}${asked.busy ? '<div class="ask-turn assistant"><span class="label">Gold Signals</span><div class="ask-text muted">Working it out…</div></div>' : ""}
      ${asked.error ? `<div class="warn">${esc(asked.error)}</div>` : ""}</div>
    <div class="ask-box"><input id="ask-q" placeholder="Ask a question, then press Enter" value="${esc(typed)}" ${asked.busy ? "disabled" : ""}>
      <button class="btn" data-action="ask-send" ${asked.busy ? "disabled" : ""}>Ask</button></div>
    <p class="hint">${asked.turns.length ? '<a data-action="ask-clear">Start over</a> · ' : ""}It can't see the future: it won't tell you to buy or sell. The live price needs MetaTrader 5 open. Each question sends the group's figures to Gemini.</p>`;
  const list = $("ask-list");
  list.scrollTop = list.scrollHeight;
  if (!asked.busy) $("ask-q").focus();
}

async function askSend(text) {
  const q = (text ?? $("ask-q").value).trim();
  if (!q || asked.busy) return;
  const history = asked.turns.slice();
  asked.turns.push({ role: "user", text: q });
  asked.busy = true;
  asked.error = "";
  if ($("ask-q")) $("ask-q").value = "";
  renderAsk();
  let r;
  try {
    r = await api.ask(q, history);
  } catch (err) {
    r = { ok: false, error: String(err) };
  }
  asked.busy = false;
  if (r.ok) asked.turns.push({ role: "assistant", text: r.answer });
  else { asked.turns.pop(); asked.error = r.error || "No answer."; }
  if (sheet === "ask") { renderAsk(); if (!r.ok) $("ask-q").value = q; }
}

/* ---------- The EA page: every EA, which one is in use, adding and removing them ---------- */

const eas = { armed: null, busy: false, note: "", bad: false, group: null, lastKey: "", confirm: null, autoBusy: false, placeConfirm: null, placeBusy: false };
const EAS_NOTES = "Only the EA in use trades, and only while its Auto trade is ON too: the switch above, or the button on its chart in MT5 (they are the same switch). " +
  "Switching an EA off deletes its waiting limits; its open trades are still managed to the end.";
const EA_ENTRY_WORDS = { limit: "a limit at their first price for an hour", market: "at the market when posted" };
const EA_EXIT_WORDS = { half: "half at 1x the risk with the SL moved to entry, the rest at 2x", all1: "all at 1x the risk",
  group: "the group's own TPs: half at their TP1 with the SL moved to entry, the rest at their last TP" };
const EA_CHECK_WORDS = { system: "a system", person: "a person", mixed: "mixed" };
const easData = () => (S && S.eas) || { rows: [], in_use: { kind: "none" }, read: null, add: { zone: false, group: null }, work: {}, mode: "live" };
const easKey = (r) => String(r.key);
const easRowFor = (key) => easData().rows.find((r) => easKey(r) === String(key));

function openEas() {
  eas.armed = null;
  eas.confirm = null;
  eas.note = "";
  eas.bad = false;
  return openSheet("eas");
}

// The way a group's EA trades today (its setup), with the numbers it got on the group's old signals
const easWayInUse = (r) => (r.ways || []).find((w) => r.setup && w.entry === r.setup.entry && w.exits === r.setup.exits) || null;
const easCheckText = (c) => (c && c.verdict ? `check: ${EA_CHECK_WORDS[c.verdict] || esc(c.verdict)} (${c.score} of ${c.checked})` : "");

function easSecondLine(r) {
  if (r.kind === "zone") return `${eaStatusText()} · Installed in MT5: ${eaInstalledText()}`;
  // The setup run's warning (how many days of gold prices it couldn't download), as the details page says it
  const warn = r.warning ? ` · <span class="bad">⚠ ${esc(r.warning)}</span>` : "";
  const w = easWayInUse(r);
  if (!w) return `Today's setup, not compared yet: open it and click Update the setup to compare the ways.${warn}`;
  const check = easCheckText(r.check);
  return `From ${w.signals} old signals: ${signedNum(w.pips)} pips · ${plural(w.traded, "trade")} · ${w.win_rate == null ? "—" : `${w.win_rate}%`} won` +
    `${check ? ` · ${check}` : ""}${warn}`;
}

function easCopierLines() {
  return `<span class="sub">Copier: ${copierStatusText()}</span>
    <span class="sub">Copier installed in MT5: ${copierInstalledText()}</span>
    <span class="sub">Signals sent to it: ${copierFeedText()}</span>`;
}

// The EA a row runs in MT5, when the row shows its install: GoldZoneSignals, or the copier on the row of the group's EA
// in use or paused (the rows that show the copier's lines)
const easInMt5 = (r) => (r.kind === "zone" ? S.zone_ea : r.kind === "group" && r.state !== "off" ? S.copier : null);

function easRowHtml(r, i) {
  const key = easKey(r);
  const data = `data-kind="${r.kind}" ${r.kind === "group" ? `data-group="${esc(r.group)}"` : ""}`;
  const off = eas.busy ? "disabled" : "";
  const desc = r.kind === "zone" ? "Zone strategy, not from a group" : `Copies its signals: ${esc(r.label || "its setup isn't worked out yet")}`;
  const use = r.state === "paused" ? `<button class="btn" data-action="ea-switch-back" ${data} ${off}>Switch back</button>`
    : r.state === "in_use" ? '<button class="btn" disabled>In use</button>'
    : `<button class="btn" data-action="ea-use" ${data} ${off}>Use</button>`;
  const mt5 = easInMt5(r);
  const update = mt5 && mt5.install_state === "old" // MT5 has an older copy: it can't run what the app sends
    ? `<button class="btn primary" data-action="ea-update-mt5" data-kind="${r.kind}" ${off}>Update in MT5</button>` : "";
  const armed = eas.armed === key;
  const tag = r.state === "in_use" ? ' <span class="pill grey">IN USE</span>' : r.state === "paused" ? ' <span class="pill grey">PAUSED</span>' : "";
  return `<div class="it ea-it"><span><b>${i + 1}. ${esc(r.name)}</b>${tag}
      <span class="sub">${desc}</span><span class="sub">${easSecondLine(r)}</span>
      ${r.kind === "group" && r.state !== "off" ? easCopierLines() : ""}
      ${r.state === "paused" ? `<span class="sub bad">${esc(r.why)}</span>` : ""}</span>
    <span class="btns">${update}${use}<button class="btn" data-action="ea-details" ${data}>Details</button>
      <button class="btn ${armed ? "danger" : ""}" data-action="ea-remove" ${data} ${off}>${armed ? "Yes, remove it" : "Remove"}</button></span></div>`;
}

// The Auto trade switch: it asks the EA in use to turn its own Auto trade on or off (the same switch as the button on
// the EA's chart panel in MT5). A live account is confirmed here first, as MT5's button does.
function easAutoHtml() {
  const a = S.auto_trade;
  if (!a) return "";
  const busy = !!a.pending || eas.autoBusy || eas.busy;
  const sub = !a.available ? esc(a.why)
    : a.pending ? `Turning it ${a.pending} in MT5…`
    : `${esc(a.name)} on ${esc(a.account)} (${a.demo ? "DEMO" : "REAL"}): ${a.on ? "it trades its signals in MT5" : "it places no trades"}`;
  const err = a.error && !a.pending ? `<span class="sub bad">${esc(a.error)}</span>` : "";
  const c = eas.confirm;
  const confirm = c ? `<div class="warn">Turn on Auto trade for the LIVE account ${esc(c.account)} (${esc(c.server)})? ${esc(c.name)} will place real trades with real money.
      <span class="btns"><button class="btn danger" data-action="auto-trade-yes">Yes, turn it on</button><button class="btn" data-action="auto-trade-no">Cancel</button></span></div>` : "";
  return `<div class="setlist"><div class="it"><span><b>Auto trade</b><span class="sub">${sub}</span>${err}</span>
      <button class="toggle ${a.on ? "on" : ""}" data-action="auto-trade" ${a.available && !busy ? "" : "disabled"}></button></div></div>${confirm}`;
}

// The app's own Auto trade: with no EA on a chart, Gold Signals copies each new signal into MT5 itself, one order per
// TP of the group with their SL and entry, without asking. A live account is confirmed first.
function easPlaceHtml() {
  const p = S.auto_place;
  if (!p) return "";
  const sub = !p.on ? "Off: Gold Signals places a signal only when you click Place in MT5."
    : p.paused ? `<span class="bad">${esc(p.paused)}</span>`
    : `On for ${esc(p.account)}: each new signal is copied into MT5 as it arrives, one order for each of the group's TPs, with their SL, at their entry.`;
  const rules = `<span class="sub">Only while this app and MT5 are open. It follows the group's "move SL" and "close" on the orders it placed, and moves the SL to entry when TP1 hits. Every signal is placed, at the smallest lot even when that risks more than your limit: check the SL of a group's signals first.</span>`;
  const last = p.last ? `<span class="sub ${p.last.ok ? "" : "bad"}">${esc(p.last.text)}</span>` : "";
  const box = $("auto-max-loss");
  const typed = box && document.activeElement === box ? box.value : (p.max_loss ?? "");
  const maxLoss = `<div class="it"><span>Max loss per signal, $<span class="sub">${p.max_loss ? `A signal's orders together lose at most $${esc(p.max_loss)} at the SL: a smaller lot, then fewer TP orders, or the signal is skipped.` : "Empty: no limit, every TP gets an order at the smallest lot or more."}</span></span>
      <span class="inline-input"><input id="auto-max-loss" value="${esc(typed)}" placeholder="no limit"><button class="chip" data-action="save-auto-max-loss">Save</button></span></div>`;
  const c = eas.placeConfirm;
  const confirm = c ? `<div class="warn">Let Gold Signals place trades by itself on the LIVE account ${esc(c.account)} (${esc(c.server)})? It will place real trades with real money, without asking.
      <span class="btns"><button class="btn danger" data-action="auto-place-yes">Yes, turn it on</button><button class="btn" data-action="auto-place-no">Cancel</button></span></div>` : "";
  return `<div class="setlist"><div class="it"><span><b>Auto trade the signals (no EA)</b><span class="sub">${sub}</span>${rules}${last}</span>
      <button class="toggle ${p.on ? "on" : ""}" data-action="auto-place" ${eas.placeBusy ? "disabled" : ""}></button></div>${maxLoss}</div>${confirm}`;
}

async function easPlace(on, account) {
  if (eas.placeBusy) return;
  eas.placeBusy = true;
  eas.placeConfirm = null;
  eas.note = "";
  renderEas(true);
  let r;
  try {
    r = await api.set_auto_place(on, account || null);
  } catch (err) {
    r = { ok: false, error: String(err) };
  } finally {
    eas.placeBusy = false;
  }
  if (r.confirm) eas.placeConfirm = { ...r.confirm, full: `${r.confirm.account}@${r.confirm.server}` };
  await refresh();
  if (!r.ok && !r.confirm) return easShow(r.error || "Auto trade couldn't be switched.", true);
  renderEas(true);
}

async function easAuto(on, account) {
  if (eas.autoBusy) return;
  eas.autoBusy = true;
  eas.confirm = null;
  eas.note = "";
  renderEas(true);
  let r;
  try {
    r = await api.set_auto_trade(on, account || null);
  } catch (err) {
    r = { ok: false, error: String(err) };
  } finally {
    eas.autoBusy = false;
  }
  if (r.confirm) eas.confirm = r.confirm;
  await refresh();
  if (!r.ok && !r.confirm) return easShow(r.error || "Auto trade couldn't be switched.", true);
  renderEas(true);
}

function easWorkHtml(d) {
  const w = d.work || {};
  if (!w.running && !w.error) return "";
  const row = easRowFor(w.group);
  const name = row ? row.name : d.add && d.add.group && String(d.add.group.group) === String(w.group) ? d.add.group.name : "the group";
  return w.running ? `<div class="state-note">Working out ${esc(name)}'s setup: ${esc(w.progress || "starting…")}</div>`
    : `<div class="warn">${esc(w.error)}</div>`;
}

function easControls(d) {
  const off = eas.busy ? "disabled" : "";
  const g = d.add && d.add.group;
  const buttons = [];
  if (d.in_use && d.in_use.kind !== "none") buttons.push(`<button class="btn" data-action="ea-use" data-kind="none" ${off}>Use none</button>`);
  if (g) {
    buttons.push(g.ok
      ? `<button class="btn" data-action="ea-add" data-kind="group" ${off}>+ Add an EA for ${esc(g.name)}</button>`
      : `<button class="btn" data-action="ea-add" data-kind="group" disabled>+ Add an EA for ${esc(g.name)}</button>
         <span class="hint">needs ${g.needed} signals, has ${g.signals}</span>`);
  }
  if (d.add && d.add.zone) buttons.push(`<button class="btn" data-action="ea-add" data-kind="zone" ${off}>Add GoldZoneSignals</button>`);
  return buttons.length ? `<div class="btns">${buttons.join("")}</div>` : "";
}

function easNoteHtml() {
  const busy = eas.busy ? '<div class="state-note">Working: if the EA has to be added to MT5 first, this takes a moment.</div>' : "";
  return `${busy}${eas.note ? `<div class="hint note ${eas.bad ? "bad" : ""}">${esc(eas.note)}</div>` : ""}`;
}

function renderEas(force = false) {
  if (sheet !== "eas") return;
  const d = easData();
  const key = JSON.stringify([d, S.zone_ea, S.copier, S.auto_trade, S.auto_place, eas.confirm, eas.placeConfirm, eas.autoBusy, eas.placeBusy, eas.armed, eas.busy, eas.note, eas.bad]);
  if (!force && key === eas.lastKey) return;
  eas.lastKey = key;
  const box = $("sheet").querySelector(".scroll");
  const scrollTop = box ? box.scrollTop : 0;
  const list = d.rows.length
    ? `<div class="setlist">${d.rows.map(easRowHtml).join("")}</div>`
    : '<div class="empty">No EA yet. Add one below.</div>';
  $("sheet").innerHTML = `${head("EAs")}
    <p>Each EA can trade in MT5. Pick the one to use: it's the only one that trades.</p>
    <div class="scroll res">${easAutoHtml()}${easPlaceHtml()}${list}${easControls(d)}${easWorkHtml(d)}${easNoteHtml()}
      <p class="hint">${EAS_NOTES}</p></div>`;
  const again = $("sheet").querySelector(".scroll");
  if (again) again.scrollTop = scrollTop;
}

function renderEaGroup(force = false) {
  if (sheet !== "ea-group") return;
  const d = easData();
  const r = easRowFor(eas.group);
  if (!r) return openEas(); // the row is gone (removed)
  const key = JSON.stringify([r, d.work, d.read, d.mode, eas.busy, eas.note, eas.bad]);
  if (!force && key === eas.lastKey) return;
  eas.lastKey = key;
  const box = $("sheet").querySelector(".scroll");
  const scrollTop = box ? box.scrollTop : 0;
  const inUse = easWayInUse(r);
  const ways = (r.ways || []).length
    ? `<table class="res-table num"><thead><tr><th>Entry</th><th>Exits</th><th>Trades</th><th>Won</th><th>Pips</th><th></th></tr></thead><tbody>
      ${r.ways.map((w) => `<tr><td>${EA_ENTRY_WORDS[w.entry] || esc(w.entry)}${w === inUse ? ' <span class="pill grey">IN USE</span>' : ""}</td>
        <td>${EA_EXIT_WORDS[w.exits] || esc(w.exits)}</td><td>${w.traded}</td><td>${w.win_rate == null ? "—" : `${w.win_rate}%`}</td>
        <td class="${plTone(w.pips)}">${signedNum(w.pips)}</td>
        <td>${w === inUse ? "" : `<button class="btn" data-action="ea-way" data-group="${esc(r.group)}" data-entry="${esc(w.entry)}" data-exits="${esc(w.exits)}" ${eas.busy ? "disabled" : ""}>Use this way</button>`}</td></tr>`).join("")}</tbody></table>
      <p class="hint">${r.picked ? "You picked this way: Update the setup compares them again and keeps it." : "The app picked the best of the first four ways on the same past signals, so expect less from it."}
        The ways with the group's own TPs are only used when you pick one. With them, a signal without a TP gets 1x and 2x the risk,
        and a lot too small to split closes all at their TP1.</p>
      ${(r.ways || []).some((w) => w.exits === "group") ? "" : "<p class=\"hint\">Click Update the setup to also compare the group's own TPs.</p>"}`
    : `<p class="hint">Today's setup, not compared yet: click Update the setup to compare the ways.</p>`;
  const check = r.check && r.check.verdict
    ? `<p class="hint">The group's strategy, checked: ${EA_CHECK_WORDS[r.check.verdict] || esc(r.check.verdict)} (${r.check.score} of ${r.check.checked} signs of a system).</p>` : "";
  const w = d.work || {};
  const mine = String(w.group) === String(r.group);
  const work = mine && w.running ? `<div class="state-note">Updating: ${esc(w.progress || "starting…")}</div>`
    : mine && w.error ? `<div class="warn">${esc(w.error)}</div>` : "";
  const reads = d.mode === "live" && r.is_read;
  const results = reads ? '<a data-action="open-results">Results ›</a>' : '<span class="hint">Results show the group the app reads.</span>';
  $("sheet").innerHTML = `${head(esc(r.name))}
    <p><a data-action="open-eas">‹ EA</a></p>
    <div class="scroll res">
      <div class="sect">Its setup</div>
      <p>Copies its signals: ${esc(r.label || "its setup isn't worked out yet")}</p>
      ${ways}${check}
      ${r.warning ? `<div class="warn">${esc(r.warning)}</div>` : ""}
      <div class="btns"><button class="btn" data-action="ea-update-setup" data-kind="group" data-group="${esc(r.group)}" ${eas.busy || (w.running) ? "disabled" : ""}>Update the setup</button>${results}</div>
      ${work}${easNoteHtml()}
    </div>`;
  const again = $("sheet").querySelector(".scroll");
  if (again) again.scrollTop = scrollTop;
}

// One call to the Bridge: the page shows "working" meanwhile, then the state is fresh when the result shows.
async function easDo(call, fallback) {
  if (eas.busy) return null;
  eas.busy = true;
  eas.note = "";
  eas.bad = false;
  eas.armed = null;
  eas.lastKey = "";
  if (sheet === "eas") renderEas(true); else if (sheet === "ea-group") renderEaGroup(true);
  let r;
  try {
    r = await call();
  } catch (err) {
    r = { ok: false, error: String(err) };
  } finally {
    eas.busy = false;
  }
  await refresh();
  if (!r.ok && !r.error) r.error = fallback;
  return r;
}

function easShow(text, bad = false) {
  eas.note = text;
  eas.bad = bad;
  eas.lastKey = "";
  if (sheet === "eas") renderEas(true);
  if (sheet === "ea-group") renderEaGroup(true);
}

// After the copier is updated in place: MT5 normally reloads it on its chart, and its panel says whether it did
const EAS_COPIER_RELOADED =
  'If GoldGroupCopier is on a chart, check that its panel on the chart shows "Copies: …" (or "Paused: …"); if it shows neither, remove it from the chart and attach it again.';

async function easUse(kind, group) {
  const r = await easDo(() => api.use_ea(kind, group || null), "That EA couldn't be used.");
  if (!r) return;
  const fetched = r.fetch && r.fetch.note ? `${r.fetch.note} ` : "";
  const added = r.ok && r.added
    ? `Added ${kind === "zone" ? "GoldZoneSignals" : "GoldGroupCopier"} to MT5: attach it to an XAUUSD chart (Navigator › Expert Advisors), then turn on its Auto trade.`
    : r.ok && kind === "group" && r.fetch ? `Updated GoldGroupCopier in MT5 (it was an older version). ${EAS_COPIER_RELOADED}` : "";
  easShow(r.ok ? `${fetched}${added}`.trim() : `${fetched}${r.error}`, !r.ok);
}

// Update in MT5: this app's version of the row's EA replaces MT5's older copy (GitHub first, as Add does)
async function easUpdateInMt5(kind) {
  const zone = kind === "zone";
  const name = zone ? "GoldZoneSignals" : "GoldGroupCopier";
  const r = await easDo(() => api.update_in_mt5(kind), `${name} couldn't be updated in MT5.`);
  if (!r) return;
  const results = r.results || [];
  const installed = results.filter((x) => x.ok).length;
  const skipped = results.filter((x) => x.skipped).length;
  const fetched = r.fetch && r.fetch.note ? `${r.fetch.note} ` : "";
  const reloaded = zone
    ? 'If it\'s on a chart, check that MT5\'s Experts tab says "Gold Zone Signals ready" again; if not, remove it from the chart and attach it again.'
    : EAS_COPIER_RELOADED;
  easShow(r.ok
    ? `${fetched}Updated ${name} in ${plural(installed, "MT5 folder")}.${skipped ? ` Skipped ${plural(skipped, "folder")} without MetaEditor64.exe.` : ""} ${reloaded}`
    : `${fetched}${r.error}`, !r.ok);
}

// Remove asks first: the first click explains, the second removes.
async function easRemove(kind, group) {
  if (eas.busy) return;
  const row = easRowFor(kind === "zone" ? "zone" : group);
  const key = kind === "zone" ? "zone" : String(group);
  if (eas.armed !== key) {
    eas.armed = key;
    const name = row ? row.name : "this EA";
    const text = kind === "zone"
      ? `Remove takes GoldZoneSignals off this list and deletes it from MT5's Experts folder on this PC.${eaRunning() ? " It's running on a chart: remove it there too (right-click the chart › Expert Advisors › Remove)." : ""} ` +
        "Trades it opened keep their SL and TP, but nothing closes half at +$12 or closes them at 17:00 UTC any more. Click \"Yes, remove it\" to go ahead."
      : `Remove takes ${name}'s EA off this list and forgets its setup. If it's the EA in use, no EA trades afterwards. ` +
        "When it's the last group's EA, GoldGroupCopier is deleted from MT5 too, and trades it opened keep their SL and TP but nothing manages them any more. Click \"Yes, remove it\" to go ahead.";
    return easShow(text);
  }
  const r = await easDo(() => api.remove_ea(kind, group || null), "That EA couldn't be removed.");
  if (!r) return;
  easShow(r.ok
    ? `Removed.${r.removed_from_mt5 ? ` It's out of MT5's Experts folder.${eaRunning() && kind === "zone" ? " It's still running on a chart: right-click the chart › Expert Advisors › Remove." : ""}` : ""}${r.error ? ` ${r.error}` : ""}`
    : r.error, !r.ok);
}

async function easAdd(kind) {
  const r = await easDo(() => api.add_ea(kind), "That EA couldn't be added.");
  if (!r) return;
  easShow(r.ok ? (kind === "group" ? "Working out its setup from the group's old signals: this takes a few minutes. The EA appears in the list when it's done." : "") : r.error, !r.ok);
}

// Use this way: the group's EA trades the row's entry and exits from now on (Update the setup keeps it)
async function easWay(group, entry, exits) {
  const r = await easDo(() => api.set_ea_way(group, entry, exits), "That way couldn't be used.");
  if (!r) return;
  easShow(r.ok ? "The copier gets this way with its next signals, within a few seconds. A trade already open keeps its own levels." : r.error, !r.ok);
}

async function easUpdateSetup(group) {
  const r = await easDo(() => api.update_ea_setup(group), "The setup couldn't be updated.");
  if (!r) return;
  easShow(r.ok ? "Working out the setup again from the group's old signals: this takes a few minutes." : r.error, !r.ok);
}

async function easClick(t) {
  const d = t.dataset;
  switch (d.action) {
    case "auto-trade": return easAuto(!(S.auto_trade && S.auto_trade.on));
    case "auto-trade-yes": return eas.confirm ? easAuto(true, eas.confirm.account) : null;
    case "auto-trade-no": eas.confirm = null; return renderEas(true);
    case "auto-place": return easPlace(!(S.auto_place && S.auto_place.on));
    case "auto-place-yes": return eas.placeConfirm ? easPlace(true, eas.placeConfirm.full) : null;
    case "auto-place-no": eas.placeConfirm = null; return renderEas(true);
    case "save-auto-max-loss": {
      const r = await api.set_auto_max_loss($("auto-max-loss").value);
      if ($("auto-max-loss")) $("auto-max-loss").blur();
      await refresh();
      return easShow(r.ok ? (r.max_loss ? `Max loss per signal: $${r.max_loss}.` : "No max loss per signal.") : r.error, !r.ok);
    }
    case "ea-use": case "ea-switch-back": return easUse(d.kind, d.group);
    case "ea-remove": return easRemove(d.kind, d.group);
    case "ea-add": return easAdd(d.kind);
    case "ea-update-setup": return easUpdateSetup(d.group);
    case "ea-way": return easWay(d.group, d.entry, d.exits);
    case "ea-update-mt5": return easUpdateInMt5(d.kind);
    case "ea-details":
      if (d.kind === "zone") return openEa();
      eas.group = d.group;
      eas.note = "";
      eas.bad = false;
      eas.lastKey = "";
      return openSheet("ea-group");
  }
  return false;
}

function renderSettings(error = "") {
  const st = S.settings;
  const ready = S.setup.ready;
  const tg = S.status || {};
  const tgText = !ready ? "Not set up" : tg.state === "reading" ? `Reading ${esc(tg.group || "")}` : esc(tg.detail || tg.state || "");
  const m = S.mt5 || {};
  const acct = m.account;
  const mt5Text = m.state === "ready"
    ? `<span class="acct ${acct.demo ? "demo" : "real"}">${acct.demo ? "DEMO" : "REAL"}</span> ${esc(acct.server)} · ${esc(acct.login)}`
    : esc(m.detail || "Checking…");
  const exp = exportResult
    ? `<div class="hint num">${exportResult.ok ? `Saved ${plural(exportResult.rows, "signal")} to ${esc(exportResult.path)}` : esc(exportResult.error)}</div>`
    : "";
  const bk = S.backup || {};
  $("sheet").innerHTML = `${head("Settings")}
    <div class="scroll">
      <div class="sect">Lot sizes</div>
      <div class="setlist num">
        <div class="it"><span>Risk per trade</span><span class="stepper"><button data-action="risk-down">−</button><b>${pct(st.risk_pct)}</b><button data-action="risk-up">+</button></span></div>
        <div class="it"><span>Account balance</span><span class="inline-input"><input id="balance" value="${st.balance ?? ""}" placeholder="e.g. 1000"><button class="chip" data-action="save-balance">Save</button></span></div>
      </div>
      <div class="sect">MetaTrader 5</div>
      <div class="setlist num">
        <div class="it"><span>Status</span><span class="v">${mt5Text}</span></div>
        <div class="it"><span>Gold symbol</span><span class="v">${esc(m.symbol || "—")}</span></div>
        <div class="it"><span>Max lot per order</span><span class="inline-input"><input id="max-lot" value="${st.max_lot}"><button class="chip" data-action="save-max-lot">Save</button></span></div>
        <div class="it"><span>A TP for "TP: open" signals<span class="sub">At 1× your risk (the distance from your fill to the SL). Off: no TP, follow the group's messages. On the group's history, 1× did as well as the recommended targets under Results.</span></span>
          <button class="toggle ${st.open_tp_target ? "on" : ""}" data-action="toggle-open-tp"></button></div>
      </div>
      <p class="hint">Gold Signals never opens MT5 by itself and never trades without your confirmation. Open MT5 and log in to see live prices and place orders.</p>
      <p class="hint">The EAs are on the EA page.</p>
      <div class="sect">Gemini (reads unclear messages)</div>
      <div class="setlist num">
        <div class="it"><span>Status</span><span class="v wrap">${geminiStatusText()}</span></div>
        <div class="it"><span>API key</span><span class="inline-input"><input id="gemini-key" type="password" autocomplete="off" style="width:250px;text-align:left"
          placeholder="${S.gemini && S.gemini.configured ? "saved (paste a new one to change it)" : "paste your key"}"><button class="chip" data-action="save-gemini-key" ${geminiBusy ? "disabled" : ""}>${geminiBusy ? "Testing…" : "Save"}</button>${S.gemini && S.gemini.configured ? '<button class="chip" data-action="remove-gemini-key">Remove</button>' : ""}</span></div>
      </div>
      <p class="hint">The rules read the group's usual signal format. Messages they can't read go to Gemini, which says whether each is a signal, an update or not a trade; its readings pass the same safety checks. Get a free key at <a data-url="${esc((S.gemini || {}).key_page || "https://aistudio.google.com/apikey")}">Google AI Studio</a>. Only those unclear messages are sent to Google (on the free tier, Google may use them to improve its products). The key stays in the .env file on this PC.</p>
      ${geminiNote ? `<div class="hint note">${esc(geminiNote)}</div>` : ""}
      <div class="sect">New signals</div>
      <div class="setlist">
        <div class="it"><span>Play a sound and show an alert card</span><span class="inline-input"><button class="chip" data-action="test-alert">Test</button><button class="toggle ${st.alert_sound ? "on" : ""}" data-action="toggle-alert-sound" title="The sound; the card always shows"></button></span></div>
        <div class="it"><span>Bring the window to the front</span><button class="toggle ${st.bring_to_front ? "on" : ""}" data-action="toggle-front"></button></div>
        <div class="it"><span>Start Gold Signals with Windows</span><button class="toggle ${S.start_with_windows ? "on" : ""}" data-action="toggle-startup"></button></div>
      </div>
      <div class="sect">Telegram</div>
      <div class="setlist">
        <div class="it"><span>Group</span><span class="v">${tgText}</span></div>
        <div class="it"><span>Mode</span><span class="seg"><button class="${S.mode === "live" ? "on" : ""}" data-mode="live" ${ready ? "" : "disabled"}>Live</button><button class="${S.mode === "practice" ? "on" : ""}" data-mode="practice">Practice</button></span></div>
      </div>
      <div class="btns"><button class="btn" data-action="setup">${ready ? "Change group / set up Telegram" : "Set up Telegram"}</button></div>
      <div class="sect">Data for your future EA</div>
      <p class="hint">Every signal, its updates, the market price when it arrived and how it played out, as a CSV file.</p>
      <div class="btns"><button class="btn" data-action="export">Export EA data</button>${exportResult && exportResult.ok ? '<button class="btn" data-action="open-exports">Open folder</button>' : ""}</div>${exp}
      <div class="sect">Backups</div>
      <p class="hint">Once a day, a copy of your signal history goes to this folder (the last 14 are kept). Your Telegram login is never included.</p>
      <div class="setlist num">
        <div class="it"><span>Folder</span><span class="inline-input"><input id="backup-dir" style="width:280px;text-align:left" value="${esc(bk.dir || "")}" placeholder="a folder, e.g. on OneDrive"><button class="chip" data-action="save-backup-dir">Save</button></span></div>
        <div class="it"><span>Last backup</span><span class="v">${bk.last_at ? fmtTime(bk.last_at) : "not yet"}</span></div>
      </div>
      ${bk.error ? `<div class="error">${esc(bk.error)}</div>` : ""}${backupResult ? `<div class="hint">${esc(backupResult)}</div>` : ""}
      <div class="btns"><button class="btn" data-action="backup-now">Back up now</button><button class="btn" data-action="open-backups">Open folder</button></div>
      <div class="error">${esc(error)}</div>
    </div>`;
}

/* order confirmation */

let orderPrep = null;
let orderLots = null; // what the user typed: kept across re-renders (never silently reset)
async function openOrder() {
  $("sheet").innerHTML = `${head("Place order")}<div class="empty">Checking with MT5…</div>`;
  orderLots = null;
  orderPrep = await api.prepare_order(selected);
  renderOrder();
}
const orderButtonLabel = () => `Place ${orderPrep.order.direction.toUpperCase()} ${orderLots ?? orderPrep.order.lots.toFixed(2)} lots`;
function renderOrder(error = "", success = null) {
  const p = orderPrep;
  if (!p.ok) {
    $("sheet").innerHTML = `${head("Place order")}<div class="error" style="font-size:14px">${esc(p.error)}</div>
      <div class="btns"><button class="btn" data-action="close">Close</button></div>`;
    return;
  }
  const o = p.order;
  const a = p.account;
  if (success) {
    $("sheet").innerHTML = `${head("Order placed")}<div class="success num">✓ ${o.direction.toUpperCase()} ${success.lots} lots ${esc(o.symbol)} at ${price(success.price)} · ticket #${success.ticket}</div>
      <p class="hint">It's in MT5 now. Gold Signals won't change or close it: follow the group's updates yourself.</p>
      <div class="btns"><button class="btn primary" data-action="close">Done</button></div>`;
    return;
  }
  const checkText = { in_range: "✓ Inside the entry range", late: `⚠ $${p.check.distance.toFixed(2)} past the entry range`, better: `$${p.check.distance.toFixed(2)} outside the range (closer to SL)` }[p.check.state] || "";
  const sig = p.signal;
  $("sheet").innerHTML = `${head(`Place ${o.direction.toUpperCase()} in MT5`)}
    <div class="row"><span><span class="acct ${a.demo ? "demo" : "real"}">${a.demo ? "DEMO" : "REAL"}</span> <span class="hint">${esc(a.server)} · ${esc(a.login)} · ${money(a.balance)} ${esc(a.currency)}</span></span></div>
    <div class="hint num">For the group's ${o.direction.toUpperCase()} signal posted ${fmtTime(sig.posted_at)} · entry ${entryText(sig)}</div>
    <div class="setlist order-rows num">
      <div class="it"><span>Symbol</span><b>${esc(o.symbol)}</b></div>
      <div class="it"><span>Order</span><b>${o.direction.toUpperCase()} at market · now ${price(o.price)}</b></div>
      <div class="it"><span>Lot</span><span class="inline-input"><input id="order-lots" value="${esc(orderLots ?? o.lots.toFixed(2))}"><span class="hint">suggested ${o.lots.toFixed(2)} · max ${p.max_lot}</span></span></div>
      <div class="it"><span>Stop loss</span><b>${price(o.sl)}</b></div>
      <div class="it"><span>Take profit</span>${p.tp_from_risk
        ? `<span><b>${price(o.tp)}</b> <span class="hint">1× your risk: the group gave no TP</span></span>`
        : `<b>${o.tp != null ? price(o.tp) : "none (TP open: follow the group)"}</b>`}</div>
      <div class="it"><span>Risk at this price</span><span class="v">${money(p.risk.amount)} (${pct(p.risk.pct)}) at ${o.lots.toFixed(2)} lots</span></div>
      <div class="it"><span>Entry check</span><span class="v">${checkText}</span></div>
    </div>
    ${p.warnings.length ? `<div class="warnlist">${p.warnings.map((w) => `<div>⚠ ${esc(w)}</div>`).join("")}</div>` : ""}
    <div class="error">${esc(error)}</div>
    <div class="btns"><button class="btn" data-action="close">Cancel</button>
      <button class="btn ${o.direction === "buy" ? "buy-btn" : "sell-btn"}" data-action="confirm-order" id="confirm-order-btn">${esc(orderButtonLabel())}</button></div>`;
}

/* setup guide */

const SAMPLE_SIGNAL = "Gold buy now @ 4180-4185\n\nSL: 4175\nTP: Open\n\n** entry slowly\n** manage your risk";
const SAMPLE_UPDATE = "Move SL to BE";
let guideNote = "";
let guideNoteStep = null; // the step the note belongs under (null: at the top)
let lastGuideKey = "";

function guideSteps() {
  return [...setupSteps(), ...eaSteps()];
}

function setupSteps() {
  const g = S.guide;
  const live = S.mode === "live";
  return [
    { done: g.balance_set, title: "Set your balance and risk",
      body: "Lot sizes are worked out from your account balance and how much you risk per trade. <b>1% per trade</b> is a common start.",
      actions: [["settings", "Open Settings"]] },
    { done: g.practice_tried, title: "Try a practice signal",
      body: "See how a signal shows up: the notification, the lot size and the <b>Copy</b> buttons. Practice never touches the real group or your money.",
      actions: live ? [["practice-mode", "Switch to Practice"]] : [["sample", "Try a sample signal"], ["update", "…then a sample update"]] },
    { done: g.keys_saved, title: "Get your Telegram keys (free)",
      body: `<ol><li>Open <a data-url="https://my.telegram.org">my.telegram.org</a> and log in with your phone number, with the country code (e.g. +63 917 123 4567).
          The code arrives <b>inside your Telegram app</b>, as a message from "Telegram", not by SMS.</li>
        <li>Click <b>API development tools</b>.</li>
        <li>Fill in the form: <b>App title</b> anything (e.g. Gold Signals); <b>Short name</b> 5–32 letters and numbers only (e.g. goldsignals1);
          URL empty; <b>Platform: Desktop</b>. Then click <b>Create application</b>.</li>
        <li>The page shows two keys: <b>App api_id</b>, a number like 1234567, and <b>App api_hash</b>, 32 letters and digits.
          Keep the page open: the next step asks for both.</li></ol>
        <p style="margin-top:8px"><b>Having trouble?</b></p>
        <ul style="margin:4px 0 0 18px">
          <li><b>"ERROR" after Create application</b> is common on that site: turn off any VPN or ad blocker, try another browser
            (Chrome or Edge), and check the short name has only letters and numbers.</li>
          <li><b>No login code?</b> Open Telegram on your phone or PC and look for a chat from "Telegram": the code is there.</li>
          <li><b>Keep the keys private.</b> They're tied to your Telegram account. Gold Signals keeps them only in the .env file
            on this PC, never on GitHub or in backups.</li>
        </ul>`,
      actions: [["telegram-site", "Open my.telegram.org"]] },
    { done: g.telegram_ready, title: "Connect your signal group",
      body: "Paste the two keys, sign in with the code Telegram sends you, then choose the group. The first time, Gold Signals saves the group's <b>whole history</b> (the status shows the progress); new signals appear right away.",
      actions: [["setup", g.telegram_ready ? "Change group" : "Set up Telegram"]] },
    { done: g.mt5_ready, optional: true, title: "Open MetaTrader 5",
      body: "For the live price check and one-click orders. Open MT5 <b>yourself</b> and log in, a <b>demo account</b> first is safest. Gold Signals never opens MT5 by itself and never trades without your confirmation.",
      actions: [] },
    { done: g.demo_order, optional: true, title: "Place a test order on demo",
      body: "Open a signal, click <b>Place in MT5</b>, read the confirm box (it shows <b>DEMO</b> or <b>REAL</b>) and place 0.01 lots.",
      actions: [] },
    { done: g.start_with_windows, title: "Keep it running",
      body: "Closing the window keeps Gold Signals running in the <b>tray</b> by the clock. Turn on Start with Windows so it starts with your PC.",
      actions: [["startup", g.start_with_windows ? "Turn off Start with Windows" : "Turn on Start with Windows"]] },
    { done: g.backup_done, title: "Backups",
      body: "Your signal history is copied to your backup folder (OneDrive) once a day, automatically.",
      actions: [["backup", "Back up now"]] },
    { done: g.gemini_ready, title: "Let Gemini read unclear messages (free)",
      body: `Gold Signals' rules read the group's usual signal format. For messages they can't read, it asks <b>Gemini</b>. Get a free API key at Google AI Studio (sign in with a Google account, click <b>Create API key</b>), then paste it in <b>Settings › Gemini</b>. Under <b>Messages</b> you can fix any reading by hand and pick messages as examples for Gemini.`,
      actions: [["gemini-site", "Open Google AI Studio"], ["settings", "Open Settings"]] },
  ];
}

/* The GoldZoneSignals EA: its Auto trade limits (EA inputs, with their defaults) and its guide steps */

const AUTO_LIMITS = [
  ["Spread", "at most $0.60"],
  ["Trades open", "at most 2 (1 on a netting account)"],
  ["Trades a day (UTC)", "at most 3"],
  ["Daily stop", "3% closed loss"],
  ["Risk per trade", "1%"],
  ["Max lot", "0.10"],
  ["Minimum lot", "used only if it risks at most 2%"],
];
const autoLimitsList = () => `<ul>${AUTO_LIMITS.map(([what, limit]) => `<li>${what}: <b>${limit}</b></li>`).join("")}</ul>`;
const EA_SECTION = "Phone alerts from the EA";
const ALGO_OFF = "Auto trade is on but Algo Trading is off in MT5: it can't trade or manage trades.";
const MANAGED = "as long as the EA stays on the chart, MT5 stays open and Algo Trading is on";
// The EA's status says Auto trade is on, but MT5 (or the EA's own "Allow Algo Trading") won't let it trade
const eaAlgoOff = () => { const z = S.zone_ea; return !!(z && z.fresh && z.auto && !z.algo); };

function eaSteps() {
  const g = S.guide;
  const full = ["ea-guide", "Full guide"];
  const steps = [
    { id: "ea-phone", done: g.ea_push_ready, title: "MT5 on your phone",
      body: `Install <b>MetaTrader 5</b> on your phone from the App Store or Google Play, and log in. Then find your <b>MetaQuotes ID</b>
        in the phone app's <b>Settings</b>, under <b>Messages</b> (or "Chat and Messages"). This ticks itself when the next step is done.`,
      actions: [full] },
    { id: "ea-push", done: g.ea_push_ready, title: "Turn on push in desktop MT5",
      body: `In MT5 on this PC: <b>Tools › Options › Notifications</b>. Tick <b>Enable Push Notifications</b>, paste your MetaQuotes ID
        and press <b>Test</b>: a test message should reach your phone. This ticks itself once the EA is running and sees push turned on.`,
      actions: [full] },
    { id: "ea-install", done: g.ea_installed, title: "Install the EA",
      body: `Copies GoldZoneSignals into MT5's <b>Experts</b> folder and compiles it there. It doesn't open MT5 or change anything else.
        If this PC has more than one MT5, it goes into each.`,
      actions: [["ea-install", eaInstalling || "Install the EA in MT5"], full] },
    { id: "ea-attach", done: g.ea_attached, title: "Attach it",
      body: `In MT5, open an <b>XAUUSD M15</b> chart (some brokers name it XAUUSD.m or GOLD). Drag <b>GoldZoneSignals</b> onto it from
        <b>Navigator › Expert Advisors</b> (Ctrl+N). Tick <b>Allow Algo Trading</b> if you'll use Auto trade, then OK.
        Your phone gets "GoldZoneSignals is running".`,
      actions: [full] },
    { id: "ea-check", done: g.ea_push_arrived, title: "Check the phone",
      body: `Did "GoldZoneSignals is running on …" reach your phone? If not, the usual causes are:
        <ul><li>push is off in MT5, or the MetaQuotes ID is missing or mistyped (step 2)</li>
          <li>the EA isn't on a chart, or MT5 is closed</li>
          <li>the phone's notifications are off for MetaTrader 5</li></ul>
        It's sent once when the EA starts: to send it again, remove the EA from the chart and attach it again.`,
      actions: [["ea-arrived", "It arrived"], full] },
    { id: "ea-auto", done: g.ea_auto, title: "Auto trade",
      body: `The <b>Auto trade</b> button on the EA's chart panel lets the EA trade its own signals on that MT5 account. It's off until you
        turn it on: first MT5's <b>Algo Trading</b> button, then the panel's button. A live (REAL) account asks you to confirm first;
        a Yes is remembered for that account. It also trades only while GoldZoneSignals is in use on the EA page.
        <b>In testing this strategy lost money (−1,235 pips over 75 signals). The limits below are its only brake.</b>
        ${autoLimitsList()}
        Turning it off stops new trades; trades it already opened are still managed to the end, ${MANAGED}.`,
      actions: [full] },
  ];
  // Each problem goes on the step that fixes it. Never seen: nothing until the EA is installed (then "Attach it");
  // gone quiet: "Attach it"; push off or no MetaQuotes ID: "Turn on push".
  const z = S.zone_ea;
  const at = (id, text) => { steps.find((s) => s.id === id).problem = text; };
  if (z && z.problem) {
    if (z.seen && z.fresh) at("ea-push", z.problem);
    else if (z.seen || g.ea_installed) at("ea-attach", z.problem);
  }
  if (eaAlgoOff()) at("ea-auto", ALGO_OFF);
  return steps.map((s) => ({ ...s, optional: true, section: EA_SECTION }));
}

function guideStepHtml(s, n) {
  const button = ([a, label]) => `<button class="btn" data-guide="${a}" ${a === "ea-install" && eaInstalling ? "disabled" : ""}>${esc(label)}</button>`;
  return `<div class="guide-step ${s.done ? "done" : ""}">
    <div class="num">${s.done ? "✓" : n}</div>
    <div><h3>${s.title}${s.optional && !s.section ? ' <span class="pill grey">OPTIONAL</span>' : ""}${s.done ? ' <span class="pill buy">DONE</span>' : ""}</h3>
      <div class="body">${s.body}</div>
      ${s.problem ? `<div class="warn">⚠ ${esc(s.problem)}</div>` : ""}
      ${s.actions.length ? `<div class="btns">${s.actions.map(button).join("")}</div>` : ""}
      ${guideNote && s.id && guideNoteStep === s.id ? `<div class="hint note">${esc(guideNote)}</div>` : ""}
    </div></div>`;
}

function renderGuide(force = false) {
  const steps = guideSteps();
  const key = JSON.stringify([steps.map((s) => [s.done, s.actions, s.problem]), S.guide.dismissed, guideNote, guideNoteStep, eaInstalling]);
  if (!force && key === lastGuideKey) return;
  lastGuideKey = key;
  const required = steps.filter((s) => !s.optional);
  const done = required.filter((s) => s.done).length;
  let list = "";
  let section = null;
  let n = 0;
  for (const s of steps) {
    if ((s.section || null) !== section) {
      section = s.section || null;
      n = 0;
      if (section === EA_SECTION) {
        list += `<div class="guide-section"><h3>${EA_SECTION} <span class="pill grey">OPTIONAL</span></h3>
          <p>Your own GoldZoneSignals EA can push its signals to the MetaTrader 5 app on your phone, and trade them if you turn on Auto trade.
            These are the EA's signals, not the group's. <a data-guide="ea-guide">The GoldZoneSignals guide ›</a></p></div>`;
      }
    }
    list += guideStepHtml(s, ++n);
  }
  const scroll = $("guide-scroll") ? $("guide-scroll").scrollTop : 0; // re-drawing keeps the reader's place
  $("sheet").innerHTML = `${head("Getting started")}
    <p>${done === required.length ? "All set. Gold Signals is ready." : `${done} of ${required.length} steps done.`} You can come back here any time with the <b>Guide</b> button.</p>
    <div class="progressbar"><span style="width:${Math.round((done / required.length) * 100)}%"></span></div>
    ${guideNote && !guideNoteStep ? `<div class="hint">${esc(guideNote)}</div>` : ""}
    <div class="scroll" id="guide-scroll">${list}</div>
    <div class="row"><label class="check"><input type="checkbox" data-action="guide-dismiss" ${S.guide.dismissed ? "checked" : ""}> Don't open this guide at start</label>
      <button class="btn primary" data-action="close">Close</button></div>`;
  if (scroll) $("guide-scroll").scrollTop = scroll;
}

async function guideAction(action) {
  guideNote = "";
  guideNoteStep = null;
  if (action === "ea-guide") return openSheet("ea-guide");
  if (action === "ea-install") {
    await installZoneEa((text) => {
      guideNote = text;
      guideNoteStep = "ea-install";
      if (sheet === "guide") renderGuide(true);
    });
  }
  if (action === "ea-arrived") await api.set_ea_push_arrived();
  if (action === "settings") return openSheet("settings");
  if (action === "setup") return openSheet("setup");
  if (action === "gemini-site") return api.open_url((S.gemini || {}).key_page || "https://aistudio.google.com/apikey");
  if (action === "telegram-site") return api.open_url("https://my.telegram.org");
  if (action === "practice-mode") { await api.set_mode("practice"); selected = null; lastListKey = lastDetailKey = ""; }
  if (action === "sample" || action === "update") {
    const r = await api.practice_post(action === "sample" ? SAMPLE_SIGNAL : SAMPLE_UPDATE);
    guideNote = r.ok ? (action === "sample" ? "Sample signal added: it's in the list (close this guide to see it)." : "Sample update added under the signal.") : r.error;
  }
  if (action === "startup") await api.set_start_with_windows(!S.start_with_windows);
  if (action === "backup") {
    const r = await api.backup_now();
    guideNote = r.ok ? `Backed up to ${r.path}` : r.error;
  }
  await refresh();
  if (sheet === "guide") renderGuide(true); // not if the guide was closed while an install ran
}

/* adding, updating and removing the EA (from the guide, Settings or the GoldZoneSignals guide) */

const eaInMt5 = () => !!(S.zone_ea && S.zone_ea.installed);
const eaRunning = () => !!(S.zone_ea && S.zone_ea.fresh);

// Add and Update are the same call: the newest version from GitHub (when this copy is a git clone), copied into
// every MT5 on this PC and compiled there.
async function installZoneEa(show) {
  if (eaInstalling) return;
  const updating = eaInMt5();
  eaInstalling = updating ? "Updating…" : "Adding…";
  show("Getting the newest version from GitHub, then copying the EA into MT5 and compiling it…");
  let r;
  try {
    r = await api.install_zone_ea();
  } catch (err) {
    r = { ok: false, error: String(err), results: [] };
  } finally {
    eaInstalling = "";
  }
  await refresh(); // "Installed in MT5" and the guide's tick are current when the result shows
  const results = r.results || [];
  const installed = results.filter((x) => x.ok).length;
  const skipped = results.filter((x) => x.skipped).length;
  const fetched = r.fetch && r.fetch.note ? `${r.fetch.note} ` : "";
  show(r.ok
    ? `${fetched}${updating ? "Updated" : "Added"} in ${plural(installed, "MT5 folder")}.` +
      `${skipped ? ` Skipped ${plural(skipped, "folder")} without MetaEditor64.exe.` : ""}` +
      `${updating && eaRunning() ? ' If it\'s on a chart, check that MT5\'s Experts tab says "Gold Zone Signals ready" again; if not, remove it from the chart and attach it again.' : ""}`
    : `${fetched}${r.error || "The EA couldn't be installed."}`);
}

const eaInstallButton = () =>
  `<button class="btn" data-action="ea-install" ${eaInstalling ? "disabled" : ""}>${eaInstalling && eaInstalling !== "Removing…" ? eaInstalling : eaInMt5() ? "Update the EA in MT5" : "Add the EA to MT5"}</button>`;
function showEaInstall(text) {
  eaInstallNote = text;
  if (sheet === "ea-guide") renderEaGuide(true);
}

function eaStatusText() {
  const z = S.zone_ea;
  if (!z) return "—";
  if (z.problem) return esc(z.problem);
  const running = `Running on ${esc(z.account)} (${z.demo ? "DEMO" : "REAL"}) · Auto trade ${z.auto ? "ON" : "OFF"}`;
  return eaAlgoOff() ? `${running}<br><span class="bad">⚠ ${esc(ALGO_OFF)}</span>` : running;
}
const eaInstalledText = () => {
  const z = S.zone_ea;
  if (!z || !z.installed) return "Not yet";
  return z.install_state === "old" ? "Yes, but not this app's version: click Update in MT5" : "Yes, up to date";
};

function geminiStatusText() {
  const g = S.gemini || {};
  if (!g.configured) return g.waiting ? `Not set up · ${plural(g.waiting, "message")} waiting` : "Not set up";
  return `Set up · ${esc(g.model || "")}${g.waiting ? ` · ${plural(g.waiting, "message")} waiting` : ""}`;
}

/* The EA in use (the EA page's Use writes ea_choice.txt; each EA trades only when it's the one in use and its own Auto
   trade button is ON). */

// The main screen's chip: the EA in use (and "(paused)"); it warns when an EA too old to know the switch is trading anyway (its Auto trade is ON)
function eaChoiceChip() {
  const old = [[S.zone_ea, "GoldZoneSignals"], [S.copier, "GoldGroupCopier"]].filter(([e]) => e && e.ignores_switch).map(([, n]) => n);
  const a = S.auto_trade;
  const auto = a && a.ea && a.account ? ` · Auto trade ${a.on ? "ON" : "OFF"}` : "";
  const p = S.auto_place;
  const app = p && p.on ? ` · App auto trade ${p.paused ? "PAUSED" : "ON"}` : "";
  return `Trading: ${esc(S.ea_choice.label)}${S.ea_choice.paused ? " (paused)" : ""}${auto}${app}` +
    (old.length ? ` · <span class="bad">old ${old.join(" and ")} ${old.length === 1 ? "trades" : "trade"} anyway</span>` : "");
}

/* the GoldGroupCopier EA: it places the group's own signals the tested way, from the signals the app writes for it */

function copierStatusText() {
  const c = S.copier;
  if (!c) return "—";
  if (!c.installed && !c.seen) return "Not added to MT5 yet";
  if (c.problem) return esc(c.problem);
  const running = `Running on ${esc(c.account)} (${c.demo ? "DEMO" : "REAL"}) · Auto trade ${c.auto ? "ON" : "OFF"}` +
    ` · ${c.waiting} waiting, ${c.open} open`;
  return c.auto && !c.algo ? `${running}<br><span class="bad">⚠ ${esc(ALGO_OFF)}</span>` : running;
}
const copierInstalledText = () => {
  const c = S.copier;
  if (!c || !c.installed) return "Not yet";
  return c.install_state === "old" ? "Yes, but not this app's version: click Update in MT5" : "Yes, up to date";
};
function copierFeedText() {
  const c = S.copier;
  if (!c) return "—";
  const f = c.feed || {};
  if (!c.live) return "Not sent: switch to Live (practice signals are never traded)";
  if (!c.installed) return "Sent once the copier is in MT5";
  if (f.error) return esc(f.error);
  if (!f.written_at) return f.mt5_here ? "Starting…" : "MT5's shared folder isn't on this PC";
  const fresh = Date.now() - new Date(f.written_at).getTime() < 60000;
  return `${fresh ? "Up to date" : `Last sent ${fmtTime(f.written_at)}`} · ${plural(f.signals, "signal")} from the last 26 hours`;
}

// What the copier did with one signal (its lines in copier_trades.csv), for the signal's page
const COPIER_STATE = { not_placed: "Not placed yet", skipped: "Not traded", placed: "Placed", filled: "Filled",
  half: "Half step", closed: "Closed", expired: "Limit expired", cancelled: "Limit deleted" };
function copierLine(r) {
  const what = COPIER_STATE[r.state] || r.state;
  const order = r.ticket ? ` #${r.ticket}` : "";
  const size = r.lots ? ` · ${r.lots.toFixed(2)} lots` : "";
  const at = r.price ? ` at ${price(r.price)}` : "";
  return `${what}${order}${size}${at}${r.detail ? `: ${r.detail}` : ""}`;
}
function copierBlock(d) {
  const c = d.copier;
  if (!c) return "";
  return `<div class="sect" style="margin:12px 0 8px">Copier EA</div>
    <div class="tl num">${c.records.map((r) => `<div><span>${esc(copierLine(r))}</span><span>${fmtTime(r.at)}</span></div>`).join("")}</div>`;
}

/* the GoldZoneSignals guide */

// The EA's inputs that matter, as MT5's Inputs tab shows them: [label, input name(s), default, what it does]; a
// one-item row is a heading. Keep in step with mql5/GoldZoneSignals.mq5 (tests/test_ui_copy.py checks the names).
const EA_INPUTS = [
  ["Alerts"],
  ["Pop-up alert in MT5", "InpPopup", "on", "A pop-up in MT5 with the full signal and each follow-up."],
  ["Push to the MT5 phone app", "InpPush", "on", "Sends the short signal and each follow-up to your phone. Needs your MetaQuotes ID in Tools › Options › Notifications."],
  ["Session (UTC)"],
  ["Start hour, UTC / Start minute", "InpStartUTC, InpStartMin", "12, 0", "Signals start at 12:00 UTC."],
  ["End hour, UTC / End minute", "InpEndUTC, InpEndMin", "15, 30", "…and stop at 15:30 UTC, Monday to Friday."],
  ['"Close now" hour, UTC', "InpCloseUTC", "17", "Signals and Auto trades still open at 17:00 UTC are closed. -1 never closes them."],
  ["Signal"],
  ["Entry range width, $", "InpEntryWidth", "10", "How wide the entry range is, from the current price (the group's $10)."],
  ["SL beyond the far end of the range, $", "InpSLBeyond", "2", "Puts the SL $12 from the entry."],
  ['"Close half, SL to entry" at this profit, $', "InpHalfAt", "12", "At +$12: close half and move the SL to the entry. 0 turns it off."],
  ['"Close all" at this profit, $', "InpCloseAt", "25", "At +$25: close all. It's also the Auto trade's TP. 0 turns it off."],
  ["Signal limits"],
  ["Most signals per day", "InpMaxPerDay", "3", "No more signals that day (UTC)."],
  ["Most signals running at once", "InpMaxOpen", "2", "No new signal while 2 are still running."],
  ["Least minutes between two signals", "InpGapMinutes", "30", "At least 30 minutes between signals."],
  ["Auto trade (button on the chart)"],
  ["Risk per trade, %", "InpRiskPct", "1", "1% of the balance is lost if the SL is hit. This sets the lot."],
  ["Largest lot", "InpMaxLot", "0.10", "The lot never goes above this."],
  ["Minimum lot only if it risks at most this %", "InpMinLotCeilPct", "2", "When the risk is less than the smallest lot risks, the smallest lot is used only if it risks at most 2% of the balance; otherwise the trade is skipped."],
  ["Largest spread to open at, $", "InpMaxSpread", "0.60", "No trade when the spread is wider than $0.60."],
  ["Most EA trades open at once", "InpMaxTrades", "2", "At most 2 EA trades open (1 on a netting account)."],
  ["Most EA trades a day (UTC)", "InpMaxTradesDay", "3", "At most 3 EA trades a day; the count starts again at 00:00 UTC."],
  ["Daily stop, % of the balance", "InpDailyStopPct", "3", "No new trades for the rest of the day (UTC) once today's closed losses reach 3% of the balance."],
  ["Magic number of the EA's trades", "InpMagic", "26120101", "How the EA knows its own trades. Leave it as it is."],
  ["Most slippage, points", "InpSlippage", "30", "How far the fill may be from the price when it opens a trade."],
  ["Telegram (optional)"],
  ["Telegram bot token", "InpTgToken", "blank (off)", "Your own bot's token, to get the full signals in Telegram too. Also add https://api.telegram.org under Tools › Options › Expert Advisors › Allow WebRequest."],
  ["Telegram chat id", "InpTgChat", "blank", "The chat the bot messages."],
  ["Log"],
  ["Signal log in the Common\\Files folder", "InpCsv", "GoldZoneSignals.csv", "Every signal and its result, in MT5's Common\\Files folder. Blank turns it off."],
];

// What each push means: [what, the push with Auto trade off, what to do, the push with Auto trade on, what the EA did]
const EA_PUSHES = [
  ["A signal", "EA: Gold buy now @ 4180.50-4170.50, SL 4168.50, TP open. H1 RBR + M15 bullish engulfing",
    "Buy at the market (inside the range), SL 4168.50, no TP: the next pushes say when to take profit.",
    "Opened BUY 0.01 @4180.62 SL 4168.50 TP 4205.50 (GZS 1796131800)",
    "After the same signal push: the EA opened the trade. Nothing to do."],
  ["Close half", "Gold BUY @4180.50: +120 pips, close half, move SL to 4180.50",
    "Close half your lot and move your SL to your entry. With 0.01 lot, just move the SL.",
    "BUY @4180.62: Closed half, SL to entry",
    'Done by the EA. With the smallest lot there\'s no half to close: the push says "SL moved to entry".'],
  ["Close all", "Gold BUY @4180.50: +250 pips, close all", "Close what's left.",
    "BUY @4180.62: TP hit +249 pips", "The TP at +$25 closed it."],
  ["SL hit", "Gold BUY @4180.50: SL hit (-120 pips)", "The signal lost. If your SL was set, MT5 has closed it already.",
    "BUY @4180.62: SL hit -121 pips", "The SL closed it at a loss."],
  ["Stopped at entry", "Gold BUY @4180.50: stopped at entry, +60 pips banked",
    "After the half close, price came back to the entry: the rest closes with no loss.",
    "BUY @4180.62: Stopped at entry", "The SL at the entry closed the rest."],
  ["Close now at 17:00 UTC", "Gold BUY @4180.50: close now at +35 pips (17:00 UTC)",
    "Close it now, whatever it shows: the day's session is over.",
    "BUY @4180.62: Closed at 17:00 UTC: +34 pips", "The EA closed what was left."],
];

// "Not traded: <reason>" (Auto trade on): the signal was still pushed, but the EA didn't trade it
const EA_SKIPS = [
  ["Algo Trading is off in MT5 (the toolbar button)", "Turn on MT5's Algo Trading button."],
  ['"Allow Algo Trading" is off in the EA\'s settings', "Right-click the chart › Expert Advisors › Properties › Common, and tick it."],
  ["spread $0.85 > $0.60", "The spread was wider than $0.60, often around news."],
  ["2 EA trades open already (most 2)", "The open-trades limit; on a netting account it's 1 (\"a trade is already open on XAUUSD\")."],
  ["3 EA trades today already (most 3)", "The day's limit; it starts again at 00:00 UTC."],
  ["daily stop: today's P/L is $-31.20, the stop is $-30.00 (3% of the balance)", "Today's closed losses reached 3%: no new trades until 00:00 UTC."],
  ["0.01 lot risks $12.00 (2.4%), over the 2% limit", "The balance is too small for even the smallest lot at these limits."],
  ["the price is already past the SL", "Price moved too fast before the trade could open."],
  ["no price from the broker", "MT5 had no price for gold right then, often a lost connection."],
  ["the smallest lot, 0.10, is over the max lot 0.05", "Your broker's smallest lot is bigger than the Largest lot input: raise the input or use another account."],
  ["check the Auto trade inputs: the max lot must be above 0", "An Auto trade input is out of range: fix it in the EA's Inputs tab."],
  ["the order failed: <the broker's reason> (<its code>)", "The broker refused the order, for example because the market is closed or the margin is too low."],
];

let lastEaGuideKey = "";

function eaGuideHtml() {
  const inputs = EA_INPUTS.map((row) => row.length === 1
    ? `<tr class="grp"><td colspan="3">${esc(row[0])}</td></tr>`
    : `<tr><td><b>${esc(row[0])}</b><code>${esc(row[1])}</code></td><td class="num">${esc(row[2])}</td><td>${esc(row[3])}</td></tr>`).join("");
  const pushes = EA_PUSHES.map(([what, off, todo, on, did]) => `<div class="push"><h4>${what}</h4>
      <div class="two"><div><span class="label">Auto trade off</span><div class="pushtext">${esc(off)}</div><p>${esc(todo)}</p></div>
        <div><span class="label">Auto trade on</span><div class="pushtext">${esc(on)}</div><p>${esc(did)}</p></div></div></div>`).join("");
  const skips = EA_SKIPS.map(([why, meaning]) => `<li><span class="pushtext inline">Not traded: ${esc(why)}</span> ${esc(meaning)}</li>`).join("");
  return `
    <p>GoldZoneSignals is an MT5 Expert Advisor (EA) built from the group's own written reasons for its trades. It runs in MetaTrader 5
      on this PC, pushes its signals to the MT5 app on your phone, and can trade them with its <b>Auto trade</b> button. Its signals are
      its own, not the group's: the group's signals stay in Gold Signals.</p>

    <h3>1. What the strategy is</h3>
    <p><b>What it trades.</b> Gold, on the chart it's attached to (XAUUSD M15). It gives signals only at <b>12:00–15:30 UTC</b>,
      Monday to Friday: the New York open, when the group posts too.</p>
    <p><b>Zones.</b> A <b>demand zone</b> is where price paused and then rallied: Rally-Base-Rally or Drop-Base-Rally. A <b>supply zone</b>
      is where it paused and then dropped: Drop-Base-Drop or Rally-Base-Drop. The EA finds zones on <b>M30, H1 and H4</b>. A zone that
      price closes through <b>flips</b> once: support becomes resistance (SBR), resistance becomes support (RBS).</p>
    <p><b>The trigger.</b> Price comes back into a zone, then a <b>15-minute engulfing or rejection-wick candle</b> confirms it, in the
      direction of the <b>H1 market structure</b>. An engulfing candle's body covers the body of the candle before it; a rejection wick is a
      long tail where price was pushed back out of the zone. The structure is the way H1 last broke a swing high or low: up for buys,
      down for sells.</p>
    <p><b>The signal,</b> in the group's format: an entry range <b>$10</b> wide from the current price, the SL <b>$2</b> beyond it (so
      <b>$12</b> from the entry), "TP: Open", and the reason in one line. At most <b>3 a day, 2 running, 30 minutes apart</b>.</p>
    <div class="quote">Gold buy now @ 4180.50-4170.50

SL: 4168.50
TP: Open

** entry slowly
** manage your risk

Why: H1 Rally-Base-Rally demand 4165.20-4172.80 retested, bullish engulfing on M15, H1 structure bullish.
(EA signal, not from the group)</div>
    <p><b>Exits.</b> Close half at <b>+$12</b> (+120 pips) and move the SL to the entry; close all at <b>+$25</b> (+250 pips); close
      whatever is left at <b>17:00 UTC</b>. Like the group, the EA counts 1 pip as $0.10.</p>
    <p><b>Auto trade.</b></p>
    <ul>
      <li><b>Off</b> (how it starts): signals only. Nothing is traded.</li>
      <li><b>On:</b> each new signal that passes the checks below is traded on the MT5 account the EA runs on: at the market, with the
        signal's SL and a TP at +$25. At +$12 it closes half and moves the SL to the entry (with the smallest lot, 0.01, there's no
        half to close, so only the SL moves). At 17:00 UTC it closes what's left.</li>
      <li>Turning it <b>off</b> stops new trades and deletes any pending order the EA placed. Trades it already opened are managed
        to the end (the half close, the SL move and the 17:00 close), ${MANAGED}.</li>
      <li>On a <b>live (REAL) account</b>, the first time you turn it on, MT5 asks you to confirm, naming the account. A Yes is remembered
        for that account; No leaves Auto trade off, and it asks again next time. A demo account doesn't ask.</li>
      <li>If MT5 restarts, nothing is closed: the EA finds its trades again, and the switch comes back as it was.</li>
    </ul>
    <p><b>Its limits</b> are EA inputs; these are the defaults. They're checked before every trade. A failed check skips the trade and
      pushes why; the signal itself is still pushed.</p>
    ${autoLimitsList()}
    <p><b>The lot</b> is the balance × the risk ÷ the $12 to the SL, rounded down to the broker's lot step, and never above the max
      lot. For example, <b>$1,000 at 1% risk is 0.01 lot, about $12 at risk</b>: 1% is $10, less than the smallest lot (0.01) risks,
      so the smallest lot is used, because its $12 is 1.2% of the balance, under the 2% ceiling. At $5,000, 1% is $50: 0.04 lot,
      $48 at risk. (On the usual 100-ounce gold contract; the EA asks MT5 for your broker's own numbers.)</p>
    <p><b>How it tested.</b> Replayed on real gold prices over Sep 2025–Nov 2026, it gave <b>75 signals</b>: <b>45% won</b>, and
      together they lost <b>−1,235 pips (about −$124 at 0.01 lot)</b>. It agreed with the group's calls only at chance level.
      <b>It's not a proven strategy</b>: using it on a live account is your choice. The full findings are in the Gold Signals folder,
      in <code>docs/superpowers/specs/2026-12-01-checkpoint2-findings.md</code>.</p>

    <h3>2. Set it up, step by step</h3>
    <ol>
      <li><b>Phone.</b> Install <b>MetaTrader 5</b> from the App Store or Google Play, and log into your account. Find your
        <b>MetaQuotes ID</b>: Settings › Messages, or "Chat and Messages", depending on the app's version.</li>
      <li><b>Desktop MT5.</b> Log into the account the EA should trade (a demo account is safest to start). Then Tools › Options ›
        Notifications: tick "Enable Push Notifications", paste the ID, press <b>Test</b>, and check the phone.</li>
      <li><b>Install the EA</b> with the button below. It first gets the newest version from GitHub (when Gold Signals was set up
        from GitHub), so the same button, which then reads <b>Update the EA in MT5</b>, also updates it later. The EA
        page says whether MT5 has this version, and has <b>Remove</b> too. To do it by hand instead: in MT5, File › Open Data Folder, then copy
        <code>GoldZoneSignals.mq5</code> and the <code>GoldZoneSignals</code> folder from Gold Signals' <code>mql5</code> folder into
        <code>MQL5\\Experts</code>. Open the .mq5 in MetaEditor and press F7 to compile it.
        <div class="btns">${eaInstallButton()}</div>
        ${eaInstallNote ? `<div class="hint note">${esc(eaInstallNote)}</div>` : ""}</li>
      <li><b>Open a chart.</b> File › New Chart › XAUUSD, then <b>M15</b>. Some brokers name it XAUUSD.m, XAUUSDm, GOLD and so on.</li>
      <li><b>Attach the EA.</b> Navigator (Ctrl+N) › Expert Advisors › <b>GoldZoneSignals</b>, dragged onto the chart. In the window
        that opens: the <b>Common</b> tab's "Allow Algo Trading" (only needed for Auto trade), the <b>Inputs</b> tab (the defaults are
        fine; see part 3), then OK. The EA's icon in the chart's top-right corner shows it's running, and its panel with the
        <b>Auto trade</b> button is in the top-left corner.</li>
      <li><b>Check the phone</b> for "GoldZoneSignals is running on … Auto trade OFF".</li>
      <li><b>Auto trade (optional).</b> Turn on MT5's <b>Algo Trading</b> button on the toolbar, then click the panel's
        <b>Auto trade: OFF</b> button so it turns green and says ON. On a live account, say Yes when MT5 asks.</li>
      <li><b>Keep it running:</b> the PC on, MT5 open, the chart open, and Windows set not to sleep (Settings › System › Power &amp;
        sleep). Gold Signals doesn't need to be running for the pushes or the trades. Use <b>one PC</b> only (see part 5).</li>
    </ol>

    <h3>3. The settings</h3>
    <p>The EA's inputs that matter, as MT5's <b>Inputs</b> tab shows them (with each input's name under it). The defaults are fine to
      start. The other inputs (zone and trigger details, drawing, the Strategy Tester's time zone) are best left as they are.</p>
    <table class="ea-table"><thead><tr><th>Setting</th><th>Default</th><th>What it does</th></tr></thead><tbody>${inputs}</tbody></table>

    <h3>4. What each push means</h3>
    <p>Each push is short: MT5 allows 255 characters. These examples are for a BUY at 4180.50; a SELL reads the same way. With Auto trade
      off, they tell you what to do; with it on, they say what the EA did. The first push, when the EA starts, is
      <span class="pushtext inline">GoldZoneSignals is running on 87654321 MetaQuotes-Demo (DEMO), Auto trade OFF</span>.</p>
    ${pushes}
    <div class="push"><h4>Skipped (Auto trade on)</h4>
      <p>The signal is pushed as usual, then a second push says why the EA didn't trade it:</p>
      <ul>${skips}</ul>
      <p>And if an open trade needs a step but MT5 won't let the EA trade, it pushes
        <span class="pushtext inline">Can't manage BUY @4180.62: Algo Trading is off in MT5</span>: turn it back on. On a holiday,
        the 17:00 close says it can't close yet and keeps trying until it can.</p></div>

    <h3>5. Troubleshooting</h3>
    <ul>
      <li><b>No pushes at all:</b> no MetaQuotes ID, or push notifications are off (Tools › Options › Notifications, then <b>Test</b>);
        the EA isn't on a chart, or MT5 is closed (or the PC is asleep); it's outside 12:00–15:30 UTC, or a weekend; the market is
        closed; or the phone's notifications are off for MetaTrader 5.</li>
      <li><b>No signal all evening:</b> that's normal. In testing, only about 1 weekday in 5 had a signal. The EA only looks
        12:00–15:30 UTC (the panel shows those hours in this PC's time too), and only when a 15-minute engulfing or rejection-wick
        candle closes at a zone, in the direction of the H1 structure. The panel's <b>Last check</b> line says why the last candle
        gave no signal, and MT5's Experts tab (Ctrl+T › Experts) lists every check of the session.</li>
      <li><b>Auto trade is on, but nothing trades:</b> MT5's <b>Algo Trading</b> button is off (the panel says so); "Allow Algo
        Trading" is unticked in the EA's settings (right-click the chart › Expert Advisors › Properties › Common); a limit was reached
        (the "Not traded" push says which); or the spread was too wide.</li>
      <li><b>Signals at odd times:</b> the computer's clock or time zone is wrong. Set both automatically in Windows' date and time
        settings.</li>
      <li><b>Two pushes for every signal:</b> the EA is on two charts, or on two PCs. The same EA on two charts of one MT5 pushes each
        signal twice but trades it only once.</li>
      <li><b>Run the EA on one PC, in one MT5, only.</b> Two MT5s logged into the same account (for example this PC and an MQL5 VPS)
        would both trade every signal.</li>
      <li><b>Gold Signals says the EA isn't on a chart:</b> MT5 or the chart is closed, the EA was removed, or
        MT5 isn't logged into an account (the EA writes no status then). While it runs, the EA tells Gold Signals it's there
        every 10 seconds.</li>
    </ul>`;
}

function renderEaGuide(force = false) {
  const z = S.zone_ea;
  const key = JSON.stringify([z && [z.problem, z.account, z.demo, z.auto, z.algo, z.fresh, z.installed], eaInstalling, eaInstallNote]);
  if (!force && key === lastEaGuideKey) return;
  lastEaGuideKey = key;
  const scroll = $("ea-guide-scroll") ? $("ea-guide-scroll").scrollTop : 0; // re-drawing keeps the reader's place
  $("sheet").innerHTML = `${head("GoldZoneSignals guide")}
    <div class="ea-status ${z && !z.problem && !eaAlgoOff() ? "ok" : ""}">${eaStatusText()}</div>
    <div class="scroll ea-guide selectable" id="ea-guide-scroll">${eaGuideHtml()}</div>
    <div class="row"><a data-action="back-to-guide">‹ Getting started</a><button class="btn primary" data-action="close">Close</button></div>`;
  if (scroll) $("ea-guide-scroll").scrollTop = scroll;
}

/* setup */

function setupHtml(error = "") {
  const order = ["keys", "phone", "code", "group"];
  const idx = setupStep === "password" ? 2 : setupStep === "done" ? 4 : order.indexOf(setupStep);
  const bar = `<div class="steps">${order.map((_, i) => `<span class="${i <= idx ? "on" : ""}"></span>`).join("")}</div>`;
  const err = `<div class="error">${esc(error)}</div>`;
  const dis = busy ? "disabled" : "";
  const primary = (step, label) => `<button class="btn primary" data-setup="${step}" ${dis}>${busy ? "Working…" : label}</button>`;
  const steps = {
    keys: `<p>Gold Signals reads the group through your own Telegram account. First it needs two keys from Telegram (free):
        open <a data-url="https://my.telegram.org">my.telegram.org</a>, log in, choose <b>API development tools</b>, create an app (any name), and copy the two values here.</p>
      <div class="field"><label>api_id</label><input id="f1" placeholder="1234567" inputmode="numeric"></div>
      <div class="field"><label>api_hash</label><input id="f2" placeholder="32 letters and digits"></div>${err}
      <div class="btns">${primary("keys", "Next")}</div>`,
    phone: `<p>Your Telegram phone number, with the country code. Telegram will send you a login code.</p>
      <div class="field"><label>Phone number</label><input id="f1" placeholder="+63 917 123 4567"></div>${err}
      <div class="btns">${primary("phone", "Send code")}</div>
      <div class="links"><a data-setup-go="keys">Change the api keys</a></div>`,
    code: `<p>Enter the code Telegram just sent you (in the Telegram app, from "Telegram").</p>
      <div class="field"><label>Login code</label><input id="f1" placeholder="12345" inputmode="numeric"></div>${err}
      <div class="btns">${primary("code", "Sign in")}</div>
      <div class="links"><a data-setup-go="phone">Send a new code / change number</a></div>`,
    password: `<p>Your account has 2-step verification. Enter your Telegram password.</p>
      <div class="field"><label>Password</label><input id="f1" type="password"></div>${err}
      <div class="btns">${primary("password", "Sign in")}</div>`,
    group: `<p>Which group should Gold Signals read?</p>
      <div class="field"><input id="f1" placeholder="Search your groups"></div>${err}
      <div id="group-list" class="scroll" style="max-height:300px">${groups.length ? "" : '<div class="empty">Loading your groups…</div>'}</div>
      <div class="links"><a data-setup-go="phone">Sign in again</a><a data-setup-go="keys">Change the api keys</a></div>`,
    done: `<p>All set. Gold Signals is now reading your group in the background. The first time, it saves the group's whole history before it's fully caught up (the status shows the progress); new signals still appear right away with a notification.</p>
      <div class="btns"><button class="btn primary" data-action="close">Done</button></div>`,
  };
  return `${head("Set up Telegram")}${bar}${steps[setupStep]}`;
}

function renderGroups(filter = "") {
  const list = $("group-list");
  if (!list) return;
  const f = filter.trim().toLowerCase();
  const shown = groups.filter((g) => g.name.toLowerCase().includes(f));
  list.innerHTML = shown.length
    ? shown.map((g) => `<button class="group-option" data-group="${g.id}" ${busy ? "disabled" : ""}><span>${esc(g.name)}</span><span class="hint">Choose ›</span></button>`).join("")
    : '<div class="empty">No groups match.</div>';
}

function renderSetupKeep(error) {
  $("sheet").innerHTML = setupHtml(error);
}

async function renderSetup(error = "") {
  renderSetupKeep(error);
  const first = $("f1");
  if (first) first.focus();
  if (setupStep === "group" && !groups.length) {
    let r;
    try {
      r = await api.setup_groups();
    } catch (e) {
      r = { ok: false, error: String(e) };
    }
    if (!r.ok) {
      if (r.needs_login) setupStep = "phone";
      return renderSetupKeep(r.error);
    }
    groups = r.groups;
  }
  if (setupStep === "group") renderGroups($("f1") ? $("f1").value : "");
}

async function runSetupStep(step) {
  if (busy) return;
  const v1 = $("f1") ? $("f1").value : "";
  const v2 = $("f2") ? $("f2").value : "";
  busy = true;
  renderSetupKeep("");
  let r;
  try {
    if (step === "keys") r = await api.setup_save_keys(v1, v2);
    if (step === "phone") r = await api.setup_send_code(v1);
    if (step === "code") r = await api.setup_sign_in(v1);
    if (step === "password") r = await api.setup_password(v1);
  } catch (e) {
    r = { ok: false, error: String(e) };
  } finally {
    busy = false;
  }
  if (r.needs_password) { setupStep = "password"; return renderSetup(); }
  if (!r.ok) {
    renderSetupKeep(r.error || "Something went wrong.");
    if ($("f1")) $("f1").value = v1;
    if ($("f2")) $("f2").value = v2;
    return;
  }
  setupStep = { keys: "phone", phone: "code", code: "group", password: "group" }[step];
  groups = [];
  renderSetup();
}

/* ---------- events ---------- */

document.addEventListener("click", async (e) => {
  const t = e.target.closest("button, a, .alert-card");
  if (!t || !api || t.disabled) return;
  if (t.dataset.id && t.classList.contains("item")) {
    selected = Number(t.dataset.id);
    fillResult = "";
    takenNote = "";
    await api.mark_seen(selected);
    lastListKey = "";
    return refresh();
  }
  if (t.dataset.copy !== undefined) {
    const r = await api.copy(t.dataset.copy);
    if (r.ok) {
      copied[t.dataset.key] = Date.now();
      await api.mark_seen(selected);
      renderDetail(true);
      setTimeout(() => renderDetail(true), 1600);
    }
    return;
  }
  if (sheet === "messages" && (await messagesClick(t)) !== false) return;
  if (sheet === "results" && (await resultsClick(t)) !== false) return;
  if (sheet === "ea" && (await eaClick(t)) !== false) return;
  if ((sheet === "eas" || sheet === "ea-group") && (await easClick(t)) !== false) return;
  if (t.dataset.url) return api.open_url(t.dataset.url);
  if (t.dataset.guide) return guideAction(t.dataset.guide);
  if (t.dataset.setup) return runSetupStep(t.dataset.setup);
  if (t.dataset.setupGo) { setupStep = t.dataset.setupGo; groups = []; return renderSetup(); }
  if (t.dataset.group) {
    busy = true;
    renderGroups($("f1") ? $("f1").value : "");
    let r;
    try {
      r = await api.setup_choose_group(Number(t.dataset.group));
    } catch (err) {
      r = { ok: false, error: String(err) };
    } finally {
      busy = false;
    }
    if (!r.ok) return renderSetupKeep(r.error);
    setupStep = "done";
    renderSetupKeep("");
    return refresh();
  }
  if (t.dataset.mode) {
    const r = await api.set_mode(t.dataset.mode);
    selected = null;
    lastListKey = lastDetailKey = "";
    await refresh();
    return renderSettings(r.ok ? "" : r.error);
  }
  switch (t.dataset.action || t.id) {
    case "close": return closeSheet();
    case "open-ask": return openSheet("ask");
    case "open-groups": return openSheet("groups");
    case "open-trades": return openSheet("trades");
    case "trades-only": trd.only = t.dataset.gid; return renderTrades();
    case "view-group": return viewGroup(t.dataset.gid);
    case "add-group-open": return groupsPickerOpen();
    case "add-group-cancel": return groupsPickerCancel();
    case "add-group": {
      const r = await groupsAct(() => api.add_group(Number(t.dataset.gid), t.dataset.name || ""));
      if (r.ok) { gr.adding = false; asked.turns = []; closeSheet(); }
      return;
    }
    case "stop-group": return groupsAct(() => api.stop_group(t.dataset.gid));
    case "ask-send": return askSend();
    case "ask-idea": return askSend(t.textContent);
    case "ask-clear": asked.turns = []; asked.error = ""; return renderAsk();
    case "open-messages": return openMessages();
    case "open-results": return openResults();
    case "open-ea": case "open-eas": return openEas();
    case "messages-banner": return openMessages(S.gemini && S.gemini.to_check ? "check" : "waiting");
    case "open-message": msg.from = sheet === "results" || sheet === "ea" ? sheet : null; return openMessages(null, Number(t.dataset.mid));
    case "save-gemini-key": {
      if (geminiBusy) return;
      const key = $("gemini-key").value.trim();
      if (!key) { geminiNote = "Paste your key from Google AI Studio first."; return renderSettings(); }
      geminiBusy = true;
      geminiNote = "Testing the key with a sample signal…";
      renderSettings();
      let r;
      try {
        r = await api.save_gemini_key(key);
      } catch (err) {
        r = { ok: false, error: String(err) };
      } finally {
        geminiBusy = false;
      }
      geminiNote = r.ok ? r.note : r.error;
      await refresh();
      return renderSettings();
    }
    case "remove-gemini-key": {
      await api.remove_gemini_key();
      geminiNote = "Removed. Messages the rules can't read will wait until you add a key again.";
      await refresh();
      return renderSettings();
    }
    case "open-guide": case "open-guide-link": return openSheet("guide");
    case "open-settings": geminiNote = ""; exportResult = null; backupResult = ""; if (!eaInstalling) eaInstallNote = ""; return openSheet("settings");
    case "ea-guide": return openSheet("ea-guide");
    case "back-to-guide": return openSheet("guide");
    case "ea-install": return installZoneEa(showEaInstall);
    case "practice-setup": case "setup": return openSheet("setup");
    case "order": return openSheet("order");
    case "confirm-order": {
      if (busy) return;
      const lots = $("order-lots").value;
      orderLots = lots;
      busy = true;
      t.disabled = true;
      t.textContent = "Placing…";
      let r;
      try {
        // send back exactly what was shown: Python refuses if the signal, account or price changed since
        r = await api.place_order(orderPrep.order.signal_id, lots, orderPrep.confirm);
      } catch (err) {
        r = { ok: false, error: String(err) };
      } finally {
        busy = false;
      }
      if (r.ok) {
        await api.mark_seen(orderPrep.order.signal_id);
        refresh();
        return renderOrder("", { ...r, lots: Number(r.volume ?? lots).toFixed(2) });
      }
      if (r.changed && r.prepared) orderPrep = r.prepared; // show the fresh order to review again
      else if (r.changed) orderPrep = { ok: false, error: r.error };
      return renderOrder(r.error);
    }
    case "not-taken": case "took-it": {
      const r = await api.set_signal_taken(selected, t.dataset.action === "took-it");
      takenNote = r.ok ? "" : r.error;
      await refresh();
      return renderDetail(true);
    }
    case "fill": {
      const r = await api.lot_for_fill(selected, $("fill-price").value);
      fillResult = r.ok ? `${r.lots.toFixed(2)} lots risks ${money(r.risk_amount)} (${pct(r.risk_pct)})${r.fits ? "" : ", over your limit"}` : r.error;
      $("fill-result").textContent = fillResult;
      return;
    }
    case "risk-up": case "risk-down": {
      const step = t.dataset.action === "risk-up" ? 0.1 : -0.1;
      const next = Math.round((S.settings.risk_pct + step) * 10) / 10;
      const r = await api.set_risk(next);
      await refresh();
      return renderSettings(r.ok ? "" : r.error);
    }
    case "save-balance": {
      const r = await api.set_balance($("balance").value);
      await refresh();
      return renderSettings(r.ok ? "" : r.error);
    }
    case "save-max-lot": {
      const r = await api.set_max_lot($("max-lot").value);
      await refresh();
      return renderSettings(r.ok ? "" : r.error);
    }
    case "alert-close": return closeAlert(t.closest(".alert-card"));
    case "alert-open": return openAlert(t);
    case "test-alert": await api.test_alert(); return refresh();
    case "toggle-alert-sound": {
      await api.set_alert_sound(!S.settings.alert_sound);
      await refresh();
      return renderSettings();
    }
    case "toggle-front": {
      await api.set_bring_to_front(!S.settings.bring_to_front);
      await refresh();
      return renderSettings();
    }
    case "toggle-open-tp": {
      await api.set_open_tp_target(!S.settings.open_tp_target);
      await refresh();
      return renderSettings();
    }
    case "toggle-startup": {
      const r = await api.set_start_with_windows(!S.start_with_windows);
      await refresh();
      return renderSettings(r.ok ? "" : r.error);
    }
    case "export": {
      exportResult = await api.export_ea();
      return renderSettings();
    }
    case "open-exports": return api.open_exports();
    case "save-backup-dir": {
      const r = await api.set_backup_dir($("backup-dir").value);
      backupResult = r.ok ? "Backup folder saved." : "";
      await refresh();
      return renderSettings(r.ok ? "" : r.error);
    }
    case "backup-now": {
      if (busy) return;
      busy = true;
      t.disabled = true;
      t.textContent = "Backing up…";
      let r;
      try {
        r = await api.backup_now();
      } finally {
        busy = false;
      }
      backupResult = r.ok ? `Backed up to ${r.path}` : "";
      await refresh();
      return renderSettings(r.ok ? "" : r.error);
    }
    case "open-backups": {
      const r = await api.open_backups();
      return r.ok ? undefined : renderSettings(r.error);
    }
    case "practice-send": return sendPractice();
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && sheet) return closeSheet();
  if (e.key === "Enter" && sheet === "setup" && e.target.tagName === "INPUT" && setupStep !== "group") {
    const primary = document.querySelector("[data-setup]");
    if (primary) primary.click();
  }
  if (e.key === "Enter" && e.target.id === "ask-q") askSend();
  if (e.key === "Enter" && e.target.id === "fill-price") document.querySelector('[data-action="fill"]').click();
  if (e.key === "Enter" && e.target.id === "gemini-key") document.querySelector('[data-action="save-gemini-key"]').click();
  if (e.key === "Enter" && e.ctrlKey && e.target.id === "practice-text") sendPractice();
});
document.addEventListener("input", (e) => {
  if (e.target.id === "f1" && setupStep === "group") renderGroups(e.target.value);
  if (e.target.id === "groups-filter") { gr.focus = true; renderGroupsSheet(); }
  if (e.target.id === "msg-q") {
    msg.query = e.target.value;
    clearTimeout(msgSearchTimer);
    msgSearchTimer = setTimeout(async () => {
      await loadMessages();
      const box = $("msg-q");
      const at = box ? box.selectionStart : null;
      renderMessages();
      const again = $("msg-q");
      if (again) { again.focus(); if (at != null) again.setSelectionRange(at, at); }
    }, 250);
  }
  if (e.target.id === "order-lots") {
    orderLots = e.target.value;
    const b = $("confirm-order-btn");
    if (b) b.textContent = orderButtonLabel();
  }
});
$("overlay").addEventListener("click", (e) => { if (e.target.id === "overlay") closeSheet(); });
document.addEventListener("change", async (e) => {
  if (e.target.dataset.action === "group-auto") {
    await groupsAct(() => api.set_group_auto(e.target.dataset.gid, e.target.checked));
    return;
  }
  if (e.target.dataset.action === "guide-dismiss") {
    await api.set_guide_dismissed(e.target.checked);
    await refresh();
  }
});

const PRACTICE_RESULT = {
  signal: "Read as a signal ✓",
  followup: "Read as an update ✓",
  ignored: "Chatter: the app would stay quiet.",
  unreadable: "Gemini read it, but its reading doesn't add up: it's under Messages to check.",
  waiting: "The rules couldn't read it and Gemini couldn't answer, so it's waiting (see Messages).",
};
async function sendPractice() {
  const text = $("practice-text").value.trim();
  if (!text) return;
  const r = await api.practice_post(text);
  $("practice-result").textContent = r.ok ? PRACTICE_RESULT[r.kind] : r.error;
  if (r.ok && (r.kind === "signal" || r.kind === "followup")) $("practice-text").value = "";
  refresh();
}

/* ---------- loop ---------- */

async function refresh() {
  try {
    S = await api.state();
  } catch (err) {
    return;
  }
  if (S.select != null) { selected = S.select; autoSelected.add(S.select); } // the user clicked a notification
  (S.alerts || []).forEach(showAlert); // new signals since the last look, each handed over once
  const newest = S.signals[0];
  // A new signal opens by itself only once, and only if nothing is open yet or "bring to front" is on:
  // never switch away from a signal the user picked.
  if (newest && newest.is_new && !autoSelected.has(newest.id) && (selected === null || S.settings.bring_to_front)) {
    selected = newest.id;
    autoSelected.add(newest.id);
  }
  if (selected !== null && !S.signals.some((s) => s.id === selected)) selected = null;
  if (selected === null && S.signals.length) selected = S.signals[0].id;
  renderLeft();
  await renderDetail();
  if (S.show_message != null) openMessages(S.show_message ? null : "waiting", S.show_message || null); // a toast was clicked
  if (sheet === "guide") renderGuide();
  if (sheet === "ea-guide") renderEaGuide();
  if (sheet === "eas") renderEas();
  if (sheet === "ea-group") renderEaGroup();
}

async function start() {
  if (api) return;
  api = window.pywebview.api;
  await refresh();
  setInterval(refresh, 1500);
  if (window.__openSheet === "messages") return openMessages(); // dev previews
  if (window.__openSheet === "results") return openResults();
  if (window.__openSheet === "ea") return openEa();
  if (window.__openSheet === "eas") return openEas();
  if (window.__openSheet) return openSheet(window.__openSheet);
  const g = S.guide;
  if (g && !g.dismissed && (!g.balance_set || !g.telegram_ready)) openSheet("guide"); // first steps not done yet
}
window.addEventListener("pywebviewready", start);
if (window.pywebview && window.pywebview.api) start();
