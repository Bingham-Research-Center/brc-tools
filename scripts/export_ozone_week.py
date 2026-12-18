"""Export each ozone station's last 7 days of hourly readings (``ozone_week_*``).

One file a run, for the trend and the 7-day chart on BasinWX's ``/live_aq``: 175 hours of
ozone at every station of the map's set (``obs_map_stids``) that has a reading in them.
Contract: ubair-website ``DATA_MANIFEST.json`` ``observations.products.ozone_week``
(website ask P40). The method is ``brc_tools.obs.ozone_week``.

The first run, and any run whose kept series is missing, unreadable or more than five hours
old, asks Synoptic for the whole window. Every other run asks for the last six hours, adds
them to the series kept in ``--state-dir``, and sends the whole file: the website merges
nothing.

A failed Synoptic request, or an answer with no reading at all, writes and sends nothing
(exit 1): the last good file stays on the site, and the next run fills the hours.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from pathlib import Path

from brc_tools.download.download_funcs import generate_json_fpath
from brc_tools.obs.ozone_week import (
    HOUR,
    RECENT_HOURS,
    UNITS,
    VARIABLE,
    WINDOW_HOURS,
    OzoneSeries,
    Reading,
    has_value,
    hour_of,
)

LOG = logging.getLogger(__name__)

FILE_PREFIX = "ozone_week"
UPLOAD_BUCKET = "observations"
STATE_FILE = "series.json"
DEFAULT_OUTPUT_DIR = Path.home() / ".cache" / "brc-tools" / "basinwx"
#: Where the series is kept between runs (JRL, 14 Dec 2026).
DEFAULT_STATE_DIR = Path.home() / "basinwx-data" / "ozone-week"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export the 7-day hourly ozone series for BasinWX",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help=f"Output directory (default: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--state-dir",
        default=str(DEFAULT_STATE_DIR),
        help=f"Where the series is kept between runs (default: {DEFAULT_STATE_DIR}). "
             "Give a rehearsal its own, so it leaves the cron's copy alone",
    )
    parser.add_argument("--backfill", action="store_true",
                        help="Ask Synoptic for the whole window and rebuild the kept series")
    parser.add_argument("--upload", action="store_true",
                        help="Upload the JSON to BasinWX after writing")
    parser.add_argument(
        "--server-url",
        default=None,
        help="Override server URL (default: read from ~/.config/ubair-website/website_urls or BASINWX_API_URLS)",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="Write JSON locally but never upload")
    return parser.parse_args(argv)


def fetch_ozone(stids: list[str], start: dt.datetime, end: dt.datetime) -> list[Reading]:
    """Ozone readings at ``stids`` from ``start`` to ``end``, one per row Synoptic sends."""
    from synoptic.services import TimeSeries

    frame = TimeSeries(stid=stids, vars=VARIABLE, start=start, end=end, verbose=False).df()
    missing = {"stid", "date_time", "value", "units"} - set(frame.columns)
    if missing:
        raise ValueError(f"Synoptic's answer has no {sorted(missing)} column")
    readings = []
    for row in frame.iter_rows(named=True):
        if row.get("variable", VARIABLE) != VARIABLE:
            continue
        if row["units"] != UNITS:
            # The file says ppb; a value in another unit must not go out under that label.
            raise ValueError(f"{row['stid']} ozone is in {row['units']!r}, not {UNITS}")
        readings.append(Reading(row["stid"], row["date_time"], row["value"],
                                row.get("sensor_index"), row.get("name")))
    return readings


def station_ids() -> list[str]:
    """The map's station set: the list ``get_map_obs.py`` asks for, each id once."""
    from brc_tools.utils.lookups import obs_map_stids

    return sorted(set(obs_map_stids))


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = parse_args(argv)
    output_dir = Path(args.output_dir).expanduser()
    state_path = Path(args.state_dir).expanduser() / STATE_FILE
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

    series = OzoneSeries.load(state_path)
    whole = args.backfill or series.needs_backfill(now)
    if whole:
        # An hour more than the window: the newest reading may be in the hour before now's.
        start = hour_of(now) - HOUR * WINDOW_HOURS
        LOG.info("Ozone week: asking for the whole window, from %s", start.isoformat())
    else:
        start = now - HOUR * RECENT_HOURS
        LOG.info("Ozone week: asking for the last %d h (series last filled %s)",
                 RECENT_HOURS, series.fetched_at.isoformat())

    try:
        rows = fetch_ozone(station_ids(), start, now)
    except Exception as exc:
        LOG.error("Ozone week: Synoptic request failed, nothing written: %s", exc)
        return 1
    if not any(has_value(row.value) for row in rows):
        # Eleven monitors on three networks silent at once is less likely than a fault
        # at Synoptic: keep the last good file on the site and say so.
        LOG.error("Ozone week: Synoptic answered with no ozone reading since %s; "
                  "nothing written", start.isoformat())
        return 1
    if whole:
        # Rebuilt from this answer alone: nothing older is carried over.
        series = OzoneSeries()
    filled, changed = series.merge(rows, now)
    if series.newest_hour() is None:
        LOG.error("Ozone week: no reading at or before %s; nothing written", now.isoformat())
        return 1
    series.fetched_at = now
    series.prune()
    payload = series.payload(now)
    series.save(state_path)

    LOG.info("Ozone week: %d stations, %s to %s; %d hours filled, %d changed",
             len(payload["stations"]), payload["hours"][0], payload["hours"][-1],
             filled, changed)
    for entry in payload["stations"]:
        have = sum(v is not None for v in entry["ozone"])
        LOG.info("%s (%s): %d of %d hours, newest %s", entry["stid"], entry.get("name", "?"),
                 have, WINDOW_HOURS, entry["ozone"][-1])

    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.replace(second=0)
    output_path = Path(generate_json_fpath(str(output_dir), FILE_PREFIX, stamp))
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, separators=(",", ":"), allow_nan=False)
    LOG.info("Wrote %s (%d bytes)", output_path, output_path.stat().st_size)

    if args.upload and not args.dry_run:
        try:
            from brc_tools.download.push_data import load_config_urls, send_json_to_all

            api_key, config_urls = load_config_urls()
            urls = [args.server_url] if args.server_url else config_urls
            send_json_to_all(urls, str(output_path), UPLOAD_BUCKET, api_key)
        except Exception as exc:
            LOG.error("Ozone week upload failed: %s", exc)
            return 1
    else:
        LOG.info("Upload skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
