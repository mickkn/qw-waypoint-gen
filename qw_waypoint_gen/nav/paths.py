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

import logging
import math
from collections.abc import Callable, Sequence

from qw_waypoint_gen.nav.backbone import simplify_backbone
from qw_waypoint_gen.nav.connectivity import escape_hops, find_trap_links, missing_entries
from qw_waypoint_gen.nav.edges import D_JUMP_LEDGE, D_VERTICAL_PLATFORM, NavEdge
from qw_waypoint_gen.nav.jump_pads import JumpPad, pad_edges
from qw_waypoint_gen.nav.lifts import Lift
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.nav.reliability import without_stuck_paths
from qw_waypoint_gen.parsers.bsp_parser import CONTENTS_LAVA, CONTENTS_SLIME
from qw_waypoint_gen.sim.bot_run import BotRunSimulator
from qw_waypoint_gen.sim.flight import FlightSimulator
from qw_waypoint_gen.sim.movement import STEP_HEIGHT, MovementSimulator, MoveResult

MAX_PATHS_PER_MARKER = 8

_DEFAULT_LINK_DISTANCE = 400.0
_NEIGHBOR_LIMIT = 24
# Gaps can be jumped from a run-up, so markers on either side may be further
# apart than ordinary links; these longer links must be run and jumped.
_GAP_REACH = 1.5
_SECTOR_COUNT = 8
# Keeps lifts from using up the path slots of every marker around them.
_MAX_LIFT_LINKS = 4
_MAX_REPAIR_ROUNDS = 4
_SPARSE_MAX_DETOUR = 1.25
_LOG = logging.getLogger(__name__)


def build_paths(
    markers: list[Marker],
    sim: MovementSimulator,
    link_distance: float = _DEFAULT_LINK_DISTANCE,
    lifts: Sequence[Lift] = (),
    pads: Sequence[JumpPad] = (),
    flight: FlightSimulator | None = None,
    sparse_paths: bool = False,
    route_backbone: bool = False,
    progress: Callable[[str, int, int], None] | None = None,
    stage: Callable[[str], None] | None = None,
) -> list[Marker]:
    """Build the full path graph and fill each marker's P/D slots.

    Steps: classify neighbor moves, drop the ones bots get stuck on, wire teleporters, jump pads and lifts,
    drop paths into dead ends, select up to 8 outgoing paths per marker, then
    remove custom markers that ended up isolated and renumber.

    Args:
        markers: Entity markers followed by custom markers, index order.
        sim: Movement simulator.
        link_distance: Maximum straight-line distance for ground links.
        lifts: Usable func_plat lifts.
        pads: Usable trigger_push jump pads; these need a flight simulator.
        flight: Simulator for flying off jump pads and test-running paths;
            without it both are skipped.
        sparse_paths: Remove ordinary walk links with a short two-link walk alternative.
        route_backbone: Experimentally simplify custom markers and ordinary walking links.
        progress: Optional callback receiving a phase and completed/total work units.
        stage: Optional callback receiving an indeterminate processing phase.

    Returns:
        list[Marker]: Final marker list (isolated customs removed, indices
        contiguous) with paths filled in.
    """
    navigable = [m for m in markers if m.nav_pos is not None and not _is_untouchable(m) and not _in_hazard(m)]
    bot = BotRunSimulator(sim, flight) if flight is not None else None
    classify_progress = (
        (lambda done, total: progress("Classifying markers", done, total)) if progress is not None else None
    )
    reliability_progress = (
        (lambda done, total: progress("Testing candidate links", done, total)) if progress is not None else None
    )
    edges = _classify_edges(navigable, sim, link_distance, bot, classify_progress)
    if bot is not None:
        edges = without_stuck_paths(edges, navigable, bot, reliability_progress)
    if stage is not None:
        stage("Finalizing paths")
    forced_edges = _teleport_edges(markers, sim)
    if flight is not None:
        for pad in pads:
            forced_edges.extend(pad_edges(pad, navigable, sim, flight))
    for lift in lifts:
        forced_edges.extend(_lift_edges(lift, navigable, sim, link_distance))
    edges.extend(forced_edges)

    # Dead ends go before slot selection so they do not waste slots, and again
    # after it because dropping surplus paths can open new one-way regions.
    edges = _select_edges(_without_dead_ends(edges), forced_edges)
    edges = _without_dead_ends(edges)
    if route_backbone:
        markers, edges = simplify_backbone(markers, edges, forced_edges)
    elif sparse_paths:
        edges = _sparsify_walk_edges(edges, forced_edges)
    markers = _prune_isolated_customs(markers, edges)
    _write_paths(markers, edges)
    return markers


def _sparsify_walk_edges(edges: list[NavEdge], forced_edges: list[NavEdge]) -> list[NavEdge]:
    """Remove redundant walks without losing directed reachability or special paths."""
    protected = {edge.link for edge in forced_edges}
    protected.update(edge.link for edge in edges if edge.result != MoveResult.WALK or edge.flags)
    walks: dict[int, dict[int, NavEdge]] = {}
    for edge in edges:
        if edge.link not in protected:
            walks.setdefault(edge.src.index, {})[edge.dst.index] = edge

    removed: set[tuple[int, int]] = set()
    candidates = sorted(
        (edge for outgoing in walks.values() for edge in outgoing.values()),
        key=lambda edge: (-edge.distance, edge.src.index, edge.dst.index),
    )
    for edge in candidates:
        src, dst = edge.link
        if any(
            dst in walks.get(via, {})
            and first.distance + walks[via][dst].distance <= edge.distance * _SPARSE_MAX_DETOUR
            for via, first in walks[src].items() if via != dst
        ):
            del walks[src][dst]
            removed.add(edge.link)
    return [edge for edge in edges if edge.link not in removed]


def _links(edges: list[NavEdge]) -> list[tuple[int, int]]:
    """Return edges as (source index, destination index) pairs."""
    return [(e.src.index, e.dst.index) for e in edges]


def _without_dead_ends(edges: list[NavEdge]) -> list[NavEdge]:
    """Drop edges that lead into regions a bot cannot leave again."""
    traps = find_trap_links(_links(edges))
    return [e for e in edges if (e.src.index, e.dst.index) not in traps]


def _is_untouchable(marker: Marker) -> bool:
    """Return True for markers a running bot never registers touching."""
    return marker.airborne or "trigger_push" == marker.classname


def _in_hazard(marker: Marker) -> bool:
    """Return True for markers standing in slime or lava."""
    return marker.contents in (CONTENTS_SLIME, CONTENTS_LAVA)


def _classify_edges(
    navigable: list[Marker], sim: MovementSimulator, link_distance: float, bot: BotRunSimulator | None,
    progress: Callable[[int, int], None] | None = None,
) -> list[NavEdge]:
    """Classify moves between each marker and its nearest neighbors.

    Teleport trigger markers get no ground exits (entering one teleports you).
    Moves a player cannot make from a standstill still count when a bot gets
    there by running up to a gap and jumping it.

    Args:
        navigable: Markers with a valid nav position.
        sim: Movement simulator.
        link_distance: Maximum link distance.
        bot: Bot movement simulator, if available.
        progress: Optional callback receiving completed and total markers.

    Returns:
        list[NavEdge]: Traversable directed edges.
    """
    edges: list[NavEdge] = []
    if progress is not None and navigable:
        progress(0, len(navigable))
    for count, src in enumerate(navigable, 1):
        if count == 1 or count % 25 == 0 or count == len(navigable):
            _LOG.info("Classifying paths: marker %d/%d, %d candidate links", count, len(navigable), len(edges))
        if "trigger_teleport" != src.classname:
            reach = link_distance * _GAP_REACH if bot is not None else link_distance
            for dst, distance in _nearest_neighbors(src, navigable, reach):
                far = distance > link_distance
                result = MoveResult.BLOCKED if far else sim.classify_move(src.nav_pos, dst.nav_pos)
                if MoveResult.BLOCKED == result and _bot_gets_there(src, dst, bot, far):
                    result = MoveResult.JUMP
                if MoveResult.BLOCKED == result:
                    continue
                edges.append(NavEdge(src=src, dst=dst, result=result, distance=distance))
        if progress is not None and (count == 1 or count % 25 == 0 or count == len(navigable)):
            progress(count, len(navigable))
    return edges


def _bot_gets_there(src: Marker, dst: Marker, bot: BotRunSimulator | None, far: bool) -> bool:
    """Return True if a bot running from src arrives at dst.

    Beyond the normal link distance only moves across a gap count, for which
    there is no nearer marker on the far side to link to instead.
    """
    if bot is None or src.in_liquid or dst.in_liquid or src.nav_pos is None or dst.nav_pos is None:
        return False
    if far:
        return bot.jumps_gap(src.nav_pos, dst.nav_pos)
    return bot.arrives(src.nav_pos, dst.nav_pos, False, liquid_arrives=False)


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
        if "trigger_teleport" == marker.classname:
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

    kept = [m for m in markers if not m.is_custom or m.keep or id(m) in connected]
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
