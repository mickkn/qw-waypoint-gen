"""Read KTX route commands and resolve marker positions against a BSP."""

from __future__ import annotations

import math
import shlex
from pathlib import Path
from typing import Any

from qw_waypoint_gen.nav.markers import build_entity_markers, static_solid_models
from qw_waypoint_gen.parsers.bsp_parser import QuakeBsp
from qw_waypoint_gen.sim.hull_trace import HULL_POINT, CompositeTracer, HullTracer
from qw_waypoint_gen.sim.movement import MovementSimulator


class BotFileError(ValueError):
    """A route file cannot be interpreted."""


def load_bot_file(bsp_path: Path, bot_path: Path) -> dict[str, Any]:
    """Resolve KTX entity marker numbering and read custom markers and paths."""
    bsp = QuakeBsp.load(bsp_path)
    sim = MovementSimulator(
        CompositeTracer.for_player(bsp, static_solid_models(bsp)),
        HullTracer.for_world_hull(bsp, HULL_POINT),
    )
    markers: list[dict[str, Any]] = []
    for marker in build_entity_markers(bsp, sim):
        pos = marker.nav_pos or marker.info_pos
        markers.append({
            "index": marker.index, "position": list(pos.as_tuple()), "classname": marker.classname,
            "custom": False, "zone": 0, "goal": 0, "flags": "", "paths": [],
            "position_estimated": marker.nav_pos is None,
        })

    commands: list[tuple[int, list[str]]] = []
    for line_number, line in enumerate(bot_path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.split("//", 1)[0].strip()
        if not line:
            continue
        try:
            tokens = shlex.split(line)
        except ValueError as exc:
            raise BotFileError(f"line {line_number}: {exc}") from exc
        if not tokens:
            continue
        commands.append((line_number, tokens))
        if tokens[0].lower() == "createmarker":
            if len(tokens) != 4:
                raise BotFileError(f"line {line_number}: CreateMarker requires three coordinates")
            try:
                position = [float(value) for value in tokens[1:]]
            except ValueError as exc:
                raise BotFileError(f"line {line_number}: invalid marker coordinates") from exc
            if not all(math.isfinite(value) for value in position):
                raise BotFileError(f"line {line_number}: marker coordinates must be finite")
            rounded = [math.floor(value + 0.5) if value >= 0 else math.ceil(value - 0.5) for value in position]
            markers.append({
                "index": len(markers) + 1, "position": rounded, "classname": "marker",
                "custom": True, "zone": 0, "goal": 0, "flags": "", "paths": [],
                "position_estimated": False,
            })

    paths: dict[tuple[int, int], dict[str, Any]] = {}
    ignored: set[str] = set()
    death_height: int | None = None
    for line_number, tokens in commands:
        command = tokens[0].lower()
        if command == "createmarker":
            continue
        if command == "setmapdeathheight":
            try:
                if len(tokens) != 2:
                    raise ValueError("expected one integer")
                death_height = int(tokens[1])
            except ValueError as exc:
                raise BotFileError(f"line {line_number}: invalid SetMapDeathHeight: {exc}") from exc
            continue
        sizes = {"setzone": 3, "setgoal": 3, "setmarkerflag": 3, "setmarkerpath": 4,
                 "setmarkerpathflags": 4, "setrocketjumppathfields": 6,
                 "setmarkerviewofs": 3, "setmarkerpathanglehint": 4}
        if command not in sizes:
            ignored.add(tokens[0])
            continue
        if len(tokens) != sizes[command]:
            raise BotFileError(f"line {line_number}: wrong number of arguments for {tokens[0]}")
        try:
            index = int(tokens[1])
            if not 1 <= index <= len(markers):
                raise ValueError(f"marker {index} does not exist")
            marker = markers[index - 1]
            if command in ("setzone", "setgoal"):
                marker[command[3:]] = int(tokens[2])
            elif command == "setmarkerflag":
                marker["flags"] = "".join(dict.fromkeys(c for c in tokens[2] if c in "u6btefn"))
            elif command == "setmarkerpath":
                slot, dest = int(tokens[2]), int(tokens[3])
                if not 0 <= slot < 8 or not 1 <= dest <= len(markers):
                    raise ValueError(f"invalid path slot {slot} or destination {dest}")
                path = paths.setdefault((index, slot), {"slot": slot, "flags": ""})
                path["to"] = dest
            elif command == "setmarkerpathflags":
                slot = int(tokens[2])
                if not 0 <= slot < 8:
                    raise ValueError(f"invalid path slot {slot}")
                path = paths.setdefault((index, slot), {"slot": slot, "flags": ""})
                path["flags"] = "".join(dict.fromkeys(c for c in tokens[3] if c in "w6rjva"))
                if "r" in tokens[3]:
                    path["rocket_jump"] = [78.25, -1.0, path.get("rocket_jump", [0, 0, 0])[2]]
            elif command == "setmarkerviewofs":
                offset = float(tokens[2])
                if not math.isfinite(offset):
                    raise ValueError("view offset must be finite")
                marker["view_offset"] = offset
            elif command in ("setmarkerpathanglehint", "setrocketjumppathfields"):
                slot = int(tokens[2])
                if not 0 <= slot < 8:
                    raise ValueError(f"invalid path slot {slot}")
                path = paths.setdefault((index, slot), {"slot": slot, "flags": ""})
                if command == "setmarkerpathanglehint":
                    hint = int(tokens[3])
                    path["angle_hint"] = hint
                    path["flags"] = path["flags"].replace("a", "") + ("a" if hint else "")
                else:
                    pitch, yaw = float(tokens[3]), float(tokens[4])
                    if not math.isfinite(pitch) or not math.isfinite(yaw):
                        raise ValueError("rocket jump angles must be finite")
                    path["rocket_jump"] = [pitch, yaw, int(tokens[5])]
        except ValueError as exc:
            raise BotFileError(f"line {line_number}: {exc}") from exc
    for (index, _), path in sorted(paths.items()):
        if "to" in path:
            markers[index - 1]["paths"].append(path)
        else:
            ignored.add(f"metadata on empty path {index}:{path['slot']}")
    return {
        "file": bot_path.name, "markers": markers, "ignored_commands": sorted(ignored), "death_height": death_height,
    }
