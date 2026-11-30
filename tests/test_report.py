import json
from datetime import timedelta

from conftest import T0
from goldsignals.db import add_review, label_review, save_message, save_parse
from goldsignals.models import Direction, FollowUp, FollowUpKind, Ignored, RawMessage, Signal, Unreadable
from goldsignals.report import coverage_report, export_labels

BUY = Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True)


def add(conn, mid, result, text="m"):
    save_message(conn, RawMessage(mid, T0 + timedelta(minutes=mid), text))
    save_parse(conn, mid, 0, result)


def test_coverage_counts_and_share(conn):
    for mid in (1, 2, 3):
        add(conn, mid, BUY)
    add(conn, 4, FollowUp((FollowUpKind.CLOSE,)))
    add(conn, 5, Unreadable("no rule matched"), text="buy gold above 2650 maybe")
    add(conn, 6, Ignored())
    add(conn, 7, Ignored())
    text = coverage_report(conn)
    assert "Signals: 3" in text and "Updates: 1" in text and "Unreadable: 1" in text
    assert "80%" in text
    assert "buy gold above 2650 maybe" in text


def test_coverage_reports_gaps(conn):
    for mid in (1, 2, 5):
        add(conn, mid, Ignored())
    assert "Possible deletions: 2" in coverage_report(conn)


def test_coverage_on_empty_database(conn):
    text = coverage_report(conn)
    assert "Messages: 0" in text and "Possible deletions: 0" in text


def test_export_labels_writes_jsonl(conn, tmp_path):
    for mid, label in [(1, "ignore"), (2, "signal")]:
        add(conn, mid, Unreadable("x"), text=f"message {mid} ✅")
        add_review(conn, mid)
        label_review(conn, mid, label)
    path = tmp_path / "labels.jsonl"
    assert export_labels(conn, path) == 2
    lines = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    assert lines == [{"text": "message 1 ✅", "label": "ignore"}, {"text": "message 2 ✅", "label": "signal"}]


def test_coverage_lists_chatter_that_contains_prices(conn):  # I4: what the reader ignored but might matter
    add(conn, 1, Ignored(), text="Target 2700 tomorrow")
    add(conn, 2, Ignored(), text="Good morning")
    text = coverage_report(conn)
    assert "Target 2700 tomorrow" in text and "Good morning" not in text
