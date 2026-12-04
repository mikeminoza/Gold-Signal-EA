import csv
from datetime import timedelta

from conftest import T0
from goldsignals.desktop.api import DesktopApi
from goldsignals.models import RawMessage

SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP1: 2660\nTP2: Open"
ACCOUNT = {"login": "•••567", "server": "Broker-Demo", "currency": "USD", "balance": 1000.0, "demo": True, "hedging": True}


class FakeMt5:
    def __init__(self, state="ready", bid=2646.8, ask=2647.0, demo=True, result=None):
        self.state, self.bid, self.ask = state, bid, ask
        self.account = dict(ACCOUNT, demo=demo)
        self.result = result or {"ok": True, "ticket": 777001, "price": ask, "volume": 0.01}
        self.orders = []

    def status(self):
        if self.state != "ready":
            return {"state": self.state, "detail": "MT5 is open but not logged in.", "account": None, "symbol": None}
        return {"state": "ready", "detail": "", "account": self.account, "symbol": "XAUUSDm"}

    def price(self):
        return {"bid": self.bid, "ask": self.ask, "time": 0} if self.state == "ready" else None

    def place_order(self, direction, lots, sl, tp=None, comment=""):
        self.orders.append((direction, lots, sl, tp, comment))
        return self.result


async def add(pipe, mid, text, minutes_ago=0, reply_to=None):
    await pipe.on_message(RawMessage(mid, T0 - timedelta(minutes=minutes_ago), text, reply_to=reply_to), alert=False)


def make(conn, settings, mt5, now=lambda: T0, practice=False):
    return DesktopApi(conn, settings, now=now, mt5=mt5, market=mt5.price, mt5_status=mt5.status, practice=practice)


async def test_signal_rows_carry_live_entry_check(conn, settings, pipe):
    await add(pipe, 1, SIG)
    row = make(conn, settings, FakeMt5(ask=2652.0, bid=2651.8)).state()["signals"][0]
    assert row["check"]["state"] == "late" and row["check"]["distance"] == 2.0


async def test_no_check_without_mt5(conn, settings, pipe):
    await add(pipe, 1, SIG)
    s = make(conn, settings, FakeMt5(state="not_logged_in")).state()
    assert s["signals"][0]["check"] is None and s["mt5"]["state"] == "not_logged_in"


async def test_prepare_order_in_range(conn, settings, pipe):
    await add(pipe, 1, SIG)
    r = make(conn, settings, FakeMt5()).prepare_order(1)
    assert r["ok"] is True
    assert r["order"] == {"signal_id": 1, "direction": "buy", "symbol": "XAUUSDm", "lots": 0.01, "sl": 2640.0, "tp": 2660.0, "price": 2647.0}
    assert r["check"]["state"] == "in_range" and r["account"]["demo"] is True and r["warnings"] == []


async def test_prepare_order_warnings(conn, settings, pipe):
    await add(pipe, 1, SIG)
    r = make(conn, settings, FakeMt5(ask=2653.0, bid=2652.8, demo=False)).prepare_order(1)
    text = " ".join(r["warnings"])
    assert "past the entry range" in text and "REAL" in text


async def test_prepare_refuses_past_sl_closed_and_not_ready(conn, settings, pipe):
    await add(pipe, 1, SIG)
    assert "past the SL" in make(conn, settings, FakeMt5(ask=2639.0, bid=2638.8)).prepare_order(1)["error"]
    assert "MT5" in make(conn, settings, FakeMt5(state="not_logged_in")).prepare_order(1)["error"]
    await add(pipe, 2, "Close now", reply_to=1)
    assert "closed" in make(conn, settings, FakeMt5()).prepare_order(1)["error"]


async def test_place_order_records_and_warns_next_time(conn, settings, pipe):
    await add(pipe, 1, SIG)
    mt5 = FakeMt5()
    api = make(conn, settings, mt5)
    r = api.place_order(1, 0.01, api.prepare_order(1)["confirm"])
    assert r == {"ok": True, "ticket": 777001, "price": 2647.0, "volume": 0.01}
    assert mt5.orders == [("buy", 0.01, 2640.0, 2660.0, "Gold Signals #1")]
    assert api.state()["signals"][0]["orders"][0]["ticket"] == 777001
    assert "already placed" in " ".join(api.prepare_order(1)["warnings"])


async def test_place_order_respects_max_lot(conn, settings, pipe):
    await add(pipe, 1, SIG)
    mt5 = FakeMt5()
    api = make(conn, settings, mt5)
    r = api.place_order(1, 0.5, api.prepare_order(1)["confirm"])
    assert r["ok"] is False and "max lot" in r["error"] and mt5.orders == []
    assert api.set_max_lot(1.0)["ok"] is True
    assert api.place_order(1, 0.5, api.prepare_order(1)["confirm"])["ok"] is True


async def test_broker_rejection_not_recorded(conn, settings, pipe):
    await add(pipe, 1, SIG)
    api = make(conn, settings, FakeMt5(result={"ok": False, "error": "MT5 refused the order: No money"}))
    assert api.place_order(1, 0.01, api.prepare_order(1)["confirm"])["ok"] is False
    assert api.state()["signals"][0]["orders"] == []


async def test_lot_for_fill(conn, settings, pipe):
    await add(pipe, 1, SIG)
    api = make(conn, settings, FakeMt5())
    assert api.lot_for_fill(1, 2648.0) == {"ok": True, "lots": 0.01, "risk_amount": 8.0, "risk_pct": 0.8, "fits": True}
    assert api.lot_for_fill(1, 2635.0)["ok"] is False  # below the SL for a buy


async def test_export_ea_data(conn, settings, pipe, tmp_path):
    await add(pipe, 1, SIG)
    r = make(conn, settings, FakeMt5()).export_ea(tmp_path / "exports")
    assert r["ok"] is True and r["rows"] == 1
    assert next(csv.DictReader(open(r["path"], encoding="utf-8")))["direction"] == "buy"



# --- review round 2 ----------------------------------------------------------------------------

async def test_place_refuses_when_the_signal_changed_after_confirming(conn, settings, pipe):  # C1
    await add(pipe, 1, SIG)
    mt5 = FakeMt5()
    api = make(conn, settings, mt5)
    confirm = api.prepare_order(1)["confirm"]
    await pipe.on_edit(RawMessage(1, T0, "Gold sell now @ 2648-2650\nSL: 2655\nTP1: 2630", edit_date=T0))
    mt5.bid, mt5.ask = 2649.0, 2649.2
    r = api.place_order(1, 0.01, confirm)
    assert r["ok"] is False and r["changed"] is True and mt5.orders == []
    assert r["prepared"]["order"]["direction"] == "sell"  # the fresh order, to review again


async def test_place_refuses_when_the_account_changed(conn, settings, pipe):  # C1
    await add(pipe, 1, SIG)
    mt5 = FakeMt5()
    api = make(conn, settings, mt5)
    confirm = api.prepare_order(1)["confirm"]
    mt5.account = dict(mt5.account, login="•••999", demo=False)
    assert api.place_order(1, 0.01, confirm)["changed"] is True and mt5.orders == []


async def test_place_refuses_a_stale_confirmation_or_moved_price(conn, settings, pipe):  # C1
    await add(pipe, 1, SIG)
    mt5 = FakeMt5()
    clock = [T0]
    api = make(conn, settings, mt5, now=lambda: clock[0])
    confirm = api.prepare_order(1)["confirm"]
    clock[0] = T0 + timedelta(seconds=61)
    assert api.place_order(1, 0.01, confirm)["changed"] is True
    clock[0] = T0
    confirm = api.prepare_order(1)["confirm"]
    mt5.ask, mt5.bid = 2649.6, 2649.4  # moved $2.60
    assert api.place_order(1, 0.01, confirm)["changed"] is True and mt5.orders == []


async def test_place_without_confirmation_is_refused(conn, settings, pipe):  # C1
    await add(pipe, 1, SIG)
    mt5 = FakeMt5()
    assert make(conn, settings, mt5).place_order(1, 0.01, None)["ok"] is False and mt5.orders == []


async def test_moved_sl_stops_a_dead_signal(conn, settings, pipe):  # C2
    await add(pipe, 1, SIG)
    await add(pipe, 2, "Move SL to 2648", reply_to=1)
    r = make(conn, settings, FakeMt5(bid=2646.0, ask=2646.2)).prepare_order(1)
    assert r["ok"] is False and "past the SL" in r["error"]


async def test_moved_sl_is_sent_and_announced(conn, settings, pipe):  # C2
    await add(pipe, 1, SIG)
    await add(pipe, 2, "Move SL to 2648", reply_to=1)
    r = make(conn, settings, FakeMt5(bid=2651.8, ask=2652.0)).prepare_order(1)
    assert r["order"]["sl"] == 2648.0 and "moved the SL" in " ".join(r["warnings"])


async def test_breakeven_means_the_entry_middle(conn, settings, pipe):  # C2
    await add(pipe, 1, SIG)
    await add(pipe, 2, "Move SL to BE", reply_to=1)
    r = make(conn, settings, FakeMt5(bid=2651.8, ask=2652.0)).prepare_order(1)
    assert r["order"]["sl"] == 2647.5


async def test_lot_is_sized_at_the_live_price(conn, settings, pipe):  # I3
    from goldsignals.db import set_setting

    await add(pipe, 1, SIG)
    set_setting(conn, "risk_pct", "2")
    r = make(conn, settings, FakeMt5(bid=2659.8, ask=2660.0)).prepare_order(1)
    assert r["order"]["lots"] == 0.01 and r["risk"] == {"amount": 20.0, "pct": 2.0, "fits": True}


async def test_pending_signals_are_not_one_click(conn, settings, pipe):  # I4
    await add(pipe, 1, "Gold buy limit @ 2640-2642\nSL: 2632\nTP: Open")
    api = make(conn, settings, FakeMt5(bid=2649.8, ask=2650.0))
    assert "LIMIT" in api.prepare_order(1)["error"]
    assert api.state()["signals"][0]["check"] is None


async def test_practice_signals_only_on_demo(conn, settings, pipe):  # I5
    await add(pipe, 1, SIG)
    r = make(conn, settings, FakeMt5(demo=False), practice=True).prepare_order(1)
    assert r["ok"] is False and "DEMO" in r["error"]
    assert make(conn, settings, FakeMt5(demo=True), practice=True).prepare_order(1)["ok"] is True


async def test_partial_fill_is_recorded_with_its_volume(conn, settings, pipe):  # I2
    await add(pipe, 1, SIG)
    api = make(conn, settings, FakeMt5(result={"ok": True, "ticket": 5, "price": 2647.0, "volume": 0.01, "partial": True}))
    assert api.place_order(1, 0.01, api.prepare_order(1)["confirm"])["ok"] is True
    assert api.state()["signals"][0]["orders"][0]["lots"] == 0.01


async def test_two_exports_in_one_minute_both_survive(conn, settings, pipe, tmp_path):
    await add(pipe, 1, SIG)
    api = make(conn, settings, FakeMt5())
    first, second = api.export_ea(tmp_path)["path"], api.export_ea(tmp_path)["path"]
    assert first != second and len(list(tmp_path.glob("*.csv"))) == 2


OPEN = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"


async def test_tp_open_signal_gets_a_tp_at_1x_the_risk(conn, settings, pipe):
    await add(pipe, 1, OPEN)
    r = make(conn, settings, FakeMt5()).prepare_order(1)  # ask 2647.0, SL 2640: $7 of risk
    assert r["tp_from_risk"] is True and r["order"]["tp"] == 2654.0 and r["confirm"]["tp"] == 2654.0


async def test_signals_with_a_tp_keep_tp1(conn, settings, pipe):
    await add(pipe, 1, SIG)
    r = make(conn, settings, FakeMt5()).prepare_order(1)
    assert r["tp_from_risk"] is False and r["order"]["tp"] == 2660.0


async def test_the_1x_tp_can_be_turned_off(conn, settings, pipe):
    await add(pipe, 1, OPEN)
    api = make(conn, settings, FakeMt5())
    assert api.state()["settings"]["open_tp_target"] is True
    api.set_open_tp_target(False)
    r = api.prepare_order(1)
    assert api.state()["settings"]["open_tp_target"] is False
    assert r["tp_from_risk"] is False and r["order"]["tp"] is None


async def test_the_confirmed_1x_tp_is_sent_after_a_small_price_move(conn, settings, pipe):
    await add(pipe, 1, OPEN)
    mt5 = FakeMt5()
    api = make(conn, settings, mt5)
    confirm = api.prepare_order(1)["confirm"]
    mt5.ask, mt5.bid = 2648.0, 2647.8  # $1 later: the fresh 1x TP would be 2656
    r = api.place_order(1, 0.01, confirm)
    assert r["ok"] is True and mt5.orders[-1][3] == 2654.0  # the TP the user saw
    assert api.state()["signals"][0]["orders"][-1]["tp"] == 2654.0


async def test_turning_the_1x_tp_off_after_confirming_needs_a_new_look(conn, settings, pipe):
    await add(pipe, 1, OPEN)
    mt5 = FakeMt5()
    api = make(conn, settings, mt5)
    confirm = api.prepare_order(1)["confirm"]
    api.set_open_tp_target(False)
    r = api.place_order(1, 0.01, confirm)
    assert r["ok"] is False and r["changed"] is True and mt5.orders == []


# --- the app's own Auto trade: a new signal placed without asking, as Place in MT5 would place it ---------

DEMO = "•••567@Broker-Demo"
WITHIN = timedelta(minutes=5)


async def test_auto_place_sends_the_order_place_in_mt5_would(conn, settings, pipe):
    await add(pipe, 1, SIG)
    mt5 = FakeMt5()
    api = make(conn, settings, mt5)
    assert api.auto_place_due(WITHIN) == [1]
    r = api.auto_place(1, DEMO)
    assert r["ok"] is True and mt5.orders == [("buy", 0.01, 2640.0, 2660.0, "Gold Signals #1")]
    assert api.auto_place_due(WITHIN) == []  # placed: never a second time
    assert api.signal_detail(1)["orders"][0]["ticket"] == 777001


async def test_auto_place_only_takes_new_open_market_signals_nobody_placed(conn, settings, pipe):
    await add(pipe, 1, SIG, minutes_ago=6)                                        # too old to enter now
    await add(pipe, 2, SIG, minutes_ago=4)
    await add(pipe, 3, "Close now", minutes_ago=3, reply_to=2)                     # the group ended it
    await add(pipe, 4, "Gold buy limit @ 2640-2638\nSL: 2632\nTP: Open", minutes_ago=2)  # a pending order
    await add(pipe, 5, SIG, minutes_ago=1)
    await add(pipe, 6, SIG)
    api = make(conn, settings, FakeMt5())
    api.set_taken(5, False)
    assert api.auto_place_due(WITHIN) == [6]


async def test_auto_place_refuses_another_account_too_much_risk_and_too_many_a_day(conn, settings, pipe):
    for mid in (1, 2, 3, 4, 5):
        await add(pipe, mid, SIG)
    mt5 = FakeMt5()
    api = make(conn, settings, mt5)
    r = api.auto_place(1, "•••999@Other-Live")
    assert r["ok"] is False and r["retry"] is False and "another account" in r["error"] and mt5.orders == []

    await add(pipe, 9, "Gold buy now @ 2645-2650\nSL: 2540\nTP1: 2660")  # the smallest lot risks far over 1%
    r = api.auto_place(9, DEMO)
    assert r["ok"] is False and r["retry"] is False and "over your 1% limit" in r["error"] and mt5.orders == []

    assert [api.auto_place(mid, DEMO)["ok"] for mid in (1, 2, 3)] == [True, True, True]
    r = api.auto_place(4, DEMO)
    assert r["ok"] is False and r["retry"] is False and "3 orders today already" in r["error"] and len(mt5.orders) == 3


async def test_auto_place_tries_again_while_mt5_isnt_ready(conn, settings, pipe):
    await add(pipe, 1, SIG)
    r = make(conn, settings, FakeMt5(state="not_logged_in")).auto_place(1, DEMO)
    assert r["ok"] is False and r["retry"] is True
    r = make(conn, settings, FakeMt5(ask=2639.0, bid=2638.8)).auto_place(1, DEMO)  # past the SL: over for good
    assert r["ok"] is False and r["retry"] is False


async def test_auto_place_doesnt_chase_a_price_already_most_of_the_way_to_the_tp(conn, settings, pipe):
    await add(pipe, 1, "Gold buy now @ 2645-2650\nSL: 2644\nTP1: 2660")
    mt5 = FakeMt5(ask=2656.0, bid=2655.8)
    r = make(conn, settings, mt5).auto_place(1, DEMO)
    assert r["ok"] is False and r["retry"] is False and "more than halfway to the TP" in r["error"] and mt5.orders == []
    mt5 = FakeMt5(ask=2653.0, bid=2652.8)  # a little late: still placed, as Place in MT5 would
    r = make(conn, settings, mt5).auto_place(1, DEMO)
    assert r["ok"] is True and len(mt5.orders) == 1, r
