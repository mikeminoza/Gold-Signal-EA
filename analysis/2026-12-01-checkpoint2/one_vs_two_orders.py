"""Two 0.01 orders (half at 1R, SL to entry, rest at 2R) against one 0.01 order with a simpler exit.

Every variant enters the same way the tested plan does: a limit at the first price of the group's range, filled
within an hour, the group's SL, closed after 24 hours if still open. Results are per ounce (= per 0.01 lot) and in R.
The "two orders" line must match improve_group.py's numbers, which checks this simulator.
"""
import bisect
import sqlite3
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from goldsignals.grader import FILL_WITHIN, GIVE_UP_AFTER, SPREAD, _path, load_group  # noqa: E402
from goldsignals.prices import load_m1  # noqa: E402

TEST_FROM = int(datetime(2026, 5, 1, tzinfo=UTC).timestamp())


def no_download(url):
    raise RuntimeError(url)


def trade(s, m1, times, exit_rule):
    """(filled?, result $ per ounce, risk $). exit_rule: split | be_2r | tp_1r | tp_2r."""
    i = bisect.bisect_left(times, s.at)
    if i >= len(m1) or m1[i][0] - s.at > 300:
        return False, 0.0, 0.0
    start = skip = None
    for k in range(i, len(m1)):
        if m1[k][0] - s.at > FILL_WITHIN:
            break
        for j, px in enumerate(_path(m1[k])):
            if (s.dir > 0 and px + SPREAD <= s.near) or (s.dir < 0 and px >= s.near):
                start, skip = k, j
                break
        if start is not None:
            break
    if start is None:
        return False, 0.0, 0.0
    entry, d = s.near, s.dir
    risk = abs(entry - s.sl)
    if risk <= 0:
        return False, 0.0, 0.0
    r1, r2 = entry + d * risk, entry + d * 2 * risk
    sl, left, result, at_be = s.sl, 1.0, 0.0, False
    for k in range(start, len(m1)):
        if m1[k][0] - s.at > GIVE_UP_AFTER:
            px = m1[k][1] if d > 0 else m1[k][1] + SPREAD
            return True, result + left * (px - entry) * d, risk
        for bid in (_path(m1[k])[skip:] if k == start else _path(m1[k])):
            px = bid if d > 0 else bid + SPREAD
            if (px - sl) * d <= 0:
                return True, result + left * (sl - entry) * d, risk
            if exit_rule == "tp_1r" and (px - r1) * d >= 0:
                return True, risk, risk
            if exit_rule == "split" and not at_be and (px - r1) * d >= 0:
                result, left, sl, at_be = 0.5 * risk, 0.5, entry, True
            if exit_rule == "be_2r" and not at_be and (px - r1) * d >= 0:
                sl, at_be = entry, True
            if exit_rule in ("split", "be_2r", "tp_2r") and (px - r2) * d >= 0:
                return True, result + left * 2 * risk, risk
    return True, result + left * (m1[-1][4] - entry) * d, risk


def stats(rows, ounces):
    usd = [r * ounces for _, r, _ in rows]
    rr = [r / k for _, r, k in rows]
    eq = peak = dd = 0.0
    streak = cur = 0
    for u in usd:
        eq += u
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        cur = cur + 1 if u < 0 else 0
        streak = max(streak, cur)
    return (f"won {100 * sum(u > 0 for u in usd) / len(usd):3.0f}%  {sum(rr) / len(rr):+.2f}R a trade  "
            f"${sum(usd):+7.0f} total  ${sum(usd) / len(usd):+5.2f} a trade  deepest drop ${dd:4.0f}  "
            f"worst streak {streak}  (pips {sum(r for _, r, _ in rows) * 10:+.0f})")


def main():
    signals, _ = load_group(sqlite3.connect(f"file:{ROOT}/data/gold-1002681139854.db?mode=ro", uri=True))
    rules = (("Two 0.01 orders: half at 1R, SL to entry, rest at 2R", "split", 2),
             ("One 0.01 order: SL to entry at 1R, take profit at 2R", "be_2r", 1),
             ("One 0.01 order: take profit at 1R", "tp_1r", 1),
             ("One 0.01 order: take profit at 2R, no SL move", "tp_2r", 1))
    for label, lo, hi, d0, d1 in (("Sep 2025 - Apr 2026", 0, TEST_FROM, date(2025, 9, 22), date(2026, 4, 30)),
                                  ("May - Nov 2026", TEST_FROM, 10**12, date(2026, 4, 30), date(2026, 11, 29))):
        m1 = load_m1(d0, d1, ROOT / "data/prices/XAUUSD", download=no_download)
        times = [b[0] for b in m1]
        sub = [s for s in signals if lo <= s.at < hi]
        print(f"\n{label}:")
        for name, rule, ounces in rules:
            rows = [(s.at, r, k) for s in sub for ok, r, k in [trade(s, m1, times, rule)] if ok]
            print(f"  {name:55s} {len(rows):3d} trades  {stats(rows, ounces)}")


if __name__ == "__main__":
    main()
