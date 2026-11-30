"""Which signal a follow-up belongs to."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from goldsignals.db import open_signals, signal_at
from goldsignals.models import RawMessage, StoredSignal


def link_followup(
    conn: sqlite3.Connection, msg: RawMessage, window: timedelta = timedelta(hours=48)
) -> StoredSignal | None:
    """A reply to a stored signal wins; otherwise the newest open signal in the window before it."""
    if msg.reply_to is not None:
        replied = signal_at(conn, msg.reply_to)
        if replied is not None:
            return replied
    candidates = open_signals(conn, before=msg.date, within=window, before_id=msg.id)
    return candidates[0] if candidates else None
