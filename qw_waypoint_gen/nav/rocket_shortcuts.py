"""
:File:      nav/rocket_shortcuts.py

:Details:   Adds rocket jump shortcuts to valuable items a bot can already walk
            to, where the jump saves a long detour. Shortcuts are optional, so
            each one must land from every run-up KTX may start it from.

:Date:      2026-12-18
:Author:    Mick K
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

from qw_waypoint_gen.nav.edges import D_ROCKET_JUMP
from qw_waypoint_gen.nav.goals import GOAL_RANKING, goal_rank
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.nav.rocket_jumps import MAX_CLIMB, MAX_DROP, MAX_RANGE, add_path, best_aim, has_free_slot, is_excluded
from qw_waypoint_gen.sim.movement import RUN_SPEED, MovementSimulator
from qw_waypoint_gen.sim.rocket_jump import RocketJumpSimulator

# A shortcut must save this much time over walking, and the walk must be this
# many times longer than the straight line, so jumps never replace easy routes.
_MIN_SAVING = 1.5
_MIN_DETOUR = 2.5
# Rough cost of the jump itself on top of covering the distance at run speed.
_JUMP_OVERHEAD = 0.5

# Limits per map and per item, and how many candidates to simulate per item.
# Short jumps are the reliable ones, so candidates are tried nearest first.
_MAX_SHORTCUTS = 10
_MAX_PER_TARGET = 2
_MAX_TRIES = 20
# Two shortcuts to one item must start from different parts of the map.
_MIN_SOURCE_SPACING = 400.0
# Markers this close to an item that walk to it are landing spots too.
_LANDING_REACH = 192.0

WeightedGraph = dict[int, list[tuple[int, float]]]


@dataclass(frozen=True)
class _Candidate:
    """A possible shortcut.

    Attributes:
        distance: Horizontal length of the jump.
        saving: Seconds saved over walking.
        source: Marker the jump starts from.
        landing: Marker the jump lands at.
    """

    distance: float
    saving: float
    source: Marker
    landing: Marker


def add_rocket_shortcuts(markers: list[Marker], movement: MovementSimulator, flight: RocketJumpSimulator) -> int:
    """Add rocket jump shortcuts to valuable items.

    Args:
        markers: Final markers with paths filled in; modified in place.
        movement: Movement simulator for run-up checks.
        flight: Rocket jump simulator.

    Returns:
        int: Number of shortcut paths added.
    """
    by_index = {m.index: m for m in markers}
    backward = _reversed_walking_graph(markers, by_index)
    targets = [m for m in markers if goal_rank(m) < len(GOAL_RANKING) and _can_land(m)]
    targets.sort(key=lambda m: (goal_rank(m), m.index))
    added = 0
    for target in targets:
        if added >= _MAX_SHORTCUTS:
            break
        candidates = _candidates(target, markers, by_index, backward)
        added += _add_for_target(candidates, markers, movement, flight, _MAX_SHORTCUTS - added)
    return added


def _add_for_target(
    candidates: list[_Candidate],
    markers: list[Marker],
    movement: MovementSimulator,
    flight: RocketJumpSimulator,
    budget: int,
) -> int:
    """Simulate the best candidates for one item and add the reliable ones."""
    used: list[Marker] = []
    for candidate in candidates[:_MAX_TRIES]:
        if len(used) >= min(_MAX_PER_TARGET, budget):
            break
        source, landing = candidate.source, candidate.landing
        if any(source.nav_pos.distance_to(u.nav_pos) < _MIN_SOURCE_SPACING for u in used):
            continue
        if not has_free_slot(source, markers):
            continue
        found = best_aim(source.nav_pos, landing.nav_pos, movement, flight, strict=True)
        if found is None:
            continue
        add_path(source, landing, found[1], markers)
        if landing.index in source.paths:
            used.append(source)
    return len(used)


def _candidates(
    target: Marker, markers: list[Marker], by_index: dict[int, Marker], backward: WeightedGraph
) -> list[_Candidate]:
    """Return shortcut candidates to the target, shortest jump first."""
    found: list[_Candidate] = []
    for landing in _landings(target, by_index, backward):
        walk_times = _walk_times_to(landing.index, backward)
        for source in markers:
            walk = walk_times.get(source.index)
            if walk is None or not _can_start(source, landing):
                continue
            saving = _saving(source, landing, walk)
            if saving is not None:
                found.append(_Candidate(_horizontal(source, landing), saving, source, landing))
    found.sort(key=lambda c: (c.distance, -c.saving, c.source.index, c.landing.index))
    return found


def _landings(target: Marker, by_index: dict[int, Marker], backward: WeightedGraph) -> list[Marker]:
    """Return the target and nearby markers that walk straight to it."""
    near = [
        by_index[i]
        for i, _ in backward[target.index]
        if _can_land(by_index[i]) and by_index[i].nav_pos.distance_to(target.nav_pos) <= _LANDING_REACH
    ]
    return [target] + near


def _can_land(marker: Marker) -> bool:
    """Return True for markers a rocket jump may land at."""
    return marker.nav_pos is not None and not marker.in_liquid and not is_excluded(marker)


def _can_start(source: Marker, landing: Marker) -> bool:
    """Return True if a jump from source to landing is worth simulating."""
    if source.index == landing.index or not _can_land(source) or landing.index in source.paths:
        return False
    climb = landing.nav_pos.z - source.nav_pos.z
    distance = _horizontal(source, landing)
    return -MAX_DROP <= climb <= MAX_CLIMB and 1.0 < distance <= MAX_RANGE


def _saving(source: Marker, landing: Marker, walk: float) -> float | None:
    """Return the seconds a jump saves over walking, or None if it is not worth it."""
    straight = source.nav_pos.distance_to(landing.nav_pos)
    jump = _horizontal(source, landing) / RUN_SPEED + _JUMP_OVERHEAD
    saving = walk - jump
    if saving < _MIN_SAVING or walk * RUN_SPEED < _MIN_DETOUR * straight:
        return None
    return saving


def _horizontal(a: Marker, b: Marker) -> float:
    """Return the horizontal distance between two markers."""
    return math.hypot(b.nav_pos.x - a.nav_pos.x, b.nav_pos.y - a.nav_pos.y)


def _reversed_walking_graph(markers: list[Marker], by_index: dict[int, Marker]) -> WeightedGraph:
    """Return walking times along existing paths, keyed by destination.

    Rocket jumps are left out. Teleporters take no time.
    """
    backward: WeightedGraph = {m.index: [] for m in markers}
    for marker in markers:
        for slot, dst in enumerate(marker.paths):
            if marker.path_flags.get(slot, 0) & D_ROCKET_JUMP or dst not in by_index:
                continue
            seconds = _path_seconds(marker, by_index[dst])
            backward[dst].append((marker.index, seconds))
    return backward


def _path_seconds(src: Marker, dst: Marker) -> float:
    """Return the time to follow one path at run speed."""
    if "trigger_teleport" == src.classname or src.nav_pos is None or dst.nav_pos is None:
        return 0.0
    return src.nav_pos.distance_to(dst.nav_pos) / RUN_SPEED


def _walk_times_to(goal: int, backward: WeightedGraph) -> dict[int, float]:
    """Return the shortest walking time from every marker to the goal (Dijkstra)."""
    times = {goal: 0.0}
    queue = [(0.0, goal)]
    while queue:
        time, node = heapq.heappop(queue)
        if time > times[node]:
            continue
        for previous, seconds in backward[node]:
            total = time + seconds
            if total < times.get(previous, math.inf):
                times[previous] = total
                heapq.heappush(queue, (total, previous))
    return times
