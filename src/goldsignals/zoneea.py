"""The GoldZoneSignals EA, seen from the app: its status file, the MT5 installs on this PC, and installing the EA.

While it runs on a chart, the EA rewrites a small status file in MT5's shared Common\\Files folder every 10 seconds
(GoldSignals\\ea.txt). The app reads it for its guide: is the EA on a chart, can its pushes reach the phone, is Auto
trade on. Nothing goes from the app to the EA. The file is read with suspicion: a missing, old-version, cut-short or
garbled file just reads as "not seen".

Installing copies the EA's source (the repo's mql5 folder) into each MT5 data folder and compiles it there with that
install's MetaEditor, hidden. It never opens MT5 itself: terminal64.exe is never started.
"""

from __future__ import annotations

import codecs
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

EA_SOURCE = Path(__file__).resolve().parents[2] / "mql5"
EA_NAME = "GoldZoneSignals"
FRESH_SECONDS = 60  # the EA writes every 10 s, so a file older than this means it isn't running on a chart
COMPILE_TIMEOUT = 120  # seconds

NOT_SEEN = "The EA hasn't run yet: attach GoldZoneSignals to an XAUUSD chart."
STALE = "The EA isn't on a chart (last seen {ago} ago)."
PUSH_OFF = "Push notifications are off in MT5: Tools › Options › Notifications."
NO_MQID = "MT5 has no MetaQuotes ID: paste it in Tools › Options › Notifications."
NO_MT5 = "MetaTrader 5 isn't installed on this PC (no data folder under %APPDATA%\\MetaQuotes\\Terminal)."
NO_METAEDITOR = "MetaEditor64.exe isn't in this MT5's program folder, so the EA can't be compiled here."

_REQUIRED = ("version", "time_utc", "account", "server", "demo", "symbol", "push", "mqid", "algo", "auto",
             "last_signal_utc")
_TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M")


def common_files(appdata: Path) -> Path:
    """MT5's folder shared by all its installs (where the EA's status file lives)."""
    return appdata / "MetaQuotes" / "Terminal" / "Common" / "Files"


# --- the EA's status file --------------------------------------------------------------------


@dataclass(frozen=True)
class EaStatus:
    at: datetime  # when the EA last wrote the file (UTC)
    account: str
    server: str
    demo: bool
    symbol: str
    push: bool  # MT5's push notifications are switched on
    mqid: bool  # MT5 has a MetaQuotes ID to push to
    algo: bool  # Algo Trading is allowed (MT5's button and the EA's own tick)
    auto: bool  # the chart's Auto trade switch
    last_signal: datetime | None  # UTC; None when there hasn't been a signal since the EA started


def _utc(text: str) -> datetime:
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            pass
    raise ValueError(f"not a time: {text!r}")


def _flag(text: str) -> bool:
    if text not in ("0", "1"):
        raise ValueError(f"not 0 or 1: {text!r}")
    return text == "1"


def read_status(appdata: Path, previous: EaStatus | None = None) -> EaStatus | None:
    """The EA's last status, or None when there's no usable file (missing, another version, cut short, or a key
    missing or garbled). When the file is there but can't be opened right now (MT5 swapping in the new one: a sharing
    violation), it's `previous`, the last good status, so the EA doesn't flicker to "not seen". Never raises."""
    path = common_files(appdata) / "GoldSignals" / "ea.txt"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:  # PermissionError and the like: the file is busy, not gone
        return previous
    try:
        text = raw.decode("utf-8-sig")
        values: dict[str, str] = {}
        for line in text.splitlines():  # \r\n, \n, even \r\r\n
            key, sep, value = line.partition("=")
            if sep:
                values[key.strip()] = value.strip()
        if any(key not in values for key in _REQUIRED) or values["version"] != "1":
            return None
        return EaStatus(
            at=_utc(values["time_utc"]),
            account=values["account"],
            server=values["server"],
            demo=_flag(values["demo"]),
            symbol=values["symbol"],
            push=_flag(values["push"]),
            mqid=_flag(values["mqid"]),
            algo=_flag(values["algo"]),
            auto=_flag(values["auto"]),
            last_signal=_utc(values["last_signal_utc"]) if values["last_signal_utc"] else None,
        )
    except ValueError:  # bad UTF-8, times and flags
        return None


def _ago(minutes: int) -> str:
    """12 min, 3 hours, 2 days."""
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} hour{'' if hours == 1 else 's'}"
    days = hours // 24
    return f"{days} day{'' if days == 1 else 's'}"


def status_summary(st: EaStatus | None, now: datetime) -> dict:
    """What the page shows about the EA. `fresh`: written in the last minute (a time ahead of `now` isn't fresh).
    `problem` is the first thing to fix, in plain words, or None."""
    if st is None:
        return {"seen": False, "fresh": False, "age_minutes": None, "push_ready": False, "algo": False,
                "auto": False, "demo": False, "account": None, "symbol": None, "problem": NOT_SEEN}
    age = (now - st.at).total_seconds()
    fresh = 0 <= age <= FRESH_SECONDS
    age_minutes = max(0, int(age // 60))
    if not fresh:
        problem = STALE.format(ago=_ago(age_minutes))
    elif not st.push:
        problem = PUSH_OFF
    elif not st.mqid:
        problem = NO_MQID
    else:
        problem = None
    return {"seen": True, "fresh": fresh, "age_minutes": age_minutes, "push_ready": st.push and st.mqid,
            "algo": st.algo, "auto": st.auto, "demo": st.demo, "account": st.account, "symbol": st.symbol,
            "problem": problem}


# --- MT5 installs, and installing the EA -----------------------------------------------------


@dataclass(frozen=True)
class Mt5Install:
    data_dir: Path  # %APPDATA%\MetaQuotes\Terminal\<id>, which holds MQL5\Experts
    metaeditor: Path | None  # the install's MetaEditor64.exe; None when it isn't there


def find_installs(appdata: Path) -> list[Mt5Install]:
    """Every MT5 data folder on this PC. Each one's origin.txt (UTF-16) names the program folder it belongs to, where
    MetaEditor64.exe is. Skipped, as not MT5 installs: folders without a readable origin.txt (like Common), MT4's
    (they share this folder but have MQL4, not MQL5), and ones whose program folder is gone (uninstalled or moved)."""
    root = appdata / "MetaQuotes" / "Terminal"
    try:
        folders = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return []
    installs = []
    for folder in folders:
        if folder.name.lower() == "common":
            continue
        try:
            if not (folder / "MQL5").is_dir():
                continue
            program = (folder / "origin.txt").read_text(encoding="utf-16").strip().strip("\x00").strip()
            if not program or not Path(program).is_dir():
                continue
            editor = Path(program) / "MetaEditor64.exe"
            installs.append(Mt5Install(folder, editor if editor.is_file() else None))
        except (OSError, ValueError):  # missing, locked, or not UTF-16
            continue
    return installs


def _log_text(raw: bytes) -> str:
    """MetaEditor writes its log in UTF-16; read anything else as UTF-8."""
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) or b"\x00" in raw[:200]:
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", errors="replace")


def metaeditor_command(metaeditor: Path, mq5: Path, log: Path) -> str:
    """MetaEditor reads its own command line and wants the quotes around the path only: /compile:"C:\\a b\\x.mq5".
    Python's list form would quote the whole "/compile:..." argument, which MetaEditor ignores when a path has a
    space (a Windows user name with a space). Windows paths can't contain quotes, so plain quoting is safe."""
    return f'"{metaeditor}" /compile:"{mq5}" /log:"{log}"'


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def compile_with_metaeditor(metaeditor: Path, mq5: Path) -> tuple[bool, str]:
    """Compile `mq5` with MetaEditor's command line, hidden. Ok when its log's Result line says 0 errors and the .ex5
    is there. A MetaEditor in another language writes no English "Result:" line: then it's ok when this run wrote
    the .ex5 (its time moved forward) and the log has no error lines. Otherwise the log's error lines (paths shortened
    to the EA's folder). Never starts the terminal."""
    if not metaeditor.name.lower().startswith("metaeditor"):
        return False, f"Not MetaEditor: {metaeditor.name}"
    ex5 = mq5.with_suffix(".ex5")
    ex5_before = _mtime(ex5)
    with tempfile.TemporaryDirectory(prefix="goldsignals-compile-", ignore_cleanup_errors=True) as tmp:
        log = Path(tmp) / "compile.log"
        try:
            subprocess.run(  # its exit code means nothing (1 when it compiled, 0 when it didn't): the log decides
                metaeditor_command(metaeditor, mq5, log),
                capture_output=True, timeout=COMPILE_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            return False, f"MetaEditor didn't finish compiling in {COMPILE_TIMEOUT} seconds."
        except (OSError, subprocess.SubprocessError) as e:
            return False, f"MetaEditor couldn't start: {e}"
        try:
            text = _log_text(log.read_bytes())
        except OSError:
            text = ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    result = next((line for line in reversed(lines) if line.startswith("Result:")), None)
    errors = re.search(r"(\d+)\s+error", result or "")
    if errors and errors.group(1) == "0" and ex5.is_file():
        return True, ""
    prefix = str(mq5.parent) + os.sep
    problems = [line.replace(prefix, "") for line in lines if re.search(r"\berror\b", line, re.IGNORECASE)
                and not line.startswith("Result:")][:20]
    ex5_after = _mtime(ex5)
    wrote_ex5 = ex5_after is not None and (ex5_before is None or ex5_after > ex5_before)
    if result is None and wrote_ex5 and not problems:
        return True, ""
    if problems:
        return False, "\n".join(problems)
    if result is None:
        return False, "MetaEditor didn't write a compile result."
    if errors and errors.group(1) == "0":
        return False, f"MetaEditor reported no errors, but {mq5.with_suffix('.ex5').name} wasn't made."
    return False, result


def _install_one(inst: Mt5Install, source: Path, compile) -> tuple[bool, str]:
    if inst.metaeditor is None:
        return False, NO_METAEDITOR  # nothing is copied into a folder the EA can't be compiled for
    experts = inst.data_dir / "MQL5" / "Experts"
    includes = experts / EA_NAME
    try:
        experts.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / f"{EA_NAME}.mq5", experts / f"{EA_NAME}.mq5")
        if includes.exists():
            shutil.rmtree(includes)  # replaced, not merged: no stale include files from an older version
        if (source / EA_NAME).is_dir():
            shutil.copytree(source / EA_NAME, includes)
    except OSError as e:
        return False, f"Couldn't copy the EA into {experts}: {e}"
    try:
        ok, error = compile(inst.metaeditor, experts / f"{EA_NAME}.mq5")
    except OSError as e:
        return False, f"MetaEditor couldn't compile the EA: {e}"
    return ok, "" if ok else (error or "MetaEditor couldn't compile the EA.")


def install_ea(installs: list[Mt5Install], source: Path = EA_SOURCE, compile=compile_with_metaeditor) -> dict:
    """Copy the EA into every install's MQL5\\Experts and compile it there. One result per data folder. An install
    without MetaEditor64.exe can't compile it, so it's `skipped` (nothing copied), not a failure. `ok` when at least
    one folder was installed and none of the others failed; else `error` says what went wrong."""
    if not installs:
        return {"ok": False, "results": [], "error": NO_MT5}
    if not (source / f"{EA_NAME}.mq5").is_file():
        return {"ok": False, "results": [], "error": f"The EA's source is missing: {source / f'{EA_NAME}.mq5'}"}
    results = []
    for inst in installs:
        if inst.metaeditor is None:
            results.append({"folder": str(inst.data_dir), "ok": False, "error": NO_METAEDITOR, "skipped": True})
            continue
        ok, error = _install_one(inst, source, compile)
        results.append({"folder": str(inst.data_dir), "ok": ok, "error": error, "skipped": False})
    tried = [r for r in results if not r["skipped"]]
    failed = [r for r in tried if not r["ok"]]
    if tried and not failed:
        return {"ok": True, "results": results, "error": None}
    if not tried:
        error = NO_METAEDITOR if len(results) == 1 else (
            f"None of the {len(results)} MT5 installs on this PC has MetaEditor64.exe, so the EA can't be compiled here.")
    elif len(tried) == 1:
        error = failed[0]["error"]
    else:
        error = (f"The EA didn't install in {len(failed)} of {len(tried)} MT5 data folders "
                 f"({Path(failed[0]['folder']).name}: {failed[0]['error']}).")
    return {"ok": False, "results": results, "error": error}


def ea_installed(installs: list[Mt5Install]) -> bool:
    """Is a compiled GoldZoneSignals.ex5 in any install's MQL5\\Experts?"""
    return any((i.data_dir / "MQL5" / "Experts" / f"{EA_NAME}.ex5").is_file() for i in installs)
