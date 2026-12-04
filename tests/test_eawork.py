from datetime import UTC, date, datetime

from goldsignals.db import connect, save_message, save_parse
from goldsignals.desktop.eawork import SetupWorker
from goldsignals.models import Direction, RawMessage, Signal
from test_easetup import A_BARS, B_BARS
from test_results import save_day

NOW = datetime(2026, 11, 20, 12, tzinfo=UTC)
TUE, WED = date(2026, 11, 17), date(2026, 11, 18)


def group_db(tmp_path):
    db = tmp_path / "gold.db"
    conn = connect(db)
    for mid, day in ((1, TUE), (2, WED)):  # Task 1's signals A and B, posted at 10:00 UTC
        save_message(conn, RawMessage(mid, datetime(day.year, day.month, day.day, 10, tzinfo=UTC), "Gold buy now @ 98-100"))
        save_parse(conn, mid, 0, Signal(Direction.BUY, 98.0, 100.0, 96.0, (), True, True))
    conn.close()
    cache = tmp_path / "prices"
    save_day(cache, TUE, [(600 + i, *b) for i, b in enumerate(A_BARS)])
    save_day(cache, WED, [(600 + i, *b) for i, b in enumerate(B_BARS)])
    return db, cache


def worker(cache, saved, download=lambda url: b"", spawn=lambda job: job(), min_signals=2):
    return SetupWorker(lambda: cache, saved.append, download=download, pause=0, now=lambda: NOW, spawn=spawn,
                       min_signals=min_signals)


def test_add_works_out_the_setup_and_saves_it(tmp_path):
    db, cache = group_db(tmp_path)
    saved = []
    w = worker(cache, saved)
    assert w.start("-1001", "Gold VIP Signals", db, adding=True) == {"ok": True}
    row = saved[0]
    assert (row["group"], row["name"], row["adding"], row["signals"]) == ("-1001", "Gold VIP Signals", True, 2)
    assert row["setup"] == {"entry": "market", "exits": "half"} and [x["pips"] for x in row["ways"]] == [60, 40, 96, 96, 60, 96]
    assert row["check"] is None and row["warning"] is None  # under 50 signals the group check can't tell
    assert w.progress() == {"group": "-1001", "running": False, "progress": None, "error": None}


def test_too_few_signals_saves_nothing_and_says_how_many(tmp_path):
    db, cache = group_db(tmp_path)
    saved = []
    w = worker(cache, saved, min_signals=3)
    w.start("-1001", "Gold VIP Signals", db, adding=True)
    assert saved == [] and w.progress()["error"] == "Needs 3 signals, has 2."


def test_no_internet_still_works_out_the_setup_and_says_so(tmp_path):
    def offline(url):
        raise OSError("no internet")

    db, cache = group_db(tmp_path)
    saved = []
    worker(cache, saved, download=offline).start("-1001", "Gold VIP Signals", db, adding=False)
    assert [x["pips"] for x in saved[0]["ways"]] == [60, 40, 96, 96, 60, 96]
    assert saved[0]["warning"].startswith("Couldn't download 2 days of gold prices")


def test_a_second_start_while_one_runs_is_refused(tmp_path):
    db, cache = group_db(tmp_path)
    w = worker(cache, [], spawn=lambda job: None)  # never finishes
    w.start("-1001", "Gold VIP Signals", db, adding=True)
    r = w.start("-1002", "Other Group", db, adding=True)
    assert r == {"ok": False, "error": "Already working out a setup for Gold VIP Signals: wait for it to finish."}
