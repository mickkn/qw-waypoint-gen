"""
:File:      nav/edges.py

:Details:   Candidate paths between markers and the Frogbot D flags they carry.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

from dataclasses import dataclass

from qw_waypoint_gen.nav.markers import Marker
from qw_waypoint_gen.sim.movement import MoveResult

# Frogbot D path flags (defs.qc), only the ones this generator emits.
D_ROCKET_JUMP = 512
D_JUMP_LEDGE = 1024
D_VERTICAL_PLATFORM = 2048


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

    @property
    def link(self) -> tuple[int, int]:
        """The edge as a (source index, destination index) pair."""
        return self.src.index, self.dst.index
