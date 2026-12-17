"""
:File:      nav/lifts.py

:Details:   func_plat support. Computes where a player stands on a lift at the
            bottom and top of its travel and finds the markers connected to it.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

from dataclasses import dataclass

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.nav.markers import Marker, entity_model
from qw_waypoint_gen.parsers.bsp_parser import QuakeBsp
from qw_waypoint_gen.sim.movement import ORIGIN_ABOVE_FLOOR, STEP_HEIGHT, MovementSimulator, MoveResult

# Default lift travel is the brush height minus this lip (plats.qc).
_PLAT_LIP = 8.0
# Distance past the platform edge at which a player stands clear of the shaft:
# half the player width plus a small margin.
_EXIT_CLEARANCE = 18.0


@dataclass(frozen=True)
class Lift:
    """A func_plat that rises when a player steps on it.

    Attributes:
        marker: Entity marker of the lift.
        bottom: Player origin standing on the lowered platform.
        top: Player origin standing on the raised platform.
        half_x: Half the platform size along X.
        half_y: Half the platform size along Y.
    """

    marker: Marker
    bottom: Vec3
    top: Vec3
    half_x: float
    half_y: float

    def boards_from(self, position: Vec3, sim: MovementSimulator) -> bool:
        """Return True if a player can walk from a position onto the lowered lift."""
        if abs(position.z - self.bottom.z) > abs(position.z - self.top.z):
            return False
        return sim.classify_move(position, self.bottom) in (MoveResult.WALK, MoveResult.WALK_WITH_FALL)

    def exits_to(self, position: Vec3, sim: MovementSimulator) -> bool:
        """Return True if a player can walk off the raised lift to a position.

        The platform is missing from the collision hull, so the walk is
        simulated from the first solid floor beyond the platform edge.
        """
        if abs(position.z - self.top.z) >= abs(position.z - self.bottom.z):
            return False
        edge = self._edge_towards(position)
        if edge is None or not sim.has_clear_line(self.top, edge):
            return False
        ground = sim.snap_to_ground(edge)
        if ground is None or abs(ground.origin.z - self.top.z) > STEP_HEIGHT:
            return False
        return MoveResult.WALK == sim.classify_move(ground.origin, position)

    def _edge_towards(self, position: Vec3) -> Vec3 | None:
        """Return the point just outside the raised platform towards a position."""
        dx = position.x - self.top.x
        dy = position.y - self.top.y
        scales = [
            (half + _EXIT_CLEARANCE) / abs(delta)
            for half, delta in ((self.half_x, dx), (self.half_y, dy))
            if abs(delta) > 1.0
        ]
        if not scales or min(scales) > 1.0:
            return None
        scale = min(scales)
        # One unit up keeps the trace clear of a floor flush with the platform.
        return vec3(self.top.x + dx * scale, self.top.y + dy * scale, self.top.z + 1.0)


def build_lifts(bsp: QuakeBsp, entity_markers: list[Marker]) -> list[Lift]:
    """Create lifts for all func_plat markers that react to being stepped on.

    Plats with a targetname wait for a button or trigger and are skipped:
    KTX routes cannot express that dependency.

    Args:
        bsp: Parsed BSP file.
        entity_markers: Entity markers in index order.

    Returns:
        list[Lift]: Usable lifts.
    """
    lifts: list[Lift] = []
    for marker in entity_markers:
        entity = marker.entity
        if entity is None or "func_plat" != entity.classname or entity.properties.get("targetname"):
            continue
        model = entity_model(bsp, entity)
        if model is None:
            continue
        center = model.center()
        travel = _plat_travel(entity.properties.get("height", ""), model.maxs.z - model.mins.z)
        top_z = model.maxs.z + ORIGIN_ABOVE_FLOOR + 1.0
        lifts.append(
            Lift(
                marker=marker,
                bottom=vec3(center.x, center.y, top_z - travel),
                top=vec3(center.x, center.y, top_z),
                half_x=(model.maxs.x - model.mins.x) * 0.5,
                half_y=(model.maxs.y - model.mins.y) * 0.5,
            )
        )
    return lifts


def _plat_travel(height: str, brush_height: float) -> float:
    """Return the lift travel from its "height" key or brush size."""
    try:
        travel = float(height)
    except ValueError:
        travel = 0.0
    return travel if travel > 0.0 else brush_height - _PLAT_LIP
