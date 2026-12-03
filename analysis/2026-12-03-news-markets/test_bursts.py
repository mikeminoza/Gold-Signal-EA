"""Checks for the research scripts (not part of the app's suite):
   .venv/Scripts/python -m pytest analysis/2026-12-03-news-markets/test_bursts.py -q"""
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bursts  # noqa: E402
from bursts import Tape  # noqa: E402

FRI = int(datetime(2026, 1, 9, tzinfo=UTC).timestamp())


def test_typical_is_over_24_clock_hours_when_a_market_has_a_bar_every_3_minutes():
    """Like the bond feed (about 580 bars a day): price climbs $1 a clock minute, so every 15 minutes moves $15."""
    bars = [(t, t / 60, t / 60, t / 60, t / 60) for t in range(FRI - 6 * 86400, FRI, 180)]
    tape = Tape(bars)
    assert tape.units(FRI - 3600, 15) == pytest.approx(1.0)


def test_typical_skips_the_hours_the_market_was_shut():
    """Bars until Friday 21:00 and from Sunday 22:00: on Monday at 01:00 the 24 hours reach back into Friday, and the
    weekend's jump at the reopening isn't a 15-minute move."""
    fri_close, sun_open = FRI + 21 * 3600, FRI + 2 * 86400 + 22 * 3600
    times = list(range(FRI - 2 * 86400, fri_close, 60)) + list(range(sun_open, sun_open + 3 * 3600, 60))
    bars = [(t, i / 4, i / 4, i / 4, i / 4) for i, t in enumerate(times)]  # $0.25 a bar: $3.75 every 15 bars
    tape = Tape(bars)
    assert tape.typical(sun_open + 3 * 3600, 15, 96) == pytest.approx(3.75)


def test_the_research_refuses_to_run_on_an_incomplete_download(tmp_path):
    first, last = date(2026, 1, 5), date(2026, 1, 9)
    for d in (5, 6, 7, 9):  # the 8th is missing
        (tmp_path / f"2026-01-{d:02d}.bi5").write_bytes(b"x")
    with pytest.raises(SystemExit, match="1 day"):
        bursts.require_complete("TEST", tmp_path, first, last)
    (tmp_path / "2026-01-08.bi5").write_bytes(b"")  # saved, but the feed had nothing that day
    assert bursts.require_complete("TEST", tmp_path, first, last) == 1
