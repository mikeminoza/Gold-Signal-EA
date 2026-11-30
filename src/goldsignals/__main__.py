"""Command line: python -m goldsignals <login|groups|backfill|run|coverage|export-labels>."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from goldsignals.config import ConfigError, Settings, load_settings
from goldsignals.db import connect
from goldsignals.report import coverage_report, export_labels

log = logging.getLogger("goldsignals")


class _Silent:
    """Notifier for backfill: history never alerts."""

    async def send(self, text, buttons=None, key=None) -> None:
        return None


def _setup_logging(settings: Settings) -> None:
    logs = settings.data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(logs / "goldsignals.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    logging.basicConfig(level=logging.INFO, handlers=[handler, console])
    logging.getLogger("telethon").setLevel(logging.WARNING)


def _user_client(settings: Settings, keep_retrying: bool = False):
    """keep_retrying: reconnect forever (for `run`); one-off commands fail fast instead of hanging."""
    from telethon import TelegramClient

    retries = {"connection_retries": None, "retry_delay": 5} if keep_retrying else {}
    return TelegramClient(
        str(settings.data_dir / "user"), settings.api_id, settings.api_hash, flood_sleep_threshold=300, **retries
    )


async def _connected_user(settings: Settings, keep_retrying: bool = False):
    client = _user_client(settings, keep_retrying)
    await client.connect()
    if not await client.is_user_authorized():
        await client.disconnect()
        raise SystemExit("Not logged in to Telegram yet. Run: python -m goldsignals login")
    return client


def _require_group(settings: Settings) -> int | str:
    if settings.group is None:
        raise SystemExit(
            "No group set. Run `python -m goldsignals groups`, then put the group's id in config.toml as group = ..."
        )
    return settings.group


def _photos_dir(settings: Settings) -> Path | None:
    return settings.data_dir / "photos" if settings.download_photos else None


async def cmd_login(settings: Settings) -> None:
    client = _user_client(settings)
    await client.start()  # asks for phone number, the code Telegram sends, and a 2FA password if set
    me = await client.get_me()
    print(f"Logged in as {me.first_name} (id {me.id}). Session saved in {settings.data_dir}.")
    await client.disconnect()


async def cmd_groups(settings: Settings) -> None:
    client = await _connected_user(settings)
    async with client:
        async for dialog in client.iter_dialogs():
            if dialog.is_group or dialog.is_channel:
                print(f"{dialog.id}  {dialog.name}")


async def cmd_backfill(settings: Settings) -> None:
    from goldsignals.collector import backfill
    from goldsignals.pipeline import Pipeline

    group = _require_group(settings)
    conn = connect(settings.data_dir / "gold.db")
    client = await _connected_user(settings)
    async with client:
        entity = await client.get_entity(group)
        pipeline = Pipeline(conn, settings, _Silent())
        print("Downloading the group's history. This can take a while the first time; it's safe to stop and re-run.")
        count = await backfill(client, entity, conn, pipeline, _photos_dir(settings))
    print(f"Saved {count} new messages.\n")
    print(coverage_report(conn))


SWEEP_SECONDS = 180  # how often run re-checks for missed messages and retries undelivered alerts


async def _run_once(settings: Settings) -> None:
    from telethon import TelegramClient

    from goldsignals.bot import BotNotifier, register_bot
    from goldsignals.collector import backfill, register_live
    from goldsignals.pipeline import Pipeline
    from goldsignals.supervisor import sweep_forever

    group = _require_group(settings)
    conn = connect(settings.data_dir / "gold.db")
    user = await _connected_user(settings, keep_retrying=True)
    bot = TelegramClient(
        str(settings.data_dir / "bot"), settings.api_id, settings.api_hash,
        flood_sleep_threshold=300, connection_retries=None, retry_delay=5,
    )
    sweeper: asyncio.Task | None = None
    try:
        await bot.start(bot_token=settings.bot_token)
        owner_id = (await user.get_me()).id
        entity = await user.get_entity(group)
        pipeline = Pipeline(conn, settings, BotNotifier(bot, owner_id))
        photos = _photos_dir(settings)
        lock = asyncio.Lock()  # one backfill at a time: catch-up and sweeps share the resume mark

        async def catch_up() -> int:
            async with lock:
                return await backfill(user, entity, conn, pipeline, photos, alert=True)

        # Listen first, then catch up: anything arriving during catch-up is stored once either way.
        register_live(user, entity, pipeline, photos)
        register_bot(bot, owner_id, conn, settings)
        caught_up = await catch_up()
        await pipeline.retry_pending()
        log.info("running: caught up %d messages, listening for new ones", caught_up)
        await bot.send_message(
            owner_id, f"✅ Gold Signals is running. Caught up {caught_up} message(s) since last time."
        )
        sweeper = asyncio.create_task(sweep_forever(catch_up, pipeline.retry_pending, every=SWEEP_SECONDS))
        await asyncio.gather(user.run_until_disconnected(), bot.run_until_disconnected())
    finally:
        if sweeper is not None:
            sweeper.cancel()
        await user.disconnect()
        await bot.disconnect()
        conn.close()


async def cmd_run(settings: Settings) -> None:
    from goldsignals.supervisor import keep_running

    await keep_running(lambda: _run_once(settings))


async def cmd_practice(settings: Settings) -> None:
    from telethon import TelegramClient

    from goldsignals.practice import practice_owner, register_practice

    conn = connect(settings.data_dir / "practice.db")
    bot = TelegramClient(
        str(settings.data_dir / "practice-bot"), settings.api_id, settings.api_hash, flood_sleep_threshold=300
    )
    await bot.start(bot_token=settings.bot_token)
    register_practice(bot, conn, settings)
    me = await bot.get_me()
    print(f"🧪 Practice mode is running with your bot @{me.username}.")
    if practice_owner(conn) is None:
        print("Open the bot in Telegram and send /start. The first person to do so becomes the practice owner.")
    else:
        print("Open the bot in Telegram and type a message as if the group had posted it.")
    print("Nothing here touches your real history (it uses data/practice.db). Press Ctrl+C to stop.")
    await bot.run_until_disconnected()


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # emoji-safe on Windows consoles

    parser = argparse.ArgumentParser(prog="python -m goldsignals", description="Gold signal relay.")
    parser.add_argument("--config", default="config.toml", help="path to config.toml (default: ./config.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="log in to Telegram as yourself (asks for the code Telegram sends)")
    sub.add_parser("groups", help="list your groups and channels with their ids")
    sub.add_parser("backfill", help="download the group's full history (resumable)")
    sub.add_parser("run", help="catch up, then relay new signals to your bot until stopped")
    sub.add_parser("practice", help="try the bot on your phone with made-up group messages (no login, no group)")
    sub.add_parser("coverage", help="how many messages the reader understands")
    sub.add_parser("export-labels", help="save your review answers as reader tests")
    args = parser.parse_args(argv)

    config_path = Path(args.config).resolve()
    try:
        settings = load_settings(config_path, config_path.parent / ".env")
    except ConfigError as e:
        raise SystemExit(f"Setup problem: {e}") from None
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    if args.command == "coverage":
        print(coverage_report(connect(settings.data_dir / "gold.db")))
        return
    if args.command == "export-labels":
        path = config_path.parent / "tests" / "fixtures" / "labelled_messages.jsonl"
        count = export_labels(connect(settings.data_dir / "gold.db"), path)
        print(f"Wrote {count} labelled message(s) to {path}")
        return

    _setup_logging(settings)
    commands = {
        "login": cmd_login,
        "groups": cmd_groups,
        "backfill": cmd_backfill,
        "run": cmd_run,
        "practice": cmd_practice,
    }
    try:
        asyncio.run(commands[args.command](settings))
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
