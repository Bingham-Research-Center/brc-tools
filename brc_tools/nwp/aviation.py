"""Airport-relative HRRR payloads for the BasinWX aviation page: runway winds, ceiling
and visibility.

Fetches HRRR 10 m wind, gust, cloud ceiling, terrain height and visibility through
``NWPSource``, which keeps the native 15-min time axis of the ``subh`` product (GH #82)
and pins the instantaneous 10 m wind there (``subh`` also ships 5-min averages of it).
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from collections.abc import Iterable

import numpy as np
import xarray as xr

from brc_tools.nwp._crop import nearest_point_value
from brc_tools.nwp.derived import (
    KT_PER_MS,
    crosswind_kt,
    headwind_kt,
    rotate_winds_to_earth,
    wind_direction,
    wind_speed,
)
from brc_tools.nwp.source import NWPSource, load_lookups

LOG = logging.getLogger(__name__)

DEFAULT_PRODUCT = "subh"
#: HRRR ``subh`` f18 reaches S3 with f06 (84-117 min after init), so 18 h costs no freshness.
DEFAULT_MAX_FXX = 18
AIRPORT_VARIABLES = ("wind_u_10m", "wind_v_10m", "wind_gust_10m")
#: Ceiling (m above SEA LEVEL), the model surface it is measured down to, and visibility.
CEILING_VARIABLES = ("cloud_ceiling", "terrain_height", "visibility")
#: Per-step flag ``fetch_airport_winds`` adds: did the hour's ceiling and terrain messages
#: both arrive? HRRR leaves a point with no ceiling out of the message, so it decodes as
#: NaN, and so does a message that never came. Only the flag tells the two apart.
CEILING_ARRIVED = "ceiling_arrived"
#: The 10 m wind components. Without both at some hour there is no crosswind to send.
WIND_COMPONENTS = ("wind_u_10m", "wind_v_10m")
FT_PER_M = 3.28084
M_PER_STATUTE_MILE = 1609.344
#: The airports of the BasinWX aviation page: the manifest's id enum, in its order.
BASINWX_AIRPORTS = ("KVEL", "K74V", "K4V0", "KU69")
#: The crop every hour is cut to before the next is fetched: all four airports lie inside.
AIRPORT_REGION = "uinta_basin"


def fetch_airport_winds(
    *,
    init_time: dt.datetime,
    forecast_hours: Iterable[int],
    product: str = DEFAULT_PRODUCT,
    variables: Iterable[str] = AIRPORT_VARIABLES + CEILING_VARIABLES,
    region: str = AIRPORT_REGION,
) -> xr.Dataset:
    """Fetch HRRR airport fields one forecast hour at a time, cropped to ``region``.

    ``subh`` comes back on its native axis (f00 analysis, then 4 x 15 min per hour);
    ``sfc`` one step per hour. Winds are rotated to earth-relative by the grid the
    GRIB declares (runway math and "deg_true" need east/north).

    One ``NWPSource.fetch`` per hour, on purpose: Herbie reads each message at full
    CONUS size and ``fetch`` holds every one until the last arrives, then crops. Hour by
    hour the peak is one hour's messages, whatever ``forecast_hours`` is.

    An hour where nothing arrived is logged and absent from ``time``. A variable that
    did not arrive at an hour is NaN there. ``RuntimeError`` when no hour arrived at
    all, or when a 10 m wind component arrived at no hour: a file of null winds is
    never built. A ceiling (with its terrain) or a visibility that arrived at no hour is
    left out of the result, so the payload leaves its series out and sends no array of
    nulls.

    When ``cloud_ceiling`` is asked for, the result carries ``ceiling_arrived`` on
    ``time``: true where the hour's ceiling and terrain messages both came. A NaN ceiling
    means "no ceiling" only there (see ``CEILING_ARRIVED``).
    """
    source = NWPSource("hrrr")
    forecast_hours = [int(f) for f in forecast_hours]
    variables = list(variables)
    wanted = _output_names(variables)
    hours: list[xr.Dataset] = []
    seen: set[str] = set()  # what arrived at one hour or more
    ceiling_seen = False
    for fxx in forecast_hours:
        try:
            ds = source.fetch(
                init_time=init_time,
                forecast_hours=[fxx],
                variables=variables,
                product=product,
                region=region,
            )
        except (RuntimeError, ValueError) as exc:
            # RuntimeError: no message came. ValueError: the hour's messages would not
            # merge. Either way one hour is lost, never the run.
            LOG.warning("f%02d: nothing arrived (%s)", fxx, exc)
            continue
        present = next(iter(ds.data_vars))
        seen.update(name for name in wanted if name in ds)
        if "cloud_ceiling" in wanted:
            # Before the NaN fill below: afterwards a ceiling that never came looks
            # the same as a sky with no ceiling.
            arrived = "cloud_ceiling" in ds and "terrain_height" in ds
            flag = np.full(ds.sizes["time"], arrived, dtype=bool)
            ceiling_seen = ceiling_seen or arrived
        for name in wanted:
            if name not in ds:
                LOG.warning("f%02d: %s did not arrive", fxx, name)
                ds[name] = xr.full_like(ds[present], np.nan, dtype=float)
                ds[name].attrs = {}
        if "cloud_ceiling" in wanted:
            ds[CEILING_ARRIVED] = ("time", flag)
        hours.append(rotate_winds_to_earth(ds, "wind_u_10m", "wind_v_10m"))
    if not hours:
        raise RuntimeError(
            f"No HRRR {product} hour arrived for init={init_time} hours={forecast_hours}"
        )
    lost_winds = [name for name in WIND_COMPONENTS if name in wanted and name not in seen]
    if lost_winds:
        raise RuntimeError(
            f"HRRR {product} {', '.join(lost_winds)} arrived at no hour for "
            f"init={init_time} hours={forecast_hours}"
        )
    out = xr.concat(hours, dim="time", join="exact").sortby("time")
    # Never an all-null series: what came at no hour is left out, and says so.
    if "cloud_ceiling" in wanted and not ceiling_seen:
        LOG.warning("cloud ceiling or terrain arrived at no hour: no ceiling series")
        out = out.drop_vars(["cloud_ceiling", CEILING_ARRIVED])
    if "visibility" in wanted and "visibility" not in seen:
        LOG.warning("visibility arrived at no hour: no visibility series")
        out = out.drop_vars("visibility")
    return out


def _output_names(variables: Iterable[str]) -> list[str]:
    """The dataset names ``NWPSource`` gives these aliases (``output_var``)."""
    aliases = load_lookups()["aliases"]
    return [aliases[name]["output_var"] for name in variables]


def build_airport_crosswind_payload(
    ds: xr.Dataset,
    *,
    airport: str,
    init_time: dt.datetime,
    product: str = DEFAULT_PRODUCT,
) -> dict[str, object]:
    """Serialise airport-relative wind data into the BasinWX aviation JSON shape."""
    airport_cfg = _airport_config(airport)
    lat = float(airport_cfg["lat"])
    lon = float(airport_cfg["lon"])
    runway_headings = [int(h) for h in airport_cfg["runway_headings_deg"]]
    designators = _runway_designators(airport, airport_cfg, runway_headings)

    pt = nearest_point_value(ds, lat, lon, method="kdtree_2d")

    u = np.asarray(_first_var(pt, ("wind_u_10m", "u10", "UGRD")).values)
    v = np.asarray(_first_var(pt, ("wind_v_10m", "v10", "VGRD")).values)
    gust_ms = _get_gust_ms(pt)

    speed_kt = wind_speed(u, v) * KT_PER_MS
    dir_deg = wind_direction(u, v)

    variables = {
        "wind_speed_kt": {"label": "Wind Speed", "units": "kt", "precision": 1},
        "wind_dir_deg": {"label": "Wind Direction", "units": "deg_true", "precision": 0},
        "gust_kt": {"label": "Gust", "units": "kt", "precision": 1},
    }
    series: dict[str, list] = {
        "wind_speed_kt": _round_series(speed_kt, 1),
        "wind_dir_deg": _round_series(dir_deg, 0),
        "gust_kt": _round_series(
            gust_ms * KT_PER_MS if gust_ms is not None else _nan_like(u),
            1,
        ),
    }

    for heading, designator in zip(runway_headings, designators):
        cw_key = f"crosswind_kt_{heading:03d}"
        hw_key = f"headwind_kt_{heading:03d}"
        variables[cw_key] = {
            "label": f"Crosswind (Rwy {designator})",
            "units": "kt",
            "precision": 1,
        }
        variables[hw_key] = {
            "label": f"Headwind (Rwy {designator})",
            "units": "kt",
            "precision": 1,
        }
        series[cw_key] = _round_series(crosswind_kt(u, v, heading), 1)
        series[hw_key] = _round_series(headwind_kt(u, v, heading), 1)

    # Ceiling and visibility: only when the dataset has them (never all-null arrays).
    # The page derives the flight category; none is sent.
    if "cloud_ceiling" in pt.data_vars:
        variables["ceiling_ft_agl"] = {"label": "Ceiling", "units": "ft_agl", "precision": -2}
        series["ceiling_ft_agl"] = _ceiling_series(pt)
    if "visibility" in pt.data_vars:
        variables["visibility_sm"] = {"label": "Visibility", "units": "sm", "precision": 1}
        series["visibility_sm"] = _round_series(
            np.asarray(pt["visibility"].values, dtype=float) / M_PER_STATUTE_MILE, 1
        )

    valid_times, forecast_minutes = _time_axes(pt, init_time)

    return {
        "model": "hrrr_subh" if product == "subh" else "hrrr",
        "product": "aviation_crosswind",
        "airport": airport,
        "name": airport_cfg.get("name"),
        "lat": lat,
        "lon": lon,
        "elevation_m": float(airport_cfg.get("elevation_m", 0.0)),
        "runway_headings_deg": runway_headings,
        "init_time": _isoformat_utc(_ensure_utc(init_time)),
        "generated_at": _isoformat_utc(dt.datetime.now(dt.timezone.utc)),
        "valid_times": valid_times,
        "forecast_minutes": forecast_minutes,
        "variables": variables,
        "series": series,
    }


def _airport_config(airport: str) -> dict[str, object]:
    lookups = load_lookups()
    airports = lookups.get("airports", {})
    if airport not in airports:
        raise ValueError(f"Unknown airport {airport!r} in lookups.toml")
    return airports[airport]


def _runway_designators(
    airport: str, airport_cfg: dict[str, object], runway_headings: list[int]
) -> list[str]:
    """The published runway names, one per heading. Never derived from the heading:
    83 deg true is Roosevelt's Rwy 07 and 180 deg true Duchesne's Rwy 17."""
    designators = airport_cfg.get("runway_designators")
    if designators is None:
        raise ValueError(f"{airport}: lookups.toml gives no runway_designators")
    designators = [str(d) for d in designators]
    if len(designators) != len(runway_headings):
        raise ValueError(
            f"{airport}: {len(designators)} runway_designators for "
            f"{len(runway_headings)} runway_headings_deg; they must be index-aligned"
        )
    return designators


def _first_var(pt: xr.Dataset, names: tuple[str, ...]) -> xr.DataArray:
    """The first of ``names`` present: canonical (NWPSource) first, cfgrib names after."""
    for name in names:
        if name in pt.data_vars:
            return pt[name]
    raise KeyError(f"none of {names} in dataset (have {list(pt.data_vars)})")


def _get_gust_ms(pt: xr.Dataset) -> np.ndarray | None:
    for name in ("wind_gust_10m", "gust", "GUST", "i10fg", "fg10"):
        if name in pt.data_vars:
            return np.asarray(pt[name].values)
    return None


def _ceiling_series(pt: xr.Dataset) -> list[int | str | None]:
    """Ceiling in feet above ground per step, to the nearest 100 ft (half up).

    ``"none"``: the message arrived and the model has no ceiling at the point (HRRR
    leaves it out of the message, which decodes as NaN). ``None``: not known, because
    the hour's ceiling or terrain message did not arrive (``ceiling_arrived`` false or
    absent) or the terrain is not a number.
    """
    ceiling = np.atleast_1d(np.asarray(pt["cloud_ceiling"].values, dtype=float))
    if "terrain_height" in pt.data_vars:
        terrain = np.atleast_1d(np.asarray(pt["terrain_height"].values, dtype=float))
    else:
        terrain = np.full(ceiling.shape, np.nan)
    if CEILING_ARRIVED in pt.data_vars:
        arrived = np.atleast_1d(np.asarray(pt[CEILING_ARRIVED].values, dtype=bool))
    else:
        arrived = np.isfinite(ceiling)  # no flag: a NaN cannot be read as "no ceiling"
    out: list[int | str | None] = []
    for c, t, ok in zip(ceiling, terrain, arrived):
        if not ok or not np.isfinite(t):
            out.append(None)
        elif not np.isfinite(c):
            out.append("none")
        else:
            feet = max(c - t, 0.0) * FT_PER_M
            out.append(int(math.floor(feet / 100.0 + 0.5)) * 100)
    return out


def _nan_like(arr: np.ndarray) -> np.ndarray:
    out = np.empty_like(arr, dtype=float)
    out.fill(np.nan)
    return out


def _round_series(values: np.ndarray, precision: int) -> list[float | None]:
    arr = np.atleast_1d(np.asarray(values, dtype=float))
    rounded = np.round(arr, decimals=precision)
    return [
        None if not np.isfinite(v) else float(v)
        for v in rounded
    ]


def _time_axes(
    pt: xr.Dataset, init_time: dt.datetime
) -> tuple[list[str], list[int]]:
    init_utc = _ensure_utc(init_time)
    init_np = np.datetime64(init_utc.replace(tzinfo=None))
    valid_times: list[str] = []
    forecast_minutes: list[int] = []
    if "time" not in pt.coords:
        return valid_times, forecast_minutes
    for value in np.atleast_1d(pt["time"].values):
        valid_times.append(_np_isoz(value))
        delta_min = int((value - init_np) / np.timedelta64(1, "m"))
        forecast_minutes.append(delta_min)
    return valid_times, forecast_minutes


def _np_isoz(value: np.datetime64) -> str:
    seconds = value.astype("datetime64[s]").astype(int)
    return (
        dt.datetime.fromtimestamp(int(seconds), tz=dt.timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def _ensure_utc(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def _isoformat_utc(value: dt.datetime) -> str:
    return _ensure_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")
