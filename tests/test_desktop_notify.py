import sys

import pytest

from conftest import T0
from goldsignals.db import set_setting
from goldsignals.desktop.api import DesktopApi
from goldsignals.desktop.notify import DesktopNotifier, get_clipboard, set_clipboard
from goldsignals.models import RawMessage
from goldsignals.pipeline import Pipeline

SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"


class FakeToaster:
    def __init__(self):
        self.shown = []

    def show(self, title, lines, on_click):
        self.shown.append((title, lines, on_click))


def make(conn, settings, front_calls=None, clicks=None):
    api = DesktopApi(conn, settings, now=lambda: T0)
    toaster = FakeToaster()
    notifier = DesktopNotifier(
        toaster,
        conn,
        on_new_signal=api.note_new_signal,
        bring_to_front=(lambda: front_calls.append(1)) if front_calls is not None else None,
        on_click=(lambda key: clicks.append(key)) if clicks is not None else None,
    )
    return api, toaster, Pipeline(conn, settings, notifier, now=lambda: T0)


async def test_signal_shows_toast_and_marks_new(conn, settings):
    api, toaster, pipe = make(conn, settings)
    await pipe.on_message(RawMessage(1, T0, SIG))
    title, lines, _ = toaster.shown[0]
    assert title == "🟢 GOLD BUY — group signal"
    assert "Entry 2645.00 – 2650.00 (now) · SL 2640.00 · TP Open" in lines
    assert api.state()["signals"][0]["is_new"] is True


async def test_toast_click_reports_alert_key(conn, settings):
    clicks = []
    _, toaster, pipe = make(conn, settings, clicks=clicks)
    await pipe.on_message(RawMessage(1, T0, SIG))
    toaster.shown[0][2]()
    assert clicks == ["sig:1"]


async def test_bring_to_front_only_when_enabled(conn, settings):
    front = []
    _, _, pipe = make(conn, settings, front_calls=front)
    await pipe.on_message(RawMessage(1, T0, SIG))
    assert front == []
    set_setting(conn, "bring_to_front", "1")
    await pipe.on_message(RawMessage(2, T0, SIG))
    assert front == [1]


async def test_waiting_for_gemini_toast(conn, settings):
    api, toaster, pipe = make(conn, settings)
    await pipe.on_message(RawMessage(5, T0, "buy again if price comes back to 2650"))
    assert toaster.shown[0][0] == "⏳ A message is waiting for Gemini"
    assert toaster.shown[0][1][0].startswith("Gemini isn't set up")
    assert api.state()["signals"] == []


async def test_needs_a_look_toast():
    from goldsignals.alerts import format_check_alert
    from goldsignals.desktop.notify import DesktopNotifier

    class Toaster:
        def __init__(self):
            self.shown = []

        def show(self, title, lines, on_click):
            self.shown.append((title, lines))

    toaster = Toaster()
    await DesktopNotifier(toaster, None).send(format_check_alert("buy 4180\nsl 4190", "Gemini read a signal, but SL is wrong"), key="chk:5")
    assert toaster.shown == [("❓ A group message needs a look", ["buy 4180", "Open Messages in Gold Signals to fix its reading"])]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows clipboard")
def test_clipboard_round_trip():
    try:
        original = get_clipboard()  # put the user's clipboard back afterwards
    except OSError:
        pytest.skip("another program is holding the clipboard right now")
    try:
        set_clipboard("4175.00")
        assert get_clipboard() == "4175.00"
        set_clipboard("0.01")
        assert get_clipboard() == "0.01"
    finally:
        set_clipboard(original)


async def test_desktop_toasts_use_app_wording(conn, tmp_path):
    from goldsignals.config import Settings

    no_balance = Settings(api_id=1, api_hash="x", bot_token="", group=None, data_dir=tmp_path)
    api, toaster, pipe = make(conn, no_balance)
    await pipe.on_message(RawMessage(1, T0, SIG))
    await pipe.on_message(RawMessage(2, T0, "Move SL to BE", reply_to=1))
    shown = " ".join([t for t, _, _ in toaster.shown] + [" ".join(l) for _, l, _ in toaster.shown])
    assert "/balance" not in shown and "Settings" in shown
    assert "UTC" not in shown


def test_windows_shutdown_check():
    from goldsignals.desktop.single import windows_is_shutting_down

    assert windows_is_shutting_down() is False  # not shutting down while the tests run
