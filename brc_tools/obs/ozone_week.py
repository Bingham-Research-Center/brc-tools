"""The 7-day ozone series for BasinWX (``ozone_week_*``). No network in this module.

One file a run: each ozone station's hourly readings for the 175 hours that end at the
newest hour any station has a reading for (the week's 168 and the 7 before, so the page
has an 8-hour mean for every hour of the week). Contract: ubair-website
``DATA_MANIFEST.json`` ``observations.products.ozone_week`` (website ask P40).

The series is kept between runs (:class:`OzoneSeries`, a JSON file), so a run after the
first asks Synoptic for a few hours only and a late reading still fills its hour.

A reading goes in the slot of the UTC hour its time falls in, as the monitor reported it.
Nothing is filled in, interpolated or averaged: an hour without a reading is null.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import tempfile
from pathlib import Path
from typing import Iterable, NamedTuple

LOG = logging.getLogger(__name__)

PRODUCT = "ozone_week"
SOURCE = "Synoptic time series"
VARIABLE = "ozone_concentration"
UNITS = "ppb"
#: The week's 168 hours and the 7 before them.
WINDOW_HOURS = 175
#: What a run asks Synoptic for once it holds the series.
RECENT_HOURS = 6
STATE_VERSION = 1

UTC = dt.timezone.utc
HOUR = dt.timedelta(hours=1)


class Reading(NamedTuple):
    """One ozone reading as Synoptic gave it."""

    stid: str
    time: dt.datetime
    value: float | None
    sensor_index: int | None = None
    name: str | None = None


def hour_of(time: dt.datetime) -> dt.datetime:
    """The top of the UTC hour ``time`` falls in."""
    if time.tzinfo is None:
        raise ValueError(f"a reading's time needs a timezone, got {time!r}")
    return time.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def iso(time: dt.datetime) -> str:
    return time.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def has_value(value) -> bool:
    """True for a finite number: Synoptic's null and a NaN are both "no reading"."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class OzoneSeries:
    """Hourly ozone by station, and when Synoptic was last asked."""

    def __init__(self):
        self.readings: dict[str, dict[dt.datetime, float]] = {}
        self.names: dict[str, str] = {}
        self.fetched_at: dt.datetime | None = None

    # -- filling ---------------------------------------------------------------------

    def merge(self, rows: Iterable[Reading], now: dt.datetime) -> tuple[int, int]:
        """Put each reading in its hour. Returns (hours newly filled, hours changed).

        Synoptic sends a row per sensor, and a station's second ozone sensor is null at
        most sites: a null never fills or empties an hour. Where an hour has several
        values, the lowest-numbered sensor's is kept, and its earliest in the hour (the
        monitors report on the hour). A value Synoptic now gives replaces the one held.
        A reading stamped after ``now``'s hour is a clock fault and is left out.
        """
        newest_allowed = hour_of(now)
        best: dict[tuple[str, dt.datetime], tuple[tuple[int, dt.datetime], float]] = {}
        for row in rows:
            if row.name:
                self.names[row.stid] = row.name
            if not has_value(row.value):
                continue
            slot = hour_of(row.time)
            if slot > newest_allowed:
                LOG.warning("Ozone week: %s reading at %s is after now, left out",
                            row.stid, iso(row.time))
                continue
            sensor = row.sensor_index if row.sensor_index is not None else 1_000_000
            rank = (sensor, row.time)
            key = (row.stid, slot)
            if key not in best or rank < best[key][0]:
                best[key] = (rank, float(row.value))
        filled = changed = 0
        for (stid, slot), (_, value) in best.items():
            held = self.readings.setdefault(stid, {})
            if slot not in held:
                filled += 1
            elif held[slot] != value:
                changed += 1
            held[slot] = value
        return filled, changed

    # -- the window ------------------------------------------------------------------

    def newest_hour(self) -> dt.datetime | None:
        """The newest hour any station has a reading for."""
        return max((max(held) for held in self.readings.values() if held), default=None)

    def hours(self) -> list[dt.datetime]:
        """The window's hours, oldest first; empty when no station has a reading."""
        newest = self.newest_hour()
        if newest is None:
            return []
        return [newest - HOUR * back for back in range(WINDOW_HOURS - 1, -1, -1)]

    def prune(self) -> None:
        """Drop the hours before the window, and a station left with none."""
        window = self.hours()
        if not window:
            return
        oldest = window[0]
        for stid in list(self.readings):
            kept = {slot: v for slot, v in self.readings[stid].items() if slot >= oldest}
            if kept:
                self.readings[stid] = kept
            else:
                del self.readings[stid]

    def needs_backfill(self, now: dt.datetime) -> bool:
        """True when a request for the last RECENT_HOURS could leave a gap.

        That is a first run, a lost or unreadable copy, or a last good request more than
        RECENT_HOURS - 1 hours ago (an hour is kept back for readings that arrive late).
        """
        if self.fetched_at is None or not self.readings:
            return True
        return now - self.fetched_at > HOUR * (RECENT_HOURS - 1)

    def payload(self, now: dt.datetime) -> dict | None:
        """The ``ozone_week`` file, or None when no station has a reading."""
        window = self.hours()
        if not window:
            return None
        oldest = window[0]
        stations = []
        for stid in sorted(self.readings):
            held = self.readings[stid]
            if not any(slot >= oldest for slot in held):
                continue
            entry = {"stid": stid}
            if self.names.get(stid):
                entry["name"] = self.names[stid]
            entry["ozone"] = [held.get(slot) for slot in window]
            stations.append(entry)
        return {
            "product": PRODUCT,
            "generated_at": iso(now),
            "source": SOURCE,
            "units": {"ozone": UNITS},
            "hours": [iso(slot) for slot in window],
            "stations": stations,
        }

    # -- the copy kept between runs --------------------------------------------------

    def save(self, path: Path) -> None:
        """Write the series whole or not at all (a temporary file, then a rename)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {
            "version": STATE_VERSION,
            "fetched_at": iso(self.fetched_at) if self.fetched_at else None,
            "names": self.names,
            "readings": {
                stid: {iso(slot): value for slot, value in sorted(held.items())}
                for stid, held in sorted(self.readings.items())
            },
        }
        handle, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(body, out, allow_nan=False)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    @classmethod
    def load(cls, path: Path) -> "OzoneSeries":
        """The series at ``path``, or an empty one when it is missing or cannot be read.

        An empty series needs a backfill, so a damaged copy costs one larger request.
        """
        series = cls()
        path = Path(path)
        if not path.exists():
            return series
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
            if body.get("version") != STATE_VERSION:
                raise ValueError(f"version {body.get('version')!r}, not {STATE_VERSION}")
            fetched = body.get("fetched_at")
            readings = {
                str(stid): {_parse(slot): float(value) for slot, value in held.items()}
                for stid, held in body["readings"].items()
            }
            names = {str(k): str(v) for k, v in (body.get("names") or {}).items()}
            fetched_at = _parse(fetched) if fetched else None
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            LOG.warning("Ozone week: the kept series at %s cannot be read (%s); "
                        "asking for the whole window again", path, exc)
            return cls()
        series.readings, series.names, series.fetched_at = readings, names, fetched_at
        return series


def _parse(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
