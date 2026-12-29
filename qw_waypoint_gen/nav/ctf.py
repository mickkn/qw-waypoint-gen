"""CTF support: markers for flags and team spawns."""

from __future__ import annotations

import logging

from qw_waypoint_gen.geom.vector import vec3
from qw_waypoint_gen.nav.markers import Marker, _snap_entity, is_deathmatch_entity
from qw_waypoint_gen.parsers.bsp_parser import QuakeBsp
from qw_waypoint_gen.sim.movement import MovementSimulator

_LOG = logging.getLogger(__name__)

# Entities KTX treats as flags or team spawns. None of them gets a Frogbot
# marker of its own, so they are covered with custom markers.
CTF_CLASSNAMES = (
    "item_flag_team1",
    "item_flag_team2",
    "item_tfgoal",
    "info_player_team1",
    "info_player_team2",
    "info_player_team1_deathmatch",
    "info_player_team2_deathmatch",
    "info_player_teamspawn",
    "i_p_t",
)
_DUPLICATE_DISTANCE = 32.0


def missing_flags(bsp: QuakeBsp) -> list[str]:
    """Return the flag classnames KTX requires for CTF that the map lacks."""
    teams = set()
    for entity in bsp.entities():
        if entity.classname in ("item_flag_team1", "item_flag_team2"):
            teams.add(entity.classname)
        elif "item_tfgoal" == entity.classname:
            # TF team numbers are inverted relative to KTX: 1 is blue (team1 flag).
            team = entity.properties.get("team_no")
            if team in ("1", "2"):
                teams.add(f"item_flag_team{team}")
    return [name for name in ("item_flag_team1", "item_flag_team2") if name not in teams]


def build_ctf_markers(bsp: QuakeBsp, sim: MovementSimulator, existing: list[Marker]) -> list[Marker]:
    """Create protected custom markers on flags and team spawns.

    Args:
        bsp: Parsed BSP file.
        sim: Movement simulator for ground snapping.
        existing: Already-numbered markers; new ones are numbered after them.

    Returns:
        list[Marker]: One marker per distinct, standable CTF position.
    """
    positions = [marker.nav_pos for marker in existing if marker.nav_pos is not None]
    markers: list[Marker] = []
    for entity in bsp.entities():
        if entity.classname not in CTF_CLASSNAMES or entity.origin is None or not is_deathmatch_entity(entity):
            continue
        ground = _snap_entity(sim, entity.origin)
        if ground is None:
            _LOG.warning("No standable spot for CTF entity %s at %s", entity.classname, entity.origin.as_tuple())
            continue
        if any(ground.origin.distance_to(position) < _DUPLICATE_DISTANCE for position in positions):
            continue
        positions.append(ground.origin)
        markers.append(Marker(
            index=len(existing) + len(markers) + 1,
            classname="marker",
            info_pos=vec3(round(ground.origin.x), round(ground.origin.y), round(ground.origin.z)),
            nav_pos=ground.origin,
            is_custom=True,
            in_liquid=ground.in_liquid,
            contents=ground.contents,
            keep=True,
        ))
    return markers
