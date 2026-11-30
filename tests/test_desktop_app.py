import shutil
from pathlib import Path

from goldsignals.desktop.app import Bridge

ROOT = Path(__file__).resolve().parents[1]
SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"


class FakeToaster:
    def __init__(self):
        self.shown = []

    def show(self, title, lines, on_click):
        self.shown.append((title, lines, on_click))


class FakeEngine:
    started = 0

    def __init__(self, serve, on_status=None, keep_alive=True):
        self.status = {"state": "connecting", "detail": "", "group": None}

    def start(self):
        FakeEngine.started += 1

    def stop(self):
        pass

    def join(self, timeout=None):
        pass


def bridge(tmp_path, copied=None):
    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    toaster = FakeToaster()
    b = Bridge(
        tmp_path / "config.toml",
        toaster=toaster,
        engine_factory=FakeEngine,
        clipboard=(lambda text: copied.append(text)) if copied is not None else (lambda text: None),
    )
    return b, toaster


def test_opens_in_practice_mode_before_setup(tmp_path):
    b, _ = bridge(tmp_path)
    s = b.state()
    assert s["mode"] == "practice" and s["setup"]["ready"] is False
    assert (tmp_path / "config.toml").exists()  # created from the example


def test_practice_post_shows_signal_and_toast(tmp_path):
    b, toaster = bridge(tmp_path)
    b.set_balance(1000)
    assert b.practice_post(SIG) == {"ok": True, "kind": "signal"}
    s = b.state()
    assert s["signals"][0]["entry_low"] == 2645.0 and s["signals"][0]["is_new"] is True
    assert toaster.shown[0][0] == "🟢 GOLD BUY — group signal"


def test_toast_click_selects_that_signal_once(tmp_path):
    b, toaster = bridge(tmp_path)
    b.practice_post(SIG)
    toaster.shown[0][2]()  # the user clicks the notification
    assert b.state()["select"] == 1
    assert b.state()["select"] is None


def test_live_mode_needs_setup(tmp_path):
    b, _ = bridge(tmp_path)
    r = b.set_mode("live")
    assert r["ok"] is False and "Set up Telegram" in r["error"]
    assert b.state()["mode"] == "practice"


def test_live_mode_starts_the_reader_when_set_up(tmp_path):
    (tmp_path / ".env").write_text("TG_API_ID=123\nTG_API_HASH=0123456789abcdef0123456789abcdef\n", encoding="utf-8")
    (tmp_path / "config.toml").write_text('group = "-1001"\n', encoding="utf-8")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "user.session").write_text("x")
    before = FakeEngine.started
    b, _ = bridge(tmp_path)
    assert b.state()["mode"] == "live" and FakeEngine.started == before + 1
    assert b.state()["status"]["state"] == "connecting"


def test_copy_uses_clipboard(tmp_path):
    copied = []
    b, _ = bridge(tmp_path, copied)
    assert b.copy("4175.00") == {"ok": True}
    assert copied == ["4175.00"]


def test_internal_objects_are_not_exposed_to_the_window(tmp_path):
    b, _ = bridge(tmp_path)
    public = {name for name in vars(b) if not name.startswith("_")}
    assert public == set()  # pywebview exposes public attributes to JavaScript
