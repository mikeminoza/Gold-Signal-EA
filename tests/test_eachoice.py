"""The app's "Which EA trades" switch: the file both EAs read (eachoice.py)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from goldsignals import eachoice
from goldsignals.eachoice import CHOICES, ChoiceWriter, choice_path, read_choice_file, render_choice

NOW = datetime(2026, 12, 3, 9, 41, 7, tzinfo=UTC)


def mt5_appdata(tmp_path):
    """An APPDATA where some MT5 was installed (MT5's shared folder exists)."""
    (tmp_path / "MetaQuotes" / "Terminal" / "Common").mkdir(parents=True)
    return tmp_path


def writer(appdata):
    return ChoiceWriter(appdata, now=lambda: NOW, sleep=lambda s: None)


def test_render_choice():
    assert render_choice("copier", NOW) == "version=1\r\nuse=copier\r\ntime_utc=2026-12-03 09:41:07\r\n"


def test_ensure_writes_when_missing_and_skips_when_same(tmp_path):
    appdata = mt5_appdata(tmp_path)
    w = writer(appdata)
    assert w.ensure("zone") is True
    assert read_choice_file(appdata) == "zone"
    assert choice_path(appdata).read_bytes().startswith(b"version=1\r\nuse=zone\r\n")
    assert w.ensure("zone") is False
    assert w.error is None


def test_ensure_rewrites_a_different_or_deleted_file(tmp_path):
    appdata = mt5_appdata(tmp_path)
    w = writer(appdata)
    w.ensure("zone")
    assert w.ensure("none") is True
    assert read_choice_file(appdata) == "none"
    choice_path(appdata).unlink()
    assert w.ensure("none") is True
    assert read_choice_file(appdata) == "none"


def test_no_mt5_no_file_then_written_when_mt5_appears(tmp_path):
    w = writer(tmp_path)
    assert w.ensure("copier") is False
    assert not (tmp_path / "MetaQuotes").exists()
    assert read_choice_file(tmp_path) is None
    mt5_appdata(tmp_path)
    assert w.ensure("copier") is True
    assert read_choice_file(tmp_path) == "copier"


def test_a_failed_write_is_reported_not_raised(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(eachoice, "replace_file", refuse)
    w = writer(mt5_appdata(tmp_path))
    assert w.ensure("zone") is False
    assert "ea_choice.txt" in w.error


def test_unknown_choice_is_refused(tmp_path):
    with pytest.raises(ValueError):
        writer(mt5_appdata(tmp_path)).ensure("both")


MQL5 = Path(__file__).resolve().parents[1] / "mql5"


def test_both_eas_share_the_choice_file():
    copier = (MQL5 / "GoldGroupCopier" / "Choice.mqh").read_bytes()
    zone = (MQL5 / "GoldZoneSignals" / "Choice.mqh").read_bytes()
    assert copier == zone
    text = copier.decode("ascii")
    assert '#define CHOICE_FILE "GoldSignals\\\\ea_choice.txt"' in text
    for use in CHOICES:
        assert f'"{use}"' in text
    assert '#define CHOICE_ME "copier"' in (MQL5 / "GoldGroupCopier.mq5").read_text(encoding="utf-8")
    assert '#define CHOICE_ME "zone"' in (MQL5 / "GoldZoneSignals.mq5").read_text(encoding="utf-8")
    for ea in ("GoldGroupCopier", "GoldZoneSignals"):
        assert '"app_choice="' in (MQL5 / ea / "Status.mqh").read_text(encoding="utf-8")


# --- the app's own Auto trade switch: a request in the same file ---------------------------------------

def test_an_auto_trade_request_is_written_with_the_choice(tmp_path):
    from goldsignals.eachoice import AutoRequest, read_choice_values

    appdata = mt5_appdata(tmp_path)
    w = writer(appdata)
    w.ensure("copier")
    ask = AutoRequest(True, "copier", "87654321", 1796290867)
    assert w.ensure("copier", ask) is True
    assert choice_path(appdata).read_bytes() == (
        b"version=1\r\nuse=copier\r\ntime_utc=2026-12-03 09:41:07\r\n"
        b"auto=on\r\nauto_ea=copier\r\nauto_account=87654321\r\nauto_id=1796290867\r\n")
    assert w.ensure("copier", ask) is False  # the same request isn't written twice
    assert w.ensure("copier", AutoRequest(False, "copier", "87654321", 1796290900)) is True
    assert read_choice_values(appdata)["auto"] == "off"
    assert w.ensure("copier") is True and "auto" not in read_choice_values(appdata)  # no request: the lines go


def test_both_eas_read_the_auto_trade_request_and_answer_it():
    """The EA side, pinned: the request is read from the choice file, done once while new, for this EA and this
    account only, never asking in MT5; and the answer goes to the status file."""
    for name, prefix in (("GoldGroupCopier", "GGC"), ("GoldZoneSignals", "GZS")):
        choice = (MQL5 / name / "Choice.mqh").read_text(encoding="utf-8")
        trade = (MQL5 / name / "Trade.mqh").read_text(encoding="utf-8")
        status = (MQL5 / name / "Status.mqh").read_text(encoding="utf-8")
        for key in ("auto=", "auto_ea=", "auto_account=", "auto_id="):
            assert f'ChoiceValue(s, "{key}", v)' in choice
        assert "g_choiceAutoEa != CHOICE_ME" in trade and f'"{prefix}_APPID"' in trade
        assert "age > AUTO_APP_FRESH || age < -AUTO_APP_FRESH" in trade
        assert 'AccountInfoInteger(ACCOUNT_LOGIN)) != g_choiceAutoAccount' in trade
        assert "if(!fromApp && MessageBox(" in trade and "AutoSetOn(on, why, true)" in trade
        assert '"app_auto=" + StatusAscii(g_autoAppResult)' in status
