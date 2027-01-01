#!/usr/bin/env python3
"""Ask TfL's Journey Planner how long it takes to change trains at each London station.

For every pair of platforms, this finds a trip that changes between them (from the stop
before, through the station, to the stop after) and reads the time TfL allows for it.
The same answers say how long it takes to get between the platforms and the street.

Usage:
    python scripts/fetch_london_change_times.py --travel-date 2027-01-12

Outputs:
    data/change_times/london.csv

TfL allows about 50 requests a minute, so a full run takes about 45 minutes. Answers are
kept in data/london/change_times.jsonl: stop when you like, and run it again to go on.
"""

import argparse
import csv
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import load_config
from src.gtfs.change_times import STREET
from src.gtfs.parser import GTFSParser

ANSWERS = Path("data/london/change_times.jsonl")
TABLE = Path("data/change_times/london.csv")
PLATFORM = re.compile(r"9400ZZ(LU[A-Z0-9]{3}|NEUGST|BPSUST)")
REQUESTS_PER_MINUTE = 44

# Stations you can change between without using the street
JOINED = [("940GZZLUBNK", "940GZZLUMMT"), ("940GZZLUPAC", "940GZZLUPAH")]

NOTES = """\
# Seconds to change trains at London Underground stations, at the speed TfL plans for.
# "street" is the nearest way in or out. Made by scripts/fetch_london_change_times.py.
# estimated: TfL gave no time for this one, so it is the time for the way back. Failing that,
# the longest between the same two lines here, or the quickest way through another platform.
# Powered by TfL Open Data. Contains OS data (c) Crown copyright and database rights 2016
# and Geomni UK Map data (c) and database rights 2019.
"""


def station_of(platform: str) -> str:
    return "940GZZ" + PLATFORM.match(platform)[1]


class Trains:
    """Which trains call at which platform on one day."""

    def __init__(self, day: date):
        config = load_config("configs/london.yaml")
        config.change_times = None
        config.transit_route_types = None  # no DLR
        self.names: dict[str, str] = {}
        self.lines: dict[str, set[str]] = defaultdict(set)
        # platform -> [(time there, time at the stop before, that stop, the one before it)]
        self.arrivals = defaultdict(list)
        # platform -> [(time there, next stop, the one after it)]
        self.departures = defaultdict(list)
        self.direct: set[tuple[str, str]] = set()  # stations with a train from one to the other

        parsed = GTFSParser(config).parse(day)
        trips = defaultdict(list)
        for seg in parsed.segments:
            trips[seg.trip_id].append(seg)
            for platform, station in (
                (seg.from_stop_id, seg.from_station_id), (seg.to_stop_id, seg.to_station_id)
            ):
                self.lines[platform].add(seg.route_name)
                name = parsed.stations[station].name
                self.names[platform] = name.removesuffix(" Underground Station")
        for trip in trips.values():
            trip.sort(key=lambda seg: seg.departure_time)
            starts = [station_of(seg.from_stop_id) for seg in trip]
            ends = [station_of(seg.to_stop_id) for seg in trip]
            for i, seg in enumerate(trip):
                self.arrivals[seg.to_stop_id].append(
                    (seg.arrival_time, seg.departure_time, starts[i], starts[i - 1] if i else None)
                )
                self.departures[seg.from_stop_id].append(
                    (seg.departure_time, ends[i], ends[i + 1] if i + 1 < len(trip) else None)
                )
                self.direct.update((starts[i], end) for end in ends[i:])

    def pairs(self) -> list[tuple[str, str]]:
        """Every two platforms you can change between, in both directions."""
        at = defaultdict(list)
        for p in sorted(self.lines):
            at[station_of(p)].append(p)
        groups = list(at.values()) + [at[a] + at[b] for a, b in JOINED]
        return sorted({(p, q) for group in groups for p in group for q in group if p != q})

    def trips_through(self, p: str, q: str, limit: int = 4) -> list[tuple[str, str, int]]:
        """Trips likely to change from p to q, as (from, to, when to leave), near 11:00.

        Trips with no direct train come first: nobody would change on the others.
        """
        found: dict[tuple[str, str], int] = {}
        here = {station_of(p), station_of(q), None}
        departures = sorted(self.departures[q], key=lambda d: d[0])
        for now, left, stop, earlier in sorted(
            self.arrivals[p], key=lambda a: abs(a[0] - 11 * 3600)
        ):
            soon = [d for d in departures if now + 60 <= d[0] <= now + 40 * 60]
            for _, following, later in soon[:6]:
                for start, end in ((stop, following), (stop, later), (earlier, following)):
                    if start != end and start not in here and end not in here:
                        found.setdefault((start, end), left - 180)
            if len(found.keys() - self.direct) >= limit:
                break
        trips = sorted(found.items(), key=lambda trip: trip[0] in self.direct)
        return [(start, end, leave) for (start, end), leave in trips][:limit]


class JourneyPlanner:
    """TfL's Journey Planner, asked slowly enough."""

    def __init__(self, travel_date: date):
        self.travel_date = travel_date
        self.lock = threading.Lock()
        self.next_request = time.time()

    def times(self, start: str, via: str, end: str, leave: int) -> list[tuple[str, str, int]]:
        """Every (from, to, seconds) inside a station on the way, where either can be STREET."""
        minute = max(leave, 0) // 60 % 1440
        query = urllib.parse.urlencode({
            "date": f"{self.travel_date:%Y%m%d}", "time": f"{minute // 60:02d}{minute % 60:02d}",
            "timeIs": "Departing", "mode": "tube", "via": via, "walkingSpeed": "Average",
            "routeBetweenEntrances": "true", "combineTransferLegs": "false",
        })
        url = f"https://api.tfl.gov.uk/Journey/JourneyResults/{start}/to/{end}?{query}"
        found = []
        for journey in (self._get(url) or {}).get("journeys") or []:
            legs = [(
                leg["mode"]["id"],
                (leg.get("departurePoint") or {}).get("individualStopId") or "",
                (leg.get("arrivalPoint") or {}).get("individualStopId") or "",
                leg.get("interChangeDuration"),
            ) for leg in journey["legs"]]
            for mode, a, b, minutes in legs:
                if mode == "walking" and minutes is not None:
                    a, b = (p if PLATFORM.match(p) else STREET for p in (a, b))
                    if a != b:
                        found.append((a, b, int(minutes) * 60))
            for (mode, _, a, minutes), (then, b, *_) in zip(legs, legs[1:]):
                if mode == then == "tube" and minutes is not None:
                    found.append((a, b, int(minutes) * 60))
        return found

    def _get(self, url: str) -> dict | None:
        failures = 0
        while True:
            with self.lock:
                turn = max(self.next_request, time.time())
                self.next_request = turn + 60 / REQUESTS_PER_MINUTE
            time.sleep(max(0, turn - time.time()))
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "change-times/1.0"})
                with urllib.request.urlopen(request, timeout=60) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                if error.code == 429:  # too fast: everyone waits
                    pause = float(error.headers.get("Retry-After") or 12)
                    with self.lock:
                        self.next_request = max(self.next_request, time.time() + pause)
                    continue
                if error.code in (300, 404):  # no such trip
                    return None
            except (OSError, ValueError):
                pass
            failures += 1
            if failures == 4:
                raise RuntimeError("TfL isn't answering. Run this again later to go on.")
            time.sleep(3)


def ask(trains: Trains, planner: JourneyPlanner) -> dict[tuple[str, str], int]:
    """Ask about every pair of platforms not answered yet. Returns the shortest times."""
    best: dict[tuple[str, str], int] = {}
    asked = set()

    def in_timetable(place: str, other: str) -> str:
        """The timetable's name for one end of a walk between two places."""
        if place == STREET or place in trains.lines:
            return place
        station = PLATFORM.match(place)[0]
        if station in trains.lines:  # only TfL numbers the platforms at Nine Elms and Battersea
            return station
        # Without a platform, a station's own code means its entrance
        return STREET if place == station and other.startswith(station) else place

    def keep(answer: dict):
        asked.add((answer["from"], answer["to"]))
        for a, b, seconds in answer["found"]:
            pair = in_timetable(a, b), in_timetable(b, a)
            best[pair] = min(seconds, best.get(pair, seconds))

    if ANSWERS.exists():
        for line in ANSWERS.read_text().splitlines():
            keep(json.loads(line))
    todo = [pair for pair in trains.pairs() if pair not in asked and pair not in best]
    print(f"{len(asked)} pairs of platforms asked about before, {len(todo)} to go")
    writing = threading.Lock()

    def work(pair: tuple[str, str]):
        p, q = pair
        if pair in best:  # another answer happened to include it
            return
        found = []
        for start, end, leave in trains.trips_through(p, q):
            found += planner.times(start, station_of(p), end, leave)
            if any((a, b) == pair for a, b, _ in found):
                break
        answer = {"from": p, "to": q, "found": sorted(set(found))}
        with writing:
            keep(answer)
            log.write(json.dumps(answer) + "\n")
            log.flush()
            if len(asked) % 50 == 0:
                print(f"  {len(asked)} asked")

    with open(ANSWERS, "a") as log, ThreadPoolExecutor(8) as pool:
        for _ in pool.map(work, todo):
            pass
    return best


def fill_gaps(
    wanted: list[tuple[str, str]],
    best: dict[tuple[str, str], int],
    lines: dict[str, set[str]],
) -> dict[tuple[str, str], int]:
    """Estimate the times TfL didn't give, from the ones it did."""
    near = defaultdict(set)  # every place you can get to from a platform
    for p, q in wanted:
        near[p].add(q)

    def same_lines(a: str, b: str) -> bool:
        return a == b or bool(lines.get(a, set()) & lines.get(b, set()))

    # 1. The way back
    times = {(p, q): best[q, p] for p, q in wanted if (q, p) in best} | best

    # 2. The longest between the same lines at this station
    known = dict(times)
    for p, q in wanted:
        platform = p if p != STREET else q
        here = near[platform] | {platform}
        alike = [known[a, b] for a in here for b in here
                 if (a, b) in known and same_lines(a, p) and same_lines(b, q)]
        if alike:
            times.setdefault((p, q), max(alike))

    # 3. The quickest way through another platform or the street
    known = dict(times)
    for p, q in wanted:
        ways = [known[p, via] + known[via, q] for via in near[p if p != STREET else q]
                if (p, via) in known and (via, q) in known]
        if ways:
            times.setdefault((p, q), min(ways))
    return {pair: seconds for pair, seconds in times.items() if pair not in best}


def main():
    parser = argparse.ArgumentParser(description="Fetch London's change times from TfL")
    parser.add_argument("--timetable-date", type=date.fromisoformat, default=date(2026, 3, 24),
                        help="A day in the GTFS feed, to see which trains use which platform")
    parser.add_argument("--travel-date", type=date.fromisoformat, default=None,
                        help="The day to ask TfL about: a normal weekday in the next few weeks")
    args = parser.parse_args()

    trains = Trains(args.timetable_date)
    answers = ask(trains, JourneyPlanner(args.travel_date or date.today()))
    wanted = trains.pairs() + [pair for p in trains.lines for pair in ((p, STREET), (STREET, p))]
    best = {pair: answers[pair] for pair in wanted if pair in answers}
    estimates = fill_gaps(wanted, best, trains.lines)

    def label(place: str) -> str:
        return STREET if place == STREET else "/".join(sorted(trains.lines[place]))

    rows = [(pair, t, "") for pair, t in best.items()] + [
        (pair, t, "yes") for pair, t in estimates.items()
    ]
    TABLE.parent.mkdir(parents=True, exist_ok=True)
    with open(TABLE, "w", newline="") as f:
        f.write(NOTES)
        out = csv.writer(f, lineterminator="\n")
        out.writerow(["station", "from_line", "to_line", "from", "to", "seconds", "estimated"])
        for (a, b), seconds, estimated in sorted(
            rows, key=lambda row: [(trains.names.get(p, "~"), p) for p in row[0]]
        ):
            name = trains.names[a if a != STREET else b]
            out.writerow([name, label(a), label(b), a, b, seconds, estimated])
    print(f"{len(rows)} times, {len(estimates)} of them estimated, written to {TABLE}")


if __name__ == "__main__":
    main()
