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
from pathlib import Path

from goldsignals.alerts import REVIEW_BUTTONS, describe_followup
from goldsignals.config import Settings
from goldsignals.db import (
    count_since,
    current_text,
    get_setting,
    label_review,
    linked_updates,
    next_review,
    orders_for,
    pending_review_count,
    record_order,
    recent_signal_ids,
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

LABEL_NAMES = {value: label for label, value in REVIEW_BUTTONS}
DEFAULT_MAX_LOT = 0.10  # safety cap for one-click orders; changeable in Settings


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
        self.mt5_status = mt5_status or (lambda: {'state': 'not_installed', 'detail': '', 'account': None, 'symbol': None})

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
            "check": self._check(s) if signal_state(self.conn, stored.message_id) == "open" else None,
            "orders": orders_for(self.conn, stored.message_id),
        }

    def _check(self, s, price: dict | None = None) -> dict | None:
        price = price or self.market()
        if not price:
            return None
        return entry_check(s.direction.value, s.entry_low, s.entry_high, s.sl, price['bid'], price['ask'])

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
        """Everything the confirm box shows, or why the order can't be placed."""
        with self._lock:
            stored = signal_at(self.conn, int(message_id))
            if stored is None:
                return {"ok": False, "error": "That signal isn't here any more."}
            state = signal_state(self.conn, stored.message_id)
            if state != "open":
                return {"ok": False, "error": f"This signal is {state}: the group has ended it."}
            lot = current_lot(self.settings_conn, self.settings, stored.signal)
            if lot is None:
                return {"ok": False, "error": "Set your account balance in Settings first, so the lot can be worked out."}
            placed = orders_for(self.conn, stored.message_id)
            max_lot = self._max_lot()
        if self.mt5 is None:
            return {"ok": False, "error": "MT5 isn't connected."}
        status = self.mt5.status()
        if status["state"] != "ready":
            return {"ok": False, "error": f"MT5 isn't ready: {status['detail']}"}
        price = self.mt5.price()
        if not price:
            return {"ok": False, "error": "MT5 has no price for gold right now (market closed?)."}
        s = stored.signal
        check = self._check(s, price)
        if check["state"] == "past_sl":
            return {"ok": False, "error": f"Price ({check['price']:.2f}) is already past the SL ({s.sl:.2f}): this signal is no longer valid."}

        warnings = []
        if check["state"] == "late":
            warnings.append(f"Price is ${check['distance']:.2f} past the entry range: a late entry.")
        if check["state"] == "better":
            warnings.append(f"Price is ${check['distance']:.2f} outside the range on the other side, closer to your SL.")
        if not lot.fits:
            warnings.append(f"Even {lot.lots:.2f} lots risks ${lot.risk_amount:.2f} ({lot.risk_pct:.1f}%), over your limit.")
        account = status["account"]
        if not account["demo"]:
            warnings.append("This is a REAL money account.")
        if not account["hedging"]:
            warnings.append("Your account is a netting account: this merges with any open gold position.")
        if placed:
            warnings.append(f"You already placed this signal (ticket #{placed[-1]['ticket']}).")
        buy = s.direction.value == "buy"
        return {
            "ok": True,
            "order": {
                "signal_id": stored.message_id,
                "direction": s.direction.value,
                "symbol": status["symbol"],
                "lots": min(lot.lots, max_lot),
                "sl": s.sl,
                "tp": s.tps[0] if s.tps else None,
                "price": price["ask"] if buy else price["bid"],
            },
            "check": check,
            "account": account,
            "warnings": warnings,
            "max_lot": max_lot,
        }

    def place_order(self, message_id: int, lots) -> dict:
        try:
            lots = float(lots)
        except (TypeError, ValueError):
            return {"ok": False, "error": "The lot must be a number, e.g. 0.01."}
        max_lot = self._max_lot()
        if not (math.isfinite(lots) and 0 < lots <= max_lot + 1e-9):
            return {"ok": False, "error": f"The lot must be above 0 and at most your max lot ({max_lot:g}). Change the max lot in Settings."}
        prepared = self.prepare_order(message_id)  # fresh checks right before sending
        if not prepared["ok"]:
            return prepared
        o = prepared["order"]
        result = self.mt5.place_order(o["direction"], lots, o["sl"], o["tp"], comment=f"Gold Signals #{o['signal_id']}")
        if result.get("ok"):
            with self._lock:
                record_order(self.conn, o["signal_id"], result["ticket"], lots, result["price"], o["sl"], o["tp"], self.now())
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
        path = folder / f"gold-signals-ea-{self.now().astimezone():%Y-%m-%d-%H%M}.csv"
        with self._lock:
            rows = export_ea_csv(self.conn, path)
        return {"ok": True, "path": str(path), "rows": rows}
