"""NBM station bulletins (NBH, NBS) cut by column. No network.

The fixtures are the four airports' blocks of the real 2026-12-08 18Z bulletins
(``blend.20261208/18/text/blend_nbhtx.t18z`` and ``blend_nbstx.t18z``), unchanged; every
number below was read off them.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from pathlib import Path

import pytest

from brc_tools.nwp.nbm_text import (
    Block,
    chance_cell,
    iter_station_blocks,
    parse_nbh,
    parse_nbs,
    row_cells,
)

FIXTURES = Path(__file__).parent / "fixtures" / "nbm"
AIRPORTS = ("KVEL", "K74V", "K4V0", "KU69")
INIT = dt.datetime(2026, 12, 8, 18, tzinfo=dt.timezone.utc)


def _blocks(kind: str, wanted=AIRPORTS) -> dict[str, Block]:
    name = {"NBH": "blend_nbhtx.t18z.four", "NBS": "blend_nbstx.t18z.four"}[kind]
    with (FIXTURES / name).open() as lines:
        return {b.station: b for b in iter_station_blocks(lines, wanted)}


@pytest.mark.parametrize("kind", ["NBH", "NBS"])
def test_four_blocks_of_the_18z_run(kind):
    blocks = _blocks(kind)
    assert set(blocks) == set(AIRPORTS)
    # the file's own order (not sorted by our list)
    assert list(blocks) == ["K4V0", "K74V", "KU69", "KVEL"]
    assert {b.kind for b in blocks.values()} == {kind}
    assert {b.init for b in blocks.values()} == {INIT}


def test_only_wanted_stations_are_kept_and_the_preamble_is_skipped():
    lines = ["1", "", " 086092 NBM  NBH GUIDANCE    12/08/2026  1800 UTC", " UTC  19 20",
             " MVC   1  2", " KVEL   NBM  NBH GUIDANCE    12/08/2026  1800 UTC", " UTC  19 20",
             " MVC   3  4"]
    assert [b.station for b in iter_station_blocks(lines, ["KVEL"])] == ["KVEL"]
    # a numeric station id is a station like any other; bytes lines are read too
    everything = list(iter_station_blocks([line.encode() for line in lines]))
    assert [b.station for b in everything] == ["086092", "KVEL"]
    assert parse_nbh(everything[0])["chance_pct"] == {"cig_mvfr": [1, 2]}


def test_kvel_hourly():
    hourly = parse_nbh(_blocks("NBH")["KVEL"])
    times = hourly["valid_times"]
    assert len(times) == 25
    assert times[0] == "2026-12-08T19:00:00Z"
    assert times[5] == "2026-12-09T00:00:00Z"  # the date rolls at the column printed 00
    assert times[-1] == "2026-12-09T19:00:00Z"
    chance = hourly["chance_pct"]
    assert set(chance) == {"cig_mvfr", "cig_ifr", "cig_lifr", "vis_mvfr", "vis_ifr", "vis_lifr"}
    assert all(len(values) == 25 for values in chance.values())
    assert chance["cig_mvfr"][:3] == [58, 37, 13]
    assert chance["cig_ifr"][0] == 5
    assert chance["vis_lifr"][19:22] == [1, 2, 2]


def test_rangely_hourly():
    chance = parse_nbh(_blocks("NBH")["K4V0"])["chance_pct"]
    assert chance["cig_mvfr"][0] == 20
    assert chance["vis_mvfr"][20:23] == [4, 5, 5]


def test_kvel_three_hourly_after_the_hourly_leads():
    three = parse_nbs(_blocks("NBS")["KVEL"], after_fhr=25)
    times = three["valid_times"]
    assert len(times) == 16
    assert times[0] == "2026-12-09T21:00:00Z"   # FHR 27
    assert times[-1] == "2026-12-11T18:00:00Z"  # FHR 72
    chance = three["chance_pct"]
    assert set(chance) == {"cig_ifr", "vis_ifr"}  # all NBS gives
    assert (chance["cig_ifr"][0], chance["cig_ifr"][-1]) == (7, 2)
    assert (chance["vis_ifr"][0], chance["vis_ifr"][-1]) == (0, 2)


def test_three_hourly_alone_keeps_every_lead():
    three = parse_nbs(_blocks("NBS")["KVEL"])  # no NBH block for the airport
    assert len(three["valid_times"]) == 23
    assert three["valid_times"][0] == "2026-12-09T00:00:00Z"  # FHR 06


def test_values_that_run_together_are_cut_by_column():
    # Station 41001 of the same 18Z NBH file: nine "-99" with no space between them.
    line = " MVC   6  4  3  3  3  2  2  3  6  9 16 13 12 13 12 11  9-99-99-99-99-99-99-99-99"
    values = [chance_cell(cell) for cell in row_cells(line, 25)]
    assert values == [6, 4, 3, 3, 3, 2, 2, 3, 6, 9, 16, 13, 12, 13, 12, 11, 9] + [None] * 8
    assert len(line.split()) != 26  # what splitting on whitespace would have got wrong


@pytest.mark.parametrize("cell, want", [("  0", 0), ("100", 100), (" 58", 58), ("-99", None),
                                         ("-88", None), ("   ", None), ("", None), ("101", None),
                                         (" xx", None)])
def test_chance_cell(cell, want):
    assert chance_cell(cell) == want


def test_a_short_row_is_null_where_it_stops():
    block = _blocks("NBH")["KVEL"]
    short = dataclasses.replace(block, rows={**block.rows, "MVC": block.rows["MVC"][:5 + 3 * 20]})
    assert parse_nbh(short)["chance_pct"]["cig_mvfr"][18:] == [5, 5] + [None] * 5


def test_a_missing_row_leaves_its_key_out():
    block = _blocks("NBH")["KVEL"]
    rows = {name: line for name, line in block.rows.items() if name != "LIV"}
    chance = parse_nbh(dataclasses.replace(block, rows=rows))["chance_pct"]
    assert "vis_lifr" not in chance and "vis_ifr" in chance


def test_an_hour_row_that_disagrees_drops_the_block():
    """NBH prints hours only: when one is not init + lead, no date is guessed."""
    block = _blocks("NBH")["KVEL"]
    utc = block.rows["UTC"]
    assert utc[5:8] == " 19"
    altered = dataclasses.replace(block, rows={**block.rows, "UTC": utc[:5] + " 20" + utc[8:]})
    assert parse_nbh(altered) is None

    nbs = _blocks("NBS")["KVEL"]
    utc = nbs.rows["UTC"]
    altered = dataclasses.replace(nbs, rows={**nbs.rows, "UTC": utc[:5] + " 01" + utc[8:]})
    assert parse_nbs(altered, after_fhr=25) is None
    no_fhr = {name: line for name, line in nbs.rows.items() if name != "FHR"}
    assert parse_nbs(dataclasses.replace(nbs, rows=no_fhr)) is None
