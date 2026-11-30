"""Reads the group through the user's own Telegram account: full history, then live events.

Telethon objects stop here. Everything past this module sees only RawMessage.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from telethon import events

from goldsignals.db import last_message_id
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


async def _save_photo(client, msg, photos_dir: Path | None) -> None:
    if photos_dir is None or getattr(msg, "photo", None) is None:
        return
    photos_dir.mkdir(parents=True, exist_ok=True)
    try:
        await client.download_media(msg, file=str(photos_dir / f"{msg.id}.jpg"))
    except Exception:  # a failed photo must never stop the text from being saved
        log.exception("could not download photo for message %s", msg.id)


async def backfill(
    client, entity, conn: sqlite3.Connection, pipeline: Pipeline, photos_dir: Path | None, alert: bool = False
) -> int:
    """Save every message after the last one stored, oldest first. Safe to stop and re-run."""
    count = 0
    async for msg in client.iter_messages(entity, reverse=True, min_id=last_message_id(conn) or 0):
        await _save_photo(client, msg, photos_dir)
        await pipeline.on_message(to_raw(msg, captured_live=False), alert=alert)
        count += 1
        if count % 500 == 0:
            log.info("backfill: %d messages so far", count)
    return count


def register_live(client, entity, pipeline: Pipeline, photos_dir: Path | None) -> None:
    @client.on(events.NewMessage(chats=entity))
    async def _new(event):
        try:
            await _save_photo(client, event.message, photos_dir)
            await pipeline.on_message(to_raw(event.message, captured_live=True))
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
