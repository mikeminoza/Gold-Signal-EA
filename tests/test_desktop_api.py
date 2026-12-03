from datetime import timedelta

from conftest import T0
from goldsignals.db import get_setting, labelled_messages, set_setting
from goldsignals.desktop.api import DesktopApi
from goldsignals.models import RawMessage

SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"
SELL_WIDE = "Gold sell now @ 2660-2655\nSL: 2675\nTP: Open"


def api_for(conn, settings, status=None):
    return DesktopApi(conn, settings, now=lambda: T0, status_source=(lambda: status) if status else None)


async def add(pipe, mid, text, minutes_ago=0, reply_to=None):
    await pipe.on_message(RawMessage(mid, T0 - timedelta(minutes=minutes_ago), text, reply_to=reply_to), alert=False)


async def test_state_lists_signals_newest_first_with_live_lot(conn, settings, pipe):
    await add(pipe, 1, SIG, minutes_ago=30)
    await add(pipe, 2, SELL_WIDE, minutes_ago=10)
    s = api_for(conn, settings).state()
    assert [x["id"] for x in s["signals"]] == [2, 1]
    buy = s["signals"][1]
    assert (buy["direction"], buy["entry_low"], buy["entry_high"], buy["sl"], buy["tp_open"]) == ("buy", 2645.0, 2650.0, 2640.0, True)
    assert buy["lot"] == {"lots": 0.01, "risk_amount": 10.0, "risk_pct": 1.0, "fits": True}
    assert s["signals"][0]["lot"]["fits"] is False  # $20 at 0.01 lots > 1% of $1,000


async def test_lot_follows_current_settings(conn, settings, pipe):
    await add(pipe, 1, SIG)
    api = api_for(conn, settings)
    assert api.set_balance(3000)["ok"] is True
    assert api.state()["signals"][0]["lot"]["lots"] == 0.03


async def test_no_balance_means_no_lot(conn, tmp_path, pipe):
    from goldsignals.config import Settings

    no_balance = Settings(api_id=1, api_hash="x", bot_token="", group=None, data_dir=tmp_path)
    await add(pipe, 1, SIG)
    assert DesktopApi(conn, no_balance, now=lambda: T0).state()["signals"][0]["lot"] is None


async def test_latest_update_and_status(conn, settings, pipe):
    await add(pipe, 1, SIG, minutes_ago=5)
    await add(pipe, 2, "Move SL to BE", minutes_ago=4, reply_to=1)
    sig = api_for(conn, settings).state()["signals"][0]
    assert sig["latest_update"]["text"] == "Move SL to breakeven"
    assert sig["status"] == "open"
    await add(pipe, 3, "Close now", minutes_ago=1, reply_to=1)
    assert api_for(conn, settings).state()["signals"][0]["status"] == "closed"


async def test_today_counts_since_local_midnight(conn, settings, pipe):
    await add(pipe, 1, SIG, minutes_ago=60 * 30)  # more than a day ago
    await add(pipe, 2, SIG, minutes_ago=5)
    await add(pipe, 3, "TP1 hit", minutes_ago=2, reply_to=2)
    today = api_for(conn, settings).state()["today"]
    assert (today["signals"], today["updates"]) == (1, 1)


async def test_new_badge_until_seen(conn, settings, pipe):
    await add(pipe, 1, SIG)
    api = api_for(conn, settings)
    api.note_new_signal(1)
    assert api.state()["signals"][0]["is_new"] is True
    api.mark_seen(1)
    assert api.state()["signals"][0]["is_new"] is False


async def test_signal_detail_has_updates_text_and_current_sl(conn, settings, pipe):
    await add(pipe, 1, SIG, minutes_ago=5)
    await add(pipe, 2, "Move SL to 2648", minutes_ago=4, reply_to=1)
    d = api_for(conn, settings).signal_detail(1)
    assert d["group_text"] == SIG
    assert [u["text"] for u in d["updates"]] == ["Move SL to 2648.00"]
    assert d["current_sl"] == {"value": 2648.0, "breakeven": False}
    assert api_for(conn, settings).signal_detail(99) is None


async def test_reviews_and_answer(conn, settings, pipe):
    await add(pipe, 5, "buy again if price comes back to 2650")
    api = api_for(conn, settings)
    assert api.state()["reviews_pending"] == 1
    assert [r["id"] for r in api.reviews()["pending"]] == [5]
    assert api.answer_review(5, "ignore") == {"ok": True, "left": 0}
    assert labelled_messages(conn) == [("buy again if price comes back to 2650", "ignore")]
    assert api.reviews()["answered"][0]["label"] == "ignore"
    assert api.answer_review(5, "maybe")["ok"] is False


def test_settings_validation(conn, settings):
    api = api_for(conn, settings)
    assert api.set_risk(0.5) == {"ok": True, "risk_pct": 0.5}
    assert api.set_risk(9)["ok"] is False and get_setting(conn, "risk_pct") == "0.5"
    assert api.set_balance(-5)["ok"] is False
    assert api.set_balance(float("inf"))["ok"] is False
    api.set_bring_to_front(True)
    assert api.state()["settings"] == {"risk_pct": 0.5, "balance": 1000.0, "bring_to_front": True, "max_lot": 0.1,
                                       "late_after_minutes": 5}


def test_status_comes_from_source(conn, settings):
    status = {"state": "reading", "detail": "Gold VIP", "group": "Gold VIP"}
    assert api_for(conn, settings, status=status).state()["status"] == status
    assert api_for(conn, settings).state()["status"]["state"] == "not_set_up"


async def test_i_didnt_take_it_and_undo(conn, settings, pipe):
    await add(pipe, 1, SIG, minutes_ago=5)
    api = api_for(conn, settings)
    assert api.state()["signals"][0]["not_taken"] is False
    assert api.set_taken(1, False) == {"ok": True, "not_taken": True}
    row = api.signal_detail(1)
    assert row["not_taken"] is True and row["check"] is None  # no live price check for it
    assert api.set_taken(1, True) == {"ok": True, "not_taken": False}
    assert api.state()["signals"][0]["not_taken"] is False
    assert api.set_taken(99, False)["ok"] is False


async def test_a_signal_placed_from_the_app_was_taken(conn, settings, pipe):
    from goldsignals.db import record_order

    await add(pipe, 1, SIG, minutes_ago=5)
    record_order(conn, 1, 777001, 0.01, 2647.5, 2640.0, None, T0)
    r = api_for(conn, settings).set_taken(1, False)
    assert r["ok"] is False and "#777001" in r["error"]


async def test_no_order_for_a_signal_not_taken(conn, settings, pipe):
    await add(pipe, 1, SIG, minutes_ago=1)
    api = api_for(conn, settings)
    api.set_taken(1, False)
    r = api.prepare_order(1)
    assert r["ok"] is False and "not taken" in r["error"]
