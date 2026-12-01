# Checkpoint 2 — pass bar, set before any results

Date: 2026-12-01
Status: **chosen by the user on 2026-12-01 ("Copies + profits"), before the analysis started**

This fixes, in advance, how the "signals of its own" are judged (design §7.6, Checkpoint 2). It is written before
anything is learned from the group's history, so the bar can't be moved to fit the results.

## The split

- **Learning months:** 2025-09-23 to 2026-04-30 (UTC). Everything about the rules is worked out from these months
  only: the group's signals and the gold prices.
- **Test months:** 2026-05-01 to 2026-11-28. Unseen until the rules are final. **The test is run once.** If the rules
  are changed after seeing it, the test months no longer count, and the changed rules have to prove themselves on
  new data (the live trial, §7.7).
- Known before this was written: the zone EA's monthly results and the group's monthly results under fixed exits,
  for all months (the `ea-replay` report of 2026-12-01). No feature or rule from this work has been looked at on the
  test months.

## Both must pass, on the test months

1. **It copies the group's direction.** On the days when both the rules and the group gave a signal, the rules' first
   signal of the day points the same way as the group's first signal that day **at least 10 percentage points more
   often** than simply always saying "sell" (the group's usual side) would. At least 30 such days.
2. **Its own signals make money.** At least **30 signals**, averaging at least **+3 pips each** (1 pip = $0.10),
   with the same handling as the `ea-replay` comparison:
   - in at the market when the signal is given, with a $0.30 spread
   - SL $12 from entry (the group's current format: a $10 range plus $2)
   - close half at +$12 and move the SL to entry, close all at +$25, or close at 17:00 UTC

## What happens next (design §7.6)

- **Both pass:** the rules become the EA's signals, marked "on trial", scored live before anything else.
- **Only one passes, or neither:** no new signals from it. The report says what was learned about how the group
  picks its trades.

## Second attempt (2026-12-01), set before the test months were used

The first attempt failed on the learning months, so the test months are still unseen (see
[the findings](2026-12-01-checkpoint2-findings.md)). The user then asked to "copy the pattern, or improve it".

**What changes:**
- **The direction test is dropped.** The first attempt showed the group's choice of moment can't be copied from
  prices, so this attempt is judged on whether its own signals make money.
- **Signals are graded the way the group enters,** as `grade-group` grades the group "at their price." The group's
  own signals lose money entered at the market (−5.6 pips each) and make a little at their price (+3.1). So:
  - a limit order at the signal's price, filled only if price reaches it within an hour
  - the signal's own SL
  - the signal's own exits: close half and move the SL to entry, close all, or close at 17:00 UTC

**Robustness check before the test:** the chosen setting must make money in **both halves of the learning months**
(Sep–Dec 2025 and Jan–Apr 2026), with similar settings doing likewise. A lucky one-off isn't taken to the test.

**Pass, on the test months (run once):** at least **30 filled trades**, averaging at least **+3 pips each** after the
$0.30 spread.

## Third attempt (2026-12-01): improve how the group's own signals are traded, set before testing

The user asked whether the group's signals can be improved. This attempt keeps the group's signals and changes only
how they're traded. It is graded like `grade-group` "at their price".

**16 combinations are tried:**
- **Entry:** a limit at the first price in their range (as now), the middle, the far end, or half at each end
- **Exits:** the group's own (TP1/TP2 and their messages), or fixed: close half at 1× the risk and move the SL to
  entry, the rest at 2× the risk, or close after 24 hours
- **Which signals:** all of them, or only the ones that fade the last 15 minutes' move (their core pattern)

**Before the test,** the chosen combination must beat the group's own way (first price, their exits, all signals) in
**both halves of the learning months**, with neighbouring combinations doing likewise.

**Known already:** the group's own way lost 649 pips over May–Nov 2026, seen in `grade-group`'s monthly table. No
other combination has been looked at on those months.

**Pass, on May–Nov 2026 (run once), both needed:**
- at least **30 filled trades**, averaging at least **+3 pips each**
- **more pips in total than the group's own way** over the same months
