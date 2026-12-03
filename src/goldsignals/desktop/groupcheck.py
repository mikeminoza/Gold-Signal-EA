"""The Results screen's "Can this group's strategy be copied?": groupcheck.py's signs and verdict, worked out in the
background from the group's saved history and the gold prices Results already saved (nothing is downloaded here)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from goldsignals.desktop.results import Worker
from goldsignals.groupcheck import MIN_SIGNALS, check, read_history
from goldsignals.prices import SavedPrices


class GroupCheck(Worker):
    first_step = "Reading the group's history…"
    thread_name = "gold-signals-group-check"

    def __init__(
        self,
        db_path: Callable[[], Path | None],
        price_dir: Callable[[], Path],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ):
        super().__init__(spawn)
        self._db_path = db_path  # the group's database, or None before the group is connected
        self._price_dir = price_dir
        self._now = now

    def _build(self) -> dict:
        path = self._db_path()
        if path is None or not Path(path).exists():
            return {"no_group": True}
        conn = sqlite3.connect(str(path), timeout=10)  # its own connection: the reader may be writing
        try:
            signals, chatter = read_history(conn)
        finally:
            conn.close()
        self._say("Checking the signals against the gold prices…")
        return {**check(signals, chatter, SavedPrices(self._price_dir()).day), "updated_at": self._now().isoformat()}

    def get(self) -> dict:
        data, base = self._snapshot()
        none = {"enough": False, "signals": 0, "needed": MIN_SIGNALS, "verdict": None, "signs": []}
        if data is None:
            return {**base, **none, "state": "loading" if base["running"] else "error" if base["error"] else "none"}
        if data.get("no_group"):
            return {**base, **none, "state": "no_group"}
        return {**base, **data, "state": "ready"}
