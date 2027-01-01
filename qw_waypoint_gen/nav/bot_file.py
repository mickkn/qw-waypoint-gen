"""Read KTX route commands and resolve marker positions against a BSP."""

from __future__ import annotations

import math
import re
import shlex
from pathlib import Path
from typing import Any

from qw_waypoint_gen.nav.edges import D_ROCKET_JUMP
from qw_waypoint_gen.nav.goals import _spawnflags
from qw_waypoint_gen.nav.markers import (
    FROGBOT_MAX_MARKERS,
    KTX_MAX_MARKERS,
    build_entity_markers,
    static_solid_models,
)
from qw_waypoint_gen.parsers.bsp_parser import QuakeBsp
from qw_waypoint_gen.sim.hull_trace import HULL_POINT, CompositeTracer, HullTracer
from qw_waypoint_gen.sim.movement import MovementSimulator


class BotFileError(ValueError):
    """A waypoint file cannot be interpreted."""


_MARKER_FLAG_BITS = ((1, "u"), (8, "6"), (16, "b"), (64, "t"), (128, "e"), (32, "f"))
_PATH_FLAG_BITS = ((2, "w"), (256, "6"), (D_ROCKET_JUMP, "r"), (1024, "j"), (2048, "v"))


def _entity_waypoints(
    bsp_path: Path, entity_file: Path | None = None
) -> tuple[QuakeBsp, list[dict[str, Any]]]:
    """Build the entity waypoint list shared by both route formats."""
    bsp = QuakeBsp.load(bsp_path, entity_file)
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
            "spawnflags": _spawnflags(marker),
        })
    return bsp, markers


def load_bot_file(bsp_path: Path, bot_path: Path, entity_file: Path | None = None) -> dict[str, Any]:
    """Resolve KTX entity marker numbering and read custom markers and paths."""
    _, markers = _entity_waypoints(bsp_path, entity_file)

    commands: list[tuple[int, list[str]]] = []
    ignored: set[str] = set()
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
            if position != rounded:
                ignored.add(f"line {line_number}: fractional marker coordinates rounded")
            markers.append({
                "index": len(markers) + 1, "position": rounded, "classname": "marker",
                "custom": True, "zone": 0, "goal": 0, "flags": "", "paths": [],
                "position_estimated": False,
            })

    paths: dict[tuple[int, int], dict[str, Any]] = {}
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
                unknown = set(tokens[2]) - set("u6btefn") if tokens[2] != "(none)" else set()
                if unknown:
                    ignored.add(f"unknown marker flags {''.join(sorted(unknown))} on marker {index}")
                marker["flags"] = (
                    "" if tokens[2] == "(none)" else "".join(dict.fromkeys(c for c in tokens[2] if c in "u6btefn"))
                )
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
                unknown = set(tokens[3]) - set("w6rjva") if tokens[3] != "(none)" else set()
                if unknown:
                    ignored.add(f"unknown path flags {''.join(sorted(unknown))} on {index}:{slot}")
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
        "file": bot_path.name, "format": "ktx", "max_markers": KTX_MAX_MARKERS,
        "markers": markers, "ignored_commands": sorted(ignored), "death_height": death_height,
    }


def load_frogbot_qc(bsp_path: Path, qc_path: Path, entity_file: Path | None = None) -> dict[str, Any]:
    """Read Frogbot waypoint assignments and resolve their BSP entity markers."""
    _, markers = _entity_waypoints(bsp_path, entity_file)
    try:
        source = qc_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise BotFileError(str(exc)) from exc

    marker_info = re.search(r"/\*\s*MarkerInfo\b(.*?)\*/", source, re.DOTALL)
    declared_start = re.search(r"//\s*custom markers start at m(\d+)\b", source, re.IGNORECASE)
    marker_positions: dict[int, tuple[str, list[int]]] = {}
    if marker_info:
        for line in marker_info.group(1).splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(r"\s*m(\d+)\s+(\S+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+);\s*", line)
            if not match:
                raise BotFileError(f"invalid MarkerInfo entry: {line.strip()[:80]}")
            index = int(match.group(1))
            if index in marker_positions:
                raise BotFileError(f"duplicate MarkerInfo entry for marker {index}")
            marker_positions[index] = (match.group(2), [int(match.group(i)) for i in (3, 4, 5)])

    body_source = re.sub(r"/\*.*?\*/|//[^\r\n]*", "", source, flags=re.DOTALL)
    body_match = re.search(r"\bvoid\s*\(\s*\)\s*\w+\s*=\s*\{(.*?)\};", body_source, re.DOTALL)
    if not body_match:
        raise BotFileError("missing Frogbot waypoint function body")
    statements = [statement.strip() for statement in body_match.group(1).split(";") if statement.strip()]

    custom_start: int | None = None
    custom_positions: list[list[int]] = []
    assignments: list[tuple[int, str, re.Match[str]]] = []
    ignored: set[str] = set()
    outside = body_source[:body_match.start()] + body_source[body_match.end():]
    wrapper = re.fullmatch(
        r'\s*#include\s+"maps\.h"\s*#ifdef\s+MAP_([A-Za-z0-9_]+)\s*#endif\s*',
        outside,
    )
    if outside.strip() and not wrapper:
        ignored.add("unsupported QC content outside the waypoint function")
    elif wrapper and not re.search(
        rf"\bvoid\s*\(\s*\)\s*map_{re.escape(wrapper.group(1))}\s*=", body_match.group()
    ):
        ignored.add("QC map guard does not match waypoint function")
    pattern = re.compile(
        r"(?P<custom_start>custom_marker_start\s*=\s*(?P<custom_start_value>\d+))"
        r"|(?P<custom>N\(\s*(?:(?P<n_x>-?\d+)\s*,\s*(?P<n_y>-?\d+)\s*,\s*(?P<n_z>-?\d+)"
        r"|'(?P<v_x>-?\d+)\s+(?P<v_y>-?\d+)\s+(?P<v_z>-?\d+)')\s*\))"
        r"|(?P<ignore>LSQ\(\))"
        r"|Z(?P<zone>\d+)\(m(?P<zone_index>\d+)\)"
        r"|G(?P<goal>\d+)\(m(?P<goal_index>\d+)\)"
        r"|m(?P<type_index>\d+)\.T\s*=\s*(?P<type_bits>\d+)"
        r"|m(?P<view_index>\d+)\.view_ofs_z\s*=\s*(?P<view_value>[+-]?(?:\d+(?:\.\d*)?|\.\d+))"
        r"|m(?P<path_index>\d+)\.P(?P<path_slot>[0-7])\s*=\s*m(?P<path_destination>\d+)"
        r"|m(?P<description_index>\d+)\.D(?P<description_slot>[0-7])\s*=\s*(?P<description_bits>\d+)"
        r"|(?P<angles>m(?P<angle_index>\d+)\.rj_angles\s*=\s*'\s*"
        r"(?P<pitch>[+-]?\d+(?:\.\d+)?)\s+(?P<yaw>[+-]?\d+(?:\.\d+)?)\s+[+-]?0(?:\.0+)?\s*'"
        r")"
    )
    legacy_vectors = False
    for statement in statements:
        match = pattern.fullmatch(statement)
        if not match:
            ignored.add(f"unsupported QC statement: {statement[:80]}")
            continue
        groups = match.groupdict()
        kind = next((name for name, value in groups.items() if value is not None), None)
        if kind == "custom_start":
            custom_start = int(groups["custom_start_value"])
        elif kind == "custom":
            prefix = "v" if groups["v_x"] is not None else "n"
            legacy_vectors |= prefix == "v"
            custom_positions.append([int(groups[f"{prefix}_{axis}"]) for axis in ("x", "y", "z")])
        elif kind not in ("ignore",):
            assignments.append((0, kind or "", match))

    if custom_start is not None and custom_start != len(markers) + 1:
        raise BotFileError(
            f"custom_marker_start is {custom_start}, but the BSP provides {len(markers)} Frogbot entity markers"
        )
    if declared_start is not None and int(declared_start.group(1)) != len(markers) + 1:
        raise BotFileError(
            f"custom markers start at m{declared_start.group(1)}, "
            f"but the BSP provides {len(markers)} Frogbot entity markers"
        )
    if custom_positions and custom_start is None and declared_start is None and not legacy_vectors:
        ignored.add("missing custom_marker_start for custom markers")
    entity_count = len(markers)
    markers.extend({
        "index": entity_count + index + 1, "position": position, "classname": "marker",
        "custom": True, "zone": 0, "goal": 0, "flags": "", "paths": [],
        "position_estimated": False, "type_bits": 0,
    } for index, position in enumerate(custom_positions))
    for index, (classname, position) in sorted(marker_positions.items()):
        if not 1 <= index <= len(markers):
            raise BotFileError(
                f"MarkerInfo references marker {index}, but the BSP and N() statements provide {len(markers)}"
            )
        marker = markers[index - 1]
        if (classname == "marker") != marker["custom"]:
            raise BotFileError(f"MarkerInfo marker {index} does not match the BSP entity/custom marker boundary")
        marker["classname"] = classname
        if not marker["custom"]:
            marker["position"] = position

    paths: dict[tuple[int, int], dict[str, Any]] = {}
    marker_angles: dict[int, list[float]] = {}
    for _, kind, match in assignments:
        groups = match.groupdict()
        if kind == "zone":
            zone, index = int(groups["zone"]), int(groups["zone_index"])
            if not 1 <= index <= len(markers):
                raise BotFileError(f"zone assignment references missing marker {index}")
            markers[index - 1]["zone"] = zone
        elif kind == "goal":
            goal, index = int(groups["goal"]), int(groups["goal_index"])
            if not 1 <= index <= len(markers):
                raise BotFileError(f"goal assignment references missing marker {index}")
            markers[index - 1]["goal"] = goal
        elif kind == "type_index":
            index, bits = int(groups["type_index"]), int(groups["type_bits"])
            if not 1 <= index <= len(markers):
                raise BotFileError(f"type assignment references missing marker {index}")
            markers[index - 1]["type_bits"] = bits
            markers[index - 1]["flags"] = "".join(letter for bit, letter in _MARKER_FLAG_BITS if bits & bit)
        elif kind == "view_index":
            index, offset = int(groups["view_index"]), float(groups["view_value"])
            if not 1 <= index <= len(markers):
                raise BotFileError(f"view offset references missing marker {index}")
            if not math.isfinite(offset):
                raise BotFileError(f"view offset for marker {index} must be finite")
            markers[index - 1]["view_offset"] = offset
        elif kind == "path_index":
            index = int(groups["path_index"])
            slot = int(groups["path_slot"])
            destination = int(groups["path_destination"])
            paths.setdefault((index, slot), {"slot": slot, "flags": ""})["to"] = destination
        elif kind == "description_index":
            index = int(groups["description_index"])
            slot = int(groups["description_slot"])
            bits = int(groups["description_bits"])
            path = paths.setdefault((index, slot), {"slot": slot, "flags": "", "description_bits": 0})
            path["description_bits"] = bits
            path["flags"] = "".join(letter for bit, letter in _PATH_FLAG_BITS if bits & bit)
        elif kind == "angles":
            index = int(groups["angle_index"])
            angles = [float(groups["pitch"]), float(groups["yaw"])]
            if not all(math.isfinite(value) for value in angles):
                raise BotFileError(f"rocket-jump angles for marker {index} must be finite")
            marker_angles[index] = angles

    for (index, _), path in sorted(paths.items()):
        if not 1 <= index <= len(markers):
            raise BotFileError(f"path source marker {index} does not exist")
        if "to" not in path:
            ignored.add(f"metadata on empty path {index}:{path['slot']}")
            continue
        if not 1 <= path["to"] <= len(markers):
            raise BotFileError(f"path destination marker {path['to']} does not exist")
        if path["flags"].find("r") >= 0 and index in marker_angles:
            pitch, yaw = marker_angles[index]
            path["rocket_jump"] = [pitch, yaw, 0]
        markers[index - 1]["paths"].append(path)
    for marker in markers:
        marker["paths"].sort(key=lambda path: path["slot"])
    for index, angles in marker_angles.items():
        if not 1 <= index <= len(markers):
            raise BotFileError(f"rocket-jump angle marker {index} does not exist")
        marker = markers[index - 1]
        marker["rj_angles"] = angles
        for path in marker["paths"]:
            if "r" in path["flags"]:
                path["rocket_jump"] = [angles[0], angles[1], 0]

    return {
        "file": qc_path.name, "format": "fbca" if legacy_vectors else "frogbot", "max_markers": FROGBOT_MAX_MARKERS,
        "markers": markers, "ignored_commands": sorted(ignored), "death_height": None,
        "map_name": bsp_path.stem,
        "compatibility_warnings": (
            [("Legacy QC entity numbering and flag behavior may differ from the target engine; "
              "verify the matching BSP and test the converted route in game.")] if legacy_vectors else []
        ),
    }


def load_waypoint_file(bsp_path: Path, route_path: Path, entity_file: Path | None = None) -> dict[str, Any]:
    """Load a KTX .bot or Frogbot waypoint .qc file."""
    if route_path.suffix.lower() == ".qc":
        return load_frogbot_qc(bsp_path, route_path, entity_file)
    return load_bot_file(bsp_path, route_path, entity_file)
