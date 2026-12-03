import csv
from datetime import timedelta

from conftest import T0
from goldsignals.db import orders_for, record_order
from goldsignals.eadata import export_ea_csv, outcome, record_snapshot, update_outcomes
from goldsignals.models import RawMessage

BUY = "Gold buy now @ 2645-2650\nSL: 2640\nTP1: 2660\nTP2: Open"
SELL = "Gold sell now @ 2660-2655\nSL: 2668\nTP: Open"


async def add(pipe, mid, text, minutes_ago=0, reply_to=None):
    await pipe.on_message(RawMessage(mid, T0 - timedelta(minutes=minutes_ago), text, reply_to=reply_to), alert=False)


async def test_snapshot_recorded_once(conn, pipe):
    await add(pipe, 1, BUY)
    assert record_snapshot(conn, 1, 2647.0, 2647.3, T0) is True
    assert record_snapshot(conn, 1, 2650.0, 2650.3, T0 + timedelta(seconds=5)) is False


async def test_buy_outcome_tracks_best_worst_and_tp(conn, pipe):
    await add(pipe, 1, BUY)
    for minute, bid in [(1, 2646.0), (2, 2642.5), (3, 2655.0), (4, 2660.5)]:
        update_outcomes(conn, bid, bid + 0.3, T0 + timedelta(minutes=minute))
    o = outcome(conn, 1)
    assert (o["best"], o["worst"]) == (2660.5, 2642.5)  # a buy exits at the bid
    assert o["tp_hit_at"].startswith("2026-11-30T08:04") and o["sl_hit_at"] is None and o["done"] is False


async def test_sell_sl_hit_stops_tracking(conn, pipe):
    await add(pipe, 1, SELL)
    update_outcomes(conn, 2667.9, 2668.2, T0 + timedelta(minutes=1))  # ask reaches the SL
    update_outcomes(conn, 2640.0, 2640.3, T0 + timedelta(minutes=2))  # later moves don't count
    o = outcome(conn, 1)
    assert o["sl_hit_at"].startswith("2026-11-30T08:01") and o["done"] is True and o["best"] == 2668.2


async def test_tracking_ends_after_48_hours_and_when_closed(conn, pipe):
    await add(pipe, 1, BUY, minutes_ago=60 * 49)
    await add(pipe, 2, BUY, minutes_ago=10)
    await add(pipe, 3, "Close now", minutes_ago=5, reply_to=2)
    assert update_outcomes(conn, 2646.0, 2646.3, T0) == 0
    assert outcome(conn, 1) is None and outcome(conn, 2) is None


async def test_export_ea_csv(conn, pipe, tmp_path):
    await add(pipe, 1, BUY, minutes_ago=5)
    await add(pipe, 2, "Move SL to BE", minutes_ago=4, reply_to=1)
    record_snapshot(conn, 1, 2647.0, 2647.3, T0 - timedelta(minutes=5))
    update_outcomes(conn, 2652.0, 2652.3, T0)
    path = tmp_path / "ea.csv"
    assert export_ea_csv(conn, path) == 1
    row = next(csv.DictReader(path.open(encoding="utf-8")))
    assert (row["direction"], row["entry_low"], row["sl"], row["tps"], row["tp_open"]) == ("buy", "2645.0", "2640.0", "2660.0", "1")
    assert row["updates"] == "Move SL to breakeven" and row["snap_ask"] == "2647.3" and row["spread"] == "0.3"
    assert row["mfe"] == "4.5" and row["status"] == "open"  # best bid 2652.0 vs entry mid 2647.5


def test_orders_recorded(conn):
    record_order(conn, signal_id=1, ticket=777001, lots=0.01, price=2647.3, sl=2640.0, tp=None, at=T0)
    assert orders_for(conn, 1) == [{"ticket": 777001, "lots": 0.01, "price": 2647.3, "sl": 2640.0, "tp": None, "at": "2026-11-30T08:00:00.000000+00:00"}]
    assert orders_for(conn, 2) == []


async def test_export_has_coverage_columns_bom_and_no_formulas(conn, pipe, tmp_path):  # review2 I10 + CSV safety
    await add(pipe, 1, "=HYPERLINK(\"x\") Gold buy now @ 2645-2650\nSL: 2640\nTP: Open", minutes_ago=5)
    record_snapshot(conn, 1, 2647.0, 2647.3, T0 - timedelta(minutes=4))
    update_outcomes(conn, 2648.0, 2648.3, T0 - timedelta(minutes=3))
    update_outcomes(conn, 2649.0, 2649.3, T0)
    path = tmp_path / "ea.csv"
    export_ea_csv(conn, path)
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # Excel reads it as UTF-8
    row = next(csv.DictReader(path.open(encoding="utf-8-sig")))
    assert row["snapshot_delay_s"] == "60" and row["tracked_from"].startswith("2026-11-30T07:57") and row["tracked_to"].startswith("2026-11-30T08:00")
    assert row["group_text"].startswith("'=")  # never runs as a formula


async def test_export_says_which_signals_were_taken(conn, pipe, tmp_path):
    from goldsignals.db import set_not_taken

    await add(pipe, 1, BUY, minutes_ago=30)
    await add(pipe, 2, SELL, minutes_ago=20)
    await add(pipe, 3, BUY, minutes_ago=10)
    record_order(conn, 1, 777001, 0.01, 2647.5, 2640.0, None, T0)
    set_not_taken(conn, 2, True, T0)
    path = tmp_path / "ea.csv"
    export_ea_csv(conn, path)
    taken = {row["message_id"]: row["taken"] for row in csv.DictReader(path.open(encoding="utf-8-sig"))}
    assert taken == {"1": "yes", "2": "no", "3": ""}
