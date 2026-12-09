"""Every REFS alias in lookups.toml must pick exactly one message from the real feed.

The fixtures are index (.idx) files copied unchanged from the operational bucket,
``s3://noaa-rrfs-ops-pds/refs.20261208/12/ensprod/refs.t12z.prob.fNN.conus.grib2.idx``,
at three leads with three member counts (f06: 14, f48: 13, f60: 6). The ``prob`` file
holds seven ceiling and seven visibility thresholds; ``<305`` without its closing colon
also matches ``<3050``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from brc_tools.nwp.source import NWPSource, load_lookups

FIXTURES = Path(__file__).parent / "fixtures" / "refs"
LOOKUPS = load_lookups()
REFS = LOOKUPS["models"]["refs"]
#: lead -> members, as each idx line of that lead says ("prob fcst 0/N")
MEMBERS = {6: 14, 48: 13, 60: 6}
#: alias -> the threshold text its one message must carry
THRESHOLDS = {
    "refs_prob_ceiling_lt_152m": "HGT:cloud ceiling:{fxx} hour fcst:prob <152.4:",
    "refs_prob_ceiling_lt_305m": "HGT:cloud ceiling:{fxx} hour fcst:prob <305:",
    "refs_prob_ceiling_lt_915m": "HGT:cloud ceiling:{fxx} hour fcst:prob <915:",
    "refs_prob_vis_lt_1600m": "VIS:surface:{fxx} hour fcst:prob <1600:",
    "refs_prob_vis_lt_4829m": "VIS:surface:{fxx} hour fcst:prob <4829:",
    "refs_prob_vis_lt_8049m": "VIS:surface:{fxx} hour fcst:prob <8049:",
}


def _search_lines(fxx: int) -> list[str]:
    path = FIXTURES / f"refs.t12z.prob.f{fxx:02d}.conus.grib2.idx"
    return [":" + ":".join(line.rstrip("\n").split(":")[3:]) for line in path.read_text().splitlines()]


def _refs_aliases():
    for name, alias in LOOKUPS["aliases"].items():
        search = alias.get("search", {}).get("refs")
        if search is not None:
            yield name, search


def test_the_six_contract_aliases_are_the_refs_aliases():
    assert {name for name, _ in _refs_aliases()} == set(THRESHOLDS)


@pytest.mark.parametrize("name, search", list(_refs_aliases()))
@pytest.mark.parametrize("fxx", list(MEMBERS))
def test_alias_matches_one_message(name, search, fxx):
    hits = [line for line in _search_lines(fxx) if re.search(search, line)]
    assert len(hits) == 1, f"{name} at f{fxx:02d}: {search!r} matched {hits}"
    assert THRESHOLDS[name].format(fxx=fxx) in hits[0]
    assert hits[0].endswith(f"prob fcst 0/{MEMBERS[fxx]}")


def test_without_the_closing_colon_305_would_match_3050_too():
    loose = r":HGT:cloud ceiling:\d+ hour fcst:prob <305"
    assert len([line for line in _search_lines(6) if re.search(loose, line)]) == 2


@pytest.mark.parametrize("name", list(THRESHOLDS))
def test_alias_shape(name):
    alias = LOOKUPS["aliases"][name]
    assert alias["units"] == "%"
    assert alias["output_var"] == name
    assert set(alias["search"]) == {"refs"}
    assert ("GROUND" in alias["description"]) == ("ceiling" in name)


def test_refs_cycle_settings_match_the_feed():
    assert REFS["herbie_model"] == "refs"
    assert REFS["init_cadence_hours"] == 6
    assert REFS["default_product"] == "prob"
    assert REFS["default_max_fxx"] == 60
    assert set(REFS["products"]) == {"prob"}
    source = NWPSource("refs")
    assert source.init_cadence_hours == 6
    # one product, no breakpoints: every lead reads the prob file
    assert source._resolve_product_for_fxx("prob", 60) == "prob"
