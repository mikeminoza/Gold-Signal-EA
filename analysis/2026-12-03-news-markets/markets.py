"""Other markets' one-minute prices from Dukascopy, saved like the gold prices in data/prices/<instrument>/: the US
dollar index, US Treasury bonds and the S&P 500. Analysis only, not part of the app; MT5 isn't used.

Run it to download the days not saved yet:  .venv/Scripts/python analysis/2026-12-03-news-markets/markets.py [INSTRUMENT ...]
"""
import sys
import time
import urllib.error
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from goldsignals import prices  # noqa: E402

# prices.decode() divides by 1000, which is right for these three (98.733, 116.959, 6838.948 on 2026-03-04)
DOLLAR, BONDS, STOCKS = "DOLLARIDXUSD", "USTBONDTRUSD", "USA500IDXUSD"
INSTRUMENTS = (DOLLAR, BONDS, STOCKS)
FIRST, LAST = date(2025, 9, 15), date(2026, 11, 28)  # gold's analysis months, with a week before them


def folder(inst: str) -> Path:
    return ROOT / "data" / "prices" / inst


THROTTLED_WAITS = (60, 120, 300, 600, 600, 600)  # the feed redirects every request for a while when we've asked a lot


def fetch(inst: str, pause: float = 0.4, last: date | None = None) -> None:
    def download(url: str) -> bytes:  # prices.fetch_day builds gold's address: point it at this instrument
        url = url.replace("/XAUUSD/", f"/{inst}/")
        for wait in (*THROTTLED_WAITS, None):
            try:
                return prices._download(url)
            except urllib.error.HTTPError as e:
                if e.code != 301 or wait is None:
                    raise
                print(f"{inst}: the feed is turning requests away; trying again in {wait // 60} min", flush=True)
                time.sleep(wait)
        raise AssertionError("unreachable")

    days = prices.missing_days(FIRST, last or LAST, folder(inst))
    for i, d in enumerate(days, 1):
        prices.fetch_day(d, folder(inst), download)
        if i % 50 == 0:
            print(f"{inst}: {i} of {len(days)} days", flush=True)
        time.sleep(pause)
    print(f"{inst}: all {len(days)} missing days saved", flush=True)


def load(inst: str, first: date = FIRST, last: date = LAST) -> list[prices.Bar]:
    """The saved bars only: nothing is downloaded."""
    return prices.saved_m1(first, last, folder(inst))


if __name__ == "__main__":  # all three, or the ones named (one process each runs them side by side)
    for inst in sys.argv[1:] or INSTRUMENTS:
        fetch(inst)
