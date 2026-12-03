"""The "can this group's strategy be copied?" check: each sign alone, the verdict, and reading the history."""

import random
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

from goldsignals.db import mark_deleted, save_message, save_parse, save_version
from goldsignals.groupcheck import (
    MIN_SIGNALS,
    GroupSignal,
    candle_sign,
    chatter_sign,
    check,
    price_sign,
    quiet_sign,
    read_history,
    sl_sign,
    template_sign,
    tp_sign,
)
from goldsignals.models import Direction, FollowUp, FollowUpKind, Ignored, RawMessage, Signal, Unreadable

D0 = date(2026, 1, 5)


def ts(d: date, h: int, m: int, s: int = 0) -> int:
    return int(datetime(d.year, d.month, d.day, h, m, s, tzinfo=UTC).timestamp())


def at(t: int) -> datetime:
    return datetime.fromtimestamp(t, UTC)


def sig(t: int, direction: str = "sell", entry: float = 4008.0, risk: float | None = 12.0,
        tp_r: float | None = 2.0, text: str = "GOLD {d} NOW {e}\nSL {sl}\nTP1 {tp}") -> GroupSignal:
    way = 1 if direction == "buy" else -1
    sl = entry - way * risk if risk is not None else None
    tp1 = entry + way * risk * tp_r if risk is not None and tp_r is not None else None
    return GroupSignal(at(t), direction, entry, entry, sl, tp1,
                       text.format(d=direction.upper(), e=entry, sl=sl, tp=tp1))


def bumps(events: list[tuple[int, float]], down: int = 60):
    """Gold flat at 4000, except that for each (end, move) it climbs `move` over the 15 one-minute bars ending at the
    bar opening at `end`, then drifts back over `down` bars. Returns day_bars(date) -> that day's bars."""
    delta: dict[int, float] = defaultdict(float)
    for end, move in events:
        for j in range(1, 16):
            delta[end - (15 - j) * 60] += move * j / 15
        for j in range(1, down + 1):
            delta[end + j * 60] += move * (1 - j / down)

    def day_bars(d: date) -> list[tuple[int, float, float, float, float]]:
        t0 = ts(d, 0, 0)
        return [(o, p, p, p, p) for o in range(t0, t0 + 86400, 60) for p in [4000.0 + delta.get(o, 0.0)]]
    return day_bars


def bot_history(n: int = 60, follow: int = 0, extra: list[tuple[int, float]] = ()):
    """A bot: every signal fades the one $8 15-minute move of its day, posted 20 s into the minute after the
    5-minute candle closes, the same template, SL $12, TP1 2x the risk, at every hour of the day, no chatter.
    `follow`: that many of the last signals follow the move instead; `extra`: more moves, which it doesn't take."""
    signals, events = [], list(extra)
    for i in range(n):
        d = D0 + timedelta(days=2 * i)
        end = ts(d, i % 24, 4)  # the bar opening at hh:04 closes at hh:05
        move = 8.0 if i % 2 == 0 else -8.0
        events.append((end, move))
        sell = (move > 0) != (i >= n - follow)
        signals.append(sig(end + 80, "sell" if sell else "buy", 4008.0 if sell else 3992.0))
    return signals, bumps(events)


def person_history():
    """A person: four $8 moves each afternoon, they fade one, a few minutes late at any second, in mixed words,
    varied SL and TP, only from 13:00 to 16:00 UTC, with lots of chatter."""
    rng = random.Random(7)
    templates = [
        "Gold {d} now {e}\nSL {sl}\nTP {tp}",
        "{d} XAUUSD @ {e}\nstop loss {sl}\ntake profit {tp}",
        "Guys, going to {d} gold here around {e}, SL {sl}, target {tp}",
        "XAU {d} {e}\nSL: {sl}\nTP1: {tp}\nmanage your risk!",
    ]
    signals, events = [], []
    for i in range(60):
        d = D0 + timedelta(days=i)
        ends = [ts(d, 13, 10), ts(d, 13, 55), ts(d, 14, 40), ts(d, 15, 25)]
        moves = [8.0, -8.0, 8.0, -8.0]
        events += list(zip(ends, moves))
        b = rng.randrange(4)
        posted = ends[b] + 60 + rng.randrange(9) * 60 + rng.randrange(60)
        sell = moves[b] > 0
        signals.append(sig(posted, "sell" if sell else "buy", 4008.0 if sell else 3992.0,
                           risk=rng.choice([5, 6.5, 8, 10, 12, 15, 18, 20]),
                           tp_r=rng.choice([0.5, 1, 1.3, 1.5, 2, 2.5, 3]), text=templates[i % 4]))
    return signals, bumps(events, down=30)


def by_key(result: dict) -> dict:
    return {s["key"]: s for s in result["signs"]}


# --- the verdict ---------------------------------------------------------------------------------------------------

def test_bot_like_history_is_a_system():
    signals, day_bars = bot_history()
    result = check(signals, 0, day_bars)
    assert result["enough"] is True
    assert result["signals"] == 60
    assert result["verdict"] == "system"
    assert (result["score"], result["checked"]) == (9, 9)
    assert all(s["system"] is True for s in result["signs"])
    assert "Fading gold's last 15-minute move" in by_key(result)["price"]["text"]


def test_person_like_history_is_a_person():
    signals, day_bars = person_history()
    result = check(signals, 600, day_bars)
    assert result["verdict"] == "person"
    assert result["score"] <= result["checked"] / 3
    price = by_key(result)["price"]
    assert price["system"] is False  # they fade every time, but take one move of the four each day
    assert "100%" in price["text"]


def test_fewer_than_50_signals_says_how_many():
    signals, day_bars = bot_history(49)
    result = check(signals, 0, day_bars)
    assert result["enough"] is False
    assert result["verdict"] is None
    assert result["signals"] == 49
    assert result["needed"] == MIN_SIGNALS == 50
    assert "49" in result["verdict_text"]


def test_no_signals_at_all():
    result = check([], 0, lambda d: [])
    assert (result["enough"], result["signals"], result["verdict"], result["signs"]) == (False, 0, None, [])


def test_price_sign_without_prices_is_not_checked():
    signals, _ = bot_history()
    result = check(signals, 0, lambda d: [])
    assert by_key(result)["price"]["system"] is None
    assert (result["score"], result["checked"]) == (7, 7)
    assert result["verdict"] == "system"


def test_mixed_between_a_third_and_two_thirds():
    signals, _ = bot_history()
    result = check(signals, 600, lambda d: [])  # price not checked, chatter person-like: 6 of 7 -> system
    assert result["verdict"] == "system"
    person = [sig(ts(D0 + timedelta(days=i), 14, 0) + 7 + i % 50, risk=5 + i, tp_r=1 + i / 7,
                  text=f"{'x' * (i % 5)} sell {{e}}")
              for i in range(60)]  # candle: 60/60 at minute 0; everything else person-like
    result = check(person, 0, lambda d: [])  # candle 2 + chatter 1 of 7 checked -> 3/7: mixed
    assert (result["score"], result["checked"], result["verdict"]) == (3, 7, "mixed")


# --- each sign at its threshold -------------------------------------------------------------------------------------

def on_minute(n_round: int, n: int = 100) -> list[GroupSignal]:
    """n signals, the first n_round posted in the first minute after a 5-minute candle closes."""
    return [sig(ts(D0, 10, 5 if i < n_round else 7, 30)) for i in range(n)]


def test_candle_sign_needs_60_percent():
    assert candle_sign(on_minute(59)).system is False
    assert candle_sign(on_minute(60)).system is True
    assert "60%" in candle_sign(on_minute(60)).text
    assert candle_sign(on_minute(60)).weight == 2


def test_chatter_sign_needs_under_one_per_signal():
    signals = on_minute(0)
    assert chatter_sign(signals, 99).system is True
    assert chatter_sign(signals, 100).system is False
    assert chatter_sign(signals, 0).weight == 1


def test_template_sign_needs_70_percent_and_ignores_numbers_and_direction():
    same = [sig(ts(D0, 10, 0), "buy" if i % 2 else "sell", 4000 + i) for i in range(70)]
    other = [sig(ts(D0, 10, 0), text=f"note {'x' * i}") for i in range(30)]
    assert template_sign(same + other).system is True
    assert template_sign(same[:69] + other + [sig(ts(D0, 10, 0), text="something else")]).system is False


def test_sl_sign_needs_60_percent_to_the_half_dollar():
    fixed = [sig(ts(D0, 10, 0), risk=r) for r in [11.8, 12.0, 12.2] * 20]  # all $12 to the nearest $0.50
    varied = [sig(ts(D0, 10, 0), risk=20.0 + i) for i in range(40)]
    assert sl_sign(fixed + varied).system is True
    assert sl_sign(fixed[:59] + varied + [sig(ts(D0, 10, 0), risk=99.0)]).system is False


def test_sl_and_tp_signs_skip_signals_without_them():
    with_sl = [sig(ts(D0, 10, 0), risk=12.0, tp_r=2.0)] * 30 + [sig(ts(D0, 10, 0), risk=12.0 + i, tp_r=None)
                                                              for i in range(20)]
    no_sl = [sig(ts(D0, 10, 0), risk=None)] * 50
    assert sl_sign(with_sl + no_sl).system is True  # 30 of the 50 with an SL
    assert tp_sign(with_sl + no_sl).system is True  # 30 of the 30 with a TP1
    assert sl_sign(no_sl).system is None
    assert tp_sign(no_sl).system is None


def test_tp_sign_needs_60_percent_to_a_quarter():
    fixed = [sig(ts(D0, 10, 0), tp_r=r) for r in [1.9, 2.0, 2.1] * 20]  # all 2x to the nearest 0.25
    varied = [sig(ts(D0, 10, 0), tp_r=3.0 + i) for i in range(40)]
    assert tp_sign(fixed + varied).system is True
    assert tp_sign(fixed[:59] + varied + [sig(ts(D0, 10, 0), tp_r=50.0)]).system is False


def at_hours(hours: list[int]) -> list[GroupSignal]:
    return [sig(ts(D0, h, 0)) for h in hours for _ in range(5)]


def test_quiet_sign_six_quiet_hours_in_a_row_is_person_like():
    assert quiet_sign(at_hours([h for h in range(24) if h not in range(1, 7)])).system is False
    assert quiet_sign(at_hours([h for h in range(24) if h not in range(1, 6)])).system is True
    assert quiet_sign(at_hours([h for h in range(24) if h not in (22, 23, 0, 1, 2, 3)])).system is False  # wraps
    one_each = at_hours(list(range(24))) + [sig(ts(D0, 12, 0))] * 200  # every hour posts, but under 2%
    assert quiet_sign(one_each).system is False


def test_candle_sign_text_never_shows_the_threshold_next_to_a_fail():
    signals = [sig(ts(D0, 10, 5 if i < 119 else 7)) for i in range(200)]  # 59.5%
    sign = candle_sign(signals)
    assert sign.system is False and "59%" in sign.text


def test_price_sign_needs_76_percent_of_their_direction():
    signals, day_bars = bot_history(100, follow=24)
    assert price_sign(signals, day_bars).system is True  # 76%, and they take 76 of the 100 moves
    signals, day_bars = bot_history(100, follow=25)
    sign = price_sign(signals, day_bars)
    assert sign.system is False and "only 75%" in sign.text


def untaken(n: int) -> list[tuple[int, float]]:
    """n more $8 moves at 06:04 and 18:04 on the days between the bot's signal days."""
    return [(ts(D0 + timedelta(days=2 * (j // 2) + 1), 6 if j % 2 == 0 else 18, 4), 8.0) for j in range(n)]


def test_price_sign_needs_them_to_take_half_the_moments():
    signals, _ = bot_history()
    _, day_bars = bot_history(extra=untaken(60))
    sign = price_sign(signals, day_bars)
    assert sign.system is True and "50% of the 120 moments" in sign.text
    _, day_bars = bot_history(extra=untaken(61))
    assert price_sign(signals, day_bars).system is False  # 60 of 121


def test_price_sign_says_how_many_signals_had_prices():
    signals, day_bars = bot_history()
    some = {s.at.date() - timedelta(days=k) for s in signals[:40] for k in (0, 1)}
    sign = price_sign(signals, lambda d: day_bars(d) if d in some else [])
    assert sign.system is True and "(prices for 40 of 60 signals)" in sign.text


def test_price_sign_follow_rule_found():
    signals, day_bars = bot_history()
    follow = [GroupSignal(s.at, "buy" if s.direction == "sell" else "sell", s.entry_low, s.entry_high, s.sl, s.tp1,
                          s.text) for s in signals]
    sign = price_sign(follow, day_bars)
    assert sign.system is True
    assert "Following gold's last 15-minute move" in sign.text


def test_price_sign_with_prices_for_under_half_the_signals_is_not_checked():
    signals, day_bars = bot_history()
    half = {s.at.date() - timedelta(days=k) for s in signals[:29] for k in (0, 1)}  # with the evening before
    sign = price_sign(signals, lambda d: day_bars(d) if d in half else [])
    assert sign.system is None
    assert "29 of 60" in sign.text


# --- reading the group's history -----------------------------------------------------------------------------------

T = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)


def add(conn, mid: int, text: str, result, minutes: int, service: bool = False) -> None:
    save_message(conn, RawMessage(mid, T + timedelta(minutes=minutes), text, is_service=service))
    save_parse(conn, mid, 0, result)


def test_read_history_skips_deleted_and_takes_the_latest_reading(conn):
    sell = Signal(Direction.SELL, 4000.0, 4002.0, 4012.0, (3990.0, 3980.0))
    add(conn, 1, "SELL 4000", sell, 5)
    save_version(conn, 1, "SELL GOLD 4001-4003", T + timedelta(minutes=6))
    save_parse(conn, 1, 1, Signal(Direction.SELL, 4001.0, 4003.0, 4013.0, ()))  # re-read after the edit, TP open
    add(conn, 2, "BUY 3990", Signal(Direction.BUY, 3990.0, 3992.0, 3980.0, (4000.0,)), 1)
    add(conn, 3, "SELL deleted", sell, 2)
    mark_deleted(conn, [3], T + timedelta(minutes=3))
    add(conn, 4, "good morning", Ignored(), 3)
    add(conn, 5, "??", Unreadable("no numbers"), 4)
    add(conn, 6, "deleted chatter", Ignored(), 7)
    mark_deleted(conn, [6], T + timedelta(minutes=8))
    add(conn, 7, "pinned a message", Ignored(), 8, service=True)
    add(conn, 8, "TP1 hit", FollowUp((FollowUpKind.TP_HIT,), tp_index=1), 9)
    add(conn, 9, "SELL 4100", sell, 10)
    save_version(conn, 9, "never mind", T + timedelta(minutes=11))
    save_parse(conn, 9, 1, Ignored())  # no longer a signal: chatter now

    signals, chatter = read_history(conn)

    assert [s.at for s in signals] == [T + timedelta(minutes=1), T + timedelta(minutes=5)]  # oldest first
    buy, edited = signals
    assert (buy.direction, buy.entry_low, buy.entry_high, buy.sl, buy.tp1) == ("buy", 3990.0, 3992.0, 3980.0, 4000.0)
    assert (edited.entry_low, edited.sl, edited.tp1, edited.text) == (4001.0, 4013.0, None, "SELL GOLD 4001-4003")
    assert chatter == 3  # 4, 5 and 9
