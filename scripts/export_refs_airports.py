"""Export REFS member counts at the BasinWX airports (``forecast_refs_airports_*``).

One file per REFS run (00/06/12/18Z, f01-f60): at each airport and lead, how many members
have a ceiling or visibility below each flight-category threshold. Contract: ubair-website
``DATA_MANIFEST.json`` ``forecasts.products.refs_airports``. Needs env ``brc-tools-2026-11``
(Herbie >= 2026.9.2), activated; 360 byte-range reads a run, so a compute node.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from pathlib import Path

from brc_tools.download.download_funcs import generate_json_fpath
from brc_tools.nwp import refs_airports
from brc_tools.nwp.source import NWPSource

LOG = logging.getLogger(__name__)

FILE_PREFIX = "forecast_refs_airports"
UPLOAD_BUCKET = "forecasts"
DEFAULT_OUTPUT_DIR = Path.home() / ".cache" / "brc-tools" / "basinwx"
LAST_LEAD = refs_airports.LEADS[-1]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export REFS ceiling and visibility member counts at the BasinWX airports",
    )
    parser.add_argument(
        "--init-time",
        default=None,
        help=f"REFS run (YYYY-MM-DD HH, UTC); default: the newest whose f{LAST_LEAD} is on AWS",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help=f"Output directory (default: {DEFAULT_OUTPUT_DIR})",
    )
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


def _resolve_init(arg: str | None, source: NWPSource | None = None) -> dt.datetime:
    """The run asked for, else the newest whose last lead is on AWS. Naive UTC, as Herbie
    wants it.

    ``latest_init`` hands back its fixed rule's run (4 h after init) without probing it,
    and f60 has been seen up to 3 h 42 min after init: so that run is probed here, and
    the one before it is taken when it is not complete (two steps back at most). A run
    started on too early would be sent once with its last leads null.
    """
    if arg:
        return dt.datetime.strptime(arg, "%Y-%m-%d %H")
    src = source or NWPSource(refs_airports.MODEL)
    init = src.latest_init(max_fxx=LAST_LEAD, product=refs_airports.PRODUCT)
    cycle = dt.timedelta(hours=src.init_cadence_hours)
    for _ in range(2):
        if src.is_published(init, LAST_LEAD, refs_airports.PRODUCT):
            break
        LOG.info("REFS %s is not complete yet; trying the run before", init.strftime("%Y-%m-%d %HZ"))
        init -= cycle
    return init.astimezone(dt.timezone.utc).replace(tzinfo=None)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = parse_args(argv)
    output_dir = Path(args.output_dir).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        init = _resolve_init(args.init_time)
        LOG.info("Reading REFS %s f%02d..f%02d", init.strftime("%Y-%m-%d %HZ"),
                 refs_airports.LEADS[0], LAST_LEAD)
        payload = refs_airports.build_refs_airports_payload(init)
    except Exception as exc:
        LOG.error("REFS airports build failed: %s", exc)
        return 1

    for entry in payload["airports"]:
        known = {key: sum(v is not None for v in values) for key, values in entry["count"].items()}
        LOG.info("%s: counts known per key %s", entry["id"], known)

    output_path = Path(generate_json_fpath(str(output_dir), FILE_PREFIX, init))
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=1, allow_nan=False)
    LOG.info("Wrote %s", output_path)

    if args.upload and not args.dry_run:
        try:
            from brc_tools.download.push_data import load_config_urls, send_json_to_all

            api_key, config_urls = load_config_urls()
            urls = [args.server_url] if args.server_url else config_urls
            send_json_to_all(urls, str(output_path), UPLOAD_BUCKET, api_key)
        except Exception as exc:
            LOG.error("REFS airports upload failed: %s", exc)
            return 1
    else:
        LOG.info("Upload skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
