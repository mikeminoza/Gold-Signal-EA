"use strict";
/* Gold Signals desktop window. Talks to Python through window.pywebview.api (see desktop/app.py: Bridge). */

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const price = (n) => (n == null ? "—" : Number(n).toFixed(2));
const money = (n) => "$" + Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const COPY_ICON = '<svg><use href="#i-copy"/></svg>';
const CHECK_ICON = '<svg><use href="#i-check"/></svg>';

let api = null;
let S = null; // last state from Python
let selected = null; // selected signal id
let sheet = null; // "review" | "settings" | "setup" | null
let setupStep = "keys";
let groups = [];
let lastListKey = "";
let lastDetailKey = "";
let lastReviewKey = "";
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
    case "connecting": return '<span class="dot pulse"></span>Connecting…';
    case "offline": return '<span class="dot pulse"></span>Offline · retrying';
    case "error": return '<span class="dot red"></span>Problem · open Settings';
    default: return '<span class="dot"></span>Not set up';
  }
}

function itemHtml(s) {
  const cls = ["item", s.id === selected ? "sel" : "", s.status !== "open" ? "done" : ""].join(" ");
  const lot = s.lot ? `<span><b>${s.lot.lots.toFixed(2)}</b> lots</span>` : "";
  const note = STATE_NOTE[s.status] ? `<div class="fu" style="color:var(--muted)">${STATE_NOTE[s.status]}</div>` : "";
  return `<button class="${cls}" data-id="${s.id}">
    <div class="row"><div><span class="pill ${s.direction}">${s.direction.toUpperCase()}</span><span class="sym">XAUUSD</span>
      ${s.is_new ? '<span class="pill new">NEW</span>' : ""}</div><span class="time num">${fmtTime(s.posted_at)}</span></div>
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
  const key = JSON.stringify([S.signals, selected]);
  if (key !== lastListKey) {
    lastListKey = key;
    $("list").innerHTML = S.signals.length
      ? S.signals.map(itemHtml).join("")
      : `<div class="empty">${S.mode === "practice" ? "No signals yet.<br>Paste a message above to try the app." : "No signals yet.<br>They'll appear here as the group posts them."}</div>`;
  }
  const st = S.settings;
  $("settings-summary").textContent = `Risk ${Number(st.risk_pct).toFixed(1)}% · balance ${st.balance != null ? money(st.balance) : "not set"}`;
  $("open-review").innerHTML = `Review${n ? `<span class="count">${n}</span>` : ""}`;
}

/* ---------- right column: the selected signal ---------- */

function copyButton(key, value, label = "Copy") {
  if (value == null) return `<button class="copy" disabled>${COPY_ICON}${label}</button>`;
  const done = copied[key] && Date.now() - copied[key] < 1500;
  return `<button class="copy ${done ? "done" : ""}" data-copy="${esc(value)}" data-key="${key}">${done ? CHECK_ICON + "Copied" : COPY_ICON + label}</button>`;
}

function detailHtml(d) {
  const sl = d.current_sl;
  const slMoved = sl.breakeven || sl.value !== d.sl;
  const slValue = sl.breakeven ? null : sl.value;
  const lot = d.lot;
  const firstTp = d.tps.length ? d.tps[0] : null;
  const moreTps = d.tps.slice(1).map((tp, i) => copyButton(`tp${i + 1}`, price(tp), price(tp))).join("");
  return `
    <div class="dhead"><span class="pill ${d.direction}" style="font-size:12px;padding:3px 10px">${d.direction.toUpperCase()} · XAUUSD</span>
      <span class="subtitle num">Group signal · ${fmtTime(d.posted_at)} · ${d.market ? 'market order ("now")' : "pending order"}${d.edited ? " · edited" : ""}</span></div>
    <div class="hero num">${entryText(d)}</div>
    ${STATE_NOTE[d.status] ? `<div class="state-note">${STATE_NOTE[d.status]}</div>` : ""}
    <div class="copygrid num">
      <div class="cbox"><span class="k">Lot size</span><span class="v">${lot ? lot.lots.toFixed(2) : "—"}</span>
        <span class="sub">${lot ? `risk ≈ ${money(lot.risk_amount)} (${lot.risk_pct.toFixed(1)}%)` : "set your balance in Settings"}</span>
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
    ${lot && !lot.fits ? `<div class="warn">⚠ Even ${lot.lots.toFixed(2)} lots risks ${money(lot.risk_amount)} (${lot.risk_pct.toFixed(1)}%), over your ${Number(S.settings.risk_pct).toFixed(1)}% limit.</div>` : ""}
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
  const key = JSON.stringify([d, S.settings.risk_pct, Object.keys(copied).map((k) => Date.now() - copied[k] < 1500)]);
  if (!force && key === lastDetailKey) return;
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
    setupStep = !st.has_keys ? "keys" : !st.logged_in ? "phone" : st.group == null ? "group" : "keys";
    renderSetup();
  }
}
function closeSheet() {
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
  const tgText = !ready ? "Not set up" : tg.state === "reading" ? `Reading ${esc(tg.group || "")}` : tg.state === "error" ? esc(tg.detail) : esc(tg.state || "");
  $("sheet").innerHTML = `${head("Settings")}
    <div class="scroll">
      <div class="sect">Lot sizes</div>
      <div class="setlist num">
        <div class="it"><span>Risk per trade</span><span class="stepper"><button data-action="risk-down">−</button><b>${Number(st.risk_pct).toFixed(1)}%</b><button data-action="risk-up">+</button></span></div>
        <div class="it"><span>Account balance</span><span class="inline-input"><input id="balance" value="${st.balance ?? ""}" placeholder="e.g. 1000"><button class="chip" data-action="save-balance">Save</button></span></div>
      </div>
      <div class="sect">New signals</div>
      <div class="setlist"><div class="it"><span>Bring the window to the front</span><button class="toggle ${st.bring_to_front ? "on" : ""}" data-action="toggle-front"></button></div></div>
      <div class="sect">Telegram</div>
      <div class="setlist">
        <div class="it"><span>Group</span><span class="v">${tgText}</span></div>
        <div class="it"><span>Mode</span><span class="seg"><button class="${S.mode === "live" ? "on" : ""}" data-mode="live" ${ready ? "" : "disabled"}>Live</button><button class="${S.mode === "practice" ? "on" : ""}" data-mode="practice">Practice</button></span></div>
      </div>
      <div class="btns"><button class="btn" data-action="setup">${ready ? "Set up Telegram again" : "Set up Telegram"}</button></div>
      <div class="error">${esc(error)}</div>
    </div>`;
}

function setupHtml(error = "") {
  const order = ["keys", "phone", "code", "group"];
  const idx = setupStep === "password" ? 2 : setupStep === "done" ? 4 : order.indexOf(setupStep);
  const bar = `<div class="steps">${order.map((_, i) => `<span class="${i <= idx ? "on" : ""}"></span>`).join("")}</div>`;
  const err = `<div class="error">${esc(error)}</div>`;
  const steps = {
    keys: `<p>Gold Signals reads the group through your own Telegram account. First it needs two keys from Telegram (free):
        open <a data-url="https://my.telegram.org">my.telegram.org</a>, log in, choose <b>API development tools</b>, create an app (any name), and copy the two values here.</p>
      <div class="field"><label>api_id</label><input id="f1" placeholder="1234567" inputmode="numeric"></div>
      <div class="field"><label>api_hash</label><input id="f2" placeholder="32 letters and digits"></div>${err}
      <div class="btns"><button class="btn primary" data-setup="keys">Next</button></div>`,
    phone: `<p>Your Telegram phone number, with the country code. Telegram will send you a login code.</p>
      <div class="field"><label>Phone number</label><input id="f1" placeholder="+63 917 123 4567"></div>${err}
      <div class="btns"><button class="btn primary" data-setup="phone">Send code</button></div>`,
    code: `<p>Enter the code Telegram just sent you (in the Telegram app, from "Telegram").</p>
      <div class="field"><label>Login code</label><input id="f1" placeholder="12345" inputmode="numeric"></div>${err}
      <div class="btns"><button class="btn primary" data-setup="code">Sign in</button><button class="btn" data-setup-go="phone">Send a new code</button></div>`,
    password: `<p>Your account has 2-step verification. Enter your Telegram password.</p>
      <div class="field"><label>Password</label><input id="f1" type="password"></div>${err}
      <div class="btns"><button class="btn primary" data-setup="password">Sign in</button></div>`,
    group: `<p>Which group should Gold Signals read?</p>
      <div class="field"><input id="f1" placeholder="Search your groups"></div>${err}
      <div id="group-list" class="scroll" style="max-height:300px">${groups.length ? "" : '<div class="empty">Loading your groups…</div>'}</div>`,
    done: `<p>All set. Gold Signals is now reading your group in the background. New signals appear in the list with a Windows notification.</p>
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
    ? shown.map((g) => `<button class="group-option" data-group="${g.id}"><span>${esc(g.name)}</span><span class="hint">Choose ›</span></button>`).join("")
    : '<div class="empty">No groups match.</div>';
}

async function renderSetup(error = "") {
  $("sheet").innerHTML = setupHtml(error);
  const first = $("f1");
  if (first) first.focus();
  if (setupStep === "group") {
    if (!groups.length) groups = await api.setup_groups();
    renderGroups($("f1") ? $("f1").value : "");
  }
}

async function runSetupStep(step) {
  const v1 = $("f1") ? $("f1").value : "";
  const v2 = $("f2") ? $("f2").value : "";
  let r;
  if (step === "keys") r = await api.setup_save_keys(v1, v2);
  if (step === "phone") r = await api.setup_send_code(v1);
  if (step === "code") r = await api.setup_sign_in(v1);
  if (step === "password") r = await api.setup_password(v1);
  if (r.needs_password) { setupStep = "password"; return renderSetup(); }
  if (!r.ok) return renderSetup(r.error || "Something went wrong.");
  setupStep = { keys: "phone", phone: "code", code: "group", password: "group" }[step];
  groups = [];
  renderSetup();
}

/* ---------- events ---------- */

document.addEventListener("click", async (e) => {
  const t = e.target.closest("button, a");
  if (!t || !api) return;
  if (t.dataset.id && t.classList.contains("item")) {
    selected = Number(t.dataset.id);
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
  if (t.dataset.setup) return runSetupStep(t.dataset.setup);
  if (t.dataset.setupGo) { setupStep = t.dataset.setupGo; return renderSetup(); }
  if (t.dataset.group) {
    const r = await api.setup_choose_group(Number(t.dataset.group));
    if (!r.ok) return renderSetup(r.error);
    setupStep = "done";
    renderSetup();
    return refresh();
  }
  if (t.dataset.mode) {
    const r = await api.set_mode(t.dataset.mode);
    await refresh();
    selected = null;
    lastListKey = lastDetailKey = "";
    return renderSettings(r.ok ? "" : r.error);
  }
  switch (t.dataset.action || t.id) {
    case "close": return closeSheet();
    case "open-review": case "review-banner": return openSheet("review");
    case "open-settings": return openSheet("settings");
    case "practice-setup": case "setup": return openSheet("setup");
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
    case "toggle-front": {
      await api.set_bring_to_front(!S.settings.bring_to_front);
      await refresh();
      return renderSettings();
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
  if (e.key === "Enter" && e.ctrlKey && e.target.id === "practice-text") sendPractice();
});
document.addEventListener("input", (e) => { if (e.target.id === "f1" && setupStep === "group") renderGroups(e.target.value); });
$("overlay").addEventListener("click", (e) => { if (e.target.id === "overlay") closeSheet(); });

const PRACTICE_RESULT = {
  signal: "Read as a signal ✓",
  followup: "Read as an update to the latest signal ✓",
  ignored: "Chatter: the app would stay quiet.",
  unreadable: "Couldn't read it, so it's in Review now.",
};
async function sendPractice() {
  const text = $("practice-text").value.trim();
  if (!text) return;
  const r = await api.practice_post(text);
  $("practice-result").textContent = r.ok ? PRACTICE_RESULT[r.kind] : r.error;
  if (r.ok && (r.kind === "signal" || r.kind === "followup")) $("practice-text").value = "";
  if (r.ok && r.kind === "signal") selected = null; // jump to the new one
  refresh();
}

/* ---------- loop ---------- */

async function refresh() {
  try {
    S = await api.state();
  } catch (err) {
    return;
  }
  if (S.select != null) selected = S.select; // the user clicked a notification
  const newest = S.signals[0];
  if (newest && newest.is_new && newest.id !== selected && S.signals.every((s) => s.id !== selected || !s.is_new)) selected = newest.id;
  if (selected !== null && !S.signals.some((s) => s.id === selected)) selected = null;
  if (selected === null && S.signals.length) selected = S.signals[0].id;
  renderLeft();
  await renderDetail();
  if (sheet === "review") renderReview();
}

async function start() {
  if (api) return;
  api = window.pywebview.api;
  await refresh();
  setInterval(refresh, 1500);
  if (window.__openSheet) openSheet(window.__openSheet); // dev previews
}
window.addEventListener("pywebviewready", start);
if (window.pywebview && window.pywebview.api) start();
