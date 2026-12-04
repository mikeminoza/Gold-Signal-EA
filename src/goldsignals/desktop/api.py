"""Everything the desktop window shows and every action it can take, as plain JSON-ready data.

The window (pywebview) calls these methods from its own threads, so every call holds a lock
around the shared SQLite connection.
"""

from __future__ import annotations

import logging
import math
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from goldsignals.alerts import describe_followup
from goldsignals.config import Settings
from goldsignals.db import (
    ai_waiting,
    auto_orders_open,
    placed_orders,
    save_order_result,
    count_since,
    current_text,
    current_version,
    example_readings,
    get_setting,
    is_example,
    is_not_taken,
    is_queued,
    latest_parse,
    linked_updates,
    needs_a_look,
    orders_for,
    parse_source,
    record_auto_order,
    record_order,
    recent_signal_ids,
    save_link,
    save_parse,
    set_example,
    set_not_taken,
    set_setting,
    signal_at,
    signal_state,
    stats,
    stored_message,
    unqueue_ai,
    update_auto_order,
    version_count,
)
from goldsignals.eadata import export_ea_csv
from goldsignals import learned
from goldsignals.entry import entry_check
from goldsignals.gemini import KEY_PAGE, NOT_SET_UP, AiUnavailable, GeminiReader, reading_from_answer, to_answer
from goldsignals.link import link_followup
from goldsignals.models import FollowUp, FollowUpKind, Ignored, ParseResult, Signal, StoredSignal, Unreadable
from goldsignals.pipeline import RISK_MAX, RISK_MIN, current_balance, current_lot, current_risk_pct
from goldsignals.risk import lot_size

log = logging.getLogger(__name__)
LOOK_BACK = timedelta(days=7)  # Gemini readings that don't add up are flagged for this long
MESSAGE_FILTERS = ("all", "signal", "followup", "ignored", "check", "waiting", "unreadable", "example")
DEFAULT_MAX_LOT = 0.10  # safety cap for one-click orders; changeable in Settings
AUTO_FOLLOW_DAYS = 14  # how long after placing an order Auto trade still follows the group's messages on it
AUTO_ENTRY_SLACK = 0.3  # $ past the signal's entry that Auto trade still enters at the market (about a spread)
CONFIRM_FOR_SECONDS = 60  # a confirm box older than this must be reviewed again
PRICE_TOLERANCE = 2.0  # $ the price may move between confirming and sending
MIN_SL_DISTANCE = 0.5  # $ an SL closer than this to the price is refused


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(UTC).isoformat() if dt else None


_KIND_OF = {Signal: "signal", FollowUp: "followup", Ignored: "ignored", Unreadable: "unreadable"}


def _summary(reading: ParseResult | None) -> str:
    """A reading in a few words, for the Messages list."""
    if isinstance(reading, Signal):
        entry = f"{reading.entry_low:.2f}" if reading.entry_low == reading.entry_high else f"{reading.entry_low:.2f}–{reading.entry_high:.2f}"
        return f"{reading.direction.value.upper()} {entry} · SL {reading.sl:.2f}"
    if isinstance(reading, FollowUp):
        return describe_followup(reading)
    if isinstance(reading, Unreadable):
        return reading.reason[:1].upper() + reading.reason[1:]
    return "Not a trade"


class DesktopApi:
    def __init__(
        self,
        conn: sqlite3.Connection,
        settings: Settings,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        status_source: Callable[[], dict] | None = None,
        settings_conn: sqlite3.Connection | None = None,
        lock: threading.RLock | None = None,
        mt5=None,
        market: Callable[[], dict | None] | None = None,
        mt5_status: Callable[[], dict] | None = None,
        practice: bool = False,
        ai: GeminiReader | None = None,
    ):
        self.conn = conn
        self.ai = ai  # Gemini: "Ask Gemini" in Messages, and whether it's set up
        self.settings = settings
        self.now = now
        self.status_source = status_source
        self.settings_conn = settings_conn or conn  # risk, balance and preferences (shared by every mode)
        self._lock = lock or threading.RLock()
        self._new: set[int] = set()
        self.mt5 = mt5  # Mt5Link (or a stand-in): places orders, only after the user confirms
        self.market = market or (lambda: None)  # latest gold price from MT5, cached by the window
        self.practice = practice  # practice signals may only go to a DEMO account
        self.mt5_status = mt5_status or (lambda: {'state': 'not_installed', 'detail': '', 'account': None, 'symbol': None})

    # --- reading ---------------------------------------------------------------------------

    def _signal_row(self, stored: StoredSignal) -> dict:
        s = stored.signal
        lot = current_lot(self.settings_conn, self.settings, s)
        updates = linked_updates(self.conn, stored.message_id)
        latest = updates[-1] if updates else None
        not_taken = is_not_taken(self.conn, stored.message_id)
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
            "check": self._check(s, sl=self._current_sl(stored)[0])
            if s.market and not not_taken and signal_state(self.conn, stored.message_id) == "open" else None,
            "orders": orders_for(self.conn, stored.message_id),
            "not_taken": not_taken,  # the user said they didn't place it: no live check, no alerts for it
        }

    def _check(self, s, price: dict | None = None, sl: float | None = None) -> dict | None:
        price = price or self.market()
        if not price:
            return None
        return entry_check(s.direction.value, s.entry_low, s.entry_high, s.sl if sl is None else sl, price['bid'], price['ask'])

    def _current_sl(self, stored) -> tuple[float, str | None]:
        """The group's stop now: (price, None) as posted, or after "move SL" / breakeven (the entry's middle)."""
        s = stored.signal
        sl, note = s.sl, None
        for _, _, f in linked_updates(self.conn, stored.message_id):
            if FollowUpKind.MOVE_SL in f.kinds:
                if f.new_sl is not None:
                    sl, note = f.new_sl, f'The group moved the SL to {f.new_sl:.2f} (was {s.sl:.2f}).'
                else:
                    sl = round((s.entry_low + s.entry_high) / 2, 2)
                    note = f'The group moved the SL to breakeven: using the middle of the entry range, {sl:.2f}.'
        return sl, note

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
                "gemini": self._gemini_state(),
                "settings": self._settings(),
                "mt5": self.mt5_status(),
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
                "source": parse_source(self.conn, stored.message_id),  # rules, ai (Gemini) or manual (you)
                "updates": [{"text": describe_followup(f), "at": _iso(at)} for _, at, f in updates],
                "group_text": current_text(self.conn, stored.message_id) or "",
                "edited": version_count(self.conn, stored.message_id) > 1,
                "current_sl": current_sl,
            })
            return row

    # --- Messages: every group message, how it was read, and fixing a reading -----------------------

    def _gemini_state(self) -> dict:
        waiting, reason = ai_waiting(self.conn)
        return {
            "configured": self.ai is not None and self.ai.configured(),
            "model": self.ai.model if self.ai is not None else None,
            "waiting": waiting,
            "problem": reason if waiting else None,
            "to_check": len(needs_a_look(self.conn, self.now() - LOOK_BACK)),
            "key_page": KEY_PAGE,
        }

    def messages(self, query: str = "", kind: str = "all", before_id: int | None = None, limit: int = 40) -> dict:
        """The group's messages, newest first, with how each was read. `kind` filters (MESSAGE_FILTERS); `query`
        searches the text; `before_id` pages back."""
        kind = kind if kind in MESSAGE_FILTERS else "all"
        limit = max(1, min(int(limit), 100))
        where = ["m.is_service = 0", "p.version = (SELECT MAX(version) FROM parses WHERE message_id = m.id)",
                 "v.version = (SELECT MAX(version) FROM versions WHERE message_id = m.id)"]
        args: list = []
        if kind in ("signal", "followup", "ignored", "unreadable"):
            where.append("p.kind = ?")
            args.append(kind)
        elif kind == "check":  # Gemini read it, but the reading doesn't add up
            where.append("p.kind = 'unreadable' AND EXISTS (SELECT 1 FROM parse_sources s"
                         " WHERE s.message_id = m.id AND s.version = p.version AND s.source = 'ai')")
        elif kind == "waiting":
            where.append("m.id IN (SELECT message_id FROM ai_queue)")
        elif kind == "example":
            where.append("m.id IN (SELECT message_id FROM examples)")
        words = str(query or "").strip()
        if words:
            where.append("v.text LIKE ? ESCAPE '\\'")
            args.append("%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if before_id is not None:
            where.append("m.id < ?")
            args.append(int(before_id))
        with self._lock:
            rows = self.conn.execute(
                "SELECT m.id FROM messages m JOIN parses p ON p.message_id = m.id JOIN versions v ON v.message_id = m.id"
                f" WHERE {' AND '.join(where)} ORDER BY m.date DESC, m.id DESC LIMIT ?",
                [*args, limit + 1],
            ).fetchall()
            items = [self._message_row(mid) for (mid,) in rows[:limit]]
            return {"items": items, "more": len(rows) > limit}

    def _message_row(self, message_id: int) -> dict:
        reading = latest_parse(self.conn, message_id)
        date, deleted, reply_to = self.conn.execute(
            "SELECT date, deleted_at, reply_to FROM messages WHERE id = ?", (message_id,)).fetchone()
        return {
            "id": message_id,
            "posted_at": datetime.fromisoformat(date).astimezone(UTC).isoformat(),
            "text": current_text(self.conn, message_id) or "",
            "kind": _KIND_OF[type(reading)] if reading is not None else "ignored",
            "summary": _summary(reading),
            "source": parse_source(self.conn, message_id),
            "waiting": is_queued(self.conn, message_id),
            "example": is_example(self.conn, message_id),
            "deleted": bool(deleted),
            "reply_to": reply_to,
        }

    def message_detail(self, message_id: int) -> dict | None:
        with self._lock:
            mid = int(message_id)
            if self.conn.execute("SELECT 1 FROM messages WHERE id = ?", (mid,)).fetchone() is None:
                return None
            row = self._message_row(mid)
            reading = latest_parse(self.conn, mid)
            reply = current_text(self.conn, row["reply_to"]) if row["reply_to"] else None
            waiting_reason = self.conn.execute("SELECT last_error FROM ai_queue WHERE message_id = ?", (mid,)).fetchone()
            row.update({
                "reply_text": reply,
                "reason": reading.reason if isinstance(reading, Unreadable) else None,
                "reading": to_answer(reading) if reading is not None and not isinstance(reading, Unreadable) else None,
                "waiting_reason": waiting_reason[0] if waiting_reason else None,
                "edited": version_count(self.conn, mid) > 1,
                "in_list": isinstance(reading, Signal),
            })
            return row

    def _apply_reading(self, message_id: int, version: int, reading: ParseResult, source: str) -> None:
        """Store a new reading of a message's current version, as the pipeline would have."""
        save_parse(self.conn, message_id, version, reading, source)
        unqueue_ai(self.conn, message_id)
        if isinstance(reading, Signal):  # Gemini's or your own reading: this group's layout may be learned from it
            try:
                learned.after_reading(self.conn, self.now())
            except Exception:
                log.exception("learning the group's layout failed")
        if isinstance(reading, FollowUp):
            msg = stored_message(self.conn, message_id)
            if msg is not None:
                linked = link_followup(self.conn, msg)
                save_link(self.conn, message_id, linked.message_id if linked else None)

    def save_reading(self, message_id: int, answer: dict) -> dict:
        """Fix a reading by hand: `answer` has the same fields as Gemini's (kind, direction, entry_low...). A message
        fixed into a signal joins the list; nothing is notified."""
        reading = reading_from_answer(answer if isinstance(answer, dict) else {})
        if isinstance(reading, str):
            return {"ok": False, "error": reading[:1].upper() + reading[1:] + "."}
        with self._lock:
            mid = int(message_id)
            if stored_message(self.conn, mid) is None:
                return {"ok": False, "error": "The group deleted that message."}
            self._apply_reading(mid, current_version(self.conn, mid), reading, "manual")
            return {"ok": True, "message": self.message_detail(mid)}

    def ask_ai(self, message_id: int) -> dict:
        """Ask Gemini about one message now (with the user's examples). Its reading replaces the current one."""
        if self.ai is None or not self.ai.configured():
            return {"ok": False, "error": NOT_SET_UP}
        mid = int(message_id)
        with self._lock:
            msg = stored_message(self.conn, mid)
            if msg is None:
                return {"ok": False, "error": "The group deleted that message."}
            version = current_version(self.conn, mid)
            reply = current_text(self.conn, msg.reply_to) if msg.reply_to else None
            examples = [(t, r) for t, r in example_readings(self.conn) if t != msg.text]
        try:
            reading = self.ai.read_now(msg.text, reply, examples)  # a few seconds: not holding the lock
        except AiUnavailable as e:
            return {"ok": False, "error": str(e)}
        with self._lock:
            if current_version(self.conn, mid) != version:
                return {"ok": False, "error": "The group edited that message meanwhile: ask again."}
            self._apply_reading(mid, version, reading, "ai")
            return {"ok": True, "message": self.message_detail(mid)}

    def set_example(self, message_id: int, on: bool) -> dict:
        """Use a message, with its current reading, as an example for Gemini (or stop using it)."""
        with self._lock:
            mid = int(message_id)
            reading = latest_parse(self.conn, mid)
            if on and (reading is None or isinstance(reading, Unreadable)):
                return {"ok": False, "error": "Give it a reading first (Signal, Update or Not a trade): Gemini learns from the reading."}
            set_example(self.conn, mid, bool(on), self.now())
            return {"ok": True, "example": bool(on)}

    def _settings(self) -> dict:
        return {
            "risk_pct": current_risk_pct(self.settings_conn, self.settings),
            "balance": current_balance(self.settings_conn, self.settings),
            "bring_to_front": get_setting(self.settings_conn, "bring_to_front") == "1",
            "alert_sound": get_setting(self.settings_conn, "alert_sound") != "0",
            "max_lot": self._max_lot(),
            "late_after_minutes": self.settings.late_after_minutes,
            "open_tp_target": self._open_tp_target(),
        }

    def _open_tp_target(self) -> bool:
        """A "TP: open" signal's order gets a TP at 1x the risk (on unless turned off in Settings). On the group's
        history this did as well as half at 1x and half at 2x with the SL moved to entry, which needs managing."""
        return get_setting(self.settings_conn, "open_tp_target") != "0"

    def _max_lot(self) -> float:
        value = get_setting(self.settings_conn, "max_lot")
        return float(value) if value is not None else DEFAULT_MAX_LOT

    # --- actions ---------------------------------------------------------------------------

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

    def set_open_tp_target(self, on: bool) -> dict:
        with self._lock:
            set_setting(self.settings_conn, "open_tp_target", "1" if on else "0")
        return {"ok": True}

    def set_alert_sound(self, on: bool) -> dict:
        with self._lock:
            set_setting(self.settings_conn, "alert_sound", "1" if on else "0")
        return {"ok": True}

    def alert_for(self, message_id: int) -> dict | None:
        """A new signal as the window's alert shows it."""
        with self._lock:
            stored = signal_at(self.conn, int(message_id))
        if stored is None:
            return None
        s = stored.signal
        return {"signal_id": stored.message_id, "direction": s.direction.value, "entry_low": float(s.entry_low),
                "entry_high": float(s.entry_high), "sl": float(s.sl), "tps": [float(tp) for tp in s.tps],
                "tp_open": bool(s.tp_open), "market": bool(s.market), "at": stored.date.isoformat()}

    def set_bring_to_front(self, on: bool) -> dict:
        with self._lock:
            set_setting(self.settings_conn, "bring_to_front", "1" if on else "0")
        return {"ok": True}

    def set_taken(self, message_id: int, taken: bool) -> dict:
        """"I didn't take it" (taken False) or "I took it after all" (True). A signal not taken loses its live price
        check, its updates, edits and deletion aren't alerted, and the EA data export says so. One placed from Gold
        Signals can't be marked not taken: the order is in MT5."""
        with self._lock:
            stored = signal_at(self.conn, int(message_id))
            if stored is None:
                return {"ok": False, "error": "That signal isn't here any more."}
            placed = orders_for(self.conn, stored.message_id)
            if not taken and placed:
                return {"ok": False, "error": f"You placed this signal from Gold Signals (ticket #{placed[-1]['ticket']}), "
                        "so it was taken. Close the trade in MT5 if you don't want it."}
            set_not_taken(self.conn, stored.message_id, not taken, self.now())
            return {"ok": True, "not_taken": not taken}

    # --- the NEW badge -----------------------------------------------------------------------

    def note_new_signal(self, message_id: int) -> None:
        self._new.add(int(message_id))

    def new_count(self) -> int:
        """How many signals still wear the NEW badge (a group's tab shows it)."""
        return len(self._new)

    def mark_seen(self, message_id: int) -> None:
        self._new.discard(int(message_id))

    # --- trading (each order only after the user confirms it in the window) --------------------

    def prepare_order(self, message_id: int) -> dict:
        """Everything the confirm box shows (and a `confirm` token of exactly that), or why it can't be placed."""
        with self._lock:
            stored = signal_at(self.conn, int(message_id))
            if stored is None:
                return {"ok": False, "error": "That signal isn't here any more."}
            state = signal_state(self.conn, stored.message_id)
            if state != "open":
                return {"ok": False, "error": f"This signal is {state}: the group has ended it."}
            if is_not_taken(self.conn, stored.message_id):
                return {"ok": False, "error": "You marked this signal \"not taken\". Click \"I took it after all\" first."}
            if not stored.signal.market:
                return {"ok": False, "error": "This is a LIMIT/STOP signal: the group's order waits for a price. "
                        "Place it as a pending order in MT5 yourself (copy the entry prices)."}
            balance = current_balance(self.settings_conn, self.settings)
            risk_pct = current_risk_pct(self.settings_conn, self.settings)
            if balance is None:
                return {"ok": False, "error": "Set your account balance in Settings first, so the lot can be worked out."}
            sl, sl_note = self._current_sl(stored)
            placed = orders_for(self.conn, stored.message_id)
            max_lot = self._max_lot()
            open_target = self._open_tp_target()
        if self.mt5 is None:
            return {"ok": False, "error": "MT5 isn't connected."}
        status = self.mt5.status()
        if status["state"] != "ready":
            return {"ok": False, "error": f"MT5 isn't ready: {status['detail']}"}
        account = status["account"]
        if self.practice and not account["demo"]:
            return {"ok": False, "error": "Practice signals can only be placed on a DEMO account. "
                    "Log MT5 into a demo account, or switch to Live for the group's real signals."}
        price = self.mt5.price()
        if not price:
            return {"ok": False, "error": "MT5 has no price for gold right now (market closed?)."}
        s = stored.signal
        buy = s.direction.value == "buy"
        check = self._check(s, price, sl=sl)
        if check["state"] == "past_sl":
            return {"ok": False, "error": f"Price ({check['price']:.2f}) is already past the SL ({sl:.2f}): this signal is no longer valid."}
        fill = price["ask"] if buy else price["bid"]
        distance = abs(fill - sl)
        if distance < MIN_SL_DISTANCE:
            return {"ok": False, "error": f"The SL ({sl:.2f}) is too close to the current price ({fill:.2f})."}
        st = self.settings
        sized = lot_size(balance, risk_pct, fill, fill, sl, st.contract_size, st.min_lot, st.lot_step)  # at the live price
        lots = min(sized.lots, max_lot)
        risk_amount = round(lots * distance * st.contract_size, 2)
        risk = {"amount": risk_amount, "pct": round(risk_amount / balance * 100, 2), "fits": risk_amount <= balance * risk_pct / 100 + 1e-9}

        warnings = []
        if sl_note:
            warnings.append(sl_note)
        if check["state"] == "late":
            warnings.append(f"Price is ${check['distance']:.2f} past the entry range: a late entry.")
        if check["state"] == "better":
            warnings.append(f"Price is ${check['distance']:.2f} outside the range on the other side, closer to your SL.")
        if not risk["fits"]:
            warnings.append(f"Even {lots:.2f} lots risks ${risk_amount:.2f} ({risk['pct']:.1f}%), over your {risk_pct:g}% limit.")
        if sized.lots > max_lot:
            warnings.append(f"Lot capped at your max lot ({max_lot:g}).")
        if not account["demo"]:
            warnings.append("This is a REAL money account.")
        if not account["hedging"]:
            warnings.append("Your account is a netting account: this merges with any open gold position.")
        if placed:
            warnings.append(f"You already placed this signal (ticket #{placed[-1]['ticket']}).")
        tp_from_risk = not s.tps and open_target  # the group gave no TP: 1x the risk, from this price to the SL
        order = {
            "signal_id": stored.message_id,
            "direction": s.direction.value,
            "symbol": status["symbol"],
            "lots": lots,
            "sl": sl,
            "tp": round(fill + distance if buy else fill - distance, 2) if tp_from_risk else (s.tps[0] if s.tps else None),
            "price": fill,
        }
        confirm = {k: order[k] for k in ("signal_id", "direction", "symbol", "sl", "tp", "price")}
        confirm.update({"account": f"{account['login']}@{account['server']}", "at": self.now().astimezone(UTC).isoformat()})
        return {
            "ok": True,
            "order": order,
            "signal": {"entry_low": s.entry_low, "entry_high": s.entry_high, "posted_at": _iso(stored.date)},
            "check": check,
            "risk": risk,
            "account": account,
            "warnings": warnings,
            "max_lot": max_lot,
            "tp_from_risk": tp_from_risk,
            "confirm": confirm,
        }

    def place_order(self, message_id: int, lots, confirm: dict | None) -> dict:
        """Send exactly the order the user confirmed, or nothing if anything changed since."""
        if not confirm:
            return {"ok": False, "error": "Review the order first."}
        try:
            lots = float(lots)
        except (TypeError, ValueError):
            return {"ok": False, "error": "The lot must be a number, e.g. 0.01."}
        with self._lock:
            max_lot = self._max_lot()
        if not (math.isfinite(lots) and 0 < lots <= max_lot + 1e-9):
            return {"ok": False, "error": f"The lot must be above 0 and at most your max lot ({max_lot:g}). Change the max lot in Settings."}
        prepared = self.prepare_order(message_id)  # fresh checks right before sending
        if not prepared["ok"]:
            return prepared
        now = prepared["confirm"]
        from_risk = prepared["tp_from_risk"]
        try:
            age = (self.now() - datetime.fromisoformat(confirm["at"])).total_seconds()
            same = all(now[k] == confirm.get(k) for k in ("signal_id", "direction", "symbol", "sl", "account"))
            # A TP at 1x the risk follows the price (twice as far as the price moves): within that, the TP the user
            # saw is the one sent. Any other TP must be exactly the same.
            same = same and (abs(now["tp"] - float(confirm["tp"])) <= 2 * PRICE_TOLERANCE if from_risk and confirm.get("tp") is not None
                             else now["tp"] == confirm.get("tp"))
            moved = abs(now["price"] - float(confirm["price"]))
        except (KeyError, TypeError, ValueError):
            same, age, moved = False, 0, 0
        if not same or age > CONFIRM_FOR_SECONDS or moved > PRICE_TOLERANCE:
            return {"ok": False, "changed": True, "prepared": prepared,
                    "error": "Things changed since you looked (the signal, your MT5 account or the price). Please review the order again."}
        o = prepared["order"]
        tp = float(confirm["tp"]) if from_risk else o["tp"]
        result = self.mt5.place_order(o["direction"], lots, o["sl"], tp, comment=f"Gold Signals #{o['signal_id']}")
        if result.get("ok"):
            try:
                with self._lock:
                    record_order(self.conn, o["signal_id"], result["ticket"], result.get("volume", lots), result["price"],
                                 o["sl"], tp, self.now())
            except Exception:  # the order IS placed: never report it as failed
                log.exception("order %s placed but not recorded", result.get("ticket"))
        return result

    # --- the app's own Auto trade: new signals placed without asking (the Bridge calls these every 2 s) ----

    def auto_place_due(self, within: timedelta) -> list[int]:
        """The signals the app's Auto trade may place now, oldest first: posted in the last `within`, still open,
        not marked not taken, with no order from the app yet. Their limit-order signals too."""
        since = self.now() - within
        with self._lock:
            due = []
            for mid in recent_signal_ids(self.conn, 20):
                stored = signal_at(self.conn, mid)
                if stored is None or stored.date < since:
                    continue
                if is_not_taken(self.conn, mid) or orders_for(self.conn, mid) or signal_state(self.conn, mid) != "open":
                    continue
                due.append(mid)
        return due[::-1]

    def trades(self, limit: int = 300) -> list[dict]:
        """Every order placed from this group's signals, newest first, each with how it's doing in MT5: `state` is
        "open", "waiting", "closed", "none" (MT5 has no trade for it) or "unknown" (MT5 isn't open). A closed
        trade's result is saved, so it stays in the history after MT5 forgets it."""
        with self._lock:
            rows = placed_orders(self.conn, limit)
            for r in rows:
                stored = signal_at(self.conn, r["signal_id"])
                r["direction"] = stored.signal.direction.value if stored else None
        ask = getattr(self.mt5, "trade_result", None)
        for r in rows:
            if r["exit"] is not None:
                r["state"] = "closed"
                continue
            try:
                now = ask(r["ticket"]) if ask else None
            except Exception:
                log.exception("asking MT5 about order %s failed", r["ticket"])
                now = None
            r["state"] = now["state"] if now else "unknown"
            if now:
                r["profit"], r["exit"] = now["profit"], now["exit"]
                if now["state"] == "closed":
                    with self._lock:
                        save_order_result(self.conn, r["ticket"], now["profit"], now["exit"])
        return rows

    def auto_trade_of(self, message_id: int) -> dict | None:
        """A signal as Auto trade compares it with another group's: its direction, entry range and when it was posted."""
        with self._lock:
            stored = signal_at(self.conn, int(message_id))
        if stored is None:
            return None
        s = stored.signal
        return {"signal_id": stored.message_id, "direction": s.direction.value, "low": float(s.entry_low),
                "high": float(s.entry_high), "at": stored.date}

    def auto_open_trades(self) -> list[dict]:
        """The signals Auto trade placed that it isn't done with, each as `auto_trade_of` gives it."""
        with self._lock:
            ids = list(auto_orders_open(self.conn, self.now() - timedelta(days=AUTO_FOLLOW_DAYS)))
        return [t for t in (self.auto_trade_of(mid) for mid in ids) if t is not None]

    def auto_place(self, message_id: int, account: str) -> dict:
        """Copy a signal into MT5 without asking: one order per TP of the group, each with their SL.

        The entry is the signal's own: at the market while price is at their entry or better (or within
        AUTO_ENTRY_SLACK past it), else a pending limit at the edge of their entry that price left, which MT5 deletes
        after an hour. The lot for your risk % is split across the orders, and never under the smallest lot: a signal
        is placed even when that risks more than your limit (`risk` says how much), unless you set a max loss per
        signal: then the lot is made smaller, or only their first TPs get an order, or none. Only on the `account`
        ("•••567@Server") Auto trade was turned on for. `retry`: it couldn't be tried (MT5 not ready, no price), so
        it may be tried again while the signal is new; else the answer is final."""
        no = {"ok": False, "retry": False}
        with self._lock:
            stored = signal_at(self.conn, int(message_id))
            if stored is None:
                return {**no, "error": "That signal isn't here any more."}
            state = signal_state(self.conn, stored.message_id)
            if state != "open":
                return {**no, "error": f"The group has ended it ({state})."}
            if is_not_taken(self.conn, stored.message_id) or orders_for(self.conn, stored.message_id):
                return {**no, "error": "It's marked not taken, or already placed."}
            balance = current_balance(self.settings_conn, self.settings)
            risk_pct = current_risk_pct(self.settings_conn, self.settings)
            sl, _ = self._current_sl(stored)
            sl_key = self._sl_move(stored.message_id)[0]
            max_loss = self.auto_max_loss()
            max_lot = self._max_lot()
            open_target = self._open_tp_target()
        if balance is None:
            return {**no, "error": "Set your account balance in Settings first, so the lot can be worked out."}
        status = self.mt5.status() if self.mt5 is not None else None
        if status is None or status["state"] != "ready":
            return {**no, "retry": True, "error": "MT5 isn't ready."}
        acct = status["account"]
        if f"{acct['login']}@{acct['server']}" != account:
            return {**no, "wrong_account": True, "error": "MT5 is logged into another account than the one Auto trade was turned on for."}
        if self.practice and not acct["demo"]:
            return {**no, "error": "Practice signals can only be placed on a DEMO account."}
        price = self.mt5.price()
        if not price:
            return {**no, "retry": True, "error": "MT5 has no price for gold right now (market closed?)."}
        s = stored.signal
        buy = s.direction.value == "buy"
        check = self._check(s, price, sl=sl)
        if check["state"] == "past_sl":
            return {**no, "error": f"Price ({check['price']:.2f}) is already past the SL ({sl:.2f})."}
        # Price already left their entry: wait for it there, at the edge of the range it left
        limit = (s.entry_high if buy else s.entry_low) if check["state"] == "late" and check["distance"] > AUTO_ENTRY_SLACK else None
        entry = limit if limit is not None else check["price"]
        distance = abs(entry - sl)
        if distance < MIN_SL_DISTANCE:
            return {**no, "error": f"The SL ({sl:.2f}) is too close to the entry ({entry:.2f})."}
        st = self.settings
        tps: list[float | None] = list(s.tps)
        if not tps:  # the group gave no TP: 1x the risk when that's your setting, else none
            tps = [round(entry + distance if buy else entry - distance, 2) if open_target else None]
        if limit is None:  # at the market a TP price already passed can't be an order's TP: those are left out
            ahead = [tp for tp in tps if tp is None or (tp > entry if buy else tp < entry)]
            if not ahead:
                return {**no, "error": f"Price ({entry:.2f}) is already past the group's last TP."}
            tps = ahead
        one_only = len(tps) > 1 and not acct.get("hedging", True)
        if one_only:  # a netting account merges every gold order into one position with one TP: only their first
            tps = tps[:1]
        total = min(lot_size(balance, risk_pct, entry, entry, sl, st.contract_size, st.min_lot, st.lot_step).lots, max_lot)
        step = Decimal(str(st.lot_step))
        each = float((Decimal(str(total)) / len(tps) / step).to_integral_value(rounding="ROUND_FLOOR") * step)
        each = max(each, st.min_lot)  # the smallest lot can't be split: every TP still gets its order
        # Your max loss per signal: a smaller lot on every order first, then fewer orders (their first TPs), or none
        cut_from = 0
        per_lot = distance * st.contract_size  # $ one lot loses at the SL
        if max_loss is not None and len(tps) * each * per_lot > max_loss + 1e-9:
            fit = float((Decimal(str(max_loss / (len(tps) * per_lot))) / step).to_integral_value(rounding="ROUND_FLOOR") * step)
            if fit >= st.min_lot:
                each = fit
            else:
                each = st.min_lot
                keep = int((max_loss + 1e-9) // (each * per_lot))
                if keep < 1:
                    return {**no, "error": f"Even one order at {each:.2f} lots would lose ${each * per_lot:.2f} at the SL, "
                            f"over your max loss per signal (${max_loss:g})."}
                cut_from, tps = len(tps), tps[:keep]
        placed, errors, expires = [], [], True
        for tp in tps:
            comment = f"Gold Signals #{stored.message_id}" + (f" TP{s.tps.index(tp) + 1}" if tp in s.tps else "")
            r = self.mt5.place_order(s.direction.value, each, sl, tp, comment=comment, limit=limit)
            if not r.get("ok"):
                errors.append(r.get("error") or "MT5 refused it.")
                continue
            lots, at = r.get("volume", each), r.get("price", entry)
            expires = expires and r.get("expires", True)
            placed.append({"ticket": r["ticket"], "lots": lots, "price": at, "tp": tp})
            try:
                with self._lock:
                    record_order(self.conn, stored.message_id, r["ticket"], lots, at, sl, tp, self.now())
                    record_auto_order(self.conn, stored.message_id, r["ticket"], sl_key, self.now())
            except Exception:  # the order IS placed: never report it as failed
                log.exception("order %s placed but not recorded", r.get("ticket"))
        if not placed:
            return {**no, "error": errors[0]}
        amount = round(sum(o["lots"] for o in placed) * distance * st.contract_size, 2)
        return {"ok": True, "retry": False, "direction": s.direction.value, "sl": sl, "entry": entry,
                "limit": limit, "expires": expires if limit is not None else None,
                "orders": placed, "errors": errors, "one_only": one_only, "cut_from": cut_from, "max_loss": max_loss,
                "risk": {"amount": amount, "pct": round(amount / balance * 100, 1), "limit_pct": risk_pct,
                         "fits": amount <= balance * risk_pct / 100 + 1e-9}}

    def auto_max_loss(self) -> float | None:
        """The most a signal's orders from Auto trade may lose at the SL, in $ (None: no limit set)."""
        value = get_setting(self.settings_conn, "auto_max_loss")
        try:
            return float(value) if value else None
        except ValueError:
            return None

    def set_auto_max_loss(self, value) -> dict:
        text = str(value if value is not None else "").strip().lstrip("$")
        if not text:
            with self._lock:
                set_setting(self.settings_conn, "auto_max_loss", "")
            return {"ok": True, "max_loss": None}
        try:
            amount = float(text)
        except ValueError:
            amount = math.nan
        if not (math.isfinite(amount) and 1 <= amount <= 1_000_000):
            return {"ok": False, "error": "Max loss per signal must be a number of dollars, 1 or more (or empty for no limit)."}
        with self._lock:
            set_setting(self.settings_conn, "auto_max_loss", f"{amount:g}")
        return {"ok": True, "max_loss": amount}

    def _sl_move(self, message_id: int) -> tuple[str, float | None]:
        """The group's last "move SL" for a signal: ("", None) none, ("be", None) breakeven, or (key, the price)."""
        key, value = "", None
        for _, _, f in linked_updates(self.conn, message_id):
            if FollowUpKind.MOVE_SL in f.kinds:
                key, value = (f"{f.new_sl:.2f}", f.new_sl) if f.new_sl is not None else ("be", None)
        return key, value

    def auto_follow(self, account: str) -> list[dict]:
        """Do what the group said since, on the orders Auto trade placed (never on any other): "close" or "cancel"
        closes a signal's trades at the market and deletes its waiting limits; "move SL" sets their SL (breakeven:
        each trade's own entry price). And when the trade with their TP1 closes at its TP, the SL of the signal's other
        orders is moved to their own entry price. Each instruction is done once per order; one MT5 refuses is reported, not
        repeated. Returns what happened, a line per signal: {signal_id, ok, text}. Nothing while MT5 isn't ready or
        is logged into another account: it's done when it is again."""
        with self._lock:
            todo, tp1 = [], []
            for mid, rows in auto_orders_open(self.conn, self.now() - timedelta(days=AUTO_FOLLOW_DAYS)).items():
                kinds = {k for _, _, f in linked_updates(self.conn, mid) for k in f.kinds}
                end = "cancel" if FollowUpKind.CANCEL in kinds else "close" if FollowUpKind.CLOSE in kinds else None
                key, value = self._sl_move(mid)
                if end or (key and any(k != key for _, k in rows)):
                    todo.append((mid, rows, end, key, value))
                stored = None if end else signal_at(self.conn, mid)
                if stored is not None and len(stored.signal.tps) > 1 and len(rows) > 1:
                    mine = {t for t, _ in rows}
                    first = next((o["ticket"] for o in orders_for(self.conn, mid)
                                  if o["ticket"] in mine and o["tp"] == stored.signal.tps[0]), None)
                    if first is not None:
                        tp1.append((mid, first, sorted(mine - {first})))
        if (not todo and not tp1) or self.mt5 is None:
            return []
        status = self.mt5.status()
        if status["state"] != "ready" or f"{status['account']['login']}@{status['account']['server']}" != account:
            return []
        events = []
        for mid, rows, end, key, value in todo:
            counts, errors = {"trade": 0, "limit": 0, "moved": 0}, []
            for ticket, had in rows:
                if not end and had == key:
                    continue
                r = self.mt5.close_ticket(ticket) if end else self.mt5.move_sl(ticket, value)
                if r.get("retry"):
                    continue
                with self._lock:
                    update_auto_order(self.conn, ticket, sl_key=None if end else key, done=bool(end) or bool(r.get("gone")))
                if not r.get("ok"):
                    errors.append(r.get("error") or "MT5 refused it.")
                elif not r.get("gone"):
                    counts[r.get("was", "trade") if end else "moved"] += 1
            if not errors and not any(counts.values()):
                continue
            if end:
                parts = [f"closed {counts['trade']} trade{'s' if counts['trade'] != 1 else ''}"] if counts["trade"] else []
                if counts["limit"]:
                    parts.append(f"deleted {counts['limit']} waiting limit{'s' if counts['limit'] != 1 else ''}")
                text = f"Signal #{mid}: the group said {end}: {' and '.join(parts) or 'nothing done'}."
            else:
                to = "breakeven" if value is None else f"{value:.2f}"
                text = f"Signal #{mid}: the group moved the SL to {to}: changed on {counts['moved']} order{'s' if counts['moved'] != 1 else ''}."
            if errors:
                text += f" {len(errors)} not done: {errors[0]}"
            events.append({"signal_id": mid, "ok": not errors, "text": text})
        for mid, first, others in tp1:  # TP1's trade closed at its TP: the rest can no longer lose
            why = self.mt5.exit_reason(first)
            if why in (None, "open"):
                continue
            moved, errors, wait = 0, [], False
            for ticket in others if why == "tp" else []:
                r = self.mt5.move_sl(ticket, None)
                if r.get("retry"):
                    wait = True
                elif r.get("gone"):
                    with self._lock:
                        update_auto_order(self.conn, ticket, done=True)
                elif r.get("ok"):
                    moved += 1
                else:
                    errors.append(r.get("error") or "MT5 refused it.")
            if wait:
                continue
            with self._lock:
                update_auto_order(self.conn, first, done=True)
            if moved or errors:
                text = f"Signal #{mid}: TP1 hit: SL moved to entry on {moved} order{'s' if moved != 1 else ''}."
                if errors:
                    text += f" {len(errors)} not done: {errors[0]}"
                events.append({"signal_id": mid, "ok": not errors, "text": text})
        return events

    def lot_for_fill(self, message_id: int, fill_price) -> dict:
        """Your real risk if you got filled at `fill_price` instead of the range."""
        try:
            fill = float(fill_price)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Type the price you got filled at, e.g. 2648.50."}
        with self._lock:
            stored = signal_at(self.conn, int(message_id))
            balance = current_balance(self.settings_conn, self.settings)
            risk = current_risk_pct(self.settings_conn, self.settings)
        if stored is None or balance is None:
            return {"ok": False, "error": "Set your account balance in Settings first."}
        s = stored.signal
        if (s.direction.value == "buy" and fill <= s.sl) or (s.direction.value == "sell" and fill >= s.sl):
            return {"ok": False, "error": "That price is past the SL."}
        st = self.settings
        r = lot_size(balance, risk, fill, fill, s.sl, st.contract_size, st.min_lot, st.lot_step)
        return {"ok": True, "lots": r.lots, "risk_amount": r.risk_amount, "risk_pct": r.risk_pct, "fits": r.fits}

    def set_max_lot(self, value) -> dict:
        try:
            lots = float(value)
        except (TypeError, ValueError):
            lots = math.nan
        if not (math.isfinite(lots) and 0.01 <= lots <= 100):
            return {"ok": False, "error": "Max lot must be between 0.01 and 100."}
        with self._lock:
            set_setting(self.settings_conn, "max_lot", str(lots))
        return {"ok": True, "max_lot": lots}

    def export_ea(self, folder) -> dict:
        """Every signal with its snapshot and outcome, as a CSV for building an EA."""
        folder = Path(folder)
        stamp = f"{self.now().astimezone():%Y-%m-%d-%H%M%S}"
        path = folder / f"gold-signals-ea-{stamp}.csv"
        n = 2
        while path.exists():  # two exports in the same second
            path = folder / f"gold-signals-ea-{stamp}-{n}.csv"
            n += 1
        with self._lock:
            rows = export_ea_csv(self.conn, path)
        return {"ok": True, "path": str(path), "rows": rows}
