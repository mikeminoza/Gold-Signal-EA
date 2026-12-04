"""The EA page's "work out this group's setup": a group's old signals replayed four ways (easetup.py), plus the
"system or a person?" check (groupcheck.py), in the background with progress like the Results screen.

Adding a group, or updating its setup, starts a run. A finished run is handed to `save`; with too few signals nothing is
saved and the run ends with an error that says how many there are.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from goldsignals import prices
from goldsignals.desktop.results import DAYS_AFTER, Worker, download_missing
from goldsignals.easetup import best, compare
from goldsignals.grader import load_group
from goldsignals.groupcheck import check, read_history
from goldsignals.prices import SavedPrices

log = logging.getLogger(__name__)

# Signals a group needs before an EA can be added for it. Lower than the group check's own minimum (groupcheck's
# MIN_SIGNALS, 50): between the two the setup is worked out, and the row's check says nothing yet.
ADD_NEEDS = 40


class _TooFew(Exception):
    pass


class SetupWorker(Worker):
    first_step = "Reading the group's signals…"
    thread_name = "gold-signals-ea-setup"

    def __init__(
        self,
        price_dir: Callable[[], Path],
        save: Callable[[dict], None],
        download: Callable[[str], bytes] | None = None,
        pause: float = 0.5,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        spawn: Callable[[Callable[[], None]], None] | None = None,
        min_signals: int = ADD_NEEDS,
    ):
        super().__init__(spawn)
        self._price_dir = price_dir
        self._save = save
        self._fetch = download or (lambda url: prices._download(url))  # looked up when used, so tests can stop it
        self._pause = pause  # between downloads: be gentle with the free feed
        self._now = now
        self._min = min_signals
        self._run: tuple[str, str, Path, bool] | None = None  # group, name, database, adding
        self._group: str | None = None

    def start(self, group: str, name: str, db_path: Path, adding: bool) -> dict:
        with self._lock:
            if self._running:
                return {"ok": False, "error": f"Already working out a setup for {self._run[1]}: wait for it to finish."}
            self._run = (group, name, Path(db_path), adding)
            self._group = group
        return self.refresh()

    def progress(self) -> dict:
        _, base = self._snapshot()
        with self._lock:
            group = self._group
        return {"group": group, **base}

    # --- working it out (in the background) --------------------------------------------------------------------

    def _job(self) -> None:
        error = None
        try:
            self._build()
        except _TooFew as e:
            error = str(e)
        except Exception:
            log.exception("couldn't work out a group's setup")
            error = "Couldn't work out the setup. The details are in the log."
        with self._lock:
            self._running, self._progress, self._error = False, None, error

    def _build(self) -> None:
        group, name, db_path, adding = self._run
        conn = sqlite3.connect(str(db_path), timeout=10)  # its own connection: the reader may be writing
        try:
            signals, _ = load_group(conn)
            history = read_history(conn)
        finally:
            conn.close()
        if len(signals) < self._min:
            raise _TooFew(f"Needs {self._min} signals, has {len(signals)}.")
        now = self._now()
        today = now.astimezone(UTC).date()
        today_ts = int(datetime(today.year, today.month, today.day, tzinfo=UTC).timestamp())
        cache = self._price_dir()
        first = datetime.fromtimestamp(signals[0].at, UTC).date() - timedelta(days=1)
        missed = download_missing(first, today - timedelta(days=1), cache, self._fetch, self._say, self._pause)
        warning = None
        if missed:
            warning = (f"Couldn't download {missed} days of gold prices: check your internet connection, then Update "
                       "the setup. Signals on those days aren't counted.")
        saved = SavedPrices(cache)
        self._say("Replaying the signals four ways…")
        ways = compare(signals, lambda at: saved.around(at, DAYS_AFTER), today_ts)
        self._say("Checking whether it looks like a system or a person…")
        verdict = check(history[0], history[1], saved.day)
        self._save({
            "group": group,
            "name": name,
            "adding": adding,
            "setup": best(ways).as_dict(),
            "ways": ways,
            "signals": len(signals),
            "check": ({"verdict": verdict["verdict"], "score": verdict["score"], "checked": verdict["checked"]}
                      if verdict["enough"] else None),
            "worked_at": now.isoformat(),
            "warning": warning,
        })
