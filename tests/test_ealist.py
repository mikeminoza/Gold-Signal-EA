from datetime import UTC, datetime

import pytest
from goldsignals import ealist
from goldsignals.db import connect, get_setting, set_setting
from goldsignals.ealist import InUse, row_state

NOW = datetime(2026, 12, 3, 9, 45, tzinfo=UTC)


@pytest.fixture
def conn():
    c = connect(":memory:")
    yield c
    c.close()


def test_a_first_start_lists_goldzonesignals_and_uses_none(conn):
    assert ealist.ensure(conn, None, NOW) == [{"kind": "zone", "added_at": NOW.isoformat()}]
    assert ealist.in_use(conn) == InUse("none", None)


def test_upgrading_with_the_copier_chosen_keeps_the_read_group_trading_todays_way(conn):
    set_setting(conn, "ea_choice", "copier")
    rows = ealist.ensure(conn, "-1002681139854", NOW)
    assert rows[1] == {"kind": "group", "group": "-1002681139854", "name": None, "added_at": NOW.isoformat(),
                       "setup": {"entry": "limit", "exits": "half"}, "ways": None, "signals": None, "check": None,
                       "worked_at": None, "warning": None}
    assert ealist.in_use(conn) == InUse("group", "-1002681139854")


def test_upgrading_with_the_copier_chosen_but_no_group_uses_none(conn):
    set_setting(conn, "ea_choice", "copier")
    assert len(ealist.ensure(conn, None, NOW)) == 1
    assert ealist.in_use(conn) == InUse("none", None) and get_setting(conn, "ea_choice") == "none"


def test_the_list_is_made_once(conn):
    ealist.ensure(conn, None, NOW)
    set_setting(conn, "ea_choice", "copier")
    assert len(ealist.ensure(conn, "-1001", NOW)) == 1


def test_rows_keep_the_order_added_and_a_group_is_replaced_in_place(conn):
    ealist.ensure(conn, None, NOW)
    for g, name in (("-1001", "A"), ("-1002", "B")):
        ealist.put_group(conn, ealist.new_group_row(g, name, NOW))
    ealist.put_group(conn, {**ealist.find(conn, "-1001"), "setup": {"entry": "market", "exits": "all1"}})
    assert [r.get("group") for r in ealist.rows(conn)] == [None, "-1001", "-1002"]
    assert ealist.find(conn, "-1001")["setup"] == {"entry": "market", "exits": "all1"}


def test_a_saved_row_that_isnt_a_row_is_skipped(conn):  # final review M3
    ealist.ensure(conn, None, NOW)
    ealist.put_group(conn, ealist.new_group_row("-1001", "A", NOW))
    set_setting(conn, "ea_list", get_setting(conn, "ea_list").replace("[", '["oops", 5, null, [1], ', 1))
    assert [r.get("group") for r in ealist.rows(conn)] == [None, "-1001"] and ealist.find(conn, "-1001")["name"] == "A"


def test_removing_the_ea_in_use_sets_none_first(conn):
    ealist.ensure(conn, None, NOW)
    ealist.put_group(conn, ealist.new_group_row("-1001", "A", NOW))
    ealist.set_in_use(conn, "group", "-1001")
    assert get_setting(conn, "ea_choice") == "copier"
    assert ealist.remove(conn, "group", "-1001") is True and ealist.in_use(conn) == InUse("none", None)
    ealist.set_in_use(conn, "zone")
    assert ealist.remove(conn, "zone") is True and get_setting(conn, "ea_choice") == "none"
    assert ealist.add_zone(conn, NOW) is True and ealist.add_zone(conn, NOW) is False


def test_a_missing_name_is_filled_from_the_reader_once(conn):
    ealist.ensure(conn, None, NOW)
    ealist.put_group(conn, ealist.new_group_row("-1001", None, NOW))
    assert ealist.name_group(conn, "-1001", "Gold VIP Signals") is True
    assert ealist.name_group(conn, "-1001", "Renamed") is False and ealist.find(conn, "-1001")["name"] == "Gold VIP Signals"


def test_row_state():
    row, use = ealist.new_group_row("-1001", "Gold VIP Signals", NOW), InUse("group", "-1001")
    assert row_state(row, use, "-1001", "Gold VIP Signals", "live") == {"state": "in_use", "why": None}
    assert row_state(row, use, "-1002", "Other Group", "live") == {"state": "paused", "why": "Paused: the app is reading Other Group"}
    assert row_state(row, use, "-1001", "Gold VIP Signals", "practice") == {"state": "paused", "why": "Paused: the app is in Practice mode"}
    assert row_state(row, InUse("zone", None), "-1001", "Gold VIP Signals", "live") == {"state": "off", "why": None}
    assert row_state({"kind": "zone"}, InUse("zone", None), None, None, "practice") == {"state": "in_use", "why": None}
