"""The window's own words: the GoldZoneSignals guide must state the strategy, its limits and its test result exactly,
and the page may only call what the Python bridge (and the dev preview) offers."""

import re
from pathlib import Path

from goldsignals.desktop.app import Bridge

UI = Path(__file__).resolve().parents[1] / "src" / "goldsignals" / "desktop" / "ui"


def read(name: str) -> str:
    return (UI / name).read_text(encoding="utf-8")


def test_ea_guide_states_the_strategy_and_its_result():
    js = read("app.js")
    pinned = [
        # the plan's list
        "12:00–15:30 UTC", "−1,235 pips", "75 signals", "not a proven strategy", "Rally-Base-Rally", "17:00 UTC",
        "$0.60", "3%", "0.10",
        # what the strategy is
        "M30, H1 and H4", "Drop-Base-Rally", "Drop-Base-Drop", "Rally-Base-Drop", "SBR", "RBS",
        "15-minute engulfing or rejection-wick candle", "H1 market structure",
        "$10", "$12", "3 a day, 2 running, 30 minutes apart", "+$12", "+$25",
        "$1,000 at 1% risk is 0.01 lot, about $12 at risk",
        # how it tested
        "45% won", "−1,235 pips (about −$124 at 0.01 lot)",
        # the Auto trade step says it plainly
        "In testing this strategy lost money (−1,235 pips over 75 signals). The limits below are its only brake.",
        # every Auto trade default (the plan's Global Constraints)
        '["Spread", "at most $0.60"]', '["Trades open", "at most 2 (1 on a netting account)"]',
        '["Trades a day (UTC)", "at most 3"]', '["Daily stop", "3% closed loss"]', '["Risk per trade", "1%"]',
        '["Max lot", "0.10"]', '["Minimum lot", "used only if it risks at most 2%"]',
        # the guide's section, its parts and its entry points
        "Phone alerts from the EA", "GoldZoneSignals guide", "What the strategy is", "Set it up, step by step",
        "The settings", "What each push means", "Troubleshooting", "Install the EA in MT5", "Open the guide",
        "It arrived", "Full guide",
        # the review's wording
        "body covers the body of the candle before it", "A Yes is remembered",
        "No leaves Auto trade off, and it asks again next time",
        "as long as the EA stays on the chart, MT5 stays open and Algo Trading is on",
        "Auto trade is on but Algo Trading is off in MT5: it can't trade or manage trades.",
        "MT5 isn't logged into an account (the EA writes no status then)",
    ]
    missing = [text for text in pinned if text not in js]
    assert missing == []


def test_ea_guide_lists_the_real_ea_inputs():
    js = read("app.js")
    ea = (Path(__file__).resolve().parents[1] / "mql5" / "GoldZoneSignals.mq5").read_text(encoding="utf-8")
    inputs = ["InpPush", "InpPopup", "InpStartUTC", "InpStartMin", "InpEndUTC", "InpEndMin", "InpEntryWidth",
              "InpSLBeyond", "InpHalfAt", "InpCloseAt", "InpCloseUTC", "InpMaxPerDay", "InpMaxOpen", "InpGapMinutes",
              "InpTgToken", "InpTgChat", "InpCsv", "InpMagic", "InpRiskPct", "InpMaxLot", "InpMinLotCeilPct",
              "InpMaxSpread", "InpMaxTrades", "InpMaxTradesDay", "InpDailyStopPct", "InpSlippage"]
    for name in inputs:
        assert re.search(rf"\binput\s+\w+\s+{name}\b", ea), f"{name} isn't an input of the EA"
        assert name in js, f"the guide's settings table doesn't list {name}"


def test_page_calls_only_what_the_bridge_and_the_preview_offer():  # updated
    js, fake = read("app.js"), read("fake-api.js")
    called = set(re.findall(r"\bapi\.(\w+)\(", js))
    assert {"install_zone_ea", "use_ea", "remove_ea", "add_ea", "update_ea_setup", "set_ea_push_arrived",
            "update_in_mt5"} <= called
    bridge = {name for name in vars(Bridge) if not name.startswith("_") and callable(getattr(Bridge, name))}
    assert called - bridge == set()
    assert [name for name in sorted(called) if f"{name}:" not in fake] == []
    for action in ("ea-guide", "ea-install", "ea-arrived", "open-eas", "ea-use", "ea-remove", "ea-add",
                   "ea-update-setup", "ea-details", "ea-switch-back", "ea-update-mt5"):
        assert f'"{action}"' in js, action
    assert '"ea-guide"' in fake and "ea_attached:" in fake and "zone_ea," in fake and "eas:" in fake


def test_settings_no_longer_has_the_eas():
    js = read("app.js")
    start = js.index("function renderSettings(")
    body = js[start:js.index("\n}\n", start)]
    for gone in ("Which EA trades", "GoldZoneSignals EA", "GoldGroupCopier EA", "copier-install", "ea-choice"):
        assert gone not in body, gone


def test_the_ea_page_says_what_the_design_says():
    js = read("app.js")
    for text in ("Only the EA in use trades, and only while its Auto trade is ON too: the switch above, or the button on its "
                 "chart in MT5 (they are the same switch).",
                 "Switching an EA off deletes its waiting limits; its open trades are still managed to the end.",
                 "the best of the first four ways on the same past signals, so expect less", "Switch back", "Use none",
                 "Add GoldZoneSignals", "Add an EA for ", "Update the setup", "Copies its signals: ",
                 "Zone strategy, not from a group"):
        assert text in js, text


def test_an_ea_in_mt5_thats_not_this_apps_version_has_update_in_mt5_on_its_row():  # final review C2
    js = read("app.js")
    start = js.index("function easRowHtml(")
    row = js[start:js.index("\n}\n", start)]
    assert 'data-action="ea-update-mt5"' in row and ">Update in MT5</button>" in row
    assert '"old"' in row  # only while MT5's copy is old
    for text in ("Yes, but not this app's version: click Update in MT5",
                 'check that its panel on the chart shows "Copies: …" (or "Paused: …"); if it shows neither, '
                 "remove it from the chart and attach it again."):
        assert text in js, text
    assert "version: click Update\"" not in js  # the button Settings used to have
    assert js.count("not this app's version: click Update in MT5") == 2  # GoldZoneSignals and the copier
    for name in ("easUse", "easUpdateInMt5"):  # an update in place says how to check MT5 reloaded the copier
        start = js.index(f"async function {name}(")
        assert "EAS_COPIER_RELOADED" in js[start:js.index("\n}\n", start)], name


def test_a_groups_row_says_how_many_price_days_are_missing():  # final review M7
    js = read("app.js")
    start = js.index("function easSecondLine(")
    line = js[start:js.index("\n}\n", start)]
    assert "esc(r.warning)" in line  # the setup run's warning, escaped, on the row's second line too


def test_push_examples_use_the_eas_own_words():
    js = read("app.js")
    root = Path(__file__).resolve().parents[1] / "mql5"
    ea = (root / "GoldZoneSignals.mq5").read_text(encoding="utf-8")
    trade = (root / "GoldZoneSignals" / "Trade.mqh").read_text(encoding="utf-8")
    # the signal push carries its TP, as the guide's example shows
    assert '"TP open"' in ea and '"TP1 "' in ea and "SL %s, %s. %s %s + %s %s" in ea
    assert "EA: Gold buy now @ 4180.50-4170.50, SL 4168.50, TP open. H1 RBR + M15 bullish engulfing" in js
    # each skip reason the guide quotes is the EA's own text
    for why in ["no price from the broker", "the price is already past the SL", "check the Auto trade inputs: ",
                "the order failed: ", "Algo Trading is off in MT5 (the toolbar button)",
                "the max lot must be above 0", "the smallest lot, %s, is over the max lot %s"]:
        assert why in trade, why
        assert why.replace("%s", "{}").format("0.10", "0.05") in js, why


def test_group_check_says_hints_not_proof_when_hidden_and_shows_a_failed_recheck():
    js = read("app.js")
    start = js.index("function groupCheckBox()")
    box = js[start:js.index("\n}\n", start)]
    ready = box[box.index("else {"):]  # the verdict, after the loading, error and not-enough states
    always = ready[:ready.index("gc.open ?")]  # shown even with "Hide why"
    assert "not proof" in always
    assert "g.error" in always  # a re-check that failed after an earlier verdict says so
    assert "all " in always and "g.signals" in always  # it covers every signal, not the period chosen below it


def test_the_ea_page_has_the_auto_trade_switch_and_confirms_a_live_account():
    js, fake = read("app.js"), read("fake-api.js")
    start = js.index("function easAutoHtml(")
    box = js[start:js.index("\n}\n", start)]
    assert 'data-action="auto-trade"' in box and 'class="toggle' in box and "disabled" in box
    for text in ("Turn on Auto trade for the LIVE account ", "will place real trades with real money.",
                 "Yes, turn it on", "Cancel", "it places no trades", "Turning it "):
        assert text in box, text
    for action in ("auto-trade", "auto-trade-yes", "auto-trade-no"):
        assert f'case "{action}"' in js, action
    assert "api.set_auto_trade(on, account || null)" in js and "eas.confirm.account" in js
    assert "set_auto_trade:" in fake and "auto_trade: autoTrade()" in fake


def test_a_groups_ea_page_lets_you_pick_the_way_including_the_groups_own_tps():
    js, fake = read("app.js"), read("fake-api.js")
    start = js.index("function renderEaGroup(")
    page = js[start:js.index("\n}\n", start)]
    assert 'data-action="ea-way"' in page and ">Use this way</button>" in page
    for text in ("The ways with the group's own TPs are only used when you pick one.",
                 "a signal without a TP gets 1x and 2x the risk", "a lot too small to split closes all at their TP1",
                 "You picked this way: Update the setup compares them again and keeps it."):
        assert text in page, text
    assert "the group's own TPs: half at their TP1 with the SL moved to entry, the rest at their last TP" in js
    assert 'case "ea-way"' in js and "api.set_ea_way(group, entry, exits)" in js and "set_ea_way:" in fake


def test_the_ea_page_has_the_apps_own_auto_trade_switch_and_confirms_a_live_account():
    js, fake, readme = read("app.js"), read("fake-api.js"), (UI.parents[3] / "README.md").read_text(encoding="utf-8")
    start = js.index("function easPlaceHtml(")
    box = js[start:js.index("\n}\n", start)]
    assert 'data-action="auto-place"' in box and 'class="toggle' in box
    for text in ("Auto trade the signals (no EA)", "places a signal only when you click Place in MT5",
                 "Only while this app and MT5 are open.", "one order for each of the group's TPs, with their SL, at their entry",
                 "at the smallest lot even when that risks more than your limit",
                 "It follows the group's \"move SL\" and \"close\" on the orders it placed, and moves the SL to entry when TP1 hits.",
                 "place trades by itself on the LIVE account ", "real trades with real money, without asking.",
                 "Yes, turn it on", "Cancel"):
        assert text in box, text
    for action in ("auto-place", "auto-place-yes", "auto-place-no"):
        assert f'case "{action}"' in js, action
    assert "api.set_auto_place(on, account || null)" in js and "eas.placeConfirm.full" in js
    assert "set_auto_place:" in fake and "auto_place: autoPlace()" in fake
    assert "Max loss per signal, $" in box and 'case "save-auto-max-loss"' in js and "set_auto_max_loss:" in fake
    for text in ("**Auto trade the signals (no EA):**", "while this app and MT5 are both open", "**one order for each TP**",
                 "**It places every signal, also over your risk limit.**", "**It follows the group afterwards**", "**When TP1 hits, the SL moves to entry.**", "**Max loss per signal, $**", "a pending limit order", "click **Use none** first"):
        assert text in readme, text


def test_the_risk_warning_only_shows_on_a_signal_you_could_still_take():
    js = read("app.js")
    assert 'const fresh = d.status === "open" && !d.not_taken && !(late && d.market);' in js
    assert "${lot && !lot.fits && fresh ? `<div class=\"warn\">⚠ Even" in js


def test_groups_and_trades_are_one_click_away_and_say_what_they_do():
    js, fake, readme = read("app.js"), read("fake-api.js"), (UI.parents[3] / "README.md").read_text(encoding="utf-8")
    for text in ("+ Add another group", "The app reads all of these at the same time.", "Stop reading", "+ Add a group",
                 "When two groups post the same trade within 30 minutes, only the first is placed.",
                 "marked with the group it came from", "Use it on a demo account to see which group does better.",
                 "<th>Group</th><th>Orders</th><th>Won</th><th>Lost</th><th>Win rate</th><th>Open now</th><th>Profit</th>"):
        assert text in js, text
    for action in ("open-groups", "view-group", "add-group-open", "add-group-cancel", "add-group", "stop-group",
                   "open-trades", "trades-only"):
        assert f'case "{action}"' in js, action
    for call in ("view_group", "add_group", "stop_group", "set_group_auto", "trades"):
        assert f"api.{call}(" in js and f"{call}:" in fake, call
    for page in ("index.html", "dev.html"):
        assert '<div id="group-tabs" class="group-tabs hidden"></div>' in read(page), page
        assert '<button id="open-trades" class="chip">Trades</button>' in read(page), page
    for text in ("## Several groups at the same time", "**six groups at once**", "**only the first is placed**",
                 "## Trades: every order, marked with its group", "**which group it came from**", "**each group's score**"):
        assert text in readme, text


def test_a_new_signals_alert_has_a_card_a_sound_switch_and_a_test_button():
    js, fake, readme = read("app.js"), read("fake-api.js"), (UI.parents[3] / "README.md").read_text(encoding="utf-8")
    for text in ("NEW SIGNAL", "TEST ALERT", "This is how a new signal looks and sounds.", "Play a sound and show an alert card",
                 'data-action="test-alert">Test</button>', "(S.alerts || []).forEach(showAlert);"):
        assert text in js, text
    for action in ("alert-open", "alert-close", "test-alert", "toggle-alert-sound"):
        assert f'case "{action}"' in js, action
    for call in ("test_alert", "set_alert_sound"):
        assert f"api.{call}(" in js and f"{call}:" in fake, call
    for page in ("index.html", "dev.html"):
        assert '<div id="alerts" class="alerts"></div>' in read(page), page
    for text in ("## The alert for a new signal", "**rises for a buy and falls for a sell**", "**shows an alert card**",
                 "**Settings › New signals** has the sound's switch and a **Test** button"):
        assert text in readme, text


def test_the_ask_page_says_what_it_answers_from_and_what_it_wont_do():
    js, fake, readme = read("app.js"), read("fake-api.js"), (UI.parents[3] / "README.md").read_text(encoding="utf-8")
    start = js.index("function renderAsk(")
    box = js[start:js.index("\n}\n", start)]
    for text in ("The answers come from this app's own figures, worded by Gemini.", "it won't tell you to buy or sell",
                 "The live price needs MetaTrader 5 open.", "Each question sends the group's figures to Gemini.", 'id="ask-q"'):
        assert text in box, text
    for action in ("open-ask", "ask-send", "ask-idea", "ask-clear"):
        assert f'case "{action}"' in js, action
    assert "api.ask(q, history)" in js and "ask:" in fake
    for page in ("index.html", "dev.html"):
        assert '<button id="open-ask" class="chip">Ask</button>' in read(page), page
    for text in ("## Ask: questions about the group and gold's price", "**can't know where price will go, and won't tell you to buy or sell**",
                 "**The win rate is the replay's,**", "It changes nothing in the app and never trades."):
        assert text in readme, text


def test_the_readme_says_how_another_groups_layout_is_learned():
    readme = (UI.parents[3] / "README.md").read_text(encoding="utf-8")
    for text in ("## Another group, another layout: the app learns it", "**three messages with the same layout**",
                 "**The dynamic layout** needs no AI and no setup.", "**buy/sell or long/short**", "It never guesses.",
                 "A layout Gemini\n  can't read is asked about once.", "your Gemini key to learn."):
        assert text in readme, text
