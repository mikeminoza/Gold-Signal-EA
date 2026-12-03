"""The list of EAs (GoldZoneSignals plus one copier EA per Telegram group) and which one is in use.

Everything lives in app.db's settings, which already holds `ea_choice` (none / copier / zone):
  ea_list   a JSON list of rows, in the order added
  ea_group  the group whose EA is in use (only meaningful when ea_choice is copier)
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from .db import get_setting, set_setting
from .easetup import TODAY, Setup

EA_LIST = "ea_list"
EA_GROUP = "ea_group"
EA_CHOICE = "ea_choice"


@dataclass(frozen=True)
class InUse:
    kind: str  # "none", "zone" or "group"
    group: str | None


def rows(conn: sqlite3.Connection) -> list[dict]:
    """The list, in the order added. A saved entry that isn't a row (a damaged list) is skipped."""
    raw = get_setting(conn, EA_LIST)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _save(conn: sqlite3.Connection, items: list[dict]) -> None:
    set_setting(conn, EA_LIST, json.dumps(items))


def find(conn: sqlite3.Connection, group: str) -> dict | None:
    return next((r for r in rows(conn) if r.get("kind") == "group" and r.get("group") == group), None)


def new_group_row(group: str, name: str | None, now: datetime, setup: Setup = TODAY) -> dict:
    return {"kind": "group", "group": group, "name": name, "added_at": now.isoformat(), "setup": setup.as_dict(),
            "ways": None, "signals": None, "check": None, "worked_at": None, "warning": None}


def set_in_use(conn: sqlite3.Connection, kind: str, group: str | None = None) -> None:
    set_setting(conn, EA_CHOICE, "copier" if kind == "group" else kind)
    set_setting(conn, EA_GROUP, (group or "") if kind == "group" else "")


def ensure(conn: sqlite3.Connection, read_group: str | None, now: datetime) -> list[dict]:
    """Make the list once: GoldZoneSignals first; an upgrade with the copier chosen keeps the read group's EA in use."""
    if get_setting(conn, EA_LIST) is not None:
        return rows(conn)
    items: list[dict] = [{"kind": "zone", "added_at": now.isoformat()}]
    if get_setting(conn, EA_CHOICE) == "copier":
        if read_group:
            items.append(new_group_row(read_group, None, now))
            _save(conn, items)
            set_in_use(conn, "group", read_group)
            return items
        set_in_use(conn, "none")
    _save(conn, items)
    return items


def in_use(conn: sqlite3.Connection) -> InUse:
    choice = get_setting(conn, EA_CHOICE)
    if choice == "zone":
        return InUse("zone", None)
    if choice == "copier":
        group = get_setting(conn, EA_GROUP) or ""
        if group and find(conn, group) is not None:
            return InUse("group", group)
    return InUse("none", None)


def put_group(conn: sqlite3.Connection, row: dict) -> None:
    items = rows(conn)
    for i, r in enumerate(items):
        if r.get("kind") == "group" and r.get("group") == row["group"]:
            items[i] = row
            break
    else:
        items.append(row)
    _save(conn, items)


def add_zone(conn: sqlite3.Connection, now: datetime) -> bool:
    items = rows(conn)
    if any(r.get("kind") == "zone" for r in items):
        return False
    items.append({"kind": "zone", "added_at": now.isoformat()})
    _save(conn, items)
    return True


def remove(conn: sqlite3.Connection, kind: str, group: str | None = None) -> bool:
    items = rows(conn)
    keep = [r for r in items if not (r.get("kind") == kind and (kind != "group" or r.get("group") == group))]
    if len(keep) == len(items):
        return False
    use = in_use(conn)
    if use.kind == kind and (kind != "group" or use.group == group):
        set_in_use(conn, "none")
    _save(conn, keep)
    return True


def name_group(conn: sqlite3.Connection, group: str, title: str) -> bool:
    row = find(conn, group)
    if row is None or row.get("name") is not None:
        return False
    put_group(conn, {**row, "name": title})
    return True


def row_state(row: dict, use: InUse, read_group: str | None, read_name: str | None, mode: str) -> dict:
    """"in_use", "paused" (in use, but the app isn't feeding it now) or "off"."""
    if row.get("kind") == "zone":
        return {"state": "in_use" if use.kind == "zone" else "off", "why": None}
    if use.kind != "group" or use.group != row.get("group"):
        return {"state": "off", "why": None}
    if read_group != row.get("group"):
        return {"state": "paused", "why": f"Paused: the app is reading {read_name or read_group or 'no group'}"}
    if mode == "practice":
        return {"state": "paused", "why": "Paused: the app is in Practice mode"}
    return {"state": "in_use", "why": None}
