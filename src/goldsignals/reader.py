"""Reads a group message: a signal, a follow-up, chatter, or something the rules can't read.

Rules are deliberately strict. A message that looks like trading but doesn't match a rule (or
fails a sanity check, or mixes a signal with an update, or negates an instruction) becomes
Unreadable and goes to Gemini (see gemini.py), rather than being guessed. A wrong confident
reading about real money is worse than a second opinion.
"""

from __future__ import annotations

import re
import unicodedata

from goldsignals.models import (
    Direction,
    FollowUp,
    FollowUpKind,
    Ignored,
    ParseResult,
    Signal,
    Unreadable,
)

MAX_RANGE_PCT = 1.5  # entry range width, as % of its mid price
MAX_SL_PCT = 5.0  # SL distance from the furthest entry, as % of the mid entry
MAX_TP_PCT = 10.0  # TP distance from the mid entry, as % of the mid entry

_NUM = r"(\d+(?:\.\d+)?)"
_PRICE = r"\d{2,}(?:\.\d+)?"
_SYMBOL = r"(?:gold|xauusd|xau)"

_SIGNAL_RE = re.compile(
    rf"\b(?:{_SYMBOL}\s*(?P<dir1>buy|sell)|(?P<dir2>buy|sell)\s*{_SYMBOL})\b"
    rf"\s*(?:(?P<pending>limit|stop)\b)?[^@\d]{{0,20}}@\s*{_NUM}(?:\s*[-/]\s*{_NUM})?"
)
_TRAILING_NUMBER_RE = re.compile(r"[\s,;:]*\d")  # another price right after the entry: not understood
_SL_RE = re.compile(rf"\b(?:sl|stop ?loss)\s*[:=@-]?\s*{_NUM}")
_TP_RE = re.compile(
    r"\b(?:tp|take ?profit)"
    r"(?:\s*[1-9](?=\s*[:=.)@-]|\s+\d{2}))?"  # an index digit only when a separator or price follows
    rf"\s*[:=.)@-]?\s*(?P<val>open|{_PRICE}(?:\s*[,/]\s*{_PRICE})*)"
)

_FOLLOWUP_RES: list[tuple[FollowUpKind, re.Pattern[str]]] = [
    (FollowUpKind.TP_HIT, re.compile(r"\b(?:tp|take ?profit)\s*(?P<idx>\d)?\s*(?:hit|reached|done|✅)")),
    (FollowUpKind.SL_HIT, re.compile(r"\b(?:sl|stop ?loss)\s*(?:hit|reached)\b|\bstopped out\b")),
    (
        FollowUpKind.PARTIAL_CLOSE,
        re.compile(r"\bclose\s*(?:half|partials?|50\s*%)|\btake partials?\b|\bsecure (?:some )?profits?\b"),
    ),
    (FollowUpKind.CLOSE, re.compile(r"\bclose\s+(?:now|all|full|it|trade|position)\b|^close(?:\s+now)?$")),
    (
        FollowUpKind.MOVE_SL,
        re.compile(
            rf"\b(?:move|set|shift)\s*(?:sl|stop ?loss)\s*(?:to\s*)?(?P<to>be|breakeven|break\s*even|entry|{_NUM})\b"
        ),
    ),
    (FollowUpKind.CANCEL, re.compile(r"\bcancel(?:led)?\b|\bignore (?:this|the) signal\b")),
]
_PIPS_RE = re.compile(rf"\+?\s*{_NUM}\s*pips?\b")
_NEGATION_RE = re.compile(r"\b(?:don't|dont|do not|not|no|never)\b")
# Words that mean "this is an update or a result", which must not ride along with a signal.
_UPDATE_WORDS_RE = re.compile(r"\b(?:cancel\w*|closed?|hit|running|booked|secured?|pips?)\b|✅")
_TRADING_WORD_RE = re.compile(
    r"\b(?:buy|sell|sl|tp\d?|close\w*|pips?|entry|stop ?loss|take ?profit|break ?even|profit|running|hit|cancel\w*)\b"
)
_GOLD_WORD_RE = re.compile(rf"\b{_SYMBOL}\w*\b")
_PRICE_LIKE_RE = re.compile(r"\d{3,}")

_KEEP = {"✅"}
_DROP = {"️", "︎", "‍"}  # emoji variation selectors and joiner


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)  # 𝐆𝐎𝐋𝐃 / ＧＯＬＤ -> GOLD
    text = text.replace("’", "'").replace("‘", "'")
    chars = []
    for ch in text.lower():
        if ch in _KEEP:
            chars.append(ch)
        elif ch in _DROP or ch in "*_" or unicodedata.category(ch) in ("So", "Sk", "Cs"):
            chars.append(" ")
        else:
            chars.append(ch)
    out = "".join(chars)
    out = re.sub(r"[‐-―−~]", "-", out)  # every dash and ~ means a range
    out = re.sub(r"(?<=\d)\s+to\s+(?=\d)", "-", out)  # 2645 to 2650
    out = re.sub(r"(?<=\d),(?=\d{3}\b)", "", out)  # 2,645 -> 2645
    return re.sub(r"\s+", " ", out).strip()


def _parse_signal(text: str, m: re.Match[str]) -> Signal | Unreadable:
    if _UPDATE_WORDS_RE.search(text):
        return Unreadable("signal mixed with an update or result")
    rest = text[m.end():]
    if _TRAILING_NUMBER_RE.match(rest):
        return Unreadable("entry not understood")

    direction = Direction(m.group("dir1") or m.group("dir2"))
    first = float(m.group(4))
    second = float(m.group(5)) if m.group(5) else first
    low, high = min(first, second), max(first, second)

    sl_match = _SL_RE.search(rest)
    if sl_match is None:
        return Unreadable("signal has no SL")
    sl = float(sl_match.group(1))

    tps: list[float] = []
    tp_open = False
    for tp in _TP_RE.finditer(rest):
        if tp.group("val") == "open":
            tp_open = True
        else:
            tps.extend(float(p) for p in re.split(r"\s*[,/]\s*", tp.group("val")))

    signal = Signal(direction, low, high, sl, tuple(tps), tp_open, market=m.group("pending") is None)
    problem = check_signal(signal)
    return Unreadable(problem) if problem else signal


def check_signal(s: Signal) -> str | None:
    """Why a signal can't be right (a stop on the wrong side, a price far off), or None when it looks sane.
    Every reading of a signal passes this: the rules', Gemini's and one typed in by hand."""
    low, high, sl = s.entry_low, s.entry_high, s.sl
    if low <= 0 or sl <= 0 or any(tp <= 0 for tp in s.tps):
        return "a price is zero or below"
    mid = (low + high) / 2
    if (high - low) / mid * 100 > MAX_RANGE_PCT:
        return f"entry range {low:g}-{high:g} is too wide"
    if s.direction is Direction.BUY and sl >= low:
        return "SL is not below the entry for a buy"
    if s.direction is Direction.SELL and sl <= high:
        return "SL is not above the entry for a sell"
    if max(abs(low - sl), abs(high - sl)) / mid * 100 > MAX_SL_PCT:
        return "SL is too far from the entry"
    for tp in s.tps:
        if (s.direction is Direction.BUY and tp <= high) or (s.direction is Direction.SELL and tp >= low):
            return f"TP {tp:g} is on the wrong side of the entry"
        if abs(tp - mid) / mid * 100 > MAX_TP_PCT:
            return f"TP {tp:g} is too far from the entry"
    return None


def _parse_followup(text: str) -> FollowUp | Unreadable | None:
    found: list[tuple[int, FollowUpKind]] = []
    new_sl: float | None = None
    to_breakeven = False
    tp_index: int | None = None

    for kind, pattern in _FOLLOWUP_RES:
        m = pattern.search(text)
        if m is None:
            continue
        found.append((m.start(), kind))
        if kind is FollowUpKind.TP_HIT and m.group("idx"):
            tp_index = int(m.group("idx"))
        if kind is FollowUpKind.MOVE_SL:
            target = m.group("to")
            if re.fullmatch(_NUM, target):
                new_sl = float(target)
            else:
                to_breakeven = True

    if not found:
        return None
    if _NEGATION_RE.search(text):
        return Unreadable("instruction with a negation")
    kinds = tuple(dict.fromkeys(kind for _, kind in sorted(found, key=lambda f: f[0])))
    pips_match = _PIPS_RE.search(text)
    return FollowUp(
        kinds=kinds,
        new_sl=new_sl,
        to_breakeven=to_breakeven,
        pips=float(pips_match.group(1)) if pips_match else None,
        tp_index=tp_index,
    )


def parse_message(text: str) -> ParseResult:
    norm = _normalize(text or "")
    signal_match = _SIGNAL_RE.search(norm)
    if signal_match is not None:
        return _parse_signal(norm, signal_match)
    followup = _parse_followup(norm)
    if followup is not None:
        return followup
    if _TRADING_WORD_RE.search(norm) or (_GOLD_WORD_RE.search(norm) and _PRICE_LIKE_RE.search(norm)):
        return Unreadable("no rule matched")
    return Ignored()
