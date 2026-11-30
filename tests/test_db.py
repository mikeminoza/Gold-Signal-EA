from datetime import timedelta

import pytest

from conftest import T0
from goldsignals.db import (
    add_review,
    current_text,
    get_setting,
    label_review,
    labelled_messages,
    last_message_id,
    latest_parse,
    mark_alert_sent,
    mark_deleted,
    next_review,
    open_signals,
    pending_review_count,
    save_link,
    save_message,
    save_parse,
    save_version,
    set_setting,
    signal_at,
)
from goldsignals.models import (
    Direction,
    FollowUp,
    FollowUpKind,
    Ignored,
    RawMessage,
    Signal,
    StoredSignal,
    Unreadable,
)

BUY = Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, tp_open=True)


def test_save_message_is_append_only(conn):
    assert save_message(conn, RawMessage(1, T0, "first")) is True
    assert save_message(conn, RawMessage(1, T0, "changed")) is False
    assert current_text(conn, 1) == "first"


def test_versions_increment_and_skip_identical_text(conn):
    save_message(conn, RawMessage(1, T0, "a"))
    assert save_version(conn, 1, "b", T0 + timedelta(minutes=1)) == 1
    assert save_version(conn, 1, "b", T0 + timedelta(minutes=2)) == 1
    assert current_text(conn, 1) == "b"


@pytest.mark.parametrize(
    "result",
    [
        Signal(Direction.SELL, 2655.0, 2660.0, 2668.0, (2650.0, 2645.0), True, False),
        FollowUp((FollowUpKind.MOVE_SL,), to_breakeven=True),
        FollowUp((FollowUpKind.TP_HIT,), pips=50.0, tp_index=1),
        Ignored(),
        Unreadable("x"),
    ],
)
def test_parse_round_trip_every_kind(conn, result):
    save_message(conn, RawMessage(1, T0, "m"))
    save_parse(conn, 1, 0, result)
    assert latest_parse(conn, 1) == result


def test_latest_parse_returns_highest_version(conn):
    save_message(conn, RawMessage(1, T0, "m"))
    save_parse(conn, 1, 0, Unreadable("first"))
    save_parse(conn, 1, 1, BUY)
    assert latest_parse(conn, 1) == BUY
    assert latest_parse(conn, 2) is None


def test_signal_at_returns_stored_signal_with_utc_date(conn):
    save_message(conn, RawMessage(7, T0, "s"))
    save_parse(conn, 7, 0, BUY)
    assert signal_at(conn, 7) == StoredSignal(7, T0, BUY, closed=False)
    save_message(conn, RawMessage(8, T0, "hello"))
    save_parse(conn, 8, 0, Ignored())
    assert signal_at(conn, 8) is None


def test_open_signals_excludes_closed_and_old(conn):
    for mid, mins in [(1, 0), (2, 10), (3, 20)]:
        save_message(conn, RawMessage(mid, T0 + timedelta(minutes=mins), "s"))
        save_parse(conn, mid, 0, BUY)
    save_message(conn, RawMessage(4, T0 + timedelta(minutes=30), "close"))
    save_parse(conn, 4, 0, FollowUp((FollowUpKind.CLOSE,)))
    save_link(conn, 4, 3)
    got = open_signals(conn, before=T0 + timedelta(minutes=40), within=timedelta(minutes=35))
    assert [s.message_id for s in got] == [2]  # 3 closed, 1 outside window
    assert signal_at(conn, 3).closed is True


def test_review_queue_flow(conn):
    save_message(conn, RawMessage(5, T0, "buy maybe"))
    save_message(conn, RawMessage(6, T0, "sl moved?"))
    add_review(conn, 5)
    add_review(conn, 6)
    assert next_review(conn) == (5, "buy maybe")
    label_review(conn, 5, "ignore")
    assert pending_review_count(conn) == 1
    assert next_review(conn) == (6, "sl moved?")
    assert labelled_messages(conn) == [("buy maybe", "ignore")]


def test_bad_label_rejected(conn):
    save_message(conn, RawMessage(5, T0, "x"))
    add_review(conn, 5)
    with pytest.raises(ValueError):
        label_review(conn, 5, "maybe")


def test_mark_alert_sent_once(conn):
    assert mark_alert_sent(conn, "sig:1") is True
    assert mark_alert_sent(conn, "sig:1") is False


def test_settings_round_trip(conn):
    assert get_setting(conn, "risk_pct") is None
    set_setting(conn, "risk_pct", "0.5")
    set_setting(conn, "risk_pct", "0.7")
    assert get_setting(conn, "risk_pct") == "0.7"


def test_last_message_id_and_mark_deleted(conn):
    assert last_message_id(conn) is None
    save_message(conn, RawMessage(1, T0, "a"))
    save_message(conn, RawMessage(3, T0, "b"))
    assert last_message_id(conn) == 3
    assert mark_deleted(conn, [1, 99], T0) == [1]


def test_shared_connection_works_from_another_thread(tmp_path):  # the desktop window calls in from its own threads
    import threading

    from goldsignals.db import connect

    conn = connect(tmp_path / "gold.db", shared=True)
    save_message(conn, RawMessage(1, T0, "a"))
    errors = []
    t = threading.Thread(target=lambda: errors.append(None) if current_text(conn, 1) == "a" else errors.append("bad"))
    t.start()
    t.join()
    assert errors == [None]
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
