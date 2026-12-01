"""Compares the GoldZoneSignals EA's signal log with the group's real signals.

The EA (mql5/GoldZoneSignals.mq5) writes one `signal` row per signal and one `result` row when it ends. Run it in the
MT5 Strategy Tester over the group's history, then this report says how much of the group's trading it reproduces
and how its own signals did.
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median


@dataclass(frozen=True)
class Call:
    at: datetime
    direction: str
    entry: float  # where price was when the signal was given (the near end of the entry range)
    ref: str  # EA signal id, or group message id
    sl: float | None = None


def default_log_path() -> Path:
    """Where the Strategy Tester's run of the EA leaves its log (MT5's shared Common\\Files folder)."""
    return Path(os.environ.get("APPDATA", "")) / "MetaQuotes" / "Terminal" / "Common" / "Files" / "Tester_GoldZoneSignals.csv"


def read_ea_log(path: Path) -> tuple[list[Call], dict[str, dict]]:
    """The EA's signals, and each one's result row (by signal id) when it has ended."""
    calls: list[Call] = []
    results: dict[str, dict] = {}
    with path.open(newline="", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            when = datetime.strptime(row["time_utc"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
            if row["event"] == "signal":
                calls.append(Call(when, row["direction"], float(row["entry"]), row["id"]))
            elif row["event"] == "result":
                results[row["id"]] = row
    return calls, results


def read_group_calls(conn: sqlite3.Connection) -> list[Call]:
    calls = []
    rows = conn.execute(
        "SELECT m.id, m.date, p.data FROM parses p JOIN messages m ON m.id = p.message_id "
        "WHERE p.kind = 'signal' AND m.deleted_at IS NULL "
        "AND p.version = (SELECT MAX(version) FROM parses q WHERE q.message_id = p.message_id) ORDER BY m.date"
    )
    for mid, date, data in rows:
        s = json.loads(data)
        near = s["entry_high"] if s["direction"] == "buy" else s["entry_low"]
        calls.append(Call(datetime.fromisoformat(date), s["direction"], float(near), str(mid), float(s["sl"])))
    return calls


def match(ea: list[Call], group: list[Call], window: timedelta) -> list[tuple[Call, Call]]:
    """Pairs each EA signal with at most one group signal in the same direction within the window, closest first."""
    pairs = sorted(
        ((abs(e.at - g.at), i, j) for i, e in enumerate(ea) for j, g in enumerate(group)
         if e.direction == g.direction and abs(e.at - g.at) <= window),
    )
    used_e: set[int] = set()
    used_g: set[int] = set()
    out = []
    for _, i, j in pairs:
        if i not in used_e and j not in used_g:
            used_e.add(i)
            used_g.add(j)
            out.append((ea[i], group[j]))
    return sorted(out, key=lambda p: p[0].at)


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def _results(title: str, total: int, done: list[dict]) -> list[str]:
    if not done:
        return []
    usd = [float(r["result_usd"]) for r in done]
    wins = sum(1 for u in usd if u > 0)
    lines = [
        "",
        title,
        f"  Finished: {len(done)} of {total}   Won: {wins} ({_pct(wins, len(done))})   "
        f"Total: {sum(usd) * 10:+.0f} pips   Average: {sum(usd) / len(usd) * 10:+.1f} pips",
    ]
    for outcome, n in Counter(r["outcome"] for r in done).most_common():
        lines.append(f"  {outcome}: {n}")
    return lines


def _pips(rows: list[dict]) -> float:
    return sum(float(r["result_usd"]) for r in rows) * 10


def compare_report(
    ea: list[Call],
    results: dict[str, dict],
    group: list[Call],
    window_minutes: int = 60,
    group_results: dict[str, dict] | None = None,
    period: tuple[datetime, datetime] | None = None,
) -> str:
    """`group_results`: the group's signals followed with the same exits (zonereplay.grade), by message id.
    `period`: the dates the EA ran over (start, end of the last day); without it, the EA's first to last signal."""
    if not ea:
        return "The EA log has no signals. Check the Strategy Tester ran over the right dates on XAUUSD."
    if period:
        start, end = period
    else:
        start = min(c.at for c in ea).replace(hour=0, minute=0)
        end = max(max(c.at for c in ea), max((datetime.strptime(r["time_utc"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
                                              for r in results.values()), default=start)) + timedelta(days=1)
    group = [g for g in group if start <= g.at < end]
    pairs = match(ea, group, timedelta(minutes=window_minutes))

    lines = [
        f"EA signals vs the group, {start:%Y-%m-%d} to {end - timedelta(minutes=1):%Y-%m-%d} (a match is the same direction within "
        f"{window_minutes} minutes)",
        "",
        f"EA signals:     {len(ea)}  ({Counter(c.direction for c in ea)['buy']} buy, "
        f"{Counter(c.direction for c in ea)['sell']} sell)",
        f"Group signals:  {len(group)}  ({Counter(c.direction for c in group)['buy']} buy, "
        f"{Counter(c.direction for c in group)['sell']} sell)",
        f"Matched:        {len(pairs)}",
        f"  The EA caught {_pct(len(pairs), len(group))} of the group's signals.",
        f"  The group also called {_pct(len(pairs), len(ea))} of the EA's signals.",
    ]
    if pairs:
        gaps = [abs((e.at - g.at).total_seconds()) / 60 for e, g in pairs]
        prices = [abs(e.entry - g.entry) for e, g in pairs]
        lines.append(f"  Matched pairs: typically {median(gaps):.0f} min apart, entries ${median(prices):.2f} apart.")

    # Opposite calls: the EA said the other way near a group signal
    opposite = sum(
        1 for e in ea if any(g.direction != e.direction and abs(e.at - g.at) <= timedelta(minutes=window_minutes)
                             for g in group)
        and not any(e is p[0] for p in pairs)
    )
    lines.append(f"  EA signals opposite to a group signal nearby: {opposite}")

    lines += _results("How the EA's signals did (in at the market, its own SL; per ounce, 1 pip = $0.10):",
                      len(ea), [results[c.ref] for c in ea if c.ref in results])
    graded = group_results or {}
    lines += _results("How the group's signals did with the same exits (in at the market when posted, the group's SL):",
                      len(group), [graded[g.ref] for g in group if g.ref in graded])
    lines.append("  (Exits for both: close half at +$12 and move the SL to entry, close all at +$25, or close at "
                 "17:00 UTC.)")

    by_month: dict[str, list] = defaultdict(lambda: [0, 0, 0, [], []])
    for c in ea:
        by_month[f"{c.at:%Y-%m}"][0] += 1
        if c.ref in results:
            by_month[f"{c.at:%Y-%m}"][3].append(results[c.ref])
    for g in group:
        by_month[f"{g.at:%Y-%m}"][1] += 1
        if g.ref in graded:
            by_month[f"{g.at:%Y-%m}"][4].append(graded[g.ref])
    for e, _ in pairs:
        by_month[f"{e.at:%Y-%m}"][2] += 1
    lines += ["", "Month     EA  Group  Matched   EA pips  Group pips"]
    for month in sorted(by_month):
        n_ea, n_group, n_match, ea_rows, group_rows = by_month[month]
        group_pips = f"{_pips(group_rows):+10.0f}" if graded else "         -"
        lines.append(f"{month}  {n_ea:4d}  {n_group:5d}  {n_match:7d}  {_pips(ea_rows):+8.0f}  {group_pips}")
    return "\n".join(lines)
