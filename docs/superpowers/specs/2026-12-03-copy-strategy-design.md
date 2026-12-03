# Copying a group's strategy, not only its signals: design

Date: 2026-12-03. Approved by the user ("yes go ahead") after the short design in the conversation.

## Why

The user wants an EA that trades the group's **strategy** by itself, not one that waits for the group's posts (the
GoldGroupCopier does that). On 2026-12-01 the group's style was found but not how it picks its moments, from gold's
prices alone. The user believes "there has to be a pattern, in their trades or in other groups'", and asked for both:

1. **Research:** do news or other markets explain which bursts Gold VIP Signals trades?
2. **App:** a check for the group Gold Signals reads: does its strategy look copyable (a system) or like a person's
   judgement?

Constraint from the user: **don't open MT5**; find another way for anything that needs it.

## Goals, non-goals, anti-goals

- **Goal:** a clear yes or no for this group, against a bar fixed before the results; and a check that tells, for any
  group, whether trying to recover its rules is worth it.
- **Non-goal:** building an EA from a rule now. A pass leads to a new plan.
- **Anti-goals:** a rule found by trying settings until one looks good (the bar and the settings are fixed first);
  a check that sounds certain (it gives hints, and says so); anything that runs MT5.

## Approaches

- **News surprise from a calendar (actual vs forecast)** was the first idea, through MT5's built-in calendar. Ruled out:
  the user doesn't want MT5 opened, and free calendars only cover the current week or block scripts.
- **News surprise from the markets' own reaction (chosen):** the dollar's jump in the five minutes after 08:30 and
  10:00 New York time. Markets price a surprise within seconds, and Dukascopy has the dollar index, Treasury bonds and
  the S&P 500 at one minute, like gold.
- **Group check: preview any group without switching (not chosen by the user)** would need a second Telegram reader.
  **Chosen: the group the app reads**, on the Results screen; to check another group, choose it in setup (each group
  keeps its own database, so switching back loses nothing).

## 1. Research

The bar, the moments, the measures and the 34 rule settings are fixed in
[the pass bar](2026-12-03-news-markets-pass-bar.md). Scripts in `analysis/2026-12-03-news-markets/`; prices saved in
`data/prices/<instrument>/` (git-ignored). Results go in a findings page next to the pass bar, in plain words.

## 2. "Can this group's strategy be copied?" (Results screen)

Worked out in the background from the group's saved history, like Results. Needs at least **50 signals**; before
that it says how many it has.

**Evidence, each shown as one plain line, system-like or person-like:**

| Sign | System-like when | Weight |
|---|---|---|
| Posts land in the first minute after a 5-minute candle closes | at least 60% of signals (chance: 20%) | 2 |
| A simple gold price rule explains both direction and timing | a rule matches the direction at least 76% of the time **and** they take at least half the moments it fires in their hours | 2 |
| Few human touches: messages that are neither signals nor updates (chatter, comments, promotions) | under 1 per signal | 1 |
| One message template | at least 70% of signals share one shape (digits ignored) | 1 |
| A fixed SL distance | at least 60% share the most common distance (to $0.50) | 1 |
| Fixed TP multiples | at least 60% share the most common TP1 ÷ risk (to 0.25) | 1 |
| No quiet hours | no 6 hours in a row (UTC) holding under 2% of signals | 1 |

The simple price rules: follow or fade gold's last 15-minute move, and buy above / sell below the last hour's high or
low. "Their hours" are the UTC hours holding at least 2% of their signals (the quiet-hours threshold: at 5%, a group
posting evenly round the clock, about 4% an hour, would have no hours at all).

**Verdict, out of 9:** 6 or more "Looks like a system: worth trying to recover its rules"; 3 or less "Looks like a
person's judgement: copy its signals with the copier"; otherwise "Mixed". The section says these are hints from the
group's history, not proof.

**Builder's calls (mine):** edits aren't used: Telegram marks all 427 of this group's signals edited, and the
history download keeps only the final text, so an edit says nothing about who posted it. The thresholds and weights
above; the 50-signal minimum; that signals without saved gold
prices skip the price sign and say how many were checked; prices are the ones Results already downloads.

**Tests:** a made-up bot-like history and a made-up person-like history get the right verdicts; each sign is tested
alone; fewer than 50 signals says so; the Bridge returns the section; tests never reach the network.
