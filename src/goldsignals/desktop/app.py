"""The desktop window: pywebview showing ui/index.html, with a Bridge the page calls as window.pywebview.api.

Run with `python -m goldsignals app` (or `Gold Signals.bat`, which hides the console).
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import webbrowser
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path

from goldsignals.config import ConfigError, Settings, load_settings
from goldsignals.db import connect, get_setting, set_setting
from goldsignals.desktop.api import DesktopApi
from goldsignals.desktop.engine import Engine, live_serve, practice_post
from goldsignals.desktop.notify import DesktopNotifier, set_clipboard
from goldsignals.desktop.setup import SetupFlow
from goldsignals.pipeline import Pipeline
from goldsignals.service import live_db_path

log = logging.getLogger(__name__)
UI = Path(__file__).with_name("ui") / "index.html"


class Bridge:
    """Every method here is callable from the page. Internal state is underscore-prefixed, because
    pywebview exposes public attributes to JavaScript."""

    def __init__(
        self,
        config_path: Path,
        toaster=None,
        engine_factory: Callable[..., Engine] = Engine,
        clipboard: Callable[[str], None] = set_clipboard,
        setup_client_factory=None,
    ):
        self._config_path = Path(config_path)
        self._ensure_config()
        self._toaster = toaster
        self._engine_factory = engine_factory
        self._clipboard = clipboard
        factory = {'client_factory': setup_client_factory} if setup_client_factory else {}
        self._setup = SetupFlow(self._config_path, **factory)
        self._lifecycle = threading.RLock()  # one start / stop / switch at a time (double clicks)
        self._lock = threading.RLock()  # guards the shared SQLite connections
        self._paused = False
        data_dir = self._settings().data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        self._settings_db = data_dir / 'app.db'  # risk, balance, preferences: the same in every mode and group
        self._settings_conn = connect(self._settings_db, shared=True)
        self._carry_over_settings(data_dir)
        self._db_path: Path | None = None
        self._window = None
        self._engine = None
        self._conn = None
        self._api: DesktopApi | None = None
        self._practice: Pipeline | None = None
        self._mode = "practice"
        self._select: int | None = None
        self._loop = asyncio.new_event_loop()  # Telegram setup keeps one client across calls, on one loop
        threading.Thread(target=self._loop.run_forever, daemon=True, name="gold-signals-setup").start()
        self._open(None)

    # --- plumbing ----------------------------------------------------------------------------

    def _ensure_config(self) -> None:
        if self._config_path.exists():
            return
        example = self._config_path.with_name("config.example.toml")
        if example.exists():
            shutil.copy(example, self._config_path)
        else:
            self._config_path.write_text('group = ""\n', encoding="utf-8")

    def _settings(self) -> Settings:
        try:
            return load_settings(self._config_path, self._config_path.parent / ".env")
        except ConfigError:  # not set up yet: practice mode still works
            return Settings(api_id=0, api_hash="", bot_token="", group=None, data_dir=self._config_path.parent / "data")

    def _carry_over_settings(self, data_dir: Path) -> None:
        """Once: copy risk / balance / preferences set before app.db existed (they lived per database)."""
        for key in ("risk_pct", "balance", "bring_to_front"):
            if get_setting(self._settings_conn, key) is not None:
                continue
            for old in [data_dir / "practice.db", *sorted(data_dir.glob("gold*.db"))]:
                if not old.exists():
                    continue
                conn = connect(old)
                try:
                    value = get_setting(conn, key)
                finally:
                    conn.close()
                if value is not None:
                    set_setting(self._settings_conn, key, value)
                    break

    def _notifier(self, conn, api: DesktopApi) -> DesktopNotifier:
        return DesktopNotifier(self._toaster, conn, on_new_signal=api.note_new_signal,
                               bring_to_front=self._bring_to_front, on_click=self._clicked)

    def _stop_engine(self) -> None:
        if self._engine is not None:
            self._engine.stop()  # waits for the reader to disconnect (releases the Telegram session)
            self._engine = None

    def _open(self, mode: str | None) -> None:
        """Switch to live (the group's own database) or practice, closing whatever was open."""
        with self._lifecycle:
            self._stop_engine()
            settings = self._settings()
            settings.data_dir.mkdir(parents=True, exist_ok=True)
            ready = self._setup.status()["ready"]
            mode = mode or ("live" if ready else "practice")
            if mode == "live" and not ready:
                mode = "practice"
            with self._lock:  # no window call is using the old connection while it closes
                if self._conn is not None:
                    self._conn.close()
                self._db_path = live_db_path(settings) if mode == "live" else settings.data_dir / "practice.db"
                self._conn = connect(self._db_path, shared=True)
                api = DesktopApi(self._conn, settings, status_source=self._status,
                                 settings_conn=self._settings_conn, lock=self._lock)
                self._api, self._mode, self._practice, self._paused = api, mode, None, False
                if mode == "practice":
                    self._practice = Pipeline(self._conn, settings, self._notifier(self._settings_conn, api),
                                              settings_conn=self._settings_conn)
            if mode == "live":
                self._engine = self._engine_factory(live_serve(
                    settings, lambda conn: self._notifier(conn, api),
                    db_path=self._db_path, settings_db=self._settings_db,
                ))
                self._engine.start()

    def _pause_for_setup(self) -> None:
        """Setup talks to Telegram with the same session file as the reader, so the reader steps aside."""
        with self._lifecycle:
            if self._engine is not None:
                self._stop_engine()
                self._paused = True

    def _status(self) -> dict:
        if self._paused:
            return {"state": "paused", "detail": "Paused while you set up Telegram", "group": None}
        if self._mode == "practice" or self._engine is None:
            return {"state": "not_set_up", "detail": "", "group": None}
        return dict(self._engine.status)

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def _bring_to_front(self) -> None:
        if self._window is None:
            return
        try:
            self._window.restore()
            self._window.show()
            self._window.on_top = True
            threading.Timer(1.0, lambda: setattr(self._window, "on_top", False)).start()
        except Exception:
            log.exception("could not bring the window to the front")

    def _clicked(self, key: str) -> None:
        if key.startswith("sig:"):
            self._select = int(key.split(":")[1])
        self._bring_to_front()

    # --- called by the page ------------------------------------------------------------------

    def state(self) -> dict:
        s = self._api.state()
        s.update({"mode": self._mode, "setup": self._setup.status(), "select": self._select})
        self._select = None
        return s

    def signal_detail(self, message_id):
        return self._api.signal_detail(message_id)

    def reviews(self):
        return self._api.reviews()

    def answer_review(self, message_id, label):
        return self._api.answer_review(message_id, label)

    def set_risk(self, value):
        return self._api.set_risk(value)

    def set_balance(self, value):
        return self._api.set_balance(value)

    def set_bring_to_front(self, on):
        return self._api.set_bring_to_front(bool(on))

    def mark_seen(self, message_id):
        self._api.mark_seen(message_id)
        return {"ok": True}

    def copy(self, text):
        try:
            self._clipboard(str(text))
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True}

    def open_url(self, url):
        if str(url).startswith("https://"):
            webbrowser.open(url)
        return {"ok": True}

    def practice_post(self, text):
        if self._practice is None:
            return {"ok": False, "error": "Switch to Practice in Settings to try messages."}
        with self._api._lock:  # the window's other calls share this connection
            kind = asyncio.run(practice_post(self._practice, self._conn, str(text)))
        return {"ok": True, "kind": kind}

    def set_mode(self, mode):
        if mode not in ("live", "practice"):
            return {"ok": False, "error": "Unknown mode."}
        with self._lifecycle:
            if mode == "live" and not self._setup.status()["ready"]:
                return {"ok": False, "error": "Set up Telegram first, then switch to Live."}
            if mode != self._mode or (mode == "live" and self._engine is None):
                self._open(mode)
        return {"ok": True}

    def setup_save_keys(self, api_id, api_hash):
        self._pause_for_setup()
        return self._run(self._setup.save_api_keys(api_id, api_hash))

    def setup_send_code(self, phone):
        self._pause_for_setup()
        return self._run(self._setup.send_code(phone))

    def setup_sign_in(self, code):
        self._pause_for_setup()
        return self._run(self._setup.sign_in(code))

    def setup_password(self, password):
        self._pause_for_setup()
        return self._run(self._setup.sign_in_password(password))

    def setup_groups(self):
        self._pause_for_setup()
        return self._run(self._setup.list_groups())

    def setup_choose_group(self, group_id):
        result = self._setup.choose_group(int(group_id))
        self._run(self._setup.close())  # release the Telegram session file for the reader
        self._open("live")
        return result

    def setup_cancel(self):
        """The setup sheet closed without finishing: release Telegram and resume whatever can run."""
        self._run(self._setup.close())
        with self._lifecycle:
            if self._paused or (self._mode == "live" and self._engine is None):
                self._open(None)
        return {"ok": True}


def _setup_logging(data_dir: Path) -> None:
    logs = data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(logs / "desktop.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("telethon").setLevel(logging.WARNING)


def run_app(config_path: Path) -> None:
    import webview

    from goldsignals.desktop.notify import WindowsToaster

    config_path = Path(config_path)
    _setup_logging(config_path.parent / "data")
    bridge = Bridge(config_path, toaster=WindowsToaster())
    window = webview.create_window(
        "Gold Signals", url=str(UI), js_api=bridge, width=1280, height=800, min_size=(1000, 640), background_color="#0B0B0C",
    )
    bridge._window = window
    webview.start()
    if bridge._engine is not None:
        bridge._engine.stop()
