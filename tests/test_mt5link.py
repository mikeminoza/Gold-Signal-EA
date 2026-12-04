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
    ORDER_TYPE_BUY_LIMIT, ORDER_TYPE_SELL_LIMIT = 2, 3
    TRADE_ACTION_DEAL, TRADE_ACTION_PENDING, TRADE_ACTION_SLTP, TRADE_ACTION_MODIFY, TRADE_ACTION_REMOVE = 1, 5, 6, 7, 8
    ORDER_TIME_GTC, ORDER_TIME_SPECIFIED = 0, 2
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
    TRADE_RETCODE_DONE = 10009
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_MARGIN_MODE_RETAIL_HEDGING = 2

    def __init__(self, logged_in=True, symbols=("XAUUSDm", "EURUSD"), retcode=10009, demo=True, expiration_mode=15):
        self.logged_in, self.symbols, self.retcode, self.demo = logged_in, symbols, retcode, demo
        self.expiration_mode = expiration_mode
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
        return SimpleNamespace(name=name, volume_min=0.01, volume_step=0.01, volume_max=100.0, filling_mode=2, digits=2,
                               expiration_mode=self.expiration_mode)

    def symbol_info_tick(self, name):
        return SimpleNamespace(bid=4181.8, ask=4182.0, time=1764489600)

    def order_send(self, request):
        self.sent.append(request)
        if self.retcode is None:
            return None
        return SimpleNamespace(retcode=self.retcode, order=777001, price=request.get("price", 0.0), volume=request.get("volume", 0.0),
                               comment="done" if self.retcode in (10009, 10010) else "No money")

    TRADE_RETCODE_DONE_PARTIAL = 10010
    positions = []

    pending = []
    TIMEFRAME_H1, TIMEFRAME_D1 = 16385, 16408

    def copy_rates_from_pos(self, symbol, frame, start, count):
        if frame != self.TIMEFRAME_H1:
            return None
        return [{"time": 1764489600 + 3600 * i, "open": 4180.0 + i, "high": 4183.0 + i, "low": 4178.0 + i, "close": 4181.0 + i}
                for i in range(count)]
    deals = {}

    def history_deals_get(self, position=None):
        return self.deals.get(position, [])

    def positions_get(self, symbol=None, ticket=None):
        return [p for p in self.positions if ticket is None or p.ticket == ticket]

    def orders_get(self, symbol=None, ticket=None):
        return [o for o in self.pending if ticket is None or o.ticket == ticket]


def test_status_ready_with_account_and_symbol():
    s = Mt5Link(terminal_running=lambda: True, module=FakeMt5()).status()
    assert s["state"] == "ready" and s["symbol"] == "XAUUSDm"
    assert s["account"] == {"login": "•••567", "server": "Broker-Demo", "currency": "USD", "balance": 1000.0, "demo": True, "hedging": True}


def test_status_not_logged_in():
    s = Mt5Link(terminal_running=lambda: True, module=FakeMt5(logged_in=False)).status()
    assert s["state"] == "not_logged_in" and "log in" in s["detail"].lower()


def test_status_not_installed():
    assert Mt5Link(module=False).status()["state"] == "not_installed"


def test_price():
    assert Mt5Link(terminal_running=lambda: True, module=FakeMt5()).price() == {"bid": 4181.8, "ask": 4182.0, "time": 1764489600}


def test_place_buy_order_request():
    fake = FakeMt5()
    r = Mt5Link(terminal_running=lambda: True, module=fake).place_order("buy", 0.01, sl=4175.0, tp=None)
    assert r == {"ok": True, "ticket": 777001, "price": 4182.0, "volume": 0.01}
    req = fake.sent[0]
    assert (req["symbol"], req["type"], req["volume"], req["price"], req["sl"], req["tp"]) == ("XAUUSDm", 0, 0.01, 4182.0, 4175.0, 0.0)
    assert req["type_filling"] == FakeMt5.ORDER_FILLING_IOC and req["magic"] == 20261130 and req["deviation"] == 20


def test_sell_uses_bid_and_tp():
    fake = FakeMt5()
    Mt5Link(terminal_running=lambda: True, module=fake).place_order("sell", 0.02, sl=4190.0, tp=4170.0)
    assert (fake.sent[0]["type"], fake.sent[0]["price"], fake.sent[0]["tp"]) == (1, 4181.8, 4170.0)


def test_refuses_sl_on_wrong_side():
    r = Mt5Link(terminal_running=lambda: True, module=FakeMt5()).place_order("buy", 0.01, sl=4190.0)
    assert r["ok"] is False and "SL" in r["error"]


def test_refuses_lot_below_minimum():
    r = Mt5Link(terminal_running=lambda: True, module=FakeMt5()).place_order("buy", 0.001, sl=4175.0)
    assert r["ok"] is False and "0.01" in r["error"]


def test_broker_rejection_is_reported():
    r = Mt5Link(terminal_running=lambda: True, module=FakeMt5(retcode=10019)).place_order("buy", 0.01, sl=4175.0)
    assert r["ok"] is False and "No money" in r["error"]


def test_refuses_when_not_logged_in():
    r = Mt5Link(terminal_running=lambda: True, module=FakeMt5(logged_in=False)).place_order("buy", 0.01, sl=4175.0)
    assert r["ok"] is False and "MT5" in r["error"]


def test_no_gold_symbol():
    s = Mt5Link(terminal_running=lambda: True, module=FakeMt5(symbols=("EURUSD",))).status()
    assert s["state"] == "no_symbol"


def test_never_launches_mt5_when_it_is_not_running():
    fake = FakeMt5()
    calls = []
    fake.initialize = lambda: calls.append("initialize") or True
    s = Mt5Link(module=fake, terminal_running=lambda: False).status()
    assert s["state"] == "not_running" and calls == []  # initialize() would start the terminal


def test_real_package_blocked_in_tests():
    assert Mt5Link().status()["state"] == "not_installed"



def make_open(fake):
    return Mt5Link(module=fake, terminal_running=lambda: True)


def test_partial_fill_is_a_success():  # review I2
    r = make_open(FakeMt5(retcode=10010)).place_order("buy", 0.01, sl=4175.0)
    assert r["ok"] is True and r["partial"] is True and r["volume"] == 0.01


def test_unclear_result_finds_the_position():  # review I2
    fake = FakeMt5(retcode=None)
    fake.positions = [SimpleNamespace(ticket=42, magic=20261130, comment="Gold Signals #7", price_open=4182.1, volume=0.01)]
    r = make_open(fake).place_order("buy", 0.01, sl=4175.0, comment="Gold Signals #7")
    assert r == {"ok": True, "ticket": 42, "price": 4182.1, "volume": 0.01, "unclear": True}


def test_unclear_result_without_position_is_a_failure():  # review I2
    r = make_open(FakeMt5(retcode=None)).place_order("buy", 0.01, sl=4175.0, comment="Gold Signals #7")
    assert r["ok"] is False and "check MT5" in r["error"]


@pytest.mark.parametrize(
    "symbols,expected",
    [
        (("XAUEUR", "GOLD", "XAUAUD"), "GOLD"),
        (("XAUUSD.pro", "XAUUSD", "EURUSD"), "XAUUSD"),
        (("XAUUSDm",), "XAUUSDm"),
        (("XAUEUR",), None),
    ],
)
def test_gold_detection_prefers_usd(symbols, expected):  # review I6
    assert make_open(FakeMt5(symbols=symbols)).status()["symbol"] == expected


def test_waits_before_reconnecting_after_mt5_drops():  # review I7
    fake = FakeMt5()
    clock = [100.0]
    link = Mt5Link(module=fake, terminal_running=lambda: True, clock=lambda: clock[0])
    assert link.status()["state"] == "ready"
    calls = []
    fake.account_info = lambda: None  # MT5 is closing
    fake.initialize = lambda: calls.append(1) or False
    assert link.status()["state"] == "not_running" and calls == []  # don't initialize() a closing terminal
    clock[0] += 10
    assert link.status()["state"] == "not_running" and calls == []
    clock[0] += 6
    link.status()
    assert calls == [1]  # stable for 15 s: try again


def test_launch_guard_is_on_by_default(monkeypatch):
    import goldsignals.mt5link as m

    monkeypatch.setattr(m, "terminal_is_open", lambda: False)
    fake = FakeMt5()

    def boom():
        raise AssertionError("initialize must not run")

    fake.initialize = boom
    assert Mt5Link(module=fake).status()["state"] == "not_running"


def test_volume_rounds_to_fine_steps():
    fake = FakeMt5()
    fake.symbol_info = lambda name: SimpleNamespace(name=name, volume_min=0.001, volume_step=0.001, volume_max=100.0,
                                                    filling_mode=2, digits=2)
    make_open(fake).place_order("buy", 0.015, sl=4175.0)
    assert fake.sent[0]["volume"] == 0.015


# --- pending limit orders (the app's Auto trade waits at the signal's own entry) ---------------------------

def test_a_limit_is_a_pending_order_at_that_price_that_expires_in_an_hour():
    fake = FakeMt5()  # ask 4182.0, bid 4181.8
    r = make_open(fake).place_order("buy", 0.01, sl=4170.0, tp=4190.0, comment="Gold Signals #7 TP1", limit=4180.0)
    req = fake.sent[0]
    assert req["action"] == FakeMt5.TRADE_ACTION_PENDING and req["type"] == FakeMt5.ORDER_TYPE_BUY_LIMIT
    assert (req["price"], req["sl"], req["tp"], req["volume"]) == (4180.0, 4170.0, 4190.0, 0.01)
    assert req["type_time"] == FakeMt5.ORDER_TIME_SPECIFIED and req["expiration"] == 1764489600 + 3600
    assert req["magic"] == 20261130 and req["comment"] == "Gold Signals #7 TP1"
    assert r == {"ok": True, "ticket": 777001, "price": 4180.0, "volume": 0.01, "pending": True, "expires": True}

    fake = FakeMt5()
    make_open(fake).place_order("sell", 0.02, sl=4195.0, tp=4170.0, limit=4185.0)
    assert fake.sent[0]["type"] == FakeMt5.ORDER_TYPE_SELL_LIMIT and fake.sent[0]["price"] == 4185.0


def test_a_limit_without_an_expiry_where_the_broker_allows_none():
    fake = FakeMt5(expiration_mode=1)  # good-till-cancelled only
    r = make_open(fake).place_order("buy", 0.01, sl=4170.0, limit=4180.0)
    assert r["ok"] is True and r["expires"] is False
    assert fake.sent[0]["type_time"] == FakeMt5.ORDER_TIME_GTC and "expiration" not in fake.sent[0]


def test_a_limit_on_the_wrong_side_is_never_sent():
    for args, word in ((dict(direction="buy", sl=4170.0, limit=4183.0), "can't wait"),       # above the ask: it would fill now
                       (dict(direction="sell", sl=4195.0, limit=4181.0), "can't wait"),
                       (dict(direction="buy", sl=4181.0, limit=4180.0), "SL 4181.00 is on the wrong side"),
                       (dict(direction="buy", sl=4170.0, tp=4179.0, limit=4180.0), "TP 4179.00 is on the wrong side")):
        fake = FakeMt5()
        r = make_open(fake).place_order(lots=0.01, **args)
        assert r["ok"] is False and word in r["error"] and fake.sent == [], args
    r = make_open(FakeMt5(retcode=10015)).place_order("buy", 0.01, sl=4170.0, limit=4180.0)
    assert r["ok"] is False and "refused" in r["error"]


# --- following the group on the app's own orders: move the SL, close ---------------------------------------

def _position(ticket=5001, magic=20261130, sl=4170.0, type=0):
    return SimpleNamespace(ticket=ticket, magic=magic, symbol="XAUUSDm", type=type, volume=0.02, price_open=4180.0, sl=sl, tp=4195.0)


def _limit(ticket=6001, magic=20261130):
    return SimpleNamespace(ticket=ticket, magic=magic, symbol="XAUUSDm", price_open=4178.0, sl=4170.0, tp=4195.0,
                           type_time=2, time_expiration=1764493200)


def test_move_sl_changes_a_trade_or_a_waiting_limit_and_breakeven_is_its_own_entry():
    fake = FakeMt5()
    fake.positions, fake.pending = [_position()], [_limit()]
    link = make_open(fake)
    assert link.move_sl(5001, 4176.5) == {"ok": True, "sl": 4176.5}
    assert fake.sent[-1] == {"action": 6, "position": 5001, "symbol": "XAUUSDm", "sl": 4176.5, "tp": 4195.0}
    assert link.move_sl(5001, None) == {"ok": True, "sl": 4180.0}  # breakeven: where the trade opened
    assert fake.sent[-1]["sl"] == 4180.0
    assert link.move_sl(6001, None) == {"ok": True, "sl": 4178.0}
    assert fake.sent[-1] == {"action": 7, "order": 6001, "symbol": "XAUUSDm", "price": 4178.0, "sl": 4178.0, "tp": 4195.0,
                             "type_time": 2, "expiration": 1764493200}
    sent = len(fake.sent)
    assert link.move_sl(5001, 4170.0) == {"ok": True, "sl": 4170.0} and len(fake.sent) == sent  # already there: nothing sent


def test_close_ticket_closes_a_trade_at_the_market_and_deletes_a_waiting_limit():
    fake = FakeMt5()  # bid 4181.8, ask 4182.0
    fake.positions, fake.pending = [_position(), _position(ticket=5002, type=1)], [_limit()]
    link = make_open(fake)
    assert link.close_ticket(5001) == {"ok": True, "was": "trade"}
    req = fake.sent[-1]
    assert (req["action"], req["position"], req["type"], req["volume"], req["price"]) == (1, 5001, 1, 0.02, 4181.8)
    assert link.close_ticket(5002)["ok"] is True and fake.sent[-1]["type"] == 0 and fake.sent[-1]["price"] == 4182.0
    assert link.close_ticket(6001) == {"ok": True, "was": "limit"} and fake.sent[-1] == {"action": 8, "order": 6001}


def test_only_the_apps_own_orders_are_ever_touched_and_a_gone_one_says_so():
    fake = FakeMt5()
    fake.positions, fake.pending = [_position(magic=0)], [_limit(magic=12345)]  # yours, or another EA's
    link = make_open(fake)
    for r in (link.move_sl(5001, 4176.0), link.close_ticket(5001), link.close_ticket(6001), link.move_sl(9999, None)):
        assert r == {"ok": True, "gone": True}
    assert fake.sent == []
    r = make_open(FakeMt5(logged_in=False)).close_ticket(5001)
    assert r["ok"] is False and r["retry"] is True
    fake = FakeMt5(retcode=10016)
    fake.positions = [_position()]
    r = make_open(fake).move_sl(5001, 4190.0)
    assert r["ok"] is False and "refused the new SL 4190.00" in r["error"]


def test_exit_reason_tells_a_tp_from_any_other_end():
    fake = FakeMt5()
    fake.positions, fake.pending = [_position()], [_limit()]
    fake.deals = {7001: [SimpleNamespace(entry=0, reason=3), SimpleNamespace(entry=1, reason=5)],   # in, then out at the TP
                  7002: [SimpleNamespace(entry=0, reason=3), SimpleNamespace(entry=1, reason=4)]}   # out at the SL
    link = make_open(fake)
    assert [link.exit_reason(t) for t in (5001, 6001, 7001, 7002, 7003)] == ["open", "open", "tp", "other", "other"]
    assert make_open(FakeMt5(logged_in=False)).exit_reason(7001) is None


def test_bars_are_plain_numbers_oldest_first_and_empty_when_mt5_has_none():
    link = make_open(FakeMt5())
    bars = link.bars("H1", 3)
    assert bars[0] == {"time": 1764489600, "open": 4180.0, "high": 4183.0, "low": 4178.0, "close": 4181.0} and len(bars) == 3
    assert link.bars("D1", 3) == [] and link.bars("M7", 3) == []
    assert make_open(FakeMt5(logged_in=False)).bars("H1", 3) == []


def test_trade_result_says_how_an_order_the_app_placed_is_doing():
    fake = FakeMt5()
    link = make_open(fake)
    fake.positions = [SimpleNamespace(ticket=42, magic=20261130, profit=4.2, swap=-0.2)]
    assert link.trade_result(42) == {"state": "open", "profit": 4.0, "exit": None}
    fake.positions, fake.pending = [], [SimpleNamespace(ticket=42, magic=20261130)]
    assert link.trade_result(42) == {"state": "waiting", "profit": None, "exit": None}
    fake.pending = []
    assert link.trade_result(42) == {"state": "none", "profit": None, "exit": None}
    fake.deals = {42: [SimpleNamespace(entry=0, reason=0, profit=0.0, swap=0.0, commission=-0.5),
                       SimpleNamespace(entry=1, reason=4, profit=-8.0, swap=-0.1, commission=0.0)]}
    assert link.trade_result(42) == {"state": "closed", "profit": -8.6, "exit": "sl"}
    fake.deals[42][1].reason = 5
    assert link.trade_result(42)["exit"] == "tp"
