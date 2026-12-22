"""Tests for simplifying waypoint graphs without inventing traversal edges."""

from __future__ import annotations

import random

from qw_waypoint_gen.geom.vector import vec3
from qw_waypoint_gen.nav.backbone import simplify_backbone
from qw_waypoint_gen.nav.edges import D_VERTICAL_PLATFORM, NavEdge
from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.sim.movement import MoveResult


def _marker(index: int, x: float, y: float = 0, *, custom: bool = True) -> Marker:
    position = vec3(x, y, 24)
    return Marker(index=index, classname="marker", info_pos=position, nav_pos=position, is_custom=custom)


def _edge(a: Marker, b: Marker, *, flags: int = 0, result: MoveResult = MoveResult.WALK) -> NavEdge:
    assert a.nav_pos is not None and b.nav_pos is not None
    return NavEdge(a, b, result, a.nav_pos.distance_to(b.nav_pos), flags)


def _reachable(start: int, edges: list[NavEdge]) -> set[int]:
    visited: set[int] = set()
    pending = [start]
    while pending:
        node = pending.pop()
        if node not in visited:
            visited.add(node)
            pending.extend(edge.dst.index for edge in edges if edge.src.index == node)
    return visited


def test_simplifies_redundant_marker_and_preserves_directed_reachability() -> None:
    markers = [_marker(1, 0, custom=False), _marker(2, 100), _marker(3, 200, custom=False)]
    edges = [_edge(a, b) for a in markers for b in markers if a is not b]
    kept, result = simplify_backbone(markers, edges, [])
    assert [marker.index for marker in kept] == [1, 3]
    assert {edge.link for edge in result} == {(1, 3), (3, 1)}
    for marker in kept:
        assert _reachable(marker.index, result) == (_reachable(marker.index, edges) & {1, 3})


def test_special_edges_and_endpoints_are_never_removed() -> None:
    markers = [_marker(1, 0, custom=False), _marker(2, 100), _marker(3, 200, custom=False)]
    edges = [_edge(a, b) for a in markers for b in markers if a is not b]
    special = _edge(markers[1], markers[2], flags=D_VERTICAL_PLATFORM)
    edges = [edge for edge in edges if edge.link != special.link] + [special]
    kept, result = simplify_backbone(markers, edges, [])
    assert markers[1] in kept
    assert special in result
    forced = _edge(markers[0], markers[1])
    kept, result = simplify_backbone(markers, edges, [forced])
    assert forced.link in {edge.link for edge in result}


def test_one_way_and_long_detour_are_preserved() -> None:
    a, b, c = _marker(1, 0, custom=False), _marker(2, 100), _marker(3, 200, custom=False)
    edges = [_edge(a, b), _edge(b, c)]
    kept, result = simplify_backbone([a, b, c], edges, [])
    assert b in kept
    assert {edge.link for edge in result} == {(1, 2), (2, 3)}

    d = _marker(4, 100, 300, custom=False)
    edges = [_edge(a, c), _edge(a, d), _edge(d, c)]
    _, result = simplify_backbone([a, c, d], edges, [])
    assert (1, 3) in {edge.link for edge in result}


def test_no_marker_removed_when_nearest_is_on_different_floor() -> None:
    a, b, c = _marker(1, 0, custom=False), _marker(2, 100), _marker(3, 200, custom=False)
    b.nav_pos = vec3(100, 0, 100)
    edges = [_edge(a, b), _edge(b, c), _edge(a, c)]
    kept, _ = simplify_backbone([a, b, c], edges, [])
    assert b in kept


def test_removed_markers_retain_original_bidirectional_coverage() -> None:
    markers = [_marker(i, (i - 1) * 100, custom=i != 1) for i in range(1, 7)]
    edges = [_edge(a, b) for a in markers for b in markers if a is not b]
    kept, _ = simplify_backbone(markers, edges, [])
    for marker in markers:
        if marker not in kept:
            assert any(
                marker.nav_pos is not None and other.nav_pos is not None
                and marker.nav_pos.distance_to(other.nav_pos) <= 220
                and (marker.index, other.index) in {edge.link for edge in edges}
                and (other.index, marker.index) in {edge.link for edge in edges}
                for other in kept
            )


def test_backbone_preserves_reachability_for_directed_graphs() -> None:
    rng = random.Random(12345)
    for _ in range(30):
        markers = [_marker(i, (i % 4) * 60, (i // 4) * 60, custom=i > 2) for i in range(1, 13)]
        edges = [_edge(a, b) for a in markers for b in markers if a is not b and rng.random() < 0.35]
        kept, remaining = simplify_backbone(markers, edges, [])
        indices = {marker.index for marker in kept}
        assert all(
            _reachable(marker.index, remaining) & indices == _reachable(marker.index, edges) & indices
            for marker in kept
        )
