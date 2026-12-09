"""Turn AWC's METAR and TAF JSON into the BasinWX ``airport_wx`` payload. Pure: no network.

What the station feed cannot say and a METAR can: whether a missing ceiling is a clear
sky or a missing report, the raw text, and the last hours of ceiling and visibility.
Contract: ubair-website ``DATA_MANIFEST.json`` ``observations.products.airport_wx``.

AWC fields as read on 2026-12-08 (one request each): ``obsTime`` is the observation time
in Unix seconds; ``reportTime`` rounds KVEL's routine reports to the hour and is never
used; ``visib`` is a number or a string such as ``"10+"``; ``clouds`` is
``[{cover, base}]`` with ``base`` in feet above ground and ``[]`` for a clear sky. AWC's
own flight category (``fltCat``) is not sent: the page derives it.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from collections.abc import Iterable

LOG = logging.getLogger(__name__)

#: Airports with a TAF. Only these carry a ``taf`` key (null when there is none).
TAF_AIRPORTS = ("KVEL",)
CEILING_COVERS = ("BKN", "OVC", "VV")
CLEAR_COVERS = ("CLR", "SKC")
#: The covers the contract carries. AWC's JSON may name others (``OVX`` for an obscured
#: sky, whose height the report gives as ``VV``): those layers are not sent.
KNOWN_COVERS = ("FEW", "SCT", "BKN", "OVC", "VV") + CLEAR_COVERS

_AT_LEAST = re.compile(r"^(\d+(?:\.\d+)?)\+$")
_NUMBER = re.compile(r"^(?:(\d+)\s+)?(\d+)/(\d+)$|^(\d+(?:\.\d+)?)$")
_LAYER = re.compile(r"\b(FEW|SCT|BKN|OVC)(\d{3}|///)")
_VERTICAL = re.compile(r"\bVV(\d{3}|///)(?!\d)")
_CLEAR = re.compile(r"\b(CLR|SKC)\b")
_BELOW_IN_RAW = re.compile(r"\sM\d+(?:/\d+)?SM\b")


def build_airport_wx_payload(
    metars: Iterable[dict],
    tafs: Iterable[dict] | None,
    airports: Iterable[str],
    now: dt.datetime,
) -> dict:
    """The ``airport_wx`` payload: every airport asked for, in order.

    An airport with no report is sent with ``latest`` None and an empty ``history``,
    never left to look like a clear sky. ``tafs`` None or empty gives ``taf: None``.
    """
    metars = list(metars)
    tafs = list(tafs or [])
    entries = []
    for airport in airports:
        reports = _reports_of(metars, airport)
        entry: dict = {
            "id": airport,
            "latest": _latest(reports[-1]) if reports else None,
            "history": [_history_row(report) for report in reports],
        }
        if airport in TAF_AIRPORTS:
            entry["taf"] = _newest_taf(tafs, airport)
        entries.append(entry)
    return {
        "product": "airport_weather",
        "generated_at": _isoz(now),
        "airports": entries,
    }


# ── reports ──────────────────────────────────────────────────────────────


def _reports_of(metars: list[dict], airport: str) -> list[dict]:
    """The airport's reports, oldest first; of two with one ``obsTime`` the last received."""
    mine = [m for m in metars if m.get("icaoId") == airport and _unix(m.get("obsTime")) is not None]
    mine.sort(key=lambda m: (_unix(m["obsTime"]), str(m.get("receiptTime") or "")))
    by_time: dict[int, dict] = {}
    for report in mine:
        by_time[_unix(report["obsTime"])] = report
    return [by_time[t] for t in sorted(by_time)]


def _latest(report: dict) -> dict:
    visibility, at_least, below = parse_visibility(report.get("visib"))
    # How AWC's JSON writes "M1/4SM" was not seen (no fog on 2026-12-08): if it sends the
    # bare number, the report itself still says "less than".
    if visibility is not None and not at_least and _BELOW_IN_RAW.search(_body(report.get("rawOb") or "")):
        below = True
    sky = parse_sky(report)
    return {
        "time": _unix_isoz(report["obsTime"]),
        "raw": report.get("rawOb") or "",
        "visibility_sm": visibility,
        "visibility_at_least": at_least,
        "visibility_below": below,
        "sky": sky,
        "ceiling_ft_agl": ceiling_of(sky),
    }


def _history_row(report: dict) -> dict:
    visibility, _, _ = parse_visibility(report.get("visib"))
    return {
        "time": _unix_isoz(report["obsTime"]),
        "ceiling_ft_agl": ceiling_of(parse_sky(report)),
        "visibility_sm": visibility,
    }


def parse_visibility(visib) -> tuple[float | None, bool, bool]:
    """``(statute miles, at_least, below)`` from AWC's ``visib``.

    A number is itself. ``"10+"`` is 10 with ``at_least``. ``"1/2"`` and ``"1 1/2"`` are
    fractions. ``"M1/4"`` (less than a quarter mile) is 0.25 with ``below``.
    """
    if visib is None or isinstance(visib, bool):
        return None, False, False
    if isinstance(visib, (int, float)):
        return float(visib), False, False
    text = str(visib).strip().upper().removesuffix("SM").strip()
    at_least = _AT_LEAST.match(text)
    if at_least:
        return float(at_least.group(1)), True, False
    below = text.startswith("M")
    if below:
        text = text[1:].strip()
    match = _NUMBER.match(text)
    if not match:
        return None, False, False
    whole, numerator, denominator, plain = match.groups()
    if plain is not None:
        value = float(plain)
    elif int(denominator) == 0:
        return None, False, False
    else:
        value = int(whole or 0) + int(numerator) / int(denominator)
    return value, False, below


def parse_sky(report: dict) -> list[dict] | None:
    """The sky groups in order, ``[{cover, base_ft_agl}]``; None when none was reported.

    The layers come from AWC's ``clouds``; the raw text decides whether a sky was
    reported at all (a report with no sky group is None whatever the JSON says) and
    supplies a vertical visibility (``VV002``). ``CLR``/``SKC`` is one group with no base.
    """
    raw_groups = _raw_sky_groups(report.get("rawOb") or "")
    if not raw_groups:
        return None
    sky = []
    for cloud in report.get("clouds") or []:
        cover = cloud.get("cover")
        if not cover:
            continue
        if cover not in KNOWN_COVERS:
            # Quiet for OVX when the report has its VV (taken from the raw text below).
            level = logging.DEBUG if cover == "OVX" and any(
                g["cover"] == "VV" for g in raw_groups) else logging.WARNING
            LOG.log(level, "%s %s: cover %r is not one the contract carries; layer left out",
                    report.get("icaoId"), report.get("obsTime"), cover)
            continue
        sky.append({"cover": str(cover), "base_ft_agl": _int_or_none(cloud.get("base"))})
    from_raw = [g for g in raw_groups if g["cover"] not in CLEAR_COVERS]
    if not any(layer["cover"] == "VV" for layer in sky):
        sky.extend(g for g in from_raw if g["cover"] == "VV")
    if not sky:
        if from_raw:
            # The JSON gave no layers but the report has some: the report is the record.
            LOG.warning("%s %s: clouds is empty but the report has %s; using the report",
                        report.get("icaoId"), report.get("obsTime"), from_raw)
            return from_raw
        cover = report.get("cover") if report.get("cover") in CLEAR_COVERS else raw_groups[0]["cover"]
        return [{"cover": cover, "base_ft_agl": None}]
    layers = [(g["cover"], g["base_ft_agl"]) for g in sky if g["cover"] not in CLEAR_COVERS]
    if layers != [(g["cover"], g["base_ft_agl"]) for g in from_raw]:
        LOG.warning("%s %s: clouds %s differs from the report's sky groups %s",
                    report.get("icaoId"), report.get("obsTime"), sky, from_raw)
    return sky


def _raw_sky_groups(raw: str) -> list[dict]:
    """Sky groups written in the body of a raw METAR (remarks are not the sky condition)."""
    body = _body(raw)
    found = []
    for match in _LAYER.finditer(body):
        found.append((match.start(), match.group(1), match.group(2)))
    for match in _VERTICAL.finditer(body):
        found.append((match.start(), "VV", match.group(1)))
    for match in _CLEAR.finditer(body):
        found.append((match.start(), match.group(1), "///"))
    return [{"cover": cover, "base_ft_agl": None if hundreds == "///" else int(hundreds) * 100}
            for _, cover, hundreds in sorted(found)]


def _body(raw: str) -> str:
    """A raw METAR up to its remarks."""
    return raw.split(" RMK", 1)[0]


def ceiling_of(sky: list[dict] | None) -> int | str | None:
    """The lowest BKN, OVC or VV base. ``"none"``: a reported sky with no such layer.
    None: no sky report, or such a layer whose base is not given."""
    if sky is None:
        return None
    layers = [layer for layer in sky if layer["cover"] in CEILING_COVERS]
    if not layers:
        return "none"
    if any(layer["base_ft_agl"] is None for layer in layers):
        return None
    return min(layer["base_ft_agl"] for layer in layers)


# ── TAF ──────────────────────────────────────────────────────────────────


def _newest_taf(tafs: list[dict], airport: str) -> dict | None:
    mine = [t for t in tafs if t.get("icaoId") == airport and t.get("rawTAF")]
    if not mine:
        return None
    newest = max(mine, key=lambda t: str(t.get("issueTime") or ""))
    return {
        "issued": _iso_isoz(newest.get("issueTime")),
        "valid_from": _unix_isoz(newest.get("validTimeFrom")),
        "valid_to": _unix_isoz(newest.get("validTimeTo")),
        "raw": newest["rawTAF"],
    }


# ── small things ─────────────────────────────────────────────────────────


def _int_or_none(value) -> int | None:
    try:
        return None if value is None or isinstance(value, bool) else int(value)
    except (TypeError, ValueError):
        return None


def _unix(value) -> int | None:
    return _int_or_none(value)


def _unix_isoz(value) -> str | None:
    seconds = _unix(value)
    if seconds is None:
        return None
    return dt.datetime.fromtimestamp(seconds, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_isoz(value) -> str | None:
    """AWC's ISO time with milliseconds (``2026-12-08T20:30:00.000Z``) without them."""
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return _isoz(parsed)


def _isoz(value: dt.datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
