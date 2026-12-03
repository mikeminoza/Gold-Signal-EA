import lzma
import struct
from datetime import UTC, date, datetime, timedelta

import pytest
from goldsignals.db import connect, save_message, save_parse
from goldsignals.desktop.earesults import EaResults, needed_to_break_even
from goldsignals.models import Direction, RawMessage, Signal
from goldsignals.prices import day_path

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)  # a Friday
MON, TUE = date(2026, 11, 16), date(2026, 11, 17)


def save_day(cache, day: date, bars):
    """bars: (minutes after midnight UTC, open, high, low, close)."""
    rows = [(m * 60, round(o * 1000), round(c * 1000), round(lo * 1000), round(h * 1000), 1.0) for m, o, h, lo, c in bars]
    cache.mkdir(parents=True, exist_ok=True)
    data = b"".join(struct.pack(">5if", *row) for row in rows)
    day_path(cache, day).write_bytes(lzma.compress(data, format=lzma.FORMAT_ALONE))


def at(d: date, hh: int, mm: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=UTC)


def stamp(t: datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M")


def signal(t: datetime, direction: str, entry: float, sl: float, tf="M30", kind="RBR", pattern="rejection wick") -> dict:
    return {"event": "signal", "id": int(t.timestamp()), "time_utc": stamp(t), "direction": direction,
            "entry": f"{entry:.2f}", "sl": f"{sl:.2f}", "zone_tf": tf, "zone_kind": kind, "zone_lo": "95.00",
            "zone_hi": "99.00", "pattern": pattern, "structure": "bullish" if direction == "buy" else "bearish"}


def result(t: datetime, ended: datetime, usd: float, outcome: str) -> dict:
    return {"event": "result", "id": int(t.timestamp()), "time_utc": stamp(ended), "result_usd": f"{usd:.2f}",
            "best_usd": "20.00", "worst_usd": "-3.00", "outcome": outcome}


# The EA's replay: an old loser, a buy the group also called, a buy against the group's sell, a sell that banked half,
# and one still running.
OLD, A, B, C, D = (at(date(2026, 10, 5), 13), at(MON, 8, 30), at(TUE, 8, 20), at(date(2026, 11, 18), 13),
                   at(date(2026, 11, 19), 14))
LOG = [
    signal(OLD, "buy", 100, 88, tf="H4"), result(OLD, OLD + timedelta(minutes=40), -12, "sl_hit"),
    signal(A, "buy", 100, 88), result(A, A + timedelta(minutes=50), -12, "sl_hit"),
    signal(B, "buy", 100, 88, pattern="bullish engulfing"), result(B, B + timedelta(hours=2), 18.5, "target"),
    signal(C, "sell", 100, 112, kind="SBR"), result(C, C + timedelta(hours=1), 6, "entry_after_half"),
    signal(D, "sell", 100, 112, kind="DBD"),
]


@pytest.fixture
def group(tmp_path):
    """The group's database (a buy on Monday, a sell on Tuesday) and saved prices for those days."""
    db = tmp_path / "gold.db"
    conn = connect(db)
    for mid, posted, s in [(2, at(MON, 8), Signal(Direction.BUY, 96.0, 100.0, 94.0, (110.0,), False, True)),
                           (3, at(TUE, 8), Signal(Direction.SELL, 100.0, 104.0, 106.0, (), True, True))]:
        save_message(conn, RawMessage(mid, posted, "Gold signal"))
        save_parse(conn, mid, 0, s)
    conn.close()
    cache = tmp_path / "prices"
    for d in (MON, TUE):
        save_day(cache, d, [(480, 100, 100.1, 99.9, 100), (481, 100, 101, 99, 100.5)])
    return db, cache


class Calls:
    """Stand-ins for the replay and the group's grading that record what they were given."""

    def __init__(self, log=LOG):
        self.log, self.replays, self.grades = log, [], []

    def replay(self, m1, start):
        self.replays.append((m1, start))
        return self.log

    def grade(self, m1, calls):
        self.grades.append(calls)
        first = calls[0]  # the group's Monday buy: in at 100.3, closed at +$12.5
        return [{"event": "signal", "id": first[1], "entry": "100.30"},
                {"event": "result", "id": first[1], "result_usd": "12.50"}]


def ea_results(db, cache, calls=None, download=lambda url: b"", **kw):
    calls = calls or Calls()
    r = EaResults(lambda: db, lambda: cache, download=download, pause=0, now=lambda: NOW, spawn=lambda job: job(),
                  replay=calls.replay, grade_calls=calls.grade, **kw)
    return r, calls


def test_every_ea_signal_is_shown_with_how_it_ended(group):
    r, _ = ea_results(*group)
    r.refresh()
    out = r.get()
    assert out["state"] == "ready" and not out["running"] and out["warning"] is None and out["since"] == "2026-11-16"
    t = out["totals"]
    assert (t["signals"], t["traded"], t["won"], t["lost"], t["win_rate"], t["pips"]) == (5, 4, 2, 2, 50, 5)
    assert out["needed"] == 49  # wins average 1.02x the risk, losses 1x
    assert dict(out["outcomes"]) == {"SL hit": 2, "Hit the +$25 target": 1, "Half at +$12, rest at entry": 1,
                                     "Still running": 1}
    running, sold, against, same, old = out["signals"]  # newest first
    assert running["pips"] is None and not running["counted"] and running["zone"] == "Drop-base-drop"
    assert sold["pips"] == 60 and sold["r"] == 0.5 and sold["zone"] == "Support turned resistance"
    assert against["opposite"] and against["group_id"] is None and against["pips"] == 185
    assert same["group_id"] == 2 and not same["opposite"] and same["r"] == -1.0
    assert (old["best_pips"], old["worst_pips"]) == (200, -30)
    assert [m["month"] for m in out["months"]] == ["2026-10", "2026-11"]


def test_it_is_compared_with_the_group_on_the_same_exits(group):
    r, calls = ea_results(*group)
    r.refresh()
    g = r.get()["group"]
    assert (g["signals"], g["same"], g["caught_pct"], g["same_pct"], g["opposite"]) == (2, 1, 50, 20, 1)
    assert (g["same_exits"]["traded"], g["same_exits"]["won"], g["same_exits"]["pips"]) == (1, 1, 125)
    assert [(c[1], c[2], c[3]) for c in calls.grades[0]] == [("2", 1, 94.0), ("3", -1, 106.0)]


def test_breakdowns_split_the_signals(group):
    r, _ = ea_results(*group)
    r.refresh()
    splits = {s["title"]: [(x["name"], x["signals"], x["win_rate"]) for x in s["rows"]] for s in r.get()["splits"]}
    assert splits["Buy or sell"] == [("Buys", 3, 33), ("Sells", 2, 100)]
    assert splits["Zone timeframe"] == [("M30 zones", 4, 67), ("H4 zones", 1, 0)]
    assert splits["Trigger candle"] == [("Engulfing candle", 1, 100), ("Rejection wick", 4, 33)]


def test_the_replay_starts_at_the_groups_first_signal_with_six_weeks_before(group):
    r, calls = ea_results(*group)
    r.refresh()
    (m1, start), = calls.replays
    assert start == int(at(MON, 0).timestamp())
    assert m1[0][0] == int(at(MON, 8).timestamp())  # the first saved bar: earlier days had no prices


def test_periods_count_back_from_now(group):
    r, _ = ea_results(*group)
    r.refresh()
    assert r.get("30")["totals"]["signals"] == 4  # the 5 October signal is older than 30 days
    assert r.get("forever")["period"] == "all"


def test_it_replays_again_only_when_something_changed(group):
    db, cache = group
    asked = []
    r, calls = ea_results(db, cache, download=lambda url: asked.append(url) or b"")
    r.refresh()
    downloads = len(asked)
    assert downloads > 30  # six weeks before Monday, to yesterday
    r.refresh()
    assert len(calls.replays) == 1 and len(asked) == downloads  # nothing new: the last run is kept
    conn = connect(db)
    save_message(conn, RawMessage(4, at(date(2026, 11, 19), 9), "Gold signal"))
    save_parse(conn, 4, 0, Signal(Direction.BUY, 96.0, 100.0, 94.0, (), True, True))
    conn.close()
    r.refresh()
    assert len(calls.replays) == 2  # the group posted again


def test_without_the_group_it_replays_the_last_year(tmp_path):
    cache = tmp_path / "prices"
    save_day(cache, date(2026, 11, 2), [(780, 100, 100.1, 99.9, 100)])
    calls = Calls(log=[])
    r, _ = ea_results(None, cache, calls=calls)
    r.refresh()
    out = r.get()
    assert out["state"] == "empty" and out["group"] is None
    assert calls.replays[0][1] == int(at(date(2025, 11, 20), 0).timestamp()) and not calls.grades


def test_a_failed_download_still_replays_the_saved_days(group):
    def offline(url):
        raise OSError("no internet")

    r, calls = ea_results(*group, download=offline)
    r.refresh()
    out = r.get()
    assert out["state"] == "ready" and "Couldn't download" in out["warning"] and len(calls.replays) == 1


def test_a_crash_is_reported(group):
    def broken(m1, start):
        raise RuntimeError("boom")

    db, cache = group
    r = EaResults(lambda: db, lambda: cache, download=lambda url: b"", pause=0, now=lambda: NOW,
                  spawn=lambda job: job(), replay=broken)
    assert r.get()["state"] == "none"
    r.refresh()
    out = r.get()
    assert out["state"] == "error" and "log" in out["error"]


def test_the_real_replay_runs_on_saved_prices(group):
    """No stand-ins: quiet prices give the EA nothing to trade."""
    db, cache = group
    r = EaResults(lambda: db, lambda: cache, download=lambda url: b"", pause=0, now=lambda: NOW,
                  spawn=lambda job: job())
    r.refresh()
    out = r.get()
    assert out["state"] == "empty" and out["error"] is None and out["group"]["signals"] == 2


def test_break_even_needs_wins_and_losses():
    rows = [{"counted": True, "r": 1.5}, {"counted": True, "r": -1.0}, {"counted": False, "r": None}]
    assert needed_to_break_even(rows) == 40
    assert needed_to_break_even(rows[:1]) is None
