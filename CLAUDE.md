# CLAUDE.md — Agent context for brc-tools

Shared Python utilities for the Bingham Research Center. Pulls weather
observations (SynopticPy) and NWP model data (Herbie) on CHPC; pushes
JSON to the BasinWX website. Package: **`brc_tools`** (underscore).
Repo: **`brc-tools`** (hyphen).

**Scope — this is the method library, not an operations repo.** brc-tools
supplies the functions other repos call; the BasinWX site lives in
`ubair-website`, the pelican2013 study in `latex-jrl-mjd-mdpiair-2026`. The
CHPC crons import this working tree directly — a deployment coupling to keep
clean (stay on `main`, never dirty; feature work in a worktree), not ownership.
The **`brc-data-ops`** repo (private, created 2026-11-21) drives the 24/7
cycles: its `cron/` wrappers `cd` into this tree and run our export entry points,
so their CLIs are a seam. Generic download/processing changes land here; anything
ops-specific (cron timing, env cutover, which product feeds which page, site
contract) goes to **brc-data-ops** (`docs/OPS-BACKLOG.md` there), not here.

## Current focus
- **pelican2013 manuscript support**: the study (`latex-jrl-mjd-mdpiair-2026`) pins an exact brc-tools SHA — treat `wrf_figures.py`/`wrf_output.py`/`visualize/*` as frozen unless the study repo asks.
- HRRR/RRFS → BasinWX ingest: four HRRR crons live, all hourly (wrappers in `brc-data-ops`), **nothing RRFS is exported**; RRFS v1 is fetchable (`NWPSource("rrfs")`). The waypoint exporter's `--route`/`--extra-points` (P31) and `--max-fxx 48 --file-prefix` (P13) are built but unscheduled: the website reads them first (brc-data-ops O17–O18). Status: `docs/nwp/ROADMAP.md`.
- Case-study pipeline (natural language → script → figures): `docs/CASE-STUDY-GUIDE.md`.
- **WRF-input staging**: GRIB → scratch manifests/contracts for `brc-wrf`. Status, division of labour, cold-start SSOT: `docs/WRF-STAGING-STATE-PLAYBOOK.md`.
- Next up: P26 (`frame: "earth"` on the surface wind entries; the manifest declares it since 2.5.0); the GEFS weather method for a job outside Clyfar's (P4/P32, brc-data-ops O12; scheduled pushes are ops, `clyfar` and this repo supply the code); `subh` accumulations (no alias yet). Backlog: `WISHLIST-TASKS.md`; ops work goes to brc-data-ops.

## Repo map
```
brc_tools/        installable package
  nwp/            NWPSource (Herbie), lookups.toml, staging/alignment/derived, WRF adapters + diagnostics — module-by-module: docs/API-REFERENCE.md
  obs/            ObsSource (SynopticPy wrapper), scanner (event detection), profiles (stations as theta-height profiles, drainage metrics) — docs/EVENT-DIAGNOSTICS.md
  hydro/          token-free USGS Water Data (OGC API) and NRCS AWDB clients, cache-first — docs/API-REFERENCE.md
  verify/         deterministic metrics (paired_scores, RMSE/bias/MAE)
  visualize/      planview/timeseries panels; grid.py (brc-wrf seam); figure/curtain/tracer/time-height modules — docs/API-REFERENCE.md
  download/       Synoptic obs script, push_data uploader, HRRR helpers
  api/            external API clients: FlightAware, FR24, Perplexity, Mistral (shared _auth); soundings (IGRA2/Wyoming RAOB) + aqs (EPA AQS bulk), both auth-free
  radar/          observed radar (not NWP): iem.py (Level-III via Iowa State RIDGE — the route that works for historical cases), nexrad.py (Level-II via MetPy), 4/3-Earth beam geometry
  satellite/      MODIS context imagery (NASA CMR timing + GIBS corrected reflectance, cached, provenance sidecars); goes.py: GOES ABI L2 over HTTPS with parallax
  utils/          lookups, small helpers, solar (sun times; nights that are one night long)
  terrain/        D8 catchments, basin floors, perpendicular gate lines on USGS 3DEP; sills, throats, model-grid terrain (optional extra `terrain`, env terrain-2026) — docs/TERRAIN-D8.md, docs/TERRAIN-THROATS.md
  drainage/       idealised cold-air drainage theory on that geometry (cooling, slope flow, throat hydraulics, basin cascade; numpy only) — docs/DRAINAGE-THEORY.md
  flow/           idealised stratified flow over that geometry (linear mountain waves on a DEM, layered lee waves, layer hydraulics, pool seiches and soft-boundary response) — docs/FLOW-THEORY.md
scripts/          export entry points (run by the brc-data-ops crons) + case studies
docs/             canonical project docs (see Doc map below)
  walkthroughs/   plain-language per-tool guides + glossary
tests/            pytest suite
figures/          generated output (gitignored)
```

## Doc map (single source of truth per topic — load a doc only when its topic is in play)
- `README.md` / `docs/walkthroughs/` — human onboarding + per-tool guides & glossary (new-hire entry)
- `docs/README.md` — index of `docs/` (mirrors this map)
- `docs/API-REFERENCE.md` / `docs/API-CLIENTS.md` — module reference / external API-client helpers
- `docs/CASE-STUDY-GUIDE.md` — how to write a case-study script
- `docs/CHPC-REFERENCE.md` — CHPC account, partitions, salloc, a copy of the cron lines (the crontab itself is brc-data-ops'), Synoptic-token rotation surface
- `docs/WEBSITE-INTEGRATION.md` — BasinWX upload contract (endpoint, auth, dataTypes, schemas, fan-out, retries and receipts)
- `docs/ENVIRONMENT-SETUP.md` — conda/venv setup · `docs/CROSS-REPO-SYNC.md` — sibling-repo sync protocol
- `docs/MODIS-CONTEXT-RENDERER.md` — portable NASA CMR/GIBS MODIS timing, rendering, cache, and provenance workflow
- `docs/nwp/ROADMAP.md` — HRRR/RRFS strategy · `docs/nwp/NWP-SOURCE-MATRIX.md` — per-source download matrix, Herbie versions, what each upgrade bought
- ops (crontab copy, cron wrappers, env cutover, RRFS rollout, ops backlog) — the `brc-data-ops` repo, not here; the 2026-11-20 hand-off moved there as `docs/HANDOFF-FROM-BRC-TOOLS-2026-11-20.md`
- `docs/WRF-STAGING-STATE-PLAYBOOK.md` — **WRF-staging cold-start SSOT**, summary + full detail in one doc; two-stream draft `docs/WRF-GEFS-NAM-FIELD-MAP.md` (parked)
- `docs/WRF-FIGURE-ENGINE.md` — dataset-agnostic figure engine (`scripts/wrf_figures.py --config <case.toml>`); per-case TOMLs + run/figure inventory live in the study repo owning the case (all three engines)
- `docs/WRF-WINDS.md` — winds engine (`scripts/wrf_winds.py`; `/wrf-basin-winds` skill): five `--figure` families + the tslist time–height engine `scripts/wrf_timeheight.py`. **SSOT for `w_exag` and section fill/sign conventions — defer to it, never restate.**
- `docs/WRF-CONVECTIVE.md` — convective engine (`scripts/wrf_convective.py`; `/wrf-convective` skill), third engine distinct from both above: reflectivity on a real WSR-88D's beam surfaces beside the observed IEM Level-III scan, `meso` family, MetPy parcel/shear products
- `docs/TERRAIN-D8.md` — `brc_tools.terrain`: D8 routing, floors/rims/cuts, gate rules, validation; runs in `terrain-2026` via `scripts/terrain_pipeline.slurm`
- `docs/TERRAIN-THROATS.md` — the rest of `brc_tools.terrain`: closed depressions, `sill_between`, minimum-cut throats, reach sections, `geo_em` on a `Grid` (and the geogrid seam cell: `LANDMASK` must be 0 or 1), slope limiting, river carving, matching catchments across grids, `[sinks.*]`
- `docs/DRAINAGE-THEORY.md` — `brc_tools.drainage`: what each closure assumes (surface energy balance, Prandtl, layer drag balance, reduced-gravity hydraulics, the basin cascade); arithmetic on assumptions, never a measurement
- `docs/FLOW-THEORY.md` — `brc_tools.flow`: linear and layered mountain waves, one-layer hydraulics, trapped-wave criteria, pool seiches and the soft-boundary pool; what each closure assumes
- `docs/EVENT-DIAGNOSTICS.md` — `obs.profiles`, `satellite.goes`, `utils.solar`: a past night from stations, GOES LST and the sun
- `docs/WRF-TRAJECTORIES.md` — `nwp.wrf_trajectories`: offline back/forward trajectories in model-index space
- `docs/DEFICIT-REFERENCE.md` — the sunset-profile datum for heat-deficit budgets (`nwp.wrf_deficit_reference`), the two-datum error bar and the `theta_ref_*.json` sidecar consumed by brc-voxel-viz
- `docs/FORECAST-FUNNEL.md` — "forecast funnel" synoptic montage (`scripts/forecast_funnel.py`; `/basin-forecast-funnel` skill); the source auto-picks by init date: NAM to 2026-11-03, GFS 0.25° after
- `docs/VISUAL-SUITE-SOP.md` — **how to produce a suite of WRF visuals, and the ways it goes wrong**; engine-agnostic procedure + known failure modes. Read before a first sweep on a new case.
- `WISHLIST-TASKS.md` — prioritised backlog

When editing a topic, edit its canonical doc above; do not duplicate into CLAUDE.md.

## Key data-flow anchor (load-bearing — verify before changing)
`brc_tools.download.push_data.send_json_to_server(server_address, fpath, file_data, API_KEY)`
POSTs `multipart/form-data` to `{server_address}/api/upload/{file_data}`
with headers `x-api-key` (32–128-char hex from `DATA_UPLOAD_API_KEY`) and
`x-client-hostname` (must end `.chpc.utah.edu`). Server URL resolves
`BASINWX_API_URLS` (env, comma-sep for fan-out) → `~/.config/ubair-website/website_urls`
→ `website_url` (legacy). Health: `/api/health`.
Transient failures are retried (`docs/WEBSITE-INTEGRATION.md`, "Retries and receipts").
**`clyfar` imports this function** — do not change its signature without
a cross-repo PR. Deployment: `brc-data-ops` (crontab, wrappers); its wrappers run
`scripts/export_hrrr_*.py` and `-m brc_tools.download.get_road_forecast`, a seam too.

A second cross-repo seam: `brc_tools.visualize.grid` (`plot_grid_field`,
`plot_vertical_section`, `terrain_contour_levels`) is imported by `brc-wrf`'s
`wrf_quicklook.py` — signatures load-bearing. That script also shells out to
`scripts/stage_wrf_inputs.py` to verify a manifest, so its CLI is part of the seam too. The publication figure engine built on it (`wrf_figures.py` over
`wrf_output.py` + `visualize/*`) is documented in `docs/WRF-FIGURE-ENGINE.md` (Doc map).

## Conventions
- **UTC internally, always.** `datetime.timezone.utc`, never pytz. (Servers sit in different local zones — UTC is the portable invariant; convert to Mountain only at display.)
- **No path crosses machines.** CHPC and the website hub (Linode/Akamai) share **no filesystem**; `/uufs`, `/scratch`, `~` are CHPC-local. The cross-machine seam is the **HTTP URL contract** (`BASINWX_API_URLS` / `~/.config/ubair-website/website_url`), never a shared path; in-repo references use **relative** paths. **Cold-start check:** an absolute path handed to the *other* server is a bug.
- **Runtime outputs stay out of the repo checkout.** Route generated JSON, caches, GRIB, logs, temp/lock files **outside** `~/gits/brc-tools/`: `/scratch/general/vast/$USER/...` (large reproducible data), `~/.cache/brc-tools/...` or env-driven (per-user caches), `tempfile.gettempdir()` (temp/locks). No repo-local runtime defaults (`~/gits/brc-tools/data/...`) or user-absolute examples (`/uufs/.../u0737349/...`) unless it's an intentional committed fixture/schema.
- **Polars** preferred over pandas for new code.
- **American English** in code identifiers (British prose is fine).
- **Imports**: stdlib → third-party → local.
- **JSON filenames**: `generate_json_fpath()` → `{prefix}_{YYYYMMDD_HHMM}Z.json`.
- **API calls**: wrap in try/except; log and continue; retry with backoff at boundaries only.
- **NWP code** lives in `brc_tools/nwp/`, not `brc_tools/download/`.
- **Heavy jobs run on SLURM, not login nodes.** On notchpeak1 every cron and your own session share one **8 GiB / 8-core cgroup** and `/tmp` is RAM: a full `pytest` there got a cron run killed (2026-11-21), so run suites under `salloc`. Ship a `scripts/*.slurm` wrapper (see `stage_inputs.dtn.slurm`; account `lawson-np`) and call the env python directly — the login env doesn't carry. Details + study-repo wrappers: `docs/CHPC-REFERENCE.md`.
- **Herbie sets no request timeouts**: call `brc_tools.nwp._http.ensure_request_timeouts()` before new direct Herbie use. NWPSource, `hrrr_access` and the funnel do; a dead S3 socket once hung four crons for days.
- **Don't reinvent NWP downloads — check Herbie first.** Record each source's Herbie-native-vs-direct decision in `docs/nwp/NWP-SOURCE-MATRIX.md` (enforced by `tests/test_source_matrix.py`); a hand-rolled GET is the exception and must justify why Herbie doesn't fit.
- **NWP winds are grid-relative until rotated.** `NWPSource.fetch` returns HRRR/RRFS u/v along the grid axes (~8° off north here) and records the GRIB's grid on `ds.attrs`; `derived.rotate_winds_to_earth` reads it, and raises when there is none. Never hard-code a model's projection.
- **Check a model feed against its live `.idx`, not memory.** NOAA renames products and splits files (RRFS, 2026); an alias search must match exactly one message — `tests/test_rrfs_aliases.py` pins that to real index files; do the same for a new source.
- **Units**: NWP temps in K, MSLP in Pa, wind in m/s. Obs already in C / Pa / m/s (Synoptic returns Pa for pressure; units are per-alias in `lookups.toml` `synoptic_units`). Convert at the boundary (e.g. Pa→hPa) only for display.
- **Lookups** (`brc_tools/nwp/lookups.toml`) is the source of truth for models, regions, waypoints, waypoint groups, variable aliases. Grep it — at 40 KB it is never worth reading whole — and don't duplicate its contents into docs.
- **Navigate, don't dredge.** Ingest high-value tokens, not whole trees. Never blind-`cat`/read entire figure, GRIB, or `run_*` output dirs (the WRF archive is ~30 GB of near-duplicate PNGs) — `ls | wc -l` or glob first, then read the one file you need; load a doc/TOML only when its topic is in play (see Doc map). For WRF run/figure locations + completeness, read the SSOT index `../latex-jrl-mjd-mdpiair-2026/verification/figures/archive-inventory.md`, not the archive tree.
- **A figure states the quantity, not just the variable** — `pcolormesh` for data
  (never `contourf`), titles lead `WRF`/`OBSERVED`, a section fill names which wind
  it draws, and colour limits live in `visualize/style.py`, never in a renderer.
  Full house rules: `docs/VISUAL-SUITE-SOP.md`.
- **Figures use the Helvetica-first font stack and land outside the checkout** (default group6 `brc-tools-output`, override `BRC_TOOLS_OUTPUT_DIR`). Stack + rationale in `docs/VISUAL-SUITE-SOP.md` (House style); reference impl `scripts/basin_floor_ozone_snow.py`.

## Environment variables
| Var | Purpose | Required? |
|-----|---------|-----------|
| `DATA_UPLOAD_API_KEY` | BasinWX upload auth | for uploads |
| `BASINWX_API_URLS` | BasinWX upload URL(s), comma-sep fan-out; overrides `~/.config/ubair-website/website_url(s)` | optional |
| `SYNOPTIC_TOKEN` | Synoptic obs. Unset on CHPC — the token lives in `~/.config/SynopticPy/config.toml` (0600); rotation surface in `docs/CHPC-REFERENCE.md` | for obs |
| `FLIGHTAWARE_API_KEY` | FlightAware AeroAPI (`api/` clients) | aviation only |
| `PERPLEXITY_API_KEY` | Perplexity client + `.mcp.json` MCP server | optional |
| `MISTRAL_API_KEY` | Mistral client + `.mcp.json` MCP server | optional |
| `BASINWX_UPLOAD_ATTEMPTS`, `BASINWX_RECEIPTS_LOG`, `BASINWX_VERIFY_UPLOADS` | upload attempts (default 3), receipts file, post-upload check; `docs/WEBSITE-INTEGRATION.md` | optional |
| `BRC_HYDRO_CACHE` | USGS/NRCS raw pages + parquet (`brc_tools.hydro`); default `~/.cache/brc-tools/hydro`. Synoptic archive and ledger roots are caller-supplied (`obs.research`, `obs.budget`) | optional |
| `BRC_TOOLS_{HERBIE,HRRR,MODIS,AQS,GOES,TERRAIN}_CACHE`, `BRC_TOOLS_BASEMAP_DIR`, `BRC_TOOLS_LOCK_DIR`, `BRC_TOOLS_HTTP_IPV4_ONLY` | cache/lock-dir overrides + CHPC IPv4 workaround; defaults live in each module (basemap staged once via `scripts/fetch_basemap.dtn.slurm`) | optional |

All `api/` clients resolve keys via `brc_tools.api._auth.load_api_key(VAR)` — env var only
today; `FR24_API_KEY` is reserved for the skeleton FlightRadar24 client.

## Testing
```
python -m pytest -q tests/        # on notchpeak1, wrap in: srun -A lawson-np -p lawson-np -n 1 -c 4 --mem=16G -t 0:25:00 bash -c '…'   (-n 4 runs the command four times)
cd /tmp && python -c "import brc_tools, brc_tools.visualize.grid"   # editable install present?
```
Use the dedicated **`brc-tools-2026`** env (crons + manuscript pin run on it; never upgrade
it in place). RRFS needs Herbie ≥ 2026.10.0: use the side-by-side **`brc-tools-2026-11`**,
**activated** (its pyproj needs `PROJ_DATA`). Setup, CHPC pip flags, env state:
`docs/ENVIRONMENT-SETUP.md`. Not bare `python`.
**Verify the import from OUTSIDE the checkout** — a cwd-inside-the-repo test passes even
with no editable install; the failure only surfaces later in `brc-wrf`/`clyfar`.

## Agent mechanics on CHPC
- **Worktrees**: `~/gits/brc-tools-wt/<name>` (`git worktree add … -b <branch> --no-track origin/main`). A sandboxed shell cannot write there: use Edit/Write, or run unsandboxed. The editable install points at `~/gits/brc-tools`, so in a worktree a bare `pytest` or `python scripts/x.py` runs the *cron tree's* code: use `python -m pytest`, `PYTHONPATH=$PWD`.
- **Removing a worktree**: `git worktree remove` can stop at "Directory not empty"; `rm -rf` the directory, then `git worktree prune`.
- **Rehearse an exporter without uploading** on a compute node (`srun`, they reach AWS): omit `--upload`, `--output-dir /scratch/general/vast/$USER/…`, then diff the file against the cron's copy in `~/.cache/brc-tools/basinwx/`.
- **A website field or file name is the manifest's**: read `DATA_MANIFEST.json` in the `ubair-website` checkout (`dev`) for exact names, units and schedules before adding or renaming one.
- **Pulling the cron tree**: a pull touching `.claude/skills` stops part-way in the sandbox; pull outside it, with the owner's OK, not at :45–:59.
- **`gh issue view N`** and `gh pr edit` die on a Projects-classic error: add `--json title,body,comments`, or `gh api -X PATCH …/pulls/N -F body=@file`. `gh pr merge` needs `--admin` — the owner's call. "Close #N" in a PR body closes #N on merge; write it only when meant.
- **`crontab -l`** (notchpeak1) and SLURM need the sandbox off. The crontab is the truth; `brc-data-ops/crontab/notchpeak1.crontab` copies it. It runs in **Mountain time** (no `CRON_TZ`): `45 0` is 07:45 UTC in winter.
- **NOAA buckets list over HTTPS** (`https://<bucket>.s3.amazonaws.com/?list-type=2&prefix=…`): read one `.idx`, byte-range one message, never a whole file.

## Related repos
- `ubair-website` — **owns BasinWX operations** (site, deploys, its own Synoptic token); Node.js receiver for our uploads (data contract).
- `clyfar` — ozone forecast; imports `brc_tools.download.push_data`.
- `brc-wrf` — WRF runs; consumes brc-tools staging (`manifest`/`contract` sidecars) + imports `brc_tools.visualize.grid`.
- `latex-jrl-mjd-mdpiair-2026` — **active** pelican2013 WRF study + manuscript; owns the case TOMLs (`verification/config/figures/`) + run/figure inventory (SSOT for run/figure locations), consumes the brc-tools figure engine.
- `wrf-nudge-ozone-air2026` — frozen/read-only predecessor of the above; case TOMLs were copied byte-for-byte into the active repo. Do not use.
- `brc-data-ops` — ops repo (private, 2026-11-21): cron wrappers, the reviewed crontab, ops backlog; runs this tree's export CLIs (see Scope).
- `brc-knowledge` — canonical CHPC infra + validated Slurm run scripts (referenced, not imported).
- `preprint-clyfar-v0p9` — LaTeX manuscript.

Governed by `.github/CODEOWNERS`; PRs require review from
@johnrobertlawson. Personal preferences go in `CLAUDE.local.md`
(gitignored).
