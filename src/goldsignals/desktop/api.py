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
from datetime import UTC, datetime
from pathlib import Path

from goldsignals.alerts import REVIEW_BUTTONS, describe_followup
from goldsignals.config import Settings
from goldsignals.db import (
    count_since,
    current_text,
    get_setting,
    is_not_taken,
    label_review,
    linked_updates,
    next_review,
    orders_for,
    pending_review_count,
    record_order,
    recent_signal_ids,
    set_not_taken,
    set_setting,
    signal_at,
    signal_state,
    stats,
    version_count,
)
from goldsignals.eadata import export_ea_csv
from goldsignals.entry import entry_check
from goldsignals.models import FollowUpKind, StoredSignal
from goldsignals.pipeline import RISK_MAX, RISK_MIN, current_balance, current_lot, current_risk_pct
from goldsignals.risk import lot_size

log = logging.getLogger(__name__)
LABEL_NAMES = {value: label for label, value in REVIEW_BUTTONS}
DEFAULT_MAX_LOT = 0.10  # safety cap for one-click orders; changeable in Settings
CONFIRM_FOR_SECONDS = 60  # a confirm box older than this must be reviewed again
PRICE_TOLERANCE = 2.0  # $ the price may move between confirming and sending
MIN_SL_DISTANCE = 0.5  # $ an SL closer than this to the price is refused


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
        mt5=None,
        market: Callable[[], dict | None] | None = None,
        mt5_status: Callable[[], dict] | None = None,
        practice: bool = False,
    ):
        self.conn = conn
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
                "reviews_pending": pending_review_count(self.conn),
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
            "max_lot": self._max_lot(),
            "late_after_minutes": self.settings.late_after_minutes,
        }

    def _max_lot(self) -> float:
        value = get_setting(self.settings_conn, "max_lot")
        return float(value) if value is not None else DEFAULT_MAX_LOT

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

    def mark_seen(self, message_id: int) -> None:
        self._new.discard(int(message_id))

    def next_review(self) -> tuple[int, str] | None:
        with self._lock:
            return next_review(self.conn)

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
        order = {
            "signal_id": stored.message_id,
            "direction": s.direction.value,
            "symbol": status["symbol"],
            "lots": lots,
            "sl": sl,
            "tp": s.tps[0] if s.tps else None,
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
        try:
            age = (self.now() - datetime.fromisoformat(confirm["at"])).total_seconds()
            same = all(now[k] == confirm.get(k) for k in ("signal_id", "direction", "symbol", "sl", "tp", "account"))
            moved = abs(now["price"] - float(confirm["price"]))
        except (KeyError, TypeError, ValueError):
            same, age, moved = False, 0, 0
        if not same or age > CONFIRM_FOR_SECONDS or moved > PRICE_TOLERANCE:
            return {"ok": False, "changed": True, "prepared": prepared,
                    "error": "Things changed since you looked (the signal, your MT5 account or the price). Please review the order again."}
        o = prepared["order"]
        result = self.mt5.place_order(o["direction"], lots, o["sl"], o["tp"], comment=f"Gold Signals #{o['signal_id']}")
        if result.get("ok"):
            try:
                with self._lock:
                    record_order(self.conn, o["signal_id"], result["ticket"], result.get("volume", lots), result["price"],
                                 o["sl"], o["tp"], self.now())
            except Exception:  # the order IS placed: never report it as failed
                log.exception("order %s placed but not recorded", result.get("ticket"))
        return result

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
