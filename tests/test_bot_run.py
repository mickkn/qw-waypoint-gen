"""
:File:      tests/test_bot_run.py

:Details:   Tests for the KTX bot movement simulation and the removal of paths
            bots get stuck on.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.nav.edges import D_JUMP_LEDGE, NavEdge
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.nav.reliability import without_stuck_paths
from qw_waypoint_gen.parsers.bsp_parser import CONTENTS_EMPTY, CONTENTS_SOLID
from qw_waypoint_gen.sim.bot_run import BotRunSimulator, touches
from qw_waypoint_gen.sim.flight import FlightSimulator
from qw_waypoint_gen.sim.hull_trace import HullTracer, Trace
from qw_waypoint_gen.sim.movement import MovementSimulator, MoveResult

FLOOR = 0.25


class _BlockTracer(HullTracer):
    """Tracer over axis-aligned solid blocks, in player-origin space."""

    def __init__(self, blocks: list[tuple[Vec3, Vec3]]) -> None:
        self._blocks = blocks

    def point_contents(self, point: Vec3) -> int:
        inside = any(_inside(point, low, high) for low, high in self._blocks)
        return CONTENTS_SOLID if inside else CONTENTS_EMPTY

    def trace(self, start: Vec3, end: Vec3) -> Trace:
        if self.is_solid(start):
            return Trace(start_solid=True, fraction=0.0, end_pos=start)
        best = Trace(all_solid=False, end_pos=end)
        for low, high in self._blocks:
            hit = _enter(start, end, low, high)
            if hit is not None and hit[0] < best.fraction:
                fraction = max(0.0, hit[0] - 1e-4)
                best = Trace(False, False, fraction, start + (end - start) * fraction, hit[1])
        return best


def _inside(point: Vec3, low: Vec3, high: Vec3) -> bool:
    """Return True if the point is strictly inside the block."""
    return all(a < p < b for p, a, b in zip(point.as_tuple(), low.as_tuple(), high.as_tuple()))


def _enter(start: Vec3, end: Vec3, low: Vec3, high: Vec3) -> tuple[float, Vec3] | None:
    """Return the entry fraction and face normal of a segment into a block."""
    enter, leave, normal = -1.0, 1.0, vec3(0.0, 0.0, 0.0)
    for axis in range(3):
        origin, delta = start.as_tuple()[axis], (end - start).as_tuple()[axis]
        near, far = low.as_tuple()[axis], high.as_tuple()[axis]
        if 0.0 == delta:
            if not near < origin < far:
                return None
            continue
        first, last = sorted(((near - origin) / delta, (far - origin) / delta))
        if first > enter:
            enter = first
            normal = vec3(*(-1.0 if delta > 0.0 else 1.0 if index == axis else 0.0 for index in range(3)))
            normal = vec3(*(value if index == axis else 0.0 for index, value in enumerate(normal.as_tuple())))
        leave = min(leave, last)
    return (enter, normal) if 0.0 <= enter < leave else None


GROUND = (vec3(-1000.0, -1000.0, -100.0), vec3(1000.0, 1000.0, 0.0))

BuildBot = Callable[..., tuple[BotRunSimulator, MovementSimulator]]


@pytest.fixture
def build_bot() -> BuildBot:
    """Return a factory for simulators in a world of solid blocks."""

    def build(*blocks: tuple[Vec3, Vec3]) -> tuple[BotRunSimulator, MovementSimulator]:
        tracer = _BlockTracer(list(blocks))
        movement = MovementSimulator(tracer, tracer)
        return BotRunSimulator(movement, FlightSimulator(tracer, movement)), movement

    return build


def _marker(index: int, x: float, y: float, z: float = FLOOR) -> Marker:
    """Create a custom marker standing at a position."""
    position = vec3(x, y, z)
    return Marker(index=index, classname="marker", info_pos=position, nav_pos=position, is_custom=True)


def test_marker_is_touched_from_its_edge_but_not_from_below() -> None:
    marker = vec3(0.0, 0.0, 0.0)
    assert touches(vec3(79.0, -79.0, 0.0), marker)
    assert not touches(vec3(82.0, 0.0, 0.0), marker)
    assert not touches(vec3(0.0, 0.0, -30.0), marker)


def test_bot_runs_over_open_floor(build_bot: BuildBot) -> None:
    bot, _ = build_bot(GROUND)
    assert bot.arrives(vec3(0.0, 0.0, FLOOR), vec3(300.0, 0.0, FLOOR), False)


def test_bot_does_not_jump_low_wall_a_player_could_jump(build_bot: BuildBot) -> None:
    wall = (vec3(140.0, -900.0, 0.0), vec3(150.0, 900.0, 30.0))
    bot, movement = build_bot(GROUND, wall)
    start, goal = vec3(50.0, 0.0, FLOOR), vec3(240.0, 0.0, FLOOR)
    assert MoveResult.JUMP == movement.classify_move(start, goal)
    assert not bot.arrives(start, goal, False)


def test_bot_jumps_onto_flagged_ledge_only(build_bot: BuildBot) -> None:
    ledge = (vec3(100.0, -900.0, 0.0), vec3(900.0, 900.0, 40.0))
    bot, _ = build_bot(GROUND, ledge)
    start, goal = vec3(0.0, 0.0, FLOOR), vec3(250.0, 0.0, 40.0 + FLOOR)
    assert bot.arrives(start, goal, True)
    assert not bot.arrives(start, goal, False)


def test_bridge_does_not_reach_the_floor_below_it(build_bot: BuildBot) -> None:
    bridge = (vec3(-400.0, -400.0, 180.0), vec3(400.0, 400.0, 200.0))
    bot, movement = build_bot(GROUND, bridge)
    start, goal = vec3(0.0, 0.0, 200.0 + FLOOR), vec3(100.0, 0.0, FLOOR)
    assert MoveResult.BLOCKED == movement.classify_move(start, goal)
    assert not bot.arrives(start, goal, False)


def test_start_positions_stop_at_walls_and_closer_markers(build_bot: BuildBot) -> None:
    wall = (vec3(30.0, -900.0, 0.0), vec3(50.0, 900.0, 200.0))
    bot, _ = build_bot(GROUND, wall)
    positions = bot.start_positions(vec3(0.0, 0.0, FLOOR), [vec3(-80.0, 0.0, FLOOR)])
    assert vec3(0.0, 0.0, FLOOR) == positions[0]
    assert all(position.x <= 30.0 for position in positions)
    assert not any(position.x < -45.0 and abs(position.y) < 1.0 for position in positions)


def test_unreliable_path_is_dropped_when_there_is_another_way(build_bot: BuildBot) -> None:
    # A flat-faced wall with a narrow gap: only a bot starting in line with the
    # gap gets through, the others run into the wall.
    walls = [
        (vec3(95.0, -900.0, 0.0), vec3(110.0, -6.0, 200.0)),
        (vec3(95.0, 6.0, 0.0), vec3(110.0, 300.0, 200.0)),
    ]
    bot, _ = build_bot(GROUND, *walls)
    near, far, detour = _marker(1, 0.0, 0.0), _marker(2, 600.0, 0.0), _marker(3, 100.0, 450.0)
    direct = [NavEdge(near, far, MoveResult.WALK, 600.0), NavEdge(far, near, MoveResult.WALK, 600.0)]
    around = [
        NavEdge(a, b, MoveResult.WALK, 500.0) for a, b in ((near, detour), (detour, near), (far, detour), (detour, far))
    ]
    markers = [near, far, detour]
    direct_link = (1, 2)
    assert direct_link in {edge.link for edge in without_stuck_paths(direct, markers, bot)}
    assert direct_link not in {edge.link for edge in without_stuck_paths(direct + around, markers, bot)}


def test_jump_flag_is_added_where_a_bot_has_to_climb_out_of_a_dip(build_bot: BuildBot) -> None:
    left = (vec3(-900.0, -900.0, 0.0), vec3(100.0, 900.0, 30.0))
    right = (vec3(160.0, -900.0, 0.0), vec3(900.0, 900.0, 30.0))
    bot, _ = build_bot(GROUND, left, right)
    near, far = _marker(1, 0.0, 0.0, 30.0 + FLOOR), _marker(2, 300.0, 0.0, 30.0 + FLOOR)
    edges = [NavEdge(near, far, MoveResult.JUMP, 300.0), NavEdge(far, near, MoveResult.JUMP, 300.0)]
    kept = without_stuck_paths(edges, [near, far], bot)
    assert 2 == len(kept)
    assert all(edge.flags & D_JUMP_LEDGE for edge in kept)


def test_reliability_reports_completed_links(build_bot: BuildBot, monkeypatch: pytest.MonkeyPatch) -> None:
    bot, _ = build_bot(GROUND)
    near, far = _marker(1, 0.0, 0.0), _marker(2, 100.0, 0.0)
    edges = [NavEdge(near, far, MoveResult.WALK, 100.0) for _ in range(251)]
    processed: list[int] = []
    samples: list[tuple[int, int, int]] = []
    monkeypatch.setattr("qw_waypoint_gen.nav.reliability._start_positions", lambda *_: [])
    monkeypatch.setattr(
        "qw_waypoint_gen.nav.reliability._score", lambda *_: processed.append(1) or 1.0,
    )
    without_stuck_paths(edges, [near, far], bot, lambda done, total: samples.append((done, total, len(processed))))
    assert samples == [(0, 251, 0), (1, 251, 1), (250, 251, 250), (251, 251, 251)]


def test_bot_jumps_a_gap_from_the_edge(build_bot: BuildBot) -> None:
    near = (vec3(-1000.0, -1000.0, -100.0), vec3(100.0, 1000.0, 0.0))
    far = (vec3(260.0, -1000.0, -100.0), vec3(1000.0, 1000.0, 0.0))
    pit = (vec3(-1000.0, -1000.0, -400.0), vec3(1000.0, 1000.0, -300.0))
    bot, movement = build_bot(near, far, pit)
    start, goal = vec3(-150.0, 0.0, FLOOR), vec3(400.0, 0.0, FLOOR)
    assert MoveResult.BLOCKED == movement.classify_move(start, goal)
    assert bot.jumps_gap(start, goal)
    assert not bot.jumps_gap(start, vec3(-50.0, 0.0, FLOOR))
