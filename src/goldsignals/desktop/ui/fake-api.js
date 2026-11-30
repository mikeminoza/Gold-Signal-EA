"use strict";
/* Development only: a stand-in for the Python bridge with sample data, for screenshots (dev.html#<view>). */
(function () {
  const view = (location.hash || "#main").slice(1);
  const now = new Date();
  const at = (minAgo) => new Date(now.getTime() - minAgo * 60000).toISOString();
  const signals = view === "practice" ? [] : [
    { id: 3, direction: "buy", entry_low: 4180, entry_high: 4185, sl: 4175, tps: [], tp_open: true, market: true, posted_at: at(6), status: "open",
      lot: { lots: 0.01, risk_amount: 10, risk_pct: 1, fits: true }, is_new: true, latest_update: { text: "Move SL to breakeven", at: at(5) } },
    { id: 2, direction: "sell", entry_low: 4205, entry_high: 4210, sl: 4225, tps: [4190, 4180], tp_open: true, market: true, posted_at: at(80), status: "open",
      lot: { lots: 0.01, risk_amount: 20, risk_pct: 2, fits: false }, is_new: false, latest_update: null },
    { id: 1, direction: "buy", entry_low: 4150, entry_high: 4155, sl: 4145, tps: [], tp_open: true, market: true, posted_at: at(60 * 20), status: "closed",
      lot: { lots: 0.01, risk_amount: 10, risk_pct: 1, fits: true }, is_new: false, latest_update: { text: "TP1 hit (+50 pips)", at: at(60 * 19) } },
  ];
  const details = {
    3: { updates: [{ text: "Move SL to breakeven", at: at(5) }], group_text: "Gold buy now @ 4180-4185\n\nSL: 4175\nTP: Open\n\n** entry slowly\n** manage your risk", edited: false, current_sl: { value: null, breakeven: true } },
    2: { updates: [], group_text: "Gold sell now @ 4210-4205\nSL: 4225\nTP1: 4190\nTP2: 4180\nTP3: Open", edited: false, current_sl: { value: 4225, breakeven: false } },
    1: { updates: [{ text: "TP1 hit (+50 pips)", at: at(60 * 19) }, { text: "Close the trade", at: at(60 * 18) }], group_text: "Gold buy now @ 4150-4155\nSL: 4145\nTP: Open", edited: false, current_sl: { value: 4145, breakeven: false } },
  };
  const settings = { risk_pct: 1.0, balance: 1000, bring_to_front: false };
  const reviews = { pending: [{ id: 9, text: "buy again if price comes back to 4160", posted_at: at(3) }],
    answered: [{ id: 7, text: "markets close early friday", label: "ignore", label_name: "Not a trade" }] };
  const ok = (x = {}) => Promise.resolve({ ok: true, ...x });
  window.pywebview = {
    api: {
      state: () => Promise.resolve({
        mode: view === "practice" ? "practice" : "live",
        status: view === "practice" ? { state: "not_set_up", detail: "", group: null } : { state: "reading", detail: "", group: "Gold VIP Signals" },
        setup: { has_keys: view !== "setup", logged_in: view !== "setup", group: view === "setup" ? null : -1001, ready: view !== "setup" && view !== "practice" },
        today: { signals: 2, updates: 1, last_message_at: at(3) },
        signals, reviews_pending: reviews.pending.length, settings,
      }),
      signal_detail: (id) => Promise.resolve(Object.assign({}, signals.find((s) => s.id === id), details[id])),
      reviews: () => Promise.resolve(reviews),
      answer_review: () => ok({ left: 0 }), set_risk: (v) => ok({ risk_pct: v }), set_balance: (v) => ok({ balance: v }),
      set_bring_to_front: () => ok(), mark_seen: () => ok(), copy: () => ok(), open_url: () => ok(),
      practice_post: () => ok({ kind: "signal" }), set_mode: () => ok(),
      setup_save_keys: () => ok(), setup_send_code: () => ok(), setup_sign_in: () => ok(), setup_password: () => ok(),
      setup_groups: () => Promise.resolve([{ id: -1001, name: "Gold VIP Signals" }, { id: -1002, name: "XAUUSD Free Group" }]),
      setup_choose_group: () => ok(),
    },
  };
  if (["review", "settings", "setup"].includes(view)) window.__openSheet = view;
})();
