"""Tests for the time it takes to change trains."""

import json
from datetime import date
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from cli import cli
from scripts import fetch_london_change_times as fetch
from src.config import CityConfig, load_config
from src.graph.time_expanded import TimeExpandedGraph
from src.gtfs.change_times import (
    STREET,
    ChangeTimes,
    from_pathways,
    from_transfers,
    load_change_times,
)
from src.gtfs.parser import GTFSParser, ParsedGTFS, Station, TripSegment, WalkingTransfer
from src.solver.greedy import GreedySolver
from src.solver.hard_stations import HardStationPairing
from src.solver.lp_bound import compute_lp_bound_time_expanded

TEN = 10 * 3600

# Red runs A-X-B and Blue runs C-X-D. At X, Red stops at platform X1 and Blue at X2.
OFFICIAL = {
    "X1": {"X2": 360, STREET: 200},
    "X2": {"X1": 60, STREET: 200},
    "D2": {STREET: 120},
    STREET: {"E1": 90, "X2": 200},
}


def ride(trip, line, start, *stops):
    """The segments of one trip. Each stop is (platform, minutes after `start`)."""
    return [
        TripSegment(trip, line, line, a[0], b[0], start + t * 60, start + u * 60, a, b)
        for (a, t), (b, u) in zip(stops, stops[1:])
    ]


def network(segments, official=OFFICIAL, speed=1.0, walks=()):
    stations = {sid: Station(sid, sid, 0.0, 0.0) for seg in segments
                for sid in (seg.from_station_id, seg.to_station_id)}
    times = ChangeTimes(official, speed) if official is not None else None
    return ParsedGTFS(stations, segments, list(walks), set(stations), times)


def crossing(**options):
    """A Red train reaches X at 10:05. Blue trains leave for D at 10:05, 10:08 and 10:12."""
    return network(
        ride("red", "Red", TEN, ("A1", 0), ("X1", 5), ("B1", 9))
        + [seg for i, t in enumerate((5, 8, 12))
           for seg in ride(f"blue{i}", "Blue", TEN, ("X2", t), ("D2", t + 4))],
        **options,
    )


def arrival(parsed, start, target):
    """Minutes after 10:00 when you reach `target`, leaving `start` at 10:00."""
    teg = TimeExpandedGraph.from_gtfs(parsed)
    node, _, path = teg.earliest_arrival(teg.get_start_nodes(start, TEN)[0], target)
    return (teg.reconstruct_route(path, parsed), (node[1] - TEN) / 60) if node else (None, None)


class TestChangingTrains:
    @pytest.mark.parametrize("official, speed, expected", [
        (None, 1, 9),  # instant: the 10:05 train
        (OFFICIAL, 1, 16),  # 6 minutes: ready at 10:11, so the 10:12 train
        (OFFICIAL, 2, 12),  # 3 minutes: the 10:08 train
        (OFFICIAL, 1.9, 16),  # 3m10s: just misses it
    ])
    def test_wait_for_a_train_you_can_make(self, official, speed, expected):
        _, reached = arrival(crossing(official=official, speed=speed), "A", "D")
        assert reached == expected

    def test_staying_on_the_train_takes_no_time(self):
        route, reached = arrival(crossing(), "A", "B")
        assert reached == 9
        assert route.changes == []

    def test_next_train_from_the_same_platform_takes_no_time(self):
        parsed = network(ride("red", "Red", TEN, ("A1", 0), ("X1", 5))
                         + ride("pink", "Pink", TEN, ("X1", 5), ("B1", 9)))
        assert arrival(parsed, "A", "B")[1] == 9

    def test_start_on_any_platform(self):
        """The first train from X is Blue, but the route can wait for Red."""
        parsed = network(ride("blue", "Blue", TEN, ("X2", 0), ("D2", 4))
                         + ride("red", "Red", TEN, ("X1", 1), ("B1", 5)))
        assert arrival(parsed, "X", "B")[1] == 5

    def test_unknown_pair_takes_the_default(self):
        """3 minutes when nobody has published a time."""
        assert arrival(crossing(official={}), "A", "D")[1] == 12

    def test_route_lists_each_change(self):
        route, _ = arrival(crossing(speed=2), "A", "D")
        assert route.changes == [{
            "station": "X", "to_station": "X", "from_line": "Red", "to_line": "Blue",
            "arrival": "10:05", "departure": "10:08", "run_seconds": 0,
            "official_seconds": 360, "planned_seconds": 180, "available_seconds": 180,
        }]
        assert [(v["station_id"], v["arrival"], v["departure"]) for v in route.visits] == [
            ("A", "10:00", "10:00"), ("X", "10:05", "10:08"), ("D", "10:12", "10:12"),
        ]

    def test_change_between_joined_stations(self):
        """X and Y are two stations with a passage between them, like Bank and Monument."""
        parsed = network(ride("red", "Red", TEN, ("A1", 0), ("X1", 5))
                         + ride("green", "Green", TEN, ("Y1", 7), ("F1", 9))
                         + ride("late", "Green", TEN, ("Y1", 10), ("F1", 12)),
                         official={"X1": {"Y1": 240}})
        route, reached = arrival(parsed, "A", "F")
        assert reached == 12
        assert route.stations_visited == 4
        assert route.changes[0]["to_station"] == "Y"

    def test_joined_station_is_no_use_after_its_last_train(self):
        """You could still get to Y's platform at 10:09, but no train will take you from it."""
        parsed = network(ride("red", "Red", TEN, ("A1", 0), ("X1", 5))
                         + ride("green", "Green", TEN, ("Y1", 7), ("F1", 9)),
                         official={"X1": {"Y1": 240}})
        assert arrival(parsed, "A", "Y")[1] is None


class TestRunningBetweenStations:
    """Blue reaches D at 10:04. E is a 3 minute run away: trains at 10:08, 10:10 and 10:12."""

    def parsed(self, **options):
        return network(
            ride("blue", "Blue", TEN, ("X2", 0), ("D2", 4))
            + ride("grey1", "Grey", TEN, ("E1", 8), ("F1", 10))
            + ride("grey2", "Grey", TEN, ("E1", 10), ("F1", 12))
            + ride("grey3", "Grey", TEN, ("E1", 12), ("F1", 14)),
            walks=[WalkingTransfer("D", "E", 180, 900.0)], **options)

    @pytest.mark.parametrize("official, speed, expected", [
        (None, 1, 10),
        (OFFICIAL, 1, 14),  # 2m out, 3m run, 1m30s in: ready at 10:10:30
        (OFFICIAL, 4, 10),  # 30s out, 3m run, 23s in: ready at 10:07:53
    ])
    def test_going_up_and_down_adds_to_the_run(self, official, speed, expected):
        assert arrival(self.parsed(official=official, speed=speed), "X", "F")[1] == expected

    def test_route_splits_the_run_from_the_station_time(self):
        route, _ = arrival(self.parsed(), "X", "F")
        change = route.changes[0]
        assert (change["station"], change["to_station"]) == ("D", "E")
        assert change["run_seconds"] == 180
        assert change["official_seconds"] == 120 + 90
        assert change["available_seconds"] == (12 - 4) * 60 - 180
        assert route.visits[2]["type"] == "walk"
        assert route.visits[2]["arrival"] == "10:09"

    def test_station_reached_on_foot_counts_when_you_leave_by_train(self):
        """Running to the last station isn't enough: the route rides on to the next one."""
        teg = TimeExpandedGraph.from_gtfs(self.parsed())
        route = GreedySolver(teg).solve("X", {"X", "D", "E"}, TEN)
        assert [v["station_id"] for v in route.visits] == ["X", "D", "E", "F"]
        assert route.total_time_seconds == 14 * 60

    def test_cannot_run_through_a_station(self):
        """D to E to G on foot would pass E without a train, so the 10:45 from G is no use."""
        segments = (ride("blue", "Blue", TEN, ("X2", 0), ("D2", 4))
                    + ride("grey", "Grey", TEN, ("E1", 30), ("F1", 32))
                    + ride("gold", "Gold", TEN, ("G1", 45), ("H1", 47)))
        walks = [WalkingTransfer("D", "E", 60, 300.0), WalkingTransfer("E", "G", 60, 300.0)]
        assert arrival(network(segments, walks=walks), "X", "H")[1] is None

    def test_bus_goes_from_street_to_street(self):
        """Up from D (2m), a bus from 10:07 to 10:10, then down to E (1m30s)."""
        bus = TripSegment("bus", "bus", "[bus] DLR", "D", "E", TEN + 7 * 60, TEN + 10 * 60)
        parsed = network(ride("blue", "Blue", TEN, ("X2", 0), ("D2", 4)) + [bus]
                         + ride("grey1", "Grey", TEN, ("E1", 11), ("F1", 13))
                         + ride("grey2", "Grey", TEN, ("E1", 12), ("F1", 14)))
        route, reached = arrival(parsed, "X", "F")
        assert reached == 14
        assert [c["official_seconds"] for c in route.changes] == [120, 90]


PAIRING_SOLVERS = [
    lambda solver, *args: solver.solve_with_pairings(*args),
    lambda solver, *args: solver.solve_randomized(*args[:3], epsilon=0, pairings=args[3]),
]
# K has one train, 3 hours after the start, and is on the list to visit first
K_FIRST = [HardStationPairing("K", "K", "X", "X", 1800, 2, is_prefix=True)]
# The last train round P and Q leaves at 11:30. Waiting at X for the 12:45 to K would miss it.
LOOP_THEN_K = [
    seg for i in range(4)
    for seg in ride(f"loop{i}", "Loop", TEN + i * 1800, ("X1", 0), ("P1", 10), ("Q1", 20), ("X1", 30))
] + ride("k", "K", TEN, ("X1", 165), ("K1", 180))
# The way to K is at D. Staying on the train past D would miss it.
K_HALFWAY = (
    ride("red", "Red", TEN, ("X1", 0), ("A1", 30), ("B1", 60), ("C1", 90), ("D1", 120),
         ("E1", 150), ("F1", 180))
    + ride("k", "K", TEN, ("D1", 165), ("K1", 180), ("D1", 200))
    + ride("late", "Red", TEN, ("D1", 210), ("E1", 240), ("F1", 270))
)


class TestSolvers:
    def test_greedy_visits_everything(self):
        parsed = crossing()
        teg = TimeExpandedGraph.from_gtfs(parsed)
        route = GreedySolver(teg).solve("A", {"A", "X", "D"}, TEN)
        assert route.stations_visited == 3
        assert route.total_time_seconds == 16 * 60

    def test_finds_every_arrival_at_once(self):
        teg = TimeExpandedGraph.from_gtfs(crossing())
        start = teg.get_start_nodes("A", TEN)[0]
        found = teg.earliest_arrivals_from(start, {"X", "B", "D", "nowhere"})
        assert {sid: seconds / 60 for sid, (_, seconds, _) in found.items()} == {
            "X": 5, "B": 9, "D": 16,
        }
        assert all(path[0] == start and path[-1] == node for node, _, path in found.values())

    @pytest.mark.parametrize("solve", PAIRING_SOLVERS)
    @pytest.mark.parametrize("segments, official, order", [
        (LOOP_THEN_K, OFFICIAL, "XPQK"),
        (K_HALFWAY, OFFICIAL, "XABCDKEF"),
        (LOOP_THEN_K, None, "XK"),  # instant changes: as the published routes were found
    ])
    def test_station_with_few_trains_waits_its_turn(self, solve, segments, official, order):
        parsed = network(segments, official=official)
        solver = GreedySolver(TimeExpandedGraph.from_gtfs(parsed))
        route = solve(solver, "X", set(parsed.stations), TEN, K_FIRST)
        assert "".join(dict.fromkeys(v["station_id"] for v in route.visits)) == order

    def test_time_expanded_bound_still_works(self):
        teg = TimeExpandedGraph.from_gtfs(crossing())
        bound = compute_lp_bound_time_expanded(teg, {"A", "X", "D"}, "A", TEN)
        assert bound["status"] == "Optimal"
        assert bound["lp_bound_seconds"] <= 16 * 60

    def test_without_change_times_the_graph_stays_the_same(self):
        """Nodes are (station, time) pairs, as the published routes were found with."""
        teg = TimeExpandedGraph.from_gtfs(crossing(official=None))
        assert all(len(node) == 2 for node in teg.graph)
        assert teg.nodes_at("X") == teg._station_nodes["X"]


def write(folder, name, text):
    (folder / name).write_text("\n".join(line.strip() for line in text.strip().splitlines()))


class TestReadingTimes:
    def test_csv(self, tmp_path):
        write(tmp_path, "times.csv", """
            # Where these come from
            station,from,to,seconds
            X,X1,X2,360
            X,X1,street,200""")
        config = CityConfig("Test", "", "test", 0, change_times=str(tmp_path / "times.csv"),
                            change_speed=2.5)
        times = load_change_times(config, {"X1": "X", "X2": "X"})
        assert times.official("X1", "X2") == 360
        assert times.planned("X1", "X2") == 144
        assert times.planned("X1", STREET) == 80
        assert times.official("X2", "X1") == times.default

    def test_half_seconds_round_up(self):
        assert ChangeTimes({"X1": {"X2": 361}}, speed=2).planned("X1", "X2") == 181

    def test_parser_keeps_the_platforms(self, tmp_path):
        write(tmp_path, "times.csv", """
            from,to,seconds
            S2a,street,90""")
        config = load_config("configs/toy.yaml")
        config.change_times = str(tmp_path / "times.csv")
        parsed = GTFSParser(config).parse(date(2024, 3, 13))
        ride = next(s for s in parsed.segments if s.trip_id == "R1_T01" and s.from_station_id == "S1")
        assert (ride.from_stop_id, ride.to_stop_id) == ("S1", "S2a")
        assert parsed.change_times.official("S2a", STREET) == 90

    def test_pathways(self, tmp_path):
        """Stairs (20s), then a corridor (30s) or a slow lift (90s); the door is on the way."""
        write(tmp_path, "stops.txt", """
            stop_id,location_type,parent_station
            X1,0,X
            X2,0,X
            hall,3,X
            door,2,X""")
        write(tmp_path, "pathways.txt", """
            from_stop_id,to_stop_id,is_bidirectional,traversal_time,length
            X1,hall,1,20,
            hall,X2,0,30,
            hall,X2,0,90,
            X2,hall,0,45,
            hall,door,1,,50""")
        assert from_pathways(tmp_path, {"X1": "X", "X2": "X"}) == {
            "X1": {"X2": 50, STREET: 56},  # 50 m at 5 km/h is 36s
            "X2": {"X1": 65, STREET: 81},
            STREET: {"X1": 56, "X2": 66},
        }

    def test_transfers_between_whole_stations(self, tmp_path):
        """0 means across the platform, which only works for trains going the same way."""
        write(tmp_path, "transfers.txt", """
            from_stop_id,to_stop_id,transfer_type,min_transfer_time
            1,1,2,0
            1,2,2,300
            2,1,2,0
            2,2,2,120""")
        platforms = {"1N": "1", "1S": "1", "2N": "2", "2S": "2"}
        seconds = from_transfers(tmp_path, platforms, turn_back=180, street=100)
        assert seconds["1N"] == {STREET: 100, "1S": 180, "2N": 300, "2S": 300}
        assert seconds["2N"] == {STREET: 100, "2S": 120, "1N": 0, "1S": 180}
        assert seconds[STREET] == dict.fromkeys(platforms, 100)

    def test_speed_must_be_positive(self):
        config = CityConfig("Test", "", "test", 0, change_times="times.csv", change_speed=0)
        with pytest.raises(ValueError, match="change_speed"):
            load_change_times(config, {})

    def test_off_unless_the_config_asks(self):
        assert load_change_times(load_config("configs/toy.yaml"), {}) is None


class TestFetchingLondonTimes:
    def test_reads_a_journey(self, monkeypatch):
        """Down to the platform, change at Green Park, up, along the road and down again."""
        def leg(mode, start, end, minutes):
            return {"mode": {"id": mode}, "interChangeDuration": minutes,
                    "departurePoint": {"individualStopId": start},
                    "arrivalPoint": {"individualStopId": end}}

        planner = fetch.JourneyPlanner(date(2027, 1, 12))
        monkeypatch.setattr(planner, "_get", lambda url: {"journeys": [{"legs": [
            leg("walking", "4900ZZLUHPC1", "9400ZZLUHPC1", "3"),
            leg("tube", "9400ZZLUHPC1", "9400ZZLUGPK4", "6"),
            leg("tube", "9400ZZLUGPK2", "9400ZZLUBNK1", None),
            leg("walking", "9400ZZLUBNK1", "9400ZZLUMMT1", "10"),
            leg("tube", "9400ZZLUMMT1", "9400ZZLUTWH1", None),
            leg("walking", "9400ZZLUTWH1", "4900ZZLUTWH2", "2"),
        ]}]})
        assert planner.times("940GZZLUHPC", "940GZZLUGPK", "940GZZLUTWH", 11 * 3600) == [
            (STREET, "9400ZZLUHPC1", 180),
            ("9400ZZLUBNK1", "9400ZZLUMMT1", 600),
            ("9400ZZLUTWH1", STREET, 120),
            ("9400ZZLUGPK4", "9400ZZLUGPK2", 360),
        ]

    def test_names_platforms_like_the_timetable(self, monkeypatch, tmp_path):
        answers = tmp_path / "answers.jsonl"
        answers.write_text(json.dumps({"from": "p", "to": "q", "found": [
            ["9400ZZNEUGST2", STREET, 300], ["9400ZZNEUGST1", STREET, 240],  # no numbers there
            ["9400ZZLUCSM", "9400ZZLUCSM1", 120],  # from the entrance
            ["9400ZZLUMYB", "9400ZZLUBST8", 540],  # from another station
        ]}))
        monkeypatch.setattr(fetch, "ANSWERS", answers)
        platforms = dict.fromkeys(["9400ZZNEUGST", "9400ZZLUCSM1", "9400ZZLUBST8"], {"Any"})
        trains = SimpleNamespace(lines=platforms, pairs=lambda: [])
        assert fetch.ask(trains, planner=None) == {
            ("9400ZZNEUGST", STREET): 240,
            (STREET, "9400ZZLUCSM1"): 120,
            ("9400ZZLUMYB", "9400ZZLUBST8"): 540,
        }

    def test_fills_the_gaps(self):
        lines = {"R1": {"Red"}, "R2": {"Red"}, "B1": {"Blue"}, "B2": {"Blue"}}
        places = [*lines, STREET]
        wanted = [(p, q) for p in places for q in places if p != q]
        known = {
            ("R1", "R2"): 60, ("R2", "R1"): 90, ("R1", "B1"): 120, ("R2", "B1"): 150,
            ("B1", "R2"): 140, ("R1", STREET): 200,
        }
        assert fetch.fill_gaps(wanted, known, lines) == {
            # The way back
            ("B1", "R1"): 120, (STREET, "R1"): 200,
            # The longest between the same lines
            ("R1", "B2"): 150, ("R2", "B2"): 150, ("B2", "R1"): 140, ("B2", "R2"): 140,
            ("R2", STREET): 200, (STREET, "R2"): 200,
            # Through a red platform
            ("B1", "B2"): 270, ("B2", "B1"): 260, ("B1", STREET): 320, (STREET, "B1"): 320,
            ("B2", STREET): 340, (STREET, "B2"): 350,
        }


class TestChangesCommand:
    def run(self, tmp_path, *options, changes=True):
        route, _ = arrival(crossing(speed=2), "A", "D")
        solved = {"changes": route.changes if changes else [],
                  "solver_params": {"change_speed": 2}}
        (tmp_path / "route.json").write_text(json.dumps(solved))
        result = CliRunner().invoke(cli, ["changes", str(tmp_path / "route.json"), *options])
        assert result.exit_code == 0, result.output
        return result.output

    def test_compares_official_and_yours(self, tmp_path):
        output = self.run(tmp_path)
        for text in ("10:05", "X: Red → Blue", "6m00s", "3m00s", "2.0x",
                     "0 of them at the official speed and 1 at 2x"):
            assert text in output

    def test_tries_another_speed(self, tmp_path):
        assert "0 of them at the official speed and 0 at 1.5x" in self.run(tmp_path, "--speed", "1.5")

    def test_says_when_a_route_has_no_change_times(self, tmp_path):
        assert "without change times" in self.run(tmp_path, changes=False)
