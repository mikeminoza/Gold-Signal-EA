"""Reads the group through the user's own Telegram account: full history, then live events.

Telethon objects stop here. Everything past this module sees only RawMessage.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from telethon import events

from goldsignals.db import get_setting, set_setting
from goldsignals.models import RawMessage
from goldsignals.pipeline import Pipeline

log = logging.getLogger(__name__)


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def to_raw(msg, captured_live: bool) -> RawMessage:
    reply = getattr(msg, "reply_to", None)
    return RawMessage(
        id=msg.id,
        date=_utc(msg.date),
        text=getattr(msg, "message", None) or "",
        reply_to=getattr(reply, "reply_to_msg_id", None) if reply else None,
        edit_date=_utc(getattr(msg, "edit_date", None)),
        has_photo=getattr(msg, "photo", None) is not None,
        is_service=getattr(msg, "action", None) is not None,
        captured_live=captured_live,
    )


PHOTO_ATTEMPTS = 5


async def _save_photo(client, msg, photos_dir: Path | None, conn: sqlite3.Connection | None = None) -> bool:
    """Download a message's photo. A failure is remembered (in `conn`) so the sweep can try again."""
    if photos_dir is None or getattr(msg, "photo", None) is None:
        return True
    photos_dir.mkdir(parents=True, exist_ok=True)
    try:
        await client.download_media(msg, file=str(photos_dir / f"{msg.id}.jpg"))
    except Exception:  # a failed photo must never stop the text from being saved
        log.exception("could not download photo for message %s", msg.id)
        if conn is not None:
            conn.execute(
                "INSERT INTO photo_retry (message_id) VALUES (?)"
                " ON CONFLICT (message_id) DO UPDATE SET attempts = attempts + 1",
                (msg.id,),
            )
        return False
    if conn is not None:
        conn.execute("DELETE FROM photo_retry WHERE message_id = ?", (msg.id,))
    return True


async def retry_photos(client, entity, conn: sqlite3.Connection, photos_dir: Path | None) -> int:
    """Try failed photo downloads again (each up to PHOTO_ATTEMPTS times). Returns how many succeeded."""
    if photos_dir is None:
        return 0
    ids = [r[0] for r in conn.execute("SELECT message_id FROM photo_retry WHERE attempts < ?", (PHOTO_ATTEMPTS,))]
    if not ids:
        return 0
    done = 0
    for msg in await client.get_messages(entity, ids=ids) or []:
        if msg is not None and await _save_photo(client, msg, photos_dir, conn):
            done += 1
    return done


BACKFILL_MARK = "backfill_last_id"  # the last message backfill itself has processed, in order


async def backfill(
    client, entity, conn: sqlite3.Connection, pipeline: Pipeline, photos_dir: Path | None, alert: bool = False,
    on_progress=None,
) -> int:
    """Save every message after the last one backfill processed, oldest first. Safe to stop and re-run.

    Resumes from its own mark rather than the newest stored message: live messages can be stored
    while backfill is still behind, and resuming above them would leave a permanent hole.
    """
    count = 0
    start = int(get_setting(conn, BACKFILL_MARK) or 0)
    async for msg in client.iter_messages(entity, reverse=True, min_id=start):
        await _save_photo(client, msg, photos_dir, conn)
        try:
            await pipeline.on_message(to_raw(msg, captured_live=False), alert=alert)
        except Exception:  # one bad message must not stop the rest of the history
            log.exception("failed to process message %s during backfill", msg.id)
        set_setting(conn, BACKFILL_MARK, str(msg.id))
        count += 1
        if count % 200 == 0:
            log.info("backfill: %d messages so far", count)
            if on_progress is not None:
                on_progress(count)
    return count


def register_live(client, entity, pipeline: Pipeline, photos_dir: Path | None) -> None:
    @client.on(events.NewMessage(chats=entity))
    async def _new(event):
        try:
            # Alert first: a slow or stuck photo download must never delay a signal.
            await pipeline.on_message(to_raw(event.message, captured_live=True))
            await _save_photo(client, event.message, photos_dir, pipeline.conn)
        except Exception:
            log.exception("failed to handle new message %s", event.message.id)

    @client.on(events.MessageEdited(chats=entity))
    async def _edited(event):
        try:
            await pipeline.on_edit(to_raw(event.message, captured_live=True))
        except Exception:
            log.exception("failed to handle edit of message %s", event.message.id)

    @client.on(events.MessageDeleted(chats=entity))
    async def _deleted(event):
        try:
            await pipeline.on_deleted(list(event.deleted_ids))
        except Exception:
            log.exception("failed to handle deletion of %s", event.deleted_ids)
