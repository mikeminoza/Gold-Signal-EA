# Which EA trades: a switch in the Gold Signals app (short design)

**Intent.** The user wants to choose, from the app, which of the two EAs may trade: GoldGroupCopier (the group's
signals) or GoldZoneSignals (its own signals), or neither. Today the app can only add or remove an EA's files; turning
one on or off means finding its chart in MT5 and clicking its Auto trade button.

**Goals.** One switch in the app with three choices: neither, GoldGroupCopier, GoldZoneSignals. Only the chosen EA
places trades. The choice holds while the app is closed.

**Non-goals.** Running both EAs at once (the user chose one at a time). Opening or closing MT5 charts. Changing an
EA's own limits or exits.

**Anti-goals.** An EA trading that the app shows as off. Switching off closing trades that are already open. The
switch replacing the chart's Auto trade button (both must say yes: MT5's own consent stays in MT5).

**Approaches considered.**
- *A file the app writes, read by each EA (picked).* The EAs already read and write files in MT5's shared
  `Common\Files\GoldSignals` folder; it works with MT5 closed or running, on any account.
- *Remove the EA that isn't chosen.* Rejected: deleting an EA's files doesn't stop a copy already running on a chart.
- *Set the EAs' Auto trade flags from the app.* Rejected: they're MT5 global variables, which nothing outside MT5 can
  set.

**Decided with the user.** One at a time: neither, GoldGroupCopier or GoldZoneSignals. An EA switched off in the app
places nothing new and deletes its waiting limits; its open trades are still managed to the end, like Auto trade OFF.
Its chart's Auto trade button must be ON too. The switch is in Settings, above the two EA sections, and the main screen
shows which EA is on.

**Builder's calls (mine).**
- The file is `Common\Files\GoldSignals\ea_choice.txt`, ASCII `key=value` lines: `version=1`, `use=` `none`, `copier`
  or `zone`, `time_utc=`. Written to a temporary file and moved over, like the copier's feed. The app writes it when the
  choice changes and when it starts, and again whenever the file is missing (MT5 installed later, say).
- The choice is stored in the app's settings database (`ea_choice`). **Default: neither**, so after this update no
  EA trades until one is chosen.
- In each EA (live only; the Strategy Tester ignores the switch): read the file every second. No file: allowed, as
  today, so an EA on a PC without the app is unchanged. A file it can't read: keep the last value. An unknown value:
  not allowed. Auto trade counts as ON only when the chart button is ON and the app allows this EA. When the app's
  choice turns this EA off, it deletes its waiting orders, with the reason "switched off in Gold Signals".
- Each EA's chart panel shows a warning row when its button is ON but the app has chosen otherwise. Each status file
  (`ea.txt`, `copier.txt`) adds `app_choice=`: what the EA last read. The app's EA sections then say whether the EA is
  the one chosen and whether it has seen the choice. An EA too old to know the switch shows as "not this app's
  version", as it does today.
- The main screen gets a chip next to Results, EA, Messages and Settings: "EA: GoldGroupCopier" (or "EA: none"),
  opening Settings.
- Place in MT5 (one-click orders) isn't affected.

**Left to the builder.** Exact wording, the panel row's text, the chip's style.
