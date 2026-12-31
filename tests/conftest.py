"""Shared fixtures."""

import csv

import pytest

from src.config import load_config

# The day the London tests and the 16h45m route use
LONDON_DATE = "20260324"


@pytest.fixture(scope="session")
def london_feed():
    """Skip when the London GTFS feed is missing or doesn't cover LONDON_DATE.

    The feed is 1.5 GB, so it isn't in the repo. A newer download starts at a
    later date and has no trains for that day.
    """
    feed_info = load_config("configs/london.yaml").data_dir / "feed_info.txt"
    if not feed_info.exists():
        pytest.skip("needs the London GTFS feed in data/london, which isn't in the repo")
    with open(feed_info, encoding="utf-8-sig") as f:
        feed = next(csv.DictReader(f))
    start, end = feed["feed_start_date"], feed["feed_end_date"]
    if not start <= LONDON_DATE <= end:
        pytest.skip(f"the London feed covers {start} to {end}, not {LONDON_DATE}")
