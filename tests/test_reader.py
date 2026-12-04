import json
from pathlib import Path

import pytest

from goldsignals.models import Direction, FollowUp, FollowUpKind, Ignored, Signal, Unreadable
from goldsignals.reader import parse_message


def test_buy_signal_from_the_group():
    text = "Gold buy now @ 2645-2650\n\nSL: 2640\nTP: Open\n\n** entry slowly\n** manage your risk"
    assert parse_message(text) == Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True)


def test_sell_signal_range_written_high_to_low():
    assert parse_message("Gold sell now @ 2660-2655\n\nSL: 2668\nTP: Open") == Signal(
        Direction.SELL, 2655.0, 2660.0, 2668.0, (), True, True
    )


@pytest.mark.parametrize(
    "text",
    [
        "GOLD BUY NOW @ 2645 - 2650\nSL: 2640\nTP: Open",
        "🟢 XAUUSD Buy now @2645/2650\nsl 2640\ntp open",
        "**Gold buy now @ 2,645-2,650**\nSL:2640\nTP: Open",
    ],
)
def test_format_variants(text):
    r = parse_message(text)
    assert isinstance(r, Signal)
    assert (r.direction, r.entry_low, r.entry_high, r.sl) == (Direction.BUY, 2645.0, 2650.0, 2640.0)


def test_single_entry_and_numeric_tp():
    r = parse_message("Gold buy now @ 2645\nSL: 2640\nTP: 2655")
    assert r == Signal(Direction.BUY, 2645.0, 2645.0, 2640.0, (2655.0,), False, True)


def test_multiple_tps_with_open_last():
    r = parse_message("Gold sell now @ 2660-2655\nSL: 2668\nTP1: 2650\nTP2: 2645\nTP3: Open")
    assert r == Signal(Direction.SELL, 2655.0, 2660.0, 2668.0, (2650.0, 2645.0), True, True)


def test_pending_order_not_market():
    r = parse_message("Gold buy limit @ 2640-2638\nSL: 2632\nTP: Open")
    assert isinstance(r, Signal) and r.market is False


def test_buy_with_sl_above_entry_is_unreadable():
    r = parse_message("Gold buy now @ 2645-2650\nSL: 2655\nTP: Open")
    assert isinstance(r, Unreadable) and "SL" in r.reason


def test_sell_with_sl_below_entry_is_unreadable():
    r = parse_message("Gold sell now @ 2655-2660\nSL: 2650\nTP: Open")
    assert isinstance(r, Unreadable) and "SL" in r.reason


def test_placeholder_example_is_unreadable():
    assert isinstance(parse_message("Gold buy now @ 1234-5678\n\nSL: 1234\nTP: Open"), Unreadable)


def test_sl_too_far_is_unreadable():
    assert isinstance(parse_message("Gold buy now @ 2645-2650\nSL: 2400\nTP: Open"), Unreadable)


def test_signal_without_sl_is_unreadable():
    assert isinstance(parse_message("Gold buy now @ 2645-2650\nTP: Open"), Unreadable)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("TP1 hit ✅ +50 pips", FollowUp((FollowUpKind.TP_HIT,), tp_index=1, pips=50.0)),
        ("TP hit", FollowUp((FollowUpKind.TP_HIT,))),
        ("SL hit", FollowUp((FollowUpKind.SL_HIT,))),
        ("Close now", FollowUp((FollowUpKind.CLOSE,))),
        (
            "Close half and move SL to BE",
            FollowUp((FollowUpKind.PARTIAL_CLOSE, FollowUpKind.MOVE_SL), to_breakeven=True),
        ),
        ("Move SL to 2648", FollowUp((FollowUpKind.MOVE_SL,), new_sl=2648.0)),
        ("Cancel this signal", FollowUp((FollowUpKind.CANCEL,))),
    ],
)
def test_followups(text, expected):
    assert parse_message(text) == expected


@pytest.mark.parametrize("text", ["Good morning traders! ☀️", "✅✅✅", "Join our VIP channel", ""])
def test_chatter_is_ignored(text):
    assert parse_message(text) == Ignored()


def test_trading_words_without_rule_go_to_review():
    assert isinstance(parse_message("buy gold above 2650 maybe"), Unreadable)
    assert not isinstance(parse_message("Markets close early on Friday"), FollowUp)


LABELLED = [
    json.loads(line)
    for line in Path(__file__).with_name("fixtures").joinpath("labelled_messages.jsonl").read_text("utf-8").splitlines()
    if line.strip()
]
KIND = {"signal": Signal, "followup": FollowUp, "ignore": Ignored}


@pytest.mark.parametrize("item", LABELLED, ids=lambda i: i["text"][:30])
def test_labelled_messages(item):  # filled by `export-labels`: the user's own labels
    assert isinstance(parse_message(item["text"]), KIND[item["label"]])


# --- final review fixes --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text",
    [
        "Gold buy now @ 2645–2650\nSL: 2640\nTP: Open",  # en dash
        "Gold buy now @ 2645—2650\nSL: 2640\nTP: Open",  # em dash
        "Gold buy now @ 2645~2650\nSL: 2640\nTP: Open",
        "Gold buy now @ 2645 to 2650\nSL: 2640\nTP: Open",
    ],
)
def test_entry_range_separators(text):  # C2
    r = parse_message(text)
    assert isinstance(r, Signal) and (r.entry_low, r.entry_high) == (2645.0, 2650.0)


def test_two_prices_without_separator_is_unreadable():  # C2: never read as a single price
    assert isinstance(parse_message("Gold buy now @ 2645 2650\nSL: 2640\nTP: Open"), Unreadable)


@pytest.mark.parametrize(
    "text",
    [
        "❌ CANCEL ❌\nGold buy limit @ 2640-2638\nSL: 2632\nTP: Open",
        "Cancel this signal: Gold buy now @ 2645-2650 SL: 2640",
        "Gold buy now @ 2645-2650 SL 2640 closed +80 pips ✅",
        "Don't close now, hold",
        "Don’t close now, hold",  # curly apostrophe
        "Signal not cancelled, still valid",
        "Do not move SL to BE yet",
    ],
)
def test_mixed_or_negated_messages_go_to_review(text):  # I3
    assert isinstance(parse_message(text), Unreadable)


@pytest.mark.parametrize(
    "text",
    [
        "𝐆𝐎𝐋𝐃 𝐁𝐔𝐘 𝐍𝐎𝐖 @ 𝟐𝟔𝟒𝟓-𝟐𝟔𝟓𝟎\n𝐒𝐋: 𝟐𝟔𝟒𝟎\n𝐓𝐏: 𝐎𝐩𝐞𝐧",  # unicode bold
        "ＧＯＬＤ ＢＵＹ ＮＯＷ ＠ ２６４５-２６５０\nＳＬ: ２６４０\nＴＰ: Ｏｐｅｎ",  # full width
    ],
)
def test_fancy_fonts_parse(text):  # I4
    r = parse_message(text)
    assert isinstance(r, Signal) and (r.entry_low, r.entry_high, r.sl) == (2645.0, 2650.0, 2640.0)


@pytest.mark.parametrize(
    "text",
    ["Move stop loss to breakeven", "Take profit 1 hit", "Gold long now 2645-2650 stop loss 2640"],
)
def test_trading_messages_never_silently_ignored(text):  # I4
    assert not isinstance(parse_message(text), Ignored)


def test_gold_commentary_without_prices_is_chatter():
    assert parse_message("Gold looking bullish today, wait for my signal") == Ignored()


@pytest.mark.parametrize(
    "tp_text,tps,tp_open",
    [
        ("TP 2655", (2655.0,), False),
        ("TP2655", (2655.0,), False),
        ("TP1 - 2655", (2655.0,), False),
        ("TP1 @ 2655", (2655.0,), False),
        ("TP1 2655\nTP2 2660", (2655.0, 2660.0), False),
        ("TP: 2655, 2660, 2665", (2655.0, 2660.0, 2665.0), False),
        ("TP1: 2655\nTP2: Open", (2655.0,), True),
    ],
)
def test_tp_formats(tp_text, tps, tp_open):  # I5
    r = parse_message(f"Gold buy now @ 2645-2650\nSL: 2640\n{tp_text}")
    assert isinstance(r, Signal) and (r.tps, r.tp_open) == (tps, tp_open)


def test_tp_on_wrong_side_is_unreadable():  # I5
    r = parse_message("Gold buy now @ 2645-2650\nSL: 2640\nTP: 2600")
    assert isinstance(r, Unreadable) and "TP" in r.reason


# --- the "Direction / Entry Price" format (Forexuro) ---------------------------------------------------

FOREXURO_SELL = "🔔XAU/USD🔔\n\nDirection: SELL\nEntry Price:  3650.93\n\nTP1      3645.64\nTP2      3630.69\nTP3      3618.79\n\nSL       3752.22"


def test_direction_and_entry_price_signal():
    assert parse_message(FOREXURO_SELL) == Signal(
        Direction.SELL, 3650.93, 3650.93, 3752.22, (3645.64, 3630.69, 3618.79), False, True
    )
    buy = "🔔XAU/USD🔔\n\nDirection: BUY\nEntry Price:  3763.11\n\nTP1      3767.93\nTP2      3782.97\nTP3      3795.49\n\nSL       3662.40"
    assert parse_message(buy) == Signal(Direction.BUY, 3763.11, 3763.11, 3662.4, (3767.93, 3782.97, 3795.49), False, True)
    assert isinstance(parse_message(FOREXURO_SELL.replace("XAU/USD", "GOLD")), Signal)


def test_direction_and_entry_price_signal_still_passes_the_checks():
    r = parse_message(FOREXURO_SELL.replace("3752.22", "3600"))
    assert isinstance(r, Unreadable) and "SL" in r.reason
    r = parse_message(FOREXURO_SELL.replace("SL       3752.22", ""))
    assert isinstance(r, Unreadable) and "no SL" in r.reason


@pytest.mark.parametrize("text,index,pips", [
    ("✅XAU/USD HIT TP1: +50 pips", 1, 50.0),
    ("XAU/USD HIT TP2: +200 pips 🔥", 2, 200.0),
    ("✅XAU/USD HIT TP3: +325 pips 🎊🎊🎊", 3, 325.0),
])
def test_pair_hit_tp_update(text, index, pips):
    assert parse_message(text) == FollowUp((FollowUpKind.TP_HIT,), pips=pips, tp_index=index)


@pytest.mark.parametrize("text", [
    "🔔EUR/USD🔔\n\nDirection: SELL\nEntry Price:  1.0812\n\nTP1      1.0807\nTP2      1.0792\nTP3      1.0780\n\nSL       1.0912",
    "✅GBP/JPY HIT TP3: +80 pips",
    "EUR/USD HIT TP1: +20 pips",
])
def test_another_pairs_signals_and_results_are_not_gold_trades(text):
    assert parse_message(text) == Ignored()


def test_promotion_that_mentions_hitting_a_tp_is_not_an_update():
    r = parse_message("✅yesterday our vip members hit TP3 on 5/5 signals 🎉\n\ndon’t miss it 🔥")
    assert not isinstance(r, (Signal, FollowUp))
