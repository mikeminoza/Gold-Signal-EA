"""Gold (XAUUSD) one-minute prices from Dukascopy's public data feed, so the EA can be checked without MT5.

Each day is one small file, downloaded once and kept in data/prices/. Times are UTC; prices are the bid.
The feed is fetched over plain HTTP because its HTTPS address doesn't answer; it's public price data and
nothing about the user is sent.
"""

from __future__ import annotations

import lzma
import struct
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

FEED = "http://datafeed.dukascopy.com/datafeed/XAUUSD/{y}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"  # month from 0
SCALE = 1000.0  # the feed stores gold prices in thousandths
_ROW = struct.Struct(">5if")  # seconds into the day, open, close, low, high, volume

# One-minute bar: (open time as UTC epoch seconds, open, high, low, close)
Bar = tuple[int, float, float, float, float]


def day_url(day: date) -> str:
    return FEED.format(y=day.year, m=day.month - 1, d=day.day)


def decode(raw: bytes, day: date) -> list[Bar]:
    """Bars of one day. Minutes with no trading (volume 0: weekends, the daily break) are left out."""
    if not raw:
        return []
    data = lzma.decompress(raw, format=lzma.FORMAT_ALONE)
    start = int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())
    bars = []
    for secs, o, c, lo, hi, vol in _ROW.iter_unpack(data[: len(data) // _ROW.size * _ROW.size]):
        if vol > 0:
            bars.append((start + secs, o / SCALE, hi / SCALE, lo / SCALE, c / SCALE))
    return bars


def _download(url: str, waits: tuple[float, ...] = (3, 10, 30, 60, 120)) -> bytes:
    """One day's file. The feed turns away fast clients (503), so it waits and tries again."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for wait in (*waits, None):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:  # no file for that day (market closed)
                return b""
            if wait is None or e.code not in (429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError):
            if wait is None:
                raise
        time.sleep(wait)
    raise AssertionError("unreachable")


def load_m1(
    start: date,
    end: date,
    cache: Path,
    download: Callable[[str], bytes] = _download,
    progress: Callable[[date], None] | None = None,
    pause: float = 0.5,
) -> list[Bar]:
    """One-minute bars from `start` to `end` (inclusive), downloading the days not saved yet.

    Saturdays are skipped (gold doesn't trade). Days still in progress are downloaded but not saved.
    """
    cache.mkdir(parents=True, exist_ok=True)
    today = datetime.now(UTC).date()
    bars: list[Bar] = []
    day = start
    while day <= end:
        if day.weekday() != 5:
            path = cache / f"{day:%Y-%m-%d}.bi5"
            if path.exists():
                raw = path.read_bytes()
            else:
                if progress:
                    progress(day)
                raw = download(day_url(day))
                if day < today:
                    path.write_bytes(raw)  # an empty file marks a day with no data
                time.sleep(pause)  # be gentle with the free feed
            bars.extend(decode(raw, day))
        day += timedelta(days=1)
    return bars
