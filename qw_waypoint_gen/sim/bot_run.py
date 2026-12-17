"""
:File:      sim/bot_run.py

:Details:   Simulates how a KTX bot follows one path. Unlike the general
            movement tests, which ask whether a player could make a move, this
            follows the bot's own rules: it runs straight at the target, turns
            for the next marker as soon as it touches one, and only jumps in
            the situations the KTX movement code jumps in.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.sim.flight import FlightSimulator, heading_to
from qw_waypoint_gen.sim.movement import JUMP_VELOCITY, RUN_SPEED, STEP_HEIGHT, MovementSimulator, horizontal_step

# A marker is a 130 unit wide trigger and the player is 32 units wide, so it
# counts as touched from this far out (one unit of margin).
_TOUCH_REACH = 80.0
_TOUCH_HEIGHT = 56.0
# check_marker() ignores players standing further below the marker than this.
_TOUCH_BELOW = 20.0

# LedgeJumpLogic(): the highest ledge a bot tries to jump onto.
_MAX_LEDGE = JUMP_VELOCITY * JUMP_VELOCITY * 0.000625
# StandardFallHeight(): bots refuse to fall further below themselves and the
# target than this, and try to jump across instead.
_FALL_BELOW_SELF = 38.0
_FALL_BELOW_TARGET = 36.0

_RUN_STEP = 16.0
_START_REACH = 64.0
_START_DIRECTIONS = 8
_MIN_START_OFFSET = 12.0
_STALLED = 1.0
_UNDERFOOT = 8.0
_MAX_STEPS = 90
_MAX_JUMPS = 6


class BotRunSimulator:
    """Runs a bot from marker to marker."""

    def __init__(self, movement: MovementSimulator, flight: FlightSimulator) -> None:
        """Initialize the simulator.

        Args:
            movement: Movement simulator for running.
            flight: Flight simulator for jumps.
        """
        self._movement = movement
        self._flight = flight

    def start_positions(self, marker: Vec3, neighbors: Sequence[Vec3]) -> list[Vec3]:
        """Return positions from which a bot may leave a marker.

        Bots pick their next path anywhere inside the marker's touch area, so
        this walks outwards from the marker until its edge or a wall.

        Args:
            marker: Standing origin of the marker.
            neighbors: Other markers; the closest touched marker wins.

        Returns:
            list[Vec3]: The marker itself followed by spots around it.
        """
        positions = [marker]
        for index in range(_START_DIRECTIONS):
            angle = 2.0 * math.pi * index / _START_DIRECTIONS
            position = self._walk_out(marker, vec3(math.cos(angle), math.sin(angle), 0.0))
            distance = position.distance_to(marker)
            if distance < _MIN_START_OFFSET or not touches(position, marker):
                continue
            if all(other.distance_to(position) >= distance for other in neighbors):
                positions.append(position)
        return positions

    def jumps_gap(self, start: Vec3, target: Vec3) -> bool:
        """Return True if a bot reaches the target by jumping a gap on the way.

        Such moves fail the plain movement tests, which jump from the start
        and not from the edge.

        Args:
            start: Standing origin where the bot picks the path.
            target: Standing origin of the next marker.

        Returns:
            bool: True when the bot arrives dry after at least one jump.
        """
        return 0 < self._run_to(start, target, False, False)

    def arrives(self, start: Vec3, target: Vec3, jump_ledge: bool, liquid_arrives: bool = True) -> bool:
        """Return True if a bot running at the target ends up touching it.

        Swimming is not simulated: a run that enters a liquid ends there.

        Args:
            start: Standing origin where the bot picks the path.
            target: Standing origin of the next marker.
            jump_ledge: Whether the path carries the JUMP_LEDGE flag.
            liquid_arrives: Whether ending up in a liquid counts as arriving.

        Returns:
            bool: False when the bot gets stuck or turns back on the way.
        """
        return self._run_to(start, target, jump_ledge, liquid_arrives) >= 0

    def _run_to(self, start: Vec3, target: Vec3, jump_ledge: bool, liquid_arrives: bool) -> int:
        """Run a bot to the target; return the jumps it took, or -1 on failure."""
        position: Vec3 | None = start
        jumps = 0
        for _ in range(_MAX_STEPS):
            if position is None or jumps > _MAX_JUMPS:
                return -1
            if touches(position, target):
                return jumps
            if self._movement.is_liquid(position):
                return jumps if liquid_arrives else -1
            if jump_ledge and STEP_HEIGHT < target.z - position.z <= _MAX_LEDGE:
                position = self._jump(position, target)
                jumps += 1
                continue
            moved = self._run(position, target)
            if moved is None:
                moved = self._jump_across(position, target)
                jumps += 1
            position = moved
        return -1

    def _walk_out(self, marker: Vec3, direction: Vec3) -> Vec3:
        """Walk away from a marker until the edge of its area, a wall or a drop."""
        position = marker
        for _ in range(int(_START_REACH / _RUN_STEP)):
            advanced = self._movement.step_move(position, direction * _RUN_STEP)
            if advanced is None or advanced[1] > STEP_HEIGHT:
                break
            position = advanced[0]
        return position

    def _run(self, position: Vec3, target: Vec3) -> Vec3 | None:
        """Run one step; None means a wall, an edge or standing over the target."""
        if _horizontal_distance(position, target) < _UNDERFOOT:
            return None
        advanced = self._movement.step_move(position, horizontal_step(position, target, _RUN_STEP))
        if advanced is None:
            return None
        moved, drop = advanced
        if _horizontal_distance(position, moved) < _STALLED:
            return None
        if drop > STEP_HEIGHT and moved.z < _fall_limit(position, target):
            return None
        return moved

    def _jump_across(self, position: Vec3, target: Vec3) -> Vec3 | None:
        """Jump over a drop in the way; bots never do this in front of a wall."""
        ahead = position + horizontal_step(position, target, _RUN_STEP)
        if not self._movement.has_clear_line(position, ahead):
            return None
        landing = self._jump(position, target)
        if landing is None or landing.z < _fall_limit(position, target):
            return None
        return landing

    def _jump(self, position: Vec3, target: Vec3) -> Vec3 | None:
        """Jump at the target; None when that gains nothing or ends in a hazard."""
        heading = heading_to(position, target)
        velocity = vec3(heading.x * RUN_SPEED, heading.y * RUN_SPEED, JUMP_VELOCITY)
        landing = self._flight.fly(position, velocity, target)
        if landing is None or self._movement.is_hazard(landing):
            return None
        return landing if landing.distance_to(position) >= _STALLED else None


def touches(position: Vec3, marker: Vec3) -> bool:
    """Return True if a player at this origin touches the marker's trigger."""
    height = position.z - marker.z
    return (
        abs(position.x - marker.x) <= _TOUCH_REACH
        and abs(position.y - marker.y) <= _TOUCH_REACH
        and -_TOUCH_BELOW < height < _TOUCH_HEIGHT
    )


def _fall_limit(position: Vec3, target: Vec3) -> float:
    """Return the lowest origin height a bot accepts falling to."""
    return min(position.z - _FALL_BELOW_SELF, target.z - _FALL_BELOW_TARGET)


def _horizontal_distance(a: Vec3, b: Vec3) -> float:
    """Return the XY-plane distance between two points."""
    return math.hypot(a.x - b.x, a.y - b.y)
