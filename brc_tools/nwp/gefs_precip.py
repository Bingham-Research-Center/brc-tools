"""Basin-floor precipitation and snowfall from the GEFS ensemble, member by member.

One value for the Uinta Basin floor per member and six-hour window, then daily totals
and the share of members over a set of thresholds. It is deliberately not a point
forecast: a 0.25 degree cell is about 28 km across, the Basin floor is nine of them, and
two neighbouring towns share one. A point forecast is HRRR's (or RRFS's) job; GEFS says
what the Basin as a whole may get over two weeks.

What each number is, and what it assumes:

* **Area value**: the mean over the grid cells inside the region whose *model* terrain
  is below ``max_elevation_m`` (1850 m, the split Clyfar uses between Basin floor and
  high ground). A mean, not a median, so that amounts add up over time and over cells.
* **Six-hour amounts**: GEFS's own precipitation bucket at leads that are multiples of
  six (``precip_bucket`` in ``lookups.toml``). The grid is 0.25 degrees to +240 h and
  0.5 degrees after; each has its own mask.
* **Snow**: GEFS has no snowfall message. A cell's precipitation counts as snow in a
  window where its categorical-snow flag (the window's average, 0 to 1) is at least 0.5.
  Depth is that liquid times a fixed ratio (10:1). The ratio is an assumption, written
  into the payload; the liquid amount is sent beside it.
* **Days** run 06 UTC to 06 UTC, the nearest a six-hourly series gets to a Mountain
  calendar day: midnight to midnight under MDT, 11 pm to 11 pm under MST. A day is
  labelled with the Mountain date of its middle. The first is the rest of the day the
  run starts in (one to four windows, counted in ``daily.windows``); after it only
  whole days are reported.
* **Share over a threshold**: the fraction of the members that have that day, at or
  over the amount. Thresholds are defined in inches, the unit the public reads, and
  carried in metric too. It is a count of members, not a calibrated probability.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

import numpy as np
import xarray as xr

from brc_tools.nwp.source import NWPSource, load_lookups

logger = logging.getLogger(__name__)

DEFAULT_REGION = "uinta_basin"
#: Model terrain below this is Basin floor (Clyfar's `elevation_threshold`).
DEFAULT_MAX_ELEVATION_M = 1850.0
#: Fewer cells than this under the threshold and the lowest ones are taken instead, so
#: a coarse grid (0.5 degrees has 20 cells in the region) still gives an area value.
MIN_CELLS = 3
WINDOW_HOURS = 6
#: Last lead on the 0.25 degree grid; later leads are 0.5 degrees.
FINE_GRID_MAX_FXX = 240
DEFAULT_MAX_FXX = 384
DEFAULT_SNOW_RATIO = 10.0
SNOW_FLAG_MIN = 0.5
DAY_START_UTC_HOUR = 6
LOCAL_TZ = "America/Denver"
MM_PER_INCH = 25.4
#: (variable, inches). Precipitation is liquid; snowfall is depth.
DEFAULT_THRESHOLDS_IN: tuple[tuple[str, float], ...] = (
    ("precip", 0.01),
    ("precip", 0.1),
    ("precip", 0.4),
    ("snowfall", 1.0),
    ("snowfall", 4.0),
)
PERCENTILES = (10, 50, 90)
SOURCE_VARIABLES = ["precip_bucket", "categorical_snow"]


# ── area ──────────────────────────────────────────────────────────────────────


def basin_floor_mask(
    terrain: xr.DataArray,
    *,
    max_elevation_m: float = DEFAULT_MAX_ELEVATION_M,
    min_cells: int = MIN_CELLS,
) -> xr.DataArray:
    """True where the model terrain is Basin floor.

    Cells below ``max_elevation_m``; when fewer than ``min_cells`` qualify, the
    ``min_cells`` lowest cells instead. ``terrain`` is 2-D (a ``time`` axis of length
    one is dropped).
    """
    z = terrain.squeeze(drop=True)
    if z.ndim != 2:
        raise ValueError(f"terrain must be 2-D, got dims {terrain.dims}")
    if not bool(np.isfinite(z).any()):
        raise ValueError("terrain has no finite values")
    mask = z < max_elevation_m
    if int(mask.sum()) < min_cells:
        finite = np.sort(z.values[np.isfinite(z.values)])
        cutoff = finite[min(min_cells, finite.size) - 1]
        mask = z <= cutoff
    return mask.rename("basin_floor")


def area_mean(field: xr.DataArray, mask: xr.DataArray) -> xr.DataArray:
    """Mean of ``field`` over the masked cells, one value per time.

    A time at which any masked cell is missing is NaN: a mean over the cells that
    happened to arrive is a different area.
    """
    spatial = [d for d in field.dims if d != "time"]
    if any(field.sizes[d] != mask.sizes.get(d) or not np.array_equal(field[d], mask[d])
           for d in spatial):
        raise ValueError("field and mask are not on the same grid")
    inside = field.where(mask)
    complete = inside.notnull().sum(dim=spatial) == int(mask.sum())
    return inside.mean(dim=spatial, skipna=True).where(complete)


def member_series(
    ds: xr.Dataset, mask: xr.DataArray, *, snow_flag_min: float = SNOW_FLAG_MIN
) -> xr.Dataset:
    """Area-mean six-hour precipitation and snow liquid (mm) for one member.

    ``ds`` holds ``precip_bucket`` (kg m-2, i.e. mm) and ``categorical_snow`` on
    (time, y, x), at six-hourly leads only. Snow liquid is decided cell by cell, before
    the mean: a window can be snow on the benches and rain on the river.
    """
    precip = ds["precip_bucket"].astype(float).clip(min=0.0)
    flag = ds["categorical_snow"].astype(float)
    snow = precip.where(flag >= snow_flag_min, 0.0).where(flag.notnull() & precip.notnull())
    return xr.Dataset(
        {"precip_mm": area_mean(precip, mask), "snow_liquid_mm": area_mean(snow, mask)}
    )


# ── time ──────────────────────────────────────────────────────────────────────


def six_hourly_leads(max_fxx: int = DEFAULT_MAX_FXX) -> tuple[list[int], list[int]]:
    """Leads on the fine grid and on the coarse one: (6..240, 246..max_fxx)."""
    leads = list(range(WINDOW_HOURS, int(max_fxx) + 1, WINDOW_HOURS))
    return (
        [h for h in leads if h <= FINE_GRID_MAX_FXX],
        [h for h in leads if h > FINE_GRID_MAX_FXX],
    )


def forecast_days(
    valid_end: Sequence[dt.datetime], *, tz: str = LOCAL_TZ
) -> list[tuple[str, list[int]]]:
    """The days of a six-hourly series: (local date, indices of its windows).

    ``valid_end`` are the UTC ends of six-hour windows. A day is the four windows
    ending 12, 18, 00 and 06 UTC, and is named by the local date of its middle (18 UTC).
    The day the run starts in comes first with the windows it has left (one to four):
    what falls from the run's start to the end of that day, which is where tonight's
    storm is. After it only whole days are given: a day cut short by the end of the
    run, or with a window missing from the list, is left out, since its total would
    read as a dry day.
    """
    ends = [_ensure_utc(t) for t in valid_end]
    if not ends:
        return []
    index = {t: i for i, t in enumerate(ends)}
    zone = ZoneInfo(tz)
    per_day = 24 // WINDOW_HOURS
    step = dt.timedelta(hours=WINDOW_HOURS)

    def day_start(end: dt.datetime) -> dt.datetime:
        begin = end - step
        start = begin.replace(hour=DAY_START_UTC_HOUR, minute=0, second=0, microsecond=0)
        return start if begin >= start else start - dt.timedelta(days=1)

    days: list[tuple[str, list[int]]] = []
    first = day_start(ends[0])
    for start in sorted({day_start(t) for t in ends}):
        wanted = [start + step * (k + 1) for k in range(per_day)]
        if start == first:
            wanted = [w for w in wanted if w >= ends[0]]      # what the run has left of it
        if all(w in index for w in wanted):
            label = (start + dt.timedelta(hours=12)).astimezone(zone).date().isoformat()
            days.append((label, [index[w] for w in wanted]))
    return days


def daily_totals(values: Sequence[float | None], days: Sequence[tuple[str, list[int]]]) -> list[float | None]:
    """Sum a six-hourly series over each day; a day with a missing window is None."""
    out: list[float | None] = []
    for _, idx in days:
        chunk = [values[i] for i in idx]
        out.append(None if any(v is None or not np.isfinite(v) for v in chunk) else float(sum(chunk)))
    return out


# ── ensemble ──────────────────────────────────────────────────────────────────


def share_at_or_over(
    totals_by_member: Mapping[str, Sequence[float | None]], threshold: float, n_days: int
) -> tuple[list[float | None], list[int]]:
    """Per day: the fraction of members at or over ``threshold``, and how many members
    had that day. No members, no share (None), never zero."""
    shares: list[float | None] = []
    counts: list[int] = []
    for day in range(n_days):
        have = [m[day] for m in totals_by_member.values() if m[day] is not None]
        counts.append(len(have))
        shares.append(round(sum(v >= threshold for v in have) / len(have), 3) if have else None)
    return shares, counts


def percentiles_by_day(
    totals_by_member: Mapping[str, Sequence[float | None]], n_days: int, precision: int
) -> dict[str, list[float | None]]:
    out: dict[str, list[float | None]] = {f"p{p}": [] for p in PERCENTILES}
    for day in range(n_days):
        have = [m[day] for m in totals_by_member.values() if m[day] is not None]
        for p in PERCENTILES:
            out[f"p{p}"].append(round(float(np.percentile(have, p)), precision) if have else None)
    return out


def thresholds_table(
    thresholds_in: Iterable[tuple[str, float]] = DEFAULT_THRESHOLDS_IN,
) -> list[dict[str, object]]:
    """Thresholds with their metric twin: mm for precipitation, cm for snowfall."""
    table: list[dict[str, object]] = []
    for variable, inches in thresholds_in:
        if variable == "precip":
            table.append({"variable": "precip", "threshold_in": inches,
                          "threshold_mm": round(inches * MM_PER_INCH, 3)})
        elif variable == "snowfall":
            table.append({"variable": "snowfall", "threshold_in": inches,
                          "threshold_cm": round(inches * MM_PER_INCH / 10.0, 3)})
        else:
            raise ValueError(f"threshold variable must be precip or snowfall, got {variable!r}")
    return table


# ── payload ───────────────────────────────────────────────────────────────────


def build_payload(
    series_by_member: Mapping[str, Mapping[str, Sequence[float | None]]],
    *,
    init_time: dt.datetime,
    forecast_hours: Sequence[int],
    area: Mapping[str, object],
    members_requested: Sequence[str],
    snow_ratio: float = DEFAULT_SNOW_RATIO,
    thresholds_in: Iterable[tuple[str, float]] = DEFAULT_THRESHOLDS_IN,
    region: str = DEFAULT_REGION,
) -> dict[str, object]:
    """The JSON-ready product from each member's six-hourly ``precip_mm`` and
    ``snow_liquid_mm`` (lists aligned with ``forecast_hours``; None where missing)."""
    init_utc = _ensure_utc(init_time)
    valid_end = [init_utc + dt.timedelta(hours=int(h)) for h in forecast_hours]
    days = forecast_days(valid_end)
    n_days = len(days)
    members = [m for m in members_requested if m in series_by_member]

    six_precip = {m: _rounded(series_by_member[m]["precip_mm"], 2) for m in members}
    six_snow = {m: _rounded(series_by_member[m]["snow_liquid_mm"], 2) for m in members}
    day_precip = {m: _rounded(daily_totals(series_by_member[m]["precip_mm"], days), 2) for m in members}
    day_snow_liquid = {m: daily_totals(series_by_member[m]["snow_liquid_mm"], days) for m in members}
    # liquid mm x ratio = depth mm; /10 for cm
    day_snow_cm = {
        m: [None if v is None else round(v * snow_ratio / 10.0, 2) for v in vals]
        for m, vals in day_snow_liquid.items()
    }

    exceedance: list[dict[str, object]] = []
    for row in thresholds_table(thresholds_in):
        if row["variable"] == "precip":
            shares, counts = share_at_or_over(day_precip, float(row["threshold_mm"]), n_days)
        else:
            shares, counts = share_at_or_over(day_snow_cm, float(row["threshold_cm"]), n_days)
        exceedance.append({**row, "share": shares, "members": counts})

    return {
        "model": "gefs",
        "product": "basin_precip",
        "region": region,
        "init_time": _iso(init_utc),
        "generated_at": _iso(dt.datetime.now(dt.timezone.utc)),
        "members": members,
        "members_missing": [m for m in members_requested if m not in series_by_member],
        "area": dict(area),
        "snow": {
            "ratio": snow_ratio,
            "flag_min": SNOW_FLAG_MIN,
            "rule": (
                "precipitation of a grid cell counts as snow in a six-hour window whose "
                "categorical-snow flag is at least flag_min; depth = liquid x ratio"
            ),
        },
        "units": {"precip_mm": "mm", "snow_liquid_mm": "mm", "snowfall_cm": "cm", "share": "fraction of members"},
        "six_hourly": {
            "window_hours": WINDOW_HOURS,
            "forecast_hours": [int(h) for h in forecast_hours],
            "valid_times": [_iso(t) for t in valid_end],
            "precip_mm": six_precip,
            "snow_liquid_mm": six_snow,
        },
        "daily": {
            "timezone": LOCAL_TZ,
            "day_start_utc_hour": DAY_START_UTC_HOUR,
            "dates": [date for date, _ in days],
            # Six-hour windows in each day's total: 4, but 1 to 4 for the first day,
            # which runs from the start of the run to the end of that day.
            "windows": [len(idx) for _, idx in days],
            "precip_mm": day_precip,
            "snowfall_cm": day_snow_cm,
            "percentiles": {
                "precip_mm": percentiles_by_day(day_precip, n_days, 2),
                "snowfall_cm": percentiles_by_day(day_snow_cm, n_days, 2),
            },
            "exceedance": exceedance,
        },
    }


# ── fetch ─────────────────────────────────────────────────────────────────────


def fetch_masks(
    init_time: dt.datetime,
    *,
    region: str = DEFAULT_REGION,
    max_elevation_m: float = DEFAULT_MAX_ELEVATION_M,
    coarse: bool = True,
) -> dict[str, xr.DataArray]:
    """Basin-floor masks from the control member's terrain at f000, per grid
    (``"0p25"`` and, with ``coarse``, ``"0p5"``). Terrain is written at f000 only."""
    src = NWPSource("gefs", member="c00")
    masks: dict[str, xr.DataArray] = {}
    for key, product in (("0p25", "atmos.25"), ("0p5", "atmos.5")):
        if key == "0p5" and not coarse:
            continue
        ds = src.fetch(
            init_time=init_time, forecast_hours=[0], variables=["terrain_height"],
            region=region, product=product,
        )
        masks[key] = basin_floor_mask(ds["terrain_height"], max_elevation_m=max_elevation_m)
    return masks


def fetch_member_series(
    member: str,
    init_time: dt.datetime,
    masks: Mapping[str, xr.DataArray],
    *,
    max_fxx: int = DEFAULT_MAX_FXX,
    region: str = DEFAULT_REGION,
) -> dict[str, list[float | None]]:
    """One member's six-hourly area series to ``max_fxx``, aligned with
    ``six_hourly_leads``; a lead that did not arrive is None."""
    src = NWPSource("gefs", member=member)
    fine, coarse = six_hourly_leads(max_fxx)
    init_np = np.datetime64(_ensure_utc(init_time).replace(tzinfo=None), "s")
    out = {"precip_mm": [], "snow_liquid_mm": []}
    for key, leads in (("0p25", fine), ("0p5", coarse)):
        if not leads:
            continue
        values: dict[int, tuple[float, float]] = {}
        try:
            ds = src.fetch(
                init_time=init_time, forecast_hours=leads, variables=SOURCE_VARIABLES, region=region,
            )
            if all(v in ds for v in SOURCE_VARIABLES):
                series = member_series(ds, masks[key])
                hours = ((ds["time"].values.astype("datetime64[s]") - init_np)
                         / np.timedelta64(1, "h")).astype(int)
                for i, hour in enumerate(hours):
                    values[int(hour)] = (
                        float(series["precip_mm"].values[i]),
                        float(series["snow_liquid_mm"].values[i]),
                    )
        except Exception as exc:  # one member's bad grid must not sink the run
            logger.warning("GEFS %s %s leads failed: %s", member, key, exc)
        for hour in leads:
            precip, snow = values.get(hour, (np.nan, np.nan))
            out["precip_mm"].append(float(precip) if np.isfinite(precip) else None)
            out["snow_liquid_mm"].append(float(snow) if np.isfinite(snow) else None)
    return out


def area_description(
    masks: Mapping[str, xr.DataArray], *, region: str, max_elevation_m: float
) -> dict[str, object]:
    return {
        "region": region,
        "rule": "mean of the grid cells whose model terrain is below max_elevation_m",
        "max_elevation_m": max_elevation_m,
        "cells": {key: int(mask.sum()) for key, mask in masks.items()},
        "grid": "0.25 degrees to +240 h, 0.5 degrees after",
    }


def gefs_members() -> list[str]:
    return list(load_lookups()["models"]["gefs"]["members"])


def _rounded(values: Sequence[float | None], precision: int) -> list[float | None]:
    return [None if v is None or not np.isfinite(v) else round(float(v), precision) for v in values]


def _ensure_utc(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def _iso(value: dt.datetime) -> str:
    return _ensure_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")
