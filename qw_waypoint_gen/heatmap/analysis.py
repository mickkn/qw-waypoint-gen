"""Build a three-dimensional occupancy grid from qw-analyze position tracks."""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qw_waypoint_gen.heatmap.rocket_detection import detect_rocket_jumps
from qw_waypoint_gen.nav.markers import static_solid_models
from qw_waypoint_gen.parsers.bsp_parser import QuakeBsp

MAX_SAMPLE_GAP_MS = 250


class DemoAnalysisError(ValueError):
    """A demo could not be analyzed safely."""


@dataclass
class _Cell:
    milliseconds: int = 0
    samples: int = 0
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0


def _read_demo(demo: Path, analyzer: str) -> dict[str, Any]:
    # A temporary file avoids retaining a second in-memory copy of large tracks.
    with tempfile.TemporaryFile(mode="w+b") as output, tempfile.TemporaryFile(mode="w+b") as errors:
        try:
            process = subprocess.run(
                [analyzer, "-include", "positions", str(demo)],
                stdout=output,
                stderr=errors,
                check=False,
            )
        except OSError as exc:
            raise DemoAnalysisError(f"Cannot run {analyzer!r}: {exc}") from exc
        if process.returncode:
            errors.seek(0)
            detail = errors.read().decode("utf-8", errors="replace").strip()
            raise DemoAnalysisError(f"{demo}: qw-analyze failed ({process.returncode}): {detail}")
        output.seek(0)
        try:
            result = json.load(output)
        except (ValueError, UnicodeDecodeError) as exc:
            raise DemoAnalysisError(f"{demo}: invalid JSON from qw-analyze: {exc}") from exc
        errors.seek(0)
        warnings = errors.read().decode("utf-8", errors="replace").strip()
    if not isinstance(result, dict):
        raise DemoAnalysisError(f"{demo}: unexpected qw-analyze output")
    if result.get("errors"):
        raise DemoAnalysisError(f"{demo}: qw-analyze reported errors: {result['errors']}")
    result["_analyzer_warnings"] = warnings
    return result


def analyze_demos(
    bsp_path: Path, demos: list[Path], analyzer: str = "qw-analyze", cell_size: float = 64.0
) -> dict[str, Any]:
    """Aggregate match-only, alive-player occupancy into world-aligned 3D cells."""
    if not math.isfinite(cell_size) or cell_size <= 0:
        raise DemoAnalysisError("Cell size must be a positive finite number")
    if not demos:
        raise DemoAnalysisError("At least one demo is required")
    cells: dict[tuple[int, int, int], _Cell] = {}
    map_name = bsp_path.stem.lower()
    demo_summaries = []
    rocket_candidates: list[dict[str, Any]] = []
    for demo in demos:
        result = _read_demo(demo, analyzer)
        match = result.get("match")
        if not isinstance(match, dict) or not isinstance(match.get("map"), str) or not match["map"]:
            raise DemoAnalysisError(f"{demo}: no match map found; cannot verify it against {bsp_path.name}")
        if match["map"].lower() != map_name:
            raise DemoAnalysisError(f"{demo}: map {match['map']!r} does not match {bsp_path.name!r}")
        streams = result.get("streams")
        if not isinstance(streams, dict) or not isinstance(streams.get("players"), list):
            raise DemoAnalysisError(f"{demo}: missing player position streams")
        before = sum(cell.milliseconds for cell in cells.values())
        for player in streams["players"]:
            _accumulate_player(player, cells, cell_size, demo)
        duration = sum(cell.milliseconds for cell in cells.values()) - before
        if not duration:
            raise DemoAnalysisError(f"{demo}: no usable alive-player position intervals")
        candidates, rocket_status = detect_rocket_jumps(result, bsp_path, demo)
        rocket_candidates.extend(candidates)
        demo_summaries.append({
            "file": str(demo),
            "player_seconds": round(duration / 1000, 3),
            "analyzer_warnings": result.get("_analyzer_warnings", ""),
            "parse_warnings": result.get("parseWarnings", []),
            "rocket_jump_detection": rocket_status,
        })
    return {
        "version": 1,
        "map": map_name,
        "cell_size": cell_size,
        "max_sample_gap_ms": MAX_SAMPLE_GAP_MS,
        "demos": demo_summaries,
        "rocket_jump_candidates": rocket_candidates,
        "cells": [
            {
                "index": list(index),
                "position": [round(cell.x / cell.milliseconds, 3), round(cell.y / cell.milliseconds, 3),
                             round(cell.z / cell.milliseconds, 3)],
                "seconds": round(cell.milliseconds / 1000, 3),
                "samples": cell.samples,
            }
            for index, cell in sorted(cells.items())
        ],
    }


def _accumulate_player(
    player: Any, cells: dict[tuple[int, int, int], _Cell], cell_size: float, demo: Path
) -> None:
    if not isinstance(player, dict):
        raise DemoAnalysisError(f"{demo}: invalid player stream")
    position = player.get("pos")
    if position is None:
        return
    if not isinstance(position, dict):
        raise DemoAnalysisError(f"{demo}: invalid position track")
    times, xs, ys, zs = (position.get(key) for key in ("t", "x", "y", "z"))
    if not isinstance(times, list) or not isinstance(xs, list) or not isinstance(ys, list) or not isinstance(zs, list):
        raise DemoAnalysisError(f"{demo}: malformed position tracks")
    if len({len(times), len(xs), len(ys), len(zs)}) != 1:
        raise DemoAnalysisError(f"{demo}: malformed position tracks")
    for i, t in enumerate(times):
        if (
            not isinstance(t, int) or (i and t < times[i - 1])
            or any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in (xs[i], ys[i], zs[i]))
        ):
            raise DemoAnalysisError(f"{demo}: invalid position sample")
    alive = player.get("alive")
    if not isinstance(alive, list):
        raise DemoAnalysisError(f"{demo}: missing alive intervals")
    intervals: list[tuple[int, int]] = []
    for span in alive:
        if (
            not isinstance(span, dict) or not isinstance(span.get("s"), int)
            or not isinstance(span.get("e"), int) or span["e"] < span["s"]
            or (intervals and span["s"] < intervals[-1][1])
        ):
            raise DemoAnalysisError(f"{demo}: malformed alive intervals")
        intervals.append((span["s"], span["e"]))
    span_index = 0
    for i in range(len(times) - 1):
        t, next_t = times[i], times[i + 1]
        xyz = (xs[i], ys[i], zs[i])
        # Do not invent occupancy across lost updates or between lives.
        if next_t - t > MAX_SAMPLE_GAP_MS:
            continue
        while span_index < len(intervals) and intervals[span_index][1] <= t:
            span_index += 1
        if span_index == len(intervals):
            break
        start, end = intervals[span_index]
        duration = max(0, min(next_t, end) - max(t, start))
        if not duration:
            continue
        scaled = tuple(value / cell_size for value in xyz)
        if not all(math.isfinite(value) for value in scaled):
            raise DemoAnalysisError(f"{demo}: cell size is too small for the recorded coordinates")
        index = tuple(math.floor(value) for value in scaled)
        cell = cells.setdefault(index, _Cell())
        cell.milliseconds += duration
        cell.samples += 1
        cell.x += xyz[0] * duration
        cell.y += xyz[1] * duration
        cell.z += xyz[2] * duration


def map_surfaces(bsp_path: Path) -> list[dict[str, Any]]:
    """Return renderable world and static-brush polygons for the map views."""
    bsp = QuakeBsp.load(bsp_path)
    surfaces = bsp.surfaces()
    for model in static_solid_models(bsp):
        surfaces.extend(bsp.surfaces(model))
    return [
        {
            "vertices": [[v.x, v.y, v.z] for v in surface.vertices],
            "normal": [surface.normal.x, surface.normal.y, surface.normal.z],
            "floor": surface.normal.z >= 0.7 and not surface.texture.lower().startswith(("*lava", "*slime")),
        }
        for surface in surfaces
        if not surface.texture.lower().startswith("sky")
    ]
