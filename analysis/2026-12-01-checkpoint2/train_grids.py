"""Learning months only: the burst-fade grid in the peak hours, and the fixed-time fades after US data and the NY open.

Run from the project folder: .venv\\Scripts\\python analysis\\2026-12-01-checkpoint2\\train_grids.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from train_fade import run  # noqa: E402

print(f"{'look':>4} {'move':>4} {'window(NY)':>11} {'/day':>4} {'n':>4} {'avg':>6} {'total':>7} {'days':>4} "
      f"{'agree':>5} {'sell':>4} {'caught':>6}  passes on learning months?")
for look, moves in ((5, (4, 5, 6, 8)), (15, (6, 8, 10))):
    for move in moves:
        for a, b, label in ((8 * 60, 10 * 60, "08:00-10:00"), (7 * 60 + 30, 10 * 60 + 30, "07:30-10:30")):
            for per_day in (1, 2):
                r = run(look, move, a, b, per_day=per_day, gap=30)
                ok = r["n"] >= 30 and r["avg"] >= 3 and r["agree"] >= r["base"] + 10 and r["days"] >= 30
                print(f"{look:4d} {move:4.0f} {label:>11} {per_day:4d} {r['n']:4d} {r['avg']:+6.1f} {r['total']:+7.0f} "
                      f"{r['days']:4d} {r['agree']:4.0f}% {r['base']:3.0f}% {r['caught']:5.0f}%  {'YES' if ok else 'no'}")

print(f"\n{'fixed time (NY)':>16} {'fades':>16} {'n':>4} {'avg':>6} {'total':>7} {'days':>4} {'agree':>5} {'sell':>4}")
for at, look, label in ((8 * 60 + 40, 10, "08:30-08:40 move"), (8 * 60 + 45, 15, "08:30-08:45 move"),
                        (9 * 60 + 40, 10, "09:30-09:40 move"), (9 * 60 + 45, 15, "09:30-09:45 move")):
    r = run(look, 0.01, at, at, per_day=1, gap=30)
    print(f"{at // 60:02d}:{at % 60:02d}{'':>11} {label:>16} {r['n']:4d} {r['avg']:+6.1f} {r['total']:+7.0f} "
          f"{r['days']:4d} {r['agree']:4.0f}% {r['base']:3.0f}%")
