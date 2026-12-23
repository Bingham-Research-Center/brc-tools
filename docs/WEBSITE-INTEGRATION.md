# BasinWX upload contract

The data contract between brc-tools (producer) and the `ubair-website` receiver
(`basinwx.com` / `.dev`). brc-tools is the single source of truth; both website
boxes are downstream consumers that receive POSTs (they don't pull). Match the
schemas here and the website lights up automatically.

> **Cross-machine invariant** (canonical: CLAUDE.md Conventions → "No path crosses
> machines"): CHPC (producer) and the Linode hub (receiver) share **no filesystem**.
> The *only* interface is the URL contract below — never a shared path. Paths on
> each side are local to that side.

> **Canonical schema source** is the website repo's `DATA_MANIFEST.json`
> (e.g. `hrrr_surface_layers` at `DATA_MANIFEST.json:487`). When in doubt, read it
> there — don't invent fields. The library entry point is
> `brc_tools.download.push_data` (see [walkthroughs/upload.md](walkthroughs/upload.md)).

## Endpoint + auth

```
POST  {server}/api/upload/:dataType        # server = https://www.basinwx.com | https://www.basinwx.dev
```
Both headers required:
- `x-api-key: $DATA_UPLOAD_API_KEY` (32-char hex; same secret on both boxes)
- `x-client-hostname: <host>.chpc.utah.edu` (or source IP reverse-DNS resolves to `*.chpc.utah.edu`)

**Multipart body (multer):** field name is the literal `file`; filename preserved;
**10 MB** limit; extensions **`.json` `.md` `.txt` `.png` `.pdf`**
(`dataUpload.js:167-173`). `.png`/`.pdf` are accepted natively — no gzip+base64
wrapper needed, and `.com` has been receiving both for months.

**Response:** `{ "success": true, "filename": "...", "dataType": "..." }`.
`200` stored · `401` bad key · `403` not from CHPC · `413` >10 MB.

**Accepted dataTypes** (anything else → 400):
```
observations | metadata | outlooks | llm_outlooks | images | forecasts | road-forecast | llm_forecasts | aircraft
```
The list is `ubair-website/server/uploadPolicy.js` (`UPLOAD_DATA_TYPES`), read 2026-11-21 on
`dev`. `timeseries` is gone. `llm_forecasts` and `aircraft` are new in website 1.7.3 and are
dev-only until `.com` reports manifest 2.2.0 or later.

## Fan-out — `BASINWX_API_URLS`

Comma-separated list; first = primary (must succeed), rest = best-effort mirrors.
A mirror that does not take a file after its retries is not fatal, but it is not silent:
`send_json_to_all` and `FanoutSession.finish` each print a line starting
`ALERT_MIRROR_INCOMPLETE hosts=…` on stderr (`push_data.MIRROR_ALERT`), which the brc-data-ops
wrappers grep their run log for and cron then mails.
```bash
export BASINWX_API_URLS="https://www.basinwx.com,https://www.basinwx.dev"
```
Use one shared uploader across producers so every product fans out the same way.

## Retries and receipts

`push_data` tries a file again when the failure is transient: a DNS lookup that
fails, a refused or timed-out connection, or a `502`/`503`/`504`. It makes up to
`BASINWX_UPLOAD_ATTEMPTS` attempts per file and host (default 3; `1` turns retrying
off), waiting 5 s and then 20 s. Any other status is final, because the server would
refuse the same bytes again. A host that uses up every attempt gets one attempt per
file for the rest of that process, so an outage costs one round of retries per run
(clyfar sends ~165 files a run through the same code).

Every attempt appends one line to `~/logs/basinwx/push_receipts.jsonl`
(`BASINWX_RECEIPTS_LOG`; empty disables it), with `attempt`, `stage` (`health` or
`upload`), `status`, `error` and `elapsed_ms`.

**Why retries exist:** in the week to 2026-11-21, each of the six files the website
found on one host only had failed a single DNS lookup (`Name or service not known`) at
the other host's health check, and nothing tried it again. Since receipts began
(2026-09-28), DNS failures are 421 of the 822 failed attempts; the other 401 are
`.com`'s "API key not configured" outage (26–27 Oct, 393) and eight timeouts. Files
missing from *both* hosts were never made: on 18 and 19 Nov the HRRR fetch from AWS
hung on read timeouts until the process was killed, so nothing reached the upload
step. Re-sending a run that a whole cycle missed is an ops decision
(brc-data-ops `docs/OPS-BACKLOG.md`), not something the uploader does.

## Schemas (compact)

**`road-forecast`** — `POST /api/upload/road-forecast`, filename
`road_forecast_<YYYYMMDD_HHMMZ>.json`. Server copies it to
`static/road-forecast/latest.json`. Rejected if `init_time` > 3 h old.
```jsonc
{ "init_time": "ISO-8601 Z", "model": "hrrr", "domain": "uintah_basin_roads",
  "points": [ { "lat": .., "lon": .., "name": "..",
    "forecasts": [ { "valid_time": "Z",
      "temp_2m": -2.3,        // °C — NOT Kelvin
      "precip_1hr": 0.5,      // mm
      "precip_type": "snow",  // snow|rain|mixed|none
      "wind_speed_10m": 4.2,  // m/s
      "visibility": 12.5 } ] } ] }   // km (website ×1000 → metres)
```

**`forecast_hrrr_{kvel,k74v,k4v0,ku69}_crosswind_*`** — `POST /api/upload/forecasts`,
filename `forecast_hrrr_<id>_crosswind_<YYYYMMDD_HHMMZ>.json`, one file per airport
(manifest 2.12.0: `hrrr_kvel_crosswind`, `hrrr_k74v_crosswind`, `hrrr_k4v0_crosswind`,
`hrrr_ku69_crosswind`, one schema). `--airports KVEL,K74V,K4V0,KU69` writes all four from
one fetch. The airports, their true runway headings and published designators are
`[airports.*]` in `lookups.toml`; Duchesne (KU69) has four runway ends, so eight runway
series. The KVEL shape was verified against the consumer and live producer output on
2026-08-13.
```jsonc
{ "product": "aviation_crosswind",   // literal; else the <h2> falls back to "hrrr"
  "model": "hrrr_subh",              // shown in the header when product matches
  "init_time": "Z",                  // rendered verbatim as a string
  "runway_headings_deg": [179, 359], // TOP-LEVEL, degrees true; drives every column pair
  "valid_times": ["Z", ...],         // drives row count
  "series": {
    "wind_speed_kt": [..], "wind_dir_deg": [..],
    // key = "crosswind_kt_" + String(heading).padStart(3, '0')
    "headwind_kt_179": [..], "crosswind_kt_179": [..],
    "headwind_kt_359": [..], "crosswind_kt_359": [..],
    "ceiling_ft_agl": [1300, "none", null, ..],  // optional (2.12.0): feet above ground, nearest 100
    "visibility_sm": [10.0, ..] } }              // optional (2.12.0): statute miles, to 0.1
```
`ceiling_ft_agl` is HRRR's `HGT:cloud ceiling` (above sea level) less `HGT:surface` at the
airport's grid point. `"none"` is not `null`: HRRR leaves a point with no ceiling out of the
GRIB message, so it decodes as NaN, exactly as a message that never arrived does. The
producer sends `"none"` only for an hour whose ceiling and terrain messages both came, and
`null` otherwise. An older site ignores both series. The run reaches 18 h (73 steps at
15 min); hours are fetched one at a time, cropped to `uinta_basin`.
> ⚠️ Earlier revisions of this page (inherited from the 2026-04-27 handoff)
> specified `crosswind_kt_rwy16` and `metadata.runway_headings_deg_true`. Both are
> **wrong** and render an empty table. The keys are zero-padded *headings* and
> `runway_headings_deg` is top-level.

**Every `series` array must be index-aligned with `valid_times`.** Short or
missing arrays render as `—` rather than erroring, so a misalignment looks like
partial data, not a failure.

> ⚠️ **Runway redesignation (2026-08-13).** FAA renamed KVEL 16/34 → 17/35
> (magnetic 169/349, var 10E → true 179/359). The producer now emits
> `runway_headings_deg: [179, 359]` and `*_kt_179`/`*_kt_359` keys. The website
> derives series keys dynamically, but its column headers use
> `Rwy + round(heading/10)`, which mislabels `179` as `Rwy18` — the coordinated
> website release must switch to `Math.floor(heading/10)` (`179` → `Rwy17`,
> `359` → `Rwy35`) alongside a **MAJOR `DATA_MANIFEST.json` bump**. Both sides have
> since shipped and the kvel cron is installed (`55 * * * *`).

**`forecast_nbm_airports_*`** — `POST /api/upload/forecasts`, filename
`forecast_nbm_airports_<YYYYMMDD_HHMMZ>.json`, stamped with the NBM run (manifest 2.12.0,
`nbm_airports`). NBM's calibrated chances of a low ceiling and of low visibility at the four
airports, from its station text bulletins:
```jsonc
{ "model": "nbm", "product": "airport_flight_chances", "init_time": "Z", "generated_at": "Z",
  "airports": [                       // KVEL, K74V, K4V0, KU69; one missing from both bulletins is left out
    { "id": "KVEL",
      "hourly":       { "valid_times": ["Z", ..],   // NBH: init + 1 h .. + 25 h
                        "chance_pct": { "cig_mvfr": [58, ..], "cig_ifr": [..], "cig_lifr": [..],
                                        "vis_mvfr": [..], "vis_ifr": [..], "vis_lifr": [..] } },
      "three_hourly": { "valid_times": ["Z", ..],   // NBS leads after the last hourly one
                        "chance_pct": { "cig_ifr": [..], "vis_ifr": [null, ..] } } } ] }
```
Whole percents; `null` where the bulletin prints `-99` or a blank. No `nbm_version`: neither
the path nor the header gives one. The three-hourly part has 15 or 16 steps depending on the
run hour, and NBS prints `-99` for the visibility chance at its later leads on some runs
(2026-12-08 23Z: every lead past +34 h).

**`forecast_refs_airports_*`** — `POST /api/upload/forecasts`, filename
`forecast_refs_airports_<YYYYMMDD_HHMMZ>.json`, stamped with the REFS run (manifest 2.12.0,
`refs_airports`). How many members of REFS have a low ceiling or low visibility at each
airport and lead. A count of members, never a chance:
```jsonc
{ "model": "refs", "product": "airport_flight_members", "init_time": "Z", "generated_at": "Z",
  "airports": [                                   // KVEL, K74V, K4V0, KU69
    { "id": "KVEL", "lat": 40.4408, "lon": -109.5104,
      "valid_times": ["Z", ..],                   // init + 1 h .. + 60 h (REFS has no f00)
      "members": [14, .., 13, .., 12, .., 6, ..], // from each lead's idx line, "prob fcst 0/N"
      "count": { "cig_mvfr": [1, null, ..], "cig_ifr": [..], "cig_lifr": [..],
                 "vis_mvfr": [..], "vis_ifr": [..], "vis_lifr": [..] } } ] }
```
REFS stores the share of members, packed to 0.5 %. `count = share × members / 100` is sent
only when it lies within 0.05 of a whole member (`refs_airports.WHOLE_MEMBER_TOLERANCE`, the
manifest's rule), else `null`. A lead that did not arrive stays in `valid_times` with
`members` and every count `null`.

**`airport_wx_*`** — `POST /api/upload/observations` (not `forecasts`), filename
`airport_wx_<YYYYMMDD_HHMMZ>.json`, stamped with the time of the run (manifest 2.12.0,
`observations.products.airport_wx`). The four airports' METARs of the last 12 h and KVEL's
TAF, from the Aviation Weather Center's keyless API:
```jsonc
{ "product": "airport_weather", "generated_at": "Z",
  "airports": [                                    // every airport asked for, in order
    { "id": "KVEL",
      "latest": { "time": "Z", "raw": "METAR KVEL …",       // null when no report in 12 h
                  "visibility_sm": 10.0, "visibility_at_least": true, "visibility_below": false,
                  "sky": [{ "cover": "OVC", "base_ft_agl": 2900 }],  // null: no sky group reported
                  "ceiling_ft_agl": 2900 },                 // "none": a reported sky with no ceiling
      "history": [{ "time": "Z", "ceiling_ft_agl": "none", "visibility_sm": 10.0 }, ..],  // oldest first
      "taf": { "issued": "Z", "valid_from": "Z", "valid_to": "Z", "raw": "TAF KVEL …" } } ] }  // KVEL only; null when none
```
A failed METAR request sends nothing (exit 1): a file with every `latest` null would read as
four silent stations. An answer with no report for any airport (AWC's 204) is treated the same
way; one airport without a report among others that have them is sent with `latest: null`.
A `sky` layer carries only FEW, SCT, BKN, OVC, VV, CLR or SKC. A failed TAF request sends
`taf: null` and logs why. AWC's `fltCat` is
never sent. The website's `chpc_uploader.py --validate-only` cannot check this file: it holds
`observations` to the station feed's array schema.

**`ozone_week_*`** — `POST /api/upload/observations`, filename
`ozone_week_<YYYYMMDD_HHMMZ>.json`, stamped with the time of the run (manifest 2.13.0,
`observations.products.ozone_week`; website ask P40). Each ozone station's hourly readings
for 175 hours: the week ending at the newest hour any station has a reading for, and the 7
hours before it, so the page has an 8-hour mean for every hour of the week. About 14 kB.
```jsonc
{ "product": "ozone_week", "generated_at": "Z", "source": "Synoptic time series",
  "units": { "ozone": "ppb" },
  "hours": ["2026-12-10T20:00:00Z", .., "2026-12-18T02:00:00Z"],   // 175, oldest first, none skipped
  "stations": [ { "stid": "QRS", "name": "Roosevelt",
                  "ozone": [31.0, null, 29.0, ..] } ] }             // one per hour; null: no reading
```
The stations are those of the map's set (`obs_map_stids`) with a reading in the window, so
their number is not fixed. A reading goes in the slot of the UTC hour its time falls in, as
the monitor reported it: nothing is filled in, interpolated or averaged, and Synoptic's QC
flag is not applied (the station feed does not apply it either). Synoptic sends a row per
sensor and the second ozone sensor is null at most sites: a null never fills or empties an
hour, and where two sensors have a value the lower-numbered one is sent.
The series is kept between runs (`--state-dir`, default `~/basinwx-data/ozone-week`): a run
asks Synoptic for the last 6 h and adds them, so a late reading fills its hour; a first run,
a lost or unreadable copy, one last filled more than 5 h ago, or `--backfill` asks for the
whole window and rebuilds it. A failed request, or an answer with no reading, writes and
sends nothing (exit 1). As for `airport_wx`, `chpc_uploader.py --validate-only` cannot check
this file: validate it against the manifest's `ozone_week` schema.

**`forecast_hrrr_surface_layers_*`** — `POST /api/upload/forecasts`,
filename `forecast_hrrr_surface_layers_<YYYYMMDD_HHMMZ>.json`. **Schema already
pinned** at website `DATA_MANIFEST.json:487`; `product_type` enum is
`"surface_layers"`. Read the manifest; don't invent fields. Besides the five required
fields the file carries the manifest's four `optionalFields` (website ask P12):
`wind_gust_10m_ms`, `snow_depth_mm`, `cloud_cover_pct`, `rh_2m_pct`. The map draws each
one it finds under that exact name and unit, so one whose GRIB message the fetch did not
return is left out of the file, never sent as nulls. Run files are written compact (no indent,
no spaces): a 19-hour run is about 1.1 MB (2.8 MB indented, as they were until 2026-12-22),
under both body limits (nginx 32 MB, multer 10 MB). The two wind entries
in `variables` carry `frame: "earth"` (website ask P26; in the manifest since 2.5.0): the
components point to true east and north. The key is written only when the arrays carry the
mark `rotate_winds_to_earth` leaves, so a file can never claim a rotation that did not run.

**`forecast_gefs_precip_*`** — `POST /api/upload/forecasts`, filename
`forecast_gefs_precip_<YYYYMMDD_HHMMZ>.json`, one a GEFS run, about 36 KB (website ask
P32). In the manifest as `gefs_precip` since 2.8.0 and sent by a Slurm job four times a day
since 2026-12-06 (brc-data-ops `slurm/gefs_basin_precip.slurm`); no page reads it yet. The
keys answer the website's nine comments of 2026-12-05; what each number assumes
is in the docstring of `brc_tools/nwp/gefs_precip.py`.
```jsonc
{ "model": "gefs", "product": "basin_precip", "region": "uinta_basin",
  "init_time": "2026-12-04T18:00:00Z",   // same string as Clyfar's metadata.init_datetime,
                                         // same stamp in the file name
  "members": ["clyfar000", .., "clyfar030"],  // every member asked for, the website's ids and order
  "gefs_members": ["c00", "p01", .., "p30"],  // the same members under NOAA's names
  "members_missing": [],                 // ids that are null in the tables below
  "area": { "rule": "..", "max_elevation_m": 1850.0, "min_cells": 3,
    "grids": { "0p25": { "spacing_deg": 0.25, "forecast_hours": [6, 240], "count": 9,
                         "mean_elevation_m": 1681.7, "lowest_cells_instead": false,
                         "cells": [ { "lat": 40.25, "lon": -110.0, "elevation_m": 1747.5 }, .. ] },
               "0p5":  { "forecast_hours": [246, null], "count": 3, .. } } },   // null: to the end of the run
  "snow": { "ratio": 10.0, "flag": "CSNOW averaged over the six-hour window ..",
            "flag_min": 0.5, "flag_comparison": ">=", "rule": ".." },
  "units": { "precip_mm": "mm", "snow_liquid_mm": "mm", "snowfall_cm": "cm" },  // mm | cm | in only
  "six_hourly": { "window_hours": 6, "valid_time_is": "window_end",
    "forecast_hours": [6, 12, ..], "valid_times": ["Z", ..],
    "precip_mm":      { "clyfar000": [..], "clyfar017": null, .. },   // null: member did not arrive
    "snow_liquid_mm": { .. } },
  "daily": { "timezone": "America/Denver", "day_start_utc_hour": 6, "windows_in_whole_day": 4,
    "dates": ["2026-12-04", ..],         // Mountain date of the day's middle
    "start": ["Z", ..], "end": ["Z", ..],   // what each total covers, UTC
    "windows": [2, 4, 4, ..],            // under 4: a part day (only the first can be)
    "precip_mm": { "clyfar000": [..], .. }, "snowfall_cm": { .. },
    "percentiles": { "precip_mm": { "p10": [..], "p50": [..], "p90": [..], "members": [31, ..] },
                     "snowfall_cm": { .. } },
    "exceedance": [ { "variable": "precip_mm", "threshold": 0.254, "unit": "mm",
                      "comparison": ">=", "threshold_in": 0.01, "label": "0.01 in",
                      "share": [1.0, 0.871, ..],      // 0 to 1; null when no member has the day
                      "members": [31, ..] }, .. ] } }   // how many members the share counts
```
A share is counted from the daily totals as the file carries them (rounded to 0.01), so a
reader that counts again gets the same number. The area changes at +240 h with the grid:
nine cells (mean model height 1682 m) before, three (1726 m) after. The run in this file is the newest complete
GEFS run when the job starts; Clyfar's `forecast_gefs_weather_*` files are stamped the same
way but arrive about 11 h after their run and stop out of ozone season, so the two products
are often one run apart and must not be required to match.

## Producers and their cron wrappers

| dataType / product | Producer | Wrapper (brc-data-ops `cron/`) | Bucket |
|---|---|---|---|
| `forecast_gefs_precip_*` | `scripts/export_gefs_basin_precip.py` | `run_gefs_precip_submit.sh` submits `slurm/gefs_basin_precip.slurm` | `forecasts` |
| `road-forecast` | `brc_tools/download/get_road_forecast.py` | `run_road_forecast_push.sh` | `road-forecast` |
| `forecast_hrrr_kvel_crosswind_*` | `scripts/export_hrrr_kvel_crosswind.py` | `run_hrrr_kvel_crosswind_push.sh` | `forecasts` |
| `forecast_hrrr_{k74v,k4v0,ku69}_crosswind_*` | same, `--airports K74V,K4V0,KU69` | not scheduled yet (brc-data-ops backlog O23) | `forecasts` |
| `forecast_nbm_airports_*` | `scripts/export_nbm_airports.py` | not scheduled yet (O24) | `forecasts` |
| `forecast_refs_airports_*` | `scripts/export_refs_airports.py` (env `brc-tools-2026-11`) | not scheduled yet (O25, a Slurm job) | `forecasts` |
| `forecast_hrrr_surface_layers_*` | `scripts/export_hrrr_surface_layers.py` | `run_hrrr_surface_push.sh` | `forecasts` |
| `forecast_hrrr_waypoints_*` | `scripts/export_hrrr_waypoint_forecast.py` | `run_hrrr_waypoint_push.sh` | `forecasts` |
| `forecast_hrrr_points48_*` | same, `--max-fxx 48` | `run_hrrr_points48_push.sh` | `forecasts` |
| observations + metadata | `brc_tools/download/get_map_obs.py` | *(direct crontab entry)* | `observations`, `metadata` |
| `airport_wx_*` | `scripts/export_airport_wx.py` | not scheduled yet (O26) | `observations` |
| `ozone_week_*` | `scripts/export_ozone_week.py` | `run_ozone_week_push.sh` (O33) | `observations` |

**Waypoint file: names, routes, long runs.** What the point crons send since 2026-12-05
(website 2.1.0 on both hosts, manifest 2.7.1):
- A station's `name` is its `name` in `lookups.toml` when it has one (`split_mountain` is
  shown as Jensen), else its id in title case (P30).
- `--exclude little_red_fox` leaves a group member out of the file; the group is unchanged
  for figures and case studies. The cron sets it (JRL, 2026-12-05: a RAWS site, not a place
  people know, with no readings on the site).
- `--route us40 --extra-points off_highway=altamont,neola,tabiona,bonanza` appends places
  off the group's line and writes `route` on every station (P31). A website that does not
  read `route` draws every station as one line along US-40: never send extra points to a
  host older than 2.1.0.
- `--max-fxx 48 --file-prefix forecast_hrrr_points48` sends the newest 00/06/12/18Z run whose
  f48 is published, as `forecast_hrrr_points48_us40_dense_<init>Z.json` (P13, manifest
  `hrrr_points48`). The website serves the newest `forecast_hrrr_waypoints_us40_dense_*`
  file as the hourly town forecast, so the exporter refuses to upload a long run under that
  name. f48 reaches S3 105–117 min after init (2026-12-04).

**RRFS (`.dev` only; website ask P43, manifest `rrfs_surface_layers`).**
`export_hrrr_surface_layers.py --model rrfs` writes the same schema with `"model": "rrfs"` to
`forecast_rrfs_surface_layers_<init>.json` and `forecast_rrfs_surface_layers_index.json`. It
needs env `brc-tools-2026-11`. RRFS has hourly files for its 00/03/…/21Z runs to f18, and for
the 00/06/12/18Z runs to f84, so a long run is exported twice under one name: with the default
`--max-fxx 18` when f18 is up, and again with `--max-fxx 84`. Three rules follow:

- A run whose `--max-fxx` file is not on AWS is refused (exit 1) before anything is written.
- A run whose file in `--output-dir` already goes past `--max-fxx` is not fetched again: the
  longer file is kept, listed and sent as it is. So an f18 export that steps back a cycle
  cannot put 19 hours where 85 were.
- `--index-runs N` makes the index list N runs: this export's, then the newest of those the
  index in `--output-dir` already lists. Without it the index lists this export's runs alone
  (HRRR's hourly job), and a long run would leave the website's picker at the next export.
- When the upload fails on the primary, the index in `--output-dir` is put back as it was. The
  primary keeps its earlier index, and a later export does not list a run that host never got.

An 85-hour run is 4.8 MB (12.1 MB when the files were indented), peaks at 7.0 GB of memory
and takes 4½ min; a 19-hour run is 1.1 MB, 2.1 GB and about a minute (notch137, 2026-12-22).
The schedule and the pin to `.dev` are brc-data-ops' (`docs/OPS-BACKLOG.md`, O9).

`run_hrrr_waypoint_push.sh` is **not** the road-forecast job — it emits a
different product into `forecasts`. Easy to conflate; don't.

The wrappers default to conda env **`brc-tools-2026`** (road, waypoint and KVEL jobs). The
surface-layers job runs on **`brc-tools-2026-11`** as a pilot since 2026-11-21, and the obs
job on `clyfar-nov2025`. Schedules, in local time: `docs/CHPC-REFERENCE.md`. There is no
`brc-tools` env;
under `set -euo pipefail` a wrong name aborts the wrapper into its log with no
other symptom.

**Cadence.** `road-forecast` must run **hourly** — the website rejects the file
outright once `init_time` is over 3 h old, and HRRR availability already eats
~1.6 h of that. A 3-hourly job that slips by minutes is permanently rejected.

### Prove a producer before installing its cron

```bash
conda activate brc-tools-2026 && cd ~/gits/brc-tools
python -m brc_tools.download.get_road_forecast --dry-run
python scripts/export_hrrr_kvel_crosswind.py --dry-run --airport KVEL --product subh --max-fxx 6   # on a compute node at 18 h
python scripts/export_hrrr_surface_layers.py --run-count 1   # no --dry-run flag; omitting --upload is equivalent

# then validate against the pinned schema using the website's own validator
cd ~/gits/ubair-website
python3 scripts/chpc_uploader.py --data-type road-forecast \
        --file ~/.cache/brc-tools/basinwx/road_forecast_*.json --validate-only
```

Schema validation catches **structural** errors, not unit errors: `temp_2m` is
typed `[number, null]` with no range bound, so Kelvin passes. Eyeball the values
(−30…45, not 240…320).

### The `.dev` pin rule

A wrapper carries `export BASINWX_API_URLS="https://basinwx.dev"` **if and only
if** its website-side consumer is on the website's `dev` branch but not yet on
`ops`. Unpin in the brc-tools PR that follows the dev→ops promotion carrying that
consumer. A pin is therefore a visible marker for "this dataType runs ahead of
production", and nothing can reach `.com` before `.com` can render it — uploading
a dataType `ops` does not list returns 400.

Unpinned wrappers fall through to `~/.config/ubair-website/website_urls`, which
already reads `https://basinwx.com,https://basinwx.dev`.

As of 2026-08-13 (website v1.5.0 promoted every pending consumer to `ops`)
**no wrapper carries a pin**. The rule above still governs any future
ahead-of-production dataType.

## Status

This page is the **contract reference**, folded from the 2026-04-27 and
2026-08-13 website handoffs. Remaining producer/fan-out work is tracked in
[../WISHLIST-TASKS.md](../WISHLIST-TASKS.md).

Hard rules: temperatures in °C (not Kelvin); never invent dataTypes without a
website-side PR; don't regress the observations channel.

Wind components in every HRRR product are **earth-relative** (east/north) since
brc-tools #78; #83 takes the rotation from the grid the GRIB declares.

Closed gap: `clyfar/export/to_basinwx.py` now fans out through `send_json_to_all` and
reads the plural `BASINWX_API_URLS` (the singular form is a last-resort fallback), so
Clyfar's forecasts, images and LLM outlooks reach both hosts.
