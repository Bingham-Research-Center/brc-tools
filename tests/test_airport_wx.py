"""AWC METAR and TAF JSON -> the ``airport_wx`` payload. No network.

The fixtures are real records of 2026-12-08 (20:44Z), trimmed to the fields read.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path

import pytest

from brc_tools.api.awc.airport_wx import (
    build_airport_wx_payload,
    ceiling_of,
    parse_sky,
    parse_visibility,
)

FIXTURES = Path(__file__).parent / "fixtures" / "awc"
AIRPORTS = ("KVEL", "K74V", "K4V0", "KU69")
NOW = dt.datetime(2026, 12, 8, 20, 44, 12, tzinfo=dt.timezone.utc)


@pytest.fixture(scope="module")
def metars():
    return json.loads((FIXTURES / "metar_20261208.json").read_text())


@pytest.fixture(scope="module")
def tafs():
    return json.loads((FIXTURES / "taf_20261208.json").read_text())


@pytest.fixture(scope="module")
def payload(metars, tafs):
    return build_airport_wx_payload(metars, tafs, AIRPORTS, NOW)


def _airport(payload, airport):
    return next(a for a in payload["airports"] if a["id"] == airport)


def test_top_level(payload):
    assert payload["product"] == "airport_weather"
    assert payload["generated_at"] == "2026-12-08T20:44:12Z"
    assert [a["id"] for a in payload["airports"]] == list(AIRPORTS)
    dumped = json.dumps(payload, allow_nan=False)
    assert "fltCat" not in dumped and "VFR" not in dumped  # the page derives the category


def test_roosevelt_scattered_is_no_ceiling(payload):
    k74v = _airport(payload, "K74V")
    latest = k74v["latest"]
    assert latest["time"] == "2026-12-08T20:35:00Z"
    assert latest["raw"] == "METAR K74V 082035Z AUTO 10006KT 9SM SCT023 SCT028 00/M04 A3035 RMK AO2"
    assert (latest["visibility_sm"], latest["visibility_at_least"], latest["visibility_below"]) == (9.0, False, False)
    assert latest["sky"] == [{"cover": "SCT", "base_ft_agl": 2300}, {"cover": "SCT", "base_ft_agl": 2800}]
    assert latest["ceiling_ft_agl"] == "none"
    assert k74v["history"] == [  # oldest first
        {"time": "2026-12-08T19:55:00Z", "ceiling_ft_agl": 2900, "visibility_sm": 10.0},
        {"time": "2026-12-08T20:15:00Z", "ceiling_ft_agl": "none", "visibility_sm": 10.0},
        {"time": "2026-12-08T20:35:00Z", "ceiling_ft_agl": "none", "visibility_sm": 9.0},
    ]
    assert "taf" not in k74v


def test_rangely_ten_plus_and_a_broken_ceiling(payload):
    latest = _airport(payload, "K4V0")["latest"]
    assert (latest["visibility_sm"], latest["visibility_at_least"]) == (10.0, True)
    assert latest["ceiling_ft_agl"] == 6500
    assert "taf" not in _airport(payload, "K4V0")


def test_duchesne_clear_is_a_reported_sky(payload):
    latest = _airport(payload, "KU69")["latest"]
    assert latest["sky"] == [{"cover": "CLR", "base_ft_agl": None}]
    assert latest["ceiling_ft_agl"] == "none"


def test_vernal_uses_the_observation_time_and_has_the_taf(payload):
    kvel = _airport(payload, "KVEL")
    assert kvel["latest"]["time"] == "2026-12-08T19:53:00Z"  # reportTime says 20:00
    assert kvel["latest"]["ceiling_ft_agl"] == 2900
    assert [row["time"] for row in kvel["history"]] == ["2026-12-08T18:53:00Z", "2026-12-08T19:53:00Z"]
    assert kvel["taf"] == {
        "issued": "2026-12-08T20:30:00Z",
        "valid_from": "2026-12-08T21:00:00Z",
        "valid_to": "2026-12-09T18:00:00Z",
        "raw": ("TAF KVEL 082030Z 0821/0918 VRB03KT P6SM BKN030 FM082200 VRB03KT P6SM SKC "
                "FM090000 13002KT P6SM BKN200 FM091200 27004KT P6SM SCT100"),
    }


def test_the_fixture_reports_agree_with_their_raw_text(metars, caplog):
    """clouds matched the raw sky groups in 119 of 119 reports; nothing is logged here."""
    with caplog.at_level(logging.WARNING):
        for report in metars:
            parse_sky(report)
    assert caplog.records == []


# ── synthetic: what the 119 reports of 8 Dec did not contain ──────────────


def _report(raw, *, visib="10+", clouds=(), cover=None, icao="KVEL", obs=1796762100, **extra):
    return {"icaoId": icao, "obsTime": obs, "rawOb": raw, "visib": visib,
            "clouds": list(clouds), "cover": cover, **extra}


def test_an_airport_with_no_report_is_sent_empty_not_left_out(metars):
    payload = build_airport_wx_payload([m for m in metars if m["icaoId"] != "KU69"], [], AIRPORTS, NOW)
    assert _airport(payload, "KU69") == {"id": "KU69", "latest": None, "history": []}
    assert _airport(payload, "KVEL")["taf"] is None  # the key stays; no TAF came


def test_tafs_none_is_no_taf(metars):
    payload = build_airport_wx_payload(metars, None, AIRPORTS, NOW)
    assert _airport(payload, "KVEL")["taf"] is None


def test_the_newest_taf_by_issue_time_wins(tafs):
    older = dict(tafs[0], issueTime="2026-12-08T17:20:00.000Z", rawTAF="TAF KVEL 081720Z OLD")
    payload = build_airport_wx_payload([], [older, tafs[0]], AIRPORTS, NOW)
    assert _airport(payload, "KVEL")["taf"]["raw"].startswith("TAF KVEL 082030Z")


def test_vertical_visibility_comes_from_the_raw_text():
    report = _report("METAR KVEL 082035Z AUTO 00000KT 1/4SM FG VV002 M03/M03 A3035 RMK AO2", visib=0.25)
    assert parse_sky(report) == [{"cover": "VV", "base_ft_agl": 200}]
    payload = build_airport_wx_payload([report], [], ["KVEL"], NOW)
    latest = payload["airports"][0]["latest"]
    assert latest["ceiling_ft_agl"] == 200 and latest["visibility_sm"] == 0.25


def test_less_than_a_quarter_mile_is_flagged_however_the_json_writes_it():
    raw = "METAR KVEL 082035Z AUTO 00000KT M1/4SM FG VV001 M03/M03 A3035 RMK AO2"
    for visib in ("M1/4", 0.25):  # the string form, or the bare number
        latest = build_airport_wx_payload([_report(raw, visib=visib)], [], ["KVEL"], NOW)["airports"][0]["latest"]
        assert (latest["visibility_sm"], latest["visibility_below"], latest["visibility_at_least"]) == (0.25, True, False)
        assert latest["ceiling_ft_agl"] == 100
    # an ordinary quarter mile is not "less than"
    plain = _report("METAR KVEL 082035Z AUTO 00000KT 1/4SM FG VV002 M03/M03 A3035", visib=0.25)
    assert build_airport_wx_payload([plain], [], ["KVEL"], NOW)["airports"][0]["latest"]["visibility_below"] is False


def test_a_vertical_visibility_without_a_height_is_not_known():
    sky = parse_sky(_report("METAR KVEL 082035Z AUTO 00000KT 1/4SM FG VV/// M03/M03 A3035"))
    assert sky == [{"cover": "VV", "base_ft_agl": None}]
    assert ceiling_of(sky) is None


def test_no_sky_group_in_the_report_is_null_whatever_the_json_says():
    report = _report("METAR KVEL 082035Z AUTO 13004KT 10SM M02/M07 A3036 RMK AO2",
                     clouds=[{"cover": "OVC", "base": 2900}], cover="OVC")
    assert parse_sky(report) is None
    latest = build_airport_wx_payload([report], [], ["KVEL"], NOW)["airports"][0]["latest"]
    assert latest["sky"] is None and latest["ceiling_ft_agl"] is None


def test_a_sky_group_in_the_remarks_is_not_the_sky_condition():
    assert parse_sky(_report("METAR KVEL 082035Z AUTO 13004KT 10SM M02/M07 A3036 RMK AO2 BKN020 V OVC")) is None


def test_empty_clouds_with_layers_in_the_report_uses_the_report(caplog):
    report = _report("METAR K74V 082035Z AUTO 10006KT 9SM BKN029 OVC036 00/M04 A3035 RMK AO2", icao="K74V")
    with caplog.at_level(logging.WARNING):
        sky = parse_sky(report)
    assert sky == [{"cover": "BKN", "base_ft_agl": 2900}, {"cover": "OVC", "base_ft_agl": 3600}]
    assert "clouds is empty" in caplog.text


def test_an_obscured_sky_in_the_json_is_one_vv_layer_and_no_warning(caplog):
    # The old ADDS feed wrote a vertical visibility as cover OVX; the report's VV is sent.
    report = _report("METAR KVEL 082035Z AUTO 00000KT 1/4SM FG VV002 M03/M03 A3035 RMK AO2",
                     visib=0.25, clouds=[{"cover": "OVX", "base": 0}])
    with caplog.at_level(logging.WARNING):
        assert parse_sky(report) == [{"cover": "VV", "base_ft_agl": 200}]
    assert caplog.text == ""


def test_a_cover_the_contract_does_not_carry_is_left_out_and_logged(caplog):
    report = _report("METAR K74V 082035Z AUTO 10006KT 9SM BKN029 00/M04 A3035",
                     clouds=[{"cover": "XYZ", "base": 100}, {"cover": "BKN", "base": 2900}])
    with caplog.at_level(logging.WARNING):
        assert parse_sky(report) == [{"cover": "BKN", "base_ft_agl": 2900}]
    assert "'XYZ' is not one the contract carries" in caplog.text


def test_a_null_raw_report_is_sent_as_an_empty_string():
    report = _report("METAR KVEL 082035Z AUTO 00000KT 10SM CLR M03/M03 A3035")
    report["rawOb"] = None
    latest = build_airport_wx_payload([report], [], ["KVEL"], NOW)["airports"][0]["latest"]
    assert latest["raw"] == "" and latest["sky"] is None


def test_a_difference_between_clouds_and_the_report_is_logged(caplog):
    report = _report("METAR K74V 082035Z AUTO 10006KT 9SM BKN029 00/M04 A3035",
                     clouds=[{"cover": "BKN", "base": 3900}])
    with caplog.at_level(logging.WARNING):
        assert parse_sky(report) == [{"cover": "BKN", "base_ft_agl": 3900}]
    assert "differs" in caplog.text


@pytest.mark.parametrize("visib, want", [
    (9, (9.0, False, False)), (0.25, (0.25, False, False)), ("10+", (10.0, True, False)),
    ("6+", (6.0, True, False)), ("1/2", (0.5, False, False)), ("1 1/2", (1.5, False, False)),
    ("M1/4", (0.25, False, True)), ("M1/4SM", (0.25, False, True)), ("3", (3.0, False, False)),
    (None, (None, False, False)), ("", (None, False, False)), ("////", (None, False, False)),
    ("1/0", (None, False, False)),
])
def test_parse_visibility(visib, want):
    assert parse_visibility(visib) == want


@pytest.mark.parametrize("sky, want", [
    (None, None),
    ([{"cover": "CLR", "base_ft_agl": None}], "none"),
    ([{"cover": "FEW", "base_ft_agl": 1800}, {"cover": "SCT", "base_ft_agl": 2500}], "none"),
    ([{"cover": "FEW", "base_ft_agl": 1800}, {"cover": "OVC", "base_ft_agl": 2900},
      {"cover": "BKN", "base_ft_agl": 2500}], 2500),
    ([{"cover": "BKN", "base_ft_agl": None}, {"cover": "OVC", "base_ft_agl": 2900}], None),
])
def test_ceiling_of(sky, want):
    assert ceiling_of(sky) == want


def test_two_reports_with_one_observation_time_keep_the_last_received():
    first = _report("METAR KVEL 082035Z AUTO 13004KT 10SM BKN030 M02/M07 A3036",
                    clouds=[{"cover": "BKN", "base": 3000}], receiptTime="2026-12-08T20:36:00.000Z")
    correction = _report("METAR KVEL 082035Z COR 13004KT 10SM BKN020 M02/M07 A3036",
                         clouds=[{"cover": "BKN", "base": 2000}], receiptTime="2026-12-08T20:41:00.000Z")
    for order in ([first, correction], [correction, first]):
        airport = build_airport_wx_payload(order, [], ["KVEL"], NOW)["airports"][0]
        assert len(airport["history"]) == 1
        assert airport["latest"]["ceiling_ft_agl"] == 2000
