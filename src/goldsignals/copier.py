"""The GoldGroupCopier EA, seen from the app: the signals file the app writes for it, its status, and what it did.

The copier places the group's own signals in MT5 the tested way (the grader's `style="limit", exits="fixed_r"`): a
limit at the first price of the range for an hour, the group's SL, half closed and the SL moved to entry at 1x the
risk, the rest at 2x the risk or 24 hours after the post. It decides nothing itself: the app tells it the signals.

While the app runs in Live mode, it writes the group's signals from the last 26 hours to MT5's shared Common\\Files
folder (GoldSignals\\group_signals.csv). It checks every 2 seconds and rewrites the file when it changed, and every 30
seconds anyway, so the EA can tell the app is running. Each write goes to a temporary file first, then replaces the
old one, so the EA never reads half a file (it also waits for the "end" line). The format, which
mql5/GoldGroupCopier/Feed.mqh reads:

    feed,2,2026-12-03 09:41:07,-100123,-100123,limit,half      format 2, written at this time (UTC), the group read,
                                                               the group in use, its entry and exits
    feed,2,2026-12-03 09:41:07,-100123,,,                      no group's EA in use
    id,rev,posted_utc,direction,entry_low,entry_high,sl,state  the header
    812,1a2b3c4d,2026-12-03 09:41:02,buy,4180.00,4185.00,4175.00,ok
    end

When the setup's exits are "group" (the group's own TPs), the header and each line end with two more fields,
`tp1,tp_last`: their first and last TP (0.00 for none), and `rev` then changes with them too.

The copier checks that both groups match before it trades. Its lines in copier_trades.csv end with the group key
(`group_key`: FNV-1a of the group); lines from copier 1.00 have no key. `rev` changes when the signal's direction, range or SL change (the group edited it, or its reading was fixed). `state`:
ok; deleted (the group deleted it, or it's no longer read as a signal); skip (you clicked "I didn't take it"); app (you
placed it from the app, so the copier must not place it too).

The EA writes back GoldSignals\\copier.txt (its status, in the zone EA's ea.txt format plus `feed_utc`, `waiting` and
`open`) and adds a line to GoldSignals\\copier_trades.csv each time it does something with a signal (see
mql5/GoldGroupCopier/Status.mqh for the states). Practice mode never writes its signals (they aren't real): its file
holds none and names no group's EA in use (`feed,2,<t>,<group read>,,,`), so the copier places nothing and deletes
its waiting limits.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from goldsignals.db import to_iso
from goldsignals.easetup import Setup
from goldsignals.zoneea import EaStatus, common_files, status_summary

EA_NAME = "GoldGroupCopier"
FOLDER = "GoldSignals"
FEED_FILE = "group_signals.csv"
FEED_TMP = "group_signals.tmp"
TESTER_FEED_FILE = "Tester_group_signals.csv"  # in Common\Files itself, where the Strategy Tester's EA reads it
STATUS_FILE = "copier.txt"
TRADES_FILE = "copier_trades.csv"
FEED_HOURS = 26  # signals this recent go in the file: the EA acts in a signal's first hour, and closes at 24 h
HEARTBEAT = timedelta(seconds=30)  # rewritten at least this often, so the EA can tell the app is running
FEED_EVERY = 2.0  # seconds between checks
FEED_STALE = timedelta(minutes=2)  # the EA last read a file older than this: it isn't reading the app's signals
FILL_MINUTES = 60  # the EA's default InpFillMinutes: a signal older than this isn't placed any more
ACTIVE = ("placed", "filled", "half")  # the copier has the signal's trade waiting or open in MT5
NOT_SEEN = f"The copier hasn't run yet: attach {EA_NAME} to an XAUUSD chart."
TOO_OLD = f"{EA_NAME} in MT5 is too old to read the app's signals: click Update in MT5"
STATES = ("ok", "deleted", "skip", "app")
_HEADER = "id,rev,posted_utc,direction,entry_low,entry_high,sl,state"
_NL = "\r\n"  # MT5 reads a text file's lines up to \r\n


@dataclass(frozen=True)
class FeedRow:
    id: int
    posted: datetime  # UTC
    direction: str  # "buy" or "sell"
    entry_low: float
    entry_high: float
    sl: float
    state: str  # STATES
    tps: tuple[float, ...] = ()  # the group's own TPs, in their order (none: "TP: open")

    @property
    def tp_ends(self) -> tuple[float, float]:
        """Their first and last TP, the two the copier's "group's own TPs" exits use; 0 for none."""
        return (self.tps[0], self.tps[-1]) if self.tps else (0.0, 0.0)

    @property
    def rev_with_tps(self) -> str:
        """`rev` for a setup with the group's own TPs: it also changes when their first or last TP does."""
        key = f"{self.rev}|{self.tp_ends[0]:.2f}|{self.tp_ends[1]:.2f}"
        return hashlib.sha1(key.encode()).hexdigest()[:8]

    @property
    def rev(self) -> str:
        """8 hex digits that change when what the EA trades changes: the direction, the range or the SL."""
        key = f"{self.direction}|{self.entry_low:.2f}|{self.entry_high:.2f}|{self.sl:.2f}"
        return hashlib.sha1(key.encode()).hexdigest()[:8]

    def line(self, own_tps: bool = False) -> str:
        """`own_tps`: for a setup with the group's own TPs, the line ends with their first and last TP."""
        rev = self.rev_with_tps if own_tps else self.rev
        tps = f",{self.tp_ends[0]:.2f},{self.tp_ends[1]:.2f}" if own_tps else ""
        return (f"{self.id},{rev},{stamp(self.posted)},{self.direction},{self.entry_low:.2f},{self.entry_high:.2f},"
                f"{self.sl:.2f},{self.state}{tps}")


def stamp(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def feed_rows(conn: sqlite3.Connection, since: datetime | None, current_only: bool = False) -> list[FeedRow]:
    """Every message read as a signal at some time, posted since `since` (all of them when None), oldest first. Its
    numbers are from its latest reading as a signal; its state from its latest reading, whether it was deleted, and
    whether you marked it not taken or placed it from the app. `current_only`: only those still signals now, all
    "ok" (the Strategy Tester's file: the group's history as the grader reads it)."""
    rows = conn.execute(
        "SELECT m.id, m.date, m.deleted_at,"
        " (SELECT kind FROM parses p WHERE p.message_id = m.id ORDER BY p.version DESC LIMIT 1),"
        " (SELECT data FROM parses p WHERE p.message_id = m.id AND p.kind = 'signal' ORDER BY p.version DESC LIMIT 1),"
        " EXISTS (SELECT 1 FROM not_taken n WHERE n.signal_id = m.id),"
        " EXISTS (SELECT 1 FROM orders o WHERE o.signal_id = m.id)"
        " FROM messages m"
        " WHERE EXISTS (SELECT 1 FROM parses p WHERE p.message_id = m.id AND p.kind = 'signal') AND m.date >= ?"
        " ORDER BY m.date, m.id",
        (to_iso(since) if since is not None else "",),
    ).fetchall()
    out = []
    for mid, date, deleted_at, kind, data, not_taken, placed in rows:
        s = json.loads(data)
        if s.get("direction") not in ("buy", "sell") or s.get("sl") is None:
            continue
        gone = deleted_at is not None or kind != "signal"
        if current_only and gone:
            continue
        state = "ok" if current_only else "deleted" if gone else "app" if placed else "skip" if not_taken else "ok"
        lo, hi = sorted((float(s["entry_low"]), float(s["entry_high"])))
        out.append(FeedRow(int(mid), datetime.fromisoformat(date).astimezone(UTC), s["direction"], lo, hi,
                           float(s["sl"]), state, tuple(float(tp) for tp in s.get("tps") or ())))
    return out


def group_key(group: str) -> str:
    """The copier's GroupKey: FNV-1a (32 bits) over the group's UTF-8 bytes, as 8 hex digits. "" for no group."""
    if not group:
        return ""
    h = 2166136261
    for b in group.encode("utf-8"):
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return f"{h:08X}"


@dataclass(frozen=True)
class FeedHead:
    """The file's first line: the group the app reads, the group whose EA is in use (its setup follows), or "" and
    None when no group's EA is in use."""

    group: str
    setup_group: str
    setup: Setup | None

    def line(self, written: datetime) -> str:
        entry, exits = (self.setup.entry, self.setup.exits) if self.setup else ("", "")
        return f"feed,2,{stamp(written)},{self.group},{self.setup_group},{entry},{exits}"


def render_feed(rows: list[FeedRow], written: datetime, head: FeedHead) -> str:
    own_tps = head.setup is not None and head.setup.exits == "group"
    header = _HEADER + ",tp1,tp_last" if own_tps else _HEADER
    return _NL.join([head.line(written), header, *(r.line(own_tps) for r in rows), "end"]) + _NL


def replace_file(target: Path, text: str, tmp_name: str, attempts: int = 5, pause: float = 0.05,
                 sleep: Callable[[float], None] = time.sleep) -> None:
    """Write `text` (ASCII) to a temporary file next to `target`, then move it over `target`. The EA may have the
    file open for a moment (Windows then refuses the move): tried a few times. Raises OSError when it can't."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(tmp_name)
    tmp.write_bytes(text.encode("ascii", errors="replace"))
    for attempt in range(attempts):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            sleep(pause)


class FeedWriter:
    """Keeps Common\\Files\\GoldSignals\\group_signals.csv up to date. `tick` is called every 2 seconds with the live
    database; it rewrites the file when the signals changed, or HEARTBEAT after the last write."""

    def __init__(self, appdata: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 sleep: Callable[[float], None] = time.sleep):
        self._appdata = Path(appdata)
        self._now = now
        self._sleep = sleep
        self._body: tuple[FeedHead, str] | None = None  # the head and rows last written
        self.written_at: datetime | None = None  # when the file was last written, UTC
        self.signals = 0  # rows in it
        self.error: str | None = None  # why the last write failed

    @property
    def path(self) -> Path:
        return common_files(self._appdata) / FOLDER / FEED_FILE

    def mt5_here(self) -> bool:
        """MT5's shared folder is on this PC (some MT5 was installed)."""
        return common_files(self._appdata).parent.is_dir()

    def since(self) -> datetime:
        return self._now() - timedelta(hours=FEED_HOURS)

    def tick(self, conn: sqlite3.Connection, head: FeedHead) -> bool:
        """True when it wrote the file."""
        return self.offer(feed_rows(conn, self.since()), head)

    def offer(self, rows: list[FeedRow], head: FeedHead) -> bool:
        """The signals now (feed_rows since `since()`) under `head`: written when either changed, or HEARTBEAT after
        the last write. True when it wrote the file."""
        if not self.mt5_here():
            return False
        now = self._now()
        body = (head, _NL.join(r.line() for r in rows))
        if body == self._body and self.written_at is not None and now - self.written_at < HEARTBEAT:
            return False
        try:
            replace_file(self.path, render_feed(rows, now, head), FEED_TMP, sleep=self._sleep)
        except OSError as e:
            self.error = f"Couldn't write {self.path}: {e}"
            return False
        self._body, self.written_at, self.signals, self.error = body, now, len(rows), None
        return True

    def summary(self) -> dict:
        return {"path": str(self.path), "mt5_here": self.mt5_here(),
                "written_at": to_iso(self.written_at) if self.written_at else None,
                "signals": self.signals, "error": self.error}


def write_tester_feed(conn: sqlite3.Connection, appdata: Path, group: str, setup: Setup,
                      now: datetime | None = None) -> tuple[Path, int]:
    """Every saved signal, for the Strategy Tester (`python -m goldsignals copier-feed --all`): Common\\Files\\
    Tester_group_signals.csv, with `group` as both the group read and the group in use. Returns the path and how
    many signals it holds."""
    rows = feed_rows(conn, None, current_only=True)
    path = common_files(appdata) / TESTER_FEED_FILE
    replace_file(path, render_feed(rows, now or datetime.now(UTC), FeedHead(group, group, setup)),
                 TESTER_FEED_FILE + ".tmp")
    return path, len(rows)


# --- what the copier says ---------------------------------------------------------------------------


def _feed_time(st: EaStatus | None) -> datetime | None:
    text = (st.values.get("feed_utc") if st else "") or ""
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def _count(st: EaStatus, key: str) -> int:
    try:
        return max(0, int(st.values.get(key, "0")))
    except ValueError:
        return 0


def copier_summary(st: EaStatus | None, now: datetime, feed: dict, install_state: str = "current") -> dict:
    """What the EA page shows about the copier: the zone EA's summary (seen, fresh, auto, algo, account...) plus
    whether it reads the app's signals. `problem` is the first thing to fix, in plain words, or None. `install_state`
    is ea_state() for the copier: an "old" one that isn't reading is too old for the app's file (copier 1.00 refuses
    format 2), and the EA page's Update in MT5 fixes that."""
    out = status_summary(st, now)
    out["feed_at"] = None
    out["waiting"] = out["open"] = 0
    for key in ("feed_group", "setup_group", "setup"):  # which group's signals it read, and whose setup it trades
        out[key] = st.values.get(key) if st else None
    if st is None:
        out["problem"] = NOT_SEEN
        return out
    read = _feed_time(st)
    out["feed_at"] = to_iso(read) if read else None
    out["waiting"], out["open"] = _count(st, "waiting"), _count(st, "open")
    if out["fresh"]:
        if not feed.get("written_at"):
            out["problem"] = ("The app isn't sending signals to the copier: switch to Live in Settings."
                              if feed.get("mt5_here") else "MT5's shared folder isn't on this PC.")
        elif read is None or now - read > FEED_STALE:
            out["problem"] = (TOO_OLD if install_state == "old"
                              else "The copier isn't reading the app's signals yet (it reads them every second).")
        else:
            out["problem"] = None  # pushes are a bonus for the copier: its job is the trades
    return out


@dataclass(frozen=True)
class Record:
    at: datetime  # UTC
    id: int
    account: str
    state: str
    ticket: int | None
    lots: float | None
    price: float | None
    detail: str
    group: str = ""  # the group key; "" on copier 1.00's lines

    def as_dict(self) -> dict:
        return {"at": to_iso(self.at), "account": self.account, "state": self.state, "ticket": self.ticket,
                "lots": self.lots, "price": self.price, "detail": self.detail}


def _num(text: str, kind=float):
    try:
        return kind(text) if text.strip() else None
    except ValueError:
        return None


def parse_trades(text: str) -> dict[int, list[Record]]:
    """copier_trades.csv: each signal's lines, oldest first. Lines that don't parse are skipped."""
    out: dict[int, list[Record]] = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 8 or row[0] == "time_utc":
            continue
        try:
            at = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
            sid = int(row[1])
        except ValueError:
            continue
        group = row[-1].strip() if len(row) >= 9 else ""  # 8 fields: copier 1.00, no group
        detail = ",".join(row[7:-1] if len(row) >= 9 else row[7:])
        rec = Record(at, sid, row[2], row[3], _num(row[4], int), _num(row[5]), _num(row[6]), detail, group)
        out.setdefault(sid, []).append(rec)
    return out


class CopierTrades:
    """copier_trades.csv, read again only when it changed."""

    def __init__(self, appdata: Path):
        self._path = common_files(Path(appdata)) / FOLDER / TRADES_FILE
        self._key: tuple[int, int] | None = None
        self._by_signal: dict[int, list[Record]] = {}

    def by_signal(self) -> dict[int, list[Record]]:
        try:
            st = self._path.stat()
            key = (st.st_mtime_ns, st.st_size)
            if key != self._key:
                self._by_signal = parse_trades(self._path.read_bytes().decode("ascii", errors="replace"))
                self._key = key
        except FileNotFoundError:
            self._by_signal, self._key = {}, None
        except OSError:  # busy for a moment (the EA is adding a line): the last read stands
            pass
        return self._by_signal

    def for_signal(self, signal_id: int, group: str | None = None) -> list[Record]:
        """A signal's lines: those with the group key `group` plus copier 1.00's (no key); every line when None."""
        records = self.by_signal().get(int(signal_id), [])
        return records if group is None else [r for r in records if r.group in (group, "")]


def signal_copier(records: list[Record], account: str | None = None) -> dict | None:
    """A signal's copier lines for its page, and `active`: the copier has its trade waiting or open on `account` (the
    account MT5 is logged into; any account when unknown). None when the copier never saw it."""
    if not records:
        return None
    mine = [r for r in records if account is None or r.account == str(account)]
    last = (mine or records)[-1]
    return {"records": [r.as_dict() for r in records], "last": last.as_dict(),
            "active": bool(mine) and mine[-1].state in ACTIVE,
            "ticket": next((r.ticket for r in reversed(mine) if r.ticket), None)}
