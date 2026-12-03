"""The text of every message the bot sends. Plain text, one fact per line, prices to 2 decimals."""

from __future__ import annotations

from datetime import timedelta

from goldsignals.models import Direction, FollowUp, FollowUpKind, Signal, StoredSignal
from goldsignals.risk import LotResult

QUOTE_LIMIT = 3500  # Telegram rejects messages over 4096 characters; leave room for our own lines


def quote(text: str, limit: int = QUOTE_LIMIT) -> str:
    """Group text to show inside one of our messages, cut short if it's very long."""
    return text if len(text) <= limit else text[:limit].rstrip() + " …"


def _price(p: float) -> str:
    return f"{p:.2f}"


def _entry(s: Signal) -> str:
    if s.entry_low == s.entry_high:
        return _price(s.entry_low)
    return f"{_price(s.entry_low)} – {_price(s.entry_high)}"


def _headline(s: Signal) -> str:
    return f"{s.direction.value.upper()} {_entry(s)}"


def _tp(s: Signal) -> str:
    parts = [_price(tp) for tp in s.tps] + (["Open"] if s.tp_open else [])
    return "TP " + ", ".join(parts) if parts else "TP not given"


def _duration(d: timedelta) -> str:
    minutes = int(d.total_seconds() // 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def _late_line(late_by: timedelta | None) -> list[str]:
    return [f"⏱ Late: posted {_duration(late_by)} ago"] if late_by else []


def _posted(stored: StoredSignal) -> str:
    return stored.date.strftime("%d %b %H:%M UTC")


def format_signal_alert(signal: Signal, lot: LotResult | None, late_by: timedelta | None = None) -> str:
    icon = "🟢" if signal.direction is Direction.BUY else "🔴"
    order = "now" if signal.market else "pending order"
    lines = [f"{icon} GOLD {signal.direction.value.upper()} — group signal"]
    lines += _late_line(late_by)
    lines += [f"Entry {_entry(signal)} ({order})", f"SL {_price(signal.sl)}", _tp(signal)]
    if lot is None:
        lines.append("Lot: send /balance <amount> so I can size it for you")
    else:
        lines.append(f"Lot {lot.lots:.2f} lots · risk ≈ ${lot.risk_amount:.2f} ({lot.risk_pct:.1f}%)")
        if not lot.fits:
            lines.append(
                f"⚠️ Even {lot.lots:.2f} lots risks ${lot.risk_amount:.2f} ({lot.risk_pct:.1f}%) "
                f"— over your {lot.limit_pct:.1f}% limit"
            )
    return "\n".join(lines)


def _action(f: FollowUp, kind: FollowUpKind) -> str:
    match kind:
        case FollowUpKind.TP_HIT:
            text = f"TP{f.tp_index} hit" if f.tp_index else "TP hit"
            return text + (f" (+{f.pips:g} pips)" if f.pips is not None else "")
        case FollowUpKind.SL_HIT:
            return "SL hit"
        case FollowUpKind.CLOSE:
            return "Close the trade"
        case FollowUpKind.PARTIAL_CLOSE:
            return "Close half"
        case FollowUpKind.MOVE_SL:
            return "Move SL to breakeven" if f.to_breakeven or f.new_sl is None else f"Move SL to {_price(f.new_sl)}"
        case FollowUpKind.CANCEL:
            return "Cancel the signal"
    return kind.value


def describe_followup(followup: FollowUp) -> str:
    """The update in plain words, e.g. "Close half · Move SL to breakeven"."""
    return " · ".join(_action(followup, k) for k in followup.kinds)


def format_followup_alert(followup: FollowUp, linked: StoredSignal | None, late_by: timedelta | None = None,
                          group_text: str | None = None) -> str:
    if linked is None:
        head = "🔁 Group update (I couldn't match it to a signal)"
    else:
        head = f"🔁 Group update on {_headline(linked.signal)} (posted {_posted(linked)})"
    lines = [head] + _late_line(late_by)
    lines.append(describe_followup(followup))
    if group_text and group_text.strip():
        lines.append(f"“{quote(group_text.strip(), 300)}”")  # the group's own words, in case the reading is partial
    return "\n".join(lines)


def format_edit_alert(old: Signal, new: Signal, posted_at=None) -> str:
    when = f" (posted {posted_at.strftime('%d %b %H:%M UTC')})" if posted_at else ""
    lines = [f"✏️ Group edited a signal: {_headline(old)}{when}"]
    if old.direction != new.direction:
        lines.append(f"Direction {old.direction.value.upper()} → {new.direction.value.upper()}")
    if (old.entry_low, old.entry_high) != (new.entry_low, new.entry_high):
        lines.append(f"Entry {_entry(old)} → {_entry(new)}")
    if old.sl != new.sl:
        lines.append(f"SL {_price(old.sl)} → {_price(new.sl)}")
    if (old.tps, old.tp_open) != (new.tps, new.tp_open):
        lines.append(f"{_tp(old)} → {_tp(new)}")
    if old.market != new.market:
        lines.append("Order type changed")
    return "\n".join(lines)


def format_signal_changed_alert(old: Signal, new_text: str) -> str:
    """A signal was edited into something that's no longer a signal I can read."""
    return f"✏️ Group edited a signal: {_headline(old)}\nIt now says:\n\n{quote(new_text)}"


def format_deleted_alert(stored: StoredSignal) -> str:
    return f"🗑 Group deleted its signal: {_headline(stored.signal)} (posted {_posted(stored)})"


def format_check_alert(text: str, reason: str) -> str:
    """Gemini read a group message as a trade, but its reading doesn't add up: the user should look at it."""
    return f"❓ A group message needs a look: {reason}.\n\n{quote(text)}\n\nFix its reading under Messages in Gold Signals."


def format_ai_waiting_alert(reason: str) -> str:
    """Gemini couldn't answer, so a message the rules can't read waits for it."""
    return f"⏳ A group message is waiting for Gemini\n{reason}\nIt's asked again every few minutes (see Messages in Gold Signals)."
