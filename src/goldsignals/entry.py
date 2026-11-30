"""Is the market still inside a signal's entry range? (Pure: no MT5, no database.)"""

from __future__ import annotations


def entry_check(direction: str, low: float, high: float, sl: float, bid: float, ask: float) -> dict:
    """Where price is relative to the entry range, from the side you'd actually trade.

    A buy fills at the ask and a sell at the bid. Returns:
      state:    in_range | late (already past the range) | better (on the good side of it) | past_sl
      price:    the price used (ask for a buy, bid for a sell)
      distance: how far outside the range price is (0 when inside)
      to_sl:    how far price is from the stop loss (0 once past it)
    """
    if direction == "buy":
        price = ask
        to_sl = price - sl
        if price <= sl:
            state, distance = "past_sl", 0.0
        elif price > high:
            state, distance = "late", price - high
        elif price < low:
            state, distance = "better", low - price
        else:
            state, distance = "in_range", 0.0
    else:
        price = bid
        to_sl = sl - price
        if price >= sl:
            state, distance = "past_sl", 0.0
        elif price < low:
            state, distance = "late", low - price
        elif price > high:
            state, distance = "better", price - high
        else:
            state, distance = "in_range", 0.0
    return {"state": state, "price": price, "distance": round(distance, 2), "to_sl": round(max(to_sl, 0.0), 2)}
