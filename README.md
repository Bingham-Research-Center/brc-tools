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

## What is for what

Across the repos (the label says what kind of repo it is):

| Repo | Kind | For |
|---|---|---|
| **brc-tools** (this one) | **source**: methods library | fetching, processing, payload builders, the upload client, figure engines. It schedules nothing |
| [`brc-data-ops`](https://github.com/Bingham-Research-Center/brc-data-ops) (private) | **ops** | the crontab, cron wrappers, Slurm jobs and run books: when and where the code here runs |
| [`ubair-website`](https://github.com/Bingham-Research-Center/ubair-website) | **site** | BasinWX and its `DATA_MANIFEST.json`, the contract every uploaded file keeps |
| [`clyfar`](https://github.com/Bingham-Research-Center/clyfar) | **source**: ozone model (frozen) | the ozone forecast; imports `brc_tools.download.push_data` |
| [`brc-wrf`](https://github.com/Bingham-Research-Center/brc-wrf) | **source**: WRF runs | consumes the staging sidecars; imports `brc_tools.visualize.grid` |
| [`latex-jrl-mjd-mdpiair-2026`](https://github.com/Bingham-Research-Center/latex-jrl-mjd-mdpiair-2026) | **study** | the pelican2013 manuscript; owns its case TOMLs and figure inventory |
| [`brc-knowledge`](https://github.com/Bingham-Research-Center/brc-knowledge) (private) | **reference** | CHPC facts and validated Slurm templates |

Inside this repo:

| Path | Kind | For |
|---|---|---|
| [`brc_tools/`](brc_tools/) | **library** | the importable package; module by module in [`docs/API-REFERENCE.md`](docs/API-REFERENCE.md) |
| `scripts/export_*.py` | **entry points run by ops** | the BasinWX exporters. The `brc-data-ops` crons call them, so their command lines are a seam |
| [`scripts/`](scripts/) (the rest) | **entry points run by hand** | case studies, figure engines, WRF staging, fetchers; each `*.slurm` beside one is its CHPC job |
| [`tests/`](tests/) | **tests** | pytest; run suites on a compute node ([`docs/CHPC-REFERENCE.md`](docs/CHPC-REFERENCE.md)) |
| [`docs/`](docs/) | **docs** | one doc per topic, indexed in [`docs/README.md`](docs/README.md) |
| [`data/schema/`](data/schema/) | **fixtures** | committed schema and one sample file. Runtime data never goes here |

A change to *what* a product contains is a PR here. *When or where* it runs is a PR in
`brc-data-ops`. A new file or field starts in the website's manifest.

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
on `main` and clean; feature work happens in a worktree. The crons themselves are in
`brc-data-ops` (table above). Besides `scripts/export_*.py` they run
`python -m brc_tools.download.get_road_forecast`, and the observation job
(`brc_tools/download/get_map_obs.py`) is still a direct crontab line.

Uploads go through `brc_tools/download/push_data.py` (fan-out to several hosts, retries,
receipts). `send_json_to_server` keeps its original signature because the `clyfar` repo
imports it; new code uses `send_json_to_all`. Contract: [`docs/WEBSITE-INTEGRATION.md`](docs/WEBSITE-INTEGRATION.md).
CHPC specifics: [`docs/CHPC-REFERENCE.md`](docs/CHPC-REFERENCE.md).

**Logs.** The cron jobs that run this code append to `~/logs/*.log` on notchpeak1. Once a
week `brc-data-ops` sets each log aside as `<name>.log-YYYYMMDD`, gzips it a week later and
keeps 26 weeks, so the current file holds at most a week. Search older runs with
`zgrep -h <text> ~/logs/<name>.log*`. How it works:
[brc-data-ops README, "Logs"](https://github.com/Bingham-Research-Center/brc-data-ops#logs).

**Keep runtime output out of the checkout.** Large reproducible data →
`/scratch/general/vast/$USER/…`; per-user caches → `~/.cache/brc-tools/…` (or a
`BRC_TOOLS_*_CACHE` variable); temp and lock files → `tempfile.gettempdir()`. Never
hard-code a user's home path. Only committed fixtures, schemas and docs live in the repo.

## Authors

John Lawson and Michael Davies, Bingham Research Center, 2025
