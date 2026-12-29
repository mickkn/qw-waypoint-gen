"""Simplify a validated waypoint graph into a smaller route backbone."""

from __future__ import annotations

import heapq
import logging
from collections.abc import Iterable

from qw_waypoint_gen.nav.edges import NavEdge
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.sim.movement import MoveResult

_LOG = logging.getLogger(__name__)
_MAX_COVERAGE_DISTANCE = 220.0
_MAX_COVERAGE_HEIGHT = 18.0
_MAX_MARKER_DETOUR = 2.0
_MAX_LINK_DETOUR = 2.0


def _walk(edge: NavEdge) -> bool:
    return edge.result == MoveResult.WALK and not edge.flags


def _within_distance(
    adjacency: dict[int, dict[int, NavEdge]], start: int, target: int, limit: float, excluded: int | None = None,
) -> bool:
    """Find a bounded, ordinary walking route without traversing excluded."""
    distances = {start: 0.0}
    pending = [(0.0, start)]
    while pending:
        distance, node = heapq.heappop(pending)
        if distance > limit:
            break
        if distance > distances[node]:
            continue
        if node == target:
            return True
        for destination, edge in adjacency.get(node, {}).items():
            if destination == excluded:
                continue
            length = distance + edge.distance
            if length <= limit and length < distances.get(destination, float("inf")):
                distances[destination] = length
                heapq.heappush(pending, (length, destination))
    return False


def simplify_backbone(
    markers: list[Marker], edges: list[NavEdge], forced_edges: Iterable[NavEdge],
) -> tuple[list[Marker], list[NavEdge]]:
    """Remove redundant ordinary markers and links without inventing traversal edges."""
    protected = {edge.link for edge in forced_edges}
    protected.update(edge.link for edge in edges if not _walk(edge))
    protected_nodes = {index for link in protected for index in link}
    adjacency: dict[int, dict[int, NavEdge]] = {}
    incoming: dict[int, dict[int, NavEdge]] = {}
    for edge in edges:
        if edge.link not in protected:
            adjacency.setdefault(edge.src.index, {})[edge.dst.index] = edge
            incoming.setdefault(edge.dst.index, {})[edge.src.index] = edge

    active = {marker.index: marker for marker in markers}
    candidates = [
        marker for marker in markers
        if marker.is_custom and not marker.keep and not marker.airborne and not marker.on_jump_pad
        and not marker.in_liquid and marker.nav_pos is not None and marker.index not in protected_nodes
    ]
    candidates.sort(key=lambda marker: (
        -len(adjacency.get(marker.index, {})) - len(incoming.get(marker.index, {})), marker.index,
    ))
    coverage: dict[int, set[int]] = {}
    for marker in candidates:
        assert marker.nav_pos is not None
        neighbors = adjacency.get(marker.index, {}).keys() & incoming.get(marker.index, {}).keys()
        coverage[marker.index] = set()
        for index in neighbors:
            position = active[index].nav_pos
            if (position is not None and abs(position.z - marker.nav_pos.z) <= _MAX_COVERAGE_HEIGHT
                    and marker.nav_pos.distance_to(position) <= _MAX_COVERAGE_DISTANCE):
                coverage[marker.index].add(index)
    removed: set[int] = set()
    for marker in candidates:
        node = marker.index
        sources = incoming.get(node, {})
        destinations = adjacency.get(node, {})
        if not sources or not destinations or marker.nav_pos is None:
            continue
        if not all(coverage[index] & (active.keys() - {node}) for index in removed | {node}):
            continue
        if not all(
            source == destination or _within_distance(
                adjacency, source, destination, _MAX_MARKER_DETOUR * (enter.distance + leave.distance), node,
            )
            for source, enter in sources.items() for destination, leave in destinations.items()
        ):
            continue
        for source in sources:
            del adjacency[source][node]
        for destination in destinations:
            del incoming[destination][node]
        adjacency.pop(node, None)
        incoming.pop(node, None)
        del active[node]
        removed.add(node)

    remaining = [edge for edge in edges if edge.src.index not in removed and edge.dst.index not in removed]
    candidates_edges = sorted(
        (edge for edge in remaining if edge.link not in protected),
        key=lambda edge: (-edge.distance, edge.src.index, edge.dst.index),
    )
    removed_links: set[tuple[int, int]] = set()
    for edge in candidates_edges:
        src, dst = edge.link
        del adjacency[src][dst]
        if _within_distance(adjacency, src, dst, edge.distance * _MAX_LINK_DETOUR):
            removed_links.add(edge.link)
        else:
            adjacency[src][dst] = edge
    _LOG.info("Backbone removed %d custom markers and %d redundant links", len(removed), len(removed_links))
    return (
        [marker for marker in markers if marker.index not in removed],
        [edge for edge in remaining if edge.link not in removed_links],
    )
