"""Every group message goes through here: store it, read it, link it, and alert the user.

Idempotent by design: a message already stored is not processed again, and every alert is
keyed in the database, so restarts and repeated Telegram events never send a second alert.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from goldsignals.alerts import (
    format_deleted_alert,
    format_edit_alert,
    format_followup_alert,
    format_review_prompt,
    format_signal_alert,
    review_buttons,
)
from goldsignals.config import Settings
from goldsignals.db import (
    add_review,
    current_text,
    get_setting,
    latest_parse,
    mark_alert_sent,
    mark_deleted,
    save_link,
    save_message,
    save_parse,
    save_version,
    signal_at,
)
from goldsignals.link import link_followup
from goldsignals.models import FollowUp, ParseResult, RawMessage, Signal, Unreadable
from goldsignals.reader import parse_message
from goldsignals.risk import LotResult, lot_size

log = logging.getLogger(__name__)


class Notifier(Protocol):
    async def send(self, text: str, buttons: list[tuple[str, str]] | None = None) -> None: ...


# Settings the user can change from the bot live in the database and win over config.toml.

def current_risk_pct(conn: sqlite3.Connection, settings: Settings) -> float:
    value = get_setting(conn, "risk_pct")
    return float(value) if value is not None else settings.risk_pct


def current_balance(conn: sqlite3.Connection, settings: Settings) -> float | None:
    value = get_setting(conn, "balance")
    return float(value) if value is not None else settings.balance


class Pipeline:
    def __init__(
        self,
        conn: sqlite3.Connection,
        settings: Settings,
        notifier: Notifier,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.conn = conn
        self.settings = settings
        self.notifier = notifier
        self.now = now

    def _lot(self, signal: Signal) -> LotResult | None:
        balance = current_balance(self.conn, self.settings)
        if balance is None:
            return None
        s = self.settings
        return lot_size(
            balance, current_risk_pct(self.conn, s), signal.entry_low, signal.entry_high, signal.sl,
            s.contract_size, s.min_lot, s.lot_step,
        )

    # --- alerting --------------------------------------------------------------------------

    def _alert_timing(self, msg: RawMessage) -> tuple[bool, timedelta | None]:
        """(should alert at all, how late it is if worth saying)."""
        age = self.now() - msg.date
        if age > timedelta(hours=self.settings.catchup_alert_hours):
            return False, None
        late_by = age if age > timedelta(minutes=self.settings.late_after_minutes) else None
        return True, late_by

    async def _send(self, key: str, text: str, buttons: list[tuple[str, str]] | None = None) -> None:
        if mark_alert_sent(self.conn, key):
            await self.notifier.send(text, buttons)

    async def _alert_for(self, msg: RawMessage, result: ParseResult) -> None:
        ok, late_by = self._alert_timing(msg)
        if not ok:
            return
        if isinstance(result, Signal):
            await self._send(f"sig:{msg.id}", format_signal_alert(result, self._lot(result), late_by))
        elif isinstance(result, FollowUp):
            linked = link_followup(self.conn, msg)
            await self._send(f"fu:{msg.id}", format_followup_alert(result, linked, late_by))
        elif isinstance(result, Unreadable):
            await self._send(f"rv:{msg.id}", format_review_prompt(msg.text), review_buttons(msg.id))

    # --- events ----------------------------------------------------------------------------

    async def on_message(self, msg: RawMessage, alert: bool = True) -> ParseResult | None:
        if not save_message(self.conn, msg):
            return None
        if msg.is_service:
            return None
        result = parse_message(msg.text)
        save_parse(self.conn, msg.id, 0, result)
        if isinstance(result, FollowUp):
            linked = link_followup(self.conn, msg)
            save_link(self.conn, msg.id, linked.message_id if linked else None)
        elif isinstance(result, Unreadable):
            add_review(self.conn, msg.id)
        if alert:
            await self._alert_for(msg, result)
        return result

    async def on_edit(self, msg: RawMessage) -> None:
        old = latest_parse(self.conn, msg.id)
        if old is None:
            # Never seen: store it as a new message, silently. (A stored service message has no
            # parse either; on_message leaves it alone because it's already stored.)
            await self.on_message(msg, alert=False)
            return
        if current_text(self.conn, msg.id) == msg.text:
            return

        version = save_version(self.conn, msg.id, msg.text, msg.edit_date or self.now())
        new = parse_message(msg.text)
        save_parse(self.conn, msg.id, version, new)
        if isinstance(new, Unreadable):
            add_review(self.conn, msg.id)

        if isinstance(new, Signal) and isinstance(old, Signal):
            if new != old:
                await self._send(f"edit:{msg.id}:{version}", format_edit_alert(old, new))
        elif isinstance(new, Signal):
            ok, late_by = self._alert_timing(msg)
            if ok:
                await self._send(f"sig:{msg.id}", format_signal_alert(new, self._lot(new), late_by))

    async def on_deleted(self, message_ids: list[int]) -> None:
        known = mark_deleted(self.conn, message_ids, self.now())
        for mid in known:
            stored = signal_at(self.conn, mid)
            if stored is not None:
                await self._send(f"del:{mid}", format_deleted_alert(stored))
