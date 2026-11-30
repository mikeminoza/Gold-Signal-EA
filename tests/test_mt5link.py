from types import SimpleNamespace

import pytest

from goldsignals.entry import entry_check
from goldsignals.mt5link import Mt5Link


# --- entry check -------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "direction,bid,ask,state,distance,to_sl",
    [
        ("buy", 4181.8, 4182.0, "in_range", 0.0, 7.0),
        ("buy", 4188.8, 4189.0, "late", 4.0, 14.0),  # ask $4 above the range
        ("buy", 4177.8, 4178.0, "better", 2.0, 3.0),  # cheaper than the range, closer to the SL
        ("buy", 4174.8, 4175.0, "past_sl", 0.0, 0.0),
        ("sell", 4207.0, 4207.2, "in_range", 0.0, 18.0),
        ("sell", 4201.0, 4201.2, "late", 4.0, 24.0),  # bid $4 below the range
        ("sell", 4225.0, 4225.2, "past_sl", 0.0, 0.0),
    ],
)
def test_entry_check(direction, bid, ask, state, distance, to_sl):
    low, high, sl = (4180.0, 4185.0, 4175.0) if direction == "buy" else (4205.0, 4210.0, 4225.0)
    r = entry_check(direction, low, high, sl, bid, ask)
    assert (r["state"], r["distance"], r["to_sl"]) == (state, distance, to_sl)
    assert r["price"] == (ask if direction == "buy" else bid)


# --- MT5 connection (fake MetaTrader5 module) ----------------------------------------------------

class FakeMt5:
    ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1
    TRADE_ACTION_DEAL = 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
    TRADE_RETCODE_DONE = 10009
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_MARGIN_MODE_RETAIL_HEDGING = 2

    def __init__(self, logged_in=True, symbols=("XAUUSDm", "EURUSD"), retcode=10009, demo=True):
        self.logged_in, self.symbols, self.retcode, self.demo = logged_in, symbols, retcode, demo
        self.sent = []

    def initialize(self):
        return self.logged_in

    def last_error(self):
        return (1, "ok") if self.logged_in else (-6, "Terminal: Authorization failed")

    def shutdown(self):
        pass

    def terminal_info(self):
        return SimpleNamespace(connected=True, trade_allowed=True)

    def account_info(self):
        return SimpleNamespace(login=51234567, server="Broker-Demo", currency="USD", balance=1000.0,
                               trade_mode=0 if self.demo else 2, margin_mode=2)

    def symbols_get(self, group="*"):
        pattern = group.strip("*").upper()
        return [SimpleNamespace(name=n, visible=True) for n in self.symbols if pattern in n.upper()]

    def symbol_select(self, name, enable=True):
        return True

    def symbol_info(self, name):
        return SimpleNamespace(name=name, volume_min=0.01, volume_step=0.01, volume_max=100.0, filling_mode=2, digits=2)

    def symbol_info_tick(self, name):
        return SimpleNamespace(bid=4181.8, ask=4182.0, time=1764489600)

    def order_send(self, request):
        self.sent.append(request)
        return SimpleNamespace(retcode=self.retcode, order=777001, price=request["price"], comment="done" if self.retcode == 10009 else "No money")


def test_status_ready_with_account_and_symbol():
    s = Mt5Link(FakeMt5()).status()
    assert s["state"] == "ready" and s["symbol"] == "XAUUSDm"
    assert s["account"] == {"login": "•••567", "server": "Broker-Demo", "currency": "USD", "balance": 1000.0, "demo": True, "hedging": True}


def test_status_not_logged_in():
    s = Mt5Link(FakeMt5(logged_in=False)).status()
    assert s["state"] == "not_logged_in" and "log in" in s["detail"].lower()


def test_status_not_installed():
    assert Mt5Link(module=False).status()["state"] == "not_installed"


def test_price():
    assert Mt5Link(FakeMt5()).price() == {"bid": 4181.8, "ask": 4182.0, "time": 1764489600}


def test_place_buy_order_request():
    fake = FakeMt5()
    r = Mt5Link(fake).place_order("buy", 0.01, sl=4175.0, tp=None)
    assert r == {"ok": True, "ticket": 777001, "price": 4182.0}
    req = fake.sent[0]
    assert (req["symbol"], req["type"], req["volume"], req["price"], req["sl"], req["tp"]) == ("XAUUSDm", 0, 0.01, 4182.0, 4175.0, 0.0)
    assert req["type_filling"] == FakeMt5.ORDER_FILLING_IOC and req["magic"] == 20261130 and req["deviation"] == 20


def test_sell_uses_bid_and_tp():
    fake = FakeMt5()
    Mt5Link(fake).place_order("sell", 0.02, sl=4190.0, tp=4170.0)
    assert (fake.sent[0]["type"], fake.sent[0]["price"], fake.sent[0]["tp"]) == (1, 4181.8, 4170.0)


def test_refuses_sl_on_wrong_side():
    r = Mt5Link(FakeMt5()).place_order("buy", 0.01, sl=4190.0)
    assert r["ok"] is False and "SL" in r["error"]


def test_refuses_lot_below_minimum():
    r = Mt5Link(FakeMt5()).place_order("buy", 0.001, sl=4175.0)
    assert r["ok"] is False and "0.01" in r["error"]


def test_broker_rejection_is_reported():
    r = Mt5Link(FakeMt5(retcode=10019)).place_order("buy", 0.01, sl=4175.0)
    assert r["ok"] is False and "No money" in r["error"]


def test_refuses_when_not_logged_in():
    r = Mt5Link(FakeMt5(logged_in=False)).place_order("buy", 0.01, sl=4175.0)
    assert r["ok"] is False and "MT5" in r["error"]


def test_no_gold_symbol():
    s = Mt5Link(FakeMt5(symbols=("EURUSD",))).status()
    assert s["state"] == "no_symbol"


def test_never_launches_mt5_when_it_is_not_running():
    fake = FakeMt5()
    calls = []
    fake.initialize = lambda: calls.append("initialize") or True
    s = Mt5Link(fake, terminal_running=lambda: False).status()
    assert s["state"] == "not_running" and calls == []  # initialize() would start the terminal


def test_real_package_blocked_in_tests():
    assert Mt5Link().status()["state"] == "not_installed"
