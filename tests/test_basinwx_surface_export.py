"""Unit tests for the BasinWX HRRR surface export."""

import datetime as dt

import numpy as np
import xarray as xr

from brc_tools.nwp.basinwx import (
    INDEX_FILENAME,
    build_surface_index,
    build_surface_payload,
    downsample_surface_dataset,
    prepare_surface_dataset,
)


def _sample_raw_dataset() -> xr.Dataset:
    times = np.array(["2026-04-16T00:00:00", "2026-04-16T01:00:00"], dtype="datetime64[s]")
    latitude = xr.DataArray(
        np.array([[40.0, 40.0, 40.0], [40.2, 40.2, 40.2]]),
        dims=("y", "x"),
    )
    longitude = xr.DataArray(
        np.array([[-110.4, -110.2, -110.0], [-110.4, -110.2, -110.0]]),
        dims=("y", "x"),
    )
    coords = {"time": times, "y": [0, 1], "x": [0, 1, 2], "latitude": latitude, "longitude": longitude}

    return xr.Dataset(
        coords=coords,
        data_vars={
            "temp_2m": (("time", "y", "x"), np.array([
                [[273.15, 274.15, 275.15], [276.15, 277.15, 278.15]],
                [[274.15, 275.15, 276.15], [277.15, 278.15, 279.15]],
            ])),
            "wind_u_10m": (("time", "y", "x"), np.full((2, 2, 3), 3.4)),
            "wind_v_10m": (("time", "y", "x"), np.full((2, 2, 3), -1.2)),
            "precip_1hr": (("time", "y", "x"), np.array([
                [[0.0, 1.2, 2.4], [1.5, 0.3, 0.0]],
                [[0.5, 2.0, 0.0], [0.0, 0.1, 0.6]],
            ])),
            # ASNOW, as HRRR sends it: snowfall depth (m) since the run began, never falling.
            "snowfall_1hr": (("time", "y", "x"), np.array([
                [[0.0, 0.001, 0.002], [0.0005, 0.0, 0.0]],
                [[0.0015, 0.001, 0.002], [0.0005, 0.0, 0.0007]],
            ])),
            "categorical_rain": (("time", "y", "x"), np.array([
                [[0, 1, 1], [0, 1, 0]],
                [[1, 1, 0], [0, 0, 1]],
            ])),
            "categorical_snow": (("time", "y", "x"), np.array([
                [[0, 1, 1], [1, 0, 0]],
                [[1, 0, 0], [0, 0, 1]],
            ])),
        },
    )


def test_prepare_surface_dataset_converts_units_and_partitions_precip():
    prepared = prepare_surface_dataset(_sample_raw_dataset())

    assert prepared["temperature_2m_c"].isel(time=0, y=0, x=0).item() == 0.0
    assert prepared["wind_u_10m_ms"].isel(time=0, y=0, x=0).item() == 3.4
    assert prepared["wind_v_10m_ms"].isel(time=0, y=0, x=0).item() == -1.2
    assert prepared["rainfall_1h_mm"].isel(time=0, y=1, x=0).item() == 0.0
    assert prepared["rainfall_1h_mm"].isel(time=0, y=0, x=1).item() == 1.2
    assert prepared["snowfall_1h_mm"].isel(time=0, y=0, x=1).item() == 1.0
    # A run total is not masked by the hour's snow flag (it is 0 at this point at t=1):
    # masking made the total drop to zero and come back the next hour.
    assert prepared["snowfall_1h_mm"].isel(time=1, y=0, x=1).item() == 1.0
    assert prepared["snowfall_1h_mm"].isel(time=1, y=1, x=0).item() == 0.5
    totals = prepared["snowfall_1h_mm"].values
    assert (np.diff(totals, axis=0) >= 0).all(), "a run total never falls"
    assert "since run start" in prepared["snowfall_1h_mm"].attrs["long_name"]


def test_downsample_surface_dataset_reduces_grid_shape():
    prepared = prepare_surface_dataset(_sample_raw_dataset())
    reduced = downsample_surface_dataset(prepared, stride=2)

    assert reduced.sizes["y"] == 1
    assert reduced.sizes["x"] == 2


def test_build_surface_payload_serializes_shapes_and_values():
    prepared = prepare_surface_dataset(_sample_raw_dataset())
    payload = build_surface_payload(
        downsample_surface_dataset(prepared, stride=1),
        init_time=dt.datetime(2026, 4, 16, 0, tzinfo=dt.timezone.utc),
        stride=1,
    )

    assert payload["model"] == "hrrr"
    assert payload["product"] == "surface_layers"
    assert payload["forecast_hours"] == [0, 1]
    assert payload["grid"]["shape"] == [2, 3]
    assert payload["field_shape"] == [2, 2, 3]
    assert len(payload["grid"]["lats"]) == 6
    assert len(payload["fields"]["temperature_2m_c"]) == 12
    assert payload["fields"]["temperature_2m_c"][0] == 0.0
    assert payload["fields"]["snowfall_1h_mm"][1] == 1.0
    assert payload["variables"]["rainfall_1h_mm"]["units"] == "Millimeters"


def test_build_surface_index_preserves_run_metadata():
    entries = [
        {
            "filename": "forecast_hrrr_surface_layers_20260416_0100Z.json",
            "init_time": "2026-04-16T01:00:00Z",
            "forecast_hours": [0, 1],
            "valid_times": ["2026-04-16T01:00:00Z", "2026-04-16T02:00:00Z"],
        }
    ]

    index_payload = build_surface_index(entries)

    assert index_payload["product"] == "surface_layers_index"
    assert index_payload["runs"][0]["filename"].endswith(".json")
    assert INDEX_FILENAME.endswith(".json")


# --- optional map fields (website P12) ----------------------------------------

REQUIRED_FIELDS = [
    "temperature_2m_c", "wind_u_10m_ms", "wind_v_10m_ms", "rainfall_1h_mm", "snowfall_1h_mm",
]
#: Names and units as the website manifest's `optionalFields` states them: the map
#: ignores a field under another name or in another unit.
MANIFEST_OPTIONAL_UNITS = {
    "wind_gust_10m_ms": "m/s",
    "snow_depth_mm": "Millimeters",
    "cloud_cover_pct": "percent",
    "rh_2m_pct": "percent",
}


def _with_optional_sources(raw: xr.Dataset) -> xr.Dataset:
    dims = ("time", "y", "x")
    return raw.assign(
        wind_gust_10m=(dims, np.full((2, 2, 3), 7.26)),
        snow_depth=(dims, np.full((2, 2, 3), 0.1524)),        # metres, as SNOD comes
        cloud_cover_total=(dims, np.full((2, 2, 3), 100.4)),  # a packing overshoot
        rh_2m=(dims, np.full((2, 2, 3), 83.6)),
    )


def test_optional_fields_are_left_out_when_the_fetch_has_no_source_for_them():
    prepared = prepare_surface_dataset(_sample_raw_dataset())
    payload = build_surface_payload(
        prepared, init_time=dt.datetime(2026, 4, 16, 0, tzinfo=dt.timezone.utc), stride=1,
    )
    assert list(payload["fields"]) == REQUIRED_FIELDS
    assert list(payload["variables"]) == REQUIRED_FIELDS


def test_optional_fields_carry_the_manifest_names_and_units():
    from brc_tools.nwp.basinwx import FIELD_SPECS, OPTIONAL_FIELDS, SURFACE_EXPORT_VARIABLES

    assert set(OPTIONAL_FIELDS) == set(MANIFEST_OPTIONAL_UNITS)
    for name, units in MANIFEST_OPTIONAL_UNITS.items():
        assert FIELD_SPECS[name]["units"] == units
        assert OPTIONAL_FIELDS[name][0] in SURFACE_EXPORT_VARIABLES, f"{name} is never fetched"

    prepared = prepare_surface_dataset(_with_optional_sources(_sample_raw_dataset()))
    payload = build_surface_payload(
        prepared, init_time=dt.datetime(2026, 4, 16, 0, tzinfo=dt.timezone.utc), stride=1,
    )
    assert list(payload["fields"]) == REQUIRED_FIELDS + list(MANIFEST_OPTIONAL_UNITS)
    n_values = len(payload["fields"]["temperature_2m_c"])
    for name, units in MANIFEST_OPTIONAL_UNITS.items():
        assert len(payload["fields"][name]) == n_values
        assert payload["variables"][name]["units"] == units
    assert payload["fields"]["wind_gust_10m_ms"][0] == 7.3
    assert payload["fields"]["snow_depth_mm"][0] == 152.0      # 0.1524 m
    assert payload["fields"]["cloud_cover_pct"][0] == 100.0    # held to 0-100
    assert payload["fields"]["rh_2m_pct"][0] == 84.0


def test_a_missing_hour_of_an_optional_field_is_null_not_dropped():
    raw = _with_optional_sources(_sample_raw_dataset())
    raw["snow_depth"] = raw["snow_depth"].where(raw.time != raw.time[0])
    payload = build_surface_payload(
        prepare_surface_dataset(raw),
        init_time=dt.datetime(2026, 4, 16, 0, tzinfo=dt.timezone.utc), stride=1,
    )
    depth = payload["fields"]["snow_depth_mm"]
    assert depth[:6] == [None] * 6 and depth[6:] == [152.0] * 6


# --- one exporter, more than one model ----------------------------------------


def test_hrrr_names_are_unchanged_by_default():
    from brc_tools.nwp import basinwx

    init = dt.datetime(2026, 11, 20, 12, tzinfo=dt.timezone.utc)
    assert basinwx._surface_filename(init) == "forecast_hrrr_surface_layers_20261120_1200Z.json"
    assert basinwx._index_filename() == INDEX_FILENAME
    assert build_surface_index([])["model"] == "hrrr"


def test_rrfs_gets_its_own_files_and_model_label():
    from brc_tools.nwp import basinwx

    init = dt.datetime(2026, 11, 20, 12, tzinfo=dt.timezone.utc)
    assert basinwx._surface_filename(init, "rrfs") == (
        "forecast_rrfs_surface_layers_20261120_1200Z.json"
    )
    assert basinwx._index_filename("rrfs") == "forecast_rrfs_surface_layers_index.json"
    assert build_surface_index([], model="rrfs")["model"] == "rrfs"
    prepared = prepare_surface_dataset(_sample_raw_dataset())
    payload = build_surface_payload(
        prepared, init_time=dt.datetime(2026, 4, 16, 0, tzinfo=dt.timezone.utc),
        stride=1, model="rrfs",
    )
    assert payload["model"] == "rrfs"


def test_latest_init_times_step_by_the_models_cycle_spacing():
    from brc_tools.nwp import NWPSource
    from brc_tools.nwp.basinwx import latest_init_times

    now = dt.datetime(2026, 11, 20, 16, 30, tzinfo=dt.timezone.utc)
    hrrr = latest_init_times(3, now=now, source=NWPSource("hrrr"))
    assert [t.hour for t in hrrr] == [14, 13, 12]
    # RRFS: hourly files only at 00/03/.../21Z, and a 3 h availability lag.
    rrfs = latest_init_times(3, now=now, source=NWPSource("rrfs"))
    assert [t.hour for t in rrfs] == [12, 9, 6]


def test_unknown_model_is_refused_before_any_fetch(tmp_path):
    import pytest

    from brc_tools.nwp.basinwx import export_latest_surface_layers

    with pytest.raises(ValueError, match="model must be one of"):
        export_latest_surface_layers(output_dir=tmp_path, model="gefs")


def test_snowfall_total_missing_at_the_analysis_hour_is_zero_not_null():
    # RRFS has no ASNOW message at f000; later leads that are missing stay missing.
    raw = _sample_raw_dataset()
    raw["snowfall_1hr"] = raw["snowfall_1hr"].where(raw.time != raw.time[0])
    init = dt.datetime(2026, 4, 16, 0, tzinfo=dt.timezone.utc)
    assert np.isnan(prepare_surface_dataset(raw)["snowfall_1h_mm"].isel(time=0)).all()
    fixed = prepare_surface_dataset(raw, init_time=init)["snowfall_1h_mm"]
    assert (fixed.isel(time=0) == 0.0).all()
    np.testing.assert_array_equal(
        fixed.isel(time=1), prepare_surface_dataset(_sample_raw_dataset())["snowfall_1h_mm"].isel(time=1)
    )
    later = _sample_raw_dataset()
    later["snowfall_1hr"] = later["snowfall_1hr"].where(later.time != later.time[1])
    assert np.isnan(prepare_surface_dataset(later, init_time=init)["snowfall_1h_mm"].isel(time=1)).all()


def test_rotated_winds_say_they_are_earth_relative():
    """P26: the two wind entries carry `frame: "earth"` once the rotation has marked them."""
    raw = _sample_raw_dataset()
    for name in ("wind_u_10m", "wind_v_10m"):
        raw[name].attrs["wind_frame"] = "earth"  # what rotate_winds_to_earth leaves
    prepared = downsample_surface_dataset(prepare_surface_dataset(raw), stride=1)
    payload = build_surface_payload(
        prepared, init_time=dt.datetime(2026, 4, 13, 12, tzinfo=dt.timezone.utc), stride=1
    )

    for name, toward in (("wind_u_10m_ms", "Eastward"), ("wind_v_10m_ms", "Northward")):
        entry = payload["variables"][name]
        assert entry["frame"] == "earth"
        assert entry["label"].startswith(toward)
        assert entry["units"] == "m/s"
    assert "frame" not in payload["variables"]["temperature_2m_c"]


def test_unrotated_winds_claim_no_frame():
    """A dataset that never went through the rotation must not be labelled as if it had."""
    from brc_tools.nwp.basinwx import FIELD_SPECS

    prepared = prepare_surface_dataset(_sample_raw_dataset())
    payload = build_surface_payload(
        prepared, init_time=dt.datetime(2026, 4, 13, 12, tzinfo=dt.timezone.utc), stride=1
    )

    assert "frame" not in payload["variables"]["wind_u_10m_ms"]
    assert "frame" not in payload["variables"]["wind_v_10m_ms"]
    assert "frame" not in FIELD_SPECS["wind_u_10m_ms"]  # the shared spec is not written to


# --- compact files, long runs and the index (website P43) -----------------------


def test_files_are_written_as_compact_json(tmp_path):
    import json

    from brc_tools.nwp.basinwx import _write_json

    payload = build_surface_payload(
        prepare_surface_dataset(_sample_raw_dataset()),
        init_time=dt.datetime(2026, 4, 16, 0, tzinfo=dt.timezone.utc), stride=1,
    )
    path = tmp_path / "run.json"
    _write_json(payload, path)

    text = path.read_text()
    assert "\n" not in text and ", " not in text and '": ' not in text
    assert json.loads(text) == json.loads(json.dumps(payload))
    assert len(text) < len(json.dumps(payload, indent=2))


def _raw_run(init: dt.datetime, max_fxx: int) -> xr.Dataset:
    """A raw fetch of one run, f000 to ``max_fxx``, on the sample's 2 x 3 grid."""
    start = np.datetime64(init.replace(tzinfo=None), "s")
    times = start + np.arange(max_fxx + 1) * np.timedelta64(1, "h")
    sample = _sample_raw_dataset()
    shape = (max_fxx + 1, 2, 3)
    dims = ("time", "y", "x")
    return xr.Dataset(
        coords={"time": times, "y": [0, 1], "x": [0, 1, 2],
                "latitude": sample["latitude"], "longitude": sample["longitude"]},
        data_vars={
            "temp_2m": (dims, np.full(shape, 274.15)),
            "wind_u_10m": (dims, np.full(shape, 3.4)),
            "wind_v_10m": (dims, np.full(shape, -1.2)),
            "precip_1hr": (dims, np.zeros(shape)),
            "snowfall_1hr": (dims, np.zeros(shape)),
            "categorical_rain": (dims, np.zeros(shape)),
        },
    )


def _export(monkeypatch, tmp_path, init_hour: int, max_fxx: int, published: bool = True, **kwargs):
    """Run the RRFS export for one init of 2026-12-22 with the fetch faked.

    Returns (paths written, the index, how many runs were fetched).
    """
    import json

    from brc_tools.nwp import basinwx

    init = dt.datetime(2026, 12, 22, init_hour, tzinfo=dt.timezone.utc)
    fetched = []

    def fake_fetch(init_time, *, forecast_hours, region, source):
        fetched.append(init_time)
        return _raw_run(init_time, max(forecast_hours))

    monkeypatch.setattr(basinwx, "latest_init_times", lambda count, **_: [init])
    monkeypatch.setattr(basinwx, "fetch_surface_dataset", fake_fetch)
    monkeypatch.setattr(basinwx.NWPSource, "is_published", lambda self, init, fxx, product=None: published)
    paths = basinwx.export_latest_surface_layers(
        output_dir=tmp_path, model="rrfs", run_count=1, max_fxx=max_fxx, **kwargs)
    index = json.loads((tmp_path / "forecast_rrfs_surface_layers_index.json").read_text())
    return paths, index, len(fetched)


def test_a_longer_run_on_disk_is_kept_not_shrunk(monkeypatch, tmp_path):
    import json

    _export(monkeypatch, tmp_path, 12, 8)                       # the long export
    paths, index, fetched = _export(monkeypatch, tmp_path, 12, 3)  # a short one falls back to it

    assert fetched == 0
    run_file = tmp_path / "forecast_rrfs_surface_layers_20261222_1200Z.json"
    assert json.loads(run_file.read_text())["forecast_hours"] == list(range(9))
    assert index["runs"][0]["forecast_hours"] == list(range(9))
    assert len(index["runs"][0]["valid_times"]) == 9
    # Still in the bundle, ahead of the index, so a host that missed it gets it again.
    assert paths == [run_file, tmp_path / "forecast_rrfs_surface_layers_index.json"]


def test_a_run_of_the_same_length_or_shorter_is_fetched_again(monkeypatch, tmp_path):
    _export(monkeypatch, tmp_path, 12, 3)
    assert _export(monkeypatch, tmp_path, 12, 3)[2] == 1
    _, index, fetched = _export(monkeypatch, tmp_path, 12, 8)
    assert fetched == 1
    assert index["runs"][0]["forecast_hours"] == list(range(9))


def test_a_run_file_cut_short_is_fetched_again(monkeypatch, tmp_path):
    (tmp_path / "forecast_rrfs_surface_layers_20261222_1200Z.json").write_text(
        '{"model":"rrfs","forecast_hours":[0,1,2,3,4,5,6,7,8')
    assert _export(monkeypatch, tmp_path, 12, 3)[2] == 1


def test_the_index_lists_this_exports_runs_alone_by_default(monkeypatch, tmp_path):
    _export(monkeypatch, tmp_path, 9, 3)
    _, index, _ = _export(monkeypatch, tmp_path, 12, 3)
    assert [run["init_time"] for run in index["runs"]] == ["2026-12-22T12:00:00Z"]


def test_index_runs_keeps_the_newest_earlier_runs(monkeypatch, tmp_path):
    for hour in (3, 6, 9):
        _export(monkeypatch, tmp_path, hour, 3, index_runs=3)
    _export(monkeypatch, tmp_path, 6, 8, index_runs=3)          # 06Z again, as a long run
    _, index, _ = _export(monkeypatch, tmp_path, 12, 3, index_runs=3)

    assert [run["init_time"][11:13] for run in index["runs"]] == ["12", "09", "06"]
    assert [max(run["forecast_hours"]) for run in index["runs"]] == [3, 3, 8]
    assert len({run["filename"] for run in index["runs"]}) == 3


def test_index_runs_drops_a_run_whose_file_is_gone_or_is_another_models(monkeypatch, tmp_path):
    import json

    _export(monkeypatch, tmp_path, 6, 3, index_runs=3)
    _export(monkeypatch, tmp_path, 9, 3, index_runs=3)
    (tmp_path / "forecast_rrfs_surface_layers_20261222_0600Z.json").unlink()
    index_path = tmp_path / "forecast_rrfs_surface_layers_index.json"
    listed = json.loads(index_path.read_text())
    listed["runs"].append({"filename": "forecast_hrrr_surface_layers_20261222_1100Z.json",
                           "init_time": "2026-12-22T11:00:00Z"})
    (tmp_path / "forecast_hrrr_surface_layers_20261222_1100Z.json").write_text("{}")
    index_path.write_text(json.dumps(listed))

    _, index, _ = _export(monkeypatch, tmp_path, 12, 3, index_runs=3)
    assert [run["init_time"][11:13] for run in index["runs"]] == ["12", "09"]


def test_a_run_whose_last_hour_is_not_published_is_refused_and_nothing_is_written(
        monkeypatch, tmp_path):
    import pytest

    _export(monkeypatch, tmp_path, 9, 3)
    before = sorted(path.name for path in tmp_path.iterdir())
    index_before = (tmp_path / "forecast_rrfs_surface_layers_index.json").read_text()

    with pytest.raises(RuntimeError, match="RRFS 2026-12-22 12Z f084 is not on AWS"):
        _export(monkeypatch, tmp_path, 12, 84, published=False)

    assert sorted(path.name for path in tmp_path.iterdir()) == before
    assert (tmp_path / "forecast_rrfs_surface_layers_index.json").read_text() == index_before


def test_index_runs_below_one_is_refused(tmp_path):
    import pytest

    from brc_tools.nwp.basinwx import export_latest_surface_layers

    with pytest.raises(ValueError, match="index_runs must be 1 or more"):
        export_latest_surface_layers(output_dir=tmp_path, model="rrfs", index_runs=0)


def _failing_upload(monkeypatch):
    """Make the upload fail on the primary, as FanoutSession.finish does."""
    from brc_tools.download import push_data

    def refuse(urls, fpaths, bucket, api_key):
        raise push_data.UploadIncomplete("Primary upload failed; bundle abandoned")

    monkeypatch.setattr(push_data, "load_config_urls", lambda: ("0" * 32, ["https://primary.test"]))
    monkeypatch.setattr(push_data, "send_bundle_to_all", refuse)


def test_a_failed_upload_puts_the_earlier_index_back(monkeypatch, tmp_path):
    import pytest

    from brc_tools.download import push_data

    _export(monkeypatch, tmp_path, 6, 3, index_runs=3)
    index_path = tmp_path / "forecast_rrfs_surface_layers_index.json"
    index_before = index_path.read_bytes()

    _failing_upload(monkeypatch)
    with pytest.raises(push_data.UploadIncomplete):
        _export(monkeypatch, tmp_path, 9, 3, index_runs=3, upload=True)
    assert index_path.read_bytes() == index_before

    # The next export does not carry the run the primary never got.
    monkeypatch.undo()
    _, index, _ = _export(monkeypatch, tmp_path, 12, 3, index_runs=3)
    assert [run["init_time"][11:13] for run in index["runs"]] == ["12", "06"]


def test_a_failed_first_upload_leaves_no_index(monkeypatch, tmp_path):
    import pytest

    from brc_tools.download import push_data

    _failing_upload(monkeypatch)
    with pytest.raises(push_data.UploadIncomplete):
        _export(monkeypatch, tmp_path, 9, 3, index_runs=3, upload=True)
    assert not (tmp_path / "forecast_rrfs_surface_layers_index.json").exists()
