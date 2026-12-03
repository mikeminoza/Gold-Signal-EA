"""The Results screen: how the group's signals did, replayed on real one-minute gold prices (grader.py).

Prices come from Dukascopy's public feed (prices.py). The days not saved yet are downloaded in the background, with
progress, then every signal is graded four ways:
- the entry: in at the market when posted, or at their price (a limit at the near end of the range, within an hour)
- signals with no TP ("TP: open"): fixed targets (half at 1x the risk with the SL moved to entry, the rest at 2x, and
  the group's "close" messages still count), or the group's messages only (closed after 24 hours if none comes)

The grades are kept until the screen asks again; each request picks a period and two of the choices above.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median

from goldsignals import prices
from goldsignals.grader import GroupSignal, Graded, _drawdown, _streak, claims, grade_one, load_group
from goldsignals.prices import SavedPrices, fetch_day, missing_days

log = logging.getLogger(__name__)

ENTRIES = ("market", "limit")
NO_TP = {"fixed": "open_fixed", "theirs": "theirs"}  # the screen's choice -> grader.grade_one's `exits`
PERIODS = {"all": None, "90": 90, "30": 30}  # days back from now
# A trade ends within 24 hours of its signal (grader.GIVE_UP_AFTER, after up to an hour to fill), so a week of
# prices from the signal's day covers a weekend and a holiday too.
DAYS_AFTER = 6


def _label(outcome: str, has_tps: bool, fixed: bool) -> str:
    targets = not has_tps and fixed  # a "TP: open" signal given the fixed targets
    theirs_open = not has_tps and not fixed
    return {
        "TP2 hit": "Hit the 2× target" if targets else "TP2 hit",
        "TP hit": "TP hit",
        "SL at entry after half": ("Half at the 1× target, rest at entry" if targets
                                   else "Half closed when they said, rest at entry" if theirs_open
                                   else "Half at TP1, rest at entry"),
        "SL hit": "SL hit",
        "closed by their message": "Closed by the group",
        "no exit given (closed after 24h)": "No exit after 24 h",
        "not filled": "Price never came to their entry",
        "already past SL": "Already past the SL",
        "no price": "No price data",
        "still open": "Still running",
    }.get(outcome, outcome)


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat()


def _row(s: GroupSignal, g: Graded, fixed: bool, today_ts: int) -> dict:
    counted = g.filled and g.outcome != "still open"
    outcome = g.outcome
    label = ("Too recent: today's prices aren't out yet" if outcome == "no price" and s.at >= today_ts
             else _label(outcome, bool(s.tps), fixed))
    return {
        "id": s.id,
        "ts": s.at,
        "at": _iso(s.at),
        "direction": "buy" if s.dir > 0 else "sell",
        "entry_low": s.lo,
        "entry_high": s.hi,
        "sl": s.sl,
        "tps": list(s.tps),
        "kind": "tps" if s.tps else "open",
        "outcome": label,
        "counted": counted,  # traded and finished: it counts in the win rate
        "pips": g.result * 10 if counted else None,  # 1 pip = $0.10
        "r": g.result / g.risk if counted and g.risk else None,  # the result in units of its risk (entry to SL)
    }


def tally(rows: list[dict]) -> dict:
    done = [r for r in rows if r["counted"]]
    pips = [r["pips"] for r in done]
    won = sum(1 for p in pips if p > 0)
    return {
        "signals": len(rows),
        "traded": len(done),
        "won": won,
        "lost": sum(1 for p in pips if p < 0),
        "win_rate": round(100 * won / len(done)) if done else None,
        "pips": round(sum(pips)),
        "avg_pips": round(sum(pips) / len(done), 1) if done else None,
        "r": round(sum(r["r"] or 0.0 for r in done), 1),  # x your risk per trade: at 1% risk, this many % of balance
        "streak": _streak(pips),  # the most losses in a row
        "drawdown": round(_drawdown(pips)),  # the deepest drop from a high, in pips
    }


class Results:
    def __init__(
        self,
        db_path: Callable[[], Path | None],
        price_dir: Callable[[], Path],
        download: Callable[[str], bytes] | None = None,
        pause: float = 0.5,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ):
        self._db_path = db_path  # the group's database, or None before the group is connected
        self._price_dir = price_dir
        self._fetch = download or (lambda url: prices._download(url))  # looked up when used, so tests can stop it
        self._pause = pause  # between downloads: be gentle with the free feed
        self._now = now
        self._spawn = spawn or (lambda job: threading.Thread(target=job, daemon=True, name="gold-signals-results").start())
        self._lock = threading.Lock()
        self._running = False
        self._progress: str | None = None
        self._error: str | None = None
        self._data: dict | None = None

    # --- working them out (in the background) ------------------------------------------------------------------

    def refresh(self) -> dict:
        """Work the results out again, in the background. Does nothing if that's already happening."""
        with self._lock:
            if not self._running:
                self._running, self._progress, self._error = True, "Reading the group's signals…", None
                start = True
            else:
                start = False
        if start:
            self._spawn(self._job)
        return {"ok": True}

    def _say(self, progress: str) -> None:
        with self._lock:
            self._progress = progress

    def _job(self) -> None:
        data, error = None, None
        try:
            data = self._build()
        except Exception:
            log.exception("couldn't work out the results")
            error = "Couldn't work out the results. The details are in the log."
        with self._lock:
            if data is not None:
                self._data = data
            self._running, self._progress, self._error = False, None, error

    def _build(self) -> dict:
        path = self._db_path()
        if path is None or not Path(path).exists():
            return {"no_group": True}
        conn = sqlite3.connect(str(path), timeout=10)  # its own connection: the reader may be writing
        try:
            signals, follow = load_group(conn)
        finally:
            conn.close()
        now = self._now()
        today = now.astimezone(UTC).date()
        today_ts = int(datetime(today.year, today.month, today.day, tzinfo=UTC).timestamp())
        warning = None
        cache = self._price_dir()
        if signals:
            first = datetime.fromtimestamp(signals[0].at, UTC).date() - timedelta(days=1)
            todo = missing_days(first, today - timedelta(days=1), cache)  # finished days only
            for n, day in enumerate(todo, 1):
                self._say(f"Downloading gold prices: day {n} of {len(todo)} ({day:%d %b %Y})")
                try:
                    fetch_day(day, cache, self._fetch)
                except OSError as e:  # no internet, or the feed is down: grade with the days already saved
                    log.warning("couldn't download gold prices for %s: %s", day, e)
                    warning = (f"Couldn't download {len(todo) - n + 1} days of gold prices: check your internet "
                               "connection and refresh. Signals on those days show \"No price data\".")
                    break
                if self._pause:
                    time.sleep(self._pause)
        self._say("Checking each signal against the prices…")
        saved = SavedPrices(cache)
        rows: dict[tuple[str, str], list[dict]] = {(e, k): [] for e in ENTRIES for k in NO_TP}
        claim_rows = []
        for s in signals:
            bars = saved.around(s.at, DAYS_AFTER)
            times = [b[0] for b in bars]
            msgs = follow.get(s.id, [])
            for entry in ENTRIES:
                for key, exits in NO_TP.items():
                    rows[(entry, key)].append(_row(s, grade_one(s, msgs, bars, times, entry, exits=exits),
                                                   key == "fixed", today_ts))
            if msgs and bars:
                claim_rows += [{**c, "ts": s.at} for c in claims([s], {s.id: msgs}, bars, times)]
        return {"rows": rows, "claims": claim_rows, "warning": warning, "updated_at": now.isoformat(),
                "prices_to": (today - timedelta(days=1)).isoformat()}

    # --- what the screen shows ---------------------------------------------------------------------------------

    def get(self, period: str = "all", entry: str = "market", no_tp: str = "fixed") -> dict:
        period = period if period in PERIODS else "all"
        entry = entry if entry in ENTRIES else "market"
        no_tp = no_tp if no_tp in NO_TP else "fixed"
        with self._lock:
            data, base = self._data, {"running": self._running, "progress": self._progress, "error": self._error}
        choice = {"period": period, "entry": entry, "no_tp": no_tp}
        if data is None:
            return {**base, **choice, "state": "loading" if base["running"] else "error" if base["error"] else "none"}
        if data.get("no_group"):
            return {**base, **choice, "state": "no_group"}
        days = PERIODS[period]
        since = (self._now() - timedelta(days=days)).timestamp() if days else None

        def within(items: list[dict]) -> list[dict]:
            return [r for r in items if since is None or r["ts"] >= since]

        rows = within(data["rows"][(entry, no_tp)])
        other = within(data["rows"][(entry, "theirs" if no_tp == "fixed" else "fixed")])
        months: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            if r["counted"]:
                months[r["at"][:7]].append(r)
        out = {
            **base, **choice,
            "state": "ready" if rows else "empty",
            "updated_at": data["updated_at"],
            "prices_to": data["prices_to"],
            "warning": data["warning"],
            "first": rows[0]["at"] if rows else None,
            "last": rows[-1]["at"] if rows else None,
            "totals": tally(rows),
            "with_tps": tally([r for r in rows if r["kind"] == "tps"]),
            "tp_open": tally([r for r in rows if r["kind"] == "open"]),
            "tp_open_other": tally([r for r in other if r["kind"] == "open"]),  # the other way to handle them
            "outcomes": Counter(r["outcome"] for r in rows).most_common(),
            "months": [{"month": m, **{k: v for k, v in tally(ms).items() if k in ("traded", "won", "win_rate", "pips")}}
                       for m, ms in sorted(months.items())],
            "claims": self._claims(within(data["claims"])),
            "signals": [{k: (round(v, 1) if k == "pips" and v is not None else round(v, 2) if k == "r" and v is not None
                             else v) for k, v in r.items() if k != "ts"} for r in reversed(rows)],
        }
        return out

    @staticmethod
    def _claims(items: list[dict]) -> dict | None:
        """The group's "+X pips running" follow-ups, against the price at that minute."""
        if not items:
            return None
        over = sum(1 for c in items if c["best_from_far"] is not None and c["claimed"] > c["best_from_far"] + 1)
        return {
            "count": len(items),
            "too_big": over,  # bigger than any price reached, even from the best end of their range
            "too_big_pct": round(100 * over / len(items)),
            "typical_claim": round(median(c["claimed"] for c in items) * 10),
            "typical_real": round(median(c["from_near"] for c in items) * 10),
        }
