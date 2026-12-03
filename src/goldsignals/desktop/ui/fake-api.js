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
  const reviews = { pending: [{ id: 9, text: "buy again if price comes back to 4160", posted_at: at(3) }],
    answered: [{ id: 7, text: "markets close early friday", label: "ignore", label_name: "Not a trade" }] };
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
        signals, reviews_pending: reviews.pending.length, settings, mt5, select: null, start_with_windows: true,
        guide: { balance_set: true, practice_tried: true, keys_saved: false, telegram_ready: false, mt5_ready: true, demo_order: false, start_with_windows: true, backup_done: true, dismissed: false,
          ea_installed: zone_ea.installed, ea_push_ready: zone_ea.push_ready, ea_attached: zone_ea.fresh, ea_push_arrived: false, ea_auto: zone_ea.auto },
        zone_ea,
        backup: { dir: String.raw`C:\Users\you\OneDrive\Gold Signals backups`, last_at: at(60 * 5), error: null },
      }),
      signal_detail: (id) => Promise.resolve(Object.assign({}, signals.find((s) => s.id === id), details[id])),
      reviews: () => Promise.resolve(reviews),
      answer_review: () => ok({ left: 0 }), set_risk: (v) => ok({ risk_pct: v }), set_balance: (v) => ok({ balance: v }),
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
  if (["review", "settings", "setup", "order", "guide", "ea-guide"].includes(view)) window.__openSheet = view;
})();
