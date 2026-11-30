import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

from conftest import T0
import pytest

from goldsignals.collector import backfill, register_live, to_raw
from goldsignals.db import last_message_id, save_message
from goldsignals.models import RawMessage

SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"


def fake_msg(mid, text, photo=None, reply_to=None, date=T0, action=None):
    return SimpleNamespace(
        id=mid,
        date=date,
        message=text,
        reply_to=SimpleNamespace(reply_to_msg_id=reply_to) if reply_to else None,
        edit_date=None,
        photo=photo,
        action=action,
    )


class FakeClient:
    def __init__(self, messages):
        self.messages = messages
        self.iter_kwargs = None
        self.downloads = []

    async def iter_messages(self, entity, **kwargs):
        self.iter_kwargs = kwargs
        for m in self.messages:
            yield m

    async def download_media(self, message, file=None):
        self.downloads.append(file)
        return file


def test_to_raw_reads_reply_photo_and_utc():
    naive = datetime(2026, 11, 30, 8, 0)
    raw = to_raw(fake_msg(5, SIG, photo=object(), reply_to=3, date=naive), captured_live=True)
    assert raw == RawMessage(5, datetime(2026, 11, 30, 8, 0, tzinfo=UTC), SIG, 3, None, True, False, True)
    assert raw.date.tzinfo is not None


def test_to_raw_service_message():
    msg = SimpleNamespace(id=6, date=T0, action=object(), reply_to=None, edit_date=None)  # no .message / .photo
    raw = to_raw(msg, captured_live=False)
    assert raw.is_service is True and raw.text == ""


async def test_backfill_resumes_from_last_saved_id(conn, pipe):
    await backfill(FakeClient([fake_msg(41, "old")]), "grp", conn, pipe, photos_dir=None)
    client = FakeClient([fake_msg(42, SIG), fake_msg(43, "hello")])
    assert await backfill(client, "grp", conn, pipe, photos_dir=None) == 2
    assert client.iter_kwargs == {"reverse": True, "min_id": 41}
    assert last_message_id(conn) == 43


async def test_backfill_starts_from_zero_on_empty_db(conn, pipe):
    client = FakeClient([])
    await backfill(client, "grp", conn, pipe, photos_dir=None)
    assert client.iter_kwargs == {"reverse": True, "min_id": 0}


async def test_backfill_downloads_photos(conn, pipe, tmp_path):
    client = FakeClient([fake_msg(42, "chart", photo=object()), fake_msg(43, "no photo")])
    await backfill(client, "grp", conn, pipe, photos_dir=tmp_path)
    assert client.downloads == [str(tmp_path / "42.jpg")]


async def test_backfill_does_not_alert_by_default(conn, pipe, sent):
    await backfill(FakeClient([fake_msg(42, SIG)]), "grp", conn, pipe, photos_dir=None)
    assert sent == []


class InterruptedClient(FakeClient):
    """Yields messages, lets a live message land midway, then loses the connection."""

    def __init__(self, messages, live_at, live_message, pipe, fail_at):
        super().__init__(messages)
        self.live_at, self.live_message, self.pipe, self.fail_at = live_at, live_message, pipe, fail_at

    async def iter_messages(self, entity, **kwargs):
        self.iter_kwargs = kwargs
        for m in self.messages:
            if m.id == self.fail_at:
                raise ConnectionError("connection lost")
            if m.id == self.live_at:
                await self.pipe.on_message(self.live_message)  # the live handler stores a newer message
            yield m


async def test_interrupted_catchup_does_not_leave_a_hole(conn, pipe):  # C1
    await backfill(FakeClient([fake_msg(i, "m") for i in range(1, 101)]), "grp", conn, pipe, photos_dir=None)
    client = InterruptedClient(
        [fake_msg(i, "m") for i in range(101, 301)],
        live_at=150, live_message=RawMessage(301, T0, SIG, captured_live=True), pipe=pipe, fail_at=200,
    )
    with pytest.raises(ConnectionError):
        await backfill(client, "grp", conn, pipe, photos_dir=None)
    again = FakeClient([])
    await backfill(again, "grp", conn, pipe, photos_dir=None)
    assert again.iter_kwargs["min_id"] == 199  # resumes at the gap, not above the live message


async def test_backfill_keeps_going_after_one_bad_message(conn, settings):
    class Boom:
        calls = 0

        async def on_message(self, msg, alert=False):
            Boom.calls += 1
            if msg.id == 2:
                raise ValueError("bad message")

    count = await backfill(FakeClient([fake_msg(1, "a"), fake_msg(2, "b"), fake_msg(3, "c")]), "grp", conn, Boom(), None)
    assert count == 3 and Boom.calls == 3


class FakeLiveClient:
    def __init__(self, gate):
        self.handlers = []
        self.gate = gate
        self.downloaded = False

    def on(self, builder):
        def register(fn):
            self.handlers.append(fn)
            return fn
        return register

    async def download_media(self, message, file=None):
        await self.gate.wait()  # a slow / stuck photo download
        self.downloaded = True


async def test_live_alert_is_sent_before_photo_download(pipe, sent, tmp_path):  # I6
    client = FakeLiveClient(asyncio.Event())
    register_live(client, "grp", pipe, photos_dir=tmp_path)
    on_new = client.handlers[0]
    task = asyncio.create_task(on_new(SimpleNamespace(message=fake_msg(9, SIG, photo=object()))))
    for _ in range(5):
        await asyncio.sleep(0)
    assert len(sent) == 1 and "BUY" in sent[0][0] and client.downloaded is False
    client.gate.set()
    await task
    assert client.downloaded is True


async def test_backfill_reports_progress(conn, pipe):
    seen = []
    await backfill(FakeClient([fake_msg(i, "m") for i in range(1, 451)]), "grp", conn, pipe, None, on_progress=seen.append)
    assert seen == [200, 400]


async def test_first_catch_up_skips_history_photos(conn, pipe, tmp_path):  # review I6
    from goldsignals.service import read_group

    class Client(FakeClient):
        def on(self, builder):
            return lambda fn: fn

        async def run_until_disconnected(self):
            return None

    first = Client([fake_msg(1, "chart", photo=object())])
    await read_group(first, "grp", conn, pipe, tmp_path)
    assert first.downloads == []  # history: no photos
    later = Client([fake_msg(2, "chart", photo=object())])
    await read_group(later, "grp", conn, pipe, tmp_path)
    assert later.downloads == [str(tmp_path / "2.jpg")]


async def test_failed_photos_are_retried(conn, pipe, tmp_path):  # M5
    from goldsignals.collector import retry_photos

    class Flaky(FakeClient):
        fails = 1

        async def download_media(self, message, file=None):
            if Flaky.fails:
                Flaky.fails -= 1
                raise ConnectionError("network blip")
            self.downloads.append(file)
            return file

        async def get_messages(self, entity, ids=None):
            return [m for m in self.messages if m.id in ids]

    client = Flaky([fake_msg(42, "chart", photo=object())])
    await backfill(client, "grp", conn, pipe, photos_dir=tmp_path)
    assert client.downloads == []
    assert await retry_photos(client, "grp", conn, tmp_path) == 1
    assert client.downloads == [str(tmp_path / "42.jpg")]
    assert await retry_photos(client, "grp", conn, tmp_path) == 0  # nothing left to retry
