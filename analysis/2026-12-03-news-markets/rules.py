"""Part 2 of the pass bar: the 34 rule settings on the learning months, graded like 2026-12-01 (in at the market with a
$0.30 spread, SL $12, half at +$12 with the SL moved to entry, all at +$25, or at 17:00 UTC), matched to the group's
signals, and checked against the three bars fixed before any results.

The test months are not read here: they're run once, for the best setting that passes, and only if one does.

Run:  .venv/Scripts/python analysis/2026-12-03-news-markets/rules.py
"""
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bursts import END, HALVES, LEARN_TO, LOAD_FROM, START, learning, ny_date  # noqa: E402
from markets import ROOT  # noqa: E402

from goldsignals.eacompare import Call, match  # noqa: E402
from goldsignals.prices import saved_m1  # noqa: E402
from goldsignals.zonereplay import Follower, Params  # noqa: E402

SL = 12.0
PER_DAY, APART = 2, 30 * 60
WINDOW = timedelta(minutes=60)  # "matched": a group signal the same way within an hour, one to one, closest first
NEWS_WINDOW = 90 * 60


# --- the settings, fixed in the pass bar ---------------------------------------------------------------------------

def settings() -> list[dict]:
    out = []
    for m in (5, 6, 8):
        for c in (-0.5, 0.0, 0.5):
            out.append({"rule": "R1", "M": m, "c": c, "name": f"R1 dollar doesn't explain (<= {c:+.1f}), M ${m}"})
    for m in (5, 6, 8):
        for c in (0.5, 1.0, 1.5):
            out.append({"rule": "R2", "M": m, "c": c, "name": f"R2 dollar explains (>= {c:.1f}), M ${m}"})
    for way in ("not", "yes"):
        for m in (5, 8):
            out.append({"rule": "R3", "M": m, "way": way,
                        "name": f"R3 bonds {'do not explain (<= 0)' if way == 'not' else 'explain (>= 1.0)'}, M ${m}"})
    for way in ("same", "opposite"):
        for m in (5, 8):
            out.append({"rule": "R4", "M": m, "way": way, "name": f"R4 stocks >= 1 unit the {way} way, M ${m}"})
    for k in (1.5, 3.0):
        for way in ("against", "with"):
            for m in (5, 8):
                out.append({"rule": "R5", "M": m, "k": k, "way": way,
                            "name": f"R5 after a dollar jump >= {k}, gold {way} the news, M ${m}"})
    assert len(out) == 34
    return out


def neighbours(s: dict, all_settings: list[dict]) -> list[dict]:
    """The same rule (and the same way), one step away in M, c or k."""
    steps = {"M": (5, 6, 8) if s["rule"] in ("R1", "R2") else (5, 8),
             "c": (-0.5, 0.0, 0.5) if s["rule"] == "R1" else (0.5, 1.0, 1.5), "k": (1.5, 3.0)}
    out = []
    for o in all_settings:
        if o is s or o["rule"] != s["rule"] or o.get("way") != s.get("way"):
            continue
        diff = [key for key in ("M", "c", "k") if key in s and o[key] != s[key]]
        if len(diff) == 1 and abs(steps[diff[0]].index(o[diff[0]]) - steps[diff[0]].index(s[diff[0]])) == 1:
            out.append(o)
    return out


def holds(s: dict, minute: dict) -> bool:
    """R1 to R4's condition at one minute of a burst (R5 is worked out per release)."""
    if abs(minute["r15"]) < s["M"]:
        return False
    v = {"R1": minute["dollar_confirms"], "R2": minute["dollar_confirms"], "R3": minute["bonds_confirm"],
         "R4": minute["stocks_same"]}[s["rule"]]
    if v is None:
        return False
    if s["rule"] == "R1":
        return v <= s["c"]
    if s["rule"] == "R2":
        return v >= s["c"]
    if s["rule"] == "R3":
        return v <= 0 if s["way"] == "not" else v >= 1.0
    return v >= 1 if s["way"] == "same" else v <= -1


def candidates(s: dict, L: dict) -> list[tuple[int, int, int]]:
    """(minute, fade direction, burst number): where the setting would act, before the daily limits."""
    bursts = L["bursts"]
    out = []
    if s["rule"] != "R5":
        for n, b in enumerate(bursts):
            first = next((m for m in b["minutes"] if holds(s, m)), None)
            if first:
                out.append((first["t"], -b["dir"], n))
        return out
    for d, rels in sorted(L["releases"].items()):
        for r in rels:
            if abs(r["jump"]) < s["k"]:
                continue
            want = r["dir"] if s["way"] == "against" else -r["dir"]  # gold's direction: against = same as the dollar
            hit = next(((m["t"], -b["dir"], n) for n, b in enumerate(bursts) if b["day"] == d and b["dir"] == want
                        for m in b["minutes"] if r["known"] <= m["t"] <= r["t"] + NEWS_WINDOW and abs(m["r15"]) >= s["M"]),
                       None)
            if hit:
                out.append(hit)
    return sorted(set(out))


def signals(s: dict, L: dict) -> list[tuple[int, int]]:
    """The setting's signals: once per burst, at most 2 a day, 30 minutes apart."""
    out, per_day, last, used = [], defaultdict(int), None, set()
    for t, way, n in candidates(s, L):
        d = ny_date(t)
        if n in used or per_day[d] >= PER_DAY or (last is not None and t - last < APART):
            continue
        out.append((t, way))
        used.add(n)
        per_day[d] += 1
        last = t
    return out


# --- grading -------------------------------------------------------------------------------------------------------

M1 = saved_m1(LOAD_FROM, LEARN_TO, ROOT / "data" / "prices" / "XAUUSD")
assert all(b[0] < END for b in M1), "a bar from the test months was read"


def grade(sigs: list[tuple[int, int]]) -> dict[int, float]:
    """Pips per signal, by its minute: in at the open of that minute's bar, with the EA's exits."""
    p = Params()
    rows: list[dict] = []
    f = Follower(p, rows)
    todo = sorted(sigs)
    i = 0
    for t, o, h, lo, c in M1:
        if t < START:
            continue
        f.tick(o, t)
        while i < len(todo) and todo[i][0] == t:
            way = todo[i][1]
            entry = o + p.spread if way > 0 else o
            f.start(t, t, way, entry, entry - way * SL)
            i += 1
        for x in ([o, lo, h, c] if c >= o else [o, h, lo, c])[1:]:
            f.tick(x, t)
    assert i == len(todo), "a signal at a minute with no bar"
    res = {r["id"]: float(r["result_usd"]) for r in rows if r["event"] == "result"}
    return {t: res.get(t, 0.0) * 10 for t, _ in sigs}


# --- the pass bar --------------------------------------------------------------------------------------------------

def score(s: dict, L: dict) -> dict:
    sigs = signals(s, L)
    pips = grade(sigs)
    group = L["group"]
    mine = [Call(datetime.fromtimestamp(t, UTC), "buy" if w > 0 else "sell", 0.0, str(t)) for t, w in sigs]
    theirs = [Call(datetime.fromtimestamp(t, UTC), "buy" if w > 0 else "sell", 0.0, str(t)) for t, w in group]
    matched = len(match(mine, theirs, WINDOW))
    first, gfirst = {}, {}
    for t, w in sigs:
        first.setdefault(ny_date(t), w)
    for t, w in group:
        gfirst.setdefault(ny_date(t), w)
    both = [d for d in first if d in gfirst]
    agree = 100 * sum(first[d] == gfirst[d] for d in both) / len(both) if both else 0.0
    sell = 100 * sum(gfirst[d] < 0 for d in both) / len(both) if both else 0.0
    vals = list(pips.values())
    h1 = sum(v for t, v in pips.items() if t < HALVES)
    h2 = sum(v for t, v in pips.items() if t >= HALVES)
    return {"n": len(sigs), "avg": sum(vals) / len(vals) if vals else 0.0, "h1": h1, "h2": h2,
            "matched": 100 * matched / len(sigs) if sigs else 0.0, "caught": 100 * matched / len(group),
            "days": len(both), "agree": agree, "sell": sell}


def main() -> None:
    L = learning()
    all_s = settings()
    res = {s["name"]: score(s, L) for s in all_s}
    print(f"{'setting':58} {'n':>4} {'pips/sig':>8} {'half 1':>7} {'half 2':>7} {'matched':>7} {'caught':>6} "
          f"{'days':>4} {'agree':>5} {'sell':>4}  verdict")
    passed = []
    for s in all_s:
        r = res[s["name"]]
        bar1 = r["matched"] >= 50 and r["caught"] >= 25
        bar2 = r["days"] >= 30 and r["agree"] - r["sell"] >= 10
        nb = neighbours(s, all_s)
        bar3 = (r["n"] >= 30 and r["avg"] >= 3 and r["h1"] > 0 and r["h2"] > 0
                and all(res[o["name"]]["avg"] > 0 for o in nb))
        fails = [name for name, ok in (("moments", bar1), ("direction", bar2), ("money", bar3)) if not ok]
        if not fails:
            passed.append((r["avg"], s["name"]))
        print(f"{s['name']:58} {r['n']:4d} {r['avg']:+8.1f} {r['h1']:+7.0f} {r['h2']:+7.0f} {r['matched']:6.0f}% "
              f"{r['caught']:5.0f}% {r['days']:4d} {r['agree']:4.0f}% {r['sell']:3.0f}%  "
              f"{'PASS' if not fails else 'fail: ' + ', '.join(fails)}")
    print()
    if passed:
        print(f"Passed: {len(passed)}. Best on the learning months: {max(passed)[1]} -> run it once on the test months.")
    else:
        print("None passed: nothing goes to the test months.")


if __name__ == "__main__":
    main()
