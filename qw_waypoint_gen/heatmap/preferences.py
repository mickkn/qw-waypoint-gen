"""Read occupancy reports as optional, local marker-placement hints."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeGuard

from qw_waypoint_gen.geom.vector import Vec3, vec3


class HeatmapError(ValueError):
    """A heatmap report is invalid or belongs to another map."""


@dataclass(frozen=True)
class HeatmapPoint:
    """A time-weighted observed position and its occupancy."""

    position: Vec3
    seconds: float


def load_heatmap(path: Path, map_name: str) -> list[HeatmapPoint]:
    """Read and validate a version 1 heatmap report for the requested map."""
    data = _read_report(path, map_name)
    size = data.get("cell_size")
    if not _positive_number(size):
        raise HeatmapError(f"{path}: invalid cell size")
    cells = data.get("cells")
    if not isinstance(cells, list) or not cells:
        raise HeatmapError(f"{path}: heatmap must contain cells")
    result: list[HeatmapPoint] = []
    seen: set[tuple[int, int, int]] = set()
    for cell in cells:
        if not isinstance(cell, dict):
            raise HeatmapError(f"{path}: invalid heatmap cell")
        index, position, seconds = cell.get("index"), cell.get("position"), cell.get("seconds")
        if (
            not isinstance(index, list) or len(index) != 3
            or any(type(i) is not int for i in index)
            or not isinstance(position, list) or len(position) != 3
            or any(not _finite_number(value) for value in position)
            or not _positive_number(seconds)
        ):
            raise HeatmapError(f"{path}: invalid heatmap cell")
        key = (index[0], index[1], index[2])
        if key in seen:
            raise HeatmapError(f"{path}: duplicate heatmap cell {key}")
        seen.add(key)
        # Report positions are rounded to 0.001 units.
        if any(value / size < i - 0.001 / size or value / size > i + 1 + 0.001 / size
               for value, i in zip(position, index, strict=True)):
            raise HeatmapError(f"{path}: position outside heatmap cell {key}")
        result.append(HeatmapPoint(vec3(*position), float(seconds)))
    return result


def _read_report(path: Path, map_name: str) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as file:
            data: Any = json.load(file)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise HeatmapError(f"{path}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != 1:
        raise HeatmapError(f"{path}: expected a version 1 heatmap report")
    if not isinstance(data.get("map"), str) or data["map"].lower() != map_name.lower():
        raise HeatmapError(f"{path}: heatmap map does not match {map_name!r}")
    return data


def load_rocket_candidates(path: Path, map_name: str) -> list[tuple[Vec3, Vec3]]:
    """Read detected routes; reject old reports without detection information."""
    data = _read_report(path, map_name)
    candidates = data.get("rocket_jump_candidates")
    demos = data.get("demos")
    if not isinstance(candidates, list) or not isinstance(demos, list) or not demos:
        raise HeatmapError(f"{path}: report has no rocket-jump detection data; analyze the demos again")
    if any(not isinstance(d, dict) or not isinstance(d.get("rocket_jump_detection"), str) for d in demos):
        raise HeatmapError(f"{path}: missing rocket-jump detection status")
    if all(d["rocket_jump_detection"].startswith("unavailable:") for d in demos):
        raise HeatmapError(f"{path}: rocket-jump detection was unavailable for all demos")
    result: list[tuple[Vec3, Vec3]] = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            raise HeatmapError(f"{path}: invalid rocket-jump candidate")
        start, end = candidate.get("start"), candidate.get("end")
        if (
            not isinstance(start, list) or not isinstance(end, list)
            or len(start) != 3 or len(end) != 3
            or any(not _finite_number(value) for value in (*start, *end))
        ):
            raise HeatmapError(f"{path}: invalid rocket-jump candidate coordinates")
        result.append((vec3(*start), vec3(*end)))
    return result


def _finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _positive_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and _finite_number(value) and value > 0
