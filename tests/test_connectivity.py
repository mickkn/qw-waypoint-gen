"""
:File:      tests/test_connectivity.py

:Details:   Unit tests for dead-end removal, path slot selection, lifts, jump
            pads, water exits, and static brush collision.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

import pytest

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.models import Entity
from qw_waypoint_gen.nav.connectivity import escape_hops, find_trap_links, largest_region, missing_entries
from qw_waypoint_gen.nav.edges import D_VERTICAL_PLATFORM, NavEdge
from qw_waypoint_gen.nav.jump_pads import _push_velocity
from qw_waypoint_gen.nav.lifts import Lift
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.nav.paths import _sparsify_walk_edges, build_paths
from qw_waypoint_gen.parsers.bsp_parser import (
    CONTENTS_EMPTY,
    CONTENTS_LAVA,
    CONTENTS_SOLID,
    CONTENTS_WATER,
    ClipNode,
    Plane,
)
from qw_waypoint_gen.sim.hull_trace import CompositeTracer, HullTracer, SolidModel
from qw_waypoint_gen.sim.movement import MovementSimulator, MoveResult
from qw_waypoint_gen.validation.checks import validate

_LOOP = [(1, 2), (2, 3), (3, 1)]


class _ScriptedSim:
    """Simulator stub that only allows the listed moves."""

    def __init__(self, markers: list[Marker], links: set[tuple[int, int]]) -> None:
        self._index = {m.nav_pos.as_tuple(): m.index for m in markers if m.nav_pos is not None}
        self._links = links

    def classify_move(self, start: Vec3, goal: Vec3) -> MoveResult:
        link = (self._index[start.as_tuple()], self._index[goal.as_tuple()])
        return MoveResult.WALK if link in self._links else MoveResult.BLOCKED


class _ScriptedLift(Lift):
    """Lift stub boarded from low markers and left to high ones."""

    def boards_from(self, position: Vec3, sim: MovementSimulator) -> bool:
        return position.z < 50.0

    def exits_to(self, position: Vec3, sim: MovementSimulator) -> bool:
        return position.z > 50.0


def _marker(index: int, x: float, z: float = 24.0, classname: str = "marker") -> Marker:
    position = vec3(x, 0.0, z)
    return Marker(index=index, classname=classname, info_pos=position, nav_pos=position, is_custom=True)


def test_path_classification_reports_completed_markers() -> None:
    markers = [_marker(index, float(index * 10)) for index in range(1, 28)]
    samples: list[tuple[str, int, int]] = []
    build_paths(markers, _ScriptedSim(markers, set()), progress=lambda *sample: samples.append(sample))
    assert samples == [
        ("Classifying markers", 0, 27),
        ("Classifying markers", 1, 27),
        ("Classifying markers", 25, 27),
        ("Classifying markers", 27, 27),
    ]


def _ledge_tracer(low: int, high: int, height: float) -> HullTracer:
    """Build a hull that is solid below z=0 for x<0 and below `height` for x>=0.

    The `low` contents fill the space up to z=40 on the x<0 side.
    """
    planes = [
        Plane(vec3(1.0, 0.0, 0.0), 0.0, 0),
        Plane(vec3(0.0, 0.0, 1.0), height, 2),
        Plane(vec3(0.0, 0.0, 1.0), 0.0, 2),
        Plane(vec3(0.0, 0.0, 1.0), 40.0, 2),
    ]
    clipnodes = [
        ClipNode(0, (1, 2)),
        ClipNode(1, (high, CONTENTS_SOLID)),
        ClipNode(2, (3, CONTENTS_SOLID)),
        ClipNode(3, (CONTENTS_EMPTY, low)),
    ]
    return HullTracer(clipnodes, planes, 0)


def _pool_sim(liquid: int, ledge: float) -> MovementSimulator:
    """Build a pool with its surface at z=40 next to a ledge (origin height)."""
    return MovementSimulator(
        player_tracer=_ledge_tracer(CONTENTS_EMPTY, CONTENTS_EMPTY, ledge),
        point_tracer=_ledge_tracer(liquid, CONTENTS_EMPTY, ledge),
    )


def test_trap_links_stop_at_the_entrance() -> None:
    assert {(3, 4)} == find_trap_links([*_LOOP, (3, 4), (4, 5), (5, 4)])


def test_one_way_detour_with_a_return_is_kept() -> None:
    assert not find_trap_links([*_LOOP, (3, 4), (4, 5), (5, 1)])


def test_dead_ends_inside_a_separate_region_are_removed() -> None:
    assert {(11, 12)} == find_trap_links([*_LOOP, (10, 11), (11, 10), (11, 12)])


def test_chain_without_any_loop_is_removed_entirely() -> None:
    assert {(10, 11), (11, 12)} == find_trap_links([*_LOOP, (10, 11), (11, 12)])


def test_connectivity_handles_empty_graph() -> None:
    assert not find_trap_links([])
    assert not escape_hops([])
    assert not largest_region([])


def test_escape_hops_lead_to_a_single_hub() -> None:
    links = [*_LOOP, (4, 3), (5, 4)]
    hops = escape_hops(links)
    assert 4 == hops[5]
    assert 3 == hops[4]
    assert 2 == len(hops.keys() & largest_region(links))


def test_missing_entries_restores_only_what_is_needed() -> None:
    links = [*_LOOP, (1, 4), (2, 4), (4, 5), (5, 1)]
    kept = [*_LOOP, (4, 5), (5, 1)]
    assert {(1, 4)} == missing_entries(links, kept)
    assert not missing_entries(links, links)


def test_build_paths_drops_pit_marker() -> None:
    markers = [_marker(i, i * 100.0) for i in range(1, 5)]
    links = {(1, 2), (2, 1), (2, 3), (3, 2), (3, 4)}
    result = build_paths(markers, _ScriptedSim(markers, links))
    assert [1, 2, 3] == [m.index for m in result]
    assert all(m.paths for m in result)


def test_only_way_into_an_area_survives_the_slot_limit() -> None:
    # Marker 1 has nine near neighbors that only lead back to it, and the far
    # marker 11 on the same side as several of them starts the main loop.
    markers = [_marker(i, (i - 1) * 20.0) for i in range(1, 15)]
    links = {(1, i) for i in range(2, 12)} | {(i, 1) for i in range(2, 11)}
    links |= {(a, b) for a in range(11, 15) for b in range(11, 15) if a != b} | {(14, 1)}
    result = build_paths(markers, _ScriptedSim(markers, links))
    assert 8 == len(result[0].paths)
    region = largest_region((m.index, dst) for m in result for dst in m.paths)
    assert {1, 11, 12, 13, 14} <= region


def test_lift_connects_lower_and_upper_floor() -> None:
    plat = Marker(index=1, classname="door", info_pos=vec3(0.0, 0.0, 0.0))
    low, high = _marker(2, 100.0), _marker(3, 100.0, z=200.0)
    lift = _ScriptedLift(plat, vec3(0.0, 0.0, 24.0), vec3(0.0, 0.0, 200.0), 32.0, 32.0)
    markers = [plat, low, high]
    build_paths(markers, _ScriptedSim(markers, {(3, 2)}), lifts=[lift])
    assert [1] == low.paths
    assert {0: D_VERTICAL_PLATFORM} == low.path_flags
    assert [3] == plat.paths
    assert not plat.path_flags
    assert [2] == high.paths


def test_sparse_paths_reduce_redundant_walks_and_preserve_reachability() -> None:
    markers = [_marker(index, (index - 1) * 100.0) for index in range(1, 6)]
    links = {(a, b) for a in range(1, 6) for b in range(1, 6) if a != b}
    edges = [
        NavEdge(markers[a - 1], markers[b - 1], MoveResult.WALK, abs(a - b) * 100.0)
        for a, b in sorted(links)
    ]
    sparse = _sparsify_walk_edges(edges, [])
    assert len(sparse) == 8
    assert {edge.link for edge in sparse} == {
        (a, b) for a, b in links if abs(a - b) == 1
    }

    def reachable(start: int, pairs: set[tuple[int, int]]) -> set[int]:
        seen, pending = set(), [start]
        while pending:
            node = pending.pop()
            if node not in seen:
                seen.add(node)
                pending.extend(b for a, b in pairs if a == node)
        return seen

    remaining = {edge.link for edge in sparse}
    assert all(reachable(node, remaining) == reachable(node, links) for node in range(1, 6))


def test_sparse_paths_preserve_special_edges_and_expensive_detours() -> None:
    a, b, c = (_marker(index, (index - 1) * 100.0) for index in range(1, 4))
    direct = NavEdge(a, c, MoveResult.WALK, 200)
    ab = NavEdge(a, b, MoveResult.WALK, 100)
    bc = NavEdge(b, c, MoveResult.WALK, 100)
    assert direct in _sparsify_walk_edges([direct, ab, bc], [direct])
    assert direct in _sparsify_walk_edges(
        [direct, ab, NavEdge(b, c, MoveResult.WALK, 100, D_VERTICAL_PLATFORM)], []
    )
    assert direct in _sparsify_walk_edges([direct, ab, NavEdge(b, c, MoveResult.JUMP, 100)], [])
    assert direct in _sparsify_walk_edges([direct, ab, NavEdge(c, b, MoveResult.WALK, 100)], [])
    assert direct in _sparsify_walk_edges([direct, ab, NavEdge(b, c, MoveResult.WALK, 151)], [])
    special = NavEdge(a, c, MoveResult.JUMP, 200)
    assert special in _sparsify_walk_edges([special, ab, bc], [])
    flagged = NavEdge(a, c, MoveResult.WALK, 200, D_VERTICAL_PLATFORM)
    assert flagged in _sparsify_walk_edges([flagged, ab, bc], [])


def test_sparse_build_paths_is_opt_in() -> None:
    links = {(a, b) for a in range(1, 5) for b in range(1, 5) if a != b}
    dense_markers = [_marker(index, index * 50.0) for index in range(1, 5)]
    sparse_markers = [_marker(index, index * 50.0) for index in range(1, 5)]
    dense = build_paths(dense_markers, _ScriptedSim(dense_markers, links))
    sparse = build_paths(sparse_markers, _ScriptedSim(sparse_markers, links), sparse_paths=True)
    assert sum(len(marker.paths) for marker in dense) == 12
    assert sum(len(marker.paths) for marker in sparse) == 6
    assert largest_region((marker.index, dst) for marker in sparse for dst in marker.paths) == {1, 2, 3, 4}


@pytest.mark.parametrize(
    ("properties", "expected"),
    [
        ({"angles": "-90 0 0", "speed": "100"}, (0.0, 0.0, 1000.0)),
        ({"angles": "0 90 0", "speed": "50"}, (0.0, 500.0, 0.0)),
        ({"angles": "270 0 0", "speed": "10"}, (0.0, 0.0, 100.0)),
        ({"angle": "-1", "speed": "80"}, (0.0, 0.0, 800.0)),
        ({"angles": "broken", "speed": "10"}, (100.0, 0.0, 0.0)),
    ],
)
def test_push_velocity_direction(properties: dict[str, str], expected: tuple[float, float, float]) -> None:
    velocity = _push_velocity(Entity(classname="trigger_push", properties=properties))
    assert velocity is not None
    assert pytest.approx(expected, abs=1e-6) == velocity.as_tuple()


def test_swimmer_climbs_onto_low_ledge_only() -> None:
    start = vec3(-100.0, 0.0, 8.0)
    assert MoveResult.WALK == _pool_sim(CONTENTS_WATER, 72.0).classify_move(start, vec3(100.0, 0.0, 72.25))
    assert MoveResult.BLOCKED == _pool_sim(CONTENTS_WATER, 120.0).classify_move(start, vec3(100.0, 0.0, 120.25))


def test_walking_into_deep_lava_is_blocked() -> None:
    start, goal = vec3(100.0, 0.0, 60.25), vec3(-300.0, 0.0, 0.25)
    assert MoveResult.BLOCKED != _pool_sim(CONTENTS_EMPTY, 60.0).classify_move(start, goal)
    simulator = _pool_sim(CONTENTS_LAVA, 60.0)
    assert simulator._try_walk(start, goal) is None


def test_static_brush_blocks_movement() -> None:
    planes = [Plane(vec3(1.0, 0.0, 0.0), 50.0, 0), Plane(vec3(1.0, 0.0, 0.0), 60.0, 0)]
    world = [ClipNode(0, (CONTENTS_EMPTY, CONTENTS_EMPTY))]
    wall = HullTracer([ClipNode(0, (1, CONTENTS_EMPTY)), ClipNode(1, (CONTENTS_EMPTY, CONTENTS_SOLID))], planes, 0)
    solid = SolidModel(wall, vec3(50.0, -10.0, -10.0), vec3(60.0, 10.0, 10.0))
    tracer = CompositeTracer(world, planes, 0, [solid])

    blocked = tracer.trace(vec3(0.0, 0.0, 0.0), vec3(100.0, 0.0, 0.0))
    assert blocked.hit_something()
    assert pytest.approx(50.0, abs=0.1) == blocked.end_pos.x
    assert not tracer.trace(vec3(0.0, 50.0, 0.0), vec3(100.0, 50.0, 0.0)).hit_something()
    assert tracer.is_solid(vec3(55.0, 0.0, 0.0))


def test_validate_reports_dead_end() -> None:
    first, second = _marker(1, 0.0), _marker(2, 100.0)
    first.zone = second.zone = 1
    first.paths = [2]
    assert ["m1 links to dead end m2"] == validate([first, second])
