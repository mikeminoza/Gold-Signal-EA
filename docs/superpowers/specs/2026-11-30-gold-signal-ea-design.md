# Gold Signal App — Design

Date: 2026-11-30
Status: **approved by the user on 2026-11-30**

## 1. Intent and why

The user follows a Telegram group that posts gold (XAUUSD) signals in a fixed format:

```
Gold buy now @ 1234-5678        (the example used placeholder numbers; real ones look like 2645-2650)

SL: 1234
TP: Open

** entry slowly
** manage your risk
```

They want **a signal app, for themselves only**, with three jobs:

1. **Relay.** Read every signal the group posts and send it on immediately, cleaned up, with a suggested lot size.
2. **Learn.** Build an AI from the group's history and every new message. It starts giving **its own signals**, so
   the user isn't dependent on the group, **which might disappear**.
3. **Trade (optional).** When MT5 is connected and auto-trade is switched on, place the trades too.

The user trades on **MT5**, on Windows. The group trades **only XAUUSD**.

## 2. Goals

1. **Preserve the group's full history** before it can disappear, and keep saving every new message.
2. **Relay group signals** to the user's phone within seconds, cleaned up, with a lot size computed from their risk
   setting.
3. **Auto-trade (optional)** the group's signals on MT5, including the group's follow-ups (close, move SL, ...).
4. **Grade the group's history** against real prices, so the user knows whether it is worth following.
5. **An AI that gives its own gold signals** in the same style as the group's. It learns from the group's calls (all of
   them, good and bad), is tested honestly before being trusted, and keeps learning as new data arrives.
6. **Auto-trade AI signals** too, but only after the AI has proven itself (§7.7).

## 3. Non-goals

- Other people receiving the signals: channels, subscribers, multiple users. **Just the user, for now.**
- Beating the group. The AI imitates the group; grading is a sanity check, not a filter.
- Deep learning on raw charts (too little data). Symbols other than gold. MT4.
- A standalone MQL5 EA. In v1 the AI runs inside the app. A standalone EA remains a possible later step.

## 4. Anti-goals (failure even if it technically works)

- **The AI auto-trading before it has proven itself,** on history and then live.
- **Fooling ourselves:** a model that looks great on past data because it was fitted to it, or trained on information
  the group didn't have at the time. Walk-forward tests on unseen months are mandatory, with thresholds written down
  before the results are seen.
- **A black box.** Every AI signal says why, in plain words.
- **Double or stale trades:** trading the same signal twice after a restart, or trading a signal hours late after the
  app was offline.
- **A bug that risks more than the set limits.** Hard caps are checked before every order, whatever sent it.

## 5. Constraints and known facts

- **Machine:** Windows 10, Python 3.12.10. MT5 desktop installed at `%APPDATA%\MetaTrader 5`. Python packages
  `MetaTrader5` and `telethon` not installed yet.
- **Telegram:** the user is a member of the group, not an admin, so it has to be read as the user's own account
  (Telethon, with api_id/api_hash from my.telegram.org). A Telegram Desktop export isn't possible right now; accept one
  if it becomes possible.
- **Edits and deletions:** for a non-admin, Telegram only gives a message's current text and its last edit time.
  Deleted messages are gone. The user hasn't noticed the provider editing signals; results come as separate messages.
- **Trading account:** a **separate account** from the user's manual trading, with a balance **under $1,000**. At that
  size, gold's 0.01-lot minimum (about $1 per $1 move on most brokers) usually allows a single entry per signal, not
  several. A cent account would allow more.
- **Price data:** live and historical prices come from the MT5 terminal, through the `MetaTrader5` Python package.
  Brokers often keep only months of M1 history, so an external source may be needed for older history (e.g. Dukascopy).
  The Python package can't read MT5's economic calendar (only MQL5 can), so news times come from a small MQL5 export
  script or another calendar source.
- **Time zones:** Telegram is UTC. MT5 server time is broker-specific. Everything is stored in UTC.
- **Gold's symbol name differs by broker**, so it's a setting.
- **Formats not yet seen:** real follow-up messages. The history will show them.

## 6. Approaches

### 6.1 The AI (picked by the user: C)

| | Approach | Trade-off |
|---|---|---|
| A | Trained model only | Catches subtle patterns. A black box, and the easiest to overfit. |
| B | Hand-found rules only | Readable, needs less data. Fails if the provider isn't consistent. |
| **C** | **Hybrid (picked).** ML finds which conditions predict the group's calls. Clear findings become readable rules; the model can serve as a filter, or lead if only it passes (§7.6). | More steps, but it shows how rule-based the provider is before anything is committed. |

### 6.2 How the rest is built (Claude's calls, the user handed over the how)

- **Signals arrive through the user's own private Telegram bot.** The user already lives in Telegram, it's free, and it
  supports tap buttons. Alternative considered: push notifications in the user's `pnl-tracker` app. More work (backend
  table plus push), so it's a possible later addition.
- **Trades are placed directly from the app through the `MetaTrader5` Python package,** not through an EA. With a single
  entry per signal there's no need for tick-by-tick management inside MT5. The SL is set on the order at the broker, so
  open trades stay protected even if the app stops.
- **One Python app** runs everything on the user's PC, with a Windows VPS later for round-the-clock running.

## 7. Design

### 7.1 Collector

- Logs in as the user. Downloads the group's **entire history** (text, edit times, reply links, timestamps, images)
  and then **saves every new message live**. Storage is append-only and unchanged (SQLite, images on disk).
- **Messages caught live:** the original text is saved as it arrives, plus each later edit, with times.
- **History downloaded after the fact:** edited messages are flagged. A signal edited within a few minutes of posting is
  a typo fix and is used normally. Later-edited past signals are left out of AI training. Gaps in message numbers are
  counted as deletions.

### 7.2 Reader

- Turns messages into records:
  - **Signals:** time, direction, entry low/high, SL, TP or "open".
  - **Follow-ups:** TP hit, close, move SL, partial close, cancel. Each is linked to its signal by reply, or by being
    the nearest open signal.
- Text rules plus sanity checks; nonsense is rejected (e.g. a buy with SL above entry).
- Messages it can't read go to a **review list**. The bot asks the user what each one means, and the answer becomes a
  permanent test case. This is how the reader learns new message styles.

### 7.3 Signal bot (the user's phone)

- **Group signals:** sent within seconds, cleaned up: direction, entry range, SL, TP, and the lot size for the user's
  risk setting. Each also says whether it fits the risk limit at the minimum lot.
- **AI signals:** the same layout, clearly marked **AI**, plus the plain-words reasons ("London session · price near
  yesterday's low · 40 min after US CPI") and the AI's current stage (on trial / proven).
- **Buttons:** in "ask me" mode, each signal has **Take trade / Skip**.
- **Confirmations:** trade opened, SL moved, closed (with result), skipped (with the reason).
- **Daily summary:** group and AI signals and results.
- **Controls:** settings by chat command: auto-trade mode per source, risk per trade, mute AI signals, status.

### 7.4 Trader (optional; needs MT5 running and logged in)

- **Modes, set separately for group signals and AI signals:**
  - **Off:** alerts only.
  - **Ask me:** a tap places the trade.
  - **Auto.**
- **Group signals:** one entry at market while price is inside the entry range, with the SL from the signal. With
  "TP: Open" there's no TP; the trade follows the group's follow-ups (close, move SL, partial close). A **fallback TP**
  setting is available and off by default.
- **AI signals:** entry, SL and exit plan come from the AI. AI auto mode stays **locked** until the AI is proven
  (§7.7).
- **Lot size:** risk % of balance ÷ SL distance, rounded down to the broker's lot step. If even the minimum lot would
  break the risk limit, the trade is **skipped** and the user is told why.
- **Safety, checked before every order:**
  - max lot, max open trades, max trades per day
  - a daily loss stop
  - a spread limit
  - **stale guard:** never trade a signal older than a set number of minutes, or once price has left its range
  - **no doubles:** each signal is traded at most once, even after a restart
  - **account check:** confirms a hedging account, and refuses netting
- A magic number and comment mark every trade by source (group or AI).

### 7.5 Grader — Checkpoint 1

- Replays every past signal against prices: entry in the range, SL hit or not, exit from the group's follow-ups (or
  *unresolved* when "TP: Open" has no follow-up, with a few fixed exit rules compared).
- Output: the group's track record (win rate, average R, worst losing streak, drawdown, by month), plus how many
  signals were edited or deleted. Also exported as CSV for the `pnl-tracker` journal.
- Also reports: the group's usual SL sizes, and how many signals a given risk % would skip on an account under $1,000.
- **Checkpoint 1:** the user decides whether the group is worth following, and worth teaching the AI. Relaying keeps
  running either way.

### 7.6 AI — Checkpoint 2

- **Dataset:** market moments (e.g. every M5 bar) described by features:
  - trend on M15 / H1 / H4
  - distance from recent highs and lows, and from round numbers
  - volatility (ATR) and the size of the recent move
  - session, time of day, weekday
  - time to and since high-impact US news
- **Label:** did the group call buy, sell or nothing then?
- Also learns the group's habits: SL distance, entry range width, holding time, exits.
- Interpretable models (gradient-boosted trees, shallow decision trees, feature importance) surface the conditions
  behind their calls.
- **Walk-forward test:** train on earlier months, test on later unseen months. Measured three ways:
  - of the AI's calls, how many the group also made
  - of the group's calls, how many the AI caught
  - whether the AI's simulated trades made money
- **Checkpoint 2:** pass thresholds are written down and approved by the user before the test is run. Then:
  - **The readable rules pass:** the AI signals by the rules, with the model as a filter if it helps. Rules win even if
    the model alone scores slightly higher.
  - **Only the model passes:** the AI is **model-led** (the user accepted this). Every signal states its reasons.
  - **Neither passes:** no AI signals. The user gets a report of what was learned about the provider. Relaying and
    group auto-trading carry on.

### 7.7 AI stages: on trial → proven

- **No AI signals until it passes Checkpoint 2.** An untested AI's signals would just be noise.
- **On trial:** AI signals are sent, marked "on trial", and scored live: each against what the group did, and against
  the price. AI auto-trade is locked.
- **Proven:** after a trial period with results meeting the agreed thresholds, the user can unlock AI auto-trade, on
  demo first.

### 7.8 Keep learning

- New messages flow in continuously.
- The AI retrains **monthly** (a setting) on the group's new signals while the group exists, plus the AI's own results.
- Each retrain produces a **report**: current versus proposed, scored on the newest data. A change qualifies only if it
  passes the same walk-forward test, and **goes live only when the user approves it**.
- After the group is gone, the AI learns only from its own results. It can tune which setups it takes; it can't
  discover new ones.

### 7.9 Fit with the `pnl-tracker` journal

- Running the existing `PnLTrackerSync` EA on the separate trading account sends every closed trade to the journal.
  Ids include the account number, and trade comments mark the source (group or AI).
- The group's graded history can be imported as CSV.

### 7.10 Tools and where it runs

- **Python 3.12:** Telethon (reading the group *and* running the bot, so one library and one event loop),
  MetaTrader5 (prices and trading), pandas, LightGBM / scikit-learn, SQLite, pytest.
- A small MQL5 script only if needed for exporting news times.
- Runs on the user's PC; a Windows VPS later.
- Project folder: `C:\Users\Glophics\mike\skibidi\gold-signal-ea\`.

## 8. Phases and gates

```
P1 Collector + reader + signal bot   → group signals reach the phone (and the history is safe)
P2 Trader for group signals          → demo account first, then the separate live account (user's call)
P3 Grader                            → [Checkpoint 1: is the group worth following and teaching the AI?]
P4 AI build + walk-forward test      → [Checkpoint 2: can it predict unseen months?]
P5 AI on trial                       → live scoring, no AI auto-trade
P6 AI proven                         → user may unlock AI auto-trade (demo first)
Keep-learning runs from P5 on.
```

Each gate is a stop-and-report to the user.

## 9. Left to the builder

Exact features and timeframes; model settings; storage schema; folder layout; parsing rule details; bot command names
and message wording; external price and calendar sources; how reasons are worked out for a model-led AI; test
structure; default values for caps and timeouts (conservative, all adjustable).

## 10. Calls Claude made (for the user to check)

1. **Signals come through a private Telegram bot.** `pnl-tracker` push notifications are a possible later addition.
2. **Trades are placed straight from the app** through MT5's Python library, not through an EA.
3. **Auto-trade has three modes per source** (off / ask me / auto). The default is **ask me**.
4. **Group trades follow the group's follow-ups.** The fallback TP for "TP: Open" is off by default.
5. **No AI signals until it passes the history test.** Then it's "on trial" with live scoring. AI auto-trade unlocks
   only once it's proven, and only by the user.
6. **One entry at market inside the range.** A trade is skipped when the minimum lot would break the risk limit.
7. **Stale guard and no-doubles:** old signals and repeats are never traded.
8. **Retrain monthly,** report first, nothing changes without approval.
9. **Rules win over the model** if both pass.
10. **Edits within a few minutes count as typo fixes.** Later-edited past signals are left out of AI training.
11. **A hedging account is required.**

## 11. Decisions from the user

1. **Main purpose:** give signals: relay the group's, and an AI's own, with optional auto-trade when MT5 is connected.
2. **Signals are for the user only,** for now.
3. **AI approach C** (hybrid).
4. **A model-led AI is acceptable** if only the model passes, as long as each signal states its reasons.
5. **The provider doesn't edit signals,** as far as the user has noticed. Results come as separate messages.
6. **Trading account:** separate from manual trading, balance under $1,000.
7. **The group trades only XAUUSD.** Platform: MT5.
8. **The reason for the AI:** not depending on the group, which might disappear.
