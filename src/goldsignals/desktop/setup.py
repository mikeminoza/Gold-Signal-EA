"""First-run setup inside the desktop app: Telegram keys, login, and the group to read.

Values go into the same `.env` and `config.toml` the command line uses, so both stay in step.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable
from pathlib import Path

from dotenv import dotenv_values

_HASH_RE = re.compile(r"^[0-9a-fA-F]{32}$")


def update_env_file(path: Path, values: dict[str, str]) -> None:
    """Set KEY=value lines in a .env file, keeping every other line as it was."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    remaining = dict(values)
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            out.append(f"{key}={remaining.pop(key)}")
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in remaining.items()]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def update_config_value(path: Path, key: str, toml_value: str) -> None:
    """Set a top-level `key = value` line in config.toml, keeping everything else."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    for i, line in enumerate(lines):
        if pattern.match(line):
            lines[i] = f"{key} = {toml_value}"
            break
    else:
        lines.insert(0, f"{key} = {toml_value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def mark_signed_in(data_dir: Path) -> None:
    """Record that a Telegram sign-in succeeded (the .session file alone doesn't prove it)."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "user.authorized").write_text("signed in", encoding="utf-8")


def _friendly(e: Exception) -> str:
    """A message for errors without a specific one."""
    from telethon import errors

    if isinstance(e, errors.FloodWaitError):
        return f"Telegram asks you to wait {e.seconds} seconds before trying again."
    if isinstance(e, (OSError, ConnectionError)):
        return "Couldn't reach Telegram. Check your internet connection."
    if isinstance(e, errors.RPCError):
        return f"Telegram said: {e.message if hasattr(e, 'message') else e}"
    return f"Something went wrong: {e}"


def _default_client(api_id: int, api_hash: str, session: Path):
    from telethon import TelegramClient

    return TelegramClient(str(session), api_id, api_hash)


class SetupFlow:
    def __init__(self, config_path: Path, client_factory: Callable[[int, str, Path], object] = _default_client):
        self.config_path = Path(config_path)
        self.env_path = self.config_path.parent / ".env"
        self.client_factory = client_factory
        self._client = None
        self._phone: str | None = None
        self._phone_code_hash: str | None = None

    # --- where things are ------------------------------------------------------------------

    def _config(self) -> dict:
        if not self.config_path.exists():
            return {}
        with self.config_path.open("rb") as f:
            return tomllib.load(f)

    def _data_dir(self) -> Path:
        return self.config_path.parent / self._config().get("data_dir", "data")

    def _session(self) -> Path:
        return self._data_dir() / "user"

    def _marker(self) -> Path:
        """Written only after a sign-in succeeds: Telethon creates the .session file before that."""
        return self._data_dir() / "user.authorized"

    def _keys(self) -> tuple[int, str] | None:
        env = dotenv_values(self.env_path) if self.env_path.exists() else {}
        api_id, api_hash = (env.get("TG_API_ID") or "").strip(), (env.get("TG_API_HASH") or "").strip()
        return (int(api_id), api_hash) if api_id.isdigit() and api_hash else None

    def _group(self) -> int | str | None:
        raw = str(self._config().get("group", "")).strip()
        if not raw:
            return None
        return int(raw) if raw.lstrip("-").isdigit() else raw

    def status(self) -> dict:
        has_keys = self._keys() is not None
        logged_in = self._session().with_suffix(".session").exists() and self._marker().exists()
        group = self._group()
        return {"has_keys": has_keys, "logged_in": logged_in, "group": group, "ready": has_keys and logged_in and group is not None}

    # --- steps -------------------------------------------------------------------------------

    async def save_api_keys(self, api_id: str, api_hash: str) -> dict:
        api_id, api_hash = str(api_id).strip(), str(api_hash).strip()
        if not api_id.isdigit():
            return {"ok": False, "error": "The api_id is a number, like 1234567."}
        if not _HASH_RE.match(api_hash):
            return {"ok": False, "error": "The api_hash is 32 letters and digits, copied from my.telegram.org."}
        if self._keys() != (int(api_id), api_hash):
            self._marker().unlink(missing_ok=True)  # different keys: sign in again
        update_env_file(self.env_path, {"TG_API_ID": api_id, "TG_API_HASH": api_hash})
        await self.close()  # new keys need a new client
        return {"ok": True}

    async def _connected(self):
        if self._client is None:
            keys = self._keys()
            if keys is None:
                raise RuntimeError("save the api keys first")
            self._data_dir().mkdir(parents=True, exist_ok=True)
            self._client = self.client_factory(keys[0], keys[1], self._session())
            await self._client.connect()
        return self._client

    async def send_code(self, phone: str) -> dict:
        from telethon import errors

        phone = re.sub(r"[\s()-]", "", str(phone))
        try:
            client = await self._connected()
            sent = await client.send_code_request(phone)
        except errors.PhoneNumberInvalidError:
            return {"ok": False, "error": "That phone number isn't valid. Include the country code, e.g. +63 917 123 4567."}
        except errors.ApiIdInvalidError:
            return {"ok": False, "error": "Telegram didn't accept the api_id / api_hash. Check them on my.telegram.org."}
        except errors.FloodWaitError as e:
            return {"ok": False, "error": f"Telegram asks you to wait {e.seconds} seconds before trying again."}
        except Exception as e:
            return {"ok": False, "error": _friendly(e)}
        self._phone, self._phone_code_hash = phone, sent.phone_code_hash
        return {"ok": True}

    async def sign_in(self, code: str) -> dict:
        from telethon import errors

        try:
            client = await self._connected()
            me = await client.sign_in(phone=self._phone, code=str(code).strip(), phone_code_hash=self._phone_code_hash)
        except errors.SessionPasswordNeededError:
            return {"ok": False, "needs_password": True}
        except errors.PhoneCodeInvalidError:
            return {"ok": False, "error": "That code isn't right. Check the code Telegram sent you."}
        except errors.PhoneCodeExpiredError:
            return {"ok": False, "error": "That code has expired. Send a new one."}
        except Exception as e:
            return {"ok": False, "error": _friendly(e)}
        return self._signed_in(me)

    async def sign_in_password(self, password: str) -> dict:
        from telethon import errors

        try:
            client = await self._connected()
            me = await client.sign_in(password=password)
        except errors.PasswordHashInvalidError:
            return {"ok": False, "error": "That password isn't right. It's your Telegram 2-step verification password."}
        except Exception as e:
            return {"ok": False, "error": _friendly(e)}
        return self._signed_in(me)

    def _signed_in(self, me) -> dict:
        mark_signed_in(self._data_dir())
        return {"ok": True, "name": getattr(me, "first_name", "") or ""}

    async def list_groups(self) -> dict:
        from telethon import errors

        try:
            client = await self._connected()
            groups = [{"id": d.id, "name": d.name} async for d in client.iter_dialogs() if d.is_group or d.is_channel]
        except (errors.AuthKeyUnregisteredError, errors.UnauthorizedError):
            self._marker().unlink(missing_ok=True)
            return {"ok": False, "needs_login": True, "error": "Telegram needs you to sign in again."}
        except Exception as e:
            return {"ok": False, "error": _friendly(e)}
        return {"ok": True, "groups": groups}

    def choose_group(self, group_id: int) -> dict:
        update_config_value(self.config_path, "group", f'"{int(group_id)}"')
        return {"ok": True}

    async def close(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
            self._client = None
