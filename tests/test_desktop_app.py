import shutil
from pathlib import Path

from goldsignals import ealist
from goldsignals.desktop.app import Bridge
from goldsignals.eachoice import read_choice_file
from goldsignals.zoneea import NO_MT5

ROOT = Path(__file__).resolve().parents[1]
SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"


class FakeToaster:
    def __init__(self):
        self.shown = []

    def show(self, title, lines, on_click):
        self.shown.append((title, lines, on_click))


class NullLink:
    """Tests never touch the real MT5 terminal."""

    def status(self):
        return {"state": "not_installed", "detail": "", "account": None, "symbol": None}

    def price(self):
        return None


class FakeEngine:
    started = 0

    def __init__(self, serve, on_status=None, keep_alive=True):
        self.status = {"state": "connecting", "detail": "", "group": None}

    def start(self):
        FakeEngine.started += 1

    def stop(self, timeout=5.0):
        pass

    def join(self, timeout=None):
        pass


def bridge(tmp_path, copied=None, **kw):
    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    toaster = FakeToaster()
    b = Bridge(
        tmp_path / "config.toml",
        toaster=toaster,
        engine_factory=FakeEngine,
        clipboard=(lambda text: copied.append(text)) if copied is not None else (lambda text: None),
        mt5=NullLink(),
        start_poller=False,
        ea_appdata=tmp_path,  # never this PC's real %APPDATA% (MT5's folders)
        **{"fetch_ea": no_github, **kw},  # never a real git pull
    )
    return b, toaster


def no_github():
    return {"pulled": False, "note": "It's the newest version on GitHub.", "app_changed": False}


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
    (tmp_path / "data" / "user.authorized").write_text("signed in")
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


def make_ready(tmp_path, group="-1001"):
    (tmp_path / ".env").write_text("TG_API_ID=123\nTG_API_HASH=0123456789abcdef0123456789abcdef\n", encoding="utf-8")
    (tmp_path / "config.toml").write_text(f'group = "{group}"\n', encoding="utf-8")
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "user.session").write_text("x")
    (tmp_path / "data" / "user.authorized").write_text("signed in")


class RecordingEngine(FakeEngine):
    alive = []

    def __init__(self, serve, on_status=None, keep_alive=True):
        import time

        time.sleep(0.05)  # widen the window for a double click
        super().__init__(serve, on_status, keep_alive)
        self.stopped = False

    def start(self):
        RecordingEngine.alive.append(self)

    def stop(self, timeout=5.0):
        self.stopped = True


def test_each_group_gets_its_own_database(tmp_path):  # review C2
    make_ready(tmp_path, "-1001")
    b, _ = bridge(tmp_path)
    first = b._db_path
    b.setup_choose_group(-1002)
    assert b._db_path != first and "1002" in b._db_path.name and "1001" in first.name


def test_settings_survive_switching_to_live(tmp_path):  # review I3
    b, _ = bridge(tmp_path)
    b.set_balance(5000)
    b.set_risk(0.5)
    make_ready(tmp_path)
    assert b.set_mode("live")["ok"] is True
    s = b.state()["settings"]
    assert (s["balance"], s["risk_pct"]) == (5000.0, 0.5)


def test_setup_pauses_the_reader_first(tmp_path):  # review I2
    make_ready(tmp_path)
    RecordingEngine.alive.clear()
    events = []

    class SetupClient:
        def __init__(self, *a):
            events.append(("client", [e.stopped for e in RecordingEngine.alive]))

        async def connect(self):
            pass

        async def send_code_request(self, phone):
            from types import SimpleNamespace
            return SimpleNamespace(phone_code_hash="h")

        async def disconnect(self):
            pass

    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    b = Bridge(tmp_path / "config.toml", toaster=FakeToaster(), engine_factory=RecordingEngine,
               clipboard=lambda t: None, setup_client_factory=SetupClient, mt5=NullLink(), start_poller=False,
               ea_appdata=tmp_path)
    assert b.setup_send_code("+639171234567")["ok"] is True
    assert events == [("client", [True])]  # the reader was stopped before the setup client existed
    assert b.state()["status"]["state"] == "paused"
    b.setup_cancel()
    assert len([e for e in RecordingEngine.alive if not e.stopped]) == 1  # reading again


def test_double_click_starts_one_reader(tmp_path):  # review I5
    import threading

    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    b = Bridge(tmp_path / "config.toml", toaster=FakeToaster(), engine_factory=RecordingEngine, clipboard=lambda t: None,
               mt5=NullLink(), start_poller=False, ea_appdata=tmp_path)
    make_ready(tmp_path)
    RecordingEngine.alive.clear()
    threads = [threading.Thread(target=b.set_mode, args=("live",)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len([e for e in RecordingEngine.alive if not e.stopped]) == 1


class FakeLink:
    def __init__(self, bid=2646.8, ask=2647.0):
        self.bid, self.ask = bid, ask
        self.placed = []

    def status(self):
        return {"state": "ready", "detail": "", "symbol": "XAUUSD",
                "account": {"login": "•••567", "server": "Demo", "currency": "USD", "balance": 1000.0, "demo": True, "hedging": True}}

    def price(self):
        return {"bid": self.bid, "ask": self.ask, "time": 0}

    def place_order(self, direction, lots, sl, tp=None, comment=""):
        self.placed.append((direction, lots, sl, tp))
        return {"ok": True, "ticket": 9001, "price": self.ask}


GOLD = "Gold buy now @ 2645-2650\nSL: 2640\nTP: Open"


def trading_bridge(tmp_path, link=None):
    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    toaster = FakeToaster()
    b = Bridge(tmp_path / "config.toml", toaster=toaster, engine_factory=FakeEngine, clipboard=lambda t: None,
               mt5=link or FakeLink(), start_poller=False, ea_appdata=tmp_path)
    b.set_balance(1000)
    return b, toaster


def test_snapshot_taken_when_a_signal_arrives(tmp_path):
    from goldsignals.db import connect

    b, _ = trading_bridge(tmp_path)
    b._poll_once()  # the poller has a price
    b.practice_post(GOLD)
    conn = connect(tmp_path / "data" / "practice.db")
    assert conn.execute("SELECT bid, ask FROM signal_snapshots WHERE message_id = 1").fetchone() == (2646.8, 2647.0)


def test_poll_feeds_entry_check_and_outcomes(tmp_path):
    from goldsignals.db import connect
    from goldsignals.eadata import outcome

    link = FakeLink()
    b, _ = trading_bridge(tmp_path, link)
    b.practice_post(GOLD)
    link.bid, link.ask = 2655.8, 2656.0
    b._poll_once()
    assert b.state()["signals"][0]["check"]["state"] == "late"
    assert outcome(connect(tmp_path / "data" / "practice.db"), 1)["best"] == 2655.8


def test_clicking_an_update_toast_selects_its_signal(tmp_path):
    b, toaster = trading_bridge(tmp_path)
    b.practice_post(GOLD)
    b.practice_post("Move SL to BE")
    toaster.shown[-1][2]()  # the update's notification
    assert b.state()["select"] == 1


def test_place_order_through_the_bridge(tmp_path):
    link = FakeLink()
    b, _ = trading_bridge(tmp_path, link)
    b.practice_post(GOLD)
    assert b.prepare_order(1)["order"]["lots"] == 0.01
    assert b.place_order(1, 0.01, b.prepare_order(1)["confirm"]) == {"ok": True, "ticket": 9001, "price": 2647.0}
    assert link.placed == [("buy", 0.01, 2640.0, 2654.0)]  # "TP: open": a TP at 1x the risk (ask 2647, SL 2640)
    b.set_open_tp_target(False)
    b.place_order(1, 0.01, b.prepare_order(1)["confirm"])
    assert link.placed[-1] == ("buy", 0.01, 2640.0, None)


def test_export_ea_writes_into_data_exports(tmp_path):
    b, _ = trading_bridge(tmp_path)
    b.practice_post(GOLD)
    r = b.export_ea()
    assert r["ok"] and r["rows"] == 1 and "exports" in r["path"]


def test_start_with_windows_toggle(tmp_path):
    from goldsignals.desktop import startup

    store = {}
    reg = startup.FakeRegistry(store)
    b, _ = trading_bridge(tmp_path)
    b._startup = startup.Startup(tmp_path / "config.toml", registry=reg)
    assert b.state()["start_with_windows"] is False
    b.set_start_with_windows(True)
    assert b.state()["start_with_windows"] is True
    command = store["Gold Signals"]
    assert "-m goldsignals --config" in command and command.endswith(" app") and str(tmp_path / "config.toml") in command
    b.set_start_with_windows(False)
    assert "Gold Signals" not in store


def test_hiding_the_window_resumes_a_paused_reader(tmp_path):  # review2 I8
    make_ready(tmp_path)
    RecordingEngine.alive.clear()
    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    b = Bridge(tmp_path / "config.toml", toaster=FakeToaster(), engine_factory=RecordingEngine, clipboard=lambda t: None,
               mt5=NullLink(), start_poller=False, ea_appdata=tmp_path)
    b._pause_for_setup()
    assert b.state()["status"]["state"] == "paused"
    b._before_hide()
    assert len([e for e in RecordingEngine.alive if not e.stopped]) == 1


def test_no_snapshot_for_a_late_signal(tmp_path):  # review2 I10
    from datetime import UTC, datetime, timedelta

    from goldsignals.db import connect
    from goldsignals.models import RawMessage
    import asyncio

    b, _ = trading_bridge(tmp_path)
    b._poll_once()
    late = RawMessage(1, datetime.now(UTC) - timedelta(minutes=30), GOLD, captured_live=True)
    asyncio.run(b._practice.on_message(late))
    conn = connect(tmp_path / "data" / "practice.db")
    assert conn.execute("SELECT COUNT(*) FROM signal_snapshots").fetchone()[0] == 0


def test_single_instance():  # review2 I9
    from goldsignals.desktop.single import acquire, release

    name = "GoldSignalsTest-" + str(id(object()))
    first = acquire(name)
    assert first is not None
    assert acquire(name) is None  # a second copy is refused
    release(first)
    again = acquire(name)
    assert again is not None
    release(again)


def test_backup_now_and_when_due(tmp_path):
    b, _ = trading_bridge(tmp_path)
    b.practice_post(GOLD)
    assert b.set_backup_dir(str(tmp_path / "backups"))["ok"] is True
    r = b.backup_now()
    assert r["ok"] is True and (tmp_path / "backups").exists()
    state = b.state()["backup"]
    assert state["dir"] == str(tmp_path / "backups") and state["last_at"] is not None and state["error"] is None
    assert b._backup_if_due() is False  # just backed up: not due again for a day
    assert len(list((tmp_path / "backups").glob("GoldSignals-backup-*.zip"))) == 1


def test_backup_without_a_folder_explains(tmp_path, monkeypatch):
    import goldsignals.desktop.app as app_module

    monkeypatch.setattr(app_module, "default_backup_dir", lambda: None)
    b, _ = trading_bridge(tmp_path)
    r = b.backup_now()
    assert r["ok"] is False and "folder" in r["error"]


def test_guide_tracks_progress(tmp_path):
    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    b = Bridge(tmp_path / "config.toml", toaster=FakeToaster(), engine_factory=FakeEngine, clipboard=lambda t: None,
               mt5=FakeLink(), start_poller=False, ea_appdata=tmp_path)
    from goldsignals.desktop import startup

    b._startup = startup.Startup(tmp_path / "config.toml", registry=startup.FakeRegistry({}))
    g = b.state()["guide"]
    assert g == {"balance_set": False, "practice_tried": False, "keys_saved": False, "telegram_ready": False,
                 "mt5_ready": False, "demo_order": False, "start_with_windows": False, "backup_done": False,
                 "gemini_ready": False, "dismissed": False, "ea_installed": False, "ea_push_ready": False, "ea_attached": False,
                 "ea_push_arrived": False, "ea_auto": False}
    b.set_balance(1000)
    b.practice_post(GOLD)
    b._poll_once()
    b.place_order(1, 0.01, b.prepare_order(1)["confirm"])  # FakeLink is a DEMO account
    b.set_start_with_windows(True)
    b.set_backup_dir(str(tmp_path / "backups"))
    b.backup_now()
    b.set_guide_dismissed(True)
    g = b.state()["guide"]
    assert g["balance_set"] and g["practice_tried"] and g["mt5_ready"] and g["demo_order"]
    assert g["start_with_windows"] and g["backup_done"] and g["dismissed"]
    assert not g["telegram_ready"]


# The GoldZoneSignals EA's status file, as the EA writes it (mql5/GoldZoneSignals/Status.mqh)
EA_STATUS = ("version=1\r\ntime_utc={now}\r\naccount=87654321\r\nserver=MetaQuotes-Demo\r\ndemo=1\r\nsymbol=XAUUSD\r\n"
             "push=1\r\nmqid=1\r\nalgo=1\r\nauto=0\r\nlast_signal_utc=\r\n")


def test_zone_ea_status_and_guide(tmp_path):
    from datetime import UTC, datetime

    b, _ = bridge(tmp_path)
    s = b.state()
    assert s["zone_ea"]["seen"] is False and s["zone_ea"]["installed"] is False
    assert s["zone_ea"]["problem"] == "The EA hasn't run yet: attach GoldZoneSignals to an XAUUSD chart."
    assert b.install_zone_ea()["ok"] is False  # no MT5 under tmp_path: explained, nothing copied

    status = tmp_path / "MetaQuotes" / "Terminal" / "Common" / "Files" / "GoldSignals" / "ea.txt"
    status.parent.mkdir(parents=True)
    status.write_bytes(EA_STATUS.format(now=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")).encode())
    s = b.state()
    ea = s["zone_ea"]
    assert ea["fresh"] and ea["push_ready"] and ea["problem"] is None and ea["account"] == "87654321"
    g = s["guide"]
    assert g["ea_attached"] and g["ea_push_ready"]
    assert not ea["installed"] and g["ea_installed"]  # seen running, so installed some other way (by hand)
    assert not g["ea_push_arrived"] and not g["ea_auto"]

    assert b.set_ea_push_arrived() == {"ok": True}
    assert b.state()["guide"]["ea_push_arrived"] is True


def test_busy_status_file_keeps_the_last_good_status(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    status = tmp_path / "MetaQuotes" / "Terminal" / "Common" / "Files" / "GoldSignals" / "ea.txt"
    status.parent.mkdir(parents=True)
    status.write_bytes(EA_STATUS.format(now=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")).encode())
    b, _ = bridge(tmp_path)
    assert b.state()["zone_ea"]["fresh"] is True
    real_read = Path.read_bytes

    def busy(self):  # MT5 is swapping in the new file: a sharing violation
        if self.name == "ea.txt":
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", busy)
    ea = b.state()["zone_ea"]
    assert ea["seen"] and ea["fresh"] and ea["problem"] is None
    monkeypatch.setattr(Path, "read_bytes", real_read)
    status.unlink()
    assert b.state()["zone_ea"]["seen"] is False  # really gone


def test_install_zone_ea_through_the_bridge(tmp_path):
    program = tmp_path / "MT5"
    program.mkdir()
    (program / "MetaEditor64.exe").write_bytes(b"")
    data = tmp_path / "MetaQuotes" / "Terminal" / "ABC123"
    (data / "MQL5").mkdir(parents=True)
    (data / "origin.txt").write_text(str(program), encoding="utf-16")
    compiled = []

    def fake_compile(metaeditor, mq5):  # never the real MetaEditor
        compiled.append((metaeditor, mq5))
        mq5.with_suffix(".ex5").write_bytes(b"ex5")
        return True, ""

    fetched = []

    def fake_fetch():  # GitHub first, then the copy
        fetched.append(len(compiled))
        return {"pulled": True, "note": "Got the newest version from GitHub.", "app_changed": False}

    b, _ = bridge(tmp_path, compile_ea=fake_compile, fetch_ea=fake_fetch)
    s = b.state()
    assert s["guide"]["ea_installed"] is False and s["zone_ea"]["install_state"] == "none"
    r = b.install_zone_ea()
    experts = data / "MQL5" / "Experts"
    assert r["ok"] is True and r["error"] is None and r["results"][0]["folder"] == str(data)
    assert r["fetch"]["note"] == "Got the newest version from GitHub." and fetched == [0]
    assert compiled == [(program / "MetaEditor64.exe", experts / "GoldZoneSignals.mq5")]
    assert (experts / "GoldZoneSignals" / "Trade.mqh").is_file()
    s = b.state()
    assert s["zone_ea"]["installed"] is True and s["guide"]["ea_installed"] is True
    assert s["zone_ea"]["install_state"] == "current"  # told at once, not after the 30-second look

    (experts / "GoldZoneSignals.mq5").write_text("// an older version")
    b._mt5_installs(fresh=True)
    assert b.state()["zone_ea"]["install_state"] == "old"

    r = b._remove_files("GoldZoneSignals")
    assert r["ok"] is True and r["results"] == [{"folder": str(data), "ok": True, "error": ""}]
    assert not (experts / "GoldZoneSignals.ex5").exists() and not (experts / "GoldZoneSignals").exists()
    s = b.state()
    assert s["zone_ea"]["installed"] is False and s["zone_ea"]["install_state"] == "none"
    assert b._remove_files("GoldZoneSignals")["error"] == "The EA isn't in MT5 on this PC."


def test_install_zone_ea_survives_github_failing(tmp_path):
    def broken_fetch():
        raise RuntimeError("no network")

    b, _ = bridge(tmp_path, fetch_ea=broken_fetch)
    r = b.install_zone_ea()  # no MT5 under tmp_path: the install's own error, plus what happened with GitHub
    assert r["ok"] is False and "MetaTrader 5 isn't installed" in r["error"]
    assert "no network" in r["fetch"]["note"]


def test_results_wait_for_the_group_to_be_connected(tmp_path):
    b, _ = bridge(tmp_path, price_download=lambda url: b"")
    b._results._spawn = lambda job: job()  # work them out now, not on a thread
    assert b.refresh_results() == {"ok": True}
    out = b.results("all", "market", "fixed")
    assert out["state"] == "no_group" and (out["period"], out["entry"], out["no_tp"]) == ("all", "market", "fixed")


def test_the_ea_page_replays_without_the_group(tmp_path):
    b, _ = bridge(tmp_path, price_download=lambda url: b"")
    b._ea_results._spawn = lambda job: job()  # work it out now, not on a thread
    b._ea_results._pause = 0
    assert b.refresh_ea_results() == {"ok": True}
    out = b.ea_results("90")
    assert out["state"] == "empty" and out["period"] == "90" and out["group"] is None  # no prices, so no signals


def test_group_check_before_the_group_is_connected(tmp_path):
    b, _ = bridge(tmp_path)
    b._group_check._spawn = lambda job: job()  # work it out now, not on a thread
    assert b.refresh_group_check() == {"ok": True}
    out = b.group_check()
    assert out["state"] == "no_group" and out["enough"] is False and out["signals"] == 0 and out["running"] is False


def test_group_check_reads_the_groups_history_and_saved_prices(tmp_path):
    import lzma
    import struct
    from datetime import timedelta

    from goldsignals.db import connect, save_message, save_parse
    from goldsignals.models import Direction, RawMessage, Signal
    from goldsignals.prices import day_path
    from test_groupcheck import bot_history

    make_ready(tmp_path)
    signals, day_bars = bot_history()
    conn = connect(tmp_path / "data" / "gold-1001.db")
    for i, s in enumerate(signals, 1):
        save_message(conn, RawMessage(i, s.at, s.text))
        save_parse(conn, i, 0, Signal(Direction(s.direction), s.entry_low, s.entry_high, s.sl, (s.tp1,)))
    conn.commit()
    conn.close()
    cache = tmp_path / "data" / "prices" / "XAUUSD"  # the prices Results saved: the check downloads nothing
    cache.mkdir(parents=True)
    for d in {s.at.date() - timedelta(days=k) for s in signals for k in (0, 1)}:
        rows = [(o - day_bars(d)[0][0], round(op * 1000), round(c * 1000), round(lo * 1000), round(h * 1000), 1.0)
                for o, op, h, lo, c in day_bars(d)]
        day_path(cache, d).write_bytes(lzma.compress(b"".join(struct.pack(">5if", *r) for r in rows),
                                                     format=lzma.FORMAT_ALONE))
    b, _ = bridge(tmp_path, price_download=lambda url: (_ for _ in ()).throw(AssertionError("no downloads")))
    b._group_check._spawn = lambda job: job()
    b.refresh_group_check()
    out = b.group_check()
    assert out["state"] == "ready" and out["enough"] is True and out["signals"] == 60
    assert (out["verdict"], out["score"], out["checked"]) == ("system", 9, 9)
    assert [s["key"] for s in out["signs"]] == ["candle", "price", "chatter", "template", "sl", "tp", "quiet"]


def fake_mt5(tmp_path):
    """An MT5 install under tmp_path (with a MetaEditor that's never run) and its data folder's Experts."""
    program = tmp_path / "MT5"
    program.mkdir(exist_ok=True)
    (program / "MetaEditor64.exe").write_bytes(b"")
    data = tmp_path / "MetaQuotes" / "Terminal" / "ABC123"
    (data / "MQL5").mkdir(parents=True, exist_ok=True)
    (data / "origin.txt").write_text(str(program), encoding="utf-16")
    (tmp_path / "MetaQuotes" / "Terminal" / "Common" / "Files").mkdir(parents=True, exist_ok=True)
    return data / "MQL5" / "Experts"


def fake_compile(metaeditor, mq5):  # never the real MetaEditor
    mq5.with_suffix(".ex5").write_bytes(b"ex5")
    return True, ""


def test_the_copier_is_installed_and_removed_like_the_zone_ea(tmp_path):
    experts = fake_mt5(tmp_path)
    b, _ = bridge(tmp_path, compile_ea=fake_compile)
    c = b.state()["copier"]
    assert c["installed"] is False and c["problem"] == "The copier hasn't run yet: attach GoldGroupCopier to an XAUUSD chart."
    r = b._install("GoldGroupCopier")
    assert r["ok"] is True and (experts / "GoldGroupCopier.ex5").is_file()
    assert (experts / "GoldGroupCopier" / "Feed.mqh").is_file() and not (experts / "GoldZoneSignals.ex5").exists()
    s = b.state()
    assert s["copier"]["install_state"] == "current" and s["zone_ea"]["installed"] is False
    assert b._remove_files("GoldGroupCopier")["ok"] is True and not (experts / "GoldGroupCopier").exists()
    assert b.state()["copier"]["installed"] is False


def head(tmp_path):
    feed = tmp_path / "MetaQuotes" / "Terminal" / "Common" / "Files" / "GoldSignals" / "group_signals.csv"
    return feed.read_bytes().decode("ascii").split("\r\n")[0]


def test_the_copier_gets_the_live_signals_only(tmp_path):
    from goldsignals.db import save_message, save_parse
    from goldsignals.models import Direction, RawMessage, Signal
    from datetime import UTC, datetime

    fake_mt5(tmp_path)
    feed = tmp_path / "MetaQuotes" / "Terminal" / "Common" / "Files" / "GoldSignals" / "group_signals.csv"
    b, _ = bridge(tmp_path, compile_ea=fake_compile)
    b.practice_post(GOLD)
    assert b._feed_once() is False and not feed.exists()  # practice signals are never traded
    make_ready(tmp_path)
    assert b.set_mode("live")["ok"] is True
    assert b._feed_once() is False and not feed.exists()  # the copier isn't in MT5: nothing written
    b._install("GoldGroupCopier")
    with b._lock:
        save_message(b._conn, RawMessage(77, datetime.now(UTC), "Gold buy now @ 2645-2650"))
        save_parse(b._conn, 77, 0, Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True))
    assert b._feed_once() is True
    text = feed.read_bytes().decode("ascii")
    assert ",buy,2645.00,2650.00,2640.00,ok\r\n" in text and text.endswith("end\r\n")
    assert head(tmp_path).endswith(",-1001,,,")  # no group's EA in use: the copier trades nothing
    assert b._feed_once() is False  # nothing changed: written again only for the 30-second heartbeat
    f = b.state()["copier"]["feed"]
    assert f["signals"] == 1 and f["written_at"] and f["error"] is None
    assert b.state()["copier"]["live"] is True


def test_upgrading_with_the_copier_chosen_keeps_the_group_trading_todays_way(tmp_path):
    from goldsignals.db import connect, set_setting

    make_ready(tmp_path, "-1001")
    experts = fake_mt5(tmp_path)
    experts.mkdir(parents=True, exist_ok=True)
    (experts / "GoldGroupCopier.ex5").write_bytes(b"ex5")  # the copier is in MT5
    conn = connect(tmp_path / "data" / "app.db")
    set_setting(conn, "ea_choice", "copier")
    conn.close()
    b, _ = bridge(tmp_path, compile_ea=fake_compile)
    assert b._feed_once() is True and head(tmp_path).endswith(",-1001,-1001,limit,half")
    assert b.state()["ea_choice"]["use"] == "copier"


def test_a_signal_shows_only_its_own_groups_copier_lines(tmp_path):
    from datetime import UTC, datetime
    from goldsignals.db import save_message, save_parse
    from goldsignals.models import Direction, RawMessage, Signal

    make_ready(tmp_path, "-1001")
    b, _ = bridge(tmp_path)
    with b._lock:
        save_message(b._conn, RawMessage(77, datetime.now(UTC), "Gold buy now @ 2645-2650"))
        save_parse(b._conn, 77, 0, Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True))
    trades = status_dir(tmp_path) / "copier_trades.csv"
    trades.write_text("time_utc,id,account,state,ticket,lots,price,detail,group\n"
                      "2026-12-03 09:41:30,77,87654321,placed,123456,0.05,2650.00,BUY limit until 10:41 UTC,22DBAE43\n")
    assert b.signal_detail(77)["copier"] is None  # group -1002's signal 77
    with trades.open("a") as f:
        f.write("2026-12-03 09:42:30,77,87654321,placed,123457,0.05,2650.00,BUY limit until 10:42 UTC,23DBAFD6\n")
    assert b.signal_detail(77)["copier"]["ticket"] == 123457


def test_place_in_mt5_waits_while_the_copier_has_the_trade(tmp_path):
    b, _ = trading_bridge(tmp_path)
    b.practice_post(GOLD)
    trades = tmp_path / "MetaQuotes" / "Terminal" / "Common" / "Files" / "GoldSignals" / "copier_trades.csv"
    trades.parent.mkdir(parents=True)
    trades.write_text("time_utc,id,account,state,ticket,lots,price,detail\n"
                      "2026-12-03 09:41:03,1,87654321,not_placed,,,,Auto trade is off\n")
    assert b.prepare_order(1)["ok"] is True
    assert b.signal_detail(1)["copier"]["active"] is False
    with trades.open("a") as f:
        f.write("2026-12-03 09:41:30,1,87654321,placed,123456,0.05,2650.00,BUY limit until 10:41 UTC\n")
    d = b.signal_detail(1)["copier"]
    assert d["active"] is True and d["ticket"] == 123456 and d["last"]["state"] == "placed"
    for r in (b.prepare_order(1), b.place_order(1, 0.01)):
        assert r["ok"] is False and "#123456" in r["error"] and "twice" in r["error"]
    with trades.open("a") as f:
        f.write("2026-12-03 10:41:00,1,87654321,expired,123456,0.05,2650.00,not filled within 60 min of the signal\n")
    assert b.prepare_order(1)["ok"] is True


# --- Which EA trades: the app's switch (eachoice.py) -------------------------------------------------------------


def status_dir(tmp_path):
    d = tmp_path / "MetaQuotes" / "Terminal" / "Common" / "Files" / "GoldSignals"
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_ea_choice_defaults_to_none_and_is_written(tmp_path):
    from goldsignals.eachoice import read_choice_file

    b, _ = bridge(tmp_path)
    assert b.state()["ea_choice"] == {"use": "none", "label": "No EA", "file_error": None, "paused": False}
    b._choice_once()
    assert read_choice_file(tmp_path) is None  # no MT5 on this "PC": nothing written, no error
    (tmp_path / "MetaQuotes" / "Terminal" / "Common").mkdir(parents=True)
    b._choice_once()
    assert read_choice_file(tmp_path) == "none"


def test_ea_choice_is_saved_and_survives_a_restart(tmp_path):
    from goldsignals.eachoice import read_choice_file

    fake_mt5(tmp_path)
    b, _ = bridge(tmp_path, compile_ea=fake_compile)
    assert b.use_ea("zone")["ok"] is True
    assert read_choice_file(tmp_path) == "zone"
    again, _ = bridge(tmp_path, compile_ea=fake_compile)
    assert again.state()["ea_choice"]["use"] == "zone"
    assert again.state()["ea_choice"]["label"] == "GoldZoneSignals"


def test_unknown_ea_choice_is_refused(tmp_path):
    b, _ = bridge(tmp_path)
    r = b.use_ea("both")
    assert r["ok"] is False and "both" in r["error"]
    assert b.state()["ea_choice"]["use"] == "none"


def test_each_ea_says_whether_it_is_chosen(tmp_path):
    fake_mt5(tmp_path)
    b, _ = bridge(tmp_path, compile_ea=fake_compile)
    b.use_ea("zone")
    s = b.state()
    assert s["zone_ea"]["chosen"] is True and s["copier"]["chosen"] is False
    b.use_ea("none")
    s = b.state()
    assert s["zone_ea"]["chosen"] is False and s["copier"]["chosen"] is False


def test_an_ea_too_old_for_the_switch_reports_no_app_choice(tmp_path):
    from datetime import UTC, datetime

    b, _ = bridge(tmp_path)
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    zone, copier = status_dir(tmp_path) / "ea.txt", status_dir(tmp_path) / "copier.txt"
    zone.write_bytes(EA_STATUS.format(now=now).encode())
    assert b.state()["zone_ea"]["app_choice"] is None  # running, but doesn't know the switch
    zone.write_bytes((EA_STATUS.format(now=now) + "app_choice=zone\r\n").encode())
    assert b.state()["zone_ea"]["app_choice"] == "zone"
    zone.write_bytes((EA_STATUS.format(now=now) + "app_choice=\r\n").encode())
    assert b.state()["zone_ea"]["app_choice"] == ""  # knows the switch, found no file
    copier.write_bytes((EA_STATUS.format(now=now) + "app_choice=copier\r\n").encode())
    assert b.state()["copier"]["app_choice"] == "copier"


def test_an_old_ea_with_auto_trade_on_is_flagged_as_ignoring_the_switch(tmp_path):
    """A running EA too old to know the switch trades whatever is chosen once its Auto trade is ON: the app must say
    so, not show it as off."""
    from datetime import UTC, datetime, timedelta

    b, _ = bridge(tmp_path)
    now = datetime.now(UTC)
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    zone = status_dir(tmp_path) / "ea.txt"
    old_on = EA_STATUS.format(now=stamp).replace("auto=0", "auto=1")
    zone.write_bytes(old_on.encode())
    s = b.state()
    assert s["zone_ea"]["ignores_switch"] is True  # trading although "none" is chosen
    assert s["copier"]["ignores_switch"] is False  # not running at all
    zone.write_bytes(EA_STATUS.format(now=stamp).encode())  # old, but its Auto trade is OFF: it can't trade
    assert b.state()["zone_ea"]["ignores_switch"] is False
    zone.write_bytes((old_on + "app_choice=none\r\n").encode())  # this version obeys the switch
    assert b.state()["zone_ea"]["ignores_switch"] is False
    an_hour_ago = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    zone.write_bytes(EA_STATUS.format(now=an_hour_ago).replace("auto=0", "auto=1").encode())  # not running now
    assert b.state()["zone_ea"]["ignores_switch"] is False


# --- The EA page: Use, Remove, Add and Update the setup ----------------------------------------------------------


def live_bridge(tmp_path, group="-1001"):
    make_ready(tmp_path, group)
    experts = fake_mt5(tmp_path)
    b, _ = bridge(tmp_path, compile_ea=fake_compile)
    return b, experts


def listed(b, group, name, entry="limit", exits="half"):
    from datetime import UTC, datetime
    from goldsignals.easetup import Setup
    with b._lock:
        ealist.put_group(b._settings_conn, ealist.new_group_row(group, name, datetime.now(UTC), Setup(entry, exits)))


def row(b, key):
    return next(r for r in b.state()["eas"]["rows"] if r["key"] == key)


def test_use_a_groups_ea_reads_that_group_and_adds_the_copier(tmp_path):
    b, experts = live_bridge(tmp_path)
    listed(b, "-1002", "Other Group", "market", "all1")
    r = b.use_ea("group", "-1002")
    assert r == {"ok": True, "error": None, "added": True, "fetch": no_github()} and (experts / "GoldGroupCopier.ex5").is_file()
    assert r["fetch"]["note"] == "It's the newest version on GitHub."  # shown as Add showed it
    assert "1002" in b._db_path.name and read_choice_file(tmp_path) == "copier"
    assert b.state()["eas"]["in_use"] == {"kind": "group", "group": "-1002", "name": "Other Group"}
    b._feed_once()
    assert head(tmp_path).endswith(",-1002,-1002,market,all1")


def test_the_ea_in_use_keeps_its_groups_signals_while_another_group_is_on_screen(tmp_path):
    b, _ = live_bridge(tmp_path)
    listed(b, "-1001", "Gold VIP Signals")
    b.use_ea("group", "-1001")
    b.setup_choose_group(-1002)  # one more group: both are read, the new one is on screen
    assert [(g["group"], g["viewing"]) for g in b.state()["groups"]] == [("-1001", False), ("-1002", True)]
    assert row(b, "-1001")["state"] == "in_use"
    b._feed_once()
    assert head(tmp_path).endswith(",-1001,-1001,limit,half")


def test_no_longer_reading_its_group_pauses_the_ea_in_use_until_switch_back(tmp_path):
    b, _ = live_bridge(tmp_path)
    listed(b, "-1001", "Gold VIP Signals")
    b.use_ea("group", "-1001")
    b.setup_choose_group(-1002)
    assert b.stop_group("-1001") == {"ok": True}
    assert row(b, "-1001")["state"] == "paused" and row(b, "-1001")["why"] == "Paused: the app is reading Group -1002"
    b._feed_once()
    assert head(tmp_path).endswith(",-1002,-1001,limit,half")
    assert b.use_ea("group", "-1001")["ok"] and row(b, "-1001")["state"] == "in_use"  # Switch back


def test_switch_back_never_writes_the_new_groups_head_over_the_old_groups_signals(tmp_path):  # final review C1
    """While Switch back stops the old reader (up to 15 s), the feed thread keeps writing the copier's file: its first
    line must name the group whose database is open, never the group being switched to over the old group's rows."""
    from datetime import UTC, datetime
    from goldsignals.db import save_message, save_parse
    from goldsignals.models import Direction, RawMessage, Signal

    holder, seen = {}, []
    feed = tmp_path / "MetaQuotes" / "Terminal" / "Common" / "Files" / "GoldSignals" / "group_signals.csv"

    class TickingEngine(FakeEngine):
        def stop(self, timeout=5.0):  # the feed thread's 2-second tick, landing while the reader disconnects
            b = holder.get("b")
            if b is not None and b._mode == "live" and holder.get("watch"):
                b._feed_once()
                seen.append(feed.read_bytes().decode("ascii") if feed.exists() else "")

    make_ready(tmp_path, "-1001")
    fake_mt5(tmp_path)
    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    b = Bridge(tmp_path / "config.toml", toaster=FakeToaster(), engine_factory=TickingEngine, clipboard=lambda t: None,
               mt5=NullLink(), start_poller=False, ea_appdata=tmp_path, fetch_ea=no_github, compile_ea=fake_compile)
    holder["b"] = b
    assert b._install("GoldGroupCopier")["ok"]
    listed(b, "-1002", "B")
    assert b.use_ea("group", "-1002")["ok"]  # B in use, reading B
    b.setup_choose_group(-1001)  # reading A: B's EA is paused
    with b._lock:  # A posts signal 77 (A's own database is open now)
        save_message(b._conn, RawMessage(77, datetime.now(UTC), "Gold buy now @ 2645-2650"))
        save_parse(b._conn, 77, 0, Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True))
    assert "1001" in b._db_path.name

    holder["watch"] = True
    assert b.use_ea("group", "-1002")["ok"]  # Switch back to B
    assert seen, "the feed tick ran during the switch"
    for text in seen:  # B read and B's EA in use (so the copier places) over A's signal 77: never
        assert not (text.split("\r\n")[0].endswith(",-1002,-1002,limit,half") and "\r\n77," in text), text
    holder["watch"] = False
    b._feed_once()
    text = feed.read_bytes().decode("ascii")
    assert text.split("\r\n")[0].endswith(",-1002,-1002,limit,half") and "\r\n77," not in text


def test_a_switch_that_fails_inside_use_puts_the_group_back_and_says_so(tmp_path):  # final review M1
    class FailingOnce(FakeEngine):
        fail = []

        def start(self):
            if FailingOnce.fail:
                FailingOnce.fail.pop()
                raise RuntimeError("the reader didn't start")

    make_ready(tmp_path, "-1001")
    fake_mt5(tmp_path)
    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.example.toml")
    b = Bridge(tmp_path / "config.toml", toaster=FakeToaster(), engine_factory=FailingOnce, clipboard=lambda t: None,
               mt5=NullLink(), start_poller=False, ea_appdata=tmp_path, fetch_ea=no_github, compile_ea=fake_compile)
    listed(b, "-1002", "Other Group")
    FailingOnce.fail.append(True)
    r = b.use_ea("group", "-1002")  # the copier was added first, then the switch failed
    assert r == {"ok": False, "error": "Couldn't switch to Other Group: the reader didn't start", "added": False,
                 "fetch": no_github()}
    assert b._settings().group == -1001 and "1001" in b._db_path.name  # config names the group read again
    s = b.state()
    assert s["mode"] == "live" and s["eas"]["in_use"]["kind"] == "none" and b._engine is not None  # reading -1001 again


def test_a_row_is_never_named_with_the_title_of_the_reader_being_switched_away_from(tmp_path):  # final review M2
    """A switch from group B to group A writes config first, then stops B's reader (up to 15 s): B's title read then,
    with A's database open a moment later, must never name A's row."""
    from goldsignals.desktop.setup import update_config_value

    b, _ = live_bridge(tmp_path, "-1002")
    listed(b, "-1001", None)  # A's EA, not named yet: named by its reader's title once the reader knows it
    update_config_value(tmp_path / "config.toml", "group", '"-1001"')  # the switch to A has begun
    calls = []

    def b_title_then_switched():  # B's reader still says its title; A's database is open right after
        calls.append(1)
        if len(calls) == 1:
            b._open("live")
        return {"state": "reading", "detail": "", "group": "B's title"}

    b._status = b_title_then_switched
    b._group_read()
    assert ealist.find(b._settings_conn, "-1001")["name"] is None
    b._open("live")  # the switch to A is done (again, if the title's read above already finished it)
    b._status = lambda: {"state": "reading", "detail": "", "group": "A's title"}  # A's reader knows its title
    assert b._group_read()["name"] == "A's title" and ealist.find(b._settings_conn, "-1001")["name"] == "A's title"


def test_a_bad_saved_row_never_breaks_the_window(tmp_path, caplog):  # final review M3
    import json
    from goldsignals.db import set_setting

    b, _ = live_bridge(tmp_path)
    assert b._install("GoldGroupCopier")["ok"]
    listed(b, "-1001", "Gold VIP Signals")
    assert b.use_ea("group", "-1001")["ok"]
    with b._lock:  # the saved list is damaged: rows that aren't rows, and a setup that isn't one
        items = ealist.rows(b._settings_conn)
        items[1]["setup"] = "limit half"
        set_setting(b._settings_conn, "ea_list", json.dumps(["oops", 5, None, *items]))
    s = b.state()  # the window keeps refreshing
    assert [r["key"] for r in s["eas"]["rows"]] == ["zone", "-1001"] and row(b, "-1001")["label"] is None
    with caplog.at_level("WARNING", logger="goldsignals.desktop.app"):
        assert b._feed_once() is True
    assert head(tmp_path).endswith(",-1001,,,")  # a setup it can't read: the copier is told none, so it places nothing
    assert "-1001" in caplog.text and "setup" in caplog.text


def test_practice_mode_pauses_the_copier_with_a_file_that_places_nothing(tmp_path):  # final review I2
    """In Practice the EA in use says "Paused": the copier must be told, or it keeps the last Live file (its limits
    wait their hour, and a signal still in that file can be placed). Practice signals are never written."""
    from datetime import UTC, datetime
    from goldsignals.db import save_message, save_parse
    from goldsignals.models import Direction, RawMessage, Signal

    b, _ = live_bridge(tmp_path)
    listed(b, "-1001", "Gold VIP Signals")
    assert b.use_ea("group", "-1001")["ok"]
    with b._lock:
        save_message(b._conn, RawMessage(77, datetime.now(UTC), "Gold buy now @ 2645-2650"))
        save_parse(b._conn, 77, 0, Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True))
    feed = status_dir(tmp_path) / "group_signals.csv"
    assert b._feed_once() is True and "\r\n77," in feed.read_bytes().decode("ascii")
    assert b.set_mode("practice")["ok"]
    b.practice_post(GOLD)
    assert row(b, "-1001")["state"] == "paused" and b.state()["ea_choice"]["paused"] is True
    assert b._feed_once() is True
    lines = feed.read_bytes().decode("ascii").split("\r\n")
    assert lines[0].endswith(",-1001,,,")  # the group read, and no group's EA in use: the copier places nothing
    assert lines[1:] == ["id,rev,posted_utc,direction,entry_low,entry_high,sl,state", "end", ""]  # no signals at all
    assert b._feed_once() is False  # nothing changed: written again only for the 30-second heartbeat
    assert b.set_mode("live")["ok"] and b._feed_once() is True
    assert head(tmp_path).endswith(",-1001,-1001,limit,half") and "\r\n77," in feed.read_bytes().decode("ascii")


def test_update_in_mt5_replaces_an_old_copy_one_ea_action_at_a_time(tmp_path):  # final review C2
    from goldsignals.desktop.app import EA_BUSY

    b, experts = live_bridge(tmp_path)
    assert b._install("GoldGroupCopier")["ok"] and b._install("GoldZoneSignals")["ok"]
    (experts / "GoldGroupCopier.mq5").write_text("// copier 1.00: it can't read the app's setup")
    (experts / "GoldZoneSignals.mq5").write_text("// an older GoldZoneSignals")
    b._mt5_installs(fresh=True)
    s = b.state()
    assert s["copier"]["install_state"] == "old" and s["zone_ea"]["install_state"] == "old"
    b._ea_installing.acquire()  # another EA action is running (a double click)
    assert b.update_in_mt5("group") == {"ok": False, "results": [], "error": EA_BUSY}
    b._ea_installing.release()
    r = b.update_in_mt5("group")
    assert r["ok"] is True and r["error"] is None and r["fetch"] == no_github() and len(r["results"]) == 1
    s = b.state()
    assert s["copier"]["install_state"] == "current" and s["zone_ea"]["install_state"] == "old"
    assert b.update_in_mt5("zone")["ok"] is True and b.state()["zone_ea"]["install_state"] == "current"
    assert b.update_in_mt5("both") == {"ok": False, "results": [], "error": "Unknown EA: both"}


def test_an_old_copier_that_isnt_reading_says_update_in_mt5(tmp_path):  # final review C2
    from datetime import UTC, datetime, timedelta

    b, experts = live_bridge(tmp_path)
    assert b._install("GoldGroupCopier")["ok"]
    listed(b, "-1001", "Gold VIP Signals")
    assert b.use_ea("group", "-1001")["ok"]
    b._feed_once()
    now, read = datetime.now(UTC), datetime.now(UTC) - timedelta(minutes=10)  # running, but not reading the file
    (status_dir(tmp_path) / "copier.txt").write_bytes((EA_STATUS.format(now=now.strftime("%Y-%m-%d %H:%M:%S"))
                                                       + f"feed_utc={read:%Y-%m-%d %H:%M:%S}\r\n").encode())
    assert b.state()["copier"]["problem"] == "The copier isn't reading the app's signals yet (it reads them every second)."
    (experts / "GoldGroupCopier.mq5").write_text("// copier 1.00: it can't read the app's setup")
    b._mt5_installs(fresh=True)
    assert b.state()["copier"]["problem"] == ("GoldGroupCopier in MT5 is too old to read the app's signals: "
                                              "click Update in MT5")


def test_use_a_groups_ea_needs_telegram_and_changes_nothing(tmp_path):
    fake_mt5(tmp_path)
    b, _ = bridge(tmp_path, compile_ea=fake_compile)
    listed(b, "-1002", "Other Group")
    r = b.use_ea("group", "-1002")
    assert r["ok"] is False and "Set up Telegram" in r["error"] and b.state()["eas"]["in_use"]["kind"] == "none"


def test_use_from_practice_switches_to_live_and_reads_the_group(tmp_path):
    b, _ = live_bridge(tmp_path)
    listed(b, "-1001", "Gold VIP Signals")
    b.set_mode("practice")
    assert b.use_ea("group", "-1001")["ok"] and b.state()["mode"] == "live"


def test_use_goldzonesignals_then_none(tmp_path):
    b, experts = live_bridge(tmp_path)
    assert b.use_ea("zone")["added"] is True and (experts / "GoldZoneSignals.ex5").is_file()
    assert read_choice_file(tmp_path) == "zone" and b.state()["ea_choice"]["label"] == "GoldZoneSignals"
    assert b.use_ea("none") == {"ok": True, "error": None, "added": False, "fetch": None}  # nothing installed
    assert read_choice_file(tmp_path) == "none"


def test_use_without_mt5_says_so_and_changes_nothing(tmp_path):
    b, _ = bridge(tmp_path)
    assert b.use_ea("zone") == {"ok": False, "error": NO_MT5, "added": False, "fetch": no_github()}  # GitHub was asked first
    assert b.state()["eas"]["in_use"]["kind"] == "none"


def test_use_while_an_ea_is_busy_says_wait(tmp_path):
    b, _ = live_bridge(tmp_path)
    b._ea_installing.acquire()
    r = b.use_ea("zone")
    assert r["ok"] is False and "busy" in r["error"]


def test_removing_the_ea_in_use_sets_none_and_the_last_group_takes_the_copier_out(tmp_path):
    b, experts = live_bridge(tmp_path)
    listed(b, "-1001", "A")
    listed(b, "-1002", "B")
    b.use_ea("group", "-1001")
    assert b.remove_ea("group", "-1001")["removed_from_mt5"] is False and b.state()["eas"]["in_use"]["kind"] == "none"
    assert (experts / "GoldGroupCopier.ex5").is_file()  # B's EA still needs it
    assert b.remove_ea("group", "-1002")["removed_from_mt5"] is True and not (experts / "GoldGroupCopier.ex5").exists()


def test_remove_goldzonesignals_takes_it_out_of_mt5_and_add_brings_the_row_back(tmp_path):
    b, experts = live_bridge(tmp_path)
    b.use_ea("zone")
    assert b.remove_ea("zone")["ok"] and not (experts / "GoldZoneSignals.ex5").exists()
    eas = b.state()["eas"]
    assert eas["in_use"]["kind"] == "none" and eas["add"]["zone"] is True and all(r["kind"] != "zone" for r in eas["rows"])
    assert b.add_ea("zone")["ok"] and b.state()["eas"]["rows"][-1]["kind"] == "zone"


def test_add_for_the_read_group_needs_40_signals(tmp_path):
    b, _ = live_bridge(tmp_path)
    assert b.add_ea("group") == {"ok": False, "error": "Needs 40 signals, has 0."}
    assert b.state()["eas"]["add"]["group"] == {"group": "-1001", "name": "Group -1001", "signals": 0, "needed": 40, "ok": False}


def test_add_and_update_save_what_was_worked_out(tmp_path):
    from datetime import UTC, datetime, timedelta
    from goldsignals.db import save_message, save_parse
    from goldsignals.models import Direction, RawMessage, Signal

    b, _ = live_bridge(tmp_path)
    with b._lock:
        for mid in range(1, 51):
            save_message(b._conn, RawMessage(mid, datetime.now(UTC) - timedelta(hours=mid), "Gold buy now @ 98-100"))
            save_parse(b._conn, mid, 0, Signal(Direction.BUY, 98.0, 100.0, 96.0, (), True, True))
    found = {"setup": {"entry": "market", "exits": "all1"}, "ways": [], "signals": 50,
             "check": {"verdict": "person", "score": 0, "checked": 9}, "worked_at": "2026-12-03T10:00:00+00:00", "warning": None}

    class Now:  # stands in for SetupWorker: saves at once
        def start(self, group, name, db_path, adding):
            b._save_setup({"group": group, "name": name, "adding": adding, **found})
            return {"ok": True}

        def progress(self):
            return {"group": None, "running": False, "progress": None, "error": None}

    b._setups = Now()
    assert b.add_ea("group")["ok"] and row(b, "-1001")["label"] == "at the market, all at 1x"
    assert b.update_ea_setup("-1001")["ok"] and row(b, "-1001")["check"]["verdict"] == "person"
    assert b.state()["eas"]["add"]["group"] is None


def test_refusals_name_the_ea_and_update_needs_the_groups_database(tmp_path):
    b, _ = live_bridge(tmp_path)
    assert b.use_ea("both") == {"ok": False, "error": "Unknown EA: both", "added": False, "fetch": None}
    assert "-1009" in b.use_ea("group", "-1009")["error"] and "-1009" in b.remove_ea("group", "-1009")["error"]
    listed(b, "-1002", "Other Group")
    r = b.update_ea_setup("-1002")  # never read on this PC: nothing to work it out from
    assert r["ok"] is False and "Other Group" in r["error"] and not (tmp_path / "data" / "gold-1002.db").exists()
    assert b.state()["eas"]["work"]["running"] is False


# --- the app's own Auto trade switch (a request in ea_choice.txt, answered in the EA's status file) ------

def _copier_running(tmp_path, extra="app_choice=copier\r\napp_auto=\r\n", **changes):
    from datetime import UTC, datetime

    text = EA_STATUS.format(now=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")) + extra
    for old, new in changes.items():
        text = text.replace(old.replace("_", "=", 1), new)
    (status_dir(tmp_path) / "copier.txt").write_bytes(text.encode())


def _auto_bridge(tmp_path, use="copier"):
    from goldsignals.db import set_setting

    b, _ = bridge(tmp_path)
    set_setting(b._settings_conn, "ea_choice", use)
    return b


def test_auto_trade_switch_needs_an_ea_in_use_that_is_running_and_new_enough(tmp_path):
    b = _auto_bridge(tmp_path, use="none")
    assert b.state()["auto_trade"]["available"] is False and "No EA is in use" in b.state()["auto_trade"]["why"]
    assert b.set_auto_trade(True)["ok"] is False

    b = _auto_bridge(tmp_path)
    a = b.state()["auto_trade"]
    assert a["available"] is False and "isn't running in MT5" in a["why"] and a["name"] == "GoldGroupCopier"
    _copier_running(tmp_path, extra="app_choice=copier\r\n")  # a copier from before the app's switch
    a = b.state()["auto_trade"]
    assert a["available"] is False and "Update in MT5" in a["why"]
    assert b.set_auto_trade(True) == {"ok": False, "error": a["why"]}
    assert "auto" not in choice_values(tmp_path)


def choice_values(tmp_path):
    from goldsignals.eachoice import read_choice_values

    return read_choice_values(tmp_path) or {}


def test_auto_trade_switch_asks_the_ea_and_shows_its_answer(tmp_path):
    b = _auto_bridge(tmp_path)
    _copier_running(tmp_path)
    a = b.state()["auto_trade"]
    assert a["available"] and a["on"] is False and a["account"] == "87654321" and a["demo"] is True

    assert b.set_auto_trade(True) == {"ok": True}  # a demo account: nothing to confirm
    v = choice_values(tmp_path)
    assert (v["use"], v["auto"], v["auto_ea"], v["auto_account"]) == ("copier", "on", "copier", "87654321")
    assert b.state()["auto_trade"]["pending"] == "on"

    _copier_running(tmp_path, extra=f"app_choice=copier\r\napp_auto={v['auto_id']} ok\r\n", auto_0="auto=1")
    a = b.state()["auto_trade"]
    assert a["on"] is True and a["pending"] is None and a["error"] is None

    assert b.set_auto_trade(False) == {"ok": True}
    off = choice_values(tmp_path)
    assert off["auto"] == "off" and int(off["auto_id"]) > int(v["auto_id"])
    _copier_running(tmp_path, extra=f"app_choice=copier\r\napp_auto={off['auto_id']} check the inputs: the max lot must be above 0\r\n")
    a = b.state()["auto_trade"]
    assert a["pending"] is None and a["error"] == "GoldGroupCopier didn't switch: check the inputs: the max lot must be above 0."


def test_auto_trade_switch_gives_up_on_an_ea_that_doesnt_answer(tmp_path, monkeypatch):
    import goldsignals.desktop.app as app

    b = _auto_bridge(tmp_path)
    _copier_running(tmp_path)
    assert b.set_auto_trade(True)["ok"] is True
    monkeypatch.setattr(app, "AUTO_ANSWER_SECONDS", 0)
    a = b.state()["auto_trade"]
    assert a["pending"] is None and "didn't answer" in a["error"]


def test_auto_trade_switch_confirms_a_live_account_in_the_app(tmp_path):
    b = _auto_bridge(tmp_path)
    _copier_running(tmp_path, demo_1="demo=0")
    r = b.set_auto_trade(True)
    assert r == {"ok": False, "confirm": {"account": "87654321", "server": "MetaQuotes-Demo", "name": "GoldGroupCopier"}}
    assert "auto" not in choice_values(tmp_path)  # nothing is asked of the EA before the user says yes
    assert b.set_auto_trade(True, "11111111")["ok"] is False  # confirmed for another account than MT5 is on now
    assert "auto" not in choice_values(tmp_path)
    assert b.set_auto_trade(True, "87654321") == {"ok": True}
    assert choice_values(tmp_path)["auto_account"] == "87654321"
    # Off never asks, on any account
    assert b.set_auto_trade(False) == {"ok": True}


def test_auto_trade_switch_works_for_the_zone_ea_too(tmp_path):
    from datetime import UTC, datetime

    b = _auto_bridge(tmp_path, use="zone")
    (status_dir(tmp_path) / "ea.txt").write_bytes(
        (EA_STATUS.format(now=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")) + "app_choice=zone\r\napp_auto=\r\n").encode())
    assert b.state()["auto_trade"]["name"] == "GoldZoneSignals"
    assert b.set_auto_trade(True) == {"ok": True} and choice_values(tmp_path)["auto_ea"] == "zone"


# --- a group's EA: picking the way it trades by hand (the group's own TPs are only ever picked this way) ---

def _group_row(b, group="-1001"):
    from datetime import UTC, datetime

    from goldsignals import ealist

    ealist.put_group(b._settings_conn, ealist.new_group_row(group, "Gold VIP", datetime.now(UTC)))


def test_a_way_picked_by_hand_is_saved_and_survives_update_the_setup(tmp_path):
    from goldsignals import ealist

    b, _ = bridge(tmp_path)
    _group_row(b)
    assert b.set_ea_way("-1001", "limit", "group") == {"ok": True}
    row = ealist.find(b._settings_conn, "-1001")
    assert row["setup"] == {"entry": "limit", "exits": "group"} and row["picked"] is True
    shown = next(r for r in b.state()["eas"]["rows"] if r["kind"] == "group")
    assert shown["label"] == "at their price, half at their TP1, rest at their last TP" and shown["picked"] is True

    # Update the setup works the comparison out again; the way you picked stays
    b._save_setup({"group": "-1001", "name": "Gold VIP", "adding": False, "setup": {"entry": "market", "exits": "half"},
                   "ways": [{"entry": "limit", "exits": "half", "pips": 1}], "signals": 48, "check": None,
                   "worked_at": "2026-12-04T05:00:00+00:00", "warning": None})
    row = ealist.find(b._settings_conn, "-1001")
    assert row["setup"] == {"entry": "limit", "exits": "group"} and row["signals"] == 48 and row["ways"]


def test_a_setup_nobody_picked_follows_update_the_setup(tmp_path):
    from goldsignals import ealist

    b, _ = bridge(tmp_path)
    _group_row(b)
    b._save_setup({"group": "-1001", "name": "Gold VIP", "adding": False, "setup": {"entry": "market", "exits": "half"},
                   "ways": [], "signals": 48, "check": None, "worked_at": "2026-12-04T05:00:00+00:00", "warning": None})
    assert ealist.find(b._settings_conn, "-1001")["setup"] == {"entry": "market", "exits": "half"}


def test_picking_a_way_refuses_what_it_doesnt_know(tmp_path):
    b, _ = bridge(tmp_path)
    _group_row(b)
    assert b.set_ea_way("-1001", "limit", "thirds")["ok"] is False
    assert b.set_ea_way("-9999", "limit", "group") == {"ok": False, "error": "That group's EA isn't on the list any more."}


# --- the app's own Auto trade: Gold Signals places new signals itself, with no EA --------------------------

class TradingLink:
    """An MT5 that's open and logged in (a demo account unless told otherwise); it records what's placed."""

    def __init__(self, demo=True):
        self.account = {"login": "•••567", "server": "Broker-Demo", "currency": "USD", "balance": 1000.0,
                        "demo": demo, "hedging": True}
        self.orders, self.closed, self.moved = [], [], []

    def status(self):
        return {"state": "ready", "detail": "", "account": self.account, "symbol": "XAUUSD"}

    def price(self):
        return {"bid": 2646.8, "ask": 2647.0, "time": 0}

    def place_order(self, direction, lots, sl, tp=None, comment="", limit=None):
        self.orders.append((direction, lots, sl, tp, comment))
        return {"ok": True, "ticket": 880000 + len(self.orders), "price": limit or 2647.0, "volume": lots}


    def close_ticket(self, ticket):
        self.closed.append(ticket)
        return {"ok": True, "was": "trade"}

    def move_sl(self, ticket, sl):
        self.moved.append((ticket, sl))
        return {"ok": True, "sl": sl}


def _trading_bridge(tmp_path, demo=True):
    b, toaster = bridge(tmp_path)
    link = TradingLink(demo)
    b._mt5 = b._api.mt5 = link
    b._poll_once() if hasattr(b, "_poll_once") else None
    b._mt5_status, b._price = link.status(), link.price()
    b.set_balance(1000) if hasattr(b, "set_balance") else None
    return b, link, toaster


AUTO_SIG = "Gold buy now @ 2645-2650\nSL: 2640\nTP1: 2660"


def test_app_auto_trade_places_a_new_signal_once_and_says_so(tmp_path):
    b, link, toaster = _trading_bridge(tmp_path)
    assert b.state()["auto_place"]["on"] is False
    b.practice_post(AUTO_SIG)
    b._auto_place_once()
    assert link.orders == []  # off: nothing is ever placed by itself

    assert b.set_auto_place(True) == {"ok": True}  # a demo account: nothing to confirm
    a = b.state()["auto_place"]
    assert a["on"] is True and a["account"] == "•••567@Broker-Demo" and a["paused"] is None
    b._auto_place_once()
    b._auto_place_once()
    assert len(link.orders) == 1 and link.orders[0][0] == "buy" and link.orders[0][2:4] == (2640.0, 2660.0)
    last = b.state()["auto_place"]["last"]
    assert last["ok"] is True and "Placed" in last["text"] and "SL 2640.00" in last["text"] and "TP 2660.00" in last["text"] and "If the SL is hit: -$7.00" in last["text"]
    assert any("Auto trade" in title for title, _, _ in toaster.shown)

    assert b.set_auto_place(False) == {"ok": True}
    b.practice_post(AUTO_SIG)
    b._auto_place_once()
    assert len(link.orders) == 1


def test_app_auto_trade_confirms_a_live_account_and_stops_if_the_account_changes(tmp_path):
    b, link, _ = _trading_bridge(tmp_path, demo=False)
    b._mode = "live"  # practice signals never go to a real account; the switch itself is what's tested here
    r = b.set_auto_place(True)
    assert r == {"ok": False, "confirm": {"account": "•••567", "server": "Broker-Demo", "name": "Gold Signals"}}
    assert b.state()["auto_place"]["on"] is False
    assert b.set_auto_place(True, "•••111@Other")["ok"] is False
    assert b.set_auto_place(True, "•••567@Broker-Demo") == {"ok": True}

    link.account = dict(link.account, login="•••999")
    b._mt5_status = link.status()
    a = b.state()["auto_place"]
    assert a["on"] is True and "another account" in a["paused"]


def test_app_auto_trade_and_a_groups_ea_never_trade_the_same_signals(tmp_path):
    from goldsignals.db import set_setting

    b, link, _ = _trading_bridge(tmp_path)
    assert b.set_auto_place(True) == {"ok": True}
    set_setting(b._settings_conn, "ea_choice", "copier")  # a group's EA is put in use afterwards
    assert "group's EA is in use" in b.state()["auto_place"]["paused"]
    b.practice_post(AUTO_SIG)
    b._auto_place_once()
    assert link.orders == []
    b.set_auto_place(False)
    r = b.set_auto_place(True)
    assert r["ok"] is False and "Use none" in r["error"]


def test_app_auto_trade_needs_mt5_open(tmp_path):
    b, _ = bridge(tmp_path)  # no MT5 on this PC
    r = b.set_auto_place(True)
    assert r["ok"] is False and "MT5" in r["error"]


def test_app_auto_trade_follows_the_groups_close_on_what_it_placed(tmp_path):
    b, link, toaster = _trading_bridge(tmp_path)
    b.set_auto_place(True)
    b.practice_post(AUTO_SIG)
    b._auto_place_once()
    assert len(link.orders) == 1 and link.closed == []
    b.practice_post("Close now")
    b._auto_place_once()
    b._auto_place_once()
    assert link.closed == [880001]
    last = b.state()["auto_place"]["last"]
    assert last["ok"] is True and "the group said close: closed 1 trade." in last["text"]
    assert any(title == "Auto trade: followed the group" for title, _, _ in toaster.shown)
