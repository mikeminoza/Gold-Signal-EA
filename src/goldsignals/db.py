"""Append-only SQLite storage.

A saved message's original text is never changed: edits are stored as new versions, and
deletions only set a timestamp. Datetimes are stored as fixed-format UTC strings, so they
sort correctly as text, and are read back timezone-aware.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from goldsignals.models import (
    CLOSING_KINDS,
    Direction,
    FollowUp,
    FollowUpKind,
    Ignored,
    ParseResult,
    RawMessage,
    Signal,
    StoredSignal,
    Unreadable,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id            INTEGER PRIMARY KEY,
    date          TEXT NOT NULL,
    text          TEXT NOT NULL,
    reply_to      INTEGER,
    edit_date     TEXT,
    has_photo     INTEGER NOT NULL DEFAULT 0,
    is_service    INTEGER NOT NULL DEFAULT 0,
    captured_live INTEGER NOT NULL DEFAULT 0,
    deleted_at    TEXT
);
CREATE TABLE IF NOT EXISTS versions (
    message_id INTEGER NOT NULL,
    version    INTEGER NOT NULL,
    text       TEXT NOT NULL,
    at         TEXT NOT NULL,
    PRIMARY KEY (message_id, version)
);
CREATE TABLE IF NOT EXISTS parses (
    message_id INTEGER NOT NULL,
    version    INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    data       TEXT NOT NULL,
    PRIMARY KEY (message_id, version)
);
CREATE TABLE IF NOT EXISTS links (
    followup_id INTEGER PRIMARY KEY,
    signal_id   INTEGER
);
CREATE TABLE IF NOT EXISTS reviews (
    message_id  INTEGER PRIMARY KEY,
    label       TEXT,
    labelled_at TEXT
);
CREATE TABLE IF NOT EXISTS parse_sources (
    message_id INTEGER NOT NULL,
    version    INTEGER NOT NULL,
    source     TEXT NOT NULL,
    PRIMARY KEY (message_id, version)
);
CREATE TABLE IF NOT EXISTS ai_queue (
    message_id INTEGER PRIMARY KEY,
    version    INTEGER NOT NULL,
    added_at   TEXT NOT NULL,
    tried_at   TEXT NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS examples (
    message_id INTEGER PRIMARY KEY,
    added_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    key TEXT PRIMARY KEY,
    at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_alerts (
    key        TEXT PRIMARY KEY,
    text       TEXT NOT NULL,
    buttons    TEXT,
    created_at TEXT NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 1,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS signal_snapshots (
    message_id INTEGER PRIMARY KEY,
    at         TEXT NOT NULL,
    bid        REAL NOT NULL,
    ask        REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS signal_outcomes (
    message_id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    last_at    TEXT NOT NULL,
    best       REAL NOT NULL,
    worst      REAL NOT NULL,
    sl_hit_at  TEXT,
    tp_hit_at  TEXT,
    done       INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS orders (
    signal_id INTEGER NOT NULL,
    ticket    INTEGER NOT NULL,
    at        TEXT NOT NULL,
    lots      REAL NOT NULL,
    price     REAL NOT NULL,
    sl        REAL NOT NULL,
    tp        REAL,
    PRIMARY KEY (signal_id, ticket)
);
CREATE TABLE IF NOT EXISTS auto_orders (
    ticket    INTEGER PRIMARY KEY,
    signal_id INTEGER NOT NULL,
    at        TEXT NOT NULL,
    sl_key    TEXT NOT NULL DEFAULT '',
    done      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS order_results (
    ticket    INTEGER PRIMARY KEY,
    profit    REAL NOT NULL,
    exit      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS not_taken (
    signal_id INTEGER PRIMARY KEY,
    at        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS photo_retry (
    message_id INTEGER PRIMARY KEY,
    attempts   INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS messages_date ON messages (date);
CREATE INDEX IF NOT EXISTS links_signal ON links (signal_id);
"""


# --- helpers -----------------------------------------------------------------------------------

def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("naive datetime: every stored time must be timezone-aware UTC")
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def _dt(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


to_iso = _iso


def _now() -> datetime:
    return datetime.now(UTC)


def _encode(result: ParseResult) -> tuple[str, str]:
    match result:
        case Signal():
            return "signal", json.dumps({
                "direction": result.direction.value,
                "entry_low": result.entry_low,
                "entry_high": result.entry_high,
                "sl": result.sl,
                "tps": list(result.tps),
                "tp_open": result.tp_open,
                "market": result.market,
            })
        case FollowUp():
            return "followup", json.dumps({
                "kinds": [k.value for k in result.kinds],
                "new_sl": result.new_sl,
                "to_breakeven": result.to_breakeven,
                "pips": result.pips,
                "tp_index": result.tp_index,
            })
        case Ignored():
            return "ignored", "{}"
        case Unreadable():
            return "unreadable", json.dumps({"reason": result.reason})
    raise TypeError(f"not a parse result: {result!r}")


def _decode(kind: str, data: str) -> ParseResult:
    d = json.loads(data)
    if kind == "signal":
        return Signal(
            direction=Direction(d["direction"]),
            entry_low=d["entry_low"],
            entry_high=d["entry_high"],
            sl=d["sl"],
            tps=tuple(d["tps"]),
            tp_open=d["tp_open"],
            market=d["market"],
        )
    if kind == "followup":
        return FollowUp(
            kinds=tuple(FollowUpKind(k) for k in d["kinds"]),
            new_sl=d["new_sl"],
            to_breakeven=d["to_breakeven"],
            pips=d["pips"],
            tp_index=d["tp_index"],
        )
    if kind == "ignored":
        return Ignored()
    if kind == "unreadable":
        return Unreadable(d["reason"])
    raise ValueError(f"unknown parse kind {kind!r}")


# --- connection --------------------------------------------------------------------------------

def connect(path: Path | str, shared: bool = False) -> sqlite3.Connection:
    """Open (and create if needed) the database. ":memory:" is allowed.

    shared: the connection may be used from several threads (the desktop window); the caller
    serialises access, as DesktopApi does with its lock.
    """
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # autocommit: every write lands at once
    conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=not shared)
    conn.execute("PRAGMA busy_timeout = 5000")  # wait for the other writer (reader thread vs window)
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")  # lets `coverage` read while `run` writes
    conn.executescript(_SCHEMA)
    return conn


# --- messages ----------------------------------------------------------------------------------

def save_message(conn: sqlite3.Connection, msg: RawMessage) -> bool:
    """Store a message once. Returns True if it was new; an existing row is never modified."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO messages (id, date, text, reply_to, edit_date, has_photo, is_service, captured_live)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            msg.id,
            _iso(msg.date),
            msg.text,
            msg.reply_to,
            _iso(msg.edit_date) if msg.edit_date else None,
            int(msg.has_photo),
            int(msg.is_service),
            int(msg.captured_live),
        ),
    )
    if cur.rowcount != 1:
        return False
    conn.execute(
        "INSERT INTO versions (message_id, version, text, at) VALUES (?, 0, ?, ?)",
        (msg.id, msg.text, _iso(msg.date)),
    )
    return True


def _current_version(conn: sqlite3.Connection, message_id: int) -> tuple[int, str] | None:
    row = conn.execute(
        "SELECT version, text FROM versions WHERE message_id = ? ORDER BY version DESC LIMIT 1",
        (message_id,),
    ).fetchone()
    return (row[0], row[1]) if row else None


def save_version(conn: sqlite3.Connection, message_id: int, text: str, edited_at: datetime) -> int:
    """Store an edit as a new version. Identical text keeps the current version number."""
    current = _current_version(conn, message_id)
    if current is None:
        raise KeyError(f"message {message_id} is not stored")
    version, current_text_ = current
    if text == current_text_:
        return version
    conn.execute(
        "INSERT INTO versions (message_id, version, text, at) VALUES (?, ?, ?, ?)",
        (message_id, version + 1, text, _iso(edited_at)),
    )
    return version + 1


def current_text(conn: sqlite3.Connection, message_id: int) -> str | None:
    current = _current_version(conn, message_id)
    return current[1] if current else None


def mark_deleted(conn: sqlite3.Connection, message_ids: list[int], at: datetime) -> list[int]:
    """Record deletions. Returns the ids we had stored."""
    known: list[int] = []
    for mid in message_ids:
        cur = conn.execute(
            "UPDATE messages SET deleted_at = COALESCE(deleted_at, ?) WHERE id = ?", (_iso(at), mid)
        )
        if cur.rowcount == 1:
            known.append(mid)
    return known


def last_message_id(conn: sqlite3.Connection) -> int | None:
    return conn.execute("SELECT MAX(id) FROM messages").fetchone()[0]


# --- parses and links --------------------------------------------------------------------------

SOURCES = ("rules", "ai", "manual")  # who read it: the rules in reader.py, Gemini, or the user by hand


def save_parse(conn: sqlite3.Connection, message_id: int, version: int, result: ParseResult, source: str = "rules") -> None:
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}, got {source!r}")
    kind, data = _encode(result)
    conn.execute(
        "INSERT OR REPLACE INTO parses (message_id, version, kind, data) VALUES (?, ?, ?, ?)",
        (message_id, version, kind, data),
    )
    if source == "rules":
        conn.execute("DELETE FROM parse_sources WHERE message_id = ? AND version = ?", (message_id, version))
    else:
        conn.execute("INSERT OR REPLACE INTO parse_sources (message_id, version, source) VALUES (?, ?, ?)",
                     (message_id, version, source))


def parse_source(conn: sqlite3.Connection, message_id: int) -> str:
    """Who read the message's latest version: 'rules', 'ai' (Gemini) or 'manual' (the user)."""
    row = conn.execute(
        "SELECT s.source FROM parses p LEFT JOIN parse_sources s ON s.message_id = p.message_id AND s.version = p.version"
        " WHERE p.message_id = ? ORDER BY p.version DESC LIMIT 1",
        (message_id,),
    ).fetchone()
    return (row[0] if row else None) or "rules"


def parse_before(conn: sqlite3.Connection, message_id: int, version: int) -> ParseResult | None:
    """The reading of the newest version before `version`."""
    row = conn.execute(
        "SELECT kind, data FROM parses WHERE message_id = ? AND version < ? ORDER BY version DESC LIMIT 1",
        (message_id, version),
    ).fetchone()
    return _decode(row[0], row[1]) if row else None


def current_version(conn: sqlite3.Connection, message_id: int) -> int | None:
    current = _current_version(conn, message_id)
    return current[0] if current else None


def stored_message(conn: sqlite3.Connection, message_id: int) -> RawMessage | None:
    """A stored message with its current text, or None if unknown or deleted."""
    row = conn.execute(
        "SELECT date, reply_to, edit_date, has_photo, is_service, captured_live, deleted_at FROM messages WHERE id = ?",
        (message_id,),
    ).fetchone()
    if row is None or row[6]:
        return None
    date, reply_to, edit_date, has_photo, is_service, captured_live, _ = row
    return RawMessage(message_id, _dt(date), current_text(conn, message_id) or "", reply_to, _dt(edit_date),
                      bool(has_photo), bool(is_service), bool(captured_live))


def latest_parse(conn: sqlite3.Connection, message_id: int) -> ParseResult | None:
    row = conn.execute(
        "SELECT kind, data FROM parses WHERE message_id = ? ORDER BY version DESC LIMIT 1",
        (message_id,),
    ).fetchone()
    return _decode(row[0], row[1]) if row else None


def previous_signal(conn: sqlite3.Connection, message_id: int, before_version: int) -> Signal | None:
    """The most recent Signal reading of this message from a version before `before_version`."""
    row = conn.execute(
        "SELECT kind, data FROM parses WHERE message_id = ? AND version < ? AND kind = 'signal'"
        " ORDER BY version DESC LIMIT 1",
        (message_id, before_version),
    ).fetchone()
    return _decode(row[0], row[1]) if row else None


def save_link(conn: sqlite3.Connection, followup_message_id: int, signal_message_id: int | None) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO links (followup_id, signal_id) VALUES (?, ?)",
        (followup_message_id, signal_message_id),
    )


def _is_closed(conn: sqlite3.Connection, signal_message_id: int) -> bool:
    rows = conn.execute("SELECT followup_id FROM links WHERE signal_id = ?", (signal_message_id,)).fetchall()
    for (followup_id,) in rows:
        result = latest_parse(conn, followup_id)
        if isinstance(result, FollowUp) and CLOSING_KINDS.intersection(result.kinds):
            return True
    return False


def signal_at(conn: sqlite3.Connection, message_id: int) -> StoredSignal | None:
    result = latest_parse(conn, message_id)
    if not isinstance(result, Signal):
        return None
    row = conn.execute("SELECT date FROM messages WHERE id = ?", (message_id,)).fetchone()
    return StoredSignal(message_id, _dt(row[0]), result, _is_closed(conn, message_id))


def recent_signal_ids(conn: sqlite3.Connection, limit: int = 100) -> list[int]:
    """Messages whose latest reading is a signal, newest first."""
    rows = conn.execute(
        "SELECT m.id FROM messages m JOIN parses p ON p.message_id = m.id"
        " WHERE p.kind = 'signal' AND p.version = (SELECT MAX(version) FROM parses WHERE message_id = m.id)"
        " ORDER BY m.date DESC, m.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [r[0] for r in rows]


def linked_updates(conn: sqlite3.Connection, signal_message_id: int) -> list[tuple[int, datetime, FollowUp]]:
    """Follow-ups linked to a signal, oldest first: (message id, posted at, reading)."""
    rows = conn.execute(
        "SELECT m.id, m.date FROM links l JOIN messages m ON m.id = l.followup_id"
        " WHERE l.signal_id = ? ORDER BY m.date, m.id",
        (signal_message_id,),
    ).fetchall()
    found = []
    for mid, date in rows:
        result = latest_parse(conn, mid)
        if isinstance(result, FollowUp):
            found.append((mid, _dt(date), result))
    return found


def signal_state(conn: sqlite3.Connection, message_id: int) -> str:
    """'deleted', 'cancelled', 'closed' or 'open'."""
    row = conn.execute("SELECT deleted_at FROM messages WHERE id = ?", (message_id,)).fetchone()
    if row and row[0]:
        return "deleted"
    kinds = {k for _, _, f in linked_updates(conn, message_id) for k in f.kinds}
    if FollowUpKind.CANCEL in kinds:
        return "cancelled"
    if kinds & {FollowUpKind.CLOSE, FollowUpKind.SL_HIT}:
        return "closed"
    return "open"


def count_since(conn: sqlite3.Connection, kind: str, since: datetime) -> int:
    """Messages since `since` whose latest reading is `kind` ('signal', 'followup', ...)."""
    return conn.execute(
        "SELECT COUNT(*) FROM messages m JOIN parses p ON p.message_id = m.id"
        " WHERE p.kind = ? AND m.date >= ?"
        " AND p.version = (SELECT MAX(version) FROM parses WHERE message_id = m.id)",
        (kind, _iso(since)),
    ).fetchone()[0]


def version_count(conn: sqlite3.Connection, message_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM versions WHERE message_id = ?", (message_id,)).fetchone()[0]


def open_signals(
    conn: sqlite3.Connection, before: datetime, within: timedelta, before_id: int | None = None
) -> list[StoredSignal]:
    """Signals dated in [before - within, before) that aren't closed, newest first.

    With `before_id`, signals posted in the same second as `before` count too, as long as their
    message id is lower (Telegram dates have one-second resolution; ids always increase).
    """
    rows = conn.execute(
        "SELECT id FROM messages WHERE date >= ? AND (date < ? OR (date = ? AND id < ?))"
        " ORDER BY date DESC, id DESC",
        (_iso(before - within), _iso(before), _iso(before), before_id if before_id is not None else -1),
    ).fetchall()
    found: list[StoredSignal] = []
    for (mid,) in rows:
        stored = signal_at(conn, mid)
        if stored is not None and not stored.closed:
            found.append(stored)
    return found


# --- Gemini: messages waiting for it, and the user's examples --------------------------------------
# (The `reviews` table holds answers from the old Review list; only labelled_messages still reads it.)

def queue_for_ai(conn: sqlite3.Connection, message_id: int, version: int, error: str, at: datetime) -> None:
    """The rules couldn't read this version and Gemini couldn't answer yet: it waits, and is asked again later."""
    conn.execute(
        "INSERT INTO ai_queue (message_id, version, added_at, tried_at, attempts, last_error) VALUES (?, ?, ?, ?, 1, ?)"
        " ON CONFLICT (message_id) DO UPDATE SET version = excluded.version, tried_at = excluded.tried_at,"
        " attempts = attempts + 1, last_error = excluded.last_error",
        (message_id, version, _iso(at), _iso(at), error),
    )


def unqueue_ai(conn: sqlite3.Connection, message_id: int) -> None:
    conn.execute("DELETE FROM ai_queue WHERE message_id = ?", (message_id,))


def ai_queue(conn: sqlite3.Connection, limit: int = 50) -> list[tuple[int, int]]:
    """(message id, version) waiting for Gemini, oldest message first."""
    rows = conn.execute(
        "SELECT q.message_id, q.version FROM ai_queue q JOIN messages m ON m.id = q.message_id"
        " ORDER BY m.date, m.id LIMIT ?",
        (limit,),
    ).fetchall()
    return [(mid, version) for mid, version in rows]


def is_queued(conn: sqlite3.Connection, message_id: int) -> bool:
    return conn.execute("SELECT 1 FROM ai_queue WHERE message_id = ?", (message_id,)).fetchone() is not None


def ai_waiting(conn: sqlite3.Connection) -> tuple[int, str | None]:
    """How many messages wait for Gemini, and the reason from the latest try."""
    count = conn.execute("SELECT COUNT(*) FROM ai_queue").fetchone()[0]
    row = conn.execute("SELECT last_error FROM ai_queue ORDER BY tried_at DESC, message_id DESC LIMIT 1").fetchone()
    return count, row[0] if row else None


def needs_a_look(conn: sqlite3.Connection, since: datetime) -> list[int]:
    """Messages since `since` that Gemini read but whose reading doesn't add up (an SL on the wrong side...)."""
    rows = conn.execute(
        "SELECT m.id FROM messages m JOIN parses p ON p.message_id = m.id"
        " JOIN parse_sources s ON s.message_id = p.message_id AND s.version = p.version"
        " WHERE p.kind = 'unreadable' AND s.source = 'ai' AND m.deleted_at IS NULL AND m.date >= ?"
        " AND p.version = (SELECT MAX(version) FROM parses WHERE message_id = m.id)"
        " ORDER BY m.date DESC, m.id DESC",
        (_iso(since),),
    ).fetchall()
    return [r[0] for r in rows]


def set_example(conn: sqlite3.Connection, message_id: int, on: bool, at: datetime) -> None:
    """Use this message (with its current reading) as an example for Gemini, or stop using it."""
    if on:
        conn.execute("INSERT OR IGNORE INTO examples (message_id, added_at) VALUES (?, ?)", (message_id, _iso(at)))
    else:
        conn.execute("DELETE FROM examples WHERE message_id = ?", (message_id,))


def is_example(conn: sqlite3.Connection, message_id: int) -> bool:
    return conn.execute("SELECT 1 FROM examples WHERE message_id = ?", (message_id,)).fetchone() is not None


def example_readings(conn: sqlite3.Connection, limit: int = 20) -> list[tuple[str, ParseResult]]:
    """The user's examples for Gemini, oldest first: (text, reading). One without a clear reading is skipped."""
    rows = conn.execute(
        "SELECT e.message_id FROM examples e JOIN messages m ON m.id = e.message_id"
        " ORDER BY e.added_at DESC, e.message_id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    found = []
    for (mid,) in reversed(rows):
        reading = latest_parse(conn, mid)
        if reading is not None and not isinstance(reading, Unreadable):
            found.append((current_text(conn, mid) or "", reading))
    return found


_LABEL = {"signal": "signal", "followup": "followup", "ignored": "ignore"}


def labelled_messages(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Readings the user checked (old Review answers, readings fixed by hand, examples), as (text, label)."""
    labels: dict[int, str] = dict(conn.execute("SELECT message_id, label FROM reviews WHERE label IS NOT NULL").fetchall())
    checked = conn.execute(
        "SELECT p.message_id, p.kind FROM parses p LEFT JOIN parse_sources s"
        " ON s.message_id = p.message_id AND s.version = p.version"
        " WHERE p.version = (SELECT MAX(version) FROM parses WHERE message_id = p.message_id)"
        " AND (s.source = 'manual' OR p.message_id IN (SELECT message_id FROM examples))"
    ).fetchall()
    labels.update((mid, _LABEL[kind]) for mid, kind in checked if kind in _LABEL)
    if not labels:
        return []
    marks = ",".join("?" * len(labels))
    order = conn.execute(f"SELECT id FROM messages WHERE id IN ({marks}) ORDER BY date, id", list(labels)).fetchall()
    return [(current_text(conn, mid) or "", labels[mid]) for (mid,) in order]


# --- settings and alerts -----------------------------------------------------------------------

def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def latest_kind_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """How many messages' latest reading is each kind: signal, followup, ignored, unreadable."""
    return dict(conn.execute(
        "SELECT kind, COUNT(*) FROM parses p"
        " WHERE version = (SELECT MAX(version) FROM parses WHERE message_id = p.message_id)"
        " GROUP BY kind"
    ).fetchall())


def stats(conn: sqlite3.Connection) -> dict[str, int | str | None]:
    """Counts for /status. Signals and follow-ups count each message's latest reading."""
    kinds = latest_kind_counts(conn)
    messages, deleted, last = conn.execute(
        "SELECT COUNT(*), COUNT(deleted_at), MAX(date) FROM messages"
    ).fetchone()
    return {
        "messages": messages,
        "signals": kinds.get("signal", 0),
        "followups": kinds.get("followup", 0),
        "ai_waiting": ai_waiting(conn)[0],
        "deleted": deleted,
        "last_message_at": last,
    }


def id_gaps(conn: sqlite3.Connection) -> int:
    """Missing message numbers between the first and last stored message.

    In supergroups and channels, message numbers run 1, 2, 3..., so a gap is a deleted message.
    """
    low, high, count = conn.execute("SELECT MIN(id), MAX(id), COUNT(*) FROM messages").fetchone()
    return 0 if not count else (high - low + 1) - count


def mark_alert_sent(conn: sqlite3.Connection, key: str) -> bool:
    """True the first time a key is seen: the caller should send. False means already sent."""
    cur = conn.execute("INSERT OR IGNORE INTO alerts (key, at) VALUES (?, ?)", (key, _iso(_now())))
    return cur.rowcount == 1


# --- alerts that failed to send, kept until they go through -----------------------------------

def add_pending_alert(
    conn: sqlite3.Connection, key: str, text: str, buttons: list[tuple[str, str]] | None, error: str
) -> None:
    conn.execute(
        "INSERT INTO pending_alerts (key, text, buttons, created_at, last_error) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (key) DO UPDATE SET attempts = attempts + 1, last_error = excluded.last_error",
        (key, text, json.dumps(buttons) if buttons else None, _iso(_now()), error),
    )


def pending_alerts(conn: sqlite3.Connection) -> list[tuple[str, str, list[tuple[str, str]] | None]]:
    rows = conn.execute("SELECT key, text, buttons FROM pending_alerts ORDER BY created_at, key").fetchall()
    return [(key, text, [tuple(b) for b in json.loads(buttons)] if buttons else None) for key, text, buttons in rows]


def remove_pending_alert(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM pending_alerts WHERE key = ?", (key,))


def pending_alert_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM pending_alerts").fetchone()[0]


# --- orders placed from the desktop app ------------------------------------------------------------

def record_order(conn: sqlite3.Connection, signal_id: int, ticket: int, lots: float, price: float,
                 sl: float, tp: float | None, at: datetime) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO orders (signal_id, ticket, at, lots, price, sl, tp) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (signal_id, ticket, _iso(at), lots, price, sl, tp),
    )


def record_auto_order(conn: sqlite3.Connection, signal_id: int, ticket: int, sl_key: str, at: datetime) -> None:
    """An order the app's Auto trade placed by itself: the ones it follows the group on. `sl_key`: the group's SL
    move it already carries ("" none, "be" breakeven, or the price)."""
    conn.execute("INSERT OR IGNORE INTO auto_orders (ticket, signal_id, at, sl_key) VALUES (?, ?, ?, ?)",
                 (ticket, signal_id, _iso(at), sl_key))


def auto_orders_open(conn: sqlite3.Connection, since: datetime) -> dict[int, list[tuple[int, str]]]:
    """Auto trade's orders placed since `since` that it isn't done with: {signal id: [(ticket, sl_key)]}."""
    found: dict[int, list[tuple[int, str]]] = {}
    for signal_id, ticket, key in conn.execute(
            "SELECT signal_id, ticket, sl_key FROM auto_orders WHERE done = 0 AND at >= ? ORDER BY signal_id, ticket", (_iso(since),)):
        found.setdefault(signal_id, []).append((ticket, key))
    return found


def update_auto_order(conn: sqlite3.Connection, ticket: int, sl_key: str | None = None, done: bool = False) -> None:
    if sl_key is not None:
        conn.execute("UPDATE auto_orders SET sl_key = ? WHERE ticket = ?", (sl_key, ticket))
    if done:
        conn.execute("UPDATE auto_orders SET done = 1 WHERE ticket = ?", (ticket,))


def set_not_taken(conn: sqlite3.Connection, signal_id: int, not_taken: bool, at: datetime) -> None:
    """The user says they didn't place this signal (or, with False, that they did after all)."""
    if not_taken:
        conn.execute("INSERT OR IGNORE INTO not_taken (signal_id, at) VALUES (?, ?)", (signal_id, _iso(at)))
    else:
        conn.execute("DELETE FROM not_taken WHERE signal_id = ?", (signal_id,))


def is_not_taken(conn: sqlite3.Connection, signal_id: int) -> bool:
    return conn.execute("SELECT 1 FROM not_taken WHERE signal_id = ?", (signal_id,)).fetchone() is not None


def placed_orders(conn: sqlite3.Connection, limit: int = 300) -> list[dict]:
    """Every order placed from this group's signals, newest first: by the app's Auto trade (`auto`) or by you, with
    how it ended once MT5 said so (`profit` in the account's money, `exit`: "tp", "sl" or "other")."""
    rows = conn.execute(
        "SELECT o.signal_id, o.ticket, o.at, o.lots, o.price, o.sl, o.tp, a.ticket IS NOT NULL, r.profit, r.exit"
        " FROM orders o LEFT JOIN auto_orders a ON a.ticket = o.ticket LEFT JOIN order_results r ON r.ticket = o.ticket"
        " ORDER BY o.at DESC, o.ticket DESC LIMIT ?", (limit,)).fetchall()
    return [{"signal_id": sid, "ticket": t, "at": at, "lots": lots, "price": price, "sl": sl, "tp": tp, "auto": bool(auto),
             "profit": profit, "exit": exit_} for sid, t, at, lots, price, sl, tp, auto, profit, exit_ in rows]


def save_order_result(conn: sqlite3.Connection, ticket: int, profit: float, exit_: str) -> None:
    conn.execute("INSERT OR REPLACE INTO order_results (ticket, profit, exit) VALUES (?, ?, ?)", (ticket, profit, exit_))


def orders_for(conn: sqlite3.Connection, signal_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT ticket, lots, price, sl, tp, at FROM orders WHERE signal_id = ? ORDER BY at", (signal_id,)
    ).fetchall()
    return [{"ticket": t, "lots": lots, "price": price, "sl": sl, "tp": tp, "at": at} for t, lots, price, sl, tp, at in rows]
