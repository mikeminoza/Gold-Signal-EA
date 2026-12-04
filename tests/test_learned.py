"""A group's own signal layout, learned from a few readings: learned.py, and the pipeline using it."""

from datetime import timedelta

from goldsignals import learned
from goldsignals.db import latest_parse, linked_updates, parse_source
from goldsignals.gemini import AiUnavailable
from goldsignals.models import Direction, FollowUp, FollowUpKind, RawMessage, Signal, Unreadable
from goldsignals.pipeline import Pipeline
from goldsignals.reader import parse_message
from tests.conftest import T0


def zone(direction: str, lo: float, hi: float, sl: float, tp1: float, tp2: float) -> str:
    """A layout no rule in reader.py knows."""
    return f"🔥 XAUUSD\n{direction.upper()} ZONE {lo:g} - {hi:g}\nStop {sl:g}\nTarget 1: {tp1:g}\nTarget 2: {tp2:g}\nGood luck!"


def reading(direction: str, lo: float, hi: float, sl: float, tp1: float, tp2: float) -> Signal:
    return Signal(Direction(direction), lo, hi, sl, (tp1, tp2))


A = ("sell", 4200.0, 4205.0, 4215.0, 4190.0, 4180.0)
B = ("buy", 4150.0, 4153.0, 4140.0, 4165.0, 4175.0)
C = ("sell", 4301.5, 4304.0, 4312.0, 4290.0, 4281.0)
D = ("buy", 4010.0, 4012.5, 4001.0, 4022.0, 4030.0)


def test_the_rules_dont_know_this_layout():
    assert isinstance(parse_message(zone(*A)), Unreadable)


def test_three_messages_read_the_same_way_make_a_template_that_reads_the_next():
    templates = learned.learn([(zone(*x), reading(*x)) for x in (A, B, C)])
    assert len(templates) == 1
    assert templates[0].roles == ("entry", "entry", "sl", "-", "tp0", "-", "tp1")  # the 1 and 2 of "Target 1:" are no prices
    known = {t.skeleton: t for t in templates}
    assert learned.read(zone(*D), known) == reading(*D)
    assert learned.read("Gold buy now @ 4180-4185\nSL: 4175", known) is None  # another layout: not this template's
    assert learned.read(zone(*D).replace("Good luck!", "Be careful today"), known) is None  # nor a changed one
    wrong = learned.read(zone("buy", 4010.0, 4012.5, 4020.0, 4022.0, 4030.0), known)  # an SL above a buy
    assert isinstance(wrong, Unreadable) and "SL" in wrong.reason


def test_no_template_from_too_few_or_from_readings_that_disagree():
    assert learned.learn([(zone(*x), reading(*x)) for x in (A, B)]) == []
    swapped = Signal(Direction.SELL, 4301.5, 4304.0, 4312.0, (4281.0, 4290.0))  # this one's TPs the other way round
    assert learned.learn([(zone(*A), reading(*A)), (zone(*B), reading(*B)), (zone(*C), swapped)]) == []
    other = Signal(Direction.BUY, 4200.0, 4205.0, 4215.0, (4190.0, 4180.0))  # a reading that isn't what the message says
    assert learned.learn([(zone(*A), other), (zone(*B), reading(*B)), (zone(*C), reading(*C))]) == []


class FakeAi:
    """Stands in for Gemini: reads the "zone" layout, counts how often it's asked."""

    def __init__(self, fail=False, blind=False):
        self.asked, self.fail, self.blind = [], fail, blind

    def configured(self):
        return True

    async def read(self, text, reply_text=None, examples=()):
        if self.fail:
            raise AiUnavailable("Couldn't reach Gemini: check your internet connection.")
        self.asked.append(text)
        if self.blind:
            return Unreadable("Gemini couldn't tell what this is")
        for x in (A, B, C, D, E, F):
            if text == zone(*x):
                return reading(*x)
        return Unreadable("not a signal")


E = ("sell", 4400.0, 4402.0, 4411.0, 4390.0, 4380.0)
F = ("buy", 4350.0, 4352.0, 4341.0, 4361.0, 4370.0)


async def test_after_three_gemini_readings_the_app_reads_that_layout_itself(conn, settings, notifier):
    ai = FakeAi()
    pipe = Pipeline(conn, settings, notifier, now=lambda: T0, ai=ai)
    for mid, x in enumerate((A, B, C), 1):
        await pipe.on_message(RawMessage(mid, T0, zone(*x)), alert=False)
    assert len(ai.asked) == 3 and [parse_source(conn, m) for m in (1, 2, 3)] == ["ai"] * 3
    assert len(learned.load(conn)) == 1

    result = await pipe.on_message(RawMessage(4, T0, zone(*D)), alert=False)
    assert result == reading(*D) and len(ai.asked) == 3 and parse_source(conn, 4) == "rules"  # no Gemini this time


async def test_a_new_groups_history_is_learned_from_a_few_gemini_readings(conn, settings, notifier):
    ai = FakeAi()
    pipe = Pipeline(conn, settings, notifier, now=lambda: T0, ai=ai)
    old = T0 - timedelta(days=30)
    for mid, x in enumerate((A, B, C, D, E, F), 1):  # history: too old to ask Gemini about one by one
        await pipe.on_message(RawMessage(mid * 10, old + timedelta(days=mid), zone(*x)), alert=False)
    await pipe.on_message(RawMessage(11, old + timedelta(days=1, minutes=5), "Close now"), alert=False)
    assert ai.asked == [] and all(isinstance(latest_parse(conn, m * 10), Unreadable) for m in range(1, 7))
    assert isinstance(latest_parse(conn, 11), FollowUp) and linked_updates(conn, 10) == []  # its signal wasn't read

    read = await pipe.learn_format()
    assert len(ai.asked) == 3 and read == 3  # the three newest were asked about, the template read the other three
    assert [latest_parse(conn, m * 10) for m in range(1, 7)] == [reading(*x) for x in (A, B, C, D, E, F)]
    assert [f.kinds for _, _, f in linked_updates(conn, 10)] == [(FollowUpKind.CLOSE,)]  # the update found its signal

    assert await pipe.learn_format() == 0 and len(ai.asked) == 3  # nothing left to ask


async def test_a_layout_gemini_cant_read_is_asked_about_once_and_an_outage_tries_again_later(conn, settings, notifier):
    old = T0 - timedelta(days=30)
    ai = FakeAi(fail=True)
    pipe = Pipeline(conn, settings, notifier, now=lambda: T0, ai=ai)
    for mid, x in enumerate((A, B, C, D), 1):
        await pipe.on_message(RawMessage(mid, old + timedelta(days=mid), zone(*x)), alert=False)
    assert await pipe.learn_format() == 0 and learned.tried(conn) == set()  # Gemini was down: nothing decided

    ai.fail, ai.blind = False, True
    assert await pipe.learn_format() == 0 and len(ai.asked) == 3 and len(learned.tried(conn)) == 1
    assert await pipe.learn_format() == 0 and len(ai.asked) == 3  # not asked again
    assert learned.load(conn) == {}

    assert await Pipeline(conn, settings, notifier, now=lambda: T0, ai=None).learn_format() == 0  # no Gemini: nothing
