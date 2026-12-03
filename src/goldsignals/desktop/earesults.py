"""The EA page: every signal the GoldZoneSignals EA would have given, replayed on real gold prices.

zonereplay.py is a line-by-line Python copy of mql5/GoldZoneSignals.mq5, so no MT5 is needed. The EA is replayed from
the group's first signal (or over the last year, before the group is connected) on the same saved Dukascopy prices
as Results, and the days not saved yet are downloaded first. Each signal says why the EA gave it (its zone, trigger
candle and market structure) and how it ended with the EA's exits: half closed at +$12 with the SL moved to entry,
the rest at +$25, or everything at 17:00 UTC. The group's signals are followed with the same exits, so the two can be
compared fairly.

The replay needs every one-minute price in memory at once (about 100 MB for 14 months), so it only runs again when
the saved prices or the group's signals have changed.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from goldsignals import prices
from goldsignals.desktop.results import PERIODS, Worker, by_month, download_missing, tally
from goldsignals.eacompare import Call, match, read_group_calls
from goldsignals.prices import Bar, saved_m1
from goldsignals.zonereplay import Params, Replay, grade

LOOKBACK_DAYS = 45  # the EA's zones and market structure look back about six weeks before its first signal
WITHOUT_GROUP_DAYS = 365  # before the group is connected, the EA is replayed over the last year
SAME_CALL = timedelta(minutes=60)  # the group "called it too": a signal the same way within an hour

OUTCOMES = {
    "sl_hit": "SL hit",
    "entry_after_half": "Half at +$12, rest at entry",
    "target": "Hit the +$25 target",
    "time": "Closed at 17:00 UTC",
}
ZONE_KINDS = {
    "RBR": "Rally-base-rally",
    "DBR": "Drop-base-rally",
    "DBD": "Drop-base-drop",
    "RBD": "Rally-base-drop",
    "SBR": "Support turned resistance",
    "RBS": "Resistance turned support",
}
# The page's breakdowns: (title, the group a signal belongs to, the order to show them in)
SPLITS: tuple[tuple[str, Callable[[dict], str], tuple[str, ...]], ...] = (
    ("Buy or sell", lambda r: "Buys" if r["direction"] == "buy" else "Sells", ("Buys", "Sells")),
    ("Zone timeframe", lambda r: f"{r['zone_tf']} zones", ("M30 zones", "H1 zones", "H4 zones")),
    ("Trigger candle", lambda r: "Engulfing candle" if "engulfing" in r["pattern"] else "Rejection wick",
     ("Engulfing candle", "Rejection wick")),
    ("Zone type", lambda r: r["zone"], tuple(ZONE_KINDS.values())),
)


def replay_ea(m1: list[Bar], start: int) -> list[dict]:
    """The EA's log rows (signal and result events) from `start`, with its default inputs."""
    return Replay(m1, Params(), start).run()


def _when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)


def _midnight(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


def ea_rows(log: list[dict], group: list[Call]) -> list[dict]:
    """One row per EA signal, oldest first, with how it ended and whether the group called the same trade."""
    signals = [r for r in log if r["event"] == "signal"]
    results = {str(r["id"]): r for r in log if r["event"] == "result"}
    calls = [Call(_when(s["time_utc"]), s["direction"], float(s["entry"]), str(s["id"])) for s in signals]
    same = {e.ref: g for e, g in match(calls, group, SAME_CALL)}
    rows = []
    for s, c in zip(signals, calls, strict=True):
        res = results.get(c.ref)
        entry, sl = float(s["entry"]), float(s["sl"])
        usd = float(res["result_usd"]) if res else None
        g = same.get(c.ref)
        rows.append({
            "id": c.ref,
            "ts": int(c.at.timestamp()),
            "at": c.at.isoformat(),
            "direction": c.direction,
            "entry": entry,
            "sl": sl,
            "zone_tf": s["zone_tf"],
            "zone_kind": s["zone_kind"],
            "zone": ZONE_KINDS.get(s["zone_kind"], s["zone_kind"]),
            "zone_lo": float(s["zone_lo"]),
            "zone_hi": float(s["zone_hi"]),
            "pattern": s["pattern"],
            "structure": s["structure"],
            "outcome": OUTCOMES.get(res["outcome"], res["outcome"]) if res else "Still running",
            "counted": res is not None,
            "pips": usd * 10 if usd is not None else None,  # 1 pip = $0.10
            "r": usd / abs(entry - sl) if usd is not None and entry != sl else None,
            "best_pips": float(res["best_usd"]) * 10 if res else None,  # the furthest it went each way
            "worst_pips": float(res["worst_usd"]) * 10 if res else None,
            "ended_at": _when(res["time_utc"]).isoformat() if res else None,
            "group_id": int(g.ref) if g else None,  # the group's message for the same trade
            # the group called the other way within the hour
            "opposite": g is None and any(x.direction != c.direction and abs(x.at - c.at) <= SAME_CALL for x in group),
        })
    return rows


def group_rows(group: list[Call], graded: list[dict]) -> list[dict]:
    """The group's signals followed with the EA's exits (zonereplay.grade): one row each, oldest first. One with no
    price within five minutes of its post, or posted after its SL had already been passed, isn't counted."""
    entries = {str(r["id"]): float(r["entry"]) for r in graded if r["event"] == "signal"}
    results = {str(r["id"]): float(r["result_usd"]) for r in graded if r["event"] == "result"}
    rows = []
    for g in group:
        usd, entry = results.get(g.ref), entries.get(g.ref)
        risk = abs(entry - g.sl) if entry is not None and g.sl is not None else 0.0
        rows.append({
            "ts": int(g.at.timestamp()),
            "at": g.at.isoformat(),
            "counted": usd is not None,
            "pips": usd * 10 if usd is not None else None,
            "r": usd / risk if usd is not None and risk else None,
        })
    return rows


def needed_to_break_even(rows: list[dict]) -> int | None:
    """The win rate at which these average wins and losses would come out even, in %."""
    wins = [r["r"] for r in rows if r["counted"] and r["r"] is not None and r["r"] > 0]
    losses = [-r["r"] for r in rows if r["counted"] and r["r"] is not None and r["r"] < 0]
    if not wins or not losses:
        return None
    win, loss = sum(wins) / len(wins), sum(losses) / len(losses)
    return round(100 * loss / (win + loss))


def splits(rows: list[dict]) -> list[dict]:
    out = []
    for title, key, order in SPLITS:
        parts: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            parts[key(r)].append(r)
        names = [n for n in order if n in parts] + sorted(n for n in parts if n not in order)
        out.append({"title": title, "rows": [
            {"name": n, **{k: v for k, v in tally(parts[n]).items() if k in ("signals", "traded", "win_rate", "pips")}}
            for n in names]})
    return out


class EaResults(Worker):
    first_step = "Getting ready…"
    thread_name = "gold-signals-ea-results"

    def __init__(
        self,
        db_path: Callable[[], Path | None],
        price_dir: Callable[[], Path],
        download: Callable[[str], bytes] | None = None,
        pause: float = 0.5,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        spawn: Callable[[Callable[[], None]], None] | None = None,
        replay: Callable[[list[Bar], int], list[dict]] = replay_ea,
        grade_calls: Callable[[list[Bar], list[tuple]], list[dict]] = grade,
    ):
        super().__init__(spawn)
        self._db_path = db_path  # the group's database, or None before the group is connected
        self._price_dir = price_dir
        self._fetch = download or (lambda url: prices._download(url))  # looked up when used, so tests can stop it
        self._pause = pause
        self._now = now
        self._replay = replay
        self._grade = grade_calls

    # --- working it out (in the background) --------------------------------------------------------------------

    def _group(self) -> list[Call] | None:
        path = self._db_path()
        if path is None or not Path(path).exists():
            return None
        conn = sqlite3.connect(str(path), timeout=10)  # its own connection: the reader may be writing
        try:
            return [g for g in read_group_calls(conn) if g.sl is not None]
        finally:
            conn.close()

    def _build(self) -> dict:
        now = self._now()
        today = now.astimezone(UTC).date()
        last = today - timedelta(days=1)  # finished days only
        group = self._group()
        start = group[0].at.astimezone(UTC).date() if group else today - timedelta(days=WITHOUT_GROUP_DAYS)
        first = start - timedelta(days=LOOKBACK_DAYS)
        cache = self._price_dir()
        missed = download_missing(first, last, cache, self._fetch, self._say, self._pause)
        warning = (f"Couldn't download {missed} days of gold prices: check your internet connection and refresh. "
                   "The EA isn't replayed on those days.") if missed else None
        key = [start.isoformat(), last.isoformat(), missed, group is not None, len(group or []),
               group[-1].ref if group else None]
        old, _ = self._snapshot()
        if old and old.get("key") == key:  # nothing new since the last run
            return {**old, "updated_at": now.isoformat()}

        self._say("Reading the saved gold prices…")
        m1 = saved_m1(first, last, cache)
        self._say(f"Replaying the EA's rules on {len(m1):,} one-minute gold prices…")
        log = self._replay(m1, _midnight(start)) if m1 else []
        graded: list[dict] = []
        if group and m1:
            self._say("Following the group's signals with the same exits…")
            calls = [(int(g.at.timestamp()), g.ref, 1 if g.direction == "buy" else -1, g.sl) for g in group]
            graded = self._grade(m1, calls)
        del m1  # about 100 MB: let it go before the page asks for anything
        return {
            "key": key,
            "rows": ea_rows(log, group or []),
            "group": group_rows(group, graded) if group is not None else None,
            "warning": warning,
            "since": start.isoformat(),
            "prices_to": last.isoformat(),
            "updated_at": now.isoformat(),
        }

    # --- what the page shows -----------------------------------------------------------------------------------

    def get(self, period: str = "all") -> dict:
        period = period if period in PERIODS else "all"
        data, base = self._snapshot()
        if data is None:
            return {**base, "period": period,
                    "state": "loading" if base["running"] else "error" if base["error"] else "none"}
        days = PERIODS[period]
        since = (self._now() - timedelta(days=days)).timestamp() if days else None

        def within(items: list[dict]) -> list[dict]:
            return [r for r in items if since is None or r["ts"] >= since]

        rows = within(data["rows"])
        group = None
        if data["group"] is not None:
            theirs = within(data["group"])
            same = sum(1 for r in rows if r["group_id"] is not None)
            group = {
                "signals": len(theirs),
                "same": same,  # EA signals the group also gave (the same way within an hour)
                "caught_pct": round(100 * same / len(theirs)) if theirs else None,  # of the group's signals
                "same_pct": round(100 * same / len(rows)) if rows else None,  # of the EA's signals
                "opposite": sum(1 for r in rows if r["opposite"]),
                "same_exits": tally(theirs),
            }
        return {
            **base,
            "period": period,
            "state": "ready" if rows else "empty",
            "since": data["since"],
            "prices_to": data["prices_to"],
            "updated_at": data["updated_at"],
            "warning": data["warning"],
            "totals": tally(rows),
            "needed": needed_to_break_even(rows),
            "outcomes": Counter(r["outcome"] for r in rows).most_common(),
            "months": by_month(rows),
            "splits": splits(rows),
            "group": group,
            "signals": [{k: (round(v, 1) if k == "pips" and v is not None
                             else round(v, 2) if k == "r" and v is not None
                             else round(v) if k in ("best_pips", "worst_pips") and v is not None
                             else v) for k, v in r.items() if k != "ts"} for r in reversed(rows)],
        }
