"""Plain data types shared by every part of the app. No Telegram or database code here."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Direction(StrEnum):
    BUY = "buy"
    SELL = "sell"


class FollowUpKind(StrEnum):
    TP_HIT = "tp_hit"
    SL_HIT = "sl_hit"
    CLOSE = "close"
    PARTIAL_CLOSE = "partial_close"
    MOVE_SL = "move_sl"
    CANCEL = "cancel"


# A follow-up with any of these ends its signal: it no longer counts as open.
CLOSING_KINDS = frozenset({FollowUpKind.CLOSE, FollowUpKind.SL_HIT, FollowUpKind.CANCEL})


@dataclass(frozen=True)
class RawMessage:
    """One message from the group, as we store it. Dates are timezone-aware UTC."""

    id: int
    date: datetime
    text: str
    reply_to: int | None = None
    edit_date: datetime | None = None
    has_photo: bool = False
    is_service: bool = False
    captured_live: bool = False


@dataclass(frozen=True)
class Signal:
    direction: Direction
    entry_low: float
    entry_high: float
    sl: float
    tps: tuple[float, ...] = ()
    tp_open: bool = False
    market: bool = True


@dataclass(frozen=True)
class FollowUp:
    kinds: tuple[FollowUpKind, ...]
    new_sl: float | None = None
    to_breakeven: bool = False
    pips: float | None = None
    tp_index: int | None = None


@dataclass(frozen=True)
class Ignored:
    """Chatter with no trading words in it."""


@dataclass(frozen=True)
class Unreadable:
    """Has trading words, but no rule could read it (or it failed a sanity check)."""

    reason: str


ParseResult = Signal | FollowUp | Ignored | Unreadable


@dataclass(frozen=True)
class StoredSignal:
    message_id: int
    date: datetime
    signal: Signal
    closed: bool
