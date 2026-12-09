"""REFS member counts: the share-to-count rule, the member count, and the payload. No network."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from brc_tools.nwp import refs_airports
from brc_tools.nwp.aviation import BASINWX_AIRPORTS
from brc_tools.nwp.refs_airports import (
    REFS_ALIASES,
    WHOLE_MEMBER_TOLERANCE,
    build_refs_airports_payload,
    count_from_percent,
    fetch_lead,
    fetch_members,
    members_from_search,
)
from brc_tools.nwp.source import NWPSource, load_lookups

INIT = dt.datetime(2026, 12, 8, 12)
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_refs_airports.py"
FIXTURES = Path(__file__).parent / "fixtures" / "refs"


# ── share -> count (values REFS really stores: findings F1, F13) ──────────


@pytest.mark.parametrize("percent, members, want", [
    (7.0, 14, 1), (14.5, 14, 2), (93.0, 14, 13), (100.0, 14, 14), (0.0, 14, 0),
    (7.5, 13, 1),
    (8.5, 13, None),   # a 1/12 point: fewer members contributed there than the idx says
    (50.0, 13, None),  # 6.5 members
    (16.5, 6, 1),
    (float("nan"), 14, None), (None, 14, None), (7.0, None, None),
])
def test_count_from_percent(percent, members, want):
    assert count_from_percent(percent, members) == want


def test_every_stored_share_of_a_full_step_is_a_whole_member():
    """The CONUS values of three real fields (findings F1): none is lost to the tolerance."""
    stored = {
        14: [0, 7.0, 14.5, 21.5, 28.5, 35.5, 43.0, 50.0, 57.0, 64.5, 71.5, 78.5, 85.5, 93.0, 100],
        13: [0, 7.5, 15.5, 23.0, 31.0, 38.5, 46.0, 54.0, 61.5, 69.0, 77.0, 84.5, 92.5, 100],
        6: [0, 16.5, 33.5, 50.0, 66.5, 83.5, 100],
    }
    for members, values in stored.items():
        assert [count_from_percent(v, members) for v in values] == list(range(members + 1))
    assert WHOLE_MEMBER_TOLERANCE == 0.05  # manifest 2.12.0's rule


# ── members ──────────────────────────────────────────────────────────────


def test_members_from_search():
    line = ":HGT:cloud ceiling:48 hour fcst:prob <915:prob fcst 0/13:"
    assert members_from_search(line) == 13
    assert members_from_search([line, line.replace("<915", "<305")]) == 13
    assert members_from_search([line, line.replace("0/13", "0/14")]) is None  # they disagree
    assert members_from_search([line, ":VIS:surface:48 hour fcst:"]) is None
    assert members_from_search([]) is None


@pytest.mark.parametrize("fxx, want", [(6, 14), (48, 13), (60, 6)])
def test_members_of_the_real_index_files(fxx, want):
    text = (FIXTURES / f"refs.t12z.prob.f{fxx:02d}.conus.grib2.idx").read_text()
    lines = [":" + ":".join(line.split(":")[3:]) for line in text.splitlines()]
    wanted = [line for line in lines if "HGT:cloud ceiling" in line or "VIS:surface" in line]
    assert len(wanted) == 14 and members_from_search(wanted) == want


def test_fetch_members_reads_the_inventory(monkeypatch):
    asked = []

    class FakeHerbie:
        def __init__(self, date, **kwargs):
            asked.append((date, kwargs))

        def inventory(self, search):
            assert search == refs_airports.MEMBERS_SEARCH
            if asked[-1][1]["fxx"] == 7:
                raise ValueError("no index")
            return pd.DataFrame({"search_this": [
                ":VIS:surface:6 hour fcst:prob <1600:prob fcst 0/14:",
                ":HGT:cloud ceiling:6 hour fcst:prob <915:prob fcst 0/14:",
            ]})

    monkeypatch.setattr(refs_airports, "Herbie", FakeHerbie)
    aware = INIT.replace(tzinfo=dt.timezone.utc)
    assert fetch_members(aware, 6) == 14
    assert asked[0][0] == INIT  # naive UTC, as Herbie wants
    assert asked[0][1] == {"model": "refs", "product": "prob", "fxx": 6, "verbose": False}
    assert fetch_members(INIT, 7) is None  # an unreadable index is "not known", not a crash


# ── payload ──────────────────────────────────────────────────────────────

AIRPORT_CFG = load_lookups()["airports"]


def _lead_dataset(percent_at: dict[str, dict[str, float]], default=0.0, drop=()) -> xr.Dataset:
    """A regular grid over the Basin; each airport's nearest point holds its own share."""
    lat1d = np.arange(39.9, 40.61, 0.05)
    lon1d = np.arange(-110.6, -108.59, 0.05)
    lon2d, lat2d = np.meshgrid(lon1d, lat1d)
    data = {}
    for key, alias in REFS_ALIASES.items():
        if key in drop:
            continue
        field = np.full((1, *lat2d.shape), default)
        for airport, shares in percent_at.items():
            cfg = AIRPORT_CFG[airport]
            j = int(np.abs(lat1d - cfg["lat"]).argmin())
            i = int(np.abs(lon1d - cfg["lon"]).argmin())
            field[0, j, i] = shares.get(key, default)
        data[alias] = (("time", "y", "x"), field)
    return xr.Dataset(data, coords={"time": [np.datetime64("2026-12-08T13:00:00")],
                                    "latitude": (("y", "x"), lat2d),
                                    "longitude": (("y", "x"), lon2d)})


def test_payload_counts_members_per_airport_and_lead():
    members = {1: 14, 2: 14, 3: None, 4: 13, 5: 6}
    leads = {
        1: _lead_dataset({"KVEL": {"cig_mvfr": 7.0, "vis_ifr": 100.0}, "KU69": {"cig_mvfr": 93.0}}),
        2: _lead_dataset({"KVEL": {"cig_mvfr": 14.5}}, drop=("vis_lifr",)),  # one message lost
        3: _lead_dataset({}),                                   # the member count was not read
        4: _lead_dataset({"KVEL": {"cig_mvfr": 8.5, "cig_ifr": 7.5}}),  # 8.5 % of 13: not whole
        5: None,                                                # nothing arrived
    }
    now = dt.datetime(2026, 12, 8, 16, 10, 30, tzinfo=dt.timezone.utc)
    payload = build_refs_airports_payload(
        INIT, leads=range(1, 6), now=now,
        fetch=lambda init, fxx: leads[fxx], members_for=lambda init, fxx: members[fxx],
    )

    assert {k: v for k, v in payload.items() if k != "airports"} == {
        "model": "refs", "product": "airport_flight_members",
        "init_time": "2026-12-08T12:00:00Z", "generated_at": "2026-12-08T16:10:30Z",
    }
    assert [a["id"] for a in payload["airports"]] == list(BASINWX_AIRPORTS)
    kvel, duchesne = payload["airports"][0], payload["airports"][3]
    assert (kvel["lat"], kvel["lon"]) == (40.4408, -109.5104)
    assert kvel["valid_times"] == [f"2026-12-08T{h}:00:00Z" for h in (13, 14, 15, 16, 17)]
    assert kvel["members"] == [14, 14, None, 13, None]
    assert list(kvel["count"]) == ["cig_mvfr", "cig_ifr", "cig_lifr", "vis_mvfr", "vis_ifr", "vis_lifr"]
    assert kvel["count"]["cig_mvfr"] == [1, 2, None, None, None]
    assert kvel["count"]["cig_ifr"] == [0, 0, None, 1, None]
    assert kvel["count"]["vis_ifr"] == [14, 0, None, 0, None]
    assert kvel["count"]["vis_lifr"] == [0, None, None, 0, None]
    assert duchesne["count"]["cig_mvfr"] == [13, 0, None, 0, None]  # its own grid point
    for airport in payload["airports"]:
        assert len(airport["members"]) == len(airport["valid_times"]) == 5
        for values in airport["count"].values():
            assert len(values) == 5
            for count, n in zip(values, airport["members"]):
                assert count is None or 0 <= count <= n
    json.dumps(payload, allow_nan=False)


def test_no_lead_at_all_raises_and_f00_is_refused():
    with pytest.raises(RuntimeError, match="No REFS lead arrived"):
        build_refs_airports_payload(INIT, leads=[1, 2], fetch=lambda i, f: None,
                                    members_for=lambda i, f: 14)
    with pytest.raises(ValueError, match="no f00"):
        build_refs_airports_payload(INIT, leads=range(0, 3), fetch=lambda i, f: None,
                                    members_for=lambda i, f: 14)
    assert list(refs_airports.LEADS) == list(range(1, 61))


def test_fetch_lead_is_one_cropped_hour_of_the_prob_file(monkeypatch):
    calls = []

    def fake_fetch(self, **kwargs):
        calls.append((self.model, kwargs))
        if kwargs["forecast_hours"] == [9]:
            raise RuntimeError("No data returned")
        return "dataset"

    monkeypatch.setattr(NWPSource, "fetch", fake_fetch)
    assert fetch_lead(INIT.replace(tzinfo=dt.timezone.utc), 6) == "dataset"
    assert calls[0] == ("refs", {
        "init_time": INIT, "forecast_hours": [6], "variables": list(REFS_ALIASES.values()),
        "product": "prob", "region": "uinta_basin",
    })
    assert fetch_lead(INIT, 9) is None


# ── the exporter ─────────────────────────────────────────────────────────


@pytest.fixture
def exporter():
    spec = importlib.util.spec_from_file_location("_export_refs_airports", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_exporter_writes_one_file_stamped_with_the_run(exporter, monkeypatch, tmp_path):
    def fake_build(init):
        return build_refs_airports_payload(
            init, leads=[1, 2], fetch=lambda i, f: _lead_dataset({"KVEL": {"cig_mvfr": 7.0}}),
            members_for=lambda i, f: 14)

    monkeypatch.setattr(exporter.refs_airports, "build_refs_airports_payload", fake_build)
    rc = exporter.main(["--dry-run", "--init-time", "2026-12-08 12", "--output-dir", str(tmp_path)])
    assert rc == 0
    assert [p.name for p in tmp_path.iterdir()] == ["forecast_refs_airports_20261208_1200Z.json"]
    payload = json.loads(next(tmp_path.iterdir()).read_text())
    assert payload["airports"][0]["count"]["cig_mvfr"] == [1, 1]


def test_exporter_exits_1_and_writes_nothing_when_the_build_fails(exporter, monkeypatch, tmp_path):
    def boom(init):
        raise RuntimeError("No REFS lead arrived")

    monkeypatch.setattr(exporter.refs_airports, "build_refs_airports_payload", boom)
    assert exporter.main(["--dry-run", "--init-time", "2026-12-08 12", "--output-dir", str(tmp_path)]) == 1
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("complete, want_hour", [({18}, 18), ({12}, 12), (set(), 6)])
def test_exporter_takes_the_newest_run_whose_f60_is_up(exporter, monkeypatch, complete, want_hour):
    """latest_init's own answer is not probed: a run whose f60 is not up yet is stepped past."""
    asked, probes = {}, []

    def fake_latest(self, now=None, *, max_fxx=None, product=None):
        asked.update(model=self.model, max_fxx=max_fxx, product=product)
        return dt.datetime(2026, 12, 8, 18, tzinfo=dt.timezone.utc)

    def fake_published(self, init, fxx, product=None):
        probes.append((init.hour, fxx, product))
        return init.hour in complete

    monkeypatch.setattr(NWPSource, "latest_init", fake_latest)
    monkeypatch.setattr(NWPSource, "is_published", fake_published)
    assert exporter._resolve_init(None) == dt.datetime(2026, 12, 8, want_hour)  # naive UTC
    assert asked == {"model": "refs", "max_fxx": 60, "product": "prob"}
    assert probes[0] == (18, 60, "prob") and len(probes) <= 2
    assert exporter._resolve_init("2026-12-08 12") == dt.datetime(2026, 12, 8, 12)
