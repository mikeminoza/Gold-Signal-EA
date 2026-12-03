"""Command line: python -m goldsignals <app|login|groups|backfill|run|practice|coverage|export-labels|ea-compare|ea-replay|grade-group>."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from goldsignals.config import ConfigError, Settings, load_settings
from goldsignals.db import connect
from goldsignals.easetup import ENTRIES, EXITS, TODAY
from goldsignals.gemini import GeminiReader
from goldsignals.report import coverage_report, export_labels
from goldsignals.service import connected_user, live_db_path, photos_dir, read_group, user_client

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


async def _connected_user(settings: Settings, keep_retrying: bool = False):
    try:
        return await connected_user(settings, keep_retrying)
    except SystemExit:
        raise SystemExit("Not logged in to Telegram yet. Run: python -m goldsignals login") from None


def _require_group(settings: Settings) -> int | str:
    if settings.group is None:
        raise SystemExit(
            "No group set. Run `python -m goldsignals groups`, then put the group's id in config.toml as group = ..."
        )
    return settings.group


def _require_bot_token(settings: Settings) -> None:
    if not settings.bot_token:
        raise SystemExit(
            "TG_BOT_TOKEN is missing from .env. Only the Telegram bot commands (run, practice) need it; "
            "the desktop app (python -m goldsignals app) doesn't."
        )


async def cmd_login(settings: Settings) -> None:
    client = user_client(settings)
    await client.start()  # asks for phone number, the code Telegram sends, and a 2FA password if set
    me = await client.get_me()
    from goldsignals.desktop.setup import mark_signed_in

    mark_signed_in(settings.data_dir)  # the desktop app sees this login too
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
    conn = connect(live_db_path(settings))
    client = await _connected_user(settings)
    async with client:
        entity = await client.get_entity(group)
        pipeline = Pipeline(conn, settings, _Silent(), ai=GeminiReader.from_settings(settings))
        print("Downloading the group's history. This can take a while the first time; it's safe to stop and re-run.")
        count = await backfill(client, entity, conn, pipeline, photos_dir(settings))
    print(f"Saved {count} new messages.\n")
    print(coverage_report(conn))


async def _run_once(settings: Settings) -> None:
    from telethon import TelegramClient

    from goldsignals.bot import BotNotifier, register_bot
    from goldsignals.pipeline import Pipeline

    group = _require_group(settings)
    conn = connect(live_db_path(settings))
    user = await _connected_user(settings, keep_retrying=True)
    bot = TelegramClient(
        str(settings.data_dir / "bot"), settings.api_id, settings.api_hash,
        flood_sleep_threshold=300, connection_retries=None, retry_delay=5,
    )
    try:
        await bot.start(bot_token=settings.bot_token)
        owner_id = (await user.get_me()).id
        entity = await user.get_entity(group)
        pipeline = Pipeline(conn, settings, BotNotifier(bot, owner_id), ai=GeminiReader.from_settings(settings))
        register_bot(bot, owner_id, conn, settings)

        async def caught_up(count: int) -> None:
            log.info("running: caught up %d messages, listening for new ones", count)
            await bot.send_message(owner_id, f"✅ Gold Signals is running. Caught up {count} message(s) since last time.")

        await asyncio.gather(
            read_group(user, entity, conn, pipeline, photos_dir(settings), caught_up),
            bot.run_until_disconnected(),
        )
    finally:
        await user.disconnect()
        await bot.disconnect()
        conn.close()


async def cmd_run(settings: Settings) -> None:
    from goldsignals.supervisor import keep_running

    _require_bot_token(settings)
    await keep_running(lambda: _run_once(settings))


async def cmd_practice(settings: Settings) -> None:
    from telethon import TelegramClient

    from goldsignals.practice import practice_owner, register_practice

    _require_bot_token(settings)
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


def _ea_replay(settings: Settings, args) -> None:
    """Replays the EA's rules on Dukascopy prices and compares its signals with the group's, without MT5."""
    from datetime import UTC, date, datetime, timedelta

    from goldsignals.eacompare import compare_report, read_ea_log, read_group_calls
    from goldsignals.prices import load_m1
    from goldsignals.zonereplay import Params, Replay, grade, write_log

    group = read_group_calls(connect(live_db_path(settings)))
    try:
        start = date.fromisoformat(args.start) if args.start else (group[0].at.date() if group else None)
        end = date.fromisoformat(args.end) if args.end else datetime.now(UTC).date() - timedelta(days=1)
    except ValueError:
        raise SystemExit("Dates look like 2026-11-30.") from None
    if start is None:
        raise SystemExit("No group signals saved yet: give a start day with --from YYYY-MM-DD.")
    # Zones and structure look back up to about six weeks, so prices start before the first signal day
    m1 = load_m1(start - timedelta(days=45), end, settings.data_dir / "prices" / "XAUUSD",
                 progress=lambda day: print(f"Downloading gold prices for {day}...", end="\r", flush=True))
    if not m1:
        raise SystemExit("No prices downloaded. Check the internet connection and try again.")
    print(f"Replaying {len(m1):,} one-minute prices from {start} to {end}...".ljust(60))
    start_ts = int(datetime(start.year, start.month, start.day, tzinfo=UTC).timestamp())
    rows = Replay(m1, Params(), start_ts).run()
    path = settings.data_dir / "exports" / "GoldZoneSignals_replay.csv"
    write_log(rows, path)
    ea, results = read_ea_log(path)
    # The group's own signals with the same exits, so the two can be compared fairly
    calls = [(int(g.at.timestamp()), g.ref, 1 if g.direction == "buy" else -1, g.sl) for g in group if g.sl is not None]
    graded = {r["id"]: r for r in grade(m1, calls) if r["event"] == "result"}
    period = (datetime.fromtimestamp(start_ts, UTC), datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1))
    print(compare_report(ea, results, group, args.window, graded, period))
    print(f"\nEvery replayed signal and result: {path}")


def _grade_group(settings: Settings) -> None:
    """How the group's signals did against real prices, following the group's own instructions."""
    from datetime import UTC, datetime, timedelta

    from goldsignals.grader import load_group, report
    from goldsignals.prices import load_m1

    signals, follow = load_group(connect(live_db_path(settings)))
    if not signals:
        raise SystemExit("No group signals saved yet.")
    first = datetime.fromtimestamp(signals[0].at, UTC).date()
    m1 = load_m1(first - timedelta(days=1), datetime.now(UTC).date() - timedelta(days=1),
                 settings.data_dir / "prices" / "XAUUSD",
                 progress=lambda day: print(f"Downloading gold prices for {day}...", end="\r", flush=True))
    if not m1:
        raise SystemExit("No prices downloaded. Check the internet connection and try again.")
    print(report(signals, follow, m1))


def _copier_feed(settings: Settings, args: argparse.Namespace) -> None:
    """Every saved group signal, for a Strategy Tester run of the GoldGroupCopier EA, trading with `--entry` and
    `--exits` (today's way by default)."""
    import os

    from goldsignals.copier import write_tester_feed
    from goldsignals.easetup import Setup

    appdata = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    path, count = write_tester_feed(connect(live_db_path(settings)), appdata, str(settings.group),
                                    Setup(args.entry, args.exits))
    if not count:
        raise SystemExit("No group signals saved yet.")
    print(f"Wrote {count} signals to {path}.")
    print("Now close MT5 and run GoldGroupCopier in its Strategy Tester with mql5/backtest-copier.ini "
          "(the steps are at the top of that file).")


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # emoji-safe on Windows consoles

    parser = argparse.ArgumentParser(prog="python -m goldsignals", description="Gold signal relay.")
    parser.add_argument("--config", default="config.toml", help="path to config.toml (default: ./config.toml)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("app", help="open the Gold Signals desktop app (no setup needed to start)")
    sub.add_parser("login", help="log in to Telegram as yourself (asks for the code Telegram sends)")
    sub.add_parser("groups", help="list your groups and channels with their ids")
    sub.add_parser("backfill", help="download the group's full history (resumable)")
    sub.add_parser("run", help="catch up, then relay new signals to your bot until stopped")
    sub.add_parser("practice", help="try the bot on your phone with made-up group messages (no login, no group)")
    sub.add_parser("coverage", help="how many messages the reader understands")
    sub.add_parser("export-labels", help="save the readings you checked (fixed by hand or examples) as reader tests")
    compare = sub.add_parser("ea-compare", help="compare the GoldZoneSignals EA's Strategy Tester run with the group")
    compare.add_argument("--log", help="the EA's log (default: Tester_GoldZoneSignals.csv in MT5's Common/Files folder)")
    compare.add_argument("--window", type=int, default=60, help="minutes apart that still count as a match (default 60)")
    replay = sub.add_parser("ea-replay", help="replay the EA's rules on downloaded prices (no MT5) and compare with the group")
    replay.add_argument("--from", dest="start", help="first day, YYYY-MM-DD (default: the group's first signal)")
    replay.add_argument("--to", dest="end", help="last day, YYYY-MM-DD (default: yesterday)")
    replay.add_argument("--window", type=int, default=60, help="minutes apart that still count as a match (default 60)")
    sub.add_parser("grade-group", help="how the group's signals did against real prices, following its own instructions")
    feed = sub.add_parser("copier-feed", help="write the group's signals for the GoldGroupCopier EA in MT5's Strategy Tester")
    feed.add_argument("--all", action="store_true", required=True,
                      help="every saved signal, to Tester_group_signals.csv in MT5's Common/Files folder")
    feed.add_argument("--entry", choices=ENTRIES, default=TODAY.entry,
                      help="how the copier enters: a limit at the first price for an hour, or at the market")
    feed.add_argument("--exits", choices=EXITS, default=TODAY.exits,
                      help="how it exits: half at 1x the risk and the rest at 2x, or all at 1x")
    args = parser.parse_args(argv)

    config_path = Path(args.config).resolve()
    if args.command == "app":  # the app runs its own setup, so it starts even without keys
        from goldsignals.desktop.app import run_app

        run_app(config_path)
        return
    try:
        settings = load_settings(config_path, config_path.parent / ".env")
    except ConfigError as e:
        raise SystemExit(f"Setup problem: {e}") from None
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    if args.command == "coverage":
        print(coverage_report(connect(live_db_path(settings))))
        return
    if args.command == "export-labels":
        path = config_path.parent / "tests" / "fixtures" / "labelled_messages.jsonl"
        count = export_labels(connect(live_db_path(settings)), path)
        print(f"Wrote {count} labelled message(s) to {path}")
        return
    if args.command == "ea-compare":
        from goldsignals.eacompare import compare_report, default_log_path, read_ea_log, read_group_calls

        log_path = Path(args.log) if args.log else default_log_path()
        if not log_path.exists():
            raise SystemExit(f"No EA log at {log_path}. Run GoldZoneSignals in the MT5 Strategy Tester first.")
        ea, results = read_ea_log(log_path)
        print(compare_report(ea, results, read_group_calls(connect(live_db_path(settings))), args.window))
        return
    if args.command == "ea-replay":
        _ea_replay(settings, args)
        return
    if args.command == "grade-group":
        _grade_group(settings)
        return
    if args.command == "copier-feed":
        _copier_feed(settings, args)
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
