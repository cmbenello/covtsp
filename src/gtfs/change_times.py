"""Time to change trains: the official figures, and how much faster than them you move."""

import csv
import heapq
import math
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.config import CityConfig

STREET = "street"


@dataclass
class ChangeTimes:
    """Seconds between two platforms, or between a platform and the street.

    `seconds[a][b]` is the official figure from a to b, where either can be STREET.
    `speed` is how many times faster you move: 1 is the official pace, 2 takes half the time.
    """

    seconds: dict[str, dict[str, int]]
    speed: float = 1.0
    default: int = 180  # for two platforms with no official figure

    def official(self, a: str, b: str) -> int:
        """Official seconds from a to b. Staying on the same platform takes none."""
        if a == b:
            return 0
        return self.seconds.get(a, {}).get(b, self.default)

    def planned(self, a: str, b: str) -> int:
        """Seconds from a to b at your speed."""
        return math.ceil(self.official(a, b) / self.speed)


def load_change_times(config: CityConfig, platforms: dict[str, str]) -> ChangeTimes | None:
    """Load a city's change times, or None if its config doesn't ask for any.

    Args:
        config: `change_times` is a CSV file, or the file in the city's GTFS feed to
            read them from: "pathways.txt" or "transfers.txt".
        platforms: platform ID -> station ID, for every platform the metro uses.
    """
    source = config.change_times
    if not source:
        return None
    if config.change_speed <= 0:
        raise ValueError(f"change_speed must be above 0, not {config.change_speed}")
    if source == "pathways.txt":
        seconds = from_pathways(config.data_dir, platforms)
    elif source == "transfers.txt":
        seconds = from_transfers(config.data_dir, platforms)
    else:
        seconds = from_csv(source)
    return ChangeTimes(seconds, speed=config.change_speed)


def from_csv(path: str | Path) -> dict[str, dict[str, int]]:
    """Read a table with the columns from, to and seconds. Lines starting with # are notes."""
    seconds: dict[str, dict[str, int]] = {}
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(line for line in f if not line.startswith("#")):
            seconds.setdefault(row["from"], {})[row["to"]] = int(row["seconds"])
    return seconds


def from_pathways(gtfs_dir: Path, platforms: dict[str, str]) -> dict[str, dict[str, int]]:
    """Add up the quickest way along a feed's corridors, stairs, escalators and lifts."""
    paths = pd.read_csv(gtfs_dir / "pathways.txt", dtype=str)
    stops = pd.read_csv(gtfs_dir / "stops.txt", dtype=str).set_index("stop_id")
    entrances = set(stops.index[stops["location_type"] == "2"])

    time = pd.to_numeric(paths["traversal_time"])
    if "length" in paths:  # a few have only a length: take 5 km/h
        time = time.fillna(pd.to_numeric(paths["length"]) * 3.6 / 5)
    forward: dict[str, list[tuple[str, float]]] = {}
    backward: dict[str, list[tuple[str, float]]] = {}
    for a, b, t, both in zip(
        paths["from_stop_id"], paths["to_stop_id"], time, paths["is_bidirectional"]
    ):
        if pd.isna(t):
            continue
        for u, v in [(a, b), (b, a)] if both == "1" else [(a, b)]:
            forward.setdefault(u, []).append((v, t))
            backward.setdefault(v, []).append((u, t))

    def quickest(links: dict, start: str) -> dict[str, float]:
        best, heap = {start: 0.0}, [(0.0, start)]
        while heap:
            d, u = heapq.heappop(heap)
            if d > best[u]:
                continue
            for v, t in links.get(u, []):
                if d + t < best.get(v, math.inf):
                    best[v] = d + t
                    heapq.heappush(heap, (d + t, v))
        return best

    seconds: dict[str, dict[str, int]] = {STREET: {}}
    for p in platforms:
        reach = quickest(forward, p)
        seconds[p] = {q: round(t) for q, t in reach.items() if q in platforms and q != p}
        ways_out = [t for s, t in reach.items() if s in entrances]
        ways_in = [t for s, t in quickest(backward, p).items() if s in entrances]
        if ways_out:
            seconds[p][STREET] = round(min(ways_out))
        if ways_in:
            seconds[STREET][p] = round(min(ways_in))
    return seconds


def from_transfers(
    gtfs_dir: Path, platforms: dict[str, str], turn_back: int = 180, street: int = 120
) -> dict[str, dict[str, int]]:
    """Read min_transfer_time, which feeds like New York's give between whole stations.

    Args:
        gtfs_dir: The city's GTFS feed.
        platforms: platform ID -> station ID.
        turn_back: Seconds to a platform in the other direction where the feed says 0,
            which it means for crossing from a local to an express going the same way.
        street: Seconds between any platform and the street. These feeds don't say.
    """
    transfers = pd.read_csv(gtfs_dir / "transfers.txt", dtype=str)
    at: dict[str, list[str]] = {}
    for p, station in platforms.items():
        at.setdefault(station, []).append(p)
        at.setdefault(p, []).append(p)

    seconds = {p: {STREET: street} for p in platforms}
    seconds[STREET] = dict.fromkeys(platforms, street)
    for a, b, t in zip(
        transfers["from_stop_id"], transfers["to_stop_id"], transfers["min_transfer_time"]
    ):
        if pd.isna(t):
            continue
        for p in at.get(a, []):
            for q in at.get(b, []):
                same_way = p.removeprefix(a) == q.removeprefix(b)  # both N or both S
                if p != q:
                    seconds[p][q] = int(t) or (0 if same_way else turn_back)
    return seconds
