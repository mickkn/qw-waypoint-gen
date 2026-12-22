"""
:File:      nav/reliability.py

:Details:   Drops paths that a player could take but a KTX bot gets stuck on.
            Bots turn for the next marker at the edge of the current one, so a
            path has to work from all around its source marker and not only
            from the middle of it.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable

from qw_waypoint_gen.geom.vector import Vec3
from qw_waypoint_gen.nav.connectivity import largest_region, missing_entries
from qw_waypoint_gen.nav.edges import D_JUMP_LEDGE, NavEdge
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.sim.bot_run import BotRunSimulator
from qw_waypoint_gen.sim.movement import STEP_HEIGHT, MoveResult

# Share of starting positions a path must work from to be used freely.
_MIN_RELIABILITY = 0.75
# Markers further apart than this cannot have overlapping touch areas.
_NEIGHBOR_RADIUS = 170.0
_LOG = logging.getLogger(__name__)

Link = tuple[int, int]


def without_stuck_paths(
    edges: list[NavEdge], navigable: list[Marker], bot: BotRunSimulator,
    progress: Callable[[int, int], None] | None = None,
) -> list[NavEdge]:
    """Drop the paths a bot gets stuck on.

    Paths that fail from the middle of their marker are always dropped. Paths
    that only fail from some positions are kept when they are the only
    connection to or from a part of the main area.

    Args:
        edges: Running and jumping paths; JUMP_LEDGE is added where needed.
        navigable: All markers with nav positions.
        bot: Bot movement simulator.
        progress: Optional callback receiving completed and total candidate links.

    Returns:
        list[NavEdge]: The remaining paths, in their original order.
    """
    starts: dict[int, list[Vec3]] = {}
    scores: dict[Link, float] = {}
    if progress is not None and edges:
        progress(0, len(edges))
    for count, edge in enumerate(edges, 1):
        if count == 1 or count % 250 == 0 or count == len(edges):
            _LOG.info("Testing path reliability: %d/%d candidate links", count, len(edges))
        if edge.src.index not in starts:
            starts[edge.src.index] = _start_positions(edge.src, navigable, bot)
        scores[edge.link] = _score(edge, starts[edge.src.index], bot)
        if progress is not None and (count == 1 or count % 250 == 0 or count == len(edges)):
            progress(count, len(edges))

    usable = [e.link for e in edges if scores[e.link] > 0.0]
    reliable = [link for link in usable if scores[link] >= _MIN_RELIABILITY]
    kept = set(reliable) | _needed(usable, reliable)
    return [e for e in edges if e.link in kept]


def _start_positions(marker: Marker, navigable: list[Marker], bot: BotRunSimulator) -> list[Vec3]:
    """Return the positions around a marker to test its paths from."""
    position = marker.nav_pos
    if position is None:
        return []
    others = [other.nav_pos for other in navigable if other is not marker and other.nav_pos is not None]
    return bot.start_positions(position, [p for p in others if p.distance_to(position) < _NEIGHBOR_RADIUS])


def _score(edge: NavEdge, starts: list[Vec3], bot: BotRunSimulator) -> float:
    """Rate a path from 0 (fails from the marker itself) to 1 (always works)."""
    if edge.src.in_liquid or edge.dst.in_liquid:
        return 1.0  # swimming is not simulated
    target = edge.dst.nav_pos
    if target is None or not starts:
        return 0.0
    if MoveResult.JUMP == edge.result and target.z - starts[0].z > STEP_HEIGHT:
        return _success_rate(target, starts, bot, True)
    score = _success_rate(target, starts, bot, False)
    if score < _MIN_RELIABILITY:
        # A dip on the way needs the jump flag to get back out of.
        with_jump = _success_rate(target, starts, bot, True)
        if with_jump > score:
            edge.flags |= D_JUMP_LEDGE
            return with_jump
    return score


def _success_rate(target: Vec3, starts: list[Vec3], bot: BotRunSimulator, jump_ledge: bool) -> float:
    """Return the share of starts that arrive, or 0 if the marker itself fails.

    Testing stops once the path can no longer count as reliable, so a lower
    share is only a lower bound.
    """
    if not bot.arrives(starts[0], target, jump_ledge):
        return 0.0
    allowed_failures = int((1.0 - _MIN_RELIABILITY) * len(starts))
    failures = 0
    for start in starts[1:]:
        failures += not bot.arrives(start, target, jump_ledge)
        if failures > allowed_failures:
            break
    return (len(starts) - failures) / len(starts) if failures <= allowed_failures else 1.0 / len(starts)


def _needed(usable: Iterable[Link], reliable: Iterable[Link]) -> set[Link]:
    """Return unreliable links that cannot be missed.

    Those are the only ways into or out of part of the main area, and all
    links outside it, where there is little choice to begin with.
    """
    usable, reliable = set(usable), set(reliable)
    entries = missing_entries(usable, reliable)
    exits = missing_entries(_reversed(usable), _reversed(reliable))
    core = largest_region(usable)
    outside = {(a, b) for a, b in usable if a not in core or b not in core}
    return entries | _reversed(exits) | outside


def _reversed(links: Iterable[Link]) -> set[Link]:
    """Return the links pointing the other way."""
    return {(b, a) for a, b in links}
