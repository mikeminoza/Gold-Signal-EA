"""Lot size for a signal, from the user's balance and risk per trade."""

from __future__ import annotations

import math
from decimal import Decimal
from dataclasses import dataclass


@dataclass(frozen=True)
class LotResult:
    lots: float
    risk_amount: float  # money lost if the SL is hit, at `lots`, from the furthest entry
    risk_pct: float  # risk_amount as % of balance
    limit_pct: float  # the user's risk-per-trade setting
    fits: bool  # False when even the minimum lot risks more than the limit


def lot_size(
    balance: float,
    risk_pct: float,
    entry_low: float,
    entry_high: float,
    sl: float,
    contract_size: float = 100.0,
    min_lot: float = 0.01,
    lot_step: float = 0.01,
) -> LotResult:
    # The furthest entry from the SL, so an entry anywhere in the range stays within the limit.
    distance = max(abs(entry_low - sl), abs(entry_high - sl))
    raw = balance * risk_pct / 100 / (distance * contract_size)
    lots = math.floor(round(raw / lot_step, 9)) * lot_step
    fits = True
    if lots < min_lot:
        lots, fits = min_lot, False
    decimals = max(2, -Decimal(str(lot_step)).as_tuple().exponent)  # 0.001 steps keep 3 decimals
    lots = round(lots, decimals)
    risk_amount = round(lots * distance * contract_size, 2)
    return LotResult(
        lots=lots,
        risk_amount=risk_amount,
        risk_pct=round(risk_amount / balance * 100, 2),
        limit_pct=risk_pct,
        fits=fits,
    )
