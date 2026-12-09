"""The keyless AWC client and the airport-weather exporter. ``requests.get`` is stubbed."""

from __future__ import annotations

import importlib.util
import json
import logging
import re
from pathlib import Path

import pytest
import requests

from brc_tools.api.awc import client
from brc_tools.download import push_data

FIXTURES = Path(__file__).parent / "fixtures" / "awc"
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_airport_wx.py"
METAR_URL = "https://aviationweather.gov/api/data/metar?ids=KVEL,K74V,K4V0,KU69&format=json&hours=12"
TAF_URL = "https://aviationweather.gov/api/data/taf?ids=KVEL&format=json"


class FakeResponse:
    def __init__(self, status=200, body=b"[]"):
        self.status_code, self.content = status, body

    def json(self):
        return json.loads(self.content)


@pytest.fixture
def awc_api(monkeypatch):
    """Serve the two fixtures. ``answers[url]`` is a list consumed one per request:
    a FakeResponse, or an exception to raise."""
    state = {
        "calls": [],
        "answers": {},
        "default": {
            METAR_URL: FakeResponse(body=(FIXTURES / "metar_20261208.json").read_bytes()),
            TAF_URL: FakeResponse(body=(FIXTURES / "taf_20261208.json").read_bytes()),
        },
        "sleeps": [],
    }

    def fake_get(url, headers=None, timeout=None):
        state["calls"].append({"url": url, "headers": headers, "timeout": timeout})
        queue = state["answers"].get(url)
        answer = queue.pop(0) if queue else state["default"][url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(client.requests, "get", fake_get)
    monkeypatch.setattr(client.time, "sleep", state["sleeps"].append)
    return state


def test_metar_request_is_one_keyless_get_with_a_generic_user_agent(awc_api):
    reports = client.fetch_metars(["KVEL", "K74V", "K4V0", "KU69"])
    assert len(reports) == 7 and reports[0]["icaoId"] == "K74V"
    (call,) = awc_api["calls"]
    assert call["url"] == METAR_URL
    assert call["timeout"] == (10, 30)
    agent = call["headers"]["User-Agent"]
    assert agent == "brc-tools-basinwx/1.0"
    assert "@" not in agent and not re.search(r"lawson|usu|utah", agent, re.I)


def test_taf_request(awc_api):
    tafs = client.fetch_tafs(["KVEL"])
    assert awc_api["calls"][0]["url"] == TAF_URL
    assert tafs[0]["rawTAF"].startswith("TAF KVEL 082030Z")


@pytest.mark.parametrize("answer", [FakeResponse(status=204, body=b""), FakeResponse(body=b"  \n")])
def test_no_content_is_an_empty_list(awc_api, answer):
    awc_api["answers"][TAF_URL] = [answer]
    assert client.fetch_tafs(["KVEL"]) == []
    assert len(awc_api["calls"]) == 1


@pytest.mark.parametrize("first", [FakeResponse(status=500), FakeResponse(status=429),
                                   requests.ConnectionError("reset"), requests.Timeout("slow")])
def test_one_retry_after_a_transient_failure(awc_api, first):
    awc_api["answers"][METAR_URL] = [first]
    assert len(client.fetch_metars(["KVEL", "K74V", "K4V0", "KU69"])) == 7
    assert len(awc_api["calls"]) == 2
    assert awc_api["sleeps"] == [5]


def test_two_failures_raise(awc_api):
    awc_api["answers"][METAR_URL] = [FakeResponse(status=500), FakeResponse(status=503)]
    with pytest.raises(client.AWCError, match="HTTP 503"):
        client.fetch_metars(["KVEL", "K74V", "K4V0", "KU69"])
    assert len(awc_api["calls"]) == 2


@pytest.mark.parametrize("answer", [FakeResponse(status=400, body=b"bad"),
                                    FakeResponse(body=b"<html>"), FakeResponse(body=b'{"error": 1}')])
def test_a_wrong_answer_raises_without_a_retry(awc_api, answer):
    awc_api["answers"][TAF_URL] = [answer]
    with pytest.raises(client.AWCError):
        client.fetch_tafs(["KVEL"])
    assert len(awc_api["calls"]) == 1


# ── the exporter ─────────────────────────────────────────────────────────


@pytest.fixture
def exporter():
    spec = importlib.util.spec_from_file_location("_export_airport_wx", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _only_file(tmp_path):
    (path,) = list(tmp_path.iterdir())
    assert re.fullmatch(r"airport_wx_\d{8}_\d{4}Z\.json", path.name)
    return json.loads(path.read_text())


def test_exporter_writes_the_four_airports(exporter, awc_api, tmp_path):
    assert exporter.main(["--dry-run", "--output-dir", str(tmp_path)]) == 0
    payload = _only_file(tmp_path)
    assert payload["product"] == "airport_weather"
    assert [a["id"] for a in payload["airports"]] == ["KVEL", "K74V", "K4V0", "KU69"]
    assert payload["airports"][0]["taf"]["issued"] == "2026-12-08T20:30:00Z"
    assert [c["url"] for c in awc_api["calls"]] == [METAR_URL, TAF_URL]  # one request each


def test_a_failed_metar_request_writes_nothing(exporter, awc_api, tmp_path):
    awc_api["answers"][METAR_URL] = [FakeResponse(status=500), FakeResponse(status=500)]
    assert exporter.main(["--dry-run", "--output-dir", str(tmp_path)]) == 1
    assert list(tmp_path.iterdir()) == []
    assert TAF_URL not in [c["url"] for c in awc_api["calls"]]


@pytest.mark.parametrize("answer", [FakeResponse(status=204, body=b""), FakeResponse(body=b"[]")])
def test_no_report_for_any_airport_writes_nothing(exporter, awc_api, tmp_path, answer, caplog, monkeypatch):
    # AWC answers 204 when it has nothing: for four airports over 12 h that is a fault at
    # AWC, and a file of four blank stations would replace the last good one.
    awc_api["answers"][METAR_URL] = [answer]
    sent = []
    monkeypatch.setattr(push_data, "load_config_urls", lambda: ("k" * 32, ["https://a.example"]))
    monkeypatch.setattr(push_data, "send_json_to_all", lambda *a, **k: sent.append(a))
    with caplog.at_level(logging.ERROR):
        assert exporter.main(["--upload", "--output-dir", str(tmp_path)]) == 1
    assert list(tmp_path.iterdir()) == [] and sent == []
    assert "no report for any of" in caplog.text


def test_one_silent_airport_among_reporting_ones_is_still_sent(exporter, awc_api, tmp_path):
    reports = json.loads((FIXTURES / "metar_20261208.json").read_bytes())
    kept = [r for r in reports if r["icaoId"] != "KU69"]
    awc_api["answers"][METAR_URL] = [FakeResponse(body=json.dumps(kept).encode())]
    assert exporter.main(["--dry-run", "--output-dir", str(tmp_path)]) == 0
    silent = _only_file(tmp_path)["airports"][3]
    assert silent["id"] == "KU69" and silent["latest"] is None and silent["history"] == []


def test_a_failed_taf_request_still_sends_the_file(exporter, awc_api, tmp_path):
    awc_api["answers"][TAF_URL] = [requests.ConnectionError("x"), requests.ConnectionError("x")]
    assert exporter.main(["--dry-run", "--output-dir", str(tmp_path)]) == 0
    payload = _only_file(tmp_path)
    assert payload["airports"][0]["taf"] is None
    assert payload["airports"][0]["latest"]["time"] == "2026-12-08T19:53:00Z"


def test_no_taf_airport_means_no_taf_request(exporter, awc_api, tmp_path):
    url = "https://aviationweather.gov/api/data/metar?ids=K74V&format=json&hours=12"
    awc_api["default"][url] = awc_api["default"][METAR_URL]
    assert exporter.main(["--airports", "K74V", "--dry-run", "--output-dir", str(tmp_path)]) == 0
    assert [c["url"] for c in awc_api["calls"]] == [url]
    assert "taf" not in _only_file(tmp_path)["airports"][0]


def test_upload_goes_to_observations(exporter, awc_api, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(push_data, "load_config_urls", lambda: ("k" * 32, ["https://a.example"]))
    monkeypatch.setattr(push_data, "send_json_to_all",
                        lambda urls, fpath, file_data, api_key: sent.append((urls, Path(fpath).name, file_data)))
    rc = exporter.main(["--upload", "--server-url", "https://www.basinwx.dev", "--output-dir", str(tmp_path)])
    assert rc == 0
    ((urls, name, bucket),) = sent
    assert urls == ["https://www.basinwx.dev"] and bucket == "observations"
    assert name.startswith("airport_wx_")
