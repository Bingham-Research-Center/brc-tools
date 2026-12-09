"""``scripts/export_hrrr_kvel_crosswind.py``: four airports from one fetch (no network)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
import xarray as xr

from brc_tools.download import push_data
from brc_tools.nwp.aviation import BASINWX_AIRPORTS

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_hrrr_kvel_crosswind.py"
INIT_ARG = "2026-04-24 12"
STAMP = "20260424_1200"


@pytest.fixture
def exporter():
    spec = importlib.util.spec_from_file_location("_export_hrrr_kvel_crosswind", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _basin_dataset() -> xr.Dataset:
    """A regular grid over all four airports, three 15-min steps, a southerly 10 m/s."""
    lat1d = np.arange(39.9, 40.61, 0.05)
    lon1d = np.arange(-110.6, -108.59, 0.05)
    lon2d, lat2d = np.meshgrid(lon1d, lat1d)
    times = np.datetime64("2026-04-24T12:00:00") + np.arange(3) * np.timedelta64(15, "m")
    shape = (3, *lat2d.shape)

    def field(value):
        return ("time", "y", "x"), np.full(shape, value, dtype=float)

    return xr.Dataset(
        {
            "wind_u_10m": field(0.0), "wind_v_10m": field(10.0), "wind_gust_10m": field(12.0),
            "cloud_ceiling": field(2500.0), "terrain_height": field(1600.0),
            "visibility": field(16093.44),
            "ceiling_arrived": ("time", np.ones(3, dtype=bool)),
        },
        coords={"time": times, "latitude": (("y", "x"), lat2d), "longitude": (("y", "x"), lon2d)},
    )


@pytest.fixture
def fetches(exporter, monkeypatch):
    calls: list[dict] = []

    def fake_fetch(**kwargs):
        calls.append(kwargs)
        return _basin_dataset()

    monkeypatch.setattr(exporter, "fetch_airport_winds", fake_fetch)
    return calls


def _name(airport: str) -> str:
    return f"forecast_hrrr_{airport.lower()}_crosswind_{STAMP}Z.json"


def test_four_airports_from_one_fetch(exporter, fetches, tmp_path):
    rc = exporter.main([
        "--airports", "KVEL,K74V,K4V0,KU69", "--dry-run",
        "--init-time", INIT_ARG, "--output-dir", str(tmp_path),
    ])

    assert rc == 0
    assert len(fetches) == 1
    assert fetches[0]["forecast_hours"] == list(range(0, 19))
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(_name(a) for a in BASINWX_AIRPORTS)
    for airport in BASINWX_AIRPORTS:
        payload = json.loads((tmp_path / _name(airport)).read_text())
        assert payload["airport"] == airport
        assert payload["model"] == "hrrr_subh"
        assert payload["init_time"] == "2026-04-24T12:00:00Z"
        assert payload["series"]["ceiling_ft_agl"] == [3000] * 3  # 900 m above ground
        assert payload["series"]["visibility_sm"] == [10.0] * 3

    duchesne = json.loads((tmp_path / _name("KU69")).read_text())
    assert duchesne["runway_headings_deg"] == [180, 360, 90, 270]
    runway_series = [k for k in duchesne["series"] if "wind_kt_" in k]
    assert len(runway_series) == 8


def test_airport_alone_still_means_kvel(exporter, fetches, tmp_path):
    """What the KVEL cron passes: --airport KVEL, no --airports."""
    rc = exporter.main(["--airport", "KVEL", "--product", "subh", "--max-fxx", "6",
                        "--dry-run", "--init-time", INIT_ARG, "--output-dir", str(tmp_path)])
    assert rc == 0
    assert fetches[0]["forecast_hours"] == list(range(0, 7))
    assert [p.name for p in tmp_path.iterdir()] == [_name("KVEL")]


def test_airports_wins_over_airport_and_keeps_its_order(exporter, fetches, tmp_path):
    args = exporter.parse_args(["--airport", "KVEL", "--airports", "KU69, K74V,KU69"])
    assert exporter._airport_ids(args) == ["KU69", "K74V"]


def test_unknown_airport_is_refused_before_any_fetch(exporter, fetches, tmp_path):
    rc = exporter.main(["--airports", "KVEL,KXXX", "--dry-run",
                        "--init-time", INIT_ARG, "--output-dir", str(tmp_path)])
    assert rc == 2
    assert fetches == []
    assert list(tmp_path.iterdir()) == []


def test_winds_that_never_arrive_send_nothing_and_exit_1(exporter, tmp_path, monkeypatch):
    # End to end through the real fetch: gust still arrives, the 10 m wind never does.
    import time

    from _nwp_fakes import fail_when, lambert_grid, make_fake_herbie

    from brc_tools.nwp import source

    monkeypatch.setenv("BRC_TOOLS_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.delenv("BRC_TOOLS_HERBIE_CACHE", raising=False)
    monkeypatch.setattr(time, "sleep", lambda secs: None)
    fake = make_fake_herbie(lambert_grid())
    fake.fail = [fail_when(contains="UGRD")]
    monkeypatch.setattr(source, "Herbie", fake)
    sent: list = []
    monkeypatch.setattr(push_data, "send_json_to_all", lambda *a, **k: sent.append(a))

    out = tmp_path / "out"
    rc = exporter.main(["--airport", "KVEL", "--max-fxx", "2", "--upload",
                        "--init-time", INIT_ARG, "--output-dir", str(out)])
    assert rc == 1
    assert list(out.iterdir()) == []
    assert sent == []


def test_one_airport_failing_to_build_does_not_stop_the_rest(exporter, fetches, tmp_path, monkeypatch):
    real = exporter.build_airport_crosswind_payload

    def flaky(ds, *, airport, **kw):
        if airport == "K74V":
            raise ValueError("no designators")
        return real(ds, airport=airport, **kw)

    monkeypatch.setattr(exporter, "build_airport_crosswind_payload", flaky)
    rc = exporter.main(["--airports", "KVEL,K74V,K4V0", "--dry-run",
                        "--init-time", INIT_ARG, "--output-dir", str(tmp_path)])
    assert rc == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([_name("KVEL"), _name("K4V0")])


def test_upload_sends_each_file_to_forecasts(exporter, fetches, tmp_path, monkeypatch):
    sent: list[tuple] = []
    monkeypatch.setattr(push_data, "load_config_urls", lambda: ("k" * 32, ["https://a.example", "https://b.example"]))

    def fake_send(urls, fpath, file_data, api_key):
        if "k4v0" in fpath:
            raise RuntimeError("Primary upload failed")
        sent.append((tuple(urls), Path(fpath).name, file_data))

    monkeypatch.setattr(push_data, "send_json_to_all", fake_send)
    rc = exporter.main(["--airports", "K74V,K4V0,KU69", "--upload",
                        "--server-url", "https://www.basinwx.dev",
                        "--init-time", INIT_ARG, "--output-dir", str(tmp_path)])

    # --server-url replaces the configured hosts; one failed send does not stop the next
    assert sent == [
        (("https://www.basinwx.dev",), _name("K74V"), "forecasts"),
        (("https://www.basinwx.dev",), _name("KU69"), "forecasts"),
    ]
    assert rc == 1


def test_dry_run_never_uploads(exporter, fetches, tmp_path, monkeypatch):
    monkeypatch.setattr(push_data, "load_config_urls", lambda: pytest.fail("read the upload config"))
    rc = exporter.main(["--airports", "KVEL", "--upload", "--dry-run",
                        "--init-time", INIT_ARG, "--output-dir", str(tmp_path)])
    assert rc == 0
