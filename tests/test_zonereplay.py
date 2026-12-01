import lzma
import struct
from datetime import UTC, date, datetime

from goldsignals.prices import day_url, decode, load_m1
from goldsignals.zonereplay import (
    Params,
    Replay,
    aggregate,
    grade,
    scan_zones,
    structure_bias,
    trigger_pattern,
    us_summer_time,
)


def ts(*args) -> int:
    return int(datetime(*args, tzinfo=UTC).timestamp())


# ----- prices ------------------------------------------------------------------------------------

def bi5(rows) -> bytes:
    data = b"".join(struct.pack(">5if", *row) for row in rows)
    return lzma.compress(data, format=lzma.FORMAT_ALONE)


def test_day_url_counts_months_from_zero():
    assert day_url(date(2025, 9, 23)).endswith("/XAUUSD/2025/08/23/BID_candles_min_1.bi5")


def test_decode_scales_prices_and_drops_minutes_without_trading():
    raw = bi5([(0, 3747598, 3748398, 3747298, 3748598, 0.04), (60, 3748398, 3748398, 3748398, 3748398, 0.0)])
    assert decode(raw, date(2025, 9, 23)) == [(ts(2025, 9, 23), 3747.598, 3748.598, 3747.298, 3748.398)]
    assert decode(b"", date(2025, 9, 23)) == []


def test_load_m1_downloads_once_and_skips_saturdays(tmp_path):
    asked = []

    def download(url):
        asked.append(url)
        return bi5([(0, 1000000, 1000000, 1000000, 1000000, 1.0)])

    # Fri 2025-11-28 to Sun 2025-11-30: Saturday is skipped
    bars = load_m1(date(2025, 11, 28), date(2025, 11, 30), tmp_path, download=download, pause=0)
    assert len(asked) == 2 and len(bars) == 2
    load_m1(date(2025, 11, 28), date(2025, 11, 30), tmp_path, download=download, pause=0)
    assert len(asked) == 2  # saved days aren't downloaded again


# ----- the EA's rules ----------------------------------------------------------------------------

def test_us_summer_time_edges():
    assert not us_summer_time(ts(2026, 3, 7, 12))  # the second Sunday of March 2026 is the 8th
    assert us_summer_time(ts(2026, 3, 8, 12))
    assert us_summer_time(ts(2026, 10, 31, 12))
    assert not us_summer_time(ts(2026, 11, 1, 12))  # the first Sunday of November 2026 is the 1st


def test_h4_candles_start_on_broker_time():
    m1 = [(ts(2026, 12, 7, 21, 59), 1, 1, 1, 1), (ts(2026, 12, 7, 22, 0), 2, 2, 2, 2)]
    # Broker at GMT+2 in winter: a new H4 candle starts at 22:00 UTC (midnight broker time)
    assert [b[0] for b in aggregate(m1, 240, Params())] == [ts(2026, 12, 7, 18), ts(2026, 12, 7, 22)]


QUIET = [(100, 100.75, 99.75, 100.5), (100.5, 100.75, 99.75, 100)]  # body 50% of the range: never a leg


def candles(shapes, start=ts(2026, 12, 6, 4), minutes=30):
    return [(start + i * minutes * 60, *s) for i, s in enumerate(shapes)]


RBR = [QUIET[i % 2] for i in range(30)] + [
    (100, 103.1, 99.9, 103),  # rally
    (103, 103.6, 102.6, 103.2),  # base
    (103.2, 106.6, 103.1, 106.5),  # rally out of the base
] + [(106.5, 106.75, 105.75, 106), (106, 106.75, 105.75, 106.5)] * 4


def test_finds_a_rally_base_rally_demand_zone():
    zones = scan_zones(candles(RBR), 30, Params())
    assert [(z.kind, z.dir, z.lo, z.hi) for z in zones] == [("RBR", 1, 102.6, 103.2)]
    assert zones[0].since == ts(2026, 12, 6, 4) + 33 * 1800  # usable once the rally out has closed


def test_a_zone_closed_through_flips_once_then_dies():
    broken = RBR + [(106, 106.1, 101.9, 102)]  # closes below the demand zone
    [z] = scan_zones(candles(broken), 30, Params())
    assert (z.kind, z.dir, z.flipped) == ("SBR", -1, True)
    assert scan_zones(candles(broken + [(102, 104.1, 101.9, 104)]), 30, Params()) == []  # closed back above
    assert scan_zones(candles(broken), 30, Params(flips=False)) == []


def test_trigger_candles():
    c1 = (0, 103.7, 103.8, 103.0, 103.1)
    assert trigger_pattern((0, 103.1, 104.0, 103.0, 103.9), c1, Params()) == (1, "bullish engulfing")
    assert trigger_pattern((0, 103.1, 104.0, 103.0, 103.9), c1, Params(engulfing=False)) == (0, "")
    pin = (0, 103.5, 103.6, 102.0, 103.55)  # long lower wick
    assert trigger_pattern(pin, (0, 103, 103.2, 102.9, 103.1), Params()) == (1, "rejection wick")


def test_structure_follows_the_last_break():
    up = [(0, 10 + i, 10.5 + i, 9.5 + i, 10.2 + i) for i in range(10)]
    pullback = [(0, 18, 18.2, 16, 16.5), (0, 16.5, 16.8, 15, 15.5), (0, 15.5, 17, 15.2, 16.8)]
    breakout = [(0, 16.8, 20.5, 16.7, 20.4)]  # closes above the swing high at 19.5
    assert structure_bias(up + pullback + breakout + [(0, 20.4, 20.6, 20.2, 20.5)] * 6) == 1


def m15_from_m30(shapes):
    """Each M30 candle as two M15 candles: the high in the first, the low in the second."""
    out = []
    for o, h, lo, c in shapes:
        mid = (o + c) / 2
        out += [(o, h, min(o, mid), mid), (mid, max(mid, c), lo, c)]
    return out


def test_replay_gives_a_signal_and_follows_it_to_the_target():
    drift = [(106.5 - 0.2 * k, 106.5 - 0.2 * k + 0.2, 106.5 - 0.2 * k - 0.4, 106.5 - 0.2 * k - 0.2)
             for k in range(14)]  # a slow fall back to the zone, no strong candles
    around_106 = [(106.5, 106.75, 105.75, 106), (106, 106.75, 105.75, 106.5)] * 8 + [(106.5, 106.75, 105.75, 106.5)]
    before_session = RBR[:33] + around_106 + drift
    assert len(before_session) == 64  # 04:00 Sunday + 32 hours = 12:00 UTC Monday
    m15 = m15_from_m30(before_session) + [
        (103.7, 103.8, 103.0, 103.1),  # 12:00 falls into the zone (102.6-103.2)
        (103.1, 104.0, 103.0, 103.9),  # 12:15 bullish engulfing
        (103.9, 116.5, 103.8, 116.4),  # 12:30 the signal; +12 reached: close half
        (116.4, 129.5, 116.3, 129.4),  # 12:45 +25 reached: close all
    ]
    m1 = candles(m15, minutes=15)  # one bar per M15 candle is enough here
    rows = Replay(m1, Params(zones_h1=False, zones_h4=False, structure=False)).run()
    signal, result = rows
    assert signal["time_utc"] == "2026-12-07 12:30" and signal["direction"] == "buy"
    assert (signal["entry"], signal["sl"], signal["zone_kind"], signal["pattern"]) == (
        "104.20", "92.20", "RBR", "bullish engulfing")  # bid 103.90 + 0.30 spread; SL $12 away
    assert (result["outcome"], result["result_usd"]) == ("target", "18.50")  # half at +12, half at +25


def test_replay_outside_the_session_gives_nothing():
    m1 = candles(m15_from_m30(RBR), minutes=15)
    assert Replay(m1, Params(zones_h1=False, zones_h4=False, structure=False)).run() == []


def test_grade_follows_outside_signals_from_the_market_price():
    m1 = candles([
        (100.0, 100.2, 99.8, 100.0),  # 12:00 the signal is posted
        (100.0, 100.1, 95.0, 95.1),  # 12:01 falls through the SL at 96
        (100.0, 100.1, 99.9, 100.0),  # 12:02
    ], start=ts(2026, 12, 7, 12), minutes=1)
    rows = grade(m1, [(ts(2026, 12, 7, 12), "77", 1, 96.0), (ts(2026, 12, 7, 12, 2), "78", 1, 101.0)])
    signal, result = rows  # "78" is left out: price was already below its SL
    assert (signal["id"], signal["entry"], signal["sl"]) == ("77", "100.30", "96.00")  # the ask, the group's SL
    assert (result["id"], result["outcome"], result["result_usd"]) == ("77", "sl_hit", "-4.30")
