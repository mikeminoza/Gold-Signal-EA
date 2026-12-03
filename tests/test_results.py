import lzma
import struct
from datetime import UTC, date, datetime, timedelta

import pytest
from goldsignals.db import connect, save_message, save_parse
from goldsignals.desktop.results import Results, tally
from goldsignals.models import Direction, RawMessage, Signal
from goldsignals.prices import SavedPrices, day_path, fetch_day, missing_days, read_day

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)  # a Friday


def bi5(rows) -> bytes:
    data = b"".join(struct.pack(">5if", *row) for row in rows)
    return lzma.compress(data, format=lzma.FORMAT_ALONE)


def save_day(cache, day: date, bars):
    """bars: (minutes after midnight UTC, open, high, low, close)."""
    rows = [(m * 60, round(o * 1000), round(c * 1000), round(lo * 1000), round(h * 1000), 1.0) for m, o, h, lo, c in bars]
    cache.mkdir(parents=True, exist_ok=True)
    day_path(cache, day).write_bytes(bi5(rows))


# ----- saved price days ------------------------------------------------------------------------

def test_missing_days_skip_saturdays_and_saved_days(tmp_path):
    fri, sun = date(2025, 11, 28), date(2025, 11, 30)
    assert missing_days(fri, sun, tmp_path) == [fri, sun]
    fetch_day(fri, tmp_path, download=lambda url: b"")
    assert missing_days(fri, sun, tmp_path) == [sun]
    assert not list(tmp_path.glob("*.part"))  # written whole, then moved into place


def test_a_damaged_day_is_removed_so_it_downloads_again(tmp_path):
    day = date(2025, 11, 28)
    day_path(tmp_path, day).write_bytes(b"not a price file")
    assert read_day(day, tmp_path) == []
    assert missing_days(day, day, tmp_path) == [day]


def test_saved_prices_reads_a_few_days_at_a_time(tmp_path):
    fri, sun, mon = date(2025, 11, 28), date(2025, 11, 30), date(2025, 12, 1)
    for d in (fri, sun, mon):
        save_day(tmp_path, d, [(600, 100, 101, 99, 100.5)])
    saved = SavedPrices(tmp_path, keep=2)
    at = int(datetime(2025, 11, 28, 9, tzinfo=UTC).timestamp())
    bars = saved.around(at, 3)  # Friday to Monday, Saturday skipped
    assert len(bars) == 3 and bars[0][1] == 100.0
    assert len(saved._days) == 2  # only the two most recent days are kept


# ----- the Results screen ----------------------------------------------------------------------

def ts(d: date, minutes: int) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC) + timedelta(minutes=minutes)


OLD, MON, TUE, TODAY = date(2026, 10, 1), date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 20)


@pytest.fixture
def group(tmp_path):
    """Four signals: an old loser, a TP1/TP2 winner, a TP-open signal that reaches 2x its risk then falls to its SL,
    and one posted today (no prices yet)."""
    db = tmp_path / "gold.db"
    conn = connect(db)
    signals = [
        (1, ts(OLD, 480), Signal(Direction.BUY, 96.0, 100.0, 94.0, (110.0, 115.0), False, True)),
        (2, ts(MON, 480), Signal(Direction.BUY, 96.0, 100.0, 94.0, (110.0, 115.0), False, True)),
        (3, ts(TUE, 480), Signal(Direction.BUY, 90.0, 100.0, 88.0, (), True, True)),
        (4, ts(TODAY, 540), Signal(Direction.SELL, 100.0, 104.0, 106.0, (), True, True)),
    ]
    for mid, at, s in signals:
        save_message(conn, RawMessage(mid, at, "Gold signal"))
        save_parse(conn, mid, 0, s)
    conn.close()
    cache = tmp_path / "prices"
    save_day(cache, OLD, [(480, 100, 100.1, 99.9, 100), (481, 100, 100.1, 93, 93.5)])  # straight to the SL
    save_day(cache, MON, [(480, 100, 100.1, 99.9, 100), (481, 100, 116, 100, 115.5)])  # TP1 and TP2
    save_day(cache, TUE, [(480, 100, 100.1, 99.9, 100), (481, 100, 126, 100, 125), (482, 125, 125, 87, 87.5)])
    return db, cache


def results(db, cache, download=lambda url: b"", **kw):
    return Results(lambda: db, lambda: cache, download=download, pause=0, now=lambda: NOW, spawn=lambda job: job(), **kw)


def test_every_signal_is_graded_and_summed(group):
    r = results(*group)
    r.refresh()
    out = r.get("all", "market", "fixed")
    assert out["state"] == "ready" and not out["running"] and out["warning"] is None
    t = out["totals"]
    assert (t["signals"], t["traded"], t["won"], t["lost"], t["win_rate"]) == (4, 3, 2, 1, 67)
    assert [s["id"] for s in out["signals"]] == [4, 3, 2, 1]  # newest first
    today, open_tp, both_tps, old = out["signals"]
    assert today["outcome"].startswith("Too recent") and today["pips"] is None and not today["counted"]
    assert open_tp["outcome"] == "Hit the 2× target" and open_tp["r"] == pytest.approx(1.5)
    assert both_tps["outcome"] == "TP2 hit" and old["outcome"] == "SL hit" and old["r"] == pytest.approx(-1.0)
    assert out["with_tps"]["signals"] == 2 and out["tp_open"]["signals"] == 2


def test_tp_open_signals_can_follow_only_their_messages(group):
    r = results(*group)
    r.refresh()
    fixed, theirs = r.get("all", "market", "fixed"), r.get("all", "market", "theirs")
    assert theirs["signals"][1]["outcome"] == "SL hit"  # no message came, so the 2x move wasn't taken
    assert fixed["tp_open_other"] == theirs["tp_open"] and theirs["tp_open_other"] == fixed["tp_open"]
    assert fixed["with_tps"] == theirs["with_tps"]  # signals with TPs are the same either way


def test_periods_count_back_from_now(group):
    r = results(*group)
    r.refresh()
    assert r.get("30")["totals"]["signals"] == 3  # the 1 October signal is older than 30 days
    assert r.get("90")["totals"]["signals"] == 4
    assert [m["month"] for m in r.get("all")["months"]] == ["2026-10", "2026-11"]


def test_only_missing_days_are_downloaded(group):
    db, cache = group
    asked = []
    expected = len(missing_days(OLD - timedelta(days=1), TODAY - timedelta(days=1), cache))
    r = results(db, cache, download=lambda url: asked.append(url) or b"")
    r.refresh()
    assert len(asked) == expected and not any("/2026/10/20/" in u for u in asked)  # today (20 Nov) isn't asked
    r.refresh()
    assert len(asked) == expected  # saved now


def test_a_failed_download_still_shows_the_saved_days(group):
    def offline(url):
        raise OSError("no internet")

    r = results(*group, download=offline)
    r.refresh()
    out = r.get()
    assert out["state"] == "ready" and "Couldn't download" in out["warning"]
    assert out["totals"]["traded"] == 3  # the saved days still grade


def test_states_before_the_results_are_ready(tmp_path):
    started = []
    r = Results(lambda: tmp_path / "gold.db", lambda: tmp_path, spawn=started.append)
    assert r.get()["state"] == "none"
    r.refresh()
    r.refresh()  # already working: not started twice
    out = r.get()
    assert len(started) == 1 and out["state"] == "loading" and out["running"] and out["progress"]
    started[0]()  # no database yet: the group isn't connected
    assert r.get()["state"] == "no_group"


def test_a_crash_is_reported(tmp_path):
    def broken():
        raise RuntimeError("boom")

    r = Results(broken, lambda: tmp_path, spawn=lambda job: job())
    r.refresh()
    out = r.get()
    assert out["state"] == "error" and "log" in out["error"] and not out["running"]


def test_unknown_choices_fall_back_to_the_defaults(group):
    r = results(*group)
    r.refresh()
    out = r.get("forever", "sometime", "maybe")
    assert (out["period"], out["entry"], out["no_tp"]) == ("all", "market", "fixed")


def test_tally_counts_streaks_and_drops():
    rows = [{"counted": True, "pips": p, "r": p / 100} for p in (100, -50, -50, -50, 200)] + [{"counted": False, "pips": None, "r": None}]
    t = tally(rows)
    assert (t["signals"], t["traded"], t["won"], t["lost"], t["win_rate"]) == (6, 5, 2, 3, 40)
    assert (t["pips"], t["streak"], t["drawdown"], t["r"]) == (150, 3, 150, 1.5)


def test_downloads_take_turns(tmp_path):
    """Results and the EA page share the saved days: the second download waits for the first."""
    import threading

    from goldsignals.desktop import results as module

    said = []
    day = date(2025, 11, 28)
    module._downloading.acquire()
    t = threading.Thread(target=lambda: said.append(
        module.download_missing(day, day, tmp_path, lambda url: b"", said.append, 0)))
    t.start()
    t.join(0.2)
    assert t.is_alive() and said == ["Waiting for the gold prices already downloading…"]
    module._downloading.release()
    t.join(2)
    assert said[-1] == 0 and missing_days(day, day, tmp_path) == []
