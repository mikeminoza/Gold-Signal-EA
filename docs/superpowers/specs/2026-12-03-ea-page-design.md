# The EA page: every EA in one list, with an EA for each group: design

Date: 2026-12-03. The user's sketch ("EA" with rows "1. EA1  use  remove", "2. EA2  use  remove"), then "one at a time"
and "yes go ahead" on the playback in the conversation.

## Why

The user wants one page where every EA is listed and each can be used in MT5 or removed, without a "your own EA"
section and without EAs spread over Settings. And they want to add an EA for whichever group they select: one that
copies that group, set up from its old signals and trading its new ones.

Today: Settings has a "Which EA trades" switch (none / GoldGroupCopier / GoldZoneSignals), a GoldZoneSignals section
("Your own EA") and a GoldGroupCopier section, each with Add / Update / Remove in MT5. GoldZoneSignals is a fixed zone
strategy, not from any group. GoldGroupCopier trades the new signals of the group the app reads, always the same way
(a limit at their first price for an hour, their SL, half closed and the SL moved to entry at 1x the risk, the rest
at 2x, or closed 24 hours after the post). The app reads one Telegram group at a time; each group keeps its own
database (`data/gold-<id>.db`), so switching back loses nothing. The top bar's "EA" screen is GoldZoneSignals'
replay on past prices.

## Goals, non-goals, anti-goals

- **Goals:** one EA page; an EA per group, set up from that group's history; "Use" makes an EA the one that trades,
  switching the group the app reads when needed; "Remove"; everything about EAs moves off Settings.
- **Non-goals:** several groups trading at once (the user chose one at a time); an EA that trades a group's style
  without its signals (the "Can this group's strategy be copied?" check found none so far; a group that checks as a
  system is a later plan); following the group's TP or "close" messages in MT5 (the copier doesn't, by design).
- **Anti-goals:** a group's EA trading another group's signals; a switch that leaves the old group's limits waiting;
  a setup sold as a promise (it's the best of a few ways on the same past, and says so); anything that opens MT5.

## Approaches

- **One copier EA in MT5, the app tells it which group's setup is in use (chosen).** The user attaches
  GoldGroupCopier to a chart once. The app writes the in-use group's setup into the signals file it already writes;
  the copier trades that way. Switching is one click in the app, nothing to attach again.
- **A separate EA file per group in MT5 (not chosen).** Each row would be its own EA in MT5's Navigator, but each
  needs attaching to a chart, again after every switch, and only one may trade anyway.
- **Several groups at once (not chosen by the user).** Needs a Telegram reader per group and one risk limit across EAs.

## The page

The top bar's "EA" button opens it (the user's "EA" page). Rows, in the order added:

```
EA
1  GoldZoneSignals           Zone strategy, not from a group         [Use]     [Remove]
   Running in MT5 · trades: off
2  Gold VIP Signals          Copies its signals: at their price,      [In use]  [Remove]
                             half at 1x, rest at 2x
   From 427 old signals: +1,457 pips · 60% won · check: a person (0 of 9)
3  Other Group               Copies its signals: at the market, ...    [Use]     [Remove]

[+ Add an EA for Gold VIP Signals]   (the group the app reads; shown when it has no EA yet)
```

- **Use:** makes that EA the only one that trades (today's switch, written to `ea_choice.txt`). For a group's EA it
  also switches the app to read that group, as choosing it in setup does. If the EA isn't in MT5 yet, Use adds it to
  MT5 first (copy and compile, as Add does today; MT5 is never opened) and the row says to attach it to an XAUUSD
  chart. "Use none" stops all trading.
- **Remove:** takes the row off the page. GoldZoneSignals' Remove also removes it from MT5. A group's Remove forgets
  its setup; the copier leaves MT5 only when no group EA is left. Removing the EA in use first sets "none".
- **Add an EA for <group>:** for the group the app reads, once it has at least 50 signals (fewer: "needs 50
  signals, has N"). It works out the group's setup (below) in the background, with progress, then adds the row.
  GoldZoneSignals, once removed, comes back with "Add GoldZoneSignals".
- **Each row** says how its EA is doing in MT5 (the status lines Settings shows today: installed, running, Auto trade,
  its trades), and opens its details: GoldZoneSignals its replay (today's EA screen); a group's EA its setup and the
  four ways it was compared, and Results for the group the app reads.
- The page keeps today's notes: only the EA in use trades, and only while its Auto trade button is ON too;
  switching off deletes its waiting limits, open trades are managed to the end.

## A group's setup, from its old signals

The group's signals are replayed on the saved gold prices (as Results does) four ways the copier can trade:

| Entry | Exits |
|---|---|
| a limit at their first price for an hour (today's) | half at 1x the risk with the SL moved to entry, the rest at 2x (today's) |
| at the market when posted | all at 1x the risk |

(2 x 2 = 4 ways; each closes 24 hours after the post at the latest, ignores the group's TPs and messages, uses their
SL, and a $0.30 spread.) The EA uses the way with the most pips. The row shows its pips, win rate and number of
trades; the details show all four, and say it's the best of four on the same past, so expect less. "Update the
setup" works it out again with the newer signals.

## In MT5: the copier learns the setup from the app

- The signals file gains the group and the setup in its first line (format 2): its id, and entry (limit or market)
  and exits (half 1x / rest 2x, or all 1x). The copier trades each new signal that way; its inputs stay as the
  limits (risk, lot, trades a day, daily stop) and as the setup when the file doesn't say one (format 1).
- **Switching groups:** the copier remembers which group each of its waiting limits and open trades came from. When
  the file names another group, it deletes the waiting limits of the old group (like switching an EA off) and keeps
  managing the open trades to the end with the setup they were opened with.
- The copier never places a signal from a file whose group doesn't match the setup's group.

## Decided after the builder check (my calls, for the user to check)

- **The app reads another group than the EA in use (chosen in setup, not with Use):** the EA stays in use but
  **paused**: its waiting limits are deleted, its open trades managed to the end, nothing new placed (the file names
  another group). Its row says "Paused: the app is reading <group>" with "Switch back". Looking at a group never starts
  its EA trading; only Use does.
- **Upgrading while today's copier is chosen (`ea_choice = copier`):** the group the app reads gets its EA
  automatically, in use, with **today's setup** (a limit at their first price, half at 1x, the rest at 2x), so trading
  doesn't change. Its row offers "Update the setup" to compare the four ways; nothing changes until it's clicked.
- **Market entry, late:** the copier enters at the market only within **5 minutes of the post** (the app's "late"
  threshold); a signal read later than that is skipped and logged, since it would be a different trade from the
  one replayed. The limit entries keep their hour.

## What's left to the builder

Where the list and setups are kept (one small file under `data/`, or each group's own database); the group's name
(from the reader's status when the EA is added); the page's exact wording and look, following Results; how the four
ways are graded (the grader's market and limit entries with its fixed targets, extended to "all at 1x"); the copier's
file format 2 details; tests (each way graded on a made-up history, the best picked, switching groups deletes the old
group's limits in a Strategy Tester-free check of the MQL logic where possible, the page's Bridge calls). The Strategy
Tester run for the copier needs MT5: ask the user before any MT5 run; it's never opened by the app.
