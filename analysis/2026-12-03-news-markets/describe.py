"""Part 1 of the pass bar: for each measure, its median in the bursts they traded and in the ones they skipped, and how
well it tells them apart (the chance a traded burst scores higher than a skipped one, ties half; 0.5 tells nothing).
Learning months only.

Run:  .venv/Scripts/python analysis/2026-12-03-news-markets/describe.py
"""
import sys
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bursts import learning_bursts  # noqa: E402

MEASURES = [
    ("dollar_confirms", "Dollar explains gold's move (typical units)"),
    ("bonds_confirm", "Bonds go with gold's move (typical units)"),
    ("stocks_same", "Stocks move the same way as gold (typical units)"),
    ("news_jump", "Dollar jump after 08:30 / 10:00 (5-minute units)"),
    ("news_minutes", "Minutes since the latest release"),
    ("size", "For reference: gold's own 15-minute move ($), looked at on 12-01"),
]


def separation(taken: list[float], skipped: list[float]) -> float | None:
    if not taken or not skipped:
        return None
    wins = sum((a > b) + 0.5 * (a == b) for a in taken for b in skipped)
    return wins / (len(taken) * len(skipped))


def main() -> None:
    bursts = learning_bursts()
    print(f"{'measure':52} {'traded':>13} {'skipped':>13} {'separation':>10}")
    for key, label in MEASURES:
        taken = [b[key] for b in bursts if b["theirs"] and b[key] is not None]
        skipped = [b[key] for b in bursts if not b["theirs"] and b[key] is not None]
        s = separation(taken, skipped)
        flag = "  <- worth noting" if s is not None and (s >= 0.65 or s <= 0.35) else ""
        med = lambda xs: f"{median(xs):+6.2f} ({len(xs):4d})" if xs else "      -      "  # noqa: E731
        print(f"{label:52} {med(taken):>13} {med(skipped):>13} {"-" if s is None else f"{s:.2f}":>10}{flag}")


if __name__ == "__main__":
    main()
