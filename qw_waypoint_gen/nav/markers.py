"""
:File:      nav/markers.py

:Details:   Frogbot marker placement. Assigns entity marker indices exactly
            like the Frogbot QuakeC spawn functions (AddToQue order), then
            generates ground-validated custom markers from BSP floor geometry.

:Date:      2026-11-07
:Author:    Mick K
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.heatmap.preferences import HeatmapPoint
from qw_waypoint_gen.models import Entity
from qw_waypoint_gen.parsers.bsp_parser import CONTENTS_LAVA, CONTENTS_SLIME, BspModel, QuakeBsp
from qw_waypoint_gen.sim.movement import ORIGIN_ABOVE_FLOOR, STEP_HEIGHT, GroundInfo, MovementSimulator, MoveResult
from qw_waypoint_gen.sim.rocket_jump import RocketAim

# Every classname whose Frogbot spawn function calls AddToQue(), in the same
# set the waypoint_map_inject.py tool uses for index counting. Order of marker
# indices is entity lump order filtered to these classnames.
MARKERABLE_CLASSNAMES = (
    "func_button",
    "trigger_changelevel",
    "info_player_deathmatch",
    "func_door",
    "func_door_secret",
    "item_health",
    "item_armor1",
    "item_armor2",
    "item_armorInv",
    "weapon_supershotgun",
    "weapon_nailgun",
    "weapon_supernailgun",
    "weapon_grenadelauncher",
    "weapon_rocketlauncher",
    "weapon_lightning",
    "item_shells",
    "item_spikes",
    "item_rockets",
    "item_cells",
    "item_weapon",
    "item_artifact_invulnerability",
    "item_artifact_envirosuit",
    "item_artifact_invisibility",
    "item_artifact_super_damage",
    "func_plat",
    "func_train",
    "trigger_multiple",
    "trigger_once",
    "trigger_secret",
    "trigger_counter",
    "info_teleport_destination",
    "trigger_teleport",
    "trigger_setskill",
    "trigger_onlyregistered",
    "trigger_hurt",
    "trigger_push",
)

# Runtime classname renames done by Frogbot spawn functions; the MarkerInfo
# trailer records runtime classnames.
RUNTIME_CLASSNAME = {
    "func_door": "door",
    "func_plat": "door",
}

# Brush-entity classnames whose MarkerInfo position is the bbox center.
BRUSH_CENTER_CLASSNAMES = {
    "trigger_teleport",
    "door",
    "func_button",
    "trigger_multiple",
    "trigger_push",
}

# Classnames that participate in the navigation graph. The others still
# consume marker indices but are not useful path nodes for generation.
NAVIGABLE_CLASSNAMES = (
    "info_player_deathmatch",
    "info_teleport_destination",
    "trigger_teleport",
    "trigger_push",
    "item_health",
    "item_armor1",
    "item_armor2",
    "item_armorInv",
    "weapon_supershotgun",
    "weapon_nailgun",
    "weapon_supernailgun",
    "weapon_grenadelauncher",
    "weapon_rocketlauncher",
    "weapon_lightning",
    "item_shells",
    "item_spikes",
    "item_rockets",
    "item_cells",
    "item_artifact_invulnerability",
    "item_artifact_envirosuit",
    "item_artifact_invisibility",
    "item_artifact_super_damage",
)

# These boxes span 0..32 from their origin instead of being centered on it, and
# bots head for the center (items.qc setsize, KTX PlaceItemFB).
CORNER_ORIGIN_CLASSNAMES = (
    "item_health",
    "item_shells",
    "item_spikes",
    "item_rockets",
    "item_cells",
)
_CORNER_TO_CENTER = vec3(16.0, 16.0, 0.0)

NOT_IN_DEATHMATCH = 2048

_MIN_MARKER_SPACING = 100.0
_ENTITY_CLEARANCE = 64.0
# A player can stand partly over an edge, even when a narrow face's center
# lies inside the player hull expanded by an adjacent wall.
_LEDGE_MAX_WIDTH = 24.0
_LEDGE_MIN_LENGTH = 128.0
_LEDGE_PROBE_OFFSET = 16.0
_CENTER_PROBE_STEP = 8.0
_CENTER_PROBE_LIMIT = 64.0
_CENTER_MAX_SHIFT = 32.0
_CORRIDOR_PROBE_LIMIT = 224.0
_CORRIDOR_PROBE_STEP = 16.0
_CORRIDOR_MAX_WIDTH = 320.0
_CORRIDOR_ALONG_PROBE = 48.0
_CORRIDOR_MAX_SHIFT = 96.0
# Spacing growth per retry when custom markers exceed the marker budget. The
# attempt cap keeps the widest spacing (~231 units) well inside the default
# 400-unit link distance so the sparser markers still connect.
_SPACING_GROWTH = 1.15
_MAX_SPACING_ATTEMPTS = 7
# Engine marker queue limits: KTX NUMBER_MARKERS (progs.h) and the Frogbot
# QuakeC m1..m350 globals.
KTX_MAX_MARKERS = 300
FROGBOT_MAX_MARKERS = 350
MAX_TOTAL_MARKERS = KTX_MAX_MARKERS


@dataclass
class Marker:
    """One Frogbot marker (entity-derived or custom).

    Attributes:
        index: 1-based Frogbot marker index (m<index>).
        classname: Runtime classname; "marker" for custom markers.
        info_pos: Position reported in the MarkerInfo trailer.
        nav_pos: Ground-snapped standing origin used for reachability, or
            None if the marker is not navigable (e.g. doors, triggers).
        entity: Source entity for entity markers.
        is_custom: True for generated (N()) markers.
        in_liquid: True if nav_pos is inside a liquid volume.
        contents: CONTENTS_* value at nav_pos (0 when unknown).
        zone: Assigned zone number (0 = unassigned).
        goal: Assigned goal number (0 = none).
        marker_type: T flag bits to emit.
        paths: Outgoing path destination marker indices (max 8).
        path_flags: D flag value per path slot.
        rocket_aims: View angles per rocket jump path slot.
        airborne: True for markers in mid-air, which only flying bots reach.
        on_jump_pad: True for the markers on and above a jump pad.
        heatmap_adjusted: Whether this custom marker was moved using demo data.
        centered: Whether this custom marker was moved towards local walkable-space center.
        keep: Custom marker that graph cleanup must not remove (CTF positions).
    """

    index: int
    classname: str
    info_pos: Vec3
    nav_pos: Vec3 | None = None
    entity: Entity | None = None
    is_custom: bool = False
    in_liquid: bool = False
    contents: int = 0
    zone: int = 0
    goal: int = 0
    marker_type: int = 0
    paths: list[int] = field(default_factory=list)
    path_flags: dict[int, int] = field(default_factory=dict)
    rocket_aims: dict[int, RocketAim] = field(default_factory=dict)
    airborne: bool = False
    on_jump_pad: bool = False
    heatmap_adjusted: bool = False
    centered: bool = False
    keep: bool = False


def is_deathmatch_entity(entity: Entity) -> bool:
    """Return True if the entity spawns in deathmatch (spawnflags bit 2048 unset).

    Args:
        entity: Parsed BSP entity.

    Returns:
        bool: True when the entity spawns in deathmatch mode.
    """
    raw = entity.properties.get("spawnflags", "0")
    try:
        spawnflags = int(float(raw))
    except ValueError:
        return True
    return 0 == (spawnflags & NOT_IN_DEATHMATCH)


def entity_bbox_center(bsp: QuakeBsp, entity: Entity) -> Vec3 | None:
    """Return the bounding-box center of a brush entity via its *N model.

    Args:
        bsp: Parsed BSP (for the models lump).
        entity: Entity carrying a "model" "*N" property.

    Returns:
        Vec3 | None: Center of the submodel bounds, or None if unresolvable.
    """
    model = entity_model(bsp, entity)
    return None if model is None else model.center()


def entity_model(bsp: QuakeBsp, entity: Entity) -> BspModel | None:
    """Return the submodel of a brush entity, or None if unresolvable."""
    index = _submodel_index(bsp, entity)
    return None if index is None else bsp.models()[index]


def static_solid_models(bsp: QuakeBsp) -> list[int]:
    """Return submodel indices of brush entities that are always solid.

    func_wall geometry is not part of the world hull, so without it bots are
    routed through walls and off floors that only exist as entities.

    Args:
        bsp: Parsed BSP file.

    Returns:
        list[int]: Valid submodel indices of deathmatch func_wall entities.
    """
    indices: list[int] = []
    for entity in bsp.entities():
        if "func_wall" != entity.classname or not is_deathmatch_entity(entity):
            continue
        index = _submodel_index(bsp, entity)
        if index is not None:
            indices.append(index)
    return indices


def _submodel_index(bsp: QuakeBsp, entity: Entity) -> int | None:
    """Return the submodel index of a brush entity, or None if unresolvable."""
    model_ref = entity.properties.get("model", "")
    if not model_ref.startswith("*"):
        return None
    try:
        index = int(model_ref[1:])
    except ValueError:
        return None
    return index if 0 < index < len(bsp.models()) else None


def build_entity_markers(bsp: QuakeBsp, sim: MovementSimulator) -> list[Marker]:
    """Create entity markers with Frogbot-compatible index numbering.

    Iterates entities in lump order; every MARKERABLE classname that spawns in
    deathmatch consumes the next marker index, exactly as the QuakeC spawn
    functions call AddToQue().

    Args:
        bsp: Parsed BSP file.
        sim: Movement simulator for ground snapping.

    Returns:
        list[Marker]: Entity markers in index order (index starts at 1).
    """
    markers: list[Marker] = []
    index = 0
    for entity in bsp.entities():
        if entity.classname not in MARKERABLE_CLASSNAMES:
            continue
        if not is_deathmatch_entity(entity):
            continue
        index += 1
        runtime_class = RUNTIME_CLASSNAME.get(entity.classname, entity.classname)

        if runtime_class in BRUSH_CENTER_CLASSNAMES and entity.origin is None:
            info_pos = entity_bbox_center(bsp, entity)
            if info_pos is None:
                info_pos = entity.origin if entity.origin is not None else vec3(0.0, 0.0, 0.0)
        else:
            info_pos = (
                entity.origin if entity.origin is not None else (entity_bbox_center(bsp, entity) or vec3(0.0, 0.0, 0.0))
            )

        marker = Marker(index=index, classname=runtime_class, info_pos=info_pos, entity=entity)
        if entity.classname in NAVIGABLE_CLASSNAMES:
            is_corner = entity.classname in CORNER_ORIGIN_CLASSNAMES
            ground = _snap_entity(sim, info_pos + _CORNER_TO_CENTER if is_corner else info_pos)
            if ground is not None:
                marker.nav_pos = ground.origin
                marker.in_liquid = ground.in_liquid
                marker.contents = ground.contents
        markers.append(marker)
    return markers


_SNAP_OFFSETS = (24.0, 40.0, 56.0)
_SNAP_DIRECTIONS = (
    (1.0, 0.0),
    (-1.0, 0.0),
    (0.0, 1.0),
    (0.0, -1.0),
    (0.7071, 0.7071),
    (-0.7071, 0.7071),
    (0.7071, -0.7071),
    (-0.7071, -0.7071),
)


def _snap_entity(sim: MovementSimulator, info_pos: Vec3):
    """Snap an entity marker position to standable ground.

    Items in wall alcoves or on shelves cannot fit the player hull at their
    own origin; bots collect them by touch radius while standing nearby. When
    the direct snap fails, nearby horizontally-offset positions are tried so
    the marker still joins the navigation graph.

    Args:
        sim: Movement simulator.
        info_pos: Entity origin (or bbox center).

    Returns:
        GroundInfo | None: Standing info, or None if no standable spot exists
        near the entity.
    """
    direct = sim.snap_to_ground(vec3(info_pos.x, info_pos.y, info_pos.z + ORIGIN_ABOVE_FLOOR))
    if direct is not None:
        return direct
    for offset in _SNAP_OFFSETS:
        for dx, dy in _SNAP_DIRECTIONS:
            probe = vec3(
                info_pos.x + dx * offset,
                info_pos.y + dy * offset,
                info_pos.z + ORIGIN_ABOVE_FLOOR,
            )
            ground = sim.snap_to_ground(probe)
            if ground is not None and abs(ground.origin.z - info_pos.z) <= 64.0:
                return ground
    return None


def build_custom_markers(
    bsp: QuakeBsp,
    sim: MovementSimulator,
    entity_markers: list[Marker],
    grid: float = 128.0,
    max_total: int = MAX_TOTAL_MARKERS,
    heatmap: list[HeatmapPoint] | None = None,
    center_markers: bool = False,
    corridor_centering: bool = False,
) -> list[Marker]:
    """Generate custom floor markers from world floor faces.

    Samples upward-facing world surfaces on a grid, snaps each sample to the
    ground with the player hull, and keeps samples that are far enough from
    all existing markers. When the samples do not fit the marker budget the
    spacing is widened and placement retried, so large maps keep full
    coverage at lower density instead of losing whole regions.

    Args:
        bsp: Parsed BSP file.
        sim: Movement simulator for validation.
        entity_markers: Already-numbered entity markers.
        grid: Sampling grid spacing in map units.
        max_total: Hard cap on total marker count (engine queue limit).
        heatmap: Optional observed player positions to guide local placement.
        center_markers: Experimentally center candidates in constrained walkable space.
        corridor_centering: Experimentally align candidates between corridor walls.

    Returns:
        list[Marker]: Custom markers numbered after the entity markers.
    """
    grounds: list[GroundInfo] = []
    for sample in _ledge_samples(bsp, grid):
        ground = sim.snap_to_ground(sample, max_drop=2.0)
        if ground is None or ground.contents in (CONTENTS_SLIME, CONTENTS_LAVA):
            continue
        grounds.append(ground)
    for sample in _floor_samples(bsp, grid):
        ground = sim.snap_to_ground(sample)
        if ground is None or ground.contents in (CONTENTS_SLIME, CONTENTS_LAVA):
            continue
        grounds.append(ground)

    entity_positions = [m.nav_pos for m in entity_markers if m.nav_pos is not None]
    budget = max(0, max_total - len(entity_markers))
    scale = 1.0
    for _ in range(_MAX_SPACING_ATTEMPTS):
        placed = _place_custom(grounds, entity_positions, scale, budget + 1)
        if len(placed) <= budget:
            break
        scale *= _SPACING_GROWTH
    placed = placed[:budget]
    original = list(placed)
    if heatmap:
        placed = _nudge_towards_heatmap(placed, entity_positions, sim, heatmap, scale)
    heatmap_adjusted = [ground is not original[i] for i, ground in enumerate(placed)]
    before_centering = list(placed)
    if corridor_centering:
        placed = _center_corridors(placed, entity_positions, sim, scale)
    elif center_markers:
        placed = _center_candidates(placed, entity_positions, sim, scale)

    first_index = len(entity_markers) + 1
    return [
        Marker(
            index=first_index + offset,
            classname="marker",
            info_pos=vec3(round(ground.origin.x), round(ground.origin.y), round(ground.origin.z)),
            nav_pos=ground.origin,
            is_custom=True,
            in_liquid=ground.in_liquid,
            contents=ground.contents,
            heatmap_adjusted=heatmap_adjusted[offset],
            centered=ground is not before_centering[offset],
        )
        for offset, ground in enumerate(placed)
    ]


def _center_corridors(
    placed: list[GroundInfo], entity_positions: list[Vec3], sim: MovementSimulator, scale: float,
) -> list[GroundInfo]:
    """Move floor samples toward parallel walls without treating drop-offs as walls."""
    updated = list(placed)
    axes = [(math.cos(i * math.pi / 8), math.sin(i * math.pi / 8)) for i in range(8)]

    def boundary(origin: Vec3, dx: float, dy: float) -> float | None:
        distance = _CORRIDOR_PROBE_STEP
        while distance <= _CORRIDOR_PROBE_LIMIT:
            point = vec3(origin.x + dx * distance, origin.y + dy * distance, origin.z)
            if not sim.has_clear_line(origin, point):
                return distance - _CORRIDOR_PROBE_STEP / 2
            ground = sim.snap_to_ground(vec3(point.x, point.y, point.z + 1), max_drop=2.0)
            if (ground is None or ground.in_liquid or ground.contents in (CONTENTS_SLIME, CONTENTS_LAVA)
                    or abs(ground.origin.z - origin.z) > 1.0):
                return None
            distance += _CORRIDOR_PROBE_STEP
        return None

    def cross_section(origin: Vec3, dx: float, dy: float) -> tuple[float, float] | None:
        left, right = boundary(origin, -dx, -dy), boundary(origin, dx, dy)
        if left is None or right is None or left + right > _CORRIDOR_MAX_WIDTH:
            return None
        return left, right

    for i, ground in enumerate(placed):
        if ground.in_liquid:
            continue
        origin = ground.origin
        sections = [(section[0] + section[1], dx, dy, section)
                    for dx, dy in axes if (section := cross_section(origin, dx, dy)) is not None]
        for width, dx, dy, (left, right) in sorted(sections):
            shift = (right - left) / 2
            if abs(shift) < _CORRIDOR_PROBE_STEP / 2 or abs(shift) > _CORRIDOR_MAX_SHIFT:
                continue
            candidate = sim.snap_to_ground(
                vec3(origin.x + dx * shift, origin.y + dy * shift, origin.z + 1), max_drop=2.0,
            )
            if (candidate is None or candidate.in_liquid or candidate.contents in (CONTENTS_SLIME, CONTENTS_LAVA)
                    or abs(candidate.origin.z - origin.z) > 1.0
                    or not _preserves_spacing(origin, candidate.origin, updated, i, entity_positions, scale)
                    or not sim.has_clear_line(origin, candidate.origin)
                    or sim.classify_move(origin, candidate.origin) != MoveResult.WALK
                    or sim.classify_move(candidate.origin, origin) != MoveResult.WALK):
                continue
            center = candidate.origin
            valid = True
            for direction in (-1, 1):
                point = vec3(center.x - dy * _CORRIDOR_ALONG_PROBE * direction,
                             center.y + dx * _CORRIDOR_ALONG_PROBE * direction, center.z)
                along = sim.snap_to_ground(vec3(point.x, point.y, point.z + 1), max_drop=2.0)
                if (along is None or along.in_liquid or along.contents in (CONTENTS_SLIME, CONTENTS_LAVA)
                        or abs(along.origin.z - center.z) > 1.0 or not sim.has_clear_line(center, along.origin)):
                    valid = False
                    break
                side = cross_section(along.origin, dx, dy)
                if side is None or abs(sum(side) - width) > 48 or abs(side[0] - side[1]) > 48:
                    valid = False
                    break
            if valid:
                updated[i] = candidate
                break
    return updated


def _center_candidates(
    placed: list[GroundInfo], entity_positions: list[Vec3], sim: MovementSimulator, scale: float,
) -> list[GroundInfo]:
    """Center constrained candidates using the player hull, not render-face boundaries."""
    updated = list(placed)
    diagonal = math.sqrt(0.5)
    axes = ((1.0, 0.0), (0.0, 1.0), (diagonal, diagonal), (diagonal, -diagonal))

    def probe(origin: Vec3, dx: float, dy: float) -> float:
        distance = _CENTER_PROBE_STEP
        while distance <= _CENTER_PROBE_LIMIT:
            ground = sim.snap_to_ground(vec3(origin.x + dx * distance, origin.y + dy * distance, origin.z + 1),
                                        max_drop=2.0)
            if (ground is None or ground.in_liquid or ground.contents in (CONTENTS_SLIME, CONTENTS_LAVA)
                    or abs(ground.origin.z - origin.z) > 1.0 or not sim.has_clear_line(origin, ground.origin)):
                break
            distance += _CENTER_PROBE_STEP
        return distance - _CENTER_PROBE_STEP

    for i, ground in enumerate(placed):
        if ground.in_liquid:
            continue
        spans = [(probe(ground.origin, -dx, -dy), probe(ground.origin, dx, dy), dx, dy) for dx, dy in axes]
        bounded = [span for span in spans if span[0] < _CENTER_PROBE_LIMIT and span[1] < _CENTER_PROBE_LIMIT]
        if not bounded:
            continue
        left, right, dx, dy = min(bounded, key=lambda span: span[0] + span[1])
        shift = max(-_CENTER_MAX_SHIFT, min(_CENTER_MAX_SHIFT, (right - left) / 2))
        if abs(shift) < _CENTER_PROBE_STEP:
            continue
        origin = ground.origin
        candidate = sim.snap_to_ground(vec3(origin.x + dx * shift, origin.y + dy * shift, origin.z + 1),
                                       max_drop=2.0)
        if (candidate is None or candidate.in_liquid or candidate.contents in (CONTENTS_SLIME, CONTENTS_LAVA)
                or abs(candidate.origin.z - origin.z) > 1.0
                or not _preserves_spacing(origin, candidate.origin, updated, i, entity_positions, scale)
                or not sim.has_clear_line(origin, candidate.origin)
                or sim.classify_move(origin, candidate.origin) != MoveResult.WALK
                or sim.classify_move(candidate.origin, origin) != MoveResult.WALK):
            continue
        after = [(probe(candidate.origin, -ax, -ay), probe(candidate.origin, ax, ay)) for ax, ay in axes]
        if (min(min(pair) for pair in after) < min(min(span[0], span[1]) for span in spans)
                or min(after[axes.index((dx, dy))]) <= min(left, right)):
            continue
        updated[i] = candidate
    return updated


def _nudge_towards_heatmap(
    placed: list[GroundInfo],
    entity_positions: list[Vec3],
    sim: MovementSimulator,
    heatmap: list[HeatmapPoint],
    scale: float,
) -> list[GroundInfo]:
    """Move existing candidates at most 32 units, preserving their local spacing."""
    updated = list(placed)
    for i, ground in enumerate(placed):
        if ground.in_liquid:
            continue
        nearby = []
        for point in heatmap:
            dx = point.position.x - ground.origin.x
            dy = point.position.y - ground.origin.y
            distance = math.hypot(dx, dy)
            if 1.0 <= distance <= 32.0 and abs(point.position.z - ground.origin.z) <= 12.0:
                nearby.append((math.log1p(point.seconds) / (1 + distance / 32), point))
        nearby.sort(key=lambda pair: pair[0], reverse=True)
        for _, point in nearby:
            candidate = sim.snap_to_ground(
                vec3(point.position.x, point.position.y, ground.origin.z + STEP_HEIGHT + 1),
                max_drop=2 * STEP_HEIGHT + 2,
            )
            if (
                candidate is None or candidate.in_liquid or candidate.contents in (CONTENTS_SLIME, CONTENTS_LAVA)
                or abs(candidate.origin.z - ground.origin.z) > STEP_HEIGHT
                or not _preserves_spacing(ground.origin, candidate.origin, updated, i, entity_positions, scale)
            ):
                continue
            if (
                not sim.has_clear_line(ground.origin, candidate.origin)
                or sim.classify_move(ground.origin, candidate.origin) != MoveResult.WALK
                or sim.classify_move(candidate.origin, ground.origin) != MoveResult.WALK
            ):
                continue
            updated[i] = candidate
            break
    return updated


def _preserves_spacing(
    original: Vec3, candidate: Vec3, placed: list[GroundInfo], index: int, entities: list[Vec3], scale: float,
) -> bool:
    """Do not introduce a spacing violation or worsen a pre-existing one."""
    others = [(ground.origin, _MIN_MARKER_SPACING * scale) for i, ground in enumerate(placed) if i != index]
    others.extend((position, _ENTITY_CLEARANCE * scale if index == 0 else _MIN_MARKER_SPACING * scale)
                  for position in entities)
    return all(candidate.distance_to(position) + 1e-6 >= min(original.distance_to(position), spacing)
               for position, spacing in others)


def _place_custom(
    grounds: list[GroundInfo], entity_positions: list[Vec3], scale: float, limit: int
) -> list[GroundInfo]:
    """Greedily keep ground samples that respect the scaled marker spacing.

    Args:
        grounds: Snapped ground results, in sampling order.
        entity_positions: Navigable entity marker positions.
        scale: Multiplier applied to the base spacing distances.
        limit: Stop after keeping this many samples.

    Returns:
        list[GroundInfo]: The kept ground results.
    """
    kept_positions = list(entity_positions)
    placed: list[GroundInfo] = []
    for ground in grounds:
        if len(placed) >= limit:
            break
        spacing = _ENTITY_CLEARANCE if not placed else _MIN_MARKER_SPACING
        if _too_close(ground.origin, kept_positions, _MIN_MARKER_SPACING * scale, spacing * scale):
            continue
        placed.append(ground)
        kept_positions.append(ground.origin)
    return placed


def _floor_samples(bsp: QuakeBsp, grid: float) -> list[Vec3]:
    """Sample points slightly above upward-facing world and func_wall surfaces.

    Args:
        bsp: Parsed BSP file.
        grid: Grid spacing for interior face sampling.

    Returns:
        list[Vec3]: Candidate positions at player-origin height.
    """
    samples: list[Vec3] = []
    surfaces = bsp.surfaces(model_index=0)
    for model_index in static_solid_models(bsp):
        surfaces.extend(bsp.surfaces(model_index=model_index))
    for surface in surfaces:
        if surface.normal.z < 0.7:
            continue
        texture = surface.texture.lower()
        if texture.startswith(("sky", "*lava", "*slime")):
            continue
        xs = [v.x for v in surface.vertices]
        ys = [v.y for v in surface.vertices]
        z = max(v.z for v in surface.vertices)
        centroid = vec3(sum(xs) / len(xs), sum(ys) / len(ys), z + ORIGIN_ABOVE_FLOOR + 1.0)
        samples.append(centroid)

        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        x = _ceil_to_grid(min_x + grid * 0.25, grid)
        while x <= max_x:
            y = _ceil_to_grid(min_y + grid * 0.25, grid)
            while y <= max_y:
                if _point_in_poly_xy(x, y, surface.vertices):
                    samples.append(vec3(x, y, z + ORIGIN_ABOVE_FLOOR + 1.0))
                y += grid
            x += grid
    return samples


def _ledge_samples(bsp: QuakeBsp, grid: float) -> list[Vec3]:
    """Probe beside long, narrow faces where the player's hull can overhang."""
    samples: list[Vec3] = []
    surfaces = bsp.surfaces(model_index=0)
    for model_index in static_solid_models(bsp):
        surfaces.extend(bsp.surfaces(model_index=model_index))
    for surface in surfaces:
        if surface.normal.z < 0.99 or surface.texture.lower().startswith(("sky", "*lava", "*slime")):
            continue
        vertices = surface.vertices
        if len(vertices) < 3:
            continue
        edges = [(vertices[(i + 1) % len(vertices)] - vertex) for i, vertex in enumerate(vertices)]
        edge = max(edges, key=lambda v: math.hypot(v.x, v.y))
        length = math.hypot(edge.x, edge.y)
        if length < _LEDGE_MIN_LENGTH:
            continue
        ux, uy = edge.x / length, edge.y / length
        along = [v.x * ux + v.y * uy for v in vertices]
        across = [-v.x * uy + v.y * ux for v in vertices]
        if max(across) - min(across) > _LEDGE_MAX_WIDTH:
            continue
        lo, hi = min(along), max(along)
        mid = (min(across) + max(across)) / 2.0
        count = max(1, math.ceil((hi - lo) / max(grid, _LEDGE_MIN_LENGTH)))
        z = max(v.z for v in vertices) + ORIGIN_ABOVE_FLOOR + 1.0
        for i in range(count):
            distance = lo + (hi - lo) * (i + 0.5) / count
            for offset in (-_LEDGE_PROBE_OFFSET, _LEDGE_PROBE_OFFSET):
                side = mid + offset
                samples.append(vec3(distance * ux - side * uy, distance * uy + side * ux, z))
    return samples


def _too_close(pos: Vec3, existing: list[Vec3], custom_spacing: float, entity_spacing: float) -> bool:
    """Return True if pos violates the minimum spacing to existing markers."""
    spacing = min(custom_spacing, entity_spacing)
    spacing_sq = spacing * spacing
    for other in existing:
        dx = pos.x - other.x
        dy = pos.y - other.y
        dz = pos.z - other.z
        if dx * dx + dy * dy + dz * dz < spacing_sq:
            return True
    return False


def _ceil_to_grid(value: float, grid: float) -> float:
    """Round value up to the next multiple of grid."""
    if grid <= 0.0:
        return value
    quotient = value / grid
    rounded = float(int(quotient))
    if rounded < quotient:
        rounded += 1.0
    return rounded * grid


def _point_in_poly_xy(x: float, y: float, poly: list[Vec3]) -> bool:
    """Return True if (x, y) lies inside the polygon projected to XY."""
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i].x, poly[i].y
        xj, yj = poly[j].x, poly[j].y
        crosses = (yi > y) != (yj > y)
        if crosses:
            denom = yj - yi
            if abs(denom) < 1e-9:
                denom = 1e-9
            if x < (xj - xi) * (y - yi) / denom + xi:
                inside = not inside
        j = i
    return inside
