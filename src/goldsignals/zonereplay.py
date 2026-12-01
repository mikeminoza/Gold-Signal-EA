"""Replays the GoldZoneSignals EA's rules on one-minute prices, without MT5.

A line-by-line Python copy of mql5/GoldZoneSignals.mq5: the same zones, flips, trigger candles, structure filter,
session, limits and follow-ups, with the same defaults. It writes the same CSV log as the EA, so `ea-compare`'s
report works on either. Keep the two in step: a rule changed in the EA must change here too.

Differences from MT5's Strategy Tester: prices move through each one-minute bar as open, low, high, close (or open,
high, low, close for a falling bar), like the tester's "1 minute OHLC" mode, and the spread is a fixed setting.
"""

from __future__ import annotations

import bisect
import csv
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from goldsignals.prices import Bar

HEADER = ("event,id,time_utc,direction,entry,sl,zone_tf,zone_kind,zone_lo,zone_hi,pattern,structure,"
          "result_usd,best_usd,worst_usd,outcome").split(",")
TF_NAMES = {15: "M15", 30: "M30", 60: "H1", 240: "H4"}


@dataclass(frozen=True)
class Params:
    """The EA's inputs, with the same defaults."""

    zones_m30: bool = True
    zones_h1: bool = True
    zones_h4: bool = True
    zone_bars: int = 150
    max_base: int = 3
    leg_body_pct: float = 60
    leg_atr: float = 1.0
    base_body_pct: float = 50
    max_zone_atr: float = 1.5
    flips: bool = True
    trigger_tf: int = 15  # minutes
    engulfing: bool = True
    rejection: bool = True
    wick_body: float = 2.0
    max_chase: float = 4.0
    structure: bool = True
    structure_tf: int = 60  # minutes
    start_utc: int = 12
    start_min: int = 0
    end_utc: int = 15
    end_min: int = 30
    close_utc: int = 17
    entry_width: float = 10.0
    sl_beyond: float = 2.0
    half_at: float = 12.0
    close_at: float = 25.0
    max_per_day: int = 3
    max_open: int = 2
    gap_minutes: int = 30
    spread: float = 0.30  # $ between bid and ask (the feed has bids only)
    broker_gmt: int = 2  # the broker's GMT offset in winter, for where H4 candles start
    broker_us_dst: bool = True  # and an hour more in US summer time


# ----- time ---------------------------------------------------------------------------------------

def us_summer_time(t: int) -> bool:
    d = datetime.fromtimestamp(t, UTC)
    if d.month < 3 or d.month > 11:
        return False
    if 3 < d.month < 11:
        return True
    first = datetime(d.year, d.month, 1, tzinfo=UTC)
    first_sunday = 1 + (6 - first.weekday()) % 7
    if d.month == 3:
        return d.day >= first_sunday + 7  # from the second Sunday of March
    return d.day < first_sunday  # until the first Sunday of November


def broker_offset(t: int, p: Params) -> int:
    return (p.broker_gmt + (1 if p.broker_us_dst and us_summer_time(t) else 0)) * 3600


def in_session(t: int, p: Params) -> bool:
    d = datetime.fromtimestamp(t, UTC)
    if d.weekday() >= 5:
        return False
    m = d.hour * 60 + d.minute
    return p.start_utc * 60 + p.start_min <= m <= p.end_utc * 60 + p.end_min


def stamp(t: int) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d %H:%M")


def aggregate(m1: list[Bar], minutes: int, p: Params) -> list[Bar]:
    """Candles of `minutes`, starting where the broker's would (broker time decides where H4 candles start)."""
    secs = minutes * 60
    out: list[list[float]] = []
    key_now = None
    for t, o, h, lo, c in m1:
        off = broker_offset(t, p)
        key = (t + off) // secs * secs - off
        if key != key_now:
            out.append([key, o, h, lo, c])
            key_now = key
        else:
            bar = out[-1]
            bar[2] = max(bar[2], h)
            bar[3] = min(bar[3], lo)
            bar[4] = c
    return [(int(b[0]), b[1], b[2], b[3], b[4]) for b in out]


# ----- zones (ScanZones in the EA) ---------------------------------------------------------------

T, O, H, L, C = range(5)


class Zone:
    __slots__ = ("tf", "born", "since", "lo", "hi", "dir", "kind", "flipped")

    def __init__(self, tf, born, since, lo, hi, direction, kind):
        self.tf, self.born, self.since, self.lo, self.hi = tf, born, since, lo, hi
        self.dir, self.kind, self.flipped = direction, kind, False

    def key(self) -> tuple:
        return (self.tf, self.born, self.flipped)


def atr_before(r: list[Bar], i: int, period: int = 14) -> float:
    if i < period + 1:
        return 0.0
    total = 0.0
    for k in range(i - period, i):
        total += max(r[k][H], r[k - 1][C]) - min(r[k][L], r[k - 1][C])
    return total / period


def leg_dir(r: list[Bar], i: int, atr: float, p: Params) -> int:
    rng = r[i][H] - r[i][L]
    body = abs(r[i][C] - r[i][O])
    if atr <= 0 or rng < p.leg_atr * atr or body < p.leg_body_pct / 100.0 * rng:
        return 0
    return 1 if r[i][C] > r[i][O] else -1


def is_base(r: list[Bar], i: int, p: Params) -> bool:
    rng = r[i][H] - r[i][L]
    return rng <= 0 or abs(r[i][C] - r[i][O]) <= p.base_body_pct / 100.0 * rng


def scan_zones(r: list[Bar], tf_minutes: int, p: Params) -> list[Zone]:
    """`r`: closed candles, oldest first (at most zone_bars + 20)."""
    n = len(r)
    if n < 40:
        return []
    secs = tf_minutes * 60
    zones = []
    for i in range(16, n - 2):
        atr = atr_before(r, i)
        leg_in = leg_dir(r, i, atr, p)
        if leg_in == 0:
            continue
        b = 1
        while b <= p.max_base and i + b + 1 < n:
            if not is_base(r, i + b, p):
                break
            o = i + b + 1
            leg_out = leg_dir(r, o, atr, p)
            if leg_out == 0:
                b += 1
                continue
            base = r[i + 1 : i + b + 1]
            base_hi = max(x[H] for x in base)
            base_lo = min(x[L] for x in base)
            body_hi = max(max(x[O], x[C]) for x in base)
            body_lo = min(min(x[O], x[C]) for x in base)
            if leg_out > 0:
                if r[o][C] <= base_hi:
                    break
                z = Zone(tf_minutes, r[i + 1][T], r[o][T] + secs, min(base_lo, r[o][L]), body_hi, 1,
                         "RBR" if leg_in > 0 else "DBR")
            else:
                if r[o][C] >= base_lo:
                    break
                z = Zone(tf_minutes, r[i + 1][T], r[o][T] + secs, body_lo, max(base_hi, r[o][H]), -1,
                         "DBD" if leg_in < 0 else "RBD")
            if z.hi - z.lo > p.max_zone_atr * atr or z.hi <= z.lo:
                break
            alive = True
            for k in range(o + 1, n):
                broken = (z.dir > 0 and r[k][C] < z.lo) or (z.dir < 0 and r[k][C] > z.hi)
                if not broken:
                    continue
                if p.flips and not z.flipped:
                    z.flipped = True
                    z.dir = -z.dir
                    z.kind = "SBR" if z.dir < 0 else "RBS"
                    z.since = r[k][T] + secs
                else:
                    alive = False
                    break
            if alive:
                zones.append(z)
            break
    return zones


def structure_bias(r: list[Bar]) -> int:
    """The direction of the last break of a swing high or low (StructureBias in the EA). `r`: 300 closed candles."""
    n = len(r)
    if n < 20:
        return 0
    swing_hi = swing_lo = 0.0
    have_hi = have_lo = False
    bias = 0
    for i in range(4, n):
        s = i - 2
        if r[s][H] > r[s - 1][H] and r[s][H] > r[s - 2][H] and r[s][H] >= r[s + 1][H] and r[s][H] >= r[s + 2][H]:
            swing_hi, have_hi = r[s][H], True
        if r[s][L] < r[s - 1][L] and r[s][L] < r[s - 2][L] and r[s][L] <= r[s + 1][L] and r[s][L] <= r[s + 2][L]:
            swing_lo, have_lo = r[s][L], True
        if have_hi and r[i][C] > swing_hi:
            bias, have_hi = 1, False
        if have_lo and r[i][C] < swing_lo:
            bias, have_lo = -1, False
    return bias


def bias_name(b: int) -> str:
    return "bullish" if b > 0 else ("bearish" if b < 0 else "unclear")


def trigger_pattern(c0: Bar, c1: Bar, p: Params) -> tuple[int, str]:
    """c0: the candle that just closed; c1: the one before it."""
    body0, body1 = abs(c0[C] - c0[O]), abs(c1[C] - c1[O])
    range0 = c0[H] - c0[L]
    if p.engulfing and body0 > body1:
        if c1[C] < c1[O] and c0[C] > c0[O] and c0[C] >= c1[O] and c0[O] <= c1[C]:
            return 1, "bullish engulfing"
        if c1[C] > c1[O] and c0[C] < c0[O] and c0[C] <= c1[O] and c0[O] >= c1[C]:
            return -1, "bearish engulfing"
    if p.rejection and range0 > 0:
        b = max(body0, range0 * 0.05)
        lower = min(c0[O], c0[C]) - c0[L]
        upper = c0[H] - max(c0[O], c0[C])
        if lower >= p.wick_body * b and lower >= 0.5 * range0:
            return 1, "rejection wick"
        if upper >= p.wick_body * b and upper >= 0.5 * range0:
            return -1, "rejection wick"
    return 0, ""


# ----- the replay -------------------------------------------------------------------------------

class _Candles:
    """Candles of one timeframe, and the closed ones at any moment."""

    def __init__(self, bars: list[Bar], minutes: int):
        self.bars = bars
        self.closes = [b[T] + minutes * 60 for b in bars]

    def closed(self, now: int, count: int) -> tuple[int, list[Bar]]:
        idx = bisect.bisect_right(self.closes, now)
        return idx, self.bars[max(0, idx - count) : idx]


@dataclass
class _Open:
    id: int
    dir: int
    entry: float
    sl: float
    risk: float
    close_at: int
    half: bool = False
    banked: float = 0.0
    best: float = 0.0
    worst: float = 0.0


def close_time(now: int, p: Params) -> int:
    """When a signal still open is told "close now": the next close_utc o'clock (0 = never)."""
    if p.close_utc < 0:
        return 0
    at = now // 86400 * 86400 + p.close_utc * 3600
    return at if at > now else at + 86400


class Follower:
    """Follows open signals price by price (FollowOpenSignals in the EA): SL hit, close half and move the SL to
    entry, close all, or close at the set hour. Adds a result row when each one ends."""

    def __init__(self, p: Params, rows: list[dict]):
        self.p, self.rows = p, rows
        self.open: list[_Open] = []

    def start(self, sid: int | str, now: int, direction: int, entry: float, sl: float) -> None:
        self.open.append(_Open(sid, direction, entry, sl, abs(entry - sl), close_time(now, self.p)))

    def tick(self, bid: float, now: int) -> None:
        p = self.p
        for s in list(reversed(self.open)):
            px = bid if s.dir > 0 else bid + p.spread
            gain = (px - s.entry) * s.dir
            s.best = max(s.best, gain)
            s.worst = min(s.worst, gain)
            if not s.half and gain <= -s.risk:
                self._finish(s, now, -s.risk, "sl_hit")
            elif s.half and gain <= 0:
                self._finish(s, now, s.banked, "entry_after_half")
            elif p.close_at > 0 and gain >= p.close_at:
                self._finish(s, now, s.banked + p.close_at / 2 if s.half else p.close_at, "target")
            elif p.half_at > 0 and not s.half and gain >= p.half_at:
                s.half, s.banked = True, p.half_at / 2
            elif s.close_at and now >= s.close_at:
                self._finish(s, now, s.banked + gain / 2 if s.half else gain, "time")

    def _finish(self, s: _Open, now: int, result: float, outcome: str) -> None:
        self.open.remove(s)
        self.rows.append({
            "event": "result", "id": s.id, "time_utc": stamp(now), "result_usd": f"{result:.2f}",
            "best_usd": f"{s.best:.2f}", "worst_usd": f"{s.worst:.2f}", "outcome": outcome,
        })


class Replay:
    def __init__(self, m1: list[Bar], p: Params = Params(), start: int = 0):
        self.m1, self.p, self.start = m1, p, start
        minutes = {15, 30, 60, 240, p.trigger_tf, p.structure_tf}
        self.candles = {m: _Candles(aggregate(m1, m, p), m) for m in minutes}
        self.zone_tfs = [m for m, on in ((30, p.zones_m30), (60, p.zones_h1), (240, p.zones_h4)) if on]
        self._zone_memo: dict[tuple[int, int], list[Zone]] = {}
        self._bias_memo: dict[int, int] = {}
        self.rows: list[dict] = []
        self.follower = Follower(p, self.rows)
        self.used: set[tuple] = set()
        self.day = None
        self.day_count = 0
        self.last_signal = 0

    def run(self) -> list[dict]:
        trig = self.p.trigger_tf * 60
        last_bucket = None
        for t, o, h, lo, c in self.m1:
            path = [o, lo, h, c] if c >= o else [o, h, lo, c]
            bucket = t // trig
            if bucket != last_bucket:
                self.follower.tick(o, t)  # the first tick of a new trigger candle
                if last_bucket is not None:
                    self._check(t, o)
                last_bucket = bucket
                path = path[1:]
            for price in path:
                self.follower.tick(price, t)
        return self.rows

    def _zones(self, now: int) -> list[Zone]:
        out: list[Zone] = []
        for m in self.zone_tfs:
            idx, bars = self.candles[m].closed(now, self.p.zone_bars + 20)
            key = (m, idx)
            if key not in self._zone_memo:
                self._zone_memo[key] = scan_zones(bars, m, self.p)
            out.extend(self._zone_memo[key])
        return out

    def _bias(self, now: int) -> int:
        idx, bars = self.candles[self.p.structure_tf].closed(now, 300)
        if idx not in self._bias_memo:
            self._bias_memo[idx] = structure_bias(bars)
        return self._bias_memo[idx]

    def _check(self, now: int, bid: float) -> None:
        p = self.p
        if now < self.start:
            return
        day = now // 86400
        if day != self.day:
            self.day, self.day_count = day, 0
        if not in_session(now, p) or self.day_count >= p.max_per_day or len(self.follower.open) >= p.max_open:
            return
        if self.last_signal and now - self.last_signal < p.gap_minutes * 60:
            return
        _, last2 = self.candles[p.trigger_tf].closed(now, 2)
        if len(last2) < 2:
            return
        c1, c0 = last2  # c0: the candle that just closed
        direction, pattern = trigger_pattern(c0, c1, p)
        if direction == 0:
            return
        bias = self._bias(now)
        if p.structure and bias != 0 and bias != direction:
            return

        zones = self._zones(now)
        touch_lo, touch_hi = min(c0[L], c1[L]), max(c0[H], c1[H])
        best = None
        for z in zones:
            if z.dir != direction or z.since > c1[T]:
                continue
            if direction > 0:
                retest = touch_lo <= z.hi and c0[C] >= z.lo and c0[C] - z.hi <= p.max_chase
            else:
                retest = touch_hi >= z.lo and c0[C] <= z.hi and z.lo - c0[C] <= p.max_chase
            if not retest or z.key() in self.used:
                continue
            if best is None or z.tf > best.tf or (z.tf == best.tf and z.since > best.since):
                best = z
        if best is None:
            return
        self.used.add(best.key())
        self._emit(now, bid, direction, best, pattern, bias)

    def _emit(self, now: int, bid: float, direction: int, z: Zone, pattern: str, bias: int) -> None:
        p = self.p
        near = round((bid + p.spread if direction > 0 else bid) * 10) / 10
        far = near - direction * p.entry_width
        sl = far - direction * p.sl_beyond
        self.follower.start(now, now, direction, near, sl)
        self.day_count += 1
        self.last_signal = now
        self.rows.append({
            "event": "signal", "id": now, "time_utc": stamp(now), "direction": "buy" if direction > 0 else "sell",
            "entry": f"{near:.2f}", "sl": f"{sl:.2f}", "zone_tf": TF_NAMES.get(z.tf, str(z.tf)),
            "zone_kind": z.kind, "zone_lo": f"{z.lo:.2f}", "zone_hi": f"{z.hi:.2f}", "pattern": pattern,
            "structure": bias_name(bias),
        })


def grade(m1: list[Bar], calls: list[tuple[int, str, int, float]], p: Params = Params()) -> list[dict]:
    """Follows outside signals (the group's) the same way as the EA's, to compare them fairly.

    Each is entered at the market when it was posted (the ask for a buy), with its own SL, then gets the EA's
    follow-ups. `calls`: (time, id, direction, sl) in time order. Left out: signals with no price within five
    minutes, and ones whose SL the market had already passed.
    """
    rows: list[dict] = []
    follower = Follower(p, rows)
    k = 0
    for t, o, h, lo, c in m1:
        path = [o, lo, h, c] if c >= o else [o, h, lo, c]
        follower.tick(o, t)
        while k < len(calls) and calls[k][0] <= t:
            when, sid, direction, sl = calls[k]
            k += 1
            entry = o + p.spread if direction > 0 else o
            if t - when > 300 or (entry - sl) * direction <= 0:
                continue
            follower.start(sid, t, direction, entry, sl)
            rows.append({"event": "signal", "id": sid, "time_utc": stamp(t),
                         "direction": "buy" if direction > 0 else "sell", "entry": f"{entry:.2f}", "sl": f"{sl:.2f}"})
        for price in path[1:]:
            follower.tick(price, t)
    return rows


def write_log(rows: list[dict], path: Path) -> None:
    """The same CSV as the EA writes, so ea-compare reads either."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HEADER, restval="", lineterminator="\r\n")
        w.writeheader()
        w.writerows(rows)
