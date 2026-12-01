from datetime import UTC, datetime, timedelta

from conftest import T0
from goldsignals.db import save_message, save_parse
from goldsignals.eacompare import Call, compare_report, match, read_ea_log, read_group_calls
from goldsignals.models import Direction, RawMessage, Signal
from goldsignals.reader import parse_message

# Exactly what GoldZoneSignals.mq5 writes (header, a signal row, its result row)
LOG = (
    "event,id,time_utc,direction,entry,sl,zone_tf,zone_kind,zone_lo,zone_hi,pattern,structure,"
    "result_usd,best_usd,worst_usd,outcome\r\n"
    "signal,1795960800,2026-11-30 13:30,buy,4180.50,4168.50,H1,RBR,4170.10,4176.40,bullish engulfing,bullish,,,,\r\n"
    "result,1795960800,2026-11-30 14:05,,,,,,,,,,18.50,25.30,-3.10,target\r\n"
    "signal,1795968000,2026-11-30 15:30,sell,4200.00,4212.00,M30,SBR,4198.00,4203.00,rejection wick,bearish,,,,\r\n"
)

# The EA's signal text, as it sends it
EA_TEXT = (
    "Gold buy now @ 4180.50-4170.50\n\nSL: 4168.50\nTP: Open\n\n** entry slowly\n** manage your risk\n\n"
    "Why: H1 Rally-Base-Rally demand 4170.10-4176.40 retested, bullish engulfing on M15, H1 structure bullish.\n"
    "(EA signal, not from the group)"
)


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_reads_the_ea_log(tmp_path):
    path = tmp_path / "log.csv"
    path.write_bytes(LOG.encode())
    calls, results = read_ea_log(path)
    assert [(c.direction, c.entry) for c in calls] == [("buy", 4180.5), ("sell", 4200.0)]
    assert calls[0].at == datetime(2026, 11, 30, 13, 30, tzinfo=UTC)
    assert results["1795960800"]["outcome"] == "target" and "1795968000" not in results


def test_the_app_reads_the_ea_signal_text():
    signal = parse_message(EA_TEXT)
    assert isinstance(signal, Signal)
    assert signal.direction == Direction.BUY and signal.sl == 4168.5 and signal.tp_open
    assert (signal.entry_low, signal.entry_high) == (4170.5, 4180.5)


def test_group_calls_use_the_near_end_of_the_range(conn):
    save_message(conn, RawMessage(1, at(0), "buy"))
    save_parse(conn, 1, 0, Signal(Direction.BUY, 4170.0, 4180.0, 4168.0, (), True, True))
    save_message(conn, RawMessage(2, at(5), "sell"))
    save_parse(conn, 2, 0, Signal(Direction.SELL, 4190.0, 4200.0, 4202.0, (), True, True))
    assert [(c.direction, c.entry) for c in read_group_calls(conn)] == [("buy", 4180.0), ("sell", 4190.0)]


def test_match_is_one_to_one_same_direction_closest_first():
    ea = [Call(at(0), "buy", 1, "e1"), Call(at(10), "buy", 1, "e2"), Call(at(20), "sell", 1, "e3")]
    group = [Call(at(12), "buy", 1, "g1"), Call(at(21), "buy", 1, "g2"), Call(at(200), "sell", 1, "g3")]
    pairs = match(ea, group, timedelta(minutes=60))
    assert [(e.ref, g.ref) for e, g in pairs] == [("e1", "g2"), ("e2", "g1")]


def test_report_counts_matches_and_results(tmp_path):
    path = tmp_path / "log.csv"
    path.write_bytes(LOG.encode())
    calls, results = read_ea_log(path)
    group = [
        Call(datetime(2026, 11, 30, 13, 45, tzinfo=UTC), "buy", 4181.0, "g1"),
        Call(datetime(2026, 11, 30, 15, 40, tzinfo=UTC), "buy", 4199.0, "g2"),  # EA said sell here
    ]
    text = compare_report(calls, results, group)
    assert "Matched:        1" in text
    assert "caught 50% of the group's signals" in text
    assert "opposite to a group signal nearby: 1" in text
    assert "Finished: 1 of 2   Won: 1 (100%)   Total: +185 pips" in text


def test_report_with_an_empty_log():
    assert "no signals" in compare_report([], {}, [])


def test_report_shows_the_group_with_the_same_exits(tmp_path):
    path = tmp_path / "log.csv"
    path.write_bytes(LOG.encode())
    calls, results = read_ea_log(path)
    group = [Call(datetime(2026, 11, 30, 13, 45, tzinfo=UTC), "buy", 4181.0, "g1", 4169.0)]
    graded = {"g1": {"result_usd": "-12.00", "outcome": "sl_hit"}}
    text = compare_report(calls, results, group, group_results=graded)
    assert "How the group's signals did" in text and "Total: -120 pips" in text
    assert "2026-11     2      1        1      +185        -120" in text
