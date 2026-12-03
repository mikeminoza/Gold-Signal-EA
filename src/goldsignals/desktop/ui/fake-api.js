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
  const settings = { risk_pct: 1.0, balance: 1000, bring_to_front: false, max_lot: 0.1, late_after_minutes: 5 };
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
    problem: eaStale ? "The EA isn't on a chart (last seen 12 min ago)." : null };
  const eaFolder = String.raw`C:\Users\you\AppData\Roaming\MetaQuotes\Terminal\FAD0FCCA9AC8F69D35CA12142C718BEA`;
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
        signals, gemini, settings, mt5, select: null, show_message: null, start_with_windows: true,
        guide: { balance_set: true, practice_tried: true, keys_saved: false, telegram_ready: false, mt5_ready: true, demo_order: false, start_with_windows: true, backup_done: true, gemini_ready: gemini.configured, dismissed: false,
          ea_installed: zone_ea.installed, ea_push_ready: zone_ea.push_ready, ea_attached: zone_ea.fresh, ea_push_arrived: false, ea_auto: zone_ea.auto },
        zone_ea,
        backup: { dir: String.raw`C:\Users\you\OneDrive\Gold Signals backups`, last_at: at(60 * 5), error: null },
      }),
      signal_detail: (id) => Promise.resolve(Object.assign({ source: "rules" }, signals.find((s) => s.id === id), details[id])),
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
      set_risk: (v) => ok({ risk_pct: v }), set_balance: (v) => ok({ balance: v }),
      set_bring_to_front: () => ok(), mark_seen: () => ok(), copy: () => ok(), open_url: () => ok(),
      set_signal_taken: (id, taken) => {
        const s = signals.find((x) => x.id === id);
        if (!taken && s.orders.length) return ok({ ok: false, error: `You placed this signal from Gold Signals (ticket #${s.orders[0].ticket}), so it was taken. Close the trade in MT5 if you don't want it.` });
        s.not_taken = !taken;
        return ok({ not_taken: !taken });
      },
      practice_post: () => ok({ kind: "signal" }), set_mode: () => ok(),
      prepare_order: () => ok({
        order: { signal_id: 3, direction: "buy", symbol: "XAUUSD", lots: 0.01, sl: 4182.5, tp: null, price: 4188.4 },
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
      remove_zone_ea: () => later({ ok: true, error: null, results: [{ folder: eaFolder, ok: true, error: "" }] }, 600)
        .then((r) => { Object.assign(zone_ea, { installed: false, install_state: "none" }); return r; }),
      set_ea_push_arrived: () => ok(),
      backup_now: () => ok({ path: "...\GoldSignals-backup.zip" }), set_backup_dir: () => ok(), open_backups: () => ok(),
      setup_save_keys: () => ok(), setup_send_code: () => ok(), setup_sign_in: () => ok(), setup_password: () => ok(), setup_cancel: () => ok(),
      setup_groups: () => ok({ groups: [{ id: -1001, name: "Gold VIP Signals" }, { id: -1002, name: "XAUUSD Free Group" }] }),
      setup_choose_group: () => ok(),
    },
  };
  if (["messages", "settings", "setup", "order", "guide", "ea-guide"].includes(view)) window.__openSheet = view;
})();
