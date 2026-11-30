"""Keeps `run` alive: restarts after network trouble, and sweeps for missed messages regularly.

Telethon doesn't fetch messages it missed while reconnecting, so a short Wi-Fi drop could
otherwise lose a signal, and after too many failed reconnects it gives up entirely. Restarting
re-runs the catch-up (safe: the pipeline never processes a message twice), and the sweep catches
anything a reconnect skipped within a few minutes, while also retrying undelivered alerts.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

log = logging.getLogger(__name__)


async def keep_running(
    start: Callable[[], Awaitable[None]],
    sleep: Callable[[float], Awaitable[None]] | None = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
    first_delay: float = 10.0,
    max_delay: float = 300.0,
    healthy_after: float = 600.0,
) -> None:
    """Run `start` forever. Connection problems and clean disconnects restart it after a growing
    pause (10 s, 20 s, ... up to 5 min, back to 10 s after a healthy run). Other errors propagate."""
    delay = first_delay
    while True:
        began = clock()
        try:
            await start()
            log.warning("disconnected from Telegram; restarting")
        except OSError as e:  # includes ConnectionError and TimeoutError
            log.warning("connection problem (%s); restarting", e)
        if clock() - began >= healthy_after:
            delay = first_delay
        log.info("restarting in %.0f s", delay)
        await sleep(delay)
        delay = min(delay * 2, max_delay)


async def sweep_forever(
    catch_up: Callable[[], Awaitable[object]],
    retry: Callable[[], Awaitable[object]],
    every: float = 180.0,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Every `every` seconds: fetch anything missed, then retry undelivered alerts. Never dies on errors."""
    while True:
        await sleep(every)
        try:
            await catch_up()
        except Exception:
            log.exception("sweep: catch-up failed; will try again next time")
        try:
            await retry()
        except Exception:
            log.exception("sweep: retrying alerts failed; will try again next time")
