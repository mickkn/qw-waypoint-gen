"""
:File:      sim/flight.py

:Details:   Airborne player simulation with QuakeWorld air control. Models a bot
            that steers towards its next marker while flying, after a rocket
            jump or a jump pad.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

import math

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.sim.hull_trace import HullTracer
from qw_waypoint_gen.sim.movement import GRAVITY, RUN_SPEED, MovementSimulator, MoveResult

# Server frame at the standard 77 commands per second.
FRAME_TIME = 1.0 / 77.0

_MAX_FLIGHT_TIME = 3.0
# PM_AirAccelerate: air speed cap and acceleration.
_AIR_SPEED_CAP = 30.0
_AIR_ACCELERATION = 10.0 * RUN_SPEED
# A landing counts when the bot can walk the rest; KTX markers are touched from
# about this far away.
_LANDING_RADIUS = 128.0
_FLOOR_NORMAL_Z = 0.7


class FlightSimulator:
    """Flies a steering player through the BSP player hull."""

    def __init__(self, player_tracer: HullTracer, movement: MovementSimulator) -> None:
        """Initialize the simulator.

        Args:
            player_tracer: Tracer for player collision.
            movement: Movement simulator used to judge landings.
        """
        self._hull = player_tracer
        self._movement = movement

    def reaches(self, position: Vec3, velocity: Vec3, target: Vec3) -> bool:
        """Return True if a player steering at the target lands next to it.

        Args:
            position: Player origin at the start of the flight.
            velocity: Velocity at the start of the flight.
            target: Standing origin of the marker to reach.

        Returns:
            bool: True when the landing is within walking reach of the target.
        """
        return self.accepts(self.fly(position, velocity, target), target)

    def accepts(self, landing: Vec3 | None, target: Vec3) -> bool:
        """Return True if a player landing here can walk on to the target."""
        if landing is None or landing.distance_to(target) > _LANDING_RADIUS:
            return False
        return MoveResult.WALK == self._movement.classify_move(landing, target)

    def fly(self, position: Vec3, velocity: Vec3, target: Vec3) -> Vec3 | None:
        """Steer towards the target and return the landing origin, if any.

        Clip hulls treat lava and slime as open space, so a flight that dips
        into either counts as failed rather than landing on the pool floor.
        """
        for _ in range(int(_MAX_FLIGHT_TIME / FRAME_TIME)):
            if self._movement.is_hazard(position):
                return None
            if velocity.z <= 0.0:
                landing = self.landing(position, velocity)
                if landing is not None:
                    return None if self._movement.is_hazard(landing) else landing
            position, velocity = self.advance(position, velocity, heading_to(position, target))
        return None

    def landing(self, position: Vec3, velocity: Vec3) -> Vec3 | None:
        """Return the standing origin if the next frame touches the floor."""
        trace = self._hull.trace(position, vec3(position.x, position.y, position.z + velocity.z * FRAME_TIME - 1.0))
        if not trace.hit_something() or trace.plane_normal.z < _FLOOR_NORMAL_Z:
            return None
        return trace.end_pos + vec3(0.0, 0.0, 0.25)

    def advance(self, position: Vec3, velocity: Vec3, heading: Vec3) -> tuple[Vec3, Vec3]:
        """Move one frame with air control, gravity, and wall sliding."""
        velocity = _air_accelerate(velocity, heading)
        velocity = vec3(velocity.x, velocity.y, velocity.z - GRAVITY * FRAME_TIME)
        remaining = FRAME_TIME
        for _ in range(3):
            trace = self._hull.trace(position, position + velocity * remaining)
            position = trace.end_pos
            if trace.start_solid or not trace.hit_something():
                break
            remaining *= 1.0 - trace.fraction
            velocity = velocity - trace.plane_normal * velocity.dot(trace.plane_normal)
        return position, velocity


def heading_to(position: Vec3, target: Vec3) -> Vec3:
    """Return the horizontal unit vector from position to target."""
    dx, dy = target.x - position.x, target.y - position.y
    distance = math.hypot(dx, dy)
    if distance < 1.0:
        return vec3(0.0, 0.0, 0.0)
    return vec3(dx / distance, dy / distance, 0.0)


def _air_accelerate(velocity: Vec3, heading: Vec3) -> Vec3:
    """Apply one frame of PM_AirAccelerate towards the heading."""
    missing = _AIR_SPEED_CAP - velocity.dot(heading)
    if missing <= 0.0:
        return velocity
    return velocity + heading * min(missing, _AIR_ACCELERATION * FRAME_TIME)
