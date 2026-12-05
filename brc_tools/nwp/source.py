"""NWPSource: model-agnostic wrapper around Herbie, driven by lookups.toml."""

import datetime
import logging
import os
import time
import tomllib
from pathlib import Path

import numpy as np
import polars as pl
import xarray as xr
from herbie import Herbie

from brc_tools.nwp._cache import purge_cached_files, validate_cached_grib
from brc_tools.nwp._crop import crop_to_bbox, nearest_point_value
from brc_tools.nwp._http import ensure_request_timeouts
from brc_tools.nwp._normalise import normalize_coords, steps_to_time
from brc_tools.nwp.derived import WindGrid

logger = logging.getLogger(__name__)

_LOOKUPS_PATH = Path(__file__).parent / "lookups.toml"
_lookups_cache: dict | None = None


def load_lookups(path: Path | None = None) -> dict:
    """Load and cache the TOML alias registry."""
    global _lookups_cache
    if _lookups_cache is not None and path is None:
        return _lookups_cache
    p = path or _LOOKUPS_PATH
    with open(p, "rb") as f:
        data = tomllib.load(f)
    if path is None:
        _lookups_cache = data
    return data


class NWPSource:
    """Fetch NWP model data via Herbie using canonical aliases from lookups.toml.

    Usage::

        src = NWPSource("hrrr")
        ds = src.fetch(
            init_time="2025-02-22 16Z",
            forecast_hours=range(0, 13),
            variables=["temp_2m", "wind_u_10m", "wind_v_10m", "mslp"],
            region="uinta_basin",
        )
    """

    def __init__(self, model: str, *, member: str | None = None,
                 product: str | None = None):
        self._lu = load_lookups()
        if model not in self._lu["models"]:
            raise ValueError(
                f"Unknown model {model!r}. "
                f"Available: {list(self._lu['models'])}"
            )
        self._model_key = model
        self._cfg = self._lu["models"][model]
        self._member = member or self._cfg.get("default_member")
        self._default_product = product or self._cfg["default_product"]
        self._defaults = self._lu.get("defaults", {})

    # ── public API ──────────────────────────────────────────────────────

    @property
    def model(self) -> str:
        """The ``lookups.toml`` model key this source fetches (``"hrrr"``, ``"rrfs"``, ...)."""
        return self._model_key

    @property
    def init_cadence_hours(self) -> int:
        """Hours between the cycles ``latest_init`` steps through."""
        return int(self._cfg["init_cadence_hours"])

    def fetch(
        self,
        init_time: str | datetime.datetime,
        forecast_hours: range | list[int],
        variables: list[str],
        *,
        region: str | None = None,
        bbox: tuple | None = None,
        levels: list[int] | None = None,
        product: str | None = None,
        max_workers: int = 6,
    ) -> xr.Dataset:
        """Fetch model data for canonical aliases over a range of forecast hours.

        Parameters
        ----------
        init_time : str or datetime
            Model initialisation time.  Accepts ``"YYYY-MM-DD HHZ"`` or a
            tz-naive UTC datetime.
        forecast_hours : range or list[int]
            Forecast hours to download (e.g. ``range(0, 13)``).
        variables : list[str]
            Canonical alias names from ``lookups.toml`` (e.g.
            ``["temp_2m", "wind_u_10m", "mslp"]``).  Derived aliases like
            ``wind_speed_10m`` are *not* fetched here — add them post-hoc
            with ``add_wind_fields(ds)``.
        region : str, optional
            Named region from ``lookups.toml`` (e.g. ``"uinta_basin"``).
        bbox : tuple, optional
            Explicit ``(sw_lat, sw_lon, ne_lat, ne_lon)`` bounding box.
        levels : list[int], optional
            Pressure levels for ``_pl`` aliases (e.g. ``[850, 700, 500]``).
        product : str, optional
            Override the model's default Herbie product.
        max_workers : int
            Concurrent download threads (default 6).

        Returns
        -------
        xr.Dataset
            Gridded dataset with dims ``(time, y, x)`` and variables
            renamed to their canonical ``output_var`` names.  The ``time``
            coordinate holds valid times: init + fxx, or for a ``subhourly``
            product (``subh``) each message's own valid time, so f00-f02 come
            back as 0, 15, 30, ..., 120 min.  Wind components are
            left as the GRIB has them (grid-relative for HRRR/RRFS); the
            grid the messages declare is copied to ``ds.attrs`` (``grid_*``)
            so ``derived.rotate_winds_to_earth(ds, u, v)`` can turn them.

            A message that still fails after ``download_retries`` attempts is
            logged and left out, whatever ``max_workers`` is: that variable is
            NaN at that hour, a variable that failed at every hour is absent,
            and an hour where nothing arrived is missing from ``time`` -- so
            read the hours back from ``time``, not from ``forecast_hours``.
            ``RuntimeError`` only when nothing arrived at all.

            Every variable and hour must share one grid. GEFS ``_pl`` aliases read
            the 0.5 deg ``atmos.5`` file and surface ones the 0.25 deg
            ``atmos.25``, and GEFS hours above f240 switch to ``atmos.5``: a fetch
            that mixes them raises ``ValueError`` naming the products -- fetch
            them in separate calls (or pass ``product=``).
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        # Herbie's index GETs and HEADs pass no timeout; one dead S3 socket used to
        # hang a run for days (see _http).
        ensure_request_timeouts()

        init_dt = _parse_init_time(init_time)
        aliases = self._lu["aliases"]
        sw, ne = self._resolve_bbox(region, bbox)
        var_groups = self._group_by_product(variables, aliases, product)
        crop_method = self._cfg.get("crop_method", "lonlat_after_aux")

        # Build flat work list: (fxx, alias_name, search_str, output_var, product)
        retries = self._defaults.get("download_retries", 2)
        work_items = []
        for fxx in (int(f) for f in forecast_hours):
            fxx_product = self._resolve_product_for_fxx(
                product or self._default_product, fxx
            )
            for prod_key, var_list in var_groups.items():
                actual_product = prod_key if prod_key else fxx_product
                for alias_name, search_str, output_var in var_list:
                    alias_cfg = aliases[alias_name]
                    if "derived_from" in alias_cfg or self._absent_at(alias_cfg, fxx):
                        continue
                    search_str = self._search_for(alias_cfg, actual_product, search_str)
                    for search, level_label in self._expand_search(
                        search_str, levels, alias_cfg
                    ):
                        out_name = (
                            output_var if level_label is None
                            else f"{output_var}_{level_label}"
                        )
                        work_items.append(
                            (fxx, search, actual_product, out_name, retries)
                        )

        # Grid definitions seen across the messages (the merges below drop attrs).
        grids: set[WindGrid | None] = set()

        def _do_fetch(item):
            fxx, search, prod, out_name, ret = item
            ds = self._herbie_fetch(init_dt, fxx, search, prod, ret)
            if isinstance(ds, list):
                # cfgrib could not stack the matches into one array (e.g. instantaneous
                # and averaged twins of one field): the search is too loose.
                raise ValueError(
                    f"{search!r} matched {len(ds)} groups of messages in {prod} that "
                    f"cannot be stacked; pin it to one message per valid time "
                    f"(search_by_product in lookups.toml)"
                )
            if ds is not None and self._is_subhourly(prod):
                ds = steps_to_time(ds)
            if ds is not None:
                data_vars = list(ds.data_vars)
                if data_vars:
                    grids.add(WindGrid.from_grib_attrs(ds[data_vars[0]].attrs))
                    ds = ds.rename({data_vars[0]: out_name})
                keep = {"time", "latitude", "longitude", "y", "x"}
                drop = [n for n in ds.coords if n not in keep and n not in ds.dims]
                if drop:
                    ds = ds.drop_vars(drop, errors="ignore")
            return fxx, out_name, ds

        # Submit all (hour × variable) pairs to a flat thread pool
        raw_results: dict[tuple[int, str], xr.Dataset] = {}
        fxx_set: set[int] = set()

        def _record(item, run):
            # One rule for serial and parallel: a message that still fails after its
            # retries is logged and left out; it does not take the whole fetch down.
            try:
                fxx, out_name, ds = run()
            except Exception as exc:
                logger.warning("Fetch failed f%03d %s: %s", item[0], item[3], exc)
                return
            if ds is not None:
                raw_results[(fxx, out_name)] = ds
                fxx_set.add(fxx)

        if max_workers <= 1 or len(work_items) <= 1:
            for item in work_items:
                _record(item, lambda item=item: _do_fetch(item))
        else:
            workers = min(max_workers, len(work_items))
            logger.info(
                "Parallel fetch: %d tasks (%d hours × %d vars) with %d workers",
                len(work_items),
                len(set(i[0] for i in work_items)),
                len(set(i[3] for i in work_items)),
                workers,
            )
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(_do_fetch, item): item for item in work_items}
                for future in as_completed(futures):
                    _record(futures[future], future.result)

        # Group by fxx, merge, normalize, crop. join="exact": fields from files on
        # different grids (GEFS atmos.25 is 0.25 deg, atmos.5 0.5 deg) must not be
        # outer-joined onto a union grid -- that leaves the coarse field NaN on most
        # points, and a nearest-point read of it NaN with no error.
        item_product = {(i[0], i[3]): i[2] for i in work_items}
        results: dict[int, xr.Dataset] = {}
        for fxx in sorted(fxx_set):
            hour_ds = {k[1]: v for k, v in raw_results.items() if k[0] == fxx}
            if not hour_ds:
                continue
            try:
                ds_hour = xr.merge(
                    list(hour_ds.values()), combine_attrs="drop", compat="override",
                    join="exact",
                )
            except ValueError as exc:
                by_product: dict[str, list[str]] = {}
                for name in sorted(hour_ds):
                    by_product.setdefault(item_product[(fxx, name)], []).append(name)
                raise ValueError(
                    f"{self._model_key} f{fxx:03d}: these variables come from files on "
                    f"different grids, {by_product}; fetch each product in its own "
                    f"call ({exc})"
                ) from exc
            ds_hour = normalize_coords(ds_hour, init_dt, fxx)
            if sw is not None and ne is not None:
                ds_hour = crop_to_bbox(ds_hour, sw, ne, crop_method)
            results[fxx] = ds_hour

        hour_slices = [results[fxx] for fxx in sorted(results)]
        if not hour_slices:
            raise RuntimeError(
                f"No data returned for {self._model_key} init={init_dt} "
                f"hours={list(forecast_hours)} vars={variables}"
            )
        try:
            out = xr.concat(hour_slices, dim="time", combine_attrs="drop", join="exact")
        except ValueError as exc:
            by_hour = {fxx: sorted({p for (f, _), p in item_product.items() if f == fxx})
                       for fxx in sorted(results)}
            raise ValueError(
                f"{self._model_key}: forecast hours come on different grids, {by_hour}; "
                f"split the fetch at the product breakpoint or pass product= ({exc})"
            ) from exc
        # One grid for the whole fetch, or none: a fetch that mixed grids, or whose
        # messages did not say, leaves the attrs off so a later rotation refuses.
        if len(grids) == 1 and None not in grids:
            out.attrs.update(next(iter(grids)).to_attrs())
        elif grids:
            logger.warning(
                "%s fetch did not yield one grid definition (%s); winds cannot be "
                "rotated to earth-relative without an explicit grid",
                self._model_key, grids,
            )
        return out

    def extract_at_waypoints(
        self,
        ds: xr.Dataset,
        *,
        group: str | None = None,
        waypoints: list[str] | None = None,
    ) -> pl.DataFrame:
        """Extract time series at named waypoints from a gridded dataset.

        Returns a Polars DataFrame with columns: waypoint, valid_time, plus
        one column per data variable in the dataset.
        """
        wp_names = self._resolve_waypoints(group, waypoints)
        all_wps = self._lu["waypoints"]
        method = self._cfg.get("nearest_point_method", "kdtree_2d")

        rows = []
        for wp_name in wp_names:
            wp = all_wps[wp_name]
            pt = nearest_point_value(ds, wp["lat"], wp["lon"], method=method)
            for t_idx in range(pt.sizes.get("time", 1)):
                row = {"waypoint": wp_name}
                if "time" in pt.dims:
                    # .item() on datetime64[ns] is an int, not a datetime: pin to us.
                    row["valid_time"] = pt.time.values[t_idx].astype("datetime64[us]").item()
                    pt_t = pt.isel(time=t_idx)
                else:
                    pt_t = pt
                for var_name in pt_t.data_vars:
                    val = pt_t[var_name].values
                    row[var_name] = float(val) if np.isfinite(val) else None
                rows.append(row)
        return pl.DataFrame(rows)

    def latest_init(
        self,
        now: datetime.datetime | None = None,
        *,
        max_fxx: int | None = None,
        product: str | None = None,
    ) -> datetime.datetime:
        """Find the most recent init time likely to have data available.

        Without ``max_fxx`` this is a fixed rule that needs no network:
        ``now - availability_lag_hours`` (2 h unless ``lookups.toml`` says otherwise),
        floored to the model's cycle.

        With ``max_fxx``, ask the archive instead. Walk back from the newest cycle and
        return the first init whose ``max_fxx`` file (in ``product``, default the
        model's) is published, stopping at the fixed rule's answer, which comes back
        unprobed when nothing newer is up. HRRR ``wrfsfcf18`` and ``wrfsubhf18``
        reach S3 84-87 min after init (73 at 00/06/12/18Z, 117 at worst over
        20-21 Nov 2026), so at :50 this finds the run that began 1 h 50 min earlier
        where the fixed rule gives 2 h 50 min.

        A ``max_fxx`` past the model's ``default_max_fxx`` exists only on the long
        runs (``extended_init_hours``: 00/06/12/18Z for HRRR, to f48), so only those
        are candidates, and here the fixed rule's run is probed too: its lag was
        measured on f18, and HRRR's f48 lands 105-117 min after init (2026-12-04),
        close to the 2 h it allows. When that one is not up either, the long run
        before it comes back unprobed.
        """
        now = now or datetime.datetime.now(datetime.timezone.utc)
        cadence = self._cfg["init_cadence_hours"]
        # hours after init before the default-length run is on the server
        lag_hours = self._cfg.get("availability_lag_hours", 2)
        fixed = _floor_to_cycle(now - datetime.timedelta(hours=lag_hours), cadence)
        if max_fxx is None:
            return fixed
        step = datetime.timedelta(hours=cadence)
        candidate = _floor_to_cycle(now, cadence)
        long_hours = set(self._cfg.get("extended_init_hours", ()))
        if long_hours and max_fxx > self._cfg.get("default_max_fxx", max_fxx):
            longest = self._cfg.get("extended_max_fxx", max_fxx)
            if max_fxx > longest:
                raise ValueError(
                    f"{self._model_key} has no f{int(max_fxx):03d}: its long runs end at f{longest:03d}"
                )
            floor = fixed
            while floor.hour not in long_hours:
                floor -= step
            while candidate >= floor:
                if candidate.hour in long_hours and \
                        self._is_published(candidate, int(max_fxx), product):
                    return candidate
                candidate -= step
            floor -= step
            while floor.hour not in long_hours:
                floor -= step
            return floor
        while candidate > fixed:
            if self._is_published(candidate, int(max_fxx), product):
                return candidate
            candidate -= step
        return fixed

    def is_published(self, init: datetime.datetime, fxx: int,
                     product: str | None = None) -> bool:
        """True when the ``fxx`` file of this init (this source's member) is on AWS.

        For a caller that must not start on the run ``latest_init`` hands back
        unprobed: its fixed rule assumes ``availability_lag_hours``, and a GEFS
        member's last lead lands some 6 h after init.
        """
        return self._is_published(init, fxx, product)

    def _is_published(self, init: datetime.datetime, fxx: int,
                      product: str | None = None) -> bool:
        """True when the ``fxx`` file of this init is on AWS (``probe_priority``).

        A HEAD or two, nothing downloaded. AWS only, on purpose: NOMADS often has a
        run first, and a "yes" from NOMADS would send the fetch's hundred-odd
        byte-range requests there, where heavy users get throttled. When AWS lacks
        the newer run, latest_init falls back to the fixed rule, whose run is on AWS.
        Herbie wants a tz-naive UTC time.
        """
        ensure_request_timeouts()
        kwargs = dict(
            model=self._cfg["herbie_model"],
            product=self._resolve_product_for_fxx(product or self._default_product, fxx),
            fxx=fxx,
            priority=self._defaults.get("probe_priority", ["aws"]),
            verbose=False,
        )
        if self._member is not None:
            kwargs["member"] = self._member
        naive = init.astimezone(datetime.timezone.utc).replace(tzinfo=None) \
            if init.tzinfo else init
        try:
            H = Herbie(naive, **kwargs)
        except Exception as exc:  # Herbie raises on some missing-file paths
            logger.info("%s %s f%03d not published: %s", self._model_key,
                        naive.strftime("%Y-%m-%d %HZ"), fxx, exc)
            return False
        return bool(getattr(H, "grib", None))

    # ── internal helpers ────────────────────────────────────────────────

    def _search_for(self, alias_cfg: dict, product: str, default: str) -> str:
        """The alias's search for this product: ``search_by_product.<model>.<product>``
        when the registry gives one (a product whose messages need a tighter pattern),
        else the model's ``search``."""
        by_product = alias_cfg.get("search_by_product", {}).get(self._model_key, {})
        return by_product.get(product, default)

    def _is_subhourly(self, product: str) -> bool:
        """True for a product whose files hold several valid times each (``subh``)."""
        return bool(self._cfg.get("products", {}).get(product, {}).get("subhourly", False))

    def _absent_at(self, alias_cfg: dict, fxx: int) -> bool:
        """True when this model's GRIB has no message for the alias at ``fxx``.

        Accumulations and hourly maxima have no window at the analysis hour on some
        models (``absent_at_f00`` in ``lookups.toml``). Skipping the fetch leaves the
        variable NaN at f00 -- the same result as before, without a search that cannot
        match being retried and logged as a failure.
        """
        return fxx == 0 and self._model_key in alias_cfg.get("absent_at_f00", ())

    def _herbie_fetch(self, init_dt, fxx, search_str, product, retries):
        """Single Herbie fetch with cache validation, file-level locking, and retry.

        A per-GRIB-file lock (via fasteners) prevents concurrent threads/processes
        from corrupting the cache when multiple workers download the same file.
        The lock key is (model, init, fxx, product, member) — different search
        strings hitting the same GRIB file serialize, but different files download
        freely in parallel.
        """
        import tempfile
        import fasteners

        lock_dir = os.environ.get("BRC_TOOLS_LOCK_DIR") or tempfile.gettempdir()
        member_str = self._member or "det"
        lock_name = (
            f"herbie_{self._cfg['herbie_model']}_{init_dt:%Y%m%d_%H}_"
            f"f{fxx:03d}_{product}_{member_str}.lock"
        )
        lock = fasteners.InterProcessLock(os.path.join(lock_dir, lock_name))

        for attempt in range(retries):
            try:
                herbie_kwargs = dict(
                    model=self._cfg["herbie_model"],
                    product=product,
                    fxx=fxx,
                )
                if self._member is not None:
                    herbie_kwargs["member"] = self._member
                cache_dir = self._cache_dir()
                if cache_dir is not None:
                    herbie_kwargs["save_dir"] = cache_dir

                with lock:
                    H = Herbie(init_dt, **herbie_kwargs)
                    grib_path = getattr(H, "grib", None)
                    if grib_path and not validate_cached_grib(grib_path):
                        purge_cached_files(H)
                    ds = H.xarray(search_str, remove_grib=True)

                return ds
            except Exception as exc:
                logger.warning(
                    "Herbie fetch failed (attempt %d/%d) %s f%03d %r: %s",
                    attempt + 1, retries, self._model_key, fxx, search_str, exc,
                )
                if attempt < retries - 1:
                    with lock:
                        try:
                            purge_cached_files(H)
                        except Exception:
                            pass
                    time.sleep(self._defaults.get("download_backoff_secs", 0) * (attempt + 1))
                    continue
                if self._defaults.get("return_nans_on_failure", False):
                    return None
                raise
        return None

    def _expand_search(self, search_template, levels, alias_cfg):
        """Expand a {level} placeholder into multiple concrete search strings."""
        if "{level}" not in search_template:
            return [(search_template, None)]
        use_levels = levels or alias_cfg.get("default_levels", [])
        if not use_levels:
            raise ValueError(
                f"Alias requires levels= but none provided and no default_levels set"
            )
        return [(search_template.format(level=lv), str(lv)) for lv in use_levels]

    def _group_by_product(self, variables, aliases, override_product):
        """Group requested variables by the product they need."""
        groups = {}  # product_key -> [(alias_name, search_str, output_var)]
        for var_name in variables:
            if var_name not in aliases:
                raise ValueError(
                    f"Unknown alias {var_name!r}. Check lookups.toml."
                )
            alias = aliases[var_name]
            # Derived variables (wind_speed_10m, wind_dir_10m) don't need fetching
            if "derived_from" in alias:
                continue
            search_table = alias.get("search", {})
            if self._model_key not in search_table:
                logger.info(
                    "Alias %r not available for model %s; skipping",
                    var_name, self._model_key,
                )
                continue
            search_str = search_table[self._model_key]
            output_var = alias["output_var"]
            # Determine product for this alias
            products_table = alias.get("products", {})
            prod_key = products_table.get(self._model_key)
            if override_product:
                prod_key = override_product
            groups.setdefault(prod_key, []).append((var_name, search_str, output_var))
        return groups

    def _resolve_bbox(self, region, bbox):
        if bbox is not None:
            return bbox[:2], bbox[2:]
        if region is not None:
            r = self._lu["regions"][region]
            return tuple(r["sw"]), tuple(r["ne"])
        return None, None

    def _resolve_waypoints(self, group, waypoints):
        if waypoints is not None:
            return waypoints
        if group is not None:
            return self._lu["waypoint_groups"][group]
        raise ValueError("Provide either group= or waypoints=")

    def _resolve_product_for_fxx(self, base_product, fxx):
        """Handle model-specific product breakpoints (e.g., GEFS atmos.5 above fxx 240)."""
        breakpoints = self._cfg.get("product_breakpoints", [])
        for bp in breakpoints:
            if fxx > bp.get("above_fxx", float("inf")):
                return bp["fallback_product"]
        return base_product

    def _cache_dir(self):
        import os
        env_var = self._defaults.get("cache_dir_env_var", "BRC_TOOLS_HERBIE_CACHE")
        return os.environ.get(env_var) or None


def _floor_to_cycle(t: datetime.datetime, cadence_hours: int) -> datetime.datetime:
    """``t`` rounded down to the model's last cycle of the day at or before it."""
    hour = (t.hour // cadence_hours) * cadence_hours
    return t.replace(hour=hour, minute=0, second=0, microsecond=0)


def _parse_init_time(init_time) -> datetime.datetime:
    """Parse init_time from string or datetime.

    Returns a tz-naive datetime (Herbie assumes UTC internally and
    rejects tz-aware objects in its validation).
    """
    if isinstance(init_time, datetime.datetime):
        return init_time.replace(tzinfo=None)
    s = str(init_time).strip()
    # Strip timezone indicators — we always mean UTC
    for tz_str in ("Z", "z", " UTC", " utc"):
        s = s.replace(tz_str, "")
    s = s.strip()
    for fmt in (
        "%Y-%m-%d %H",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y%m%d%H",
        "%Y%m%d %H",
    ):
        try:
            return datetime.datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise ValueError(f"Cannot parse init_time: {init_time!r}")
