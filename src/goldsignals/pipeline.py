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
    format_signal_changed_alert,
    review_buttons,
)
from goldsignals.config import Settings
from goldsignals.db import (
    add_pending_alert,
    add_review,
    current_text,
    get_setting,
    latest_parse,
    mark_alert_sent,
    mark_deleted,
    pending_alerts,
    previous_signal,
    remove_pending_alert,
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
    async def send(self, text: str, buttons: list[tuple[str, str]] | None = None, key: str | None = None) -> None: ...


# Settings the user can change from the bot live in the database and win over config.toml.

def current_risk_pct(conn: sqlite3.Connection, settings: Settings) -> float:
    value = get_setting(conn, "risk_pct")
    return float(value) if value is not None else settings.risk_pct


def current_balance(conn: sqlite3.Connection, settings: Settings) -> float | None:
    value = get_setting(conn, "balance")
    return float(value) if value is not None else settings.balance


RISK_MIN, RISK_MAX = 0.1, 5.0  # risk per trade, % of balance


def current_lot(conn: sqlite3.Connection, settings: Settings, signal: Signal) -> LotResult | None:
    """The lot for a signal at the user's current risk and balance; None until a balance is set."""
    balance = current_balance(conn, settings)
    if balance is None:
        return None
    return lot_size(
        balance, current_risk_pct(conn, settings), signal.entry_low, signal.entry_high, signal.sl,
        settings.contract_size, settings.min_lot, settings.lot_step,
    )


class Pipeline:
    def __init__(
        self,
        conn: sqlite3.Connection,
        settings: Settings,
        notifier: Notifier,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        settings_conn: sqlite3.Connection | None = None,
    ):
        self.conn = conn
        self.settings = settings
        self.notifier = notifier
        self.now = now
        self.settings_conn = settings_conn or conn  # where risk / balance live

    def _lot(self, signal: Signal) -> LotResult | None:
        return current_lot(self.settings_conn, self.settings, signal)

    # --- alerting --------------------------------------------------------------------------

    def _alert_timing(self, msg: RawMessage) -> tuple[bool, timedelta | None]:
        """(should alert at all, how late it is if worth saying)."""
        age = self.now() - msg.date
        if age > timedelta(hours=self.settings.catchup_alert_hours):
            return False, None
        late_by = age if age > timedelta(minutes=self.settings.late_after_minutes) else None
        return True, late_by

    async def _send(self, key: str, text: str, buttons: list[tuple[str, str]] | None = None) -> None:
        """Send once per key. A failed send is kept in pending_alerts and retried, never lost."""
        if not mark_alert_sent(self.conn, key):
            return
        try:
            await self.notifier.send(text, buttons, key=key)
        except Exception as e:  # network, bot not started, Telegram limits...
            log.warning("alert %s not delivered (%s); will retry", key, e)
            add_pending_alert(self.conn, key, text, buttons, repr(e))

    async def retry_pending(self) -> int:
        """Try every undelivered alert again. Returns how many went through."""
        delivered = 0
        for key, text, buttons in pending_alerts(self.conn):
            try:
                await self.notifier.send(text, buttons, key=key)
            except Exception as e:
                add_pending_alert(self.conn, key, text, buttons, repr(e))
                continue
            remove_pending_alert(self.conn, key)
            delivered += 1
        return delivered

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

        # Compare with the last time this message read as a signal, not just the previous version,
        # so signal -> unreadable -> corrected signal still relays the correction.
        before = previous_signal(self.conn, msg.id, version)
        if isinstance(new, Signal):
            if before is None:
                ok, late_by = self._alert_timing(msg)
                if ok:
                    await self._send(f"sig:{msg.id}", format_signal_alert(new, self._lot(new), late_by))
            elif new != before:
                await self._send(f"edit:{msg.id}:{version}", format_edit_alert(before, new))
        elif isinstance(old, Signal):
            # It was a signal a moment ago and isn't one now (cancelled, or changed into something unreadable).
            buttons = review_buttons(msg.id) if isinstance(new, Unreadable) else None
            await self._send(f"edit:{msg.id}:{version}", format_signal_changed_alert(old, msg.text), buttons)

    async def on_deleted(self, message_ids: list[int]) -> None:
        known = mark_deleted(self.conn, message_ids, self.now())
        for mid in known:
            stored = signal_at(self.conn, mid)
            if stored is not None:
                await self._send(f"del:{mid}", format_deleted_alert(stored))
