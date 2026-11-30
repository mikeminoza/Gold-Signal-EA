# Gold Signals — Phase 1: Collector, Reader, Signal Bot — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Save the Telegram group's full history and every new message, read signals and follow-ups from it, and
relay them to the user's phone through their own private bot, with a lot size for their risk setting.

**Architecture:** One Python app. A Telethon *user* client reads the group as the user (backfill + live events). Each
message goes through a `Pipeline`: store (append-only SQLite) → parse (`reader`) → link follow-ups to signals → alert.
Alerts go out through a Telethon *bot* client, which also takes commands and review answers from the user only.
Telethon objects are converted to our own `RawMessage` at the edge, so everything else is plain, testable Python.

**Tech Stack:** Python 3.12, Telethon 1.x (user + bot clients), SQLite (stdlib `sqlite3`), `tomllib`, python-dotenv,
pytest + pytest-asyncio.

**Spec:** `C:\Users\Glophics\mike\skibidi\gold-signal-ea\docs\superpowers\specs\2026-11-30-gold-signal-ea-design.md`
(this plan covers §7.1 Collector, §7.2 Reader, §7.3 Signal bot (group signals, review list, controls) and the
history-saving half of P1 in §8). Trading buttons, auto-trade modes and the daily summary arrive with Phase 2, when
trades and results exist. Importing a Telegram Desktop JSON export (§7.1) is left out: the collector reads the full
history directly, so an export is only needed if that ever fails.

## Global Constraints

- Project root: `C:\Users\Glophics\mike\skibidi\gold-signal-ea\`. Run every command from there in Git Bash.
- Python 3.12 (installed: 3.12.10). Virtualenv at `.venv`; run tools as `.venv/Scripts/python -m ...`.
- Dependencies: `telethon>=1.36,<2`, `python-dotenv>=1.0`; dev: `pytest>=8`, `pytest-asyncio>=0.24` with
  `asyncio_mode = "auto"`. Nothing else in Phase 1.
- Package layout: `src/goldsignals/`, tests in `tests/`.
- **All datetimes are timezone-aware UTC.** Telegram dates are UTC; never store naive datetimes.
- **Storage is append-only:** a saved message's original text is never overwritten. Edits become new versions.
- **Secrets** (`.env`, `data/*.session`) are never committed. `.gitignore` covers `.env` and `data/`.
- **Gold only (XAUUSD).** Defaults: `contract_size = 100`, `min_lot = 0.01`, `lot_step = 0.01`, `risk_pct = 1.0`.
- **The bot serves the owner only:** owner id = the logged-in user account's own Telegram id. Anyone else is ignored.
- **Backfilled messages never alert.** Live and catch-up messages alert. Catch-up messages older than
  `catchup_alert_hours = 12` don't alert. Messages older than `late_after_minutes = 5` alert with a "Late" marker.
- Commit messages: `Gold Signals: <description>` plus the trailer
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never the word `feature:`.

## Review Focus

1. **App restarted after being offline.** Missed messages are caught up. The recent ones alert as "Late"; the old ones
   are stored silently, never a burst of stale alerts. *Test: Task 6 `test_catchup_*`.*
2. **The same message arriving twice** (restart mid-run, an edit event with unchanged text). Never a second alert.
   *Tests: Task 6 `test_duplicate_message_no_second_alert`, `test_edit_with_same_text_no_alert`.*
3. **Formatting variants of the same signal** (caps, emoji, bold `**`, `/` instead of `-`, commas in prices, missing
   spaces). These parse identically. *Test: Task 3 `test_format_variants`.*
4. **A stranger messaging the bot** (bots can be found by username). No reply, no state change. *Test: Task 8
   `test_stranger_*`.*
5. **Backfill interrupted midway** (flood wait, closed laptop). The next run resumes from the last saved message,
   without re-downloading or duplicating. *Test: Task 7 `test_backfill_resumes_from_last_saved_id`.*

---

### Task 1: Project skeleton and settings

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `config.example.toml`, `src/goldsignals/__init__.py`,
  `src/goldsignals/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces:
  - `class ConfigError(Exception)`
  - `@dataclass(frozen=True) class Settings` with fields:
    - `api_id: int`, `api_hash: str`, `bot_token: str`
    - `group: int | str | None`
    - `data_dir: Path`
    - `risk_pct: float = 1.0`, `balance: float | None = None`
    - `contract_size: float = 100.0`, `min_lot: float = 0.01`, `lot_step: float = 0.01`
    - `late_after_minutes: int = 5`, `catchup_alert_hours: int = 12`
    - `download_photos: bool = True`
  - `load_settings(config_path: Path, env_path: Path | None = None) -> Settings`
- Sources:
  - Secrets come from the environment / `.env`: `TG_API_ID`, `TG_API_HASH`, `TG_BOT_TOKEN`.
  - Everything else comes from `config.toml` (top-level keys with the same names as the fields).
  - `data_dir` is resolved relative to the config file's folder; the default is `data`.

- [ ] **Step 1: Create the skeleton**

  - `git init`.
  - `pyproject.toml` (setuptools, `src` layout, deps and pytest config from Global Constraints).
  - `.gitignore`: `.venv/`, `.env`, `data/`, `__pycache__/`, `*.egg-info/`.
  - `.env.example` with the three variable names and empty values.
  - `config.example.toml` with every non-secret field at its default and `group = ""` explained in a comment.
  - Then run `python -m venv .venv && .venv/Scripts/python -m pip install -e ".[dev]"`.

- [ ] **Step 2: Write the failing tests**

```python
def test_loads_secrets_and_config(tmp_path):
    (tmp_path / "config.toml").write_text('group = "-1001234567890"\nrisk_pct = 0.5\n')
    (tmp_path / ".env").write_text("TG_API_ID=123\nTG_API_HASH=abc\nTG_BOT_TOKEN=1:xyz\n")
    s = load_settings(tmp_path / "config.toml", tmp_path / ".env")
    assert (s.api_id, s.api_hash, s.bot_token) == (123, "abc", "1:xyz")
    assert s.group == -1001234567890          # numeric strings become ints
    assert s.risk_pct == 0.5 and s.balance is None and s.contract_size == 100.0
    assert s.data_dir == tmp_path / "data"

def test_username_group_stays_string(tmp_path): ...   # group = "@goldsignals" -> "@goldsignals"
def test_empty_group_is_none(tmp_path): ...           # group = "" -> None

def test_missing_api_id_names_the_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("TG_API_ID", raising=False)
    (tmp_path / "config.toml").write_text("")
    (tmp_path / ".env").write_text("TG_API_HASH=abc\nTG_BOT_TOKEN=1:xyz\n")
    with pytest.raises(ConfigError, match="TG_API_ID"):
        load_settings(tmp_path / "config.toml", tmp_path / ".env")
```

- [ ] **Step 3: Run** `.venv/Scripts/python -m pytest tests/test_config.py -v`. Expected: FAIL (`goldsignals.config`
  not found).
- [ ] **Step 4: Implement `load_settings`** in `src/goldsignals/config.py`. Use `dotenv_values(env_path)` merged over
  `os.environ`, so tests aren't affected by the real environment, and `tomllib` for the config file.
- [ ] **Step 5: Run the tests.** Expected: 4 passed.
- [ ] **Step 6: Commit** `Gold Signals: project skeleton and settings`.

---

### Task 2: Data models and append-only storage

**Files:**
- Create: `src/goldsignals/models.py`, `src/goldsignals/db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Produces, in `models.py` (all frozen dataclasses):
  - `class Direction(StrEnum)`: `BUY = "buy"`, `SELL = "sell"`
  - `class FollowUpKind(StrEnum)`: `TP_HIT`, `SL_HIT`, `CLOSE`, `PARTIAL_CLOSE`, `MOVE_SL`, `CANCEL` (lower-case
    values)
  - `RawMessage(id: int, date: datetime, text: str, reply_to: int | None = None, edit_date: datetime | None = None,
    has_photo: bool = False, is_service: bool = False, captured_live: bool = False)`
  - `Signal(direction: Direction, entry_low: float, entry_high: float, sl: float, tps: tuple[float, ...] = (),
    tp_open: bool = False, market: bool = True)`. Invariant: `entry_low <= entry_high`.
  - `FollowUp(kinds: tuple[FollowUpKind, ...], new_sl: float | None = None, to_breakeven: bool = False,
    pips: float | None = None, tp_index: int | None = None)`
  - `Ignored()`, `Unreadable(reason: str)`
  - `ParseResult = Signal | FollowUp | Ignored | Unreadable`
  - `StoredSignal(message_id: int, date: datetime, signal: Signal, closed: bool)`
  - `CLOSING_KINDS = frozenset({FollowUpKind.CLOSE, FollowUpKind.SL_HIT, FollowUpKind.CANCEL})`
- Produces, in `db.py`:
  - `connect(path: Path | str) -> sqlite3.Connection`: creates the schema; `":memory:"` is allowed.
  - `save_message(conn, msg: RawMessage) -> bool`: True if new. Never modifies an existing row.
  - `save_version(conn, message_id: int, text: str, edited_at: datetime) -> int`. Version 0 is the original. Returns
    the new version number, or the current one unchanged if the text is identical to the current text.
  - `current_text(conn, message_id: int) -> str | None`
  - `mark_deleted(conn, message_ids: list[int], at: datetime) -> list[int]`: returns the ids that were known.
  - `last_message_id(conn) -> int | None`
  - `save_parse(conn, message_id: int, version: int, result: ParseResult) -> None`
  - `latest_parse(conn, message_id: int) -> ParseResult | None`: the highest version.
  - `save_link(conn, followup_message_id: int, signal_message_id: int | None) -> None`
  - `signal_at(conn, message_id: int) -> StoredSignal | None`
  - `open_signals(conn, before: datetime, within: timedelta) -> list[StoredSignal]`: signals dated in
    `[before - within, before)`, not closed, newest first. **Closed** = a linked follow-up whose kinds intersect
    `CLOSING_KINDS`.
  - `add_review(conn, message_id: int) -> None`
  - `next_review(conn) -> tuple[int, str] | None`
  - `label_review(conn, message_id: int, label: str) -> None`: `label` is one of `"signal"`, `"followup"`,
    `"ignore"`; anything else raises `ValueError`.
  - `pending_review_count(conn) -> int`
  - `labelled_messages(conn) -> list[tuple[str, str]]`: (text, label) pairs.
  - `get_setting(conn, key: str) -> str | None`, `set_setting(conn, key: str, value: str) -> None`
  - `mark_alert_sent(conn, key: str) -> bool`: True the first time a key is seen.
- Parse results are stored as `(kind, json)`. Datetimes are stored as ISO-8601 UTC strings and read back tz-aware.

- [ ] **Step 1: Write the failing tests**

```python
T0 = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
BUY = Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, tp_open=True)

def test_save_message_is_append_only(conn):
    assert save_message(conn, RawMessage(1, T0, "first")) is True
    assert save_message(conn, RawMessage(1, T0, "changed")) is False
    assert current_text(conn, 1) == "first"

def test_versions_increment_and_skip_identical_text(conn):
    save_message(conn, RawMessage(1, T0, "a"))
    assert save_version(conn, 1, "b", T0 + timedelta(minutes=1)) == 1
    assert save_version(conn, 1, "b", T0 + timedelta(minutes=2)) == 1
    assert current_text(conn, 1) == "b"

def test_parse_round_trip_every_kind(conn): ...   # Signal, FollowUp((MOVE_SL,), to_breakeven=True), Ignored(), Unreadable("x")
def test_latest_parse_returns_highest_version(conn): ...

def test_open_signals_excludes_closed_and_old(conn):
    for mid, mins in [(1, 0), (2, 10), (3, 20)]:
        save_message(conn, RawMessage(mid, T0 + timedelta(minutes=mins), "s"))
        save_parse(conn, mid, 0, BUY)
    save_message(conn, RawMessage(4, T0 + timedelta(minutes=30), "close"))
    save_parse(conn, 4, 0, FollowUp((FollowUpKind.CLOSE,)))
    save_link(conn, 4, 3)
    got = open_signals(conn, before=T0 + timedelta(minutes=40), within=timedelta(minutes=35))
    assert [s.message_id for s in got] == [2]          # 3 closed, 1 outside window

def test_review_queue_flow(conn): ...   # add 2 -> next is oldest -> label -> count 1 -> labelled_messages has (text, label)
def test_bad_label_rejected(conn): ...
def test_mark_alert_sent_once(conn): ...
def test_settings_round_trip(conn): ...
def test_last_message_id_and_mark_deleted(conn): ...  # mark_deleted([1, 99]) -> [1]
```

  Create `tests/conftest.py` with `T0` and a `conn` fixture returning `connect(":memory:")`. Task 6 adds `settings`
  (`Settings(api_id=1, api_hash="x", bot_token="x", group=None, data_dir=tmp_path, balance=1000.0)`), `sent` (the
  `FakeNotifier`'s list) and `pipe` (a `Pipeline` with `now=lambda: T0`). Later tasks reuse them.

- [ ] **Step 2: Run** `pytest tests/test_db.py -v`. Expected: FAIL (import error).
- [ ] **Step 3: Implement** `models.py` and `db.py`. Schema:
  - `messages(id PK, date, text, reply_to, edit_date, has_photo, is_service, captured_live, deleted_at)`
  - `versions(message_id, version, text, at, PK(message_id, version))`
  - `parses(message_id, version, kind, data, PK(message_id, version))`
  - `links(followup_id PK, signal_id)`
  - `reviews(message_id PK, label, labelled_at)`
  - `settings(key PK, value)`
  - `alerts(key PK, at)`

  `save_message` also writes version 0.
- [ ] **Step 4: Run the tests.** Expected: all pass.
- [ ] **Step 5: Commit** `Gold Signals: models and append-only storage`.

---

### Task 3: Reader — parse a message

**Files:**
- Create: `src/goldsignals/reader.py`
- Test: `tests/test_reader.py`, `tests/fixtures/labelled_messages.jsonl` (empty file for now)

**Interfaces:**
- Consumes: the models from Task 2.
- Produces:
  - `parse_message(text: str) -> ParseResult`
  - Module constants: `MAX_RANGE_PCT = 1.5` (entry range width as % of mid price) and `MAX_SL_PCT = 5.0` (SL distance
    as % of entry).

**Rules (decided here; the regex details are the implementer's):**
- **Normalize first:** lowercase; strip `*`, `_` and every emoji **except ✅** (the TP_HIT rule uses it); remove
  thousands commas inside numbers (`2,645` → `2645`); collapse whitespace.
- **Signal:**
  - a symbol word (`gold`, `xauusd`, `xau`) and a direction (`buy`, `sell`), then `@` and an entry: one price, or two
    prices joined by `-` or `/`
  - an SL line: `sl` then `:` optional, then a price
  - TP lines: `tp`, `tp1`, `tp2`, ... Each takes a price or `open`. `open` anywhere sets `tp_open`; prices are
    collected in order into `tps`.
  - `limit` or `stop` after the direction sets `market=False`
  - The entry pair is sorted so that `entry_low <= entry_high`.
- **Signal sanity → `Unreadable`, with the reason naming the check:**
  - no SL
  - buy with SL ≥ entry_low, or sell with SL ≤ entry_high (reason contains `"SL"`)
  - range wider than `MAX_RANGE_PCT`
  - SL further than `MAX_SL_PCT`
- **Follow-up**, when it's not a signal. Collect every kind that matches, in order of appearance:
  - `TP_HIT`: `tp\d? (hit|reached|done)` or `tp\d? ✅`. Captures `tp_index` and `+N pips` → `pips`.
  - `SL_HIT`: `sl (hit|reached)`, `stopped out`
  - `PARTIAL_CLOSE`: `close (half|partial|50%)`, `take partial`, `secure (some )?profit`
  - `CLOSE`: `close (now|all|full|it|trade|position)`, or a message that is just `close` or `close now`. Never
    matches when `PARTIAL_CLOSE` matched on the same words.
  - `MOVE_SL`: `(move|set) sl (to )?(be|breakeven|break even|entry|<price>)`. Sets `to_breakeven` or `new_sl`.
  - `CANCEL`: `cancel`, `ignore (this|the) signal`
- **Otherwise:** `Unreadable("no rule matched")` if the text contains a trading keyword (`buy`, `sell`, `sl`, `tp`,
  `close`, `pips`, `entry`, as whole words); else `Ignored()`.

- [ ] **Step 1: Write the failing tests**

```python
def test_buy_signal_from_the_group():
    text = "Gold buy now @ 2645-2650\n\nSL: 2640\nTP: Open\n\n** entry slowly\n** manage your risk"
    assert parse_message(text) == Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True)

def test_sell_signal_range_written_high_to_low():
    assert parse_message("Gold sell now @ 2660-2655\n\nSL: 2668\nTP: Open") == \
        Signal(Direction.SELL, 2655.0, 2660.0, 2668.0, (), True, True)

@pytest.mark.parametrize("text", [
    "GOLD BUY NOW @ 2645 - 2650\nSL: 2640\nTP: Open",
    "🟢 XAUUSD Buy now @2645/2650\nsl 2640\ntp open",
    "**Gold buy now @ 2,645-2,650**\nSL:2640\nTP: Open",
])
def test_format_variants(text):
    r = parse_message(text)
    assert isinstance(r, Signal) and (r.direction, r.entry_low, r.entry_high, r.sl) == (Direction.BUY, 2645.0, 2650.0, 2640.0)

def test_single_entry_and_numeric_tp():       # "Gold buy now @ 2645\nSL: 2640\nTP: 2655" -> (2645, 2645), tps=(2655.0,), tp_open False
def test_multiple_tps_with_open_last():       # "...TP1: 2650\nTP2: 2645\nTP3: Open" (sell) -> tps=(2650.0, 2645.0), tp_open True
def test_pending_order_not_market():          # "Gold buy limit @ 2640-2638\nSL: 2632\nTP: Open" -> market False

def test_buy_with_sl_above_entry_is_unreadable():
    r = parse_message("Gold buy now @ 2645-2650\nSL: 2655\nTP: Open")
    assert isinstance(r, Unreadable) and "SL" in r.reason

def test_placeholder_example_is_unreadable():
    assert isinstance(parse_message("Gold buy now @ 1234-5678\n\nSL: 1234\nTP: Open"), Unreadable)

def test_signal_without_sl_is_unreadable(): ...

@pytest.mark.parametrize("text,expected", [
    ("TP1 hit ✅ +50 pips", FollowUp((FollowUpKind.TP_HIT,), tp_index=1, pips=50.0)),
    ("TP hit", FollowUp((FollowUpKind.TP_HIT,))),
    ("SL hit", FollowUp((FollowUpKind.SL_HIT,))),
    ("Close now", FollowUp((FollowUpKind.CLOSE,))),
    ("Close half and move SL to BE", FollowUp((FollowUpKind.PARTIAL_CLOSE, FollowUpKind.MOVE_SL), to_breakeven=True)),
    ("Move SL to 2648", FollowUp((FollowUpKind.MOVE_SL,), new_sl=2648.0)),
    ("Cancel this signal", FollowUp((FollowUpKind.CANCEL,))),
])
def test_followups(text, expected):
    assert parse_message(text) == expected

@pytest.mark.parametrize("text", ["Good morning traders! ☀️", "✅✅✅", "Join our VIP channel"])
def test_chatter_is_ignored(text):
    assert parse_message(text) == Ignored()

def test_trading_words_without_rule_go_to_review():
    assert isinstance(parse_message("buy gold above 2650 maybe"), Unreadable)
    assert not isinstance(parse_message("Markets close early on Friday"), FollowUp)

LABELLED = [json.loads(l) for l in Path(__file__).with_name("fixtures").joinpath("labelled_messages.jsonl").read_text("utf-8").splitlines() if l.strip()]
KIND = {"signal": Signal, "followup": FollowUp, "ignore": Ignored}

@pytest.mark.parametrize("item", LABELLED, ids=lambda i: i["text"][:30])
def test_labelled_messages(item):      # filled by Task 9's export-labels; the user's own labels
    assert isinstance(parse_message(item["text"]), KIND[item["label"]])
```

- [ ] **Step 2: Run** `pytest tests/test_reader.py -v`. Expected: FAIL (import error).
- [ ] **Step 3: Implement `parse_message`** by the rules above.
- [ ] **Step 4: Run the tests.** Expected: all pass (`test_labelled_messages` collects 0 items for now).
- [ ] **Step 5: Commit** `Gold Signals: message reader`.

---

### Task 4: Lot size and alert text

**Files:**
- Create: `src/goldsignals/risk.py`, `src/goldsignals/alerts.py`
- Test: `tests/test_risk.py`, `tests/test_alerts.py`

**Interfaces:**
- Produces:
  - `LotResult(lots: float, risk_amount: float, risk_pct: float, limit_pct: float, fits: bool)` (frozen dataclass)
  - `lot_size(balance: float, risk_pct: float, entry_low: float, entry_high: float, sl: float,
    contract_size: float = 100.0, min_lot: float = 0.01, lot_step: float = 0.01) -> LotResult`
  - `format_signal_alert(signal: Signal, lot: LotResult | None, late_by: timedelta | None = None) -> str`
  - `format_followup_alert(followup: FollowUp, linked: StoredSignal | None, late_by: timedelta | None = None) -> str`
  - `format_edit_alert(old: Signal, new: Signal) -> str`
  - `format_deleted_alert(stored: StoredSignal) -> str`
  - `format_review_prompt(text: str) -> str`
  - `REVIEW_BUTTONS = [("Signal", "signal"), ("Update", "followup"), ("Not a trade", "ignore")]` (label, value)

**Lot rule (from the spec):**
- Distance = the **furthest** entry from the SL: `max(|entry_low − sl|, |entry_high − sl|)`. That way, an entry
  anywhere in the range stays within the limit.
- `raw = balance × risk_pct / 100 / (distance × contract_size)`
- `lots = floor(round(raw / lot_step, 9)) × lot_step`
- If `lots < min_lot`: `lots = min_lot` and `fits = False`.
- `risk_amount = lots × distance × contract_size`. Round `lots` to 2 decimals and money to cents.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("balance,risk,sl,lots,amount,fits", [
    (1000, 1.0, 2640, 0.01, 10.0, True),     # $10 away -> exactly 0.01
    (1000, 1.0, 2635, 0.01, 15.0, False),    # min lot forced, 1.5% > 1%
    (3000, 1.0, 2640, 0.03, 30.0, True),     # float trap: 0.03 must not floor to 0.02
    (1000, 2.5, 2640, 0.02, 20.0, True),     # rounds down
    (5000, 1.0, 2640, 0.05, 50.0, True),
])
def test_lot_size(balance, risk, sl, lots, amount, fits):
    r = lot_size(balance, risk, 2645.0, 2650.0, sl)
    assert (r.lots, r.risk_amount, r.fits, r.limit_pct) == (lots, amount, fits, risk)

def test_signal_alert_content():
    s = Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True)
    text = format_signal_alert(s, lot_size(1000, 1.0, 2645.0, 2650.0, 2640.0))
    for part in ["BUY", "2645.00 – 2650.00", "SL 2640.00", "TP Open", "0.01 lots", "$10.00 (1.0%)"]:
        assert part in text

def test_signal_alert_over_limit_warns():    # sl 2635 -> contains "over your 1.0% limit"
def test_signal_alert_without_balance_asks_for_it():   # lot=None -> contains "/balance"
def test_late_marker():                      # late_by=timedelta(minutes=125) -> contains "Late" and "2 h 5 min"
def test_followup_alert_names_signal_and_action():
    # FollowUp((PARTIAL_CLOSE, MOVE_SL), to_breakeven=True) linked to the BUY above
    # -> contains "2645.00", "Close half", "breakeven"
def test_followup_alert_unlinked_says_so():  # linked=None -> contains "couldn't match"
def test_edit_alert_shows_old_and_new_sl():  # 2640 -> 2638: contains "2640.00" and "2638.00"
def test_deleted_alert():                    # contains "deleted" and "2645.00"
```

- [ ] **Step 2: Run** `pytest tests/test_risk.py tests/test_alerts.py -v`. Expected: FAIL (import error).
- [ ] **Step 3: Implement** `lot_size` and the formatters. Plain text, one fact per line, prices to 2 decimals.
- [ ] **Step 4: Run the tests.** Expected: all pass.
- [ ] **Step 5: Commit** `Gold Signals: lot size and alert text`.

---

### Task 5: Linking follow-ups to signals

**Files:**
- Create: `src/goldsignals/link.py`
- Test: `tests/test_link.py`

**Interfaces:**
- Consumes: `signal_at` and `open_signals` (Task 2).
- Produces: `link_followup(conn, msg: RawMessage, window: timedelta = timedelta(hours=48)) -> StoredSignal | None`.
  - A reply to a stored signal wins, even if that signal is closed or a newer signal exists.
  - Otherwise: the newest open signal in `[msg.date − window, msg.date)`.
  - Otherwise: `None`.

- [ ] **Step 1: Write the failing tests:**
  - `test_reply_wins_over_newer_open_signal`
  - `test_no_reply_uses_newest_open_signal`
  - `test_closed_signals_are_skipped`
  - `test_signal_older_than_window_not_linked`
  - `test_reply_to_non_signal_falls_back_to_open_signal`

  Each builds its rows with `save_message`, `save_parse` and `save_link`, like Task 2's tests, and asserts on the
  returned `message_id` (or `None`).
- [ ] **Step 2: Run** `pytest tests/test_link.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `link_followup`.**
- [ ] **Step 4: Run the tests.** Expected: 5 passed.
- [ ] **Step 5: Commit** `Gold Signals: link follow-ups to signals`.

---

### Task 6: Pipeline — store, read, link, alert

**Files:**
- Create: `src/goldsignals/pipeline.py`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces:
  - `class Notifier(Protocol)` with `async def send(self, text: str, buttons: list[tuple[str, str]] | None = None)
    -> None`. Buttons are (label, callback-data) pairs.
  - `class Pipeline` with `__init__(self, conn, settings: Settings, notifier: Notifier,
    now: Callable[[], datetime] = lambda: datetime.now(UTC))` and these methods:
    - `async on_message(self, msg: RawMessage, alert: bool = True) -> ParseResult | None`: returns `None` if the
      message was already stored.
    - `async on_edit(self, msg: RawMessage) -> None`
    - `async on_deleted(self, message_ids: list[int]) -> None`
  - The current `risk_pct` and `balance` come from `get_setting` (keys `"risk_pct"` and `"balance"`), falling back to
    `Settings`.
  - Review buttons carry callback data `f"rv:{value}:{message_id}"`, where `value` comes from `REVIEW_BUTTONS`.
  - Alert keys passed to `mark_alert_sent`:
    - `f"sig:{id}"` (signal)
    - `f"fu:{id}"` (follow-up)
    - `f"rv:{id}"` (review prompt)
    - `f"edit:{id}:{version}"` (edit)
    - `f"del:{id}"` (deletion)

**Behavior:**
- **`on_message`:**
  - `save_message`. If it returns False, stop.
  - Service messages are stored only.
  - Otherwise, parse the text and `save_parse(version 0)`.
  - **FollowUp:** `link_followup`, then `save_link`.
  - **Unreadable:** `add_review`.
  - **Alerting:** only when `alert` is True and the message age is ≤ `catchup_alert_hours`. If the age is greater
    than `late_after_minutes`, pass it as `late_by`. Ignored messages never alert.
- **`on_edit`:**
  - `save_version`, with `edited_at = msg.edit_date or now()`. If the version didn't change, stop.
  - Re-parse and `save_parse(new version)`.
  - If old and new are both Signals and differ: edit alert.
  - If the old one wasn't a Signal and the new one is: signal alert.
- **`on_deleted`:** `mark_deleted`. Every known id that holds a Signal gets a deleted alert.

- [ ] **Step 1: Write the failing tests** (`FakeNotifier` records `(text, buttons)`; `now` fixed at `T0`):

```python
SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"

async def test_live_signal_alerts_once(pipe, sent):
    await pipe.on_message(RawMessage(1, T0, SIG, captured_live=True))
    assert len(sent) == 1 and "BUY" in sent[0][0]

async def test_duplicate_message_no_second_alert(pipe, sent):
    m = RawMessage(1, T0, SIG)
    await pipe.on_message(m); await pipe.on_message(m)
    assert len(sent) == 1

async def test_backfill_never_alerts(pipe, sent, conn):
    await pipe.on_message(RawMessage(1, T0, SIG), alert=False)
    assert sent == [] and isinstance(latest_parse(conn, 1), Signal)

async def test_catchup_recent_message_marked_late(pipe, sent):
    await pipe.on_message(RawMessage(1, T0 - timedelta(minutes=30), SIG))
    assert "Late" in sent[0][0]

async def test_catchup_old_message_stored_silently(pipe, sent, conn):
    await pipe.on_message(RawMessage(1, T0 - timedelta(hours=13), SIG))
    assert sent == [] and isinstance(latest_parse(conn, 1), Signal)

async def test_unreadable_goes_to_review_with_buttons(pipe, sent, conn):
    await pipe.on_message(RawMessage(5, T0, "buy gold above 2650 maybe"))
    assert pending_review_count(conn) == 1
    assert [b[1] for b in sent[0][1]] == ["rv:signal:5", "rv:followup:5", "rv:ignore:5"]

async def test_followup_reply_alert_names_signal(pipe, sent):
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_message(RawMessage(2, T0, "Move SL to BE", reply_to=1))
    assert "2645.00" in sent[1][0] and "breakeven" in sent[1][0]

async def test_edit_changing_sl_alerts(pipe, sent):     # edit 1 -> SL 2638: sent[1] has "2640.00" and "2638.00"
async def test_edit_with_same_text_no_alert(pipe, sent):
async def test_deleted_signal_alerts(pipe, sent):       # on_deleted([1, 99]) -> one alert containing "deleted"
async def test_balance_setting_overrides_config(pipe, sent, conn):  # set_setting("balance", "3000") -> "0.03 lots"
async def test_ignored_message_no_alert(pipe, sent):
```

- [ ] **Step 2: Run** `pytest tests/test_pipeline.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `Pipeline`.**
- [ ] **Step 4: Run the full suite** `pytest -v`. Expected: all pass.
- [ ] **Step 5: Commit** `Gold Signals: message pipeline`.

---

### Task 7: Collector — Telethon backfill and live events

**Files:**
- Create: `src/goldsignals/collector.py`
- Test: `tests/test_collector.py`

**Interfaces:**
- Consumes: `Pipeline` (Task 6), `last_message_id` (Task 2).
- Produces:
  - `to_raw(msg, captured_live: bool) -> RawMessage`, from a Telethon `Message` / `MessageService`:
    - `text = msg.message or ""`
    - `reply_to = msg.reply_to.reply_to_msg_id` (or `None`)
    - `has_photo = msg.photo is not None`
    - `is_service = getattr(msg, "action", None) is not None`
    - Dates forced to UTC.
  - `async backfill(client, entity, conn, pipeline: Pipeline, photos_dir: Path | None, alert: bool = False) -> int`:
    - Iterates `client.iter_messages(entity, reverse=True, min_id=last_message_id(conn) or 0)`.
    - For each message: if `photos_dir` and it has a photo, `await client.download_media(m, file=str(photos_dir /
      f"{m.id}.jpg"))`. Then `await pipeline.on_message(to_raw(m, False), alert=alert)`.
    - Returns the number of messages processed.
  - `register_live(client, entity, pipeline: Pipeline, photos_dir: Path | None) -> None`: attaches
    `events.NewMessage(chats=entity)` (→ `on_message(to_raw(m, True))`), `events.MessageEdited(chats=entity)`
    (→ `on_edit`) and `events.MessageDeleted(chats=entity)` (→ `on_deleted(event.deleted_ids)`).

- [ ] **Step 1: Write the failing tests** (fakes are `SimpleNamespace` objects; `FakeClient.iter_messages` records its
  kwargs and yields the given messages; `download_media` records paths):

```python
def test_to_raw_reads_reply_photo_and_utc(): ...      # naive date in -> tz-aware UTC out; reply_to id; has_photo True
def test_to_raw_service_message(): ...                # action set -> is_service True, text ""

async def test_backfill_resumes_from_last_saved_id(conn, pipe):
    save_message(conn, RawMessage(41, T0, "old"))
    client = FakeClient([fake_msg(42, SIG), fake_msg(43, "hello")])
    assert await backfill(client, "grp", conn, pipe, photos_dir=None) == 2
    assert client.iter_kwargs == {"reverse": True, "min_id": 41}
    assert last_message_id(conn) == 43

async def test_backfill_downloads_photos(conn, pipe, tmp_path): ...  # photo msg -> path tmp_path/"42.jpg" requested
async def test_backfill_does_not_alert_by_default(conn, pipe, sent): ...
```

- [ ] **Step 2: Run** `pytest tests/test_collector.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `to_raw`, `backfill` and `register_live`. `register_live` is thin wiring; it's covered by
  the manual check in Task 9.
- [ ] **Step 4: Run the tests.** Expected: all pass.
- [ ] **Step 5: Commit** `Gold Signals: Telegram collector`.

---

### Task 8: Signal bot — notifier, commands, review answers

**Files:**
- Create: `src/goldsignals/bot.py`
- Modify: `src/goldsignals/db.py` (add `stats`)
- Test: `tests/test_bot.py`

**Interfaces:**
- Consumes: the db functions (Task 2), `format_review_prompt` and `REVIEW_BUTTONS` (Task 4), `Settings`.
- Produces:
  - In `db.py`: `stats(conn) -> dict[str, int | str | None]` with keys `messages`, `signals`, `followups`,
    `review_pending`, `deleted`, `last_message_at` (an ISO string or `None`).
  - `Reply(text: str, buttons: list[tuple[str, str]] | None = None)` (frozen dataclass)
  - `handle_command(text: str, conn, settings: Settings) -> Reply`:
    - `/start` and `/help`: list the commands.
    - `/status`: the stats.
    - `/risk <pct>`: 0.1–5.0, stored as setting `risk_pct`.
    - `/balance <amount>`: > 0, stored as setting `balance`.
    - `/review`: the next pending message, with review buttons, or "Nothing to review".
    - Anything else: help.
  - `handle_review_callback(data: str, conn) -> Reply`: parses `"rv:<label>:<id>"`, calls `label_review`, and replies
    `"Saved as '<button label>'. <n> left to review."`.
  - `make_handlers(owner_id: int, conn, settings: Settings) -> tuple[Callable, Callable]`: returns
    `(on_command(event), on_callback(event))`. Both return immediately when `event.sender_id != owner_id`.
    - `on_command` replies with `event.respond(text, buttons=...)`.
    - `on_callback` answers with `event.edit(text)` and `event.answer()`.
  - `class BotNotifier` (implements `Notifier`): `__init__(self, bot_client, owner_id: int)`. `send` calls
    `bot_client.send_message(owner_id, text, buttons=[[Button.inline(label, data.encode())] ...] or None)`.
  - `register_bot(bot_client, owner_id: int, conn, settings: Settings) -> None`: attaches `make_handlers` to
    `events.NewMessage(pattern=r"^/")` and `events.CallbackQuery(pattern=rb"^rv:")`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_risk_command_validates_and_saves(conn, settings):
    assert "0.5%" in handle_command("/risk 0.5", conn, settings).text
    assert get_setting(conn, "risk_pct") == "0.5"
    rejected = handle_command("/risk 9", conn, settings)
    assert "between 0.1 and 5" in rejected.text and get_setting(conn, "risk_pct") == "0.5"   # unchanged

def test_balance_command(conn, settings): ...     # "/balance 1000" saved; "/balance -5" rejected
def test_status_shows_counts(conn, settings): ... # after 2 saved messages, 1 pending review -> "2" and "1 to review" in text
def test_review_command_offers_buttons(conn, settings): ...   # buttons data == ["rv:signal:5", "rv:followup:5", "rv:ignore:5"]
def test_review_callback_labels(conn): ...        # "rv:ignore:5" -> labelled_messages has ("...", "ignore"); text has "0 left"

async def test_stranger_command_ignored(conn, settings):
    on_command, _ = make_handlers(111, conn, settings)
    ev = FakeEvent(sender_id=999, raw_text="/risk 3")
    await on_command(ev)
    assert ev.responses == [] and get_setting(conn, "risk_pct") is None

async def test_stranger_callback_ignored(conn, settings): ...  # data b"rv:ignore:5" from 999 -> still pending

async def test_notifier_sends_to_owner_with_buttons():
    bot = FakeBotClient(); await BotNotifier(bot, 111).send("hi", [("Signal", "rv:signal:5")])
    assert bot.sent[0][0] == 111 and bot.sent[0][1] == "hi" and bot.sent[0][2][0][0].data == b"rv:signal:5"
```

- [ ] **Step 2: Run** `pytest tests/test_bot.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `stats`, `Reply`, `handle_command`, `handle_review_callback`, `make_handlers`,
  `BotNotifier` and `register_bot`.
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit** `Gold Signals: signal bot`.

---

### Task 9: Command line, coverage report, setup guide — and the first real run

**Files:**
- Create: `src/goldsignals/__main__.py`, `src/goldsignals/report.py`, `README.md`, `start-gold-signals.bat`
- Modify: `src/goldsignals/db.py` (add `id_gaps`)
- Test: `tests/test_report.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - In `db.py`: `id_gaps(conn) -> int`, the count of missing ids between the smallest and largest stored message id.
    Only meaningful for supergroups and channels; the report says so.
  - `coverage_report(conn, top: int = 20) -> str`, containing:
    - counts per kind (signals / follow-ups / ignored / unreadable / service)
    - **parsed share** = (signals + follow-ups) ÷ (signals + follow-ups + unreadable), as a %
    - the id-gap count, labelled as possible deletions
    - the `top` unreadable messages (first 80 characters), oldest first
  - `export_labels(conn, path: Path) -> int`: writes `{"text", "label"}` JSON lines (UTF-8) and returns the count.
  - CLI `python -m goldsignals <command>`, with `--config` (default `config.toml`):
    - `login`: interactive phone and code login for the user client; saves `data/user.session`.
    - `groups`: prints `id  title` for every group and channel the account is in.
    - `backfill`: full history, resumable. Prints the count, then the coverage report.
    - `run`:
      - starts the user client and the bot client (`data/bot.session`, `start(bot_token=...)`)
      - owner id = `(await user.get_me()).id`
      - catch-up `backfill(..., alert=True)`, then `register_live` and `register_bot`
      - runs until stopped
      - logs to `data/logs/goldsignals.log` (UTF-8, rotating)
    - `coverage`: prints the report.
    - `export-labels`: writes `tests/fixtures/labelled_messages.jsonl`.
  - Clients use `flood_sleep_threshold=300`, so Telethon waits out rate limits itself.

- [ ] **Step 1: Write the failing tests:**
  - `test_coverage_counts_and_share`: 3 signals, 1 follow-up, 1 unreadable, 2 ignored → contains `"80%"`, and the
    unreadable text is listed.
  - `test_coverage_reports_gaps`: ids 1, 2, 5 → `"2"` possible deletions.
  - `test_export_labels_writes_jsonl`: 2 labelled → 2 lines, each `json.loads`-able with keys `text` and `label`.
- [ ] **Step 2: Run** `pytest tests/test_report.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `id_gaps`, `report.py` and `__main__.py` (argparse subcommands).
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Write `README.md`.** Setup in order:
  1. Get api_id and api_hash at my.telegram.org.
  2. Create the bot with @BotFather and send it `/start`.
  3. Copy `.env.example` → `.env` and `config.example.toml` → `config.toml`.
  4. `login` (in the user's own terminal; it asks for the phone code).
  5. `groups`, then put the group's id in `config.toml`.
  6. `backfill`.
  7. `run`.

  Also: how to auto-start at login (put a shortcut to `start-gold-signals.bat` in `shell:startup`), and the commands
  the bot understands. `start-gold-signals.bat` changes to the project folder and runs `.venv\Scripts\python -m
  goldsignals run`.
- [ ] **Step 6: Commit** `Gold Signals: command line, coverage report and setup guide`.
- [ ] **Step 7: First real run, with the user.** The user does steps 1–5 of the README; `login` needs their phone code.
  Then run `backfill` and check:
  - `data/gold.db` exists, and `coverage` shows a message count matching roughly what the user sees in the group.
  - `run`, then send `/status` to the bot → it replies, and the messages count matches.
  - The next live signal in the group reaches the phone within seconds.

  Report the coverage numbers to the user.

---

### Task 10: Tune the reader to the group's real messages

Runs after Task 9's backfill, on real data. It finishes Phase 1.

**Files:**
- Modify: `src/goldsignals/reader.py`, `tests/test_reader.py`, `tests/fixtures/labelled_messages.jsonl`

- [ ] **Step 1:** Run `coverage`. Share the unreadable list with the user, and ask them to answer `/review` in the
  bot (or label in chat; Claude records the labels with `label_review`).
- [ ] **Step 2:** Run `export-labels`, then `pytest tests/test_reader.py -v`. Expected: the newly labelled messages
  FAIL wherever the rules disagree.
- [ ] **Step 3:** For each real format that fails, add a named test to `test_reader.py` with the exact expected
  `Signal` / `FollowUp` values from that message, then extend the rules. Never loosen the sanity checks to make a
  message pass.
- [ ] **Step 4:** Run `pytest -v` (expected: all pass), then `coverage`. **Done when:**
  - the parsed share is **≥ 98%**
  - every remaining unreadable message is labelled
- [ ] **Step 5:** Commit `Gold Signals: reader tuned to the group's message formats`. Report the final coverage
  numbers to the user, along with the real follow-up formats found. Those feed Phase 2 (trader) and Phase 3 (grader).
