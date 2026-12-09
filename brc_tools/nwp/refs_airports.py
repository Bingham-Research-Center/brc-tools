"""REFS member counts at the BasinWX airports: how many members of the RRFS ensemble have
a low ceiling or low visibility at each lead.

REFS publishes, per lead, the share of members meeting a threshold (product ``prob``),
packed to 0.5 %. With the member count N from the index line (``prob fcst 0/N``) the share
is turned back into a count, kept only when it lands within ``WHOLE_MEMBER_TOLERANCE`` of a
whole member (manifest 2.12.0). A count, never a chance: REFS is not calibrated.

Needs Herbie >= 2026.9.2 (env ``brc-tools-2026-11``). REFS has no f00, and Herbie turns a
request for it into f01 with only a warning: leads start at 1.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import re
from collections.abc import Callable, Iterable

import numpy as np
import xarray as xr
from herbie import Herbie

from brc_tools.nwp._crop import nearest_point_value
from brc_tools.nwp._http import ensure_request_timeouts
from brc_tools.nwp.aviation import AIRPORT_REGION, BASINWX_AIRPORTS
from brc_tools.nwp.source import NWPSource, load_lookups

LOG = logging.getLogger(__name__)

MODEL = "refs"
PRODUCT = "prob"
#: f01-f60. Never 0: Herbie 2026.10 returns f01 labelled f00.
LEADS = range(1, 61)
#: Contract key -> lookups.toml alias, in the contract's order.
REFS_ALIASES = {
    "cig_mvfr": "refs_prob_ceiling_lt_915m",
    "cig_ifr": "refs_prob_ceiling_lt_305m",
    "cig_lifr": "refs_prob_ceiling_lt_152m",
    "vis_mvfr": "refs_prob_vis_lt_8049m",
    "vis_ifr": "refs_prob_vis_lt_4829m",
    "vis_lifr": "refs_prob_vis_lt_1600m",
}
#: A share times N must lie this close to a whole member to be sent (manifest 2.12.0). At
#: 14 members the 0.5 % packing is never more than 0.035 off.
WHOLE_MEMBER_TOLERANCE = 0.05
MEMBERS_SEARCH = r":HGT:cloud ceiling:|:VIS:surface:"
_MEMBERS = re.compile(r"prob fcst \d+/(\d+)")


def count_from_percent(percent: float | None, members: int | None) -> int | None:
    """Members meeting a threshold, from the share REFS stores; None when not whole.

    ``7.0`` of 14 is 0.98, one member. ``8.5`` of 13 is 1.105: the point holds a multiple
    of 1/12 (fewer members contributed there than the index line says), so no count.
    """
    if members is None or percent is None or not np.isfinite(percent):
        return None
    exact = float(percent) * members / 100.0
    whole = int(math.floor(exact + 0.5))
    if abs(exact - whole) <= WHOLE_MEMBER_TOLERANCE and 0 <= whole <= members:
        return whole
    return None


def members_from_search(lines: str | Iterable[str]) -> int | None:
    """N from index lines' ``prob fcst 0/N``; None when a line lacks it or two disagree."""
    if isinstance(lines, str):
        lines = [lines]
    found = set()
    for line in lines:
        match = _MEMBERS.search(line)
        if match is None:
            return None
        found.add(int(match.group(1)))
    return found.pop() if len(found) == 1 else None


def fetch_members(init: dt.datetime, fxx: int) -> int | None:
    """The member count of one lead, read from its index file (one small GET)."""
    ensure_request_timeouts()
    try:
        inventory = Herbie(_naive(init), model=MODEL, product=PRODUCT, fxx=int(fxx),
                           verbose=False).inventory(MEMBERS_SEARCH)
        return members_from_search(inventory["search_this"].tolist())
    except Exception as exc:
        LOG.warning("REFS f%02d: member count not read: %s", fxx, exc)
        return None


def fetch_lead(init: dt.datetime, fxx: int) -> xr.Dataset | None:
    """The six probabilities of one lead, cropped to the Basin; None when nothing arrived.

    One lead per call: each message is read at full CONUS size, so the peak is six fields
    whatever the number of leads.
    """
    try:
        return NWPSource(MODEL).fetch(
            init_time=_naive(init),
            forecast_hours=[int(fxx)],
            variables=list(REFS_ALIASES.values()),
            product=PRODUCT,
            region=AIRPORT_REGION,
        )
    except RuntimeError:
        LOG.warning("REFS f%02d: nothing arrived", fxx)
        return None


def build_refs_airports_payload(
    init: dt.datetime,
    *,
    leads: Iterable[int] = LEADS,
    airports: Iterable[str] = BASINWX_AIRPORTS,
    now: dt.datetime | None = None,
    fetch: Callable[[dt.datetime, int], xr.Dataset | None] = fetch_lead,
    members_for: Callable[[dt.datetime, int], int | None] = fetch_members,
) -> dict:
    """The ``forecast_refs_airports`` payload (manifest 2.12.0) for the run ``init``.

    Every lead is in ``valid_times`` (``init + fxx`` h). A lead that did not arrive has
    ``members`` and every count ``None``; so has a threshold whose message was lost.
    ``RuntimeError`` when no lead arrived at all.
    """
    leads = [int(f) for f in leads]
    if 0 in leads:
        raise ValueError("REFS has no f00 (Herbie would hand back f01 in its place)")
    cfg = load_lookups()["airports"]
    airports = list(airports)
    entries = {
        airport: {
            "id": airport,
            "lat": float(cfg[airport]["lat"]),
            "lon": float(cfg[airport]["lon"]),
            "valid_times": [],
            "members": [],
            "count": {key: [] for key in REFS_ALIASES},
        }
        for airport in airports
    }
    init_utc = _naive(init).replace(tzinfo=dt.timezone.utc)
    arrived = 0
    for fxx in leads:
        ds = fetch(init, fxx)
        members = members_for(init, fxx) if ds is not None else None
        arrived += ds is not None
        valid = (init_utc + dt.timedelta(hours=fxx)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for airport, entry in entries.items():
            entry["valid_times"].append(valid)
            entry["members"].append(members)
            point = None
            if ds is not None:
                point = nearest_point_value(ds, entry["lat"], entry["lon"], method="kdtree_2d")
                if arrived == 1:
                    _log_grid_point(airport, entry, point)
            for key, alias in REFS_ALIASES.items():
                percent = None
                if point is not None and alias in point.data_vars:
                    percent = float(np.asarray(point[alias].values).reshape(-1)[0])
                entry["count"][key].append(count_from_percent(percent, members))
    if not arrived:
        raise RuntimeError(f"No REFS lead arrived for init={init} leads={leads}")
    now = now or dt.datetime.now(dt.timezone.utc)
    return {
        "model": MODEL,
        "product": "airport_flight_members",
        "init_time": init_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generated_at": now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "airports": [entries[airport] for airport in airports],
    }


def _log_grid_point(airport: str, entry: dict, point: xr.Dataset) -> None:
    lat = float(point["latitude"])
    lon = ((float(point["longitude"]) + 180.0) % 360.0) - 180.0
    LOG.info("%s: grid point %.4f, %.4f (%.3f deg lat, %.3f deg lon from the airport)",
             airport, lat, lon, abs(lat - entry["lat"]), abs(lon - entry["lon"]))


def _naive(value: dt.datetime) -> dt.datetime:
    """Naive UTC, which is what Herbie compares against."""
    if value.tzinfo is None:
        return value
    return value.astimezone(dt.timezone.utc).replace(tzinfo=None)
