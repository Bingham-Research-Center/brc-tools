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

## BasinWX aviation: four airports and flight categories (website 2.5.0, manifest 2.12.0)

The website's `/aviation` (2.5.0) reads seven files: one HRRR crosswind file per airport
(KVEL, K74V, K4V0, KU69), NBM's flight-category chances, REFS's member counts, and the four
METARs with KVEL's TAF. The contract is ubair-website `DATA_MANIFEST.json` **2.12.0**:
`forecasts.products.{hrrr_kvel_crosswind, hrrr_k74v_crosswind, hrrr_k4v0_crosswind,
hrrr_ku69_crosswind, nbm_airports, refs_airports}` and `observations.products.airport_wx`.
File names, keys, units and the `"none"`/`null` rules are the manifest's; read it, do not
restate it from memory. "F*n*" below is an item of the website's findings note of 8 Dec 2026,
ubair-website `docs/AVIATION-FEEDS-FINDINGS-dec08.md` (what the real feeds were checked to
contain; read it with `git show origin/dev:docs/AVIATION-FEEDS-FINDINGS-dec08.md`).

**State, 9 Dec 2026.** A1–A5 are built in PR #107 and A6–A11 in PR #108 (stacked on it), each
tested and rehearsed without uploading; the sizes are in the PR bodies. **No file has been
sent to either host**, so every "done when" step that reads a file back from `.dev` is still
open for A2–A5, A7, A9 and A11: the first sends are JRL's call. Both hosts report manifest
2.12.0 (G1 and G2 pass; `.com` too), and brc-data-ops has the wrappers on
`ops/aviation-wrappers`. After review on 9 Dec: when AWC answers with no report for any
airport, A11 sends nothing and exits 1, as for a failed request; and A3 fails the run when a
10 m wind component arrives at no hour.

**Gates.**
- **G1, the manifest:** `git -C ~/gits/ubair-website fetch -q && git -C ~/gits/ubair-website show origin/dev:DATA_MANIFEST.json | python -c 'import json,sys; print(json.load(sys.stdin)["version"])'` prints 2.12.0 or later. Before that: build, test, `--dry-run` only.
- **G2, a new family reaches `.dev`:** only once `curl -s https://www.basinwx.dev/api/health | python3 -c 'import json,sys; print(json.load(sys.stdin)["manifestVersion"])'` prints 2.12.0 or later (8 Dec 20:44Z: 2.11.3). `.com` is brc-data-ops' call (its O27). **Exception:** KVEL's file is not a new family: its new series and 18 h may go to both hosts at once (manifest notes: an older site ignores them).
- **G3, REFS (answered 8 Dec 2026):** manifest 2.12.0 rounds a count to the nearest whole member when it lies within 0.05 of it (F1). Nothing more to wait for.

**Every check** runs in a worktree, heavy steps on a compute node:
```bash
git worktree add ~/gits/brc-tools-wt/aviation-aN -b feat/aviation-aN --no-track origin/main   # sandbox off
export CHECK=/scratch/general/vast/$USER/aviation-check ENV=brc-tools-2026   # ENV=brc-tools-2026-11 for A8-A9
export WT=~/gits/brc-tools-wt/aviation-aN
mkdir -p $CHECK
# run '<one command line>': on a compute node, in the worktree, in $ENV, timed. Quote the whole line.
run() { srun -A lawson-np -p lawson-np -n 1 -c 2 --mem=8G -t 0:40:00 env ENV="$ENV" CMD="$1" bash -c '
  source ~/.bashrc_basinwx; source ~/software/pkg/miniforge3/etc/profile.d/conda.sh
  conda activate "$ENV"; cd "$WT"; PYTHONPATH=$PWD /usr/bin/time -v bash -c "$CMD"' 2>&1 | tail -n 80; }
# the whole suite before each PR: CLAUDE.md's own srun line (-c 4 --mem=16G), with PYTHONPATH=$PWD
latest() { curl -s "https://www.basinwx.dev/api/latest/$1?prefix=$2" | python3 -c 'import json,sys; print(json.load(sys.stdin)["filename"])'; }
```
Record wall time and "Maximum resident set size" from `/usr/bin/time -v` in each PR that
fetches. Never upload from a worktree to `.com`. A pull of `~/gits/brc-tools` after a merge is
JRL's OK, never at :45–:59.

**The four airports** (FAA NASR cycle 2026-11-26; the point is the ASOS/AWOS sensor where NASR
gives one):

| id | FAA | Name | Point (lat, lon) | Elev | Runway ends: designator / true heading |
|---|---|---|---|---|---|
| KVEL | VEL | Vernal Regional Airport | 40.4408, -109.5104 (as now) | 5274.2 ft, 1607.6 m | 17 / 179, 35 / 359 |
| K74V | 74V | Roosevelt Municipal Airport | 40.27992, -110.04989 (AWOS-3P) | 5176.1 ft, 1577.7 m | 07 / 083, 25 / 263 |
| K4V0 | 4V0 | Rangely Airport | 40.09558, -108.76194 (AWOS-3PT) | 5278 ft, 1608.7 m | 07 / 077, 25 / 257 |
| KU69 | U69 | Duchesne Municipal Airport | 40.19802, -110.38732 (AWOS-3) | 5830.9 ft, 1777.3 m | 17 / 180, 35 / 360, 08 / 090, 26 / 270 (dirt) |

Designators are published, not `floor(true/10)`: that would give 74V "08/26" and U69 "18/36".
North is written 360, never 0 (the website keys it `_360`).

---

### A1. The four airports in `lookups.toml`, with published designators
- **Goal:** one `[airports.*]` block per airport, so no code derives a runway name from a heading.
- **Files:** `brc_tools/nwp/lookups.toml` (replace `[airports.KVEL]`, add three blocks after it; grep, don't read the file whole); new `tests/test_aviation_airports.py`.
- **Behaviour:** paste:
  ```toml
  # Airports on the BasinWX aviation page (FAA NASR, cycle 2026-11-26). Key = weather-station id:
  # the METAR/NBM id, the website's id and the file-name part. lat/lon = the point forecasts are
  # read at (the AWOS sensor where NASR gives one). runway_headings_deg are TRUE (they drive the
  # cross/headwind math against earth-relative winds); runway_designators are the PUBLISHED names,
  # index-aligned. Never derive one from the other: floor(true/10) gives 74V "08/26", U69 "18/36".
  [airports.KVEL]
  name = "Vernal Regional Airport"
  faa_id = "VEL"
  lat = 40.4408
  lon = -109.5104
  elevation_m = 1607.6   # 5274.2 ft
  # Redesignated 16/34 -> 17/35 on 7 Dec 2017 (NASR). Magnetic 169/349, variation 10E.
  # Thresholds: 17 40.44568138,-109.51163505; 35 40.42647438,-109.51121025.
  runway_headings_deg = [179, 359]   # true, not magnetic
  runway_designators  = ["17", "35"]

  [airports.K74V]
  name = "Roosevelt Municipal Airport"
  faa_id = "74V"
  lat = 40.27992         # AWOS-3P sensor
  lon = -110.04989
  elevation_m = 1577.7   # 5176.1 ft
  # Thresholds: 07 40.27735269,-110.06293997; 25 40.27947411,-110.03981425.
  runway_headings_deg = [83, 263]
  runway_designators  = ["07", "25"]

  [airports.K4V0]
  name = "Rangely Airport"
  faa_id = "4V0"
  lat = 40.09558         # AWOS-3PT sensor
  lon = -108.76194
  elevation_m = 1608.7   # 5278 ft
  # Thresholds: 07 40.09206455,-108.77421997; 25 40.09589727,-108.75186783.
  runway_headings_deg = [77, 257]
  runway_designators  = ["07", "25"]

  [airports.KU69]
  name = "Duchesne Municipal Airport"
  faa_id = "U69"
  lat = 40.19802         # AWOS-3 sensor
  lon = -110.38732
  elevation_m = 1777.3   # 5830.9 ft
  # Paved 17/35, true 180/000, written 360 (the website keys north _360, never _000):
  #   17 40.20115711,-110.38434547; 35 40.18524019,-110.38436116.
  # Dirt 08/26, true 090/270: 08 40.19446588,-110.38490966; 26 40.19444255,-110.37384816.
  runway_headings_deg = [180, 360, 90, 270]
  runway_designators  = ["17", "35", "08", "26"]
  ```
- **Test** (`tests/test_aviation_airports.py`, no network): for each of the four ids: the keys
  above exist; `len(runway_designators) == len(runway_headings_deg)`, even; headings are ints in
  1..360 (0 refused); ends `2k` and `2k+1` differ by 180 mod 360; designators match `^(0[1-9]|[12][0-9]|3[0-6])$`
  and lie within 20° of the heading (`abs((10*int(d) - h + 180) % 360 - 180) <= 20`);
  elevation equals the NASR feet × 0.3048 within 0.1 m. Pin the trap: K74V and KU69 designators
  are not `f"{h // 10:02d}"`.
- **Check:** `run 'python -m pytest -q tests/test_aviation_airports.py tests/test_aviation_wind.py'`.
- **Done when:** merged and pulled, and the next KVEL cron file still lands:
  `latest forecasts forecast_hrrr_kvel_crosswind_` names an init after the pull (its `elevation_m`
  now reads 1607.6).

### A2. Runway labels from the designators
- **Goal:** `variables[...].label` reads "Crosswind (Rwy 07)" from `runway_designators`, not `heading // 10`.
- **Files:** `brc_tools/nwp/aviation.py`, `tests/test_aviation_wind.py`.
- **Behaviour:** in `build_airport_crosswind_payload` read `runway_designators`; raise
  `ValueError` naming the airport when it is missing or not index-aligned with the headings.
  Labels `f"Crosswind (Rwy {d})"` / `f"Headwind (Rwy {d})"`. Series keys stay
  `f"crosswind_kt_{h:03d}"`, so KU69 gives `_180 _360 _090 _270`. Add
  `BASINWX_AIRPORTS = ("KVEL", "K74V", "K4V0", "KU69")` (the manifest's id enum, in its order).
- **Test:** with the existing `kvel_dataset` fixture (nearest-point reads any grid): K74V →
  `runway_headings_deg == [83, 263]`, `variables["crosswind_kt_083"]["label"] == "Crosswind (Rwy 07)"`;
  KU69 → `[180, 360, 90, 270]`, eight runway series, labels Rwy 17, 35, 08, 26; KVEL labels
  unchanged (Rwy 17, Rwy 35); a config with three designators raises.
- **Check:** `run 'python scripts/export_hrrr_kvel_crosswind.py --dry-run --airport KU69 --product subh --max-fxx 1 --output-dir $CHECK'`, then print `runway_headings_deg` and the labels from the file.
- **Done when (after G2):** one KU69 file sent with `--upload --server-url https://www.basinwx.dev --init-time "<YYYY-MM-DD HH of the dry run>"`, and `latest forecasts forecast_hrrr_ku69_crosswind_` names it.

### A3. KVEL to 18 h, fetched one hour at a time
- **Goal:** the crosswind file covers f00–f18 at 15 minutes (73 steps) without holding every CONUS message in memory (P19).
- **Why one hour per call (F16):** Herbie `xarray(..., remove_grib=True)` loads each message at full CONUS size and `NWPSource.fetch` keeps all of them until the last arrives, then crops. HRRR `subh` f18 is on S3 with f06 (84–117 min after init), so 18 h costs no freshness.
- **Files:** `brc_tools/nwp/aviation.py`, `scripts/export_hrrr_kvel_crosswind.py` (help text only), `tests/test_aviation_wind.py`.
- **Behaviour:** `DEFAULT_MAX_FXX = 18`; `AIRPORT_REGION = "uinta_basin"` (39.4–41.1 N, 110.9–108.5 W: all four airports). `fetch_airport_winds(*, init_time, forecast_hours, product=DEFAULT_PRODUCT, variables=AIRPORT_VARIABLES, region=AIRPORT_REGION)`: for each `fxx` in order call `NWPSource("hrrr").fetch(init_time=..., forecast_hours=[fxx], variables=list(variables), product=product, region=region)`; on `RuntimeError` (nothing arrived) log `f%02d: nothing arrived` and skip the hour (its steps are absent, as today); add any requested variable the hour lacks as an all-NaN array shaped like a present one; `rotate_winds_to_earth` per hour; then `xr.concat(hours, dim="time", join="exact").sortby("time")`. No hour at all → `RuntimeError` (the exporter exits 1). The wrapper still passes `--max-fxx 6` until brc-data-ops O22.
- **Test:** install `tests/_nwp_fakes.make_fake_herbie(lambert_grid(...))` as `tests/test_nwp_source_integration.py::_install` does (grid covering `uinta_basin`; patch `time.sleep`), with `FakeHerbie.fail = [fail_when(fxx=2, exc=ValueError)]` (every message of f02 fails); wrap `NWPSource.fetch` with a spy. Assert: one call per hour, each `forecast_hours=[fxx]`, `region="uinta_basin"`; the result has no step of hour 2; `wind_u_10m.attrs["wind_frame"] == "earth"`.
- **Check:** `run 'python scripts/export_hrrr_kvel_crosswind.py --dry-run --airport KVEL --product subh --max-fxx 18 --output-dir $CHECK'`; the file has 73 `valid_times` and `forecast_minutes[-1] == 1080`. Upload it (KVEL may go to `.dev` now): same command with `--upload --server-url https://www.basinwx.dev --init-time "<init>"`.
- **Done when:** `latest forecasts forecast_hrrr_kvel_crosswind_` names that init and `curl -s https://www.basinwx.dev/api/static/forecasts/<name> | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d["valid_times"]), d["forecast_minutes"][-1])'` prints `73 1080` (check before the :55 cron replaces it).

### A4. Ceiling and visibility series
- **Goal:** the crosswind payload gains `series.ceiling_ft_agl` and `series.visibility_sm` exactly as manifest 2.12.0 describes.
- **Files:** `brc_tools/nwp/lookups.toml` (new alias), `brc_tools/nwp/aviation.py`, `tests/test_subhourly_aliases.py`, `tests/test_aviation_wind.py`.
- **Alias** (matches one message per step in HRRR/RRFS `subh` and RRFS `2dfld`, F5; no `gefs` key: GEFS has no ceiling):
  ```toml
  [aliases.cloud_ceiling]
  description = "Cloud ceiling height above SEA LEVEL (subtract terrain_height for AGL). Points with no ceiling are left out of the GRIB message (a bitmap) and decode as NaN."
  units       = "m"
  output_var  = "cloud_ceiling"
  [aliases.cloud_ceiling.search]
  hrrr = "HGT:cloud ceiling"
  rrfs = "HGT:cloud ceiling"
  ```
- **Behaviour:** `CEILING_VARIABLES = ("cloud_ceiling", "terrain_height", "visibility")`; `fetch_airport_winds` asks for `AIRPORT_VARIABLES + CEILING_VARIABLES` by default. Per hour, **before** filling missing variables with NaN, record `arrived = "cloud_ceiling" in ds and "terrain_height" in ds` as a data variable `ceiling_arrived` on `time`. In `build_airport_crosswind_payload`, when `cloud_ceiling` is in the dataset, per step (c = ceiling m ASL, t = terrain m, both at the airport's nearest point):
  - `ceiling_arrived` false, or t not finite → `None`
  - c not finite → `"none"` (HRRR has no ceiling there: F4)
  - else `ft = max(c - t, 0) * 3.28084` → `int(math.floor(ft / 100 + 0.5)) * 100` (half up)

  and when `visibility` is present: finite v (m) → `round(v / 1609.344, 1)`, else `None`. Add
  `variables["ceiling_ft_agl"] = {"label": "Ceiling", "units": "ft_agl", "precision": -2}` and
  `variables["visibility_sm"] = {"label": "Visibility", "units": "sm", "precision": 1}`. Without
  `cloud_ceiling`/`visibility` in the dataset the keys are left out (never all-null arrays). Do
  not send `cloud_ceiling`, `terrain_height`, `ceiling_arrived` or a flight category (the page
  derives it). Values reach 55.9 SM (F12): send them as they are.
- **Test:** add `"cloud_ceiling", "terrain_height"` to `INSTANT` in `tests/test_subhourly_aliases.py` (the checked-in HRRR f00–f02 and RRFS f001–f002 fixtures hold one/four of each) and assert `set(CEILING_VARIABLES) <= set(INSTANT)`. Payload test on a 4-step synthetic grid: `cloud_ceiling = [2000, nan, nan, 1650]`, `terrain_height = 1600`, `ceiling_arrived = [True, True, False, True]`, `visibility = [1609.344, 90000, nan, 12200]` → `ceiling_ft_agl == [1300, "none", None, 200]`, `visibility_sm == [1.0, 55.9, None, 7.6]`; terrain NaN → all `None`, never `"none"`; no ceiling/visibility variables → neither key; `json.dumps(payload, allow_nan=False)` passes. Fetch test: fake `subh` table `{**SFC_MESSAGES, "HGT:cloud ceiling": ("gh", 2000.0), "HGT:surface": ("orog", 1600.0), "VIS:surface": ("vis", 20000.0)}` with `fail_when(fxx=1, contains="cloud ceiling")` → f01's four steps are `None`, the rest numbers.
- **Check:** `run 'python scripts/export_hrrr_kvel_crosswind.py --dry-run --airport KVEL --product subh --max-fxx 18 --output-dir $CHECK'`; print the counts of numbers, `"none"` and `None` in `ceiling_ft_agl`, and min/max of `visibility_sm`. Record max RSS: brc-data-ops O22 decides login node or Slurm from it (above 1 GB → Slurm). Then upload KVEL to `.dev` as in A3.
- **Done when:** `latest forecasts forecast_hrrr_kvel_crosswind_` names the file, and its `series` has `ceiling_ft_agl` and `visibility_sm`, each as long as `valid_times`. Once merged and pulled, the live KVEL cron sends them to both hosts (allowed: an older site ignores them).

### A5. Four airports from one fetch
- **Goal:** one HRRR fetch per run writes and sends one crosswind file per airport.
- **Files:** `scripts/export_hrrr_kvel_crosswind.py` (keep the name: the crons call it), new `tests/test_aviation_export_cli.py`, `docs/WEBSITE-INTEGRATION.md` (producers table: the three new families).
- **Behaviour:** add `--airports` (comma list; wins over `--airport`, which stays and defaults to KVEL). Refuse an id not in `lookups.toml` `[airports]` before fetching (exit 2). Fetch once, then per airport, in the order given: build the payload (`airport` = the id; `model` `hrrr_subh`), write `forecast_hrrr_{id.lower()}_crosswind_{init:%Y%m%d_%H%M}Z.json`, and with `--upload` send it with `send_json_to_all(urls, path, "forecasts", api_key)`. One airport failing to build is logged, the others still go, exit 1 at the end.
- **Test:** monkeypatch `fetch_airport_winds` to return a synthetic dataset; `main()` with `--airports KVEL,K74V,K4V0,KU69 --dry-run --init-time "2026-04-24 12" --output-dir <tmp>` → four files named as above, fetch called once, each file's `airport` matches its name, KU69 has four headings and eight runway series; `--airports KXXX` exits non-zero with no fetch.
- **Check:** `run 'python scripts/export_hrrr_kvel_crosswind.py --dry-run --airports KVEL,K74V,K4V0,KU69 --product subh --max-fxx 18 --output-dir $CHECK'` (record RSS and time: four airports cost the same fetch as one).
- **Done when (after G2):** `--upload --server-url https://www.basinwx.dev --airports K74V,K4V0,KU69 --init-time "<init>"`, then `latest forecasts forecast_hrrr_k74v_crosswind_`, `…_k4v0_…` and `…_ku69_…` each name the file; `https://www.basinwx.dev/aviation` shows Roosevelt, Rangely and Duchesne.

### A6. NBM station-bulletin parser
- **Goal:** a pure parser of NBM's NBH and NBS text bulletins for the contract's six chances.
- **Files:** new `brc_tools/nwp/nbm_text.py`, `tests/test_nbm_text.py`, fixtures `tests/fixtures/nbm/blend_nbhtx.t18z.four` and `blend_nbstx.t18z.four` (about 13 KB each), cut once from the real 8 Dec 18Z run:
  ```bash
  mkdir -p tests/fixtures/nbm
  for k in nbhtx nbstx; do
    curl -s "https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.20261208/18/text/blend_$k.t18z" \
    | awk '/NBM +NB[HS] +GUIDANCE/ {keep = ($1=="K4V0"||$1=="K74V"||$1=="KU69"||$1=="KVEL")} keep' \
    > tests/fixtures/nbm/blend_$k.t18z.four
  done
  ```
- **Behaviour** (format verified on the whole 18Z files, F8):
  - Header regex `^\s*(\S+)\s+NBM\s+(NBH|NBS)\s+GUIDANCE\s+(\d{2})/(\d{2})/(\d{4})\s+(\d{4})\s+UTC\s*$` → station, kind, init (UTC). Ids can be numeric (`086092`); the file opens with a line `1`; skip everything before the first header. A block runs to the next header. Blocks are **not** sorted.
  - Row name `line[:5].strip()`; column *i* is `line[5+3*i : 8+3*i]`; the number of columns is the `UTC` row's (25 NBH, 23 NBS). **Never split on whitespace** (`-88-88`, `9-99-99`).
  - Chance cell → `int` when 0 ≤ v ≤ 100; `-99` (NBM's missing), blank or anything else → `None`.
  - NBH rows `MVC IFC LIC MVV IFV LIV` → `cig_mvfr cig_ifr cig_lifr vis_mvfr vis_ifr vis_lifr`. Column *i* is `init + (i+1) h`; its hour must equal the `UTC` row's value, else the block is dropped and logged (never guess a date). A missing row leaves its key out.
  - NBS rows `IFC IFV` → `cig_ifr vis_ifr`. Valid time `init + FHR h` (FHR row), hour checked against `UTC` the same way; keep only columns with FHR > `after_fhr` (the NBH block's last lead, 25; 0 when the airport has no NBH block).
  - API: `iter_station_blocks(lines, wanted) -> Iterator[Block]`, `parse_nbh(block) -> dict | None`, `parse_nbs(block, after_fhr) -> dict | None`, each dict `{"valid_times": [ISO Z], "chance_pct": {key: [int | None]}}`.
- **Test** (values read from the real file): four NBH and four NBS blocks, init 2026-12-08T18:00Z. KVEL NBH: 25 times, `[0]` `2026-12-08T19:00:00Z`, `[5]` `2026-12-09T00:00:00Z`, `[-1]` `2026-12-09T19:00:00Z`; `cig_mvfr[:3] == [58, 37, 13]`, `cig_ifr[0] == 5`, `vis_lifr[19:22] == [1, 2, 2]`. K4V0 NBH `cig_mvfr[0] == 20`, `vis_mvfr[20:23] == [4, 5, 5]`. KVEL NBS with `after_fhr=25`: 16 times, `[0]` `2026-12-09T21:00:00Z` (FHR 27), `[-1]` `2026-12-11T18:00:00Z` (FHR 72); `cig_ifr` first/last `7`/`2`, `vis_ifr` first/last `0`/`2`; only those two keys. The line ` MVC   6  4  3  3  3  2  2  3  6  9 16 13 12 13 12 11  9-99-99-99-99-99-99-99-99` (station 41001, same file) → 17 ints then eight `None`. A UTC row with one hour altered → `parse_nbh` returns `None`.
- **Check:** `run 'python -m pytest -q tests/test_nbm_text.py'`.
- **Done when:** the test passes in a merged PR (the upload is A7's).

### A7. NBM exporter (`forecast_nbm_airports_*`)
- **Goal:** the newest NBM run's chances at the four airports, one file per run.
- **Files:** `brc_tools/nwp/nbm_text.py` (fetch + build), new `scripts/export_nbm_airports.py`, `tests/test_nbm_export.py`, `docs/nwp/NWP-SOURCE-MATRIX.md`, `docs/WEBSITE-INTEGRATION.md`.
- **Behaviour:**
  - URLs `https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.{YYYYMMDD}/{HH}/text/blend_nbhtx.t{HH}z` and `…/blend_nbstx.t{HH}z`. Every hour, on S3 45–73 min after the run (F8). Run: the newest of the last four hours whose two files both answer `requests.head(url, timeout=(10, 30))` with 200; `--init-time "YYYY-MM-DD HH"` overrides.
  - `requests.get(url, stream=True, timeout=(10, 60))`; feed `iter_lines(decode_unicode=True)` to `iter_station_blocks` for the four ids; keep only their blocks (each file is about 30 MB). One retry per URL; failure → exit 1, no file. A block whose header init differs from the run is dropped.
  - Payload: `{"model": "nbm", "product": "airport_flight_chances", "init_time", "generated_at", "airports": [{"id", "hourly": {...}, "three_hourly": {...}}]}` in the order KVEL, K74V, K4V0, KU69. An airport in neither bulletin is left out; in one, it has that block alone; none at all → exit 1. **No `nbm_version`**: neither the path nor the header gives one (F8); never hard-code it.
  - File `generate_json_fpath(output_dir, "forecast_nbm_airports", init)` → `forecast_nbm_airports_20261208_1800Z.json` (stamp = the run); dataType `forecasts`. Flags as the crosswind exporter: `--init-time --output-dir --upload --server-url --dry-run`.
  - `NWP-SOURCE-MATRIX.md`: a section "Out of Herbie's scope: NBM station text bulletins": Herbie 2026.10.0's `nbm` model serves only the `core` and `qmd` GRIB2, so the bulletins are fetched directly over HTTPS with `requests` (no new dependency; not a `[models.*]` entry).
- **Test:** the A6 fixtures through a stubbed fetch → the payload above; three-hourly times start after the last hourly one; KVEL first; JSON dumps with `allow_nan=False`; an airport stripped from the NBS fixture has `hourly` only.
- **Check:** `run 'python scripts/export_nbm_airports.py --dry-run --output-dir $CHECK'`; print per airport the counts of hourly and three-hourly steps (expect 25 and 16).
- **Done when (after G2):** `--upload --server-url https://www.basinwx.dev --init-time "<run>"`, then `latest forecasts forecast_nbm_airports_` names `forecast_nbm_airports_<run>Z.json`.

### A8. REFS in `lookups.toml`: model, six aliases, source matrix
- **Goal:** `NWPSource("refs")` can fetch the six REFS probabilities the contract needs.
- **Files:** `brc_tools/nwp/lookups.toml`, `docs/nwp/NWP-SOURCE-MATRIX.md` (row required by `tests/test_source_matrix.py`), fixtures `tests/fixtures/refs/`, new `tests/test_refs_aliases.py`. Env **`brc-tools-2026-11`** (Herbie 2026.10.0; 2026.3.0 has no `refs`).
- **Behaviour:**
  ```toml
  [models.refs]
  # REFS v1 (RRFS ensemble), operational since 2026-11-03: s3://noaa-rrfs-ops-pds/refs.YYYYMMDD/HH/ensprod/
  # refs.tHHz.<product>.fNN.conus.grib2. Read off the live bucket 2026-12-08: cycles 00/06/12/18Z,
  # f01-f60, NO f00 (Herbie 2026.10 turns fxx=0 into 1 with only a warning). Members per lead in
  # each idx line ("prob fcst 0/N"): 14 f01-f42, 13 f43-f48, 12 f49-f53, 6 f54-f60. f60 on S3
  # 3 h 07-42 min after init. Probabilities packed to 0.5 %. Grid = HRRR's CONUS 3 km Lambert.
  herbie_model           = "refs"
  description            = "NOAA REFS v1 ensemble products (ensprod), CONUS 3 km"
  init_cadence_hours     = 6
  availability_lag_hours = 4
  default_product        = "prob"
  default_max_fxx        = 60
  member_required        = false
  grid                   = "lambert_conformal"
  nearest_point_method   = "kdtree_2d"
  crop_method            = "lonlat_after_aux"
  [models.refs.products]
  prob = { description = "Ensemble probabilities", herbie_name = "prob" }
  ```
  Six aliases, `units = "%"`, `output_var` = the alias name, a `refs` search key only (single-quoted TOML; **the trailing colon matters**: `<305` alone also matches `<3050`):

  | Alias | Contract key | `search.refs` |
  |---|---|---|
  | `refs_prob_ceiling_lt_152m` | `cig_lifr` | `':HGT:cloud ceiling:\d+ hour fcst:prob <152\.4:'` |
  | `refs_prob_ceiling_lt_305m` | `cig_ifr` | `':HGT:cloud ceiling:\d+ hour fcst:prob <305:'` |
  | `refs_prob_ceiling_lt_915m` | `cig_mvfr` | `':HGT:cloud ceiling:\d+ hour fcst:prob <915:'` |
  | `refs_prob_vis_lt_1600m` | `vis_lifr` | `':VIS:surface:\d+ hour fcst:prob <1600:'` |
  | `refs_prob_vis_lt_4829m` | `vis_ifr` | `':VIS:surface:\d+ hour fcst:prob <4829:'` |
  | `refs_prob_vis_lt_8049m` | `vis_mvfr` | `':VIS:surface:\d+ hour fcst:prob <8049:'` |

  Descriptions say "share of members, percent; ceiling above GROUND (F7)". Matrix row: `refs` |
  operational ensemble (aviation) | `NWPSource("refs").fetch(product="prob")` | **Herbie**
  `model="refs"`, ≥ 2026.9.2, env `brc-tools-2026-11` | ✅ yes | the facts in the TOML comment;
  pinned by `tests/test_refs_aliases.py`.
- **Fixtures** (copied unchanged):
  ```bash
  mkdir -p tests/fixtures/refs
  for f in 06 48 60; do curl -s -o tests/fixtures/refs/refs.t12z.prob.f$f.conus.grib2.idx \
    "https://noaa-rrfs-ops-pds.s3.amazonaws.com/refs.20261208/12/ensprod/refs.t12z.prob.f$f.conus.grib2.idx"; done
  ```
- **Test:** as `tests/test_rrfs_aliases.py` (lines built `":" + ":".join(line.split(":")[3:])`): each `refs` alias matches exactly one line in each fixture; the suffixes read `0/14`, `0/13`, `0/6`.
- **Check:** `run 'python -m pytest -q tests/test_refs_aliases.py tests/test_source_matrix.py'`; then one live read, `ENV=brc-tools-2026-11 run 'python $CHECK/refs_probe.py'`, with `$CHECK/refs_probe.py`:
  ```python
  import numpy as np
  from brc_tools.nwp._http import ensure_request_timeouts
  ensure_request_timeouts()
  from herbie import Herbie
  H = Herbie("2026-12-08 12:00", model="refs", product="prob", fxx=6)
  ds = H.xarray(r":HGT:cloud ceiling:\d+ hour fcst:prob <915:", remove_grib=True)
  name = list(ds.data_vars)[0]
  print(name, ds[name].shape, np.unique(ds[name].values)[:16])
  ```
  Expect one variable on 1059 × 1799 and values 0, 7, 14.5, 21.5, … 100 (F1). If cfgrib cannot open these messages, stop and report; do not write a decoder.
- **Done when:** both tests pass in a merged PR (nothing is uploaded).

### A9. REFS exporter (`forecast_refs_airports_*`)
- **Goal:** per REFS run, at each airport and lead, how many members meet each threshold.
- **Files:** new `brc_tools/nwp/refs_airports.py`, `scripts/export_refs_airports.py`, `tests/test_refs_airports.py`, `docs/WEBSITE-INTEGRATION.md`. Env `brc-tools-2026-11`, activated.
- **Behaviour:**
  - Run: `NWPSource("refs").latest_init(max_fxx=60, product="prob")`, made naive UTC as `_resolve_init_time` does, unless `--init-time`. Leads **`range(1, 61)`**, never 0 (F17).
  - Per lead, one `NWPSource("refs").fetch(init_time=..., forecast_hours=[fxx], variables=REFS_ALIASES, product="prob", region="uinta_basin")` (memory, F16). `RuntimeError` → that lead stays in `valid_times` with `members` and every count `None`.
  - Members: `ensure_request_timeouts()`, then `Herbie(init, model="refs", product="prob", fxx=fxx).inventory(r":HGT:cloud ceiling:|:VIS:surface:")`; parse `prob fcst \d+/(\d+)` from each `search_this`; all must agree, else `None`.
  - Count: p = the alias at `nearest_point_value(ds, lat, lon, method="kdtree_2d")`. p NaN or members `None` → `None`. Else `m = p * N / 100`, `k = round(m)`; `k` if `abs(m - k) <= WHOLE_MEMBER_TOLERANCE` and `0 <= k <= N`, else `None`. **`WHOLE_MEMBER_TOLERANCE = 0.05`**, manifest 2.12.0's rule (F1).
  - Payload `{"model": "refs", "product": "airport_flight_members", "init_time", "generated_at", "airports": [{"id", "lat", "lon", "valid_times": [init + fxx h], "members": [...], "count": {"cig_mvfr", "cig_ifr", "cig_lifr", "vis_mvfr", "vis_ifr", "vis_lifr"}}]}`, four airports in the A2 order, lat/lon from `lookups.toml`. File `forecast_refs_airports_{init}Z.json`; dataType `forecasts`; flags as A7.
- **Test:** `count_from_percent`: (7.0, 14) → 1, (14.5, 14) → 2, (93.0, 14) → 13, (100, 14) → 14, (0, 14) → 0, (7.5, 13) → 1, (8.5, 13) → None (a 1/12 point, F13), (50.0, 13) → None, (16.5, 6) → 1, (nan, 14) → None, (7.0, None) → None. `members_from_search` on `":HGT:cloud ceiling:48 hour fcst:prob <915:prob fcst 0/13:"` → 13; disagreeing lines → None. A built payload: arrays aligned with `valid_times`, every count ≤ its `members`, `allow_nan=False` dump.
- **Check:** `ENV=brc-tools-2026-11 run 'python scripts/export_refs_airports.py --dry-run --output-dir $CHECK'`; print `members` (expect 14 ×42, 13 ×6, 12 ×5, 6 ×7) and per airport the count of non-null values per key; record RSS and wall time (brc-data-ops sizes its Slurm job from them). Sanity: the grid points chosen are KVEL (i 561, j 623), K74V (545, 619), K4V0 (581, 608), KU69 (535, 618), each within 0.03° of the airport.
- **Done when (after G2):** `--upload --server-url https://www.basinwx.dev --init-time "<run>"`, then `latest forecasts forecast_refs_airports_` names `forecast_refs_airports_<run>Z.json`.

### A10. Airport weather payload from AWC JSON (pure builder)
- **Goal:** turn AWC's METAR and TAF JSON into `observations.products.airport_wx`.
- **Files:** new `brc_tools/api/awc/__init__.py`, `brc_tools/api/awc/airport_wx.py`, fixtures `tests/fixtures/awc/metar_20261208.json` and `taf_20261208.json` (below, real records trimmed), `tests/test_airport_wx.py`.
- **AWC fields** (one request each, 8 Dec 20:44Z, F9–F10). METAR list, newest first: `icaoId`; **`obsTime` int, Unix seconds** (the observation time); `reportTime` ISO with ms (for KVEL's routine METARs it is the hour: the 19:53Z report reads 20:00:00.000Z; never use it); `receiptTime`; `metarType` (METAR/SPECI); `rawOb`; **`visib` int, or the string `"10+"`**; `cover` (top-level: CLR FEW SCT BKN OVC); **`clouds` `[{cover, base}]`, `base` in feet AGL**, `[]` for CLR; `fltCat` (never sent); also temp, dewp, wdir (int or "VRB"), wspd, wgst, altim, slp, lat, lon, elev, name, qcField. TAF list: `icaoId`, `issueTime` ISO with ms, **`validTimeFrom`/`validTimeTo` int, Unix seconds**, `rawTAF`, `remarks`, `fcsts` (not sent).
- **Behaviour** — `build_airport_wx_payload(metars, tafs, airports, now) -> dict`, every id asked for present, in order:
  - Reports of an id sorted by (`obsTime`, `receiptTime`); a repeated `obsTime` keeps the last received. `time` = `obsTime` → `%Y-%m-%dT%H:%M:%SZ`.
  - Visibility: number → `float`, `at_least` false; `^(\d+(?:\.\d+)?)\+$` (`"10+"`) → the number, `at_least` true; `"1/2"`, `"1 1/2"` → the fraction; `"M1/4"` or any value starting with `M` (less than the number) → the number with `visibility_below` true (`M1/4SM` → 0.25, manifest 2.12.0, F3); else `None`.
  - Sky: `[{"cover": c["cover"], "base_ft_agl": int or None}]` from `clouds`; add `{"cover": "VV", "base_ft_agl": h*100 or None}` from `rawOb` `\bVV(\d{3}|///)\b` (JSON VV unverified, F9); empty and top-level `cover` CLR/SKC → `[{"cover": cover, "base_ft_agl": None}]`; **`rawOb` with no sky group at all** (no `\b(FEW|SCT|BKN|OVC)\d{3}`, no `VV`, no `CLR`/`SKC`) → `None`, whatever the JSON says. Log when `clouds` differs from `rawOb`'s groups (they matched 119 of 119).
  - `ceiling_ft_agl`: sky `None` → `None`; no BKN/OVC/VV layer → `"none"`; any such layer without a base → `None`; else the lowest base.
  - `latest` = the newest report `{time, raw (rawOb unchanged), visibility_sm, visibility_at_least, visibility_below, sky, ceiling_ft_agl}`, or `None`; `history` = every report `{time, ceiling_ft_agl, visibility_sm}`, oldest first; no report → `latest: None, history: []`.
  - KVEL only: `taf` = the newest by `issueTime` → `{"issued", "valid_from", "valid_to", "raw": rawTAF}` (Unix seconds → ISO Z); none → `None`. Other ids: no `taf` key.
  - Top: `{"product": "airport_weather", "generated_at", "airports": [...]}`. No `fltCat` anywhere.
- **Fixtures** (paste as files):
  ```json
  [{"icaoId":"K74V","obsTime":1796762100,"reportTime":"2026-12-08T20:35:00.000Z","metarType":"METAR","rawOb":"METAR K74V 082035Z AUTO 10006KT 9SM SCT023 SCT028 00/M04 A3035 RMK AO2","visib":9,"cover":"SCT","clouds":[{"cover":"SCT","base":2300},{"cover":"SCT","base":2800}],"fltCat":"VFR"},
   {"icaoId":"K4V0","obsTime":1796762100,"reportTime":"2026-12-08T20:35:00.000Z","metarType":"METAR","rawOb":"METAR K4V0 082035Z AUTO 00000KT 10SM BKN065 00/M07 A3035 RMK AO2 T10021072 PWINO","visib":"10+","cover":"BKN","clouds":[{"cover":"BKN","base":6500}],"fltCat":"VFR"},
   {"icaoId":"KU69","obsTime":1796761800,"reportTime":"2026-12-08T20:30:00.000Z","metarType":"METAR","rawOb":"METAR KU69 082030Z AUTO 11007KT 10SM CLR M00/M05 A3031 RMK A01","visib":"10+","cover":"CLR","clouds":[],"fltCat":"VFR"},
   {"icaoId":"K74V","obsTime":1796760900,"reportTime":"2026-12-08T20:15:00.000Z","metarType":"METAR","rawOb":"METAR K74V 082015Z AUTO 10007KT 10SM SCT028 SCT036 M00/M04 A3035 RMK AO2","visib":"10+","cover":"SCT","clouds":[{"cover":"SCT","base":2800},{"cover":"SCT","base":3600}],"fltCat":"VFR"},
   {"icaoId":"KVEL","obsTime":1796759580,"reportTime":"2026-12-08T20:00:00.000Z","metarType":"METAR","rawOb":"METAR KVEL 081953Z AUTO 13004KT 10SM FEW018 OVC029 M02/M07 A3036 RMK AO2 SLP315 T10171067","visib":"10+","cover":"OVC","clouds":[{"cover":"FEW","base":1800},{"cover":"OVC","base":2900}],"fltCat":"MVFR"},
   {"icaoId":"K74V","obsTime":1796759700,"reportTime":"2026-12-08T20:00:00.000Z","metarType":"METAR","rawOb":"METAR K74V 081955Z AUTO 10006KT 10SM BKN029 OVC036 M00/M05 A3036 RMK AO2","visib":"10+","cover":"OVC","clouds":[{"cover":"BKN","base":2900},{"cover":"OVC","base":3600}],"fltCat":"MVFR"},
   {"icaoId":"KVEL","obsTime":1796755980,"reportTime":"2026-12-08T19:00:00.000Z","metarType":"METAR","rawOb":"METAR KVEL 081853Z AUTO 10003KT 10SM FEW013 OVC029 M02/M06 A3037 RMK AO2 SLP321 T10171061","visib":"10+","cover":"OVC","clouds":[{"cover":"FEW","base":1300},{"cover":"OVC","base":2900}],"fltCat":"MVFR"}]
  ```
  ```json
  [{"icaoId":"KVEL","issueTime":"2026-12-08T20:30:00.000Z","validTimeFrom":1796763600,"validTimeTo":1796839200,"rawTAF":"TAF KVEL 082030Z 0821/0918 VRB03KT P6SM BKN030 FM082200 VRB03KT P6SM SKC FM090000 13002KT P6SM BKN200 FM091200 27004KT P6SM SCT100","remarks":" AMD"}]
  ```
- **Test:** K74V latest `2026-12-08T20:35:00Z`, 9.0 / false, two SCT layers, ceiling `"none"`, history oldest first `19:55Z` (ceiling 2900), `20:15Z` (`"none"`), `20:35Z`. K4V0 10.0 / true, ceiling 6500. KU69 sky `[{"cover": "CLR", "base_ft_agl": null}]`, ceiling `"none"`. KVEL latest **`2026-12-08T19:53:00Z`** (not 20:00), ceiling 2900, history `18:53Z`, `19:53Z`; `taf` `{"issued": "2026-12-08T20:30:00Z", "valid_from": "2026-12-08T21:00:00Z", "valid_to": "2026-12-09T18:00:00Z", "raw": "TAF KVEL 082030Z …"}`; no `taf` on the others. Synthetic: an absent id → `latest None`, `history []`; `rawOb` `… 1/4SM FG VV002 …` with `clouds []`, `visib 0.25` → sky `[VV 200]`, ceiling 200; no sky group in `rawOb` → sky and ceiling `None`; `visib "M1/4"` → 0.25 with `visibility_below` true; `"1 1/2"` → 1.5. No `fltCat` in the dump; `allow_nan=False`.
- **Check:** `run 'python -m pytest -q tests/test_airport_wx.py'`.
- **Done when:** the test passes in a merged PR (the upload is A11's).

### A11. Airport weather exporter (`airport_wx_*`)
- **Goal:** every 10 minutes, the four airports' last 12 h of METARs and KVEL's TAF, as one file.
- **Files:** new `brc_tools/api/awc/client.py`, `scripts/export_airport_wx.py`, `tests/test_awc_client.py`, `docs/API-CLIENTS.md` (keyless AWC client), `docs/WEBSITE-INTEGRATION.md`.
- **Behaviour:**
  - `GET https://aviationweather.gov/api/data/metar?ids=KVEL,K74V,K4V0,KU69&format=json&hours=12` and `GET https://aviationweather.gov/api/data/taf?ids=KVEL&format=json`, header `User-Agent: brc-tools-basinwx/1.0` (generic: no name, no e-mail), `timeout=(10, 30)`, one retry after 5 s on a connection error, 429 or 5xx. 200 with a JSON list → it; 204 or an empty body → `[]`. One request each per run (AWC caches 60 s).
  - **A failed METAR request writes and sends nothing** and exits 1: a file with every `latest` null would read as four silent stations. A failed TAF request → `taf: None`, logged, file still sent (F15).
  - File `generate_json_fpath(output_dir, "airport_wx", now floored to the minute)` → `airport_wx_YYYYMMDD_HHMMZ.json`; **dataType `observations`**. Flags `--airports` (default the four), `--output-dir`, `--upload`, `--server-url`, `--dry-run`. Don't validate with the website's `chpc_uploader.py --validate-only`: it checks `observations` against the `map_obs` array schema and refuses this file (F18).
- **Test:** monkeypatch `requests.get`: 200 + list → parsed; 204 → `[]`; 500 twice → raises; `main()` with the METAR call failing → no file, returns 1; with the TAF call failing → the file, `taf` `None`.
- **Check:** `run 'python scripts/export_airport_wx.py --dry-run --output-dir $CHECK'` (two HTTP requests; the login node would do, srun keeps the habit); print each airport's latest time, ceiling and visibility.
- **Done when (after G2):** `run 'python scripts/export_airport_wx.py --upload --server-url https://www.basinwx.dev'`, then `latest observations airport_wx_` names the file.

**Order and dependencies.** A1 → A2 → A3 → A4 → A5 (each merged before the next; A4's series reach
both hosts through the live KVEL cron). A6 → A7, A8 → A9 and A10 → A11 are independent of the
HRRR line and of each other. Scheduling each exporter is brc-data-ops' (O22–O28).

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

- [ ] **Sub-hourly accumulations** — `NWPSource` keeps the `subh` 15-min axis (GH #82), but
  only for instantaneous fields: HRRR `subh` precip is 15-min buckets, RRFS's runs from the
  top of the hour, and no alias describes either. Needed only if a `subh` product wants precip.
- [ ] Add structured logging to the operational script (replace print statements for scheduled/unattended runs).

## Priority 3: Analysis capability

Extend the case study toolkit for deeper diagnostics.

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
