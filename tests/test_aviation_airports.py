"""The four BasinWX airports in ``lookups.toml`` (FAA NASR, cycle 2026-11-26). No network.

Runway headings are true and drive the cross/headwind math; designators are the published
names. Neither is derived from the other: ``floor(true / 10)`` would name Roosevelt's
runway "08/26" and Duchesne's paved one "18/36".
"""

from __future__ import annotations

import re

import pytest

from brc_tools.nwp.source import load_lookups

AIRPORTS = load_lookups()["airports"]
#: Field elevation in feet as NASR publishes it.
NASR_ELEVATION_FT = {"KVEL": 5274.2, "K74V": 5176.1, "K4V0": 5278.0, "KU69": 5830.9}
DESIGNATOR = re.compile(r"^(0[1-9]|[12][0-9]|3[0-6])$")


def test_the_four_airports_are_there():
    assert set(NASR_ELEVATION_FT) <= set(AIRPORTS)


@pytest.mark.parametrize("airport", list(NASR_ELEVATION_FT))
class TestAirportBlock:
    def test_keys(self, airport):
        cfg = AIRPORTS[airport]
        for key in ("name", "faa_id", "lat", "lon", "elevation_m",
                    "runway_headings_deg", "runway_designators"):
            assert key in cfg, f"{airport} lacks {key}"
        assert airport == "K" + cfg["faa_id"]

    def test_runway_ends_pair_up(self, airport):
        headings = AIRPORTS[airport]["runway_headings_deg"]
        designators = AIRPORTS[airport]["runway_designators"]
        assert len(designators) == len(headings)
        assert len(headings) % 2 == 0
        for h in headings:
            # North is written 360 (the website keys it _360); 0 is refused.
            assert isinstance(h, int) and 1 <= h <= 360, f"{airport}: heading {h!r}"
        for k in range(0, len(headings), 2):
            assert (headings[k + 1] - headings[k]) % 360 == 180

    def test_designators_are_published_names_near_their_heading(self, airport):
        cfg = AIRPORTS[airport]
        for d, h in zip(cfg["runway_designators"], cfg["runway_headings_deg"]):
            assert isinstance(d, str) and DESIGNATOR.match(d), f"{airport}: designator {d!r}"
            # Magnetic variation (about 10 E here) and rounding keep a name within 20 deg.
            assert abs((10 * int(d) - h + 180) % 360 - 180) <= 20, f"{airport}: {d} vs {h}"

    def test_elevation_is_the_nasr_feet(self, airport):
        metres = NASR_ELEVATION_FT[airport] * 0.3048
        assert AIRPORTS[airport]["elevation_m"] == pytest.approx(metres, abs=0.1)


@pytest.mark.parametrize("airport", ["K74V", "KU69"])
def test_designators_are_not_the_heading_floored(airport):
    """The trap: 83 deg true is Rwy 07 and 180 deg true is Rwy 17, not 08 and 18."""
    cfg = AIRPORTS[airport]
    derived = [f"{h // 10:02d}" for h in cfg["runway_headings_deg"]]
    assert cfg["runway_designators"] != derived
