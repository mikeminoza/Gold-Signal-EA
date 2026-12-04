"""The link to the MetaTrader 5 terminal on this PC: account status, gold's live price, and placing orders.

MetaTrader5's Python package talks to the running terminal and is process-global, so every call
goes through one lock. Nothing here ever trades on its own: place_order is only called after the
user confirms in the app, or by the app's own Auto trade switch (off until the user turns it on,
for one account, which also lets it follow the group's "move SL" and "close" on the orders it placed).
And it never opens MT5: MetaTrader5.initialize() LAUNCHES the terminal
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
_RETCODE_PLACED, _RETCODE_BAD_FILLING, _RETCODE_NO_CHANGES = 10008, 10030, 10025
_SYMBOL_EXPIRATION_SPECIFIED = 4  # bit in symbol_info().expiration_mode: a pending order may carry an expiry time
LIMIT_FOR_MINUTES = 60  # a pending limit the app places is deleted by MT5 after this long, where the broker allows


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

    def bars(self, timeframe: str, count: int) -> list[dict]:
        """Gold's last `count` bars, oldest first: "H1" or "D1", each {time, open, high, low, close} (time is the
        broker's clock). Empty when MT5 isn't ready or has none."""
        with self._lock:
            if self._connect()[0] != "ready":
                return []
            self._symbol = self._symbol or self._find_symbol()
            mt5 = self._mt5()
            frame = getattr(mt5, {"H1": "TIMEFRAME_H1", "D1": "TIMEFRAME_D1"}.get(timeframe, ""), None)
            if self._symbol is None or frame is None:
                return []
            rates = mt5.copy_rates_from_pos(self._symbol, frame, 0, int(count))
            if rates is None:
                return []
            return [{"time": int(r["time"]), "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
                     "close": float(r["close"])} for r in rates]

    # --- orders ------------------------------------------------------------------------------

    def place_order(self, direction: str, lots: float, sl: float, tp: float | None = None, comment: str = "Gold Signals",
                    limit: float | None = None) -> dict:
        """A market order, or with `limit` a pending limit order at that price (a buy limit below the ask, a sell
        limit above the bid), which MT5 deletes after LIMIT_FOR_MINUTES if it didn't fill (`expires`: False when the
        broker allows no expiry time, so it waits until deleted by hand)."""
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
            if limit is not None:
                return self._place_limit(mt5, symbol, info, tick, buy, volume, float(limit), sl, tp, comment[:31])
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

    def _place_limit(self, mt5, symbol, info, tick, buy: bool, volume: float, limit: float, sl: float, tp, comment: str) -> dict:
        price = tick.ask if buy else tick.bid
        if (buy and limit >= price) or (not buy and limit <= price):
            return {"ok": False, "error": f"A {'buy' if buy else 'sell'} limit at {limit:.2f} can't wait: price is already {price:.2f}."}
        if (buy and sl >= limit) or (not buy and sl <= limit):
            return {"ok": False, "error": f"The SL {sl:.2f} is on the wrong side of the entry {limit:.2f}."}
        if tp and ((buy and tp <= limit) or (not buy and tp >= limit)):
            return {"ok": False, "error": f"The TP {tp:.2f} is on the wrong side of the entry {limit:.2f}."}
        expires = bool(getattr(info, "expiration_mode", 0) & _SYMBOL_EXPIRATION_SPECIFIED)
        request = {
            "action": mt5.TRADE_ACTION_PENDING,
            "symbol": symbol,
            "volume": volume,
            "type": mt5.ORDER_TYPE_BUY_LIMIT if buy else mt5.ORDER_TYPE_SELL_LIMIT,
            "price": limit,
            "sl": float(sl),
            "tp": float(tp) if tp else 0.0,
            "magic": MAGIC,
            "comment": comment,
            "type_time": mt5.ORDER_TIME_SPECIFIED if expires else mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_RETURN,
        }
        if expires:
            request["expiration"] = int(tick.time) + LIMIT_FOR_MINUTES * 60  # the broker's clock, as the tick's time is
        result = mt5.order_send(request)
        if result is not None and result.retcode == _RETCODE_BAD_FILLING:  # this broker wants the symbol's own filling
            if info.filling_mode & _SYMBOL_FILLING_FOK:
                request["type_filling"] = mt5.ORDER_FILLING_FOK
            elif info.filling_mode & _SYMBOL_FILLING_IOC:
                request["type_filling"] = mt5.ORDER_FILLING_IOC
            result = mt5.order_send(request)
        if result is None:
            return {"ok": False, "error": f"MT5 didn't confirm the order ({mt5.last_error()[1]}). "
                    "Please check MT5's Trade tab before trying again."}
        if result.retcode not in (getattr(mt5, "TRADE_RETCODE_DONE", _RETCODE_DONE), getattr(mt5, "TRADE_RETCODE_PLACED", _RETCODE_PLACED)):
            return {"ok": False, "error": f"MT5 refused the order: {result.comment} (code {result.retcode})."}
        log.info("placed %s limit %s %.3f lots at %.2f, SL %.2f, ticket %s", "buy" if buy else "sell", symbol, volume, limit, sl, result.order)
        return {"ok": True, "ticket": result.order, "price": limit, "volume": volume, "pending": True, "expires": expires}

    # --- following the group on an order the app placed: its SL, closing it -------------------

    def _mine(self, mt5, ticket: int):
        """(position, pending order) with this ticket that Gold Signals placed: one of them, or neither (it's gone)."""
        ticket = int(ticket)
        for p in mt5.positions_get(ticket=ticket) or []:
            if p.ticket == ticket and getattr(p, "magic", None) == MAGIC:
                return p, None
        for o in mt5.orders_get(ticket=ticket) or []:
            if o.ticket == ticket and getattr(o, "magic", None) == MAGIC:
                return None, o
        return None, None

    def _sent(self, mt5, request: dict, what: str) -> dict:
        result = mt5.order_send(request)
        if result is None:
            return {"ok": False, "error": f"MT5 didn't confirm {what} ({mt5.last_error()[1]})."}
        ok = (getattr(mt5, "TRADE_RETCODE_DONE", _RETCODE_DONE), getattr(mt5, "TRADE_RETCODE_PLACED", _RETCODE_PLACED),
              getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", _RETCODE_DONE_PARTIAL), _RETCODE_NO_CHANGES)
        if result.retcode not in ok:
            return {"ok": False, "error": f"MT5 refused {what}: {result.comment} (code {result.retcode})."}
        return {"ok": True}

    def exit_reason(self, ticket: int) -> str | None:
        """What became of an order the app placed: "open" (a trade, or a limit still waiting), "tp" (the trade closed
        at its TP) or "other" (closed another way, or never filled). None: MT5 isn't ready to say."""
        with self._lock:
            if self.status()["state"] != "ready":
                return None
            mt5 = self._mt5()
            position, order = self._mine(mt5, ticket)
            if position is not None or order is not None:
                return "open"
            deals = mt5.history_deals_get(position=int(ticket))
            if deals is None:
                return None
            out, tp = getattr(mt5, "DEAL_ENTRY_OUT", 1), getattr(mt5, "DEAL_REASON_TP", 5)
            return "tp" if any(d.entry == out and d.reason == tp for d in deals) else "other"

    def trade_result(self, ticket: int) -> dict | None:
        """How an order the app placed is doing, in the account's money: {"state", "profit", "exit"}. `state` is
        "open" (a trade: `profit` is where it stands now), "waiting" (a limit not filled yet), "closed" (`profit` is
        final, swap and commission included; `exit` is "tp", "sl" or "other") or "none" (MT5 has no trade for it:
        the limit never filled, or MT5 is on another account). None: MT5 isn't ready to say."""
        with self._lock:
            if self.status()["state"] != "ready":
                return None
            mt5 = self._mt5()
            position, order = self._mine(mt5, ticket)
            if position is not None:
                profit = float(getattr(position, "profit", 0.0) or 0.0) + float(getattr(position, "swap", 0.0) or 0.0)
                return {"state": "open", "profit": round(profit, 2), "exit": None}
            if order is not None:
                return {"state": "waiting", "profit": None, "exit": None}
            deals = mt5.history_deals_get(position=int(ticket))
            if deals is None:
                return None
            out_kinds = (getattr(mt5, "DEAL_ENTRY_OUT", 1), getattr(mt5, "DEAL_ENTRY_OUT_BY", 3))
            outs = [d for d in deals if d.entry in out_kinds]
            if not outs:
                return {"state": "none", "profit": None, "exit": None}
            profit = sum(float(getattr(d, k, 0.0) or 0.0) for d in deals for k in ("profit", "swap", "commission", "fee"))
            reason = getattr(outs[-1], "reason", None)
            exit_ = "tp" if reason == getattr(mt5, "DEAL_REASON_TP", 5) else "sl" if reason == getattr(mt5, "DEAL_REASON_SL", 4) else "other"
            return {"state": "closed", "profit": round(profit, 2), "exit": exit_}

    def move_sl(self, ticket: int, sl: float | None) -> dict:
        """Set the SL of a trade or waiting limit the app placed; None means breakeven (its own entry price).
        `gone`: MT5 has neither any more (it closed, or was deleted). `retry`: MT5 isn't ready."""
        with self._lock:
            status = self.status()
            if status["state"] != "ready":
                return {"ok": False, "retry": True, "error": f"MT5 isn't ready: {status['detail']}"}
            mt5 = self._mt5()
            position, order = self._mine(mt5, ticket)
            found = position or order
            if found is None:
                return {"ok": True, "gone": True}
            new = round(float(found.price_open if sl is None else sl), 2)
            if abs((found.sl or 0.0) - new) < 0.005:
                return {"ok": True, "sl": new}
            if position is not None:
                request = {"action": mt5.TRADE_ACTION_SLTP, "position": position.ticket, "symbol": position.symbol,
                           "sl": new, "tp": position.tp}
            else:
                request = {"action": mt5.TRADE_ACTION_MODIFY, "order": order.ticket, "symbol": order.symbol,
                           "price": order.price_open, "sl": new, "tp": order.tp, "type_time": order.type_time,
                           "expiration": getattr(order, "time_expiration", 0)}
            r = self._sent(mt5, request, f"the new SL {new:.2f}")
            if r["ok"]:
                log.info("moved the SL of ticket %s to %.2f", ticket, new)
                r["sl"] = new
            return r

    def close_ticket(self, ticket: int) -> dict:
        """Close a trade the app placed at the market, or delete its waiting limit (`was`: "trade" or "limit").
        `gone`: MT5 has neither any more. `retry`: MT5 isn't ready, or has no price."""
        with self._lock:
            status = self.status()
            if status["state"] != "ready":
                return {"ok": False, "retry": True, "error": f"MT5 isn't ready: {status['detail']}"}
            mt5 = self._mt5()
            position, order = self._mine(mt5, ticket)
            if order is not None:
                r = self._sent(mt5, {"action": mt5.TRADE_ACTION_REMOVE, "order": order.ticket}, "deleting the limit")
                return {**r, "was": "limit"}
            if position is None:
                return {"ok": True, "gone": True}
            info, tick = mt5.symbol_info(position.symbol), mt5.symbol_info_tick(position.symbol)
            if info is None or tick is None:
                return {"ok": False, "retry": True, "error": "MT5 has no price for gold right now (market closed?)."}
            buy = position.type == mt5.ORDER_TYPE_BUY
            if info.filling_mode & _SYMBOL_FILLING_FOK:
                filling = mt5.ORDER_FILLING_FOK
            elif info.filling_mode & _SYMBOL_FILLING_IOC:
                filling = mt5.ORDER_FILLING_IOC
            else:
                filling = mt5.ORDER_FILLING_RETURN
            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "position": position.ticket,
                "symbol": position.symbol,
                "volume": position.volume,
                "type": mt5.ORDER_TYPE_SELL if buy else mt5.ORDER_TYPE_BUY,
                "price": tick.bid if buy else tick.ask,
                "deviation": DEVIATION,
                "magic": MAGIC,
                "comment": "Gold Signals close",
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": filling,
            }
            r = self._sent(mt5, request, "closing the trade")
            if r["ok"]:
                log.info("closed ticket %s (%.2f lots)", ticket, position.volume)
            return {**r, "was": "trade"}

    def _find_position(self, symbol: str, comment: str) -> dict | None:
        for p in self._mt5().positions_get(symbol=symbol) or []:
            if getattr(p, "magic", None) == MAGIC and getattr(p, "comment", "") == comment:
                return {"ok": True, "ticket": p.ticket, "price": p.price_open, "volume": p.volume, "unclear": True}
        return None
