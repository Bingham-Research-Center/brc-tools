"""Export GEFS Basin-floor precipitation and snowfall, member by member, as JSON.

What the numbers are and assume: ``brc_tools/nwp/gefs_precip.py``.

A full run is 31 members x 64 six-hourly leads x 2 fields, about 4,000 byte-range
requests: run it on Slurm, never on a login node. ``--members`` and ``--max-fxx`` cut it
down for a rehearsal.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from pathlib import Path

from brc_tools.nwp import NWPSource
from brc_tools.nwp import gefs_precip as gp
from brc_tools.nwp._http import ensure_request_timeouts

LOG = logging.getLogger(__name__)

DEFAULT_FILE_PREFIX = "forecast_gefs_precip"
DEFAULT_UPLOAD_BUCKET = "forecasts"
DEFAULT_OUTPUT_DIR = Path.home() / ".cache" / "brc-tools" / "basinwx"
#: The member whose last lead reaches S3 last; the run is complete when it is.
LAST_MEMBER = "p30"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--init-time", default=None,
                        help="GEFS init (YYYY-MM-DD HH, UTC); default: newest run whose last lead is published")
    parser.add_argument("--max-fxx", type=int, default=gp.DEFAULT_MAX_FXX,
                        help=f"Last lead, a multiple of 6 (default: {gp.DEFAULT_MAX_FXX})")
    parser.add_argument("--members", default=None,
                        help="Comma-separated members, e.g. c00,p01,p02 (default: all 31)")
    parser.add_argument("--region", default=gp.DEFAULT_REGION)
    parser.add_argument("--max-elevation-m", type=float, default=gp.DEFAULT_MAX_ELEVATION_M,
                        help=f"Model terrain below this is Basin floor (default: {gp.DEFAULT_MAX_ELEVATION_M:.0f})")
    parser.add_argument("--snow-ratio", type=float, default=gp.DEFAULT_SNOW_RATIO,
                        help=f"Snow depth per unit liquid (default: {gp.DEFAULT_SNOW_RATIO:.0f})")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--file-prefix", default=DEFAULT_FILE_PREFIX)
    parser.add_argument("--upload", action="store_true", help="Upload the JSON to BasinWX after writing")
    parser.add_argument("--upload-bucket", default=DEFAULT_UPLOAD_BUCKET)
    parser.add_argument("--server-url", default=None, help="Send to this one host only")
    return parser.parse_args()


def _resolve_init_time(arg: str | None, max_fxx: int, source: NWPSource | None = None) -> dt.datetime:
    """The init asked for, else the newest run whose last member's last lead is on AWS.

    ``latest_init`` returns its fixed rule's run without probing it, and that rule
    allows 2 h where a GEFS run needs about 6: so that run is probed here, and the one
    before it is taken when it is not complete (two steps back at most).
    """
    if arg:
        return dt.datetime.strptime(arg, "%Y-%m-%d %H").replace(tzinfo=dt.timezone.utc)
    src = source or NWPSource("gefs", member=LAST_MEMBER)
    init = src.latest_init(max_fxx=max_fxx)
    cycle = dt.timedelta(hours=src.init_cadence_hours)
    for _ in range(2):
        if src.is_published(init, max_fxx):
            break
        LOG.info("GEFS %s is not complete yet; trying the run before", init.strftime("%Y-%m-%d %HZ"))
        init -= cycle
    return init


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")
    args = parse_args()
    if args.max_fxx % gp.WINDOW_HOURS or args.max_fxx < 24:
        LOG.error("--max-fxx must be a multiple of %d and at least 24", gp.WINDOW_HOURS)
        return 2
    members = [m.strip() for m in args.members.split(",")] if args.members else gp.gefs_members()
    unknown = sorted(set(members) - set(gp.gefs_members()))
    if unknown:
        LOG.error("Unknown GEFS members: %s", unknown)
        return 2
    output_dir = Path(args.output_dir).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)
    ensure_request_timeouts()

    try:
        init_time = _resolve_init_time(args.init_time, args.max_fxx)
        fine, coarse = gp.six_hourly_leads(args.max_fxx)
        LOG.info("GEFS Basin precipitation: init=%s members=%d leads=6..%d",
                 init_time.strftime("%Y-%m-%d %HZ"), len(members), args.max_fxx)
        masks = gp.fetch_masks(init_time, region=args.region,
                               max_elevation_m=args.max_elevation_m, coarse=bool(coarse))
        LOG.info("Basin-floor cells: %s", {k: int(m.sum()) for k, m in masks.items()})
        series = {}
        for member in members:
            got = gp.fetch_member_series(member, init_time, masks,
                                         max_fxx=args.max_fxx, region=args.region)
            missing = sum(v is None for v in got["precip_mm"])
            if missing == len(got["precip_mm"]):
                LOG.warning("GEFS %s: no leads arrived; member is null in the file", member)
                continue
            if missing:
                LOG.warning("GEFS %s: %d of %d leads missing", member, missing, len(got["precip_mm"]))
            series[member] = got
        if not series:
            LOG.error("No GEFS member arrived for %s", init_time.strftime("%Y-%m-%d %HZ"))
            return 1
        payload = gp.build_payload(
            series,
            init_time=init_time,
            forecast_hours=fine + coarse,
            area=gp.area_description(masks, region=args.region, max_elevation_m=args.max_elevation_m),
            members_requested=members,
            snow_ratio=args.snow_ratio,
            region=args.region,
        )
    except Exception as exc:
        LOG.error("GEFS Basin precipitation build failed: %s", exc)
        return 1

    output_path = output_dir / f"{args.file_prefix}_{init_time:%Y%m%d_%H%M}Z.json"
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, allow_nan=False)
    LOG.info("Wrote %s (%d of %d members, %d days)", output_path, len(series),
             len(payload["members"]), len(payload["daily"]["dates"]))

    if args.upload:
        try:
            from brc_tools.download.push_data import load_config_urls, send_json_to_all

            api_key, config_urls = load_config_urls()
            urls = [args.server_url] if args.server_url else config_urls
            send_json_to_all(urls, str(output_path), args.upload_bucket, api_key)
        except Exception as exc:
            LOG.error("GEFS Basin precipitation upload failed: %s", exc)
            return 1
    else:
        LOG.info("Upload skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
