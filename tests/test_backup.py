import sqlite3
import zipfile
from datetime import UTC, datetime, timedelta

from conftest import T0
from goldsignals.backup import backup_data, default_backup_dir, due
from goldsignals.db import connect, save_message
from goldsignals.models import RawMessage


def make_data(tmp_path):
    data = tmp_path / "data"
    conn = connect(data / "gold-1001.db")  # WAL mode, still open while we back up
    save_message(conn, RawMessage(1, T0, "Gold buy now @ 2645-2650"))
    connect(data / "app.db").close()
    (data / "photos").mkdir()
    (data / "photos" / "1.jpg").write_bytes(b"jpg")
    (data / "exports").mkdir()
    (data / "exports" / "ea.csv").write_text("a,b\n")
    (data / "logs").mkdir()
    (data / "logs" / "desktop.log").write_text("log")
    (data / "user.session").write_text("SECRET LOGIN")
    (data / "user.authorized").write_text("signed in")
    return data, conn


def test_backup_zip_has_history_but_not_the_login(tmp_path):
    data, conn = make_data(tmp_path)
    dest = tmp_path / "OneDrive" / "Gold Signals backups"
    path = backup_data(data, dest, T0)
    assert path.parent == dest and path.name == f"GoldSignals-backup-{T0.astimezone():%Y-%m-%d_%H%M}.zip"  # local time
    names = set(zipfile.ZipFile(path).namelist())
    assert {"gold-1001.db", "app.db", "photos/1.jpg", "exports/ea.csv"} <= names
    assert not any(n.endswith((".session", ".authorized", "-wal", "-shm")) or n.startswith("logs/") for n in names)
    conn.close()


def test_backed_up_database_is_complete_while_in_use(tmp_path):
    data, conn = make_data(tmp_path)  # the message sits in the WAL, not yet in the main file
    path = backup_data(data, tmp_path / "out", T0)
    out = tmp_path / "restored.db"
    out.write_bytes(zipfile.ZipFile(path).read("gold-1001.db"))
    assert sqlite3.connect(out).execute("SELECT text FROM messages WHERE id = 1").fetchone() == ("Gold buy now @ 2645-2650",)
    conn.close()


def test_keeps_only_the_newest_backups(tmp_path):
    data, conn = make_data(tmp_path)
    dest = tmp_path / "out"
    for day in range(16):
        backup_data(data, dest, T0 + timedelta(days=day), keep=14)
    kept = sorted(p.name for p in dest.glob("GoldSignals-backup-*.zip"))
    assert len(kept) == 14 and kept[0] == f"GoldSignals-backup-{(T0 + timedelta(days=2)).astimezone():%Y-%m-%d_%H%M}.zip"
    (dest / "my-notes.txt").write_text("not ours")
    backup_data(data, dest, T0 + timedelta(days=20), keep=14)
    assert (dest / "my-notes.txt").exists()  # only our own zips are ever deleted
    conn.close()


def test_default_dir_is_in_onedrive(tmp_path, monkeypatch):
    monkeypatch.setenv("OneDrive", str(tmp_path / "OneDrive"))
    (tmp_path / "OneDrive").mkdir()
    assert default_backup_dir() == tmp_path / "OneDrive" / "Gold Signals backups"
    monkeypatch.delenv("OneDrive")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "nohome")
    assert default_backup_dir() is None


def test_due_after_a_day():
    now = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
    assert due(None, now) is True
    assert due((now - timedelta(hours=23)).isoformat(), now) is False
    assert due((now - timedelta(hours=25)).isoformat(), now) is True
