from datetime import timedelta

from conftest import T0
from goldsignals.alerts import (
    format_ai_waiting_alert,
    format_check_alert,
    format_deleted_alert,
    format_edit_alert,
    format_followup_alert,
    format_signal_alert,
)
from goldsignals.models import Direction, FollowUp, FollowUpKind, Signal, StoredSignal
from goldsignals.risk import lot_size

BUY = Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True)
STORED = StoredSignal(1, T0, BUY, closed=False)


def test_signal_alert_content():
    text = format_signal_alert(BUY, lot_size(1000, 1.0, 2645.0, 2650.0, 2640.0))
    for part in ["BUY", "2645.00 – 2650.00", "SL 2640.00", "TP Open", "0.01 lots", "$10.00 (1.0%)"]:
        assert part in text


def test_signal_alert_lists_numeric_tps():
    s = Signal(Direction.SELL, 2655.0, 2660.0, 2668.0, (2650.0, 2645.0), True, True)
    text = format_signal_alert(s, None)
    assert "SELL" in text and "TP 2650.00, 2645.00, Open" in text


def test_signal_alert_over_limit_warns():
    s = Signal(Direction.BUY, 2645.0, 2650.0, 2635.0, (), True, True)
    text = format_signal_alert(s, lot_size(1000, 1.0, 2645.0, 2650.0, 2635.0))
    assert "over your 1.0% limit" in text


def test_signal_alert_without_balance_asks_for_it():
    assert "/balance" in format_signal_alert(BUY, None)


def test_late_marker():
    text = format_signal_alert(BUY, None, late_by=timedelta(minutes=125))
    assert "Late" in text and "2 h 5 min" in text


def test_on_time_alert_has_no_late_marker():
    assert "Late" not in format_signal_alert(BUY, None)


def test_followup_alert_names_signal_and_action():
    f = FollowUp((FollowUpKind.PARTIAL_CLOSE, FollowUpKind.MOVE_SL), to_breakeven=True)
    text = format_followup_alert(f, STORED)
    for part in ["2645.00", "Close half", "breakeven"]:
        assert part in text


def test_followup_alert_unlinked_says_so():
    assert "couldn't match" in format_followup_alert(FollowUp((FollowUpKind.CLOSE,)), None)


def test_edit_alert_shows_old_and_new_sl():
    new = Signal(Direction.BUY, 2645.0, 2650.0, 2638.0, (), True, True)
    text = format_edit_alert(BUY, new)
    assert "2640.00" in text and "2638.00" in text


def test_deleted_alert():
    text = format_deleted_alert(STORED)
    assert "deleted" in text and "2645.00" in text


def test_check_alert_quotes_the_message_and_the_reason():
    text = format_check_alert("buy maybe", "Gemini read a signal, but it has no SL")
    assert "buy maybe" in text and "it has no SL" in text and "Messages" in text


def test_check_alert_truncates_long_group_text():  # I1: Telegram rejects messages over 4096 characters
    text = format_check_alert("buy " + "x" * 5000, "Gemini read a signal, but it has no SL")
    assert len(text) < 4000 and "…" in text


def test_waiting_alert_says_why():
    assert "limit is used up" in format_ai_waiting_alert("Gemini's limit is used up for now")


def test_edit_alert_says_when_the_signal_was_posted():  # M2
    new = Signal(Direction.BUY, 2645.0, 2650.0, 2638.0, (), True, True)
    assert "posted" in format_edit_alert(BUY, new, posted_at=T0)
