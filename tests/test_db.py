from datetime import timedelta

import pytest

from conftest import T0
from goldsignals.db import (
    ai_queue,
    ai_waiting,
    current_text,
    example_readings,
    get_setting,
    is_example,
    is_queued,
    labelled_messages,
    last_message_id,
    latest_parse,
    mark_alert_sent,
    mark_deleted,
    needs_a_look,
    open_signals,
    parse_before,
    parse_source,
    queue_for_ai,
    save_link,
    save_message,
    save_parse,
    save_version,
    set_example,
    set_setting,
    signal_at,
    stored_message,
    unqueue_ai,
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


def test_gemini_queue_flow(conn):
    save_message(conn, RawMessage(6, T0 + timedelta(minutes=1), "sl moved?"))
    save_message(conn, RawMessage(5, T0, "buy maybe"))
    queue_for_ai(conn, 6, 0, "no internet", T0)
    queue_for_ai(conn, 5, 0, "Gemini isn't set up", T0 + timedelta(minutes=1))
    assert ai_queue(conn) == [(5, 0), (6, 0)]  # oldest message first
    assert ai_waiting(conn) == (2, "Gemini isn't set up") and is_queued(conn, 5)  # the latest try's reason
    queue_for_ai(conn, 6, 0, "no internet", T0 + timedelta(minutes=2))
    assert ai_waiting(conn)[1] == "no internet"
    queue_for_ai(conn, 5, 1, "limit used up", T0 + timedelta(minutes=3))  # an edit waits instead of the old version
    assert ai_queue(conn)[0] == (5, 1) and ai_waiting(conn)[1] == "limit used up"
    unqueue_ai(conn, 5)
    unqueue_ai(conn, 6)
    assert ai_waiting(conn) == (0, None) and not is_queued(conn, 5)


def test_parse_source_follows_the_latest_version(conn):
    save_message(conn, RawMessage(5, T0, "buy maybe"))
    save_parse(conn, 5, 0, Unreadable("no rule matched"))
    assert parse_source(conn, 5) == "rules"
    save_parse(conn, 5, 0, Ignored(), "ai")
    assert parse_source(conn, 5) == "ai"
    save_parse(conn, 5, 1, Ignored(), "manual")
    assert parse_source(conn, 5) == "manual" and parse_before(conn, 5, 1) == Ignored()
    save_parse(conn, 5, 1, Ignored())  # read by the rules again: no source row left behind
    assert parse_source(conn, 5) == "rules"
    with pytest.raises(ValueError):
        save_parse(conn, 5, 1, Ignored(), "guess")


def test_needs_a_look_lists_gemini_readings_that_dont_add_up(conn):
    save_message(conn, RawMessage(5, T0, "buy 4180 sl 4190"))
    save_parse(conn, 5, 0, Unreadable("Gemini read a signal, but SL is not below the entry for a buy"), "ai")
    save_message(conn, RawMessage(6, T0, "buy maybe"))
    save_parse(conn, 6, 0, Unreadable("no rule matched"))  # the rules' own: old history, not flagged
    assert needs_a_look(conn, T0 - timedelta(days=1)) == [5]
    assert needs_a_look(conn, T0 + timedelta(minutes=1)) == []
    save_parse(conn, 5, 0, BUY, "manual")  # fixed by hand
    assert needs_a_look(conn, T0 - timedelta(days=1)) == []


def test_examples_with_their_readings(conn):
    save_message(conn, RawMessage(5, T0, "gold buy 2645-2650 sl 2640"))
    save_parse(conn, 5, 0, BUY, "manual")
    save_message(conn, RawMessage(6, T0, "hmm"))
    save_parse(conn, 6, 0, Unreadable("no rule matched"))
    set_example(conn, 5, True, T0)
    set_example(conn, 6, True, T0)  # no clear reading: never shown to Gemini
    assert is_example(conn, 5) and example_readings(conn) == [("gold buy 2645-2650 sl 2640", BUY)]
    assert labelled_messages(conn) == [("gold buy 2645-2650 sl 2640", "signal")]
    set_example(conn, 5, False, T0)
    assert not is_example(conn, 5) and example_readings(conn) == []


def test_stored_message_has_the_current_text(conn):
    save_message(conn, RawMessage(5, T0, "buy maybe", reply_to=4))
    save_version(conn, 5, "buy now", T0 + timedelta(minutes=1))
    msg = stored_message(conn, 5)
    assert (msg.text, msg.reply_to, msg.date) == ("buy now", 4, T0)
    mark_deleted(conn, [5], T0)
    assert stored_message(conn, 5) is None and stored_message(conn, 99) is None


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
