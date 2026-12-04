"""A group's own signal layout, learned from its messages, so a new group needs no new rule in reader.py.

A layout is a message with its numbers and its buy/sell word blanked out (its "skeleton"). When Gemini (or the user)
has read a few messages with the same skeleton, and the same blanks hold the entry, the SL and the TPs in every one of
them, that is a template: the next message with that skeleton is read by filling the blanks, with no AI. Every signal
read this way still passes reader.check_signal; a message that fits no template goes on to Gemini as before.

Nothing is guessed: a template is only kept when it gives back exactly the reading of every message it was learned from.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from goldsignals.db import latest_parse, save_link, save_parse, stored_message
from goldsignals.link import link_followup
from goldsignals.models import Direction, FollowUp, Signal, Unreadable
from goldsignals.reader import _normalize, check_signal, parse_message

log = logging.getLogger(__name__)

LEARN_FROM = 3  # messages with the same layout, read the same way, make a template
ASK_LAYOUTS = 2  # how many of a new group's commonest unread layouts Gemini is asked about at a time
MIN_NUMBERS = 2  # an entry and an SL at least

_TOKEN_RE = re.compile(r"\b(buy|sell)\b|(\d+(?:\.\d+)?)")
SCHEMA = """
CREATE TABLE IF NOT EXISTS templates (
    skeleton   TEXT PRIMARY KEY,
    state      TEXT NOT NULL,
    data       TEXT,
    learned_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Template:
    skeleton: str
    roles: tuple[str, ...]  # per number, in order: "entry", "sl", "tp0", "tp1"… or "-" (not a price of the trade)
    market: bool
    tp_open: bool


def skeleton(text: str) -> tuple[str, list[float], str | None]:
    """(the layout, its numbers in order, "buy" | "sell"), the direction None unless the message says it once."""
    numbers: list[float] = []
    directions: list[str] = []

    def blank(m: re.Match[str]) -> str:
        if m.group(1):
            directions.append(m.group(1))
            return "<dir>"
        numbers.append(float(m.group(2)))
        return "#"

    skel = _TOKEN_RE.sub(blank, _normalize(text or ""))
    return skel, numbers, directions[0] if len(directions) == 1 else None


def _fill(t: Template, numbers: list[float], direction: str) -> Signal | None:
    if len(numbers) != len(t.roles):
        return None
    entries = [n for n, r in zip(numbers, t.roles) if r == "entry"]
    sls = {n for n, r in zip(numbers, t.roles) if r == "sl"}
    tps = sorted((int(r[2:]), n) for n, r in zip(numbers, t.roles) if r.startswith("tp"))
    if not entries or len(sls) != 1 or [i for i, _ in tps] != list(range(len(tps))):
        return None
    return Signal(Direction(direction), min(entries), max(entries), sls.pop(), tuple(n for _, n in tps), t.tp_open, t.market)


def read(text: str, templates: dict[str, Template]) -> Signal | Unreadable | None:
    """The signal a learned template reads in a message; Unreadable when its numbers can't be right; None when the
    message fits no template."""
    if not templates:
        return None
    skel, numbers, direction = skeleton(text)
    t = templates.get(skel)
    if t is None or direction is None:
        return None
    signal = _fill(t, numbers, direction)
    if signal is None:
        return None
    problem = check_signal(signal)
    return Unreadable(problem) if problem else signal


def learn(examples: list[tuple[str, Signal]]) -> list[Template]:
    """Templates from messages already read as signals: one per layout that at least LEARN_FROM of them share and
    that gives every one of them back exactly."""
    groups: dict[str, list[tuple[list[float], str, Signal]]] = defaultdict(list)
    for text, signal in examples:
        skel, numbers, direction = skeleton(text)
        if direction == signal.direction.value and len(numbers) >= MIN_NUMBERS:
            groups[skel].append((numbers, direction, signal))
    found = []
    for skel, members in groups.items():
        if len(members) < LEARN_FROM or len({len(n) for n, _, _ in members}) != 1:
            continue
        if len({(s.market, s.tp_open, len(s.tps)) for _, _, s in members}) != 1:
            continue
        roles = []
        for i in range(len(members[0][0])):
            possible = None
            for numbers, _, s in members:
                n = numbers[i]
                here = {"entry"} if n in (s.entry_low, s.entry_high) else set()
                if n == s.sl:
                    here.add("sl")
                here.update(f"tp{k}" for k, tp in enumerate(s.tps) if tp == n)
                possible = here if possible is None else possible & here
            roles.append(sorted(possible)[0] if possible else "-")
        first = members[0][2]
        t = Template(skel, tuple(roles), first.market, first.tp_open)
        if all(_fill(t, numbers, direction) == s for numbers, direction, s in members):
            found.append(t)
    return found


# --- stored per group -------------------------------------------------------------------------------------


def ensure(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def load(conn: sqlite3.Connection) -> dict[str, Template]:
    ensure(conn)
    out = {}
    for skel, data in conn.execute("SELECT skeleton, data FROM templates WHERE state = 'learned'"):
        d = json.loads(data)
        out[skel] = Template(skel, tuple(d["roles"]), bool(d["market"]), bool(d["tp_open"]))
    return out


def tried(conn: sqlite3.Connection) -> set[str]:
    """Layouts already learned, or asked about without a template coming of it: not asked about again."""
    ensure(conn)
    return {row[0] for row in conn.execute("SELECT skeleton FROM templates")}


def mark_failed(conn: sqlite3.Connection, skel: str, now: datetime) -> None:
    ensure(conn)
    conn.execute("INSERT OR IGNORE INTO templates (skeleton, state, data, learned_at) VALUES (?, 'failed', NULL, ?)",
                 (skel, now.isoformat()))


def _examples(conn: sqlite3.Connection) -> list[tuple[str, Signal]]:
    """Every message Gemini or the user read as a signal (its latest version), with its text."""
    rows = conn.execute(
        "SELECT p.message_id FROM parses p JOIN parse_sources s ON s.message_id = p.message_id AND s.version = p.version"
        " JOIN messages m ON m.id = p.message_id"
        " WHERE p.kind = 'signal' AND m.deleted_at IS NULL"
        " AND p.version = (SELECT MAX(version) FROM parses q WHERE q.message_id = p.message_id) ORDER BY p.message_id"
    ).fetchall()
    out = []
    for (mid,) in rows:
        msg, reading = stored_message(conn, mid), latest_parse(conn, mid)
        if msg is not None and isinstance(reading, Signal):
            out.append((msg.text, reading))
    return out


def relearn(conn: sqlite3.Connection, now: datetime) -> int:
    """Work the templates out again from every signal Gemini or the user read. Returns how many are new."""
    ensure(conn)
    known = load(conn)
    new = 0
    for t in learn(_examples(conn)):
        if known.get(t.skeleton) == t:
            continue
        data = json.dumps({"roles": list(t.roles), "market": t.market, "tp_open": t.tp_open})
        conn.execute("INSERT OR REPLACE INTO templates (skeleton, state, data, learned_at) VALUES (?, 'learned', ?, ?)",
                     (t.skeleton, data, now.isoformat()))
        new += 1
    if new:
        log.info("learned %d new signal layout(s) of this group", new)
    return new


def unread(conn: sqlite3.Connection) -> list[tuple[int, int]]:
    """(message id, version) of stored messages nobody could read: not Gemini's or the user's, not waiting for Gemini."""
    return conn.execute(
        "SELECT p.message_id, p.version FROM parses p JOIN messages m ON m.id = p.message_id"
        " WHERE p.kind = 'unreadable' AND m.deleted_at IS NULL"
        " AND p.version = (SELECT MAX(version) FROM versions v WHERE v.message_id = p.message_id)"
        " AND NOT EXISTS (SELECT 1 FROM parse_sources s WHERE s.message_id = p.message_id AND s.version = p.version)"
        " AND p.message_id NOT IN (SELECT message_id FROM ai_queue) ORDER BY p.message_id"
    ).fetchall()


def apply_to_history(conn: sqlite3.Connection) -> int:
    """Read the stored messages nobody could read with the templates learned since. The group's updates that found no
    signal before are linked again, oldest first, now that their signals are there. Returns how many were read."""
    templates = load(conn)
    if not templates:
        return 0
    done = 0
    for mid, version in unread(conn):
        msg = stored_message(conn, mid)
        result = read(msg.text, templates) if msg is not None else None
        if isinstance(result, Signal):
            save_parse(conn, mid, version, result, "rules")
            done += 1
    if done:
        for (mid,) in conn.execute("SELECT followup_id FROM links WHERE signal_id IS NULL ORDER BY followup_id").fetchall():
            msg = stored_message(conn, mid)
            if msg is not None and isinstance(latest_parse(conn, mid), FollowUp):
                linked = link_followup(conn, msg)
                if linked is not None:
                    save_link(conn, mid, linked.message_id)
        log.info("read %d stored messages with this group's learned layouts", done)
    return done


def after_reading(conn: sqlite3.Connection, now: datetime) -> int:
    """Call when Gemini or the user has read a message as a signal: learn from it, and read the history with what was
    learned. Returns how many stored messages that read."""
    return apply_to_history(conn) if relearn(conn, now) else 0


def layouts_to_ask(conn: sqlite3.Connection) -> list[list[int]]:
    """For a group whose layout isn't known yet: its commonest unread layouts that look like a signal (a buy or sell,
    two numbers or more), each as the LEARN_FROM newest message ids. Layouts tried before are left out."""
    skip = tried(conn)
    groups: dict[str, list[int]] = defaultdict(list)
    for mid, _ in unread(conn):
        msg = stored_message(conn, mid)
        if msg is None or not isinstance(parse_message(msg.text), Unreadable):
            continue
        skel, numbers, direction = skeleton(msg.text)
        if direction is not None and len(numbers) >= MIN_NUMBERS and skel not in skip:
            groups[skel].append(mid)
    common = sorted((g for g in groups.values() if len(g) >= LEARN_FROM), key=len, reverse=True)[:ASK_LAYOUTS]
    return [g[-LEARN_FROM:] for g in common]
