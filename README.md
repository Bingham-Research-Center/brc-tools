# `brc-tools` — Bingham Research Center Python tools

Shared Python utilities for atmospheric work at the Bingham Research Center: station
observations (SynopticPy), NWP model data (Herbie: HRRR, RRFS, GEFS, GFS), WRF figure
engines, terrain and cold-air-drainage theory, and the uploader that pushes JSON to the
[BasinWX](https://www.basinwx.com) website.

Package name: `brc_tools` (underscore). Repo name: `brc-tools` (hyphen).

**Mental model:** fetch weather data (station observations + model forecasts) → tidy it
into a common shape → ship small JSON files to the website that draws the Uinta Basin's
air-quality and weather pages. Almost everything in the package hangs off that one flow.

## Where to start

| You are… | Read |
|---|---|
| New here, not a meteorologist | [`docs/walkthroughs/`](docs/walkthroughs/) — one short copy-paste page per tool, plus a glossary |
| Looking for a function | [`docs/API-REFERENCE.md`](docs/API-REFERENCE.md) |
| Writing a case study | [`docs/CASE-STUDY-GUIDE.md`](docs/CASE-STUDY-GUIDE.md) |
| Making WRF figures | [`docs/SKILLS.md`](docs/SKILLS.md) — three engines, which to pick, example prompts |
| Sending data to BasinWX | [`docs/WEBSITE-INTEGRATION.md`](docs/WEBSITE-INTEGRATION.md) |
| Anything else | [`docs/README.md`](docs/README.md) — every doc, by topic |
| An AI agent | [`CLAUDE.md`](CLAUDE.md) |

Open work: [`WISHLIST-TASKS.md`](WISHLIST-TASKS.md).

## Installation

```bash
pip install -e .          # core deps
pip install -e ".[dev]"   # + pytest, ruff, mypy, jupyter
```

Conda/mamba (recommended on CHPC — curated, bundles the GRIB/cartopy stack):
```bash
mamba env create -f environment.yml   # env "brc-tools-2026"; then: pip install -e . --no-deps
```
On CHPC two envs already exist; which runs what, and every environment variable:
[`docs/ENVIRONMENT-SETUP.md`](docs/ENVIRONMENT-SETUP.md).

## Quick usage

```python
from brc_tools.nwp import NWPSource
from brc_tools.nwp.derived import add_wind_fields
from brc_tools.visualize.planview import plot_planview_evolution

src = NWPSource("hrrr")
ds = src.fetch(init_time="2025-02-22 12Z", forecast_hours=range(0, 13),
               variables=["temp_2m", "wind_u_10m", "wind_v_10m", "mslp"],
               region="uinta_basin")
ds = add_wind_fields(ds)
fig = plot_planview_evolution(ds, "wind_speed_10m", cmap="YlOrRd")
```

See `scripts/` for full case-study examples.

## Operations (skip on day one)

On CHPC, the checkout `~/gits/brc-tools` is the code the BasinWX crons run, so it stays
on `main` and clean; feature work happens in a worktree. **The crontab, cron wrappers and
schedules live in the private [`brc-data-ops`](https://github.com/Bingham-Research-Center/brc-data-ops)
repo.** Its wrappers run the export entry points in `scripts/` (`export_hrrr_*.py`) and
`python -m brc_tools.download.get_road_forecast`, so those command lines are a cross-repo seam.
The observation job (`brc_tools/download/get_map_obs.py`) is still a direct crontab line.

Uploads go through `brc_tools/download/push_data.py` (fan-out to several hosts, retries,
receipts). `send_json_to_server` keeps its original signature because the `clyfar` repo
imports it; new code uses `send_json_to_all`. Contract: [`docs/WEBSITE-INTEGRATION.md`](docs/WEBSITE-INTEGRATION.md).
CHPC specifics: [`docs/CHPC-REFERENCE.md`](docs/CHPC-REFERENCE.md).

**Keep runtime output out of the checkout.** Large reproducible data →
`/scratch/general/vast/$USER/…`; per-user caches → `~/.cache/brc-tools/…` (or a
`BRC_TOOLS_*_CACHE` variable); temp and lock files → `tempfile.gettempdir()`. Never
hard-code a user's home path. Only committed fixtures, schemas and docs live in the repo.

## Authors

John Lawson and Michael Davies, Bingham Research Center, 2025
