"""Export HRRR waypoint-forecast JSON for the BasinWX website."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from pathlib import Path

from brc_tools.nwp import NWPSource
from brc_tools.nwp.waypoint_forecast import (
    DEFAULT_FORECAST_HOURS,
    DEFAULT_REGION,
    build_waypoint_payload,
    fetch_waypoint_dataset,
)

LOG = logging.getLogger(__name__)

DEFAULT_GROUP = "us40_dense"
#: The file BasinWX reads as the hourly town forecast is `<this>_<group>_<init>Z.json`.
#: It serves the newest file of that name and nothing older, so a 48 h run sent under
#: it would be replaced an hour later by the next 18 h run.
DEFAULT_FILE_PREFIX = "forecast_hrrr_waypoints"
DEFAULT_UPLOAD_BUCKET = "forecasts"
DEFAULT_OUTPUT_DIR = Path.home() / ".cache" / "brc-tools" / "basinwx"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export HRRR waypoint forecast JSON for BasinWX",
    )
    parser.add_argument(
        "--group",
        default=DEFAULT_GROUP,
        help=f"Waypoint group from lookups.toml (default: {DEFAULT_GROUP})",
    )
    parser.add_argument(
        "--region",
        default=DEFAULT_REGION,
        help=f"Fetch bounding-box region (default: {DEFAULT_REGION})",
    )
    parser.add_argument(
        "--max-fxx",
        type=int,
        default=max(DEFAULT_FORECAST_HOURS),
        help=(
            f"Maximum forecast hour (default: {max(DEFAULT_FORECAST_HOURS)}). Past that "
            "(to 48) only the 00/06/12/18Z runs qualify, and the newest of those with "
            "its last hour published is sent; --upload then needs --file-prefix"
        ),
    )
    parser.add_argument(
        "--file-prefix",
        default=DEFAULT_FILE_PREFIX,
        help=(
            f"Start of the file name (default: {DEFAULT_FILE_PREFIX}). A long run needs "
            "its own, declared in the website manifest first"
        ),
    )
    parser.add_argument(
        "--route",
        default=None,
        help=(
            "Label written to each group station as `route` (e.g. us40). Off by "
            "default: the website must read the field before any --extra-points is sent"
        ),
    )
    parser.add_argument(
        "--extra-points",
        action="append",
        default=[],
        metavar="ROUTE=ID[,ID...]",
        help=(
            "Waypoints off the group's line, appended after it with their own `route` "
            "label, e.g. off_highway=altamont,neola,tabiona,bonanza. Repeatable; "
            "needs --route"
        ),
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="ID[,ID...]",
        help=(
            "Group members to leave out of the file (the group itself is unchanged), "
            "e.g. little_red_fox. Repeatable"
        ),
    )
    parser.add_argument(
        "--init-time",
        default=None,
        help="Optional HRRR init time (YYYY-MM-DD HH); defaults to latest available",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help=f"Output directory (default: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--upload",
        action="store_true",
        help="Upload the JSON to BasinWX after writing",
    )
    parser.add_argument(
        "--upload-bucket",
        default=DEFAULT_UPLOAD_BUCKET,
        help=f"Upload bucket (default: {DEFAULT_UPLOAD_BUCKET})",
    )
    parser.add_argument(
        "--server-url",
        default=None,
        help="Override server URL (default: read from ~/.config/ubair-website/website_urls or BASINWX_API_URLS)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write JSON locally but never upload",
    )
    return parser.parse_args()


def _resolve_init_time(arg: str | None, source: NWPSource, max_fxx: int) -> dt.datetime:
    if arg:
        return dt.datetime.strptime(arg, "%Y-%m-%d %H")
    # The newest run whose last hour is published, not a fixed 2 h back (website P14).
    return source.latest_init(max_fxx=max_fxx)


def _output_path(
    output_dir: Path, init_time: dt.datetime, group: str, prefix: str = DEFAULT_FILE_PREFIX
) -> Path:
    stamp = init_time.strftime("%Y%m%d_%H%M")
    return output_dir / f"{prefix}_{group}_{stamp}Z.json"


def _parse_extra_points(specs: list[str]) -> dict[str, list[str]]:
    """``["off_highway=altamont,neola"]`` -> ``{"off_highway": ["altamont", "neola"]}``."""
    extra: dict[str, list[str]] = {}
    for spec in specs:
        label, sep, names = spec.partition("=")
        ids = [name.strip() for name in names.split(",") if name.strip()]
        if not sep or not label.strip() or not ids:
            raise ValueError(f"--extra-points wants ROUTE=ID[,ID...], got {spec!r}")
        extra.setdefault(label.strip(), []).extend(ids)
    return extra


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = parse_args()

    output_dir = Path(args.output_dir).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)

    long_run = args.max_fxx > max(DEFAULT_FORECAST_HOURS)
    if long_run and args.upload and not args.dry_run and args.file_prefix == DEFAULT_FILE_PREFIX:
        LOG.error(
            "A run to f%d under %s_* would be replaced an hour later by the next "
            "%d h run: give it its own --file-prefix (declared in the website manifest)",
            args.max_fxx, DEFAULT_FILE_PREFIX, max(DEFAULT_FORECAST_HOURS),
        )
        return 2

    try:
        extra_points = _parse_extra_points(args.extra_points)
        src = NWPSource("hrrr")
        init_time = _resolve_init_time(args.init_time, src, args.max_fxx)
        forecast_hours = list(range(0, args.max_fxx + 1))

        LOG.info(
            "Fetching HRRR waypoint forecast: init=%s group=%s fxx=0..%d",
            init_time.strftime("%Y-%m-%d %HZ"),
            args.group,
            args.max_fxx,
        )
        ds = fetch_waypoint_dataset(
            init_time=init_time,
            forecast_hours=forecast_hours,
            region=args.region,
            source=src,
        )
        payload = build_waypoint_payload(
            ds,
            group=args.group,
            init_time=init_time,
            forecast_hours=forecast_hours,
            region=args.region,
            route=args.route,
            extra_points=extra_points,
            exclude=[name.strip() for spec in args.exclude for name in spec.split(",") if name.strip()],
        )
    except Exception as exc:
        LOG.error("HRRR waypoint forecast build failed: %s", exc)
        return 1

    output_path = _output_path(output_dir, init_time, args.group, args.file_prefix)
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, allow_nan=False)
    LOG.info("Wrote %s", output_path)

    if args.upload and not args.dry_run:
        try:
            from brc_tools.download.push_data import load_config_urls, send_json_to_all

            api_key, config_urls = load_config_urls()
            urls = [args.server_url] if args.server_url else config_urls
            send_json_to_all(urls, str(output_path), args.upload_bucket, api_key)
        except Exception as exc:
            LOG.error("HRRR waypoint forecast upload failed: %s", exc)
            return 1
    else:
        LOG.info("Upload skipped")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
