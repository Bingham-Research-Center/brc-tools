"""NBM station text bulletins (NBH hourly, NBS 3-hourly): the calibrated chances of a low
ceiling and of low visibility at a station.

The bulletins are fixed-width text, one block per station::

     KVEL   NBM  NBH GUIDANCE    12/08/2026  1800 UTC
     UTC  19 20 21 22 23 00 01 ...
     MVC  58 37 13  7  8  7  5 ...
     CIG -88-88-88-88-88-88-88 ...

A row name fills the first five characters and every column the next three, so values
run together (``-88-88``, ``9-99-99``): a row is cut by column, never split on
whitespace. Checked on the whole 2026-12-08 18Z files (9,589 station blocks each): NBH
has 25 hourly columns under a ``UTC`` hour row alone (no date, no forecast hour); NBS has
``DT``, ``UTC`` and ``FHR`` rows every 3 h, valid at 00, 03, ... UTC, so the forecast hours
follow the run hour (18Z: FHR 06-72; 23Z: FHR 04-70) and the leads past NBH's 25 h number
15 or 16. Missing is ``-99``: on the 2026-12-08 23Z run NBS gave no visibility chance past
FHR 34. Blocks are not sorted, a station id can be numeric, and the file opens with a
line ``1``.

Herbie's ``nbm`` model serves NBM's GRIB2 only, so the bulletins are read directly over
HTTPS (``docs/nwp/NWP-SOURCE-MATRIX.md``). They are on S3 45-73 min after each hourly run.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

import requests

from brc_tools.nwp.aviation import BASINWX_AIRPORTS

LOG = logging.getLogger(__name__)

BUCKET_URL = "https://noaa-nbm-grib2-pds.s3.amazonaws.com"
#: Bulletin kind -> the file's name part (``blend_<part>.tHHz``).
BULLETINS = {"NBH": "nbhtx", "NBS": "nbstx"}
#: How many hourly runs back ``latest_run`` looks (the bulletins lag a run by 45-73 min).
LOOKBACK_RUNS = 4
HEAD_TIMEOUT = (10, 30)
GET_TIMEOUT = (10, 60)
RETRY_WAIT_SECS = 5

HEADER = re.compile(
    r"^\s*(\S+)\s+NBM\s+(NBH|NBS)\s+GUIDANCE\s+(\d{2})/(\d{2})/(\d{4})\s+(\d{4})\s+UTC\s*$"
)
NAME_WIDTH = 5
COLUMN_WIDTH = 3

#: Bulletin row -> contract key. NBH gives all six thresholds, NBS the IFR pair alone.
NBH_ROWS = {
    "MVC": "cig_mvfr", "IFC": "cig_ifr", "LIC": "cig_lifr",
    "MVV": "vis_mvfr", "IFV": "vis_ifr", "LIV": "vis_lifr",
}
NBS_ROWS = {"IFC": "cig_ifr", "IFV": "vis_ifr"}


@dataclass(frozen=True)
class Block:
    """One station's block of one bulletin: its header and its rows, uncut."""

    station: str
    kind: str  # "NBH" or "NBS"
    init: dt.datetime  # the run, tz-aware UTC
    rows: dict[str, str] = field(default_factory=dict)  # row name -> the whole line


def iter_station_blocks(lines: Iterable[str | bytes],
                        wanted: Iterable[str] | None = None) -> Iterator[Block]:
    """Yield the blocks of the ``wanted`` stations (all when None) as the lines stream by.

    Everything before the first header is skipped; a block runs to the next header.
    Only a wanted station's lines are kept, so a 30 MB bulletin costs a few kilobytes.
    """
    wanted_ids = None if wanted is None else set(wanted)
    block: Block | None = None
    for raw in lines:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        line = line.rstrip("\r\n")
        header = HEADER.match(line)
        if header:
            if block is not None:
                yield block
            station, kind, month, day, year, hhmm = header.groups()
            block = None
            if wanted_ids is None or station in wanted_ids:
                init = dt.datetime(int(year), int(month), int(day), int(hhmm[:2]),
                                   int(hhmm[2:]), tzinfo=dt.timezone.utc)
                block = Block(station=station, kind=kind, init=init)
            continue
        if block is None:
            continue
        name = line[:NAME_WIDTH].strip()
        if name and name not in block.rows:
            block.rows[name] = line
    if block is not None:
        yield block


def row_cells(line: str, n: int | None = None) -> list[str]:
    """The three-character columns of a row, by position. ``n`` pads or cuts to a count."""
    body = line[NAME_WIDTH:]
    if n is None:
        n = -(-len(body.rstrip()) // COLUMN_WIDTH)
    return [body[COLUMN_WIDTH * i: COLUMN_WIDTH * (i + 1)] for i in range(n)]


def chance_cell(cell: str) -> int | None:
    """A whole percent 0-100; ``-99`` (NBM's missing), a blank or anything else is None."""
    try:
        value = int(cell.strip())
    except ValueError:
        return None
    return value if 0 <= value <= 100 else None


def parse_nbh(block: Block) -> dict | None:
    """The hourly chances of an NBH block.

    Column *i* is ``init + (i + 1) h``. NBH prints only the hour of each column, so the
    date is rolled from the header's; every printed hour must equal the hour computed,
    else the block is dropped (a date is never guessed).
    """
    leads = _checked_leads(block, lambda n: list(range(1, n + 1)))
    if leads is None:
        return None
    return _chances(block, NBH_ROWS, leads, keep=[True] * len(leads))


def parse_nbs(block: Block, after_fhr: int = 0) -> dict | None:
    """The 3-hourly chances of an NBS block, for forecast hours after ``after_fhr``.

    Valid time is ``init + FHR h`` (the ``FHR`` row), checked against the ``UTC`` row as
    in ``parse_nbh``. ``after_fhr`` is the last hourly lead already taken from NBH (25),
    or 0 when the airport has no NBH block.
    """
    def from_fhr_row(n: int) -> list[int] | None:
        if "FHR" not in block.rows:
            LOG.warning("%s NBS: no FHR row; block dropped", block.station)
            return None
        try:
            return [int(cell) for cell in row_cells(block.rows["FHR"], n)]
        except ValueError:
            LOG.warning("%s NBS: unreadable FHR row; block dropped", block.station)
            return None

    leads = _checked_leads(block, from_fhr_row)
    if leads is None:
        return None
    return _chances(block, NBS_ROWS, leads, keep=[lead > after_fhr for lead in leads])


def _checked_leads(block: Block, leads_for) -> list[int] | None:
    """The lead (hours) of every column, or None when the ``UTC`` row disagrees."""
    if "UTC" not in block.rows:
        LOG.warning("%s %s: no UTC row; block dropped", block.station, block.kind)
        return None
    try:
        hours = [int(cell) for cell in row_cells(block.rows["UTC"])]
    except ValueError:
        LOG.warning("%s %s: unreadable UTC row; block dropped", block.station, block.kind)
        return None
    leads = leads_for(len(hours))
    if leads is None:
        return None
    for lead, hour in zip(leads, hours):
        if (block.init + dt.timedelta(hours=lead)).hour != hour:
            LOG.warning("%s %s: column at +%d h is printed %02d UTC; block dropped",
                        block.station, block.kind, lead, hour)
            return None
    return leads


def _chances(block: Block, rows: dict[str, str], leads: list[int], keep: list[bool]) -> dict:
    valid_times = [
        (block.init + dt.timedelta(hours=lead)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for lead, kept in zip(leads, keep) if kept
    ]
    chance_pct: dict[str, list[int | None]] = {}
    for row, key in rows.items():
        if row not in block.rows:
            continue  # a missing row leaves its key out
        cells = row_cells(block.rows[row], len(leads))
        chance_pct[key] = [chance_cell(cell) for cell, kept in zip(cells, keep) if kept]
    return {"valid_times": valid_times, "chance_pct": chance_pct}


# ── fetch ────────────────────────────────────────────────────────────────


def bulletin_url(init: dt.datetime, kind: str) -> str:
    """The S3 URL of the ``kind`` (``"NBH"`` or ``"NBS"``) bulletin of the run ``init``."""
    return (f"{BUCKET_URL}/blend.{init:%Y%m%d}/{init:%H}/text/"
            f"blend_{BULLETINS[kind]}.t{init:%H}z")


def latest_run(now: dt.datetime | None = None) -> dt.datetime | None:
    """The newest of the last ``LOOKBACK_RUNS`` hourly runs whose two bulletins are both
    on S3 (a HEAD each), tz-aware UTC; None when none is."""
    now = now or dt.datetime.now(dt.timezone.utc)
    newest = now.astimezone(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    for back in range(LOOKBACK_RUNS):
        init = newest - dt.timedelta(hours=back)
        try:
            if all(requests.head(bulletin_url(init, kind), timeout=HEAD_TIMEOUT).status_code == 200
                   for kind in BULLETINS):
                return init
        except requests.RequestException as exc:
            LOG.warning("NBM %s: HEAD failed: %s", init.strftime("%Y-%m-%d %HZ"), exc)
    return None


def fetch_blocks(url: str, wanted: Iterable[str], *, init: dt.datetime) -> dict[str, Block]:
    """Stream one bulletin and keep the ``wanted`` stations' blocks of the run ``init``.

    The file is about 30 MB and is never held: lines stream through
    ``iter_station_blocks``, and the read stops once every wanted station has been seen.
    A block whose header names another run is dropped. One retry; then the error is raised.
    """
    wanted = list(wanted)
    for attempt in (1, 2):
        try:
            return _fetch_blocks_once(url, wanted, init)
        except requests.RequestException as exc:
            LOG.warning("NBM bulletin fetch failed (attempt %d/2) %s: %s", attempt, url, exc)
            if attempt == 2:
                raise
            time.sleep(RETRY_WAIT_SECS)
    raise AssertionError("unreachable")


def _fetch_blocks_once(url: str, wanted: list[str], init: dt.datetime) -> dict[str, Block]:
    found: dict[str, Block] = {}
    with requests.get(url, stream=True, timeout=GET_TIMEOUT) as response:
        response.raise_for_status()
        response.encoding = response.encoding or "utf-8"
        for block in iter_station_blocks(response.iter_lines(decode_unicode=True), wanted):
            if block.init != init:
                LOG.warning("%s %s: header says run %s, not %s; block dropped", block.station,
                            block.kind, block.init.isoformat(), init.isoformat())
                continue
            found.setdefault(block.station, block)
            if len(found) == len(set(wanted)):
                break  # every station seen: leave the rest of the file unread
    return found


# ── payload ──────────────────────────────────────────────────────────────


def build_nbm_airports_payload(
    nbh: dict[str, Block],
    nbs: dict[str, Block],
    *,
    init: dt.datetime,
    airports: Iterable[str] = BASINWX_AIRPORTS,
    now: dt.datetime | None = None,
) -> dict:
    """The ``forecast_nbm_airports`` payload (manifest 2.12.0) from the kept blocks.

    Airports come in the order given. ``hourly`` is the NBH block; ``three_hourly`` the
    NBS leads after the last hourly one. An airport in one bulletin has that part alone;
    an airport in neither is left out, never filled. No ``nbm_version``: neither the
    path nor the header gives one. ``ValueError`` when no airport has anything.
    """
    entries = []
    for airport in airports:
        entry: dict = {"id": airport}
        hourly = parse_nbh(nbh[airport]) if airport in nbh else None
        if hourly and hourly["chance_pct"]:
            entry["hourly"] = hourly
        after_fhr = len(hourly["valid_times"]) if "hourly" in entry else 0
        three = parse_nbs(nbs[airport], after_fhr=after_fhr) if airport in nbs else None
        if three and three["chance_pct"] and three["valid_times"]:
            entry["three_hourly"] = three
        if len(entry) == 1:
            LOG.warning("NBM: %s is in neither bulletin; left out", airport)
            continue
        for part, kind in (("hourly", "NBH"), ("three_hourly", "NBS")):
            if part not in entry:
                LOG.warning("NBM: %s has no usable %s block; sent without %s", airport, kind, part)
        entries.append(entry)
    if not entries:
        raise ValueError("NBM: none of the airports is in either bulletin")
    now = now or dt.datetime.now(dt.timezone.utc)
    return {
        "model": "nbm",
        "product": "airport_flight_chances",
        "init_time": _isoz(init),
        "generated_at": _isoz(now),
        "airports": entries,
    }


def _isoz(value: dt.datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
