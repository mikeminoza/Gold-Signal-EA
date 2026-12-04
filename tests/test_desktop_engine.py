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


async def test_live_serve_reads_several_groups_on_one_connection(tmp_path, settings, monkeypatch):
    """Each group into its own database, each with its own notifier and status; a group you left doesn't stop the rest."""
    from dataclasses import replace

    from goldsignals.db import connect
    from goldsignals.desktop import engine as engine_module
    from goldsignals.desktop.engine import live_serve

    posts = {-1001: [fake_msg(1, SIG)], -1002: [fake_msg(1, "hello"), fake_msg(2, SIG.replace("buy", "sell").replace("2640", "2655"))]}

    class ManyGroups(FakeUserClient):
        def __init__(self):
            super().__init__([])
            self.disconnected = False

        async def get_entity(self, group):
            if group not in posts:
                raise ValueError("Cannot find any entity")
            return SimpleNamespace(id=group, title=f"Group {abs(group) - 1000}")

        async def iter_messages(self, entity, **kw):
            for m in posts[entity.id]:
                yield m

        async def get_messages(self, entity, **kw):
            return []

        def is_connected(self):
            return True

        async def disconnect(self):
            self.disconnected = True

    user = ManyGroups()

    async def connected(_settings, keep_retrying=False):
        return user

    monkeypatch.setattr(engine_module, "connected_user", connected)
    sent, made = {}, []

    def notifier_for(conn, group):
        made.append(group)
        return FakeNotifierShim(sent.setdefault(group, []))

    todo = [(g, tmp_path / f"gold-{g.lstrip('-')}.db") for g in ("-1001", "-1002", "-1003")]
    engine = Engine(serve=None, keep_alive=False)
    serve = live_serve(replace(settings, data_dir=tmp_path), notifier_for, settings_db=tmp_path / "app.db", groups=todo)
    await serve(engine)

    assert made == ["-1001", "-1002"] and user.disconnected
    assert engine.group_status["-1001"] == {"state": "reading", "detail": "", "group": "Group 1"}
    assert engine.group_status["-1002"]["state"] == "reading" and engine.group_status["-1003"]["state"] == "error"
    assert engine.status == {"state": "reading", "detail": "", "group": "Group 1"}  # the first group is the main one
    one, two = connect(todo[0][1]), connect(todo[1][1])
    assert isinstance(latest_parse(one, 1), Signal) and latest_parse(one, 2) is None
    assert isinstance(latest_parse(two, 2), Signal) and not isinstance(latest_parse(two, 1), Signal)
    assert not todo[2][1].exists()
