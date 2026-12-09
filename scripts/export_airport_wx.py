"""Export the BasinWX airports' METARs and KVEL's TAF (``airport_wx_*``).

One file a run: the last 12 h of reports at KVEL, K74V, K4V0 and KU69, and KVEL's newest
TAF, from the Aviation Weather Center's keyless Data API (two requests). Contract:
ubair-website ``DATA_MANIFEST.json`` ``observations.products.airport_wx``.

A failed METAR request writes and sends nothing (exit 1): a file with every ``latest``
null would read as four silent stations. So does an answer with no report for any of the
airports (AWC's 204, or an empty list): four stations silent for 12 h is far less likely
than a fault at AWC, and the last good file stays. A failed TAF request sends the file with
``taf: null``. The website's ``chpc_uploader.py --validate-only`` cannot check this file:
it holds ``observations`` to the station feed's array schema.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from pathlib import Path

from brc_tools.api import awc
from brc_tools.download.download_funcs import generate_json_fpath
from brc_tools.nwp.aviation import BASINWX_AIRPORTS

LOG = logging.getLogger(__name__)

FILE_PREFIX = "airport_wx"
UPLOAD_BUCKET = "observations"
HISTORY_HOURS = 12
DEFAULT_OUTPUT_DIR = Path.home() / ".cache" / "brc-tools" / "basinwx"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export METARs and TAF for the BasinWX airports",
    )
    parser.add_argument(
        "--airports",
        default=",".join(BASINWX_AIRPORTS),
        help=f"Comma list of station ids (default: {','.join(BASINWX_AIRPORTS)})",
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


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = parse_args(argv)
    airports = [a.strip() for a in args.airports.split(",") if a.strip()]
    if not airports:
        LOG.error("No airport given")
        return 2
    output_dir = Path(args.output_dir).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        metars = awc.fetch_metars(airports, hours=HISTORY_HOURS)
    except Exception as exc:
        LOG.error("Airport weather: METAR request failed, nothing written: %s", exc)
        return 1

    tafs = None
    taf_ids = [a for a in airports if a in awc.TAF_AIRPORTS]
    if taf_ids:
        try:
            tafs = awc.fetch_tafs(taf_ids)
        except Exception as exc:
            # null cannot say "no TAF" from "the request failed": this line does.
            LOG.error("Airport weather: TAF request failed, sending taf null: %s", exc)

    now = dt.datetime.now(dt.timezone.utc)
    payload = awc.build_airport_wx_payload(metars, tafs, airports, now)
    if not any(entry["latest"] or entry["history"] for entry in payload["airports"]):
        LOG.error("Airport weather: AWC answered with no report for any of %s in %d h; "
                  "nothing written", ",".join(airports), HISTORY_HOURS)
        return 1
    for entry in payload["airports"]:
        latest = entry["latest"] or {}
        LOG.info("%s: latest %s ceiling %s visibility %s (%d reports)", entry["id"],
                 latest.get("time"), latest.get("ceiling_ft_agl"), latest.get("visibility_sm"),
                 len(entry["history"]))

    stamp = now.replace(second=0, microsecond=0)
    output_path = Path(generate_json_fpath(str(output_dir), FILE_PREFIX, stamp))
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
            LOG.error("Airport weather upload failed: %s", exc)
            return 1
    else:
        LOG.info("Upload skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
