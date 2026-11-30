import pytest

from goldsignals.config import ConfigError, load_settings

SECRETS = "TG_API_ID=123\nTG_API_HASH=abc\nTG_BOT_TOKEN=1:xyz\n"


def write(tmp_path, config: str, env: str = SECRETS):
    (tmp_path / "config.toml").write_text(config, encoding="utf-8")
    (tmp_path / ".env").write_text(env, encoding="utf-8")
    return tmp_path / "config.toml", tmp_path / ".env"


def test_loads_secrets_and_config(tmp_path):
    s = load_settings(*write(tmp_path, 'group = "-1001234567890"\nrisk_pct = 0.5\n'))
    assert (s.api_id, s.api_hash, s.bot_token) == (123, "abc", "1:xyz")
    assert s.group == -1001234567890  # numeric strings become ints
    assert s.risk_pct == 0.5 and s.balance is None and s.contract_size == 100.0
    assert s.data_dir == tmp_path / "data"


def test_username_group_stays_string(tmp_path):
    s = load_settings(*write(tmp_path, 'group = "@goldsignals"\n'))
    assert s.group == "@goldsignals"


def test_empty_group_is_none(tmp_path):
    s = load_settings(*write(tmp_path, 'group = ""\n'))
    assert s.group is None


def test_missing_api_id_names_the_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("TG_API_ID", raising=False)
    paths = write(tmp_path, "", env="TG_API_HASH=abc\nTG_BOT_TOKEN=1:xyz\n")
    with pytest.raises(ConfigError, match="TG_API_ID"):
        load_settings(*paths)


def test_bot_token_is_optional(tmp_path):  # the desktop app doesn't use the Telegram bot
    s = load_settings(*write(tmp_path, "", env="TG_API_ID=123\nTG_API_HASH=abc\n"))
    assert s.bot_token == ""


def test_bad_numbers_are_explained(tmp_path):
    with pytest.raises(ConfigError, match="contract_size"):
        load_settings(*write(tmp_path, "contract_size = 0\n"))
    with pytest.raises(ConfigError, match="lot_step"):
        load_settings(*write(tmp_path, "lot_step = -1\n"))


def test_download_photos_as_text(tmp_path):
    assert load_settings(*write(tmp_path, 'download_photos = "false"\n')).download_photos is False


def test_broken_config_file_is_explained(tmp_path):
    with pytest.raises(ConfigError, match="config.toml"):
        load_settings(*write(tmp_path, "group = \n"))
