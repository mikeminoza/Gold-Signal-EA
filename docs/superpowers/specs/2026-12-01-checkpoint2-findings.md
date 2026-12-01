# Checkpoint 2 — findings

Date: 2026-12-01
Pass bar: [2026-12-01-checkpoint2-pass-bar.md](2026-12-01-checkpoint2-pass-bar.md), set before the analysis.

## Outcome: no signals of its own (§7.6); a better way to trade the group's signals passed (third attempt, below)

Nothing reached the bar **even on the learning months** (2025-09-23 to 2026-04-30) it was built from. There was
nothing to take to the test months, so **May–Nov 2026 are still unseen** and can still give a fair test of any later
idea. Relaying the group's signals carries on as before.

**The zone EA** (`mql5/GoldZoneSignals.mq5`), built from the group's written reasons, shouldn't be used for live
signals. Over all months:
- **Agreement:** it matched the group's calls about as often as chance (19 same direction, 14 opposite).
- **Profit:** it lost 1,235 pips over 75 signals.

## What the group actually does (learning months: 229 signals on 113 days)

1. **It runs on New York's clock.** The group posts 07:30–10:30 New York time, mostly 08:00–10:00. That's when US
   data comes out (08:30) and the stock market opens (09:30).
2. **It fades short bursts.** 83% of signals go against gold's last 15-minute move: a sell after a median +$5.9 rise,
   a buy after a median −$5.6 drop. Over longer stretches the pattern fades: 69% against the last hour, 59% against
   the last 8 hours.
3. **It posts right after unusually sharp moves:**
   - the last 5 minutes moved $4.75 (median) at its posts, against $2.76 at other minutes of the same mornings
   - the last 15 minutes moved $6.76, against $4.75
4. **But it can't be copied from prices.** Bursts that size happen many times every morning, and nothing in the
   prices tells which one it will pick. The day's direction can't be read early either: at 07:30 or 08:30 New York
   time, no clue beat simply saying "sell" (66% of days). The best, fading the overnight move, reached 62–64%.
5. **Its written reasons don't explain its calls.** The supply/demand zones and engulfing candles in its "Reason
   Setup" posts, built into the zone EA, agree with its calls only at chance level.
6. **Its edge is thin.** With fixed exits (close half at +$12, close all at +$25, or close at 17:00 UTC), its
   signals made +6 pips each on average (+2,625 pips over 427 signals, all months). Months ranged from −1,313 to
   +1,096 pips.

The likely reading: the group picks its moment by judgement, or from something not in the prices (the news itself,
its own open positions). Fading bursts is its style, but on its own it isn't an edge.

## What was tried (all on the learning months)

| Rule | Settings | Best direction agreement (needs ≥ 76%) | Profit per signal |
|---|---|---|---|
| Fade any burst from 07:30 New York time | 20 | 54% | −7 to +7 pips |
| Fade sharp 5- or 15-minute bursts in the peak hours, 1–2 a day | 28 | 62% | −19 to +7 pips |
| Fade the move after US data (08:30) or the stock open (09:30), at a fixed time | 4 | 54% | −9 to +16 pips |

None passed. The profits jump around between neighbouring settings (for example, 09:40 gives −9 pips and 09:45
gives +16), which is noise rather than an edge.

## Second attempt: copy their pattern, entering their way (also failed on the learning months)

The rule: fade a sharp 5- or 15-minute burst around the New York open, entered like the group does. That means a
limit order beyond the market in the fade direction, filled within an hour. It was graded under the bar's second
attempt (both halves of the learning months, similar settings agreeing).

- **120 settings** were tried:
  - the burst: $4–8 over 5 or 15 minutes
  - two windows, 1 or 2 a day
  - a limit $0, $2 or $4 beyond the market
  - small ($6 SL) or large ($12 SL) trades
- **The typical setting lost 5.5 pips a trade.** Half of them lost between 3 and 10 pips a trade; 13 of the 120 made
  money.
- **Two passed both halves.** One was a $6 burst over 5 minutes with a $2 limit and a $12 SL (+8.4 pips). The other
  was an $8 burst over 15 minutes at the market with a $6 SL (+7.1 pips). But the settings right next to each lost
  money: −12.5, −5.5, −8.1 and −3.1 pips around the first, and −1.4, −6.2, −3.7 and −4.1 around the second. The best
  2 of 120 noisy results are about what luck alone would give, so neither went to the test.
- **Entering their way didn't help.** A limit $2 or $4 beyond the spike did worse on average than entering at the
  market (−6.4 and −7.2 pips against −2.2 for large trades). The group's own signals do better at their price, but
  that doesn't carry over to a mechanical copy of the pattern.

## Third attempt: trade the group's own signals better (passed)

The group's signals were kept, and only how they're traded was changed: 16 combinations of entry, exits and
filtering, graded at their price (see the pass bar doc).

**On the learning months:**
- **Entering deeper in their range made things worse.** The middle lost 1,275 pips and the far end 476 with their
  exits, because the SL sits too close. That's despite their "entry slowly" and their pips being counted from the
  best end.
- **Fixed exits helped consistently,** in 7 of 8 like-for-like comparisons: close half at 1× the risk and move the
  SL to entry, then the rest at 2× the risk. Here the risk is from their first price to their SL.
- **Taking only the signals that fade the last 15 minutes made no consistent difference.**
- **Chosen:** their first price, fixed exits, all signals. It beat their own way in both halves (+1,470 / +1,191
  against +1,299 / +530).

**Run once on the unseen May–Nov 2026: it passed.**

| | Trades | Won | Per trade | Total | Months up | Deepest drop |
|---|---|---|---|---|---|---|
| Fixed exits, learning months | 207 | 58% | +12.9 pips | +2,661 | 8 of 8 | 775 pips |
| **Fixed exits, test months** | **170** | **55%** | **+13.9 pips** | **+2,365** | 5 of 7 | 919 pips |
| Their own exits, test months | 170 | 39% | −3.8 pips | −648 | 3 of 7 | 2,674 pips |

**Limits:**
- **It needs the group to keep posting.** It changes how their signals are traded, not where they come from.
- **The test months alone are suggestive, not proof.** There's about a 1-in-18 chance of a result this good by luck.
  Together with the learning months it's stronger, but those helped choose it.
- **The prices are Dukascopy's,** with a fixed $0.30 spread. Limit orders are assumed to fill exactly at their
  price when touched. A real broker will differ a little.
- **The next step is the live trial (design §7.7):** demo first, scored against this.

**The way to trade the signals:**
1. Place a limit at the first price of their range: the top of a buy range, the bottom of a sell range. Cancel it
   if it hasn't filled within an hour.
2. Use their SL.
3. Take half off at 1× the risk and move the SL to entry.
4. Close the rest at 2× the risk, or after 24 hours.
5. Ignore their TP and "close" messages.

**To reproduce:** the scripts are in `analysis/2026-12-01-checkpoint2/` (the second attempt is `fade_limit.py`) and
read only the learning months, except `improve_group.py --test`, the single test-month run. The zone EA comparison
is `python -m goldsignals ea-replay`.
