"""The reading loop shared by the command-line `run` and the desktop app, plus Telegram connection helpers."""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path

from goldsignals.collector import BACKFILL_MARK, backfill, register_live, retry_photos
from goldsignals.config import Settings
from goldsignals.db import get_setting
from goldsignals.pipeline import Pipeline
from goldsignals.supervisor import sweep_forever

log = logging.getLogger(__name__)

SWEEP_SECONDS = 180  # how often to re-check for missed messages, retry undelivered alerts and ask Gemini again


def user_client(settings: Settings, keep_retrying: bool = False):
    """keep_retrying: reconnect forever (for long-running use); one-off commands fail fast instead of hanging."""
    from telethon import TelegramClient

    retries = {"connection_retries": None, "retry_delay": 5} if keep_retrying else {}
    return TelegramClient(
        str(settings.data_dir / "user"), settings.api_id, settings.api_hash, flood_sleep_threshold=300, **retries
    )


async def connected_user(settings: Settings, keep_retrying: bool = False):
    client = user_client(settings, keep_retrying)
    await client.connect()
    if not await client.is_user_authorized():
        await client.disconnect()
        raise SystemExit("Not logged in to Telegram yet.")
    return client


def require_group(settings: Settings) -> int | str:
    if settings.group is None:
        raise SystemExit("No group chosen yet.")
    return settings.group


def db_path_for(data_dir: Path, group: int | str | None) -> Path:
    """Each group gets its own database: Telegram numbers messages per group, so two groups can't share one. A group
    given as text ("-1001", as the EA list keeps it) gets the same file as the number."""
    data_dir = Path(data_dir)
    if group is None:
        return data_dir / "gold.db"
    if isinstance(group, int):
        return data_dir / f"gold-{abs(group)}.db"
    safe = re.sub(r"[^A-Za-z0-9_]", "", str(group))
    return data_dir / f"gold-{safe}.db"


def live_db_path(settings: Settings) -> Path:
    """The database of the group the app reads."""
    return db_path_for(settings.data_dir, settings.group)


def photos_dir(settings: Settings) -> Path | None:
    return settings.data_dir / "photos" if settings.download_photos else None


async def read_group(
    user,
    entity,
    conn: sqlite3.Connection,
    pipeline: Pipeline,
    photos: Path | None,
    on_caught_up: Callable[[int], Awaitable[None]] | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> None:
    """Listen, catch up, then keep sweeping until the client disconnects.

    The very first catch-up downloads the group's whole history; it skips the history's photos
    (slow, and not needed for signals). Later catch-ups include photos again."""
    lock = asyncio.Lock()  # one backfill at a time: catch-up and sweeps share the resume mark
    first_run = get_setting(conn, BACKFILL_MARK) is None

    async def catch_up() -> int:
        async with lock:
            count = await backfill(user, entity, conn, pipeline, photos, alert=True, on_progress=on_progress)
            await retry_photos(user, entity, conn, photos)  # photos that failed earlier
            return count

    async def first_catch_up() -> int:
        async with lock:
            return await backfill(user, entity, conn, pipeline, None if first_run else photos,
                                  alert=True, on_progress=on_progress)

    # Listen first, then catch up: anything arriving during catch-up is stored once either way.
    pipeline.reread_history()  # what the rules couldn't read before an update taught them
    register_live(user, entity, pipeline, photos)
    pipeline.begin_catch_up()  # alerts missed while offline become one summary
    try:
        caught_up = await first_catch_up()
    finally:
        await pipeline.end_catch_up()
    await pipeline.retry()  # undelivered alerts, then messages waiting for Gemini
    try:
        await pipeline.learn_format()  # a group with a layout no rule knows: learn it from a few Gemini readings
    except Exception:
        log.exception("learning the group's layout failed")
    if on_caught_up is not None:
        await on_caught_up(caught_up)
    sweeper = asyncio.create_task(sweep_forever(catch_up, pipeline.retry, every=SWEEP_SECONDS))
    try:
        await user.run_until_disconnected()
    finally:
        sweeper.cancel()
