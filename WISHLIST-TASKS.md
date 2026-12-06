# BRC Tools — Task Backlog

Completed items are removed once merged; git history is the record.

## Forecast funnel (NAM / GFS synoptic montage) — follow-ups

Shipped: `/basin-forecast-funnel` skill + `scripts/forecast_funnel.py` (+ `.dtn.slurm`)
rendering a 250/500/600 hPa + surface-analysis montage from a NAM analysis
(`brc_tools/nwp/forecast_funnel.py` + `brc_tools/visualize/funnel.py`; city labels added to
`visualize/basemap.py`). Reference: **`docs/FORECAST-FUNNEL.md`**.

NAM was retired on 2026-11-03; GFS 0.25° is the successor for later inits (#95). **RRFS North
America 13 km** would be finer, but it needs a rotated-lat-lon wind rotation first.

Not blocking:

- **Post-2017 NCEI grib2 NAM template** to close the 2017-04 → 2020-03 auto-pick gap
  (`nam_218_<date>_<hhmm>_000.grb2`; a new `[models.*]` block in `lookups.toml`).
- Both data paths are validated against **real GRIB** (Herbie 2025-10-11 18Z from AWS; NCEI
  2013-01-31 00Z) — this surfaced + fixed three bugs (per-variable cfgrib open for grib1,
  TFP gradient-gate for front noise, RH→q fallback because `awphys` has no SPFH aloft).
  Remaining: confirm the DTN `sbatch scripts/forecast_funnel.dtn.slurm` submission mechanics
  on a real DTN (couldn't be run from the dev sandbox).

## Priority 1: Reliability

`NWPSource`, `ObsSource` and the fetch → extract → align → score chain are covered by
mocked-Herbie/SynopticPy integration tests (`tests/test_nwp_source_integration.py`,
`test_obs_source_integration.py`, `test_verification_pipeline.py`; fakes in
`tests/_nwp_fakes.py`). Still open:

- [ ] Make the tree ruff-clean: ruff is installed in both envs, but `ruff check` still reports pre-existing findings (import order, `datetime.UTC` alias), so it cannot gate a PR yet.

## Priority 2: Operational delivery

Issue #10 is closed: four HRRR jobs upload on cron and RRFS is fetchable. What an RRFS
product on BasinWX would take is ops work, now in the `brc-data-ops` repo (created
2026-11-21; `docs/OPS-BACKLOG.md` there). Left here:

- [ ] **P26: say the wind frame in the surface file** — `frame: "earth"` on `wind_u_10m_ms` and
  `wind_v_10m_ms` in `basinwx.FIELD_SPECS`; the website manifest declares the key since 2.5.0.
- [ ] **Sub-hourly accumulations** — `NWPSource` keeps the `subh` 15-min axis (GH #82), but
  only for instantaneous fields: HRRR `subh` precip is 15-min buckets, RRFS's runs from the
  top of the hour, and no alias describes either. Needed only if a `subh` product wants precip.
- [ ] Add structured logging to the operational script (replace print statements for scheduled/unattended runs).

## Priority 3: Analysis capability

Extend the case study toolkit for deeper diagnostics.

- [ ] **P4: GEFS percentiles and member series year-round** (brc-data-ops O12). Today they
  come only from Clyfar's winter job, so the weather page's GEFS charts go blank when Clyfar
  pauses (about end of March). Decide whose code sends them outside the season (Clyfar's
  `--no-clyfar` GEFS half, or an exporter here); the schedule is brc-data-ops'. The P32
  precipitation method is done (`nwp/gefs_precip.py`, `scripts/export_gefs_basin_precip.py`).
- [ ] GEFS ensemble workflows beyond that — spread, lagged ensemble. Config exists; no analysis code yet.
- [ ] **Synoptic USGS-HYDRO access** — the token lacks network `mnet_id=203`, so `stream_flow`/`gage_height` queries return zero. Email `support@synopticdata.com` to add it; the workaround is built: `brc_tools.hydro` (NWIS + AWDB clients, PR #75). Fact + evidence folded into `docs/CHPC-REFERENCE.md`. `scripts/inventory_streamflow_vernal.py` lights up once granted.

## Priority 4: Developer experience

Important before onboarding new contributors.

- [ ] GitHub Actions CI/CD (run pytest + ruff on PRs).
- [ ] Pre-commit hooks for code quality.
- [ ] `CONTRIBUTING.md` with git workflow (document for range of experience levels).

## Priority 5: Documentation

- [ ] **Roadmap** — a short doc of the next 6–12 months in outcome terms, not task lists.

## Elsewhere (listed so they are not lost; not this repo's work)

- Seasonal Clyfar pause (about end of March) and `CRON_TZ` (O5): brc-data-ops.
- `clyfar/scripts/submit_clyfar.sh` still runs on `notchpeak-shared-short`; the owned
  `lawson-np` partition has a 14-day limit and no preemption. Clyfar's call (it is frozen).
- **UDOT camera scraper** (GH #53): branch deleted 2026-11-21, commit kept as tag
  `archive/michael-image-gathering`.
