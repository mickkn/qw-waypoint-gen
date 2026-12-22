"""
:File:      tests/test_markers.py
:Details:   Unit tests for Frogbot entity marker numbering (AddToQue order),
            deathmatch spawnflag filtering, and zone/goal assignment.

:Date:      2026-11-07
:Author:    Mick K
"""

from __future__ import annotations

import math

import pytest

from qw_waypoint_gen.geom.vector import vec3
from qw_waypoint_gen.models import Entity, Surface
from qw_waypoint_gen.nav.goals import assign_goals
from qw_waypoint_gen.nav.markers import (
    Marker,
    _center_candidates,
    _center_corridors,
    _ledge_samples,
    build_entity_markers,
    is_deathmatch_entity,
)
from qw_waypoint_gen.nav.zones import MAX_MARKERS_PER_ZONE, assign_zones
from qw_waypoint_gen.sim.movement import GroundInfo, MoveResult


class _FakeBsp:
    """Minimal QuakeBsp stand-in exposing entities() and models()."""

    def __init__(self, entities: list[Entity]) -> None:
        self._entities = entities

    def entities(self) -> list[Entity]:
        return self._entities

    def models(self) -> list:
        return []


class _NoGroundSim:
    """Movement simulator stub whose ground snapping always fails."""

    def snap_to_ground(self, position, max_drop: float = 2048.0):
        return None


def test_is_deathmatch_entity() -> None:
    assert is_deathmatch_entity(Entity(classname="item_health", properties={}))
    assert is_deathmatch_entity(Entity(classname="item_health", properties={"spawnflags": "1"}))
    assert not is_deathmatch_entity(Entity(classname="item_health", properties={"spawnflags": "2048"}))
    assert not is_deathmatch_entity(Entity(classname="item_health", properties={"spawnflags": "2049"}))


def test_entity_marker_numbering_matches_addtoque_order() -> None:
    entities = [
        Entity(classname="worldspawn"),
        Entity(classname="info_player_start", origin=vec3(0, 0, 0)),
        Entity(classname="item_health", origin=vec3(10, 0, 0)),
        Entity(classname="light"),
        Entity(classname="weapon_rocketlauncher", origin=vec3(20, 0, 0)),
        Entity(
            classname="item_cells",
            origin=vec3(30, 0, 0),
            properties={"spawnflags": "2048"},
        ),
        Entity(classname="info_player_deathmatch", origin=vec3(40, 0, 0)),
        Entity(classname="func_door", properties={"model": "*1"}),
    ]
    markers = build_entity_markers(_FakeBsp(entities), _NoGroundSim())

    assert 4 == len(markers)
    assert ["item_health", "weapon_rocketlauncher", "info_player_deathmatch", "door"] == [m.classname for m in markers]
    assert [1, 2, 3, 4] == [m.index for m in markers]


def test_ledge_samples_probe_both_sides_of_narrow_faces() -> None:
    class LedgeBsp(_FakeBsp):
        def surfaces(self, model_index: int) -> list[Surface]:
            return [
                Surface(
                    vertices=[vec3(0, 0, 0), vec3(256, 0, 0), vec3(256, 8, 0), vec3(0, 8, 0)],
                    normal=vec3(0, 0, 1),
                    texture="stone",
                ),
                Surface(
                    vertices=[vec3(0, 0, 0), vec3(256, 0, 0), vec3(256, 64, 0), vec3(0, 64, 0)],
                    normal=vec3(0, 0, 1),
                    texture="stone",
                ),
                Surface(
                    vertices=[vec3(0, 0, 0), vec3(256, 0, 0), vec3(256, 8, 0), vec3(0, 8, 0)],
                    normal=vec3(0, 0, 1),
                    texture="*lava",
                ),
            ]

    samples = _ledge_samples(LedgeBsp([]), 128)
    assert {point.as_tuple() for point in samples} == {
        (64.0, -12.0, 25.0), (64.0, 20.0, 25.0),
        (192.0, -12.0, 25.0), (192.0, 20.0, 25.0),
    }


class _CorridorSim:
    def __init__(self, lo: float = -16, hi: float = 48, blocked: bool = False) -> None:
        self.lo, self.hi, self.blocked = lo, hi, blocked

    def snap_to_ground(self, position, max_drop: float = 2.0):
        if not self.lo <= position.x <= self.hi:
            return None
        return GroundInfo(vec3(position.x, position.y, 24), False, 0)

    def has_clear_line(self, start, end) -> bool:
        return True

    def classify_move(self, start, end) -> MoveResult:
        return MoveResult.BLOCKED if self.blocked else MoveResult.WALK


def test_center_candidates_centers_walkable_corridor_and_respects_spacing() -> None:
    original = [GroundInfo(vec3(-8, 0, 24), False, 0)]
    centered = _center_candidates(original, [], _CorridorSim(), 1)
    assert centered[0].origin == vec3(16, 0, 24)
    assert _center_candidates(original, [vec3(70, 0, 24)], _CorridorSim(), 1) == original
    assert _center_candidates(original, [], _CorridorSim(blocked=True), 1) == original


def test_center_candidates_leaves_open_space_and_centered_corridor_unchanged() -> None:
    original = [GroundInfo(vec3(16, 0, 24), False, 0)]
    assert _center_candidates(original, [], _CorridorSim(), 1) == original
    assert _center_candidates(original, [], _CorridorSim(lo=-1000, hi=1000), 1) == original


def test_center_candidates_handles_diagonal_corridors() -> None:
    class DiagonalCorridor(_CorridorSim):
        def snap_to_ground(self, position, max_drop: float = 2.0):
            across = (position.x + position.y) / math.sqrt(2)
            if not self.lo <= across <= self.hi:
                return None
            return GroundInfo(vec3(position.x, position.y, 24), False, 0)

    original = [GroundInfo(vec3(-8 / math.sqrt(2), -8 / math.sqrt(2), 24), False, 0)]
    centered = _center_candidates(original, [], DiagonalCorridor(), 1)
    across = (centered[0].origin.x + centered[0].origin.y) / math.sqrt(2)
    assert across == pytest.approx(16)


class _WideCorridorSim:
    def __init__(self, lo: float = -120, hi: float = 120, angle: float = 0, drop: bool = False) -> None:
        self.lo, self.hi, self.angle, self.drop = lo, hi, angle, drop

    def _across(self, point) -> float:
        return point.x * math.cos(self.angle) + point.y * math.sin(self.angle)

    def snap_to_ground(self, point, max_drop: float = 2.0):
        if not self.lo <= self._across(point) <= self.hi:
            return None
        return GroundInfo(vec3(point.x, point.y, 24), False, 0)

    def has_clear_line(self, start, end) -> bool:
        return self.drop or self.lo <= self._across(end) <= self.hi

    def classify_move(self, start, end) -> MoveResult:
        return MoveResult.WALK


@pytest.mark.parametrize("angle", [0, math.pi / 8, math.pi / 4])
def test_corridor_centering_aligns_wide_corridor(angle: float) -> None:
    original = [GroundInfo(vec3(-80 * math.cos(angle), -80 * math.sin(angle), 24), False, 0)]
    sim = _WideCorridorSim(angle=angle)
    centered = _center_corridors(original, [], sim, 1)
    assert abs(sim._across(centered[0].origin)) <= 8
    assert centered[0] != original[0]


def test_corridor_centering_rejects_dropoffs_open_areas_and_spacing_conflicts() -> None:
    original = [GroundInfo(vec3(-80, 0, 24), False, 0)]
    assert _center_corridors(original, [], _WideCorridorSim(drop=True), 1) == original
    assert _center_corridors(original, [], _WideCorridorSim(lo=-1000, hi=1000), 1) == original
    assert _center_corridors(original, [vec3(30, 0, 24)], _WideCorridorSim(), 1) == original


def test_corridor_centering_rejects_blocked_moves() -> None:
    class BlockedCorridor(_WideCorridorSim):
        def classify_move(self, start, end) -> MoveResult:
            return MoveResult.BLOCKED

    original = [GroundInfo(vec3(-80, 0, 24), False, 0)]
    assert _center_corridors(original, [], BlockedCorridor(), 1) == original


def test_corridor_centering_rejects_short_wall_or_intersection() -> None:
    class EndingCorridor(_WideCorridorSim):
        def has_clear_line(self, start, end) -> bool:
            if abs(end.y) > 40:
                return True
            return super().has_clear_line(start, end)

        def snap_to_ground(self, point, max_drop: float = 2.0):
            if abs(point.y) > 40:
                return GroundInfo(vec3(point.x, point.y, 24), False, 0)
            return super().snap_to_ground(point, max_drop)

    original = [GroundInfo(vec3(-80, 0, 24), False, 0)]
    assert _center_corridors(original, [], EndingCorridor(), 1) == original


def _chain_markers(count: int) -> list[Marker]:
    markers = [
        Marker(
            index=i,
            classname="marker",
            info_pos=vec3(float(i * 64), 0.0, 24.0),
            nav_pos=vec3(float(i * 64), 0.0, 48.0),
            is_custom=True,
        )
        for i in range(1, count + 1)
    ]
    for i, marker in enumerate(markers):
        if i > 0:
            marker.paths.append(markers[i - 1].index)
        if i + 1 < len(markers):
            marker.paths.append(markers[i + 1].index)
    return markers


def test_zone_sizes_within_limit() -> None:
    markers = _chain_markers(90)
    zone_count = assign_zones(markers)
    assert zone_count >= 3
    sizes: dict[int, int] = {}
    for marker in markers:
        assert marker.zone > 0
        sizes[marker.zone] = sizes.get(marker.zone, 0) + 1
    assert max(sizes.values()) <= MAX_MARKERS_PER_ZONE


def test_goal_priority_ordering() -> None:
    quad = Marker(
        index=1,
        classname="item_artifact_super_damage",
        info_pos=vec3(0, 0, 0),
        nav_pos=vec3(0, 0, 24),
        entity=Entity(classname="item_artifact_super_damage"),
        zone=1,
    )
    rl = Marker(
        index=2,
        classname="weapon_rocketlauncher",
        info_pos=vec3(100, 0, 0),
        nav_pos=vec3(100, 0, 24),
        entity=Entity(classname="weapon_rocketlauncher"),
        zone=2,
    )
    mega = Marker(
        index=3,
        classname="item_health",
        info_pos=vec3(200, 0, 0),
        nav_pos=vec3(200, 0, 24),
        entity=Entity(classname="item_health", properties={"spawnflags": "2"}),
        zone=1,
    )
    small_health = Marker(
        index=4,
        classname="item_health",
        info_pos=vec3(300, 0, 0),
        nav_pos=vec3(300, 0, 24),
        entity=Entity(classname="item_health"),
        zone=2,
    )
    used = assign_goals([small_health, mega, rl, quad])

    assert 3 == used
    assert 1 == quad.goal
    assert 2 == mega.goal
    assert 3 == rl.goal
    assert 0 == small_health.goal
