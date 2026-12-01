# GoldZoneSignals: phone alerts and auto trading — design

Date: 2026-12-01
Status: **approved by the user on 2026-12-01**, with a complete setup guide and a strategy overview added at their
request (§6.7)

## 1. Intent and why

The user trades gold **in MT5 on their phone**. Desktop MT5 on their PC is **the viewer and the signal giver**.

- **The EA:** the **GoldZoneSignals** EA built earlier (`mql5/GoldZoneSignals.mq5`) runs on a desktop XAUUSD chart.
  Its rules are a supply/demand zone retest plus an engulfing or rejection candle, 12:00–15:30 UTC.
- **What changes:**
  1. **Its signals reach the phone** as MT5 push notifications, along with their follow-ups.
  2. **An Auto trade ON/OFF button on the chart.** When it's on, the EA trades its own signals on the desktop MT5
     account, **demo or live, with no extra setup**.
- **The Telegram group's signals stay in the Gold Signals app only,** as today. They aren't pushed to the phone and
  aren't traded by the EA.
- **The app gets a setup guide** for the EA, in its existing Getting started checklist.

**The user's decision, with the risk stated:** in the replay over Sep 2025–Nov 2026, the EA's rules **lost
1,235 pips over 75 signals** (about −$124 at 0.01 lot), and matched the group's calls only at chance level. The
original design said the app's own signals would auto-trade only after proving themselves. The user chose not to lock
it. This design follows that choice; the safety limits in §6.3 are the only brake.

**Accounts:** the phone's MT5 is logged into the user's own trading account. The desktop MT5, where the EA runs and
auto-trades, is logged into a different account. Pushes reach the phone through its **MetaQuotes ID**, whatever
account each side uses.

## 2. Goals

1. **Each EA signal reaches the phone within seconds,** with the same content as now, cut to fit a push:
   - direction, entry range and SL
   - "TP: Open", or TP1/TP2 if set
   - the reason, shortened
2. **Each follow-up reaches the phone too:**
   - "close half, SL to entry"
   - "close all"
   - "SL hit"
   - "stopped at entry"
   - "close now" at 17:00 UTC
3. **An Auto trade ON/OFF button on the chart.** When it's on, the EA trades its own signals within the safety
   limits, and the pushes report what it did.
4. **A setup guide in the app** whose steps tick themselves off where possible, and an EA install button.
5. **A full GoldZoneSignals guide in the app:** what the strategy is, in plain words, with its test result stated
   honestly. It also covers complete setup on the phone and the PC, the settings, what each push means, and
   troubleshooting (§6.7).

## 3. Non-goals

- **The group's signals on the phone or in the EA.** They stay in the app.
- **Any data passed from the app to the EA.** Only the EA's status file goes the other way.
- **Changing the zone strategy's rules.** It keeps giving the signals it gives today; trading them is new.
- **Touching trades the EA didn't open:** anything on the phone's account, or placed by hand on the desktop account.
- **A VPS, other symbols, or several desktop accounts at once.**
- **The app's "Place in MT5" button and its market entry** for group signals. Unchanged here; possibly a separate
  piece of work later.

## 4. Anti-goals (failure even if it works)

- **Auto trading with the button OFF.**
- **A live account auto-trading before the user has clicked a confirmation that names that account.**
- **One signal traded twice,** for example after a restart.
- **A trade left unmanaged.** Once the EA opens a trade, it keeps moving the SL and closing on time, ON or OFF,
  across restarts.
- **Risk above the limits** because of a bug. The caps in §6.3 are checked before every order.
- **Push spam:** more than one push per event, or more than MT5 allows.

## 5. Constraints and facts

- **Desktop MT5 must be open,** with the EA on a chart, for pushes and auto trades. The Gold Signals app isn't needed
  for either; it's only needed for the guide.
- **MT5 pushes:**
  - They come only from a running desktop terminal, once the phone's **MetaQuotes ID** is entered under Tools ›
    Options › Notifications with "Enable push notifications" ticked.
  - `SendNotification` allows at most 2 a second and 10 a minute, and 255 characters each.
  - The EA can check `TERMINAL_NOTIFICATIONS_ENABLED` and `TERMINAL_MQID`.
- **The app never opens MT5** (existing rule). Compiling with `MetaEditor64.exe /compile` doesn't open the terminal
  and is allowed.
- **The replay must stay in step.** `src/goldsignals/zonereplay.py` mirrors the zone signal rules. They don't change
  here; trade handling is new and lives only in the EA.
- **Gold's symbol name differs between brokers.** The EA trades the chart's symbol.
- **Times:** `TimeGMT()` live, as the EA does today.

## 6. Design

### 6.1 Approaches

The earlier choice of **A (the EA does the MT5 side)** stands. With the group's signals out, there's nothing for the
app to do in MT5, so B (the app trades through Python) no longer applies. A separate EA for trading was dropped: one
EA gives one thing to attach and one panel.

### 6.2 Pushes

- **What's pushed:** every signal and follow-up the EA already alerts on, sent with `SendNotification` when the "Push
  to the MT5 phone app" input is on (on by default, as today).
- **Short text:** a short form fits the 255-character limit, for example `EA: Gold BUY now @ 4180.5-4170.5 SL 4168.5 TP
  open | H1 RBR + M15 engulfing`, and `+120 pips: close half, SL to entry 4180.5`.
- **When Auto trade is on,** trade pushes say what the EA did: "Opened BUY 0.02 @ 4180.6", "Closed half, SL to
  entry", "TP hit +250 pips", "SL hit −120 pips", "Closed at 17:00 UTC".
- **When it's off,** follow-ups stay worded as now, for someone trading by hand.
- **The queue:** pushes go through a queue that sends no more than 2 a second or 10 a minute.
- **On attach:** "GoldZoneSignals is running on <account> (DEMO/REAL), Auto trade ON/OFF". The guide uses this as
  its test.
- **Telegram:** the existing Telegram input stays as it is.

### 6.3 Auto trade

**ON:** each new signal that passes the checks is traded on the desktop account:
1. **Open at the market** (the same moment the signal is given) with the signal's SL ($12 away) and a TP at +$25. The
   comment is `GZS <signal id>`, plus the EA's magic number.
2. **At +$12:** close half (if the lot splits into two lots of at least the minimum) and move the SL to entry. If it
   can't be split, just move the SL to entry; the TP stays at +$25. This is today's follow-up rule.
3. **At 17:00 UTC:** close what's left (today's "close now").

**OFF** (the user's choice (b)):
- no new trades
- **delete any pending orders it placed** (none in this design, since entries are at the market; kept for safety)
- **trades it already opened are still managed to the end:** the half close, the SL move and the 17:00 close

**After a restart:** nothing is closed or deleted. The EA finds its open trades again by magic number and comment and
keeps managing them, and the switch comes back as it was.

**A live (REAL) account** asks for confirmation once, when Auto is first turned on: a MessageBox naming the account.
After that the choice is remembered, across restarts too. A demo account doesn't ask. There is no other setup or
unlock.

**Checks before every order.** Any failure skips the trade and pushes why; the signal itself is still pushed. All
limits are EA inputs with these defaults:
- Auto trade is on, and algo trading is allowed in MT5.
- This signal hasn't been traded (no open trade or history deal with its comment).
- The spread is at most **$0.60**.
- At most **2** EA trades open; at most **1** on a netting account.
- At most **3** EA trades today (UTC).
- Today's closed loss from EA trades is under **3%** of the balance (the daily stop).
- **The lot:**
  - the account balance × **risk 1%** ÷ the $12 risk, rounded down to the lot step
  - at most a **max lot of 0.10**
  - if that's below the minimum lot, the minimum lot is used, but only if it risks at most **2%** of the balance;
    otherwise the trade is skipped

### 6.4 The panel

A small block in the chart's top corner:
```
 GoldZoneSignals        [ Auto trade: OFF ]
 Account 87654321 DEMO · spread 0.25
 Push to phone: on · zones 14 · structure H1 bullish
 Last signal: SELL 13:30 UTC · not traded (Auto off)
 Today: 0 trades · P/L $0.00
```
- The button is green when ON and grey when OFF.
- It replaces the current chart comment.

### 6.5 The status file for the app

The EA rewrites `Common\Files\GoldSignals\ea.txt` every 10 seconds. It holds:
- the time, account, server, DEMO/REAL, and the symbol
- whether push is enabled with a MetaQuotes ID set
- whether algo trading is allowed
- whether Auto trade is on
- the time of the last signal

### 6.6 The app

**A new guide section, "Phone alerts from the EA",** added to Getting started as optional steps, ticked off from
`ea.txt` where possible:

1. **MT5 on your phone.** Install it and log in. Find your **MetaQuotes ID** in the phone app's Settings, under
   Messages or "Chat and Messages". *Ticked by step 2.*
2. **Turn on push in desktop MT5.** Tools › Options › Notifications: tick "Enable Push Notifications", paste the ID,
   press **Test**. *Ticked when `ea.txt` reports push enabled with an ID.*
3. **Install the EA.** Button: **Install the EA in MT5**. *Ticked when the compiled `.ex5` is in place.*
4. **Attach it.** Open an XAUUSD **M15** chart and drag **GoldZoneSignals** onto it from Navigator › Expert Advisors.
   Tick "Allow Algo Trading" if you'll use Auto trade. Your phone gets "GoldZoneSignals is running". *Ticked when
   `ea.txt` is fresh.*
5. **Check the phone.** Button: **It arrived** (if not, the step lists the usual causes). *Ticked by the button.*
6. **Auto trade (optional).** Turned on with the panel's button. The step says plainly that this strategy lost money
   in testing, and lists the limits. *Ticked when `ea.txt` reports Auto on.*

If `ea.txt` goes stale or says push is off, the steps say what's wrong, for example "MT5 has no MetaQuotes ID" or "The
EA isn't on a chart (last seen 12 min ago)".

**Install button:**
- The app copies `mql5/GoldZoneSignals.mq5` into the `MQL5\Experts` folder of each MT5 install under
  `%APPDATA%\MetaQuotes\Terminal\<id>\`. It reads `origin.txt` to find that install's `MetaEditor64.exe`.
- It compiles the EA with `/compile`, and shows success or the compile error.

### 6.7 The GoldZoneSignals guide (asked for at approval)

A new sheet in the app, **"GoldZoneSignals guide"**. It opens from:
- the Getting started steps (a "Full guide" link on each new step)
- Settings
- the guide's install step

It's written in plain words, in the style of the existing guide. It has five parts.

**1. What the strategy is**
- **What it trades:** gold on the chart it's attached to (XAUUSD M15), signals only **12:00–15:30 UTC,
  Monday–Friday**: the New York open, when the group posts too.
- **Zones:**
  - A **demand zone** is where price paused and then rallied: Rally-Base-Rally or Drop-Base-Rally.
  - A **supply zone** is where it paused and then dropped: Drop-Base-Drop or Rally-Base-Drop.
  - Zones are found on M30, H1 and H4.
  - A zone that price closes through **flips** once: support becomes resistance (SBR), resistance becomes
    support (RBS).
- **The trigger:** price comes back into a zone, then a **15-minute engulfing or rejection-wick candle** confirms it,
  in the direction of the **H1 market structure**.
- **The signal**, in the group's format:
  - entry range $10 from the current price
  - SL $2 beyond it ($12 from entry)
  - "TP: Open"
  - the reason in one line
  - at most 3 a day, 2 running, 30 minutes apart
- **Exits:** close half at +$12 and move the SL to entry; close all at +$25; close at 17:00 UTC.
- **Auto trade:**
  - what ON and OFF do, and that open trades are always managed to the end
  - the confirmation on a live account
  - every limit and its default
  - how the lot is worked out, with a worked example: $1,000 at 1% risk is 0.01 lot, about $12 at risk
- **How it tested,** stated plainly:
  - replayed on real gold prices over Sep 2025–Nov 2026: 75 signals, 45% won, **−1,235 pips (about −$124 at
    0.01 lot)**
  - it agreed with the group's calls only at chance level
  - **it's not a proven strategy;** using it on a live account is the user's choice
  - where the full findings are kept

**2. Complete setup, step by step**
1. **Phone:**
   - install MetaTrader 5 from the App Store or Google Play, and log into your account
   - find your **MetaQuotes ID**: Settings › Messages, or "Chat and Messages", depending on the app version
2. **Desktop MT5:**
   - log into the account the EA should trade (demo to start is safest)
   - Tools › Options › Notifications: tick "Enable Push Notifications", paste the ID, press **Test**, and check the
     phone
3. **Install the EA:** the app's **Install the EA in MT5** button. To do it by hand instead, copy the file to
   `MQL5\Experts` (File › Open Data Folder in MT5) and compile it in MetaEditor with F7.
4. **Open a chart:** File › New Chart › XAUUSD, then M15. The symbol may be named XAUUSD.m, XAUUSDm, GOLD and so on
   at some brokers.
5. **Attach the EA:**
   - Navigator (Ctrl+N) › Expert Advisors › GoldZoneSignals, dragged onto the chart
   - in the window that opens: the **Common** tab's "Allow Algo Trading" (only needed for Auto trade), the
     **Inputs** tab (defaults are fine; see part 3), then OK
   - the EA's icon in the chart's top-right corner shows it's running
6. **Check the phone** for "GoldZoneSignals is running".
7. **Auto trade (optional):**
   - turn on MT5's **Algo Trading** toolbar button, then the panel's **Auto trade** button
   - on a live account, confirm once
8. **Keep it running:**
   - the PC on, MT5 open, the chart open
   - stop Windows from sleeping
   - the app isn't needed for pushes or trades
   - one PC only

**3. The settings (EA inputs):** a table of the inputs that matter, with their defaults and what they do:
- the push and pop-up switches
- the session hours
- the entry width and SL
- the follow-up levels
- the signal limits
- the Auto trade limits: risk, max lot, the minimum-lot ceiling, spread, open trades, trades a day, the daily stop
- the Telegram fields
- the log file

**4. What each push means:** an example of every push and what to do about it (when trading by hand) or what the EA
did (with Auto trade on): a signal, close half, close all, SL hit, stopped at entry, close now at 17:00, and skipped
(with each reason).

**5. Troubleshooting:**
- **No pushes:**
  - no MetaQuotes ID, or push notifications off
  - the EA isn't on a chart, or MT5 is closed
  - outside 12:00–15:30 UTC, or on a weekend
  - the market is closed
  - the phone's notifications are off for MT5
- **Auto on but no trades:**
  - the Algo Trading button is off
  - a limit reached (the skip push says which)
  - the spread is too wide
  - "Allow Algo Trading" is unticked in the EA's settings
- **Signals at odd times:** the computer's clock or time zone is wrong.
- **Two pushes for every signal:** the EA is on two charts or two PCs.

**The README's GoldZoneSignals section** is updated to match, more briefly, with a pointer to the in-app guide.

## 7. Testing

- **The app:**
  - `ea.txt` parsing and staleness
  - the guide's tick logic
  - the install step, with a fake folder and a fake compiler
  - the GoldZoneSignals guide sheet opens from each entry point and shows its test numbers (in the fake-api UI
    preview)
- **The EA:**
  - it must compile with 0 errors
  - signals are unchanged: a Strategy Tester signal log still matches `ea-replay`
  - an Auto trade demo run: open; half close and SL to entry; TP; the 17:00 close; OFF still managing open trades;
    restart pick-up with no double; each cap's skip push; the confirmation on a REAL account (checked once on a real
    account with Auto left off)
  - the push queue respects the limits

## 8. Left to the builder

- The panel layout and object names
- Push wording within 255 characters
- How the Auto state is stored (global variable or a file)
- How open trades are found after a restart
- The order filling mode
- The `ea.txt` format
- Error wording
- The tests' structure

## 9. Decided by the user

1. **The phone gets GoldZoneSignals' signals only.** The group's signals stay in the app.
2. **Auto trade** trades GoldZoneSignals' own signals, on the desktop account.
3. **No demo lock:** it works on demo and live with no extra setup. The user knows the replay lost money.
4. **OFF** stops new trades and deletes unfilled orders; open trades are managed to the end.
5. **Different accounts:** the phone and the desktop EA are on different accounts.
6. **Approach A:** the EA does the MT5 side.

## 10. Calls made for the user to check

1. **A live account asks for one confirmation click** when Auto is first turned on, then remembers the choice.
2. **Default limits:**
   - spread $0.60
   - 2 trades open (1 on netting)
   - 3 trades a day
   - a 3% daily loss stop
   - risk 1% per trade
   - max lot 0.10
   - a 2% ceiling for the minimum lot
3. **Auto trades follow the EA's existing follow-up rules:** half at +$12 with the SL to entry, all at +$25, and the
   17:00 UTC close.
4. **The setup test is the EA's own "is running" push when it's attached,** plus MT5's own Test button, rather than an
   app-to-EA test.
5. **"Place in MT5" for group signals is unchanged here.** It still buys at the market, which lost money in the
   group test, and is left for separate work.
