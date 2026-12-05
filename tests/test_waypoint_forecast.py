"""Shape-level tests for the HRRR waypoint-forecast JSON payload."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest
import xarray as xr

from brc_tools.nwp.waypoint_forecast import FIELD_SPECS, build_waypoint_payload


@pytest.fixture
def basin_dataset() -> xr.Dataset:
    """Synthetic HRRR surface grid covering the Uinta Basin with 2 time steps."""
    lats = np.linspace(40.1, 40.5, 5)
    lons = np.linspace(-111.3, -109.3, 5)
    lon2d, lat2d = np.meshgrid(lons, lats)
    times = np.array(
        [np.datetime64("2026-04-24T12:00:00"),
         np.datetime64("2026-04-24T13:00:00")]
    )
    shape = (2, lat2d.shape[0], lat2d.shape[1])
    ds = xr.Dataset(
        data_vars={
            "temp_2m": (("time", "y", "x"), np.full(shape, 283.15)),
            "dewpoint_2m": (("time", "y", "x"), np.full(shape, 273.15)),
            "wind_u_10m": (("time", "y", "x"), np.full(shape, 3.0)),
            "wind_v_10m": (("time", "y", "x"), np.full(shape, 4.0)),
            "wind_speed_10m": (("time", "y", "x"), np.full(shape, 5.0)),
            "wind_dir_10m": (("time", "y", "x"), np.full(shape, 216.87)),
            "rh_2m": (("time", "y", "x"), np.full(shape, 55.0)),
            "mslp": (("time", "y", "x"), np.full(shape, 101300.0)),
            "precip_1hr": (("time", "y", "x"), np.full(shape, 0.4)),
        },
        coords={
            "time": times,
            "latitude": (("y", "x"), lat2d),
            "longitude": (("y", "x"), lon2d),
        },
    )
    return ds


def test_payload_topshape(basin_dataset):
    init = dt.datetime(2026, 4, 24, 12, 0)
    payload = build_waypoint_payload(
        basin_dataset,
        group="basin_full",
        init_time=init,
        forecast_hours=[0, 1],
    )
    assert payload["model"] == "hrrr"
    assert payload["product"] == "waypoint_forecast"
    assert payload["group"] == "basin_full"
    assert payload["init_time"] == "2026-04-24T12:00:00Z"
    assert payload["forecast_hours"] == [0, 1]
    assert len(payload["valid_times"]) == 2
    assert set(FIELD_SPECS.keys()).issubset(payload["variables"].keys())
    assert len(payload["stations"]) == 6  # basin_full


def test_payload_stations_have_forecasts(basin_dataset):
    init = dt.datetime(2026, 4, 24, 12, 0)
    payload = build_waypoint_payload(
        basin_dataset,
        group="basin_full",
        init_time=init,
        forecast_hours=[0, 1],
    )
    for station in payload["stations"]:
        assert "id" in station and "lat" in station and "lon" in station
        for field in FIELD_SPECS:
            assert field in station["forecasts"]
            assert len(station["forecasts"][field]) == 2


def test_unit_transforms(basin_dataset):
    init = dt.datetime(2026, 4, 24, 12, 0)
    payload = build_waypoint_payload(
        basin_dataset,
        group="basin_full",
        init_time=init,
        forecast_hours=[0, 1],
    )
    station = payload["stations"][0]
    # 283.15 K -> 10.0 C
    assert station["forecasts"]["temp_2m_c"][0] == pytest.approx(10.0, abs=0.05)
    # 101300 Pa -> 1013.0 hPa
    assert station["forecasts"]["mslp_hpa"][0] == pytest.approx(1013.0, abs=0.05)
    # 5 m/s wind_speed carries through unchanged
    assert station["forecasts"]["wind_speed_10m_ms"][0] == pytest.approx(5.0, abs=0.05)


def test_unknown_group_raises(basin_dataset):
    with pytest.raises(ValueError, match="Unknown waypoint group"):
        build_waypoint_payload(
            basin_dataset,
            group="definitely_not_a_group",
            init_time=dt.datetime(2026, 4, 24, 12, 0),
            forecast_hours=[0],
        )


# --- names (website P30) and routes (P31) --------------------------------------

INIT = dt.datetime(2026, 4, 24, 12, 0)
OFF_HIGHWAY = ["altamont", "neola", "tabiona", "bonanza"]


def _build(ds, **kwargs):
    return build_waypoint_payload(
        ds, group="us40_dense", init_time=INIT, forecast_hours=[0, 1], **kwargs
    )


def test_a_waypoints_name_in_lookups_replaces_the_id_in_title_case(basin_dataset):
    stations = {s["id"]: s for s in _build(basin_dataset)["stations"]}
    assert stations["split_mountain"]["name"] == "Jensen"       # the id stays
    assert stations["fort_duchesne"]["name"] == "Fort Duchesne"
    assert stations["little_red_fox"]["name"] == "Little Red Fox"   # not renamed yet
    names = [s["name"] for s in stations.values()]
    assert len(set(names)) == len(names) == 14


def test_no_route_key_unless_asked_for(basin_dataset):
    payload = _build(basin_dataset)
    assert all("route" not in station for station in payload["stations"])
    assert list(payload["stations"][0]) == [
        "id", "name", "lat", "lon", "elevation_m", "reference_stid", "forecasts",
    ]


def test_extra_points_follow_the_group_with_their_own_route(basin_dataset):
    payload = _build(basin_dataset, route="us40", extra_points={"off_highway": OFF_HIGHWAY})
    stations = payload["stations"]
    assert [s["route"] for s in stations] == ["us40"] * 14 + ["off_highway"] * 4
    assert [s["id"] for s in stations[14:]] == OFF_HIGHWAY
    assert stations[0]["id"] == "daniels_summit"                # the line is untouched
    for station in stations[14:]:
        # Landmarks and unpaired towns: a forecast, a height, and no station to draw.
        assert station["reference_stid"] is None
        assert station["elevation_m"] > 1000
        assert len(station["forecasts"]["temp_2m_c"]) == 2
    assert [s["name"] for s in stations[14:]] == ["Altamont", "Neola", "Tabiona", "Bonanza"]


def test_route_alone_labels_the_group(basin_dataset):
    stations = _build(basin_dataset, route="us40")["stations"]
    assert len(stations) == 14 and {s["route"] for s in stations} == {"us40"}


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"extra_points": {"off_highway": ["altamont"]}}, "needs route"),
        ({"route": "us40", "extra_points": {"us40": ["altamont"]}}, "group's own route"),
        ({"route": "us40", "extra_points": {"off_highway": ["nowhere_ut"]}}, "Unknown waypoints"),
        ({"route": "us40", "extra_points": {"off_highway": ["vernal"]}}, "listed twice"),
        # [waypoints.jensen] beside split_mountain, which is shown as Jensen.
        ({"route": "us40", "extra_points": {"off_highway": ["jensen"]}}, "shown as"),
    ],
)
def test_extra_points_that_cannot_be_drawn_are_refused(basin_dataset, kwargs, message):
    with pytest.raises(ValueError, match=message):
        _build(basin_dataset, **kwargs)


def test_exclude_drops_a_member_from_the_file_and_keeps_the_order(basin_dataset):
    ids = [s["id"] for s in _build(basin_dataset, exclude=["little_red_fox"])["stations"]]
    assert len(ids) == 13 and "little_red_fox" not in ids
    assert ids[4:6] == ["duchesne", "myton"]                    # its neighbours close up
    routed = _build(
        basin_dataset, exclude=["little_red_fox"], route="us40",
        extra_points={"off_highway": OFF_HIGHWAY},
    )["stations"]
    assert [s["route"] for s in routed] == ["us40"] * 13 + ["off_highway"] * 4


@pytest.mark.parametrize(
    "exclude, message",
    [(["little_red_foxx"], "not in 'us40_dense'"), (["altamont"], "not in 'us40_dense'")],
)
def test_exclude_of_a_name_that_is_not_in_the_group_is_an_error(basin_dataset, exclude, message):
    # A typo would otherwise send the station for ever without a word.
    with pytest.raises(ValueError, match=message):
        _build(basin_dataset, exclude=exclude)


# --- the exporter's command line ------------------------------------------------


@pytest.fixture(scope="module")
def exporter():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "export_hrrr_waypoint_forecast.py"
    spec = importlib.util.spec_from_file_location("_export_hrrr_waypoint_forecast", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_hourly_file_name_is_unchanged(exporter, tmp_path):
    init = dt.datetime(2026, 12, 4, 12, tzinfo=dt.timezone.utc)
    assert exporter._output_path(tmp_path, init, "us40_dense").name == \
        "forecast_hrrr_waypoints_us40_dense_20261204_1200Z.json"
    assert exporter._output_path(tmp_path, init, "us40_dense", "forecast_hrrr_waypoints48").name == \
        "forecast_hrrr_waypoints48_us40_dense_20261204_1200Z.json"


def test_extra_points_arguments_parse(exporter):
    assert exporter._parse_extra_points([]) == {}
    assert exporter._parse_extra_points(["off_highway=altamont, neola", "off_highway=bonanza"]) == {
        "off_highway": ["altamont", "neola", "bonanza"],
    }
    for bad in ["altamont", "=altamont", "off_highway="]:
        with pytest.raises(ValueError, match="ROUTE=ID"):
            exporter._parse_extra_points([bad])


def test_a_long_run_is_not_uploaded_under_the_hourly_name(exporter, monkeypatch, tmp_path):
    # BasinWX serves the newest forecast_hrrr_waypoints_us40_dense_* file and nothing
    # older: a 48 h run under that name would vanish when the next 18 h run arrived.
    monkeypatch.setattr(exporter, "NWPSource", lambda *a, **k: pytest.fail("no fetch expected"))
    monkeypatch.setattr(
        "sys.argv", ["export", "--max-fxx", "48", "--upload", "--output-dir", str(tmp_path)]
    )
    assert exporter.main() == 2
    assert not list(tmp_path.iterdir())
