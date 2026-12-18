"""
:File:      sim/rocket_jump.py

:Details:   Simulates a rocket jump the way a KTX bot performs it: run at the
            target, jump, fire at the given angles in the same frame, then
            steer through the air towards the target marker.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.sim.flight import FRAME_TIME, FlightSimulator, heading_to
from qw_waypoint_gen.sim.hull_trace import HullTracer
from qw_waypoint_gen.sim.movement import JUMP_VELOCITY, RUN_SPEED

# Rocket launcher constants from KTX weapons.c and combat.c.
_ROCKET_SPEED = 1000.0
_ROCKET_FORWARD_OFFSET = 8.0
_ROCKET_UP_OFFSET = 16.0
_SPLASH_DAMAGE = 120.0
_SELF_DAMAGE_SCALE = 0.5
_KNOCKBACK_PER_DAMAGE = 8.0
# The player box is 8 units taller above the origin than below it.
_BODY_CENTER_OFFSET = 4.0
# Blasts beyond this do no damage (damage = 120 - distance / 2).
_SPLASH_RANGE = 240.0


@dataclass(frozen=True)
class RocketAim:
    """View angles at the moment of firing.

    Attributes:
        pitch: Degrees below the horizon.
        yaw: Compass direction in degrees.
    """

    pitch: float
    yaw: float

    def direction(self) -> Vec3:
        """Return the unit vector the rocket is fired along."""
        pitch, yaw = math.radians(self.pitch), math.radians(self.yaw)
        return vec3(math.cos(pitch) * math.cos(yaw), math.cos(pitch) * math.sin(yaw), -math.sin(pitch))


class RocketJumpSimulator:
    """Flies rocket jumps against the BSP collision hulls."""

    def __init__(self, point_tracer: HullTracer, flight: FlightSimulator) -> None:
        """Initialize the simulator.

        Args:
            point_tracer: Tracer for hull 0 (rocket flight).
            flight: Simulator for the player's path through the air.
        """
        self._point = point_tracer
        self._flight = flight

    def lands_at(
        self, start: Vec3, target: Vec3, aim: RocketAim, run_heading: Vec3 | None = None, run_speed: float = RUN_SPEED
    ) -> bool:
        """Return True if a rocket jump from start ends next to the target.

        Args:
            start: Standing origin where the bot jumps.
            target: Standing origin of the marker to reach.
            aim: View angles when firing.
            run_heading: Horizontal unit vector the bot is running along when
                it jumps; defaults to straight at the target. KTX starts the
                jump once the run is within about 37 degrees of the target.
            run_speed: Ground speed at the jump; KTX accepts 90% of
                sv_maxspeed and up.

        Returns:
            bool: True when the bot lands within walking reach of the target.
        """
        if run_heading is None:
            run_heading = heading_to(start, target)
        velocity = vec3(run_heading.x * run_speed, run_heading.y * run_speed, JUMP_VELOCITY)
        position, velocity = self._flight.advance(start, velocity, heading_to(start, target))
        blast = self._explosion_point(position, aim)
        if blast is None:
            return False
        # A new missile is moved 0.05 s in its spawn frame (SV_RunNewmis).
        fuse = blast.distance_to(position) / _ROCKET_SPEED - 0.05
        while fuse > 0.0:
            position, velocity = self._flight.advance(position, velocity, heading_to(position, target))
            fuse -= FRAME_TIME
        return self._flight.reaches(position, velocity + _knockback(position, blast), target)

    def _explosion_point(self, position: Vec3, aim: RocketAim) -> Vec3 | None:
        """Return where the rocket explodes, or None if nothing is in range."""
        direction = aim.direction()
        muzzle = position + direction * _ROCKET_FORWARD_OFFSET + vec3(0.0, 0.0, _ROCKET_UP_OFFSET)
        trace = self._point.trace(muzzle, muzzle + direction * _SPLASH_RANGE)
        if trace.start_solid or not trace.hit_something():
            return None
        return trace.end_pos

def _knockback(position: Vec3, blast: Vec3) -> Vec3:
    """Return the velocity a player gains from their own rocket splash."""
    center = vec3(position.x, position.y, position.z + _BODY_CENTER_OFFSET)
    damage = (_SPLASH_DAMAGE - 0.5 * center.distance_to(blast)) * _SELF_DAMAGE_SCALE
    away = position - blast
    if damage <= 0.0 or away.length() < 1.0:
        return vec3(0.0, 0.0, 0.0)
    return away * (damage * _KNOCKBACK_PER_DAMAGE / away.length())
