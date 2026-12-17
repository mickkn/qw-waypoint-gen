"""
:File:      nav/jump_pads.py

:Details:   Connects trigger_push jump pads. KTX numbers these triggers like
            markers but never registers a bot touching one, so a path to the
            trigger itself keeps the bot steering back at the pad in mid-air.
            As in the hand-made files a marker on top of the pad is used
            instead, plus one just above it: heading for that, a bot runs onto
            the pad from any side, and touching it on the way up makes the bot
            steer for the landing.

:Date:      2026-12-17
:Author:    Mick K
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.models import Entity
from qw_waypoint_gen.nav.edges import D_JUMP_LEDGE, NavEdge
from qw_waypoint_gen.nav.markers import Marker, entity_model
from qw_waypoint_gen.parsers.bsp_parser import QuakeBsp
from qw_waypoint_gen.sim.flight import FlightSimulator, heading_to
from qw_waypoint_gen.sim.hull_trace import PLAYER_MAXS, PLAYER_MINS
from qw_waypoint_gen.sim.movement import (
    GRAVITY,
    JUMP_VELOCITY,
    MAX_JUMP_UP,
    RUN_SPEED,
    STEP_HEIGHT,
    MovementSimulator,
    MoveResult,
)

_PUSH_SPEED_SCALE = 10.0
_PUSH_DEFAULT_SPEED = 1000.0
_STEERING_REACH = 256.0
_MIN_CLIMB = 45.0
_LANDING_MATCH_RADIUS = 192.0
# A free fall ending closer than this just drops back onto the pad.
_MIN_CARRY = 96.0

# Height of the marker in the flight path: clear of the touch area of the
# marker on the pad, and too high for a bot to try jumping to it.
_AIR_MARKER_HEIGHT = 72.0
# Some triggers hang above the floor. With the flight marker at this height and
# the JUMP_LEDGE flag, bots jump up into them.
_HOP_MARKER_HEIGHT = 40.0
# Players touch markers from this far below.
_TOUCH_BELOW = 20.0
# SV_LinkEdict() widens the bounds of both the trigger and the player by 1.
_TRIGGER_MARGIN = vec3(2.0, 2.0, 2.0)
_MAX_RIDE_FRAMES = 4 * 77
_EDGE_DIRECTIONS = 8
_EDGE_STEP = 8.0
_MAX_EDGE_STEPS = 16
_HOP_RUN_UP = 48.0
# A landing is settled on at once when it works from this share of the spots
# around the pad. Otherwise the best one is used if it works now and then: a
# bot that misses falls back down and rides again.
_GOOD_RELIABILITY = 0.75
_MIN_RELIABILITY = 0.25

_NO_HEADING = vec3(0.0, 0.0, 0.0)


@dataclass(frozen=True)
class PushTrigger:
    """Region in which a trigger_push sets the player's velocity.

    Attributes:
        mins: Lower corner of the region where the player origin touches it.
        maxs: Upper corner of the region where the player origin touches it.
        velocity: Velocity given to the player on every frame inside.
    """

    mins: Vec3
    maxs: Vec3
    velocity: Vec3

    def touches(self, position: Vec3) -> bool:
        """Return True if a player at this origin is pushed."""
        bounds = zip(position.as_tuple(), self.mins.as_tuple(), self.maxs.as_tuple())
        return all(low <= value <= high for value, low, high in bounds)


@dataclass
class JumpPad:
    """A trigger_push that throws players upwards.

    Attributes:
        trigger: The trigger that launches the player.
        triggers: All push triggers of the map; some pads push sideways again
            higher up.
        ground: Marker on the pad, where paths to it end.
        air: Marker in the flight path above the pad.
        hop: True when the bot has to jump to touch the trigger.
    """

    trigger: PushTrigger
    triggers: list[PushTrigger]
    ground: Marker
    air: Marker
    hop: bool


@dataclass(frozen=True)
class Ride:
    """Outcome of a simulated ride.

    Attributes:
        landing: Standing origin at the end, if the player landed.
        apex: Highest origin reached.
    """

    landing: Vec3 | None
    apex: float


def build_jump_pads(bsp: QuakeBsp, entity_markers: list[Marker], movement: MovementSimulator) -> list[JumpPad]:
    """Find the jump pads of a map and create their markers.

    Args:
        bsp: Parsed BSP file.
        entity_markers: Already-numbered entity markers.
        movement: Movement simulator.

    Returns:
        list[JumpPad]: The pads; their markers are numbered after the entity
        markers.
    """
    found = [(_push_trigger(bsp, marker), marker) for marker in entity_markers if "trigger_push" == marker.classname]
    launchers = [(trigger, marker) for trigger, marker in found if trigger is not None]
    triggers = [trigger for trigger, _ in launchers]
    pads: list[JumpPad] = []
    index = len(entity_markers) + 1
    for trigger, marker in launchers:
        start = _standing_spot(trigger, marker.nav_pos, movement) if trigger.velocity.z > 0.0 else None
        if start is None:
            continue
        hop = not trigger.touches(start)
        height = _HOP_MARKER_HEIGHT if hop else _AIR_MARKER_HEIGHT
        if trigger.velocity.z * trigger.velocity.z / (2.0 * GRAVITY) < height:
            continue
        drift = 0.0 if hop else height / trigger.velocity.z
        above = start + vec3(trigger.velocity.x * drift, trigger.velocity.y * drift, height)
        ground = _custom_marker(index, start, airborne=False)
        air = _custom_marker(index + 1, above, airborne=True)
        pads.append(JumpPad(trigger, triggers, ground, air, hop))
        index += 2
    return pads


def pad_edges(
    pad: JumpPad, navigable: list[Marker], movement: MovementSimulator, flight: FlightSimulator
) -> list[NavEdge]:
    """Create the edges from a pad to where it takes the bot.

    Args:
        pad: The jump pad.
        navigable: Markers with nav positions.
        movement: Movement simulator.
        flight: Flight simulator.

    Returns:
        list[NavEdge]: Pad to flight path to landing, or nothing when no
        marker can be landed on.
    """
    start, above = pad.ground.nav_pos, pad.air.nav_pos
    if start is None or above is None:
        return []
    starts = _start_positions(pad, start, movement)
    best: tuple[int, Marker] | None = None
    for target in _landing_candidates(pad, start, navigable, flight):
        if target.nav_pos is None:
            continue
        hits = sum(flight.accepts(_ride(pad, spot, target.nav_pos, flight).landing, target.nav_pos) for spot in starts)
        if best is None or hits > best[0]:
            best = (hits, target)
        if hits >= _GOOD_RELIABILITY * len(starts):
            break
    if best is None or best[0] < _MIN_RELIABILITY * len(starts):
        return []
    landing = best[1]
    return [
        NavEdge(pad.ground, pad.air, MoveResult.WALK, start.distance_to(above), D_JUMP_LEDGE if pad.hop else 0),
        NavEdge(pad.air, landing, MoveResult.WALK, above.distance_to(landing.nav_pos or above)),
    ]


def _push_trigger(bsp: QuakeBsp, marker: Marker) -> PushTrigger | None:
    """Return the push region of a trigger_push marker, if resolvable."""
    model = entity_model(bsp, marker.entity) if marker.entity is not None else None
    if model is None or marker.entity is None:
        return None
    return PushTrigger(
        model.mins - PLAYER_MAXS - _TRIGGER_MARGIN,
        model.maxs - PLAYER_MINS + _TRIGGER_MARGIN,
        _push_velocity(marker.entity),
    )


def _standing_spot(trigger: PushTrigger, fallback: Vec3 | None, movement: MovementSimulator) -> Vec3 | None:
    """Return where a bot stands to be pushed, jumping if it has to.

    Args:
        trigger: The push trigger.
        fallback: Spot to try when the middle of the trigger is inside a wall.
        movement: Movement simulator.

    Returns:
        Vec3 | None: Standing origin, or None if the floor is out of reach.
    """
    x, y = (trigger.mins.x + trigger.maxs.x) / 2.0, (trigger.mins.y + trigger.maxs.y) / 2.0
    heights = (trigger.maxs.z, (trigger.mins.z + trigger.maxs.z) / 2.0, trigger.mins.z)
    grounds = [movement.snap_to_ground(vec3(x, y, height)) for height in heights]
    spots = [ground.origin for ground in grounds if ground is not None and not ground.in_liquid]
    if fallback is not None:
        spots.append(fallback)
    jump = vec3(0.0, 0.0, MAX_JUMP_UP - 1.0)
    return next((spot for spot in spots if trigger.touches(spot) or trigger.touches(spot + jump)), None)


def _custom_marker(index: int, position: Vec3, airborne: bool) -> Marker:
    """Create a custom marker at a position."""
    info_pos = vec3(round(position.x), round(position.y), round(position.z))
    return Marker(
        index=index,
        classname="marker",
        info_pos=info_pos,
        nav_pos=position,
        is_custom=True,
        airborne=airborne,
        on_jump_pad=True,
    )


def _start_positions(pad: JumpPad, center: Vec3, movement: MovementSimulator) -> list[Vec3]:
    """Return the spots where a bot running onto the pad sets off."""
    positions = [center]
    for index in range(_EDGE_DIRECTIONS):
        angle = 2.0 * math.pi * index / _EDGE_DIRECTIONS
        step = vec3(math.cos(angle) * _EDGE_STEP, math.sin(angle) * _EDGE_STEP, 0.0)
        position = center
        for _ in range(_MAX_EDGE_STEPS):
            advanced = movement.step_move(position, step)
            if advanced is None or advanced[1] > STEP_HEIGHT or not _is_start(pad, advanced[0], center):
                break
            position = advanced[0]
        if position.distance_to(center) >= _EDGE_STEP:
            positions.append(position)
    return positions


def _is_start(pad: JumpPad, position: Vec3, center: Vec3) -> bool:
    """Return True where a bot is launched, or jumps off towards the trigger."""
    if pad.hop:
        return position.distance_to(center) <= _HOP_RUN_UP
    return pad.trigger.touches(position)


def _ride(pad: JumpPad, start: Vec3, target: Vec3 | None, flight: FlightSimulator) -> Ride:
    """Fly a bot off the pad, steering for the target once past the air marker.

    Args:
        pad: The jump pad.
        start: Standing origin where the bot sets off.
        target: Landing to steer for, or None for a free fall.
        flight: Flight simulator.

    Returns:
        Ride: Where the bot lands.
    """
    above = pad.air.nav_pos or start
    position = start
    velocity = heading_to(start, above) * RUN_SPEED + vec3(0.0, 0.0, JUMP_VELOCITY) if pad.hop else pad.trigger.velocity
    apex = start.z
    launched = False
    for _ in range(_MAX_RIDE_FRAMES):
        pushed = next((trigger.velocity for trigger in pad.triggers if trigger.touches(position)), None)
        launched = launched or pushed is not None
        velocity = pushed or velocity
        if velocity.z <= 0.0 and pushed is None:
            landing = flight.landing(position, velocity)
            if landing is not None:
                return Ride(landing if launched else None, apex)
        heading = _NO_HEADING
        if target is not None:
            heading = heading_to(position, target if launched and position.z > above.z - _TOUCH_BELOW else above)
        position, velocity = flight.advance(position, velocity, heading)
        apex = max(apex, position.z)
    return Ride(None, apex)


def _landing_candidates(pad: JumpPad, start: Vec3, navigable: list[Marker], flight: FlightSimulator) -> list[Marker]:
    """Return possible landings: ledges from the top down, then the free fall."""
    free = _ride(pad, start, None, flight)
    landing = free.landing
    carried = _horizontal_distance(start, landing) if landing is not None else 0.0
    reach = _STEERING_REACH + carried
    ledges: list[tuple[float, float, int, Marker]] = []
    nearby: list[tuple[float, float, int, Marker]] = []
    for marker in navigable:
        position = marker.nav_pos
        if position is None or marker.on_jump_pad or "trigger_teleport" == marker.classname:
            continue
        horizontal = _horizontal_distance(position, start)
        if horizontal <= reach and start.z + _MIN_CLIMB < position.z <= free.apex:
            ledges.append((-position.z, horizontal, marker.index, marker))
        elif landing is not None and carried >= _MIN_CARRY:
            distance = position.distance_to(landing)
            if distance < _LANDING_MATCH_RADIUS:
                nearby.append((distance, horizontal, marker.index, marker))
    ordered = sorted(ledges, key=lambda entry: entry[:3]) + sorted(nearby, key=lambda entry: entry[:3])
    return [marker for *_, marker in ordered]


def _horizontal_distance(a: Vec3, b: Vec3) -> float:
    """Return the XY-plane distance between two points."""
    return math.hypot(a.x - b.x, a.y - b.y)


def _push_velocity(entity: Entity) -> Vec3:
    """Compute the trigger_push launch velocity from its direction and speed.

    The direction is either "angle" (yaw, or -1 up / -2 down) or "angles"
    (pitch yaw roll), converted like SetMovedir() in subs.qc.
    """
    try:
        speed = float(entity.properties.get("speed", _PUSH_DEFAULT_SPEED))
    except ValueError:
        speed = _PUSH_DEFAULT_SPEED
    try:
        angle = float(entity.properties.get("angle", "0"))
    except ValueError:
        angle = 0.0
    magnitude = speed * _PUSH_SPEED_SCALE
    pitch_yaw = _parse_pitch_yaw(entity.properties.get("angles", ""))
    if "angle" not in entity.properties and pitch_yaw is not None:
        pitch, yaw = (math.radians(value) for value in pitch_yaw)
        return vec3(
            math.cos(pitch) * math.cos(yaw) * magnitude,
            math.cos(pitch) * math.sin(yaw) * magnitude,
            -math.sin(pitch) * magnitude,
        )
    if -1.0 == angle:
        return vec3(0.0, 0.0, magnitude)
    if -2.0 == angle:
        return vec3(0.0, 0.0, -magnitude)
    radians = math.radians(angle)
    return vec3(math.cos(radians) * magnitude, math.sin(radians) * magnitude, 0.0)


def _parse_pitch_yaw(angles: str) -> tuple[float, float] | None:
    """Parse the pitch and yaw of an "angles" key, or None if malformed."""
    try:
        pitch, yaw, _ = (float(value) for value in angles.split())
    except ValueError:
        return None
    return pitch, yaw
