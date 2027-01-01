"""CLI entry point for the Open Transit Optimizer."""

from dotenv import load_dotenv
load_dotenv()

import json
import math
from datetime import date, datetime
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from src.config import load_config
from src.gtfs.download import download_gtfs
from src.gtfs.parser import GTFSParser
from src.backtest import backtest
from src.best_day import compute_best_days

console = Console()


@click.group()
def cli():
    """Open Transit Optimizer — Covering TSP solver for transit networks."""
    pass


@cli.command()
@click.option("--config", "-c", required=True, help="Path to city config YAML")
@click.option("--force", is_flag=True, help="Re-download even if data exists")
def download(config, force):
    """Download GTFS data for a city."""
    cfg = load_config(config)
    download_gtfs(cfg.gtfs_url, cfg.data_dir, force=force)


@cli.command()
@click.option("--config", "-c", required=True, help="Path to city config YAML")
@click.option("--date", "-d", "target_date", required=True, help="Target date (YYYY-MM-DD)")
@click.option("--output", "-o", default=None, help="Output JSON path")
@click.option("--lookahead", default=3, help="Greedy solver lookahead depth")
@click.option("--iterations", default=500, help="Local search iterations")
@click.option("--teg-lp", is_flag=True, help="Also compute time-expanded LP bound")
@click.option("--solver", default="greedy", type=click.Choice(["greedy", "segment", "static", "sweep"]), help="Solver type (sweep = fast NN from every station)")
@click.option("--run-mode", is_flag=True, help="Use running speed for transfers (overrides config)")
@click.option("--run-speed", default=None, type=float, help="Running speed in km/h (overrides config)")
@click.option("--change-speed", default=None, type=click.FloatRange(min=0, min_open=True), help="How many times faster than the official times you change trains (overrides config)")
@click.option("--instant-changes", is_flag=True, help="Let changing trains take no time")
def solve(config, target_date, output, lookahead, iterations, teg_lp, solver, run_mode, run_speed, change_speed, instant_changes):
    """Run the full solver on a city's GTFS data for a given date."""
    cfg = load_config(config)

    if run_mode:
        cfg.movement_mode = "run"
    if run_speed is not None:
        cfg.running_speed_kmh = run_speed
        cfg.movement_mode = "run"
    if change_speed is not None:
        cfg.change_speed = change_speed
    if instant_changes:
        cfg.change_times = None

    try:
        dt = datetime.strptime(target_date, "%Y-%m-%d").date()
    except ValueError:
        console.print(f"[red]Invalid date format: {target_date}. Use YYYY-MM-DD.[/red]")
        return

    if output is None:
        output = f"results/{cfg.gtfs_path}_{target_date}.json"

    results = backtest(
        cfg, dt,
        output_path=output,
        lookahead=lookahead,
        local_search_iterations=iterations,
        compute_teg_lp=teg_lp,
        solver_type=solver,
    )

    if "error" in results:
        console.print(f"[red]Error: {results['error']}[/red]")


def _minutes(seconds: int) -> str:
    return f"{seconds // 60}m{seconds % 60:02d}s"


def _short(station: str) -> str:
    return station.removesuffix(" Underground Station").removesuffix(" (Berlin)")


@cli.command()
@click.argument("route", type=click.Path(exists=True, dir_okay=False))
@click.option("--speed", default=None, type=click.FloatRange(min=0, min_open=True), help="Try another speed: 1 is the official pace, 2 is twice as fast")
def changes(route, speed):
    """Compare each change in a solved ROUTE (a JSON file from solve) with its official time."""
    with open(route) as f:
        solved = json.load(f)
    rows = solved.get("changes")
    if not rows:
        console.print("[yellow]This route was solved without change times.[/yellow]")
        return
    planned = solved["solver_params"]["change_speed"]
    speed = speed or planned

    table = Table(title=f"Changing trains at {speed:g}x the official speed")
    table.add_column("Time")
    table.add_column("Change")
    for column in ("Official", f"At {speed:g}x", "You have", "Speed needed"):
        table.add_column(column, justify="right")

    made = {1.0: 0, speed: 0}
    for row in rows:
        official, available = row["official_seconds"], row["available_seconds"]
        for s in made:
            made[s] += math.ceil(official / s) <= available
        yours = math.ceil(official / speed)
        where = _short(row["station"])
        if row["to_station"] != row["station"]:
            where += f" → {_short(row['to_station'])}"
        table.add_row(
            row["arrival"], f"{where}: {row['from_line']} → {row['to_line']}",
            _minutes(official), _minutes(yours), _minutes(available),
            f"{official / available:.1f}x" if available > 0 else "never",
            style="" if yours <= available else "red",
        )
    console.print(table)
    console.print(f"{len(rows)} changes. You make {made[1.0]} of them at the official speed"
                  + (f" and {made[speed]} at {speed:g}x." if speed != 1 else "."))


@cli.command()
@click.option("--config", "-c", required=True, help="Path to city config YAML")
def validate(config):
    """Validate that GTFS data parses correctly."""
    cfg = load_config(config)

    if not cfg.data_dir.exists():
        console.print(f"[red]GTFS data not found at {cfg.data_dir}[/red]")
        console.print("Run 'download' first.")
        return

    console.print(f"[bold]Validating GTFS data for {cfg.city_name}...[/bold]")

    parser = GTFSParser(cfg)
    try:
        parsed = parser.parse()
    except Exception as e:
        console.print(f"[red]Parse error: {e}[/red]")
        return

    table = Table(title="GTFS Validation")
    table.add_column("Metric", style="bold")
    table.add_column("Value")
    table.add_row("Stations", str(len(parsed.stations)))
    table.add_row("Trip segments", str(len(parsed.segments)))
    table.add_row("Walking transfers", str(len(parsed.walking_transfers)))
    table.add_row("Required stations", str(len(parsed.required_station_ids)))
    table.add_row("Expected stations", str(cfg.station_count))

    missing = cfg.station_count - len(parsed.required_station_ids)
    if missing > 0:
        table.add_row("Missing stations", f"[yellow]{missing}[/yellow]")
    else:
        table.add_row("Coverage", "[green]Complete[/green]")

    console.print(table)


@cli.command()
@click.option("--config", "-c", required=True, help="Path to city config YAML")
def info(config):
    """Show information about a city's configuration and data."""
    cfg = load_config(config)

    table = Table(title=f"{cfg.city_name} Configuration")
    table.add_column("Setting", style="bold")
    table.add_column("Value")
    table.add_row("City", cfg.city_name)
    table.add_row("GTFS path", str(cfg.data_dir))
    table.add_row("GTFS URL", cfg.gtfs_url or "(local only)")
    table.add_row("Expected stations", str(cfg.station_count))
    table.add_row("Route type filter", str(cfg.route_type_filter))
    table.add_row("Walking speed", f"{cfg.walking_speed_kmh} km/h")
    table.add_row("Running speed", f"{cfg.running_speed_kmh} km/h")
    table.add_row("Movement mode", cfg.movement_mode)
    table.add_row("Effective speed", f"{cfg.effective_speed_kmh} km/h")
    table.add_row("Max transfer distance", f"{cfg.max_walk_distance_m} m")
    table.add_row("Change times", cfg.change_times or "(instant)")
    if cfg.change_times:
        table.add_row("Change speed", f"{cfg.change_speed:g}x the official speed")
    table.add_row("Start station", cfg.start_station or "(auto)")
    table.add_row("Time window", f"{cfg.time_window.start} - {cfg.time_window.end}")
    table.add_row("Data exists", str(cfg.data_dir.exists()))

    console.print(table)


@cli.command("best-day")
@click.option("--config", "-c", required=True, help="Path to city config YAML")
@click.option("--days", default=14, help="Number of days ahead to analyze")
@click.option("--output", "-o", default=None, help="Output JSON path (default: web/best-day-{city}.json)")
def best_day(config, days, output):
    """Analyze upcoming dates and recommend the best day for a transit challenge."""
    cfg = load_config(config)
    city_slug = cfg.gtfs_path  # london, nyc, berlin

    if not cfg.data_dir.exists():
        console.print(f"[red]GTFS data not found at {cfg.data_dir}[/red]")
        console.print("Run 'download' first.")
        return

    console.print(f"[bold]Analyzing best days for {cfg.city_name}...[/bold]")

    result = compute_best_days(cfg, city_slug, days_ahead=days)

    if output is None:
        output = f"web/best-day-{city_slug}.json"

    Path(output).parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w") as f:
        json.dump(result, f, indent=2)

    console.print(f"\n[green]Written to {output}[/green]")

    # Display top recommendations
    table = Table(title=f"Best Days — {cfg.city_name}")
    table.add_column("Rank", style="bold", width=4)
    table.add_column("Date")
    table.add_column("Day")
    table.add_column("Score", justify="right")
    table.add_column("Service", justify="right")
    table.add_column("Weather", justify="right")
    table.add_column("Disruptions", justify="right")

    for i, day in enumerate(result["days"][:7]):
        style = "bold green" if i == 0 else ""
        table.add_row(
            str(i + 1),
            day["date"],
            day["day_of_week"],
            f"{day['overall_score']:.1f}",
            f"{day['service']['score']:.0f}",
            f"{day['weather']['score']:.0f}",
            f"{day['disruptions']['score']:.0f}",
            style=style,
        )

    console.print(table)
    console.print(f"\n[dim]{result['days'][0]['recommendation']}[/dim]")


if __name__ == "__main__":
    cli()
