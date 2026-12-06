# docs/

Project documentation. Topical files only — agent context lives in
`../CLAUDE.md`, the human entry point in `../README.md`.

- **walkthroughs/** — plain-language per-tool guides + GLOSSARY (start here if new).
- **API-REFERENCE.md** — full module / function reference.
- **API-CLIENTS.md** — external API wrappers (FlightAware, FR24, Perplexity, Mistral, soundings, EPA AQS AirData) under `brc_tools/api/`.
- **CASE-STUDY-GUIDE.md** — how to write a case-study script.
- **CHPC-REFERENCE.md** — brc-tools-specific CHPC notes: envs, exports, Synoptic token rotation, which command line each `brc-data-ops` job runs here (the crontab itself is `brc-data-ops`').
- **CROSS-REPO-SYNC.md** — protocol for keeping the four sibling repos aligned.
- **WEBSITE-INTEGRATION.md** — BasinWX upload contract (endpoint, auth, dataTypes, schemas).
- **ENVIRONMENT-SETUP.md** — venv/conda setup for new team members, and every environment variable brc-tools reads.
- **SKILLS.md** — the Claude Code skills: which of the three WRF engines answers which question, example prompts, and the figure families.
- **MODIS-CONTEXT-RENDERER.md** — host-neutral NASA CMR/GIBS MODIS timing,
  rendering, caching, and provenance workflow.
- **WRF-STAGING-STATE-PLAYBOOK.md** — the single WRF cold-start handoff + state packet **and** the full staging detail/proof reference (start here for the WRF lane; absorbed the former WRF-INPUT-STAGING.md).
- **WRF-GEFS-NAM-FIELD-MAP.md** — DRAFT GEFS/NAM two-stream field-map (parked, not proven).
- **WRF-FIGURE-ENGINE.md** — dataset-agnostic WRF figure engine + `scripts/wrf_figures.py --config <case.toml>` CLI (TOML schema, domain-awareness, named-skip preflight). Per-study cases live in the study repo.
- **WRF-WINDS.md** — basin-winds-style plan views + arbitrary-transect cross-sections straight from `wrfout` (native eta levels), `scripts/wrf_winds.py --config <case.toml>` + `/wrf-basin-winds` skill. Works against a run that is still writing.
- **WRF-CONVECTIVE.md** — convective diagnostics from `wrfout`: reflectivity plan views and
  native-eta sections, **reflectivity sampled on a real radar's beam surfaces**, skew-T with a
  parcel path, hodographs, high-cadence `auxhist` access and `tslist` station verification.
  `scripts/wrf_convective.py --config <case.toml>` + `/wrf-convective` skill.
- **VISUAL-SUITE-SOP.md** — the operating procedure for producing a suite of WRF
  visuals across all three engines, plus the method errors already found and the
  gaps still open. Read before a first sweep on a new case.
- **FORECAST-FUNNEL.md** — "forecast funnel" synoptic montage (250/500/600 hPa + surface analysis) from NAM, or GFS 0.25° after NAM's retirement (2026-11-03) + `/basin-forecast-funnel` skill and `scripts/forecast_funnel.py` CLI.
- **TERRAIN-D8.md** — D8 catchments, basin floors and perpendicular gate lines on USGS 3DEP
  (`brc_tools.terrain`, optional extra `terrain`, env `terrain-2026`): method, caveats, knobs.
- **TERRAIN-THROATS.md** — sills, throats and model grids: closed depressions, the lowest pass between two
  basins, minimum-cut throat area, reach sections, `geo_em` on a `Grid`, the geogrid seam cell, slope
  limiting and river carving (`brc_tools.terrain`, second half).
- **DRAINAGE-THEORY.md** — `brc_tools.drainage`: surface cooling, slope flow, throat hydraulics and the
  basin cascade, each with the closure it rests on and what is assumed rather than known.
- **FLOW-THEORY.md** — `brc_tools.flow`: linear mountain waves on a DEM, layered lee waves and rotors,
  one-layer hydraulics, pool seiches and the soft-boundary pool.
- **EVENT-DIAGNOSTICS.md** — reading a past night from stations, GOES land-surface temperature and the
  sun (`brc_tools.obs.profiles`, `brc_tools.satellite.goes`, `brc_tools.utils.solar`).
- **WRF-TRAJECTORIES.md** — offline back and forward trajectories from WRF output
  (`brc_tools.nwp.wrf_trajectories`).
- **DEFICIT-REFERENCE.md** — the sunset-profile reference temperature for heat-deficit budgets
  (`brc_tools.nwp.wrf_deficit_reference`), the two-datum error bar and the `theta_ref_*.json` sidecar.
- **nwp/NWP-SOURCE-MATRIX.md** — per-source download matrix (Herbie vs direct) + Herbie currency.
- **nwp/ROADMAP.md** — HRRR/RRFS → BasinWX strategy/status (GH #10 lane).
- *(moved)* the ops hand-off, the crontab copy and the cron wrappers live in the `brc-data-ops` repo since 2026-11-21.
