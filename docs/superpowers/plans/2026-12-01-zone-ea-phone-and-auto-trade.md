# GoldZoneSignals: phone alerts and auto trading — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the GoldZoneSignals EA pushes its signals to the user's phone and gets an Auto trade ON/OFF button that
trades its own signals. The Gold Signals app gets an EA install button, guide steps, and a full GoldZoneSignals
guide.

**Architecture:**
- **The EA** (`mql5/GoldZoneSignals.mq5`) gains four focused include files under `mql5/GoldZoneSignals/`:
  - a rate-limited push queue
  - the Auto trade engine
  - the chart panel
  - a status file
- **The app** gains `src/goldsignals/zoneea.py` (read the EA's status file; find MT5 installs; copy and compile the
  EA), wired into the desktop `Bridge` and the UI's guide.
- **Nothing flows from the app to the EA.** The EA writes `Common\Files\GoldSignals\ea.txt`, and the app reads it.

**Tech Stack:** MQL5 (MetaEditor CLI compile); Python 3.12 (stdlib only), pytest; vanilla JS in pywebview
(`ui/app.js`).

**Spec:** `docs/superpowers/specs/2026-12-01-mt5-phone-alerts-and-auto-trade-design.md`

## Global Constraints

**Never open MT5:**
- Don't launch `terminal64.exe`, from the app or during the build; the user asked for this.
- Compiling with `MetaEditor64.exe /compile` is allowed.

**The zone signal rules don't change.** In `GoldZoneSignals.mq5`, these keep their logic:
- `ScanZones`, `LegDir`, `IsBase`, `AtrBefore`, `StructureBias`
- the pattern and zone part of `CheckForSignal`
- the levels in `Emit`

`src/goldsignals/zonereplay.py` must stay a correct mirror of them.

**Pushes:** at most 255 characters each, 2 a second, and 10 in any 60 seconds. No push in the Strategy Tester
(`Print` instead).

**Auto trade defaults** (EA inputs, verbatim from the spec):

| Setting | Default |
|---|---|
| Spread | at most $0.60 |
| Trades open | at most 2 (1 on a netting account) |
| Trades a day (UTC) | at most 3 |
| Daily stop | 3% closed loss |
| Risk per trade | 1% |
| Max lot | 0.10 |
| Minimum lot | used only if it risks at most 2% |

**Trade handling:**
- open at the market with the signal's SL ($12) and a TP at +$25 from the signal's entry
- at +$12: close half if the volume is at least 2× the minimum lot, and move the SL to entry
- close at 17:00 UTC

**The Auto switch:**
- **OFF by default.**
- **On a live (REAL) account,** the first ON asks once in a MessageBox naming the account; after that it's
  remembered per account.
- **Turning it OFF:** no new trades; delete the EA's pending orders; keep managing its open trades to the end.
- **After a restart:** nothing is closed; the switch comes back as it was.

**Files:**
- The status file is `%APPDATA%\MetaQuotes\Terminal\Common\Files\GoldSignals\ea.txt`, in the format pinned in Task 4.
- The app reads it; nothing else is exchanged.
- No new Python dependencies.
- The app keeps its rule: it never opens MT5.

**Commits and copy:**
- Commit messages use `Gold Signals: <description>`, never `feature:`, on the branch `zone-ea-phone-auto`.
- Guide and UI copy is in plain words, matching the existing guide's style.

**Compile check (used by Tasks 1–4).** It copies the EA into this PC's MT5 data folder and compiles it:

```bash
EXP="$APPDATA/MetaQuotes/Terminal/FAD0FCCA9AC8F69D35CA12142C718BEA/MQL5/Experts"
LOG="$TEMP/gzs-compile.log"
cp mql5/GoldZoneSignals.mq5 "$EXP/" && rm -rf "$EXP/GoldZoneSignals" && cp -r mql5/GoldZoneSignals "$EXP/"
"$APPDATA/MetaTrader 5/MetaEditor64.exe" "/compile:$(cygpath -w "$EXP/GoldZoneSignals.mq5")" "/log:$(cygpath -w "$LOG")"
iconv -f utf-16 -t utf-8 "$LOG" | grep -E "error|warning|Result"
```

It passes when the output is `Result: 0 errors, 0 warnings`.

## Review Focus

1. **Two charts, or two copies of the EA, on one account** give the same signal in the same minute. **Only one
   trade opens:** a global-variable lock plus a check of the comment. *Task 2.*
2. **MT5 restarts mid-trade**, after +$12 but before the SL moved, or after 17:00 UTC. **On the next tick or timer
   the EA finishes the job:** management works from the position's own state. *Task 2.*
3. **The market is closed at 17:00 UTC** (a holiday). **The close is retried every second until it works, with one
   push.** *Task 2.*
4. **A broker whose gold contract isn't 100 oz, or whose symbol is named differently.** **The lot comes from the
   symbol's own profit maths** (`OrderCalcProfit`), never a hard-coded 100. *Task 2.*
5. **`ea.txt` half-written, from an older version, or garbage.** **The app shows "not seen" and never crashes:**
   atomic write in the EA, a tolerant parser. *Tasks 4 and 5.*

---

### Task 0: Branch and a baseline commit

The EA and today's research are uncommitted on `main`. This commit gives a baseline, so Task 2 can show with a diff
that the signal rules are untouched.

- [ ] **Step 1:** Run `git checkout -b zone-ea-phone-auto` in `gold-signal-ea`.
- [ ] **Step 2:** Run `.venv\Scripts\python -m pytest -q`. Expected: `325 passed, 1 skipped`.
- [ ] **Step 3: Commit everything currently untracked or modified:**
  - `README.md`
  - `src/goldsignals/__main__.py`, `eacompare.py`, `grader.py`, `prices.py`, `zonereplay.py`
  - `tests/test_eacompare.py`, `test_grader.py`, `test_zonereplay.py`
  - `mql5/`, `analysis/`
  - the three `docs/superpowers/specs/2026-12-01-*` files and this plan

  The message is `Gold Signals: zone EA, price replay, group grader, Checkpoint 2 findings, phone/auto-trade design`.

### Task 1: EA push queue, short pushes, and the start-up push

**Files:**
- Create: `mql5/GoldZoneSignals/Push.mqh`
- Modify: `mql5/GoldZoneSignals.mq5`:
  - `OnInit` / `OnDeinit`: start and stop a 1-second timer, and send the start-up push
  - a new `OnTimer`
  - `Notify`
  - the follow-up texts in `FollowOpenSignals`

**Interfaces:**
- **Produces:**
  - `void PushQueue(const string text)`: queues a push, cut to 255 characters. In the tester it `Print`s instead.
  - `void PushPump()`: sends at most one queued push per call, only if fewer than 10 went out in the last 60 seconds.
    It's called from `OnTimer`.
  - `string AccountLabel()`: e.g. `87654321 MetaQuotes-Demo (DEMO)`.
  - `void OnTimer()` in the main file. Tasks 2–4 add calls to it.

- [ ] **Step 1:** Write `Push.mqh`.
  - The queue is a `string` array capped at 50. When it overflows, drop the oldest and `Print` that it was dropped.
  - Keep a ring of the last 10 send times.
  - When `TERMINAL_NOTIFICATIONS_ENABLED` is false, `Print` one explanation per session and drop the push.
- [ ] **Step 2:** Route the push from `Notify` through `PushQueue`. Pop-up, Telegram and tester behaviour stay as
  they are.
- [ ] **Step 3:** Give every follow-up a short push text: `Notify` gets a non-empty `shortText`.

  | Follow-up | Push text |
  |---|---|
  | half | `Gold BUY @4180.50: +120 pips, close half, move SL to 4180.50` |
  | all | `Gold BUY @4180.50: +250 pips, close all` |
  | SL | `Gold BUY @4180.50: SL hit (-120 pips)` |
  | entry after half | `Gold BUY @4180.50: stopped at entry, +60 pips banked` |
  | time | `Gold BUY @4180.50: close now at +35 pips (17:00 UTC)` |

  Values come from the follow-up; the pop-up keeps today's long text.
- [ ] **Step 4:** Send the start-up push from `OnInit` (not in the tester):
  `GoldZoneSignals is running on <AccountLabel()>`. Task 2 appends the Auto state.
- [ ] **Step 5:** Run the compile check. Expected: `Result: 0 errors, 0 warnings`.
- [ ] **Step 6:** Commit with `Gold Signals: EA pushes through a rate-limited queue, short follow-up pushes,
  start-up push`.

### Task 2: EA Auto trade engine

**Files:**
- Create: `mql5/GoldZoneSignals/Trade.mqh`
- Modify: `mql5/GoldZoneSignals.mq5`:
  - a new input group after "Alerts"
  - `#include <Trade\Trade.mqh>`
  - the `Signal` struct gets `bool traded`
  - `Emit`: try the trade
  - `FollowOpenSignals`: no `Notify` for a traded signal, results still logged
  - `OnTick` / `OnTimer`: call `AutoManage()`
  - a new `OnTradeTransaction`
  - the start-up push gets `, Auto trade ON|OFF`

**Interfaces:**
- **Consumes:** `PushQueue`, `AccountLabel` (Task 1); `UtcNow()`, `GmtOffset()`, `Pips()`, `Px()` (existing).
- **Produces:**
  - `bool AutoIsOn()`
  - `bool AutoSetOn(bool on, string &why)`: handles the live confirmation; OFF calls `AutoDeletePending()`.
  - `bool AutoTrySignal(int dir, double entry, double sl, long sigId, string &why)`: true when a trade opened;
    otherwise `why` is one short sentence.
  - `void AutoManage()`
  - `void AutoOnTransaction(const MqlTradeTransaction &trans)`
  - `int AutoTradesToday()`
  - `double AutoPnlToday()`
  - `string AutoLastResult()`: for the panel, e.g. `traded #123456` or `not traded: spread $0.85 > $0.60`.

**New inputs** (group `"Auto trade (button on the chart)"`):

| Input | Default |
|---|---|
| `InpMagic` | 26120101 |
| `InpRiskPct` | 1.0 |
| `InpMaxLot` | 0.10 |
| `InpMinLotCeilPct` | 2.0 |
| `InpMaxSpread` | 0.60 |
| `InpMaxTrades` | 2 |
| `InpMaxTradesDay` | 3 |
| `InpDailyStopPct` | 3.0 |
| `InpSlippage` | 30 points |

**Rules to implement exactly:**

- **State:**
  - The Auto state is the global variable `GZS_AUTO_<login>` (1 or 0; missing means OFF).
  - Live confirmation is `GZS_LIVEOK_<login>`. When it's missing on a REAL account, turning ON shows `MessageBox`,
    with `MB_YESNO|MB_ICONWARNING`:
    `Turn on Auto trade for the LIVE account <login> (<server>)? The EA will place real trades with real money.`
    Yes sets it; No leaves Auto OFF and returns `why = "not confirmed"`.
- **Checks, in this order.** The first failure sets `why`:
  1. Auto is on.
  2. Algo trading is allowed: `TERMINAL_TRADE_ALLOWED` and `MQL_TRADE_ALLOWED`.
  3. The signal hasn't been traded: no position or deal today with comment `GZS <sigId>`.
  4. The spread is at most `InpMaxSpread`.
  5. Open EA positions are below `InpMaxTrades`, or below 1 on `ACCOUNT_MARGIN_MODE_RETAIL_NETTING`.
  6. `AutoTradesToday()` is below `InpMaxTradesDay`.
  7. Today's closed P/L is above −`InpDailyStopPct`% of the balance.
  8. The lot rule passes.
  9. The lock is won: `GlobalVariableTemp` + `GlobalVariableSetOnCondition` on `GZS_T_<sigId>` from 0 to 1.
- **"Today"** is UTC: server-time start = UTC midnight + `GmtOffset()`. The history comes from `HistorySelect`, using
  deals with `InpMagic`.
  - `AutoTradesToday` counts `DEAL_ENTRY_IN`.
  - The P/L sums profit, swap and commission over exit deals.
- **Lot:**
  - `OrderCalcProfit` gives the loss of 1.0 lot over the SL distance.
  - lots = floor(balance × `InpRiskPct`% ÷ that loss ÷ step) × step, capped at `InpMaxLot`.
  - If that's below the minimum lot: use the minimum lot when its loss is at most `InpMinLotCeilPct`% of the
    balance; otherwise `why = "0.01 lot risks $X (Y%), over the 2% limit"`.
- **Open:** `CTrade` with `InpMagic` and `InpSlippage`, filling by symbol.
  - A market BUY or SELL with SL = the signal's `sl` and TP = `entry` ± `InpCloseAt` (0 = none).
  - The comment is `GZS <sigId>`.
  - Push: `Opened BUY 0.02 @4180.60 SL 4168.50 TP 4205.50 (GZS <sigId>)`.
- **Manage.** `AutoManage`, every tick and every second, for each position with `InpMagic` on `_Symbol`:
  - **gain** = bid − open for a buy, open − ask for a sell.
  - **At entry** means |SL − open| < 2 points.
  - **The half step:** if `InpHalfAt > 0`, the SL isn't at entry, and (gain ≥ `InpHalfAt` or the global variable
    `GZS_H_<ticket>` exists):
    - if the volume is at least 2× the minimum lot and `GZS_H_<ticket>` isn't set yet, `PositionClosePartial` the
      half (rounded down to the step, at least the minimum), then set `GZS_H_<ticket>`
    - then `PositionModify` the SL to open, keeping the TP
    - push `Closed half, SL to entry` or `SL moved to entry`
  - **The 17:00 close:** close time = the UTC day of the open + `InpCloseUTC` hours (the next day if that isn't after
    the open). When `UtcNow()` is past it, `PositionClose`.
    - On failure, retry next call.
    - Push once, using `GZS_C_<ticket>` as the sent-flag: `Closed at 17:00 UTC: +35 pips`.
- **`AutoOnTransaction`:** for `TRADE_TRANSACTION_DEAL_ADD` exit deals with `InpMagic` and reason `DEAL_REASON_SL` or
  `DEAL_REASON_TP`, push one of:
  - `TP hit +250 pips`
  - `Stopped at entry`, when |profit| < $0.50 at SL
  - `SL hit -120 pips`

  pips = price move × 10.
- **`AutoDeletePending`:** deletes orders with `InpMagic` on `_Symbol`.
- **In `Emit`:** call `AutoTrySignal(dir, nearEdge, sl, s.id, why)` when Auto is on.
  - On success, set `s.traded = true`.
  - Otherwise push `Not traded: <why>`, unless `why` is "Auto trade is off".

- [ ] **Step 1:** Add the inputs, the include, and `Trade.mqh` with the functions above.
- [ ] **Step 2:** Hook `Emit`, `FollowOpenSignals`, `OnTick`, `OnTimer`, `OnTradeTransaction`, and the start-up
  push.
- [ ] **Step 3:** Run the compile check. Expected: `Result: 0 errors, 0 warnings`.
- [ ] **Step 4:** Check the signal rules are untouched.

  Run: `git diff -U0 main -- mql5/GoldZoneSignals.mq5 | grep -nE "^[-+].*(LegDir|IsBase|AtrBefore|ScanZones|StructureBias|InpLeg|InpBase|InpMaxZone|touchLo|touchHi|retest)"`

  Expected: no output.
- [ ] **Step 5:** Commit with `Gold Signals: EA Auto trade engine (checks, lot from the account, half close and SL
  to entry, 17:00 close, restart-safe)`.

### Task 3: EA panel and the Auto trade button

**Files:**
- Create: `mql5/GoldZoneSignals/Panel.mqh`
- Modify: `mql5/GoldZoneSignals.mq5`:
  - `ShowStatus` is replaced by `PanelUpdate()`, called every second and on each new trigger candle
  - a new `OnChartEvent`
  - `OnDeinit` deletes the panel

**Interfaces:**
- **Consumes:** `AutoIsOn`, `AutoSetOn`, `AutoTradesToday`, `AutoPnlToday`, `AutoLastResult` (Task 2); `g_bias`,
  `g_zones`, `InSession` (existing).
- **Produces:**
  - `void PanelCreate()`
  - `void PanelUpdate()`
  - `void PanelDelete()`
  - the button object `GZS_btn_auto`

**The panel:**
- In the top-left corner of the chart. It uses `OBJ_RECTANGLE_LABEL`, `OBJ_LABEL` lines and `OBJ_BUTTON`.
- It doesn't show in the non-visual tester.
- These lines, in order:
  1. `GoldZoneSignals`, and the button `Auto trade: ON` (green `clrSeaGreen`) or `Auto trade: OFF` (grey
     `clrDimGray`)
  2. `Account <login> DEMO|REAL · spread 0.25`
  3. `Push to phone: on` or `Push to phone: off (no MetaQuotes ID)` / `(turned off in Options)`, then
     `· zones 14 · H1 structure bullish`
  4. `HH:MM UTC · watching for signals` or `· signals 12:00-15:30 UTC`
  5. `Last signal: SELL 13:30 UTC · <AutoLastResult() or "Auto off">`
  6. `Today: 1 trade · P/L $-12.40`, with `· daily stop reached` when it applies

**`OnChartEvent`:** on `CHARTEVENT_OBJECT_CLICK` of `GZS_btn_auto`:
- `AutoSetOn(!AutoIsOn(), why)`
- on failure, `Alert(why)`
- reset the button's pressed state
- `PanelUpdate()`

- [ ] **Step 1:** Write `Panel.mqh` and the hooks.
- [ ] **Step 2:** Run the compile check. Expected: `Result: 0 errors, 0 warnings`.
- [ ] **Step 3:** Commit with `Gold Signals: EA chart panel with the Auto trade button and live-account
  confirmation`.

### Task 4: EA status file for the app

**Files:**
- Create: `mql5/GoldZoneSignals/Status.mqh`
- Modify: `mql5/GoldZoneSignals.mq5` (`OnTimer` calls `StatusWrite()` every 10th second; `Emit` records the last
  signal time)

**Interfaces:**
- **Produces:**
  - `void StatusWrite()`
  - the file format below, which Task 5 parses

**The format:** written to `GoldSignals\ea.tmp`, then `FileMove` to `GoldSignals\ea.txt` with
`FILE_COMMON|FILE_REWRITE`, so the file is never half-written. The folder is made with `FolderCreate("GoldSignals",
FILE_COMMON)`. It isn't written in the tester. ASCII, one `key=value` per line:

```
version=1
time_utc=2026-12-01 13:45:10
account=87654321
server=MetaQuotes-Demo
demo=1
symbol=XAUUSD
push=1
mqid=1
algo=1
auto=0
last_signal_utc=2026-12-01 13:30
```

The fields:
- `push` is `TERMINAL_NOTIFICATIONS_ENABLED`; `mqid` is whether `TERMINAL_MQID` is set; `algo` is as in Task 2's
  check 2.
- `last_signal_utc` is empty when there hasn't been a signal.

- [ ] **Step 1:** Write `Status.mqh` and the hooks.
- [ ] **Step 2:** Run the compile check. Expected: `Result: 0 errors, 0 warnings`.
- [ ] **Step 3:** Commit with `Gold Signals: EA writes its status for the app's guide`.

### Task 5: The app's EA module (`zoneea.py`)

**Files:**
- Create: `src/goldsignals/zoneea.py`
- Test: `tests/test_zoneea.py`

**Interfaces:**
- **Produces:**
  - `EA_SOURCE: Path`: the repo's `mql5` folder (`Path(__file__).resolve().parents[2] / "mql5"`)
  - `def common_files(appdata: Path) -> Path`: `appdata/MetaQuotes/Terminal/Common/Files`
  - `@dataclass(frozen=True) class EaStatus`: `at: datetime` (UTC), `account: str`, `server: str`, `demo: bool`,
    `symbol: str`, `push: bool`, `mqid: bool`, `algo: bool`, `auto: bool`, `last_signal: datetime | None`
  - `def read_status(appdata: Path) -> EaStatus | None`: reads `GoldSignals/ea.txt`. Returns `None` when the file is
    missing, unreadable, `version` isn't 1, or a required key is missing or bad.
  - `def status_summary(st: EaStatus | None, now: datetime) -> dict`: keys `seen`, `fresh` (age ≤ 60 s),
    `age_minutes`, `push_ready` (push and mqid), `algo`, `auto`, `demo`, `account`, `symbol`, `problem`
    (`str | None`)
  - `@dataclass(frozen=True) class Mt5Install`: `data_dir: Path`, `metaeditor: Path | None`
  - `def find_installs(appdata: Path) -> list[Mt5Install]`: each `MetaQuotes/Terminal/<folder>` with an
    `origin.txt` (UTF-16; its text is the install path), whose `MetaEditor64.exe` is used if it exists
  - `def compile_with_metaeditor(metaeditor: Path, mq5: Path) -> tuple[bool, str]`: runs
    `[metaeditor, f"/compile:{mq5}", f"/log:{log}"]` with `CREATE_NO_WINDOW`, reads the UTF-16 log, and is ok only
    if the `Result:` line has `0 errors` and the `.ex5` exists. Otherwise it returns the error lines.
  - `def install_ea(installs: list[Mt5Install], source: Path = EA_SOURCE, compile=compile_with_metaeditor) -> dict`:
    into each install's `MQL5/Experts`, copies `GoldZoneSignals.mq5` and replaces the `GoldZoneSignals/` folder,
    then compiles. Returns `{"ok": bool, "results": [{"folder": str, "ok": bool, "error": str}], "error": str|None}`.
  - `def ea_installed(installs: list[Mt5Install]) -> bool`: any `MQL5/Experts/GoldZoneSignals.ex5` exists.

**Problem texts** (exact, first match wins):
1. Not seen: `The EA hasn't run yet: attach GoldZoneSignals to an XAUUSD chart.`
2. Stale: `The EA isn't on a chart (last seen {n} min ago).`
3. Push off: `Push notifications are off in MT5: Tools › Options › Notifications.`
4. No ID: `MT5 has no MetaQuotes ID: paste it in Tools › Options › Notifications.`
5. Otherwise `None`.

The error when no install is found: `MetaTrader 5 isn't installed on this PC (no data folder under
%APPDATA%\MetaQuotes\Terminal).`

- [ ] **Step 1: Write the failing tests in `tests/test_zoneea.py`.**
  - `test_reads_status_file`: the sample from Task 4 → `account == "87654321"`, `demo`, `push`, `mqid`,
    `not auto`, `last_signal == datetime(2026,12,1,13,30,tzinfo=UTC)`.
  - `test_bad_status_files_are_none`: each of these gives `None`:
    - no file
    - an empty file
    - `version=2`
    - a missing `time_utc`
    - `time_utc=garbage`
    - half a file (the first 3 lines)
  - `test_summary_fresh_and_problems`:
    - fresh, all ok → `fresh` and `problem is None`
    - 12 minutes old → `problem == "The EA isn't on a chart (last seen 12 min ago)."`
    - `push=0` → the push-off text
    - `mqid=0` → the no-ID text
    - `None` → `seen is False` and the not-seen text
  - `test_finds_installs_from_origin`: `tmp/Terminal/ABC/origin.txt`, written with `encoding="utf-16"`, points to
    `tmp/MT5` containing `MetaEditor64.exe` → one install with that MetaEditor. A folder without `origin.txt` is
    skipped.
  - `test_install_copies_and_compiles`: a fake source with `GoldZoneSignals.mq5` and `GoldZoneSignals/Push.mqh`. A
    fake `compile` writes the `.ex5` and returns `(True, "")`. Then both files are in `MQL5/Experts/`, the result is
    `ok`, and `ea_installed(...)`.
  - `test_install_reports_compile_error`: the fake returns `(False, "GoldZoneSignals.mq5(12,3) : error 256")` →
    `ok is False` and the folder result carries that text.
  - `test_install_without_mt5_explains`: `install_ea([])` → `ok is False` with the exact error above.
- [ ] **Step 2:** Run `.venv\Scripts\python -m pytest tests/test_zoneea.py -q`. Expected: it fails on the
  `ModuleNotFoundError` for `goldsignals.zoneea`.
- [ ] **Step 3:** Implement `zoneea.py` to the interfaces above.
- [ ] **Step 4:** Run `.venv\Scripts\python -m pytest tests/test_zoneea.py -q`. Expected: all pass.
- [ ] **Step 5:** Commit with `Gold Signals: read the EA's status, find MT5 installs, install and compile the EA`.

### Task 6: Wire the EA into the desktop app

**Files:**
- Modify: `src/goldsignals/desktop/app.py`:
  - `Bridge.__init__`, with new parameters `ea_appdata: Path | None = None` (default `Path(os.environ["APPDATA"])`)
    and `compile_ea=None`
  - `state()` and `_guide()`
  - new methods `install_zone_ea()` and `set_ea_push_arrived()`
- Test: `tests/test_desktop_app.py`

**Interfaces:**
- **Consumes:** everything in Task 5.
- **Produces, for the page:**
  - `state()["zone_ea"]` = `status_summary(...)` + `{"installed": bool}`
  - `state()["guide"]` gains the keys `ea_installed`, `ea_push_ready`, `ea_attached` (= `fresh`), `ea_push_arrived`
    (setting `guide_ea_push_arrived`), and `ea_auto`
  - `install_zone_ea() -> dict` (`install_ea`'s result)
  - `set_ea_push_arrived() -> {"ok": True}`

- [ ] **Step 1: Write the failing tests.**
  - Update `test_guide_tracks_progress`'s first expected dict with the five new keys, all `False`. Pass
    `ea_appdata=tmp_path` there so the real PC isn't read.
  - `test_zone_ea_status_and_guide`:
    - a fresh `ea.txt` (`time_utc` = now) in `tmp_path/MetaQuotes/Terminal/Common/Files/GoldSignals/` → `zone_ea`
      has `fresh` and `push_ready`, and the guide has `ea_attached` and `ea_push_ready`
    - `set_ea_push_arrived()` → `ea_push_arrived`
  - `test_install_zone_ea_through_the_bridge`: a fake install folder plus a fake `compile_ea` → `ok`, and the guide
    has `ea_installed`.
- [ ] **Step 2:** Run `.venv\Scripts\python -m pytest tests/test_desktop_app.py -q`. Expected: the new tests fail.
- [ ] **Step 3:** Implement the `Bridge` changes. `find_installs` may be cached for 30 s.
- [ ] **Step 4:** Run `.venv\Scripts\python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit with `Gold Signals: the app shows the EA's status and installs the EA`.

### Task 7: Guide steps, the GoldZoneSignals guide sheet, and the Settings entry

**Files:**
- Modify: `src/goldsignals/desktop/ui/app.js`:
  - `guideSteps()`, `renderGuide()`, `guideAction()`, `openSheet()`
  - a new `renderEaGuide()`
  - the Settings section
- Modify: `src/goldsignals/desktop/ui/fake-api.js`:
  - `zone_ea` sample data, the new guide keys, `install_zone_ea`, `set_ea_push_arrived`
  - the view `ea-guide`
- Modify (if needed): `src/goldsignals/desktop/ui/style.css`, for a section heading in the guide list
- Test: `tests/test_ui_copy.py`

**Interfaces:**
- **Consumes:** `S.zone_ea`, `S.guide.ea_*`, `api.install_zone_ea()`, `api.set_ea_push_arrived()` (Task 6).
- **Produces:**
  - the sheet name `"ea-guide"`
  - the guide actions `ea-guide`, `ea-install`, `ea-arrived`

**Guide steps.** All optional, under a heading `Phone alerts from the EA`, in the spec's §6.6 order:

| Step | Done when | Actions |
|---|---|---|
| MT5 on your phone | `ea_push_ready` | `Full guide` |
| Turn on push in desktop MT5 | `ea_push_ready` | — |
| Install the EA | `ea_installed` | `Install the EA in MT5` |
| Attach it | `ea_attached` | — |
| Check the phone | `ea_push_arrived` | `It arrived` |
| Auto trade | `ea_auto` | `Full guide` |

- When `S.zone_ea.problem` is set, it shows on the first step that isn't done.
- The install result goes in `guideNote`: `Installed in N MT5 folder(s).` or the first error.
- The Auto trade step's body says plainly: `In testing this strategy lost money (−1,235 pips over 75 signals). The
  limits below are its only brake.` It then lists the seven default limits.

**The GoldZoneSignals guide sheet** (`renderEaGuide`) is one scrolling sheet with the spec's five parts (§6.7) as
headings:
1. What the strategy is
2. Set it up, step by step
3. The settings
4. What each push means
5. Troubleshooting

**Values that must appear exactly:**
- `12:00–15:30 UTC`
- zones on `M30, H1 and H4`
- `Rally-Base-Rally`, `Drop-Base-Rally`, `Drop-Base-Drop`, `Rally-Base-Drop`, `SBR`, `RBS`
- `15-minute engulfing or rejection-wick candle`, `H1 market structure`
- the signal: `$10` entry range; SL `$12` from entry; at most `3 a day, 2 running, 30 minutes apart`
- exits: `+$12` half and SL to entry; `+$25` close all; `17:00 UTC`
- the lot example: `$1,000 at 1% risk is 0.01 lot, about $12 at risk`
- the test: `75 signals`, `45% won`, `−1,235 pips (about −$124 at 0.01 lot)`, `not a proven strategy`
- every Auto trade default from the Global Constraints

**Entry points:**
- **Settings:** a new section `GoldZoneSignals EA` with a status line (`problem`, or `Running on <account> · Auto
  trade ON/OFF`) and the buttons `Open the guide` and `Install the EA in MT5`.
- **The guide's `Full guide` actions.**

- [ ] **Step 1: Write the failing test `tests/test_ui_copy.py::test_ea_guide_states_the_strategy_and_its_result`.** It
  reads `app.js` and asserts each pinned value above is present: `"12:00–15:30 UTC"`, `"−1,235 pips"`,
  `"75 signals"`, `"not a proven strategy"`, `"Rally-Base-Rally"`, `"17:00 UTC"`, `"$0.60"`, `"3%"`, `"0.10"`.
- [ ] **Step 2:** Run `.venv\Scripts\python -m pytest tests/test_ui_copy.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement the UI changes and the `fake-api.js` additions.
- [ ] **Step 4:** Run `node --check src/goldsignals/desktop/ui/app.js` and
  `node --check src/goldsignals/desktop/ui/fake-api.js`, then `.venv\Scripts\python -m pytest -q`. Expected: no
  syntax errors, and all tests pass.
- [ ] **Step 5:** Check it by eye: open `src/goldsignals/desktop/ui/dev.html#ea-guide`, then `#guide` and
  `#settings`, in a browser. The sheet, steps and buttons appear; nothing overflows at 1000 px wide.
- [ ] **Step 6:** Commit with `Gold Signals: EA guide steps, the GoldZoneSignals guide, and the Settings entry`.

### Task 8: README, install, and the hand-over checklist

**Files:**
- Modify: `README.md`: the "Your own signals: the GoldZoneSignals EA" section. Keep its "don't use for live
  signals" test result, and add:
  - phone pushes
  - the Auto trade button and its limits
  - the app's install button and the in-app guide
- Modify: `mql5/backtest.ini`, only if the EA's new inputs need defaults there (Auto trade stays off in the tester)

- [ ] **Step 1:** Update the README section.
- [ ] **Step 2:** Run `.venv\Scripts\python -m pytest -q`. Expected: all pass.
- [ ] **Step 3:** Install for real through the app's code.

  Run: `.venv\Scripts\python -c "from goldsignals.zoneea import *; import os; from pathlib import Path; print(install_ea(find_installs(Path(os.environ['APPDATA']))))"`

  Expected: `'ok': True` for the install at `C:\Users\Glophics\AppData\Roaming\MetaTrader 5`.
- [ ] **Step 4:** Run `.venv\Scripts\python -m goldsignals ea-replay --to 2026-11-28`. Expected: still `EA signals:
  75`, unchanged, because the signal rules weren't touched.
- [ ] **Step 5:** Commit with `Gold Signals: README for EA phone alerts and Auto trade`.
- [ ] **Step 6: Hand the user the demo checklist.** The build never opens MT5, so the user runs these on a demo
  account. Each check, and what should happen:

  | Check | Expected |
  |---|---|
  | Attach the EA | the start-up push arrives; the guide ticks "Attach it" |
  | A signal (or the next one in 12:00–15:30 UTC) | it's pushed |
  | Auto ON, demo | the next signal opens with SL and TP; the push says so |
  | +$12 | half closes (with 0.02+ lots) or the SL moves to entry |
  | TP, SL and 17:00 | each closes with a push |
  | Auto OFF with a trade open | the trade is still managed |
  | Restart MT5 with a trade open | management carries on; no second trade |
  | The same EA on two charts | one trade per signal, though both charts push it |
  | Spread or daily cap reached | a `Not traded:` push with the reason |
  | A live account | the confirmation names the account (press No to leave it off) |
