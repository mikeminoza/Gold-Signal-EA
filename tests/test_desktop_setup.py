from types import SimpleNamespace

from telethon import errors

from goldsignals.config import load_settings
from goldsignals.desktop.setup import SetupFlow

HASH = "0123456789abcdef0123456789abcdef"


class FakeClient:
    """Stands in for Telethon's TelegramClient during setup."""

    def __init__(self, session_path, script):
        self.session_path = session_path
        self.script = script  # what sign_in should do
        self.disconnected = False

    async def connect(self):
        return None

    async def send_code_request(self, phone):
        if phone == "+000":
            raise errors.PhoneNumberInvalidError(request=None)
        return SimpleNamespace(phone_code_hash="hash-1")

    async def sign_in(self, phone=None, code=None, phone_code_hash=None, password=None):
        if password is not None:
            if password != "right":
                raise errors.PasswordHashInvalidError(request=None)
        elif code == "00000":
            raise errors.PhoneCodeInvalidError(request=None)
        elif self.script == "needs-password":
            raise errors.SessionPasswordNeededError(request=None)
        self.session_path.with_suffix(".session").write_text("session")
        return SimpleNamespace(first_name="Mike")

    async def iter_dialogs(self):
        for d in [
            SimpleNamespace(id=-1001, name="Gold VIP Signals", is_group=True, is_channel=False),
            SimpleNamespace(id=-1002, name="News channel", is_group=False, is_channel=True),
            SimpleNamespace(id=42, name="Mum", is_group=False, is_channel=False),
        ]:
            yield d

    async def disconnect(self):
        self.disconnected = True


def flow(tmp_path, script="ok"):
    (tmp_path / ".env").write_text("TG_BOT_TOKEN=1:keep\n", encoding="utf-8")
    (tmp_path / "config.toml").write_text('group = ""\nrisk_pct = 0.5\n', encoding="utf-8")
    return SetupFlow(tmp_path / "config.toml", client_factory=lambda api_id, api_hash, session: FakeClient(session, script))


async def test_full_setup_writes_env_and_config(tmp_path):
    f = flow(tmp_path)
    assert f.status() == {"has_keys": False, "logged_in": False, "group": None, "ready": False}
    assert await f.save_api_keys("123456", HASH) == {"ok": True}
    assert (await f.send_code("+639171234567"))["ok"] is True
    assert await f.sign_in("12345") == {"ok": True, "name": "Mike"}
    groups = await f.list_groups()
    assert groups == {"ok": True, "groups": [{"id": -1001, "name": "Gold VIP Signals"}, {"id": -1002, "name": "News channel"}]}
    assert f.choose_group(-1001) == {"ok": True}
    assert f.status() == {"has_keys": True, "logged_in": True, "group": -1001, "ready": True}
    s = load_settings(tmp_path / "config.toml", tmp_path / ".env")
    assert (s.api_id, s.api_hash, s.bot_token, s.group, s.risk_pct) == (123456, HASH, "1:keep", -1001, 0.5)


async def test_bad_keys_rejected(tmp_path):
    f = flow(tmp_path)
    assert (await f.save_api_keys("abc", HASH))["ok"] is False
    assert (await f.save_api_keys("123", "short"))["ok"] is False
    assert f.status()["has_keys"] is False


async def test_invalid_phone_message(tmp_path):
    f = flow(tmp_path)
    await f.save_api_keys("123456", HASH)
    r = await f.send_code("+000")
    assert r["ok"] is False and "country code" in r["error"]


async def test_wrong_code_then_right(tmp_path):
    f = flow(tmp_path)
    await f.save_api_keys("123456", HASH)
    await f.send_code("+639171234567")
    r = await f.sign_in("00000")
    assert r["ok"] is False and "code" in r["error"].lower()
    assert (await f.sign_in("12345"))["ok"] is True


async def test_two_step_password(tmp_path):
    f = flow(tmp_path, script="needs-password")
    await f.save_api_keys("123456", HASH)
    await f.send_code("+639171234567")
    assert await f.sign_in("12345") == {"ok": False, "needs_password": True}
    assert (await f.sign_in_password("wrong"))["ok"] is False
    assert await f.sign_in_password("right") == {"ok": True, "name": "Mike"}


async def test_close_disconnects(tmp_path):
    f = flow(tmp_path)
    await f.save_api_keys("123456", HASH)
    await f.send_code("+639171234567")
    client = f._client
    await f.close()
    assert client.disconnected is True


class RealisticClient(FakeClient):
    """Like Telethon: the session file appears as soon as the client is built, before any sign-in."""

    def __init__(self, session_path, script):
        super().__init__(session_path, script)
        session_path.with_suffix(".session").write_text("created-on-construct")


def realistic_flow(tmp_path, script="ok"):
    (tmp_path / ".env").write_text("", encoding="utf-8")
    (tmp_path / "config.toml").write_text('group = ""\n', encoding="utf-8")
    return SetupFlow(tmp_path / "config.toml", client_factory=lambda api_id, api_hash, session: RealisticClient(session, script))


async def test_session_file_alone_does_not_mean_logged_in(tmp_path):  # review C1
    f = realistic_flow(tmp_path)
    await f.save_api_keys("123456", HASH)
    await f.send_code("+639171234567")
    assert SetupFlow(tmp_path / "config.toml").status()["logged_in"] is False
    await f.sign_in("12345")
    assert SetupFlow(tmp_path / "config.toml").status()["logged_in"] is True


async def test_unexpected_errors_become_messages(tmp_path):  # review I4
    class Flooding(FakeClient):
        async def sign_in(self, **kwargs):
            raise errors.FloodWaitError(request=None, capture=30)

        async def iter_dialogs(self):
            raise ConnectionError("network down")
            yield  # pragma: no cover

    (tmp_path / ".env").write_text("", encoding="utf-8")
    (tmp_path / "config.toml").write_text('group = ""\n', encoding="utf-8")
    f = SetupFlow(tmp_path / "config.toml", client_factory=lambda a, h, s: Flooding(s, "ok"))
    await f.save_api_keys("123456", HASH)
    await f.send_code("+639171234567")
    r = await f.sign_in("12345")
    assert r["ok"] is False and "30 seconds" in r["error"]
    r = await f.sign_in_password("x")
    assert r["ok"] is False
    g = await f.list_groups()
    assert g["ok"] is False and "internet" in g["error"].lower()


def test_cli_login_counts_as_signed_in(tmp_path):
    from goldsignals.desktop.setup import mark_signed_in

    data = tmp_path / "data"
    mark_signed_in(data)
    assert (data / "user.authorized").exists()
