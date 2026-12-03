"""Which EA trades: the choice made in the app's Settings, written for both EAs to read.

The file is Common\\Files\\GoldSignals\\ea_choice.txt in MT5's shared folder. ASCII, CRLF, one key=value per line:
    version=1
    use=copier                  none, copier (GoldGroupCopier) or zone (GoldZoneSignals)
    time_utc=2026-12-03 09:41:07
Each EA reads it every second (mql5/*/Choice.mqh) and trades only when it's the one chosen and its own Auto trade
button is ON. An EA that finds no file trades as it did before the switch existed.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from goldsignals.copier import replace_file
from goldsignals.zoneea import common_files

CHOICES = ("none", "copier", "zone")
DEFAULT = "none"  # until the user picks one, no EA trades
LABELS = {"none": "No EA", "copier": "GoldGroupCopier", "zone": "GoldZoneSignals"}
CHOICE_FILE = "ea_choice.txt"


def render_choice(use: str, now: datetime) -> str:
    return f"version=1\r\nuse={use}\r\ntime_utc={now.astimezone(UTC):%Y-%m-%d %H:%M:%S}\r\n"


def choice_path(appdata: Path) -> Path:
    return common_files(Path(appdata)) / "GoldSignals" / CHOICE_FILE


def read_choice_file(appdata: Path) -> str | None:
    """The `use=` value in the file, or None when there's no file or it can't be read."""
    try:
        text = choice_path(appdata).read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "use":
            return value.strip()
    return None


class ChoiceWriter:
    """Keeps the file saying the app's choice: written when it's missing or says something else. Never raises for a
    file it can't write: `error` says why, and the next call tries again."""

    def __init__(self, appdata: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 sleep: Callable[[float], None] = time.sleep):
        self._appdata = Path(appdata)
        self._now = now
        self._sleep = sleep
        self.error: str | None = None

    def ensure(self, use: str) -> bool:
        """True when it wrote the file. Nothing is written while MT5 isn't installed on this PC."""
        if use not in CHOICES:
            raise ValueError(f"unknown EA choice: {use!r}")
        if not common_files(self._appdata).parent.is_dir() or read_choice_file(self._appdata) == use:
            self.error = None
            return False
        path = choice_path(self._appdata)
        try:
            replace_file(path, render_choice(use, self._now()), "ea_choice.tmp", sleep=self._sleep)
        except OSError as e:
            self.error = f"Couldn't write {path} ({e}). Trying again in a few seconds."
            return False
        self.error = None
        return True
