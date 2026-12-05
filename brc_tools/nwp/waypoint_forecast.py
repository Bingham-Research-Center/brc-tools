"""Build HRRR waypoint-forecast JSON payloads for the BasinWX website."""

from __future__ import annotations

import datetime as dt
import logging
from typing import Iterable, Mapping, Sequence

import numpy as np
import xarray as xr

from brc_tools.nwp.derived import add_wind_fields, pa_to_hpa, rotate_winds_to_earth, temp_K_to_C
from brc_tools.nwp.point_extract import extract_point_series, valid_times_iso
from brc_tools.nwp.source import NWPSource, load_lookups

logger = logging.getLogger(__name__)

DEFAULT_REGION = "uinta_basin"
DEFAULT_FORECAST_HOURS = tuple(range(0, 19))

SOURCE_VARIABLES = [
    "temp_2m",
    "dewpoint_2m",
    "wind_u_10m",
    "wind_v_10m",
    "rh_2m",
    "mslp",
    "precip_1hr",
]

FIELD_SPECS: dict[str, dict[str, object]] = {
    "temp_2m_c": {
        "source": "temp_2m",
        "label": "Temperature",
        "units": "Celsius",
        "precision": 1,
        "transform": "K_to_C",
    },
    "dewpoint_2m_c": {
        "source": "dewpoint_2m",
        "label": "Dewpoint",
        "units": "Celsius",
        "precision": 1,
        "transform": "K_to_C",
    },
    "wind_speed_10m_ms": {
        "source": "wind_speed_10m",
        "label": "Wind Speed",
        "units": "m/s",
        "precision": 1,
        "transform": None,
    },
    "wind_dir_10m_deg": {
        "source": "wind_dir_10m",
        "label": "Wind Direction",
        "units": "deg_true",
        "precision": 0,
        "transform": None,
    },
    "rh_2m_pct": {
        "source": "rh_2m",
        "label": "Relative Humidity",
        "units": "percent",
        "precision": 0,
        "transform": None,
    },
    "mslp_hpa": {
        "source": "mslp",
        "label": "Mean Sea-Level Pressure",
        "units": "hPa",
        "precision": 1,
        "transform": "pa_to_hpa",
    },
    "rainfall_1h_mm": {
        "source": "precip_1hr",
        "label": "Rainfall",
        "units": "mm",
        "precision": 1,
        "transform": None,
    },
}


def fetch_waypoint_dataset(
    *,
    init_time: dt.datetime,
    forecast_hours: Iterable[int],
    region: str = DEFAULT_REGION,
    source: NWPSource | None = None,
) -> xr.Dataset:
    """Fetch the HRRR surface variables needed for the waypoint payload."""
    src = source or NWPSource("hrrr")
    ds = src.fetch(
        init_time=init_time,
        forecast_hours=list(forecast_hours),
        variables=SOURCE_VARIABLES,
        region=region,
    )
    # HRRR u/v are grid-relative; wind_dir_10m_deg is published as "deg_true".
    # Rotated by the grid the fetched GRIB declares (see rotate_winds_to_earth).
    return add_wind_fields(rotate_winds_to_earth(ds, "wind_u_10m", "wind_v_10m"))


def build_waypoint_payload(
    ds: xr.Dataset,
    *,
    group: str,
    init_time: dt.datetime,
    forecast_hours: Iterable[int],
    region: str = DEFAULT_REGION,
    field_specs: dict[str, dict[str, object]] | None = None,
    route: str | None = None,
    extra_points: Mapping[str, Sequence[str]] | None = None,
    exclude: Sequence[str] = (),
) -> dict[str, object]:
    """Serialise a HRRR dataset into the BasinWX waypoint-forecast JSON shape.

    ``stations`` holds the group's members in group order, less any in ``exclude``:
    a group serves figures and case studies too, and a reader of this file may not
    want every member (an id that is not in the group is an error, not a no-op).
    ``extra_points`` adds
    places that are not on the group's line: a mapping of route label to waypoint ids
    (any waypoint in ``lookups.toml``, landmarks included, since nothing here needs a
    paired station). They follow the group, in the order given. Every station then
    carries ``route``: the group's members get ``route``, which must be named, and
    each extra gets its own label. A reader that draws the stations as one line can
    then keep to one route. Without ``route`` and ``extra_points`` the payload has no
    ``route`` key and is what it was before.
    """
    lookups = load_lookups()
    group_cfg = lookups.get("waypoint_groups", {}).get(group)
    if group_cfg is None:
        raise ValueError(f"Unknown waypoint group {group!r}")
    all_waypoints = lookups.get("waypoints", {})
    not_members = sorted(set(exclude) - set(group_cfg))
    if not_members:
        raise ValueError(f"exclude names waypoints that are not in {group!r}: {not_members}")
    kept = [name for name in group_cfg if name not in set(exclude)]
    if not kept:
        raise ValueError(f"exclude leaves no station of {group!r}")
    members = _routed_members(kept, all_waypoints, route, extra_points or {})

    specs = field_specs or FIELD_SPECS
    init_utc = _ensure_utc(init_time)
    # Hours come from the dataset, like build_surface_payload: NWPSource.fetch drops an
    # hour that never arrived, and a requested-hours list would then sit one step out
    # of line with valid_times and every forecast series.
    hours = _dataset_forecast_hours(ds, init_utc)
    missing = sorted({int(h) for h in forecast_hours} - set(hours))
    if missing:
        logger.warning("Waypoint payload %s: hours %s missing from the dataset", group, missing)

    stations_out: list[dict[str, object]] = []
    for wp_name, wp_route in members:
        wp = all_waypoints[wp_name]
        raw_series = extract_point_series(
            ds,
            wp["lat"],
            wp["lon"],
            variables=SOURCE_VARIABLES + ["wind_speed_10m", "wind_dir_10m"],
        )
        forecasts = _convert_series(raw_series, specs)
        station: dict[str, object] = {
            "id": wp_name,
            "name": display_name(wp_name, wp),
            "lat": float(wp["lat"]),
            "lon": float(wp["lon"]),
            "elevation_m": float(wp.get("elevation_m", float("nan")))
            if wp.get("elevation_m") is not None
            else None,
            "reference_stid": wp.get("reference_stid"),
        }
        if wp_route is not None:
            station["route"] = wp_route
        station["forecasts"] = forecasts
        stations_out.append(station)

    variable_meta = {
        name: {
            "label": spec["label"],
            "units": spec["units"],
            "precision": spec["precision"],
        }
        for name, spec in specs.items()
    }

    payload: dict[str, object] = {
        "model": "hrrr",
        "product": "waypoint_forecast",
        "group": group,
        "region": region,
        "init_time": _isoformat_utc(init_utc),
        "generated_at": _isoformat_utc(dt.datetime.now(dt.timezone.utc)),
        "forecast_hours": hours,
        "valid_times": valid_times_iso(ds),
        "variables": variable_meta,
        "stations": stations_out,
    }
    return payload


def display_name(waypoint_id: str, waypoint: Mapping[str, object]) -> str:
    """The name a reader shows for a waypoint: its ``name`` in ``lookups.toml`` when it
    has one, else the id in title case (``fort_duchesne`` -> ``Fort Duchesne``)."""
    name = waypoint.get("name")
    return str(name) if name else waypoint_id.replace("_", " ").title()


def _routed_members(
    group_members: Sequence[str],
    all_waypoints: Mapping[str, object],
    route: str | None,
    extra_points: Mapping[str, Sequence[str]],
) -> list[tuple[str, str | None]]:
    """(waypoint id, route label or None) for every station, group first."""
    if extra_points and not route:
        raise ValueError("extra_points needs route: a label for the group's own stations")
    members: list[tuple[str, str | None]] = [(name, route) for name in group_members]
    for label, names in extra_points.items():
        if label == route:
            raise ValueError(f"extra_points route {label!r} is the group's own route")
        members.extend((name, label) for name in names)
    ids = [name for name, _ in members]
    unknown = sorted({name for name in ids if name not in all_waypoints})
    if unknown:
        raise ValueError(f"Unknown waypoints {unknown}")
    repeated = sorted({name for name in ids if ids.count(name) > 1})
    if repeated:
        raise ValueError(f"Waypoints listed twice: {repeated}")
    names = [display_name(name, all_waypoints[name]) for name in ids]
    clashes = sorted({name for name in names if names.count(name) > 1})
    if clashes:
        raise ValueError(f"Two stations would be shown as {clashes}")
    return members


def _convert_series(
    raw: dict[str, list[float | None]],
    specs: dict[str, dict[str, object]],
) -> dict[str, list[float | None]]:
    out: dict[str, list[float | None]] = {}
    for output_name, spec in specs.items():
        source = spec["source"]
        series = raw.get(source)
        if series is None:
            continue
        transform = spec.get("transform")
        precision = int(spec.get("precision", 1))
        converted: list[float | None] = []
        for value in series:
            if value is None:
                converted.append(None)
                continue
            if transform == "K_to_C":
                converted.append(round(float(temp_K_to_C(value)), precision))
            elif transform == "pa_to_hpa":
                converted.append(round(float(pa_to_hpa(value)), precision))
            else:
                converted.append(round(float(value), precision))
        out[output_name] = converted
    return out


def _dataset_forecast_hours(ds: xr.Dataset, init_utc: dt.datetime) -> list[int]:
    """Lead hours of the dataset's own ``time`` axis, relative to ``init_utc``."""
    if "time" not in ds.coords:
        return []
    init_np = np.datetime64(init_utc.replace(tzinfo=None), "s")
    return [
        int((value - init_np) / np.timedelta64(1, "h"))
        for value in np.atleast_1d(ds["time"].values)
    ]


def _ensure_utc(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def _isoformat_utc(value: dt.datetime) -> str:
    return _ensure_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")
