import os
import re
import subprocess
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from goldsignals import zoneea
from goldsignals.zoneea import (
    EA_SOURCE,
    Mt5Install,
    common_files,
    compile_with_metaeditor,
    ea_installed,
    ea_state,
    find_installs,
    install_ea,
    read_status,
    remove_ea,
    source_digest,
    status_summary,
    update_source,
)

# Exactly what the EA writes (mql5/GoldZoneSignals/Status.mqh), with its \r\n line ends
SAMPLE = (
    "version=1\r\n"
    "time_utc=2026-12-01 13:45:10\r\n"
    "account=87654321\r\n"
    "server=MetaQuotes-Demo\r\n"
    "demo=1\r\n"
    "symbol=XAUUSD\r\n"
    "push=1\r\n"
    "mqid=1\r\n"
    "algo=1\r\n"
    "auto=0\r\n"
    "last_signal_utc=2026-12-01 13:30\r\n"
)
WRITTEN_AT = datetime(2026, 12, 1, 13, 45, 10, tzinfo=UTC)

NOT_SEEN = "The EA hasn't run yet: attach GoldZoneSignals to an XAUUSD chart."
PUSH_OFF = "Push notifications are off in MT5: Tools › Options › Notifications."
NO_ID = "MT5 has no MetaQuotes ID: paste it in Tools › Options › Notifications."
NO_MT5 = "MetaTrader 5 isn't installed on this PC (no data folder under %APPDATA%\\MetaQuotes\\Terminal)."


def write_status(appdata: Path, content: str | bytes) -> Path:
    path = appdata / "MetaQuotes" / "Terminal" / "Common" / "Files" / "GoldSignals" / "ea.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return path


def test_paths():
    assert EA_SOURCE == Path(__file__).resolve().parents[1] / "mql5"
    assert common_files(Path("C:/A")) == Path("C:/A/MetaQuotes/Terminal/Common/Files")


def test_reads_status_file(tmp_path):
    write_status(tmp_path, SAMPLE)
    st = read_status(tmp_path)
    assert st is not None
    assert st.account == "87654321" and st.server == "MetaQuotes-Demo" and st.symbol == "XAUUSD"
    assert st.demo and st.push and st.mqid and st.algo and not st.auto
    assert st.at == WRITTEN_AT
    assert st.last_signal == datetime(2026, 12, 1, 13, 30, tzinfo=UTC)


def test_reads_other_line_ends_and_no_signal_yet(tmp_path):
    no_signal = SAMPLE.replace("last_signal_utc=2026-12-01 13:30", "last_signal_utc=")
    for text in (no_signal.replace("\r\n", "\n"), no_signal.replace("\r\n", "\r\r\n")):
        write_status(tmp_path, text)
        st = read_status(tmp_path)
        assert st is not None and st.account == "87654321" and st.at == WRITTEN_AT
        assert st.last_signal is None


def test_bad_status_files_are_none(tmp_path):
    assert read_status(tmp_path) is None  # no file
    lines = SAMPLE.splitlines(keepends=True)
    bad = [
        "",
        SAMPLE.replace("version=1", "version=2"),
        SAMPLE.replace("time_utc=2026-12-01 13:45:10\r\n", ""),
        SAMPLE.replace("time_utc=2026-12-01 13:45:10", "time_utc=garbage"),
        "".join(lines[:3]),  # half a file
        SAMPLE[: SAMPLE.index("13:30") + 2],  # cut off in the middle of the last line
        SAMPLE.replace("push=1", "push=yes"),
        SAMPLE.replace("last_signal_utc=2026-12-01 13:30", "last_signal_utc=soon"),
        "nothing like the format\r\n",
    ]
    for text in bad:
        write_status(tmp_path, text)
        assert read_status(tmp_path) is None, text
    write_status(tmp_path, b"version=1\r\n\xff\xfe\x00" + bytes(range(256)))  # not text at all
    assert read_status(tmp_path) is None
    path = write_status(tmp_path, "")
    path.unlink()
    path.mkdir()  # something odd in its place
    assert read_status(tmp_path) is None


def test_busy_status_file_keeps_the_last_good_one(tmp_path, monkeypatch):
    path = write_status(tmp_path, SAMPLE)
    good = read_status(tmp_path)
    real_read = Path.read_bytes

    def busy(self):
        if self.name == "ea.txt":
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", busy)
    assert read_status(tmp_path, previous=good) is good  # MT5 swapping the file in: not "not seen"
    assert read_status(tmp_path) is None  # nothing good to keep yet
    monkeypatch.setattr(Path, "read_bytes", real_read)
    path.unlink()
    assert read_status(tmp_path, previous=good) is None  # really gone
    write_status(tmp_path, "garbage\r\n")
    assert read_status(tmp_path, previous=good) is None  # unreadable content isn't kept over


def test_summary_fresh_and_problems(tmp_path):
    write_status(tmp_path, SAMPLE)
    st = read_status(tmp_path)

    s = status_summary(st, WRITTEN_AT + timedelta(seconds=30))
    assert s == {
        "seen": True, "fresh": True, "age_minutes": 0, "push_ready": True, "algo": True, "auto": False,
        "demo": True, "account": "87654321", "symbol": "XAUUSD", "problem": None,
    }
    assert status_summary(st, WRITTEN_AT + timedelta(seconds=60))["fresh"]

    stale = status_summary(st, WRITTEN_AT + timedelta(minutes=12, seconds=40))
    assert not stale["fresh"] and stale["age_minutes"] == 12
    assert stale["problem"] == "The EA isn't on a chart (last seen 12 min ago)."
    assert not status_summary(st, WRITTEN_AT + timedelta(seconds=61))["fresh"]
    for age, ago in [(timedelta(minutes=59), "59 min"), (timedelta(minutes=61), "1 hour"),
                     (timedelta(hours=3, minutes=20), "3 hours"), (timedelta(hours=25), "1 day"),
                     (timedelta(days=3, hours=5), "3 days")]:
        assert status_summary(st, WRITTEN_AT + age)["problem"] == f"The EA isn't on a chart (last seen {ago} ago)."
    assert not status_summary(st, WRITTEN_AT - timedelta(minutes=2))["fresh"]  # a time in the future

    now = WRITTEN_AT + timedelta(seconds=5)
    no_push = status_summary(replace(st, push=False), now)
    assert no_push["problem"] == PUSH_OFF and not no_push["push_ready"]
    no_id = status_summary(replace(st, mqid=False), now)
    assert no_id["problem"] == NO_ID and not no_id["push_ready"]
    # the first problem wins: a stale file with push off still says it isn't on a chart
    assert "isn't on a chart" in status_summary(replace(st, push=False), WRITTEN_AT + timedelta(hours=1))["problem"]

    unseen = status_summary(None, now)
    assert unseen["seen"] is False and not unseen["fresh"] and not unseen["push_ready"]
    assert unseen["problem"] == NOT_SEEN


def test_finds_installs_from_origin(tmp_path):
    terminal = tmp_path / "MetaQuotes" / "Terminal"
    mt5 = tmp_path / "MT5"
    mt5.mkdir()
    (mt5 / "MetaEditor64.exe").write_bytes(b"")
    portable = tmp_path / "Portable"
    portable.mkdir()  # an MT5 program folder without MetaEditor64.exe
    (terminal / "ABC" / "MQL5").mkdir(parents=True)
    (terminal / "ABC" / "origin.txt").write_text(str(mt5) + "\r\n", encoding="utf-16")
    (terminal / "DEF" / "MQL5").mkdir(parents=True)
    (terminal / "DEF" / "origin.txt").write_text(str(tmp_path / "Gone"), encoding="utf-16")  # moved away: skipped
    (terminal / "GHI" / "MQL5").mkdir(parents=True)
    (terminal / "GHI" / "origin.txt").write_text(str(portable), encoding="utf-16")
    (terminal / "NOMQL5").mkdir()  # never started, or not MT5: skipped
    (terminal / "NOMQL5" / "origin.txt").write_text(str(mt5), encoding="utf-16")
    (terminal / "NOORIGIN" / "MQL5").mkdir(parents=True)  # skipped
    (terminal / "BROKEN" / "MQL5").mkdir(parents=True)
    (terminal / "BROKEN" / "origin.txt").write_bytes(b"\xff\xfeC\x00:")  # cut short: skipped
    (terminal / "Common" / "Files").mkdir(parents=True)  # MT5's shared folder, not an install

    assert find_installs(tmp_path) == [
        Mt5Install(terminal / "ABC", mt5 / "MetaEditor64.exe"),
        Mt5Install(terminal / "GHI", None),
    ]
    assert find_installs(tmp_path / "nowhere") == []


def fake_source(tmp_path: Path) -> Path:
    source = tmp_path / "src-mql5"
    (source / "GoldZoneSignals").mkdir(parents=True)
    (source / "GoldZoneSignals.mq5").write_text("// the EA")
    (source / "GoldZoneSignals" / "Push.mqh").write_text("// push")
    return source


def an_install(tmp_path: Path, name: str = "ABC") -> Mt5Install:
    data_dir = tmp_path / "Terminal" / name
    data_dir.mkdir(parents=True)
    return Mt5Install(data_dir, tmp_path / "MT5" / "MetaEditor64.exe")


def test_install_copies_and_compiles(tmp_path):
    inst = an_install(tmp_path)
    experts = inst.data_dir / "MQL5" / "Experts"
    (experts / "GoldZoneSignals").mkdir(parents=True)
    (experts / "GoldZoneSignals" / "Old.mqh").write_text("// from an older version")  # replaced, not merged
    calls = []

    def fake_compile(metaeditor, mq5):
        calls.append((metaeditor, mq5))
        mq5.with_suffix(".ex5").write_bytes(b"ex5")
        return True, ""

    assert not ea_installed([inst])
    result = install_ea([inst], source=fake_source(tmp_path), compile=fake_compile)
    assert result == {"ok": True, "results": [{"folder": str(inst.data_dir), "ok": True, "error": "", "skipped": False}],
                      "error": None}
    assert (experts / "GoldZoneSignals.mq5").read_text() == "// the EA"
    assert (experts / "GoldZoneSignals" / "Push.mqh").read_text() == "// push"
    assert not (experts / "GoldZoneSignals" / "Old.mqh").exists()
    assert calls == [(inst.metaeditor, experts / "GoldZoneSignals.mq5")]
    assert ea_installed([inst])


def test_install_reports_compile_error(tmp_path):
    inst = an_install(tmp_path)
    result = install_ea(
        [inst], source=fake_source(tmp_path), compile=lambda me, mq5: (False, "GoldZoneSignals.mq5(12,3) : error 256")
    )
    assert result["ok"] is False and result["error"]
    assert result["results"] == [
        {"folder": str(inst.data_dir), "ok": False, "error": "GoldZoneSignals.mq5(12,3) : error 256", "skipped": False}
    ]
    assert not ea_installed([inst])


def compiles(metaeditor, mq5):
    mq5.with_suffix(".ex5").write_bytes(b"ex5")
    return True, ""


def test_install_skips_a_folder_without_metaeditor(tmp_path):
    good, bare = an_install(tmp_path, "GOOD"), replace(an_install(tmp_path, "BARE"), metaeditor=None)
    source = fake_source(tmp_path)
    result = install_ea([good, bare], source=source, compile=compiles)
    assert result["ok"] is True and result["error"] is None
    by_folder = {r["folder"]: r for r in result["results"]}
    assert by_folder[str(good.data_dir)] == {"folder": str(good.data_dir), "ok": True, "error": "", "skipped": False}
    skipped = by_folder[str(bare.data_dir)]
    assert skipped["skipped"] is True and skipped["ok"] is False and "MetaEditor" in skipped["error"]
    assert not (bare.data_dir / "MQL5").exists()  # nothing copied where it can't be compiled
    assert ea_installed([good, bare])

    only_bare = install_ea([bare], source=source, compile=compiles)  # nothing compiled at all
    assert only_bare["ok"] is False and "MetaEditor64.exe" in only_bare["error"]


def test_install_ignores_mt4_and_removed_installs(tmp_path):
    terminal = tmp_path / "MetaQuotes" / "Terminal"

    def data_folder(name, mql, program, editor):
        (terminal / name / mql).mkdir(parents=True)
        (terminal / name / "origin.txt").write_text(str(program), encoding="utf-16")
        if editor:
            program.mkdir(parents=True, exist_ok=True)
            (program / editor).write_bytes(b"")
        return terminal / name

    mt5 = data_folder("A5", "MQL5", tmp_path / "MetaTrader 5", "MetaEditor64.exe")
    mt4 = data_folder("B4", "MQL4", tmp_path / "MetaTrader 4", "metaeditor.exe")  # MT4 shares the folder
    gone = data_folder("C5", "MQL5", tmp_path / "Uninstalled MT5", None)  # its program folder was removed

    installs = find_installs(tmp_path)
    assert [i.data_dir for i in installs] == [mt5]
    result = install_ea(installs, source=fake_source(tmp_path), compile=compiles)
    assert result["ok"] is True and [r["folder"] for r in result["results"]] == [str(mt5)]
    assert not (mt4 / "MQL5").exists() and not (gone / "MQL5" / "Experts").exists()


def test_install_without_mt5_explains():
    assert install_ea([]) == {"ok": False, "results": [], "error": NO_MT5}


class FakeMetaEditor:
    """Stands in for subprocess.run: writes MetaEditor's UTF-16 log, and the .ex5 when it compiles."""

    def __init__(self, log_lines, make_ex5=True, raises=None):
        self.log_lines, self.make_ex5, self.raises = log_lines, make_ex5, raises
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if self.raises:
            raise self.raises
        mq5 = Path(re.search(r'/compile:"([^"]+)"', args).group(1))
        log = Path(re.search(r'/log:"([^"]+)"', args).group(1))
        text = "\r\n".join(line.replace("{dir}", str(mq5.parent)) for line in self.log_lines)
        log.write_text(text, encoding="utf-16")
        if self.make_ex5:
            mq5.with_suffix(".ex5").write_bytes(b"ex5")
        return subprocess.CompletedProcess(args, 1)


def test_metaeditor_command_quotes_only_the_paths():
    # MetaEditor ignores "/compile:C:\a b\x.mq5" (the whole argument quoted) when a path has a space
    editor, mq5, log = Path("C:/MT 5/MetaEditor64.exe"), Path("C:/Users/A B/x.mq5"), Path("C:/T/c.log")
    assert zoneea.metaeditor_command(editor, mq5, log) == f'"{editor}" /compile:"{mq5}" /log:"{log}"'


def test_compile_reads_the_utf16_log(tmp_path, monkeypatch):
    experts = tmp_path / "User Name" / "Experts"  # a space in the path, as under a Windows user name with one
    experts.mkdir(parents=True)
    editor, mq5 = tmp_path / "MetaTrader 5" / "MetaEditor64.exe", experts / "GoldZoneSignals.mq5"
    mq5.write_text("// the EA")

    # as MetaEditor really writes it (UTF-16, \r\n), less its progress lines
    ok = FakeMetaEditor(
        [
            "",
            "{dir}\\GoldZoneSignals.mq5 : information: compiling {dir}\\GoldZoneSignals.mq5",
            " : information: code generated",
            "Result: 0 errors, 0 warnings, 397 ms elapsed, cpu='X64 Regular'",
        ]
    )
    monkeypatch.setattr(zoneea.subprocess, "run", ok)
    assert compile_with_metaeditor(editor, mq5) == (True, "")
    (cmd, kwargs), = ok.calls
    assert cmd.startswith(f'"{editor}" /compile:"{mq5}" /log:"')
    assert kwargs["timeout"] == 120 and kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    mq5.with_suffix(".ex5").unlink()

    bad = FakeMetaEditor(
        [
            "{dir}\\GoldZoneSignals.mq5 : information: compiling",
            "{dir}\\GoldZoneSignals\\Push.mqh(12,3) : error 256: 'x' - undeclared identifier",
            "Result: 1 errors, 0 warnings, 90 msec elapsed",
        ],
        make_ex5=False,
    )
    monkeypatch.setattr(zoneea.subprocess, "run", bad)
    good_flag, text = compile_with_metaeditor(editor, mq5)
    assert not good_flag
    assert text == "GoldZoneSignals\\Push.mqh(12,3) : error 256: 'x' - undeclared identifier"  # path shortened

    no_ex5 = FakeMetaEditor(["Result: 0 errors, 0 warnings"], make_ex5=False)
    monkeypatch.setattr(zoneea.subprocess, "run", no_ex5)
    assert compile_with_metaeditor(editor, mq5)[0] is False

    stale = mq5.with_suffix(".ex5")
    stale.write_bytes(b"old ex5")
    old = time.time_ns() - 3600 * 10**9
    os.utime(stale, ns=(old, old))
    no_log = FakeMetaEditor([], make_ex5=False)
    monkeypatch.setattr(zoneea.subprocess, "run", no_log)
    assert compile_with_metaeditor(editor, mq5)[0] is False  # an old .ex5 alone doesn't prove this compile worked


def test_compile_without_an_english_result_line(tmp_path, monkeypatch):
    """MetaEditor in another language: no "Result:" line. The .ex5 written by this run (and no error lines) decides."""
    mq5 = tmp_path / "GoldZoneSignals.mq5"
    mq5.write_text("// the EA")
    ex5 = mq5.with_suffix(".ex5")
    editor = tmp_path / "MetaEditor64.exe"

    def old_ex5():
        ex5.write_bytes(b"from the last compile")
        old = time.time_ns() - 3600 * 10**9
        os.utime(ex5, ns=(old, old))

    localized = ["{dir}\\GoldZoneSignals.mq5 : information: Kompilierung", "Ergebnis: 0 Fehler, 0 Warnungen"]
    old_ex5()
    monkeypatch.setattr(zoneea.subprocess, "run", FakeMetaEditor(localized))
    assert compile_with_metaeditor(editor, mq5) == (True, "")  # the .ex5 moved forward

    old_ex5()
    monkeypatch.setattr(zoneea.subprocess, "run", FakeMetaEditor(localized, make_ex5=False))
    assert compile_with_metaeditor(editor, mq5)[0] is False  # the .ex5 wasn't touched

    ex5.unlink()
    with_error = ["{dir}\\GoldZoneSignals.mq5(12,3) : error 256: 'x'", "Ergebnis: 1 Fehler"]
    monkeypatch.setattr(zoneea.subprocess, "run", FakeMetaEditor(with_error))
    ok, text = compile_with_metaeditor(editor, mq5)
    assert ok is False and "error 256" in text


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("MetaEditor64.exe", 120), FileNotFoundError("gone")])
def test_compile_survives_metaeditor_failing(tmp_path, monkeypatch, error):
    monkeypatch.setattr(zoneea.subprocess, "run", FakeMetaEditor([], raises=error))
    ok, text = compile_with_metaeditor(tmp_path / "MetaEditor64.exe", tmp_path / "GoldZoneSignals.mq5")
    assert ok is False and text


def test_compile_never_runs_the_terminal(tmp_path, monkeypatch):
    fake = FakeMetaEditor(["Result: 0 errors, 0 warnings"])
    monkeypatch.setattr(zoneea.subprocess, "run", fake)
    ok, text = compile_with_metaeditor(tmp_path / "terminal64.exe", tmp_path / "GoldZoneSignals.mq5")
    assert ok is False and text and fake.calls == []


# --- add, update and remove ------------------------------------------------------------------


def test_state_tells_none_old_and_current(tmp_path):
    inst = an_install(tmp_path)
    source = fake_source(tmp_path)
    assert ea_state([inst], source) == "none"
    install_ea([inst], source=source, compile=compiles)
    assert ea_state([inst], source) == "current"

    experts = inst.data_dir / "MQL5" / "Experts"
    (experts / "GoldZoneSignals.mq5").write_bytes(b"// the EA\r\n")  # CRLF vs LF is still the same version
    (source / "GoldZoneSignals.mq5").write_bytes(b"// the EA\n")
    assert ea_state([inst], source) == "current"

    (source / "GoldZoneSignals" / "Trade.mqh").write_text("// new in this version")  # the app has a newer EA
    assert ea_state([inst], source) == "old"
    install_ea([inst], source=source, compile=compiles)
    assert ea_state([inst], source) == "current"

    (experts / "GoldZoneSignals.ex5").unlink()  # the source is there but it was never compiled
    assert ea_state([inst], source) == "old"
    assert ea_state([], source) == "none"


def test_digest_of_a_folder_without_the_ea_is_none(tmp_path):
    assert source_digest(tmp_path) is None
    assert source_digest(EA_SOURCE)  # the repo's own EA


def test_remove_deletes_only_the_eas_files(tmp_path):
    inst, bare = an_install(tmp_path, "A"), an_install(tmp_path, "B")  # the EA is only in A
    install_ea([inst], source=fake_source(tmp_path), compile=compiles)
    experts = inst.data_dir / "MQL5" / "Experts"
    (experts / "OtherEA.ex5").write_bytes(b"someone else's")
    result = remove_ea([inst, bare])
    assert result == {"ok": True, "results": [{"folder": str(inst.data_dir), "ok": True, "error": ""}], "error": None}
    assert not (experts / "GoldZoneSignals.mq5").exists() and not (experts / "GoldZoneSignals.ex5").exists()
    assert not (experts / "GoldZoneSignals").exists()
    assert (experts / "OtherEA.ex5").read_bytes() == b"someone else's"
    assert ea_state([inst, bare]) == "none"

    again = remove_ea([inst, bare])
    assert again["ok"] is False and again["error"] == "The EA isn't in MT5 on this PC."
    assert remove_ea([]) == {"ok": False, "results": [], "error": NO_MT5}


def test_remove_reports_a_file_it_cant_delete(tmp_path, monkeypatch):
    inst = an_install(tmp_path)
    install_ea([inst], source=fake_source(tmp_path), compile=compiles)
    real_unlink = Path.unlink

    def locked(self, *a, **kw):
        if self.suffix == ".ex5":
            raise PermissionError(13, "Access is denied")
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", locked)
    result = remove_ea([inst])
    assert result["ok"] is False and "Access is denied" in result["error"]
    assert result["results"][0]["ok"] is False


class FakeGit:
    """Stands in for subprocess.run with git: HEAD moves from `before` to `after` on pull, unless `pull_error`."""

    def __init__(self, before="aaa", after="aaa", pull_error="", changed=""):
        self.head, self.after, self.pull_error, self.changed = before, after, pull_error, changed
        self.calls = []

    def __call__(self, args, **kwargs):
        assert args[0] == "git" and args[1] == "-C" and kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
        cmd = args[3:]
        self.calls.append(cmd)
        if cmd == ["rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(args, 0, self.head + "\n", "")
        if cmd == ["pull", "--ff-only"]:
            if self.pull_error:
                return subprocess.CompletedProcess(args, 1, "", "hint: something\n" + self.pull_error + "\n")
            self.head = self.after
            return subprocess.CompletedProcess(args, 0, "Fast-forward\n", "")
        if cmd[0] == "diff":
            return subprocess.CompletedProcess(args, 0, self.changed, "")
        raise AssertionError(cmd)


def a_clone(tmp_path: Path) -> Path:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    return tmp_path / "repo"


def test_update_pulls_the_newest_from_github(tmp_path):
    git = FakeGit(before="aaa", after="bbb", changed="mql5/GoldZoneSignals.mq5\n")
    r = update_source(a_clone(tmp_path), run=git, which=lambda name: "git")
    assert r == {"pulled": True, "note": "Got the newest version from GitHub.", "app_changed": False}
    assert ["pull", "--ff-only"] in git.calls and ["diff", "--name-only", "aaa", "bbb"] in git.calls

    app = FakeGit(before="aaa", after="ccc", changed="mql5/GoldZoneSignals.mq5\nsrc/goldsignals/zoneea.py\n")
    r = update_source(a_clone(tmp_path / "x"), run=app, which=lambda name: "git")
    assert r["app_changed"] is True and "Restart Gold Signals" in r["note"]


def test_update_says_when_it_is_already_the_newest(tmp_path):
    r = update_source(a_clone(tmp_path), run=FakeGit(), which=lambda name: "git")
    assert r == {"pulled": False, "note": "It's the newest version on GitHub.", "app_changed": False}


def test_update_never_fails_the_install(tmp_path):
    not_clone = update_source(tmp_path, run=FakeGit(), which=lambda name: "git")
    assert not_clone["pulled"] is False and "isn't from GitHub" in not_clone["note"]
    no_git = update_source(a_clone(tmp_path), run=FakeGit(), which=lambda name: None)
    assert no_git["pulled"] is False and "Git isn't installed" in no_git["note"]
    offline = update_source(a_clone(tmp_path / "y"), run=FakeGit(pull_error="fatal: unable to access 'https://github.com/'"),
                            which=lambda name: "git")
    assert offline["pulled"] is False and "fatal: unable to access" in offline["note"]

    def missing(args, **kwargs):
        raise FileNotFoundError("git")

    gone = update_source(a_clone(tmp_path / "z"), run=missing, which=lambda name: "git")
    assert gone["pulled"] is False and "Couldn't get the newest version" in gone["note"]
