# Changing trains

Getting from one platform to another takes time, and so does getting to the street. CovTSP reads those times from official sources, and you say how much faster than them you are.

## Settings

In a city's config:

```yaml
change_times: data/change_times/london.csv  # null = changing trains takes no time
change_speed: 2.0                           # 1 = the official pace, 2 = half the time
```

Or for one run:

```bash
python cli.py solve --config configs/london.yaml --change-speed 3 --output results/london.json
python cli.py solve --config configs/london.yaml --instant-changes
```

To see every change in a solved route next to its official time, and which ones you would make at another speed:

```bash
python cli.py changes results/london.json
python cli.py changes results/london.json --speed 3
```

## Where the times come from

| City | Source | What it says |
|---|---|---|
| London | TfL's Journey Planner, saved in `data/change_times/london.csv` by `scripts/fetch_london_change_times.py` | Whole minutes for 1,200 pairs of platforms, and for the way in and out of 630. TfL gave no time for 1 in 6: those are taken from the way back or from similar changes at the same station, and marked as estimated |
| Berlin | `pathways.txt` in the feed | Seconds for each corridor, staircase, escalator and lift. CovTSP adds up the quickest way |
| New York | `transfers.txt` in the feed | 3 minutes for nearly every change. It says nothing about the street, so CovTSP takes 2 minutes |

Where a source has no time at all, CovTSP takes 3 minutes.

## How much faster can you go?

TfL plans for a slow walk. For 25 of these changes Google Maps gives a walking time too, and together those take less than half as long as TfL's. So London's default speed is 2, which is a normal walk. Berlin's feed already assumes a normal walk (5 km/h), so its default is 1. New York's times are too rough to compare, so its default is 1 as well.

If you jog between platforms, try 3 in London.

## What the solver does with them

- Staying on a train, or taking the next one from the same platform, costs nothing.
- Changing platform takes the official time divided by your speed.
- Running to another station takes the way out, the run, and the way in.
- A station you run to counts once you leave it by train. [Guinness's rules](https://bart.gov/sites/default/files/2024-07/GuinnessWorldRecord_applicationguidelines_BART.pdf) for these records ask for a train that stops there.

Routes found before this, including the published 16h45m, changed trains in no time. `--instant-changes` still does that, or `config.change_times = None` in a script.

## Credits

Powered by TfL Open Data. Contains OS data © Crown copyright and database rights 2016 and Geomni UK Map data © and database rights 2019.
