"""Third attempt: trade the group's own signals better (see the pass bar doc).

16 combinations:
- entry: a limit at the first price of their range, the middle, the far end, or half at each end
- exits: theirs, or fixed (half at 1x the risk with the SL to entry, the rest at 2x)
- signals: all, or only the ones fading the last 15 minutes' move

`python improve_group.py` reads only the learning months; `python improve_group.py --test "<entry>" <exits> <signals>`
runs one chosen combination, once, on the test months.
"""
import bisect
import sqlite3
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from goldsignals.grader import grade_one, load_group  # noqa: E402
from goldsignals.prices import load_m1  # noqa: E402

TEST_FROM = int(datetime(2026, 5, 1, tzinfo=UTC).timestamp())
HALF = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())
ENTRIES = {"first price": [0.0], "middle": [0.5], "far end": [1.0], "half at each end": [0.0, 1.0]}


def no_download(url):
    raise RuntimeError("not saved yet: " + url)


def fades(s, m1, times) -> bool:
    """The signal goes against the last 15 minutes' move."""
    i = bisect.bisect_right(times, s.at - 60) - 1
    j = bisect.bisect_right(times, s.at - 15 * 60 - 60) - 1
    return i >= 0 and j >= 0 and (m1[i][4] - m1[j][4]) * s.dir < 0


def evaluate(signals, follow, m1, entry, exits, which):
    times = [b[0] for b in m1]
    out = []  # (time, result $) for each signal that got at least one fill
    for s in signals:
        if which == "fade only" and not fades(s, m1, times):
            continue
        parts = [grade_one(s, follow.get(s.id, []), m1, times, "limit", depth=d, exits=exits) for d in ENTRIES[entry]]
        if any(g.filled for g in parts):
            out.append((s.at, sum(g.result for g in parts if g.filled) / len(parts)))
    return out


def stats(rows):
    pips = [r * 10 for _, r in rows]
    a = [r * 10 for t, r in rows if t < HALF]
    b = [r * 10 for t, r in rows if t >= HALF]
    return dict(n=len(pips), total=sum(pips), avg=sum(pips) / max(1, len(pips)), t1=sum(a), t2=sum(b),
                avg1=sum(a) / max(1, len(a)), avg2=sum(b) / max(1, len(b)))


def main():
    conn = sqlite3.connect(f"file:{ROOT}/data/gold-1002681139854.db?mode=ro", uri=True)
    signals, follow = load_group(conn)
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        entry, exits, which = sys.argv[2], sys.argv[3], sys.argv[4]
        m1 = load_m1(date(2026, 4, 30), date(2026, 11, 29), ROOT / "data/prices/XAUUSD", download=no_download)
        test = [s for s in signals if s.at >= TEST_FROM]
        for label, combo in (("the group's own way", ("first price", "theirs", "all")), ("chosen", (entry, exits, which))):
            s = stats(evaluate(test, follow, m1, *combo))
            print(f"{label:22s} {' / '.join(combo):40s} filled {s['n']:4d}  avg {s['avg']:+6.1f} pips  total {s['total']:+7.0f}")
        return

    m1 = load_m1(date(2025, 9, 22), date(2026, 4, 30), ROOT / "data/prices/XAUUSD", download=no_download)
    assert datetime.fromtimestamp(m1[-1][0], UTC) < datetime(2026, 5, 1, tzinfo=UTC)  # learning months only
    learn = [s for s in signals if s.at < TEST_FROM]
    base = stats(evaluate(learn, follow, m1, "first price", "theirs", "all"))
    print(f"Learning months: {len(learn)} group signals. Baseline (their way): total {base['total']:+.0f} pips "
          f"(Sep-Dec {base['t1']:+.0f}, Jan-Apr {base['t2']:+.0f})\n")
    print(f"{'entry':>17} {'exits':>8} {'signals':>10} {'filled':>6} {'avg':>6} {'total':>7} {'Sep-Dec':>8} {'Jan-Apr':>8}  beats baseline in both halves?")
    for entry in ENTRIES:
        for exits in ("theirs", "fixed_r"):
            for which in ("all", "fade only"):
                s = stats(evaluate(learn, follow, m1, entry, exits, which))
                ok = s["t1"] > base["t1"] and s["t2"] > base["t2"] and s["n"] >= 30
                print(f"{entry:>17} {exits:>8} {which:>10} {s['n']:6d} {s['avg']:+6.1f} {s['total']:+7.0f} "
                      f"{s['t1']:+8.0f} {s['t2']:+8.0f}  {'YES' if ok else ''}", flush=True)


if __name__ == "__main__":
    main()
