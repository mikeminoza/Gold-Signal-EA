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
let sheet = null; // "review" | "settings" | "setup" | "order" | null
let setupStep = "keys";
let groups = [];
let busy = false; // a setup / order call is running
let lastListKey = "";
let lastDetailKey = "";
let lastReviewKey = "";
let fillResult = "";
let exportResult = null;
let backupResult = "";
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
  const cls = ["item", s.id === selected ? "sel" : "", s.status !== "open" ? "done" : ""].join(" ");
  const lot = s.lot ? `<span><b>${s.lot.lots.toFixed(2)}</b> lots</span>` : "";
  const note = STATE_NOTE[s.status] ? `<div class="fu" style="color:var(--muted)">${STATE_NOTE[s.status]}</div>` : "";
  const placed = s.orders && s.orders.length ? '<span class="pill grey">PLACED</span>' : "";
  return `<button class="${cls}" data-id="${s.id}">
    <div class="row"><div><span class="pill ${s.direction}">${s.direction.toUpperCase()}</span><span class="sym">XAUUSD</span>
      ${s.is_new ? '<span class="pill new">NEW</span>' : ""} ${placed}</div><span class="time num">${fmtTime(s.posted_at)}</span></div>
    <div class="entry num">${entryText(s)}</div>
    <div class="meta num"><span>SL <b>${price(s.sl)}</b></span><span>TP <b>${esc(tpText(s))}</b></span>${lot}</div>
    ${s.latest_update ? `<div class="fu num">${esc(s.latest_update.text)} · ${fmtTime(s.latest_update.at)}</div>` : ""}${note}
  </button>`;
}

function renderLeft() {
  $("status").innerHTML = statusPill();
  $("practice").classList.toggle("hidden", S.mode !== "practice");
  const n = S.reviews_pending;
  $("review-banner").classList.toggle("hidden", n === 0);
  $("review-banner-text").textContent = `${plural(n, "message")} to review`;
  const t = S.today;
  $("today").innerHTML = `<div class="label">Today</div><div class="big num">${plural(t.signals, "signal")}</div>
    <div class="sub num">${plural(t.updates, "update")}${t.last_message_at ? ` · last message ${fmtTime(t.last_message_at)}` : ""}</div>`;
  const key = JSON.stringify([S.signals.map((s) => [s.id, s.is_new, s.status, s.lot, s.latest_update, s.orders.length]), selected]);
  if (key !== lastListKey) {
    lastListKey = key;
    $("list").innerHTML = S.signals.length
      ? S.signals.map(itemHtml).join("")
      : `<div class="empty">${S.mode === "practice" ? "No signals yet.<br>Paste a message above to try the app." : "No signals yet.<br>They'll appear here as the group posts them."}</div>`;
  }
  const st = S.settings;
  $("settings-summary").textContent = `Risk ${pct(st.risk_pct)} · balance ${st.balance != null ? money(st.balance) : "not set"} · MT5 ${mt5Short()}`;
  $("open-review").innerHTML = `Review${n ? `<span class="count">${n}</span>` : ""}`;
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
  if (d.status !== "open") return "";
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
  const m = S.mt5 || {};
  const label = `Place ${d.direction.toUpperCase()} in MT5`;
  const why = d.status !== "open" ? "This signal has ended." : m.state !== "ready" ? (m.detail || "MT5 isn't ready.") : !d.lot ? "Set your balance in Settings first." : "";
  const placed = (d.orders || []).map((o) => `<span class="placed num">✓ Placed #${o.ticket} · ${o.lots.toFixed(2)} lots at ${price(o.price)}</span>`).join("");
  return `<div class="actions"><button class="btn ${d.direction === "buy" ? "buy-btn" : "sell-btn"}" data-action="order" ${why ? `disabled title="${esc(why)}"` : ""}>${label}</button>
    ${why && d.status === "open" ? `<span class="hint">${esc(why)}</span>` : ""}${placed}</div>`;
}

function detailHtml(d) {
  const sl = d.current_sl;
  const slMoved = sl.breakeven || sl.value !== d.sl;
  const slValue = sl.breakeven ? null : sl.value;
  const lot = d.lot;
  const firstTp = d.tps.length ? d.tps[0] : null;
  const moreTps = d.tps.slice(1).map((tp, i) => copyButton(`tp${i + 1}`, price(tp), price(tp))).join("");
  const late = d.status === "open" && (Date.now() - new Date(d.posted_at).getTime()) / 60000 > (S.settings.late_after_minutes ?? 5);
  return `
    <div class="dhead"><span class="pill ${d.direction}" style="font-size:12px;padding:3px 10px">${d.direction.toUpperCase()} · XAUUSD</span>
      ${late ? `<span class="pill grey">LATE · ${ago(d.posted_at)}</span>` : ""}
      <span class="subtitle num">Group signal · ${fmtTime(d.posted_at)} · ${d.market ? 'market order ("now")' : "pending order"}${d.edited ? " · edited" : ""}</span></div>
    <div class="hero num">${entryText(d)}</div>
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
    ${lot && !lot.fits ? `<div class="warn">⚠ Even ${lot.lots.toFixed(2)} lots risks ${money(lot.risk_amount)} (${pct(lot.risk_pct)}), over your ${pct(S.settings.risk_pct)} limit.</div>` : ""}
    ${actions(d)}
    <div class="fillcalc num">Filled at a different price?<input id="fill-price" placeholder="e.g. ${price(d.entry_high)}"><button class="chip" data-action="fill">Check risk</button><span id="fill-result">${esc(fillResult)}</span></div>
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
  lastReviewKey = "";
  $("overlay").classList.remove("hidden");
  if (name === "review") renderReview();
  if (name === "settings") renderSettings();
  if (name === "setup") {
    const st = S.setup;
    setupStep = !st.has_keys ? "keys" : !st.logged_in ? "phone" : "group";
    groups = [];
    renderSetup();
  }
  if (name === "order") openOrder();
  if (name === "guide") { guideNote = ""; renderGuide(true); }
}
function closeSheet() {
  if (busy) return;
  if (sheet === "setup" && setupStep !== "done") api.setup_cancel();
  sheet = null;
  $("overlay").classList.add("hidden");
  $("sheet").innerHTML = "";
}
const head = (title) => `<div class="row"><h2>${title}</h2><button class="close" data-action="close">✕</button></div>`;

async function renderReview() {
  const r = await api.reviews();
  const key = JSON.stringify(r);
  if (key === lastReviewKey) return;
  lastReviewKey = key;
  const pending = r.pending.map((x) => `<div class="rv">
      <div class="row"><span class="pill grey">GROUP MESSAGE</span><span class="time num">${fmtTime(x.posted_at)}</span></div>
      <div class="quote">${esc(x.text)}</div><span class="hint">What is it?</span>
      <div class="btns"><button class="btn" data-answer="signal" data-id="${x.id}">Signal</button>
        <button class="btn" data-answer="followup" data-id="${x.id}">Update</button>
        <button class="btn" data-answer="ignore" data-id="${x.id}">Not a trade</button></div></div>`).join("");
  const answered = r.answered.length
    ? `<div class="sect" style="margin-top:6px">Answered</div><div class="setlist">${r.answered
        .map((x) => `<div class="it"><span>“${esc(x.text.slice(0, 60))}${x.text.length > 60 ? "…" : ""}”</span><span class="v">${esc(x.label_name)}</span></div>`)
        .join("")}</div>`
    : "";
  $("sheet").innerHTML = `${head("Review")}
    <p>Messages the reader couldn't understand. Your answer teaches it.</p>
    <div class="scroll">${pending || '<div class="empty">Nothing to review. 👍</div>'}${answered}</div>`;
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
      </div>
      <p class="hint">Gold Signals never opens MT5 by itself and never trades without your confirmation. Open MT5 and log in to see live prices and place orders.</p>
      <div class="sect">New signals</div>
      <div class="setlist">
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
      <div class="it"><span>Take profit</span><b>${o.tp != null ? price(o.tp) : "none (TP open: follow the group)"}</b></div>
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
let lastGuideKey = "";

function guideSteps() {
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
    { done: S.reviews_pending === 0, title: "Answer review questions",
      body: "When the reader can't understand a group message, it asks you. Your answers teach it the group's style.",
      actions: [["review", S.reviews_pending ? `Review ${plural(S.reviews_pending, "message")}` : "Open Review"]] },
  ];
}

function renderGuide(force = false) {
  const steps = guideSteps();
  const key = JSON.stringify([steps.map((s) => [s.done, s.actions]), S.guide.dismissed, guideNote]);
  if (!force && key === lastGuideKey) return;
  lastGuideKey = key;
  const required = steps.filter((s) => !s.optional);
  const done = required.filter((s) => s.done).length;
  $("sheet").innerHTML = `${head("Getting started")}
    <p>${done === required.length ? "All set. Gold Signals is ready." : `${done} of ${required.length} steps done.`} You can come back here any time with the <b>Guide</b> button.</p>
    <div class="progressbar"><span style="width:${Math.round((done / required.length) * 100)}%"></span></div>
    ${guideNote ? `<div class="hint">${esc(guideNote)}</div>` : ""}
    <div class="scroll">${steps.map((s, i) => `<div class="guide-step ${s.done ? "done" : ""}">
        <div class="num">${s.done ? "✓" : i + 1}</div>
        <div><h3>${s.title}${s.optional ? ' <span class="pill grey">OPTIONAL</span>' : ""}${s.done ? ' <span class="pill buy">DONE</span>' : ""}</h3>
          <div class="body">${s.body}</div>
          ${s.actions.length ? `<div class="btns">${s.actions.map(([a, label]) => `<button class="btn" data-guide="${a}">${esc(label)}</button>`).join("")}</div>` : ""}
        </div></div>`).join("")}</div>
    <div class="row"><label class="check"><input type="checkbox" data-action="guide-dismiss" ${S.guide.dismissed ? "checked" : ""}> Don't open this guide at start</label>
      <button class="btn primary" data-action="close">Close</button></div>`;
}

async function guideAction(action) {
  guideNote = "";
  if (action === "settings") return openSheet("settings");
  if (action === "setup") return openSheet("setup");
  if (action === "review") return openSheet("review");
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
  renderGuide(true);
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
  const t = e.target.closest("button, a");
  if (!t || !api || t.disabled) return;
  if (t.dataset.id && t.classList.contains("item")) {
    selected = Number(t.dataset.id);
    fillResult = "";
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
  if (t.dataset.answer) {
    await api.answer_review(Number(t.dataset.id), t.dataset.answer);
    return refresh();
  }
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
    case "open-review": case "review-banner": return openSheet("review");
    case "open-guide": case "open-guide-link": return openSheet("guide");
    case "open-settings": exportResult = null; backupResult = ""; return openSheet("settings");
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
    case "toggle-front": {
      await api.set_bring_to_front(!S.settings.bring_to_front);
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
  if (e.key === "Enter" && e.target.id === "fill-price") document.querySelector('[data-action="fill"]').click();
  if (e.key === "Enter" && e.ctrlKey && e.target.id === "practice-text") sendPractice();
});
document.addEventListener("input", (e) => {
  if (e.target.id === "f1" && setupStep === "group") renderGroups(e.target.value);
  if (e.target.id === "order-lots") {
    orderLots = e.target.value;
    const b = $("confirm-order-btn");
    if (b) b.textContent = orderButtonLabel();
  }
});
$("overlay").addEventListener("click", (e) => { if (e.target.id === "overlay") closeSheet(); });
document.addEventListener("change", async (e) => {
  if (e.target.dataset.action === "guide-dismiss") {
    await api.set_guide_dismissed(e.target.checked);
    await refresh();
  }
});

const PRACTICE_RESULT = {
  signal: "Read as a signal ✓",
  followup: "Read as an update ✓",
  ignored: "Chatter: the app would stay quiet.",
  unreadable: "Couldn't read it, so it's in Review now.",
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
  if (sheet === "review") renderReview();
  if (sheet === "guide") renderGuide();
}

async function start() {
  if (api) return;
  api = window.pywebview.api;
  await refresh();
  setInterval(refresh, 1500);
  if (window.__openSheet) return openSheet(window.__openSheet); // dev previews
  const g = S.guide;
  if (g && !g.dismissed && (!g.balance_set || !g.telegram_ready)) openSheet("guide"); // first steps not done yet
}
window.addEventListener("pywebviewready", start);
if (window.pywebview && window.pywebview.api) start();
