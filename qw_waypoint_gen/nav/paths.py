"""
:File:      nav/paths.py

:Details:   Builds the Frogbot path graph: classifies marker-to-marker moves
            with the movement simulator, wires teleporters, jump pads and
            lifts, removes dead ends, prunes isolated custom markers, and fills
            the 8 P-slots per marker with D flags.

:Date:      2026-11-07
:Author:    Mick K
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.models import Entity
from qw_waypoint_gen.nav.connectivity import escape_hops, find_trap_links, missing_entries
from qw_waypoint_gen.nav.lifts import Lift
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.parsers.bsp_parser import CONTENTS_LAVA, CONTENTS_SLIME
from qw_waypoint_gen.sim.flight import FlightSimulator
from qw_waypoint_gen.sim.movement import GRAVITY, STEP_HEIGHT, MovementSimulator, MoveResult

# Frogbot D path flags (defs.qc), only the ones this generator emits.
D_ROCKET_JUMP = 512
D_JUMP_LEDGE = 1024
D_VERTICAL_PLATFORM = 2048

MAX_PATHS_PER_MARKER = 8

_DEFAULT_LINK_DISTANCE = 400.0
_NEIGHBOR_LIMIT = 14
_SECTOR_COUNT = 8
# Keeps lifts from using up the path slots of every marker around them.
_MAX_LIFT_LINKS = 4
_MAX_REPAIR_ROUNDS = 4


@dataclass
class NavEdge:
    """Directed traversal candidate between two markers.

    Attributes:
        src: Source marker.
        dst: Destination marker.
        result: Movement classification.
        distance: Straight-line distance between nav positions.
        flags: Extra D flag bits required by this edge.
    """

    src: Marker
    dst: Marker
    result: MoveResult
    distance: float
    flags: int = 0


def build_paths(
    markers: list[Marker],
    sim: MovementSimulator,
    link_distance: float = _DEFAULT_LINK_DISTANCE,
    lifts: Sequence[Lift] = (),
    flight: FlightSimulator | None = None,
) -> list[Marker]:
    """Build the full path graph and fill each marker's P/D slots.

    Steps: classify neighbor moves, wire teleporters, jump pads and lifts,
    drop paths into dead ends, select up to 8 outgoing paths per marker, then
    remove custom markers that ended up isolated and renumber.

    Args:
        markers: Entity markers followed by custom markers, index order.
        sim: Movement simulator.
        link_distance: Maximum straight-line distance for ground links.
        lifts: Usable func_plat lifts.
        flight: Simulator for steering off jump pads; without it pads use the
            unsteered landing point only.

    Returns:
        list[Marker]: Final marker list (isolated customs removed, indices
        contiguous) with paths filled in.
    """
    navigable = [m for m in markers if m.nav_pos is not None and not _in_hazard(m)]
    edges = _classify_edges(navigable, sim, link_distance)
    forced_edges = _teleport_edges(markers, sim) + _push_edges(navigable, sim, flight)
    for lift in lifts:
        forced_edges.extend(_lift_edges(lift, navigable, sim, link_distance))
    edges.extend(forced_edges)

    # Dead ends go before slot selection so they do not waste slots, and again
    # after it because dropping surplus paths can open new one-way regions.
    edges = _select_edges(_without_dead_ends(edges), forced_edges)
    edges = _without_dead_ends(edges)
    markers = _prune_isolated_customs(markers, edges)
    _write_paths(markers, edges)
    return markers


def _links(edges: list[NavEdge]) -> list[tuple[int, int]]:
    """Return edges as (source index, destination index) pairs."""
    return [(e.src.index, e.dst.index) for e in edges]


def _without_dead_ends(edges: list[NavEdge]) -> list[NavEdge]:
    """Drop edges that lead into regions a bot cannot leave again."""
    traps = find_trap_links(_links(edges))
    return [e for e in edges if (e.src.index, e.dst.index) not in traps]


def _in_hazard(marker: Marker) -> bool:
    """Return True for markers standing in slime or lava."""
    return marker.contents in (CONTENTS_SLIME, CONTENTS_LAVA)


def _classify_edges(navigable: list[Marker], sim: MovementSimulator, link_distance: float) -> list[NavEdge]:
    """Classify moves between each marker and its nearest neighbors.

    Teleport trigger markers get no ground exits (entering one teleports you)
    and teleport destinations get no ground entrances (you appear there).

    Args:
        navigable: Markers with a valid nav position.
        sim: Movement simulator.
        link_distance: Maximum link distance.

    Returns:
        list[NavEdge]: Traversable directed edges.
    """
    edges: list[NavEdge] = []
    for src in navigable:
        if src.classname in ("trigger_teleport", "trigger_push"):
            continue
        neighbors = _nearest_neighbors(src, navigable, link_distance)
        for dst, distance in neighbors:
            result = sim.classify_move(src.nav_pos, dst.nav_pos)
            if MoveResult.BLOCKED == result:
                continue
            edges.append(NavEdge(src=src, dst=dst, result=result, distance=distance))
    return edges


def _nearest_neighbors(src: Marker, navigable: list[Marker], link_distance: float) -> list[tuple[Marker, float]]:
    """Return the closest candidate destinations for one source marker."""
    candidates: list[tuple[Marker, float]] = []
    for dst in navigable:
        if dst is src:
            continue
        distance = src.nav_pos.distance_to(dst.nav_pos)
        if distance <= link_distance:
            candidates.append((dst, distance))
    candidates.sort(key=lambda pair: pair[1])
    return candidates[:_NEIGHBOR_LIMIT]


def _teleport_edges(markers: list[Marker], sim: MovementSimulator) -> list[NavEdge]:
    """Create mandatory one-way edges from teleport triggers to destinations.

    Args:
        markers: All markers.
        sim: Movement simulator (unused, kept for interface symmetry).

    Returns:
        list[NavEdge]: One edge per resolvable teleporter.
    """
    destinations_by_targetname: dict[str, Marker] = {}
    for marker in markers:
        if "info_teleport_destination" == marker.classname and marker.entity is not None:
            targetname = marker.entity.properties.get("targetname", "")
            if targetname and targetname not in destinations_by_targetname:
                destinations_by_targetname[targetname] = marker

    edges: list[NavEdge] = []
    for marker in markers:
        if "trigger_teleport" != marker.classname or marker.entity is None:
            continue
        target = marker.entity.properties.get("target", "")
        destination = destinations_by_targetname.get(target)
        if destination is None or destination.nav_pos is None:
            continue
        if marker.nav_pos is None:
            continue
        distance = marker.nav_pos.distance_to(destination.nav_pos)
        edges.append(NavEdge(src=marker, dst=destination, result=MoveResult.WALK, distance=distance))
    return edges


_PUSH_SPEED_SCALE = 10.0
_PUSH_DEFAULT_SPEED = 1000.0
_VERTICAL_PUSH_RADIUS = 256.0
_MIN_PUSH_CLIMB = 45.0
_LANDING_MATCH_RADIUS = 192.0


def _push_edges(
    navigable: list[Marker], sim: MovementSimulator, flight: FlightSimulator | None
) -> list[NavEdge]:
    """Create one-way exit edges for trigger_push jump pads.

    The pad's push velocity is movedir * speed * 10. Pads connect to the
    highest marker a bot can steer onto. When there is none, vertical pads use
    the highest marker near the flight column and angled pads the marker
    nearest the unsteered landing point.

    Args:
        navigable: Markers with nav positions.
        sim: Movement simulator for ballistic flight.
        flight: Simulator for steered flight, if available.

    Returns:
        list[NavEdge]: One edge per resolvable jump pad.
    """
    edges: list[NavEdge] = []
    for marker in navigable:
        if "trigger_push" != marker.classname or marker.entity is None:
            continue
        velocity = _push_velocity(marker.entity)
        if velocity is None:
            continue
        # The trigger center is often below the floor; launch from where the
        # player stands.
        start = marker.nav_pos
        steered = _best_steered_push_target(start, velocity, navigable, flight) if flight is not None else None
        if steered is not None:
            target = steered
        elif velocity.z > 0.0 and abs(velocity.x) < 1.0 and abs(velocity.y) < 1.0:
            target = _best_vertical_push_target(marker, start, velocity.z, navigable)
        else:
            landing = sim.simulate_launch(start, velocity)
            target = _nearest_marker(landing, navigable, marker) if landing is not None else None
        if target is None:
            continue
        edges.append(
            NavEdge(
                src=marker,
                dst=target,
                result=MoveResult.WALK,
                distance=marker.nav_pos.distance_to(target.nav_pos),
            )
        )
    return edges


def _lift_edges(lift: Lift, navigable: list[Marker], sim: MovementSimulator, link_distance: float) -> list[NavEdge]:
    """Create the edges onto and off a lift.

    Follows the hand-made KTX routes: paths onto the lift carry the
    VERTICAL_PLATFORM flag so the bot waits for it, paths off it are plain.
    A lift without both a way on and a way off is left out entirely.

    Args:
        lift: The lift to connect.
        navigable: Markers with nav positions.
        sim: Movement simulator.
        link_distance: Maximum link distance.

    Returns:
        list[NavEdge]: Edges using the lift, nearest exits first.
    """
    boarding: list[NavEdge] = []
    exits: list[NavEdge] = []
    for marker in navigable:
        if marker.classname in ("trigger_teleport", "trigger_push"):
            continue
        distance = marker.nav_pos.distance_to(lift.bottom)
        if distance <= link_distance and lift.boards_from(marker.nav_pos, sim):
            boarding.append(NavEdge(marker, lift.marker, MoveResult.WALK, distance, D_VERTICAL_PLATFORM))
        distance = marker.nav_pos.distance_to(lift.top)
        if distance <= link_distance and lift.exits_to(marker.nav_pos, sim):
            exits.append(NavEdge(lift.marker, marker, MoveResult.WALK, distance))
    if not boarding or not exits:
        return []
    boarding.sort(key=_edge_rank)
    exits.sort(key=_edge_rank)
    return boarding[:_MAX_LIFT_LINKS] + exits[:_MAX_LIFT_LINKS]


def _push_velocity(entity: Entity) -> Vec3 | None:
    """Compute the trigger_push launch velocity from its direction and speed.

    The direction is either "angle" (yaw, or -1 up / -2 down) or "angles"
    (pitch yaw roll), converted like SetMovedir() in subs.qc.
    """
    try:
        speed = float(entity.properties.get("speed", _PUSH_DEFAULT_SPEED))
    except ValueError:
        speed = _PUSH_DEFAULT_SPEED
    try:
        angle = float(entity.properties.get("angle", "0"))
    except ValueError:
        angle = 0.0
    magnitude = speed * _PUSH_SPEED_SCALE
    pitch_yaw = _parse_pitch_yaw(entity.properties.get("angles", ""))
    if "angle" not in entity.properties and pitch_yaw is not None:
        pitch, yaw = (math.radians(value) for value in pitch_yaw)
        return vec3(
            math.cos(pitch) * math.cos(yaw) * magnitude,
            math.cos(pitch) * math.sin(yaw) * magnitude,
            -math.sin(pitch) * magnitude,
        )
    if -1.0 == angle:
        return vec3(0.0, 0.0, magnitude)
    if -2.0 == angle:
        return vec3(0.0, 0.0, -magnitude)
    radians = math.radians(angle)
    return vec3(math.cos(radians) * magnitude, math.sin(radians) * magnitude, 0.0)


def _best_steered_push_target(
    start: Vec3, velocity: Vec3, navigable: list[Marker], flight: FlightSimulator
) -> Marker | None:
    """Return the highest marker a bot can steer onto after a pad launch."""
    if velocity.z <= 0.0:
        return None
    apex = start.z + velocity.z * velocity.z / (2.0 * GRAVITY)
    reach = _VERTICAL_PUSH_RADIUS + math.hypot(velocity.x, velocity.y) * 2.0 * velocity.z / GRAVITY
    candidates: list[tuple[float, float, int, Marker]] = []
    for marker in navigable:
        position = marker.nav_pos
        if position is None or marker.classname in ("trigger_teleport", "trigger_push"):
            continue
        horizontal = math.hypot(position.x - start.x, position.y - start.y)
        if horizontal <= reach and start.z + _MIN_PUSH_CLIMB < position.z <= apex:
            candidates.append((-position.z, horizontal, marker.index, marker))
    candidates.sort(key=lambda entry: entry[:3])
    return next((m for *_, m in candidates if flight.reaches(start, velocity, m.nav_pos)), None)


def _parse_pitch_yaw(angles: str) -> tuple[float, float] | None:
    """Parse the pitch and yaw of an "angles" key, or None if malformed."""
    try:
        pitch, yaw, _ = (float(value) for value in angles.split())
    except ValueError:
        return None
    return pitch, yaw


def _best_vertical_push_target(pad: Marker, start: Vec3, vz: float, navigable: list[Marker]) -> Marker | None:
    """Pick the ledge marker a vertical jump pad is meant to reach."""
    apex = start.z + vz * vz / (2.0 * 800.0)
    best: Marker | None = None
    best_key = (-1e9, -1e9)
    for candidate in navigable:
        if candidate is pad or candidate.nav_pos is None:
            continue
        if "trigger_push" == candidate.classname:
            continue
        dx = candidate.nav_pos.x - start.x
        dy = candidate.nav_pos.y - start.y
        horizontal = (dx * dx + dy * dy) ** 0.5
        if horizontal > _VERTICAL_PUSH_RADIUS:
            continue
        z = candidate.nav_pos.z
        if z <= start.z + _MIN_PUSH_CLIMB or z > apex + 45.0:
            continue
        key = (z, -horizontal)
        if key > best_key:
            best_key = key
            best = candidate
    return best


def _nearest_marker(position: Vec3, navigable: list[Marker], exclude: Marker) -> Marker | None:
    """Return the marker closest to a position within the landing radius."""
    best: Marker | None = None
    best_distance = _LANDING_MATCH_RADIUS
    for candidate in navigable:
        if candidate is exclude or candidate.nav_pos is None:
            continue
        if candidate.classname in ("trigger_teleport", "trigger_push"):
            continue
        distance = candidate.nav_pos.distance_to(position)
        if distance < best_distance:
            best_distance = distance
            best = candidate
    return best


def _prune_isolated_customs(markers: list[Marker], edges: list[NavEdge]) -> list[Marker]:
    """Remove custom markers with no edges and renumber the survivors.

    Entity markers always keep their index (numbering is fixed by spawn
    order); custom markers are renumbered contiguously after them.

    Args:
        markers: Full marker list.
        edges: Candidate edge list.

    Returns:
        list[Marker]: Marker list without isolated custom markers.
    """
    connected: set[int] = set()
    for edge in edges:
        connected.add(id(edge.src))
        connected.add(id(edge.dst))

    kept = [m for m in markers if not m.is_custom or id(m) in connected]
    next_custom = sum(1 for m in kept if not m.is_custom) + 1
    for marker in kept:
        if marker.is_custom:
            marker.index = next_custom
            next_custom += 1
    return kept


def _select_edges(edges: list[NavEdge], forced_edges: list[NavEdge]) -> list[NavEdge]:
    """Select up to 8 outgoing edges per marker.

    The edge that leads back to the main area is kept first, then forced edges
    (teleporters, jump pads, lifts) and edges that are the only way into some
    area. Remaining slots are filled by preference (walk before jump, near
    before far) with directional diversity so all 8 slots do not point the
    same way.

    Args:
        edges: All candidate edges (including forced edges).
        forced_edges: The forced teleporter/jump-pad/lift edges.

    Returns:
        list[NavEdge]: Selected edges, grouped by source in slot order.
    """
    hops = set(escape_hops(_links(edges)).items())
    required = set(_links(forced_edges)) | hops
    selected = _trim_to_slots(edges, hops, required)
    for _ in range(_MAX_REPAIR_ROUNDS):
        missing = missing_entries(_links(edges), _links(selected))
        if missing <= required:
            break
        required |= missing
        selected = _trim_to_slots(edges, hops, required)
    return selected


def _trim_to_slots(
    edges: list[NavEdge], hops: set[tuple[int, int]], required: set[tuple[int, int]]
) -> list[NavEdge]:
    """Fill every marker's slots once, required links first.

    Args:
        edges: All candidate edges.
        hops: Links leading back to the main area; these outrank all others.
        required: Links to keep if at all possible, including the hops.

    Returns:
        list[NavEdge]: Selected edges, grouped by source in slot order.
    """
    outgoing: dict[int, list[NavEdge]] = {}
    for edge in edges:
        outgoing.setdefault(edge.src.index, []).append(edge)

    selected: list[NavEdge] = []
    for candidates in outgoing.values():
        candidates.sort(key=_edge_rank)
        first = [e for e in candidates if (e.src.index, e.dst.index) in required]
        first.sort(key=lambda e: (e.src.index, e.dst.index) not in hops)
        optional = [e for e in candidates if (e.src.index, e.dst.index) not in required]
        selected.extend(_pick_slots(first, optional))
    return selected


def _pick_slots(required: list[NavEdge], optional: list[NavEdge]) -> list[NavEdge]:
    """Fill one marker's slots: required edges, new directions, then the rest."""
    used_sectors: set[int] = set()
    diverse: list[NavEdge] = []
    deferred: list[NavEdge] = []
    for edge in optional:
        sector = _direction_sector(edge)
        (deferred if sector in used_sectors else diverse).append(edge)
        used_sectors.add(sector)

    chosen: dict[int, NavEdge] = {}
    for edge in required + diverse + deferred:
        if len(chosen) >= MAX_PATHS_PER_MARKER:
            break
        chosen.setdefault(edge.dst.index, edge)
    return list(chosen.values())


def _write_paths(markers: list[Marker], edges: list[NavEdge]) -> None:
    """Store the selected edges in each marker's path and flag slots."""
    for marker in markers:
        marker.paths = []
        marker.path_flags = {}
    for edge in edges:
        flags = _path_flags(edge)
        if flags:
            edge.src.path_flags[len(edge.src.paths)] = flags
        edge.src.paths.append(edge.dst.index)


def _edge_rank(edge: NavEdge) -> tuple[int, float]:
    """Sort key: walking beats falling beats jumping, then distance."""
    priority = {
        MoveResult.WALK: 0,
        MoveResult.SWIM: 0,
        MoveResult.WALK_WITH_FALL: 1,
        MoveResult.JUMP: 2,
    }[edge.result]
    return priority, edge.distance


def _direction_sector(edge: NavEdge) -> int:
    """Bucket an edge's horizontal direction into one of 8 sectors."""
    dx = edge.dst.nav_pos.x - edge.src.nav_pos.x
    dy = edge.dst.nav_pos.y - edge.src.nav_pos.y
    angle = math.atan2(dy, dx)
    sector = int(((angle + math.pi) / (2.0 * math.pi)) * _SECTOR_COUNT)
    return min(sector, _SECTOR_COUNT - 1)


def _path_flags(edge: NavEdge) -> int:
    """Return the D flag value for an edge (0 when no flag is needed).

    Upward jumps get JUMP_LEDGE so the bot commits to the jump. Ordinary
    walking, swimming, and small drops need no flags; the bot handles gap
    jumps automatically.
    """
    if MoveResult.JUMP == edge.result:
        dz = edge.dst.nav_pos.z - edge.src.nav_pos.z
        if dz > STEP_HEIGHT:
            return edge.flags | D_JUMP_LEDGE
    return edge.flags
