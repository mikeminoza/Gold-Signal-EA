"""Reads a group message: a signal, a follow-up, chatter, or something the rules can't read.

Rules are deliberately strict. A message that looks like trading but doesn't match a rule (or
fails a sanity check, or mixes a signal with an update, or negates an instruction) becomes
Unreadable and goes to Gemini (see gemini.py), rather than being guessed. A wrong confident
reading about real money is worse than a second opinion.

After the fixed layouts comes the dynamic one (_parse_dynamic): a group's own way of writing a
signal, read by its labels (entry, stop loss, take profit) wherever they stand. It's as strict
about what it accepts: one direction, one entry, one stop, gold prices, every sanity check.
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

_N = r"\d+(?:\.\d+)?"
_NUM = rf"({_N})"
_PRICE = r"\d{2,}(?:\.\d+)?"
_SYMBOL = r"(?:gold|xauusd|xau)"

_SIGNAL_RE = re.compile(
    rf"\b(?:{_SYMBOL}\s*(?P<dir1>buy|sell)|(?P<dir2>buy|sell)\s*{_SYMBOL})\b"
    rf"\s*(?:(?P<pending>limit|stop)\b)?[^@\d]{{0,20}}@\s*(?P<first>{_N})(?:\s*[-/]\s*(?P<second>{_N}))?"
)
# Another layout some groups use, one post per pair: "XAU/USD / Direction: SELL / Entry Price: 3650.93 / TP1 … / SL …",
# then "XAU/USD HIT TP1: +50 pips". The same posts about another pair (EUR/USD…) aren't gold trades.
_PAIR_START = r"^(?:✅\s*)?(?P<pair>[a-z]{3}\s*/\s*[a-z]{3}|gold|xauusd)\s+"
_PAIR_POST_RE = re.compile(rf"{_PAIR_START}(?:direction\s*:|hit\s+(?:tp|take ?profit))")
_PAIR_SIGNAL_RE = re.compile(
    rf"{_PAIR_START}direction\s*:\s*(?P<dir1>buy|sell)\s+entry(?:\s+price)?\s*:\s*(?P<first>{_N})(?:\s*-\s*(?P<second>{_N}))?"
)
_GOLD_PAIRS = {"gold", "xauusd", "xau/usd"}
_TRAILING_NUMBER_RE = re.compile(r"[\s,;:]*\d")  # another price right after the entry: not understood
_SL_RE = re.compile(rf"\b(?:sl|stop ?loss)\s*[:=@-]?\s*{_NUM}")
_TP_RE = re.compile(
    r"\b(?:tp|take ?profit)"
    r"(?:\s*[1-9](?=\s*[:=.)@-]|\s+\d{2}))?"  # an index digit only when a separator or price follows
    rf"\s*[:=.)@-]?\s*(?P<val>open|{_PRICE}(?:\s*[,/]\s*{_PRICE})*)"
)

_FOLLOWUP_RES: list[tuple[FollowUpKind, re.Pattern[str]]] = [
    (FollowUpKind.TP_HIT, re.compile(r"\b(?:tp|take ?profit)\s*(?P<idx>\d)?\s*(?:hit|reached|done|✅)")),
    (FollowUpKind.TP_HIT, re.compile(rf"{_PAIR_START}hit\s+(?:tp|take ?profit)\s*(?P<idx>\d)\b")),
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

# The dynamic layout: any group's own way of writing a signal, as long as its prices are labelled. A buy/sell or
# long/short, an "entry" (or a price right after the direction), a "stop loss" and "take profit"/"target" lines, in
# any order and with any words between them: "TRADE: LONG / ENTRY: 3,609.921 / STOP LOSS: 3,596.715 / TAKE PROFIT: …".
MIN_GOLD_PRICE = 500.0  # gold hasn't been under this since 2009: a smaller "entry" is another market's price
_DYN_TAIL = 40  # characters after the last price that still belong to the signal (an "✅ hit" there is a result)
_DYN_DIRECTIONS = {"buy": Direction.BUY, "long": Direction.BUY, "sell": Direction.SELL, "short": Direction.SELL}
_DYN_DIR_RE = re.compile(r"\b(buy|sell|long|short)\b")
_DYN_ENTRY_RE = re.compile(
    rf"\b(?:entry(?:\s+(?:price|zone|point|level))?|enter(?:\s+at)?|open(?:\s+price)?)\s*[:=@-]?\s*({_PRICE})(?:\s*[-/]\s*({_PRICE}))?"
    rf"|\b(?:buy|sell|long|short)(?:\s+(?:now|limit|stop|zone))?\s*(?:@|at|:)?\s*({_PRICE})(?:\s*[-/]\s*({_PRICE}))?"
)
_DYN_SL_RE = re.compile(rf"(?<!buy )(?<!sell )\b(?:sl|stop ?loss|stoploss|stop)(?:\s+(?:level|price|point))?\s*[:=@-]?\s*({_N})")
_DYN_TP_RE = re.compile(
    r"\b(?:tp|take ?profit|target|tgt)(?:\s+(?:level|price|point))?"
    r"(?:\s*[1-9](?=\s*[:=.)@-]|\s+\d{2}|\s+open))?"
    rf"\s*[:=.)@-]?\s*(open|{_N})"
)
_DYN_PENDING_RE = re.compile(r"\b(?:buy|sell|long|short)\s+(?:limit|stop)\b|\bpending\b")
_DYN_HEADER_RE = re.compile(r"^#\s*([a-z0-9/]+)")
_DYN_ODD_NUMBER_RE = re.compile(r"[.,]\d")  # right after a price: "3.761.743" isn't a price anyone can trade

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


def written_numbers(text: str) -> set[float]:
    """Every number written in a message, read as the rules read them (𝟒,𝟏𝟖𝟎 is 4180)."""
    return {float(n) for n in re.findall(_N, _normalize(text or ""))}


def _parse_signal(text: str, m: re.Match[str]) -> Signal | Unreadable:
    if _UPDATE_WORDS_RE.search(text):
        return Unreadable("signal mixed with an update or result")
    rest = text[m.end():]
    if _TRAILING_NUMBER_RE.match(rest):
        return Unreadable("entry not understood")

    groups = m.groupdict()
    direction = Direction(groups["dir1"] or groups["dir2"])
    first = float(groups["first"])
    second = float(groups["second"]) if groups["second"] else first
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

    signal = Signal(direction, low, high, sl, tuple(tps), tp_open, market=groups.get("pending") is None)
    problem = check_signal(signal)
    return Unreadable(problem) if problem else signal


def _parse_dynamic(text: str) -> ParseResult | None:
    """A signal in a layout no fixed rule knows, read by its labels; None when the message has no labelled entry
    and stop loss (it's something else). Another market's signal (a "#EURUSD" heading) is Ignored. Anything that
    doesn't add up is Unreadable, never guessed: two entries, two stops, a buy and a sell, an odd price."""
    entries = list(_DYN_ENTRY_RE.finditer(text))
    stops = list(_DYN_SL_RE.finditer(text))
    if not entries or not stops:
        return None
    header = _DYN_HEADER_RE.match(text)
    if header is not None and header.group(1).replace("/", "") not in ("gold", "xauusd", "xau"):
        return Ignored()  # the group's signal for another market
    targets = list(_DYN_TP_RE.finditer(text))
    fields = entries + stops + targets
    end = max(m.end() for m in fields)
    block = text[:end + _DYN_TAIL]
    if header is None and not _GOLD_WORD_RE.search(block):
        return None  # it doesn't say gold: left to the other rules and Gemini
    if _UPDATE_WORDS_RE.search(block):
        return Unreadable("signal mixed with an update or result")
    if any(_DYN_ODD_NUMBER_RE.match(text, m.end()) for m in fields):
        return Unreadable("a price is written oddly")
    directions = {_DYN_DIRECTIONS[w] for w in _DYN_DIR_RE.findall(block)}
    if len(directions) != 1:
        return Unreadable("says both buy and sell" if directions else "no buy or sell")
    ranges = {tuple(sorted(float(g) for g in m.groups() if g)) for m in entries}
    sls = {float(m.group(1)) for m in stops}
    if len(ranges) != 1 or len(sls) != 1:
        return Unreadable("more than one entry or stop loss")
    prices = ranges.pop()
    if prices[0] < MIN_GOLD_PRICE:
        return Unreadable("the entry isn't a gold price")
    tps: list[float] = []
    tp_open = False
    for m in targets:
        if m.group(1) == "open":
            tp_open = True
        elif float(m.group(1)) not in tps:
            tps.append(float(m.group(1)))
    signal = Signal(directions.pop(), prices[0], prices[-1], sls.pop(), tuple(tps), tp_open,
                    market=_DYN_PENDING_RE.search(block) is None)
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
    pair_post = _PAIR_POST_RE.match(norm)
    if pair_post is not None and re.sub(r"\s+", "", pair_post.group("pair")) not in _GOLD_PAIRS:
        return Ignored()  # the group's signal or result for another pair: not a gold trade
    signal_match = _SIGNAL_RE.search(norm) or _PAIR_SIGNAL_RE.match(norm)
    if signal_match is not None:
        return _parse_signal(norm, signal_match)
    dynamic = _parse_dynamic(norm)
    if dynamic is not None:
        return dynamic
    followup = _parse_followup(norm)
    if followup is not None:
        return followup
    if _TRADING_WORD_RE.search(norm) or (_GOLD_WORD_RE.search(norm) and _PRICE_LIKE_RE.search(norm)):
        return Unreadable("no rule matched")
    return Ignored()
