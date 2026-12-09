"""NBM airports payload and exporter, from the real 18Z fixtures through a stubbed fetch."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest
import requests

from brc_tools.nwp import nbm_text
from brc_tools.nwp.nbm_text import (
    build_nbm_airports_payload,
    bulletin_url,
    fetch_blocks,
    iter_station_blocks,
    latest_run,
)

FIXTURES = Path(__file__).parent / "fixtures" / "nbm"
FILES = {"NBH": "blend_nbhtx.t18z.four", "NBS": "blend_nbstx.t18z.four"}
INIT = dt.datetime(2026, 12, 8, 18, tzinfo=dt.timezone.utc)
AIRPORTS = ("KVEL", "K74V", "K4V0", "KU69")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_nbm_airports.py"


def _blocks(kind, drop=()):
    with (FIXTURES / FILES[kind]).open() as lines:
        return {b.station: b for b in iter_station_blocks(lines, AIRPORTS) if b.station not in drop}


class FakeResponse:
    """What ``requests.get(stream=True)`` hands back, as far as the fetch uses it."""

    def __init__(self, path: Path | None, status: int = 200):
        self.path, self.status_code, self.encoding = path, status, None
        self.lines_read = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def iter_lines(self, decode_unicode=False):
        yield "1"  # the real file opens with this line
        with self.path.open() as handle:
            for line in handle:
                self.lines_read += 1
                yield line.rstrip("\n")


@pytest.fixture
def stub_s3(monkeypatch):
    """Serve the two fixtures for the 18Z URLs; anything else is a 404."""
    state = {"gets": [], "fail": {}, "responses": []}

    def fake_get(url, stream=False, timeout=None):
        state["gets"].append(url)
        assert stream and timeout == nbm_text.GET_TIMEOUT
        if state["fail"].get(url, 0) > 0:
            state["fail"][url] -= 1
            raise requests.ConnectionError("injected")
        for kind, name in FILES.items():
            if url == bulletin_url(INIT, kind):
                response = FakeResponse(FIXTURES / name)
                state["responses"].append(response)
                return response
        return FakeResponse(None, status=404)

    monkeypatch.setattr(nbm_text.requests, "get", fake_get)
    monkeypatch.setattr(nbm_text.time, "sleep", lambda secs: None)
    return state


def test_urls():
    assert bulletin_url(INIT, "NBH") == (
        "https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.20261208/18/text/blend_nbhtx.t18z")
    assert bulletin_url(INIT, "NBS").endswith("/blend.20261208/18/text/blend_nbstx.t18z")


def test_payload_from_both_bulletins():
    now = dt.datetime(2026, 12, 8, 19, 25, 7, tzinfo=dt.timezone.utc)
    payload = build_nbm_airports_payload(_blocks("NBH"), _blocks("NBS"), init=INIT, now=now)

    assert {k: v for k, v in payload.items() if k != "airports"} == {
        "model": "nbm", "product": "airport_flight_chances",
        "init_time": "2026-12-08T18:00:00Z", "generated_at": "2026-12-08T19:25:07Z",
    }
    assert "nbm_version" not in payload  # neither the path nor the header gives one
    assert [a["id"] for a in payload["airports"]] == ["KVEL", "K74V", "K4V0", "KU69"]
    for airport in payload["airports"]:
        hourly, three = airport["hourly"], airport["three_hourly"]
        assert len(hourly["valid_times"]) == 25 and len(three["valid_times"]) == 16
        assert set(hourly["chance_pct"]) == {"cig_mvfr", "cig_ifr", "cig_lifr",
                                             "vis_mvfr", "vis_ifr", "vis_lifr"}
        assert set(three["chance_pct"]) == {"cig_ifr", "vis_ifr"}
        # the three-hourly part starts after the last hourly time
        assert three["valid_times"][0] > hourly["valid_times"][-1]
        for part in (hourly, three):
            for values in part["chance_pct"].values():
                assert len(values) == len(part["valid_times"])
                assert all(v is None or (isinstance(v, int) and 0 <= v <= 100) for v in values)
    kvel = payload["airports"][0]
    assert kvel["hourly"]["chance_pct"]["cig_mvfr"][:3] == [58, 37, 13]
    assert kvel["three_hourly"]["valid_times"][0] == "2026-12-09T21:00:00Z"
    json.dumps(payload, allow_nan=False)


def test_an_airport_in_one_bulletin_has_that_part_alone():
    payload = build_nbm_airports_payload(_blocks("NBH"), _blocks("NBS", drop=("K74V",)), init=INIT)
    roosevelt = payload["airports"][1]
    assert roosevelt["id"] == "K74V" and set(roosevelt) == {"id", "hourly"}

    payload = build_nbm_airports_payload(_blocks("NBH", drop=("KU69",)), _blocks("NBS"), init=INIT)
    duchesne = payload["airports"][3]
    assert set(duchesne) == {"id", "three_hourly"}
    assert len(duchesne["three_hourly"]["valid_times"]) == 23  # no hourly leads to follow


def test_an_airport_in_neither_is_left_out_and_none_at_all_raises():
    payload = build_nbm_airports_payload(_blocks("NBH", drop=("K4V0",)),
                                         _blocks("NBS", drop=("K4V0",)), init=INIT)
    assert [a["id"] for a in payload["airports"]] == ["KVEL", "K74V", "KU69"]
    with pytest.raises(ValueError, match="none of the airports"):
        build_nbm_airports_payload({}, {}, init=INIT)


def test_fetch_keeps_the_four_blocks_and_stops_reading(stub_s3):
    blocks = fetch_blocks(bulletin_url(INIT, "NBH"), AIRPORTS, init=INIT)
    assert set(blocks) == set(AIRPORTS)
    assert all(b.kind == "NBH" and b.init == INIT for b in blocks.values())
    # two airports wanted: the read stops at the header after the second (K74V, line 79)
    fetch_blocks(bulletin_url(INIT, "NBH"), ["K4V0", "K74V"], init=INIT)
    assert stub_s3["responses"][-1].lines_read == 79


def test_fetch_drops_a_block_of_another_run_and_retries_once(stub_s3):
    url = bulletin_url(INIT, "NBS")
    other = INIT - dt.timedelta(hours=1)
    assert fetch_blocks(url, AIRPORTS, init=other) == {}

    stub_s3["fail"][url] = 1
    assert set(fetch_blocks(url, AIRPORTS, init=INIT)) == set(AIRPORTS)
    stub_s3["fail"][url] = 2
    with pytest.raises(requests.ConnectionError):
        fetch_blocks(url, AIRPORTS, init=INIT)
    with pytest.raises(requests.HTTPError):
        fetch_blocks(bulletin_url(other, "NBS"), AIRPORTS, init=other)  # 404, twice


def test_latest_run_is_the_newest_with_both_bulletins(monkeypatch):
    up = {bulletin_url(INIT, "NBH"), bulletin_url(INIT, "NBS"),
          bulletin_url(INIT + dt.timedelta(hours=1), "NBH")}  # 19Z: NBS not there yet
    heads = []

    def fake_head(url, timeout=None):
        heads.append(url)
        return FakeResponse(None, status=200 if url in up else 404)

    monkeypatch.setattr(nbm_text.requests, "head", fake_head)
    now = dt.datetime(2026, 12, 8, 20, 25, tzinfo=dt.timezone.utc)
    assert latest_run(now) == INIT
    assert heads[0] == bulletin_url(now.replace(minute=0), "NBH")
    assert latest_run(now + dt.timedelta(hours=4)) is None  # nothing in the last four runs


# ── the exporter ─────────────────────────────────────────────────────────


@pytest.fixture
def exporter():
    spec = importlib.util.spec_from_file_location("_export_nbm_airports", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_exporter_writes_one_file_stamped_with_the_run(exporter, stub_s3, tmp_path):
    rc = exporter.main(["--dry-run", "--init-time", "2026-12-08 18", "--output-dir", str(tmp_path)])
    assert rc == 0
    assert [p.name for p in tmp_path.iterdir()] == ["forecast_nbm_airports_20261208_1800Z.json"]
    payload = json.loads(next(tmp_path.iterdir()).read_text())
    assert payload["init_time"] == "2026-12-08T18:00:00Z"
    assert [a["id"] for a in payload["airports"]] == list(AIRPORTS)
    assert len(stub_s3["gets"]) == 2


def test_exporter_sends_nothing_when_a_bulletin_cannot_be_read(exporter, stub_s3, tmp_path):
    stub_s3["fail"][bulletin_url(INIT, "NBS")] = 2
    rc = exporter.main(["--dry-run", "--init-time", "2026-12-08 18", "--output-dir", str(tmp_path)])
    assert rc == 1
    assert list(tmp_path.iterdir()) == []


def test_exporter_exits_1_when_no_run_is_up(exporter, monkeypatch, tmp_path):
    monkeypatch.setattr(exporter.nbm_text, "latest_run", lambda: None)
    assert exporter.main(["--dry-run", "--output-dir", str(tmp_path)]) == 1
    assert list(tmp_path.iterdir()) == []
