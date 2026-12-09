"""Unit tests for crosswind / headwind math and aviation payload shape."""

from __future__ import annotations

import datetime as dt
import time

import numpy as np
import pytest
import xarray as xr
from _nwp_fakes import fail_when, lambert_grid, make_fake_herbie

from brc_tools.nwp import aviation, source
from brc_tools.nwp.aviation import (
    BASINWX_AIRPORTS,
    build_airport_crosswind_payload,
    fetch_airport_winds,
)
from brc_tools.nwp.derived import KT_PER_MS, crosswind_kt, headwind_kt
from brc_tools.nwp.source import NWPSource


class TestCrosswindMath:
    """Canonical cases for runway-relative wind decomposition.

    Wind vector (u, v) is eastward/northward in m/s; runway heading is
    degrees true (0 = N, 90 = E). Positive headwind = opposes aircraft,
    positive crosswind = from the right of the aircraft.
    """

    def test_calm_wind(self):
        assert headwind_kt(0.0, 0.0, 0) == pytest.approx(0.0)
        assert crosswind_kt(0.0, 0.0, 0) == pytest.approx(0.0)

    def test_pure_headwind_runway_360(self):
        # Aircraft landing on runway 36 (heading 0°/true north).
        # Wind FROM the north at 10 m/s -> u=0, v=-10.
        hw = headwind_kt(0.0, -10.0, 0)
        cw = crosswind_kt(0.0, -10.0, 0)
        assert hw == pytest.approx(10.0 * KT_PER_MS, rel=1e-6)
        assert cw == pytest.approx(0.0, abs=1e-9)

    def test_pure_tailwind_runway_360(self):
        # Wind FROM the south -> u=0, v=+10.
        hw = headwind_kt(0.0, 10.0, 0)
        assert hw == pytest.approx(-10.0 * KT_PER_MS, rel=1e-6)

    def test_right_crosswind_runway_360(self):
        # Aircraft heading north; wind FROM the east (right of aircraft)
        # at 10 m/s -> u=-10, v=0. Expect positive crosswind.
        cw = crosswind_kt(-10.0, 0.0, 0)
        hw = headwind_kt(-10.0, 0.0, 0)
        assert cw == pytest.approx(10.0 * KT_PER_MS, rel=1e-6)
        assert hw == pytest.approx(0.0, abs=1e-9)

    def test_left_crosswind_runway_360(self):
        # Aircraft heading north; wind FROM the west -> u=+10, v=0.
        cw = crosswind_kt(10.0, 0.0, 0)
        assert cw == pytest.approx(-10.0 * KT_PER_MS, rel=1e-6)

    def test_pure_headwind_runway_090(self):
        # Aircraft heading 090 (east). Wind FROM the east -> u=-10, v=0.
        hw = headwind_kt(-10.0, 0.0, 90)
        cw = crosswind_kt(-10.0, 0.0, 90)
        assert hw == pytest.approx(10.0 * KT_PER_MS, rel=1e-6)
        assert cw == pytest.approx(0.0, abs=1e-9)

    def test_kvel_runway_17_quartering(self):
        # KVEL runway 17 heading = 179° true (FAA redesignation 16/34 ->
        # 17/35). 45° right of heading = 224°.
        # Wind FROM 224° at 10 m/s (u, v from wind_components):
        #   u = -10 sin(224°), v = -10 cos(224°).
        from brc_tools.nwp.derived import wind_components

        u, v = wind_components(10.0, 224.0)
        hw = headwind_kt(u, v, 179)
        cw = crosswind_kt(u, v, 179)
        # 45° quartering headwind from the right: hw = cw = 10/sqrt(2).
        expected = 10.0 / np.sqrt(2.0) * KT_PER_MS
        assert hw == pytest.approx(expected, rel=1e-6)
        assert cw == pytest.approx(expected, rel=1e-6)

    def test_array_input(self):
        u = np.array([0.0, -10.0, 10.0])
        v = np.array([-10.0, 0.0, 0.0])
        hw = headwind_kt(u, v, 0)
        cw = crosswind_kt(u, v, 0)
        np.testing.assert_allclose(hw, np.array([10.0, 0.0, 0.0]) * KT_PER_MS, atol=1e-9)
        np.testing.assert_allclose(cw, np.array([0.0, 10.0, -10.0]) * KT_PER_MS, atol=1e-9)


class TestAviationPayload:
    """Shape-level validation of the aviation JSON payload."""

    @pytest.fixture
    def kvel_dataset(self) -> xr.Dataset:
        """Minimal synthetic HRRR grid centred on KVEL with 3 time steps."""
        lats = np.array([[40.40, 40.40, 40.40],
                         [40.44, 40.44, 40.44],
                         [40.48, 40.48, 40.48]])
        lons = np.array([[-109.55, -109.51, -109.47],
                         [-109.55, -109.51, -109.47],
                         [-109.55, -109.51, -109.47]])
        times = np.array(
            [np.datetime64("2026-04-24T12:00:00"),
             np.datetime64("2026-04-24T12:15:00"),
             np.datetime64("2026-04-24T12:30:00")]
        )
        # Constant 10 m/s southerly wind (u=0, v=+10).
        u = np.zeros((3, 3, 3), dtype=float)
        v = np.full((3, 3, 3), 10.0, dtype=float)
        ds = xr.Dataset(
            data_vars={
                "u10": (("time", "y", "x"), u),
                "v10": (("time", "y", "x"), v),
                "gust": (("time", "y", "x"), np.full((3, 3, 3), 12.0)),
            },
            coords={
                "time": times,
                "latitude": (("y", "x"), lats),
                "longitude": (("y", "x"), lons),
            },
        )
        return ds

    def test_payload_shape(self, kvel_dataset):
        init = dt.datetime(2026, 4, 24, 12, 0)
        payload = build_airport_crosswind_payload(
            kvel_dataset, airport="KVEL", init_time=init, product="subh"
        )
        assert payload["model"] == "hrrr_subh"
        assert payload["airport"] == "KVEL"
        assert payload["runway_headings_deg"] == [179, 359]
        assert payload["forecast_minutes"] == [0, 15, 30]
        assert len(payload["valid_times"]) == 3
        for key in ("wind_speed_kt", "wind_dir_deg", "gust_kt",
                    "crosswind_kt_179", "crosswind_kt_359",
                    "headwind_kt_179", "headwind_kt_359"):
            assert key in payload["variables"]
            assert key in payload["series"]
            assert len(payload["series"][key]) == 3

    def test_payload_values_southerly_wind(self, kvel_dataset):
        # u=0, v=+10: wind blows toward north, FROM south (180°).
        # Runway 17 (heading 179°, nearly due south) faces the wind ->
        # positive headwind; runway 35 (heading 359°) has wind from
        # behind -> negative headwind. 359 - 179 = 180 exactly, so the
        # two headwinds are antisymmetric.
        init = dt.datetime(2026, 4, 24, 12, 0)
        payload = build_airport_crosswind_payload(
            kvel_dataset, airport="KVEL", init_time=init
        )
        wind_speed = payload["series"]["wind_speed_kt"][0]
        assert wind_speed == pytest.approx(10.0 * KT_PER_MS, rel=1e-2)
        hw_359 = payload["series"]["headwind_kt_359"][0]
        hw_179 = payload["series"]["headwind_kt_179"][0]
        assert hw_179 > 0
        assert hw_359 < 0
        assert hw_359 == pytest.approx(-hw_179, rel=1e-6)

    # ── runway names (the dataset's nearest point serves any airport) ───────

    def test_labels_use_the_published_designators(self, kvel_dataset):
        init = dt.datetime(2026, 4, 24, 12, 0)
        payload = build_airport_crosswind_payload(kvel_dataset, airport="K74V", init_time=init)
        assert payload["airport"] == "K74V"
        assert payload["runway_headings_deg"] == [83, 263]
        # floor(83 / 10) would say "Rwy 08"
        assert payload["variables"]["crosswind_kt_083"]["label"] == "Crosswind (Rwy 07)"
        assert payload["variables"]["headwind_kt_263"]["label"] == "Headwind (Rwy 25)"

    def test_duchesne_has_four_runway_ends(self, kvel_dataset):
        init = dt.datetime(2026, 4, 24, 12, 0)
        payload = build_airport_crosswind_payload(kvel_dataset, airport="KU69", init_time=init)
        assert payload["runway_headings_deg"] == [180, 360, 90, 270]
        runway_keys = [k for k in payload["series"] if k.startswith(("crosswind_kt_", "headwind_kt_"))]
        assert sorted(runway_keys) == sorted(
            f"{kind}_kt_{h}" for kind in ("crosswind", "headwind") for h in ("180", "360", "090", "270")
        )
        labels = [payload["variables"][f"crosswind_kt_{h}"]["label"] for h in ("180", "360", "090", "270")]
        assert labels == [f"Crosswind (Rwy {d})" for d in ("17", "35", "08", "26")]
        # 360 and 180 are one runway: the same numbers with the sign turned.
        s = payload["series"]
        assert s["headwind_kt_360"][0] == pytest.approx(-s["headwind_kt_180"][0])

    def test_kvel_labels_are_unchanged(self, kvel_dataset):
        init = dt.datetime(2026, 4, 24, 12, 0)
        payload = build_airport_crosswind_payload(kvel_dataset, airport="KVEL", init_time=init)
        assert payload["elevation_m"] == 1607.6
        assert payload["variables"]["crosswind_kt_179"]["label"] == "Crosswind (Rwy 17)"
        assert payload["variables"]["headwind_kt_359"]["label"] == "Headwind (Rwy 35)"

    @pytest.mark.parametrize("designators", [["17", "35", "08"], None])
    def test_designators_must_align_with_the_headings(self, kvel_dataset, monkeypatch, designators):
        cfg = dict(aviation.load_lookups()["airports"]["KU69"])
        if designators is None:
            del cfg["runway_designators"]
        else:
            cfg["runway_designators"] = designators
        monkeypatch.setattr(aviation, "_airport_config", lambda airport: cfg)
        with pytest.raises(ValueError, match="KU69"):
            build_airport_crosswind_payload(
                kvel_dataset, airport="KU69", init_time=dt.datetime(2026, 4, 24, 12, 0)
            )


def test_the_page_airports_are_all_in_lookups():
    assert BASINWX_AIRPORTS == ("KVEL", "K74V", "K4V0", "KU69")
    assert set(BASINWX_AIRPORTS) <= set(aviation.load_lookups()["airports"])


class TestFetchAirportWinds:
    """One ``NWPSource.fetch`` per forecast hour, against the fake Herbie (no network)."""

    INIT = dt.datetime(2026, 11, 21, 5)

    @pytest.fixture(autouse=True)
    def _isolated(self, monkeypatch, tmp_path):
        monkeypatch.setenv("BRC_TOOLS_LOCK_DIR", str(tmp_path))
        monkeypatch.delenv("BRC_TOOLS_HERBIE_CACHE", raising=False)
        monkeypatch.setattr(time, "sleep", lambda secs: None)

    @staticmethod
    def _install(monkeypatch, **kw):
        fake = make_fake_herbie(lambert_grid(), **kw)
        monkeypatch.setattr(source, "Herbie", fake)
        calls: list[dict] = []
        real_fetch = NWPSource.fetch

        def spy(self, **kwargs):
            calls.append(kwargs)
            return real_fetch(self, **kwargs)

        monkeypatch.setattr(NWPSource, "fetch", spy)
        return fake, calls

    def _minutes(self, ds):
        lead = ds.time.values - np.datetime64(self.INIT)
        return [int(m) for m in lead / np.timedelta64(1, "m")]

    def test_one_fetch_per_hour_and_a_dead_hour_is_skipped(self, monkeypatch):
        fake, calls = self._install(monkeypatch)
        fake.fail = [fail_when(fxx=2, exc=ValueError)]  # every message of f02

        ds = fetch_airport_winds(init_time=self.INIT, forecast_hours=range(0, 4))

        assert [c["forecast_hours"] for c in calls] == [[0], [1], [2], [3]]
        assert {c["region"] for c in calls} == {"uinta_basin"}
        assert {c["product"] for c in calls} == {"subh"}
        # f02 holds minutes 75..120: none of them is there, the rest are, in order.
        assert self._minutes(ds) == [0, 15, 30, 45, 60, 135, 150, 165, 180]
        assert set(ds.data_vars) == {"wind_u_10m", "wind_v_10m", "wind_gust_10m"}
        assert ds["wind_u_10m"].attrs["wind_frame"] == "earth"
        # cropped to the Basin (an index rectangle of the 60 x 80 grid) hour by hour
        assert ds.sizes["y"] < 60 and ds.sizes["x"] < 80

    def test_a_variable_missing_at_one_hour_is_nan_there(self, monkeypatch):
        fake, _ = self._install(monkeypatch)
        fake.fail = [fail_when(fxx=1, contains="GUST")]

        ds = fetch_airport_winds(init_time=self.INIT, forecast_hours=[0, 1, 2])

        assert self._minutes(ds) == [0, 15, 30, 45, 60, 75, 90, 105, 120]
        gust = ds["wind_gust_10m"].isel(y=5, x=5).values
        assert np.isnan(gust[1:5]).all()
        assert np.isfinite(gust[[0, 5, 6, 7, 8]]).all()
        assert np.isfinite(ds["wind_u_10m"].isel(y=5, x=5).values).all()

    def test_no_hour_at_all_raises(self, monkeypatch):
        fake, _ = self._install(monkeypatch)
        fake.fail = [fail_when(exc=ValueError)]
        with pytest.raises(RuntimeError, match="No HRRR subh hour arrived"):
            fetch_airport_winds(init_time=self.INIT, forecast_hours=[0, 1])
