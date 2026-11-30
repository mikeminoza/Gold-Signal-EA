"""Daily backups of the data folder (by default into OneDrive), safe while the app is running.

Each backup is one zip: every database copied with SQLite's own backup method (a plain file copy
of a database in use can be incomplete, because recent writes sit in the -wal file), plus photos
and exports. The Telegram login (*.session) is left out on purpose: in a cloud folder it would let
anyone holding it use the account, and signing in again recreates it.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

PREFIX = "GoldSignals-backup-"
EVERY = timedelta(hours=24)
KEEP = 14
_FOLDERS = ("photos", "exports")


def default_backup_dir() -> Path | None:
    """`<OneDrive>/Gold Signals backups`, or None when this PC has no OneDrive folder."""
    root = os.environ.get("OneDrive")
    candidates = [Path(root)] if root else []
    candidates.append(Path.home() / "OneDrive")
    for c in candidates:
        if c.is_dir():
            return c / "Gold Signals backups"
    return None


def due(last_backup_at: str | None, now: datetime) -> bool:
    if not last_backup_at:
        return True
    try:
        return now - datetime.fromisoformat(last_backup_at) >= EVERY
    except ValueError:
        return True


def backup_data(data_dir: Path, dest_dir: Path, now: datetime, keep: int = KEEP) -> Path:
    """Write one backup zip into dest_dir, prune old ones, and return the zip's path."""
    data_dir, dest_dir = Path(data_dir), Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    final = dest_dir / f"{PREFIX}{now.astimezone():%Y-%m-%d_%H%M}.zip"
    partial = final.with_suffix(".zip.part")  # OneDrive never syncs a half-written zip as "the" backup
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as z:
        for db in sorted(data_dir.glob("*.db")):
            copy = Path(tmp) / db.name
            src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            dst = sqlite3.connect(copy)
            try:
                src.backup(dst)  # consistent, includes what's still in the -wal file
            finally:
                dst.close()
                src.close()
            z.write(copy, db.name)
        for folder in _FOLDERS:
            for f in sorted((data_dir / folder).rglob("*")) if (data_dir / folder).is_dir() else []:
                if f.is_file():
                    z.write(f, f.relative_to(data_dir).as_posix())
    os.replace(partial, final)
    for old in sorted(dest_dir.glob(f"{PREFIX}*.zip"))[:-keep]:  # names sort by date
        old.unlink(missing_ok=True)
    return final
