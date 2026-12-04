from datetime import timedelta

import pytest
from conftest import T0
from goldsignals.db import mark_deleted, save_link, save_message, save_parse
from goldsignals.grader import FollowUpMsg, GroupSignal, claims, count_signals, grade_one, load_group
from goldsignals.models import Direction, FollowUp, FollowUpKind, Ignored, RawMessage, Signal

START = int(T0.timestamp())


def bars(*shapes):
    """One-minute bars from START: (open, high, low, close)."""
    return [(START + 60 * i, *s) for i, s in enumerate(shapes)]


def run(signal, shapes, style="market", msgs=(), **options):
    m1 = bars(*shapes)
    return grade_one(signal, list(msgs), m1, [b[0] for b in m1], style, **options)


BUY_TPS = GroupSignal(1, START, 1, 96.0, 100.0, 94.0, (110.0, 115.0))
BUY_OPEN = GroupSignal(2, START, 1, 90.0, 100.0, 88.0, ())


def test_tp1_then_tp2_closes_half_at_each():
    g = run(BUY_TPS, [(100, 100.2, 99.9, 100.1), (100.1, 111, 100, 110.5), (110.5, 116, 110, 115.5)])
    assert g.entry == pytest.approx(100.3)  # the ask when posted
    assert g.outcome == "TP2 hit"
    assert g.result == pytest.approx(0.5 * (110 - 100.3) + 0.5 * (115 - 100.3))


def test_after_tp1_the_rest_is_stopped_at_entry():
    g = run(BUY_TPS, [(100, 100.2, 99.9, 100.1), (100.1, 111, 100, 110.5), (110.5, 110.6, 99, 99.5)])
    assert g.outcome == "SL at entry after half"
    assert g.result == pytest.approx(0.5 * (110 - 100.3))


def test_sl_hit_with_no_follow_up():
    g = run(BUY_TPS, [(100, 100.2, 99.9, 100.1), (100.1, 100.2, 93, 93.5)])
    assert g.outcome == "SL hit" and g.result == pytest.approx(94 - 100.3)


def test_their_messages_close_half_then_all_at_the_market():
    msgs = [FollowUpMsg(START + 120, ("partial_close",), 120.0, None), FollowUpMsg(START + 240, ("close",), 200.0, None)]
    shapes = [(101, 101, 99, 99.5), (99.5, 105, 99.5, 104), (112, 113, 111, 112.5), (112.5, 116, 112, 115), (120, 121, 119, 120)]
    g = run(BUY_OPEN, shapes, style="limit", msgs=msgs)
    assert g.entry == 100.0  # their price: the top of the buy range, reached in the first minute
    assert g.outcome == "closed by their message"
    assert g.result == pytest.approx(0.5 * (112 - 100) + 0.5 * (120 - 100))  # at the opens of 08:02 and 08:04


def test_limit_not_filled_when_price_runs_away():
    g = run(BUY_OPEN, [(101, 102, 100.5, 102), (102, 110, 102, 109)], style="limit")
    assert not g.filled and g.outcome == "not filled"


def test_claims_compare_the_pips_with_the_price_then():
    s = GroupSignal(3, START, -1, 100.0, 104.0, 106.0, ())  # sell 100-104: first price 100, best 104
    m1 = bars((100, 100.5, 99, 99), (99, 99, 95, 95), (95, 96, 94.5, 95))
    [c] = claims([s], {3: [FollowUpMsg(START + 150, ("partial_close",), 120.0, None)]}, m1, [b[0] for b in m1])
    assert c["claimed"] == 12.0
    assert c["from_near"] == pytest.approx(5.0)  # 100 -> 95
    assert c["best_from_far"] == pytest.approx(9.5)  # 104 -> 94.5: the message's own minute counts (generous to them)


def test_load_group_links_follow_ups(conn):
    save_message(conn, RawMessage(1, T0, "Gold buy now @ 100-90"))
    save_parse(conn, 1, 0, Signal(Direction.BUY, 90.0, 100.0, 88.0, (), True, True))
    save_message(conn, RawMessage(2, T0 + timedelta(minutes=30), "+120pips running, close half", reply_to=1))
    save_parse(conn, 2, 0, FollowUp((FollowUpKind.PARTIAL_CLOSE,), pips=120.0))
    save_link(conn, 2, 1)
    [s], follow = load_group(conn)
    assert (s.id, s.dir, s.near, s.far, s.sl) == (1, 1, 100.0, 90.0, 88.0)
    [m] = follow[1]
    assert m.closes_half and not m.closes_all and m.pips == 120.0


def test_a_deeper_limit_fills_at_the_far_end():
    shapes = [(101, 101, 99, 99.5), (99.5, 99.6, 89.6, 91), (91, 104, 91, 103)]
    g = run(BUY_OPEN, shapes, style="limit", msgs=[], depth=1.0)
    assert g.entry == 90.0 and g.risk == 2.0  # the bottom of the 90-100 range (the bid dipped to 89.6); SL 88


def test_fixed_exits_take_half_at_1r_and_the_rest_at_2r():
    shapes = [(101, 101, 99, 99.5), (99.5, 99.6, 89.6, 91), (91, 95, 91, 94.5)]
    msgs = [FollowUpMsg(START + 60, ("close",), 50.0, None)]  # ignored with fixed exits
    g = run(BUY_OPEN, shapes, style="limit", msgs=msgs, depth=1.0, exits="fixed_r")
    assert g.outcome == "TP2 hit" and g.result == pytest.approx(0.5 * 2 + 0.5 * 4)


def test_open_fixed_gives_tp_open_signals_targets():
    shapes = [(101, 101, 99, 99.5), (99.5, 99.6, 89.6, 91), (91, 95, 91, 94.5)]
    g = run(BUY_OPEN, shapes, style="limit", depth=1.0, exits="open_fixed")
    assert g.outcome == "TP2 hit" and g.result == pytest.approx(0.5 * 2 + 0.5 * 4)  # half at 1R (92), rest at 2R (94)


def test_open_fixed_still_follows_their_close():
    shapes = [(101, 101, 99, 99.5), (99.5, 99.6, 89.6, 91), (91, 95, 91, 94.5)]
    close = [FollowUpMsg(START + 90, ("close",), None, None)]  # posted before the targets are reached
    g = run(BUY_OPEN, shapes, style="limit", msgs=close, depth=1.0, exits="open_fixed")
    assert g.outcome == "closed by their message" and g.result == pytest.approx(91 - 90)


def test_open_fixed_leaves_signals_with_tps_alone():
    shapes = [(100, 100.2, 99.9, 100.1), (100.1, 111, 100, 110.5), (110.5, 110.6, 99, 99.5)]
    theirs, fixed = run(BUY_TPS, shapes), run(BUY_TPS, shapes, exits="open_fixed")
    assert (fixed.outcome, fixed.result) == (theirs.outcome, theirs.result) == ("SL at entry after half", pytest.approx(0.5 * (110 - 100.3)))


def test_fixed_exits_all_at_1r_close_everything_at_the_target():
    shapes = [(101, 101, 99, 99.5), (99.5, 99.6, 89.6, 91), (91, 95, 91, 94.5)]
    g = run(BUY_OPEN, shapes, style="limit", depth=1.0, exits="fixed_r", half_at=None, target=1.0)
    assert g.outcome == "TP hit" and g.result == pytest.approx(2.0)  # in at 90, SL 88: all out at 92


def test_count_signals_counts_what_load_group_grades(conn):
    for mid in (1, 2, 3):
        save_message(conn, RawMessage(mid, T0, "Gold buy"))
        save_parse(conn, mid, 0, Signal(Direction.BUY, 96.0, 100.0, 94.0, (), True, True))
    mark_deleted(conn, [2], T0)
    save_parse(conn, 3, 1, Ignored())  # re-read as not a signal
    assert count_signals(conn) == len(load_group(conn)[0]) == 1


# --- exits="own_tps": the copier's "group's own TPs" (half at their TP1, the rest at their last TP) ------

BUY_3TPS = GroupSignal(3, START, 1, 96.0, 100.0, 94.0, (104.0, 110.0, 116.0))


def test_own_tps_take_half_at_their_tp1_and_the_rest_at_their_last_tp():
    shapes = [(100, 100.2, 99.5, 100), (100, 117, 100, 116.5)]
    msgs = [FollowUpMsg(START + 60, ("close",), 50.0, None)]  # their messages are ignored
    g = run(BUY_3TPS, shapes, style="limit", msgs=msgs, exits="own_tps")
    assert g.outcome == "TP2 hit" and g.result == pytest.approx(0.5 * 4 + 0.5 * 16)  # in at 100: 104, then 116


def test_own_tps_stop_the_rest_at_entry_after_their_tp1():
    g = run(BUY_3TPS, [(100, 100.2, 99.5, 100), (100, 105, 100, 104.5), (104.5, 104.5, 99, 99.5)], style="limit", exits="own_tps")
    assert g.outcome == "SL at entry after half" and g.result == pytest.approx(0.5 * 4)


def test_own_tps_with_one_tp_close_everything_there():
    one = GroupSignal(4, START, 1, 96.0, 100.0, 94.0, (104.0,))
    g = run(one, [(100, 100.2, 99.5, 100), (100, 105, 100, 104.5)], style="limit", exits="own_tps")
    assert g.outcome == "TP hit" and g.result == pytest.approx(4.0)


def test_own_tps_without_any_tp_use_1x_and_2x_the_risk():
    shapes = [(101, 101, 99, 99.5), (99.5, 99.6, 89.6, 91), (91, 95, 91, 94.5)]
    fixed = run(BUY_OPEN, shapes, style="limit", depth=1.0, exits="fixed_r")
    own = run(BUY_OPEN, shapes, style="limit", depth=1.0, exits="own_tps")
    assert (own.outcome, own.result) == (fixed.outcome, fixed.result)


def test_own_tps_at_the_market_skip_tps_the_price_has_passed():
    # In at the market at 105.3, already past their TP1 (104): everything closes at their last TP
    g = run(BUY_3TPS, [(105, 105.2, 104.9, 105), (105, 117, 105, 116.5)], style="market", exits="own_tps")
    assert g.outcome == "TP hit" and g.result == pytest.approx(116 - 105.3)
    # Past every TP: there's nothing left to aim for, so it isn't traded
    g = run(BUY_3TPS, [(117, 117.2, 116.9, 117), (117, 118, 117, 117.5)], style="market", exits="own_tps")
    assert g.filled is False and g.outcome == "already past their TPs"
