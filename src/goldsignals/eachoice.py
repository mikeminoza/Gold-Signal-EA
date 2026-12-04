"""Which EA trades: the choice made in the app's Settings, written for both EAs to read.

The file is Common\\Files\\GoldSignals\\ea_choice.txt in MT5's shared folder. ASCII, CRLF, one key=value per line:
    version=1
    use=copier                  none, copier (GoldGroupCopier) or zone (GoldZoneSignals)
    time_utc=2026-12-03 09:41:07
and, after the app's own Auto trade switch was used, a request for one EA (the four lines together):
    auto=on                     on or off
    auto_ea=copier              the EA it's for
    auto_account=87654321       the account the app showed (a live one was confirmed in the app)
    auto_id=1796290867          when it was asked, seconds since 1970 UTC: an EA does a request once, while it's new
Each EA reads it every second (mql5/*/Choice.mqh) and trades only when it's the one chosen and its own Auto trade
button is ON. An EA that finds no file trades as it did before the switch existed.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from goldsignals.copier import replace_file
from goldsignals.zoneea import common_files

CHOICES = ("none", "copier", "zone")
DEFAULT = "none"  # until the user picks one, no EA trades
LABELS = {"none": "No EA", "copier": "GoldGroupCopier", "zone": "GoldZoneSignals"}
CHOICE_FILE = "ea_choice.txt"


@dataclass(frozen=True)
class AutoRequest:
    """The app's Auto trade switch, used: turn `ea`'s Auto trade on or off, on the account the app showed."""

    on: bool
    ea: str  # "copier" or "zone"
    account: str
    id: int  # when it was asked, seconds since 1970 UTC

    def lines(self) -> dict[str, str]:
        return {"auto": "on" if self.on else "off", "auto_ea": self.ea, "auto_account": self.account,
                "auto_id": str(self.id)}


def render_choice(use: str, now: datetime, auto: AutoRequest | None = None) -> str:
    request = "".join(f"{key}={value}\r\n" for key, value in auto.lines().items()) if auto else ""
    return f"version=1\r\nuse={use}\r\ntime_utc={now.astimezone(UTC):%Y-%m-%d %H:%M:%S}\r\n{request}"


def choice_path(appdata: Path) -> Path:
    return common_files(Path(appdata)) / "GoldSignals" / CHOICE_FILE


def read_choice_values(appdata: Path) -> dict[str, str] | None:
    """Every key=value in the file (the first of a repeated key), or None when there's no file or it can't be read."""
    try:
        text = choice_path(appdata).read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values.setdefault(key.strip(), value.strip())
    return values


def read_choice_file(appdata: Path) -> str | None:
    """The `use=` value in the file, or None when there's no file or it can't be read."""
    return (read_choice_values(appdata) or {}).get("use")


class ChoiceWriter:
    """Keeps the file saying the app's choice: written when it's missing or says something else. Never raises for a
    file it can't write: `error` says why, and the next call tries again."""

    def __init__(self, appdata: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 sleep: Callable[[float], None] = time.sleep):
        self._appdata = Path(appdata)
        self._now = now
        self._sleep = sleep
        self.error: str | None = None

    def ensure(self, use: str, auto: AutoRequest | None = None) -> bool:
        """True when it wrote the file. Nothing is written while MT5 isn't installed on this PC. `auto`: the Auto
        trade request the file should carry (None: none)."""
        if use not in CHOICES:
            raise ValueError(f"unknown EA choice: {use!r}")
        want = {"use": use, **(auto.lines() if auto else {})}
        have = read_choice_values(self._appdata)
        same = have is not None and {k: v for k, v in have.items() if k == "use" or k.startswith("auto")} == want
        if not common_files(self._appdata).parent.is_dir() or same:
            self.error = None
            return False
        path = choice_path(self._appdata)
        try:
            replace_file(path, render_choice(use, self._now(), auto), "ea_choice.tmp", sleep=self._sleep)
        except OSError as e:
            self.error = f"Couldn't write {path} ({e}). Trying again in a few seconds."
            return False
        self.error = None
        return True
