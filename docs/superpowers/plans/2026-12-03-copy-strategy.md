# Copying a group's strategy: research and group check — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Answer whether news or other markets explain which bursts Gold VIP Signals trades (against a bar fixed in
advance), and add a "Can this group's strategy be copied?" check to the Results screen.

**Architecture:** The research is analysis scripts in `analysis/2026-12-03-news-markets/` reading the group's database
read-only and Dukascopy one-minute prices saved under `data/prices/<instrument>/`. The check is a pure module
`src/goldsignals/groupcheck.py` (signs and verdict from a list of signals, a chatter count and gold bars), run in the
background by a `Worker` like Results, exposed by the Bridge and drawn at the top of the Results sheet.

**Tech Stack:** Python 3.12, pytest, sqlite3, pywebview Bridge, plain JS UI.

**Spec:** `docs/superpowers/specs/2026-12-03-copy-strategy-design.md` and, for the research,
`docs/superpowers/specs/2026-12-03-news-markets-pass-bar.md`.

## Global Constraints

- Don't open MT5 (user's words: "dont open the mt5 again, just find another way").
- The research works on the learning months (2025-09-23 to 2026-04-30) only; the test months are loaded only for a
  rule that passed, once.
- The 34 rule settings and the pass bar are as written in the pass-bar doc; none is added after seeing results.
- Tests never reach the network (Gemini, Telegram, Dukascopy). `data/` is never committed.
- Commits only with the user's go-ahead: `Gold Signals: <description>`, ending with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- The check says it gives hints, not proof. Verdict thresholds: score ≥ 2/3 of the checked weight "system", ≤ 1/3
  "person", else "mixed" (6 and 3 of 9 when every sign is checked). At least 50 signals.

## Review Focus

- A group with fewer than 50 signals, or none, or no database yet: the section says how many it has; no error.
- Gold prices missing for some signal days: the price sign uses the signals it has, says how many, and is "not
  checked" (counts toward neither side) below half.
- Signals whose reading lacks an SL or TP1 (open TP, market orders): the SL/TP signs skip them and still work.
- Deleted signals and re-read messages: only the latest reading of messages not deleted counts (like Results).
- Post times exactly on a candle boundary in the wrong time zone: times are UTC from Telegram; 5-minute boundaries
  are the same in every whole-hour zone.

---

### Task 1: Other markets' prices and the burst table (research)

**Files:**
- Create: `analysis/2026-12-03-news-markets/markets.py` (done: download and load), `analysis/2026-12-03-news-markets/bursts.py`

**Interfaces:**
- Produces: `bursts.learning_bursts() -> list[dict]` with, per burst: `t` (first minute, UTC epoch), `end`, `dir`
  (+1 gold rose / −1 fell), `size` (|r15| at start), `theirs` (bool), `day` (NY date), and the measures
  `dollar_confirms`, `bonds_confirm`, `stocks_same`, `news_jump` (max of the 08:30 and 10:00 dollar jumps released
  before `t`, or None), `news_minutes` (minutes since that release), `news_dir` (+1 dollar jumped up); plus
  `coverage` (share of the group's learning-month signals that are "theirs" in some burst).

- [ ] **Step 1:** Finish the download (`markets.py`); check every weekday from 2025-09-15 to 2026-11-28 is saved for
  the three instruments. Expected: no missing weekday files.
- [ ] **Step 2:** Write `bursts.py` per the pass bar's "moments" and "measures" (bars closed before `t` only; typical
  units = mean |15-minute move| over the previous 24 hours, every 15 bars; the news jump in 5-minute units).
  It asserts no bar or signal at or after 2026-05-01 is read.
- [ ] **Step 3:** Run it. Expected: a count of bursts, of theirs, and the coverage, printed.

### Task 2: Part 1 and part 2 on the learning months, then the findings (research)

**Files:**
- Create: `analysis/2026-12-03-news-markets/describe.py`, `analysis/2026-12-03-news-markets/rules.py`,
  `docs/superpowers/specs/2026-12-03-news-markets-findings.md`

- [ ] **Step 1:** `describe.py`: per measure, medians (theirs / skipped) and the separation score (chance a taken
  burst scores higher than a skipped one, ties half). Expected: a table; scores ≥ 0.65 or ≤ 0.35 flagged.
- [ ] **Step 2:** `rules.py`: the 34 settings, graded with `zonereplay.Follower(Params())` exactly as
  `analysis/2026-12-01-checkpoint2/train_fade.py` (market entry, $0.30 spread, SL $12), and matched to the group with
  `eacompare.match` (60 minutes). Prints per setting: signals, pips per signal, both halves, matched share, caught
  share, days, agreement, sell baseline, and PASS/fail against the three bars including neighbours.
- [ ] **Step 3:** If a setting passes: run the best one once on the test months (a `--test` flag, the only code path
  that loads them) and grade it. If none passes: don't.
- [ ] **Step 4:** Write the findings page in plain words (what was asked, the numbers, what it means for an EA).

### Task 3: `groupcheck.py`: the signs and the verdict

**Files:**
- Create: `src/goldsignals/groupcheck.py`, `tests/test_groupcheck.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) GroupSignal(at: datetime, direction: str, entry_low: float, entry_high: float, sl: float | None, tp1: float | None, text: str)`
  - `@dataclass(frozen=True) Sign(key: str, title: str, weight: int, system: bool | None, text: str)` (`system` None:
    not checked)
  - `MIN_SIGNALS = 50`
  - `read_history(conn) -> tuple[list[GroupSignal], int]`: latest readings of signals not deleted, oldest first, and
    the number of other messages that are neither signals nor follow-ups (parse kinds `ignored` and `unreadable`),
    not deleted, not service
  - `candle_sign(signals) -> Sign`, `chatter_sign(signals, chatter) -> Sign`, `template_sign(signals) -> Sign`,
    `sl_sign(signals) -> Sign`, `tp_sign(signals) -> Sign`, `quiet_sign(signals) -> Sign`,
    `price_sign(signals, day_bars: Callable[[date], list[Bar]]) -> Sign`
  - `check(signals, chatter, day_bars) -> dict`: `{"enough", "signals", "needed", "score", "checked", "verdict"
    ("system" | "person" | "mixed" | None), "verdict_text", "signs": [Sign as dict]}`

Thresholds and weights are the design doc's table. The near entry is `entry_high` for a buy and `entry_low` for a
sell (as `eacompare.read_group_calls`); the risk is |near − sl|. Template shape: each line lower-cased, numbers
(`\d+(?:[.,]\d+)?`) replaced by `#`, spaces collapsed, blank lines dropped.

- [ ] **Step 1: Write the failing tests:**
  - `test_bot_like_history_is_a_system`: 60 signals posted at hh:m5:20 (minute % 5 == 0), one template, SL always
    $12, TP1 always 2× risk, spread over all 24 hours, 0 chatter, and bars where each signal fades a $8 15-minute move
    that it is the only such move of its day → verdict `"system"`, score 9 of 9.
  - `test_person_like_history_is_a_person`: 60 signals at random seconds and minutes, mixed templates, varied SL and
    TP, all between 13:00 and 16:00 UTC, 600 chatter messages, bars with many $8 moves a day of which it takes one →
    verdict `"person"`.
  - one test per sign at its threshold (e.g. `candle_sign` at 59% → False, 60% → True; `quiet_sign` with a 6-hour gap
    → False).
  - `test_fewer_than_50_signals_says_how_many`: 49 signals → `enough` False, `verdict` None, `signals` 49.
  - `test_price_sign_without_prices_is_not_checked`: `day_bars` returning [] → `system` None, and the verdict uses
    the remaining 7 weight (≥ 2/3 of 7 → system).
  - `test_read_history_skips_deleted_and_takes_the_latest_reading` on a temporary database built with `db.connect`.
- [ ] **Step 2:** Run `.venv/Scripts/python -m pytest tests/test_groupcheck.py -q` — expected: fails (no module).
- [ ] **Step 3:** Implement `groupcheck.py`.
- [ ] **Step 4:** Run the tests — expected: pass; then the full suite.

### Task 4: The check on the Results screen

**Files:**
- Modify: `src/goldsignals/desktop/results.py` (or a new `src/goldsignals/desktop/groupcheck.py` worker),
  `src/goldsignals/desktop/app.py`, `src/goldsignals/desktop/ui/app.js`, `ui/fake-api.js`, `ui/style.css`,
  `README.md`, `tests/test_desktop_app.py`

**Interfaces:**
- Consumes: Task 3's `read_history`, `check`.
- Produces: Bridge `group_check() -> dict` (the worker's snapshot: `check()`'s dict plus `running`, `progress`,
  `error`; `{"enough": False, "signals": 0, ...}` when the group was never connected) and `refresh_group_check()`;
  both in `fake-api.js` (test_ui_copy checks the names).

- [ ] **Step 1: Write the failing tests** in `tests/test_desktop_app.py`: `group_check()` before any group database
  says 0 signals; with a fixture database of 60 bot-like signals (and a stand-in price folder) a refresh gives verdict
  "system".
- [ ] **Step 2:** Run them — expected: fail (no method).
- [ ] **Step 3:** Implement the worker (reads under its own connection, gold bars from the saved prices only, using
  `prices.SavedPrices`), the Bridge methods, the Results-sheet section (verdict, score, one line per sign with a ✓
  system-like / ✗ person-like / – not checked mark, and the "hints, not proof" note), the fake-api data, the README
  paragraph.
- [ ] **Step 4:** Run the tests, `node --check`, `test_ui_copy` — expected: pass. Screenshot the Results sheet
  (headless Edge on `dev.html#results`).
- [ ] **Step 5:** Run the check on the real group's database (read-only) and note its verdict and lines in the
  findings page.
- [ ] **Step 6:** Full suite; ask the user before committing.
