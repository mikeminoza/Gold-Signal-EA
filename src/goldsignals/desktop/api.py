"""Everything the desktop window shows and every action it can take, as plain JSON-ready data.

The window (pywebview) calls these methods from its own threads, so every call holds a lock
around the shared SQLite connection.
"""

from __future__ import annotations

import math
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime

from goldsignals.alerts import REVIEW_BUTTONS, describe_followup
from goldsignals.config import Settings
from goldsignals.db import (
    count_since,
    current_text,
    get_setting,
    label_review,
    linked_updates,
    next_review,
    pending_review_count,
    recent_signal_ids,
    set_setting,
    signal_at,
    signal_state,
    stats,
    version_count,
)
from goldsignals.models import FollowUpKind, StoredSignal
from goldsignals.pipeline import RISK_MAX, RISK_MIN, current_balance, current_lot, current_risk_pct

LABEL_NAMES = {value: label for label, value in REVIEW_BUTTONS}


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(UTC).isoformat() if dt else None


class DesktopApi:
    def __init__(
        self,
        conn: sqlite3.Connection,
        settings: Settings,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        status_source: Callable[[], dict] | None = None,
        settings_conn: sqlite3.Connection | None = None,
        lock: threading.RLock | None = None,
    ):
        self.conn = conn
        self.settings = settings
        self.now = now
        self.status_source = status_source
        self.settings_conn = settings_conn or conn  # risk, balance and preferences (shared by every mode)
        self._lock = lock or threading.RLock()
        self._new: set[int] = set()

    # --- reading ---------------------------------------------------------------------------

    def _signal_row(self, stored: StoredSignal) -> dict:
        s = stored.signal
        lot = current_lot(self.settings_conn, self.settings, s)
        updates = linked_updates(self.conn, stored.message_id)
        latest = updates[-1] if updates else None
        return {
            "id": stored.message_id,
            "direction": s.direction.value,
            "entry_low": s.entry_low,
            "entry_high": s.entry_high,
            "sl": s.sl,
            "tps": list(s.tps),
            "tp_open": s.tp_open,
            "market": s.market,
            "posted_at": _iso(stored.date),
            "status": signal_state(self.conn, stored.message_id),
            "lot": None if lot is None else {
                "lots": lot.lots, "risk_amount": lot.risk_amount, "risk_pct": lot.risk_pct, "fits": lot.fits,
            },
            "is_new": stored.message_id in self._new,
            "latest_update": None if latest is None else {"text": describe_followup(latest[2]), "at": _iso(latest[1])},
        }

    def state(self) -> dict:
        with self._lock:
            local_midnight = self.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
            signals = []
            for mid in recent_signal_ids(self.conn, 100):
                stored = signal_at(self.conn, mid)
                if stored is not None:
                    signals.append(self._signal_row(stored))
            return {
                "status": self.status_source() if self.status_source else {"state": "not_set_up", "detail": "", "group": None},
                "today": {
                    "signals": count_since(self.conn, "signal", local_midnight),
                    "updates": count_since(self.conn, "followup", local_midnight),
                    "last_message_at": stats(self.conn)["last_message_at"],
                },
                "signals": signals,
                "reviews_pending": pending_review_count(self.conn),
                "settings": self._settings(),
            }

    def signal_detail(self, message_id: int) -> dict | None:
        with self._lock:
            stored = signal_at(self.conn, int(message_id))
            if stored is None:
                return None
            row = self._signal_row(stored)
            updates = linked_updates(self.conn, stored.message_id)
            current_sl = {"value": stored.signal.sl, "breakeven": False}
            for _, _, f in updates:
                if FollowUpKind.MOVE_SL in f.kinds:
                    current_sl = {"value": f.new_sl, "breakeven": f.new_sl is None}
            row.update({
                "updates": [{"text": describe_followup(f), "at": _iso(at)} for _, at, f in updates],
                "group_text": current_text(self.conn, stored.message_id) or "",
                "edited": version_count(self.conn, stored.message_id) > 1,
                "current_sl": current_sl,
            })
            return row

    def reviews(self) -> dict:
        with self._lock:
            pending = self.conn.execute(
                "SELECT r.message_id, m.date FROM reviews r JOIN messages m ON m.id = r.message_id"
                " WHERE r.label IS NULL ORDER BY m.date, m.id"
            ).fetchall()
            answered = self.conn.execute(
                "SELECT r.message_id, r.label FROM reviews r WHERE r.label IS NOT NULL"
                " ORDER BY r.labelled_at DESC LIMIT 20"
            ).fetchall()
            return {
                "pending": [{"id": mid, "text": current_text(self.conn, mid) or "", "posted_at": date} for mid, date in pending],
                "answered": [
                    {"id": mid, "text": current_text(self.conn, mid) or "", "label": label, "label_name": LABEL_NAMES[label]}
                    for mid, label in answered
                ],
            }

    def _settings(self) -> dict:
        return {
            "risk_pct": current_risk_pct(self.settings_conn, self.settings),
            "balance": current_balance(self.settings_conn, self.settings),
            "bring_to_front": get_setting(self.settings_conn, "bring_to_front") == "1",
        }

    # --- actions ---------------------------------------------------------------------------

    def answer_review(self, message_id: int, label: str) -> dict:
        if label not in LABEL_NAMES:
            return {"ok": False, "error": "Unknown answer."}
        with self._lock:
            label_review(self.conn, int(message_id), label)
            return {"ok": True, "left": pending_review_count(self.conn)}

    def set_risk(self, value) -> dict:
        try:
            pct = float(value)
        except (TypeError, ValueError):
            pct = math.nan
        if not (math.isfinite(pct) and RISK_MIN <= pct <= RISK_MAX):
            return {"ok": False, "error": f"Risk must be between {RISK_MIN:g} and {RISK_MAX:g}% of your balance."}
        with self._lock:
            set_setting(self.settings_conn, "risk_pct", str(round(pct, 2)))
        return {"ok": True, "risk_pct": round(pct, 2)}

    def set_balance(self, value) -> dict:
        try:
            amount = float(str(value).replace(",", ""))
        except (TypeError, ValueError):
            amount = math.nan
        if not (math.isfinite(amount) and amount > 0):
            return {"ok": False, "error": "Balance must be a positive number, e.g. 1000."}
        with self._lock:
            set_setting(self.settings_conn, "balance", str(amount))
        return {"ok": True, "balance": amount}

    def set_bring_to_front(self, on: bool) -> dict:
        with self._lock:
            set_setting(self.settings_conn, "bring_to_front", "1" if on else "0")
        return {"ok": True}

    # --- the NEW badge -----------------------------------------------------------------------

    def note_new_signal(self, message_id: int) -> None:
        self._new.add(int(message_id))

    def mark_seen(self, message_id: int) -> None:
        self._new.discard(int(message_id))

    def next_review(self) -> tuple[int, str] | None:
        with self._lock:
            return next_review(self.conn)
