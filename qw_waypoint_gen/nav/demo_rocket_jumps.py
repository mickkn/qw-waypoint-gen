"""Use demo-inferred jumps as optional, simulation-checked KTX paths."""

from __future__ import annotations

import math

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.nav.rocket_jumps import add_path, best_aim, has_free_slot, is_excluded
from qw_waypoint_gen.nav.rocket_shortcuts import _can_start, _reversed_walking_graph, _walk_times_to
from qw_waypoint_gen.sim.movement import MovementSimulator
from qw_waypoint_gen.sim.rocket_jump import RocketJumpSimulator

_MAX_JUMPS = 10
_MARKER_DISTANCE = 64.0
_MARKER_HEIGHT = 18.0


def add_demo_rocket_jumps(
    markers: list[Marker], candidates: list[tuple[Vec3, Vec3]], movement: MovementSimulator,
    flight: RocketJumpSimulator,
) -> int:
    """Add at most ten observed routes that remain safe under strict KTX simulation."""
    by_index = {marker.index: marker for marker in markers}
    backward = _reversed_walking_graph(markers, by_index)
    added = 0
    for start, end in candidates:
        if added >= _MAX_JUMPS:
            break
        source = _nearest(start, markers, movement)
        landing = _nearest(end, markers, movement)
        if (source is None or landing is None or source.nav_pos is None or landing.nav_pos is None
                or not _can_start(source, landing) or not has_free_slot(source, markers)):
            continue
        if landing.index not in _walk_times_to(source.index, backward):
            continue
        aim = best_aim(source.nav_pos, landing.nav_pos, movement, flight, strict=True)
        if aim is None:
            continue
        add_path(source, landing, aim[1], markers)
        if landing.index in source.paths:
            added += 1
    return added


def _nearest(position: Vec3, markers: list[Marker], movement: MovementSimulator) -> Marker | None:
    eligible = [
        marker for marker in markers
        if marker.nav_pos is not None and not marker.in_liquid and not is_excluded(marker)
        and abs(marker.nav_pos.z - position.z) <= _MARKER_HEIGHT
        and math.hypot(marker.nav_pos.x - position.x, marker.nav_pos.y - position.y) <= _MARKER_DISTANCE
        and movement.has_clear_line(position + vec3(0, 0, 1), marker.nav_pos + vec3(0, 0, 1))
    ]
    return min(eligible, key=lambda marker: (marker.nav_pos or marker.info_pos).distance_to(position), default=None)
