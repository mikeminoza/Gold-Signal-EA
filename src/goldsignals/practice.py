"""Practice mode: try the bot on your phone without logging in as yourself or connecting the group.

Whatever the owner types to the bot (other than a command) is treated as if the group had posted
it, and the bot answers exactly as the real thing would. The first person to send /start becomes
the owner. Practice uses its own database (data/practice.db), so nothing mixes with real history.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

from telethon import events

from goldsignals.bot import BotNotifier, handle_command, handle_review_callback, inline_buttons
from goldsignals.collector import to_raw
from goldsignals.config import Settings
from goldsignals.db import get_setting, set_setting
from goldsignals.gemini import GeminiReader
from goldsignals.models import Ignored
from goldsignals.pipeline import Pipeline

OWNER_KEY = "practice_owner_id"

WELCOME = (
    "🧪 Practice mode.\n"
    "Type or paste a message as if the group had posted it, and I'll answer exactly as the real bot would.\n"
    "Try a signal like:\n"
    "Gold buy now @ 4180-4185\nSL: 4175\nTP: Open\n\n"
    "Reply to one of your messages to test updates (e.g. reply 'Move SL to BE'), or edit one to test edit alerts.\n"
    "Commands work too: /status /risk /balance"
)
QUIET = "💬 The real bot would stay quiet: this reads as chatter, not a trading message."


def practice_owner(conn: sqlite3.Connection) -> int | None:
    value = get_setting(conn, OWNER_KEY)
    return int(value) if value is not None else None


def make_practice_handlers(
    bot_client,
    conn: sqlite3.Connection,
    settings: Settings,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
):
    """Returns (on_message, on_edit, on_callback) for the practice bot."""

    ai = GeminiReader.from_settings(settings)

    def pipeline(owner: int) -> Pipeline:
        return Pipeline(conn, settings, BotNotifier(bot_client, owner), now=now, ai=ai)

    async def on_message(event) -> None:
        text = (event.raw_text or "").strip()
        owner = practice_owner(conn)
        if owner is None:
            if text.lower().startswith("/start"):
                set_setting(conn, OWNER_KEY, str(event.sender_id))
                await event.respond(WELCOME)
            return
        if event.sender_id != owner:
            return
        if text.lower().startswith("/start"):
            await event.respond(WELCOME)
            return
        if text.startswith("/"):
            reply = handle_command(text, conn, settings)
            await event.respond(reply.text, buttons=inline_buttons(reply.buttons), parse_mode=None)
            return
        result = await pipeline(owner).on_message(to_raw(event.message, captured_live=True))
        if isinstance(result, Ignored):
            await event.respond(QUIET)

    async def on_edit(event) -> None:
        owner = practice_owner(conn)
        if owner is None or event.sender_id != owner:
            return
        await pipeline(owner).on_edit(to_raw(event.message, captured_live=True))

    async def on_callback(event) -> None:
        owner = practice_owner(conn)
        if owner is None or event.sender_id != owner:
            return
        reply = handle_review_callback(event.data.decode("utf-8", errors="replace"), conn)
        await event.edit(reply.text, parse_mode=None)
        await event.answer()

    return on_message, on_edit, on_callback


def register_practice(bot_client, conn: sqlite3.Connection, settings: Settings) -> None:
    on_message, on_edit, on_callback = make_practice_handlers(bot_client, conn, settings)
    bot_client.add_event_handler(on_message, events.NewMessage(incoming=True, func=lambda e: e.is_private))
    bot_client.add_event_handler(on_edit, events.MessageEdited(incoming=True, func=lambda e: e.is_private))
    bot_client.add_event_handler(on_callback, events.CallbackQuery(pattern=rb"^rv:"))
