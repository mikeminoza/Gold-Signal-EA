# Gold Signals

A Windows desktop app that reads your Telegram gold-signal group through your own account and saves its full history.
It shows each signal with **Copy** buttons (lot, SL, TP, entry) and a Windows notification, so you can enter trades
without opening Telegram. With MT5 open, it adds a live price check and **Place in MT5**, and it never places an order
without your confirmation. It also collects the data for building your own EA later.

Design documents are in `docs/superpowers/specs/`.

## Install on another computer (desktop or laptop)

The same steps work on any Windows computer.

**You need:**
- Windows 10 or 11
- **Python 3.12 or newer** from python.org (tick **"Add python.exe to PATH"** while installing)
- **Git**

WebView2, which the window uses, already comes with Windows.

In a terminal:

```
git clone https://github.com/mikeminoza/Gold-Signal-EA.git
cd Gold-Signal-EA
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e .
```

Then double-click **`Gold Signals.bat`** in that folder. The **Getting started** guide opens, and practice mode works
straight away, without any keys.

**To also run the automated tests** (they never touch MT5 or Telegram):

```
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

**Worth knowing:**
- **Your data isn't in the repo,** on purpose: history, settings and the Telegram login stay on each computer (`data/`). A
  new computer starts fresh.
- **To bring your history to the new computer:** if it uses the same OneDrive account, unzip the newest file from
  `OneDrive\Gold Signals backups\` into the new `data` folder before opening the app. Then sign in to Telegram again
  (Settings › Set up Telegram), because the login isn't in backups.
- **Two computers at once is fine for reading signals:** each keeps its own copy. But **place MT5 orders from one only**,
  so the same signal can't be ordered twice.
- **If something goes wrong,** the details are in `data\logs\desktop.log`.

## What it does

- **Saves everything.** The group's whole history, then every new message as it arrives, including edits (each version
  kept) and deletions (noted, never erased). Photos are saved too. Everything stays on this PC in `data/`.
- **Relays signals.** Each new signal reaches your bot within seconds, with entry, SL, TP and a lot size for your risk
  per trade. It warns you if even the smallest lot (0.01) is over your limit.
- **Follow-ups.** "Move SL to BE", "TP1 hit", "close now" and similar arrive as updates to the signal they belong to.
- **Gemini reads what the rules can't.** Its rules read the group's usual format. A recent message they can't read goes
  to Google's **Gemini**, which says whether it's a signal, an update or not a trade, and reads its values. Gemini's
  readings go through the same safety checks as the rules' (an SL on the wrong side, a price far from the others), and
  one that doesn't add up sends you a "needs a look" alert instead of a signal. Messages older than 12 hours are never
  sent automatically.
- **No stale or double alerts.** After your PC was off, messages from the last 12 hours arrive marked "Late"; older
  ones are saved silently. Nothing is ever sent twice.

## The desktop app (recommended)

A window that reads the group and shows every signal with **Copy** buttons for the lot, stop loss, take profit and
entry, so you can paste them straight into MT5 without opening Telegram. A Windows notification pops up when a new
signal arrives; clicking it opens that signal.

**Open it:** double-click **`Gold Signals.bat`** in this folder (no console window), or run
`.venv\Scripts\python -m goldsignals app`. The first time, install it with
`python -m venv .venv` and `.venv\Scripts\python -m pip install -e .`.

- **Setup guide.** On first run a **Getting started** checklist opens. It walks you through every step, ticks each
  one off as it's done, and has a button for each:
  1. balance and risk
  2. a practice signal
  3. your Telegram keys from my.telegram.org
  4. connecting the group
  5. MT5 and a demo order (optional)
  6. Start with Windows
  7. backups
  8. a free Gemini key, so it can read unclear messages

  Open it any time with the **Guide** button.
- **First run: practice mode.** Paste any message into the Practice box as if the group had posted it, and see how
  the app reads it. Nothing touches your real history (it uses `data/practice.db`).
- **Settings:**
  - your **risk per trade** and **account balance** (lot sizes are worked out live from these)
  - **bring the window to the front** for new signals (off by default: just a notification)
  - **Live / Practice** mode
- **Set up Telegram** (Settings › Set up Telegram), all inside the app:
  1. api_id and api_hash from my.telegram.org
  2. your phone number, then the code Telegram sends, then your 2-step password if you have one
  3. pick the group

  The app then switches to **Live** and reads the group in the background. It catches up on anything missed while it
  was closed (saved silently if older than 12 hours) and re-checks every 3 minutes.
- **Messages:** every group message and how it was read: by the rules, by Gemini, or by you. Search them, filter them
  (signals, updates, not a trade, needs a look, waiting for Gemini, couldn't read, examples), and open one to:
  - **fix its reading by hand:** Signal / Update / Not a trade and its values. Saving sends no notification; a message
    saved as a signal joins the signal list.
  - **Ask Gemini** to read it. This also works for old messages, which are never sent automatically.
  - **use it as an example for Gemini:** Gemini sees your examples (up to 20, with the readings you gave them) every
    time it reads a message, so it learns the group's style.

  A signal Gemini read says so, with a link to fix its reading.
- **Gemini (free):** get a key at [Google AI Studio](https://aistudio.google.com/apikey) (sign in with a Google
  account, click **Create API key**) and paste it in Settings › Gemini. Saving tests it on a sample signal first; the
  key is kept in `.env` as `GEMINI_API_KEY`. The model is `gemini-3.5-flash-lite` (change it with `gemini_model` in
  `config.toml`).
  - Only messages the rules can't read are sent, with the message they reply to and your examples.
  - On the free tier Google may use what's sent to improve its products, and its free daily limit changes from time to
    time.
  - If Gemini can't answer (no key, no internet, limit used up), those messages wait under Messages and are asked again
    every 3 minutes. You get one notice about it at most every 6 hours.
- **Results:** how the group's signals did, replayed on real one-minute gold prices: the win rate, total pips, what
  they'd have made at your risk per trade, the worst losing run, pips each month (a chart, or a table), how each signal
  ended, and a check of the group's "+X pips running" messages against the price. Choose:
  - the **period:** all, the last 3 months or the last 30 days
  - the **entry:** at the market when posted (like the one-click order), or at their price (a limit at the near end of
    their range, skipped if the price doesn't come there within an hour)
  - **signals with no TP** ("TP: open"):
    - **fixed targets** (recommended): half closes at 1× the risk (entry to SL) and the SL moves to entry; the rest
      closes at 2× the risk. The group's "close" messages still count.
    - **their messages only:** closed when the group says so, or after 24 hours if it never does.

  The first time, it downloads the gold prices since the group's first signal from Dukascopy's free feed, which takes a
  few minutes; they're kept in `data/prices/`, so after that it's quick. Click a signal to see its message. It uses a
  $0.30 spread and follows each signal on its own, so your broker's fills will differ.

  At the top, **Can this group's strategy be copied?** looks at the group's history (at least 50 signals) for signs of
  a program posting rather than a person deciding, and gives a verdict out of 9 points:
  - posted in the first minute after a 5-minute candle closes, for 60% or more of signals (2 points)
  - a simple gold price rule (fade or follow the last 15-minute move, or trade a break of the last hour's high or
    low) matches their direction 76% of the time or more, **and** they take at least half the moments it fires in
    their usual hours (2 points)
  - under 1 message per signal that's neither a signal nor an update (1 point)
  - 70% or more of signals in one layout, numbers aside (1 point)
  - 60% or more with the same SL distance, to $0.50 (1 point), and the same TP1 as a multiple of the risk (1 point)
  - no 6 hours in a row (UTC) with under 2% of signals (1 point)

  6 or more: "looks like a system", so its rules might be found and an EA could trade them on its own. 3 or less:
  "looks like a person's judgement", so copy its signals with the copier. A sign with nothing to check (no saved gold
  prices yet, no TPs) is left out of the total. These are hints from the group's history, not proof. To check another
  group, choose it in setup: each group keeps its own database, so switching back loses nothing.
- **EA:** everything the GoldZoneSignals EA (below) would have done, replayed on the same gold prices, no MT5 needed.
  It shows:
  - a plain verdict: whether it made or lost money, its win rate, and the win rate its exits need to break even
  - the same tiles and month-by-month chart as Results, for the last 3 months, the last 30 days or the whole replay
  - **next to the group:** the group's signals followed with the EA's exits, and how often the EA gave the same trade
    as the group (the same direction within an hour) or the opposite one
  - where it did better and worse: buys and sells, the zone's timeframe, the trigger candle and the kind of zone
  - every signal, with its zone, trigger candle and how it ended. One the group also gave opens the group's message.

  It replays from the group's first signal (or over the last year, before the group is connected), and only runs again
  when there are new prices or new group signals. Whether the EA is in MT5 and running shows at the top.
- **"I didn't take it":** on a signal you skipped, click it. The signal greys out with a **NOT TAKEN** label and leaves
  your active trades (no live price check, no Place button). It sends no notifications for its updates, and the EA data
  export marks it as not taken. **I took it after all** undoes it. A signal you placed from Gold Signals can't be marked
  this way.
- **Runs in the background.** Closing the window hides it to the **tray icon** by the clock, and the reader keeps
  going. Quit from the tray icon's menu. Settings › **Start Gold Signals with Windows** starts it at sign-in.

### With MetaTrader 5 open

Gold Signals **never opens MT5 by itself**, and **never trades without your confirmation**. The GoldGroupCopier EA
(below) trades the group's signals only once it's in use on the EA page and you switch on its Auto trade button in
MT5. When you've opened MT5 and
logged in, it connects by itself:

- **Live price check** on each signal: "✓ inside the entry range", "⚠ $3.40 past the entry range (late)", and how
  far price is from the SL.
- **Place in MT5:** a confirm box shows the exact order and asks you to confirm it:
  - the symbol, lot, SL and TP: TP1 when the group gives one. For "TP: open" it sets a TP at 1× your risk (the
    distance from your fill to the SL). On the group's history that did as well as the recommended targets under
    Results, without anything having to move the SL afterwards. Turn it off in Settings › MetaTrader 5 to place these
    with no TP and follow the group's messages.
  - the group's current SL: if it moved the SL (or to breakeven), the order uses that, and says so
  - your account, with a **DEMO / REAL** label
  - any warnings, such as a late entry, a REAL account, already placed, or over your risk limit

  The lot is sized at the live price, so a late entry can't risk more than your setting. A **max lot** setting
  (0.10 by default) caps every order. If the signal, your MT5 account or the price changes while the box is open
  (or after 60 seconds), it asks you to review again instead of placing anything. LIMIT/STOP signals and
  practice signals on a REAL account are never one-click. Placed orders show on the signal with their ticket number.
- **"Filled at a different price?"** Type your actual fill price to see your real risk.
- **Data for your future EA:** for every live signal it keeps the market price when the signal arrived, and how the
  trade played out: best and worst price, and when the SL or first TP was hit, over up to 48 hours. Settings ›
  **Export EA data** saves it all as a CSV in `data/exports/`. Its `taken` column says `yes` (placed from Gold
  Signals), `no` (you clicked "I didn't take it") or is empty.

### Backups

Once a day (and about a minute after the app starts, if the last backup is over a day old), Gold Signals saves a copy
of the `data` folder to **`OneDrive\Gold Signals backups\`**, one zip per backup, keeping the last 14.
- **Included:** every database (copied safely even while the app is running), plus photos and EA exports.
- **Never included:** your Telegram login (`user.session`) and the logs.
- **Settings › Backups:** the folder (you can change it), the last backup time, **Back up now** and **Open folder**.

**To restore:** quit Gold Signals from the tray icon, unzip a backup into the `data` folder (replacing the files), and
start the app again. Then sign in to Telegram once more (Settings › Set up Telegram), because the login isn't in
backups.

Each Telegram group gets its own database (`data/gold-<group id>.db`). Risk, balance and preferences live in
`data/app.db` and are shared by every group and mode. Don't run the command-line `run` and the app at the same time:
both use the same Telegram session.

The Telegram bot below is optional and not needed for the app.

## Your own signals: the GoldZoneSignals EA

`mql5/GoldZoneSignals.mq5` is an MT5 Expert Advisor built from the group's written reasons for its trades. It pushes
its own signals to your phone's MT5 app. With its **Auto trade** button switched on, it also trades them on the
account desktop MT5 is logged into. The group's signals aren't involved: they stay in the Gold Signals app.

> **It isn't a proven strategy.** Replayed over the group's history, it agreed with the group's calls only at chance
> level and **lost 1,235 pips over 75 signals** (about −$124 at 0.01 lot). The group's written reasons don't explain
> when it trades. What it actually does (fade short bursts around the New York open) can't be copied from prices
> either. See `docs/superpowers/specs/2026-12-01-checkpoint2-findings.md`. Turning on Auto trade, demo or live, is
> your choice; the limits below are its only brake.

**The strategy,** taken from the group's own "Reason Buy/Sell Setup" posts and its 427 signals:
- **Zones:** supply and demand zones on M30, H1 and H4. Rally-Base-Rally and Drop-Base-Rally are demand (buy);
  Drop-Base-Drop and Rally-Base-Drop are supply (sell).
- **Flips:** a zone that price closes through flips once: support becomes resistance (SBR), resistance becomes
  support (RBS).
- **Entry:** price comes back to a zone, and an M15 **engulfing** or **rejection-wick** candle confirms it, in the
  direction of the H1 market structure.
- **When:** 12:00–15:30 UTC, Monday to Friday. That's when 94% of the group's signals come.
- **The signal:** in the group's current format: a $10 entry range from the current price, SL $2 beyond it, and
  "TP: Open". Each signal also says why it was given.
- **Follow-ups,** like the group's: "close half, move SL to entry" at +120 pips, "close all" at +250 pips, "SL hit",
  or "close now" at 17:00 UTC. Here 1 pip = $0.10, the group's way of counting.

**Where signals go:**
- **Your phone:** a push to the MT5 app, for each signal and follow-up. Your MetaQuotes ID goes under Tools ›
  Options › Notifications, and pushes stay within MT5's limits. When the EA is attached you get "GoldZoneSignals is
  running on <account>".
- **MT5:** a pop-up, plus zones and signals drawn on the chart.
- **Telegram, optionally:** fill in the bot token and chat id inputs, and add `https://api.telegram.org` under Tools ›
  Options › Expert Advisors › Allow WebRequest.
- **A log:** every signal and its result go to `GoldZoneSignals.csv` in MT5's `Common\Files` folder.

**Auto trade** is the button on the EA's panel in the chart's top-left corner, OFF by default. The switch at the top
of the app's EA page turns the same thing on and off.
- **When it's on,** each signal is traded at the market with its SL ($12) and a TP at +$25. At +$12 it closes half
  (when the lot can be split) and moves the SL to entry, and it closes what's left at 17:00 UTC. Pushes say what it
  did.
- **Turning it off** stops new trades. Trades already open are still managed to the end, even after MT5 restarts, as
  long as the EA stays on the chart, MT5 stays open and Algo Trading is on.
- **A live account** asks you to confirm, naming the account. A Yes is remembered for that account; a No leaves Auto
  trade off, and it asks again next time.
- **It needs** MT5's **Algo Trading** button on and "Allow Algo Trading" ticked in the EA's settings.
- **It also needs** GoldZoneSignals in use on the EA page in Gold Signals (the default is none in use; see The EA
  page below).
- **Limits** (EA inputs):
  - risk 1% per trade
  - max lot 0.10
  - the minimum lot only if it risks at most 2%
  - spread at most $0.60
  - at most 2 trades open (1 on a netting account)
  - 3 a day (UTC)
  - stop for the day after a 3% closed loss

  A trade that breaks a limit isn't placed, and a push says why.
- **Use one PC and one MT5 only.** The same EA on two charts pushes signals twice but trades once. Two terminals on
  one account, say desktop plus a VPS, would both trade.

**Install and set up:**
- **In the app:** the **EA** page › **Use** on GoldZoneSignals, which adds it to MT5 first when it isn't there (or
  **Add GoldZoneSignals** if it was removed from the list). When this copy of Gold Signals is a git clone,
  it first gets the newest version from GitHub (`git pull --ff-only`), then copies the EA into every MT5 on this PC and
  compiles it, without opening MT5. The setup guide's **Install the EA** button does the same, and its row on the EA
  page says whether MT5's copy is this version. **Remove** (click it twice) deletes the EA's files from MT5's
  Experts folder; a chart it's running on, its log and MT5's global variables are left alone. Updates to the app's own
  code take effect when Gold Signals restarts.
- **On another PC:** set Gold Signals up there from GitHub, then use the same buttons.
- **The guide:** Getting started has a "Phone alerts from the EA" section that ticks itself off from the status file
  the EA writes (`Common\Files\GoldSignals\ea.txt`). The **GoldZoneSignals guide**, opened from its Details on the
  EA page or from the guide, explains the strategy, setup on the phone and the PC, every setting, every push, and troubleshooting.
- **Then:** open an **XAUUSD M15** chart and drag **GoldZoneSignals** onto it.

**Check it against the group before trusting it. No MT5 needed:** the app's **EA** page shows the replay below, or
from a terminal:

```
.venv\Scripts\python -m goldsignals ea-replay
```

This replays the EA's rules on the group's whole history. It's a line-by-line Python copy of the EA, in
`src/goldsignals/zonereplay.py`, so **a rule changed in the `.mq5` must be changed there too.**
- **Prices:** one-minute gold prices from Dukascopy's free data feed. They're downloaded once, about 15 MB, and kept
  in `data/prices/`.
- **The report:** how many of the group's signals the EA also gave, how many of its signals the group also gave, and
  how its own signals did, month by month.
- **Every replayed signal:** in `data/exports/GoldZoneSignals_replay.csv`.

**Or in MT5's Strategy Tester:** close MT5 and run it with `mql5\backtest.ini` (the steps are at the top of that
file), then `.venv\Scripts\python -m goldsignals ea-compare` gives the same report. The Strategy Tester can't tell
the broker's time zone, so the `InpTesterGMT` input (2 by default, plus 1 hour in US summer time) must match your
broker, or the 12:00–15:30 UTC window is shifted.

## Another group, another layout: the app learns it

Every group writes its signals its own way. The app reads a message in four steps: its built-in **rules** for two
common layouts, then **the dynamic layout** (any signal whose prices are labelled), then **the layouts it learned
for this group**, then **Gemini**.
- **The dynamic layout** needs no AI and no setup. It reads a gold signal by its labels, in any order and with any
  words around them: a **buy/sell or long/short**, an **entry** ("Entry", "Entry price", "Enter at", or a price right
  after the direction, also a range), a **stop loss** ("SL", "Stop loss", "Stop") and any number of **take profits**
  ("TP", "TP1", "Take profit", "Target 1"). For example `TRADE: LONG`, `ENTRY: 3,609.921`, `STOP LOSS: 3,596.715`,
  `TAKE PROFIT: 3,631.021`. Adverts under the signal are skipped.
  - It only reads **gold**: a post headed with another market (`#EURUSD`, `#DAX`, `#SILVER`) is that market's signal
    and is ignored, and an entry under $500 isn't a gold price.
  - It never guesses. A post that says both buy and sell, has two different entries or stops, a price written
    oddly (`3.761.743`), an SL or TP on the wrong side, or a result in it ("hit", "pips") is left unread, with the
    reason on the Messages page.
- **Learning a layout.** A layout is a message with its prices and its buy/sell word blanked out. Once Gemini (or
  you, on the Messages page) has read **three messages with the same layout** the same way, the app keeps it as a
  template: which blank is the entry, the SL and each TP. From then on a message with that layout is read at once,
  without Gemini. A template is only kept when it gives back exactly the reading of every message it was learned
  from, and every signal it reads still has to pass the same checks (an SL on the right side, prices near each other).
- **A new group's history.** When you pick a group whose layout no rule knows, its old messages can't be read at
  first. After the history is downloaded, the app asks Gemini about three messages of each of the group's two
  commonest unread layouts (ones that say buy or sell and carry prices), learns from them, and reads the rest of
  the history with what it learned. That's what fills Results and lets you add the group's EA. A layout Gemini
  can't read is asked about once.
- **What it doesn't learn:** the group's updates ("TP hit", "close") use the built-in rules or Gemini; a layout that
  changes its wording from message to message fits no template and keeps going to Gemini; a group that never
  writes "buy" or "sell" (only "long" or "short") isn't learned this way (the dynamic layout reads those). It needs
  your Gemini key to learn.
- Anything nobody could read still waits on the **Messages** page, where you can type the reading in yourself:
  three of those teach the layout too.

## The alert for a new signal

When a group posts a signal, the app:

- **plays its own sound**, a short chime that **rises for a buy and falls for a sell**, so you can tell them apart
  without looking. It plays even when the window is hidden in the tray.
- **shows an alert card** at the top right of the window: buy or sell, the entry, SL and TPs, and the group it's
  from. Click the card to open that signal (in its group); it closes by itself after 15 seconds.
- still sends the **Windows notification**, without Windows' own sound while the app's sound is on.

**Settings › New signals** has the sound's switch and a **Test** button that plays it and shows a sample card. With
the sound off, the card still shows and Windows plays its usual notification sound. Updates ("move SL", "close")
keep their plain Windows notification.

## Several groups at the same time

The app can read up to **six groups at once**, on your one Telegram login. Each group keeps its own signals,
Messages, Results and learned layouts.

- **Add one:** click **+ Add another group** above the signals (or **Groups** once you have two), then
  **+ Add a group**, and pick it from your Telegram groups. The reader pauses for a moment while you pick.
- **Tabs:** with two or more groups, each has a tab above the signals. Click a tab to see that group; a red number on
  a tab is how many new signals it has. Looking at one tab stops nothing: every group keeps being read.
- **Notifications** start with the group's name, and clicking one opens that group at that signal.
- **Stop reading** a group on the Groups page. What the app saved of it stays; adding it again picks up where it was.
- **Auto trade** (the app's own) copies every group ticked **Auto trade** on the Groups page. When two groups post
  **the same trade** (same direction, within 30 minutes, entries within $3), **only the first is placed**. Your max
  loss per signal applies to each signal on its own.
- **A group's EA** (GoldGroupCopier) keeps getting its group's signals whichever tab is on screen, as long as the app
  reads that group.

## Trades: every order, marked with its group

**Trades** (bottom bar) is the history of every order placed from a signal, by the app's Auto trade or by you. Each
row says **which group it came from**, the signal, lot, entry, SL, TP, how it ended (TP hit, SL hit, closed, still
open, limit waiting, not filled) and **the profit MT5 paid**, swap and commission included.

Above the list, **each group's score**: orders, won, lost, win rate, open now and total profit. Run several groups on
a **demo account** with Auto trade on and compare them here. Won and lost count closed orders, and a signal with
three TPs is three orders. A closed trade's result is saved, so it stays after MT5 forgets it; open trades need MT5
open. Trades an EA places in MT5 by itself are on the EA page, not here.

## Ask: questions about the group and gold's price

The **Ask** button at the bottom of the main screen opens a chat box. Type a question in plain words, such as "How
many gold signals does the group send per day?", "What is the group's win rate?", "How did the last 10 signals do?"
or "What is gold doing right now?".
- **Where the answers come from:** the app works the figures out itself and Gemini only words the answer. It gets
  how often the group posts (per day, week, month, weekday and hour), what the signals look like (buys and sells,
  SL distance, TPs), the **replay** of every signal on real 1-minute prices (win rate, pips, by month, the last 40
  signals with their outcome: the same numbers as Results), what the group itself said ("TP hit", "SL hit"), and
  gold's price from MT5 (now, the last 24 hours, the last 14 days).
- **The win rate is the replay's,** entering at the market when each signal was posted, with the group's SL and TPs.
  The first question after starting the app may say it's still being worked out: ask again in a minute.
- **The market:** it describes what MT5's prices show and how they sit against the latest signals. It sees no news
  and no indicators, **can't know where price will go, and won't tell you to buy or sell**. The live price needs
  MetaTrader 5 open.
- **It needs your Gemini key** (Settings), the same one that reads unclear messages. Each question sends those
  figures and your question to Gemini. It changes nothing in the app and never trades.

## The EA page: which EA trades

The **EA** button at the top (or the "Trading: …" chip at the bottom) of the main screen opens the EA page. It lists
every EA, in the order you added them, and **only the one in use trades** (and only while its Auto trade button in MT5
is ON too). Each row says what it is: **Zone strategy, not from a group** for GoldZoneSignals, or **Copies its
signals: …** for a group's EA, with its setup.
- **Use** makes that EA the one in use. It adds the EA to MT5 first when it isn't there (a group's EA uses
  GoldGroupCopier, and updates an older copier in place), then tells you to attach it to an XAUUSD chart and turn on
  its Auto trade. **Use none** stops every EA trading. Nothing opens MT5.
- **Remove** (click it twice) takes the row off the list. GoldZoneSignals is also deleted from MT5; a group's EA forgets
  its setup, and GoldGroupCopier leaves MT5 with the last group's EA.
- **Add:** **+ Add an EA for** the group the app reads in Live mode, once it has at least 40 signals. The app works
  out the EA's setup in the background (with a progress line); under 50 signals the row has no "check:" of the
  group's strategy yet. **Add GoldZoneSignals** puts it back on the list.
- **Auto trade (the switch at the top):** turns the Auto trade of the EA in use on or off from the app. It's the same
  switch as the button on the EA's chart in MT5: either one changes it, and the app shows what MT5 says. It works
  once that EA is running on a chart in MT5 (and is this app's version: **Update in MT5** if not). On a **live**
  account the app asks first, naming the account, as MT5's button does; the EA only switches if MT5 is still
  logged into that account. Off always works. The EA answers within a second or two; if it can't switch (an input
  out of range, another account), the reason shows under the switch. MT5's own **Algo Trading** button still has
  to be on for the EA to trade.
- **Auto trade the signals (no EA):** the second switch. With it on, Gold Signals itself copies each new signal of
  the group into MT5 as it arrives, without asking, and with no EA on a chart.
  - **What it copies:** **one order for each TP** the group gave (three TPs are three orders), each with the group's
    SL. With no TP from the group it's one order (its TP at 1x the risk when that's your setting, else none). On a
    netting account, which keeps a single gold position, it's one order with their first TP.
  - **The entry is the signal's own.** While price is at their entry or better (or within $0.30 past it) the orders
    go in at the market. When price already left their entry, each is a pending limit order at the edge of their
    entry, which MT5 deletes after an hour if it didn't fill (where the broker allows no expiry, the app says so:
    delete it in MT5 yourself). The group's limit-order signals are placed the same way.
  - **The lot** is the one for your risk %, split across the orders, and never under the smallest lot (0.01).
    **It places every signal, also over your risk limit.** When the SL is far away, the smallest lot on every TP can
    risk many times your limit: a signal with three TPs and an SL $100 away risks about $300 at 0.01 lots. Each
    result line says what the SL would cost. Your max lot still caps the total.
  - **Max loss per signal, $** (the box under the switch; empty means no limit). With an amount saved, a signal's
    orders together never lose more than that at the SL: the lot of every order is made smaller first; when it's
    already the smallest lot, only the group's first TPs get an order (TP1, then TP2…); and when even one order at
    the smallest lot would lose more, the signal is skipped, with the reason shown. With $120 saved, the signal
    above is one order with their TP1.
  - It only works **while this app and MT5 are both open** and MT5 is logged into the account you turned it on
    for. On a **live** account the app asks first, naming the account. If MT5 is later logged into another account,
    it pauses until you turn it off and on again.
  - It takes a signal only within 5 minutes of the post and each signal once; not one you marked not taken, one the
    group ended, or one whose price is already past the SL. What it placed, or why not, shows under the switch and
    in a Windows notification.
  - **When TP1 hits, the SL moves to entry.** Once the order with the group's TP1 closes at its TP in MT5, the SL of
    the signal's other orders is set to each one's own entry price, so the rest can no longer lose. It goes by MT5's
    own record of that trade, not by the group's "TP1 hit" message; nothing moves when that trade ended another way
    (its SL, or closed by hand), or for a signal with one TP.
  - **It follows the group afterwards**, on the orders it placed itself (never on one you placed, by the button or in
    MT5): when the group says **close** or **cancel** for a signal, its open trades are closed at the market and its
    waiting limits deleted; when they say **move SL**, the SL of each is set to their price, or for breakeven to
    that trade's own entry price. Each is done once, within a couple of seconds of the message, and shows under
    the switch and in a Windows notification; if MT5 refuses one (a stop on the wrong side of the price), it says
    so and doesn't try again. If the app or MT5 was closed, it's done when both are open again, for orders up to
    14 days old. It doesn't do "close half": the TPs already close the trades in parts.
  - It pauses while **a group's EA is in use**, which would trade the same signals: click **Use none** first.
    Practice signals are only placed on a demo account.
- **Paused:** a group's EA in use is only fed while the app reads that group in Live mode. If the app reads another
  group (or is in Practice mode) its row says "Paused: the app is reading …" and the footer chip says "(paused)":
  the copier places nothing new and deletes its waiting limits (its open trades are still managed to the end).
  **Switch back** makes it the one in use again, switching the app back to its group.
- **Details:** GoldZoneSignals opens its replay with **Open the guide**. A group's EA shows its setup and the four
  ways it chose from, with **Update the setup** and **Results ›**.

**The four ways.** A setup is an entry and exits: a limit at their first price for an hour, or at the market when
posted; half at 1x the risk with the SL moved to entry and the rest at 2x, or all at 1x the risk. The app grades all
four on the same past signals of the group, and the EA uses the way with the **most pips**. These are the best of four
ways on the same past signals, so **expect less from it**. Each way closes 24 hours after the post at the latest,
ignores the group's TPs and messages, uses their SL and a $0.30 spread. A row's second line shows the numbers of the
way in use, and whether the group's strategy looks like a system or a person. **Update the setup** works it out again
from that group's own signals.

**The copier's setup comes from the app,** not from MT5's inputs: it enters at the market only **within 5 minutes of
the post** (a limit way waits an hour), and it trades that EA's way. **Upgrading:** if you had GoldGroupCopier chosen
before, the group the app reads gets its EA in use, with **today's setup** (the limit entry and half-and-rest exits
below), until you press Update the setup. After updating the app, click **Update in MT5** on that EA's row: **until
then the copier places nothing new**, because the copier in MT5 is too old to read what the app now sends (its row
says so). Then check that the copier's panel on the chart shows "Copies: …"; if it doesn't, remove it from the chart
and attach it again. When an EA's copy in MT5 isn't this app's version, **Update in MT5** shows on GoldZoneSignals'
row, or on the row of the group whose EA is in use or paused; when no group's EA is in use, **Use** on a group's row
updates the copier too.

## Trading the group's own signals: the GoldGroupCopier EA

`mql5/GoldGroupCopier.mq5` places the **group's signals themselves** in MT5, as Gold Signals reads them. It decides
nothing on its own. An EA built from prices can't copy the group: the GoldZoneSignals EA above tried and matched its
calls only by chance. So the copier takes the signals straight from the app.

It trades them **the setup of the group's EA in use** (one of the ways on that EA's page). The app picks the best of
four ways whose exits are by the risk, not the group's own; you can pick the group's own TPs yourself (below). Every
group's EA starts with today's way:
- **Entry:** a limit at the first price of the range (the top of a buy range, the bottom of a sell range). If the
  price is already there or better, it fills at the market. If the price is already past the SL, the signal is
  skipped.
- **SL:** the group's.
- **At 1× the risk** (the distance from that first price to the SL): it closes half and moves the SL to entry. A lot
  too small to split (0.01) just moves its SL to entry.
- **TP:** 2× the risk.
- **Time limits:** a limit not filled within **an hour of the post** is deleted, and what's left of a trade is closed
  **24 hours after the post**.
- **The group's messages are ignored:** "TP hit", "close half", "close all" and "move SL".

The other ways change the entry or the exits. **At the market:** it enters at the market price when it reads the
signal, only **within 5 minutes of the post** (later, or past the SL, the signal is skipped), and the risk is from that
price to the SL. **All at 1x:** no half step; the TP is at 1× the risk.

**The group's own TPs** (picked by hand): on a group's EA page (**Details**), the table compares every way on the
group's old signals, and **Use this way** on a row makes that EA trade it. The two rows with the group's own TPs are
never picked by the app itself. A way you picked stays when you click **Update the setup**. With the group's own TPs:
- **At their first TP** it closes half and moves the SL to entry; **the rest closes at their last TP** (TP3 of three).
  The TPs in between aren't used.
- **A lot too small to split** (0.01) closes all at their first TP.
- **One TP only:** everything closes there. **No TP** ("TP: open"): 1× and 2× the risk, as today's way.
- **At the market, already past a TP:** only the TPs still ahead count; past them all, the signal is skipped.
- **Their TP edited before the fill:** the waiting limit is placed again with the new levels.
- The group's messages are still ignored, and the SL, the hour to fill and the 24 hours are the same.
- It needs GoldGroupCopier 1.12: **Update in MT5** if its row offers it. An older copier places nothing and says to
  update.

On the group's May–Nov 2026 signals, months these exits weren't picked from, today's way won 55% for +2,365 pips. The
group's own exits lost 648 pips on the same signals. Past results don't promise future ones.

**How it gets the signals:** while Gold Signals runs in **Live** mode, it writes the group's signals from the last 26
hours to `Common\Files\GoldSignals\group_signals.csv`. It updates the file within 2 seconds of a change and rewrites
it every 30 seconds anyway, and the EA reads it every second. Practice signals are never written.
- **An edit before the fill:** if the group changes a signal's entry or SL, or you fix its reading, the copier
  deletes the waiting limit and places the new one. At the market nothing waits: a signal not placed yet is placed
  with the new numbers only within 5 minutes of the post, and is skipped after that. Once filled, a trade keeps its
  own levels.
- **Cancelled:** a signal the group deletes, or one you mark **I didn't take it**, has its waiting limit deleted.
- **Placed from the app:** the copier never places a signal you placed with **Place in MT5**. Place in MT5 refuses a
  signal the copier has waiting or open, so nothing is traded twice.

**What it did:** each step goes to `Common\Files\GoldSignals\copier_trades.csv`, with pushes to your phone. The
signal's page in the app shows the steps under **Copier EA**: placed, filled, half step, closed, or why it wasn't
placed. The EA page shows, on the row of the group's EA in use, whether the copier is running, Auto trade, its waiting
and open trades, and whether it's getting the signals.

**Auto trade** works like GoldZoneSignals': a button on the chart, OFF by default, and a live account asks once. When
it's off, nothing is placed and waiting limits are deleted; open trades are still managed to the end.
- **Which EA trades:** the **EA** page (see above) picks one. **The default is none in use**, so after this update no
  EA trades until you press Use on one, once both EAs in MT5 run this version: an older EA ignores the switch, and the
  chip says so while its Auto trade is ON. Only the EA in use trades, and only while its Auto trade button is ON too.
  The app writes the choice to `Common\Files\GoldSignals\ea_choice.txt`, and each EA reads it every second. Switching an
  EA off deletes its waiting limits; its open trades are still managed to the end. The chip at the bottom of the main
  screen ("Trading: …") shows the EA in use. With the button ON but another EA in use, the chart's panel says so.
  Without the file (no Gold Signals on that PC) an EA trades as before. The Strategy Tester ignores the switch.
- **It needs** MT5's Algo Trading button on, "Allow Algo Trading" ticked, and Gold Signals running in Live mode on the
  same PC.
- **Limits** (EA inputs): risk 1% per trade, max lot 0.10, the minimum lot only if it risks at most 2%, spread at most
  $0.60 for a market fill, 3 trades open or waiting (1 on a netting account), 5 a day (UTC), and a stop for the day
  after a 5% closed loss. The group's history never needed more than 5 a day or 2 at once. A signal held back by a
  limit is tried again until its hour is over.
- **Its magic number** is 26120201, so it never touches GoldZoneSignals' trades or your own.
- **Use one MT5 for it.** Two copies on one terminal place each signal once, but two terminals on one account, say a
  desktop and a VPS, would both trade.

**Install:** press **Use** on a group's EA on the EA page: it adds the copier to MT5 like GoldZoneSignals (or updates an
older one in place). Then open an XAUUSD chart, drag **GoldGroupCopier** onto it and tick "Allow Algo Trading". **Try it on a demo account first.**

**In MT5's Strategy Tester:** `.venv\Scripts\python -m goldsignals copier-feed --all` writes every saved signal to
`Common\Files\Tester_group_signals.csv`. Then close MT5 and run it with `mql5\backtest-copier.ini` (the steps are at
the top of that file), with `InpTesterGMT` set to your broker's time zone. Each step goes to
`Common\Files\Tester_copier_trades.csv`, so the trades can be compared with Results.

## Try it first: practice mode (Telegram bot)

You can try the bot on your phone before logging in as yourself or connecting the group. Practice mode needs only
steps 1–4 below (API keys, the bot, `.env`, install). Then:

```
.venv\Scripts\python -m goldsignals practice
```

1. Open your bot in Telegram and send `/start`. The first person to do so becomes the practice owner.
2. Type or paste a message as if the group had posted it. For example:
   ```
   Gold buy now @ 4180-4185
   SL: 4175
   TP: Open
   ```
   The bot answers exactly as the real thing would.
3. To test updates, reply to your own signal message with something like `Move SL to BE` or `TP1 hit`. To test edit
   alerts, edit your signal and change the SL.
4. Commands work too: `/status`, `/risk 1`, `/balance 1000`.

Practice keeps its own database (`data/practice.db`), so nothing mixes with your real history. To start practice
over, stop it and delete `data/practice.db`. **Stop practice (Ctrl+C) before starting `run`**, because both use the
same bot.

## Setup (once)

You need Python 3.12 and this folder. All commands run from this folder.

1. **Telegram API keys:** go to <https://my.telegram.org>, log in, open **API development tools**, create an app (any
   name), and note the **api_id** and **api_hash**.
2. **Your bot:** in Telegram, message **@BotFather**, send `/newbot`, follow the steps, and copy the **token**. Then
   open your new bot and press **Start**. The bot can only message you after that.
3. **Settings:**
   - copy `.env.example` to `.env` and fill in the three Telegram values, plus `GEMINI_API_KEY` (free, from
     <https://aistudio.google.com/apikey>) so it can read the messages its rules can't
   - copy `config.example.toml` to `config.toml`
   - `.env` holds secrets: never share it
4. **Install:**
   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install -e .
   ```
5. **Log in as yourself.** Run this in your own terminal, because it asks for the code Telegram sends you:
   ```
   .venv\Scripts\python -m goldsignals login
   ```
6. **Pick the group:**
   ```
   .venv\Scripts\python -m goldsignals groups
   ```
   Find the signal group in the list and put its number in `config.toml`, e.g. `group = "-1001234567890"`.
7. **Save the history:**
   ```
   .venv\Scripts\python -m goldsignals backfill
   ```
   It's safe to stop and run again; it carries on where it left off. At the end it shows how many messages it could
   read.
8. **Start it:**
   ```
   .venv\Scripts\python -m goldsignals run
   ```
   The bot messages you "Gold Signals is running". Leave the window open, or see below to start it automatically.

## Start automatically when Windows starts

Press `Win + R`, type `shell:startup`, and press Enter. Put a shortcut to `start-gold-signals.bat` in the folder that
opens.

## Bot commands

| Command | What it does |
|---|---|
| `/status` | Messages saved, signals, updates, deletions, messages waiting for Gemini, your risk and balance |
| `/risk 1` | Risk per trade, as % of balance (0.1 to 5) |
| `/balance 1000` | Account balance used for lot sizes (until MT5 is connected in Phase 2) |

The bot ignores everyone except you.

## Other commands

- `python -m goldsignals coverage`: how many messages the reader understands, and the ones it doesn't.
- `python -m goldsignals export-labels`: saves the readings you checked (fixed by hand or used as examples) into
  `tests/fixtures/labelled_messages.jsonl`, so the tests check the reader against them.
- `python -m goldsignals copier-feed --all`: writes every saved signal to `Tester_group_signals.csv` in MT5's
  `Common\Files` folder, for a Strategy Tester run of the GoldGroupCopier EA.
- `python -m goldsignals grade-group`: how the group's signals did against real gold prices, following the group's
  own instructions (its SL, TP1/TP2, and its "close half" / "close all" messages). It scores two ways of getting in:
  at the market when posted, and at their price. It also checks their "+X pips running" claims against the price.
  Uses the same downloaded prices as `ea-replay`.

## Where things are

| Path | What |
|---|---|
| `data/gold.db` | Every message, version, reading and setting (SQLite) |
| `data/user.session`, `data/bot.session` | Telegram logins. **Keep private:** anyone with these can use your account |
| `data/photos/` | Photos from the group |
| `data/logs/goldsignals.log` | What happened and any errors |

## Development

```
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```
