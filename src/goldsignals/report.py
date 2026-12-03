"""How well the reader understands the group, and exporting the readings the user checked as tests."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from goldsignals.db import id_gaps, labelled_messages, latest_kind_counts


def coverage_report(conn: sqlite3.Connection, top: int = 20) -> str:
    kinds = latest_kind_counts(conn)
    messages, service = conn.execute("SELECT COUNT(*), COALESCE(SUM(is_service), 0) FROM messages").fetchone()
    signals, followups = kinds.get("signal", 0), kinds.get("followup", 0)
    ignored, unreadable = kinds.get("ignored", 0), kinds.get("unreadable", 0)
    trading = signals + followups + unreadable
    share = f"{(signals + followups) / trading * 100:.0f}%" if trading else "n/a"

    lines = [
        f"Messages: {messages} (service messages: {service})",
        f"Signals: {signals} · Updates: {followups} · Chatter: {ignored} · Unreadable: {unreadable}",
        f"Parsed: {share} of trading messages",
        f"Possible deletions: {id_gaps(conn)} (gaps in message numbers; only meaningful for supergroups and channels)",
    ]

    rows = conn.execute(
        "SELECT m.id, m.date, m.text FROM messages m JOIN parses p ON p.message_id = m.id"
        " WHERE p.kind = 'unreadable'"
        " AND p.version = (SELECT MAX(version) FROM parses WHERE message_id = m.id)"
        " ORDER BY m.date, m.id LIMIT ?",
        (top,),
    ).fetchall()
    if rows:
        lines.append(f"Unreadable (oldest {len(rows)}):")
        lines += [_line(mid, date, text) for mid, date, text in rows]

    # Chatter that contains a price might be a signal in a format the reader doesn't know yet.
    ignored = conn.execute(
        "SELECT m.id, m.date, m.text FROM messages m JOIN parses p ON p.message_id = m.id"
        " WHERE p.kind = 'ignored'"
        " AND p.version = (SELECT MAX(version) FROM parses WHERE message_id = m.id)"
        " ORDER BY m.date, m.id"
    ).fetchall()
    priced = [row for row in ignored if _PRICE_LIKE.search(row[2])][:top]
    if priced:
        lines.append(f"Chatter that contains prices, worth a look (oldest {len(priced)}):")
        lines += [_line(mid, date, text) for mid, date, text in priced]
    return "\n".join(lines)


_PRICE_LIKE = re.compile(r"\d{3,}")


def _line(mid: int, date: str, text: str) -> str:
    return f"  #{mid} {date[:10]}: {' '.join(text.split())[:80]}"


def export_labels(conn: sqlite3.Connection, path: Path) -> int:
    items = labelled_messages(conn)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for text, label in items:
            f.write(json.dumps({"text": text, "label": label}, ensure_ascii=False) + "\n")
    return len(items)
