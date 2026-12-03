# Do news or other markets explain which bursts the group trades? Findings

Date: 2026-12-03. Against [the pass bar](2026-12-03-news-markets-pass-bar.md), written before any results. Learning
months only (2025-09-23 to 2026-04-30); the test months (May–Nov 2026) were not used and are still unseen for entries.

## The answer: no

**Nothing tells the bursts they trade from the ones they skip, and no rule passed, even on the learning months.**
So the group's choice of moment looks like judgement, not a rule an EA could follow. This matches the "Can this
group's strategy be copied?" check on the Results screen: Gold VIP Signals scores 0 of 9, "looks like a person's
judgement". The way to follow this group stays the copier, which trades its signals as they're posted.

## What was looked at

Every sharp gold move in their hours (07:30–10:30 New York, weekdays): **1,289 bursts on 155 days**, about 8 a
morning. They traded **123 of them (10%)**. These bursts hold 55% of the group's 229 signals in those months; the rest
come at other times or after smaller moves.

At each burst: what the US dollar, US Treasury bonds and the S&P 500 did over the same 15 minutes (did they "explain"
gold's move?), and how hard the dollar jumped after the 08:30 and 10:00 US data releases. The biggest jumps fell on
the real release days (the delayed September inflation report on 24 Oct 2025, the January and March jobs reports,
the January, February and March inflation reports), so the measure works.

## Part 1: does any of it tell their bursts apart?

The "separation" is the chance that a burst they traded scores higher than one they skipped: 0.5 means it tells
nothing; 0.65 or more (or 0.35 or less) would have been worth noting.

| What was measured | Bursts they traded (median) | Skipped (median) | Separation |
|---|---|---|---|
| The dollar explains gold's move | +0.88 | +0.54 | 0.56 |
| Bonds go with gold's move | +0.04 | +0.05 | 0.54 |
| Stocks move the same way as gold | +0.32 | +0.30 | 0.49 |
| The dollar's jump after 08:30 / 10:00 | 1.49 | 1.74 | 0.46 |
| Minutes since that release | 42 | 39 | 0.49 |
| For reference: gold's own move ($) | 6.24 | 6.50 | 0.46 |

All between 0.46 and 0.56: **none of these tells them apart**. The bursts they trade look like the ones they skip.

## Part 2: the 34 rules

Five rules, each in the settings fixed beforehand: fade a gold burst the dollar doesn't explain (R1) or does (R2);
the same with bonds (R3); when stocks moved a lot the same or the opposite way (R4); after a big dollar jump at a
release, the first burst with or against the news (R5). Each was graded like the 1 December rules (in at the market,
$0.30 spread, SL $12, half closed at +$12 with the SL moved to entry, the rest at +$25, or at 17:00 UTC) and matched
to the group's own signals.

**None passed.** All 34 failed the first two bars:

- **Picking their moments:** at most 30% of a rule's signals had a group signal the same way within an hour (50%
  needed), and they caught at most 37% of the group's signals.
- **Picking their direction:** on days when both gave a signal, the rule's first signal agreed with the group's first
  43–63% of the time; simply saying "sell" every day agrees 63–70% of the time (the group sells on two days out of
  three). The bar was 10 points better than "sell".

So nothing went to the test months. The full table is `analysis/2026-12-03-news-markets/rules.py`'s output.

## One thing worth knowing (not a result to trade on)

Some rules made money on the learning months even though they don't copy the group. The clearest: **fading a gold
burst the dollar doesn't explain** (R1, a $5 burst): +13.6 pips a signal over 304 signals, positive in both halves,
and its neighbouring settings positive too (+9.6, +7.9 and +5.9 pips). Fading the bursts the dollar *does* explain (R2) did
worse, and lost in the first half. That's a plausible idea in itself (a gold move the dollar doesn't back up tends to
come back), and stronger than the 1 December gold-only fades, which ranged from −19 to +7 pips.

But it was spotted after looking at 34 settings, on the same months, so it may be luck. It would be a **different
EA** (its own strategy, not the group's), and before anything is built on it, it needs its own test fixed in advance
and run once on the test months, which are still unused for entries. That's a separate decision for the user.

## The check on the Results screen, on this group

On the group's whole history (427 signals, read-only): **person, 0 of 9**. Posts in the first minute after a
5-minute candle: 20% (chance: 20%). The closest simple price rule (fade the last 15 minutes) matches their direction
70% of the time (76% needed). 10.2 other messages per signal. One layout for 55% of signals. The most common SL
distance ($10) for 21%. TP1 at 2x the risk for 26%. Quiet from 16:00 to 09:00 UTC.

## To reproduce

`analysis/2026-12-03-news-markets/`: `markets.py` downloads the dollar index, bonds and S&P 500 from Dukascopy (no
MT5); `bursts.py` builds the burst table (it refuses to run while a learning-month day is missing, and asserts nothing
from May 2026 on is read); `describe.py` is part 1; `rules.py` is part 2; `test_bursts.py` checks the measures
(`.venv/Scripts/python -m pytest analysis/2026-12-03-news-markets/test_bursts.py -q`).
