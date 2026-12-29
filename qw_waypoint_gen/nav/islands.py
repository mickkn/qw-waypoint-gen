"""Remove disconnected custom-only waypoint islands."""

from __future__ import annotations

from qw_waypoint_gen.nav.markers import Marker


def remove_custom_islands(markers: list[Marker]) -> tuple[list[Marker], int]:
    """Keep the largest weak component and all components containing map entities."""
    by_index = {marker.index: marker for marker in markers}
    adjacent: dict[int, set[int]] = {index: set() for index in by_index}
    for marker in markers:
        for destination in marker.paths:
            adjacent[marker.index].add(destination)
            adjacent[destination].add(marker.index)

    components: list[set[int]] = []
    unseen = set(by_index)
    while unseen:
        start = min(unseen)
        unseen.remove(start)
        component = {start}
        pending = [start]
        while pending:
            for neighbor in adjacent[pending.pop()] & unseen:
                unseen.remove(neighbor)
                component.add(neighbor)
                pending.append(neighbor)
        components.append(component)

    if not components:
        return markers, 0
    main = max(components, key=lambda group: (len(group), -min(group)))
    keep = set(main) if len(main) > 1 else set()
    for component in components:
        if any(not by_index[index].is_custom or by_index[index].keep for index in component):
            keep.update(component)

    retained = [marker for marker in markers if marker.index in keep]
    new_indices = {
        marker.index: index for index, marker in enumerate(retained, 1)
    }
    for marker in retained:
        marker.paths = [new_indices[index] for index in marker.paths]
        marker.index = new_indices[marker.index]
    return retained, len(markers) - len(retained)
