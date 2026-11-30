"""The user's private bot: sends alerts, takes commands, records review answers.

It serves one person: the owner, whose id is the logged-in user account's own id. Anyone else
who finds the bot gets no reply and changes nothing.
"""

from __future__ import annotations

import logging
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from telethon import Button, events

from goldsignals.alerts import REVIEW_BUTTONS, format_review_prompt, quote, review_buttons
from goldsignals.config import Settings
from goldsignals.db import current_text, label_review, next_review, pending_review_count, set_setting, stats
from goldsignals.pipeline import current_balance, current_risk_pct

log = logging.getLogger(__name__)

HELP = (
    "Commands:\n"
    "/status: what's been saved so far\n"
    "/risk <percent>: risk per trade, e.g. /risk 1\n"
    "/balance <amount>: account balance for lot sizes, e.g. /balance 1000\n"
    "/review: messages I couldn't read, for you to label"
)


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: list[tuple[str, str]] | None = None


def _status(conn: sqlite3.Connection, settings: Settings) -> str:
    s = stats(conn)
    last = s["last_message_at"]
    last_text = datetime.fromisoformat(last).strftime("%d %b %H:%M UTC") if last else "none yet"
    balance = current_balance(conn, settings)
    balance_text = f"${balance:,.2f}" if balance is not None else "not set (send /balance <amount>)"
    review = f"{s['review_pending']} to review (send /review)" if s["review_pending"] else "nothing to review"
    return "\n".join([
        "📊 Gold Signals",
        f"Messages saved: {s['messages']}",
        f"Signals: {s['signals']} · Updates: {s['followups']}",
        f"Deleted by the group: {s['deleted']}",
        f"Last message: {last_text}",
        f"Review: {review}",
        f"Risk per trade: {current_risk_pct(conn, settings)}% · Balance: {balance_text}",
    ])


def _number(args: list[str]) -> float | None:
    try:
        return float(args[0].replace(",", "")) if args else None
    except ValueError:
        return None


def handle_command(text: str, conn: sqlite3.Connection, settings: Settings) -> Reply:
    parts = (text or "").strip().split()
    command = parts[0].split("@")[0].lower() if parts else ""
    args = parts[1:]

    if command == "/status":
        return Reply(_status(conn, settings))

    if command == "/risk":
        value = _number(args)
        if value is None or not 0.1 <= value <= 5.0:
            return Reply("Risk must be between 0.1 and 5 (% of balance per trade), e.g. /risk 1")
        set_setting(conn, "risk_pct", str(value))
        return Reply(f"Risk per trade set to {value}%.")

    if command == "/balance":
        value = _number(args)
        if value is None or not math.isfinite(value) or value <= 0:
            return Reply("Balance must be a positive number, e.g. /balance 1000")
        set_setting(conn, "balance", str(value))
        return Reply(f"Balance set to ${value:,.2f}.")

    if command == "/review":
        item = next_review(conn)
        if item is None:
            return Reply("Nothing to review. 👍")
        message_id, message_text = item
        return Reply(format_review_prompt(message_text), review_buttons(message_id))

    return Reply(HELP)


def handle_review_callback(data: str, conn: sqlite3.Connection) -> Reply:
    try:
        prefix, value, message_id_text = data.split(":")
        message_id = int(message_id_text)
        label = dict((v, lbl) for lbl, v in REVIEW_BUTTONS)[value]
        if prefix != "rv":
            raise ValueError(prefix)
    except (ValueError, KeyError):
        return Reply("That button has expired.")
    label_review(conn, message_id, value)
    text = current_text(conn, message_id) or ""
    left = pending_review_count(conn)
    return Reply(f"{quote(text)}\n\n✔️ Saved as '{label}'. {left} left to review.")


def make_handlers(owner_id: int, conn: sqlite3.Connection, settings: Settings):
    async def on_command(event) -> None:
        if event.sender_id != owner_id:
            return
        reply = handle_command(event.raw_text, conn, settings)
        await event.respond(reply.text, buttons=inline_buttons(reply.buttons), parse_mode=None)

    async def on_callback(event) -> None:
        if event.sender_id != owner_id:
            return
        data = event.data.decode("utf-8", errors="replace")
        reply = handle_review_callback(data, conn)
        await event.edit(reply.text, parse_mode=None)
        await event.answer()

    return on_command, on_callback


def inline_buttons(pairs: list[tuple[str, str]] | None):
    if not pairs:
        return None
    return [[Button.inline(label, data.encode("utf-8"))] for label, data in pairs]


class BotNotifier:
    def __init__(self, bot_client, owner_id: int):
        self.bot = bot_client
        self.owner_id = owner_id

    async def send(self, text: str, buttons: list[tuple[str, str]] | None = None, key: str | None = None) -> None:
        # Plain text: the group's ** and [links](…) must show as written, not as formatting.
        await self.bot.send_message(self.owner_id, text, buttons=inline_buttons(buttons), parse_mode=None)


def register_bot(bot_client, owner_id: int, conn: sqlite3.Connection, settings: Settings) -> None:
    on_command, on_callback = make_handlers(owner_id, conn, settings)
    bot_client.add_event_handler(on_command, events.NewMessage(pattern=r"^/"))
    bot_client.add_event_handler(on_callback, events.CallbackQuery(pattern=rb"^rv:"))
