"""The dynamic layout: a group's own way of writing a signal, read by its labels (reader._parse_dynamic)."""

import pytest

from goldsignals.models import Direction, FollowUp, Ignored, Signal, Unreadable
from goldsignals.reader import parse_message

PRINCESS = """#GOLD: Strong Bullish Sentiment! Long!❤️

💟SIGNAL DETAILS:
➖➖➖➖➖➖➖
TRADE: LONG
ENTRY:  3,609.921
STOP LOSS: 3,596.715
TAKE PROFIT:  3,631.021
➖➖➖➖➖➖➖
😍RISK MANAGEMENT:
1/2% of the account for each trade!

🌹Sending you lots of love with each trade!
➖➖➖➖➖➖➖➖➖➖
❤️TEXT ME NOW BOYS ❤️
@goldprincesscontact

🩷BUY VIP IN MY BOT🩷
@goldprincess_bot"""


def test_trade_entry_stop_loss_take_profit_lines():
    assert parse_message(PRINCESS) == Signal(Direction.BUY, 3609.921, 3609.921, 3596.715, (3631.021,))
    short = PRINCESS.replace("Bullish Sentiment! Long!", "Will Go Down! Short!").replace("TRADE: LONG", "TRADE: SHORT")
    short = short.replace("3,596.715", "3,622.100").replace("3,631.021", "3,588.000")
    # "BUY VIP IN MY BOT" under a short is an advert, not a second direction
    assert parse_message(short) == Signal(Direction.SELL, 3609.921, 3609.921, 3622.1, (3588.0,))


@pytest.mark.parametrize("text, expected", [
    ("XAUUSD\nSELL ZONE 4200 - 4205\nStop 4215\nTarget 1: 4190\nTarget 2: 4180",
     Signal(Direction.SELL, 4200.0, 4205.0, 4215.0, (4190.0, 4180.0))),
    ("Gold long\nEntry price 4150.5\nSL 4140\nTP1 4165\nTP2 4175\nTP3 open",
     Signal(Direction.BUY, 4150.5, 4150.5, 4140.0, (4165.0, 4175.0), tp_open=True)),
    ("🟢 XAU/USD — BUY LIMIT\nEnter at: 4100/4096\nStoploss = 4088\nTake profit 1 - 4112\nTake profit 2 - 4125",
     Signal(Direction.BUY, 4096.0, 4100.0, 4088.0, (4112.0, 4125.0), market=False)),
    ("Take profit: 4190\nStop loss: 4215\nEntry: 4202\nShort gold",  # any order
     Signal(Direction.SELL, 4202.0, 4202.0, 4215.0, (4190.0,))),
])
def test_other_ways_groups_label_the_same_things(text, expected):
    assert parse_message(text) == expected


@pytest.mark.parametrize("heading", ["#EURUSD", "#DAX", "#SILVER", "#DXY", "#BTCUSD"])
def test_the_groups_signal_for_another_market_is_not_a_gold_trade(heading):
    assert parse_message(PRINCESS.replace("#GOLD", heading)) == Ignored()


@pytest.mark.parametrize("change, reason", [
    (("TAKE PROFIT:  3,631.021", "TAKE PROFIT: 3.631.021"), "a price is written oddly"),
    (("TRADE: LONG", "TRADE: SHORT"), "says both buy and sell"),  # the heading says long
    (("STOP LOSS: 3,596.715", "STOP LOSS: 3,619.715"), "SL is not below the entry for a buy"),
    (("TAKE PROFIT:  3,631.021", "TAKE PROFIT: 3,601.021"), "TP 3601.02 is on the wrong side of the entry"),
    (("STOP LOSS: 3,596.715", "STOP LOSS: 3,596.715\nSTOP LOSS: 3,590"), "more than one entry or stop loss"),
    (("ENTRY:  3,609.921", "ENTRY: 104.935"), "the entry isn't a gold price"),
    (("TAKE PROFIT:  3,631.021", "TAKE PROFIT: 3,631.021 ✅ hit"), "signal mixed with an update or result"),
])
def test_a_signal_that_doesnt_add_up_is_never_guessed(change, reason):
    result = parse_message(PRINCESS.replace(*change))
    assert isinstance(result, Unreadable) and result.reason == reason


@pytest.mark.parametrize("text", [
    "🤔 WHAT'S INSIDE MY VIP 🤔\n💗You get 3 Gold signals a day\n💗With ENTRY, SL,TP prices\n💗Weekly gain +1500 pips",
    "#GOLD: Will Go Down! Short!❤️\nThe pair is approaching a significant decision level of 3,606.731. We will watch for a "
    "confirmation candle, and then target the next key level of 3,588.153",
    "💗1 Take Profit\n💗1 Stop Loss\n💗Small SL\nDeposit 300$ or more",
])
def test_adverts_and_analysis_are_not_signals(text):
    assert not isinstance(parse_message(text), Signal)


def test_the_fixed_rules_still_read_their_layouts_first():
    assert parse_message("Gold buy now @ 2645-2650\nSL: 2640\nTP1: 2660") == Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (2660.0,))
    assert isinstance(parse_message("TP1 hit ✅ +50 pips"), FollowUp)
    assert isinstance(parse_message("Close now"), FollowUp)


ELITE = """#GOLD BEARISH BIAS RIGHT NOW| SHORT🔴

📉GOLD SIGNAL

✔️Trade Direction: short
✔️Entry Level: 3,766.07
✔️Target Level: 3,720.01
✔️Stop Loss: 3,796.47

⭐️Risk level: medium
⭐️Suggested risk: 1%
⭐️Timeframe: 1h"""


def test_entry_level_target_level_stop_loss_lines():
    assert parse_message(ELITE) == Signal(Direction.SELL, 3766.07, 3766.07, 3796.47, (3720.01,))
    assert parse_message(ELITE.replace("Stop Loss:", "Stop Loss Level:")) == Signal(Direction.SELL, 3766.07, 3766.07, 3796.47, (3720.01,))


async def test_a_stored_signal_is_read_again_when_the_rules_read_more_of_it(conn, settings, notifier):
    from goldsignals.db import latest_parse, save_parse
    from goldsignals.models import RawMessage
    from goldsignals.pipeline import Pipeline
    from tests.conftest import T0

    pipe = Pipeline(conn, settings, notifier, now=lambda: T0)
    await pipe.on_message(RawMessage(1, T0, ELITE), alert=False)
    save_parse(conn, 1, 0, Signal(Direction.SELL, 3766.07, 3766.07, 3796.47, ()), "rules")  # as an older version read it
    save_parse(conn, 1, 0, Signal(Direction.SELL, 3766.07, 3766.07, 3796.47, ()), "manual")
    assert pipe.reread_history() == 0 and latest_parse(conn, 1).tps == ()  # your own reading is never changed
    save_parse(conn, 1, 0, Signal(Direction.SELL, 3766.07, 3766.07, 3796.47, ()), "rules")
    assert pipe.reread_history() == 1 and latest_parse(conn, 1).tps == (3720.01,)
    assert pipe.reread_history() == 0
