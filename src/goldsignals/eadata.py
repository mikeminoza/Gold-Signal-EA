"""Data for building an EA later: the market at the moment each signal arrived, and how it played out.

Telegram keeps the messages forever, but a broker's detailed price history fades after a few
months. So while the app runs with MT5 open, every live signal gets a price snapshot, and its
best and worst price, SL hit and first-TP hit are tracked for up to 48 hours.
"""

from __future__ import annotations

import csv
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from goldsignals.alerts import describe_followup
from goldsignals.db import current_text, is_not_taken, linked_updates, orders_for, signal_at, signal_state, to_iso
from goldsignals.models import Direction

TRACK_FOR = timedelta(hours=48)


def record_snapshot(conn: sqlite3.Connection, message_id: int, bid: float, ask: float, at: datetime) -> bool:
    """The market when the signal arrived. Only the first snapshot counts; returns True if stored."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO signal_snapshots (message_id, at, bid, ask) VALUES (?, ?, ?, ?)",
        (message_id, to_iso(at), bid, ask),
    )
    return cur.rowcount == 1


def update_outcomes(conn: sqlite3.Connection, bid: float, ask: float, at: datetime, window: timedelta = TRACK_FOR) -> int:
    """Feed one price into every open signal from the last `window`. Returns how many were updated."""
    rows = conn.execute(
        "SELECT m.id FROM messages m JOIN parses p ON p.message_id = m.id"
        " WHERE p.kind = 'signal' AND m.date >= ? AND m.date <= ?"
        " AND p.version = (SELECT MAX(version) FROM parses WHERE message_id = m.id)",
        (to_iso(at - window), to_iso(at)),
    ).fetchall()
    updated = 0
    for (mid,) in rows:
        done = conn.execute("SELECT done FROM signal_outcomes WHERE message_id = ?", (mid,)).fetchone()
        if (done and done[0]) or signal_state(conn, mid) != "open":
            continue
        stored = signal_at(conn, mid)
        s = stored.signal
        buy = s.direction is Direction.BUY
        price = bid if buy else ask  # the side you'd close at
        current = conn.execute("SELECT best, worst, tp_hit_at FROM signal_outcomes WHERE message_id = ?", (mid,)).fetchone()
        if current is None:
            best = worst = price
            tp_hit_at = None
        else:
            best, worst, tp_hit_at = current
            best = max(best, price) if buy else min(best, price)
            worst = min(worst, price) if buy else max(worst, price)
        sl_hit = price <= s.sl if buy else price >= s.sl
        if tp_hit_at is None and s.tps and (price >= s.tps[0] if buy else price <= s.tps[0]):
            tp_hit_at = to_iso(at)
        conn.execute(
            "INSERT INTO signal_outcomes (message_id, started_at, last_at, best, worst, sl_hit_at, tp_hit_at, done)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (message_id) DO UPDATE SET last_at = excluded.last_at, best = excluded.best,"
            " worst = excluded.worst, sl_hit_at = excluded.sl_hit_at, tp_hit_at = excluded.tp_hit_at, done = excluded.done",
            (mid, to_iso(at), to_iso(at), best, worst, to_iso(at) if sl_hit else None, tp_hit_at, int(sl_hit)),
        )
        updated += 1
    return updated


def outcome(conn: sqlite3.Connection, message_id: int) -> dict | None:
    row = conn.execute(
        "SELECT best, worst, sl_hit_at, tp_hit_at, done FROM signal_outcomes WHERE message_id = ?", (message_id,)
    ).fetchone()
    if row is None:
        return None
    best, worst, sl_hit_at, tp_hit_at, done = row
    return {"best": best, "worst": worst, "sl_hit_at": sl_hit_at, "tp_hit_at": tp_hit_at, "done": bool(done)}


COLUMNS = [
    "message_id", "posted_at", "direction", "entry_low", "entry_high", "sl", "tps", "tp_open", "market", "status",
    "taken", "updates", "snap_at", "snap_bid", "snap_ask", "spread", "snapshot_delay_s", "best", "worst", "mfe", "mae",
    "sl_hit_at", "tp_hit_at", "tracked_from", "tracked_to", "group_text",
]


def _cell(value):
    """Spreadsheet-safe text: a cell starting with = + - @ would run as a formula in Excel."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def export_ea_csv(conn: sqlite3.Connection, path: Path) -> int:
    """Every signal with its updates, snapshot and outcome, one row each. Returns the row count."""
    ids = [r[0] for r in conn.execute(
        "SELECT m.id FROM messages m JOIN parses p ON p.message_id = m.id"
        " WHERE p.kind = 'signal' AND p.version = (SELECT MAX(version) FROM parses WHERE message_id = m.id)"
        " ORDER BY m.date, m.id"
    ).fetchall()]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:  # the BOM makes Excel read UTF-8
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for mid in ids:
            stored = signal_at(conn, mid)
            s = stored.signal
            snap = conn.execute("SELECT at, bid, ask FROM signal_snapshots WHERE message_id = ?", (mid,)).fetchone()
            out = outcome(conn, mid)
            span = conn.execute("SELECT started_at, last_at FROM signal_outcomes WHERE message_id = ?", (mid,)).fetchone()
            mid_price = (s.entry_low + s.entry_high) / 2
            buy = s.direction is Direction.BUY
            mfe = mae = ""
            if out:
                mfe = round(max(0.0, (out["best"] - mid_price) if buy else (mid_price - out["best"])), 2)
                mae = round(max(0.0, (mid_price - out["worst"]) if buy else (out["worst"] - mid_price)), 2)
            writer.writerow({
                "message_id": mid,
                "posted_at": to_iso(stored.date),
                "direction": s.direction.value,
                "entry_low": s.entry_low,
                "entry_high": s.entry_high,
                "sl": s.sl,
                "tps": ";".join(str(tp) for tp in s.tps),
                "tp_open": int(s.tp_open),
                "market": int(s.market),
                "status": signal_state(conn, mid),
                # yes: placed from Gold Signals; no: you said you didn't take it; empty: not said
                "taken": "yes" if orders_for(conn, mid) else "no" if is_not_taken(conn, mid) else "",
                "updates": _cell(" | ".join(describe_followup(f) for _, _, f in linked_updates(conn, mid))),
                "snap_at": snap[0] if snap else "",
                "snap_bid": snap[1] if snap else "",
                "snap_ask": snap[2] if snap else "",
                "spread": round(snap[2] - snap[1], 2) if snap else "",
                "snapshot_delay_s": int((datetime.fromisoformat(snap[0]) - stored.date).total_seconds()) if snap else "",
                "tracked_from": span[0] if span else "",
                "tracked_to": span[1] if span else "",
                "best": out["best"] if out else "",
                "worst": out["worst"] if out else "",
                "mfe": mfe,
                "mae": mae,
                "sl_hit_at": (out or {}).get("sl_hit_at") or "",
                "tp_hit_at": (out or {}).get("tp_hit_at") or "",
                "group_text": _cell(current_text(conn, mid) or ""),
            })
    return len(ids)
