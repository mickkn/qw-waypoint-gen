"""
:File:      tests/test_integration.py

:Details:   End-to-end generation tests against real Quake BSP maps. Skipped
            automatically when the maps are not present on this machine.

:Date:      2026-11-07
:Author:    Mick K
"""

from __future__ import annotations

from pathlib import Path

import pytest

from qw_waypoint_gen.exporters.frogbot_qc import render_frogbot_qc
from qw_waypoint_gen.exporters.ktx_bot import render_ktx_bot
from qw_waypoint_gen.generator import GenerationSettings, generate_waypoints
from qw_waypoint_gen.nav.connectivity import find_trap_links, largest_region
from qw_waypoint_gen.nav.markers import static_solid_models
from qw_waypoint_gen.parsers.bsp_parser import QuakeBsp
from qw_waypoint_gen.sim.bot_run import BotRunSimulator
from qw_waypoint_gen.sim.flight import FlightSimulator
from qw_waypoint_gen.sim.hull_trace import HULL_POINT, CompositeTracer, HullTracer
from qw_waypoint_gen.sim.movement import MovementSimulator
from qw_waypoint_gen.validation.checks import validate

_SERVER_DIR = Path(__file__).resolve().parents[2] / "mvdsv-ktx-docker-main"
_MAPS_DIR = _SERVER_DIR / "data/media/maps"
# Hand-made route files shipped with KTX 1.47.
_KTX_BOTS_DIR = _SERVER_DIR / "server/files/ktx/bots/handmade"

# Reference entity marker counts derived from the hand-made waypoint files in
# DrLex0/quake-frogbots (custom_marker_start - 1).
_REFERENCE_ENTITY_COUNTS = {
    "ztndm3": 51,
    "aerowalk": 49,
}


def _map_available(name: str) -> bool:
    """Return True if the given BSP exists locally."""
    return (_MAPS_DIR / f"{name}.bsp").exists()


@pytest.mark.parametrize("map_name", ["ztndm3", "aerowalk"])
def test_generation_matches_reference_entity_count(map_name: str) -> None:
    if not _map_available(map_name):
        pytest.skip(f"{map_name}.bsp not available")
    result = generate_waypoints(_MAPS_DIR / f"{map_name}.bsp")

    entity_count = sum(1 for m in result.markers if not m.is_custom)
    assert _REFERENCE_ENTITY_COUNTS[map_name] == entity_count

    assert not validate(result.markers)

    routable = sum(1 for m in result.markers if m.paths)
    assert routable >= len(result.markers) * 0.9

    text = render_frogbot_qc(result.map_name, result.markers)
    assert f"custom_marker_start={entity_count + 1};" in text
    assert "LSQ();" in text


def test_teleporters_get_one_way_paths() -> None:
    if not _map_available("ztndm3"):
        pytest.skip("ztndm3.bsp not available")
    result = generate_waypoints(_MAPS_DIR / "ztndm3.bsp")

    by_index = {m.index: m for m in result.markers}
    triggers = [m for m in result.markers if "trigger_teleport" == m.classname]
    assert triggers
    for trigger in triggers:
        assert 1 == len(trigger.paths)
        destination = by_index[trigger.paths[0]]
        assert "info_teleport_destination" == destination.classname


def _ktx_reference_entity_count(bot_text: str) -> int:
    """Derive KTX's runtime entity marker count from a hand-made .bot file."""
    creates = 0
    highest = 0
    for line in bot_text.splitlines():
        tokens = line.split()
        if not tokens:
            continue
        if "CreateMarker" == tokens[0]:
            creates += 1
        elif tokens[0] in ("SetZone", "SetGoal", "SetMarkerFlag"):
            highest = max(highest, int(tokens[1]))
        elif "SetMarkerPath" == tokens[0]:
            highest = max(highest, int(tokens[1]), int(tokens[3]))
    return highest - creates


@pytest.mark.parametrize("map_name", ["aerowalk", "ztndm3", "schloss", "cmt4"])
def test_ktx_bot_matches_reference_numbering(map_name: str) -> None:
    reference = _KTX_BOTS_DIR / f"{map_name}.bot"
    if not _map_available(map_name) or not reference.exists():
        pytest.skip(f"{map_name}.bsp or reference .bot not available")
    result = generate_waypoints(_MAPS_DIR / f"{map_name}.bsp")

    entity_count = sum(1 for m in result.markers if not m.is_custom)
    assert _ktx_reference_entity_count(reference.read_text(errors="replace")) == entity_count
    assert len(result.markers) <= 300
    assert not validate(result.markers)

    text = render_ktx_bot(result.map_name, result.markers)
    creates = sum(1 for ln in text.splitlines() if ln.startswith("CreateMarker "))
    assert len(result.markers) - entity_count == creates


@pytest.mark.parametrize("map_name", ["cmt2", "cmt4", "ctf2m8", "q1q3ospdm5", "ztndm4"])
def test_no_path_leads_into_a_dead_end(map_name: str) -> None:
    if not _map_available(map_name):
        pytest.skip(f"{map_name}.bsp not available")
    result = generate_waypoints(_MAPS_DIR / f"{map_name}.bsp")
    assert not find_trap_links((m.index, dst) for m in result.markers for dst in m.paths)
    assert not validate(result.markers)


@pytest.mark.parametrize("center_markers", [False, True])
def test_q1q3monsoon_mega_is_connected_via_ledge(center_markers: bool) -> None:
    if not _map_available("q1q3monsoon"):
        pytest.skip("q1q3monsoon.bsp not available")
    result = generate_waypoints(_MAPS_DIR / "q1q3monsoon.bsp", GenerationSettings(center_markers=center_markers))
    mega = next(
        m for m in result.markers
        if m.classname == "item_health" and m.entity is not None and m.entity.properties.get("spawnflags") == "2"
    )
    core = largest_region((marker.index, dst) for marker in result.markers for dst in marker.paths)
    assert mega.index in core
    assert any(
        m.is_custom and m.index in core and m.nav_pos is not None
        and 0 < m.nav_pos.x < 352 and abs(m.nav_pos.y - 124) < 1 and abs(m.nav_pos.z - 312) < 1
        for m in result.markers
    )
    bsp = QuakeBsp.load(_MAPS_DIR / "q1q3monsoon.bsp")
    tracer = CompositeTracer.for_player(bsp, static_solid_models(bsp))
    movement = MovementSimulator(tracer, HullTracer.for_world_hull(bsp, HULL_POINT))
    bot = BotRunSimulator(movement, FlightSimulator(tracer, movement))
    assert mega.nav_pos is not None and mega.entity is not None and mega.entity.origin is not None
    origin = mega.entity.origin
    approaches = [
        m for m in result.markers
        if mega.index in m.paths and m.index in core and m.nav_pos is not None
        and 0 < m.nav_pos.x < 352 and abs(m.nav_pos.y - 124) < 1 and abs(m.nav_pos.z - 312) < 1
    ]
    assert approaches
    # KTX's expanded marker trigger is larger than its actual item pickup box.
    picked_up = False
    for approach in approaches:
        position = approach.nav_pos
        assert position is not None
        for _ in range(30):
            if (
                origin.x - 17 <= position.x <= origin.x + 79
                and origin.y - 17 <= position.y <= origin.y + 79
                and abs(position.z - mega.nav_pos.z) < 32
            ):
                picked_up = True
                break
            next_pos = bot._run(position, mega.nav_pos)
            if next_pos is None:
                next_pos = bot._jump_across(position, mega.nav_pos)
            if next_pos is None:
                break
            position = next_pos
    assert picked_up
    assert mega.goal > 0
    assert not validate(result.markers)
