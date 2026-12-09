# CLAUDE.md — agent context for brc-tools

Python **method library** for the Bingham Research Center: station observations
(SynopticPy), NWP data (Herbie), WRF figure engines, terrain and drainage theory, and the
uploader that pushes JSON to BasinWX. Package `brc_tools` (underscore); repo `brc-tools`.

**Scope.** This repo supplies functions; it runs nothing. The BasinWX site is
`ubair-website`. Crontab, cron wrappers, Slurm schedules, env cutover and which product
feeds which page are **`brc-data-ops`** (private): ops asks go to its
`docs/OPS-BACKLOG.md`, not here. The CHPC crons import *this working tree*: keep
`~/gits/brc-tools` on `main` and clean; do feature work in a worktree.

**Keep this file lean.** Invariants and pointers only. No status, PR numbers or "live
since" dates: those rot, and they belong in the status docs below.

## Where state lives — read the one the task needs
| Question | Source |
|---|---|
| What is open in this repo | `WISHLIST-TASKS.md` |
| What is live on BasinWX; ops backlog | brc-data-ops `docs/PRODUCTS.md`, `docs/OPS-BACKLOG.md` |
| What the website asked producers | ubair-website `docs/NWP-PRODUCER-HANDOFF-nov20.md` §0 (on `origin/dev`) |
| Exact file and field names, units, schedules | `DATA_MANIFEST.json` in `~/gits/ubair-website`: `git fetch`, then `git show origin/dev:DATA_MANIFEST.json`; changes in its `docs/MANIFEST-CHANGELOG.md` |
| Is a cron healthy | `~/logs/<job>.log`, `~/logs/basinwx/push_receipts.jsonl`, `curl https://basinwx.{com,dev}/api/health` |
| HRRR/RRFS strategy | `docs/nwp/ROADMAP.md` |
| WRF-input staging | `docs/WRF-STAGING-STATE-PLAYBOOK.md` |
| WRF runs and figures for the study | `../latex-jrl-mjd-mdpiair-2026/verification/figures/archive-inventory.md` |

The pelican2013 study pins a brc-tools SHA: treat `scripts/wrf_figures.py`,
`brc_tools/nwp/wrf_output.py` and `brc_tools/visualize/*` as frozen unless the study asks.

## Repo map
```
brc_tools/  nwp/ (NWPSource, lookups.toml, derived, aviation, GEFS precip, NBM text bulletins,
                 REFS counts, WRF adapters, staging)
            obs/ (ObsSource, scanner, profiles)  hydro/ (USGS, NRCS; token-free)
            download/ (push_data uploader, obs cron script, HRRR helpers)
            api/ (AWC METAR/TAF, FlightAware, FR24, Perplexity, Mistral, soundings, EPA AQS)
            visualize/ (planview, sections, time series; grid.py = brc-wrf seam)
            verify/ radar/ satellite/ terrain/ drainage/ flow/ utils/
scripts/    export entry points (run by brc-data-ops), engines, case studies, *.slurm
docs/       one doc per topic (map below); walkthroughs/ for humans
tests/      pytest
```

## Doc map — load a doc only when its topic is in play
- Index of every doc, for humans: `docs/README.md`. Onboarding: `README.md`, `docs/walkthroughs/`.
- Modules: `docs/API-REFERENCE.md`; external API clients: `docs/API-CLIENTS.md`.
- BasinWX upload contract, payload keys, retries, receipts: `docs/WEBSITE-INTEGRATION.md`. Sibling-repo sync: `docs/CROSS-REPO-SYNC.md`.
- CHPC (brc-tools-specific; infra is in `brc-knowledge`): `docs/CHPC-REFERENCE.md`. Envs and every env var: `docs/ENVIRONMENT-SETUP.md`.
- NWP: `docs/nwp/ROADMAP.md`, `docs/nwp/NWP-SOURCE-MATRIX.md` (Herbie vs direct, per source). Synoptic montage: `docs/FORECAST-FUNNEL.md`.
- Case studies: `docs/CASE-STUDY-GUIDE.md`. A past night from stations, GOES and the sun: `docs/EVENT-DIAGNOSTICS.md`. MODIS: `docs/MODIS-CONTEXT-RENDERER.md`.
- WRF figures, three engines, not interchangeable (which to pick: `docs/SKILLS.md`): `docs/WRF-FIGURE-ENGINE.md` (publication set), `docs/WRF-WINDS.md` (winds, sections, time–height; **SSOT for `w_exag` and section sign conventions: defer, never restate**), `docs/WRF-CONVECTIVE.md` (reflectivity, radar beams, parcels). Before any first sweep: `docs/VISUAL-SUITE-SOP.md`.
- WRF, other: `docs/WRF-TRAJECTORIES.md`, `docs/DEFICIT-REFERENCE.md`; parked draft `docs/WRF-GEFS-NAM-FIELD-MAP.md`.
- Terrain and idealised theory: `docs/TERRAIN-D8.md`, `docs/TERRAIN-THROATS.md`, `docs/DRAINAGE-THEORY.md`, `docs/FLOW-THEORY.md` (closures are assumptions, never measurements).

## Seams — load-bearing; change only with a cross-repo PR
- **`brc_tools.download.push_data`** — `clyfar` and brc-data-ops' Ffion callers import `send_json_to_all(server_addresses, fpath, file_data, api_key)` (first URL primary, the rest mirrors) and `load_config_urls()`; `send_json_to_server(server_address, fpath, file_data, API_KEY)` is the old one-host form, kept. Each POSTs multipart to `{server}/api/upload/{file_data}` with `x-api-key` (32–128 hex, `DATA_UPLOAD_API_KEY`) and `x-client-hostname` (ends `.chpc.utah.edu`). URLs: `BASINWX_API_URLS` → `~/.config/ubair-website/website_urls` → `website_url`.
- **CLIs the crons call** (brc-data-ops wrappers unless noted): every `scripts/export_*.py`, `python -m brc_tools.download.get_road_forecast`, and `brc_tools/download/get_map_obs.py` (a direct crontab line). Their flags (`--upload`, `--server-url`, `--output-dir`, `--airports`, `--max-fxx`, …), file names and exit status are the seam: a wrapper treats non-zero as a failed run.
- **`brc_tools.visualize.grid`** (`plot_grid_field`, `plot_vertical_section`, `terrain_contour_levels`), **`brc_tools.nwp.wrf_staging.verify_manifest`** and the **`scripts/stage_wrf_inputs.py`** CLI — `brc-wrf` imports the first two and shells out to the third.

## Conventions
- **UTC internally**: `datetime.timezone.utc`, never pytz; Mountain time only at display.
- **No path crosses machines.** CHPC and the website's Linodes share no filesystem; the seam is the HTTP URL contract. An absolute path handed to the other server is a bug.
- **Runtime output stays out of the checkout**: big reproducible data → `/scratch/general/vast/$USER/`; caches → `~/.cache/brc-tools/` or a `BRC_TOOLS_*_CACHE` var; temp/locks → `tempfile.gettempdir()`; figures → group6 `brc-tools-output` (`BRC_TOOLS_OUTPUT_DIR`). No user-absolute paths in code.
- **Heavy jobs on Slurm, never notchpeak1**: crons and your session share one 8 GiB / 8-core cgroup and `/tmp` is RAM (a login-node pytest killed a cron run). Ship a `scripts/*.slurm` (account `lawson-np`) that calls the env's python directly.
- **NWP**: code in `brc_tools/nwp/`. Check Herbie before writing a download; record each source's choice in `docs/nwp/NWP-SOURCE-MATRIX.md` (test-enforced). Call `brc_tools.nwp._http.ensure_request_timeouts()` before direct Herbie use. Check a feed against its live `.idx`: an alias must match exactly one message (`tests/test_rrfs_aliases.py`). HRRR/RRFS winds are grid-relative until `derived.rotate_winds_to_earth`; never hard-code a projection.
- **A missing message is not a value.** `NWPSource.fetch` leaves a message that failed as NaN. Where NaN is also an answer (HRRR's "no ceiling"), fetch one forecast hour per call and record what arrived (`nwp/aviation.py`). `latest_init(max_fxx=…)` can hand back a run it did not probe: an exporter that must not send half a run checks `is_published` first.
- **Feeds Herbie does not serve** (NBM station text, AWC JSON) are read directly, by column or by field as the feed defines them, with the choice recorded in the source matrix or `docs/API-CLIENTS.md`. A keyless public API gets a generic User-Agent: no name, no email.
- **Units**: NWP K, Pa, m/s; obs °C, Pa, m/s (per alias: `synoptic_units` in `lookups.toml`). Convert only for display.
- **`brc_tools/nwp/lookups.toml`** is the source of truth for models, regions, waypoints, groups and aliases. Grep it (40 KB); never read it whole or copy it into docs.
- **Figures** state the quantity: `pcolormesh` (never `contourf`), titles lead `WRF`/`OBSERVED`, colour limits in `visualize/style.py`, Helvetica-first. Rules: `docs/VISUAL-SUITE-SOP.md`.
- **Code**: Polars over pandas for new code; American English identifiers; imports stdlib → third-party → local; JSON names from `generate_json_fpath()` → `{prefix}_{YYYYMMDD_HHMM}Z.json`; external calls in try/except that logs and continues, retries only at boundaries.
- **Navigate, don't dredge**: glob or `ls | wc -l` before reading an output tree; never read figure, GRIB or `run_*` directories whole.

## Environments and tests
- `brc-tools-2026` runs the crons and the manuscript pin: never upgrade it in place. `brc-tools-2026-11` (Herbie 2026.10, needed for RRFS) must be **activated** (its pyproj needs `PROJ_DATA`). Both under `~/software/pkg/miniforge3/envs/`. Never bare `python`. Setup and env vars: `docs/ENVIRONMENT-SETUP.md`.
- Tests on a compute node: `srun -A lawson-np -p lawson-np -n 1 -c 4 --mem=16G -t 0:25:00 bash -c 'python -m pytest -q tests/'` (`-n 4` would run it four times).
- Check the editable install from **outside** the checkout (`cd /tmp && python -c "import brc_tools, brc_tools.visualize.grid"`): inside it, a missing install still passes.
- Keys: `DATA_UPLOAD_API_KEY` for uploads; the Synoptic token is in `~/.config/SynopticPy/config.toml` on CHPC; `api/` clients use `brc_tools.api._auth.load_api_key(VAR)`.

## Agent mechanics on CHPC
- **Worktrees**: `git worktree add ~/gits/brc-tools-wt/<name> -b <branch> --no-track origin/main` (sandbox off). Both envs' editable install points at the cron tree, so in a worktree run tests and scripts alike with `PYTHONPATH=$PWD`, or they import the cron tree's code. Removal can stop at "Directory not empty": `rm -rf` it, then `git worktree prune`.
- **Sandbox off for**: `crontab -l`, every Slurm command, `git worktree`, pulls that touch `.claude/skills`, writes to sibling repos. `lawson-group6` is read-only from the login node: write figures from a DTN or compute node.
- **The crontab is the truth** (notchpeak1; copy in brc-data-ops `crontab/`). It runs in Mountain time (no `CRON_TZ`). Edits need JRL's OK per change and a backup. Pull the cron tree only with JRL's OK and never at :45–:59.
- **Rehearse an exporter without uploading** on a compute node: omit `--upload`, `--output-dir /scratch/general/vast/$USER/…`, diff against the cron's copy in `~/.cache/brc-tools/basinwx/`, and validate against the manifest's schema for that product (a `sameAs` product borrows another's). A compute node cannot read the login node's `/tmp`: keep helper scripts on scratch too.
- **An upload from an agent session is JRL's call, per send**: ask, and never work around a declined one. Never to `.com` from a worktree.
- **A website field or file name is the manifest's**: read it before adding or renaming one.
- **`gh`**: `gh issue view N` and `gh pr edit` die on a Projects-classic error; use `--json title,body,comments` or `gh api -X PATCH …/pulls/N -F body=@file`. `gh pr merge` needs `--admin` (JRL's call). Write "Close #N" in a PR body only when meant.
- **NOAA buckets** list over HTTPS (`https://<bucket>.s3.amazonaws.com/?list-type=2&prefix=…`): read one `.idx`, byte-range one message, never a whole file.

## Related repos
- `ubair-website` — BasinWX site and upload receiver; owns its deploys and Synoptic token. `basinwx.com` runs `ops`, `basinwx.dev` runs `dev`.
- `brc-data-ops` — crontab, wrappers, Slurm jobs, ops backlog (private).
- `clyfar` — ozone forecast, seasonal (about Nov–Mar), maintenance-frozen; imports `push_data`.
- `brc-ffion`, `brc-rhiannon` — LLM forecast text (prompts, bundles, validation); no cron or uploads of their own: brc-data-ops calls them and sends with `push_data`.
- `brc-wrf` — WRF runs; consumes the staging manifests and `visualize.grid`.
- `latex-jrl-mjd-mdpiair-2026` — pelican2013 study and manuscript; owns the case TOMLs and run/figure inventory. Its predecessor `wrf-nudge-ozone-air2026` is frozen: do not use.
- `brc-knowledge` — canonical CHPC infra and validated Slurm scripts (referenced, not imported).
- `preprint-clyfar-v0p9` — LaTeX manuscript.

PRs need review from @johnrobertlawson (`.github/CODEOWNERS`). Personal preferences go in
`CLAUDE.local.md` (gitignored).
