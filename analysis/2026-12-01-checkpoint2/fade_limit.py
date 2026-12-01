"""Second attempt: fade sharp bursts around the New York open, entering the way the group does.

After a sharp move, a limit order is placed `offset` dollars beyond the market in the fade direction (a sell above
a spike up, a buy below a drop), like the group's "sell now @ <a little above the market>". It fills only if price
gets there within an hour. Then: SL `sl` from the entry, close half at `half` and move the SL to entry, close all at
`full`, or close at 17:00 UTC.

`run()` takes any price range, but the grid below (`python fade_limit.py`) only ever reads the learning months.
"""
import bisect
import sys
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from goldsignals.prices import load_m1  # noqa: E402
from goldsignals.zonereplay import Follower, Params, us_summer_time  # noqa: E402

LEARN_FROM, LEARN_TO = date(2025, 9, 23), date(2026, 4, 30)
HALF_SPLIT = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())


def no_download(url):
    raise RuntimeError("not saved yet: " + url)


def load(start: date, end: date):
    return load_m1(date.fromordinal(start.toordinal() - 2), end, ROOT / "data/prices/XAUUSD", download=no_download)


@dataclass(frozen=True)
class Rule:
    look: int = 5  # minutes the burst is measured over
    move: float = 5.0  # $ the burst must cover
    ny_from: int = 8 * 60  # New York minutes
    ny_to: int = 10 * 60
    per_day: int = 1
    gap: int = 30  # minutes between signals
    offset: float = 2.0  # $ beyond the market for the limit
    sl: float = 12.0  # $ from entry
    half: float = 12.0  # $ profit for "close half, SL to entry"
    full: float = 25.0  # $ profit for "close all"
    fill_within: int = 60  # minutes


def ny_minutes(t: int) -> int:
    return ((t - (4 if us_summer_time(t) else 5) * 3600) % 86400) // 60


def run(rule: Rule, m1, start_ts: int, end_ts: int | None = None):
    """Returns [(signal time, filled?, result $ or None)]."""
    p = replace(Params(), half_at=rule.half, close_at=rule.full)
    times = [b[0] for b in m1]
    closes = [b[4] for b in m1]
    rows: list[dict] = []
    f = Follower(p, rows)
    pending: list[list] = []  # [posted, dir, limit, sl]
    sigs: dict[int, list] = {}  # id -> [time, filled]
    day, n_day, last = None, 0, 0

    def before(t):
        i = bisect.bisect_right(times, t - 60) - 1
        return closes[i] if i >= 0 else None

    for t, o, h, lo, c in m1:
        if end_ts and t >= end_ts and not f.open and not pending:
            break
        path = [o, lo, h, c] if c >= o else [o, h, lo, c]
        if t >= start_ts and (not end_ts or t < end_ts):
            d = t // 86400
            if d != day:
                day, n_day = d, 0
            if (datetime.fromtimestamp(t, UTC).weekday() < 5 and rule.ny_from <= ny_minutes(t) <= rule.ny_to
                    and n_day < rule.per_day and not f.open and not pending and t - last >= rule.gap * 60):
                now, then = before(t), before(t - rule.look * 60)
                if now is not None and then is not None and abs(now - then) >= rule.move:
                    direction = -1 if now > then else 1
                    limit = (o + rule.offset) if direction < 0 else (o + p.spread - rule.offset)
                    pending.append([t, direction, limit, limit - direction * rule.sl])
                    sigs[t] = [t, False]
                    n_day, last = n_day + 1, t
        for x in path:
            for order in list(pending):
                posted, direction, limit, sl = order
                if t - posted > rule.fill_within * 60:
                    pending.remove(order)
                elif (direction < 0 and x >= limit) or (direction > 0 and x + p.spread <= limit):
                    pending.remove(order)
                    f.start(posted, t, direction, limit, sl)
                    sigs[posted][1] = True
            f.tick(x, t)
    res = {r["id"]: float(r["result_usd"]) for r in rows if r["event"] == "result"}
    return [(t, filled, res.get(t)) for t, filled in sigs.values()]


def summary(trades):
    done = [r for _, filled, r in trades if filled and r is not None]
    pips = [r * 10 for r in done]
    first = [r * 10 for t, filled, r in trades if filled and r is not None and t < HALF_SPLIT]
    second = [r * 10 for t, filled, r in trades if filled and r is not None and t >= HALF_SPLIT]
    avg = lambda v: sum(v) / len(v) if v else 0.0  # noqa: E731
    return dict(signals=len(trades), filled=len(done), avg=avg(pips), total=sum(pips),
                wins=100 * sum(1 for x in pips if x > 0) / max(1, len(pips)),
                avg1=avg(first), n1=len(first), avg2=avg(second), n2=len(second))


if __name__ == "__main__":
    m1 = load(LEARN_FROM, LEARN_TO)
    assert datetime.fromtimestamp(m1[-1][0], UTC) < datetime(2026, 5, 1, tzinfo=UTC)  # learning months only
    start = int(datetime(2025, 9, 23, tzinfo=UTC).timestamp())
    sizes = {"S": dict(sl=6.0, half=6.0, full=12.0), "L": dict(sl=12.0, half=12.0, full=25.0)}
    windows = {"08-10": (8 * 60, 10 * 60), "0730-1030": (7 * 60 + 30, 10 * 60 + 30)}
    print(f"{'look':>4} {'move':>4} {'window':>9} {'/d':>2} {'off':>3} {'size':>4} {'sig':>4} {'fill':>4} {'win%':>4} "
          f"{'avg':>6} {'total':>6} {'Sep-Dec':>8} {'Jan-Apr':>8}  both halves >= +3?")
    for look, moves in ((5, (4, 5, 6)), (15, (6, 8))):
        for move in moves:
            for wname, (a, b) in windows.items():
                for per_day in (1, 2):
                    for offset in (0.0, 2.0, 4.0):
                        for sname, size in sizes.items():
                            rule = Rule(look, move, a, b, per_day, 30, offset, **size)
                            s = summary(run(rule, m1, start))
                            ok = s["n1"] >= 15 and s["n2"] >= 15 and s["avg1"] >= 3 and s["avg2"] >= 3
                            print(f"{look:4d} {move:4.0f} {wname:>9} {per_day:2d} {offset:3.0f} {sname:>4} {s['signals']:4d} "
                                  f"{s['filled']:4d} {s['wins']:4.0f} {s['avg']:+6.1f} {s['total']:+6.0f} "
                                  f"{s['avg1']:+8.1f} {s['avg2']:+8.1f}  {'YES' if ok else ''}", flush=True)
