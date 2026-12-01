"""Training months only: market state at each group signal. Never reads anything from 2026-05-01 on."""
import bisect, json, sqlite3, statistics as st, sys
from datetime import date, datetime, UTC, timedelta
from pathlib import Path
from goldsignals.zonereplay import us_summer_time

ROOT = Path(r"C:/Users/Glophics/mike/skibidi/gold-signal-ea")
sys.path.insert(0, str(ROOT / "src"))
from goldsignals.prices import load_m1

CUTOFF = datetime(2026, 5, 1, tzinfo=UTC)
def to_ny(t): return datetime.fromtimestamp(t - (4 if us_summer_time(t) else 5) * 3600, UTC)

def no_download(url):
    raise RuntimeError("not cached: " + url)

m1 = load_m1(date(2025, 8, 9), date(2026, 4, 30), ROOT / "data/prices/XAUUSD", download=no_download)
assert datetime.fromtimestamp(m1[-1][0], UTC) < CUTOFF
T = [b[0] for b in m1]
C = [b[4] for b in m1]

conn = sqlite3.connect(f"file:{ROOT}/data/gold-1002681139854.db?mode=ro", uri=True)
sigs = []
for mid, d, data in conn.execute("select m.id, m.date, p.data from parses p join messages m on m.id=p.message_id "
                                  "where p.kind='signal' and m.date < '2026-05-01' order by m.date"):
    s = json.loads(data)
    sigs.append((int(datetime.fromisoformat(d).timestamp()), 1 if s["direction"] == "buy" else -1, mid))

def price_at(t):
    """Close of the last minute that ended at or before t."""
    i = bisect.bisect_right(T, t - 60) - 1
    return C[i] if i >= 0 else None, i

def ema_from(i, minutes, span):
    """EMA of closes sampled every `minutes` going back from bar i."""
    k = 2 / (span + 1); vals = []
    j = i
    while j >= 0 and len(vals) < span * 4:
        vals.append(C[j]); j -= minutes
    e = vals[-1]
    for v in reversed(vals[:-1]):
        e = v * k + e * (1 - k)
    return e

def features(t):
    p, i = price_at(t)
    f = {}
    for m in (15, 30, 60, 120, 240, 480):
        q, _ = price_at(t - m * 60)
        f[f"r{m}"] = p - q
    day0 = t // 86400 * 86400
    # broker day starts 22:00 UTC the day before (21:00 in US summer)
    for name, start in (("since_asia", day0 - 2 * 3600), ("since_london", day0 + 7 * 3600)):
        q, _ = price_at(start + 60)
        f[name] = p - q
    q, _ = price_at(day0 - 2 * 3600)
    q2, _ = price_at(day0 - 26 * 3600)
    f["prev_day"] = q - q2
    lo_i = bisect.bisect_left(T, day0 - 2 * 3600)
    hi_seg = [m1[k][2] for k in range(lo_i, i + 1)]; lo_seg = [m1[k][3] for k in range(lo_i, i + 1)]
    dh, dl = max(hi_seg), min(lo_seg)
    f["pos_in_day"] = (p - dl) / (dh - dl) if dh > dl else 0.5
    f["vs_ema50_m15"] = p - ema_from(i, 15, 50)
    f["vs_ema50_h1"] = p - ema_from(i, 60, 50)
    f["vs_ema200_h1"] = p - ema_from(i, 60, 200)
    return f

rows = [(t, d, mid, features(t)) for t, d, mid in sigs]
print(f"training signals: {len(rows)}  buys {sum(d > 0 for _, d, _, _ in rows)}  sells {sum(d < 0 for _, d, _, _ in rows)}")

# Timing in New York time
ny = [to_ny(t) for t, *_ in rows]
from collections import Counter
print("NY-time half hours:", sorted(Counter(f"{x.hour:02d}:{x.minute // 30 * 30:02d}" for x in ny).items()))
utc = [datetime.fromtimestamp(t, UTC) for t, *_ in rows]
print("UTC half hours:   ", sorted(Counter(f"{x.hour:02d}:{x.minute // 30 * 30:02d}" for x in utc).items()))

# Direction: does the group follow (buy after a rise) or fade (sell after a rise)?
print("\nfeature            follow%  (buy when >0, sell when <0)   median buys | sells")
for k in rows[0][3]:
    if k == "pos_in_day":
        agree = sum((f[k] > 0.5) == (d > 0) for _, d, _, f in rows)
    else:
        agree = sum((f[k] > 0) == (d > 0) for _, d, _, f in rows if f[k] != 0)
    b = [f[k] for _, d, _, f in rows if d > 0]; s = [f[k] for _, d, _, f in rows if d < 0]
    print(f"{k:16s}  {100 * agree / len(rows):5.0f}%    {st.median(b):+9.2f} | {st.median(s):+9.2f}")
