"""Gemini reads what the rules can't: the reader itself (with a stand-in for Google's API), the pipeline sending
unclear messages to it and retrying them, and the app's Messages (fix by hand, examples, Ask Gemini)."""

import json
from datetime import timedelta

import pytest

from conftest import T0
from goldsignals.db import (
    ai_waiting,
    example_readings,
    is_queued,
    latest_parse,
    parse_source,
    set_example,
)
from goldsignals.desktop.api import DesktopApi
from goldsignals.gemini import AiUnavailable, GeminiReader, reading_from_answer, to_answer
from goldsignals.models import Direction, FollowUp, FollowUpKind, Ignored, RawMessage, Signal, Unreadable
from goldsignals.pipeline import Pipeline

SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"
ODD = "Nick says: grab the buy at 2645 to 2650, stop at 2640, targets open 🚀"  # the rules can't read it
BUY = Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True)


def answer(**fields):
    base = {"kind": "not_trade", "direction": "none", "order": "none", "entry_low": None, "entry_high": None,
            "sl": None, "tps": [], "tp_open": False, "update_kinds": [], "new_sl": None, "to_breakeven": False,
            "tp_index": None, "pips": None, "why": "test"}
    return {**base, **fields}


BUY_ANSWER = answer(kind="signal", direction="buy", order="market", entry_low=2645, entry_high=2650, sl=2640, tp_open=True)


class FakeGoogle:
    """Stands in for Gemini's API: answers in turn from `replies` ((status, body dict or JSON-able answer)), records
    every request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, url, headers, body, timeout):
        self.requests.append((url, headers, json.loads(body)))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        status, content = reply
        if status == 200:
            content = {"candidates": [{"content": {"parts": [{"text": json.dumps(content)}]}}]}
        return status, json.dumps(content).encode()

    def prompt(self, i=-1):
        return self.requests[i][2]["contents"][0]["parts"][0]["text"]


def ok(a=BUY_ANSWER):
    return (200, a)


def error(status, message, reason=""):
    return (status, {"error": {"code": status, "message": message, "status": "X",
                               "details": [{"reason": reason}] if reason else []}})


def reader(google, key="test-key"):
    return GeminiReader(key, "gemini-test", post=google)


# --- readings ----------------------------------------------------------------------------------------

def test_answers_become_readings():
    assert reading_from_answer(BUY_ANSWER) == BUY
    assert reading_from_answer(answer(kind="not_trade")) == Ignored()
    sell = reading_from_answer(answer(kind="signal", direction="sell", order="limit", entry_low=2660, entry_high=2655,
                                      sl=2675, tps=[2640, "2630"]))
    assert sell == Signal(Direction.SELL, 2655.0, 2660.0, 2675.0, (2640.0, 2630.0), False, market=False)
    single = reading_from_answer(answer(kind="signal", direction="buy", entry_low=None, entry_high=2650, sl=2640))
    assert (single.entry_low, single.entry_high) == (2650.0, 2650.0)
    be = reading_from_answer(answer(kind="update", update_kinds=["move_sl", "tp_hit", "move_sl"], to_breakeven=True, tp_index=1, pips=50))
    assert be == FollowUp((FollowUpKind.MOVE_SL, FollowUpKind.TP_HIT), to_breakeven=True, pips=50.0, tp_index=1)


@pytest.mark.parametrize("fields, problem", [
    (dict(kind="signal", direction="none", entry_low=2645, sl=2640), "it doesn't say buy or sell"),
    (dict(kind="signal", direction="buy", entry_low=2645), "it has no SL"),
    (dict(kind="signal", direction="buy", sl=2640), "it has no entry price"),
    (dict(kind="signal", direction="buy", entry_low=2645, sl=2655), "SL is not below the entry for a buy"),
    (dict(kind="signal", direction="buy", entry_low=2645, sl=2640, tps=[2600]), "TP 2600 is on the wrong side of the entry"),
    (dict(kind="update", update_kinds=[]), "it doesn't say what to do"),
    (dict(kind="update", update_kinds=["move_sl"]), "it moves the SL but doesn't say where to"),
    (dict(kind="maybe"), "Gemini's answer couldn't be understood"),
])
def test_readings_that_dont_add_up(fields, problem):
    assert reading_from_answer(answer(**fields)) == problem


def test_readings_round_trip_through_the_answer_shape():
    update = FollowUp((FollowUpKind.MOVE_SL,), new_sl=2648.0)
    for reading in (BUY, update, Ignored()):
        assert reading_from_answer(to_answer(reading)) == reading


# --- the API call ------------------------------------------------------------------------------------

def test_asks_with_the_key_schema_reply_and_examples():
    google = FakeGoogle(ok())
    result = reader(google).read_now(ODD, reply_text="Gold sell 2700", examples=[("gold up 2645-50 sl 2640", BUY)])
    assert result == BUY
    url, headers, body = google.requests[0]
    assert url.endswith("/models/gemini-test:generateContent") and headers["x-goog-api-key"] == "test-key"
    assert body["generationConfig"]["responseFormat"]["text"]["schema"]["required"][0] == "kind"
    prompt = google.prompt()
    assert prompt.index("gold up 2645-50 sl 2640") < prompt.index("Gold sell 2700") < prompt.index(ODD)


def test_a_reading_that_doesnt_add_up_is_unreadable():
    google = FakeGoogle(ok(answer(kind="signal", direction="buy", entry_low=2645, sl=2655)))
    assert reader(google).read_now(ODD) == Unreadable("Gemini read a signal, but SL is not below the entry for a buy")


def test_garbled_answer_is_unreadable():
    google = FakeGoogle((200, {"candidates": []}))
    assert reader(google).read_now(ODD) == Unreadable("Gemini read it, but Gemini's answer couldn't be understood")


@pytest.mark.parametrize("reply, says", [
    (error(400, "API key not valid. Please pass a valid API key.", "API_KEY_INVALID"), "rejected the API key"),
    (error(429, "Resource has been exhausted"), "limit is used up"),
    (error(404, "models/gemini-test is not found"), "no model called gemini-test"),
    (error(503, "overloaded"), "having trouble"),
    (OSError("timed out"), "check your internet"),
])
def test_failures_say_why(reply, says):
    with pytest.raises(AiUnavailable, match=says):
        reader(FakeGoogle(reply)).read_now(ODD)


def test_no_key_means_not_set_up():
    google = FakeGoogle(ok())
    with pytest.raises(AiUnavailable, match="isn't set up"):
        reader(google, key="").read_now(ODD)
    assert google.requests == []


def test_falls_back_to_the_older_json_setting():
    google = FakeGoogle(error(400, 'Invalid JSON payload received. Unknown name "responseFormat"'), ok())
    assert reader(google).read_now(ODD) == BUY
    assert "responseJsonSchema" in google.requests[1][2]["generationConfig"]


def test_key_is_read_from_env_when_it_changes(tmp_path):
    from goldsignals.gemini import env_key

    env = tmp_path / ".env"
    key = env_key(env)
    assert key() == ""
    env.write_text("TG_API_ID=1\nGEMINI_API_KEY=abc\n", encoding="utf-8")
    assert key() == "abc"
    env.write_text("GEMINI_API_KEY=abcdef\n", encoding="utf-8")
    assert key() == "abcdef"


# --- the pipeline ------------------------------------------------------------------------------------

@pytest.fixture
def google():
    return FakeGoogle(ok())


@pytest.fixture
def gpipe(conn, settings, notifier, google):
    return Pipeline(conn, settings, notifier, now=lambda: T0, ai=reader(google))


async def test_rules_first_gemini_only_for_what_they_cant_read(gpipe, google, sent, conn):
    await gpipe.on_message(RawMessage(1, T0, SIG))
    assert google.requests == [] and parse_source(conn, 1) == "rules"
    await gpipe.on_message(RawMessage(2, T0, ODD))
    assert latest_parse(conn, 2) == BUY and parse_source(conn, 2) == "ai" and not is_queued(conn, 2)
    assert len(sent) == 2 and "BUY" in sent[1][0]


async def test_old_history_isnt_sent_to_gemini(gpipe, google, sent, conn):
    await gpipe.on_message(RawMessage(2, T0 - timedelta(hours=13), ODD))
    assert google.requests == [] and isinstance(latest_parse(conn, 2), Unreadable) and not is_queued(conn, 2)


async def test_gemini_reading_that_doesnt_add_up_asks_for_a_look(gpipe, google, sent, conn):
    google.replies = [ok(answer(kind="signal", direction="buy", entry_low=2645, sl=2655))]
    await gpipe.on_message(RawMessage(2, T0, ODD))
    assert "needs a look" in sent[0][0] and "SL is not below the entry" in sent[0][0]
    a = api(conn, gpipe)
    assert a.state()["gemini"]["to_check"] == 1 and [m["id"] for m in a.messages(kind="check")["items"]] == [2]


async def test_gemini_says_not_a_trade_quietly(gpipe, google, sent, conn):
    google.replies = [ok(answer(kind="not_trade"))]
    await gpipe.on_message(RawMessage(2, T0, "Who wants a BIG REWARD buy today? 2650 soon"))
    assert sent == [] and latest_parse(conn, 2) == Ignored()


async def test_waits_while_gemini_is_down_then_alerts_late(conn, settings, notifier, sent):
    google = FakeGoogle(error(429, "exhausted"))
    now = [T0]
    pipe = Pipeline(conn, settings, notifier, now=lambda: now[0], ai=reader(google))
    await pipe.on_message(RawMessage(2, T0, ODD))
    await pipe.on_message(RawMessage(3, T0, ODD.replace("2640", "2641")))
    assert is_queued(conn, 2) and is_queued(conn, 3) and ai_waiting(conn)[0] == 2
    assert len(sent) == 1 and "waiting for Gemini" in sent[0][0]  # one notice for both

    now[0] = T0 + timedelta(minutes=9)
    assert await pipe.retry_ai() == 0  # still down: stops at the first one
    google.replies = [ok()]
    assert await pipe.retry_ai() == 2
    assert not is_queued(conn, 2) and latest_parse(conn, 2) == BUY and parse_source(conn, 2) == "ai"
    assert "Late" in sent[1][0] and len(sent) == 3


async def test_not_set_up_waits_and_retry_does_nothing(pipe, sent, conn):
    await pipe.on_message(RawMessage(2, T0, ODD))
    assert is_queued(conn, 2) and await pipe.retry_ai() == 0


async def test_an_edit_replaces_what_was_waiting(conn, settings, notifier, sent):
    google = FakeGoogle(error(503, "busy"))
    pipe = Pipeline(conn, settings, notifier, now=lambda: T0, ai=reader(google))
    await pipe.on_message(RawMessage(2, T0, ODD))
    await pipe.on_edit(RawMessage(2, T0, SIG, edit_date=T0 + timedelta(minutes=1)))  # now the rules can read it
    assert not is_queued(conn, 2) and latest_parse(conn, 2) == BUY


async def test_examples_go_along(gpipe, google, conn):
    await gpipe.on_message(RawMessage(1, T0, SIG))
    set_example(conn, 1, True, T0)
    await gpipe.on_message(RawMessage(2, T0, ODD))
    assert "checked by the user" in google.prompt() and SIG.splitlines()[0] in google.prompt()


async def test_a_reply_goes_along_for_context(gpipe, google, conn):
    google.replies = [ok(answer(kind="update", update_kinds=["close"]))]
    await gpipe.on_message(RawMessage(1, T0, SIG))
    await gpipe.on_message(RawMessage(2, T0 + timedelta(minutes=5), "secure the profit on this buy now", reply_to=1))
    assert "reply to this earlier message" in google.prompt() and isinstance(latest_parse(conn, 2), FollowUp)


# --- the app's Messages ------------------------------------------------------------------------------

def api(conn, pipe=None, google=None):
    ai = reader(google) if google is not None else (pipe.ai if pipe is not None else None)
    return DesktopApi(conn, pipe.settings if pipe else None, now=lambda: T0, ai=ai)


async def test_messages_list_filters_and_search(conn, pipe):
    await pipe.on_message(RawMessage(1, T0, SIG), alert=False)
    await pipe.on_message(RawMessage(2, T0 + timedelta(minutes=1), ODD), alert=False)
    await pipe.on_message(RawMessage(3, T0 + timedelta(minutes=2), "Good morning 100%_sure"), alert=False)
    a = api(conn, pipe)
    items = a.messages()["items"]
    assert [m["id"] for m in items] == [3, 2, 1]
    assert items[2]["summary"] == "BUY 2645.00–2650.00 · SL 2640.00" and items[2]["source"] == "rules"
    assert items[1]["waiting"] and items[1]["kind"] == "unreadable"
    assert [m["id"] for m in a.messages(kind="signal")["items"]] == [1]
    assert [m["id"] for m in a.messages(kind="waiting")["items"]] == [2]
    assert [m["id"] for m in a.messages(query="nick")["items"]] == [2]
    assert [m["id"] for m in a.messages(query="100%_")["items"]] == [3]  # % and _ are plain text
    page = a.messages(limit=2)
    assert page["more"] and [m["id"] for m in a.messages(before_id=page["items"][-1]["id"])["items"]] == [1]


async def test_fix_a_reading_by_hand(conn, pipe):
    await pipe.on_message(RawMessage(2, T0, ODD), alert=False)
    a = api(conn, pipe)
    assert a.save_reading(2, answer(kind="signal", direction="buy", entry_low=2645, sl=2655)) == {
        "ok": False, "error": "SL is not below the entry for a buy."}
    r = a.save_reading(2, BUY_ANSWER)
    assert r["ok"] and r["message"]["source"] == "manual" and r["message"]["in_list"]
    assert not is_queued(conn, 2) and [s["id"] for s in a.state()["signals"]] == [2]
    assert a.signal_detail(2)["source"] == "manual"


async def test_fixed_update_links_to_its_signal(conn, pipe):
    await pipe.on_message(RawMessage(1, T0, SIG), alert=False)
    await pipe.on_message(RawMessage(2, T0 + timedelta(minutes=3), "boss says lock it at 2648", reply_to=1), alert=False)
    a = api(conn, pipe)
    assert a.save_reading(2, answer(kind="update", update_kinds=["move_sl"], new_sl=2648))["ok"]
    assert a.signal_detail(1)["current_sl"] == {"value": 2648.0, "breakeven": False}


async def test_examples_need_a_reading(conn, pipe):
    await pipe.on_message(RawMessage(1, T0, SIG), alert=False)
    await pipe.on_message(RawMessage(2, T0, ODD), alert=False)
    a = api(conn, pipe)
    assert a.set_example(2, True)["ok"] is False  # still waiting: no reading yet
    assert a.set_example(1, True) == {"ok": True, "example": True}
    assert a.message_detail(1)["example"] and example_readings(conn) == [(SIG, BUY)]
    assert [m["id"] for m in a.messages(kind="example")["items"]] == [1]


async def test_ask_gemini_from_messages(conn, pipe):
    await pipe.on_message(RawMessage(2, T0 - timedelta(days=3), ODD), alert=False)  # old history: never asked
    assert api(conn, pipe).ask_ai(2) == {"ok": False, "error": "Gemini isn't set up: add your Gemini API key in Settings."}
    google = FakeGoogle(ok())
    r = api(conn, pipe, google).ask_ai(2)
    assert r["ok"] and r["message"]["source"] == "ai" and r["message"]["summary"].startswith("BUY")
    assert api(conn, pipe, FakeGoogle(error(429, "x"))).ask_ai(2)["error"].startswith("Gemini's limit")


# --- the key, from Settings --------------------------------------------------------------------------

def test_saving_a_key_tests_it_first(tmp_path):
    from test_desktop_app import bridge

    b, _ = bridge(tmp_path, gemini_post=FakeGoogle(error(400, "API key not valid", "API_KEY_INVALID")))
    assert b.save_gemini_key("short")["ok"] is False
    r = b.save_gemini_key("A" * 39)
    assert r == {"ok": False, "error": "Gemini rejected the API key."}
    assert "GEMINI_API_KEY" not in ((tmp_path / ".env").read_text("utf-8") if (tmp_path / ".env").exists() else "")

    b, _ = bridge(tmp_path, gemini_post=FakeGoogle(ok({**BUY_ANSWER, "entry_low": 4180, "entry_high": 4185, "sl": 4175})))
    assert b.save_gemini_key("A" * 39) == {"ok": True, "note": "Saved. Gemini works: it read a sample signal correctly."}
    assert "GEMINI_API_KEY=" + "A" * 39 in (tmp_path / ".env").read_text("utf-8")
    assert b.state()["gemini"]["configured"] is True and b.state()["guide"]["gemini_ready"] is True
    b.remove_gemini_key()
    assert b.state()["gemini"]["configured"] is False


def test_a_key_that_cant_be_tested_now_is_saved_with_a_warning(tmp_path):
    from test_desktop_app import bridge

    b, _ = bridge(tmp_path, gemini_post=FakeGoogle(OSError("offline")))
    r = b.save_gemini_key("B" * 39)
    assert r["ok"] and "couldn't be tested" in r["note"]


def test_a_key_in_googles_newer_format_with_a_dot_is_saved(tmp_path):
    from test_desktop_app import bridge

    key = "AQ." + "Ab8RN6" * 8
    b, _ = bridge(tmp_path, gemini_post=FakeGoogle(ok()))
    assert b.save_gemini_key(key)["ok"] is True
    assert "GEMINI_API_KEY=" + key in (tmp_path / ".env").read_text("utf-8")


def test_clicking_a_needs_a_look_toast_opens_that_message(tmp_path):
    from test_desktop_app import bridge

    b, _ = bridge(tmp_path)
    b._clicked("chk:7")
    s = b.state()
    assert s["show_message"] == 7 and b.state()["show_message"] is None  # once
    b._clicked("aiwait:2026-11-30T08:00:00+00:00")
    assert b.state()["show_message"] == 0


# --- a price Gemini gives must be written in the message: nothing it made up is ever traded ---------------

def test_a_gemini_signal_with_a_price_that_isnt_in_the_message_is_not_a_signal():
    text = "Gold buying zone 4180 to 4185, stop 4175, target 4195"
    answer = {**BUY_ANSWER, "entry_low": 4180, "entry_high": 4185, "sl": 4175, "tps": [4195], "tp_open": False}
    assert isinstance(reader(FakeGoogle(ok(answer))).read_now(text), Signal)
    for wrong in ({"sl": 4170}, {"entry_high": 4186}, {"tps": [4195, 4205]}):
        r = reader(FakeGoogle(ok({**answer, **wrong}))).read_now(text)
        assert isinstance(r, Unreadable) and "isn't written in the message" in r.reason, wrong
    # however the group writes its numbers
    assert isinstance(reader(FakeGoogle(ok(answer))).read_now("𝐆𝐨𝐥𝐝 buying zone 4,180 - 4,185.00 / stop 4175 / target 4195"), Signal)


def test_a_gemini_update_with_a_new_sl_that_isnt_in_the_message_needs_a_look():
    answer = {"kind": "update", "update_kinds": ["move_sl"], "new_sl": 4182, "to_breakeven": False}
    assert isinstance(reader(FakeGoogle(ok(answer))).read_now("shift the stop up to 4182 guys"), FollowUp)
    r = reader(FakeGoogle(ok(answer))).read_now("shift the stop up a bit guys")
    assert isinstance(r, Unreadable) and "4182 isn't written in the message" in r.reason
