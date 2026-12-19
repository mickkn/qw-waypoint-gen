"""Find possible rocket jumps using recorded self-damage, shots, and movement."""

from __future__ import annotations

import bisect
import math
from pathlib import Path
from typing import Any

from qw_waypoint_gen.geom.vector import Vec3, vec3
from qw_waypoint_gen.nav.markers import static_solid_models
from qw_waypoint_gen.parsers.bsp_parser import CONTENTS_LAVA, CONTENTS_SLIME, QuakeBsp
from qw_waypoint_gen.sim.hull_trace import HULL_POINT, CompositeTracer, HullTracer
from qw_waypoint_gen.sim.movement import MovementSimulator

_MAX_GAP_MS = 250
_MAX_SPEED = 1500.0
_MAX_FLIGHT_MS = 2500
_MIN_RISE = 64.0


def detect_rocket_jumps(result: dict[str, Any], bsp_path: Path, demo: Path) -> tuple[list[dict[str, Any]], str]:
    """Return possible jumps and an explicit status for missing event streams."""
    shots = result.get("shots")
    damage = result.get("damage")
    if not isinstance(shots, dict) or not isinstance(shots.get("shots"), list):
        return [], "unavailable: no shot stream"
    if not isinstance(damage, dict) or not isinstance(damage.get("events"), list):
        return [], "unavailable: no damage stream"
    events = [
        event for event in damage["events"]
        if isinstance(event, dict) and event.get("weapon") == "rl" and event.get("isSelf") is True
        and isinstance(event.get("time"), int) and isinstance(event.get("attacker"), str)
        and event.get("attacker") == event.get("victim")
    ]
    source = damage.get("source", "unspecified")
    if not events:
        return [], f"no recorded rocket self-damage (damage source: {source}; coverage may be incomplete)"
    bsp = QuakeBsp.load(bsp_path)
    movement = MovementSimulator(
        CompositeTracer.for_player(bsp, static_solid_models(bsp)),
        HullTracer.for_world_hull(bsp, HULL_POINT),
    )
    return find_candidates(result["streams"]["players"], shots["shots"], events, movement, str(demo), damage["events"]), (
        f"analyzed (damage source: {source})"
    )


def find_candidates(
    players: list[Any], shots: list[Any], damage: list[Any], movement: MovementSimulator, demo: str,
    all_damage: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """Correlate a rocket shot and self-splash with a continuous grounded-to-grounded flight."""
    tracks: dict[str, list[dict[str, Any]]] = {}
    for player in players:
        if isinstance(player, dict) and isinstance(player.get("name"), str):
            tracks.setdefault(player["name"], []).append(player)
    rockets: dict[str, list[int]] = {}
    for shot in shots:
        if (isinstance(shot, dict) and shot.get("weapon") == "rl" and shot.get("source") == "sound"
                and isinstance(shot.get("player"), str) and isinstance(shot.get("time"), int)):
            rockets.setdefault(shot["player"], []).append(shot["time"])
    for times in rockets.values():
        times.sort()
    candidates = []
    seen: set[tuple[str, int]] = set()
    for event in damage:
        name, impact = event["attacker"], event["time"]
        matching = tracks.get(name, [])
        if len(matching) != 1:
            continue
        times = rockets.get(name, [])
        # A tracked impact can precede its sound by one frame.
        index = bisect.bisect_right(times, impact + 40) - 1
        if index < 0 or impact - times[index] > 300 or (name, times[index]) in seen:
            continue
        shot_time = times[index]
        seen.add((name, shot_time))
        candidate = _trajectory(matching[0], shot_time, impact, movement)
        if candidate is not None and not any(
            isinstance(other, dict) and other.get("victim") == name and other.get("attacker") != name
            and isinstance(other.get("time"), int) and impact - 250 <= other["time"] <= candidate["land_ms"]
            for other in (all_damage or [])
        ):
            candidates.append({"demo": demo, "player": name, "shot_ms": shot_time, "impact_ms": impact, **candidate})
    return candidates


def _ground(movement: MovementSimulator, pos: Vec3) -> Vec3 | None:
    ground = movement.snap_to_ground(vec3(pos.x, pos.y, pos.z + 1), max_drop=30)
    if (
        ground is None or ground.in_liquid or ground.contents in (CONTENTS_LAVA, CONTENTS_SLIME)
        or abs(ground.origin.z - pos.z) > 8
    ):
        return None
    return ground.origin


def _trajectory(player: dict[str, Any], shot: int, impact: int, movement: MovementSimulator) -> dict[str, Any] | None:
    pos = player.get("pos")
    if not isinstance(pos, dict):
        return None
    times, xs, ys, zs = (pos.get(key) for key in ("t", "x", "y", "z"))
    if not isinstance(times, list) or not isinstance(xs, list) or not isinstance(ys, list) or not isinstance(zs, list):
        return None
    if len({len(times), len(xs), len(ys), len(zs)}) != 1 or not times:
        return None
    alive = player.get("alive")
    if not isinstance(alive, list):
        return None
    span = next((s for s in alive if isinstance(s, dict) and s.get("s", math.inf) <= shot
                 and s.get("e", -math.inf) > impact), None)
    if span is None:
        return None
    start_index = bisect.bisect_right(times, shot) - 1
    if start_index < 0 or shot - times[start_index] > 100:
        return None
    start: Vec3 | None = None
    start_pos: Vec3 | None = None
    while start_index >= 0 and times[start_index] >= max(shot - 250, span["s"]):
        start_pos = _sample(xs, ys, zs, start_index)
        if start_pos is None:
            return None
        start = _ground(movement, start_pos)
        if start is not None:
            break
        start_index -= 1
    if start is None or start_pos is None:
        return None
    peak = start_pos.z
    previous = start_pos
    previous_time = times[start_index]
    airborne = False
    trajectory = [[previous_time, *start_pos.as_tuple()]]
    for i in range(start_index + 1, len(times)):
        timestamp = times[i]
        if timestamp > shot + _MAX_FLIGHT_MS or timestamp >= span["e"]:
            break
        elapsed = timestamp - previous_time
        point = _sample(xs, ys, zs, i)
        if point is None:
            return None
        if (elapsed <= 0 or elapsed > _MAX_GAP_MS or point.distance_to(previous) > _MAX_SPEED * elapsed / 1000
                or not movement.has_clear_line(previous + vec3(0, 0, 1), point + vec3(0, 0, 1))):
            return None
        trajectory.append([timestamp, *point.as_tuple()])
        peak = max(peak, point.z)
        if point.z - start.z >= _MIN_RISE and timestamp <= impact + 500:
            airborne = True
        if airborne and timestamp >= impact and point.z <= previous.z:
            landing = _ground(movement, point)
            if landing is not None:
                return {
                    "start": list(start.as_tuple()), "end": list(landing.as_tuple()),
                    "land_ms": timestamp, "peak_z": round(peak, 3), "trajectory": trajectory,
                }
        previous, previous_time = point, timestamp
    return None


def _sample(xs: list[Any], ys: list[Any], zs: list[Any], i: int) -> Vec3 | None:
    values = (xs[i], ys[i], zs[i])
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        return None
    return vec3(*values)
