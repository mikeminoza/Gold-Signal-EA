"""Learning months only. (1) Can the group's first direction of the day be read from the market at a fixed time?
(2) What makes their posting minutes different from other minutes in the same window?"""
import bisect, json, sqlite3, statistics as st, sys
from collections import Counter
from datetime import date, datetime, UTC
from pathlib import Path
ROOT = Path(r"C:/Users/Glophics/mike/skibidi/gold-signal-ea")
sys.path.insert(0, str(ROOT / "src"))
from goldsignals.prices import load_m1
from goldsignals.zonereplay import us_summer_time

def no_download(url): raise RuntimeError(url)
m1 = load_m1(date(2025, 8, 9), date(2026, 4, 30), ROOT / "data/prices/XAUUSD", download=no_download)
assert datetime.fromtimestamp(m1[-1][0], UTC) < datetime(2026, 5, 1, tzinfo=UTC)
T = [b[0] for b in m1]; C = [b[4] for b in m1]; Hh = [b[2] for b in m1]; Ll = [b[3] for b in m1]
conn = sqlite3.connect(f"file:{ROOT}/data/gold-1002681139854.db?mode=ro", uri=True)
group = [(int(datetime.fromisoformat(d).timestamp()), 1 if json.loads(x)["direction"] == "buy" else -1)
         for d, x in conn.execute("select m.date, p.data from parses p join messages m on m.id=p.message_id "
                                  "where p.kind='signal' and m.date < '2026-05-01' order by m.date")]
def nyoff(t): return (4 if us_summer_time(t) else 5) * 3600
def idx_before(t): return bisect.bisect_right(T, t - 60) - 1
def px(t):
    i = idx_before(t); return C[i] if i >= 0 else None

def feats(t):
    i = idx_before(t); p = C[i]
    day_start = (t - nyoff(t)) // 86400 * 86400 + nyoff(t) - 6 * 3600  # 18:00 NY the evening before
    j = bisect.bisect_left(T, day_start)
    hi = max(Hh[j:i + 1]); lo = min(Ll[j:i + 1])
    f = {"r5": p - px(t - 300), "r15": p - px(t - 900), "r60": p - px(t - 3600), "r240": p - px(t - 14400),
         "overnight": p - C[j], "from_hi": hi - p, "from_lo": p - lo,
         "rng15": max(Hh[i - 14:i + 1]) - min(Ll[i - 14:i + 1])}
    # 15-min move as a multiple of the typical 15-min move over the past day
    moves = [abs(C[k] - C[k - 15]) for k in range(max(15, i - 1440), i, 15)]
    f["r15_z"] = abs(f["r15"]) / (st.mean(moves) or 1)
    return f

# (1) day-level: group's first call vs the market at 07:30 / 08:30 NY
first = {}
for t, d in group:
    key = (t - nyoff(t)) // 86400
    first.setdefault(key, (t, d))
print("days with a group call:", len(first), " sell share:", f"{100 * sum(d < 0 for _, d in first.values()) / len(first):.0f}%")
for hhmm in (7 * 60 + 30, 8 * 60 + 30):
    print(f"\nAt {hhmm // 60:02d}:{hhmm % 60:02d} NY (only days whose first call came later):")
    rows = []
    for key, (t, d) in first.items():
        at = key * 86400 + hhmm * 60 + nyoff(key * 86400 + 43200)
        if t > at: rows.append((feats(at), d))
    for k in ("r15", "r60", "r240", "overnight"):
        fade = sum((f[k] > 0) == (d < 0) for f, d in rows)
        print(f"  fade {k:9s}: {100 * fade / len(rows):4.0f}% of {len(rows)} days")
    pos = sum((f["from_hi"] < f["from_lo"]) == (d < 0) for f, d in rows)
    print(f"  sell if nearer the day's high: {100 * pos / len(rows):4.0f}%")

# (2) their minutes vs all minutes 07:30-10:30 NY on the same days
gset = {t // 60 * 60 for t, _ in group}
days = {(t - nyoff(t)) // 86400 for t, _ in group}
theirs = [feats(t) for t, _ in group]
others = []
for key in days:
    for m in range(7 * 60 + 30, 10 * 60 + 31, 5):
        t = key * 86400 + m * 60 + nyoff(key * 86400 + 43200)
        if t not in gset and idx_before(t) > 1500: others.append(feats(t))
print(f"\nTheir {len(theirs)} posting minutes vs {len(others)} other minutes (07:30-10:30 NY, same days): medians")
for k in ("r5", "r15", "r60", "rng15", "r15_z", "from_hi", "from_lo"):
    a = [abs(f[k]) if k in ("r5", "r15", "r60") else f[k] for f in theirs]
    b = [abs(f[k]) if k in ("r5", "r15", "r60") else f[k] for f in others]
    print(f"  {k:7s}{' (size)' if k in ('r5','r15','r60') else '       '}  theirs {st.median(a):6.2f}   others {st.median(b):6.2f}")
near = lambda f: min(f["from_hi"], f["from_lo"])
print(f"  within $3 of the day's high or low: theirs {100*sum(near(f)<=3 for f in theirs)/len(theirs):.0f}%  others {100*sum(near(f)<=3 for f in others)/len(others):.0f}%")
