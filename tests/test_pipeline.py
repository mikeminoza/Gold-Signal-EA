from datetime import timedelta

from conftest import T0
from goldsignals.db import ai_waiting, current_text, is_queued, latest_parse, pending_alert_count, set_setting
from goldsignals.pipeline import Pipeline
from goldsignals.models import RawMessage, Signal

SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"


async def test_live_signal_alerts_once(pipe, sent):
    await pipe.on_message(RawMessage(1, T0, SIG, captured_live=True))
    assert len(sent) == 1 and "BUY" in sent[0][0] and "0.01 lots" in sent[0][0]


async def test_duplicate_message_no_second_alert(pipe, sent):
    m = RawMessage(1, T0, SIG)
    await pipe.on_message(m)
    assert await pipe.on_message(m) is None
    assert len(sent) == 1


async def test_backfill_never_alerts(pipe, sent, conn):
    await pipe.on_message(RawMessage(1, T0, SIG), alert=False)
    assert sent == [] and isinstance(latest_parse(conn, 1), Signal)


async def test_catchup_recent_message_marked_late(pipe, sent):
    await pipe.on_message(RawMessage(1, T0 - timedelta(minutes=30), SIG))
    assert "Late" in sent[0][0]


async def test_catchup_old_message_stored_silently(pipe, sent, conn):
    await pipe.on_message(RawMessage(1, T0 - timedelta(hours=13), SIG))
    assert sent == [] and isinstance(latest_parse(conn, 1), Signal)


async def test_unreadable_waits_for_gemini_when_it_isnt_set_up(pipe, sent, conn):
    await pipe.on_message(RawMessage(5, T0, "buy gold above 2650 maybe"))
    await pipe.on_message(RawMessage(6, T0, "sell gold below 2600 maybe"))
    assert is_queued(conn, 5) and is_queued(conn, 6) and ai_waiting(conn)[1].startswith("Gemini isn't set up")
    assert len(sent) == 1 and "waiting for Gemini" in sent[0][0] and sent[0][1] is None  # one notice, no buttons


async def test_backfilled_unreadable_queued_without_notice(pipe, sent, conn):
    await pipe.on_message(RawMessage(5, T0, "buy gold above 2650 maybe"), alert=False)
    assert is_queued(conn, 5) and sent == []


async def test_followup_reply_alert_names_signal(pipe, sent):
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_message(RawMessage(2, T0, "Move SL to BE", reply_to=1))
    assert "2645.00" in sent[1][0] and "breakeven" in sent[1][0]


async def test_edit_changing_sl_alerts(pipe, sent, conn):
    await pipe.on_message(RawMessage(1, T0, SIG))
    edited = SIG.replace("SL: 2640", "SL: 2638")
    await pipe.on_edit(RawMessage(1, T0, edited, edit_date=T0 + timedelta(minutes=1)))
    assert len(sent) == 2 and "2640.00" in sent[1][0] and "2638.00" in sent[1][0]
    assert current_text(conn, 1) == edited


async def test_edit_with_same_text_no_alert(pipe, sent):
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_edit(RawMessage(1, T0, SIG, edit_date=T0 + timedelta(minutes=1)))
    assert len(sent) == 1


async def test_edit_turning_chatter_into_signal_alerts_as_signal(pipe, sent):
    await pipe.on_message(RawMessage(1, T0, "get ready"))
    await pipe.on_edit(RawMessage(1, T0, SIG, edit_date=T0 + timedelta(minutes=1)))
    assert len(sent) == 1 and "group signal" in sent[0][0]


async def test_edit_of_unknown_message_is_saved(pipe, conn):
    await pipe.on_edit(RawMessage(9, T0, SIG, edit_date=T0))
    assert isinstance(latest_parse(conn, 9), Signal)


async def test_deleted_signal_alerts(pipe, sent):
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_deleted([1, 99])
    assert len(sent) == 2 and "deleted" in sent[1][0]


async def test_balance_setting_overrides_config(pipe, sent, conn):
    set_setting(conn, "balance", "3000")
    await pipe.on_message(RawMessage(1, T0, SIG))
    assert "0.03 lots" in sent[0][0]


async def test_ignored_message_no_alert(pipe, sent):
    await pipe.on_message(RawMessage(1, T0, "Good morning traders"))
    assert sent == []


async def test_service_message_stored_only(pipe, sent, conn):
    await pipe.on_message(RawMessage(1, T0, "", is_service=True))
    assert sent == [] and latest_parse(conn, 1) is None


class FlakyNotifier:
    def __init__(self, fail_times):
        self.fail_times = fail_times
        self.sent = []

    async def send(self, text, buttons=None, key=None):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise ConnectionError("network down")
        self.sent.append((text, buttons))


async def test_failed_send_is_retried_not_lost(conn, settings):  # I1
    flaky = FlakyNotifier(fail_times=1)
    pipe = Pipeline(conn, settings, flaky, now=lambda: T0)
    await pipe.on_message(RawMessage(1, T0, SIG))  # must not raise
    assert flaky.sent == [] and pending_alert_count(conn) == 1
    await pipe.retry_pending()
    assert len(flaky.sent) == 1 and "BUY" in flaky.sent[0][0] and pending_alert_count(conn) == 0
    await pipe.retry_pending()
    assert len(flaky.sent) == 1  # never twice


async def test_retry_keeps_alert_while_still_failing(conn, settings):  # I1
    flaky = FlakyNotifier(fail_times=2)
    pipe = Pipeline(conn, settings, flaky, now=lambda: T0)
    await pipe.on_message(RawMessage(5, T0, "buy gold above 2650 maybe"))  # "waiting for Gemini" (not set up)
    await pipe.retry_pending()
    assert pending_alert_count(conn) == 1
    await pipe.retry_pending()
    assert pending_alert_count(conn) == 0 and "waiting for Gemini" in flaky.sent[0][0]


async def test_signal_edited_into_cancel_alerts(pipe, sent):  # I7
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_edit(RawMessage(1, T0, "❌ CANCELLED ❌", edit_date=T0 + timedelta(minutes=1)))
    assert len(sent) == 2 and "CANCELLED" in sent[1][0] and "2645.00" in sent[1][0]


async def test_signal_edited_into_unreadable_alerts(pipe, sent, conn):  # I7
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_edit(RawMessage(1, T0, SIG.replace("SL: 2640", "SL: 2655"), edit_date=T0))
    assert "edited a signal" in sent[-1][0] and sent[-1][1] is None
    assert is_queued(conn, 1)  # the edit waits for Gemini (not set up here)


async def test_corrected_signal_after_unreadable_edit_is_relayed(pipe, sent):  # I7
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_edit(RawMessage(1, T0, SIG.replace("SL: 2640", "SL: 2655"), edit_date=T0))
    await pipe.on_edit(RawMessage(1, T0, SIG.replace("SL: 2640", "SL: 2638"), edit_date=T0))
    assert "2640.00" in sent[-1][0] and "2638.00" in sent[-1][0]


async def test_notifier_gets_alert_key(conn, settings):
    class KeyNotifier:
        def __init__(self):
            self.keys = []

        async def send(self, text, buttons=None, key=None):
            self.keys.append(key)

    n = KeyNotifier()
    pipe = Pipeline(conn, settings, n, now=lambda: T0)
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_message(RawMessage(2, T0, "Move SL to BE", reply_to=1))
    assert n.keys == ["sig:1", "fu:2"]


# --- polish: leftovers from the reviews ---------------------------------------------------------

async def test_catch_up_alerts_become_one_summary(pipe, sent):  # M12
    pipe.begin_catch_up()
    await pipe.on_message(RawMessage(1, T0 - timedelta(minutes=40), SIG))
    await pipe.on_message(RawMessage(2, T0 - timedelta(minutes=30), "Move SL to BE", reply_to=1))
    await pipe.on_message(RawMessage(3, T0, SIG))  # arrives right now: alerted as usual
    assert len(sent) == 1 and "BUY" in sent[0][0]
    await pipe.end_catch_up()
    assert len(sent) == 2 and "While you were away" in sent[1][0] and "1 signal" in sent[1][0] and "1 update" in sent[1][0]


async def test_no_summary_when_nothing_was_missed(pipe, sent):
    pipe.begin_catch_up()
    await pipe.end_catch_up()
    assert sent == []


async def test_edit_of_an_unseen_recent_message_alerts(pipe, sent):  # M3
    await pipe.on_edit(RawMessage(9, T0 - timedelta(minutes=20), SIG, edit_date=T0))
    assert len(sent) == 1 and "BUY" in sent[0][0]


async def test_edit_into_an_update_is_linked_and_alerted(pipe, sent, conn):  # M4
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_message(RawMessage(2, T0, "hold on", reply_to=1))
    await pipe.on_edit(RawMessage(2, T0, "Move SL to BE", reply_to=1, edit_date=T0))
    assert conn.execute("SELECT signal_id FROM links WHERE followup_id = 2").fetchone() == (1,)
    assert "breakeven" in sent[-1][0]


async def test_update_alert_quotes_the_group(pipe, sent):  # M2
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_message(RawMessage(2, T0, "Close now and re-enter buy @ 2640", reply_to=1))
    assert "Close now and re-enter buy @ 2640" in sent[1][0]


# --- signals the user didn't take ----------------------------------------------------------------

async def test_not_taken_signal_mutes_its_updates_edits_and_deletion(pipe, sent, conn):
    from goldsignals.db import set_not_taken

    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_message(RawMessage(2, T0, SIG.replace("2645-2650", "2655-2660")))  # another signal, taken
    set_not_taken(conn, 1, True, T0)
    await pipe.on_message(RawMessage(3, T0, "Move SL to BE", reply_to=1))
    await pipe.on_edit(RawMessage(1, T0, SIG.replace("SL: 2640", "SL: 2638"), edit_date=T0))
    await pipe.on_deleted([1])
    assert len(sent) == 2  # only the two signals themselves
    assert conn.execute("SELECT signal_id FROM links WHERE followup_id = 3").fetchone() == (1,)  # still linked

    await pipe.on_message(RawMessage(4, T0, "Move SL to BE", reply_to=2))  # the taken one still alerts
    assert len(sent) == 3 and "breakeven" in sent[-1][0]


async def test_took_it_after_all_alerts_new_updates_but_never_old_ones(pipe, sent, conn):
    from goldsignals.db import set_not_taken

    await pipe.on_message(RawMessage(1, T0, SIG))
    set_not_taken(conn, 1, True, T0)
    await pipe.on_message(RawMessage(2, T0, "Move SL to BE", reply_to=1))
    set_not_taken(conn, 1, False, T0)
    await pipe.on_message(RawMessage(2, T0, "Move SL to BE", reply_to=1))  # a repeat of the muted one
    await pipe.retry_pending()
    assert len(sent) == 1
    await pipe.on_message(RawMessage(3, T0, "Close half now", reply_to=1))
    assert len(sent) == 2


async def test_not_taken_updates_are_left_out_of_the_away_summary(pipe, sent, conn):
    from goldsignals.db import set_not_taken

    await pipe.on_message(RawMessage(1, T0 - timedelta(minutes=50), SIG), alert=False)
    set_not_taken(conn, 1, True, T0)
    pipe.begin_catch_up()
    await pipe.on_message(RawMessage(2, T0 - timedelta(minutes=30), "Move SL to BE", reply_to=1))
    await pipe.end_catch_up()
    assert sent == []


async def test_history_the_rules_couldnt_read_is_read_again_when_they_can(pipe, sent, conn, monkeypatch):
    """After an update adds a rule, stored messages it now reads become signals and updates, without alerts."""
    import goldsignals.pipeline as pipeline
    from goldsignals.db import linked_updates, queue_for_ai, save_parse
    from goldsignals.models import FollowUp, Unreadable

    old = T0 - timedelta(days=3)
    with monkeypatch.context() as m:  # the rules as they were: nothing read
        m.setattr(pipeline, "parse_message", lambda text: Unreadable("no rule matched"))
        await pipe.on_message(RawMessage(1, old, SIG), alert=False)
        await pipe.on_message(RawMessage(2, old + timedelta(minutes=5), "TP1 hit ✅ +30 pips"), alert=False)
        await pipe.on_message(RawMessage(3, old, "buy gold above 2650 maybe"), alert=False)
        await pipe.on_message(RawMessage(4, old, SIG), alert=False)
        await pipe.on_message(RawMessage(5, old, SIG), alert=False)
    save_parse(conn, 4, 0, Unreadable("gemini wasn't sure"), "ai")  # Gemini's reading: left alone
    queue_for_ai(conn, 5, 0, "offline", T0)  # waiting for Gemini: it will be read (and alerted) there

    assert pipe.reread_history() == 2
    assert isinstance(latest_parse(conn, 1), Signal) and isinstance(latest_parse(conn, 2), FollowUp)
    assert [mid for mid, _, _ in linked_updates(conn, 1)] == [2]
    assert all(isinstance(latest_parse(conn, mid), Unreadable) for mid in (3, 4, 5))
    assert sent == [] and pipe.reread_history() == 0
