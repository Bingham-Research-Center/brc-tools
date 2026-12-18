"""The 7-day ozone series (``ozone_week_*``): slots, the window, the kept copy, the CLI.

No network: the exporter's Synoptic request is replaced by a list of readings.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import re
from pathlib import Path

import pytest

from brc_tools.obs.ozone_week import (
    HOUR,
    RECENT_HOURS,
    WINDOW_HOURS,
    OzoneSeries,
    Reading,
    hour_of,
)

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 14, 12, 41, 7, tzinfo=UTC)
NEWEST = dt.datetime(2026, 12, 14, 12, tzinfo=UTC)
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_ozone_week.py"
HOUR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:00:00Z$")


def at(hours_back: float, minute: int = 0) -> dt.datetime:
    return NEWEST - HOUR * hours_back + dt.timedelta(minutes=minute)


def filled(rows, now=NOW) -> OzoneSeries:
    series = OzoneSeries()
    series.merge(rows, now)
    return series


# -- slots -------------------------------------------------------------------------------


def test_a_reading_goes_in_the_hour_its_time_falls_in():
    assert hour_of(dt.datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)) == NEWEST
    assert hour_of(dt.datetime(2026, 12, 14, 12, 59, 59, tzinfo=UTC)) == NEWEST
    mountain = dt.timezone(dt.timedelta(hours=-7))
    assert hour_of(dt.datetime(2026, 12, 14, 5, 30, tzinfo=mountain)) == NEWEST
    with pytest.raises(ValueError):
        hour_of(dt.datetime(2026, 12, 14, 12))


def test_a_null_second_sensor_neither_fills_nor_empties_an_hour():
    # What Synoptic sends for QRS: sensor 1 with the value, sensor 2 null, the same time.
    series = filled([
        Reading("QRS", at(0), None, 2, "Roosevelt"),
        Reading("QRS", at(0), 20.0, 1, "Roosevelt"),
        Reading("QRS", at(1), 26.0, 1, "Roosevelt"),
        Reading("QRS", at(1), None, 2, "Roosevelt"),
    ])
    assert series.readings["QRS"] == {at(0): 20.0, at(1): 26.0}
    assert series.merge([Reading("QRS", at(1), None, 1), Reading("QRS", at(1), float("nan"), 1)],
                        NOW) == (0, 0)
    assert series.readings["QRS"][at(1)] == 26.0


def test_the_lowest_sensor_and_its_earliest_reading_in_the_hour_win():
    series = filled([
        Reading("A1", at(2, 30), 44.0, 1),
        Reading("A1", at(2, 5), 41.0, 1),
        Reading("A1", at(2), 99.0, 2),
    ])
    assert series.readings["A1"] == {at(2): 41.0}


def test_a_late_reading_fills_its_hour_and_a_correction_replaces():
    series = filled([Reading("QV4", at(0), 30.0, 1), Reading("QV4", at(3), 33.0, 1)])
    assert series.merge([Reading("QV4", at(2), 32.0, 1), Reading("QV4", at(3), 35.0, 1),
                         Reading("QV4", at(0), 30.0, 1)], NOW) == (1, 1)
    assert series.readings["QV4"] == {at(0): 30.0, at(2): 32.0, at(3): 35.0}


def test_a_reading_after_now_is_left_out():
    series = filled([Reading("QV4", NEWEST + HOUR, 50.0, 1), Reading("QV4", at(0, 59), 31.0, 1)])
    assert series.readings["QV4"] == {at(0): 31.0}


# -- the window --------------------------------------------------------------------------


@pytest.fixture()
def week() -> OzoneSeries:
    rows = [Reading("QRS", at(back), 30.0 + back % 5, 1, "Roosevelt")
            for back in range(0, 200) if back != 3]
    rows += [Reading("A1386", at(back), 40.0, 1, "Whiterocks") for back in (1, 174)]
    rows += [Reading("GONE", at(180), 12.0, 1, "Out of the window")]
    return filled(rows)


def test_the_file_has_175_consecutive_hours_ending_at_the_newest_reading(week):
    payload = week.payload(NOW)
    assert payload["product"] == "ozone_week"
    assert payload["generated_at"] == "2026-12-14T12:41:07Z"
    assert payload["source"] == "Synoptic time series"
    assert payload["units"] == {"ozone": "ppb"}
    hours = payload["hours"]
    assert len(hours) == WINDOW_HOURS == 175
    assert (hours[0], hours[-1]) == ("2026-12-07T06:00:00Z", "2026-12-14T12:00:00Z")
    assert all(HOUR_RE.match(h) for h in hours)
    parsed = [dt.datetime.strptime(h, "%Y-%m-%dT%H:%M:%SZ") for h in hours]
    assert all(b - a == HOUR for a, b in zip(parsed, parsed[1:]))
    json.dumps(payload, allow_nan=False)


def test_each_station_has_one_value_an_hour_and_null_where_it_has_none(week):
    stations = {s["stid"]: s for s in week.payload(NOW)["stations"]}
    assert list(stations) == ["A1386", "QRS"]  # GONE has nothing in the window
    assert all(len(s["ozone"]) == 175 for s in stations.values())
    assert stations["QRS"]["name"] == "Roosevelt"
    qrs = stations["QRS"]["ozone"]
    assert qrs[-1] == 30.0 and qrs[-4] is None and qrs[-5] == 34.0
    assert sum(v is None for v in qrs) == 1
    whiterocks = stations["A1386"]["ozone"]
    assert whiterocks[0] == 40.0 and whiterocks[-2] == 40.0 and whiterocks[-1] is None
    assert sum(v is not None for v in whiterocks) == 2


def test_the_window_ends_at_the_newest_hour_of_any_station():
    series = filled([Reading("QRS", at(2), 30.0, 1), Reading("QV4", at(5), 31.0, 1)])
    payload = series.payload(NOW)
    assert payload["hours"][-1] == "2026-12-14T10:00:00Z"
    assert [s["ozone"][-1] for s in payload["stations"]] == [30.0, None]


def test_prune_keeps_the_window_only(week):
    week.prune()
    assert sorted(week.readings) == ["A1386", "QRS"]
    assert min(week.readings["QRS"]) == at(174)
    assert len(week.readings["QRS"]) == 174  # 175 hours, one never reported
    assert week.payload(NOW)["hours"][0] == "2026-12-07T06:00:00Z"


def test_no_reading_is_no_file():
    assert OzoneSeries().payload(NOW) is None
    assert OzoneSeries().hours() == []


# -- the kept copy -----------------------------------------------------------------------


def test_the_series_survives_a_save(tmp_path, week):
    week.fetched_at = NOW
    path = tmp_path / "state" / "series.json"
    week.save(path)
    again = OzoneSeries.load(path)
    assert again.readings == week.readings
    assert again.names == week.names
    assert again.fetched_at == NOW
    assert again.payload(NOW) == week.payload(NOW)
    assert [p.name for p in path.parent.iterdir()] == ["series.json"]  # no temporary file left


def test_a_missing_or_damaged_copy_is_an_empty_series(tmp_path):
    assert OzoneSeries.load(tmp_path / "none.json").needs_backfill(NOW)
    bad = tmp_path / "series.json"
    for text in ("{not json", '{"version": 99, "readings": {}}', '{"version": 1}',
                 '{"version": 1, "readings": {"QRS": {"yesterday": 3}}}', "[]"):
        bad.write_text(text)
        series = OzoneSeries.load(bad)
        assert series.readings == {} and series.needs_backfill(NOW)


def test_backfill_when_the_last_request_is_too_old_for_six_hours_to_cover(week):
    assert week.needs_backfill(NOW)  # never fetched
    week.fetched_at = NOW - HOUR
    assert not week.needs_backfill(NOW)
    week.fetched_at = NOW - HOUR * (RECENT_HOURS - 1)
    assert not week.needs_backfill(NOW)
    week.fetched_at = NOW - HOUR * (RECENT_HOURS - 1) - dt.timedelta(seconds=1)
    assert week.needs_backfill(NOW)


# -- the exporter ------------------------------------------------------------------------


@pytest.fixture()
def cli(monkeypatch):
    spec = importlib.util.spec_from_file_location("export_ozone_week", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "station_ids", lambda: ["QRS", "QV4"])
    return module


def _run(cli, tmp_path, answer, monkeypatch, *extra):
    asked = []

    def fake_fetch(stids, start, end):
        asked.append((stids, start, end))
        if isinstance(answer, Exception):
            raise answer
        return answer(start, end)

    monkeypatch.setattr(cli, "fetch_ozone", fake_fetch)
    rc = cli.main(["--output-dir", str(tmp_path / "out"), "--state-dir", str(tmp_path / "state"),
                   *extra])
    files = sorted((tmp_path / "out").glob("ozone_week_*.json")) if (tmp_path / "out").exists() else []
    return rc, asked, files


def _hourly(start, end):
    first = hour_of(start) + HOUR
    return [Reading(stid, first + HOUR * n, 30.0 + n % 7, 1, stid.title())
            for stid in ("QRS", "QV4")
            for n in range(int((hour_of(end) - first) / HOUR) + 1)]


def test_first_run_asks_for_the_window_then_six_hours(cli, tmp_path, monkeypatch):
    rc, asked, files = _run(cli, tmp_path, _hourly, monkeypatch)
    assert rc == 0 and len(files) == 1
    assert re.fullmatch(r"ozone_week_\d{8}_\d{4}Z\.json", files[0].name)
    stids, start, end = asked[0]
    assert stids == ["QRS", "QV4"]
    assert hour_of(end) - start == HOUR * WINDOW_HOURS
    payload = json.loads(files[0].read_text())
    assert len(payload["hours"]) == 175
    assert all(len(s["ozone"]) == 175 and None not in s["ozone"] for s in payload["stations"])
    assert (tmp_path / "state" / "series.json").exists()

    rc, asked, _ = _run(cli, tmp_path, _hourly, monkeypatch)
    assert rc == 0
    _, start, end = asked[0]
    assert end - start == HOUR * RECENT_HOURS

    rc, asked, _ = _run(cli, tmp_path, _hourly, monkeypatch, "--backfill")
    assert rc == 0 and hour_of(asked[0][2]) - asked[0][1] == HOUR * WINDOW_HOURS


def test_a_failed_or_empty_answer_writes_nothing(cli, tmp_path, monkeypatch):
    rc, _, files = _run(cli, tmp_path, RuntimeError("503"), monkeypatch)
    assert rc == 1 and files == []
    assert not (tmp_path / "state" / "series.json").exists()

    rc, _, files = _run(cli, tmp_path, lambda s, e: [], monkeypatch)
    assert rc == 1 and files == []

    only_nulls = lambda s, e: [Reading("QRS", hour_of(e), None, 2, "Roosevelt")]
    rc, _, files = _run(cli, tmp_path, only_nulls, monkeypatch)
    assert rc == 1 and files == []
    assert not (tmp_path / "state" / "series.json").exists()


def test_an_empty_answer_leaves_the_kept_series_alone(cli, tmp_path, monkeypatch):
    assert _run(cli, tmp_path, _hourly, monkeypatch)[0] == 0
    state = tmp_path / "state" / "series.json"
    before = state.read_text()
    rc, _, files = _run(cli, tmp_path, lambda s, e: [], monkeypatch)
    assert rc == 1 and len(files) == 1  # the first run's file only
    assert state.read_text() == before


def test_nothing_is_uploaded_without_the_flag(cli, tmp_path, monkeypatch):
    import brc_tools.download.push_data as push_data

    sent = []
    monkeypatch.setattr(push_data, "load_config_urls", lambda: ("k", ["https://one", "https://two"]))
    monkeypatch.setattr(push_data, "send_json_to_all",
                        lambda urls, fpath, bucket, key: sent.append((urls, bucket)))
    assert _run(cli, tmp_path, _hourly, monkeypatch)[0] == 0
    assert _run(cli, tmp_path, _hourly, monkeypatch, "--upload", "--dry-run")[0] == 0
    assert sent == []
    assert _run(cli, tmp_path, _hourly, monkeypatch, "--upload")[0] == 0
    assert _run(cli, tmp_path, _hourly, monkeypatch, "--upload", "--server-url", "https://dev")[0] == 0
    assert sent == [(["https://one", "https://two"], "observations"), (["https://dev"], "observations")]
