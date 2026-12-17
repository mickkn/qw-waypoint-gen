"""
:File:      tests/test_jump_pads.py

:Details:   Tests for connecting trigger_push jump pads.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

from pathlib import Path

import pytest

from qw_waypoint_gen.generator import GenerationResult, generate_waypoints
from qw_waypoint_gen.nav.connectivity import largest_region
from qw_waypoint_gen.nav.edges import D_JUMP_LEDGE
from qw_waypoint_gen.nav.markers import Marker

_SERVERS_DIR = Path(__file__).resolve().parents[2]
_MAPS_DIRS = (
    _SERVERS_DIR / "mvdsv-ktx-docker-main/data/media/maps",
    _SERVERS_DIR / "quakeworld-ktx-1.47/quakeworld-ktx-1.47/data/id1/maps",
)


def _generate(map_name: str) -> GenerationResult:
    """Generate waypoints for a local map, skipping the test without it."""
    paths = [folder / f"{map_name}.bsp" for folder in _MAPS_DIRS]
    path = next((candidate for candidate in paths if candidate.exists()), None)
    if path is None:
        pytest.skip(f"{map_name}.bsp not available")
    return generate_waypoints(path)


def _used_pads(result: GenerationResult) -> list[tuple[Marker, Marker, Marker]]:
    """Return (pad, air, landing) for every connected pad."""
    by_index = {marker.index: marker for marker in result.markers}
    return [
        (pad, by_index[target], by_index[by_index[target].paths[0]])
        for pad in result.markers
        for target in pad.paths
        if by_index[target].airborne
    ]


@pytest.mark.parametrize("map_name", ["q1q3elder_beta2", "aerowalk", "capit"])
def test_no_path_touches_the_push_trigger_itself(map_name: str) -> None:
    result = _generate(map_name)
    triggers = {marker.index for marker in result.markers if "trigger_push" == marker.classname}
    assert triggers
    assert all(not marker.paths for marker in result.markers if marker.index in triggers)
    assert not any(target in triggers for marker in result.markers for target in marker.paths)


@pytest.mark.parametrize("map_name", ["q1q3elder_beta2", "aerowalk", "capit"])
def test_flight_marker_is_only_entered_from_its_pad_and_leads_to_one_landing(map_name: str) -> None:
    result = _generate(map_name)
    pads = _used_pads(result)
    assert pads
    for pad, air, landing in pads:
        assert [pad.index] == [marker.index for marker in result.markers if air.index in marker.paths]
        assert [landing.index] == air.paths
        assert not landing.on_jump_pad
        assert any(pad.index in marker.paths for marker in result.markers)


def test_elder_yellow_armor_room_is_left_by_its_pad() -> None:
    result = _generate("q1q3elder_beta2")
    armor = next(marker for marker in result.markers if "item_armor2" == marker.classname)
    assert armor.nav_pos is not None
    room_pads = [entry for entry in _used_pads(result) if entry[0].nav_pos.distance_to(armor.nav_pos) < 400.0]
    assert 1 == len(room_pads)
    pad, _, landing = room_pads[0]
    assert pad.index in armor.paths
    assert landing.nav_pos.z > armor.nav_pos.z + 100.0


def test_pad_hanging_above_the_floor_is_jumped_into() -> None:
    result = _generate("capit")
    links = {
        (marker.index, target): marker.path_flags.get(slot, 0)
        for marker in result.markers
        for slot, target in enumerate(marker.paths)
    }
    assert all(links[pad.index, air.index] & D_JUMP_LEDGE for pad, air, _ in _used_pads(result))
    assert largest_region(links)


def test_ospdm5_red_armor_is_reached_on_foot_by_a_gap_jump() -> None:
    result = _generate("q1q3ospdm5")
    armor = next(marker for marker in result.markers if "item_armorInv" == marker.classname)
    links = [(marker.index, target) for marker in result.markers for target in marker.paths]
    assert armor.index in largest_region(links)
    assert not any(marker.rocket_aims for marker in result.markers)


def test_ztndm3_red_armor_is_reached_on_foot_by_a_gap_jump() -> None:
    result = _generate("ztndm3")
    links = [(marker.index, target) for marker in result.markers for target in marker.paths]
    assert 7 in largest_region(links)
