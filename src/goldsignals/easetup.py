"""The four ways the copier can trade a group's signals, and which one did best on the group's old signals.

A way is an entry (a limit at their price, or at the market) and exits (half at 1x the risk and the rest at 2x, or all
at 1x). Each is graded by `grader.grade_one` on the same signals, ignoring the group's TPs and messages.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from goldsignals.grader import GroupSignal, grade_one
from goldsignals.prices import Bar

ENTRIES = ("limit", "market")
EXITS = ("half", "all1")
_ENTRY_WORDS = {"limit": "at their price", "market": "at the market"}
_EXIT_WORDS = {"half": "half at 1x, rest at 2x", "all1": "all at 1x"}


@dataclass(frozen=True)
class Setup:
    entry: str
    exits: str

    @property
    def label(self) -> str:
        return f"{_ENTRY_WORDS[self.entry]}, {_EXIT_WORDS[self.exits]}"

    def grade_options(self) -> dict:
        """Keyword arguments for `grader.grade_one`."""
        half = self.exits == "half"
        return {"style": self.entry, "exits": "fixed_r", "half_at": 1.0 if half else None, "target": 2.0 if half else 1.0}

    def as_dict(self) -> dict:
        return {"entry": self.entry, "exits": self.exits}

    @staticmethod
    def from_dict(d: dict) -> Setup | None:
        """The setup saved as `as_dict` gave it; None for anything else (a damaged saved row included)."""
        if not isinstance(d, dict):
            return None
        entry, exits = d.get("entry"), d.get("exits")
        return Setup(entry, exits) if entry in ENTRIES and exits in EXITS else None


TODAY = Setup("limit", "half")
WAYS = (TODAY, Setup("limit", "all1"), Setup("market", "half"), Setup("market", "all1"))


def compare(signals: list[GroupSignal], bars_around: Callable[[int], list[Bar]], today_ts: int) -> list[dict]:
    """Each way graded on the same signals, in `WAYS` order. A trade counts the way Results counts it: filled, and not
    still open. `today_ts` is the start of today: a signal from today has no prices yet and so isn't traded."""
    results: list[list[float]] = [[] for _ in WAYS]
    for s in signals:
        bars = bars_around(s.at) or []
        times = [b[0] for b in bars]
        for done, way in zip(results, WAYS):
            g = grade_one(s, [], bars, times, **way.grade_options())
            if g.filled and g.outcome != "still open":
                done.append(g.result)
    out = []
    for way, done in zip(WAYS, results):
        won = sum(1 for r in done if r > 0)
        out.append({**way.as_dict(), "label": way.label, "signals": len(signals), "traded": len(done), "won": won,
                    "win_rate": round(100 * won / len(done)) if done else None, "pips": round(sum(done) * 10)})
    return out


def best(ways: list[dict]) -> Setup:
    """The way with the most pips; a tie goes to the earlier way, so today's way keeps trading unchanged."""
    top = max(range(len(ways)), key=lambda i: (ways[i]["pips"], -i))
    return WAYS[top]
