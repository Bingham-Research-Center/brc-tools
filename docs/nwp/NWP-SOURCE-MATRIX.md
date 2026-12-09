# NWP source matrix — Herbie vs. direct download

How brc-tools obtains each NWP source, the per-source idiosyncrasies, and where we
use **Herbie** vs. a **hand-rolled fetch** (and why). This is the answer to the
recurring "are we reinventing the wheel?" question. Machine-readable companion:
`brc_tools/nwp/lookups.toml` (the model registry); staging detail in
`docs/WRF-STAGING-STATE-PLAYBOOK.md`.

Herbie version evaluated for current WRF-staging work: **2026.3.0** (env
`brc-tools-2026`). Do not run this lane from an inherited shell env; force:

```bash
conda run -n brc-tools-2026 python ...
conda run -n brc-tools-2026 pytest ...
```

Earlier RAP wheel checks used `clyfar-nov2025` / Herbie **2025.11.3**; keep
those results as historical evidence only unless they are refreshed under
`brc-tools-2026`.

## Matrix

| Source (`lookups` key) | Role | brc-tools entry point | Mechanism | Herbie-native? | Key idiosyncrasies |
|---|---|---|---|---|---|
| `hrrr` | operational forecast | `NWPSource.fetch()` | **Herbie** `model="hrrr"` | ✅ yes | `subh` (15-min) keeps its native axis through NWPSource (`subhourly = true`; f00 analysis, then 15/30/45/60 min per hour). 10 m u/v are pinned to the instantaneous message (`search_by_product`): `subh` also ships 5-min averages. Instantaneous fields only — `subh` accumulations use 15-min windows no alias describes. Pinned: `tests/test_subhourly_aliases.py` |
| `gefs` | operational ensemble | `NWPSource.fetch()` | **Herbie** `model="gefs"` | ✅ yes | 0–360° lon → shift-then-sel crop; product breakpoint `atmos.25`→`atmos.5` above f240; `_pl` aliases read `atmos.5` (pgrb2a, 0.5°: the 0.25° `atmos.25` has no pressure levels), so fetch them apart from surface fields — a mixed-grid fetch raises; no LCDC in any GEFS file; no GEFS `omega_pl` (VVEL is split across pgrb2a/2b; dropped 2026-11-21). Pinned: `tests/test_gefs_aliases.py` |
| `rrfs` | operational forecast (v1, from 2026-11) | `NWPSource.fetch()` | **Herbie** `model="rrfs"`, **≥ 2026.10.0** | ✅ yes | CONUS 3 km = HRRR's grid exactly. Surface fields are in `2dfld`; `prslev` is pressure levels only. Hourly files exist only for 00/03/…/21Z (f084 at 00/06/12/18Z, f018 otherwise); every hour publishes `subh` (15-min, f001–f018) alone, which NWPSource returns on its 15-min axis (no f000 file; whole hours read "1 hour fcst"). No native levels. Cycle table + lags: `[models.rrfs]` in `lookups.toml` |
| `refs` | operational ensemble (aviation) | `NWPSource("refs").fetch(product="prob")` | **Herbie** `model="refs"`, **≥ 2026.9.2** (env `brc-tools-2026-11`) | ✅ yes | REFS v1 `ensprod` on `noaa-rrfs-ops-pds`: cycles 00/06/12/18Z, f01–f60, **no f00** (Herbie turns `fxx=0` into 1 with only a warning: never ask for it). Members per lead in each idx line (`prob fcst 0/N`): 14 f01–f42, 13 f43–f48, 12 f49–f53, 6 f54–f60. Probabilities packed to 0.5 %; ceilings above ground; grid = HRRR's. Six `refs_prob_*` aliases, each one message per lead. Pinned: `tests/test_refs_aliases.py` |
| `gefs_reforecast` | WRF forcing (historical ens) | `wrf_staging.stage_reforecast()` | **Herbie** `Herbie.download()`, `model="gefs_reforecast"` | ✅ yes | per-variable file layout; 700 hPa pressure split (`_pres` / `_pres_abv700mb`); specific humidity only; 10 m winds = `ugrd_hgt`; **no land-sea mask, no snow**; members c00/p01–p04; `Days:1-10`/`10-16` buckets |
| `nam_analysis` | WRF forcing/filler (2013) | `wrf_staging.stage_nam_analysis()` | **Direct NCEI HTTP GET** (`requests`) | ❌ **no** | Herbie `nam` has only `aws`/`nomads` (operational, recent) — no NCEI-historical `namanl_218`. grib1 `.grb`; 6-hourly; whole file; carries land-mask/SST/skin/4-layer soil/snow |
| `rap_analysis` | WRF forcing (Pelican hot-swap) | `wrf_staging.stage_rap_analysis()` → shared `stage_nam_analysis` | **Direct NCEI HTTP GET** (`requests`) | ⚠️ **intended but broken upstream** (see below) | grib2 `.grb2`; hourly; whole file; ~12 MB/cycle |
| `era5` | WRF forcing candidate | _not implemented_ | Would require CDS/Copernicus tooling or another reviewed source path | n/a locally | Blocked locally: no `era5` model in `lookups.toml`, no `cdsapi`/`ecmwfapi` in `brc-tools-2026`, and no CDS credentials configured; WPS-side `Vtable.ECMWF` exists in brc-wrf |
| `gfs_analysis` | WRF forcing (Pelican hot-swap, 2nd source) | `wrf_staging.stage_gfs_analysis()` → shared `stage_nam_analysis` | **Direct NCEI HTTP GET** (`requests`) | ❌ **no** | Herbie `gfs` has only `aws`/`nomads` (operational, recent) — no NCEI-historical `gfsanl_4`. grib2 `.grb2`; grid-004 0.5°; 6-hourly `_000` (grid-4 also ships `_003`/`_006` → optional 3-hourly LBCs); whole file ~52 MB/cycle; **field-complete for `real.exe`** (4-layer soil T/moisture, land-sea mask, skin temp, snow/ice, 26-level HGT/TMP/RH/UGRD/VGRD — confirmed from the live `.inv` 2026-06-30; the layered soil + real-ready 3D atmosphere RAP lacked); `Vtable.GFS`, humidity = RH; only gap vs NAM is `snod` (snow depth). NCEI product: https://www.ncei.noaa.gov/products/weather-climate-models/global-forecast |
| _Synoptic obs_ | observations | `ObsSource` | SynopticPy (obs ≠ NWP) | n/a | UTC-strip, alias rename, waypoint injection |
| _FlightAware_ | aviation | `brc_tools/api/flightaware` | AeroAPI client | n/a | paid API |

## The RAP wheel: Herbie aims at it, but is broken in 2025.11.3

Herbie ships templates pointed at exactly our file:
- **`rap_historical`** (product `analysis`) builds
  `…/rapid-refresh/access/historical/analysis/{YYYYMM}/{YYYYMMDD}/rap_130_{YYYYMMDD_HHMM}_{fxx:03d}.grb2`
  — **byte-identical to our `[models.rap_analysis].url_template`.** It also carries RUC2/RUC
  fallbacks for pre-2012 dates.
- **`rap_ncei`** (product `rap-130-13km`) targets the `…/access/rap-130-13km/analysis/…` subdir.

Live resolution test (2026-06-29, Herbie 2025.11.3) for `2013-02-02 12Z`, `fxx=0`:

| Herbie call | Result |
|---|---|
| `model="rap_historical", product="analysis"` | **raises `ValueError: Invalid suffix 'grb.inv'`** |
| `model="rap_ncei", product="rap-130-13km"` | `grib=None` (no 2013 file under `rap-130-13km/`) |
| `model="nam", product="awphys"` | `grib=None` (operational sources don't reach 2013) |

The `rap_historical` failure is an **upstream typo** in `herbie/models/rap.py`:
`IDX_SUFFIX = [".inv", ".grb2.inv", "grb.inv"]` — the third entry is missing its leading dot
(`grb.inv` → should be `.grb.inv`), which Herbie rejects before it probes the file.

**So out of the box Herbie does not retrieve RAP-130 2013 analysis** — our direct GET works where
Herbie currently fails, and uses the same URL Herbie *intends*. (Independently confirmed by curl:
all 7 cycles 12–18Z → HTTP 200, ~12 MB; bogus cycle → 404.)

## Why the analysis sources use direct GET (not Herbie)

Beyond the bug, `nam_analysis`, `rap_analysis`, and `gfs_analysis` deliberately share one
**whole-file analysis** path (`stage_nam_analysis`, source-generic) because:
- **One path, one set of guarantees:** per-cycle locking, `BRC_TOOLS_HTTP_IPV4_ONLY` (NCEI IPv6-hang
  workaround), GRIB validation, manifest/contract — identical for NAM, RAP, and GFS.
- **Offline `--plan` is deterministic:** URLs/paths are templated from `lookups.toml`; no Herbie
  inventory probing.
- **No byte-range/`.idx` machinery:** WPS wants whole analysis files; we never subset.
- Herbie genuinely lacks NAM-NCEI-historical, so NAM had to be direct anyway; RAP and GFS ride the same
  path for uniformity.
- **GFS analysis chosen over NCAR-RDA FNL (`ds083.2`):** the auth-free NCEI archive needs no RDA
  account/`cdsapi`, and grid-004 (0.5°) is *finer* than 2013 FNL (1°). Field adequacy and `Vtable.GFS`
  were confirmed from the live `.inv` (no GRIB body downloaded) — it carries the 4-layer soil + full 3D
  atmosphere RAP lacked, so it should clear the `NUM_METGRID_SOIL_LEVELS=0` block that stopped RAP.

## Wheel check / recommendations

- **HRRR / GEFS / RRFS / GEFS-reforecast** — correctly on Herbie; no change. ✅
- **NAM analysis (2013)** — Herbie has no NCEI-historical NAM; direct GET is the only option. ✅
- **RAP analysis (2013)** — mild reinvention *by necessity*: Herbie's `rap_historical` is the intended
  wheel but is broken (IDX_SUFFIX typo) in 2025.11.3, and our URL matches its intent. Options:
  1. **Keep direct GET** (works today; uniform with NAM) — current choice.
  2. **File an upstream Herbie issue** for the `'.grb.inv'` typo (cheap; helps everyone).
  3. Revisit a Herbie-backed RAP path once fixed (would gain RUC2 pre-2012 fallback for free).

## Herbie currency (checked 2026-06-30)

| | Version | When |
|---|---|---|
| Required WRF-staging env (`brc-tools-2026`) | **2026.3.0** | Mar 2026 |
| Inherited env observed in Codex (`clyfar-nov2025`) | **2025.11.3** | Nov 2025 |
| Side-by-side env built 2026-11-20 (`brc-tools-2026-11`) | **2026.10.0** | Oct 2026 |
| Latest (conda-forge + PyPI), checked 2026-11-20 | **2026.10.0** | Oct 2026 |

What `2026.3.0 → 2026.10.0` buys (release notes read 2026-11-20):
- **2026.9.0 / 2026.9.2** — RRFS/REFS templates moved to the operational bucket
  (`noaa-rrfs-ops-pds`) and NOMADS; `2dfld` and `subh` products registered after NOAA split
  the files; a `refs` (ensemble) template added. **`NWPSource("rrfs")` cannot fetch anything
  on 2026.3.0**: its template builds `noaa-rrfs-pds/rrfs_a/…`, a prefix that now lists zero
  keys. Also: HTTP Range responses validated on subset downloads, GEFS/URMA/Canadian fixes.
- **2026.10.0** — ECMWF IFS 0.1° open data. Unreleased on `main` (2026-11-17): the RRFS/REFS
  NOMADS path corrected (#566); the AWS path we use is unaffected.
- **NAM is gone**: `noaa-nam-pds` has no keys after `nam.20261103` (retired with RRFS v1,
  NWS SCN 26-48, along with HREF/SREF/HiresW). Herbie's `nam` template still resolves older
  dates. HRRR is still publishing.

What updating `2025.11.3 → 2026.3.0` bought:
- **2026.3.0** — RRFS template fixed to the current S3 bucket layout (#511). **We use `rrfs`** — the
  pinned version may already mis-resolve it.
- **2026.1.0** — Pandas 3.0 inventory parsing; drops Py3.10 / adds 3.14; new NOAA AIWP models
  (AIGFS, AIGEFS, HGEFS).
- **2025.12.0** — full-file downloads moved `urllib` → `requests` (fixes SSL-cert issues, #246).
- **Does NOT fix** the `rap_historical` `IDX_SUFFIX` typo — still `"grb.inv"` on the default branch at
  2026.3.0, so a Herbie-backed RAP path stays blocked regardless.

**Recommendation:** use `brc-tools-2026` for all WRF-staging work. File an upstream issue
for the `rap_historical` typo if RAP Herbie support matters later. Env recipe →
`docs/ENVIRONMENT-SETUP.md`.

**No request timeouts (2026.3.0 and 2026.10.0).** Herbie's index download
(`requests.get(self.idx)`) and file checks (`requests.head(url)`) pass no timeout, so one
silent S3 connection can block a job indefinitely: four cron runs sat for 2–3 days on
18–19 Nov 2026. `brc_tools.nwp._http.ensure_request_timeouts()` gives those calls a timeout;
`NWPSource`, `hrrr_access` and the funnel call it, and new code that calls Herbie directly
must call it too. Re-check after each Herbie upgrade.

## Out of Herbie's scope: ground radar (NEXRAD Level-II)

Not an NWP source and deliberately **not** a `[models.*]` entry, so
`tests/test_source_matrix.py` does not police it — but the wheel-check is recorded
here because the convention is to write the decision down.

Herbie is an NWP-archive library. Its one radar template, `herbie/models/nexrad.py`
(2026.3.0), is a 2021 stub its author calls "just playing around": it needs the scan's
exact second (no nearest-time search) and points only at the AWS `noaa-nexrad-level2`
bucket, which refuses anonymous access (table below). So there is nothing to reuse and a
direct fetch is the only option. `brc_tools/radar/nexrad.py` does it with
`requests` plus `metpy.io.Level2File` (which decodes Archive II including its internal
BZ2 chunks) — **no new dependency**. `pyart`, `nexradaws` and `boto3` were all
considered and none installed.

Transport, probed 2026-07-30. **Level-II is not obtainable for a 2025 case; Level-III
is, from Iowa State.**

| route | product | verdict |
|---|---|---|
| **IEM RIDGE** (`mesonet.agron.iastate.edu`) | **Level-III** | ✅ **THE WORKING ROUTE.** Per-radar georeferenced PNG + world file, ~4–5 min cadence, long historical archive. Verified end to end on KGJX 2025-10-12: 12 scans in 02–03Z, decoded to dBZ, max 64.5 over the tile and 53.5 over Ashley Valley. **Elevation 1 (0.5°) only.** → `brc_tools/radar/iem.py` |
| NCEI `nexrad-level-3-products` | Level-III | **rolling, not historical.** `archive/KGJX/` holds only the current month (`202607`); `202510` is 404 |
| NCEI `/data/` | Level-II | **none published.** Level-3 products and coverages only |
| Unidata THREDDS radar server | Level-II | **no archive.** Only `nexrad/level2/IDD` (rolling real-time) and a case study; the `level2/S3` path returns a server-side `java.lang.NullPointerException` |
| GCS `gcp-public-data-nexrad-l2` | Level-II | **works, coverage stops 2025-08-01…2025-09-15.** Anonymous listing OK, a 9.6 MB hourly `.tar` fetched and decoded, all of 0.0/0.5/1.2° × REF/VEL resolved. Cannot serve October 2025 |
| AWS `noaa-nexrad-level2` | Level-II | **anonymous access is denied by bucket policy.** Re-probed 2026-07-30 from CHPC with no sandbox: `AccessDenied` on the global endpoint, the regional `s3.us-east-1` endpoint, `list-type=2`, a direct object GET, and a 2013 date alike. Not an egress problem — `noaa-hrrr-bdp-pds` and `unidata-nexrad-level3` both list `200` from the same host, and the 403 carries `x-amz-bucket-region: us-east-1`, so the request reached the right region and the bucket refused it. Would need credentials |

Both Level-II mirrors answer the same S3 `ListBucketResult` XML, so one parser serves
either and `MIRRORS` selects between them.

**What this means for a beam-matched comparison.** IEM gives a real observed 0.5°
reflectivity field, which is one of the three tilts the Ashley case reports
(0.0 / 0.5 / 1.2°), so that comparison is now possible and the engine's `beam` family
renders it beside the model on the same colour scale (`compare_observed = true`).
The 0.0° and 1.2° comparisons remain **impossible** — no archive serves those tilts
for this date — so a signature reported at 1.2°, including the gate-to-gate couplet,
cannot be verified against the model. Say so rather than substituting 0.5°.

Level-III caveats worth carrying: values are quantised to 0.5 dBZ and already
resampled by the NWS product generator onto a regular lat/lon grid, so this is not
raw polar data; and the velocity product (`N0S`) is fetchable but its index scaling
is **not** verified in `iem.py`, which refuses it rather than returning unscaled
indices labelled m/s.

## Out of Herbie's scope: GOES-R ABI (satellite)

Not NWP and not a `[models.*]` entry either; recorded for the same reason as radar.

Herbie has no GOES templates: `herbie/models/` in 2026.3.0 holds NWP sources (and
`nexrad`), and the only GOES products it lists are NWP *simulated* imagery (`gfs`
`goesimpgrb2`, `nam` `goes218`). The wheel for real ABI files is Blaylock's other package,
**goes2go**, which reads the same public buckets through `s3fs`. Checked 2026-10-06 with the
env python: **not installed** in `brc-tools-2026` (`import goes2go` → `ModuleNotFoundError`;
`s3fs` and `boto3` absent too).

`brc_tools/satellite/goes.py` therefore fetches directly over HTTPS from the public
`noaa-goes16` … `noaa-goes19` buckets with `requests` -- **no new dependency** -- because it
needs only an S3 `ListObjectsV2` listing of one product-hour prefix and single-file GETs.
Navigation and parallax use the file's own `goes_imager_projection`, so nothing from
goes2go's navigation or plotting layer is wanted. Which bucket a scan date maps to is
`goes.OPERATIONAL` (West: GOES-17 from 2019-02-12, GOES-18 from 2023-01-04; East: GOES-16
from 2017-12-18, GOES-19 from 2025-04-07); a date with no GOES-R ABI raises. No live bucket
probe was run for this entry.

**Revisit** if a case needs what goes2go already does and `goes.py` does not -- L1b
radiances and RGB composites, mesoscale-sector selection, many products or long time series
at once -- by adding goes2go to the env rather than growing `goes.py`.

## Out of Herbie's scope: NBM station text bulletins

Not a `[models.*]` entry: these are text, not GRIB. Herbie 2026.10.0's `nbm` and `nbmqmd`
templates build only `blend.YYYYMMDD/HH/core/…grib2` and `…/qmd/…grib2` (read in the
installed package, 2026-12-08). The aviation page's flight-category chances come from the
station bulletins beside them, `blend.YYYYMMDD/HH/text/blend_nbhtx.tHHz` (NBH, hourly) and
`blend_nbstx.tHHz` (NBS, 3-hourly), about 30 MB each, on `noaa-nbm-grib2-pds` 45–73 min
after each hourly run.

`brc_tools/nwp/nbm_text.py` therefore reads them directly over HTTPS with `requests` --
**no new dependency** -- streaming each file through a fixed-width parser that keeps only the
wanted stations' blocks and stops once all are seen. NBS forecast hours follow the run hour
(18Z: 06–72; 23Z: 04–70), so the parser reads the `FHR` row and never assumes them. Format
and traps: the module docstring; pinned by `tests/test_nbm_text.py` on the real 2026-12-08
18Z blocks.

## Enforcement

Adding any `[models.*]` to `lookups.toml` **must** add a row here (with its Herbie-vs-direct decision) —
guarded by `tests/test_source_matrix.py`, which fails if a lookups model is undocumented. This enforces
the *process* (record the wheel-check), not an automated Herbie lookup: Herbie model names don't map 1:1
to ours (our `nam_analysis`/`rap_analysis` vs Herbie `nam`/`rap_historical`/`rap_ncei`), so a
name-collision check would mislead. The human decision lives here.

## Resources — Brian Blaylock's Herbie (check these FIRST)

- **Docs** (extensive: tutorials, gallery, per-model notes, FAQ): https://herbie.readthedocs.io
- **Source + issues:** https://github.com/blaylockbk/Herbie
- **Model templates** = the on-rails, hardened access patterns: `herbie/models/*.py` in the installed
  package — read the relevant one before hand-rolling any NOAA download. Herbie grew from Blaylock's
  University of Utah HRRR-archive work, so its coverage of NOAA/NCEI archives is deep.

> Maintenance: re-run the live probes in "The RAP wheel" after each Herbie upgrade; if `rap_historical`
> starts resolving and the RRFS path is confirmed, reconsider the direct-GET choices.
