"""The reader running inside the desktop app: a background thread with its own asyncio loop."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from goldsignals.config import Settings
from goldsignals.db import connect, last_message_id
from goldsignals.models import FollowUp, Ignored, RawMessage, Signal, Unreadable
from goldsignals.pipeline import Notifier, Pipeline
from goldsignals.service import connected_user, photos_dir, read_group, require_group
from goldsignals.supervisor import keep_running

log = logging.getLogger(__name__)

_KIND = {Signal: "signal", FollowUp: "followup", Ignored: "ignored", Unreadable: "unreadable"}


class Engine(threading.Thread):
    """Runs `serve(engine)` in the background, restarting it after connection problems (keep_alive).

    `status` is always one of: connecting, reading, offline, error, stopped.
    """

    def __init__(
        self,
        serve: Callable[[Engine], Awaitable[None]],
        on_status: Callable[[dict], None] | None = None,
        keep_alive: bool = True,
    ):
        super().__init__(daemon=True, name="gold-signals-reader")
        self._serve = serve
        self._on_status = on_status
        self.keep_alive = keep_alive
        self.status: dict = {"state": "stopped", "detail": "", "group": None}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None

    def set_status(self, state: str, detail: str = "", group: str | None = None) -> None:
        self.status = {"state": state, "detail": detail, "group": group}
        if self._on_status is not None:
            self._on_status(dict(self.status))

    def run(self) -> None:
        self._loop = asyncio.new_event_loop()
        try:
            self._task = self._loop.create_task(self._main())
            self._loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            self.set_status("stopped")
        except SystemExit as e:  # e.g. not logged in, no group chosen
            self.set_status("error", str(e))
        except Exception as e:
            log.exception("the reader stopped")
            self.set_status("error", f"The reader stopped: {e}")
        else:
            self.set_status("stopped")
        finally:
            self._loop.close()

    async def _main(self) -> None:
        async def once() -> None:
            self.set_status("connecting")
            try:
                await self._serve(self)
            except OSError as e:
                self.set_status("offline", f"Connection problem: {e}")
                raise

        if self.keep_alive:
            await keep_running(once)
        else:
            await once()

    def stop(self) -> None:
        if self._loop is not None and self._task is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._task.cancel)


def live_serve(settings: Settings, notifier_for: Callable[[sqlite3.Connection], Notifier]):
    """The real reader: the user's Telegram account, the chosen group, into data/gold.db."""

    async def serve(engine: Engine) -> None:
        group = require_group(settings)
        conn = connect(settings.data_dir / "gold.db")
        user = await connected_user(settings, keep_retrying=True)
        try:
            entity = await user.get_entity(group)
            title = getattr(entity, "title", None) or str(group)
            pipeline = Pipeline(conn, settings, notifier_for(conn))

            async def caught_up(count: int) -> None:
                log.info("desktop: caught up %d messages from %s", count, title)
                engine.set_status("reading", group=title)

            await read_group(user, entity, conn, pipeline, photos_dir(settings), caught_up)
        finally:
            await user.disconnect()
            conn.close()

    return serve


async def practice_post(
    pipeline: Pipeline, conn: sqlite3.Connection, text: str, now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> str:
    """Process `text` as if the group had just posted it. Returns signal, followup, ignored or unreadable."""
    message_id = (last_message_id(conn) or 0) + 1
    result = await pipeline.on_message(RawMessage(message_id, now(), text, captured_live=True))
    return _KIND.get(type(result), "ignored")
