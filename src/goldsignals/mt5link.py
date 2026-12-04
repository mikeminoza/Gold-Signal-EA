"""The link to the MetaTrader 5 terminal on this PC: account status, gold's live price, and placing orders.

MetaTrader5's Python package talks to the running terminal and is process-global, so every call
goes through one lock. Nothing here ever trades on its own: place_order is only called after the
user confirms in the app, or by the app's own Auto trade switch (off until the user turns it on,
for one account). And it never opens MT5: MetaTrader5.initialize() LAUNCHES the terminal
when it can't attach to one, so initialize() only runs when MT5 has been open (and steady) already.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from decimal import Decimal

log = logging.getLogger(__name__)

MAGIC = 20261130  # marks orders placed by Gold Signals
DEVIATION = 20  # max slippage in points for market orders
RECONNECT_AFTER = 15.0  # seconds MT5 must stay open after a drop before we attach again (it may be closing)
_SYMBOL_FILLING_FOK, _SYMBOL_FILLING_IOC = 1, 2  # bits in symbol_info().filling_mode
_RETCODE_DONE, _RETCODE_DONE_PARTIAL = 10009, 10010


def terminal_is_open() -> bool:
    """Is MetaTrader 5 (terminal64.exe) already open? A read-only process check that starts nothing."""
    import subprocess

    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq terminal64.exe", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "terminal64.exe" in out.lower()


class Mt5Link:
    def __init__(self, module=None, symbol_override: str | None = None, terminal_running=None, clock=time.monotonic):
        """module: the MetaTrader5 package (default: imported lazily); False means 'not installed'.
        terminal_running: how to tell whether MT5 is open (default: the process check, always)."""
        self._module = module
        self._symbol_override = symbol_override
        self._terminal_running = terminal_running or terminal_is_open
        self._clock = clock
        self._lock = threading.RLock()
        self._ready = False
        self._lost_at: float | None = None  # when a ready connection dropped (MT5 may be closing)
        self._symbol: str | None = None
        self._account_key: tuple | None = None

    # --- connection --------------------------------------------------------------------------

    def _mt5(self):
        if self._module is False:
            return None
        if self._module is None:
            try:
                import MetaTrader5

                self._module = MetaTrader5
            except ImportError:
                self._module = False
                return None
        return self._module

    def _connect(self) -> tuple[str, str]:
        """(state, detail). Attaches only to an MT5 that is open, and steady after a drop."""
        mt5 = self._mt5()
        if mt5 is None:
            return "not_installed", "The MetaTrader5 Python package isn't installed."
        if self._ready:
            if mt5.account_info() is not None:
                return "ready", ""
            self._ready = False
            self._lost_at = self._clock()
        if not self._terminal_running():
            if self._lost_at is not None:
                self._lost_at = self._clock()  # gone: wait for it to come back and settle
            return "not_running", "MT5 isn't open. Open MetaTrader 5 and log in; Gold Signals connects by itself."
        if self._lost_at is not None and self._clock() - self._lost_at < RECONNECT_AFTER:
            return "not_running", "Waiting for MT5…"
        if not mt5.initialize():
            code, message = mt5.last_error()
            if code == -6:
                return "not_logged_in", "MT5 is open but not logged in to an account. Log in to MT5, then try again."
            return "not_running", f"Couldn't reach MT5 ({message}). Open MetaTrader 5 and log in."
        account = mt5.account_info()
        if account is None:
            return "not_logged_in", "MT5 is open but not logged in to an account. Log in to MT5, then try again."
        self._ready, self._lost_at = True, None
        key = (account.login, account.server)
        if key != self._account_key:  # another account (maybe another broker): find gold again
            self._account_key, self._symbol = key, None
        return "ready", ""

    def _find_symbol(self) -> str | None:
        """Gold priced in US dollars: XAUUSD-like names first, then GOLD. Never a cross like XAUEUR."""
        mt5 = self._mt5()
        if self._symbol_override:
            return self._symbol_override if mt5.symbol_select(self._symbol_override, True) else None
        for pattern in ("XAUUSD*", "*XAUUSD*", "GOLD*", "*GOLD*"):
            names = sorted((s.name for s in (mt5.symbols_get(pattern) or [])), key=len)  # XAUUSD before XAUUSD.pro
            for name in names:
                upper = name.upper()
                if "XAU" in upper and "XAUUSD" not in upper:
                    continue  # XAUEUR, XAUAUD...
                info = mt5.symbol_info(name)
                profit = getattr(info, "currency_profit", "USD") if info is not None else None
                if profit not in (None, "USD"):
                    continue
                mt5.symbol_select(name, True)
                return name
        return None

    def status(self) -> dict:
        with self._lock:
            state, detail = self._connect()
            if state != "ready":
                return {"state": state, "detail": detail, "account": None, "symbol": None}
            mt5 = self._mt5()
            a = mt5.account_info()
            self._symbol = self._symbol or self._find_symbol()
            account = {
                "login": "•••" + str(a.login)[-3:],
                "server": a.server,
                "currency": a.currency,
                "balance": a.balance,
                "demo": a.trade_mode == getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0),
                "hedging": a.margin_mode == getattr(mt5, "ACCOUNT_MARGIN_MODE_RETAIL_HEDGING", 2),
            }
            if self._symbol is None:
                return {"state": "no_symbol", "detail": "Couldn't find gold in US dollars (XAUUSD) at your broker.",
                        "account": account, "symbol": None}
            return {"state": "ready", "detail": "", "account": account, "symbol": self._symbol}

    def price(self) -> dict | None:
        with self._lock:
            if self._connect()[0] != "ready":
                return None
            self._symbol = self._symbol or self._find_symbol()
            if self._symbol is None:
                return None
            tick = self._mt5().symbol_info_tick(self._symbol)
            return None if tick is None else {"bid": tick.bid, "ask": tick.ask, "time": tick.time}

    # --- orders ------------------------------------------------------------------------------

    def place_order(self, direction: str, lots: float, sl: float, tp: float | None = None, comment: str = "Gold Signals") -> dict:
        with self._lock:
            status = self.status()
            if status["state"] != "ready":
                return {"ok": False, "error": f"MT5 isn't ready: {status['detail']}"}
            mt5, symbol = self._mt5(), status["symbol"]
            info = mt5.symbol_info(symbol)
            tick = mt5.symbol_info_tick(symbol)
            if info is None or tick is None:
                return {"ok": False, "error": "MT5 has no price for gold right now (market closed?)."}

            if not math.isfinite(lots) or lots < info.volume_min - 1e-9:
                return {"ok": False, "error": f"The smallest lot at your broker is {info.volume_min:g}."}
            if lots > info.volume_max + 1e-9:
                return {"ok": False, "error": f"The largest lot at your broker is {info.volume_max:g}."}
            step = Decimal(str(info.volume_step))
            volume = float((Decimal(str(lots)) / step).to_integral_value(rounding="ROUND_FLOOR") * step)
            buy = direction == "buy"
            price = tick.ask if buy else tick.bid
            if (buy and sl >= price) or (not buy and sl <= price):
                return {"ok": False, "error": f"The SL {sl:.2f} is on the wrong side of the current price {price:.2f}."}
            if tp and ((buy and tp <= price) or (not buy and tp >= price)):
                return {"ok": False, "error": f"The TP {tp:.2f} has already been passed (price {price:.2f})."}

            if info.filling_mode & _SYMBOL_FILLING_FOK:
                filling = mt5.ORDER_FILLING_FOK
            elif info.filling_mode & _SYMBOL_FILLING_IOC:
                filling = mt5.ORDER_FILLING_IOC
            else:
                filling = mt5.ORDER_FILLING_RETURN
            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": symbol,
                "volume": volume,
                "type": mt5.ORDER_TYPE_BUY if buy else mt5.ORDER_TYPE_SELL,
                "price": price,
                "sl": float(sl),
                "tp": float(tp) if tp else 0.0,
                "deviation": DEVIATION,
                "magic": MAGIC,
                "comment": comment[:31],
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": filling,
            }
            result = mt5.order_send(request)
            if result is None:
                found = self._find_position(symbol, comment[:31])  # did it go through anyway?
                if found:
                    return found
                return {"ok": False, "error": f"MT5 didn't confirm the order ({mt5.last_error()[1]}). "
                        "Please check MT5's Trade tab before trying again."}
            done = getattr(mt5, "TRADE_RETCODE_DONE", _RETCODE_DONE)
            partial = getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", _RETCODE_DONE_PARTIAL)
            if result.retcode not in (done, partial):
                return {"ok": False, "error": f"MT5 refused the order: {result.comment} (code {result.retcode})."}
            filled = getattr(result, "volume", volume) or volume
            log.info("placed %s %s %.3f lots at %.2f, SL %.2f, ticket %s", direction, symbol, filled, result.price, sl, result.order)
            placed = {"ok": True, "ticket": result.order, "price": result.price, "volume": filled}
            if result.retcode == partial:
                placed["partial"] = True
            return placed

    def _find_position(self, symbol: str, comment: str) -> dict | None:
        for p in self._mt5().positions_get(symbol=symbol) or []:
            if getattr(p, "magic", None) == MAGIC and getattr(p, "comment", "") == comment:
                return {"ok": True, "ticket": p.ticket, "price": p.price_open, "volume": p.volume, "unclear": True}
        return None
