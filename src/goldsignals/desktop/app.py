"""The desktop window: pywebview showing ui/index.html, with a Bridge the page calls as window.pywebview.api.

Run with `python -m goldsignals app` (or `Gold Signals.bat`, which hides the console).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import re
import time
import shutil
import threading
import webbrowser
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from goldsignals.backup import backup_data, default_backup_dir, due
from goldsignals.config import ConfigError, Settings, load_settings
from goldsignals.copier import EA_NAME as COPIER_NAME
from goldsignals.copier import FEED_EVERY, STATUS_FILE as COPIER_STATUS_FILE
from goldsignals.copier import CopierTrades, FeedHead, FeedWriter, copier_summary, feed_rows, group_key, signal_copier
from goldsignals import ask as asking
from goldsignals import ealist
from goldsignals.db import connect, get_setting, set_setting
from goldsignals.desktop.api import DesktopApi
from goldsignals.desktop.engine import Engine, live_serve, practice_post
from goldsignals.desktop.notify import DesktopNotifier, set_clipboard
from goldsignals.desktop.earesults import EaResults
from goldsignals.desktop.eawork import ADD_NEEDS, SetupWorker
from goldsignals.desktop.groupcheck import GroupCheck
from goldsignals.desktop.results import Results
from goldsignals.eachoice import CHOICES, AutoRequest, ChoiceWriter
from goldsignals.eachoice import DEFAULT as CHOICE_DEFAULT
from goldsignals.eachoice import LABELS as CHOICE_LABELS
from goldsignals.desktop import single
from goldsignals.desktop import sound
from goldsignals.desktop.setup import SetupFlow, update_config_value, update_env_file
from goldsignals.desktop.startup import Startup
from goldsignals.easetup import Setup
from goldsignals.eadata import record_snapshot, update_outcomes
from goldsignals.gemini import AiUnavailable, GeminiReader
from goldsignals.grader import count_signals, load_group
from goldsignals.models import Signal
from goldsignals.mt5link import Mt5Link
from goldsignals.pipeline import Pipeline
from goldsignals.service import db_path_for, live_db_path
from goldsignals.zoneea import EA_NAME as ZONE_NAME
from goldsignals.zoneea import compile_with_metaeditor, ea_state, find_installs, install_ea, read_status
from goldsignals.zoneea import remove_ea as remove_ea_files
from goldsignals.zoneea import status_summary, update_source

log = logging.getLogger(__name__)
UI = Path(__file__).with_name("ui") / "index.html"
EA_INSTALLS_TTL = 30.0  # seconds between looks for MT5 installs (the page asks for its state every 1.5 s)
EA_BUSY = "An EA is busy being added, updated or removed: wait for it to finish."
SETUP_FIELDS = ("setup", "ways", "signals", "check", "worked_at", "warning")  # what a setup run saves in a group's row
AUTO_EAS = ("copier", "zone")  # the EAs whose Auto trade the app can switch
AUTO_NO_EA = "No EA is in use: click Use on one first."
AUTO_PLACE_COPIER = "A group's EA is in use and would trade the same signals: click Use none on the EA page first."
MAX_GROUPS = 6  # how many groups the app reads at once
MAX_GROUPS_ERROR = f"The app reads up to {MAX_GROUPS} groups at once: stop reading one first."
LAST_GROUP_ERROR = "The app needs one group to read: add another one first."
SAME_TRADE_MINUTES = 30  # two groups posting the same direction this close in time and price are one trade
SAME_TRADE_PRICE = 3.0
AUTO_ANSWER_SECONDS = 20  # how long an EA gets to answer the app's Auto trade switch (it reads it every second)
GEMINI_SAMPLE = "Gold buy now @ 4180-4185\nSL: 4175\nTP: Open"  # what saving a Gemini key tests it with
_GEMINI_KEY_RE = re.compile(r"^[A-Za-z0-9_\-.]{20,200}$")  # Google's newer keys ("AQ.…") have a dot


def _short(e: Exception) -> str:
    """An error in a few words for the page: its first line (its kind when it has no text)."""
    lines = str(e).strip().splitlines()
    text = lines[0].strip() if lines else ""
    text = text or type(e).__name__
    return text if len(text) <= 160 else text[:157] + "..."


def auto_place_text(mid: int, r: dict) -> str:
    """What the app's Auto trade just placed for a signal, in a line: the orders, their SL and TPs, and the risk."""
    orders, risk = r["orders"], r["risk"]
    lots = orders[0]["lots"]
    count = f"{len(orders)} x {lots:.2f} lots" if len(orders) > 1 else f"{lots:.2f} lots"
    if r["limit"] is None:
        where = f"at about {orders[0]['price']:.2f}"
    else:
        where = f"as a limit at {r['limit']:.2f}" + (", waiting up to an hour" if r["expires"] else ", waiting until you delete it in MT5")
    tps = [f"{o['tp']:.2f}" for o in orders if o["tp"] is not None]
    tp = f", TP {', '.join(tps)}" if tps else ", no TP"
    over = "" if risk["fits"] else f", over your {risk['limit_pct']:g}% limit"
    failed = f" {len(r['errors'])} more not placed: {r['errors'][0]}" if r["errors"] else ""
    if r.get("cut_from"):
        failed += f" Only {len(orders)} of their {r['cut_from']} TPs: your max loss per signal is ${r['max_loss']:g}."
    if r.get("one_only"):
        failed += " Only their first TP: this is a netting account, which keeps one gold position."
    return (f"Placed signal #{mid}: {r['direction'].upper()} {count} {where}, SL {r['sl']:.2f}{tp}. "
            f"If the SL is hit: -${risk['amount']:.2f} ({risk['pct']:g}%{over}).{failed}")


def same_trade(a: dict, b: dict) -> bool:
    """Two groups' signals that are the same trade: the same direction, posted within SAME_TRADE_MINUTES of each
    other, their entries within SAME_TRADE_PRICE dollars (as DesktopApi.auto_trade_of gives them)."""
    if a["direction"] != b["direction"]:
        return False
    if abs((a["at"] - b["at"]).total_seconds()) > SAME_TRADE_MINUTES * 60:
        return False
    return a["low"] - SAME_TRADE_PRICE <= b["high"] and b["low"] - SAME_TRADE_PRICE <= a["high"]


@dataclasses.dataclass
class GroupRead:
    """One of the groups read in Live mode: its database, open for the window, and its own DesktopApi."""
    conn: object
    api: DesktopApi
    path: Path


class NamedToaster:
    """Notifications that start with the group's name, while more than one group is read."""

    def __init__(self, toaster, name: Callable[[], str | None]):
        self._toaster, self._name = toaster, name

    def _named(self, lines: list[str]) -> list[str]:
        name = self._name()
        return [f"{name} · {lines[0]}" if lines else name, *lines[1:]] if name else lines

    def show(self, title: str, lines: list[str], on_click) -> None:
        self._toaster.show(title, self._named(lines), on_click)

    def __getattr__(self, name):
        if name == "show_silent" and hasattr(self._toaster, "show_silent"):
            return lambda title, lines, on_click: self._toaster.show_silent(title, self._named(lines), on_click)
        raise AttributeError(name)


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
        mt5=None,
        start_poller: bool = True,
        ea_appdata: Path | None = None,
        compile_ea=None,
        fetch_ea=None,
        gemini_post=None,
        price_download=None,
        play_sound=None,
    ):
        self._config_path = Path(config_path)
        self._play_sound = play_sound or sound.play  # tests pass a stand-in, so nothing beeps
        self._alerts: list[dict] = []  # new signals the window hasn't shown yet (state() hands them over once)
        self._gemini_post = gemini_post  # tests pass a stand-in, so nothing reaches Google
        # The GoldZoneSignals EA: MT5's folders live under %APPDATA% (its status file, its installs). Tests pass
        # their own folder, compiler and GitHub fetch, so they never read this PC's MT5, run MetaEditor or git pull.
        self._ea_appdata = Path(ea_appdata) if ea_appdata is not None else Path(
            os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        self._compile_ea = compile_ea or compile_with_metaeditor
        self._fetch_ea = fetch_ea or update_source
        self._ea_installs: list = []
        self._ea_installs_at: float | None = None  # time.monotonic() of the last look
        self._ea_state = "none"  # ea_state() as of that look: "none", "old" or "current"
        self._ea_status = None  # the last good read of the EA's status file (kept while MT5 has it busy)
        # The GoldGroupCopier EA: it places the group's signals, which the app writes for it (Live mode only)
        self._copier_state = "none"  # ea_state() for the copier, as of the last look at the installs
        self._copier_status = None  # the last good read of copier.txt
        self._feed = FeedWriter(self._ea_appdata)
        self._setup_warned = None  # the in-use EA's damaged setup last logged by `_feed_head` (logged once)
        self._copier_trades = CopierTrades(self._ea_appdata)
        self._choice = ChoiceWriter(self._ea_appdata)  # which EA may trade, written for both EAs to read
        self._auto_asked: dict | None = None  # the app's last Auto trade request: request, at, done, error
        # The app's own Auto trade (no EA): the signals it already tried, by database and id, and its last result
        self._auto_tried: set[tuple[str, int]] = set()
        self._auto_last: dict | None = None
        # One EA action at a time (Use, Remove, Add, Update the setup, the installs; double clicks): taken without
        # waiting (`_alone`), and never while holding `_lock`, which is only taken inside it for moments
        self._ea_installing = threading.Lock()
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
        read_group = self._settings().group
        ealist.ensure(self._settings_conn, str(read_group) if read_group else None, datetime.now(UTC))
        self._db_path: Path | None = None
        # The group whose database is open in Live mode (None in Practice): set with `_db_path`, under `_lock`. While a
        # switch of groups stops the old reader, config.toml already names the new group, so the copier's file and its
        # lines go by this group, never by config's
        self._db_group: str | None = None
        self._mt5 = mt5 or Mt5Link()
        self._price: dict | None = None  # latest gold price from MT5 (the poller refreshes it)
        self._mt5_status: dict = {'state': 'checking', 'detail': 'Looking for MT5…', 'account': None, 'symbol': None}
        self._mt5_checked = 0.0
        self._closing = False
        self._quitting = False  # set by the tray's Quit: then closing the window really quits
        self._startup = Startup(self._config_path)
        self._backup_error: str | None = None
        self._window = None
        self._engine = None
        self._conn = None
        # Live mode reads several groups at once, each into its own database: {group: GroupRead}. `_conn`, `_api`,
        # `_db_path` and `_db_group` are the one on screen (config.toml's group). Empty in Practice.
        self._gs: dict[str, GroupRead] = {}
        self._api: DesktopApi | None = None
        self._practice: Pipeline | None = None
        self._mode = "practice"
        self._select: int | None = None
        self._show_message: int | None = None  # a "needs a look" notification was clicked: open Messages at it
        # Results: the group's signals replayed on real gold prices (tests pass a stand-in for the price feed)
        self._results = Results(self._results_db, lambda: self._settings().data_dir / "prices" / "XAUUSD",
                                download=price_download)
        # The EA page's Add and Update the setup: a group's old signals replayed six ways, in the background
        self._setups = SetupWorker(lambda: data_dir / "prices" / "XAUUSD", self._save_setup, download=price_download)
        # The EA page: the GoldZoneSignals EA replayed on the same prices, next to the group's signals
        self._ea_results = EaResults(self._results_db, lambda: self._settings().data_dir / "prices" / "XAUUSD",
                                     download=price_download)
        # Results' "Can this group's strategy be copied?": hints from the group's history and the saved gold prices
        self._group_check = GroupCheck(self._results_db, lambda: self._settings().data_dir / "prices" / "XAUUSD")
        self._loop = asyncio.new_event_loop()  # Telegram setup keeps one client across calls, on one loop
        threading.Thread(target=self._loop.run_forever, daemon=True, name="gold-signals-setup").start()
        self._open(None)
        if start_poller:
            threading.Thread(target=self._poll_forever, daemon=True, name='gold-signals-mt5').start()
            threading.Thread(target=self._backup_forever, daemon=True, name='gold-signals-backup').start()
            threading.Thread(target=self._feed_forever, daemon=True, name='gold-signals-copier-feed').start()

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
            return Settings(api_id=0, api_hash="", bot_token="", group=None, data_dir=self._config_path.parent / "data",
                            env_path=self._config_path.parent / ".env")

    def _results_db(self) -> Path | None:
        """The group's own database (Results grades its signals in every mode), if the group was ever connected."""
        path = live_db_path(self._settings())
        return path if path.exists() else None

    def _gemini(self, settings: Settings) -> GeminiReader:
        """Reads the messages the rules can't, with the key saved in .env (Settings › Gemini)."""
        reader = GeminiReader.from_settings(settings)
        if self._gemini_post is not None:
            reader._post = self._gemini_post
        return reader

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

    def _notifier(self, conn, api: DesktopApi, group: str | None = None) -> DesktopNotifier:
        """`group`: one of the groups read in Live mode. Its notifications name it while several are read, and a
        click on one shows that group."""
        toaster = self._toaster
        if group is not None:
            toaster = NamedToaster(toaster, lambda: self._group_name(group) if len(self._gs) > 1 else None)
        return DesktopNotifier(toaster, conn, on_new_signal=lambda mid: self._on_new_signal(api, mid),
                               bring_to_front=self._bring_to_front, on_click=lambda key: self._clicked(key, group),
                               quiet_signals=self._alert_sound_on)

    def _alert_sound_on(self) -> bool:
        with self._lock:
            return get_setting(self._settings_conn, "alert_sound") != "0"

    def _alert(self, api: DesktopApi, message_id: int) -> None:
        """A new signal's alert: its sound (unless turned off) and a card in the window, naming its group."""
        alert = api.alert_for(message_id)
        if alert is None:
            return
        group = next((g for g, read in self._gs.items() if read.api is api), None)
        alert["group"] = group
        alert["group_name"] = self._group_name(group) if group is not None and len(self._gs) > 1 else None
        self._alerts = [*self._alerts[-9:], alert]
        if self._alert_sound_on():
            self._play_sound(alert["direction"])

    def set_alert_sound(self, on):
        return self._api.set_alert_sound(bool(on))

    def test_alert(self):
        """Settings' Test: the alert as a new signal makes it, with a made-up signal."""
        price = (self._price or {}).get("ask") or 4180.0
        base = round(float(price))
        self._alerts = [*self._alerts[-9:], {
            "signal_id": None, "direction": "buy", "entry_low": base, "entry_high": base + 5.0, "sl": base - 8.0,
            "tps": [base + 12.0, base + 20.0], "tp_open": False, "market": True, "at": datetime.now(UTC).isoformat(),
            "group": None, "group_name": "Test alert", "test": True}]
        if self._alert_sound_on():
            self._play_sound("buy")
        return {"ok": True}

    # --- the groups read together (Live mode) ------------------------------------------------------------------

    def _read_list(self) -> list[dict]:
        """The groups Live mode reads: [{"group", "name", "auto"}], config.toml's group (the one on screen) always
        among them. `auto`: the app's Auto trade copies this group's signals."""
        with self._lock:
            raw = get_setting(self._settings_conn, "read_groups")
        try:
            saved = json.loads(raw) if raw else []
        except ValueError:
            saved = []
        rows, seen = [], set()
        for r in saved if isinstance(saved, list) else []:
            group = str(r.get("group") or "") if isinstance(r, dict) else ""
            if group and group not in seen:
                seen.add(group)
                rows.append({"group": group, "name": str(r.get("name") or ""), "auto": r.get("auto") is not False})
        shown = self._settings().group
        if shown is not None and str(shown) not in seen:
            rows.append({"group": str(shown), "name": "", "auto": True})
        return rows

    def _save_read_list(self, rows: list[dict]) -> None:
        with self._lock:
            set_setting(self._settings_conn, "read_groups", json.dumps(rows))

    def _group_name(self, group: str, saved: str = "") -> str:
        title = (getattr(self._engine, "group_status", None) or {}).get(group, {}).get("group")
        if title:
            return title
        if not saved:
            saved = next((r["name"] for r in self._read_list() if r["group"] == group), "")
        return saved or f"Group {group}"

    def _groups_state(self) -> list[dict]:
        """state()'s "groups": every group read, the one on screen marked `viewing`, with the reader's word on each
        and how many of its signals are new. A group's Telegram title is saved as its name once the reader knows it."""
        rows = self._read_list()
        statuses = (getattr(self._engine, "group_status", None) or {}) if self._mode == "live" else {}
        out, renamed = [], False
        for r in rows:
            group, st = r["group"], statuses.get(r["group"]) or {}
            if st.get("group") and st["group"] != r["name"]:
                r["name"], renamed = st["group"], True
            read = self._gs.get(group)
            out.append({"group": group, "name": r["name"] or f"Group {group}", "auto": r["auto"],
                        "viewing": group == str(self._settings().group), "state": st.get("state") or "",
                        "detail": st.get("detail") or "", "new": read.api.new_count() if read else 0})
        if renamed:
            self._save_read_list(rows)
        return out

    def _view(self, group: str) -> bool:
        """Show another of the groups being read. Nothing restarts: every group keeps being read."""
        with self._lifecycle:
            read = self._gs.get(group)
            if self._mode != "live" or read is None:
                return False
            if self._db_group != group:
                update_config_value(self._config_path, "group", json.dumps(group))
                with self._lock:
                    self._conn, self._api, self._db_path, self._db_group = read.conn, read.api, read.path, group
            return True

    def view_group(self, group):
        """A group's tab was clicked."""
        if self._view(str(group)):
            return {"ok": True}
        return {"ok": False, "error": "The app isn't reading that group: add it on the Groups page."}

    def add_group(self, group_id, name=""):
        """Read one more group (picked from your Telegram groups), next to the others, and show it."""
        group = str(int(group_id))
        rows = self._read_list()
        if group not in {r["group"] for r in rows}:
            if len(rows) >= MAX_GROUPS:
                self.setup_cancel()  # the picker paused the reader: read on
                return {"ok": False, "error": MAX_GROUPS_ERROR}
            rows.append({"group": group, "name": str(name or "")[:80], "auto": True})
            self._save_read_list(rows)
        update_config_value(self._config_path, "group", json.dumps(group))
        self._read_live()
        return {"ok": True}

    def stop_group(self, group):
        """Stop reading a group. What the app saved of it stays, and adding it again picks up where it was."""
        group = str(group)
        rows = self._read_list()
        left = [r for r in rows if r["group"] != group]
        if len(left) == len(rows):
            return {"ok": True}
        if not left:
            return {"ok": False, "error": LAST_GROUP_ERROR}
        with self._lifecycle:
            self._save_read_list(left)
            if str(self._settings().group) == group:
                update_config_value(self._config_path, "group", json.dumps(left[0]["group"]))
            if self._mode == "live":
                self._open("live")
        return {"ok": True}

    def set_group_auto(self, group, on):
        """Whether the app's Auto trade copies this group's signals (it follows what it already placed either way)."""
        rows = self._read_list()
        for r in rows:
            if r["group"] == str(group):
                r["auto"] = bool(on)
                self._save_read_list(rows)
                return {"ok": True}
        return {"ok": False, "error": "The app isn't reading that group."}

    def _stop_engine(self) -> None:
        if self._engine is not None:
            self._engine.stop(timeout=15.0)  # wait for the reader to disconnect (releases the Telegram session)
            if getattr(self._engine, "is_alive", lambda: False)():
                log.warning("the reader is still stopping after 15 s")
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
            ai = self._gemini(settings)
            shown = str(settings.group) if mode == "live" and settings.group is not None else None
            others = [r["group"] for r in self._read_list() if r["group"] != shown][:MAX_GROUPS - 1] if shown else []

            def api_for(conn, own: Settings) -> DesktopApi:
                return DesktopApi(conn, own, status_source=self._status,
                                  settings_conn=self._settings_conn, lock=self._lock, mt5=self._mt5,
                                  market=lambda: self._price, mt5_status=lambda: self._mt5_status,
                                  practice=(mode == "practice"), ai=ai)

            with self._lock:  # no window call is using the old connection while it closes
                db_path = live_db_path(settings) if mode == "live" else settings.data_dir / "practice.db"
                conn = connect(db_path, shared=True)  # first: if it can't be opened, the old database stays open
                api = api_for(conn, settings)
                gs: dict[str, GroupRead] = {shown: GroupRead(conn, api, db_path)} if shown else {}
                for group in others:  # the other groups read at the same time, each in its own database
                    path = db_path_for(settings.data_dir, group)
                    try:
                        other = connect(path, shared=True)
                    except Exception:
                        log.exception("can't open group %s's database: it isn't read", group)
                        continue
                    gs[group] = GroupRead(other, api_for(other, dataclasses.replace(settings, group=group)), path)
                for old in {id(c): c for c in [self._conn, *(g.conn for g in self._gs.values())] if c is not None}.values():
                    old.close()
                self._db_path, self._conn, self._gs = db_path, conn, gs
                self._db_group = shown
                if shown:  # the list as it's read now: the group on screen first-class among the others
                    saved = {r["group"]: r for r in self._read_list()}
                    self._save_read_list([saved.get(g) or {"group": g, "name": "", "auto": True}
                                          for g in sorted(gs, key=lambda g: list(saved).index(g) if g in saved else 99)])
                self._api, self._mode, self._practice, self._paused = api, mode, None, False
                if mode == "practice":
                    self._practice = Pipeline(self._conn, settings, self._notifier(self._settings_conn, api),
                                              settings_conn=self._settings_conn, ai=ai)
            if mode == "live":
                if len(gs) > 1:
                    serve = live_serve(
                        settings, lambda conn, group: self._notifier(conn, gs[group].api, group),
                        settings_db=self._settings_db, ai=ai, groups=[(g, r.path) for g, r in gs.items()])
                else:
                    serve = live_serve(settings, lambda conn: self._notifier(conn, api, shown),
                                       db_path=self._db_path, settings_db=self._settings_db, ai=ai)
                self._engine = self._engine_factory(serve)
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
        status = dict(self._engine.status)
        own = (getattr(self._engine, "group_status", None) or {}).get(self._db_group or "")
        if own:  # several groups are read: the pill is about the one on screen, unless the whole reader has news
            if status["state"] in ("catching_up", "reading"):
                return dict(own)
            status["group"] = own.get("group") or status.get("group")
        return status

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

    def _on_new_signal(self, api: DesktopApi, message_id: int) -> None:
        """A live signal just arrived: badge it NEW and keep the market snapshot for the EA data."""
        api.note_new_signal(message_id)
        try:
            self._alert(api, message_id)
        except Exception:
            log.exception("the new signal's alert failed")
        price = self._price
        if not price:
            return
        now = datetime.now(UTC)
        with self._lock:
            row = api.conn.execute("SELECT date FROM messages WHERE id = ?", (message_id,)).fetchone()
            if row is None:
                return
            age = (now - datetime.fromisoformat(row[0])).total_seconds()
            if age > self._settings().late_after_minutes * 60:
                return  # caught up late: today's price isn't "the price when it arrived"
            record_snapshot(api.conn, message_id, price["bid"], price["ask"], now)

    def _clicked(self, key: str, group: str | None = None) -> None:
        """A notification was clicked: open the signal it's about, in its group."""
        if group is not None and self._mode == "live" and not self._view(group):
            self._bring_to_front()
            return
        kind, _, rest = key.partition(":")
        message_id = int(rest.split(":")[0]) if rest.split(":")[0].isdigit() else None
        if kind == "fu" and message_id is not None:
            with self._lock:
                row = self._conn.execute("SELECT signal_id FROM links WHERE followup_id = ?", (message_id,)).fetchone()
            message_id = row[0] if row and row[0] is not None else None
        if kind in ("sig", "fu", "edit", "del") and message_id is not None:
            self._select = message_id
        if kind == "chk" and message_id is not None:
            self._show_message = message_id
        if kind == "aiwait":
            self._show_message = 0  # the Messages list itself
        self._bring_to_front()

    def _poll_once(self) -> None:
        """Refresh MT5's status (every 5 s) and gold's price; feed open signals' outcome tracking."""
        now = time.monotonic()
        interval = 5 if self._mt5_status["state"] == "ready" else 30  # gentle while MT5 is closed or logged out
        if now - self._mt5_checked >= interval or self._mt5_status["state"] == "checking":
            self._mt5_status = self._mt5.status()
            self._mt5_checked = now
        price = self._mt5.price() if self._mt5_status["state"] == "ready" else None
        self._price = price
        if price:
            with self._lock:
                if self._conn is not None:
                    update_outcomes(self._conn, price["bid"], price["ask"], datetime.now(UTC))

    def _poll_forever(self) -> None:
        while not self._closing:
            try:
                self._poll_once()
            except Exception:
                log.exception("MT5 poll failed")
                self._price = None
            time.sleep(1.0)

    def _before_hide(self) -> None:
        """The window is going to the tray: if setup had paused the reader, resume it."""
        if self._paused:
            self.setup_cancel()

    def _backup_dir(self) -> Path | None:
        with self._lock:
            chosen = get_setting(self._settings_conn, "backup_dir")
        return Path(chosen) if chosen else default_backup_dir()

    def _backup_if_due(self) -> bool:
        """Back up when the last backup is a day old (or there's none). True if one was made."""
        with self._lock:
            last = get_setting(self._settings_conn, "last_backup_at")
        if not due(last, datetime.now(UTC)) or self._backup_dir() is None:
            return False
        return self.backup_now()["ok"]

    def _backup_forever(self) -> None:
        time.sleep(60)  # let the app start first
        while not self._closing:
            try:
                self._backup_if_due()
            except Exception:
                log.exception("scheduled backup failed")
            time.sleep(30 * 60)

    def _close(self) -> None:
        self._closing = True
        with self._lifecycle:
            self._stop_engine()

    def _mt5_installs(self, fresh: bool = False) -> list:
        """This PC's MT5 data folders, and whether the EA in them is this app's version, looked up at most every
        30 s (or now, when `fresh`)."""
        now = time.monotonic()
        if fresh or self._ea_installs_at is None or now - self._ea_installs_at >= EA_INSTALLS_TTL:
            self._ea_installs = find_installs(self._ea_appdata)
            self._ea_state = ea_state(self._ea_installs)
            self._copier_state = ea_state(self._ea_installs, name=COPIER_NAME)
            self._ea_installs_at = now
        return self._ea_installs

    def _zone_ea(self) -> dict:
        """The GoldZoneSignals EA as the page shows it: its status file's summary, whether it's installed, and
        `install_state`: "none", "old" (MT5's copy isn't this app's version) or "current"."""
        try:
            self._ea_status = read_status(self._ea_appdata, previous=self._ea_status)
            summary = status_summary(self._ea_status, datetime.now(UTC))
            self._mt5_installs()
            summary["install_state"] = self._ea_state
            summary["installed"] = self._ea_state != "none"
            summary.update(self._choice_fields("zone", self._ea_status, summary))
            return summary
        except Exception:  # the EA's part must never break the window's state
            log.exception("couldn't read the EA's status")
            summary = status_summary(None, datetime.now(UTC))
            summary["install_state"] = "none"
            summary["installed"] = False
            summary.update(self._choice_fields("zone", None, summary))
            return summary

    # --- which EA trades (Settings' switch, written to ea_choice.txt for both EAs) --------------------------------

    def _ea_choice(self) -> str:
        """The EA that may trade, as chosen in Settings: "none", "copier" or "zone" (none until one is chosen)."""
        with self._lock:
            use = get_setting(self._settings_conn, "ea_choice")
        return use if use in CHOICES else CHOICE_DEFAULT

    def _choice_fields(self, me: str, st, summary: dict) -> dict:
        """For an EA's summary: whether it's the one chosen, what it last read from ea_choice.txt (None when its
        status doesn't say: a version too old to know the switch; "" when it found no file), and `ignores_switch`:
        it's running, too old to know the switch, with its Auto trade ON, so it trades whatever is chosen."""
        app_choice = st.values.get("app_choice") if st else None
        ignores = bool(summary.get("fresh") and summary.get("auto")) and app_choice is None
        return {"chosen": self._ea_choice() == me, "app_choice": app_choice, "ignores_switch": ignores}

    def _choice_once(self) -> bool:
        """Keep ea_choice.txt saying the app's choice: written when it's missing or says otherwise. Never raises."""
        try:
            asked = self._auto_asked
            return self._choice.ensure(self._ea_choice(), asked["request"] if asked else None)
        except Exception:
            log.exception("writing the EA choice failed")
            return False

    # --- Auto trade, switched from the app (a request in ea_choice.txt; the EA's status file answers) --------------

    def _auto_trade(self) -> dict:
        """state()'s "auto_trade": the EA in use, whether the app can switch its Auto trade (`why` not), whether it's
        on, the account MT5 is logged into, a request still `pending` ("on"/"off") and the last one's `error`. Read
        after `_zone_ea` and `_copier`, which refresh the status files."""
        use = self._ea_choice()
        out = {"ea": None, "name": None, "available": False, "why": AUTO_NO_EA, "on": False, "account": None,
               "server": None, "demo": False, "pending": None, "error": None}
        if use not in AUTO_EAS:
            return out
        name = CHOICE_LABELS[use]
        st = self._copier_status if use == "copier" else self._ea_status
        fresh = st is not None and status_summary(st, datetime.now(UTC))["fresh"]
        out.update({"ea": use, "name": name})
        if not fresh:
            out["why"] = f"{name} isn't running in MT5: attach it to an XAUUSD chart first."
        elif "app_auto" not in st.values:
            out["why"] = f"{name} in MT5 is an older version: click Update in MT5 on its row first."
        else:
            out.update({"available": True, "why": None})
        if fresh:
            out.update({"on": st.auto, "account": st.account, "server": st.server, "demo": st.demo})
        asked = self._auto_asked
        if asked is not None and asked["request"].ea == use:
            req, answer = asked["request"], (st.values.get("app_auto", "") if fresh else "")
            done, _, detail = answer.partition(" ")
            if asked["error"] is None and not asked["done"]:
                if done == str(req.id):
                    asked["done"] = True
                    if detail != "ok":
                        asked["error"] = f"{name} didn't switch: {detail or 'it gave no reason'}."
                elif time.monotonic() - asked["at"] >= AUTO_ANSWER_SECONDS:
                    asked["error"] = f"{name} didn't answer. Check that it's still running in MT5, then try again."
            if asked["error"] is None and not asked["done"]:
                out["pending"] = "on" if req.on else "off"
            out["error"] = asked["error"]
        return out

    def set_auto_trade(self, on, account=None):
        """The app's Auto trade switch, for the EA in use. Turning it on for a live account first returns `confirm`
        (the account, its server and the EA's name): the window asks, then calls again with that `account`. The EA
        does the request within a second or two; state()["auto_trade"] then shows it, or why not."""
        on = bool(on)
        self._zone_ea(), self._copier()  # the status files, now
        a = self._auto_trade()
        if not a["available"]:
            return {"ok": False, "error": a["why"]}
        if on and not a["demo"] and str(account or "") != a["account"]:
            if account:
                return {"ok": False, "error": "MT5 is logged into another account now: try again."}
            return {"ok": False, "confirm": {"account": a["account"], "server": a["server"], "name": a["name"]}}
        last = self._auto_asked["request"].id if self._auto_asked else 0
        request = AutoRequest(on, a["ea"], a["account"], max(int(time.time()), last + 1))
        self._auto_asked = {"request": request, "at": time.monotonic(), "done": False, "error": None}
        self._choice_once()
        if self._choice.error:
            error, self._auto_asked = self._choice.error, None
            return {"ok": False, "error": error}
        return {"ok": True}

    # --- Auto trade by the app itself: it places each new signal in MT5, with no EA on a chart ---------------------

    def _auto_place_saved(self) -> tuple[bool, str | None]:
        with self._lock:
            on = get_setting(self._settings_conn, "auto_place") == "1"
            account = get_setting(self._settings_conn, "auto_place_account")
        return on and bool(account), account

    def _auto_place_paused(self, account: str | None) -> str | None:
        """Why the app's Auto trade, though on, places nothing right now (None: it's placing)."""
        if self._ea_choice() == "copier":
            return AUTO_PLACE_COPIER
        status = self._mt5_status
        if status["state"] != "ready":
            return "MT5 isn't open and logged in: nothing is placed until it is."
        acct = status["account"]
        if f"{acct['login']}@{acct['server']}" != account:
            return "MT5 is logged into another account than the one this was turned on for: turn it off and on again."
        if self._mode != "live" and not acct["demo"]:
            return "Practice signals only go to a DEMO account: switch to Live for the group's real signals."
        return None

    def _auto_place(self) -> dict:
        """state()'s "auto_place": the app's own Auto trade switch, the account it's on for, why it's `paused`, its
        `last` result."""
        on, account = self._auto_place_saved()
        return {"on": on, "account": account if on else None, "paused": self._auto_place_paused(account) if on else None,
                "last": self._auto_last, "max_loss": self._api.auto_max_loss() if self._api else None}

    def set_auto_place(self, on, account=None):
        """The app's own Auto trade switch. Turning it on for a live account first returns `confirm` (the account
        and its server): the window asks, then calls again with that `account` ("•••567@Server")."""
        if not on:
            with self._lock:
                set_setting(self._settings_conn, "auto_place", "0")
            return {"ok": True}
        if self._ea_choice() == "copier":
            return {"ok": False, "error": AUTO_PLACE_COPIER}
        status = self._mt5.status()
        if status["state"] != "ready":
            return {"ok": False, "error": f"MT5 isn't ready: {status['detail'] or 'open it and log in first.'}"}
        self._mt5_status = status
        acct = status["account"]
        now = f"{acct['login']}@{acct['server']}"
        if not acct["demo"] and str(account or "") != now:
            if account:
                return {"ok": False, "error": "MT5 is logged into another account now: try again."}
            return {"ok": False, "confirm": {"account": acct["login"], "server": acct["server"], "name": "Gold Signals"}}
        with self._lock:
            set_setting(self._settings_conn, "auto_place_account", now)
            set_setting(self._settings_conn, "auto_place", "1")
        return {"ok": True}

    # --- Ask: questions about the group's signals, their results and gold's price (answered by Gemini) -------------

    def _ask_facts(self) -> dict:
        now = datetime.now(UTC)
        with self._lock:
            signals, follow = load_group(self._conn) if self._conn is not None else ([], {})
        status = self._api.status_source() if self._api and self._api.status_source else {}
        if self._results.get("all").get("state") in ("none", "error"):
            self._results.refresh()  # work the replay out in the background: the next question has it
        ready = self._mt5_status["state"] == "ready"
        facts = {
            "now_local": f"{now.astimezone():%Y-%m-%d %H:%M %A}",
            "group": status.get("group") or "not connected",
            "mode": "live (the group's real signals)" if self._mode == "live" else "practice (messages typed in to try the app)",
            "signals": asking.signal_facts(signals, follow, now),
            "replay": asking.replay_facts(lambda period: self._results.get(period)),
            "market": asking.market_facts(self._mt5.price() if ready else None,
                                          self._mt5.bars("H1", 48) if ready else [], self._mt5.bars("D1", 14) if ready else []),
        }
        return facts

    def ask(self, question, history=None):
        """Answer a question on the Ask page: {"ok", "answer"} or {"ok": False, "error"}."""
        settings = self._settings()
        reader = GeminiReader.from_settings(settings)
        if self._gemini_post:
            reader = GeminiReader(reader._key, settings.gemini_model, post=self._gemini_post)
        if not reader.configured():
            return {"ok": False, "error": "Ask needs Gemini: add your free Gemini API key in Settings first."}
        try:
            facts = self._ask_facts()
        except Exception:
            log.exception("gathering the facts for Ask failed")
            return {"ok": False, "error": "Couldn't gather the group's figures: see the log."}
        return asking.answer(reader, question, history if isinstance(history, list) else [], facts)

    def set_auto_max_loss(self, value):
        """The most one signal's orders from the app's Auto trade may lose at the SL, in $ (empty: no limit)."""
        return self._api.set_auto_max_loss(value)

    def _auto_targets(self) -> list[tuple[str, str | None, DesktopApi, bool]]:
        """What the app's Auto trade works on: (key, name, api, copies) for each group read in Live mode, or for
        Practice. `name` only while several groups are read; `copies` is the group's own Auto trade switch."""
        with self._lock:
            mode, api, gs = self._mode, self._api, dict(self._gs)
        if mode != "live" or not gs:
            return [("practice" if mode != "live" else str(self._db_group), None, api, True)] if api else []
        rows = {r["group"]: r for r in self._read_list()}
        return [(g, self._group_name(g, rows.get(g, {}).get("name", "")) if len(gs) > 1 else None, read.api,
                 rows.get(g, {}).get("auto", True)) for g, read in gs.items()]

    @staticmethod
    def _same_trade_placed(key: str, api: DesktopApi, mid: int, targets: list) -> str | None:
        """The name of another group whose signal, already placed and still open, is the same trade as this one."""
        mine = api.auto_trade_of(mid)
        if mine is None:
            return None
        for other, name, other_api, _ in targets:
            if other != key and any(same_trade(mine, t) for t in other_api.auto_open_trades()):
                return name or f"Group {other}"
        return None

    def trades(self):
        """The Trades page: every order placed from the groups' signals, each marked with the group it came from, and
        each group's score (orders won and lost, win %, profit) to compare them."""
        with self._lock:
            mode, api, gs = self._mode, self._api, dict(self._gs)
        if mode == "live" and gs:
            names = {r["group"]: r["name"] for r in self._read_list()}
            order = [g for g in names if g in gs] + [g for g in gs if g not in names]  # as the tabs stand
            sources = [(g, self._group_name(g, names.get(g, "")), gs[g].api) for g in order]
        else:
            sources = [("practice", "Practice", api)] if api else []
        trades, scores = [], []
        for key, name, source in sources:
            rows = source.trades()
            for r in rows:
                r["group"], r["group_name"] = key, name
            closed = [r for r in rows if r["state"] == "closed"]
            won = sum(1 for r in closed if r["profit"] > 0)
            scores.append({"group": key, "name": name, "orders": len(rows), "won": won, "lost": len(closed) - won,
                           "open": sum(1 for r in rows if r["state"] in ("open", "waiting")),
                           "win_pct": round(100 * won / len(closed)) if closed else None,
                           "profit": round(sum(r["profit"] for r in closed), 2),
                           "floating": round(sum(r["profit"] or 0.0 for r in rows if r["state"] == "open"), 2)})
            trades += rows
        trades.sort(key=lambda r: (r["at"], r["ticket"]), reverse=True)
        return {"groups": scores, "trades": trades[:300], "mt5_ready": self._mt5_status["state"] == "ready",
                "currency": (self._mt5_status.get("account") or {}).get("currency")}

    def _auto_place_once(self) -> None:
        """Copy the signals that just came in into MT5, each tried once: one order per TP, without asking. Every
        group read is copied (unless its own switch is off); a trade two groups post is placed once, the first."""
        on, account = self._auto_place_saved()
        if not on or self._api is None or self._auto_place_paused(account) is not None:
            return
        targets = self._auto_targets()

        def tell(key, name, mid, ok, text, title):
            text = f"{name}: {text}" if name else text
            log.info("auto trade (app): %s", text)
            self._auto_last = {"signal_id": mid, "group": key, "at": datetime.now(UTC).isoformat(), "ok": bool(ok),
                               "text": text}
            self._toaster.show(title, [text], lambda: self._clicked(f"sig:{mid}", key if key in self._gs else None))

        due = []  # every group's new signals, in the order they were posted: of two the same, the first is placed
        for key, name, api, copies in targets:
            if not copies:
                continue
            for mid in api.auto_place_due(timedelta(minutes=self._settings().late_after_minutes)):
                posted = api.auto_trade_of(mid)
                if (key, mid) not in self._auto_tried and posted is not None:
                    due.append((posted["at"], key, name, api, mid))
        for _, key, name, api, mid in sorted(due, key=lambda d: (d[0], d[1], d[4])):
            twin = self._same_trade_placed(key, api, mid, targets)
            if twin:
                r = {"ok": False, "error": f"{twin} posted the same trade and it's already placed."}
            else:
                r = api.auto_place(mid, account)
            if r.get("retry"):
                continue
            self._auto_tried.add((key, mid))
            text = auto_place_text(mid, r) if r["ok"] else f"Signal #{mid} not placed: {r['error']}"
            tell(key, name, mid, r["ok"], text, "Auto trade: order placed" if r["ok"] else "Auto trade: not placed")
        for key, name, api, _ in targets:  # each group's "move SL" and "close", on the orders placed for it
            for event in api.auto_follow(account):
                tell(key, name, event["signal_id"], event["ok"], event["text"],
                     "Auto trade: followed the group" if event["ok"] else "Auto trade: couldn't follow the group")

    def _feed_once(self) -> bool:
        """Write the group's signals for the copier when they changed (or every 30 s), once the copier is in MT5. Only
        Live mode's signals: in Practice the file holds none and names no group's EA in use (`feed,2,<t>,<group>,,,`),
        so the copier places nothing and deletes its waiting limits: the EA in use is paused, as its row says. The
        database is read under the lock; the file is written outside it."""
        self._mt5_installs()
        if self._copier_state == "none":
            return False
        group = None if self._mode == "live" else self._settings().group  # the group Practice's file names as read
        with self._lock:
            if self._mode == "live":
                if self._conn is None:
                    return False
                rows, head = feed_rows(self._feed_source()[1], self._feed.since()), self._feed_head()
            elif group:
                rows, head = [], FeedHead(str(group), "", None)
            else:  # no group set up: no Live file was ever written to pause
                return False
        return head is not None and self._feed.offer(rows, head)

    def _feed_source(self) -> tuple[str | None, object]:
        """The group whose signals the copier gets, and its database: the group whose EA is in use while the app
        reads it (whichever group is on screen), else the group on screen."""
        with self._lock:
            use = ealist.in_use(self._settings_conn)
            read = self._gs.get(use.group) if use.kind == "group" and use.group else None
            return (use.group, read.conn) if read is not None else (self._db_group, self._conn)

    def _feed_head(self) -> FeedHead | None:
        """The signals file's first line: the group the app reads, and the group whose EA is in use with its setup.
        The group read is the one whose database is open (`_db_group`), so it always names the group of the rows below
        it, also while a switch of groups is stopping the old reader. None when no group's database is open."""
        with self._lock:
            group = self._feed_source()[0]
            if not group:
                return None
            use = ealist.in_use(self._settings_conn)
            row = ealist.find(self._settings_conn, use.group) if use.kind == "group" and use.group else None
        setup = Setup.from_dict(row.get("setup")) if row else None
        bad = (use.group, repr(row.get("setup"))) if row is not None and setup is None else None
        if bad is not None and bad != self._setup_warned:  # a damaged saved row: once, not every 2 s
            log.warning("the setup saved for group %s's EA can't be read (%s): the copier places nothing", *bad)
        self._setup_warned = bad
        if row is None or setup is None:
            return FeedHead(str(group), "", None)
        return FeedHead(str(group), use.group, setup)

    def _feed_forever(self) -> None:
        while not self._closing:
            self._choice_once()  # also writes it once MT5 appears on this PC, or if someone deleted it
            try:
                self._feed_once()
            except Exception:
                log.exception("writing the copier's signals failed")
            try:
                self._auto_place_once()
            except Exception:
                log.exception("the app's Auto trade failed")
            time.sleep(FEED_EVERY)

    def _copier(self) -> dict:
        """The GoldGroupCopier EA as Settings shows it: copier_summary(), whether it's installed and this app's
        version, and the signals file the app writes for it."""
        feed = self._feed.summary()
        self._mt5_installs()
        try:
            self._copier_status = read_status(self._ea_appdata, previous=self._copier_status, file=COPIER_STATUS_FILE)
            summary = copier_summary(self._copier_status, datetime.now(UTC), feed, self._copier_state)
        except Exception:  # the copier's part must never break the window's state
            log.exception("couldn't read the copier's status")
            summary = copier_summary(None, datetime.now(UTC), feed)
        summary.update({"install_state": self._copier_state, "installed": self._copier_state != "none",
                        "live": self._mode == "live", "feed": feed})
        summary.update(self._choice_fields("copier", self._copier_status, summary))
        return summary

    def _copier_for(self, message_id) -> dict | None:
        """What the copier did with one signal, on the account MT5 is logged into (any account when unknown)."""
        try:
            account = (self._mt5_status.get("account") or {}).get("login")
            with self._lock:  # the group whose signals the page shows: its database is the one open
                key = group_key(self._db_group) if self._mode == "live" and self._db_group else None
            return signal_copier(self._copier_trades.for_signal(int(message_id), key), account)
        except Exception:
            log.exception("couldn't read the copier's trades")
            return None

    def _copier_has(self, message_id) -> str | None:
        """Why Place in MT5 must not place this signal: the copier has its trade waiting or open. None otherwise."""
        c = self._copier_for(message_id)
        if not c or not c["active"]:
            return None
        ticket = f" (#{c['ticket']})" if c.get("ticket") else ""
        return (f"The copier EA has already placed this signal in MT5{ticket}. Placing it here too would trade it twice; "
                "manage or close that trade in MT5.")

    # --- the EA page: the list of EAs (ealist.py), the one in use, and adding them to MT5 ---------------------------
    # Lock order: `_ea_installing` (taken without waiting, by `_alone`), then `_lifecycle` (`_open`), then `_lock`.
    # `_lock` is only held for moments: never across GitHub, a compile, a switch of groups or a setup run.

    def _alone(self, work: Callable[[], dict], busy: dict) -> dict:
        """One EA action at a time: `busy` while another is running (a double click, or Use while an EA is added)."""
        if not self._ea_installing.acquire(blocking=False):
            return busy
        try:
            return work()
        finally:
            self._ea_installing.release()

    def _install(self, name: str) -> dict:
        """Add or update the EA `name` (the caller holds `_ea_installing`): the newest Gold Signals from GitHub first
        (when this copy is a git clone), then the EA copied into every MT5 data folder on this PC and compiled there
        (MetaEditor only, hidden: MT5 itself is never opened). `fetch` says what GitHub gave."""
        what = "copier" if name == COPIER_NAME else "EA"
        try:
            try:
                fetch = self._fetch_ea()
            except Exception as e:  # GitHub is a bonus: the EA this copy has is installed anyway
                log.exception("getting the newest %s from GitHub failed", name)
                fetch = {"pulled": False, "note": f"Couldn't check GitHub for a newer {what} ({e}).", "app_changed": False}
            result = install_ea(self._mt5_installs(fresh=True), compile=self._compile_ea, name=name)
            result["fetch"] = fetch
            return result
        except Exception as e:
            log.exception("installing %s failed", name)
            return {"ok": False, "results": [], "error": f"Couldn't install the {what}: {e}"}
        finally:
            self._mt5_installs(fresh=True)  # "Installed in MT5" is current when the page asks next

    def _remove_files(self, name: str) -> dict:
        """Delete the EA `name`'s files from every MT5 data folder on this PC (the caller holds `_ea_installing`). A
        chart it's running on, its files in Common\\Files and MT5's global variables stay as they are."""
        what = "copier" if name == COPIER_NAME else "EA"
        try:
            return remove_ea_files(self._mt5_installs(fresh=True), name=name)
        except Exception as e:
            log.exception("removing %s failed", name)
            return {"ok": False, "results": [], "error": f"Couldn't remove the {what}: {e}"}
        finally:
            self._mt5_installs(fresh=True)

    def _group_read(self) -> dict:
        """The group the config names: {"group", "name", "live", "db_path"}. `live` while the app reads it (Live mode,
        its database open; not halfway through switching groups). Its name is the reader's title once the reader
        knows it, which also names its EA's row if that has no name yet, else "Group <id>"."""
        settings = self._settings()
        if settings.group is None:
            return {"group": None, "name": None, "live": False, "db_path": None}
        group, db_path = str(settings.group), db_path_for(settings.data_dir, settings.group)
        with self._lock:
            live = self._mode == "live" and self._db_path == db_path
            # The title once `live` is sure: `_open` stops the old reader before it opens this database, and starts this
            # group's reader after, so the reader seen now is this group's (or none yet), never the one switched from
            title = self._status().get("group") if live else None
            if live and title:
                ealist.name_group(self._settings_conn, group, title)
        return {"group": group, "name": (title if live else None) or f"Group {group}", "live": live, "db_path": db_path}

    @staticmethod
    def _row_name(row: dict, read: dict) -> str:
        group = row.get("group")
        return row.get("name") or (read["name"] if group == read["group"] else f"Group {group}")

    def _eas(self) -> tuple[dict, dict]:
        """state()'s "ea_choice" (the EA in use, for the footer) and "eas" (the EA page)."""
        read = self._group_read()
        with self._lock:
            conn = self._settings_conn
            items, use, choice, mode = ealist.rows(conn), ealist.in_use(conn), self._ea_choice(), self._mode
            reading = read["live"] and mode == "live" and self._db_path == read["db_path"]
            signals = count_signals(self._conn) if reading and ealist.find(conn, read["group"]) is None else None
        rows, in_use, paused = [], {"kind": "none", "group": None, "name": CHOICE_LABELS["none"]}, False
        for r in items:
            fed = r.get("group") if r.get("group") in self._gs else read["group"]  # read, on screen or not
            state = ealist.row_state(r, use, fed, read["name"], mode)
            if r.get("kind") == "zone":
                rows.append({"kind": "zone", "key": "zone", "name": ZONE_NAME, **state})
            elif r.get("kind") == "group":
                group, name = r.get("group"), self._row_name(r, read)
                setup = Setup.from_dict(r.get("setup"))
                rows.append({"kind": "group", "key": group, "group": group, "name": name,
                             **{k: r.get(k) for k in SETUP_FIELDS}, "label": setup.label if setup else None,
                             **state, "is_read": group == read["group"], "picked": bool(r.get("picked"))})
                if use.kind == "group" and use.group == group:
                    in_use, paused = {"kind": "group", "group": group, "name": name}, state["state"] == "paused"
        if use.kind == "zone":
            in_use = {"kind": "zone", "group": None, "name": ZONE_NAME}
        label = in_use["name"] if in_use["kind"] != "none" else CHOICE_LABELS[choice]
        add_group = None
        if signals is not None:
            add_group = {"group": read["group"], "name": read["name"], "signals": signals, "needed": ADD_NEEDS,
                         "ok": signals >= ADD_NEEDS}
        eas = {"rows": rows, "in_use": in_use,
               "read": {"group": read["group"], "name": read["name"]} if reading else None,
               "add": {"zone": not any(r.get("kind") == "zone" for r in items), "group": add_group},
               "work": self._setups.progress(), "mode": mode}
        return {"use": choice, "label": label, "file_error": self._choice.error, "paused": paused}, eas

    def _use(self, kind: str, group: str | None) -> dict:
        refuse = lambda error, fetch=None: {"ok": False, "error": error, "added": False, "fetch": fetch}  # noqa: E731
        if kind not in ("none", "zone", "group"):
            return refuse(f"Unknown EA: {kind}")
        with self._lock:
            items = ealist.rows(self._settings_conn)
        if kind == "zone" and not any(r.get("kind") == "zone" for r in items):
            return refuse(f"{ZONE_NAME} isn't on the list: click Add {ZONE_NAME} first.")
        if kind == "group" and not any(r.get("kind") == "group" and r.get("group") == group for r in items):
            return refuse(f"There's no EA for Group {group} on the list.")
        added, fetch = False, None  # fetch: what GitHub gave, when Use installed or updated an EA (shown as its note)
        if kind == "group":
            telegram = self._setup.status()
            if not (telegram["has_keys"] and telegram["logged_in"]):
                return refuse("Set up Telegram first (Settings › Set up Telegram), then click Use.")
            self._mt5_installs(fresh=True)
            if self._copier_state in ("none", "old"):  # copier 1.00 can't read the group's setup (format 2)
                was = self._copier_state
                r = self._install(COPIER_NAME)
                fetch = r.get("fetch")
                if not r["ok"]:
                    return refuse(r["error"], fetch)
                added = was == "none"  # an old one updated in place reloads on its chart: no second chart
            if str(self._settings().group) != group or self._mode != "live":
                failed = self._switch_group(group, telegram["group"])
                if failed:
                    name = next((r.get("name") for r in items if r.get("kind") == "group" and r.get("group") == group),
                                None) or f"Group {group}"
                    return refuse(f"Couldn't switch to {name}: {failed}", fetch)
        elif kind == "zone":
            self._mt5_installs(fresh=True)
            if self._ea_state == "none":
                r = self._install(ZONE_NAME)
                fetch = r.get("fetch")
                if not r["ok"]:
                    return refuse(r["error"], fetch)
                added = True
        with self._lock:
            ealist.set_in_use(self._settings_conn, kind, group)
        self._choice_once()
        return {"ok": True, "error": None, "added": added, "fetch": fetch}

    def _switch_group(self, group: str, previous) -> str | None:
        """Read `group` in Live mode, as choosing it in setup does (Telegram is set up). None when it does. When the
        switch fails: why, in a few words, with config.toml's group put back to `previous` (the group it named before)
        and the app reading again what it read before (its mode and that group's database)."""
        mode = self._mode
        try:
            update_config_value(self._config_path, "group", json.dumps(group))  # "-1001" or an @username, as setup writes
            self._read_live()
            return None
        except Exception as e:
            log.exception("switching to group %s failed", group)
            why = _short(e)
        try:
            update_config_value(self._config_path, "group", json.dumps("" if previous is None else str(previous)))
            with self._lifecycle:
                settings = self._settings()
                was = live_db_path(settings) if mode == "live" else settings.data_dir / "practice.db"
                if self._mode != mode or self._db_path != was or (mode == "live" and self._engine is None):
                    self._open(mode)
        except Exception:
            log.exception("going back to group %s failed", previous)
        return why

    def _read_live(self) -> None:
        self._run(self._setup.close())  # release the Telegram session file for the reader
        self._open("live")

    def _remove(self, kind: str, group: str | None) -> dict:
        refuse = lambda error: {"ok": False, "error": error, "removed_from_mt5": False}  # noqa: E731
        conn = self._settings_conn
        if kind == "zone":
            with self._lock:
                if not any(r.get("kind") == "zone" for r in ealist.rows(conn)):
                    return refuse(f"{ZONE_NAME} isn't on the list.")
                if ealist.in_use(conn).kind == "zone":
                    ealist.set_in_use(conn, "none")
            self._choice_once()
            self._mt5_installs(fresh=True)
            in_mt5 = self._ea_state != "none"
            if in_mt5:
                r = self._remove_files(ZONE_NAME)
                if not r["ok"]:
                    return refuse(r["error"])  # the row stays: it's the only place to try again
            with self._lock:
                ealist.remove(conn, "zone")
            return {"ok": True, "error": None, "removed_from_mt5": in_mt5}
        if kind != "group":
            return refuse(f"Unknown EA: {kind}")
        with self._lock:
            if not ealist.remove(conn, "group", group):  # sets none first when it's the EA in use
                return refuse(f"There's no EA for Group {group} on the list.")
            left = any(r.get("kind") == "group" for r in ealist.rows(conn))
        self._choice_once()
        if left:  # another group's EA still needs the copier
            return {"ok": True, "error": None, "removed_from_mt5": False}
        self._mt5_installs(fresh=True)
        if self._copier_state == "none":
            return {"ok": True, "error": None, "removed_from_mt5": False}
        r = self._remove_files(COPIER_NAME)
        return {"ok": True, "error": r["error"], "removed_from_mt5": bool(r["ok"])}

    def _add(self, kind: str) -> dict:
        if kind == "zone":
            with self._lock:
                added = ealist.add_zone(self._settings_conn, datetime.now(UTC))
            return {"ok": True, "error": None} if added else {"ok": False, "error": f"{ZONE_NAME} is already on the list."}
        if kind != "group":
            return {"ok": False, "error": f"Unknown EA: {kind}"}
        read = self._group_read()
        with self._lock:
            if not read["live"] or self._mode != "live" or self._db_path != read["db_path"]:
                return {"ok": False, "error": "Switch to Live to add an EA for your group."}
            row = ealist.find(self._settings_conn, read["group"])
            if row is not None:
                return {"ok": False, "error": f"{self._row_name(row, read)} already has an EA."}
            signals, db_path = count_signals(self._conn), self._db_path
        if signals < ADD_NEEDS:
            return {"ok": False, "error": f"Needs {ADD_NEEDS} signals, has {signals}."}
        r = self._setups.start(read["group"], read["name"], db_path, adding=True)  # under `_ea_installing`: one start
        return {"ok": bool(r.get("ok")), "error": r.get("error")}

    def _update_setup(self, group: str) -> dict:
        read = self._group_read()
        with self._lock:
            row = ealist.find(self._settings_conn, group)
        if row is None:
            return {"ok": False, "error": f"There's no EA for Group {group} on the list."}
        name = self._row_name(row, read)
        db_path = db_path_for(self._settings().data_dir, group)
        if not db_path.exists():  # connecting would make an empty one
            return {"ok": False, "error": f"No messages from {name} are saved on this PC, so its setup can't be worked out."}
        r = self._setups.start(group, name, db_path, adding=False)
        return {"ok": bool(r.get("ok")), "error": r.get("error")}

    def _save_setup(self, result: dict) -> None:
        """SetupWorker's `save`, on its thread: adding puts the group's row on the list; updating changes a row still on
        it (removed meanwhile: nothing is saved), keeping its name and when it was added."""
        group = str(result["group"])
        name = result.get("name")
        if name == f"Group {group}":
            name = None  # no title yet: named by the reader's title once it knows it
        fields = {k: result.get(k) for k in SETUP_FIELDS}
        with self._lock:
            row = ealist.find(self._settings_conn, group)
            if row is None and result.get("adding"):
                row = ealist.new_group_row(group, name, datetime.now(UTC))
            if row is not None:
                if row.get("picked") and Setup.from_dict(row.get("setup")) is not None:
                    fields["setup"] = row["setup"]  # the way picked by hand stays; only the comparison is new
                ealist.put_group(self._settings_conn, {**row, **fields})

    # --- called by the page ------------------------------------------------------------------

    def state(self) -> dict:
        s = self._api.state()
        folder = self._backup_dir()
        with self._lock:
            last_backup = get_setting(self._settings_conn, "last_backup_at")
        s.update({"mode": self._mode, "setup": self._setup.status(), "select": self._select,
                  "show_message": self._show_message,
                  "start_with_windows": self._startup.is_enabled(),
                  "backup": {"dir": str(folder) if folder else None, "last_at": last_backup, "error": self._backup_error}})
        s["zone_ea"] = self._zone_ea()
        s["copier"] = self._copier()
        s["ea_choice"], s["eas"] = self._eas()
        s["auto_trade"] = self._auto_trade()
        s["auto_place"] = self._auto_place()
        s["groups"] = self._groups_state()
        s["alerts"], self._alerts = self._alerts, []
        s["max_groups"] = MAX_GROUPS
        s["guide"] = self._guide(s)
        self._select = None
        self._show_message = None
        return s

    def signal_detail(self, message_id):
        d = self._api.signal_detail(message_id)
        if d is not None:
            d["copier"] = self._copier_for(message_id)
        return d

    def messages(self, query="", kind="all", before_id=None):
        return self._api.messages(str(query or ""), str(kind or "all"), before_id)

    def message_detail(self, message_id):
        return self._api.message_detail(message_id)

    def set_open_tp_target(self, on):
        """Settings: give a "TP: open" signal's order a TP at 1x the risk (or none)."""
        return self._api.set_open_tp_target(bool(on))

    def results(self, period="all", entry="market", no_tp="fixed"):
        """How the group's signals did on real prices (Results). `refresh_results` works them out again."""
        return self._results.get(str(period), str(entry), str(no_tp))

    def refresh_results(self):
        return self._results.refresh()

    def group_check(self):
        """Can the group's strategy be copied? The signs and the verdict (Results). `refresh_group_check` works them
        out again, from the prices Results saved."""
        return self._group_check.get()

    def refresh_group_check(self):
        return self._group_check.refresh()

    def ea_results(self, period="all"):
        """The EA page: every signal the GoldZoneSignals EA would have given, replayed on real prices.
        `refresh_ea_results` works it out again (only if the prices or the group's signals changed)."""
        return self._ea_results.get(str(period))

    def refresh_ea_results(self):
        return self._ea_results.refresh()

    def save_reading(self, message_id, answer):
        """Fix a message's reading by hand (Messages)."""
        return self._api.save_reading(message_id, answer)

    def ask_gemini(self, message_id):
        """Ask Gemini about one message now (Messages)."""
        return self._api.ask_ai(message_id)

    def set_message_example(self, message_id, on):
        """Use a message, with its reading, as an example for Gemini (Messages)."""
        return self._api.set_example(message_id, bool(on))

    def save_gemini_key(self, key):
        """Save a Gemini API key in .env after a test question (a sample signal). A key Gemini rejects isn't saved;
        one that can't be tested right now (no internet, its limit) is saved with a warning."""
        key = str(key or "").strip()
        if not _GEMINI_KEY_RE.match(key):
            return {"ok": False, "error": "That doesn't look like a Gemini API key. Copy the whole key from Google AI Studio."}
        settings = self._settings()
        reader = GeminiReader(key, settings.gemini_model, **({"post": self._gemini_post} if self._gemini_post else {}))
        try:
            reading = reader.read_now(GEMINI_SAMPLE)
        except AiUnavailable as e:
            if "rejected the API key" in str(e):
                return {"ok": False, "error": str(e).replace(": check it in Settings", "")}
            note = f"Saved, but Gemini couldn't be tested just now: {e}"
        else:
            note = ("Saved. Gemini works: it read a sample signal correctly." if isinstance(reading, Signal)
                    else "Saved. Gemini answered, but didn't read the sample signal as a signal; your examples help it.")
        update_env_file(self._config_path.parent / ".env", {"GEMINI_API_KEY": key})
        return {"ok": True, "note": note}

    def remove_gemini_key(self):
        update_env_file(self._config_path.parent / ".env", {"GEMINI_API_KEY": ""})
        return {"ok": True}

    def set_risk(self, value):
        return self._api.set_risk(value)

    def set_balance(self, value):
        return self._api.set_balance(value)

    def set_bring_to_front(self, on):
        return self._api.set_bring_to_front(bool(on))

    def mark_seen(self, message_id):
        self._api.mark_seen(message_id)
        return {"ok": True}

    def set_signal_taken(self, message_id, taken):
        """"I didn't take it" (taken false) or "I took it after all" (true) for one of the group's signals."""
        return self._api.set_taken(message_id, bool(taken))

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
            if kind == "signal":
                set_setting(self._settings_conn, "guide_practice_tried", "1")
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

    def prepare_order(self, message_id):
        why = self._copier_has(message_id)
        if why:
            return {"ok": False, "error": why}
        return self._api.prepare_order(message_id)

    def place_order(self, message_id, lots, confirm=None):
        why = self._copier_has(message_id)
        if why:
            return {"ok": False, "error": why}
        result = self._api.place_order(message_id, lots, confirm)
        account = (self._mt5_status.get("account") or {})
        if result.get("ok") and account.get("demo"):
            with self._lock:
                set_setting(self._settings_conn, "guide_demo_order", "1")
        return result

    def set_guide_dismissed(self, on):
        with self._lock:
            set_setting(self._settings_conn, "guide_dismissed", "1" if on else "0")
        return {"ok": True}

    def set_ea_push_arrived(self):
        """The guide's "It arrived": the EA's start-up push reached the phone."""
        with self._lock:
            set_setting(self._settings_conn, "guide_ea_push_arrived", "1")
        return {"ok": True}

    def install_zone_ea(self):
        """The setup guide's "Install the EA": add or update GoldZoneSignals in MT5 (GitHub first; see `_install`)."""
        return self._alone(lambda: self._install(ZONE_NAME), {"ok": False, "results": [], "error": EA_BUSY})

    def use_ea(self, kind, group=None):
        """The EA page's Use: make one EA the only one that trades ("none": no EA trades). A group's EA needs Telegram
        set up; the copier is added to MT5 first when it isn't there or is an older version, then the app reads that
        group in Live mode. GoldZoneSignals is added to MT5 first when it isn't there. MT5 itself is never opened. An
        install that fails changes nothing. `added`: the EA was just added to MT5 (it needs attaching to a chart).
        `fetch`: what GitHub gave when Use installed or updated an EA (also when that install failed), else None."""
        kind, group = str(kind or ""), (str(group) if group not in (None, "") else None)
        busy = {"ok": False, "error": EA_BUSY, "added": False, "fetch": None}
        return self._alone(lambda: self._use(kind, group), busy)

    def remove_ea(self, kind, group=None):
        """The EA page's Remove: the row goes, and the EA in use becomes none first. GoldZoneSignals also leaves MT5
        (its row stays when that fails: it's the place to try again). A group's EA forgets its setup; the copier
        leaves MT5 with the last group's EA (`error` says so if that fails; the row is gone anyway)."""
        kind, group = str(kind or ""), (str(group) if group not in (None, "") else None)
        return self._alone(lambda: self._remove(kind, group), {"ok": False, "error": EA_BUSY, "removed_from_mt5": False})

    def add_ea(self, kind):
        """The EA page's Add. "zone": GoldZoneSignals back on the list. "group": an EA for the group the app reads in
        Live mode, once it has 40 signals; its setup is worked out in the background (`state()["eas"]["work"]`), then
        its row is added."""
        kind = str(kind or "")
        return self._alone(lambda: self._add(kind), {"ok": False, "error": EA_BUSY})

    def update_in_mt5(self, kind):
        """The EA page's Update in MT5, on a row whose EA in MT5 isn't this app's version: "zone" puts this app's
        GoldZoneSignals in MT5, "group" this app's GoldGroupCopier (the newest from GitHub first; see `_install`). MT5
        itself is never opened. Returns what `install_zone_ea` returns: ok, results (one per MT5 folder), error, fetch."""
        kind = str(kind or "")
        names = {"zone": ZONE_NAME, "group": COPIER_NAME}
        if kind not in names:
            return {"ok": False, "results": [], "error": f"Unknown EA: {kind}"}
        return self._alone(lambda: self._install(names[kind]), {"ok": False, "results": [], "error": EA_BUSY})

    def update_ea_setup(self, group):
        """The EA page's Update the setup: a listed group's setup worked out again, in the background, from that
        group's own database (any listed group, not only the one the app reads)."""
        group = str(group or "")
        return self._alone(lambda: self._update_setup(group), {"ok": False, "error": EA_BUSY})

    def set_ea_way(self, group, entry, exits):
        """A group's EA page, Use this way: that EA trades this entry and these exits from now on, and Update the
        setup no longer changes it. The copier gets it with the next signals file, within a few seconds: a limit
        still waiting is placed again the new way; a trade already open keeps its own levels."""
        group, setup = str(group or ""), Setup.from_dict({"entry": entry, "exits": exits})
        if setup is None:
            return {"ok": False, "error": "That isn't a way the copier knows."}

        def work() -> dict:
            with self._lock:
                row = ealist.find(self._settings_conn, group)
                if row is None:
                    return {"ok": False, "error": "That group's EA isn't on the list any more."}
                ealist.put_group(self._settings_conn, {**row, "setup": setup.as_dict(), "picked": True})
            return {"ok": True}

        return self._alone(work, {"ok": False, "error": EA_BUSY})

    def _guide(self, s: dict) -> dict:
        """Which steps of the setup guide are done."""
        with self._lock:
            flag = lambda key: get_setting(self._settings_conn, key) == "1"  # noqa: E731
            practice_tried, demo_order, dismissed = flag("guide_practice_tried"), flag("guide_demo_order"), flag("guide_dismissed")
            ea_push_arrived = flag("guide_ea_push_arrived")
        setup = s["setup"]
        ea = s["zone_ea"]
        return {
            "balance_set": s["settings"]["balance"] is not None,
            "practice_tried": practice_tried,
            "keys_saved": setup["has_keys"],
            "telegram_ready": setup["ready"],
            "mt5_ready": (s.get("mt5") or {}).get("state") == "ready",
            "demo_order": demo_order,
            "start_with_windows": s["start_with_windows"],
            "backup_done": s["backup"]["last_at"] is not None,
            "gemini_ready": s["gemini"]["configured"],
            "dismissed": dismissed,
            # "Phone alerts from the EA" (optional), ticked from the EA's status file where it can be
            "ea_installed": ea["installed"] or ea["seen"],  # seen running: installed some other way (by hand, portable)
            "ea_push_ready": ea["push_ready"],
            "ea_attached": ea["fresh"],
            "ea_push_arrived": ea_push_arrived,
            "ea_auto": ea["auto"],
        }

    def lot_for_fill(self, message_id, fill_price):
        return self._api.lot_for_fill(message_id, fill_price)

    def set_max_lot(self, value):
        return self._api.set_max_lot(value)

    def export_ea(self):
        return self._api.export_ea(self._settings().data_dir / "exports")

    def open_exports(self):
        folder = self._settings().data_dir / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)  # Windows Explorer
        return {"ok": True}

    def backup_now(self):
        folder = self._backup_dir()
        if folder is None:
            return {"ok": False, "error": "Choose a backup folder first (this PC has no OneDrive folder)."}
        try:
            path = backup_data(self._settings().data_dir, folder, datetime.now(UTC))
        except Exception as e:
            self._backup_error = f"The last backup failed: {e}"
            log.exception("backup failed")
            return {"ok": False, "error": self._backup_error}
        self._backup_error = None
        with self._lock:
            set_setting(self._settings_conn, "last_backup_at", datetime.now(UTC).isoformat())
        return {"ok": True, "path": str(path)}

    def set_backup_dir(self, path):
        folder = Path(str(path)).expanduser()
        if not folder.is_absolute():
            return {"ok": False, "error": "Give the full path of a folder, e.g. D:\\Backups\\Gold Signals."}
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return {"ok": False, "error": f"Couldn't use that folder: {e}"}
        with self._lock:
            set_setting(self._settings_conn, "backup_dir", str(folder))
        return {"ok": True}

    def open_backups(self):
        folder = self._backup_dir()
        if folder is None:
            return {"ok": False, "error": "No backup folder yet."}
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)
        return {"ok": True}

    def set_start_with_windows(self, on):
        try:
            self._startup.set_enabled(bool(on))
        except OSError as e:
            return {"ok": False, "error": f"Couldn't change the Windows setting: {e}"}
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
        self._read_live()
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


def _tray_image():
    """A small gold coin with a dark ring, drawn at runtime (no image files to ship)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(233, 196, 106, 255))
    d.ellipse((16, 16, 48, 48), outline=(11, 11, 12, 255), width=6)
    d.rectangle((33, 29, 48, 35), fill=(11, 11, 12, 255))
    return img


def _start_tray(bridge: Bridge, window):
    """Tray icon by the clock: Open, Start with Windows, Quit. Returns the icon, or None without pystray."""
    try:
        import pystray
    except ImportError:
        return None

    def show(icon=None, item=None):
        window.restore()
        window.show()

    def toggle_startup(icon, item):
        bridge.set_start_with_windows(not bridge._startup.is_enabled())

    def quit_app(icon, item):
        bridge._quitting = True
        icon.stop()
        window.destroy()

    menu = pystray.Menu(
        pystray.MenuItem("Open Gold Signals", show, default=True),
        pystray.MenuItem("Start with Windows", toggle_startup, checked=lambda item: bridge._startup.is_enabled()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit Gold Signals", quit_app),
    )
    icon = pystray.Icon("gold-signals", _tray_image(), "Gold Signals", menu)
    icon.run_detached()
    return icon


def run_app(config_path: Path) -> None:
    import webview

    from goldsignals.desktop.notify import WindowsToaster

    config_path = Path(config_path)
    instance = single.acquire()
    if instance is None:  # already running (probably in the tray)
        WindowsToaster().show("Gold Signals is already running",
                              ["Open it from the tray icon by the clock."], lambda: None)
        return
    _setup_logging(config_path.parent / "data")
    bridge = Bridge(config_path, toaster=WindowsToaster())
    window = webview.create_window(
        "Gold Signals", url=str(UI), js_api=bridge, width=1280, height=800, min_size=(1000, 640), background_color="#0B0B0C",
    )
    bridge._window = window
    tray = _start_tray(bridge, window)
    told = []

    def on_closing():
        """Closing the window hides it to the tray: the reader keeps running. Quit from the tray icon."""
        if bridge._quitting or tray is None or single.windows_is_shutting_down():
            return True  # quitting from the tray, or Windows is shutting down: really close
        bridge._before_hide()
        window.hide()
        if not told:
            told.append(True)
            bridge._toaster.show(
                "Gold Signals is still running",
                ["It keeps reading the group in the background.", "Open it or quit from the tray icon by the clock."],
                bridge._bring_to_front,
            )
        return False

    window.events.closing += on_closing
    try:
        webview.start()
    finally:
        bridge._close()
        if tray is not None:
            tray.stop()
        single.release(instance)
