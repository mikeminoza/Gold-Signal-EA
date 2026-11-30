# Signals in PnL Tracker — Design

Date: 2026-11-30
Status: **shelved on 2026-11-30**: the user decided PnL tracker stays a trade journal only. Signals get their own desktop app (see 2026-11-30-desktop-app.md).
Builds on: `2026-11-30-gold-signal-ea-design.md` (the signal app) and its Phase 1 code in this repo.
Visual reference: `mockups/2026-11-30-app-in-pnl-tracker.html` (approved screens; open it in a browser).

## 1. Intent and why

Phase 1 relays the group's signals to a private Telegram bot. The user wants a **real app screen** for them, in the
look of their own trading journal, **PnL tracker** (an Expo app with a Supabase backend, in
`C:\Users\Glophics\mike\skibidi\pnl-tracker`). They want to **view signals and control settings** there.

They chose:

- **One app, inside PnL tracker**, not a separate one. Signals and the trades taken from them belong together; the
  theme, sign-in and database already exist.
- **Data goes through PnL tracker's Supabase project.** The PC program uploads; the app reads and writes settings;
  the PC picks changes up. The app works when the PC is off.
- **The Signals tab starts with a "Today" card**, then the feed.
- **Telegram pings stay** as the instant alert, with an on/off switch in the app.

## 2. Goals

1. **Signals tab** in PnL tracker:
   - a "PC online" status
   - a "N messages to review" banner when reviews are waiting
   - a Group / AI toggle (AI disabled, marked "later")
   - a **Today card**: signals today, updates today, time of the last message
   - a **feed** of group signals, newest first. Each card shows direction, entry range, SL, TP, lot and risk, the
     latest update, and an over-limit warning when even the minimum lot breaks the risk limit.
2. **Signal details** (opens over the tabs, like a trade does):
   - the entry range large
   - SL / TP / lot / risk tiles
   - a timeline of updates, edits and deletion
   - the group's original text
3. **Review screen** (opens from the banner): each message the reader couldn't understand, with
   **Signal / Update / Not a trade**, plus a list of recent answers. Answers reach the PC program and become reader
   tests, exactly like answers given in Telegram.
4. **Account › Signals** section:
   - PC program status (online, or last seen)
   - risk per trade (− / + stepper)
   - balance for lot sizes
   - the Telegram pings switch
   - how much of the group the reader understands
   - a **"Connect your PC"** flow
   - Auto-trade controls shown greyed out, marked "Stage 2"
5. **Two-way sync through Supabase:**
   - the PC uploads signals, updates, review items and a status heartbeat
   - the app writes settings and review answers
   - the PC applies them within about a minute
6. **The app works with the PC off.** History stays visible; status shows "offline, last seen …". Changes made in the
   app while offline are kept and sent when the connection returns.
7. **Practice mode feeds the app's signal screens too.** Signals, updates and review items are marked as practice and
   can be cleared, so the user can try the screens before connecting the real group. Practice never touches the
   cloud's settings or PC status (§7.2).

## 3. Non-goals

- Push notifications from the app. Telegram stays the instant channel; app notifications may come later.
- AI signals (Stage 5) and auto-trade (Stage 2). Their controls are shown disabled, as in the mockup.
- Other users, sharing, or a separate app.
- Uploading chatter or the full message archive. Only signals, updates, review items and status leave the PC.
- Live streaming (Supabase Realtime). Refreshing on focus and on a timer is enough, since Telegram covers instant
  alerts.

## 4. Anti-goals (failure even if it technically works)

- **The app and the PC silently disagreeing about risk or balance.** Lot sizes would then differ from what the user
  thinks. Settings must converge, and the app must say when a change hasn't reached the PC yet.
- **Harming the existing journal.** Signals code must not touch the trades store, its outbox, or existing tables, and
  must not slow those screens.
- **Secrets in the app or in git.** The PC's sync key lives only in the PC's `.env`; the app only ever holds the
  publishable key it already has.
- **A review answer lost, applied twice, or Telegram and app answers fighting.** The last answer wins, everywhere.
- **The PC program depending on the cloud.** If Supabase is unreachable, relaying and Telegram carry on and uploads
  queue up.

## 5. Constraints and known facts

- **PnL tracker** (separate git repo, its own `AGENTS.md`):
  - Expo SDK 58, React Native 0.88, Expo Router, zustand, `@supabase/supabase-js` v2, TypeScript
  - add packages with `npx expo install`; check the versioned Expo docs before using Expo APIs; run lint and
    typecheck before calling anything done
  - tabs live in `src/app/(tabs)/` (`index`, `calendar`, `trades`, `account`), drawn by `src/components/tab-bar.tsx`,
    which inserts the green "log a trade" button after the first two tabs
  - pushed screens are Stack modals declared in `src/app/_layout.tsx` (`trade`, `import`, `mt5`)
  - theme tokens are in `src/lib/theme.ts`; shared UI is in `src/components/ui.tsx` (`Txt`, `Button`, `Segmented`,
    `Field`, …)
  - trades use an offline-first store with an outbox (`src/lib/store.ts`)
  - sync keys: `sync_keys` table (SHA-256 hashes) plus `createSyncKey(label)` in `src/lib/sync-keys.ts`, used by the
    MT5 EA through the security-definer function `mt5_ingest(p_key, p_trades)` (see
    `supabase/migrations/20261202000000_mt5_sync.sql`)
  - migrations are run **by hand** in the Supabase SQL editor, in order (README)
- **PC program** (this repo): Python 3.12, SQLite, Telethon.
  - The pipeline already keys every alert, keeps undelivered alerts in `pending_alerts`, and runs a sweep every 180 s.
  - Risk and balance live in the local `settings` table (`risk_pct`, `balance`), set by `/risk` and `/balance` in
    Telegram.
  - Practice mode uses `data/practice.db`.
- **Supabase:** free tier, row level security on everything. The publishable key is public by design.
- **Tab bar:** goes from 5 buttons to 6 (Overview, Calendar, +, Trades, **Signals**, Account). That's tight; it must
  fit at 360 pt width without overlapping.

## 6. Approaches

| | Approach | Trade-off |
|---|---|---|
| **A** | **Through PnL tracker's Supabase (picked).** The PC uploads with a sync key, like the MT5 EA. The app reads and writes with the normal login. The PC pulls settings and answers. | Works anywhere, and with the PC off. Reuses login, theme and patterns. A copy of the signals lives in the user's own Supabase project, private to their account. |
| B | Phone talks to the PC directly (local server plus a tunnel like Tailscale). | No cloud copy. But the app is empty whenever the PC is off, it needs setup on both devices, and none of PnL tracker's sync can be reused. |

Earlier decisions in the same conversation: **one app inside PnL tracker** (not a separate app, not only Telegram),
and the **Today card** at the top of Signals (not straight into the feed).

## 7. Design

### 7.1 Database (new migration in PnL tracker: `supabase/migrations/20261203000000_signals.sql`)

Every table has `user_id uuid references auth.users on delete cascade`, row level security, and "users read their
own rows" policies. Rows written by the PC carry `is_practice boolean` (practice-mode rows), and every PC-written row
has an `external_id` that is unique per user. Ids are `tg:<chat id>:<message id>`, or `practice:<message id>`.

| Table | What it holds | Who writes |
|---|---|---|
| `signals` | One row per group signal: direction, entry low/high, SL, TPs, TP open, market/pending, posted time, the group's text (≤ 4,000 chars), the lot / risk $ / risk % / fits values the PC computed (**nullable**: empty for history uploaded on first connection, §7.2), status (`open` / `closed` / `cancelled` / `deleted`), last edit time. | PC only |
| `signal_updates` | One row per follow-up: kinds, new SL / breakeven, pips, TP index, posted time, the group's text, and the signal it belongs to (nullable when unmatched). | PC only |
| `signal_reviews` | One row per unreadable message: the text, posted time, `label` (`signal` / `followup` / `ignore` / null), when it was answered and where (`app` / `telegram`). | PC creates rows; **the app may set the label fields** on its own rows |
| `signal_settings` | One row per user: `risk_pct` (0.1–5), `balance` (> 0, or null), `telegram_pings` (default true), `updated_at`, `updated_by` (`app` / `pc`). | Both |
| `signal_status` | One row per user: `last_seen_at`, messages saved, parsed %, last message time, `applied_settings_at` (the `signal_settings.updated_at` the PC last applied), program version. | PC only |

- **PC access** goes through two security-definer functions. They check the key exactly as `mt5_ingest` does,
  reusing the `sync_keys` table, with keys labelled "Gold Signals PC":
  - `signals_push(p_key text, p_payload jsonb)`: upserts batches of signals, updates, reviews, settings (when changed
    by Telegram) and status. At most 500 items per call, idempotent by `external_id`. Returns counts.
  - `signals_pull(p_key text, p_since timestamptz)`: returns the settings row and every review label changed since
    `p_since`, plus the server time to use as the next `p_since`.
  - A third function, `signals_clear_practice()`, deletes the caller's practice rows. The app calls it with the
    normal login.
- **Granted to** `anon, authenticated`, like `mt5_ingest`. Wrong keys raise the same "unknown sync key" error.

### 7.2 PC program (this repo)

- **New `cloud.py`**, holding a `CloudSync` object:
  - **Outbox:** a local `cloud_outbox` table (kind, external id, JSON payload, created time). The pipeline enqueues
    after every change that the app shows: new signal, new update, linking, edit, deletion, status change, review
    item, review label given in Telegram, and settings changed with `/risk` or `/balance`.
  - **`flush()`** sends the outbox in batches through `signals_push` over HTTPS, and deletes items only after the
    server confirms. A failure keeps them for the next try. It runs right after each enqueue (best effort) and on
    every sweep.
  - **`pull()`** every 30 s, through `signals_pull`:
    - Settings: whichever side changed most recently wins (`updated_at`). When the app's change is newer, it is saved
      locally, and `applied_settings_at` goes up with the next status push.
    - Review labels: applied with `label_review`. The latest answer wins, whether it came from the app or Telegram.
  - **Heartbeat:** a status push every 60 s. The app shows "online" when `last_seen_at` is under 3 minutes old.
  - **First connection:** uploads every stored signal, update and pending review, so the app has the full history.
- **Settings have change times.** From now on the local settings table records when `risk_pct` or `balance` last
  changed (and who changed it), so "most recent wins" always has two timestamps to compare.
  - **First real connection:** if the cloud already has a settings row, it wins, because the user set it
    deliberately in the app. Otherwise the PC's values create the row.
- **Lot sizes are stored, not only shown in Telegram.** A new local table keeps, per signal and version: lots, risk $,
  risk %, fits, and the balance and risk used.
  - It's computed whenever a signal is processed live, alerted or not, with the settings in force at that moment.
  - It's computed again when an edit changes the signal; the edit alert then shows the new lot too.
  - It's uploaded with the signal.
  - History uploaded on first connection has no stored lot, and the app shows "—" there rather than inventing one.
- **Telegram pings off:** the bot sends no alerts or review prompts.
  - Alerts are still recorded as sent, so turning pings back on doesn't replay a backlog.
  - Bot commands still work.
- **Configuration:** `.env` gains `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` and `SIGNALS_SYNC_KEY`. Set all three, or
  none; with none, the cloud is off and Phase 1 behaves exactly as today.
- **Practice mode uploads signals, updates and review items only**, with `is_practice = true` and ids
  `practice:<message id>`. It never pushes settings or status and never pulls settings, so `/risk` typed while
  practising can't change how real signals are sized, and "PC online" always means the real program. The
  `signal_settings` and `signal_status` tables therefore stay one row per user.
- **HTTP library:** `httpx` (async), the one new dependency.

### 7.3 App (PnL tracker)

- **Routes:**
  - `src/app/(tabs)/signals.tsx`, a tab titled "Signals", placed between Trades and Account
  - `src/app/signal/[id].tsx` (modal)
  - `src/app/review.tsx` (modal)
  - `src/app/signals-pc.tsx` (modal): the connect flow. Modelled on `mt5.tsx`, it creates a sync key labelled "Gold
    Signals PC" and shows the three values to paste into the PC's `.env`.
- **Tab bar:**
  - a bolt `SignalsIcon` in `icons.tsx` and the icon map
  - a red badge with the pending review count on the Signals tab, which needs a small badge option in `TabBar`
- **Store:** a new `src/lib/signals.ts` zustand store, separate from the trades store, persisted to AsyncStorage so
  the last data shows offline.
  - **Holds:** recent signals (up to 200) with their updates, pending and recently answered reviews, the status row,
    and the settings row.
  - **Refresh:** on tab focus, app foreground, pull-to-refresh, and every 30 s while the Signals tab or Review is on
    screen.
  - **Writes** (settings, review labels) go through the store's own small outbox, retried on reconnect, so offline
    changes aren't lost.
- **Divergence shown, not hidden:**
  - If `signal_settings.updated_at` is newer than `signal_status.applied_settings_at`, the Account › Signals section
    says "Not on your PC yet". If the PC is offline too, it says "Your PC will pick this up when it's back online".
  - Each signal card shows the lot the PC computed when it processed the signal; old cards don't change when
    settings change. Cards from uploaded history show "—" for the lot.
- **States:**
  - **Not connected** (no status row): an empty Signals tab with a "Connect your PC" button.
  - **Practice rows:** a PRACTICE pill, and Account › Signals has "Clear practice signals".
  - **No signals yet today:** the Today card shows zeros.
- **Look:** the mockup, built only from PnL tracker's theme tokens and shared components. Buy is `gain`, sell is
  `loss`, the over-limit warning is `loss` on a soft background, and numbers use Inter with tabular figures.

## 8. Order of work

1. **Database migration** in PnL tracker. The user runs it in the SQL editor.
2. **PC side** (`cloud.py`, pipeline hooks, the pings switch, practice upload), tested against a fake server.
3. **App:** the store, Signals tab, details, Review, Account section, connect flow, and tab badge.
4. **End to end:**
   - With practice mode: type messages to the bot, and see them in the app.
   - On the first real `run`: change risk in the app, and see `/status` in Telegram agree. Settings never sync from
     practice.

## 9. Left to the builder

- Exact SQL types and limits; batch sizes and intervals within the bounds above.
- Component breakdown; store shape; error copy and empty-state wording.
- How the badge is added to `TabBar`; the bolt icon's drawing.
- Test layout in both repos.

## 10. Calls Claude made (for the user to check)

1. **The PC's sync key reuses PnL tracker's existing `sync_keys` table.** It's labelled "Gold Signals PC" and is
   revocable in the app like the MT5 key.
2. **No app push notifications in this phase.** Telegram stays the instant ping.
3. **The app refreshes on focus and every 30 s** while visible; no live streaming.
4. **Settings: the most recent change wins** (app or Telegram), and the app shows when the PC hasn't applied it yet.
5. **Signal cards keep the lot computed when the PC processed the signal.** It's recomputed only when the group edits
   that signal; changing balance affects new signals only. History from before the app was connected shows "—".
6. **Telegram pings off silences alerts and review prompts.** Commands still work, and turning pings back on doesn't
   replay a backlog.
7. **Practice mode uploads signals, updates and review items, marked PRACTICE, with a clear button.** It never syncs
   settings or status.
8. **Only signals, updates, review items and status are uploaded.** Chatter and the archive stay on the PC.
9. **The Signals tab sits between Trades and Account.**
10. **On the first real connection, settings already in the cloud win over the PC's.** From then on, the most recent
    change wins.

## 11. Decisions from the user

1. View signals **and** control settings in the app.
2. **One app, inside PnL tracker,** in its theme.
3. **Today card** at the top of the Signals tab.
4. **Data through Supabase** (approach A).
5. The four mockup screens (Signals tab, signal details, Review, Account › Signals) are the reference.
