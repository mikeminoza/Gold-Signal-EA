"""Grades the group's signals against real prices, following the group's own instructions (design §7.5).

Each signal is followed on its own, one unit each:
- **Entry**, two ways:
  - "market": in when it's posted, at the market price (what the app's one-click order does)
  - "their price": a limit at the near end of their range, filled if price gets there within an hour
- **SL:** the group's.
- **TP1/TP2 signals:** half closes at TP1 and the SL moves to entry ("secure your profit & set breakeven"), the
  rest closes at TP2.
- **The group's follow-ups,** acted on when posted, at the market price:
  - "TP1 hit" or "close half": close half (if not already) and move the SL to entry
  - "ALL TP hit" or "close all": close the rest
- **No exit after 24 hours:** closed at the market, counted as "no exit given".

The group never posts SL hits, so losses come from the price alone. Its follow-ups also say how many pips were
"running"; `claims` checks those against the price at that minute.
"""

from __future__ import annotations

import bisect
import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime

from goldsignals.prices import Bar

SPREAD = 0.30
FILL_WITHIN = 3600
GIVE_UP_AFTER = 24 * 3600


@dataclass(frozen=True)
class GroupSignal:
    id: int
    at: int  # UTC epoch seconds
    dir: int  # +1 buy, -1 sell
    lo: float
    hi: float
    sl: float
    tps: tuple[float, ...]

    @property
    def near(self) -> float:
        """The end of the range price reaches first: the top for a buy, the bottom for a sell."""
        return self.hi if self.dir > 0 else self.lo

    @property
    def far(self) -> float:
        return self.lo if self.dir > 0 else self.hi


@dataclass(frozen=True)
class FollowUpMsg:
    at: int
    kinds: tuple[str, ...]
    pips: float | None
    tp_index: int | None

    @property
    def closes_all(self) -> bool:
        return "close" in self.kinds or ("tp_hit" in self.kinds and self.tp_index != 1)  # "ALL TP" or "TP2 hit"

    @property
    def closes_half(self) -> bool:
        return "partial_close" in self.kinds or ("tp_hit" in self.kinds and self.tp_index == 1)


@dataclass
class Graded:
    signal: GroupSignal
    filled: bool
    entry: float = 0.0
    result: float = 0.0  # $ per ounce
    risk: float = 0.0  # $ per ounce, entry to the group's SL
    outcome: str = "not filled"
    notes: list[str] = field(default_factory=list)


def load_group(conn: sqlite3.Connection) -> tuple[list[GroupSignal], dict[int, list[FollowUpMsg]]]:
    def ts(d: str) -> int:
        return int(datetime.fromisoformat(d).timestamp())

    latest = "p.version = (SELECT MAX(version) FROM parses q WHERE q.message_id = p.message_id)"
    signals = []
    for mid, d, data in conn.execute(
        f"SELECT m.id, m.date, p.data FROM parses p JOIN messages m ON m.id = p.message_id "
        f"WHERE p.kind = 'signal' AND m.deleted_at IS NULL AND {latest} ORDER BY m.date"
    ):
        s = json.loads(data)
        signals.append(GroupSignal(mid, ts(d), 1 if s["direction"] == "buy" else -1, s["entry_low"], s["entry_high"],
                                   s["sl"], tuple(s["tps"])))
    follow: dict[int, list[FollowUpMsg]] = defaultdict(list)
    for d, data, sid in conn.execute(
        f"SELECT m.date, p.data, l.signal_id FROM parses p JOIN messages m ON m.id = p.message_id "
        f"JOIN links l ON l.followup_id = m.id WHERE p.kind = 'followup' AND {latest} ORDER BY m.date"
    ):
        f = json.loads(data)
        follow[sid].append(FollowUpMsg(ts(d), tuple(f["kinds"]), f.get("pips"), f.get("tp_index")))
    return signals, dict(follow)


def count_signals(conn: sqlite3.Connection) -> int:
    """How many signals `load_group` returns: the latest reading is a signal, and it isn't deleted."""
    latest = "p.version = (SELECT MAX(version) FROM parses q WHERE q.message_id = p.message_id)"
    return conn.execute(
        f"SELECT COUNT(*) FROM parses p JOIN messages m ON m.id = p.message_id "
        f"WHERE p.kind = 'signal' AND m.deleted_at IS NULL AND {latest}"
    ).fetchone()[0]


def _path(bar: Bar) -> list[float]:
    _, o, h, lo, c = bar
    return [o, lo, h, c] if c >= o else [o, h, lo, c]


def grade_one(s: GroupSignal, msgs: list[FollowUpMsg], m1: list[Bar], times: list[int], style: str,
              depth: float = 0.0, exits: str = "theirs", half_at: float | None = 1.0, target: float = 2.0) -> Graded:
    """`depth` (limit style): where in the range the limit sits, 0 the first price to 1 the far end.
    `exits`:
    - "theirs": TP1/TP2 and their messages
    - "fixed_r": close half at `half_at` x the risk and move the SL to entry, the rest at `target` x the risk,
      ignoring their messages. With `half_at=None` there is no half step: everything closes at `target` x the risk
    - "open_fixed": "theirs", except a signal with no TP ("TP: open") gets the fixed_r targets (1x and 2x); their
      messages still count
    - "own_tps": the copier's "group's own TPs" (Groups.mqh's SetupLevels): half at their first TP and the SL moved
      to entry, the rest at their last TP, ignoring their messages. Only TPs beyond the entry count: with one left,
      everything closes there; with none left (a market entry past them all) it isn't traded. A signal with no TP
      gets the fixed_r targets (1x and 2x)"""
    i = bisect.bisect_left(times, s.at)
    if i >= len(m1) or m1[i][0] - s.at > 300:
        return Graded(s, False, outcome="no price")

    # Entry. Prices in m1 are bids; a buy fills at the ask (bid + spread), a sell exits at the ask.
    if style == "market":
        entry = m1[i][1] + SPREAD if s.dir > 0 else m1[i][1]
        start, skip = i, 1  # the rest of the first minute after its open
    else:
        limit = s.near + (s.far - s.near) * depth
        entry = start = None
        for k in range(i, len(m1)):
            if m1[k][0] - s.at > FILL_WITHIN:
                break
            for j, px in enumerate(_path(m1[k])):
                if (s.dir > 0 and px + SPREAD <= limit) or (s.dir < 0 and px >= limit):
                    entry, start, skip = limit, k, j  # follow on from the fill
                    break
            if entry is not None:
                break
        if entry is None:
            return Graded(s, False, outcome="not filled")
    if (entry - s.sl) * s.dir <= 0:
        return Graded(s, False, outcome="already past SL")

    g = Graded(s, True, entry=entry, risk=abs(entry - s.sl))
    left, sl, half = 1.0, s.sl, False
    pending = [m for m in msgs if m.at >= (s.at if style == "market" else m1[start][0])]
    tp1 = s.tps[0] if s.tps else None
    tp2 = s.tps[1] if len(s.tps) > 1 else None
    if exits == "own_tps":
        pending = []
        first = s.tps[0] if s.tps and (s.tps[0] - entry) * s.dir > 0 else None
        last = s.tps[-1] if s.tps and (s.tps[-1] - entry) * s.dir > 0 else None
        if not s.tps:
            tp1, tp2 = entry + s.dir * g.risk, entry + s.dir * 2 * g.risk
        elif first is not None and last is not None and (last - first) * s.dir > 0:
            tp1, tp2 = first, last
        elif last is not None or first is not None:
            tp1, tp2 = (last if last is not None else first), None
        else:
            return Graded(s, False, outcome="already past their TPs")
    if exits == "fixed_r" or (exits == "open_fixed" and not s.tps):
        one, two = 1.0, 2.0
        if exits == "fixed_r":
            pending = []
            one, two = half_at, target
        if one is None:  # no half step: all out at the target, which is the only TP
            tp1, tp2 = entry + s.dir * two * g.risk, None
        else:
            tp1, tp2 = entry + s.dir * one * g.risk, entry + s.dir * two * g.risk

    def close(part: float, price: float) -> None:
        nonlocal left
        g.result += part * (price - entry) * s.dir
        left -= part

    for k in range(start, len(m1)):
        t = m1[k][0]
        path = _path(m1[k])[skip:] if k == start else _path(m1[k])
        while pending and pending[0].at <= t:  # follow-ups posted before this minute: act at its open
            m = pending.pop(0)
            px = m1[k][1] if s.dir > 0 else m1[k][1] + SPREAD
            if m.closes_all:
                close(left, px)
                g.outcome = "closed by their message"
                return g
            if m.closes_half and not half:
                close(0.5, px)
                half, sl = True, entry
        if t - s.at > GIVE_UP_AFTER:
            close(left, m1[k][1] if s.dir > 0 else m1[k][1] + SPREAD)
            g.outcome = "no exit given (closed after 24h)"
            return g
        for bid in path:
            px = bid if s.dir > 0 else bid + SPREAD
            if (px - sl) * s.dir <= 0:
                close(left, sl)
                g.outcome = "SL at entry after half" if half else "SL hit"
                return g
            if tp1 is not None and not half and (px - tp1) * s.dir >= 0:
                if tp2 is None:
                    close(left, tp1)
                    g.outcome = "TP hit"
                    return g
                close(0.5, tp1)
                half, sl = True, entry
            if tp2 is not None and (px - tp2) * s.dir >= 0:
                close(left, tp2)
                g.outcome = "TP2 hit"
                return g
    close(left, m1[-1][4])
    g.outcome = "still open"
    return g


def claims(signals: list[GroupSignal], follow: dict[int, list[FollowUpMsg]], m1: list[Bar], times: list[int]) -> list[dict]:
    """Each follow-up that names its pips, against the price at that minute."""
    out = []
    by_id = {s.id: s for s in signals}
    for sid, msgs in follow.items():
        s = by_id.get(sid)
        if s is None:
            continue
        i0 = bisect.bisect_left(times, s.at)
        for m in msgs:
            if not m.pips:
                continue
            k = bisect.bisect_right(times, m.at) - 1
            if k < i0 or k < 0 or m.at - times[k] > 300:
                continue
            px = m1[k][4]
            seg = m1[i0:k + 1]
            best_from_far = max(b[2] for b in seg) - s.far if s.dir > 0 else s.far - min(b[3] for b in seg)
            out.append({
                "claimed": m.pips / 10,
                "from_near": (px - s.near) * s.dir,
                "from_far": (px - s.far) * s.dir,
                "best_from_far": best_from_far,  # the most it could have been, from the best end of the range
            })
    return out


def _streak(results: list[float]) -> int:
    worst = cur = 0
    for r in results:
        cur = cur + 1 if r < 0 else 0
        worst = max(worst, cur)
    return worst


def _drawdown(results: list[float]) -> float:
    peak = equity = worst = 0.0
    for r in results:
        equity += r
        peak = max(peak, equity)
        worst = max(worst, peak - equity)
    return worst


def report(signals: list[GroupSignal], follow: dict[int, list[FollowUpMsg]], m1: list[Bar]) -> str:
    times = [b[0] for b in m1]
    signals = [s for s in signals if times and times[0] <= s.at <= times[-1]]
    lines = [f"The group's {len(signals)} signals, {_day(signals[0].at)} to {_day(signals[-1].at)}, "
             f"followed the way the group says (1 pip = $0.10; per 0.01 lot, 100 pips = $10)."]
    monthly: dict[str, dict[str, float]] = defaultdict(dict)
    for style, label in (("market", "In at the market when posted"), ("limit", "At their price (a limit at the near end of the range, within an hour)")):
        graded = [grade_one(s, follow.get(s.id, []), m1, times, style) for s in signals]
        done = [g for g in graded if g.filled]
        res = [g.result for g in done]
        wins = sum(1 for r in res if r > 0)
        lines += [
            "",
            f"{label}:",
            f"  Traded {len(done)} of {len(signals)}   Won {wins} ({100 * wins / max(1, len(done)):.0f}%)   "
            f"Total {sum(res) * 10:+,.0f} pips   Average {sum(res) / max(1, len(res)) * 10:+.1f} pips",
            f"  Worst losing streak {_streak(res)}   Deepest drop from a high {_drawdown(res) * 10:,.0f} pips",
        ]
        for outcome, n in Counter(g.outcome for g in graded).most_common():
            lines.append(f"    {outcome}: {n}")
        for g in done:
            month = _day(g.signal.at)[:7]
            monthly[month][style] = monthly[month].get(style, 0.0) + g.result * 10

    lines += ["", "Month     Market pips  Their-price pips"]
    for month in sorted(monthly):
        lines.append(f"{month}  {monthly[month].get('market', 0):+11,.0f}  {monthly[month].get('limit', 0):+16,.0f}")

    checks = claims(signals, follow, m1, times)
    if checks:
        n = len(checks)
        mid = sorted(c["claimed"] for c in checks)[n // 2]
        real = sorted(c["from_near"] for c in checks)[n // 2]
        real_far = sorted(c["from_far"] for c in checks)[n // 2]
        over_best = sum(1 for c in checks if c["best_from_far"] is not None and c["claimed"] > c["best_from_far"] + 1)
        lines += [
            "",
            f'Their "+X pips running" claims ({n} follow-ups), against the price at that minute:',
            f"  Typical claim {mid * 10:.0f} pips. Typical real move at that minute: {real * 10:.0f} pips from the "
            f"first price in their range, {real_far * 10:.0f} from the best one.",
            f"  Claims bigger than any price reached, even from the best end of their range: {over_best} "
            f"({100 * over_best / n:.0f}%).",
        ]
    return "\n".join(lines)


def _day(t: int) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d")
