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
