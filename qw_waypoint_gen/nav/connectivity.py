"""
:File:      nav/connectivity.py

:Details:   Dead-end removal for the path graph. Finds the marker regions a bot
            can roam indefinitely and drops every path that would lead it out
            of such a region into a place with no way back.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable

Graph = dict[int, list[int]]


def find_trap_links(links: Iterable[tuple[int, int]]) -> set[tuple[int, int]]:
    """Find the links that lead a bot into a dead end.

    The core is the largest set of nodes that can all reach each other. A
    node is safe when it can reach the core. Links from safe to unsafe nodes
    are traps: following one means never getting back. The unsafe remainder
    is then treated the same way around its own largest region, so a bot that
    spawns there still avoids the dead ends inside it.

    Once the returned links are removed, every node that still has an
    incoming link also has a way onwards.

    Args:
        links: Directed (source, destination) node pairs.

    Returns:
        set[tuple[int, int]]: The links to remove.
    """
    all_links = set(links)
    remaining = {node for link in all_links for node in link}
    traps: set[tuple[int, int]] = set()
    while remaining:
        inside = [(a, b) for a, b in all_links if a in remaining and b in remaining]
        forward, backward = _adjacency(remaining, inside)
        core = _largest(_strong_components(forward, backward))
        if 1 == len(core):
            # No loops left to roam in: every remaining link runs dry.
            traps.update(inside)
            break
        safe = set(_walk_order(backward, core))
        traps.update((a, b) for a, b in inside if a in safe and b not in safe)
        remaining -= safe
    return traps


def escape_hops(links: Iterable[tuple[int, int]]) -> dict[int, int]:
    """Pick one link per node that leads it towards the core region.

    Keeping these links when paths are trimmed to the engine's slot limit
    guarantees the trimming itself cannot strand a node.

    Args:
        links: Directed (source, destination) node pairs.

    Returns:
        dict[int, int]: Next node on a shortest route to the core hub, for
        every node that can reach it.
    """
    all_links = sorted(set(links))
    if not all_links:
        return {}
    nodes = {node for link in all_links for node in link}
    forward, backward = _adjacency(nodes, all_links)
    core = _largest(_strong_components(forward, backward))
    hub = max(sorted(core), key=lambda node: len(forward[node]) + len(backward[node]))

    hops: dict[int, int] = {}
    queue = deque([hub])
    while queue:
        node = queue.popleft()
        for previous in backward[node]:
            if previous != hub and previous not in hops:
                hops[previous] = node
                queue.append(previous)
    return hops


def missing_entries(links: Iterable[tuple[int, int]], kept: Iterable[tuple[int, int]]) -> set[tuple[int, int]]:
    """Find dropped links that were the only way into part of the core region.

    Args:
        links: All directed candidate links.
        kept: The subset of links that survived trimming.

    Returns:
        set[tuple[int, int]]: Links to restore so that the whole core region
        can be reached again.
    """
    all_links = set(links)
    core = largest_region(all_links)
    if not core:
        return set()
    candidates, _ = _adjacency(core, [(a, b) for a, b in all_links if a in core and b in core])
    remaining, _ = _adjacency(core, [(a, b) for a, b in kept if a in core and b in core])

    start = largest_region((a, b) for a, targets in remaining.items() for b in targets) or {min(core)}
    order = _walk_order(remaining, sorted(start))
    reached = set(order)
    entries: set[tuple[int, int]] = set()
    for node in order:
        for neighbor in candidates[node]:
            if neighbor in reached:
                continue
            entries.add((node, neighbor))
            found = [n for n in _walk_order(remaining, [neighbor]) if n not in reached]
            reached.update(found)
            order.extend(found)
    return entries


def reachable_from(graph: Graph, starts: set[int]) -> set[int]:
    """Return every node reachable from the start nodes, starts included."""
    return set(_walk_order(graph, sorted(starts)))


def largest_region(links: Iterable[tuple[int, int]]) -> set[int]:
    """Return the largest set of nodes that can all reach each other."""
    all_links = set(links)
    nodes = {node for link in all_links for node in link}
    if not nodes:
        return set()
    return set(_largest(_strong_components(*_adjacency(nodes, all_links))))


def _largest(components: list[list[int]]) -> list[int]:
    """Return the biggest component; ties go to the lowest node number."""
    return max(components, key=lambda members: (len(members), -min(members)))


def _adjacency(nodes: set[int], links: Iterable[tuple[int, int]]) -> tuple[Graph, Graph]:
    """Build forward and backward adjacency lists in a deterministic order."""
    forward: Graph = {node: [] for node in sorted(nodes)}
    backward: Graph = {node: [] for node in sorted(nodes)}
    for a, b in sorted(links):
        forward[a].append(b)
        backward[b].append(a)
    return forward, backward


def _walk_order(graph: Graph, starts: list[int]) -> list[int]:
    """Return every node reachable from the start nodes, starts included."""
    order = list(starts)
    seen = set(order)
    for node in order:
        for neighbor in graph[node]:
            if neighbor not in seen:
                seen.add(neighbor)
                order.append(neighbor)
    return order


def _strong_components(forward: Graph, backward: Graph) -> list[list[int]]:
    """Split a graph into strongly connected components (Kosaraju, iterative)."""
    finished: list[int] = []
    seen: set[int] = set()
    for root in forward:
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(forward[root]))]
        while stack:
            node, neighbors = stack[-1]
            unseen = next((n for n in neighbors if n not in seen), None)
            if unseen is None:
                stack.pop()
                finished.append(node)
            else:
                seen.add(unseen)
                stack.append((unseen, iter(forward[unseen])))

    components: list[list[int]] = []
    assigned: set[int] = set()
    for root in reversed(finished):
        if root in assigned:
            continue
        assigned.add(root)
        component = [root]
        for node in component:
            for neighbor in backward[node]:
                if neighbor not in assigned:
                    assigned.add(neighbor)
                    component.append(neighbor)
        components.append(component)
    return components
