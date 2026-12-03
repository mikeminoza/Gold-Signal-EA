"""The learning months' gold bursts in the group's hours, and what the other markets and the news did at each.

Fixed in docs/superpowers/specs/2026-12-03-news-markets-pass-bar.md ("The moments", "What's measured"). Learning months
only: nothing at or after 2026-05-01 is read, and that's asserted.

Run it for the counts:  .venv/Scripts/python analysis/2026-12-03-news-markets/bursts.py
"""
import bisect
import json
import sqlite3
import sys
from datetime import UTC, date, datetime
from functools import cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import markets  # noqa: E402
from markets import BONDS, DOLLAR, ROOT, STOCKS  # noqa: E402

from goldsignals import prices  # noqa: E402
from goldsignals.prices import saved_m1  # noqa: E402
from goldsignals.zonereplay import us_summer_time  # noqa: E402

LEARN_FROM, LEARN_TO = date(2025, 9, 23), date(2026, 4, 30)
LOAD_FROM = date(2025, 9, 15)  # a week before, for the first days' 24-hour typical moves
START = int(datetime(2025, 9, 23, tzinfo=UTC).timestamp())
END = int(datetime(2026, 5, 1, tzinfo=UTC).timestamp())  # the test months start here: never read
HALVES = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())  # the pass bar's two halves

HOURS = (7 * 60 + 30, 10 * 60 + 30)  # their hours, New York time
BURST = 5.0  # $ over 15 minutes
GAP = 10 * 60  # a new burst after this gap
THEIRS_AFTER = 15 * 60  # a group signal up to this long after a burst's last minute is "theirs"
STALE = 10 * 60  # a market's last bar older than this: no reading
DB = ROOT / "data" / "gold-1002681139854.db"


def ny_minutes(t: int) -> int:
    x = t - (4 if us_summer_time(t) else 5) * 3600
    return (x % 86400) // 60


def ny_date(t: int) -> date:
    return datetime.fromtimestamp(t - (4 if us_summer_time(t) else 5) * 3600, UTC).date()


def ny_time(d: date, minutes: int) -> int:
    """UTC epoch seconds of `minutes` after midnight New York time on `d`."""
    noon = int(datetime(d.year, d.month, d.day, 12, tzinfo=UTC).timestamp())
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp()) + minutes * 60 + \
        (4 if us_summer_time(noon) else 5) * 3600


class Tape:
    """One market's one-minute closes, read only through bars closed before a moment."""

    def __init__(self, bars):
        assert all(b[0] < END for b in bars), "a bar from the test months was read"
        self.T = [b[0] for b in bars]
        self.C = [b[4] for b in bars]

    def idx(self, t: int) -> int | None:
        """The last bar closed by t (opened a minute or more before), if the market was open."""
        i = bisect.bisect_right(self.T, t - 60) - 1
        return i if i >= 0 and self.T[i] >= t - 60 - STALE else None

    def price(self, t: int) -> float | None:
        i = self.idx(t)
        return self.C[i] if i is not None else None

    def move(self, t: int, minutes: int) -> float | None:
        a, b = self.price(t), self.price(t - minutes * 60)
        return a - b if a is not None and b is not None else None

    def typical(self, t: int, minutes: int, count: int) -> float | None:
        """The mean |move| over the `count` latest back-to-back clock stretches of `minutes` before t when the market
        traded at both ends (24 hours of trading for count = 1440 // minutes). Stretches when it was shut are skipped,
        so on a Monday the 24 hours reach back into Friday; up to four days back are looked at."""
        total, n, later = 0.0, 0, self.price(t)
        for k in range(1, 4 * count + 1):
            earlier = self.price(t - k * minutes * 60)
            if later is not None and earlier is not None:
                total += abs(later - earlier)
                n += 1
                if n == count:
                    return total / n if total else None
            later = earlier
        return None

    def units(self, t: int, minutes: int) -> float | None:
        """The move over the last `minutes`, in that market's typical moves of that length over the 24 hours before."""
        m, typ = self.move(t, minutes), self.typical(t, minutes, 1440 // minutes)
        return m / typ if m is not None and typ else None


def sign(x: float) -> int:
    return (x > 0) - (x < 0)


def require_complete(name: str, folder: Path, first: date, last: date) -> int:
    """Stops unless every weekday from `first` to `last` is saved; returns how many of them the feed had no data for
    (saved as empty files: holidays, or gaps in the feed)."""
    missing = prices.missing_days(first, last, folder)
    if missing:
        raise SystemExit(f"{name}: {len(missing)} day{'s' if len(missing) != 1 else ''} not downloaded yet "
                         f"({missing[0]} to {missing[-1]}): run markets.py {name} first")
    return sum(1 for d in prices.trading_days(first, last) if prices.day_path(folder, d).stat().st_size == 0)


@cache
def tapes() -> dict[str, Tape]:
    gold = ROOT / "data" / "prices" / "XAUUSD"
    empty = {"XAUUSD": require_complete("XAUUSD", gold, LOAD_FROM, LEARN_TO)}
    out = {"gold": Tape(saved_m1(LOAD_FROM, LEARN_TO, gold))}
    for inst in (DOLLAR, BONDS, STOCKS):
        empty[inst] = require_complete(inst, markets.folder(inst), LOAD_FROM, LEARN_TO)
        out[inst] = Tape(markets.load(inst, LOAD_FROM, LEARN_TO))
    print("days the feed had no data for (holidays): " + ", ".join(f"{k} {v}" for k, v in empty.items()), flush=True)
    return out


@cache
def group_signals() -> list[tuple[int, int]]:
    """The group's signals in the learning months: (posted, +1 buy / -1 sell), latest reading, not deleted."""
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rows = conn.execute(
        "SELECT m.date, p.data FROM parses p JOIN messages m ON m.id = p.message_id WHERE p.kind = 'signal' "
        "AND m.deleted_at IS NULL AND m.date >= ? AND m.date < ? "
        "AND p.version = (SELECT MAX(version) FROM parses q WHERE q.message_id = p.message_id) ORDER BY m.date",
        ("2025-09-23", "2026-05-01")).fetchall()
    conn.close()
    out = [(int(datetime.fromisoformat(d).timestamp()), 1 if json.loads(x)["direction"] == "buy" else -1)
           for d, x in rows]
    assert all(START <= t < END for t, _ in out), "a signal from the test months was read"
    return out


def releases(d: date) -> list[dict]:
    """The dollar's jump in the five minutes after 08:30 and 10:00 New York time on d, in typical 5-minute units."""
    dollar = tapes()[DOLLAR]
    out = []
    for minutes in (8 * 60 + 30, 10 * 60):
        rel = ny_time(d, minutes)
        move, typ = dollar.move(rel + 300, 5), dollar.typical(rel, 5, 288)  # 24 hours of 5-minute moves
        if move is not None and typ:
            out.append({"t": rel, "known": rel + 300, "jump": move / typ, "dir": sign(move)})
    return out


def measures(t: int, gold_dir: int, day_releases: list[dict]) -> dict:
    tp = tapes()

    def signed(inst: str, way: int) -> float | None:
        u = tp[inst].units(t, 15)
        return way * u if u is not None else None

    known = [r for r in day_releases if r["known"] <= t]
    big = max(known, key=lambda r: abs(r["jump"])) if known else None
    return {
        "dollar_confirms": signed(DOLLAR, -gold_dir),  # dollar down while gold rose: positive
        "bonds_confirm": signed(BONDS, gold_dir),  # bonds up (yields down) while gold rose: positive
        "stocks_same": signed(STOCKS, gold_dir),
        "news_jump": abs(big["jump"]) if big else None,
        "news_dir": big["dir"] if big else None,
        "news_minutes": (t - max(r["t"] for r in known)) // 60 if known else None,  # since the latest release
    }


@cache
def learning() -> dict:
    """Every burst in their hours on the learning months' weekdays, with the measures at its first minute and at each
    of its minutes (for the rules, which act on the first minute where their condition holds)."""
    gold = tapes()["gold"]
    group = group_signals()
    gtimes = [t for t, _ in group]
    bursts: list[dict] = []
    cur = None
    day_rel: dict[date, list[dict]] = {}
    for t in gold.T:
        if t < START or datetime.fromtimestamp(t, UTC).weekday() >= 5 or not HOURS[0] <= ny_minutes(t) <= HOURS[1]:
            continue
        r15 = gold.move(t, 15)
        if r15 is None or abs(r15) < BURST:
            continue
        d = ny_date(t)
        if d not in day_rel:
            day_rel[d] = releases(d)
        minute = {"t": t, "r15": r15, **measures(t, sign(r15), day_rel[d])}
        if cur and cur["dir"] == sign(r15) and t - cur["end"] <= GAP:
            cur["end"] = t
            cur["minutes"].append(minute)
        else:
            cur = {"t": t, "end": t, "dir": sign(r15), "size": abs(r15), "day": d, "minutes": [minute],
                   "releases": day_rel[d], **{k: v for k, v in minute.items() if k not in ("t", "r15")}}
            bursts.append(cur)
    taken: set[int] = set()
    for b in bursts:
        lo, hi = bisect.bisect_left(gtimes, b["t"]), bisect.bisect_right(gtimes, b["end"] + THEIRS_AFTER)
        mine = [j for j in range(lo, hi) if group[j][1] == -b["dir"]]
        b["theirs"] = bool(mine)
        taken.update(mine)
    return {"bursts": bursts, "group": group, "coverage": len(taken) / len(group) if group else 0.0,
            "releases": day_rel}


def learning_bursts() -> list[dict]:
    return learning()["bursts"]


if __name__ == "__main__":
    L = learning()
    b = L["bursts"]
    theirs = sum(x["theirs"] for x in b)
    days = len({x["day"] for x in b})
    print(f"{len(b)} bursts on {days} days in their hours; {theirs} theirs ({100 * theirs / len(b):.0f}%)")
    print(f"group signals in the learning months: {len(L['group'])}; "
          f"{100 * L['coverage']:.0f}% of them are 'theirs' in some burst")
    for k in ("dollar_confirms", "bonds_confirm", "stocks_same", "news_jump"):
        print(f"  {k}: measured at {sum(x[k] is not None for x in b)} of {len(b)} bursts")
