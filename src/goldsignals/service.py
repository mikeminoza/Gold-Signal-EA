"""The reading loop shared by the command-line `run` and the desktop app, plus Telegram connection helpers."""

from __future__ import annotations

import asyncio
import re
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path

from goldsignals.collector import backfill, register_live
from goldsignals.config import Settings
from goldsignals.pipeline import Pipeline
from goldsignals.supervisor import sweep_forever

SWEEP_SECONDS = 180  # how often to re-check for missed messages and retry undelivered alerts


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


def live_db_path(settings: Settings) -> Path:
    """Each group gets its own database: Telegram numbers messages per group, so two groups can't share one."""
    group = settings.group
    if group is None:
        return settings.data_dir / "gold.db"
    if isinstance(group, int):
        return settings.data_dir / f"gold-{abs(group)}.db"
    safe = re.sub(r"[^A-Za-z0-9_]", "", str(group))
    return settings.data_dir / f"gold-{safe}.db"


def photos_dir(settings: Settings) -> Path | None:
    return settings.data_dir / "photos" if settings.download_photos else None


async def read_group(
    user,
    entity,
    conn: sqlite3.Connection,
    pipeline: Pipeline,
    photos: Path | None,
    on_caught_up: Callable[[int], Awaitable[None]] | None = None,
) -> None:
    """Listen, catch up, then keep sweeping until the client disconnects."""
    lock = asyncio.Lock()  # one backfill at a time: catch-up and sweeps share the resume mark

    async def catch_up() -> int:
        async with lock:
            return await backfill(user, entity, conn, pipeline, photos, alert=True)

    # Listen first, then catch up: anything arriving during catch-up is stored once either way.
    register_live(user, entity, pipeline, photos)
    caught_up = await catch_up()
    await pipeline.retry_pending()
    if on_caught_up is not None:
        await on_caught_up(caught_up)
    sweeper = asyncio.create_task(sweep_forever(catch_up, pipeline.retry_pending, every=SWEEP_SECONDS))
    try:
        await user.run_until_disconnected()
    finally:
        sweeper.cancel()
