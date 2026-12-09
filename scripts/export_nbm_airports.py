"""Export NBM's flight-category chances at the BasinWX airports (``forecast_nbm_airports_*``).

One file per NBM run: the hourly NBH chances (1-25 h, six thresholds) and the 3-hourly NBS
ones after them (27-72 h, the IFR pair), read from NBM's station text bulletins on AWS.
Contract: ubair-website ``DATA_MANIFEST.json`` ``forecasts.products.nbm_airports``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from pathlib import Path

from brc_tools.download.download_funcs import generate_json_fpath
from brc_tools.nwp import nbm_text
from brc_tools.nwp.aviation import BASINWX_AIRPORTS

LOG = logging.getLogger(__name__)

FILE_PREFIX = "forecast_nbm_airports"
UPLOAD_BUCKET = "forecasts"
DEFAULT_OUTPUT_DIR = Path.home() / ".cache" / "brc-tools" / "basinwx"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export NBM ceiling and visibility chances at the BasinWX airports",
    )
    parser.add_argument(
        "--init-time",
        default=None,
        help="NBM run (YYYY-MM-DD HH, UTC); default: the newest whose two bulletins are on AWS",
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


def _resolve_init(arg: str | None) -> dt.datetime:
    if arg:
        return dt.datetime.strptime(arg, "%Y-%m-%d %H").replace(tzinfo=dt.timezone.utc)
    init = nbm_text.latest_run()
    if init is None:
        raise RuntimeError(
            f"no NBM run of the last {nbm_text.LOOKBACK_RUNS} hours has both bulletins on AWS"
        )
    return init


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
        LOG.info("Reading NBM bulletins of the %s run", init.strftime("%Y-%m-%d %HZ"))
        blocks = {
            kind: nbm_text.fetch_blocks(nbm_text.bulletin_url(init, kind), BASINWX_AIRPORTS, init=init)
            for kind in ("NBH", "NBS")
        }
        payload = nbm_text.build_nbm_airports_payload(blocks["NBH"], blocks["NBS"], init=init)
    except Exception as exc:
        LOG.error("NBM airports build failed: %s", exc)
        return 1

    for entry in payload["airports"]:
        LOG.info("%s: %d hourly, %d three-hourly steps", entry["id"],
                 len(entry.get("hourly", {}).get("valid_times", [])),
                 len(entry.get("three_hourly", {}).get("valid_times", [])))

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
            LOG.error("NBM airports upload failed: %s", exc)
            return 1
    else:
        LOG.info("Upload skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
