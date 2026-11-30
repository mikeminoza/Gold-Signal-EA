# Signals in PnL Tracker — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show the group's signals in PnL tracker and let the user control risk, balance, Telegram pings and review
answers from the app, synced through Supabase with the PC program.

**Architecture:** Three parts sharing one contract, the **payload** in §Contract:

- **Part A** adds tables and three RPC functions to PnL tracker's Supabase project.
- **Part B** gives the Python PC program a `CloudSync` that uploads signals, updates, reviews, settings and a
  heartbeat, and pulls the app's settings and review answers.
- **Part C** adds a separate zustand store and four screens to the Expo app.

Server time stamps every change, so no clock comparisons cross machines.

**Tech Stack:** Supabase Postgres (RLS, security-definer functions); Python 3.12 + httpx; Expo SDK 58 / Expo Router /
zustand / supabase-js v2 / TypeScript; pytest; jest-expo.

**Spec:** `C:\Users\Glophics\mike\skibidi\gold-signal-ea\docs\superpowers\specs\2026-11-30-signals-in-pnl-tracker-design.md`.
Visual reference: `docs/superpowers/specs/mockups/2026-11-30-app-in-pnl-tracker.html`.

## Global Constraints

- **Two repos, two branches:**
  - `gold-signal-ea`: branch `signals-cloud-sync` from the current `phase1-collector-reader-bot` HEAD.
  - `pnl-tracker`: branch `signals` from `master` (`b953fd2`). Never commit to `pnl-tracker` `master`.
  - Never push without the user asking.
- **Commit messages:** `Gold Signals: <description>` in gold-signal-ea, `PnL Tracker: <description>` in pnl-tracker.
  Both end with the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never the word `feature:`.
- **PnL tracker's `AGENTS.md` rules:**
  - add packages with `npx expo install`
  - read the versioned docs at `https://docs.expo.dev/versions/v58.0.0/` before using any Expo API
  - run `npx expo lint` and `npx tsc --noEmit` before calling a task done
  - routes live only in `src/app/`
- **Theme:** only tokens from `src/lib/theme.ts` (`usePalette`, `Font`, `Space`, `Size`, `Radius`, `alpha`). Buy uses
  `gain`, sell uses `loss`, the over-limit warning is `loss` on `alpha(loss, 0.14)`, and numbers use
  `fontVariant: ['tabular-nums']`.
- **The signals code never touches the trades store** (`src/lib/store.ts`), its outbox, or existing tables.
- **Only the publishable key ever goes in the app.** The PC sync key lives only in gold-signal-ea's `.env`.
- **Timestamps:** every `updated_at`, `labelled_at` and `last_seen_at` is set by Postgres `now()`. No client clock is
  trusted for ordering.
- **Fixed values:**
  - "PC online" means `last_seen_at` is under **3 minutes** old
  - the PC pulls every **30 s** and sends a heartbeat every **60 s**
  - the app refreshes every **30 s** while visible, and holds up to **200** signals
  - risk is **0.1–5** in steps of **0.1**
  - at most **500** items per push
  - group text at most **4,000** characters
- **External ids:** `tg:<chat id>:<message id>` (real) or `practice:<message id>`. Practice never sends or pulls
  `settings` or `status`.
- **Settings ordering (refines spec §7.2):** the spec has the PC keep local change times. This plan uses server-stamped
  `updated_at`/`updated_by`, plus the rule "a settings change still waiting in the PC's outbox is newer than anything
  pulled". That gives the same "most recent change wins" without ever comparing the PC's clock with the server's. The
  first-connection rule (cloud row wins, otherwise the PC's values create it) is unchanged.

## Contract (shared by Parts A, B and C)

`signals_push(p_key text, p_payload jsonb) returns jsonb` takes a payload of this shape. Every key is optional; lists
are capped at 500 items in total.

```json
{
  "signals":  [{"external_id": "tg:-100123:42", "is_practice": false, "direction": "buy",
                "entry_low": 4180.0, "entry_high": 4185.0, "sl": 4175.0, "tps": [], "tp_open": true, "market": true,
                "posted_at": "2026-11-30T08:55:00Z", "group_text": "Gold buy now @ 4180-4185 ...",
                "lot": 0.01, "risk_amount": 10.0, "risk_pct": 1.0, "fits": true,
                "status": "open", "edited_at": null}],
  "updates":  [{"external_id": "tg:-100123:43", "is_practice": false, "signal_external_id": "tg:-100123:42",
                "kinds": ["move_sl"], "new_sl": null, "to_breakeven": true, "pips": null, "tp_index": null,
                "posted_at": "2026-11-30T08:56:00Z", "group_text": "Move SL to BE"}],
  "reviews":  [{"external_id": "tg:-100123:50", "is_practice": false, "group_text": "buy again if ...",
                "posted_at": "2026-11-30T09:02:00Z", "label": null}],
  "settings": {"risk_pct": 1.0, "balance": 1000.0},
  "status":   {"messages_saved": 4812, "parsed_pct": 97.0, "last_message_at": "2026-11-30T09:02:00Z",
               "applied_settings_at": "2026-11-30T08:00:00Z", "version": "0.2.0"}
}
```

It returns `{"signals": n, "updates": n, "reviews": n}`.

`signals_pull(p_key text, p_since timestamptz) returns jsonb` returns:

```json
{"server_time": "…", "settings": {"risk_pct": 1.0, "balance": 1000.0, "telegram_pings": true,
                                   "updated_at": "…", "updated_by": "app"} ,
 "labels": [{"external_id": "tg:-100123:50", "label": "ignore", "labelled_at": "…"}]}
```

- `settings` is `null` when no row exists.
- `labels` lists only rows with `labelled_via = 'app'` and `labelled_at > p_since`.

## Review Focus

1. **Supabase unreachable for hours while signals keep coming.** The PC queues everything and sends it in batches of at
   most 500 once back, oldest first, with nothing lost or duplicated. *Test: Task 3
   `test_flush_sends_large_backlog_in_batches`.*
2. **The phone is offline when the user changes risk or answers a review.** The change shows at once, is kept across
   app restarts, and is sent when back online. *Test: Task 6 `applyPending` tests.*
3. **The PC's and phone's clocks disagree.** Ordering and "PC online" use only server times. *Tests: Task 1 smoke
   `server stamps`; Task 4 `test_pull_ignores_pc_clock`.*
4. **The same review is answered in Telegram and in the app.** The answer that reaches the server last wins on both
   sides; the PC never clears an app answer by pushing `null`. *Tests: Task 1 smoke `null never clears label`; Task 4
   `test_app_label_applied_locally`.*
5. **Signing out, or signing in as another account.** No signals, settings or queued writes from the previous user
   remain. *Test: Task 6 `resetForOwner` test.*

---

## Part A — Database (repo: `pnl-tracker`, branch `signals`)

### Task 1: Signals migration and smoke test

**Files:**
- Create: `pnl-tracker/supabase/migrations/20261203000000_signals.sql`
- Create: `pnl-tracker/supabase/tests/signals_smoke.sql` (run by hand; everything inside `begin … rollback`)
- Modify: `pnl-tracker/README.md` (setup step: run the new migration)

**Interfaces:**
- Produces: the tables, functions and grants below, used by Tasks 3–4 (PC) and 7–11 (app).

**Tables.** Each has `user_id uuid not null default auth.uid() references auth.users (id) on delete cascade`, RLS
enabled, and a `"Users read their own …"` select policy `(select auth.uid()) = user_id`.

| Table | Columns (besides `user_id`) | Keys and checks |
|---|---|---|
| `signals` | `id uuid pk default gen_random_uuid()`, `external_id text`, `is_practice bool not null default false`, `direction text`, `entry_low numeric`, `entry_high numeric`, `sl numeric`, `tps numeric[] not null default '{}'`, `tp_open bool not null`, `market bool not null`, `posted_at timestamptz not null`, `group_text text not null`, `lot numeric`, `risk_amount numeric`, `risk_pct numeric`, `fits bool`, `status text not null`, `edited_at timestamptz`, `updated_at timestamptz not null default now()` | unique `(user_id, external_id)`; `direction in ('buy','sell')`; `status in ('open','closed','cancelled','deleted')`; `char_length(group_text) <= 4000`; index `(user_id, posted_at desc)` |
| `signal_updates` | `id`, `external_id`, `is_practice`, `signal_external_id text`, `kinds text[] not null`, `new_sl numeric`, `to_breakeven bool not null default false`, `pips numeric`, `tp_index int`, `posted_at`, `group_text`, `updated_at` | unique `(user_id, external_id)`; index `(user_id, signal_external_id)` |
| `signal_reviews` | `id`, `external_id`, `is_practice`, `group_text`, `posted_at`, `label text`, `labelled_at timestamptz`, `labelled_via text`, `updated_at` | unique `(user_id, external_id)`; `label in ('signal','followup','ignore')`; `labelled_via in ('app','telegram')` |
| `signal_settings` | `user_id` is the **primary key**, `risk_pct numeric not null default 1.0`, `balance numeric`, `telegram_pings bool not null default true`, `updated_at timestamptz not null default now()`, `updated_by text not null default 'app'` | `risk_pct between 0.1 and 5`; `balance is null or balance > 0`; `updated_by in ('app','pc')` |
| `signal_status` | `user_id` pk, `last_seen_at timestamptz not null`, `messages_saved int`, `parsed_pct numeric`, `last_message_at timestamptz`, `applied_settings_at timestamptz`, `version text` | — |

**What the app may write:**
- `signal_reviews`: `grant update (label, labelled_via)` to `authenticated`, plus an update policy for own rows.
- `signal_settings`: `grant insert, update (risk_pct, balance, telegram_pings)` to `authenticated`, plus insert and
  update policies for own rows.
- No other app writes.

**Triggers** (`before insert or update`, set on the server):
- `signal_settings`: `updated_at = now()`. `updated_by` becomes `'app'` unless the function set it to `'pc'`; use
  `current_setting('goldsignals.writer', true)` set to `'pc'` inside `signals_push`.
- `signal_reviews`: when `label` changes, `labelled_at = now()`, and `labelled_via` defaults to `'app'` unless set to
  `'telegram'` by `signals_push`.
- All PC tables: `updated_at = now()`.

**Functions** (`security definer`, `set search_path = ''`, like `mt5_ingest`):
- **`signals_push(p_key text, p_payload jsonb)`:**
  - Key check: copy `mt5_ingest`'s block exactly, with the message "Unknown sync key. Create one in the app under
    Account › Signals › Connect your PC."
  - Raise `22023` when the total items exceed 500.
  - Update `sync_keys.last_used_at`.
  - Upsert `signals` and `signal_updates` on `(user_id, external_id)` (`do update` of every column).
  - Insert `signal_reviews`, **on conflict update `group_text` always, but `label` only when the incoming label is not
    null**, setting `labelled_via = 'telegram'` then.
  - When `settings` is present: upsert the row with `updated_by = 'pc'`.
  - When `status` is present: upsert with `last_seen_at = now()`.
  - Truncate `group_text` to 4,000 characters.
- **`signals_pull(p_key text, p_since timestamptz)`:** same key check. Returns the contract's shape.
- **`signals_clear_practice()`:** no key; deletes `auth.uid()`'s rows where `is_practice` from the three PC tables, and
  returns the count. Granted to `authenticated` only.
- **Grants:** revoke `execute` from `public` on all three; grant `signals_push` and `signals_pull` to
  `anon, authenticated`.

- [ ] **Step 1: Write `signals_smoke.sql`.** It runs inside `begin; … rollback;` in the SQL editor:
  1. Insert a test key into `sync_keys` for an existing user picked with `select id from auth.users limit 1`.
  2. Check that a wrong key raises `28000`.
  3. Push one signal, one update and one unlabelled review, plus settings and status.
  4. Push the same review with a label; then push it again with `label null` → `label` is still set (**null never
     clears label**).
  5. Check `labelled_via = 'telegram'`.
  6. Check `last_seen_at` and `updated_at` are within 5 s of `now()` (**server stamps**).
  7. Check `signals_pull(key, '-infinity')` returns the settings with `updated_by = 'pc'` and **no** labels (the only
     label came from Telegram).
  8. Push 501 items → raises `22023`.

  Each check uses `do $$ begin assert …, '<what failed>'; end $$;`, and the script ends with
  `select 'signals smoke test passed'`.
- [ ] **Step 2: Write the migration** to the table above.
- [ ] **Step 3: Static check.** Read the migration against `20261202000000_mt5_sync.sql` for the same key-check,
  grant and `search_path` pattern.
- [ ] **Step 4: Run it with the user.** The user opens the Supabase SQL editor, runs the migration, then the smoke
  test. Expected: the last row reads `signals smoke test passed`. Until this is done, Tasks 3–4 run against fakes
  only, and Task 12 waits.
- [ ] **Step 5: Commit** `PnL Tracker: signals tables and sync functions`, plus the README step.

---

## Part B — PC program (repo: `gold-signal-ea`, branch `signals-cloud-sync`)

### Task 2: Stored lot sizes, settings metadata, Telegram pings switch

**Files:**
- Modify: `src/goldsignals/db.py`, `src/goldsignals/pipeline.py`, `src/goldsignals/alerts.py`, `src/goldsignals/bot.py`
- Test: `tests/test_db.py`, `tests/test_pipeline.py`, `tests/test_bot.py`

**Interfaces:**
- Produces, in `db.py`:
  - `save_lot(conn, message_id: int, version: int, lot: LotResult, balance: float) -> None`
  - `latest_lot(conn, message_id: int) -> LotResult | None`
  - Table `lots(message_id, version, lots, risk_amount, risk_pct, limit_pct, fits, balance, PK(message_id, version))`.
  - `connect()` adds the table to existing databases.
- Produces `signal_state(conn, message_id: int) -> str`, one of:
  - `"deleted"` when `deleted_at` is set
  - `"cancelled"` when a linked follow-up has CANCEL
  - `"closed"` when a linked follow-up has CLOSE or SL_HIT
  - `"open"` otherwise
- Produces `pings_enabled(conn) -> bool`: setting `telegram_pings` (`"0"` means off; missing means on).
- `Pipeline` gains an optional `sink: ChangeSink | None = None`, a Protocol defined in `pipeline.py` with
  `signal_changed(message_id: int)`, `update_changed(message_id: int)`, `review_changed(message_id: int)` and
  `settings_changed()` (all plain `def`, no network).
- `handle_command(text, conn, settings, sink: ChangeSink | None = None)` calls `sink.settings_changed()` after a
  successful `/risk` or `/balance`. `make_handlers` and `handle_review_callback` call `sink.review_changed(id)` after
  labelling.

**Behavior:**
- **Lots:** whenever `on_message(..., alert=True)` processes a Signal (whether or not the age gate lets it alert),
  compute and `save_lot(version 0)` when a balance is set. `on_edit` producing a changed Signal saves the lot for the
  new version, and `format_edit_alert(old, new, lot: LotResult | None = None)` adds the same lot line as the signal
  alert. Backfill (`alert=False`) never saves a lot.
- **Sink calls:**
  - `signal_changed` after every saved Signal parse, signal edit, signal deletion, or follow-up linked to it (because
    its state may change).
  - `update_changed` for every FollowUp.
  - `review_changed` for every new Unreadable.
- **Pings:** `_send` still records the alert key, but when `pings_enabled` is false it sends nothing and queues
  nothing.

- [ ] **Step 1: Write the failing tests:**
  - `test_live_signal_saves_lot`: balance 1000 → `latest_lot(conn, 1).lots == 0.01`.
  - `test_backfill_saves_no_lot`
  - `test_old_live_signal_saves_lot_without_alert`: 13 h old → lot saved, `sent == []`.
  - `test_edit_saves_new_lot_and_alert_shows_it`: SL 2640 → 2630 → `latest_lot` risk 20.0, and "0.01 lots" is in the
    edit alert.
  - `test_signal_state_values`: one case for each of the four states.
  - `test_pings_off_records_but_does_not_send`: `set_setting(conn, "telegram_pings", "0")` → `sent == []`, and
    `pending_alert_count == 0`.
  - `test_sink_receives_changes`: a recording sink sees `signal_changed(1)`, `update_changed(2)`,
    `review_changed(3)`.
  - `test_risk_command_notifies_sink`
  - `test_review_callback_notifies_sink`
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest -q`. Expected: all pass (160 plus the new tests).
- [ ] **Step 5: Commit** `Gold Signals: store lot sizes, signal state, Telegram pings switch, change hooks`.

### Task 3: CloudSync outbox and push

**Files:**
- Create: `src/goldsignals/cloud.py`
- Modify: `src/goldsignals/config.py`, `pyproject.toml` (add `httpx>=0.27`), `.env.example`
- Test: `tests/test_cloud.py`

**Interfaces:**
- Consumes: `ChangeSink` (Task 2), `latest_lot`, `signal_state`, `latest_parse`, `signal_at`, the links table, and the
  review tables.
- Produces:
  - In `config.py`, `Settings` gains `supabase_url: str | None = None`, `supabase_key: str | None = None` and
    `signals_sync_key: str | None = None`, read from `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` and
    `SIGNALS_SYNC_KEY`. Setting only some of them raises `ConfigError` naming the missing ones. Also
    `Settings.cloud_enabled -> bool`.
  - In `cloud.py`, `class CloudSync` (implements `ChangeSink`):
    - `__init__(self, conn, settings: Settings, chat_id: int | None, practice: bool, client: httpx.AsyncClient | None = None)`
    - `signal_changed`, `update_changed`, `review_changed` and `settings_changed`: insert into
      `cloud_outbox(kind TEXT, ref INTEGER, queued_at, PK(kind, ref))`. `ref` is the message id (0 for settings and
      status). When `practice` is set, `settings_changed` and status do nothing.
    - `external_id(self, message_id: int) -> str`
    - `async flush(self) -> int`: builds the payload per §Contract from the **current** database state (so a queued
      item always uploads its latest version), oldest `queued_at` first, at most 500 items per call. It loops until
      the outbox is empty or a call fails. Rows are deleted only after a 2xx. Returns the number of items sent.
    - `enqueue_history(self) -> int`: on first connection only (setting `cloud_history_queued` absent), queues every
      stored Signal, FollowUp and pending review, then sets the flag. Returns the count.
    - `async push_status(self) -> None`: real program only. The status uses `applied_settings_at` from setting
      `cloud_applied_settings_at`, `messages_saved` and `last_message_at` from `stats(conn)`, and `parsed_pct` from
      `latest_kind_counts` with the same formula as `coverage_report`: (signals + updates) ÷ (signals + updates +
      unreadable) × 100, or `null` when there are none.
  - Payload values from the database: `edited_at` is the `at` of the message's latest version when that version is
    above 0, otherwise `null`. `status` comes from `signal_state`. `lot`, `risk_amount`, `risk_pct` and `fits` come
    from `latest_lot`, or `null`.
- **HTTP:** `POST {supabase_url}/rest/v1/rpc/signals_push` with headers `apikey: <key>`,
  `Authorization: Bearer <key>`, `Content-Type: application/json`; body `{"p_key": ..., "p_payload": ...}`. Network
  errors and non-2xx responses are logged, never raised.

- [ ] **Step 1: Write the failing tests.** They use `httpx.MockTransport` with a recording handler and the existing
  `pipe` / `conn` fixtures.
  - `test_partial_cloud_config_names_missing_vars` (`tests/test_config.py`)
  - `test_new_signal_uploads_contract_shape`: a live signal → one request with `p_payload["signals"][0]` holding
    `external_id == "tg:-100123:1"`, `direction == "buy"`, `lot == 0.01`, `status == "open"`, `is_practice is False`.
  - `test_queued_signal_uploads_latest_version`: queue, edit the SL, flush → the payload's `sl` is the edited value.
  - `test_failed_push_keeps_outbox`: the transport returns 503 → `flush() == 0`, and the outbox still has 1 row; a
    second flush with 200 → 1.
  - `test_flush_sends_large_backlog_in_batches`: 1,200 queued signals → 3 requests of at most 500 items, outbox empty.
  - `test_followup_payload_links_signal`: `signal_external_id == "tg:-100123:1"`.
  - `test_review_payload_has_null_label_until_labelled`
  - `test_practice_ids_and_no_settings_or_status`: `practice:` ids, `is_practice True`, and `settings_changed()` adds
    nothing.
  - `test_history_queued_once`: `enqueue_history()` returns n, then 0.
  - `test_history_signals_have_no_lot`
- [ ] **Step 2: Run** `pytest tests/test_cloud.py tests/test_config.py -q`. Expected: FAIL (`goldsignals.cloud` not
  found).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `Gold Signals: cloud outbox and upload`.

### Task 4: Pull settings and review answers; connect to run, practice and the bot

**Files:**
- Modify: `src/goldsignals/cloud.py`, `src/goldsignals/__main__.py`, `src/goldsignals/practice.py`,
  `src/goldsignals/supervisor.py`, `README.md`
- Test: `tests/test_cloud.py`, `tests/test_supervisor.py`

**Interfaces:**
- Produces `async CloudSync.pull(self) -> None`, real program only (practice: no-op). It calls `signals_pull` with
  `p_since` from setting `cloud_pull_since` (default `-infinity`), then:
  - **Settings:**
    - **First pull** (setting `cloud_settings_synced` absent): if `settings` is non-null, apply it; otherwise call
      `settings_changed()` so the PC's values create the row. Set the flag either way.
    - **Later pulls:** apply only when `updated_by == "app"` **and** `updated_at` is newer than setting
      `cloud_applied_settings_at` **and** no `settings` row is waiting in `cloud_outbox` (a local change still
      waiting to upload is newer by construction).
    - **Applying** writes `risk_pct`, `balance` and `telegram_pings` locally, and stores `updated_at` as
      `cloud_applied_settings_at`.
  - **Labels:** map `external_id` to message id, and call `label_review` (no sink call, to avoid echoing the answer
    back).
  - Stores `server_time` as `cloud_pull_since`.
- Produces `async cloud_forever(cloud: CloudSync, pull_every: float = 30.0, status_every: float = 60.0, sleep=asyncio.sleep) -> None`
  in `supervisor.py`. Each loop it pulls, pushes status when it's due, and flushes; it never dies on errors (same shape
  as `sweep_forever`).
- **Wiring:**
  - `_run_once`: when `settings.cloud_enabled`, build `CloudSync(conn, settings, chat_id=entity.id, practice=False)`
    and pass it as `sink` to `Pipeline` and `register_bot`. Call `enqueue_history()` and `flush()` after catch-up,
    then start `cloud_forever` beside the sweeper, and cancel both in `finally`.
  - `cmd_practice`: when configured, `CloudSync(..., chat_id=None, practice=True)`, with a flush after each message.
  - Without cloud settings, everything runs exactly as today.
- **README:** a "Show signals in PnL tracker" section: create the key in the app (Account › Signals › Connect your
  PC), and fill the three `.env` values.

- [ ] **Step 1: Write the failing tests:**
  - `test_first_pull_applies_existing_cloud_settings`: local risk 1.0, cloud 0.5 → local 0.5.
  - `test_first_pull_without_cloud_row_queues_local_settings`
  - `test_app_change_applied_after_first_pull`
  - `test_pc_written_settings_not_reapplied`: `updated_by "pc"` → not applied.
  - `test_pending_local_settings_win_over_pull`
  - `test_pull_ignores_pc_clock`: freeze the PC clock a day ahead; a later pull with an app change is still applied.
  - `test_app_label_applied_locally`: the label lands in `labelled_messages`, and nothing new is queued.
  - `test_pull_since_advances`
  - `test_practice_pull_is_noop`
  - `test_cloud_forever_survives_errors` (`test_supervisor.py`)
- [ ] **Step 2: Run** `pytest -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q` and `.venv/Scripts/python -m goldsignals --help`. Expected: all pass, and help lists
  the same commands.
- [ ] **Step 5: Commit** `Gold Signals: pull app settings and answers, run cloud sync with run and practice`.

---

## Part C — App (repo: `pnl-tracker`, branch `signals`)

### Task 5: Test runner and signals logic

**Files:**
- Modify: `package.json` (add `"test": "jest"` and a `"jest": {"preset": "jest-expo"}` block, set up per
  `https://docs.expo.dev/develop/unit-testing/`)
- Create: `src/lib/signals-logic.ts`, `src/lib/__tests__/signals-logic.test.ts`

**Interfaces:**
- Produces, in `signals-logic.ts` (pure, no React Native imports):
  - Types mirroring §Contract rows, in camelCase: `SignalRow`, `UpdateRow`, `ReviewRow`, `SettingsRow`, `StatusRow`,
    `ReviewLabel = 'signal' | 'followup' | 'ignore'`.
  - `todaySummary(signals: SignalRow[], updates: UpdateRow[], now: Date) -> { signals: number; updates: number; lastMessageAt: string | null }`:
    counts items posted since **local** midnight, practice included.
  - `isPcOnline(status: StatusRow | null, now: Date) -> boolean`: true when under 3 minutes.
  - `settingsState(settings: SettingsRow | null, status: StatusRow | null, now: Date) -> 'applied' | 'pending' | 'pending-offline'`
  - `cardLot(s: SignalRow) -> string`: `"0.01 lots · $10"`, or `"—"` when `lot` is null.
  - `stepRisk(current: number, delta: 1 | -1) -> number`: steps of 0.1, clamped to 0.1–5, rounded to 1 decimal.
  - `feed(signals: SignalRow[], updates: UpdateRow[]) -> { signal: SignalRow; latest: UpdateRow | null; updates: UpdateRow[] }[]`:
    newest signal first, each signal's updates oldest first.

- [ ] **Step 1:** Run `npx expo install jest-expo jest @types/jest -- --save-dev` and add the config.
- [ ] **Step 2: Write the failing tests**, including exact cases:
  - `stepRisk(1.0, 1) === 1.1`, `stepRisk(5, 1) === 5`, `stepRisk(0.1, -1) === 0.1`, `stepRisk(0.3, 1) === 0.4` (no
    float drift).
  - `isPcOnline` at 2 min 59 s is true; at 3 min 1 s it's false.
  - `settingsState`:
    - `'pending'` when `settings.updatedAt > status.appliedSettingsAt` and the PC is online
    - `'pending-offline'` when the PC is offline
    - `'applied'` when equal
  - `todaySummary` ignores yesterday 23:59 local.
  - `cardLot` null → `"—"`.
- [ ] **Step 3: Run** `npm test`. Expected: FAIL (module not found).
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run** `npm test && npx tsc --noEmit && npx expo lint`. Expected: all pass, no errors.
- [ ] **Step 6: Commit** `PnL Tracker: test runner and signals logic`.

### Task 6: Signals store

**Files:**
- Create: `src/lib/signals.ts`
- Modify: `src/lib/signals-logic.ts`, `src/lib/__tests__/signals-logic.test.ts`

**Interfaces:**
- Produces, in `signals-logic.ts` (pure, tested):
  - `type PendingWrite = { id: string; kind: 'settings'; patch: Partial<Pick<SettingsRow,'riskPct'|'balance'|'telegramPings'>> } | { id: string; kind: 'label'; externalId: string; label: ReviewLabel }`
  - `applyPending(data: { settings: SettingsRow | null; reviews: ReviewRow[] }, outbox: PendingWrite[]) -> same shape`:
    overlays queued writes so the UI shows them at once.
  - `resetForOwner(state: { ownerId: string | null }, userId: string) -> boolean`: true when the cached data belongs to
    someone else.
- Produces, in `signals.ts`, `useSignals`: a zustand store persisted with `createJSONStorage(() => AsyncStorage)`
  under the name `pnl-tracker/signals`.
  - **State:** `ownerId`, `signals`, `updates`, `reviews`, `settings`, `status`, `outbox: PendingWrite[]`,
    `lastFetchedAt`, `error: string | null`.
  - **Actions:**
    - `refresh(userId)`: resets first when `resetForOwner`, then flushes, then loads:
      - `signals`: latest 200 by `posted_at desc`
      - `signal_updates` for those signals
      - `signal_reviews`: unlabelled, plus the 20 latest labelled
      - `signal_settings` and `signal_status`
    - `setRisk(pct)`, `setBalance(n)`, `setPings(on)` and `answerReview(externalId, label)`: queue, then flush.
    - `clearPractice()`: calls `signals_clear_practice`, then refreshes.
    - `flush()`: sends the outbox in order and drops each item only after success. Settings use `upsert` on `user_id`
      with only the patched columns; labels use `update … eq('external_id')`.
    - `reset()`
  - **Selectors:** `usePendingReviewCount()`, `useFeed()` (applies `applyPending` and `feed`).

- [ ] **Step 1: Write the failing tests:**
  - `applyPending` shows the queued risk and the queued label.
  - Two queued risk writes → the last one wins.
  - `resetForOwner({ownerId: 'a'}, 'b') === true`, and with `'a'` it's false.
- [ ] **Step 2: Run** `npm test`. Expected: FAIL.
- [ ] **Step 3: Implement** both files. Errors go to `error` through `friendlyError` from `src/lib/errors.ts`, and are
  never thrown into screens.
- [ ] **Step 4: Run** `npm test && npx tsc --noEmit && npx expo lint`. Expected: pass.
- [ ] **Step 5: Commit** `PnL Tracker: signals store with offline queue`.

### Task 7: Signals tab, icon and badge

**Files:**
- Create: `src/app/(tabs)/signals.tsx`, `src/components/signal-card.tsx`, `src/lib/signals-fixtures.ts`,
  `src/app/signals-preview.tsx`
- Modify: `src/components/icons.tsx` (add `SignalsIcon`, a bolt: `M13 2L4 14h7l-1 8 9-12h-7z`),
  `src/components/tab-bar.tsx`, `src/app/(tabs)/_layout.tsx`

**Interfaces:**
- Consumes: `useSignals`, `useFeed`, `usePendingReviewCount`, `todaySummary`, `isPcOnline`, `cardLot` (Tasks 5–6).
- Produces:
  - `SignalCard({ item, onPress })`: renders one `feed()` item per the mockup card. The direction pill is `gain` or
    `loss` on `alpha(…, 0.14)`, followed by the symbol `XAUUSD` and the time; then the entry range (`Size.h2`, tabular
    figures); then `SL · TP · cardLot`; then the latest update line; a `loss` warning when `fits === false`; and a
    `PRACTICE` grey pill when `isPractice`.
  - **Tab bar:**
    - `ICONS.signals = SignalsIcon`
    - `TabButton` takes `badge?: number` from the route's `options.tabBarBadge`, and draws it as in the mockup
      (`loss` circle, white `Size.tiny` bold)
    - `items` stays `[tabs[0], tabs[1], logButton, ...tabs.slice(2)]`
  - **In `(tabs)/_layout.tsx`:** add `<Tabs.Screen name="signals" options={{ title: 'Signals', tabBarBadge: pending || undefined }} />`
    between `trades` and `account`.
  - **The Signals screen**, top to bottom:
    - the `h1` "Signals" with the "PC online" pill (a `gain` dot), or "PC offline · last seen …"
    - the review banner when the pending count is over 0, which pushes `/review`
    - `Segmented` Group / AI with AI disabled and labelled "later"
    - a Today card in the style of `components/today-card.tsx` (`Card`, a `label` heading, a large figure)
    - the feed (`FlatList` of `SignalCard`, pushing `/signal/[id]`)
  - **Data refresh:** pull-to-refresh calls `refresh`. A 30 s interval runs while focused (`useFocusEffect` from
    `expo-router`), and refresh also runs on focus.
  - **Not connected** (`status === null` and no signals): an empty state with "Connect your PC", which pushes
    `/signals-pc`.
  - **Preview:** `signals-fixtures.ts` exports sample rows matching the mockup's numbers. `signals-preview.tsx` renders
    the Signals screen body with those fixtures, and redirects to `/` when `!__DEV__`.

- [ ] **Step 1:** Implement the icon, the badge support, the tab entry, the card, the screen, the fixtures and the
  preview.
- [ ] **Step 2: Run** `npx tsc --noEmit && npx expo lint && npm test`. Expected: pass.
- [ ] **Step 3: Visual check.**
  - Run `npx expo start --web --port 8081`.
  - Open `/signals-preview` at **360×780** and at **390×844**, take screenshots, and compare them with mockup screen 1.
  - **Six tab buttons, none overlapping, at 360 px**; the badge shows; the colors match the tokens.
  - The existing tabs look unchanged.
- [ ] **Step 4: Commit** `PnL Tracker: Signals tab with Today card, feed and review badge`.

### Task 8: Signal details

**Files:**
- Create: `src/app/signal/[id].tsx`
- Modify: `src/app/_layout.tsx` (add `<Stack.Screen name="signal/[id]" options={{ presentation: 'modal' }} />`)

**Interfaces:**
- Consumes: `useFeed` (find by `signal.id`), `cardLot`.
- **Layout:**
  - a back `IconButton` with `ChevronIcon direction="left"`, and the direction pill
  - "Group signal · <day> <time>"
  - the entry range at `Size.hero` with tabular figures
  - a 2×2 grid of tiles: Stop loss, Take profit (TPs joined, plus "Open"), Lot size, and Risk (`$ · %`, or "—")
  - a "Timeline" list: signal posted, each update by kind with its time, "Edited" when `editedAt` is set, and "Deleted
    by the group" when `status === 'deleted'`
  - "What the group wrote" with `groupText` in a `sunken` box, scrollable
  - Unknown id: "This signal isn't on this phone yet." with a back button
- Add a preview entry to `signals-preview.tsx` (a link to the fixture signal).

- [ ] **Step 1:** Implement.
- [ ] **Step 2: Run** `npx tsc --noEmit && npx expo lint && npm test`. Expected: pass.
- [ ] **Step 3: Visual check** against mockup screen 2 at 360×780.
- [ ] **Step 4: Commit** `PnL Tracker: signal details screen`.

### Task 9: Review screen

**Files:**
- Create: `src/app/review.tsx`
- Modify: `src/app/_layout.tsx` (a `review` modal)

**Interfaces:**
- Consumes: `useSignals` (`reviews`, `answerReview`), `applyPending`.
- **Layout:**
  - back button, "Review" `h1`, "<n> left" pill
  - the hint "Messages the reader couldn't understand. Your answer teaches it."
  - one card per pending review, oldest first: a grey "GROUP MESSAGE" pill, the time, the quoted text, "What is it?",
    and buttons Signal / Update / Not a trade (`Button kind="secondary"`), which call `answerReview`
  - "Answered" lists the recent labelled reviews: the text in quotes, with "Signal" / "Update" / "Not a trade"
  - Empty: "Nothing to review. 👍"
- An answered card moves to Answered at once (via `applyPending`), even offline.

- [ ] **Step 1:** Implement, and add it to the preview.
- [ ] **Step 2: Run** `npx tsc --noEmit && npx expo lint && npm test`. Expected: pass.
- [ ] **Step 3: Visual check** against mockup screen 3.
- [ ] **Step 4: Commit** `PnL Tracker: review screen`.

### Task 10: Account › Signals and the "Connect your PC" flow

**Files:**
- Create: `src/components/setup-steps.tsx` (move `CopyBox` and `Step` out of `src/app/mt5.tsx`, exported unchanged),
  `src/components/signals-settings.tsx`, `src/app/signals-pc.tsx`
- Modify: `src/app/mt5.tsx` (import from `setup-steps`), `src/app/(tabs)/account.tsx` (add an `h3` "Signals" section
  and `<SignalsSettings />` after the MetaTrader 5 block), `src/app/_layout.tsx` (a `signals-pc` modal)

**Interfaces:**
- Consumes: `useSignals`, `isPcOnline`, `settingsState`, `stepRisk`, `createSyncKey`, `listSyncKeys`,
  `revokeSyncKey`, `supabaseUrl`, `supabasePublishableKey`.
- **`SignalsSettings`:** one `Card` of rows, as in mockup screen 4:
  - PC program: Online / Offline · last seen
  - Risk per trade: a − value + stepper, calling `setRisk(stepRisk(…))`
  - Balance for lot sizes: tap to edit with `Field`/`Input` and `parseNumber`, > 0
  - Telegram pings: `Switch` from React Native with `trackColor` `accent`
  - Reader understands: `parsedPct% of messagesSaved`
  - When `settingsState` isn't `'applied'`, a small notice under the card: "Not on your PC yet", or "Your PC will pick
    this up when it's back online".
  - Then: "Connect your PC", which pushes `/signals-pc`; "Clear practice signals" (only when any practice rows exist,
    confirmed through `openConfirm`); and a greyed "Auto-trade · Stage 2" row with the Off / Ask / Auto mini segments,
    disabled.
- **`signals-pc.tsx`:**
  - step 1, create a key with `createSyncKey('Gold Signals PC')`
  - step 2, copy three values into the PC's `.env`: `SUPABASE_URL=<supabaseUrl>`,
    `SUPABASE_PUBLISHABLE_KEY=<supabasePublishableKey>`, `SIGNALS_SYNC_KEY=<new key>`
  - step 3, "restart Gold Signals on your PC"
  - then the list of keys labelled "Gold Signals PC", with revoke
- `mt5.tsx` must behave exactly as before.

- [ ] **Step 1:** Move `CopyBox`/`Step` and update `mt5.tsx`. Run `npx tsc --noEmit`. Expected: pass, and the MT5
  screen looks unchanged on web.
- [ ] **Step 2:** Implement `SignalsSettings`, the Account section and `signals-pc.tsx`, and add the section to the
  preview.
- [ ] **Step 3: Run** `npx tsc --noEmit && npx expo lint && npm test`. Expected: pass.
- [ ] **Step 4: Visual check** against mockup screen 4, and the MT5 screen unchanged.
- [ ] **Step 5: Commit** `PnL Tracker: signals settings in Account and connect-your-PC flow`.

### Task 11: End to end, with the user

Needs: Task 1 Step 4 done (migration run), and the user's Telegram keys for practice mode.

- [ ] **Step 1:** In the app on web, sign in, open Account › Signals › Connect your PC, and create the key. The user
  puts the three values in gold-signal-ea's `.env`.
- [ ] **Step 2:** `python -m goldsignals practice`. Type a signal to the bot → within 30 s it appears in the Signals
  tab with a PRACTICE pill. Reply "Move SL to BE" → the card's update line changes.
- [ ] **Step 3:** Type `buy again if price comes back to 4160` → a review banner and badge appear. Answer "Not a
  trade" in the app → the badge clears.
- [ ] **Step 4:** "Clear practice signals" → the feed empties.
- [ ] **Step 5:** On the first real `run`: change risk in the app → "Not on your PC yet", which clears within 60 s;
  `/status` in Telegram shows the new risk.
- [ ] **Step 6:** Write the results in both ledgers. Don't merge either branch until the user approves.
