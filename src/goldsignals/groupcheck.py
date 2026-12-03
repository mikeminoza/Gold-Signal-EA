"""Can this group's strategy be copied? Hints from the group's own history, not proof.

Seven signs, each system-like (a program could be posting: its rules might be recovered and an EA could trade them
alone) or person-like (someone's judgement: copy the signals with the copier instead), or not checked. Each has a
weight; the verdict is the system-like weight out of the weight checked: two thirds or more "system", a third or less
"person", otherwise "mixed". The thresholds are in docs/superpowers/specs/2026-12-03-copy-strategy-design.md.

Pure: the caller passes the signals, the chatter count and a function giving a day's saved gold bars (nothing is
downloaded here).
"""

from __future__ import annotations

import json
import re
import sqlite3
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta

Bar = tuple[int, float, float, float, float]  # as prices.Bar: open time (UTC epoch seconds), open, high, low, close
DayBars = Callable[[date], list[Bar]]

MIN_SIGNALS = 50

VERDICTS = {
    "system": "Looks like a system: worth trying to recover its rules.",
    "person": "Looks like a person's judgement: copy its signals with the copier.",
    "mixed": "Mixed: some signs of a system, some of a person.",
}


@dataclass(frozen=True)
class GroupSignal:
    at: datetime  # when it was posted, UTC
    direction: str  # "buy" or "sell"
    entry_low: float
    entry_high: float
    sl: float | None
    tp1: float | None  # None: "TP open"
    text: str

    @property
    def way(self) -> int:
        return 1 if self.direction == "buy" else -1

    @property
    def near(self) -> float:
        """The end of the range price reaches first: the top for a buy, the bottom for a sell."""
        return self.entry_high if self.direction == "buy" else self.entry_low

    @property
    def risk(self) -> float | None:
        return abs(self.near - self.sl) if self.sl is not None else None


@dataclass(frozen=True)
class Sign:
    key: str
    title: str
    weight: int
    system: bool | None  # True system-like, False person-like, None not checked
    text: str


# --- reading the group's history -----------------------------------------------------------------------------------

_LATEST = "p.version = (SELECT MAX(version) FROM parses q WHERE q.message_id = p.message_id)"


def read_history(conn: sqlite3.Connection) -> tuple[list[GroupSignal], int]:
    """The latest reading of every signal not deleted, oldest first; and how many other messages (neither signals nor
    updates: chatter, comments, promotions) the group posted, not counting deleted or service messages."""
    signals = []
    for posted, data, text in conn.execute(
        "SELECT m.date, p.data, COALESCE((SELECT v.text FROM versions v WHERE v.message_id = m.id "
        "AND v.version = p.version), m.text) FROM parses p JOIN messages m ON m.id = p.message_id "
        f"WHERE p.kind = 'signal' AND m.deleted_at IS NULL AND {_LATEST} ORDER BY m.date"
    ):
        s = json.loads(data)
        tps = s.get("tps") or []
        signals.append(GroupSignal(
            datetime.fromisoformat(posted).astimezone(UTC), s["direction"], float(s["entry_low"]),
            float(s["entry_high"]), None if s.get("sl") is None else float(s["sl"]),
            float(tps[0]) if tps else None, text,
        ))
    chatter = conn.execute(
        "SELECT COUNT(*) FROM parses p JOIN messages m ON m.id = p.message_id "
        f"WHERE p.kind IN ('ignored', 'unreadable') AND m.deleted_at IS NULL AND m.is_service = 0 AND {_LATEST}"
    ).fetchone()[0]
    return signals, chatter


# --- the signs -----------------------------------------------------------------------------------------------------

def _pct(part: int, whole: int) -> int:
    """Rounded down, so a share just under a threshold never reads as the threshold itself."""
    return 100 * part // whole if whole else 0


def _none(key: str, title: str, weight: int, text: str) -> Sign:
    return Sign(key, title, weight, None, text)


def candle_sign(signals: list[GroupSignal]) -> Sign:
    key, title, weight = "candle", "Posted as a candle closes", 2
    if not signals:
        return _none(key, title, weight, "No signals.")
    n = sum(1 for s in signals if s.at.minute % 5 == 0)
    return Sign(key, title, weight, 100 * n >= 60 * len(signals),
                f"{_pct(n, len(signals))}% of signals were posted in the first minute after a 5-minute candle "
                "closed (by chance: 20%).")


def chatter_sign(signals: list[GroupSignal], chatter: int) -> Sign:
    key, title, weight = "chatter", "Few human touches", 1
    if not signals:
        return _none(key, title, weight, "No signals.")
    return Sign(key, title, weight, chatter < len(signals),
                f"{chatter / len(signals):.1f} messages per signal that are neither signals nor updates (chatter, "
                "comments, promotions).")


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_DIRECTION = re.compile(r"\b(?:buy|sell|long|short)\b")


def shape(text: str) -> str:
    """A message's layout: lower case, numbers as #, buy/sell as <dir>, spaces collapsed, blank lines dropped."""
    lines = (" ".join(_DIRECTION.sub("<dir>", _NUMBER.sub("#", line)).split()) for line in text.lower().splitlines())
    return "\n".join(line for line in lines if line)


def template_sign(signals: list[GroupSignal]) -> Sign:
    key, title, weight = "template", "One message layout", 1
    if not signals:
        return _none(key, title, weight, "No signals.")
    top = Counter(shape(s.text) for s in signals).most_common(1)[0][1]
    return Sign(key, title, weight, 100 * top >= 70 * len(signals),
                f"{_pct(top, len(signals))}% of signals share one layout (numbers and buy/sell aside).")


def _left_out(skipped: int, what: str) -> str:
    return f" ({skipped} without {what} left out)" if skipped else ""


def sl_sign(signals: list[GroupSignal]) -> Sign:
    key, title, weight = "sl", "A fixed SL distance", 1
    risks = [s.risk for s in signals if s.risk is not None]
    if not risks:
        return _none(key, title, weight, "Not checked: no signal has an SL.")
    value, top = Counter(round(r * 2) / 2 for r in risks).most_common(1)[0]
    return Sign(key, title, weight, 100 * top >= 60 * len(risks),
                f"{_pct(top, len(risks))}% of signals put the SL ${value:.2f} from the entry"
                f"{_left_out(len(signals) - len(risks), 'an SL')}.")


def tp_sign(signals: list[GroupSignal]) -> Sign:
    key, title, weight = "tp", "Fixed TP multiples", 1
    ratios = [abs(s.tp1 - s.near) / s.risk for s in signals if s.tp1 is not None and s.risk]
    if not ratios:
        return _none(key, title, weight, "Not checked: no signal has both an SL and a TP.")
    value, top = Counter(round(r * 4) / 4 for r in ratios).most_common(1)[0]
    return Sign(key, title, weight, 100 * top >= 60 * len(ratios),
                f"{_pct(top, len(ratios))}% of signals put TP1 at {value:g}× the risk"
                f"{_left_out(len(signals) - len(ratios), 'both an SL and a TP')}.")


def quiet_sign(signals: list[GroupSignal]) -> Sign:
    key, title, weight = "quiet", "No quiet hours", 1
    if not signals:
        return _none(key, title, weight, "No signals.")
    hours = Counter(s.at.hour for s in signals)
    quiet = [100 * hours[h] < 2 * len(signals) for h in range(24)]
    longest, start = 0, 0
    for h in range(24):  # the longest run of quiet hours, round midnight too
        if quiet[h] and not quiet[(h - 1) % 24]:
            n = 0
            while n < 24 and quiet[(h + n) % 24]:
                n += 1
            if n > longest:
                longest, start = n, h
    if longest >= 6:
        return Sign(key, title, weight, False,
                    f"Quiet from {start:02d}:00 to {(start + longest) % 24:02d}:00 UTC ({longest} hours in a row with "
                    "under 2% of signals), like someone who sleeps.")
    return Sign(key, title, weight, True, "Signals come round the clock: no 6 hours in a row (UTC) are quiet.")


# --- the price sign ------------------------------------------------------------------------------------------------

RULES = {
    "fade": "Fading gold's last 15-minute move",
    "follow": "Following gold's last 15-minute move",
    "breakout": "Buying above the last hour's high and selling below its low",
}
STALE = 5 * 60  # a bar this much older than expected means the market was shut: no price there
LOOK_BACK = 90  # bars of the day before, so moments just after midnight can look back an hour and a quarter


def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


class _Tape:
    """One UTC day's bars, with the end of the day before for looking back."""

    def __init__(self, day_bars: DayBars, d: date):
        before = day_bars(d - timedelta(days=1))[-LOOK_BACK:]
        bars = before + day_bars(d)
        self.today = len(before)  # index of the day's first bar
        self.times = [b[0] for b in bars]
        self.highs = [b[2] for b in bars]
        self.lows = [b[3] for b in bars]
        self.closes = [b[4] for b in bars]

    def last(self, t: int) -> int | None:
        """The last bar closed by `t` (opened a minute or more before), if the market was open."""
        k = bisect_right(self.times, t - 60) - 1
        return k if k >= 0 and self.times[k] >= t - 60 - STALE else None

    def move(self, k: int) -> float | None:
        """Gold's 15-minute move to bar k's close."""
        target = self.times[k] - 15 * 60
        j = bisect_right(self.times, target) - 1
        return self.closes[k] - self.closes[j] if j >= 0 and self.times[j] >= target - STALE else None

    def breakout(self, k: int) -> int:
        """+1 if bar k closed above the hour before's high, -1 below its low, else 0."""
        lo = bisect_left(self.times, self.times[k] - 3600)
        if lo >= k:
            return 0
        c = self.closes[k]
        return 1 if c > max(self.highs[lo:k]) else -1 if c < min(self.lows[lo:k]) else 0


def _way(rule: str, move: float) -> int:
    return -_sign(move) if rule == "fade" else _sign(move)


def _runs(rule: str, size: float, hours: set[int], day_bars: DayBars, first: date, last: date) -> list[tuple]:
    """The moments the rule fires in their hours: runs of minutes it fires the same way, a new one after a 10-minute
    gap. Each run is (first moment, last moment, the way it trades)."""
    runs: list[tuple] = []
    cur: list | None = None
    d = first
    while d <= last:
        tape = _Tape(day_bars, d)
        for k in range(tape.today, len(tape.times)):
            moment = tape.times[k] + 60
            if (moment // 3600) % 24 not in hours:
                continue
            if rule == "breakout":
                way = tape.breakout(k)
            else:
                move = tape.move(k)
                way = _way(rule, move) if move is not None and abs(move) >= size else 0
            if not way:
                continue
            if cur and cur[2] == way and moment - cur[1] <= 600:
                cur[1] = moment
            else:
                if cur:
                    runs.append(tuple(cur))
                cur = [moment, moment, way]
        d += timedelta(days=1)
    if cur:
        runs.append(tuple(cur))
    return runs


def price_sign(signals: list[GroupSignal], day_bars: DayBars) -> Sign:
    """Does a simple gold price rule explain both their direction (76% or more) and their timing (they take at least
    half the moments it fires in their hours)? Their hours: the UTC hours holding at least 2% of their signals."""
    key, title, weight = "price", "A simple price rule", 2
    if not signals:
        return _none(key, title, weight, "No signals.")
    seen = []  # (signal, posted, {rule: (the way it trades, the move's size)})
    tape, tape_day = None, None
    for s in signals:
        posted = int(s.at.timestamp())
        d = s.at.astimezone(UTC).date()
        if d != tape_day:
            tape, tape_day = _Tape(day_bars, d), d
        k = tape.last(posted)
        move = tape.move(k) if k is not None else None
        if move is None:
            continue
        seen.append((s, posted, {"fade": (_way("fade", move), abs(move)), "follow": (_way("follow", move), abs(move)),
                                 "breakout": (tape.breakout(k), 0.0)}))
    n, total = len(seen), len(signals)
    if 2 * n < total:
        return _none(key, title, weight, f"Not checked: gold prices are saved for only {n} of {total} signals "
                                         "(Results downloads them).")
    hits = {r: [c[r][1] for s, _, c in seen if c[r][0] == s.way] for r in RULES}
    rule = max(RULES, key=lambda r: len(hits[r]))
    some = f" (prices for {n} of {total} signals)" if n < total else ""
    if 100 * len(hits[rule]) < 76 * n:
        return Sign(key, title, weight, False,
                    f"The closest simple rule, {RULES[rule][0].lower()}{RULES[rule][1:]}, matches their direction "
                    f"only {_pct(len(hits[rule]), n)}% of the time{some}.")
    hours = {h for h, c in Counter(s.at.hour for s in signals).items() if 100 * c >= 2 * total}
    sizes = sorted(hits[rule])
    size = sizes[len(sizes) // 4]  # moves at least as big as three quarters of theirs
    runs = _runs(rule, size, hours, day_bars, signals[0].at.date(), signals[-1].at.date())
    posts = sorted((posted, s.way) for s, posted, _ in seen)
    times = [p for p, _ in posts]
    taken = sum(1 for start, end, way in runs
                if any(w == way for _, w in posts[bisect_left(times, start - 900):bisect_right(times, end + 900)]))
    return Sign(key, title, weight, bool(runs) and 2 * taken >= len(runs),
                f"{RULES[rule]} matches their direction {_pct(len(hits[rule]), n)}% of the time, and they take "
                f"{_pct(taken, len(runs))}% of the {len(runs):,} moments it fires in their hours{some}.")


# --- the verdict ---------------------------------------------------------------------------------------------------

def check(signals: list[GroupSignal], chatter: int, day_bars: DayBars) -> dict:
    n = len(signals)
    out = {"enough": n >= MIN_SIGNALS, "signals": n, "needed": MIN_SIGNALS}
    if n < MIN_SIGNALS:
        return {**out, "score": 0, "checked": 0, "verdict": None, "signs": [],
                "verdict_text": f"It needs at least {MIN_SIGNALS} signals to tell; it has {n} so far."}
    signs = [candle_sign(signals), price_sign(signals, day_bars), chatter_sign(signals, chatter),
             template_sign(signals), sl_sign(signals), tp_sign(signals), quiet_sign(signals)]
    score = sum(s.weight for s in signs if s.system)
    checked = sum(s.weight for s in signs if s.system is not None)
    verdict = "system" if 3 * score >= 2 * checked else "person" if 3 * score <= checked else "mixed"
    return {**out, "score": score, "checked": checked, "verdict": verdict, "verdict_text": VERDICTS[verdict],
            "signs": [asdict(s) for s in signs]}
