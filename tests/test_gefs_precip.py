"""GEFS Basin-floor precipitation: the area value, the snow rule, the days, the shares.

No network. The terrain is GEFS's own 0.25 degree surface height over the
``uinta_basin`` region, as fetched from ``gefs.20261204/12`` (member p01, f000).
"""

from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pytest
import xarray as xr

from brc_tools.nwp import gefs_precip as gp

UTC = dt.timezone.utc
LATS = [41.0, 40.75, 40.5, 40.25, 40.0, 39.75, 39.5]
LONS = [-110.75, -110.5, -110.25, -110.0, -109.75, -109.5, -109.25, -109.0, -108.75, -108.5]
GEFS_TERRAIN_M = np.array([
    [2662, 2784, 2749, 2568, 2320, 2214, 2231, 2222, 2172, 2105],
    [2973, 3086, 3017, 2798, 2499, 2263, 2164, 2128, 2077, 2015],
    [2712, 2624, 2458, 2267, 2073, 1921, 1919, 2004, 2017, 1967],
    [2339, 2141, 1936, 1748, 1624, 1595, 1698, 1853, 1919, 1932],
    [2324, 2173, 1976, 1736, 1595, 1600, 1698, 1843, 1968, 2031],
    [2253, 2196, 2137, 1977, 1868, 1876, 1945, 2035, 2149, 2207],
    [1991, 1967, 2041, 2097, 2183, 2173, 2081, 2027, 2063, 2110],
], dtype=float)


def _terrain() -> xr.DataArray:
    return xr.DataArray(GEFS_TERRAIN_M, dims=("latitude", "longitude"),
                        coords={"latitude": LATS, "longitude": LONS})


def _field(values: np.ndarray) -> xr.DataArray:
    times = np.array(["2026-12-04T18:00", "2026-12-05T00:00"], dtype="datetime64[s]")[: values.shape[0]]
    return xr.DataArray(values, dims=("time", "latitude", "longitude"),
                        coords={"time": times, "latitude": LATS, "longitude": LONS})


# --- area ----------------------------------------------------------------------


def test_the_basin_floor_is_the_nine_low_cells_of_the_real_grid():
    mask = gp.basin_floor_mask(_terrain())
    assert int(mask.sum()) == 9
    floor = _terrain().where(mask)
    assert float(floor.max()) == 1843 and float(floor.min()) == 1595
    # all of them on the 40.0 and 40.25 N rows, Duchesne to Vernal
    assert set(np.argwhere(mask.values)[:, 0]) == {3, 4}


def test_a_threshold_below_every_cell_takes_the_lowest_cells_instead():
    mask = gp.basin_floor_mask(_terrain(), max_elevation_m=1500.0, min_cells=3)
    assert sorted(_terrain().values[mask.values]) == [1595, 1595, 1600]


def test_terrain_with_a_time_axis_of_one_is_accepted_and_3d_is_not():
    assert int(gp.basin_floor_mask(_terrain().expand_dims(time=[0])).sum()) == 9
    with pytest.raises(ValueError, match="2-D"):
        gp.basin_floor_mask(_terrain().expand_dims(time=[0, 1]))


def test_the_file_can_say_which_cells_the_basin_is():
    cells = gp.floor_cells(gp.basin_floor_mask(_terrain()))
    assert len(cells) == 9
    assert cells[0] == {"lat": 40.25, "lon": -110.0, "elevation_m": 1748.0}
    assert {c["lat"] for c in cells} == {40.25, 40.0}
    # GEFS writes longitude 0 to 360; the file gives degrees east, negative here
    east = _terrain().assign_coords(longitude=[lon + 360.0 for lon in LONS])
    assert gp.floor_cells(gp.basin_floor_mask(east))[0]["lon"] == -110.0


def test_the_area_is_described_grid_by_grid():
    masks = {"0p25": gp.basin_floor_mask(_terrain()),
             "0p5": gp.basin_floor_mask(_terrain(), max_elevation_m=1500.0)}
    area = gp.area_description(masks, region="uinta_basin", max_elevation_m=1850.0)
    fine, coarse = area["grids"]["0p25"], area["grids"]["0p5"]
    assert (fine["count"], fine["spacing_deg"], fine["forecast_hours"]) == (9, 0.25, [6, 240])
    assert fine["mean_elevation_m"] == pytest.approx(np.mean([c["elevation_m"] for c in fine["cells"]]), abs=0.05)
    assert fine["lowest_cells_instead"] is False
    assert (coarse["count"], coarse["forecast_hours"]) == (3, [246, None])
    json.dumps(area, allow_nan=False)


def test_area_mean_is_over_the_floor_cells_only():
    mask = gp.basin_floor_mask(_terrain())
    values = np.where(mask.values, 2.0, 50.0)[None, :, :].repeat(2, axis=0)   # wet mountains
    np.testing.assert_allclose(gp.area_mean(_field(values), mask).values, [2.0, 2.0])


def test_a_missing_floor_cell_makes_the_area_value_missing():
    mask = gp.basin_floor_mask(_terrain())
    values = np.ones((2, 7, 10))
    values[1, 3, 4] = np.nan            # a floor cell, second window
    values[0, 0, 0] = np.nan            # a mountain cell: does not matter
    got = gp.area_mean(_field(values), mask).values
    assert got[0] == 1.0 and np.isnan(got[1])


def test_a_mask_from_another_grid_is_refused():
    coarse = xr.DataArray(np.ones((4, 5), dtype=bool), dims=("latitude", "longitude"),
                          coords={"latitude": [41.0, 40.5, 40.0, 39.5],
                                  "longitude": [-110.5, -110.0, -109.5, -109.0, -108.5]})
    with pytest.raises(ValueError, match="same grid"):
        gp.area_mean(_field(np.ones((2, 7, 10))), coarse)


def test_snow_is_decided_cell_by_cell_before_the_mean():
    mask = gp.basin_floor_mask(_terrain())
    precip = np.full((1, 7, 10), 9.0)
    flag = np.zeros((1, 7, 10))
    floor = np.argwhere(mask.values)
    for row, col in floor[:3]:          # snow in three of the nine floor cells
        flag[0, row, col] = 1.0
    ds = xr.Dataset({"precip_bucket": _field(precip), "categorical_snow": _field(flag)})
    series = gp.member_series(ds, mask)
    assert float(series["precip_mm"][0]) == pytest.approx(9.0)
    assert float(series["snow_liquid_mm"][0]) == pytest.approx(3.0)     # 3 of 9 cells x 9 mm


def test_a_missing_snow_flag_is_missing_snow_not_rain():
    mask = gp.basin_floor_mask(_terrain())
    flag = np.zeros((1, 7, 10))
    flag[0, 3, 4] = np.nan
    ds = xr.Dataset({"precip_bucket": _field(np.full((1, 7, 10), 1.0)), "categorical_snow": _field(flag)})
    series = gp.member_series(ds, mask)
    assert float(series["precip_mm"][0]) == 1.0 and np.isnan(float(series["snow_liquid_mm"][0]))


# --- time ----------------------------------------------------------------------


def test_leads_split_at_the_grid_change():
    fine, coarse = gp.six_hourly_leads(384)
    assert (fine[0], fine[-1], len(fine)) == (6, 240, 40)
    assert (coarse[0], coarse[-1], len(coarse)) == (246, 384, 24)
    assert gp.six_hourly_leads(48) == ([6, 12, 18, 24, 30, 36, 42, 48], [])


def _ends(init: dt.datetime, max_fxx: int) -> list[dt.datetime]:
    return [init + dt.timedelta(hours=h) for h in range(6, max_fxx + 1, 6)]


def test_a_00z_run_to_384_h_has_its_first_evening_and_fifteen_whole_days():
    init = dt.datetime(2026, 12, 5, 0, tzinfo=UTC)
    days = gp.forecast_days(_ends(init, 384))
    # The first window (00-06 UTC) is the evening of 4 Dec in Mountain time: the rest of
    # the day the run starts in, one window of it.
    assert days[0] == ("2026-12-04", [0])
    assert days[1] == ("2026-12-05", [1, 2, 3, 4])           # f012..f030 = 06Z 5 Dec to 06Z 6 Dec
    assert len(days) == 16
    # f372-f384 start a day the run does not finish: left out, not shown as a dry day.
    assert days[-1][0] == "2026-12-19" and days[-1][1][-1] == 60


def test_a_12z_run_keeps_the_three_windows_left_of_its_first_day():
    init = dt.datetime(2026, 12, 4, 12, tzinfo=UTC)
    days = gp.forecast_days(_ends(init, 72))
    assert days == [
        ("2026-12-04", [0, 1, 2]),                           # 12Z 4 Dec to 06Z 5 Dec
        ("2026-12-05", [3, 4, 5, 6]),
        ("2026-12-06", [7, 8, 9, 10]),
    ]


def test_a_run_starting_at_the_day_boundary_has_a_whole_first_day():
    init = dt.datetime(2026, 12, 4, 6, tzinfo=UTC)
    assert gp.forecast_days(_ends(init, 30)) == [("2026-12-04", [0, 1, 2, 3])]


def test_a_day_with_a_window_missing_from_the_series_is_left_out():
    init = dt.datetime(2026, 12, 5, 0, tzinfo=UTC)
    ends = _ends(init, 72)
    del ends[3]                                              # f024 never arrived at all
    assert [d for d, _ in gp.forecast_days(ends)] == ["2026-12-04", "2026-12-06"]


def test_the_day_is_named_in_mountain_time_under_daylight_time_too():
    init = dt.datetime(2026, 7, 1, 0, tzinfo=UTC)            # MDT: 06 UTC is local midnight
    days = gp.forecast_days(_ends(init, 48))
    assert days[0] == ("2026-06-30", [0]) and days[1] == ("2026-07-01", [1, 2, 3, 4])


def test_no_windows_no_days():
    assert gp.forecast_days([]) == []


def test_daily_totals_need_all_four_windows():
    days = [("d1", [0, 1, 2, 3]), ("d2", [4, 5, 6, 7])]
    assert gp.daily_totals([1.0, 0.5, 0.0, 2.0, 1.0, None, 1.0, 1.0], days) == [3.5, None]


# --- ensemble ------------------------------------------------------------------


def test_share_counts_members_at_or_over_and_ignores_members_without_the_day():
    totals = {"c00": [2.54, 0.0], "p01": [2.53, None], "p02": [10.0, None], "p03": [None, None]}
    shares, counts = gp.share_at_or_over(totals, 2.54, 2)
    assert shares == [pytest.approx(0.667, abs=1e-3), 0.0] and counts == [3, 1]
    assert gp.share_at_or_over({"c00": [None]}, 1.0, 1) == ([None], [0])     # no members, no share
    # a member that never arrived is None, and counts for nothing
    assert gp.share_at_or_over({"a": [3.0], "b": None}, 2.54, 1) == ([1.0], [1])


def test_percentiles_say_how_many_members_they_are_of():
    got = gp.percentiles_by_day({"a": [1.0, None], "b": [3.0, None], "c": None}, 2, 2)
    assert got == {"p10": [1.2, None], "p50": [2.0, None], "p90": [2.8, None], "members": [2, 0]}


def test_members_are_named_as_the_website_knows_them():
    assert [gp.website_member_id(m) for m in ("c00", "p01", "p30")] == ["clyfar000", "clyfar001", "clyfar030"]
    assert [gp.website_member_id(m) for m in gp.gefs_members()] == [f"clyfar{i:03d}" for i in range(31)]
    with pytest.raises(ValueError):
        gp.website_member_id("mean")


def test_thresholds_are_defined_in_inches_and_carried_in_metric():
    table = gp.thresholds_table()
    assert [(r["variable"], r["threshold_in"]) for r in table] == [
        ("precip_mm", 0.01), ("precip_mm", 0.1), ("precip_mm", 0.4),
        ("snowfall_cm", 1.0), ("snowfall_cm", 4.0),
    ]
    # the number compared, in the unit of the series it is compared with
    assert [(r["threshold"], r["unit"]) for r in table] == [
        (0.254, "mm"), (2.54, "mm"), (10.16, "mm"), (2.54, "cm"), (10.16, "cm"),
    ]
    assert {r["comparison"] for r in table} == {">="}
    assert [r["label"] for r in table] == ["0.01 in", "0.1 in", "0.4 in", "1 in", "4 in"]
    with pytest.raises(ValueError):
        gp.thresholds_table([("ice", 1.0)])


# --- payload -------------------------------------------------------------------


def _series(n: int, precip: float, snow: float) -> dict[str, list[float | None]]:
    return {"precip_mm": [precip] * n, "snow_liquid_mm": [snow] * n}


def test_payload_adds_up_and_is_plain_json():
    init = dt.datetime(2026, 12, 5, 0, tzinfo=UTC)
    hours = list(range(6, 73, 6))                            # 12 windows: an evening, two whole days
    series = {
        "c00": _series(12, 1.0, 1.0),      # 4 mm a day, all snow: 4 cm at 10:1
        "p01": _series(12, 0.05, 0.0),     # 0.2 mm a day of rain
        "p02": {"precip_mm": [1.0] * 5 + [None] + [1.0] * 6, "snow_liquid_mm": [0.0] * 5 + [None] + [0.0] * 6},
    }
    payload = gp.build_payload(
        series, init_time=init, forecast_hours=hours,
        area={"cells": {"0p25": 9}}, members_requested=["c00", "p01", "p02", "p03"],
    )
    json.dumps(payload, allow_nan=False)
    # every member asked for, under the website's ids and in its order; p03 never arrived
    assert payload["members"] == ["clyfar000", "clyfar001", "clyfar002", "clyfar003"]
    assert payload["gefs_members"] == ["c00", "p01", "p02", "p03"]
    assert payload["members_missing"] == ["clyfar003"]
    daily, six = payload["daily"], payload["six_hourly"]
    for table in (six["precip_mm"], six["snow_liquid_mm"], daily["precip_mm"], daily["snowfall_cm"]):
        assert list(table) == payload["members"] and table["clyfar003"] is None
    assert daily["dates"] == ["2026-12-04", "2026-12-05", "2026-12-06"]
    assert daily["windows"] == [1, 4, 4] and daily["windows_in_whole_day"] == 4
    # the first day is the run's first six hours only, and says so
    assert daily["start"] == ["2026-12-05T00:00:00Z", "2026-12-05T06:00:00Z", "2026-12-06T06:00:00Z"]
    assert daily["end"] == ["2026-12-05T06:00:00Z", "2026-12-06T06:00:00Z", "2026-12-07T06:00:00Z"]
    assert daily["precip_mm"]["clyfar000"] == [1.0, 4.0, 4.0]
    assert daily["snowfall_cm"]["clyfar000"] == [1.0, 4.0, 4.0]
    assert daily["precip_mm"]["clyfar002"] == [1.0, 4.0, None]   # f036 missing: 6 Dec has no total
    by = {(row["variable"], row["threshold_in"]): row for row in daily["exceedance"]}
    assert by[("precip_mm", 0.1)]["share"] == [0.0, pytest.approx(0.667, abs=1e-3), 0.5]
    assert by[("precip_mm", 0.1)]["members"] == [3, 3, 2]
    assert by[("snowfall_cm", 1.0)]["share"] == [0.0, pytest.approx(0.333, abs=1e-3), 0.5]
    assert by[("snowfall_cm", 4.0)]["share"] == [0.0, 0.0, 0.0]  # 4 cm is under 4 in (10.16 cm)
    assert daily["percentiles"]["precip_mm"]["p50"][1] == 4.0
    assert daily["percentiles"]["precip_mm"]["members"] == [3, 3, 2]
    assert six["valid_times"][0] == "2026-12-05T06:00:00Z" and six["valid_time_is"] == "window_end"
    assert payload["snow"]["ratio"] == 10.0 and daily["day_start_utc_hour"] == 6
    assert payload["snow"]["flag_comparison"] == ">="
    # every unit is one the website's length converter reads
    assert set(payload["units"].values()) <= {"mm", "cm", "in"}
    assert set(payload["units"]) >= {row["variable"] for row in daily["exceedance"]}


def test_a_share_in_the_file_can_be_counted_again_from_the_file():
    init = dt.datetime(2026, 12, 5, 0, tzinfo=UTC)
    rng = np.random.default_rng(5)
    series = {m: {"precip_mm": list(rng.gamma(0.3, 2.0, 12)), "snow_liquid_mm": list(rng.gamma(0.3, 1.0, 12))}
              for m in ("c00", "p01", "p02", "p03", "p04")}
    daily = gp.build_payload(series, init_time=init, forecast_hours=list(range(6, 73, 6)),
                             area={}, members_requested=list(series))["daily"]
    for row in daily["exceedance"]:
        totals = daily[row["variable"]]
        for day, share in enumerate(row["share"]):
            have = [v[day] for v in totals.values() if v is not None and v[day] is not None]
            assert share == round(sum(v >= row["threshold"] for v in have) / len(have), 3)
            assert row["members"][day] == len(have)


# --- the exporter picks a run that is complete -----------------------------------


@pytest.fixture(scope="module")
def exporter():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "export_gefs_basin_precip.py"
    spec = importlib.util.spec_from_file_location("_export_gefs_basin_precip", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeGefs:
    init_cadence_hours = 6

    def __init__(self, latest: dt.datetime, complete: set):
        self._latest, self._complete, self.probed = latest, complete, []

    def latest_init(self, *, max_fxx):
        return self._latest

    def is_published(self, init, fxx, product=None):
        self.probed.append((init.hour, fxx))
        return init in self._complete


def test_an_init_given_by_hand_is_taken_as_it_is(exporter):
    got = exporter._resolve_init_time("2026-12-04 12", 384, source=_FakeGefs(None, set()))
    assert got == dt.datetime(2026, 12, 4, 12, tzinfo=UTC)


def test_the_run_latest_init_hands_back_unprobed_is_checked(exporter):
    # At 02:30 UTC latest_init's fixed rule says 00Z, 2.5 h old: nowhere near complete.
    newest = dt.datetime(2026, 12, 5, 0, tzinfo=UTC)
    src = _FakeGefs(newest, {newest - dt.timedelta(hours=6)})
    assert exporter._resolve_init_time(None, 384, source=src) == newest - dt.timedelta(hours=6)
    assert src.probed == [(0, 384), (18, 384)]
    done = _FakeGefs(newest, {newest})
    assert exporter._resolve_init_time(None, 384, source=done) == newest and done.probed == [(0, 384)]
