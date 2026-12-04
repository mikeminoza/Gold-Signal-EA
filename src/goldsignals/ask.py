"""Ask: questions in plain words about the group's signals, their results and gold's price, answered by Gemini.

Gemini is given the facts worked out here (counts per day, the replay's win rate, the latest signals, MT5's prices)
and told to answer from them only: it does the wording, not the arithmetic. It never trades and changes nothing.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime, timedelta

from goldsignals.gemini import AiUnavailable, GeminiReader

MAX_QUESTION = 600  # characters
MAX_TURNS = 8  # earlier questions and answers sent along, so "and last month?" makes sense
RECENT_SIGNALS = 40
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

INSTRUCTIONS = """\
You are the assistant inside Gold Signals, a desktop app that reads a Telegram group's gold (XAUUSD) trading signals.
Answer the user's question from the DATA below, in plain short sentences. No markdown, no tables, no emoji.

Rules:
- Every number you give must come from DATA or be simple arithmetic on it. If DATA doesn't hold the answer, say so
  plainly and say what it does hold. Never guess a figure.
- "replay" is the app's own test: each signal traded on real 1-minute gold prices (entered at the market when posted,
  with the group's SL and TPs). Use it for the win rate and pips. "group_said" is only what the group itself posted
  ("TP hit", "SL hit"): say so when you use it, since a group reports its wins more than its losses.
- 1 pip is $0.10 of gold's price. Times are the user's local time unless marked UTC.
- For questions about the market, describe what DATA.market shows: the price now, how far it moved, the highs and lows,
  where it is in its recent range, and how that sits against the group's latest signals. You only see those prices:
  no news, no indicators. You cannot know where price will go: do not predict it and do not tell the user to buy or
  sell. If asked to, say that plainly and offer what the data does show.
- If DATA.market says MT5 isn't open, say the live price needs MetaTrader 5 open.
- Past results don't promise future ones: say it once when the user asks whether the group is worth following.
- Keep it short: a direct answer first, then at most a few supporting figures.
"""


def _local(ts: int) -> datetime:
    return datetime.fromtimestamp(ts).astimezone()


def signal_facts(signals: list, follow: dict, now: datetime) -> dict:
    """How often the group posts gold signals and what they look like. `signals`, `follow`: grader.load_group()."""
    if not signals:
        return {"total": 0}
    days = Counter(_local(s.at).date() for s in signals)
    first, last = min(days), max(days)
    span = (last - first).days + 1
    busiest = max(days.items(), key=lambda kv: (kv[1], kv[0]))
    today = now.astimezone().date()

    def since(n: int) -> int:
        return sum(c for d, c in days.items() if d > today - timedelta(days=n))

    months = Counter(f"{d:%Y-%m}" for d in days.elements())
    weekdays = Counter(WEEKDAYS[d.weekday()] for d in days.elements())
    hours = Counter(_local(s.at).hour for s in signals)
    distances = [min(abs(s.lo - s.sl), abs(s.hi - s.sl)) for s in signals]
    said = Counter()
    for sid, msgs in follow.items():
        kinds = {k for m in msgs for k in m.kinds}
        for kind in ("tp_hit", "sl_hit", "close", "cancel", "move_sl"):
            if kind in kinds:
                said[kind] += 1
    return {
        "total": len(signals),
        "first_signal": str(first),
        "last_signal": str(last),
        "calendar_days_covered": span,
        "days_with_a_signal": len(days),
        "per_day_on_days_with_a_signal": round(len(signals) / len(days), 2),
        "per_calendar_day": round(len(signals) / span, 2),
        "per_week": round(len(signals) / span * 7, 1),
        "most_in_one_day": {"date": str(busiest[0]), "signals": busiest[1]},
        "today": days.get(today, 0),
        "last_7_days": since(7),
        "last_30_days": since(30),
        "buys": sum(1 for s in signals if s.dir > 0),
        "sells": sum(1 for s in signals if s.dir < 0),
        "by_month": dict(sorted(months.items())),
        "by_weekday": {d: weekdays.get(d, 0) for d in WEEKDAYS},
        "by_hour_of_day": {f"{h:02d}": hours[h] for h in sorted(hours)},
        "tps_per_signal": dict(sorted(Counter(len(s.tps) for s in signals).items())),
        "sl_distance_usd": {"average": round(sum(distances) / len(distances), 2), "smallest": round(min(distances), 2),
                            "largest": round(max(distances), 2)},
        "group_said": {"signals_with_tp_hit": said["tp_hit"], "signals_with_sl_hit": said["sl_hit"],
                       "signals_closed_by_message": said["close"], "signals_cancelled": said["cancel"],
                       "signals_with_sl_moved": said["move_sl"]},
    }


def _tally(t: dict) -> dict:
    return {"signals": t["signals"], "traded_and_finished": t["traded"], "won": t["won"], "lost": t["lost"],
            "win_rate_pct": t["win_rate"], "pips": t["pips"], "avg_pips_per_trade": t["avg_pips"],
            "result_in_risk_units": t["r"], "most_losses_in_a_row": t["streak"], "deepest_drop_pips": t["drawdown"]}


def replay_facts(get) -> dict:
    """The app's replay of the group's signals on real prices. `get(period)`: Results.get for "all", "90" and "30"."""
    out: dict = {}
    full = get("all")
    if full.get("state") != "ready":
        why = {"loading": "still being worked out: ask again in a minute", "no_group": "no group is connected",
               "empty": "there are no signals to replay yet", "error": f"couldn't be worked out: {full.get('error') or 'unknown'}"}
        return {"state": why.get(full.get("state"), "not worked out yet: open Results once, then ask again")}
    out["prices_up_to"] = full.get("prices_to")
    out["all_time"] = _tally(full["totals"])
    for period, name in (("90", "last_90_days"), ("30", "last_30_days")):
        part = get(period)
        if part.get("state") == "ready":
            out[name] = _tally(part["totals"])
    out["outcomes_all_time"] = dict(full["outcomes"])
    out["by_month"] = full["months"]
    if full.get("claims"):
        out["their_running_pips_claims"] = full["claims"]
    out["recent_signals"] = [
        {"at": r["at"], "direction": r["direction"], "entry": [r["entry_low"], r["entry_high"]], "sl": r["sl"], "tps": r["tps"],
         "outcome": r["outcome"], "pips": r["pips"]} for r in full["signals"][:RECENT_SIGNALS]]
    return out


def market_facts(price: dict | None, h1: list[dict], d1: list[dict]) -> dict:
    """Gold's price now and lately, from MT5: `price` {bid, ask}, hourly and daily bars oldest first ({time, open,
    high, low, close}; time is the broker's clock)."""
    if not price:
        return {"state": "MT5 isn't open and logged in: no live price"}
    out: dict = {"bid": price["bid"], "ask": price["ask"], "spread": round(price["ask"] - price["bid"], 2)}
    now = price["bid"]
    if h1:
        day = h1[-24:]
        out["last_24_hours"] = {"open": day[0]["open"], "high": max(b["high"] for b in day), "low": min(b["low"] for b in day),
                                "change": round(now - day[0]["open"], 2),
                                "change_pct": round((now - day[0]["open"]) / day[0]["open"] * 100, 2)}
        out["last_8_hourly_closes"] = [round(b["close"], 2) for b in h1[-8:]]
    if d1:
        hi, lo = max(b["high"] for b in d1), min(b["low"] for b in d1)
        out[f"last_{len(d1)}_days"] = {
            "high": hi, "low": lo,
            "price_is_at_pct_of_that_range": round((now - lo) / (hi - lo) * 100) if hi > lo else None,
            "average_daily_range": round(sum(b["high"] - b["low"] for b in d1) / len(d1), 2),
            "change": round(now - d1[0]["open"], 2),
        }
        out["daily_bars_broker_time"] = [
            {"day": f"{datetime.fromtimestamp(b['time'], UTC):%Y-%m-%d}", "open": round(b["open"], 2), "high": round(b["high"], 2),
             "low": round(b["low"], 2), "close": round(b["close"], 2)} for b in d1]
    return out


def answer(reader: GeminiReader, question: str, history: list, facts: dict) -> dict:
    """{"ok": True, "answer"} or {"ok": False, "error"}. `history`: earlier turns, [{"role": "user"|"assistant", "text"}]."""
    question = str(question or "").strip()
    if not question:
        return {"ok": False, "error": "Type a question first."}
    if len(question) > MAX_QUESTION:
        return {"ok": False, "error": f"That's too long: keep a question under {MAX_QUESTION} characters."}
    turns = []
    for turn in (history or [])[-MAX_TURNS:]:
        if isinstance(turn, dict) and turn.get("role") in ("user", "assistant") and turn.get("text"):
            turns.append(("user" if turn["role"] == "user" else "model", str(turn["text"])[:2000]))
    turns.append(("user", question))
    system = INSTRUCTIONS + "\nDATA:\n" + json.dumps(facts, separators=(",", ":"), default=str)
    try:
        text = reader.chat(system, turns)
    except AiUnavailable as err:
        return {"ok": False, "error": str(err)}
    if not text:
        return {"ok": False, "error": "Gemini gave no answer: try asking it another way."}
    return {"ok": True, "answer": text}
