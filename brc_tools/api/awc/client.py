"""Keyless client for the Aviation Weather Center Data API (METARs and TAFs as JSON).

https://aviationweather.gov/api/data/metar and /taf need no key. AWC caches a response
for 60 s (``cache-control: max-age=60``), so one request per endpoint per run is all a
caller needs. The User-Agent is generic on purpose: no name, no e-mail.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable

import requests

LOG = logging.getLogger(__name__)

BASE_URL = "https://aviationweather.gov/api/data"
USER_AGENT = "brc-tools-basinwx/1.0"
TIMEOUT = (10, 30)
RETRY_WAIT_SECS = 5


class AWCError(RuntimeError):
    """AWC did not give a usable answer (after the one retry)."""


def fetch_metars(ids: Iterable[str], hours: int = 12) -> list[dict]:
    """Every METAR and SPECI of ``ids`` over the last ``hours``, newest first."""
    return _get_list(f"{BASE_URL}/metar?ids={','.join(ids)}&format=json&hours={int(hours)}")


def fetch_tafs(ids: Iterable[str]) -> list[dict]:
    """The current TAF of each of ``ids`` that has one."""
    return _get_list(f"{BASE_URL}/taf?ids={','.join(ids)}&format=json")


def _get_list(url: str) -> list[dict]:
    """GET a JSON list. 204 or an empty body is ``[]`` (AWC's "no data").

    One retry after ``RETRY_WAIT_SECS`` on a connection error, a timeout, 429 or 5xx;
    then ``AWCError``. Any other status, or a body that is not a JSON list, raises at once.
    """
    problem = "no attempt made"
    for attempt in (1, 2):
        try:
            response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        except (requests.ConnectionError, requests.Timeout) as exc:
            problem = f"{type(exc).__name__}: {exc}"
        else:
            status = response.status_code
            if status == 429 or status >= 500:
                problem = f"HTTP {status}"
            elif status == 204 or (status == 200 and not response.content.strip()):
                return []
            elif status != 200:
                raise AWCError(f"HTTP {status} from {url}")
            else:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise AWCError(f"not JSON from {url}: {exc}") from exc
                if not isinstance(data, list):
                    raise AWCError(f"expected a JSON list from {url}, got {type(data).__name__}")
                return data
        LOG.warning("AWC request failed (attempt %d/2) %s: %s", attempt, url, problem)
        if attempt == 1:
            time.sleep(RETRY_WAIT_SECS)
    raise AWCError(f"{problem} from {url}")
