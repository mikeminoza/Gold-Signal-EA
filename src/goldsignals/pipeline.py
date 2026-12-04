"""Every group message goes through here: store it, read it, link it, and alert the user.

Reading: the rules in reader.py first; a recent message they can't read goes to Gemini (gemini.py). When
Gemini can't answer (not set up, offline, its limit), the message waits in ai_queue and retry_ai() asks
again later, then alerts it like a new message (marked late if it is).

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
    format_ai_waiting_alert,
    format_check_alert,
    format_deleted_alert,
    format_edit_alert,
    format_followup_alert,
    format_signal_alert,
    format_signal_changed_alert,
)
from goldsignals.config import Settings
from goldsignals.db import (
    add_pending_alert,
    ai_queue,
    current_text,
    current_version,
    example_readings,
    get_setting,
    is_not_taken,
    is_queued,
    latest_parse,
    mark_alert_sent,
    mark_deleted,
    parse_before,
    parse_source,
    pending_alerts,
    previous_signal,
    queue_for_ai,
    remove_pending_alert,
    save_link,
    save_message,
    save_parse,
    save_version,
    signal_at,
    stored_message,
    unqueue_ai,
)
from goldsignals.gemini import NOT_SET_UP, AiUnavailable, GeminiReader
from goldsignals.link import link_followup
from goldsignals.models import FollowUp, ParseResult, RawMessage, Signal, Unreadable
from goldsignals import learned
from goldsignals.reader import parse_message
from goldsignals.risk import LotResult, lot_size

log = logging.getLogger(__name__)

AI_WARN_EVERY = timedelta(hours=6)  # at most one "waiting for Gemini" notification this often
AI_RETRY_BATCH = 10  # messages asked about per retry, so a long wait can't use up Gemini's limit at once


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
        ai: GeminiReader | None = None,
    ):
        self.conn = conn
        self.settings = settings
        self.notifier = notifier
        self.now = now
        self.settings_conn = settings_conn or conn  # where risk / balance live
        self.ai = ai  # reads what the rules can't; None: such messages wait until Gemini is set up
        self._ai_warned_at: datetime | None = None
        self._batching = False  # catching up after being offline: late alerts become one summary
        self._missed = {"signal": 0, "update": 0, "check": 0}

    def _lot(self, signal: Signal) -> LotResult | None:
        return current_lot(self.settings_conn, self.settings, signal)

    # --- reading ---------------------------------------------------------------------------

    async def _read(self, msg: RawMessage, version: int, warn: bool = True) -> tuple[ParseResult, str]:
        """The rules first, then this group's learned layouts, then Gemini for a recent message neither can read.
        Returns (reading, who read it)."""
        result = parse_message(msg.text)
        if not isinstance(result, Unreadable):
            return result, "rules"
        fitted = learned.read(msg.text, learned.load(self.conn))
        if isinstance(fitted, Signal):
            return fitted, "rules"
        if self.now() - (msg.edit_date or msg.date) > timedelta(hours=self.settings.catchup_alert_hours):
            return result, "rules"  # old history (the first download): Gemini can read it from Messages if needed
        answer = await self._ask_ai(msg, version, warn)
        return (answer, "ai") if answer is not None else (result, "rules")

    def reread_history(self) -> int:
        """Read again the stored messages the rules couldn't read, with the rules as they are now (an update may
        have added one). Oldest first, so an update finds its signal. No alerts: this is history. Gemini's and the
        user's own readings, and messages waiting for Gemini, are left alone. Returns how many are read now."""
        rows = self.conn.execute(
            "SELECT p.message_id, p.version FROM parses p JOIN messages m ON m.id = p.message_id"
            " WHERE p.kind = 'unreadable' AND m.deleted_at IS NULL"
            " AND p.version = (SELECT MAX(version) FROM versions v WHERE v.message_id = p.message_id)"
            " AND NOT EXISTS (SELECT 1 FROM parse_sources s WHERE s.message_id = p.message_id AND s.version = p.version)"
            " AND p.message_id NOT IN (SELECT message_id FROM ai_queue) ORDER BY p.message_id"
        ).fetchall()
        read = 0
        for mid, version in rows:
            msg = stored_message(self.conn, mid)
            result = parse_message(msg.text) if msg is not None else None
            if result is None or isinstance(result, Unreadable):
                continue
            save_parse(self.conn, mid, version, result, "rules")
            if isinstance(result, FollowUp):
                linked = link_followup(self.conn, msg)
                save_link(self.conn, mid, linked.message_id if linked else None)
            read += 1
        if read:
            log.info("read %d stored messages again with the current rules", read)
        return read + self._reread_signals() + learned.apply_to_history(self.conn)

    def _reread_signals(self) -> int:
        """Signals the rules read before, read again with the rules as they are now: an update may read more of the
        same message (a "Target Level" it didn't know as a TP). Only a signal that is still a signal is changed;
        Gemini's and the user's own readings are left alone. Returns how many changed."""
        rows = self.conn.execute(
            "SELECT p.message_id, p.version FROM parses p JOIN messages m ON m.id = p.message_id"
            " WHERE p.kind = 'signal' AND m.deleted_at IS NULL"
            " AND p.version = (SELECT MAX(version) FROM versions v WHERE v.message_id = p.message_id)"
            " AND NOT EXISTS (SELECT 1 FROM parse_sources s WHERE s.message_id = p.message_id AND s.version = p.version)"
            " ORDER BY p.message_id"
        ).fetchall()
        changed = 0
        for mid, version in rows:
            msg, old = stored_message(self.conn, mid), latest_parse(self.conn, mid)
            new = parse_message(msg.text) if msg is not None else None
            if isinstance(new, Signal) and isinstance(old, Signal) and new != old:
                save_parse(self.conn, mid, version, new, "rules")
                changed += 1
        if changed:
            log.info("%d stored signals read differently with the current rules", changed)
        return changed

    async def learn_format(self) -> int:
        """Adapt to a group whose layout no rule knows: ask Gemini about a few stored messages of its commonest
        unread layouts (ones that say buy or sell and carry prices), learn a template from its readings, and read
        the rest of the history with it. A layout is asked about once. Returns how many stored messages that read."""
        if self.ai is None or not self.ai.configured():
            return 0
        for mids in learned.layouts_to_ask(self.conn):
            skel = None
            for mid in mids:
                msg = stored_message(self.conn, mid)
                if msg is None:
                    continue
                skel = learned.skeleton(msg.text)[0]
                try:
                    reply = current_text(self.conn, msg.reply_to) if msg.reply_to else None
                    result = await self.ai.read(msg.text, reply, example_readings(self.conn))
                except AiUnavailable as e:
                    log.info("learning this group's layout waits for Gemini: %s", e)
                    return learned.apply_to_history(self.conn)
                save_parse(self.conn, mid, current_version(self.conn, mid), result, "ai")
            learned.relearn(self.conn, self.now())
            if skel is not None and skel not in learned.load(self.conn):
                learned.mark_failed(self.conn, skel, self.now())  # Gemini's readings made no template: not asked again
        return learned.apply_to_history(self.conn)

    def _learn_from(self, result: ParseResult) -> None:
        """Gemini just read a signal: see whether this group's layout can be learned from it. Never raises."""
        if not isinstance(result, Signal):
            return
        try:
            learned.after_reading(self.conn, self.now())
        except Exception:
            log.exception("learning the group's layout failed")

    async def _ask_ai(self, msg: RawMessage, version: int, warn: bool = True) -> ParseResult | None:
        """Gemini's reading, or None when it can't answer now: the message then waits in ai_queue."""
        try:
            if self.ai is None:
                raise AiUnavailable(NOT_SET_UP)
            reply = current_text(self.conn, msg.reply_to) if msg.reply_to else None
            result = await self.ai.read(msg.text, reply, example_readings(self.conn))
        except AiUnavailable as e:
            log.info("message %s waits for Gemini: %s", msg.id, e)
            queue_for_ai(self.conn, msg.id, version, str(e), self.now())
            if warn:
                await self._warn_ai(str(e))
            return None
        unqueue_ai(self.conn, msg.id)
        return result

    async def _warn_ai(self, reason: str) -> None:
        now = self.now()
        if self._ai_warned_at is not None and now - self._ai_warned_at < AI_WARN_EVERY:
            return
        self._ai_warned_at = now
        await self._send(f"aiwait:{now.isoformat()}", format_ai_waiting_alert(reason))

    async def retry_ai(self, limit: int = AI_RETRY_BATCH) -> int:
        """Ask Gemini again about messages waiting for it, oldest first, and alert what it reads like a new
        message (late if it is). Stops at the first failure. Returns how many were read."""
        if self.ai is None or not self.ai.configured():
            return 0
        read = 0
        for mid, version in ai_queue(self.conn, limit):
            msg = stored_message(self.conn, mid)
            if msg is None or current_version(self.conn, mid) != version:
                unqueue_ai(self.conn, mid)  # deleted, or edited since (the edit was read by itself)
                continue
            result = await self._ask_ai(msg, version)
            if result is None:
                break
            save_parse(self.conn, mid, version, result, "ai")
            self._learn_from(result)
            if version == 0:
                await self._after_new(msg, result)
            else:
                await self._after_edit(msg, version, parse_before(self.conn, mid, version), result, key_suffix=":ai")
            read += 1
        return read

    async def retry(self) -> None:
        """Undelivered alerts, then messages waiting for Gemini (the sweep calls this every few minutes)."""
        await self.retry_pending()
        await self.retry_ai()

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

    def _muted(self, key: str, signal_id: int | None) -> bool:
        """The user said they didn't take this signal: its updates, edits and deletion aren't alerted. The key is
        marked sent anyway, so saying "I took it after all" later never replays old alerts."""
        if signal_id is None or not is_not_taken(self.conn, signal_id):
            return False
        mark_alert_sent(self.conn, key)
        return True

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

    def begin_catch_up(self) -> None:
        """From now until end_catch_up(), late alerts are counted instead of sent one by one."""
        self._batching = True
        self._missed = {"signal": 0, "update": 0, "check": 0}

    async def end_catch_up(self) -> None:
        """Send one "while you were away" summary for everything counted (nothing if nothing was missed)."""
        self._batching = False
        m = self._missed
        if not any(m.values()):
            return
        parts = [f"{n} {word}{'' if n == 1 else 's'}" for word, n in
                 (("signal", m["signal"]), ("update", m["update"]), ("message to check", m["check"])) if n]
        text = "📬 While you were away: " + ", ".join(parts) + "\nThey're in the list now (marked Late if still open)."
        await self._send(f"summary:{self.now().isoformat()}", text)

    async def _alert_for(self, msg: RawMessage, result: ParseResult, linked=None) -> None:
        ok, late_by = self._alert_timing(msg)
        if not ok:
            return
        if isinstance(result, Unreadable) and (is_queued(self.conn, msg.id) or parse_source(self.conn, msg.id) != "ai"):
            return  # waiting for Gemini: one "waiting" notice covers them all (_warn_ai)
        kind = {Signal: "signal", FollowUp: "update", Unreadable: "check"}.get(type(result))
        if isinstance(result, FollowUp):
            linked = linked if linked is not None else link_followup(self.conn, msg)
            if self._muted(f"fu:{msg.id}", linked.message_id if linked else None):
                return  # nor counted in "while you were away"
        if kind and self._batching and late_by is not None:
            key = {"signal": f"sig:{msg.id}", "update": f"fu:{msg.id}", "check": f"chk:{msg.id}"}[kind]
            if mark_alert_sent(self.conn, key):  # counted once, never re-sent later
                self._missed[kind] += 1
            return
        if isinstance(result, Signal):
            await self._send(f"sig:{msg.id}", format_signal_alert(result, self._lot(result), late_by))
        elif isinstance(result, FollowUp):
            await self._send(f"fu:{msg.id}", format_followup_alert(result, linked, late_by, group_text=msg.text))
        elif isinstance(result, Unreadable):
            await self._send(f"chk:{msg.id}", format_check_alert(msg.text, result.reason))

    # --- events ----------------------------------------------------------------------------

    async def on_message(self, msg: RawMessage, alert: bool = True) -> ParseResult | None:
        if not save_message(self.conn, msg):
            return None
        if msg.is_service:
            return None
        result, source = await self._read(msg, 0, warn=alert)
        save_parse(self.conn, msg.id, 0, result, source)
        if source == "ai":
            self._learn_from(result)
        await self._after_new(msg, result, alert)
        return result

    async def _after_new(self, msg: RawMessage, result: ParseResult, alert: bool = True) -> None:
        linked = None
        if isinstance(result, FollowUp):
            linked = link_followup(self.conn, msg)
            save_link(self.conn, msg.id, linked.message_id if linked else None)
        if alert:
            await self._alert_for(msg, result, linked)

    async def on_edit(self, msg: RawMessage) -> None:
        old = latest_parse(self.conn, msg.id)
        if old is None:
            # Never seen (e.g. posted while the app was off, edited during catch-up): treat it as new.
            # The usual age rules decide whether it alerts. A stored service message has no parse
            # either; on_message leaves it alone because it's already stored.
            await self.on_message(msg)
            return
        if current_text(self.conn, msg.id) == msg.text:
            return

        version = save_version(self.conn, msg.id, msg.text, msg.edit_date or self.now())
        unqueue_ai(self.conn, msg.id)  # the edit replaces whatever was waiting; it's read (and queued) by itself
        new, source = await self._read(msg, version)
        save_parse(self.conn, msg.id, version, new, source)
        if source == "ai":
            self._learn_from(new)
        await self._after_edit(msg, version, old, new)

    async def _after_edit(self, msg: RawMessage, version: int, old: ParseResult | None, new: ParseResult,
                          key_suffix: str = "") -> None:
        """Alert an edit. `key_suffix` keeps a later Gemini reading of the same edit from colliding with the alert
        sent when the edit arrived."""
        edit_key = f"edit:{msg.id}:{version}{key_suffix}"
        if isinstance(new, FollowUp):  # edited into an update: link it like a new one
            linked = link_followup(self.conn, msg)
            save_link(self.conn, msg.id, linked.message_id if linked else None)
            if not isinstance(old, Signal):
                if self._muted(edit_key, linked.message_id if linked else None):
                    return
                ok, late_by = self._alert_timing(msg)
                if ok:
                    await self._send(edit_key, format_followup_alert(new, linked, late_by, group_text=msg.text))
                return

        # Compare with the last time this message read as a signal, not just the previous version,
        # so signal -> unreadable -> corrected signal still relays the correction.
        before = previous_signal(self.conn, msg.id, version)
        if before is not None and self._muted(edit_key, msg.id):
            return  # a signal the user didn't take was edited, cancelled or made unreadable
        if isinstance(new, Signal):
            if before is None:
                ok, late_by = self._alert_timing(msg)
                if ok:
                    await self._send(f"sig:{msg.id}", format_signal_alert(new, self._lot(new), late_by))
            elif new != before:
                stored = signal_at(self.conn, msg.id)
                await self._send(edit_key, format_edit_alert(before, new, posted_at=stored.date if stored else None))
        elif isinstance(old, Signal) and not key_suffix:  # (a later Gemini reading: this went out with the edit)
            # It was a signal a moment ago and isn't one now (cancelled, or changed into something unreadable).
            await self._send(edit_key, format_signal_changed_alert(old, msg.text))

    async def on_deleted(self, message_ids: list[int]) -> None:
        known = mark_deleted(self.conn, message_ids, self.now())
        for mid in known:
            unqueue_ai(self.conn, mid)
            stored = signal_at(self.conn, mid)
            if stored is not None and not self._muted(f"del:{mid}", mid):
                await self._send(f"del:{mid}", format_deleted_alert(stored))
