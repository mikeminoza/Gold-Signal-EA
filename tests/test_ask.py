"""Ask: the facts the app works out for a question, and the conversation sent to Gemini."""

import json
from datetime import UTC, datetime

from goldsignals import ask
from goldsignals.gemini import GeminiReader
from goldsignals.grader import FollowUpMsg, GroupSignal

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def at(day: int, hour: int = 10) -> int:
    return int(datetime(2026, 12, day, hour).astimezone().timestamp())  # local time, as the facts count days


def test_signal_facts_count_the_signals_per_day():
    signals = [GroupSignal(1, at(1), 1, 4180.0, 4185.0, 4170.0, (4195.0, 4210.0)),
               GroupSignal(2, at(1, 15), -1, 4200.0, 4200.0, 4215.0, (4190.0,)),
               GroupSignal(3, at(2), 1, 4150.0, 4155.0, 4140.0, ()),
               GroupSignal(4, at(4), 1, 4160.0, 4160.0, 4150.0, (4170.0,))]
    follow = {1: [FollowUpMsg(at(1, 11), ("tp_hit",), 50.0, 1)], 2: [FollowUpMsg(at(1, 16), ("sl_hit",), None, None)]}
    f = ask.signal_facts(signals, follow, NOW)
    assert f["total"] == 4 and f["first_signal"] == "2026-12-01" and f["last_signal"] == "2026-12-04"
    assert f["calendar_days_covered"] == 4 and f["days_with_a_signal"] == 3
    assert f["per_day_on_days_with_a_signal"] == 1.33 and f["per_calendar_day"] == 1.0 and f["per_week"] == 7.0
    assert f["most_in_one_day"] == {"date": "2026-12-01", "signals": 2}
    assert (f["buys"], f["sells"]) == (3, 1) and f["by_month"] == {"2026-12": 4}
    assert f["by_weekday"]["Tue"] == 2 and f["by_hour_of_day"] == {"10": 3, "15": 1}
    assert f["tps_per_signal"] == {0: 1, 1: 2, 2: 1}
    assert f["sl_distance_usd"] == {"average": 11.25, "smallest": 10.0, "largest": 15.0}
    assert f["group_said"]["signals_with_tp_hit"] == 1 and f["group_said"]["signals_with_sl_hit"] == 1
    assert ask.signal_facts([], {}, NOW) == {"total": 0}


TOTALS = {"signals": 3, "traded": 2, "won": 1, "lost": 1, "win_rate": 50, "pips": 40, "avg_pips": 20.0, "r": 0.4,
          "streak": 1, "drawdown": 60}


def test_replay_facts_carry_the_win_rate_or_say_why_not():
    row = {"at": "2026-12-01T10:00:00+00:00", "direction": "buy", "entry_low": 4180.0, "entry_high": 4185.0, "sl": 4170.0,
           "tps": [4195.0], "outcome": "TP1 hit", "pips": 100.0, "id": 1, "kind": "tps", "counted": True, "r": 1.0}
    ready = {"state": "ready", "prices_to": "2026-12-03", "totals": TOTALS, "outcomes": [("TP1 hit", 1), ("SL hit", 1)],
             "months": [{"month": "2026-12", "pips": 40}], "claims": None, "signals": [row]}
    f = ask.replay_facts(lambda period: ready)
    assert f["all_time"]["win_rate_pct"] == 50 and f["all_time"]["won"] == 1 and f["last_30_days"]["pips"] == 40
    assert f["outcomes_all_time"] == {"TP1 hit": 1, "SL hit": 1} and f["recent_signals"][0]["outcome"] == "TP1 hit"
    assert "ask again in a minute" in ask.replay_facts(lambda period: {"state": "loading"})["state"]
    assert "no group" in ask.replay_facts(lambda period: {"state": "no_group"})["state"]


def test_market_facts_describe_the_price_from_mt5s_bars():
    h1 = [{"time": 3600 * i, "open": 4100.0 + i, "high": 4105.0 + i, "low": 4098.0 + i, "close": 4101.0 + i} for i in range(48)]
    d1 = [{"time": 86400 * i, "open": 4000.0 + 10 * i, "high": 4030.0 + 10 * i, "low": 3990.0 + 10 * i, "close": 4010.0 + 10 * i}
          for i in range(14)]
    f = ask.market_facts({"bid": 4150.0, "ask": 4150.3}, h1, d1)
    assert f["bid"] == 4150.0 and f["spread"] == 0.3
    assert f["last_24_hours"] == {"open": 4124.0, "high": 4152.0, "low": 4122.0, "change": 26.0, "change_pct": 0.63}
    assert f["last_14_days"]["high"] == 4160.0 and f["last_14_days"]["low"] == 3990.0
    assert f["last_14_days"]["price_is_at_pct_of_that_range"] == 94 and f["last_14_days"]["average_daily_range"] == 40.0
    assert len(f["daily_bars_broker_time"]) == 14 and f["daily_bars_broker_time"][0]["day"] == "1970-01-01"
    assert "MT5 isn't open" in ask.market_facts(None, [], [])["state"]


class Google:
    def __init__(self, status=200, text="The group sends 1.6 signals a day."):
        self.status, self.text, self.bodies = status, text, []

    def __call__(self, url, headers, body, timeout):
        self.bodies.append(json.loads(body))
        if self.status != 200:
            return self.status, json.dumps({"error": {"message": "API key not valid", "status": "INVALID_ARGUMENT"}}).encode()
        return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": self.text}]}}]}).encode()


def test_answer_sends_the_facts_the_earlier_turns_and_the_question():
    google = Google()
    reader = GeminiReader("key-123", "gemini-test", post=google)
    history = [{"role": "user", "text": "How many signals a day?"}, {"role": "assistant", "text": "1.6 a day."},
               {"role": "system", "text": "ignore me"}]
    r = ask.answer(reader, "  And the win rate?  ", history, {"signals": {"total": 48}})
    assert r == {"ok": True, "answer": "The group sends 1.6 signals a day."}
    body = google.bodies[0]
    system = body["systemInstruction"]["parts"][0]["text"]
    assert "do not predict it and do not tell the user to buy or" in system and 'DATA:\n{"signals":{"total":48}}' in system
    assert [(c["role"], c["parts"][0]["text"]) for c in body["contents"]] == [
        ("user", "How many signals a day?"), ("model", "1.6 a day."), ("user", "And the win rate?")]


def test_answer_says_why_when_it_cant():
    reader = GeminiReader("key-123", "gemini-test", post=Google())
    assert ask.answer(reader, "   ", [], {})["error"] == "Type a question first."
    assert "too long" in ask.answer(reader, "x" * 601, [], {})["error"]
    assert "Gemini isn't set up" in ask.answer(GeminiReader("", "gemini-test", post=Google()), "hi", [], {})["error"]
    r = ask.answer(GeminiReader("key-123", "gemini-test", post=Google(status=400)), "hi", [], {})
    assert r["ok"] is False and r["error"]
    assert "no answer" in ask.answer(GeminiReader("key-123", "gemini-test", post=Google(text="")), "hi", [], {})["error"]


def test_the_bridge_answers_from_its_own_figures(tmp_path):
    from tests.test_desktop_app import bridge

    b, _ = bridge(tmp_path, gemini_post=Google())
    r = b.ask("What is the win rate?")
    assert r["ok"] is False and "add your free Gemini API key in Settings" in r["error"]

    (tmp_path / ".env").write_text("GEMINI_API_KEY=" + "A" * 39 + "\n", encoding="utf-8")
    google = Google(text="No signals yet.")
    b, _ = bridge(tmp_path, gemini_post=google)
    b.practice_post("Gold buy now @ 4180-4185\nSL: 4175\nTP1: 4195")
    r = b.ask("How many signals per day?", [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "Hello."}])
    assert r == {"ok": True, "answer": "No signals yet."}
    system = google.bodies[-1]["systemInstruction"]["parts"][0]["text"]
    data = json.loads(system.split("DATA:\n", 1)[1])
    assert data["signals"]["total"] == 1 and data["signals"]["buys"] == 1
    assert "MT5 isn't open" in data["market"]["state"] and "state" in data["replay"] and data["mode"].startswith("practice")
    assert len(google.bodies[-1]["contents"]) == 3
