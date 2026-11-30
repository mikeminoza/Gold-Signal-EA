from datetime import UTC, datetime
from types import SimpleNamespace

from conftest import T0
from goldsignals.collector import backfill, to_raw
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
    save_message(conn, RawMessage(41, T0, "old"))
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
