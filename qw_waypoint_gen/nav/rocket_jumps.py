"""
:File:      nav/rocket_jumps.py

:Details:   Finds rocket jumps to items a bot cannot reach from the main area on
            foot and adds them to the path graph as ROCKET_JUMP paths.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

import math
from collections.abc import Iterator

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.nav.connectivity import largest_region, reachable_from
from qw_waypoint_gen.nav.edges import D_ROCKET_JUMP
from qw_waypoint_gen.nav.goals import goal_rank
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.nav.paths import MAX_PATHS_PER_MARKER
from qw_waypoint_gen.sim.movement import RUN_SPEED, STEP_HEIGHT, MovementSimulator
from qw_waypoint_gen.sim.rocket_jump import RocketAim, RocketJumpSimulator

# Envelope of the hand-made KTX rocket jumps, with a little headroom.
MAX_CLIMB = 288.0
MAX_DROP = 64.0
MAX_RANGE = 700.0

# KTX starts the jump anywhere within 100 units of the source marker, on either
# side of it, so an aim has to work from most of these distances along the run.
_START_OFFSETS = (12.0, -20.0, 25.0, -40.0, 40.0, -60.0, 60.0)
_MIN_STARTS = 3
_MIN_SUCCESS_SHARE = 0.75
# KTX fires once the run is within about 37 degrees of the target, so a bot
# coming round a corner jumps while still running at an angle.
_RUN_DEVIATIONS = (0.0, -20.0, 20.0)
# Optional jumps must also survive the widest angle KTX fires at, so a bot
# never lands in lava taking a shortcut it did not need.
_STRICT_RUN_DEVIATIONS = (0.0, -20.0, 20.0, -35.0, 35.0)
# KTX starts a rocket jump at anything above 90% of sv_maxspeed (320).
_RUN_SPEEDS = (RUN_SPEED,)
_STRICT_RUN_SPEEDS = (RUN_SPEED, 0.9 * RUN_SPEED)

# 78.25 is the KTX default pitch. Yaw is relative to the direction of travel;
# firing backwards adds forward speed.
_PITCHES = (78.25, 72.0, 65.0, 57.0, 50.0, 42.0, 35.0)
_RELATIVE_YAWS = (180.0, 0.0, 150.0, 210.0)

# Search limits per item, nearest candidates first.
_MAX_ENTRIES = 5
_MAX_SOURCES = 12

_EXCLUDED_CLASSNAMES = ("trigger_teleport", "trigger_push", "door")

Graph = dict[int, list[int]]


def add_rocket_jumps(markers: list[Marker], movement: MovementSimulator, flight: RocketJumpSimulator) -> int:
    """Add rocket jumps to items outside the main area.

    Only items with an ordinary way back to the main area qualify: a bot may
    be out of rockets or health once it is up there, so a rocket jump is never
    the only way out. One jump is added per group of items it opens up.

    Args:
        markers: Final markers with paths filled in; modified in place.
        movement: Movement simulator for run-up checks.
        flight: Rocket jump simulator.

    Returns:
        int: Number of rocket jump paths added.
    """
    by_index = {m.index: m for m in markers}
    forward: Graph = {m.index: list(m.paths) for m in markers}
    backward: Graph = {m.index: [] for m in markers}
    for index, targets in forward.items():
        for target in targets:
            backward[target].append(index)
    main_area = largest_region((a, b) for a, targets in forward.items() for b in targets)
    can_return = reachable_from(backward, main_area)

    items = [
        m
        for m in markers
        if m.index in can_return and m.index not in main_area and m.classname.startswith(("item_", "weapon_"))
    ]
    items.sort(key=lambda m: (goal_rank(m), m.index))
    opened: set[int] = set()
    added = 0
    for item in items:
        if item.index in opened:
            continue
        entries = [by_index[i] for i in _ordered_entries(backward, item.index, main_area)]
        landing = _connect(entries, markers, main_area, movement, flight)
        if landing is not None:
            opened |= reachable_from(forward, {landing.index})
            added += 1
    return added


def _ordered_entries(backward: Graph, item: int, main_area: set[int]) -> list[int]:
    """Return the item and the markers leading to it, closest first."""
    order = [item]
    for node in order:
        order.extend(n for n in backward[node] if n not in order and n not in main_area)
    return order[:_MAX_ENTRIES]


def _connect(
    entries: list[Marker],
    markers: list[Marker],
    main_area: set[int],
    movement: MovementSimulator,
    flight: RocketJumpSimulator,
) -> Marker | None:
    """Add the most reliable rocket jump from the main area to any entry.

    Args:
        entries: Acceptable landing markers, in order of preference.
        markers: All markers.
        main_area: Indices of markers the jump may start from.
        movement: Movement simulator for run-up checks.
        flight: Rocket jump simulator.

    Returns:
        Marker | None: The landing marker, or None when no jump is reliable.
    """
    for entry in entries:
        if entry.nav_pos is None or entry.in_liquid or is_excluded(entry):
            continue
        best: tuple[float, Marker, RocketAim] | None = None
        for source in _sources(entry.nav_pos, markers, main_area):
            if source.nav_pos is None:
                continue
            found = best_aim(source.nav_pos, entry.nav_pos, movement, flight)
            if found is not None and (best is None or found[0] > best[0]):
                best = (found[0], source, found[1])
            if best is not None and best[0] >= 1.0:
                break
        if best is not None:
            add_path(best[1], entry, best[2], markers)
            return entry
    return None


def is_excluded(marker: Marker) -> bool:
    """Return True for markers a rocket jump can neither start nor end at."""
    return marker.on_jump_pad or marker.classname in _EXCLUDED_CLASSNAMES


def _sources(target: Vec3, markers: list[Marker], main_area: set[int]) -> list[Marker]:
    """Return main-area markers a jump to the target could start from."""
    candidates: list[tuple[float, int, Marker]] = []
    for marker in markers:
        position = marker.nav_pos
        if marker.index not in main_area or position is None or marker.in_liquid:
            continue
        if is_excluded(marker):
            continue
        climb = target.z - position.z
        distance = math.hypot(target.x - position.x, target.y - position.y)
        if -MAX_DROP <= climb <= MAX_CLIMB and 1.0 < distance <= MAX_RANGE:
            candidates.append((distance, marker.index, marker))
    candidates.sort(key=lambda entry: entry[:2])
    usable = (m for _, _, m in candidates if has_free_slot(m, markers))
    return [m for _, m in zip(range(_MAX_SOURCES), usable)]


def best_aim(
    source: Vec3, target: Vec3, movement: MovementSimulator, flight: RocketJumpSimulator, strict: bool = False
) -> tuple[float, RocketAim] | None:
    """Find the aim that lands from the largest share of start points.

    Args:
        source: Standing origin of the marker the jump starts from.
        target: Standing origin of the marker to reach.
        movement: Movement simulator for run-up checks.
        flight: Rocket jump simulator.
        strict: Also try the slowest run and widest run angle KTX accepts,
            and only accept an aim that lands every time.

    Returns:
        tuple[float, RocketAim] | None: Success share and aim, or None when no
        aim is reliable enough.
    """
    points = list(_start_points(source, target, movement))
    if len(points) < _MIN_STARTS:
        return None
    speeds = _STRICT_RUN_SPEEDS if strict else _RUN_SPEEDS
    deviations = _STRICT_RUN_DEVIATIONS if strict else _RUN_DEVIATIONS
    starts = [
        (point, _run_heading(source, target, deviation), speed)
        for point in points
        for deviation in deviations
        for speed in speeds
    ]
    min_share = 1.0 if strict else _MIN_SUCCESS_SHARE
    travel_yaw = math.degrees(math.atan2(target.y - source.y, target.x - source.x))
    best: tuple[float, RocketAim] | None = None
    for pitch in _PITCHES:
        for relative_yaw in _RELATIVE_YAWS:
            aim = RocketAim(pitch, _ktx_yaw(travel_yaw + relative_yaw))
            share = _success_share(starts, target, aim, flight, min_share)
            if share >= 1.0:
                return share, aim
            if share >= min_share and (best is None or share > best[0]):
                best = (share, aim)
    return best


def _success_share(
    starts: list[tuple[Vec3, Vec3, float]],
    target: Vec3,
    aim: RocketAim,
    flight: RocketJumpSimulator,
    min_share: float,
) -> float:
    """Return the share of (start, heading, speed) runs that land, or 0 once it is too low."""
    allowed_misses = int(len(starts) * (1.0 - min_share))
    misses = 0
    for start, heading, speed in starts:
        if not flight.lands_at(start, target, aim, heading, speed):
            misses += 1
            if misses > allowed_misses:
                return 0.0
    return 1.0 - misses / len(starts)


def _start_points(source: Vec3, target: Vec3, movement: MovementSimulator) -> Iterator[Vec3]:
    """Yield level standing positions along the run-up through the source."""
    dx, dy = target.x - source.x, target.y - source.y
    distance = math.hypot(dx, dy)
    raised = vec3(source.x, source.y, source.z + 1.0)
    for offset in _START_OFFSETS:
        probe = vec3(source.x + dx / distance * offset, source.y + dy / distance * offset, source.z + 1.0)
        if not movement.has_clear_line(raised, probe):
            continue
        ground = movement.snap_to_ground(probe)
        if ground is not None and not ground.in_liquid and abs(ground.origin.z - source.z) <= STEP_HEIGHT:
            yield ground.origin


def _run_heading(source: Vec3, target: Vec3, deviation: float) -> Vec3:
    """Return the run direction from source to target turned by deviation degrees."""
    angle = math.atan2(target.y - source.y, target.x - source.x) + math.radians(deviation)
    return vec3(math.cos(angle), math.sin(angle), 0.0)


def _ktx_yaw(yaw: float) -> float:
    """Normalize a yaw to (0, 360]; KTX ignores yaws that are not positive."""
    rounded = round(yaw % 360.0, 1)
    return rounded if rounded > 0.0 else 360.0


def has_free_slot(marker: Marker, markers: list[Marker]) -> bool:
    """Return True if a path can be added without disconnecting anything."""
    return len(marker.paths) < MAX_PATHS_PER_MARKER or _spare_slot(marker, markers) is not None


def _spare_slot(marker: Marker, markers: list[Marker]) -> int | None:
    """Return the last slot whose removal leaves every marker reachable."""
    forward: Graph = {m.index: list(m.paths) for m in markers}
    for slot in reversed(range(len(marker.paths))):
        if slot in marker.path_flags:
            continue
        dropped = marker.paths[slot]
        forward[marker.index] = [dst for dst in marker.paths if dst != dropped]
        if dropped in reachable_from(forward, {marker.index}):
            return slot
    return None


def add_path(source: Marker, target: Marker, aim: RocketAim, markers: list[Marker]) -> None:
    """Store a rocket jump path, replacing a redundant path if slots are full."""
    slot = len(source.paths)
    if slot >= MAX_PATHS_PER_MARKER:
        spare = _spare_slot(source, markers)
        if spare is None:
            return
        slot = spare
        source.paths[slot] = target.index
    else:
        source.paths.append(target.index)
    source.path_flags[slot] = D_ROCKET_JUMP
    source.rocket_aims[slot] = aim
