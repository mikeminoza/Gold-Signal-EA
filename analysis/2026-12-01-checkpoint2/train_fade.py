"""Learning months only. A 'fade the spike' rule, scored the way the pass bar scores it."""
import bisect, json, sqlite3, sys
from collections import defaultdict
from datetime import date, datetime, UTC, timedelta
from pathlib import Path

ROOT = Path(r"C:/Users/Glophics/mike/skibidi/gold-signal-ea")
sys.path.insert(0, str(ROOT / "src"))
from goldsignals.prices import load_m1
from goldsignals.zonereplay import Follower, Params, us_summer_time, stamp

def no_download(url): raise RuntimeError("not cached: " + url)
m1 = load_m1(date(2025, 8, 9), date(2026, 4, 30), ROOT / "data/prices/XAUUSD", download=no_download)
assert datetime.fromtimestamp(m1[-1][0], UTC) < datetime(2026, 5, 1, tzinfo=UTC)
T = [b[0] for b in m1]; C = [b[4] for b in m1]
START = int(datetime(2025, 9, 23, tzinfo=UTC).timestamp())

conn = sqlite3.connect(f"file:{ROOT}/data/gold-1002681139854.db?mode=ro", uri=True)
group = []
for d, data in conn.execute("select m.date, p.data from parses p join messages m on m.id=p.message_id "
                            "where p.kind='signal' and m.date < '2026-05-01' order by m.date"):
    group.append((int(datetime.fromisoformat(d).timestamp()), 1 if json.loads(data)["direction"] == "buy" else -1))
group_first = {}
for t, dr in group:
    group_first.setdefault(t // 86400, dr)

def ny_minutes(t):
    x = t - (4 if us_summer_time(t) else 5) * 3600
    return (x % 86400) // 60

def price_before(t):
    i = bisect.bisect_right(T, t - 60) - 1
    return C[i] if i >= 0 else None

def run(look=15, move=5.0, ny_from=7*60+30, ny_to=10*60+30, per_day=2, gap=30, max_open=2, sl=12.0):
    p = Params()
    rows = []; f = Follower(p, rows); sigs = []
    day = None; n_day = 0; last = 0
    for t, o, h, lo, c in m1:
        path = [o, lo, h, c] if c >= o else [o, h, lo, c]
        f.tick(o, t)
        if t >= START:
            dd = t // 86400
            if dd != day: day, n_day = dd, 0
            m = ny_minutes(t)
            wd = datetime.fromtimestamp(t, UTC).weekday()
            if wd < 5 and ny_from <= m <= ny_to and n_day < per_day and len(f.open) < max_open and t - last >= gap * 60:
                now, before = price_before(t), price_before(t - look * 60)
                if now is not None and before is not None and abs(now - before) >= move:
                    dr = -1 if now > before else 1  # fade the move
                    entry = o + p.spread if dr > 0 else o
                    f.start(t, t, dr, entry, entry - dr * sl)
                    sigs.append((t, dr)); n_day += 1; last = t
        for x in path[1:]:
            f.tick(x, t)
    res = {r["id"]: float(r["result_usd"]) for r in rows if r["event"] == "result"}
    pips = [res.get(t, 0) * 10 for t, _ in sigs]
    first = {}
    for t, dr in sigs: first.setdefault(t // 86400, dr)
    both = [d for d in first if d in group_first]
    agree = sum(first[d] == group_first[d] for d in both)
    sell_base = sum(group_first[d] < 0 for d in both)
    # matches: same direction within 60 min (one-to-one, greedy by time)
    used = set(); matched = 0
    for t, dr in sigs:
        for j, (gt, gd) in enumerate(group):
            if j not in used and gd == dr and abs(gt - t) <= 3600:
                used.add(j); matched += 1; break
    by_month = defaultdict(float)
    for (t, _), pp in zip(sigs, pips): by_month[stamp(t)[:7]] += pp
    return dict(n=len(sigs), avg=sum(pips) / max(1, len(sigs)), total=sum(pips), days=len(both),
                agree=100 * agree / max(1, len(both)), base=100 * sell_base / max(1, len(both)),
                caught=100 * matched / len(group), months=dict(by_month))

if __name__ == "__main__":
    print(f"{'look':>4} {'move':>4} {'window(NY)':>11} {'n':>4} {'avg pips':>8} {'total':>7} {'days':>4} {'agree':>5} {'sell':>4} {'caught':>6}")
    for look in (5, 10, 15, 30):
        for move in (3, 4, 5, 6, 8):
            r = run(look, move)
            print(f"{look:4d} {move:4.0f} {'07:30-10:30':>11} {r['n']:4d} {r['avg']:+8.1f} {r['total']:+7.0f} {r['days']:4d} {r['agree']:4.0f}% {r['base']:3.0f}% {r['caught']:5.0f}%")
