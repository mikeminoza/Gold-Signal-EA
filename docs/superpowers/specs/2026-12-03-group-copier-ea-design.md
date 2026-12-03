# GoldGroupCopier: an EA that trades the group's own signals

Date: 2026-12-03

## Why

The user asked for an EA that copies the group's strategy 100%: its entries, SLs, TPs and timing. An EA built from
prices can't do that. The zone EA, built from the group's written reasons, matched the group's calls only at chance
level, and about 170 rule settings that tried to copy when it posts all failed (checkpoint 2 findings). The only exact
copy is to trade the group's actual signals as they arrive. The user chose that, with the exits that passed the
checkpoint-2 test (third attempt): on the unseen May–Nov 2026 months they won 55% for +2,365 pips, where the group's own
exits lost 648.

## What it does

For every new group signal, the EA in MT5:
1. places a **limit at the first price of their range** (the top of a buy range, the bottom of a sell range), with
   **their SL** and a **TP at 2× the risk**. The risk is the distance from that first price to their SL.
2. cancels it if it isn't filled **within an hour of the post**.
3. at **1× the risk**, closes half and moves the SL to entry. A lot that can't be halved (0.01) moves its SL to entry
   and runs to 2×: on the group's history that did slightly better than closing it all at 1× (+65R against +53R over
   377 trades), though it wins less often.
4. closes what's left **24 hours after the post**.
5. ignores the group's "TP hit", "close" and "move SL" messages, as the test did.

This is `grader.grade_one(style="limit", exits="fixed_r")`, so the EA's trades can be compared with the replay.

If the price is already at or past the first price when the signal arrives, it fills at the market (at or better
than the limit). If it's already past the SL, the signal is skipped.

## Goals, non-goals, anti-goals

- **Goal:** each group signal traded the tested way within seconds of the app reading it, with no click.
- **Goal:** the user stays in control: Auto trade is OFF until they switch it on, a live account asks to confirm,
  and the limits below cap every trade.
- **Non-goal:** a strategy of its own. It trades nothing the group didn't post.
- **Anti-goal:** trading a signal twice, from two charts, or from the EA and the app's one-click order.
- **Anti-goal:** trading a stale signal: one read after its hour is over, or from practice mode.

## How it's built

**The app writes, the EA reads.** Every 2 seconds the app writes `Common\Files\GoldSignals\group_signals.csv` from the
live database. The file holds every signal posted in the last 26 hours, with a fingerprint of its direction, range and
SL, and its state:
- `ok`
- `deleted` (the group deleted it, or it was re-read as not a signal)
- `skip` (you clicked "I didn't take it")

The file is rewritten only when it changes, or every 30 seconds as a heartbeat, so the EA can tell when the app isn't
running. Each write goes to a temporary file first, then moves into place.

**The EA writes back.** Its status goes to `copier.txt`, in the same format as the zone EA's `ea.txt`, plus when it
last saw the app's file. What it did with each signal is appended to `copier_trades.csv`, one line each time:
- `not_placed`, with the reason it's still waiting (Auto trade off, spread, stop level)
- `placed`, `filled`, `half`, `closed`
- `expired`, `skipped`, `cancelled`

The app shows the latest line on the signal. It blocks **Place in MT5** while the EA has the trade placed or open.

**A change before the fill.** If a signal's fingerprint changes before its limit fills (the group edited it, or you
fixed its reading), the EA deletes the limit and places the new one. Once filled, the trade keeps its own SL and
targets.

**Defaults (EA inputs):**
- risk 1% of the balance
- max lot 0.10
- the minimum lot only if it risks at most 2%
- spread at most $0.60, for market fills
- 3 trades open or waiting at once (1 on a netting account)
- 5 trades a day
- a daily stop at a 5% closed loss

The group posted at most 5 signals a day and never had more than 2 waiting or open at once, so on its history these
limits skip nothing.

**Code.** `mql5/GoldGroupCopier.mq5` and its own `mql5/GoldGroupCopier/` folder:
- Trade.mqh, Panel.mqh and Status.mqh are adapted from the zone EA's. They keep its lock and restart handling, and
  its global variables are `GGC_` instead of `GZS_`.
- Push.mqh is a byte-for-byte copy.

The zone EA isn't changed. The app installs, updates and removes the copier like the zone EA (`zoneea.py`, with the
EA's name as a parameter).

**In the Strategy Tester** the EA reads `Tester_group_signals.csv`. `python -m goldsignals copier-feed --all` writes
every saved signal there, so the EA can be backtested against the replay.

## Left to the builder

The exact wording of pushes and panel rows, and the layout of the copier's part of Settings.
