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
        self.result = result or {"ok": True, "ticket": 777001, "price": ask}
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


def make(conn, settings, mt5):
    return DesktopApi(conn, settings, now=lambda: T0, mt5=mt5, market=mt5.price, mt5_status=mt5.status)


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
    r = api.place_order(1, 0.01)
    assert r == {"ok": True, "ticket": 777001, "price": 2647.0}
    assert mt5.orders == [("buy", 0.01, 2640.0, 2660.0, "Gold Signals #1")]
    assert api.state()["signals"][0]["orders"][0]["ticket"] == 777001
    assert "already placed" in " ".join(api.prepare_order(1)["warnings"])


async def test_place_order_respects_max_lot(conn, settings, pipe):
    await add(pipe, 1, SIG)
    mt5 = FakeMt5()
    api = make(conn, settings, mt5)
    r = api.place_order(1, 0.5)
    assert r["ok"] is False and "max lot" in r["error"] and mt5.orders == []
    assert api.set_max_lot(1.0)["ok"] is True
    assert api.place_order(1, 0.5)["ok"] is True


async def test_broker_rejection_not_recorded(conn, settings, pipe):
    await add(pipe, 1, SIG)
    api = make(conn, settings, FakeMt5(result={"ok": False, "error": "MT5 refused the order: No money"}))
    assert api.place_order(1, 0.01)["ok"] is False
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
