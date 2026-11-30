# Gold Signals Desktop App — Plan

**User's words:** PnL tracker stays a trade journal only. "There should be another app for the telegram signal reader
that makes signals from the group chat", "so I can manually copy it without opening the telegram". The user said
"do it" after the desktop mockup (`docs/superpowers/specs/mockups/2026-11-30-desktop-app.html`), handing over the
remaining calls.

**Goal:** a Windows desktop app that reads the group (with the Phase 1 engine) and shows each signal with Copy buttons
for lot / SL / TP / entry, plus Windows notifications. No Telegram bot and no command line needed.

**Calls made (no user answer):**
1. **New-signal behavior:** option A, a toast with a sound. A setting "Bring window to front" gives option B.
2. **Lot sizes are computed live** from the current risk and balance, since the user copies now. No stored lots.
3. **The Telegram bot is optional** (the CLI `run`/`practice` keep working). The app doesn't need `TG_BOT_TOKEN`.
4. **Practice mode inside the app:** paste a message and it's processed like a group post, into `data/practice.db`.
   The app opens in practice mode until Telegram is set up.
5. **Setup inside the app:** api_id / api_hash, then phone, code and 2FA password, then pick the group. Values are
   written to `.env` and `config.toml`, so the CLI keeps working.

**Stack:** pywebview 6.2.1 (WebView2), windows-toasts 1.4.0, the existing engine. The UI is HTML/CSS/JS in
`src/goldsignals/desktop/ui/`, styled like the mockup and PnL tracker.

**Branch:** `desktop-app` (from `phase1-collector-reader-bot`). Commits are `Gold Signals: …` plus the Co-Authored-By
trailer. Tests come first for every Python module; the UI is checked with headless Edge screenshots against a fake
API (`ui/dev.html`).

## Tasks

1. **`desktop/api.py` `DesktopApi`:** state queries and actions, pure, with tests.
   - `state()`: mode, status, today, up to 100 signals with a live lot and the latest update, the pending review
     count, settings
   - `signal_detail(id)`
   - `reviews()`
   - `answer_review(id, label)`
   - `set_risk`, `set_balance`, `set_bring_to_front`
   - `mark_seen`
2. **`desktop/notify.py`:**
   - `DesktopNotifier`, implementing `Notifier`, with an injectable toaster: title is the first alert line, body the
     next lines.
   - It records new-signal events for the NEW badge and auto-select.
   - Optional bring-to-front callback.
   - `set_clipboard(text)` through ctypes, with a round-trip test.
3. **`desktop/engine.py`:**
   - a background thread with its own asyncio loop, running catch-up, live events and the sweep under `keep_running`,
     with `DesktopNotifier`
   - reports status (`connecting` / `reading` / `offline` / `error`)
   - `practice_message(text)` runs the practice pipeline
   - shares a `serve()` core with the CLI `run`, which is refactored and must stay green
4. **`desktop/setup.py` `SetupFlow`:**
   - `save_api_keys`, `send_code`, `sign_in(code)`, `sign_in_password`, `list_groups`, `choose_group`
   - an injectable client factory, tested with fakes
   - `config.load_settings` makes `TG_BOT_TOKEN` optional (required only by the bot commands)
5. **UI:** `index.html`, `style.css`, `app.js`, with views for setup, main (list and detail with Copy), review,
   settings and practice. `dev.html` plus `fake-api.js` for screenshots.
6. **`desktop/app.py`:**
   - the pywebview window and JS bridge
   - toast click → restore and focus
   - `python -m goldsignals app`, plus `Gold Signals.bat` (pythonw, no console)
   - README section
7. **Final:** full suite, screenshots of every view, a fresh reviewer, then a short report to the user.

## Round 2: features the user picked (2026-11-30)

The user chose: keep reading in the background, live price with an entry check, and a one-click order to MT5. The
"Late" badge and the fill-price lot calculator come along.

**Calls made and told to the user:**
- Every order needs a confirm box showing the exact order, the MT5 account and a DEMO/REAL label.
- A max-lot setting (default 0.10).
- Refuse when MT5 isn't ready.
- TP is none when "Open", otherwise TP1.
- Late signals warn but are allowed.
- The gold symbol is auto-detected.

**MT5 on this PC:** `terminal64.exe` is running, but `initialize()` returned `(-6, 'Terminal: Authorization failed')`,
meaning it isn't logged in right now. All MT5 code is therefore tested against a fake `mt5` module, and the real check
is the user's.

8. **Background and tray** (`pystray` + Pillow):
   - Closing the window hides it; a tray icon offers Open, Start with Windows (HKCU Run key) and Quit.
   - The reader keeps running.
   - The first hide shows a toast: "still running in the tray".
9. **`mt5link.py` `Mt5Link(mt5_module=None)`:**
   - Wraps `MetaTrader5` behind a lock (it's process-global).
   - `status()`: `not_installed` / `not_running` / `not_logged_in` / `ready`, plus the account's demo/real, hedging,
     currency, server and masked login.
   - `symbol()`: auto-detects `*XAU*` / `*GOLD*`.
   - `price()`: bid / ask / time.
   - `place_order(direction, lots, sl, tp, comment)`: a market deal, with filling mode taken from the symbol,
     deviation 20, and magic `20261130`.
   - Validates volume (min / step / max-lot) and the SL side.
10. **Entry check (pure):** `entry_check(direction, low, high, sl, bid, ask)` returns `in_range` / `better` / `late` /
    `past_sl`, the distance from the range, and the distance to the SL. A buy uses the ask; a sell uses the bid.
11. **One-click order:**
    - `prepare_order(id)` returns the confirm payload (order, live price, check, account, warnings).
    - `place_order(id, lots)` executes it and records an `orders(signal_id, ticket, at, lots, price)` row. The UI then
      shows "Placed ✓ #ticket" and warns before placing the same signal twice.
12. **Polish:**
    - a "Late · N min" badge in the details when opened more than `late_after_minutes` after posting
    - `lot_for_fill(id, fill_price)` gives the real risk at the user's actual fill price
13. **UI:**
    - a live price box and the "Place in MT5" button with its confirm sheet in the details
    - Settings › MT5: status, symbol, max lot, and the Start with Windows switch
    - screenshots through `dev.html`
14. **EA data recorder.** The user said "especially the EA, from data gathered in the Telegram, to be used in the
    future". On each live signal, when MT5 is ready:
    - store a market snapshot (bid, ask, spread, time) in `signal_snapshots`
    - track the outcome while the signal is open (best and worst price reached, whether and when the SL or first TP
      was hit) in `signal_outcomes`, updated by the price poller
    - an "Export EA data" button in Settings writes a CSV joining signals, updates, snapshots and outcomes
    - Calls: a CSV in `data/exports/`; tracking stops 48 h after the signal or when it closes
