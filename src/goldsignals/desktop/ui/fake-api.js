"use strict";
/* Development only: a stand-in for the Python bridge with sample data, for screenshots (dev.html#<view>). */
(function () {
  const view = (location.hash || "#main").slice(1);
  const now = new Date();
  const at = (minAgo) => new Date(now.getTime() - minAgo * 60000).toISOString();
  const mt5Ready = view !== "nomt5";
  const signals = view === "practice" ? [] : [
    { id: 3, direction: "buy", entry_low: 4180, entry_high: 4185, sl: 4175, tps: [], tp_open: true, market: true, posted_at: at(9), status: "open",
      lot: { lots: 0.01, risk_amount: 10, risk_pct: 1, fits: true }, is_new: true, latest_update: { text: "Move SL to breakeven", at: at(5) },
      check: mt5Ready ? { state: "late", price: 4188.4, distance: 3.4, to_sl: 13.4 } : null, orders: [] },
    { id: 2, direction: "sell", entry_low: 4205, entry_high: 4210, sl: 4225, tps: [4190, 4180], tp_open: true, market: true, posted_at: at(80), status: "open",
      lot: { lots: 0.01, risk_amount: 20, risk_pct: 2, fits: false }, is_new: false, latest_update: null,
      check: mt5Ready ? { state: "in_range", price: 4207.2, distance: 0, to_sl: 17.8 } : null,
      orders: [{ ticket: 777001, lots: 0.01, price: 4207.6, sl: 4225, tp: 4190, at: at(70) }] },
    { id: 1, direction: "buy", entry_low: 4150, entry_high: 4155, sl: 4145, tps: [], tp_open: true, market: true, posted_at: at(60 * 20), status: "closed",
      lot: { lots: 0.01, risk_amount: 10, risk_pct: 1, fits: true }, is_new: false, latest_update: { text: "TP1 hit (+50 pips)", at: at(60 * 19) }, check: null, orders: [] },
  ];
  const details = {
    3: { updates: [{ text: "Move SL to breakeven", at: at(5) }], group_text: "Gold buy now @ 4180-4185\n\nSL: 4175\nTP: Open\n\n** entry slowly\n** manage your risk", edited: false, current_sl: { value: null, breakeven: true } },
    2: { updates: [], group_text: "Gold sell now @ 4210-4205\nSL: 4225\nTP1: 4190\nTP2: 4180\nTP3: Open", edited: false, current_sl: { value: 4225, breakeven: false } },
    1: { updates: [{ text: "TP1 hit (+50 pips)", at: at(60 * 19) }, { text: "Close the trade", at: at(60 * 18) }], group_text: "Gold buy now @ 4150-4155\nSL: 4145\nTP: Open", edited: false, current_sl: { value: 4145, breakeven: false } },
  };
  const settings = { risk_pct: 1.0, balance: 1000, bring_to_front: false, alert_sound: true, max_lot: 0.1, late_after_minutes: 5, open_tp_target: true };
  // Messages: the group's messages and how each was read (#messages opens them; #nogemini: Gemini isn't set up).
  const blank = { kind: "not_trade", direction: "none", order: "none", entry_low: null, entry_high: null, sl: null, tps: [],
    tp_open: false, update_kinds: [], new_sl: null, to_breakeven: false, tp_index: null, pips: null };
  const gemini = { configured: view !== "nogemini", model: "gemini-3.5-flash-lite", waiting: view === "nogemini" ? 1 : 0,
    problem: view === "nogemini" ? "Gemini isn't set up: add your Gemini API key in Settings." : null,
    get to_check() { return messages.filter((m) => m.kind === "unreadable" && m.source === "ai").length; },
    key_page: "https://aistudio.google.com/apikey" };
  const messages = [
    { id: 12, posted_at: at(2), text: "Nick will release 5 SIGNALS BIG REWARD TODAY! Who's ready? 🔥", kind: "ignored", summary: "Not a trade", source: "ai",
      waiting: false, example: false, deleted: false, reading: { ...blank } },
    { id: 11, posted_at: at(4), text: "Gold buy 4178 to 4183\nstop 4190\nTP 4200", kind: "unreadable",
      summary: "Gemini read a signal, but SL is not below the entry for a buy", source: "ai", waiting: false, example: false, deleted: false,
      reason: "Gemini read a signal, but SL is not below the entry for a buy", reading: null },
    { id: 10, posted_at: at(6), text: "Plan B! buying again in the last zone 4160-4165, SL 4150, wait for the hint", kind: view === "nogemini" ? "unreadable" : "ignored",
      summary: view === "nogemini" ? "No rule matched" : "Not a trade", source: view === "nogemini" ? "rules" : "ai", waiting: view === "nogemini",
      example: view !== "nogemini", deleted: false, reason: "no rule matched", reading: view === "nogemini" ? null : { ...blank } },
    { id: 4, posted_at: at(5), text: "Move SL to breakeven", reply_to: 3, kind: "followup", summary: "Move SL to breakeven", source: "rules",
      waiting: false, example: false, deleted: false, reading: { ...blank, kind: "update", update_kinds: ["move_sl"], to_breakeven: true } },
    { id: 3, posted_at: at(9), text: "Gold buy now @ 4180-4185\n\nSL: 4175\nTP: Open\n\n** entry slowly\n** manage your risk", kind: "signal",
      summary: "BUY 4180.00–4185.00 · SL 4175.00", source: "rules", waiting: false, example: false, deleted: false,
      reading: { ...blank, kind: "signal", direction: "buy", order: "market", entry_low: 4180, entry_high: 4185, sl: 4175, tp_open: true } },
    { id: 2, posted_at: at(80), text: "Gold sell now @ 4210-4205\nSL: 4225\nTP1: 4190\nTP2: 4180\nTP3: Open", kind: "signal",
      summary: "SELL 4205.00–4210.00 · SL 4225.00", source: "rules", waiting: false, example: false, deleted: false,
      reading: { ...blank, kind: "signal", direction: "sell", order: "market", entry_low: 4205, entry_high: 4210, sl: 4225, tps: [4190, 4180], tp_open: true } },
  ];
  const messageMatches = (m, query, kind) => (!query || m.text.toLowerCase().includes(query.toLowerCase()))
    && (kind === "all" || (kind === "waiting" ? m.waiting : kind === "example" ? m.example
      : kind === "check" ? m.kind === "unreadable" && m.source === "ai" : m.kind === kind));
  const messageDetail = (id) => {
    const m = messages.find((x) => x.id === id);
    if (!m) return null;
    const replied = m.reply_to ? messages.find((x) => x.id === m.reply_to) : null;
    return { ...m, reply_text: replied ? replied.text : null, reason: m.reason || null, edited: false, in_list: m.kind === "signal",
      waiting_reason: m.waiting ? gemini.problem : null, reading: m.reading ? { ...m.reading } : null };
  };
  const account = { login: "•••567", server: "Broker-Demo", currency: "USD", balance: 1000, demo: true, hedging: true };
  const mt5 = mt5Ready ? { state: "ready", detail: "", account, symbol: "XAUUSD" }
    : { state: "not_running", detail: "MT5 isn't open. Open MetaTrader 5 and log in; Gold Signals connects by itself.", account: null, symbol: null };
  // The GoldZoneSignals EA: running on a demo account; in #guide it was last seen 12 minutes ago (shows a problem).
  // MT5 has an older copy than the app's, so Settings offers Update; Add, Update and Remove change it like the real ones.
  const eaStale = view === "guide";
  const zone_ea = { seen: true, fresh: !eaStale, age_minutes: eaStale ? 12 : 0, push_ready: true, algo: true, auto: false,
    demo: true, account: "87654321", symbol: "XAUUSD", installed: true, install_state: "old",
    problem: eaStale ? "The EA isn't on a chart (last seen 12 min ago)." : null, chosen: false, app_choice: null, ignores_switch: false };
  // The GoldGroupCopier EA (#copier-off: not in MT5 yet, practice mode's "not sent")
  const copierOff = view === "copier-off";
  const copier = { seen: !copierOff, fresh: !copierOff, age_minutes: 0, push_ready: true, algo: true, auto: true, demo: true,
    account: "87654321", symbol: "XAUUSD", problem: copierOff ? "The copier hasn't run yet: attach GoldGroupCopier to an XAUUSD chart." : null,
    feed_at: at(0.05), waiting: 0, open: 0, installed: !copierOff, install_state: copierOff ? "none" : "current", live: true,
    feed: { path: "", mt5_here: true, written_at: copierOff ? null : at(0.03), signals: 3, error: null },
    chosen: true, app_choice: "copier", ignores_switch: false };
  // The EA page (#eas; #eas-paused: the app reads another group; #eas-new: the read group has no EA yet). The EA in
  // use is a group's, so the copier is chosen.
  const readGroup = view === "eas-paused" ? { group: "-1002", name: "XAUUSD Free Group" } : { group: "-1001", name: "Gold VIP Signals" };
  const WAYS = [["limit", "half", "at their price, half at 1x, rest at 2x", 351, 190, 1457], ["limit", "all1", "at their price, all at 1x", 351, 201, 1190],
    ["market", "half", "at the market, half at 1x, rest at 2x", 398, 205, 980], ["market", "all1", "at the market, all at 1x", 398, 214, 730],
    ["limit", "group", "at their price, half at their TP1, rest at their last TP", 351, 232, 610],
    ["market", "group", "at the market, half at their TP1, rest at their last TP", 398, 249, 420]]
    .map(([entry, exits, label, traded, won, pipsTotal]) => ({ entry, exits, label, signals: 427, traded, won, win_rate: Math.round(100 * won / traded), pips: pipsTotal }));
  const groupRow = (group, name, ways) => ({ kind: "group", group, name, setup: { entry: "limit", exits: "half" },
    label: WAYS[0].label, ways, signals: ways ? 427 : null, check: ways ? { verdict: "person", score: 2, checked: 8 } : null,
    worked_at: ways ? at(60 * 3) : null, warning: null });
  const easRows = view === "eas-new" ? [{ kind: "zone", name: "GoldZoneSignals" }]
    : [{ kind: "zone", name: "GoldZoneSignals" }, groupRow("-1001", "Gold VIP Signals", WAYS), groupRow("-1002", "XAUUSD Free Group", null)];
  const easInUse = view === "eas-new" ? { kind: "none", group: null } : { kind: "group", group: "-1001" };
  let easWork = { group: null, running: false, progress: null, error: null };
  // The Auto trade switch, for the EA in use (#eas-live: a REAL account, so turning it on asks first)
  const autoPlaceState = { on: false, account: null, last: null };
  const sampleAlert = (test) => ({ signal_id: test ? null : 3, direction: test ? "buy" : "sell", entry_low: 4180, entry_high: 4185, sl: test ? 4172 : 4193, tps: test ? [4192, 4200] : [4170, 4160],
    tp_open: false, market: true, at: at(0), group: test ? null : "-1002", group_name: test ? "Test alert" : "XAUUSD Free Group", test: !!test });
  let pendingAlerts = view === "alert" ? [sampleAlert(false), sampleAlert(true)] : [];
  // The groups read at the same time (dev.html?view=groups shows the page; two are read from the start)
  const readGroups = [{ group: "-1001", name: "Gold VIP Signals", auto: true, viewing: true, state: "reading", detail: "", new: 0 },
    { group: "-1002", name: "XAUUSD Free Group", auto: true, viewing: false, state: "reading", detail: "", new: 2 }];
  const autoPlace = () => ({ on: autoPlaceState.on, account: autoPlaceState.on ? autoPlaceState.account : null,
    paused: autoPlaceState.on && easInUse.kind === "group" ? "A group's EA is in use and would trade the same signals: click Use none on the EA page first." : null,
    last: autoPlaceState.last, max_loss: autoPlaceState.max_loss || null });
  const autoTrade = () => {
    const none = { ea: null, name: null, available: false, why: "No EA is in use: click Use on one first.", on: false,
      account: null, server: null, demo: false, pending: null, error: null };
    if (easInUse.kind === "none") return none;
    const zone = easInUse.kind === "zone", e = zone ? zone_ea : copier, name = zone ? "GoldZoneSignals" : "GoldGroupCopier";
    if (!e.fresh) return { ...none, ea: zone ? "zone" : "copier", name, why: `${name} isn't running in MT5: attach it to an XAUUSD chart first.` };
    return { ...none, ea: zone ? "zone" : "copier", name, available: true, why: null, on: e.auto, account: e.account,
      server: "MetaQuotes-Demo", demo: view !== "eas-live" };
  };
  const easList = () => {
    const rows = easRows.map((r) => {
      let state = "off", why = null;
      if (r.kind === "zone") state = easInUse.kind === "zone" ? "in_use" : "off";
      else if (easInUse.kind === "group" && easInUse.group === r.group) {
        state = r.group === readGroup.group ? "in_use" : "paused";
        why = state === "paused" ? `Paused: the app is reading ${readGroup.name}` : null;
      }
      return { ...r, key: r.kind === "zone" ? "zone" : r.group, state, why, is_read: r.group === readGroup.group };
    });
    const read = easRows.some((r) => r.group === readGroup.group);
    const used = easRows.find((r) => easInUse.kind === "group" && r.group === easInUse.group);
    return { rows, in_use: { ...easInUse, name: easInUse.kind === "zone" ? "GoldZoneSignals" : used ? used.name : "No EA" },
      read: { ...readGroup }, add: { zone: !easRows.some((r) => r.kind === "zone"),
        group: read ? null : { ...readGroup, signals: 427, needed: 50, ok: true } }, work: { ...easWork }, mode: "live" };
  };
  const easChoice = () => {
    const l = easList(), r = l.rows.find((x) => x.state !== "off");
    return { use: easInUse.kind === "zone" ? "zone" : easInUse.kind === "group" ? "copier" : "none", label: l.in_use.name, file_error: null, paused: !!r && r.state === "paused" };
  };
  const copierRecords = {
    1: [["placed", 60 * 20 - 1, 888001, 0.05, 4155, "BUY limit until " + new Date(now.getTime() - (60 * 19) * 60000).toISOString().slice(11, 16) + " UTC"],
      ["filled", 60 * 20 - 12, 888001, 0.05, 4155, ""], ["half", 60 * 19 - 20, 888001, 0.02, 4165, "closed half: +100 pips"],
      ["closed", 60 * 17 + 30, 888001, 0.03, 4175, "TP hit: +200 pips"]],
    3: [["not_placed", 8.9, null, null, null, "Auto trade is off"]],
  };
  const copierFor = (id) => {
    const rows = (copierRecords[id] || []).map(([state, ago, ticket, lots, price, detail]) =>
      ({ at: at(ago), account: "87654321", state, ticket, lots, price, detail }));
    return copierOff || !rows.length ? null
      : { records: rows, last: rows[rows.length - 1], active: ["placed", "filled", "half"].includes(rows[rows.length - 1].state),
        ticket: rows.map((r) => r.ticket).filter(Boolean).pop() || null };
  };
  const eaFolder = String.raw`C:\Users\you\AppData\Roaming\MetaQuotes\Terminal\FAD0FCCA9AC8F69D35CA12142C718BEA`;
  // Results (#results; #results-none: the group isn't connected): 60 made-up signals over five months, graded four ways.
  let seed = 7;
  const rand = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const OUTCOMES = { tps: [["TP2 hit", 2.2], ["Half at TP1, rest at entry", 0.45], ["SL hit", -1], ["Closed by the group", 0.6]],
    fixed: [["Hit the 2× target", 1.5], ["Half at the 1× target, rest at entry", 0.5], ["SL hit", -1], ["Closed by the group", 0.6]],
    theirs: [["Closed by the group", 0.4], ["Half closed when they said, rest at entry", 0.3], ["SL hit", -1], ["No exit after 24 h", -0.4]] };
  const resultSignals = Array.from({ length: 60 }, (_, i) => {
    const open = rand() < 0.3, dir = rand() < 0.5 ? "buy" : "sell", lo = Math.round(4000 + rand() * 600), risk = 6 + Math.round(rand() * 8);
    const pick = (list, wins) => { const k = rand() < wins ? (rand() < 0.5 ? 0 : 1) : rand() < 0.85 ? 2 : 3; return list[k]; };
    const grade = (list, wins) => { const [outcome, rr] = pick(list, wins); return { outcome, pips: Math.round(rr * risk * 10 * 10) / 10, r: rr }; };
    const tpsSig = !open ? [dir === "buy" ? lo + 15 : lo - 10, dir === "buy" ? lo + 25 : lo - 20] : [];
    const base = { id: i === 59 ? 3 : i === 58 ? 2 : 1000 + i,  // the newest two open real sample messages
      at: new Date(now.getTime() - (150 - i * 2.4) * 86400000).toISOString(), direction: dir,
      entry_low: lo, entry_high: lo + 5, sl: dir === "buy" ? lo - risk : lo + 5 + risk, tps: tpsSig, kind: open ? "open" : "tps" };
    const unfilled = rand() < 0.12;
    const g = { fixed: open ? grade(OUTCOMES.fixed, 0.6) : grade(OUTCOMES.tps, 0.45) };
    g.theirs = open ? grade(OUTCOMES.theirs, 0.45) : g.fixed;
    return { base, g, unfilled };
  });
  const tallyRows = (rows) => {
    const done = rows.filter((r) => r.counted), p = done.map((r) => r.pips), won = p.filter((x) => x > 0).length;
    let run = 0, streak = 0, eq = 0, peak = 0, dd = 0;
    for (const x of p) { run = x < 0 ? run + 1 : 0; streak = Math.max(streak, run); eq += x; peak = Math.max(peak, eq); dd = Math.max(dd, peak - eq); }
    const sum = p.reduce((a, b) => a + b, 0);
    return { signals: rows.length, traded: done.length, won, lost: p.filter((x) => x < 0).length, win_rate: done.length ? Math.round(100 * won / done.length) : null,
      pips: Math.round(sum), avg_pips: done.length ? Math.round(10 * sum / done.length) / 10 : null,
      r: Math.round(10 * done.reduce((a, r) => a + r.r, 0)) / 10, streak, drawdown: Math.round(dd) };
  };
  const resultRows = (period, entry, noTp) => resultSignals
    .filter(({ base }) => period === "all" || new Date(base.at) >= new Date(now.getTime() - Number(period) * 86400000))
    .map(({ base, g, unfilled }) => {
      const x = g[noTp];
      if (entry === "limit" && unfilled) return { ...base, outcome: "Price never came to their entry", counted: false, pips: null, r: null };
      return { ...base, ...x, counted: true };
    });
  // Results' "Can this group's strategy be copied?" (#results: a person's judgement, like the group the app reads)
  let checkReady = view === "results-none" ? -1 : 0;
  const groupCheck = () => {
    const none = { enough: false, signals: 0, needed: 50, verdict: null, signs: [], error: null };
    if (checkReady < 0) return { ...none, state: "no_group", running: false, progress: null };
    if (checkReady < 1) { checkReady += 1; return { ...none, state: "loading", running: true, progress: "Reading the group's history…" }; }
    const sign = (key, title, weight, system, text) => ({ key, title, weight, system, text });
    return { state: "ready", running: false, progress: null, error: null, enough: true, signals: 427, needed: 50,
      score: 2, checked: 8, verdict: "person", verdict_text: "Looks like a person's judgement: copy its signals with the copier.",
      updated_at: now.toISOString(), signs: [
        sign("candle", "Posted as a candle closes", 2, false, "21% of signals were posted in the first minute after a 5-minute candle closed (by chance: 20%)."),
        sign("price", "A simple price rule", 2, false, "Fading gold's last 15-minute move matches their direction 83% of the time, and they take 9% of the 2,140 moments it fires in their hours."),
        sign("chatter", "Few human touches", 1, false, "10.2 messages per signal that are neither signals nor updates (chatter, comments, promotions)."),
        sign("template", "One message layout", 1, true, "78% of signals share one layout (numbers and buy/sell aside)."),
        sign("sl", "A fixed SL distance", 1, true, "64% of signals put the SL $5.00 from the entry."),
        sign("tp", "Fixed TP multiples", 1, null, "Not checked: no signal has both an SL and a TP."),
        sign("quiet", "No quiet hours", 1, false, "Quiet from 17:00 to 06:00 UTC (13 hours in a row with under 2% of signals), like someone who sleeps."),
      ] };
  };
  let resultsReady = view === "results-none" ? -1 : 0;
  const results = (period, entry, noTp) => {
    const choice = { period, entry, no_tp: noTp, error: null };
    if (resultsReady < 0) return { ...choice, state: "no_group", running: false, progress: null };
    if (resultsReady < 3) { resultsReady += 1; return { ...choice, state: "loading", running: true, progress: `Downloading gold prices: day ${resultsReady * 40} of 120 (${at(60 * 24 * (120 - resultsReady * 40)).slice(0, 10)})` }; }
    const rows = resultRows(period, entry, noTp);
    const other = resultRows(period, entry, noTp === "fixed" ? "theirs" : "fixed");
    const months = {};
    rows.filter((r) => r.counted).forEach((r) => { (months[r.at.slice(0, 7)] = months[r.at.slice(0, 7)] || []).push(r); });
    const counts = {};
    rows.forEach((r) => { counts[r.outcome] = (counts[r.outcome] || 0) + 1; });
    return { ...choice, state: rows.length ? "ready" : "empty", running: false, progress: null, warning: null,
      updated_at: now.toISOString(), prices_to: at(60 * 24).slice(0, 10), first: rows.length ? rows[0].at : null, last: rows.length ? rows[rows.length - 1].at : null,
      totals: tallyRows(rows), with_tps: tallyRows(rows.filter((r) => r.kind === "tps")), tp_open: tallyRows(rows.filter((r) => r.kind === "open")),
      tp_open_other: tallyRows(other.filter((r) => r.kind === "open")),
      outcomes: Object.entries(counts).sort((a, b) => b[1] - a[1]),
      months: Object.keys(months).sort().map((m) => { const t = tallyRows(months[m]); return { month: m, traded: t.traded, won: t.won, win_rate: t.win_rate, pips: t.pips }; }),
      claims: { count: 31, too_big: 4, too_big_pct: 13, typical_claim: 180, typical_real: 131 },
      signals: rows.slice().reverse().map((r) => ({ ...r, pips: r.pips == null ? null : Math.round(r.pips * 10) / 10 })) };
  };
  // EA page (#ea; #ea-nogroup: the group isn't connected): 75 made-up EA signals over 14 months. A few are the same
  // trade as a group signal and open its message (ids 3 and 2).
  const ZONES = [["RBR", "Rally-base-rally"], ["DBR", "Drop-base-rally"], ["RBS", "Resistance turned support"],
    ["DBD", "Drop-base-drop"], ["RBD", "Rally-base-drop"], ["SBR", "Support turned resistance"]];
  const EA_OUT = [["SL hit", -1], ["Half at +$12, rest at entry", 0.5], ["Hit the +$25 target", 1.54], ["Closed at 17:00 UTC", 0.3]];
  const eaRows = Array.from({ length: 75 }, (_, i) => {
    const dir = rand() < 0.5 ? "buy" : "sell";
    const [kind, zone] = ZONES[(dir === "buy" ? 0 : 3) + Math.floor(rand() * 3)];
    const u = rand();
    const [outcome, r] = u < 0.53 ? EA_OUT[0] : u < 0.77 ? EA_OUT[1] : u < 0.94 ? EA_OUT[2] : EA_OUT[3];
    const when = new Date(now.getTime() - (430 - i * 5.7) * 86400000);
    when.setUTCHours(12 + Math.floor(rand() * 4), [0, 15, 30, 45][Math.floor(rand() * 4)], 0, 0);
    const entry = Math.round((3300 + i * 9 + rand() * 40) * 10) / 10;
    const zoneEdge = dir === "buy" ? entry - 2 - rand() * 4 : entry + 2 + rand() * 4;
    const same = rand() < 0.25;
    return { id: String(Math.floor(when.getTime() / 1000)), ts: when.getTime(), at: when.toISOString(), direction: dir, entry,
      sl: dir === "buy" ? entry - 12 : entry + 12, zone_tf: ["M30", "M30", "H1", "H4"][Math.floor(rand() * 4)], zone_kind: kind, zone,
      zone_lo: Math.round(Math.min(zoneEdge, zoneEdge - 6) * 100) / 100, zone_hi: Math.round(Math.max(zoneEdge, zoneEdge + 6) * 100) / 100,
      pattern: rand() < 0.2 ? `${dir === "buy" ? "bullish" : "bearish"} engulfing` : "rejection wick",
      structure: dir === "buy" ? "bullish" : "bearish", outcome, counted: true, pips: Math.round(r * 1200) / 10, r,
      best_pips: Math.round(r > 0 ? r * 140 + 30 : rand() * 60), worst_pips: -Math.round(r < 0 ? 121 : rand() * 90),
      ended_at: new Date(when.getTime() + 90 * 60000).toISOString(), group_id: same ? (i % 2 ? 3 : 2) : null, opposite: !same && rand() < 0.18 };
  });
  const groupSameExits = Array.from({ length: 427 }, (_, i) => {
    const r = rand() < 0.51 ? (rand() < 0.3 ? 2.1 : 0.5) : -1;
    return { ts: now.getTime() - (430 - i) * 86400000, counted: true, pips: Math.round(r * 90), r };
  });
  const eaSplit = (rows, title, key, order) => {
    const parts = {};
    rows.forEach((r) => { (parts[key(r)] = parts[key(r)] || []).push(r); });
    return { title, rows: order.filter((n) => parts[n]).map((n) => { const t = tallyRows(parts[n]); return { name: n, signals: t.signals, traded: t.traded, win_rate: t.win_rate, pips: t.pips }; }) };
  };
  let eaReady = 0;
  const eaPage = (period) => {
    const base = { period, error: null, warning: null };
    if (eaReady < 3) {
      eaReady += 1;
      return { ...base, state: "loading", running: true, progress: eaReady < 3
        ? `Downloading gold prices: day ${eaReady * 150} of 470 (${at(60 * 24 * (470 - eaReady * 150)).slice(0, 10)})`
        : "Replaying the EA's rules on 612,480 one-minute gold prices…" };
    }
    const since = period === "all" ? 0 : now.getTime() - Number(period) * 86400000;
    const rows = eaRows.filter((r) => r.ts >= since);
    const theirs = groupSameExits.filter((r) => r.ts >= since);
    const wins = rows.filter((r) => r.r > 0), losses = rows.filter((r) => r.r < 0);
    const avg = (xs) => xs.reduce((a, r) => a + Math.abs(r.r), 0) / xs.length;
    const counts = {};
    rows.forEach((r) => { counts[r.outcome] = (counts[r.outcome] || 0) + 1; });
    const months = {};
    rows.forEach((r) => { (months[r.at.slice(0, 7)] = months[r.at.slice(0, 7)] || []).push(r); });
    const same = rows.filter((r) => r.group_id != null).length;
    return { ...base, state: rows.length ? "ready" : "empty", running: false, progress: null,
      since: eaRows[0].at.slice(0, 10), prices_to: at(60 * 24).slice(0, 10), updated_at: now.toISOString(),
      totals: tallyRows(rows), needed: wins.length && losses.length ? Math.round(100 * avg(losses) / (avg(wins) + avg(losses))) : null,
      outcomes: Object.entries(counts).sort((a, b) => b[1] - a[1]),
      months: Object.keys(months).sort().map((m) => { const t = tallyRows(months[m]); return { month: m, traded: t.traded, won: t.won, win_rate: t.win_rate, pips: t.pips }; }),
      splits: [
        eaSplit(rows, "Buy or sell", (r) => (r.direction === "buy" ? "Buys" : "Sells"), ["Buys", "Sells"]),
        eaSplit(rows, "Zone timeframe", (r) => `${r.zone_tf} zones`, ["M30 zones", "H1 zones", "H4 zones"]),
        eaSplit(rows, "Trigger candle", (r) => (r.pattern.includes("engulfing") ? "Engulfing candle" : "Rejection wick"), ["Engulfing candle", "Rejection wick"]),
        eaSplit(rows, "Zone type", (r) => r.zone, ZONES.map((z) => z[1])),
      ],
      group: view === "ea-nogroup" ? null : { signals: theirs.length, same, caught_pct: theirs.length ? Math.round(100 * same / theirs.length) : null,
        same_pct: rows.length ? Math.round(100 * same / rows.length) : null, opposite: rows.filter((r) => r.opposite).length, same_exits: tallyRows(theirs) },
      signals: rows.slice().reverse().map(({ ts, ...r }) => (view === "ea-nogroup" ? { ...r, group_id: null, opposite: false } : r)) };
  };
  const ok = (x = {}) => Promise.resolve({ ok: true, ...x });
  const later = (x, ms) => new Promise((resolve) => setTimeout(() => resolve(x), ms));
  window.pywebview = {
    api: {
      state: () => Promise.resolve({
        mode: view === "practice" ? "practice" : "live",
        status: view === "practice" ? { state: "not_set_up", detail: "", group: null }
          : view === "catchup" ? { state: "catching_up", detail: "Catching up… 1,400 messages", group: "Gold VIP Signals" }
          : { state: "reading", detail: "", group: "Gold VIP Signals" },
        setup: { has_keys: view !== "setup", logged_in: view !== "setup", group: view === "setup" ? null : -1001, ready: view !== "setup" && view !== "practice" },
        today: { signals: 2, updates: 1, last_message_at: at(3) },
        signals, gemini, settings, mt5, select: view === "copier" ? 1 : null, show_message: null, start_with_windows: true,
        guide: { balance_set: true, practice_tried: true, keys_saved: false, telegram_ready: false, mt5_ready: true, demo_order: false, start_with_windows: true, backup_done: true, gemini_ready: gemini.configured, dismissed: view === "copier",
          ea_installed: zone_ea.installed, ea_push_ready: zone_ea.push_ready, ea_attached: zone_ea.fresh, ea_push_arrived: false, ea_auto: zone_ea.auto },
        zone_ea, copier, ea_choice: easChoice(), eas: easList(), auto_trade: autoTrade(), auto_place: autoPlace(),
        groups: view === "setup" ? [] : readGroups.map((g) => ({ ...g })), max_groups: 6,
        alerts: pendingAlerts.splice(0),
        backup: { dir: String.raw`C:\Users\you\OneDrive\Gold Signals backups`, last_at: at(60 * 5), error: null },
      }),
      signal_detail: (id) => Promise.resolve(Object.assign({ source: "rules" }, signals.find((s) => s.id === id), details[id], { copier: copierFor(id) })),
      messages: (query, kind, before) => {
        const all = messages.filter((m) => messageMatches(m, query, kind) && (before == null || m.id < before));
        return Promise.resolve({ items: all.slice(0, 40), more: all.length > 40 });
      },
      message_detail: (id) => Promise.resolve(messageDetail(id)),
      save_reading: (id, answer) => {
        const m = messages.find((x) => x.id === id);
        if (answer.kind === "signal" && (answer.sl == null || answer.entry_low == null)) return ok({ ok: false, error: "It has no SL." });
        const sum = answer.kind === "signal" ? `${answer.direction.toUpperCase()} ${Number(answer.entry_low).toFixed(2)} · SL ${Number(answer.sl).toFixed(2)}`
          : answer.kind === "update" ? (answer.to_breakeven ? "Move SL to breakeven" : answer.update_kinds.map((k) => k.replace("_", " ")).join(", ")) : "Not a trade";
        Object.assign(m, { kind: { signal: "signal", update: "followup", not_trade: "ignored" }[answer.kind], summary: sum, source: "manual",
          waiting: false, reading: { ...blank, ...answer } });
        return ok({ message: messageDetail(id) });
      },
      ask_gemini: (id) => later(gemini.configured ? { ok: true, message: messageDetail(id) }
        : { ok: false, error: "Gemini isn't set up: add your Gemini API key in Settings." }, 900),
      set_message_example: (id, on) => {
        const m = messages.find((x) => x.id === id);
        if (on && !m.reading) return ok({ ok: false, error: "Give it a reading first (Signal, Update or Not a trade): Gemini learns from the reading." });
        m.example = on;
        return ok({ example: on });
      },
      save_gemini_key: () => later({ ok: true, note: "Saved. Gemini works: it read a sample signal correctly." }, 900)
        .then((r) => { Object.assign(gemini, { configured: true, waiting: 0, problem: null }); return r; }),
      remove_gemini_key: () => { gemini.configured = false; return ok(); },
      results: (period, entry, noTp) => Promise.resolve(results(period, entry, noTp)),
      refresh_results: () => ok(),
      group_check: () => Promise.resolve(groupCheck()),
      refresh_group_check: () => ok(),
      ea_results: (period) => Promise.resolve(eaPage(period)),
      refresh_ea_results: () => ok(),
      set_risk: (v) => ok({ risk_pct: v }), set_balance: (v) => ok({ balance: v }),
      set_alert_sound: (on) => { settings.alert_sound = !!on; return ok(); },
      test_alert: () => { pendingAlerts.push(sampleAlert(true)); return ok(); },
      set_bring_to_front: () => ok(), mark_seen: () => ok(), copy: () => ok(), open_url: () => ok(),
      set_signal_taken: (id, taken) => {
        const s = signals.find((x) => x.id === id);
        if (!taken && s.orders.length) return ok({ ok: false, error: `You placed this signal from Gold Signals (ticket #${s.orders[0].ticket}), so it was taken. Close the trade in MT5 if you don't want it.` });
        s.not_taken = !taken;
        return ok({ not_taken: !taken });
      },
      practice_post: () => ok({ kind: "signal" }), set_mode: () => ok(),
      set_open_tp_target: (on) => { settings.open_tp_target = on; return ok(); },
      prepare_order: () => ok({
        order: { signal_id: 3, direction: "buy", symbol: "XAUUSD", lots: 0.01, sl: 4182.5, tp: settings.open_tp_target ? 4194.3 : null, price: 4188.4 },
        tp_from_risk: settings.open_tp_target,
        check: { state: "late", price: 4188.4, distance: 3.4, to_sl: 13.4 }, account,
        warnings: ["The group moved the SL to breakeven: using the middle of the entry range, 4182.50.", "Price is $3.40 past the entry range: a late entry."],
        max_lot: 0.1, signal: { entry_low: 4180, entry_high: 4185, posted_at: at(9) }, risk: { amount: 5.9, pct: 0.59, fits: true },
        confirm: { signal_id: 3 } }),
      place_order: () => ok({ ticket: 777002, price: 4188.4 }),
      lot_for_fill: () => ok({ lots: 0.01, risk_amount: 13.4, risk_pct: 1.3, fits: false }),
      set_max_lot: (v) => ok({ max_lot: v }), export_ea: () => ok({ path: "C:\\...\\data\\exports\\gold-signals-ea.csv", rows: 3 }),
      open_exports: () => ok(), set_start_with_windows: () => ok(),
      set_guide_dismissed: () => ok(),
      install_zone_ea: () => later({ ok: true, error: null, fetch: { pulled: true, note: "Got the newest version from GitHub.", app_changed: false },
        results: [{ folder: eaFolder, ok: true, error: "", skipped: false }] }, 1200)
        .then((r) => { Object.assign(zone_ea, { installed: true, install_state: "current" }); return r; }),
      set_ea_push_arrived: () => ok(),
      // The EA page: Use, Remove, Add and Update the setup, like the Bridge's (the delays show the page "working")
      // The Auto trade switch: a REAL account asks first, like the Bridge
      set_auto_max_loss: (v) => {
        const n = String(v || "").trim() === "" ? null : Number(v);
        if (n !== null && !(n >= 1)) return ok({ ok: false, error: "Max loss per signal must be a number of dollars, 1 or more (or empty for no limit)." });
        autoPlaceState.max_loss = n;
        return ok({ ok: true, max_loss: n });
      },
      ask: (q) => later(/win/i.test(q)
        ? { ok: true, answer: "On the app's replay the group won 31 of 48 finished trades, a 65% win rate, for +1,240 pips. That is on real 1-minute prices, entering at the market when each signal was posted. Past results don't promise future ones." }
        : { ok: true, answer: "The group posted 48 gold signals over 62 days: 1.6 a day on the days it posted, and about 5.4 a week. The busiest day had 4." }, 900),
      set_auto_place: (on, account) => {
        if (!on) { autoPlaceState.on = false; return ok({ ok: true }); }
        if (easInUse.kind === "group") return ok({ ok: false, error: "A group's EA is in use and would trade the same signals: click Use none on the EA page first." });
        const live = view === "eas-live", now = "•••321@MetaQuotes-Demo";
        if (live && account !== now) return ok({ ok: false, confirm: { account: "•••321", server: "MetaQuotes-Demo", name: "Gold Signals" } });
        Object.assign(autoPlaceState, { on: true, account: now });
        return later({ ok: true }, 300);
      },
      set_auto_trade: (on, account) => {
        const a = autoTrade();
        if (!a.available) return ok({ ok: false, error: a.why });
        if (on && !a.demo && account !== a.account) return ok({ ok: false, confirm: { account: a.account, server: a.server, name: a.name } });
        return later({ ok: true }, 600).then((r) => { (a.ea === "zone" ? zone_ea : copier).auto = !!on; return r; });
      },
      use_ea: (kind, group) => later(null, 700).then(() => {
        const fetch = { pulled: true, note: "Got the newest version from GitHub.", app_changed: false };
        let added = false;
        if (kind === "zone") { added = !zone_ea.installed; Object.assign(zone_ea, { installed: true, install_state: "current", chosen: true }); copier.chosen = false; }
        else if (kind === "group") { added = !copier.installed; Object.assign(copier, { installed: true, install_state: "current", chosen: true }); zone_ea.chosen = false; }
        else { zone_ea.chosen = false; copier.chosen = false; }
        Object.assign(easInUse, kind === "group" ? { kind, group: String(group) } : { kind, group: null });
        return { ok: true, error: null, added, fetch: kind === "none" ? null : fetch };
      }),
      remove_ea: (kind, group) => later(null, 600).then(() => {
        const i = easRows.findIndex((r) => (kind === "zone" ? r.kind === "zone" : r.group === String(group)));
        if (i >= 0) easRows.splice(i, 1);
        if (easInUse.kind === kind && (kind === "zone" || easInUse.group === String(group))) Object.assign(easInUse, { kind: "none", group: null });
        if (kind === "zone") Object.assign(zone_ea, { installed: false, install_state: "none", chosen: false });
        const last = kind === "group" && !easRows.some((r) => r.kind === "group");
        if (last) Object.assign(copier, { installed: false, install_state: "none", chosen: false });
        return { ok: true, error: null, removed_from_mt5: kind === "zone" || last };
      }),
      add_ea: (kind) => {
        if (kind === "zone") { easRows.push({ kind: "zone", name: "GoldZoneSignals" }); return ok({ error: null }); }
        const group = readGroup.group;
        easWork = { group, running: true, progress: "Downloading gold prices: day 40 of 120", error: null };
        setTimeout(() => { easRows.push(groupRow(group, readGroup.name, WAYS)); easWork = { group: null, running: false, progress: null, error: null }; }, 3000);
        return ok({ error: null });
      },
      update_in_mt5: (kind) => later({ ok: true, error: null, fetch: { pulled: true, note: "Got the newest version from GitHub.", app_changed: false },
        results: [{ folder: eaFolder, ok: true, error: "", skipped: false }] }, 1200)
        .then((r) => { Object.assign(kind === "zone" ? zone_ea : copier, { installed: true, install_state: "current" }); return r; }),
      set_ea_way: (group, entry, exits) => later(null, 400).then(() => {
        const r = easRows.find((x) => x.group === String(group));
        const w = WAYS.find((x) => x.entry === entry && x.exits === exits);
        if (!r || !w) return { ok: false, error: "That group's EA isn't on the list any more." };
        Object.assign(r, { setup: { entry, exits }, label: w.label, picked: true });
        return { ok: true };
      }),
      update_ea_setup: (group) => {
        easWork = { group, running: true, progress: "Grading the six ways on the group's old signals", error: null };
        setTimeout(() => { const r = easRows.find((x) => x.group === group); if (r) Object.assign(r, groupRow(group, r.name, WAYS)); easWork = { group: null, running: false, progress: null, error: null }; }, 2500);
        return ok({ error: null });
      },
      backup_now: () => ok({ path: "...\GoldSignals-backup.zip" }), set_backup_dir: () => ok(), open_backups: () => ok(),
      setup_save_keys: () => ok(), setup_send_code: () => ok(), setup_sign_in: () => ok(), setup_password: () => ok(), setup_cancel: () => ok(),
      setup_groups: () => ok({ groups: [{ id: -1001, name: "Gold VIP Signals" }, { id: -1002, name: "XAUUSD Free Group" }] }),
      setup_choose_group: () => ok(),
      trades: () => Promise.resolve({ mt5_ready: true, currency: "USD",
        groups: [{ group: "-1001", name: "Gold VIP Signals", orders: 3, won: 1, lost: 1, open: 1, win_pct: 50, profit: 4.6, floating: 2.1 },
          { group: "-1002", name: "XAUUSD Free Group", orders: 1, won: 0, lost: 1, open: 0, win_pct: 0, profit: -7.2, floating: 0 }],
        trades: [
          { group: "-1001", group_name: "Gold VIP Signals", signal_id: 3, ticket: 880004, at: at(9), lots: 0.01, price: 4182.4, sl: 4175, tp: null, auto: true, direction: "buy", state: "open", profit: 2.1, exit: null },
          { group: "-1002", group_name: "XAUUSD Free Group", signal_id: 41, ticket: 880003, at: at(70), lots: 0.01, price: 4207.1, sl: 4214.3, tp: 4190, auto: true, direction: "sell", state: "closed", profit: -7.2, exit: "sl" },
          { group: "-1001", group_name: "Gold VIP Signals", signal_id: 2, ticket: 880002, at: at(80), lots: 0.01, price: 4206.0, sl: 4225, tp: 4180, auto: false, direction: "sell", state: "closed", profit: -19.0, exit: "sl" },
          { group: "-1001", group_name: "Gold VIP Signals", signal_id: 2, ticket: 880001, at: at(80), lots: 0.01, price: 4206.0, sl: 4225, tp: 4190, auto: true, direction: "sell", state: "closed", profit: 23.6, exit: "tp" },
        ] }),
      view_group: (gid) => {
        if (!readGroups.some((g) => g.group === String(gid))) return ok({ ok: false, error: "The app isn't reading that group: add it on the Groups page." });
        readGroups.forEach((g) => { g.viewing = g.group === String(gid); if (g.viewing) g.new = 0; });
        return ok();
      },
      add_group: (gid, name) => {
        if (readGroups.length >= 6) return ok({ ok: false, error: "The app reads up to 6 groups at once: stop reading one first." });
        readGroups.forEach((g) => { g.viewing = false; });
        readGroups.push({ group: String(gid), name: name || `Group ${gid}`, auto: true, viewing: true, state: "catching_up", detail: "Catching up… 300 messages", new: 0 });
        return ok();
      },
      stop_group: (gid) => {
        if (readGroups.length < 2) return ok({ ok: false, error: "The app needs one group to read: add another one first." });
        const i = readGroups.findIndex((g) => g.group === String(gid));
        if (i >= 0) { const [gone] = readGroups.splice(i, 1); if (gone.viewing) readGroups[0].viewing = true; }
        return ok();
      },
      set_group_auto: (gid, on) => { const g = readGroups.find((x) => x.group === String(gid)); if (g) g.auto = !!on; return ok(); },
    },
  };
  if (["messages", "settings", "setup", "order", "guide", "ea-guide", "results", "groups", "trades"].includes(view)) window.__openSheet = view;
  if (view === "results-none") window.__openSheet = "results";
  if (view === "copier-off") window.__openSheet = "settings";
  if (view === "ea" || view === "ea-nogroup") window.__openSheet = "ea";
  if (["eas", "eas-paused", "eas-new"].includes(view)) window.__openSheet = "eas";
})();
