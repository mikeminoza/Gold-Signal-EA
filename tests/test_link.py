from datetime import timedelta

from conftest import T0
from goldsignals.db import save_link, save_message, save_parse
from goldsignals.link import link_followup
from goldsignals.models import Direction, FollowUp, FollowUpKind, Ignored, RawMessage, Signal

BUY = Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True)


def add_signal(conn, mid, minutes):
    save_message(conn, RawMessage(mid, T0 + timedelta(minutes=minutes), "signal"))
    save_parse(conn, mid, 0, BUY)


def close(conn, mid, minutes, signal_id):
    save_message(conn, RawMessage(mid, T0 + timedelta(minutes=minutes), "close"))
    save_parse(conn, mid, 0, FollowUp((FollowUpKind.CLOSE,)))
    save_link(conn, mid, signal_id)


def test_reply_wins_over_newer_open_signal(conn):
    add_signal(conn, 1, 0)
    add_signal(conn, 2, 10)
    msg = RawMessage(3, T0 + timedelta(minutes=20), "move sl to be", reply_to=1)
    assert link_followup(conn, msg).message_id == 1


def test_no_reply_uses_newest_open_signal(conn):
    add_signal(conn, 1, 0)
    add_signal(conn, 2, 10)
    msg = RawMessage(3, T0 + timedelta(minutes=20), "tp hit")
    assert link_followup(conn, msg).message_id == 2


def test_closed_signals_are_skipped(conn):
    add_signal(conn, 1, 0)
    add_signal(conn, 2, 10)
    close(conn, 3, 15, signal_id=2)
    msg = RawMessage(4, T0 + timedelta(minutes=20), "tp hit")
    assert link_followup(conn, msg).message_id == 1


def test_signal_older_than_window_not_linked(conn):
    add_signal(conn, 1, 0)
    msg = RawMessage(2, T0 + timedelta(hours=49), "close now")
    assert link_followup(conn, msg) is None


def test_reply_to_non_signal_falls_back_to_open_signal(conn):
    add_signal(conn, 1, 0)
    save_message(conn, RawMessage(2, T0 + timedelta(minutes=5), "good luck"))
    save_parse(conn, 2, 0, Ignored())
    msg = RawMessage(3, T0 + timedelta(minutes=10), "tp hit", reply_to=2)
    assert link_followup(conn, msg).message_id == 1


def test_same_second_signal_is_linked(conn):  # preview finding: follow-up in the same second as its signal
    add_signal(conn, 1, -5)
    add_signal(conn, 2, 0)
    msg = RawMessage(3, T0, "tp hit")
    assert link_followup(conn, msg).message_id == 2
