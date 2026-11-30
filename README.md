# Gold Signals

Reads your Telegram gold-signal group through your own account, saves its full history, and sends each signal to
your phone through your own private bot, cleaned up and with a lot size for your risk setting.

This is Phase 1 of the design in `docs/superpowers/specs/2026-11-30-gold-signal-ea-design.md`. It never places
trades.

## What it does

- **Saves everything.** The group's whole history, then every new message as it arrives, including edits (each version
  kept) and deletions (noted, never erased). Photos are saved too. Everything stays on this PC in `data/`.
- **Relays signals.** Each new signal reaches your bot within seconds, with entry, SL, TP and a lot size for your risk
  per trade. It warns you if even the smallest lot (0.01) is over your limit.
- **Follow-ups.** "Move SL to BE", "TP1 hit", "close now" and similar arrive as updates to the signal they belong to.
- **Asks when unsure.** A message with trading words that it can't read goes to a review list, and the bot asks you
  what it is. Your answers become tests, so the reader keeps up with how the group writes.
- **No stale or double alerts.** After your PC was off, messages from the last 12 hours arrive marked "Late"; older
  ones are saved silently. Nothing is ever sent twice.

## Try it first: practice mode

You can try the bot on your phone before logging in as yourself or connecting the group. Practice mode needs only
steps 1–4 below (API keys, the bot, `.env`, install). Then:

```
.venv\Scripts\python -m goldsignals practice
```

1. Open your bot in Telegram and send `/start`. The first person to do so becomes the practice owner.
2. Type or paste a message as if the group had posted it. For example:
   ```
   Gold buy now @ 4180-4185
   SL: 4175
   TP: Open
   ```
   The bot answers exactly as the real thing would.
3. To test updates, reply to your own signal message with something like `Move SL to BE` or `TP1 hit`. To test edit
   alerts, edit your signal and change the SL.
4. Commands work too: `/status`, `/risk 1`, `/balance 1000`, `/review`.

Practice keeps its own database (`data/practice.db`), so nothing mixes with your real history. To start practice
over, stop it and delete `data/practice.db`. **Stop practice (Ctrl+C) before starting `run`**, because both use the
same bot.

## Setup (once)

You need Python 3.12 and this folder. All commands run from this folder.

1. **Telegram API keys:** go to <https://my.telegram.org>, log in, open **API development tools**, create an app (any
   name), and note the **api_id** and **api_hash**.
2. **Your bot:** in Telegram, message **@BotFather**, send `/newbot`, follow the steps, and copy the **token**. Then
   open your new bot and press **Start**. The bot can only message you after that.
3. **Settings:**
   - copy `.env.example` to `.env` and fill in the three values
   - copy `config.example.toml` to `config.toml`
   - `.env` holds secrets: never share it
4. **Install:**
   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install -e .
   ```
5. **Log in as yourself.** Run this in your own terminal, because it asks for the code Telegram sends you:
   ```
   .venv\Scripts\python -m goldsignals login
   ```
6. **Pick the group:**
   ```
   .venv\Scripts\python -m goldsignals groups
   ```
   Find the signal group in the list and put its number in `config.toml`, e.g. `group = "-1001234567890"`.
7. **Save the history:**
   ```
   .venv\Scripts\python -m goldsignals backfill
   ```
   It's safe to stop and run again; it carries on where it left off. At the end it shows how many messages it could
   read.
8. **Start it:**
   ```
   .venv\Scripts\python -m goldsignals run
   ```
   The bot messages you "Gold Signals is running". Leave the window open, or see below to start it automatically.

## Start automatically when Windows starts

Press `Win + R`, type `shell:startup`, and press Enter. Put a shortcut to `start-gold-signals.bat` in the folder that
opens.

## Bot commands

| Command | What it does |
|---|---|
| `/status` | Messages saved, signals, updates, deletions, items to review, your risk and balance |
| `/risk 1` | Risk per trade, as % of balance (0.1 to 5) |
| `/balance 1000` | Account balance used for lot sizes (until MT5 is connected in Phase 2) |
| `/review` | The next message it couldn't read, with buttons: Signal / Update / Not a trade |

The bot ignores everyone except you.

## Other commands

- `python -m goldsignals coverage`: how many messages the reader understands, and the ones it doesn't.
- `python -m goldsignals export-labels`: saves your review answers into `tests/fixtures/labelled_messages.jsonl`, so
  the tests check the reader against them.

## Where things are

| Path | What |
|---|---|
| `data/gold.db` | Every message, version, reading and setting (SQLite) |
| `data/user.session`, `data/bot.session` | Telegram logins. **Keep private:** anyone with these can use your account |
| `data/photos/` | Photos from the group |
| `data/logs/goldsignals.log` | What happened and any errors |

## Development

```
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```
