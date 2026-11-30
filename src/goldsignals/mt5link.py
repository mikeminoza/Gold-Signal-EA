"""The link to the MetaTrader 5 terminal on this PC: account status, gold's live price, and placing orders.

MetaTrader5's Python package talks to the running terminal and is process-global, so every call
goes through one lock. Nothing here ever trades on its own: place_order is only called after the
user confirms in the app.
"""

from __future__ import annotations

import logging
import math
import threading

log = logging.getLogger(__name__)

MAGIC = 20261130  # marks orders placed by Gold Signals
DEVIATION = 20  # max slippage in points for market orders
_SYMBOL_FILLING_FOK, _SYMBOL_FILLING_IOC = 1, 2  # bits in symbol_info().filling_mode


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
    def __init__(self, module=None, symbol_override: str | None = None, terminal_running=None):
        """module: the MetaTrader5 package (default: imported lazily); False means 'not installed' (tests).

        terminal_running: how to tell whether MT5 is already open. MetaTrader5.initialize() LAUNCHES the
        terminal when it isn't running, so the app only connects to an MT5 the user opened themselves.
        A stand-in module (tests) counts as open unless told otherwise.
        """
        self._module = module
        self._terminal_running = terminal_running or (terminal_is_open if module is None else (lambda: True))
        self._symbol_override = symbol_override
        self._lock = threading.RLock()
        self._ready = False
        self._symbol: str | None = None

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
        """(state, detail). Reconnects when the terminal was closed or logged out."""
        mt5 = self._mt5()
        if mt5 is None:
            return "not_installed", "The MetaTrader5 Python package isn't installed."
        if self._ready and mt5.account_info() is not None:
            return "ready", ""
        self._ready = False
        if not self._terminal_running():  # never let initialize() start MT5 by itself
            return "not_running", "MT5 isn't open. Open MetaTrader 5 and log in; Gold Signals connects by itself."
        if not mt5.initialize():
            code, message = mt5.last_error()
            if code == -6:
                return "not_logged_in", "MT5 is open but not logged in to an account. Log in to MT5, then try again."
            return "not_running", f"Couldn't reach MT5 ({message}). Open MetaTrader 5 and log in."
        if mt5.account_info() is None:
            return "not_logged_in", "MT5 is open but not logged in to an account. Log in to MT5, then try again."
        self._ready = True
        return "ready", ""

    def _find_symbol(self) -> str | None:
        mt5 = self._mt5()
        if self._symbol_override:
            return self._symbol_override if mt5.symbol_select(self._symbol_override, True) else None
        for pattern in ("*XAUUSD*", "*XAU*", "*GOLD*"):
            found = mt5.symbols_get(pattern) or []
            if found:
                name = sorted((s.name for s in found), key=len)[0]  # XAUUSD before XAUUSD.pro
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
                return {"state": "no_symbol", "detail": "Couldn't find gold (XAUUSD) at your broker.", "account": account, "symbol": None}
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
            steps = math.floor(round(lots / info.volume_step, 6))
            volume = round(steps * info.volume_step, 2)
            buy = direction == "buy"
            price = tick.ask if buy else tick.bid
            if (buy and sl >= price) or (not buy and sl <= price):
                return {"ok": False, "error": f"The SL {sl:.2f} is on the wrong side of the current price {price:.2f}."}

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
                return {"ok": False, "error": f"MT5 didn't accept the order: {mt5.last_error()[1]}"}
            if result.retcode != mt5.TRADE_RETCODE_DONE:
                return {"ok": False, "error": f"MT5 refused the order: {result.comment} (code {result.retcode})."}
            log.info("placed %s %s %.2f lots at %.2f, SL %.2f, ticket %s", direction, symbol, volume, result.price, sl, result.order)
            return {"ok": True, "ticket": result.order, "price": result.price}
