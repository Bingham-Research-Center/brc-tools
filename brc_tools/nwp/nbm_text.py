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
``DT``, ``UTC`` and ``FHR`` rows, FHR 06-72 every 3 h. Missing is ``-99``. Blocks are not
sorted, a station id can be numeric, and the file opens with a line ``1``.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass, field
from typing import Iterable, Iterator

LOG = logging.getLogger(__name__)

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
