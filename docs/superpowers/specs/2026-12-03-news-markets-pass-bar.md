# Can news or other markets explain which bursts the group trades? Pass bar, set before any results

Date: 2026-12-03, written while the other markets' prices were still downloading: nothing below has been looked at.

The user wants an EA that copies the group's strategy, not only its signals. On 2026-12-01 the group's style was
found (it fades sharp gold bursts around the New York open) but not how it picks the one or two bursts it trades out
of the many each morning ([findings](2026-12-01-checkpoint2-findings.md)). That work only looked at gold's own
prices. This asks whether the US dollar, US Treasury bonds, the S&P 500, or the news releases at 08:30 and 10:00 New
York time explain the picks. MT5 isn't used: the prices are Dukascopy's one-minute bars, like gold's.

## The split (unchanged from 2026-12-01)

- **Learning months:** 2025-09-23 to 2026-04-30 (UTC). Everything is worked out on these months only.
- **Test months:** 2026-05-01 to 2026-11-28, run **once**, and only for a rule that passes on the learning months.
- **Known before this was written:** the test months were used once on 2026-12-01 to test new exits for the group's
  own signals (the copier's way). No entry or timing rule has been run on them, and the other markets' prices have
  never been looked at, for any months.

## The moments

- **Their hours:** weekdays, 07:30 to 10:30 New York time.
- **A burst minute:** gold moved at least $5 over the last 15 minutes (the last closed one-minute bar against the one
  15 minutes earlier, as on 2026-12-01).
- **A burst:** a run of burst minutes the same way, a new one starting after a 10-minute gap or when the direction
  flips. Its time is its first minute.
- **Theirs:** a group signal posted from the burst's first minute to 15 minutes after its last, in the fade direction
  (a sell after gold rose, a buy after it fell). The share of the group's signals that are "theirs" in some burst is
  reported, so it's clear how much of the group this covers.

## What's measured at each burst (bars closed before its first minute only)

A move "in typical units" is the move divided by that market's average 15-minute move over the 24 hours before.

- **The dollar** (the US dollar index): its 15-minute move, and whether it explains gold's: `dollar confirms` is the
  dollar's move in typical units, signed so that positive means the dollar went the way that usually moves gold the way
  gold went (dollar down while gold rose).
- **Bonds** (US Treasury bonds): the same, signed so that positive means bonds went the way that usually goes with
  gold's move (bonds up, so yields down, while gold rose).
- **Stocks** (the S&P 500): its 15-minute move in typical units, signed positive when stocks went the same way as gold.
- **The news:** the dollar's jump over the five minutes after 08:30 and after 10:00 New York time, in typical
  five-minute units (a jump of 3 is three times its usual five-minute move); and the minutes since the latest of the
  two.

## Part 1: description (no pass or fail)

On the learning months, for each measure: its median in the bursts they traded and in the ones they skipped, and how
well it tells the two apart: the chance that a burst they traded scores higher than one they skipped (0.5 means it
tells nothing; 0.65 or more, or 0.35 or less, is reported as worth noting).

## Part 2: rules, graded like 2026-12-01

34 settings, fixed now:

| Rule | Settings |
|---|---|
| R1. Fade a gold burst the dollar doesn't explain: `dollar confirms` ≤ c | burst size M $5, $6, $8 × c −0.5, 0, 0.5 (9) |
| R2. Fade a gold burst the dollar does explain: `dollar confirms` ≥ c | M $5, $6, $8 × c 0.5, 1.0, 1.5 (9) |
| R3. The same with bonds: not explained (≤ 0) or explained (≥ 1.0) | 2 × M $5, $8 (4) |
| R4. Fade a gold burst when stocks moved at least 1 typical unit the same way, or the opposite way | 2 × M $5, $8 (4) |
| R5. After a dollar news jump of at least k (08:30 or 10:00), fade the first gold burst within 90 minutes that goes against the news (gold up after the dollar jumped up, and the reverse), or with it | 2 × k 1.5, 3 × M $5, $8 (8) |

Each rule acts on the first minute of a burst where its condition holds, at most once per burst, at most 2 signals a
day, 30 minutes apart, in their hours. Signals are graded as on 2026-12-01: in at the market with a $0.30 spread, SL
$12, half closed at +$12 and the SL moved to entry, all closed at +$25, or at 17:00 UTC.

## Pass, on the learning months (all three needed)

1. **It picks their moments.** At least half of the rule's signals are matched by a group signal the same way within
   60 minutes (one to one, closest first), and the matched ones are at least a quarter of all the group's signals in
   those months.
2. **It picks their direction.** On the days when both give a signal, the rule's first signal of the day points the
   same way as the group's first at least 10 percentage points more often than always saying "sell" would, over at
   least 30 such days.
3. **It makes money.** At least 30 signals averaging at least +3 pips (1 pip = $0.10), positive in both halves
   (2025-09-23 to 2025-12-31 and 2026-01-01 to 2026-04-30), with the neighbouring settings of the same rule (one step
   in M, c or k) positive too.

## Then

- **If several pass,** the one with the most pips per signal on the learning months goes to the test months, once.
  It passes the test with 1 and 2 as above and at least 30 signals averaging at least +3 pips. A pass means an EA
  built from that rule is worth designing; that's a new plan.
- **If none passes,** nothing goes to the test months, which stay unused for entries. The findings say what part 1
  shows about how the group picks its trades.
