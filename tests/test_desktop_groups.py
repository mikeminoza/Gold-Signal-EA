"""Several groups read at the same time: the Bridge's list of groups, the one on screen, Auto trade across them,
and the Trades page that marks every order with the group it came from."""

import asyncio
from datetime import UTC, datetime

from goldsignals.desktop import app as app_module
from goldsignals.models import RawMessage
from goldsignals.pipeline import Pipeline
from tests.test_desktop_app import TradingLink, live_bridge

BUY = "Gold buy now @ 2645-2650\nSL: 2640\nTP1: 2660"
SELL = "Gold sell now @ 2646-2648\nSL: 2656\nTP1: 2636"


def two_groups(tmp_path):
    b, _ = live_bridge(tmp_path)
    assert b.add_group(-1002, "Second Group") == {"ok": True}
    return b


def post(b, group, mid, text):
    """A message arriving live in one of the groups, through that group's own notifier (as the reader does it)."""
    read = b._gs[group]
    pipe = Pipeline(read.conn, read.api.settings, b._notifier(b._settings_conn, read.api, group), settings_conn=b._settings_conn)
    with b._lock:
        asyncio.run(pipe.on_message(RawMessage(mid, datetime.now(UTC), text, captured_live=True)))


def trading(b):
    link = TradingLink()
    b._mt5 = link
    for read in b._gs.values():
        read.api.mt5 = link
    b._mt5_status, b._price = link.status(), link.price()
    b.set_balance(1000)
    assert b.set_auto_place(True) == {"ok": True}
    return link


def test_one_group_is_a_list_of_one_and_cant_be_stopped(tmp_path):
    b, _ = live_bridge(tmp_path)
    groups = b.state()["groups"]
    assert [(g["group"], g["viewing"], g["auto"]) for g in groups] == [("-1001", True, True)]
    assert b.stop_group("-1001") == {"ok": False, "error": app_module.LAST_GROUP_ERROR}


def test_a_second_group_is_read_next_to_the_first_and_each_keeps_its_own_signals(tmp_path):
    b = two_groups(tmp_path)
    assert [(g["group"], g["name"], g["viewing"]) for g in b.state()["groups"]] == [
        ("-1001", "Group -1001", False), ("-1002", "Second Group", True)]
    assert set(b._gs) == {"-1001", "-1002"} and b._gs["-1001"].path != b._gs["-1002"].path
    post(b, "-1001", 1, BUY)
    assert b.state()["signals"] == []  # the second group is on screen
    assert [g["new"] for g in b.state()["groups"]] == [1, 0]  # the first group's tab counts its new signal

    assert b.view_group("-1001") == {"ok": True}
    s = b.state()
    assert [x["id"] for x in s["signals"]] == [1] and [g["viewing"] for g in s["groups"]] == [True, False]
    assert set(b._gs) == {"-1001", "-1002"}  # looking at another tab stops nothing
    assert b.view_group("-1009")["ok"] is False


def test_a_notification_names_its_group_and_a_click_shows_that_group(tmp_path):
    b = two_groups(tmp_path)
    post(b, "-1001", 1, BUY)
    title, lines, click = b._toaster.shown[-1]
    assert lines[0].startswith("Group -1001 · ")
    click()
    s = b.state()
    assert s["select"] == 1 and [g["viewing"] for g in s["groups"]] == [True, False]


def test_stopping_a_group_keeps_reading_the_rest_and_shows_another(tmp_path):
    b = two_groups(tmp_path)
    assert b.stop_group("-1002") == {"ok": True}
    assert [(g["group"], g["viewing"]) for g in b.state()["groups"]] == [("-1001", True)] and set(b._gs) == {"-1001"}


def test_no_more_than_the_most_groups(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "MAX_GROUPS", 2)
    b = two_groups(tmp_path)
    assert b.add_group(-1003, "Third") == {"ok": False, "error": app_module.MAX_GROUPS_ERROR}
    assert len(b.state()["groups"]) == 2


def test_auto_trade_copies_every_group_but_the_same_trade_only_once(tmp_path):
    b = two_groups(tmp_path)
    link = trading(b)
    post(b, "-1001", 1, BUY)
    post(b, "-1002", 7, BUY.replace("2645-2650", "2646-2651"))  # the same trade, from the other group
    b._auto_place_once()
    b._auto_place_once()
    assert [o[4] for o in link.orders] == ["Gold Signals #1 TP1"]
    last = b.state()["auto_place"]["last"]
    assert last["ok"] is False and last["group"] == "-1002"
    assert last["text"] == "Second Group: Signal #7 not placed: Group -1001 posted the same trade and it's already placed."

    post(b, "-1002", 8, SELL)  # another trade: placed
    b._auto_place_once()
    assert len(link.orders) == 2 and link.orders[1][0] == "sell"


def test_a_group_with_its_auto_trade_off_is_not_copied(tmp_path):
    b = two_groups(tmp_path)
    link = trading(b)
    assert b.set_group_auto("-1002", False) == {"ok": True}
    assert [g["auto"] for g in b.state()["groups"]] == [True, False]
    post(b, "-1002", 7, BUY)
    b._auto_place_once()
    assert link.orders == []
    post(b, "-1001", 1, SELL)
    b._auto_place_once()
    assert len(link.orders) == 1


def test_trades_marks_every_order_with_its_group_and_scores_each_group(tmp_path):
    b = two_groups(tmp_path)
    link = trading(b)
    results = {}
    link.trade_result = lambda ticket: results.get(ticket)
    post(b, "-1001", 1, BUY)
    post(b, "-1002", 7, SELL)
    b._auto_place_once()
    first, second = 880001, 880002
    results[first] = {"state": "closed", "profit": 12.5, "exit": "tp"}
    results[second] = {"state": "open", "profit": -3.0, "exit": None}

    t = b.trades()
    assert [(r["group_name"], r["signal_id"], r["direction"], r["auto"], r["state"], r["profit"], r["exit"]) for r in t["trades"]] == [
        ("Second Group", 7, "sell", True, "open", -3.0, None), ("Group -1001", 1, "buy", True, "closed", 12.5, "tp")]
    one, two = t["groups"]
    assert (one["name"], one["orders"], one["won"], one["lost"], one["win_pct"], one["profit"]) == ("Group -1001", 1, 1, 0, 100, 12.5)
    assert (two["orders"], two["open"], two["win_pct"], two["profit"], two["floating"]) == (1, 1, None, 0, -3.0)

    results.clear()  # MT5 forgot the closed trade (or is shut): its result was saved
    again = {r["ticket"]: r for r in b.trades()["trades"]}
    assert (again[first]["state"], again[first]["profit"]) == ("closed", 12.5) and again[second]["state"] == "unknown"


def test_a_new_signal_alerts_once_with_its_sound_and_its_group(tmp_path, quiet_sound):
    b = two_groups(tmp_path)
    post(b, "-1001", 1, SELL)
    assert quiet_sound == ["sell"]
    alerts = b.state()["alerts"]
    assert [(a["signal_id"], a["direction"], a["group"], a["group_name"], a["sl"], a["tps"]) for a in alerts] == [
        (1, "sell", "-1001", "Group -1001", 2656.0, [2636.0])]
    assert b.state()["alerts"] == []  # handed to the window once

    assert b.set_alert_sound(False) == {"ok": True} and b.state()["settings"]["alert_sound"] is False
    post(b, "-1002", 7, BUY)
    assert quiet_sound == ["sell"] and len(b.state()["alerts"]) == 1  # the card still shows, silently
    post(b, "-1002", 8, "good morning traders")
    assert b.state()["alerts"] == []  # chatter alerts nothing


def test_the_test_button_plays_the_sound_and_shows_a_sample_alert(tmp_path, quiet_sound):
    b, _ = live_bridge(tmp_path)
    assert b.state()["settings"]["alert_sound"] is True
    assert b.test_alert() == {"ok": True} and quiet_sound == ["buy"]
    (alert,) = b.state()["alerts"]
    assert alert["test"] is True and alert["group_name"] == "Test alert" and alert["signal_id"] is None


def test_the_chime_is_a_playable_wav_and_differs_for_buy_and_sell():
    import io
    import wave

    from goldsignals.desktop.sound import chime

    buy, sell = chime("buy"), chime("sell")
    assert buy != sell
    with wave.open(io.BytesIO(buy)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 44100) and 0.5 < w.getnframes() / 44100 < 1.2


def test_windows_own_sound_is_silenced_for_a_signal_only_while_the_apps_sound_is_on(conn):
    from goldsignals.desktop.notify import DesktopNotifier

    class Toaster:
        def __init__(self):
            self.loud, self.silent = [], []

        def show(self, title, lines, on_click):
            self.loud.append(title)

        def show_silent(self, title, lines, on_click):
            self.silent.append(title)

    on = [True]
    toaster = Toaster()
    n = DesktopNotifier(toaster, conn, quiet_signals=lambda: on[0])
    asyncio.run(n.send("BUY gold\n2645-2650", key="sig:1"))
    asyncio.run(n.send("Update\nclose now", key="fu:2"))
    on[0] = False
    asyncio.run(n.send("SELL gold\n2645-2650", key="sig:3"))
    assert toaster.silent == ["BUY gold"] and toaster.loud == ["Update", "SELL gold"]
