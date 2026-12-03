"""Settings: secrets from the environment / .env, everything else from config.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values


class ConfigError(Exception):
    """A setting is missing or invalid. The message says which one and how to fix it."""


@dataclass(frozen=True)
class Settings:
    api_id: int
    api_hash: str
    bot_token: str
    group: int | str | None
    data_dir: Path
    risk_pct: float = 1.0
    balance: float | None = None
    contract_size: float = 100.0
    min_lot: float = 0.01
    lot_step: float = 0.01
    late_after_minutes: int = 5
    catchup_alert_hours: int = 12
    download_photos: bool = True
    gemini_model: str = "gemini-3.5-flash-lite"  # reads the messages the rules can't (gemini.py)
    env_path: Path | None = None  # the .env file: Gemini's key is read from it whenever it's needed


_SECRET_HELP = {
    "TG_API_ID": "the api_id from my.telegram.org > API development tools",
    "TG_API_HASH": "the api_hash from my.telegram.org > API development tools",
    "TG_BOT_TOKEN": "the token @BotFather gave you",
}


def _secret(env: dict[str, str | None], name: str) -> str:
    value = (env.get(name) or "").strip()
    if not value:
        raise ConfigError(f"{name} is missing. Put {_SECRET_HELP[name]} in your .env file.")
    return value


def _group(raw: object) -> int | str | None:
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return text


def _flag(value) -> bool:
    """true/false in config.toml, also when written as text ("false", "no", "0")."""
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "no", "0", "off", "")
    return bool(value)


def load_settings(config_path: Path, env_path: Path | None = None) -> Settings:
    config_path = Path(config_path)
    env: dict[str, str | None] = {**os.environ}
    if env_path is not None and Path(env_path).exists():
        env.update(dotenv_values(env_path))

    api_id_text = _secret(env, "TG_API_ID")
    try:
        api_id = int(api_id_text)
    except ValueError:
        raise ConfigError(f"TG_API_ID must be a number, got {api_id_text!r}.") from None

    config: dict = {}
    if config_path.exists():
        try:
            with config_path.open("rb") as f:
                config = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"config.toml can't be read ({e}). Fix that line, or copy config.example.toml again.") from None

    balance = config.get("balance")
    for key in ("contract_size", "min_lot", "lot_step"):
        if key in config and not (isinstance(config[key], (int, float)) and config[key] > 0):
            raise ConfigError(f"{key} in config.toml must be a number above 0, got {config[key]!r}.")
    return Settings(
        api_id=api_id,
        api_hash=_secret(env, "TG_API_HASH"),
        bot_token=(env.get("TG_BOT_TOKEN") or "").strip(),  # only the Telegram bot commands need it
        group=_group(config.get("group")),
        data_dir=config_path.parent / config.get("data_dir", "data"),
        risk_pct=float(config.get("risk_pct", 1.0)),
        balance=float(balance) if balance is not None else None,
        contract_size=float(config.get("contract_size", 100.0)),
        min_lot=float(config.get("min_lot", 0.01)),
        lot_step=float(config.get("lot_step", 0.01)),
        late_after_minutes=int(config.get("late_after_minutes", 5)),
        catchup_alert_hours=int(config.get("catchup_alert_hours", 12)),
        download_photos=_flag(config.get("download_photos", True)),
        gemini_model=str(config.get("gemini_model") or "gemini-3.5-flash-lite").strip(),
        env_path=Path(env_path) if env_path is not None else None,
    )
