import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from goldsignals.copier import (NOT_SEEN, CopierTrades, FeedHead, FeedRow, FeedWriter, copier_summary, feed_rows,
                                group_key, parse_trades, render_feed, replace_file, signal_copier, write_tester_feed)
from goldsignals.db import connect, mark_deleted, record_order, save_message, save_parse, set_not_taken
from goldsignals.easetup import TODAY, Setup
from goldsignals.models import Direction, Ignored, RawMessage, Signal
from goldsignals.zoneea import read_status

NOW = datetime(2026, 12, 3, 9, 45, tzinfo=UTC)
G = "-1002681139854"
HEAD = FeedHead(G, G, TODAY)
BUY = Signal(Direction.BUY, 4180.0, 4185.0, 4175.0, (), True, True)
SELL = Signal(Direction.SELL, 4210.0, 4205.0, 4220.0, (4190.0,), True, True)


def post(conn, mid, minutes_ago, reading, version=0):
    if version == 0:
        save_message(conn, RawMessage(mid, NOW - timedelta(minutes=minutes_ago), "Gold signal"))
    save_parse(conn, mid, version, reading)


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "gold.db")
    yield c
    c.close()


def common(tmp_path):
    folder = tmp_path / "MetaQuotes" / "Terminal" / "Common" / "Files"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_each_signal_is_in_the_feed_with_its_state(conn):
    post(conn, 1, 30, BUY)
    post(conn, 2, 25, SELL)
    post(conn, 3, 20, BUY)
    post(conn, 4, 15, BUY)
    post(conn, 5, 10, BUY)
    post(conn, 6, 5, Ignored())  # never a signal: not in the feed
    post(conn, 7, 60 * 27, BUY)  # older than 26 hours
    mark_deleted(conn, [2], NOW)
    save_parse(conn, 3, 1, Ignored())  # edited, and now read as not a signal
    set_not_taken(conn, 4, True, NOW)
    record_order(conn, 5, 9001, 0.01, 4183.0, 4175.0, None, NOW)
    rows = feed_rows(conn, NOW - timedelta(hours=26))
    assert [(r.id, r.state) for r in rows] == [(1, "ok"), (2, "deleted"), (3, "deleted"), (4, "skip"), (5, "app")]
    sell = rows[1]
    assert (sell.direction, sell.entry_low, sell.entry_high, sell.sl) == ("sell", 4205.0, 4210.0, 4220.0)  # low first
    assert sell.posted == NOW - timedelta(minutes=25)


def test_the_testers_file_is_the_group_history_as_the_grader_reads_it(conn, tmp_path):
    post(conn, 1, 60 * 24 * 40, BUY)  # weeks old: still in
    post(conn, 2, 30, SELL)
    post(conn, 3, 20, BUY)
    mark_deleted(conn, [2], NOW)
    set_not_taken(conn, 3, True, NOW)  # your own choices don't change the test
    path, count = write_tester_feed(conn, tmp_path, G, TODAY, NOW)
    assert path == common(tmp_path) / "Tester_group_signals.csv" and count == 2
    lines = path.read_bytes().decode("ascii").split("\r\n")
    assert lines[0] == "feed,2,2026-12-03 09:45:00,-1002681139854,-1002681139854,limit,half"
    assert [line.split(",")[0] for line in lines[2:4]] == ["1", "3"] and lines[3].endswith(",ok")


def test_the_rev_changes_only_when_what_is_traded_changes():
    row = FeedRow(812, NOW, "buy", 4180.0, 4185.0, 4175.0, "ok")
    assert len(row.rev) == 8 and int(row.rev, 16) >= 0
    assert FeedRow(812, NOW, "buy", 4180.0, 4185.0, 4175.0, "skip").rev == row.rev
    assert FeedRow(812, NOW, "buy", 4180.0, 4185.0, 4174.0, "ok").rev != row.rev
    assert FeedRow(812, NOW, "sell", 4180.0, 4185.0, 4175.0, "ok").rev != row.rev


def test_group_keys_are_fnv1a_like_the_copiers():
    assert group_key(G) == "772C642C" and group_key("@goldvip") == "DB8ADFC8" and group_key("") == ""
    assert (group_key("-1001"), group_key("-1002")) == ("23DBAFD6", "22DBAE43")


def test_the_file_format_is_what_the_ea_reads():
    rev = FeedRow(812, NOW, "buy", 4180.0, 4185.0, 4175.0, "ok").rev
    text = render_feed([FeedRow(812, NOW - timedelta(seconds=5), "buy", 4180.0, 4185.0, 4175.0, "ok")], NOW,
                       FeedHead(G, G, TODAY))
    assert text == ("feed,2,2026-12-03 09:45:00,-1002681139854,-1002681139854,limit,half\r\n"
                    "id,rev,posted_utc,direction,entry_low,entry_high,sl,state\r\n"
                    f"812,{rev},2026-12-03 09:44:55,buy,4180.00,4185.00,4175.00,ok\r\n"
                    "end\r\n")
    assert FeedHead(G, "", None).line(NOW) == "feed,2,2026-12-03 09:45:00,-1002681139854,,,"


class Clock:
    def __init__(self):
        self.t = NOW

    def __call__(self):
        return self.t


def test_the_writer_writes_on_change_and_every_30_seconds(conn, tmp_path):
    clock = Clock()
    w = FeedWriter(tmp_path, now=clock, sleep=lambda s: None)
    assert w.tick(conn, HEAD) is False and not w.path.exists()  # no MT5 on this PC: nothing written
    common(tmp_path)
    assert w.tick(conn, HEAD) is True and w.path.read_bytes().endswith(b"end\r\n") and w.signals == 0
    clock.t += timedelta(seconds=10)
    assert w.tick(conn, HEAD) is False  # nothing new
    post(conn, 1, 0, BUY)
    assert w.tick(conn, HEAD) is True and w.signals == 1 and b",buy,4180.00,4185.00,4175.00,ok" in w.path.read_bytes()
    clock.t += timedelta(seconds=29)
    assert w.tick(conn, HEAD) is False
    clock.t += timedelta(seconds=1)
    assert w.tick(conn, HEAD) is True  # the heartbeat: the EA can tell the app is running
    assert w.path.read_bytes().startswith(b"feed,2,2026-12-03 09:45:40")
    assert not (w.path.parent / "group_signals.tmp").exists()
    s = w.summary()
    assert s["mt5_here"] and s["signals"] == 1 and s["error"] is None and s["written_at"].startswith("2026-12-03T09:45:40")


def test_a_file_the_ea_holds_open_is_tried_again(tmp_path, monkeypatch):
    import goldsignals.copier as copier

    target = tmp_path / "GoldSignals" / "group_signals.csv"
    calls = []
    real = copier.os.replace

    def busy_twice(src, dst):
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError(13, "in use")
        real(src, dst)

    monkeypatch.setattr(copier.os, "replace", busy_twice)
    replace_file(target, "feed\r\n", "group_signals.tmp", sleep=lambda s: None)
    assert len(calls) == 3 and target.read_bytes() == b"feed\r\n"


def test_a_failed_write_is_told_and_tried_again_next_tick(conn, tmp_path, monkeypatch):
    import goldsignals.copier as copier

    common(tmp_path)
    w = FeedWriter(tmp_path, now=Clock(), sleep=lambda s: None)

    def busy(src, dst):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(copier.os, "replace", busy)
    assert w.tick(conn, HEAD) is False and "Couldn't write" in w.error and w.written_at is None
    monkeypatch.undo()
    assert w.tick(conn, HEAD) is True and w.error is None


def test_a_new_setup_or_group_is_written_at_once(tmp_path):
    common(tmp_path)
    w = FeedWriter(tmp_path, now=Clock())
    assert w.offer([], FeedHead(G, G, TODAY)) is True
    assert w.offer([], FeedHead(G, G, TODAY)) is False
    assert w.offer([], FeedHead(G, G, Setup("market", "all1"))) is True
    assert w.offer([], FeedHead("-1001", G, Setup("market", "all1"))) is True


def test_each_groups_copier_lines_stay_apart(tmp_path):
    path = common(tmp_path) / "GoldSignals" / "copier_trades.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("time_utc,id,account,state,ticket,lots,price,detail\n"
                    "2026-12-03 09:41:03,812,87654321,placed,1,0.05,2650.00,BUY limit until 10:41 UTC\n"
                    "2026-12-03 09:42:03,812,87654321,placed,2,0.05,2650.00,BUY limit until 10:42 UTC,772C642C\n"
                    "2026-12-03 09:43:03,812,87654321,placed,3,0.05,2650.00,BUY limit until 10:43 UTC,23DBAFD6\n")
    trades = CopierTrades(tmp_path)
    assert [r.ticket for r in trades.for_signal(812, "772C642C")] == [1, 2]  # its own, and copier 1.00's
    assert [r.ticket for r in trades.for_signal(812)] == [1, 2, 3]
    assert trades.for_signal(812, "772C642C")[1].detail == "BUY limit until 10:42 UTC"


TRADES = """time_utc,id,account,state,ticket,lots,price,detail
2026-12-03 09:41:03,812,87654321,not_placed,,,,Auto trade is off
2026-12-03 09:41:30,812,87654321,placed,123456,0.05,4185.00,BUY limit until 10:41 UTC
2026-12-03 09:52:10,812,87654321,filled,123456,0.05,4185.00,
garbage line
2026-12-03 10:20:00,812,11111111,placed,555,0.01,4185.00,BUY limit until 10:41 UTC
2026-12-03 10:30:00,812,87654321,half,123456,0.02,4195.00,closed half: +100 pips
2026-12-03 09:41:05,813,87654321,skipped,,,,the price was already past the SL
"""


def test_the_copiers_lines_are_read_per_signal():
    by = parse_trades(TRADES)
    assert sorted(by) == [812, 813]
    states = [r.state for r in by[812]]
    assert states == ["not_placed", "placed", "filled", "placed", "half"]
    half = by[812][-1]
    assert (half.ticket, half.lots, half.price, half.detail) == (123456, 0.02, 4195.0, "closed half: +100 pips")
    c = signal_copier(by[812], "87654321")
    assert c["active"] and c["ticket"] == 123456 and c["last"]["state"] == "half" and len(c["records"]) == 5
    other = signal_copier(by[812], "11111111")
    assert other["active"] and other["ticket"] == 555
    assert signal_copier(by[812], "99999999")["active"] is False  # nothing on the account MT5 is logged into
    assert signal_copier(by[813], None)["active"] is False and signal_copier([], None) is None


def test_the_trades_file_is_read_again_only_when_it_changed(tmp_path):
    path = common(tmp_path) / "GoldSignals" / "copier_trades.csv"
    t = CopierTrades(tmp_path)
    assert t.for_signal(812) == []
    path.parent.mkdir(parents=True)
    path.write_text(TRADES)
    assert len(t.for_signal(812)) == 5
    with path.open("a") as f:
        f.write("2026-12-03 11:00:00,812,87654321,closed,123456,0.03,4205.00,TP hit: +200 pips\n")
    assert t.for_signal(812)[-1].state == "closed"
    assert signal_copier(t.for_signal(812), "87654321")["active"] is False


STATUS = ("version=1\r\ntime_utc={now}\r\naccount=87654321\r\nserver=MetaQuotes-Demo\r\ndemo=1\r\nsymbol=XAUUSD\r\n"
          "push=0\r\nmqid=1\r\nalgo=1\r\nauto=1\r\nlast_signal_utc=\r\nfeed_utc={feed}\r\nwaiting=1\r\nopen=2\r\n")
GROUPS = "feed_group=772C642C\r\nsetup_group=772C642C\r\nsetup=limit half\r\n"


def write_status(tmp_path, now, feed, extra=""):
    path = common(tmp_path) / "GoldSignals" / "copier.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(STATUS.format(now=now.strftime("%Y-%m-%d %H:%M:%S"), feed=feed) + extra)
    return read_status(tmp_path, file="copier.txt")


def test_the_copiers_status_says_what_to_fix_first(tmp_path):
    live = {"written_at": "2026-12-03T09:44:58.000000+00:00", "mt5_here": True}
    assert copier_summary(None, NOW, live)["problem"] == NOT_SEEN
    st = write_status(tmp_path, NOW, "2026-12-03 09:44:58")
    ok = copier_summary(st, NOW, live)
    assert ok["problem"] is None and ok["auto"] and (ok["waiting"], ok["open"]) == (1, 2)  # pushes off isn't a problem here
    assert ok["feed_at"].startswith("2026-12-03T09:44:58")
    assert (ok["feed_group"], ok["setup_group"], ok["setup"]) == (None, None, None)  # a status without them
    named = copier_summary(write_status(tmp_path, NOW, "2026-12-03 09:44:58", GROUPS), NOW, live)
    assert (named["feed_group"], named["setup_group"], named["setup"]) == ("772C642C", "772C642C", "limit half")
    write_status(tmp_path, NOW, "2026-12-03 09:44:58")
    assert "switch to Live" in copier_summary(st, NOW, {"written_at": None, "mt5_here": True})["problem"]
    stale = write_status(tmp_path, NOW, "2026-12-03 09:40:00")
    assert "isn't reading" in copier_summary(stale, NOW, live)["problem"]
    assert copier_summary(stale, NOW, live, install_state="old")["problem"] == (  # copier 1.00 refuses format 2
        "GoldGroupCopier in MT5 is too old to read the app's signals: click Update in MT5")
    gone = write_status(tmp_path, NOW - timedelta(minutes=5), "2026-12-03 09:40:00")
    assert "isn't on a chart" in copier_summary(gone, NOW, live)["problem"]
    assert "isn't on a chart" in copier_summary(gone, NOW, live, install_state="old")["problem"]


MQL = Path(__file__).resolve().parents[1] / "mql5"


def test_the_ea_reads_the_same_file_names_and_states():
    """Feed.mqh, Status.mqh and Trade.mqh must agree with copier.py."""
    mql = MQL / "GoldGroupCopier"
    feed, status, trade = ((mql / f).read_text() for f in ("Feed.mqh", "Status.mqh", "Trade.mqh"))
    assert '"GoldSignals\\\\group_signals.csv"' in feed and '"Tester_group_signals.csv"' in feed
    assert "FeedHeadParse(" in feed and 'f[1] != "1"' not in feed
    assert '"GoldSignals\\\\copier.txt"' in status and '"GoldSignals\\\\copier_trades.csv"' in status
    assert '"time_utc,id,account,state,ticket,lots,price,detail,group"' in status
    for key in ('"feed_group="', '"setup_group="', '"setup="'):
        assert key in status, key
    for state in ("not_placed", "skipped", "placed", "filled", "half", "closed", "expired", "cancelled"):
        assert f'"{state}"' in trade, state
    for state in ("skip", "app"):
        assert f's.state == "{state}"' in trade


def test_the_copier_keeps_each_groups_signals_apart():
    groups = (MQL / "GoldGroupCopier" / "Groups.mqh").read_text(encoding="utf-8")
    trade = (MQL / "GoldGroupCopier" / "Trade.mqh").read_text(encoding="utf-8")
    assert "16777619" in groups and '"%08X"' in groups
    assert '"GGC_%s_%s_%s_%I64d"' in trade and '"GGC %I64d %s"' in trade
    for call in ('AutoTicketName("G"', 'AutoName("V2")', "GroupKeepsLimit(", "GroupLegacyApplies(",
                 "FeedHeadPlaces(", "void AutoGroupPending()"):
        assert call in trade, call
    assert "AutoGroupPending();" in (MQL / "GoldGroupCopier.mq5").read_text(encoding="utf-8")
    for fn in ("void AutoGroupPending()", "void AutoGroupAdopt()"):  # MT5 has the account's orders only once connected
        body = trade[trade.index(fn):]
        assert "TERMINAL_CONNECTED" in body[:body.index("\n}")], fn


def test_the_copier_trades_the_setup_the_app_sends():
    from goldsignals.easetup import WAYS

    groups = (MQL / "GoldGroupCopier" / "Groups.mqh").read_text(encoding="utf-8")
    trade = (MQL / "GoldGroupCopier" / "Trade.mqh").read_text(encoding="utf-8")
    panel = (MQL / "GoldGroupCopier" / "Panel.mqh").read_text(encoding="utf-8")
    assert "#define MARKET_WITHIN_SECS 300" in groups
    for way in WAYS:  # the panel's words are the page's words
        entry_words, exits_words = way.label.split(", ", 1)
        assert f'"{entry_words}' in groups and f'{exits_words}"' in groups
    assert "SetupLevels(" in trade and "MarketTooLate(" in trade
    assert "Gold Signals: the EA page" in panel and "Settings > Which EA trades" not in panel
    assert '#property version   "1.12"' in (MQL / "GoldGroupCopier.mq5").read_text(encoding="utf-8")


def test_a_market_entry_whose_reply_was_lost_is_found_before_it_is_called_too_late():  # final review I1
    """A market order whose reply was lost is tried again 10-60 s later: if that's past the 5 minutes, the trade that
    went through must be found and managed with its levels from the fill, never recorded "skipped"."""
    trade = (MQL / "GoldGroupCopier" / "Trade.mqh").read_text(encoding="utf-8")
    place = trade[trade.index("int AutoPlace("):]
    place = place[:place.index("\n}\n")]
    assert "AutoRememberFound(s, " in place
    assert place.index("AutoRememberFound(s, ") < place.index("MarketTooLate(")  # found first, then too late
    found = trade[trade.index("bool AutoRememberFound("):]
    found = found[:found.index("\n}\n")]
    for call in ("AutoFindByTag(s)", "POSITION_PRICE_OPEN", "AutoPlanAt(", "AutoRemember(s, ", 'RecordAdd(s.id, "placed"'):
        assert call in found, call
    assert trade.index("bool AutoRememberFound(") < trade.index("int AutoPlace(")  # declared before it's used
    # the reason the phone gets says what happened, not when the copier read it
    assert '"not placed within 5 min of the post: too late to enter at the market"' in place
    assert "min after the post" not in trade


def test_the_readme_says_the_copier_trades_the_setup_of_the_ea_in_use():  # final review M6
    readme = (MQL.parent / "README.md").read_text(encoding="utf-8")
    start = readme.index("## Trading the group's own signals: the GoldGroupCopier EA")
    section = readme[start:readme.index("\n## ", start + 1)]
    assert "the way that did best under Results" not in section
    assert "the setup of the group's EA in use" in section and "within 5 minutes of the post" in section
    edit = section[section.index("**An edit before the fill:**"):]
    edit = edit[:edit.index("\n- ")]
    assert "skipped" in edit  # under the market entry an edit can't wait an hour as a limit can


def test_the_copier_checks_use_the_apps_group_keys():
    checks = (MQL / "GoldGroupCopierChecks.mq5").read_text(encoding="utf-8")
    pairs = re.findall(r'GroupKey\("([^"]*)"\) == "([0-9A-F]{8})"', checks)
    assert ("-1002681139854", "772C642C") in pairs and ("-1001", "23DBAFD6") in pairs
    assert all(group_key(g) == k for g, k in pairs)


# --- the group's own TPs: sent with each signal only when the EA in use trades them ----------------------

def test_the_groups_tps_are_sent_only_for_a_setup_that_uses_them():
    from goldsignals.easetup import Setup

    plain = FeedRow(812, NOW, "buy", 4180.0, 4185.0, 4175.0, "ok")
    row = FeedRow(812, NOW, "buy", 4180.0, 4185.0, 4175.0, "ok", (4190.0, 4200.0, 4215.0))
    one, none = FeedRow(813, NOW, "sell", 4180.0, 4180.0, 4190.0, "ok", (4170.0,)), FeedRow(814, NOW, "sell", 4180.0, 4180.0, 4190.0, "ok")
    assert row.rev == plain.rev  # any other setup: the file is as it always was, TPs or not
    assert render_feed([row], NOW, FeedHead(G, G, TODAY)) == render_feed([plain], NOW, FeedHead(G, G, TODAY))

    text = render_feed([row, one, none], NOW, FeedHead(G, G, Setup("limit", "group")))
    lines = text.split("\r\n")
    assert lines[0] == "feed,2,2026-12-03 09:45:00,-1002681139854,-1002681139854,limit,group"
    assert lines[1] == "id,rev,posted_utc,direction,entry_low,entry_high,sl,state,tp1,tp_last"
    assert lines[2] == f"812,{row.rev_with_tps},2026-12-03 09:45:00,buy,4180.00,4185.00,4175.00,ok,4190.00,4215.00"
    assert lines[3].endswith(",ok,4170.00,4170.00") and lines[4].endswith(",ok,0.00,0.00")
    # Their TP edited before the fill: the copier must place it again with the new levels
    assert row.rev_with_tps != plain.rev
    assert FeedRow(812, NOW, "buy", 4180.0, 4185.0, 4175.0, "ok", (4190.0, 4200.0, 4216.0)).rev_with_tps != row.rev_with_tps
    assert FeedRow(812, NOW, "buy", 4180.0, 4185.0, 4175.0, "ok", (4190.0, 4201.0, 4215.0)).rev_with_tps == row.rev_with_tps


def test_feed_rows_carry_the_signals_tps(conn):
    from goldsignals.models import Direction, Signal

    post(conn, 1, 40, Signal(Direction.BUY, 4180.0, 4180.0, 4080.0, (4185.0, 4200.0, 4212.5)))
    assert feed_rows(conn, None)[0].tps == (4185.0, 4200.0, 4212.5)


def test_the_copier_knows_the_groups_own_tps_as_the_app_sends_and_grades_them():
    """The EA side, pinned: the "group" exits are a known setup, their levels come from the signal's own first and
    last TP (the two fields the app adds to each line), and a lot too small to split closes all at their TP1."""
    groups = (MQL / "GoldGroupCopier" / "Groups.mqh").read_text(encoding="utf-8")
    feed = (MQL / "GoldGroupCopier" / "Feed.mqh").read_text(encoding="utf-8")
    trade = (MQL / "GoldGroupCopier" / "Trade.mqh").read_text(encoding="utf-8")
    checks = (MQL / "GoldGroupCopierChecks.mq5").read_text(encoding="utf-8")
    assert '(exits == "half" || exits == "all1" || exits == "group")' in groups
    assert "if(first && last && (tpLast - tp1) * dir > 0) { half = tp1; tp = tpLast; return true; }" in groups
    assert 'x = "half at their TP1, rest at their last TP"' in groups
    assert "rows[k].tp1 = n > 9 ? StringToDouble(f[8]) : 0;" in feed and "rows[k].tpLast = n > 9 ? StringToDouble(f[9]) : 0;" in feed
    assert "SetupLevels(dir, p.first, p.sl, g_feedHead.exits, half, tp, p.tp1, p.tpLast)" in trade
    assert trade.count("AutoOwnWhole(p, lots);") == 2 and "the price was already past the group's TPs" in trade
    assert 'SetupLevels(+1, 100.0, 94.0, "group", half, tp, 104.0, 116.0) && half == 104.0 && tp == 116.0' in checks
