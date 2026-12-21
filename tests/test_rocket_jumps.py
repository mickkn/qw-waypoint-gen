"""
:File:      tests/test_rocket_jumps.py

:Details:   Unit tests for steered flight, rocket jump simulation, the rocket
            jump search, and KTX/Frogbot rocket jump export.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from qw_waypoint_gen.cli import app
from qw_waypoint_gen import generator
from qw_waypoint_gen.exporters.frogbot_qc import render_frogbot_qc
from qw_waypoint_gen.exporters.ktx_bot import render_ktx_bot
from qw_waypoint_gen.generator import GenerationSettings, generate_waypoints
from qw_waypoint_gen.geom.vector import vec3
from qw_waypoint_gen.nav.edges import D_ROCKET_JUMP
from qw_waypoint_gen.nav.demo_rocket_jumps import add_demo_rocket_jumps
from qw_waypoint_gen.nav import demo_rocket_jumps
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.models import Entity
from qw_waypoint_gen.nav.rocket_jumps import add_rocket_jumps
from qw_waypoint_gen.nav.rocket_shortcuts import add_rocket_shortcuts
from qw_waypoint_gen.parsers.bsp_parser import CONTENTS_EMPTY, CONTENTS_SOLID, ClipNode, Plane
from qw_waypoint_gen.sim.flight import FlightSimulator
from qw_waypoint_gen.sim.hull_trace import HullTracer
from qw_waypoint_gen.sim.movement import MovementSimulator
from qw_waypoint_gen.sim.rocket_jump import RocketAim, RocketJumpSimulator

_MAPS_DIR = Path(__file__).resolve().parents[2] / "mvdsv-ktx-docker-main/data/media/maps"


def _ledge_hull(low: float, high: float) -> HullTracer:
    """Build a hull with its floor at `low` for x<0 and at `high` for x>=0."""
    planes = [
        Plane(vec3(1.0, 0.0, 0.0), 0.0, 0),
        Plane(vec3(0.0, 0.0, 1.0), high, 2),
        Plane(vec3(0.0, 0.0, 1.0), low, 2),
    ]
    clipnodes = [
        ClipNode(0, (1, 2)),
        ClipNode(1, (CONTENTS_EMPTY, CONTENTS_SOLID)),
        ClipNode(2, (CONTENTS_EMPTY, CONTENTS_SOLID)),
    ]
    return HullTracer(clipnodes, planes, 0)


def _simulators(height: float) -> tuple[MovementSimulator, FlightSimulator, RocketJumpSimulator]:
    """Build simulators for a ledge of the given height (origins, floor + 24)."""
    player, point = _ledge_hull(24.0, height + 24.0), _ledge_hull(0.0, height)
    movement = MovementSimulator(player, point, max_fall_height=400.0)
    flight = FlightSimulator(player, movement)
    return movement, flight, RocketJumpSimulator(point, flight)


def _marker(index: int, x: float, z: float, paths: list[int], classname: str = "marker") -> Marker:
    position = vec3(x, 0.0, z)
    return Marker(
        index=index,
        classname=classname,
        info_pos=position,
        nav_pos=position,
        paths=paths,
        is_custom="marker" == classname,
    )


def _ledge_markers(height: float, item_paths: list[int]) -> list[Marker]:
    """Return a ground loop (m1, m2) and an item (m3) on top of the ledge."""
    return [
        _marker(1, -120.0, 24.25, [2]),
        _marker(2, -320.0, 24.25, [1]),
        _marker(3, 80.0, height + 24.25, item_paths, classname="item_armorInv"),
    ]


def test_rocket_jump_needs_the_blast() -> None:
    _, _, rockets = _simulators(192.0)
    start, target = vec3(-120.0, 0.0, 24.25), vec3(80.0, 0.0, 216.25)
    assert rockets.lands_at(start, target, RocketAim(78.25, 360.0))
    assert not rockets.lands_at(start, target, RocketAim(-80.0, 360.0))


def test_rocket_jump_height_limit() -> None:
    _, _, rockets = _simulators(400.0)
    assert not rockets.lands_at(vec3(-120.0, 0.0, 24.25), vec3(80.0, 0.0, 424.25), RocketAim(78.25, 360.0))


def test_steered_flight_reaches_ledge_only_with_enough_speed() -> None:
    _, flight, _ = _simulators(192.0)
    # Bots only drift slowly in the air, so the pad sits right by the wall.
    start, target = vec3(-20.0, 0.0, 24.25), vec3(60.0, 0.0, 216.25)
    assert flight.reaches(start, vec3(0.0, 0.0, 800.0), target)
    assert not flight.reaches(start, vec3(0.0, 0.0, 400.0), target)


def test_search_adds_jump_to_unreachable_item() -> None:
    movement, _, rockets = _simulators(192.0)
    markers = _ledge_markers(192.0, item_paths=[1])
    assert 1 == add_rocket_jumps(markers, movement, rockets)
    assert [2, 3] == markers[0].paths
    assert {1: D_ROCKET_JUMP} == markers[0].path_flags
    aim = markers[0].rocket_aims[1]
    assert 0.0 < aim.yaw <= 360.0


def test_search_skips_item_without_a_way_back() -> None:
    movement, _, rockets = _simulators(192.0)
    markers = _ledge_markers(192.0, item_paths=[])
    assert 0 == add_rocket_jumps(markers, movement, rockets)
    assert not any(m.rocket_aims for m in markers)


def test_search_skips_item_out_of_range() -> None:
    movement, _, rockets = _simulators(400.0)
    assert 0 == add_rocket_jumps(_ledge_markers(400.0, item_paths=[1]), movement, rockets)


def _detour_markers(height: float, detour: bool) -> list[Marker]:
    """Return a ground loop and a ledge item reached on foot, the long way round if detour."""
    markers = _ledge_markers(height, item_paths=[1])
    markers[2].entity = Entity(classname="item_armorInv")
    if detour:
        markers[0].paths.append(4)
        markers += [_marker(4, -1600.0, 24.25, [5]), _marker(5, 1600.0, height + 24.25, [3])]
    else:
        markers[1].paths.append(3)
    return markers


def test_shortcut_added_when_walk_is_long() -> None:
    movement, _, rockets = _simulators(128.0)
    markers = _detour_markers(128.0, detour=True)
    assert 1 == add_rocket_shortcuts(markers, movement, rockets)
    slot = markers[0].paths.index(3)
    assert D_ROCKET_JUMP == markers[0].path_flags[slot]
    assert slot in markers[0].rocket_aims


def test_no_shortcut_when_walk_is_short() -> None:
    movement, _, rockets = _simulators(128.0)
    markers = _detour_markers(128.0, detour=False)
    assert 0 == add_rocket_shortcuts(markers, movement, rockets)
    assert not any(m.rocket_aims for m in markers)


def test_demo_jump_requires_strict_simulation_and_walkable_return() -> None:
    movement, _, rockets = _simulators(128.0)
    markers = _ledge_markers(128.0, item_paths=[1])
    route = [(markers[0].nav_pos, markers[2].nav_pos)]
    assert add_demo_rocket_jumps(markers, route, movement, rockets) == 1
    slot = markers[0].paths.index(3)
    assert markers[0].path_flags[slot] == D_ROCKET_JUMP
    assert slot in markers[0].rocket_aims

    no_return = _ledge_markers(128.0, item_paths=[])
    assert add_demo_rocket_jumps(no_return, route, movement, rockets) == 0
    too_high = _ledge_markers(400.0, item_paths=[1])
    high_route = [(too_high[0].nav_pos, too_high[2].nav_pos)]
    assert add_demo_rocket_jumps(too_high, high_route, movement, rockets) == 0


def test_demo_jump_rejects_failed_strict_simulation(monkeypatch: pytest.MonkeyPatch) -> None:
    movement, _, rockets = _simulators(128.0)
    markers = _ledge_markers(128.0, item_paths=[1])
    seen: list[bool] = []

    def reject(*args: object, strict: bool = False) -> None:
        seen.append(strict)
        return None

    monkeypatch.setattr(demo_rocket_jumps, "best_aim", reject)
    assert add_demo_rocket_jumps(markers, [(markers[0].nav_pos, markers[2].nav_pos)], movement, rockets) == 0
    assert seen == [True]
    assert not any(m.rocket_aims for m in markers)


def test_demo_report_generates_exported_ktx_jump(
    tmp_path: Path, collision_bsp: bytes, monkeypatch: pytest.MonkeyPatch,
) -> None:
    bsp = tmp_path / "testmap.bsp"
    bsp.write_bytes(collision_bsp)
    report = tmp_path / "report.json"
    report.write_text(json.dumps({
        "version": 1, "map": "testmap", "demos": [{"rocket_jump_detection": "analyzed"}],
        "rocket_jump_candidates": [{"start": [-120, 0, 24.25], "end": [80, 0, 152.25]}],
    }), encoding="utf-8")
    movement, _, rockets = _simulators(128.0)
    monkeypatch.setattr(generator, "MovementSimulator", lambda **_: movement)
    monkeypatch.setattr(generator, "RocketJumpSimulator", lambda *_: rockets)
    monkeypatch.setattr(generator, "build_entity_markers", lambda *_: [])
    monkeypatch.setattr(generator, "build_jump_pads", lambda *_: [])
    monkeypatch.setattr(generator, "build_lifts", lambda *_: [])
    monkeypatch.setattr(generator, "build_custom_markers", lambda *_, **__: _ledge_markers(128.0, [1]))
    monkeypatch.setattr(generator, "build_paths", lambda markers, *_, **__: markers)
    monkeypatch.setattr(generator, "assign_zones", lambda _: 0)
    monkeypatch.setattr(generator, "assign_goals", lambda _: 0)
    plain = generator.generate_waypoints(bsp)
    assert not any(marker.rocket_aims for marker in plain.markers)
    guided = generator.generate_waypoints(bsp, GenerationSettings(demo_rocket_jumps=report))
    assert guided.demo_rocket_jumps_added == 1
    text = render_ktx_bot("testmap", guided.markers)
    assert "SetMarkerPathFlags 1 1 r" in text
    assert "SetRocketJumpPathFields 1 1 " in text


def test_flight_into_lava_fails() -> None:
    movement, flight, _ = _simulators(192.0)
    movement.is_hazard = lambda position: position.z < 30.0  # type: ignore[method-assign]
    start, target = vec3(-20.0, 0.0, 216.25), vec3(-200.0, 0.0, 24.25)
    assert flight.fly(start, vec3(-200.0, 0.0, 0.0), target) is None


def test_export_writes_angles_after_flags() -> None:
    markers = _ledge_markers(192.0, item_paths=[1])
    markers[0].paths.append(3)
    markers[0].path_flags[1] = D_ROCKET_JUMP
    markers[0].rocket_aims[1] = RocketAim(65.0, 245.34)
    text = render_ktx_bot("testmap", markers)
    assert "SetMarkerPath 1 1 3\nSetMarkerPathFlags 1 1 r\nSetRocketJumpPathFields 1 1 65.0 245.3 0\n" in text


def test_cli_supports_rocket_jumps_for_frogbot(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp = tmp_path / "alpha.bsp"
    bsp.write_bytes(collision_bsp)
    args = ["generate", str(bsp), "--format", "frogbot", "--rocket-jumps", "--out", str(tmp_path / "out.qc")]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert (tmp_path / "out.qc").exists()


@pytest.mark.parametrize(("map_name", "item"), [("aerowalk", 2), ("ztndm3", 34)])
def test_known_rocket_jump_items_are_found(map_name: str, item: int) -> None:
    bsp = _MAPS_DIR / f"{map_name}.bsp"
    if not bsp.exists():
        pytest.skip(f"{map_name}.bsp not available")
    plain = generate_waypoints(bsp)
    assert not any(m.rocket_aims for m in plain.markers)
    result = generate_waypoints(bsp, GenerationSettings(rocket_jumps=True))
    assert item in {m.paths[slot] for m in result.markers for slot in m.rocket_aims}
    qc = render_frogbot_qc(map_name, result.markers)
    assert any(
        f"m{marker.index}.D{slot}={D_ROCKET_JUMP};" in qc
        for marker in result.markers
        for slot in marker.rocket_aims
    )
    assert ".rj_angles='" in qc
