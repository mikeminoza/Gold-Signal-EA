import asyncio
from types import SimpleNamespace

from conftest import T0, FakeNotifier
from goldsignals.db import latest_parse
from goldsignals.desktop.engine import Engine, practice_post
from goldsignals.models import Signal
from goldsignals.pipeline import Pipeline
from goldsignals.service import read_group

SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"


async def test_practice_post_processes_like_a_group_message(conn, settings, sent):
    pipe = Pipeline(conn, settings, FakeNotifierShim(sent), now=lambda: T0)
    assert await practice_post(pipe, conn, SIG, now=lambda: T0) == "signal"
    assert await practice_post(pipe, conn, "good morning", now=lambda: T0) == "ignored"
    assert isinstance(latest_parse(conn, 1), Signal) and latest_parse(conn, 2) is not None
    assert len(sent) == 1 and "BUY" in sent[0][0]


class FakeNotifierShim(FakeNotifier):
    def __init__(self, sent):
        self.sent = sent


class FakeUserClient:
    def __init__(self, messages):
        self.messages = messages
        self.handlers = []

    def on(self, builder):
        def register(fn):
            self.handlers.append(fn)
            return fn
        return register

    async def iter_messages(self, entity, **kwargs):
        for m in self.messages:
            yield m

    async def download_media(self, message, file=None):
        return None

    async def run_until_disconnected(self):
        return None  # disconnects at once


def fake_msg(mid, text):
    return SimpleNamespace(id=mid, date=T0, message=text, reply_to=None, edit_date=None, photo=None, action=None)


async def test_read_group_catches_up_then_reports(conn, pipe, sent):
    reported = []

    async def on_caught_up(n):
        reported.append(n)

    await read_group(FakeUserClient([fake_msg(1, SIG), fake_msg(2, "hi")]), "grp", conn, pipe, None, on_caught_up)
    assert reported == [2] and len(sent) == 1


def test_engine_reports_status_and_stops():
    statuses = []

    async def fake_serve(engine):
        engine.set_status("reading", group="Gold VIP")
        await asyncio.sleep(0)

    engine = Engine(serve=fake_serve, on_status=statuses.append, keep_alive=False)
    engine.start()
    engine.join(timeout=5)
    assert [s["state"] for s in statuses][:2] == ["connecting", "reading"]
    assert statuses[1]["group"] == "Gold VIP"
    assert engine.status["state"] == "stopped"


def test_engine_reports_errors():
    statuses = []

    async def broken(engine):
        raise SystemExit("Not logged in to Telegram yet.")

    engine = Engine(serve=broken, on_status=statuses.append, keep_alive=False)
    engine.start()
    engine.join(timeout=5)
    assert engine.status == {"state": "error", "detail": "Not logged in to Telegram yet.", "group": None}


async def test_watch_connection_reports_offline_and_back():
    from goldsignals.desktop.engine import watch_connection

    class Stop(Exception):
        pass

    statuses = []
    engine = Engine(serve=None, on_status=statuses.append, keep_alive=False)
    engine.set_status("reading", group="Gold VIP")
    connected = iter([False, False, True])

    class User:
        def is_connected(self):
            return next(connected)

    ticks = iter(range(4))

    async def sleep(_):
        if next(ticks) == 3:
            raise Stop()

    try:
        await watch_connection(User(), engine, "Gold VIP", sleep=sleep)
    except Stop:
        pass
    assert [s["state"] for s in statuses] == ["reading", "offline", "reading"]
    assert statuses[1]["group"] == "Gold VIP"


async def test_read_group_summarises_what_was_missed(conn, pipe, sent):  # M12
    from datetime import timedelta

    old = [SimpleNamespace(id=i, date=T0 - timedelta(minutes=50 - i), message=SIG, reply_to=None, edit_date=None,
                           photo=None, action=None) for i in (1, 2)]
    await read_group(FakeUserClient(old), "grp", conn, pipe, None)
    assert len(sent) == 1 and "While you were away: 2 signals" in sent[0][0]
