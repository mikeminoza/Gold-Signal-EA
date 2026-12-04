from datetime import UTC, datetime

from goldsignals.easetup import ALL_WAYS, TODAY, WAYS, Setup, best, compare
from goldsignals.grader import GroupSignal

START = int(datetime(2026, 11, 17, 10, tzinfo=UTC).timestamp())
A = GroupSignal(1, START, 1, 98.0, 100.0, 96.0, ())          # buy 98-100, SL 96, TP open
B = GroupSignal(2, START + 86400, 1, 98.0, 100.0, 96.0, ())  # the same, a day later
A_BARS = [(100.5, 100.6, 100.4, 100.5), (100.5, 100.5, 99.5, 99.6), (99.6, 104.2, 99.6, 104.0),
          (104.0, 108.5, 103.9, 108.4), (108.4, 108.4, 100.0, 100.2)]
B_BARS = [(100.5, 100.6, 100.4, 100.5), (100.5, 111.0, 100.5, 110.9)]  # never back to their price
PRICES = {A.at: [(A.at + 60 * i, *b) for i, b in enumerate(A_BARS)],
          B.at: [(B.at + 60 * i, *b) for i, b in enumerate(B_BARS)]}
LATER = START + 10 * 86400


def test_the_four_ways_todays_first():
    assert WAYS[0] == TODAY == Setup("limit", "half")
    assert [w.label for w in WAYS] == ["at their price, half at 1x, rest at 2x", "at their price, all at 1x",
                                       "at the market, half at 1x, rest at 2x", "at the market, all at 1x"]


def test_each_way_is_graded_on_the_same_signals():
    # A: the limit fills at 100 (risk 4): half at 104, the rest at 108 = 60 pips, or all at 104 = 40.
    #    At the market it's in at 100.8 (risk 4.8): half at 105.6, the rest stopped at entry = 24, or all at 105.6 = 48.
    ways = compare([A], PRICES.get, LATER)
    #    A has no TP of its own, so the two ways with the group's TPs trade it as the half ways do.
    assert [w["pips"] for w in ways] == [60, 40, 24, 48, 60, 24] and [w["traded"] for w in ways] == [1] * 6
    assert ways[0]["win_rate"] == 100 and ways[0]["signals"] == 1
    assert best(ways) == TODAY


def test_the_most_pips_wins_and_a_tie_goes_to_the_earlier_way():
    ways = compare([A, B], PRICES.get, LATER)  # B at the market: +72 (half 105.6, rest 110.4) or +48
    assert [w["pips"] for w in ways] == [60, 40, 96, 96, 60, 96] and [w["traded"] for w in ways] == [1, 1, 2, 2, 1, 2]
    assert best(ways) == Setup("market", "half")


def test_a_setup_round_trips_and_unknown_values_are_refused():
    assert Setup.from_dict(TODAY.as_dict()) == TODAY
    assert Setup.from_dict({"entry": "stop", "exits": "half"}) is None
    assert Setup.from_dict("limit half") is None and Setup.from_dict(None) is None  # a damaged saved row  # final review M3
    assert TODAY.grade_options() == {"style": "limit", "exits": "fixed_r", "half_at": 1.0, "target": 2.0}


# --- the group's own TPs: two more ways, compared but only used when picked by hand -------------------

C = GroupSignal(3, START, 1, 98.0, 100.0, 96.0, (102.0, 105.0, 109.0))  # A with the group's TP1, TP2 and TP3


def test_the_ways_with_the_groups_own_tps_are_compared_but_never_picked_by_themselves():
    assert [w.as_dict() for w in ALL_WAYS[4:]] == [{"entry": "limit", "exits": "group"}, {"entry": "market", "exits": "group"}]
    assert ALL_WAYS[:4] == WAYS
    assert ALL_WAYS[4].label == "at their price, half at their TP1, rest at their last TP"
    # C at their price (100): half at their TP1 102, the rest stopped at entry on the way back = 10 pips; the price
    # never reached 109. At the market (100.8): half at 102, the rest back at entry = 6 pips.
    ways = compare([C], PRICES.get, LATER)
    assert [w["pips"] for w in ways][4:] == [10, 6]
    ways[4]["pips"] = 999  # even far ahead, it isn't picked by itself: the user picks it on the EA's page
    assert best(ways) == TODAY
    assert Setup.from_dict({"entry": "market", "exits": "group"}) == Setup("market", "group")
    assert Setup("limit", "group").grade_options() == {"style": "limit", "exits": "own_tps"}
