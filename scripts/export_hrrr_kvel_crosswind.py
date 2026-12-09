"""Export HRRR sub-hourly runway wind, ceiling and visibility forecasts for the BasinWX
aviation page: one file per airport from one fetch.

The name is historical (the crons call it): ``--airports KVEL,K74V,K4V0,KU69`` writes
``forecast_hrrr_{id}_crosswind_<init>Z.json`` for each. ``--airport`` (one id, default
KVEL) is what the KVEL cron passes.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from pathlib import Path

from brc_tools.nwp import NWPSource
from brc_tools.nwp.aviation import (
    DEFAULT_MAX_FXX,
    DEFAULT_PRODUCT,
    build_airport_crosswind_payload,
    fetch_airport_winds,
)
from brc_tools.nwp.source import load_lookups

LOG = logging.getLogger(__name__)

DEFAULT_AIRPORT = "KVEL"
DEFAULT_UPLOAD_BUCKET = "forecasts"
DEFAULT_OUTPUT_DIR = Path.home() / ".cache" / "brc-tools" / "basinwx"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export HRRR cross-wind forecasts for BasinWX airports",
    )
    parser.add_argument(
        "--airport",
        default=DEFAULT_AIRPORT,
        help=f"Airport key from lookups.toml (default: {DEFAULT_AIRPORT})",
    )
    parser.add_argument(
        "--airports",
        default=None,
        help=(
            "Comma list of airport keys, e.g. KVEL,K74V,K4V0,KU69: one fetch, one file "
            "each, in this order. Wins over --airport"
        ),
    )
    parser.add_argument(
        "--product",
        default=DEFAULT_PRODUCT,
        choices=["subh", "sfc"],
        help=f"HRRR product (default: {DEFAULT_PRODUCT}; sfc = hourly fallback)",
    )
    parser.add_argument(
        "--max-fxx",
        type=int,
        default=DEFAULT_MAX_FXX,
        help=(
            f"Maximum forecast hour (default: {DEFAULT_MAX_FXX}; subh gives 15-min steps, "
            "so 18 is 73 times). Hours are fetched one at a time"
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
    return parser.parse_args(argv)


def _airport_ids(args: argparse.Namespace) -> list[str]:
    """The airports asked for, in order, each once."""
    raw = args.airports.split(",") if args.airports else [args.airport]
    ids: list[str] = []
    for item in raw:
        item = item.strip()
        if item and item not in ids:
            ids.append(item)
    return ids


def _resolve_init_time(arg: str | None, max_fxx: int, product: str) -> dt.datetime:
    if arg:
        return dt.datetime.strptime(arg, "%Y-%m-%d %H")
    # The newest run whose last step is published, not a fixed 2 h back (website P14).
    # NWPSource.latest_init() is tz-aware, but Herbie compares init times against
    # tz-naive pandas Timestamps and dies with "Cannot compare tz-naive and
    # tz-aware timestamps" before fetching anything. Hand it naive UTC, matching
    # what get_latest_hrrr_init() returns on the working road-forecast path.
    return (
        NWPSource("hrrr")
        .latest_init(max_fxx=max_fxx, product=product)
        .astimezone(dt.timezone.utc)
        .replace(tzinfo=None)
    )


def _output_path(output_dir: Path, airport: str, init_time: dt.datetime) -> Path:
    stamp = init_time.strftime("%Y%m%d_%H%M")
    return output_dir / f"forecast_hrrr_{airport.lower()}_crosswind_{stamp}Z.json"


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = parse_args(argv)

    # Refuse an unknown airport before anything is fetched.
    airports = _airport_ids(args)
    known = load_lookups().get("airports", {})
    unknown = [a for a in airports if a not in known]
    if unknown or not airports:
        LOG.error("Unknown airport(s) %s; lookups.toml has %s", unknown, sorted(known))
        return 2

    output_dir = Path(args.output_dir).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        init_time = _resolve_init_time(args.init_time, args.max_fxx, args.product)
        forecast_hours = list(range(0, args.max_fxx + 1))
        LOG.info(
            "Fetching HRRR %s %s init=%s fxx=0..%d",
            args.product,
            ",".join(airports),
            init_time.strftime("%Y-%m-%d %HZ"),
            args.max_fxx,
        )
        ds = fetch_airport_winds(
            init_time=init_time,
            forecast_hours=forecast_hours,
            product=args.product,
        )
    except Exception as exc:
        LOG.error("HRRR aviation crosswind fetch failed: %s", exc)
        return 1

    upload = args.upload and not args.dry_run
    api_key, urls = None, []
    if upload:
        try:
            from brc_tools.download.push_data import load_config_urls

            api_key, config_urls = load_config_urls()
            urls = [args.server_url] if args.server_url else config_urls
        except Exception as exc:
            LOG.error("HRRR aviation crosswind upload config failed: %s", exc)
            return 1

    # One airport that fails to build or send is logged; the others still go.
    failed: list[str] = []
    for airport in airports:
        try:
            payload = build_airport_crosswind_payload(
                ds,
                airport=airport,
                init_time=init_time,
                product=args.product,
            )
            output_path = _output_path(output_dir, airport, init_time)
            with output_path.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, allow_nan=False)
            LOG.info("Wrote %s", output_path)
        except Exception as exc:
            LOG.error("HRRR aviation crosswind build failed for %s: %s", airport, exc)
            failed.append(airport)
            continue
        if not upload:
            continue
        try:
            from brc_tools.download.push_data import send_json_to_all

            send_json_to_all(urls, str(output_path), args.upload_bucket, api_key)
        except Exception as exc:
            LOG.error("HRRR aviation crosswind upload failed for %s: %s", airport, exc)
            failed.append(airport)

    if not upload:
        LOG.info("Upload skipped")
    if failed:
        LOG.error("HRRR aviation crosswind: %s failed, %d of %d done",
                  ",".join(failed), len(airports) - len(failed), len(airports))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
