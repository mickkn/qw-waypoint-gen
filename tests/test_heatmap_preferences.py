"""Heatmap-guided generation and validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from qw_waypoint_gen import generator
from qw_waypoint_gen.cli import app
from qw_waypoint_gen.geom.vector import vec3
from qw_waypoint_gen.heatmap.preferences import HeatmapError, HeatmapPoint, load_heatmap
from qw_waypoint_gen.nav.markers import Marker, _nudge_towards_heatmap
from qw_waypoint_gen.parsers.bsp_parser import CONTENTS_LAVA
from qw_waypoint_gen.sim.movement import GroundInfo, MoveResult


def _report() -> dict[str, Any]:
    return {
        "version": 1, "map": "testmap", "cell_size": 64,
        "cells": [{"index": [0, 0, 0], "position": [20, 10, 24], "seconds": 2.5}],
    }


def test_load_heatmap(tmp_path: Path) -> None:
    path = tmp_path / "heatmap.json"
    path.write_text(json.dumps(_report()), encoding="utf-8")
    points = load_heatmap(path, "TESTMAP")
    assert points == [HeatmapPoint(vec3(20, 10, 24), 2.5)]


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.update(version=2),
        lambda r: r.update(map="other"),
        lambda r: r.update(cell_size=0),
        lambda r: r.update(cells=[]),
        lambda r: r["cells"][0].update(seconds=-1),
        lambda r: r["cells"][0].update(position=[float("nan"), 0, 0]),
        lambda r: r["cells"][0].update(position=[100, 0, 0]),
        lambda r: r["cells"].append(r["cells"][0]),
    ],
)
def test_invalid_reports_are_rejected(tmp_path: Path, change: Any) -> None:
    path = tmp_path / "bad.json"
    report = _report()
    change(report)
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(HeatmapError):
        load_heatmap(path, "testmap")


class _Simulator:
    def __init__(self, *, blocked: bool = False, wall: bool = False, contents: int = 0, z: float = 24) -> None:
        self.blocked = blocked
        self.wall = wall
        self.contents = contents
        self.z = z

    def snap_to_ground(self, point: Any, max_drop: float) -> GroundInfo:
        return GroundInfo(vec3(point.x, point.y, self.z), False, self.contents)

    def classify_move(self, start: Any, end: Any) -> MoveResult:
        return MoveResult.BLOCKED if self.blocked else MoveResult.WALK

    def has_clear_line(self, start: Any, end: Any) -> bool:
        return not self.wall


def test_local_placement_prefers_observed_position_and_preserves_coverage() -> None:
    original = [GroundInfo(vec3(0, 0, 24), False, 0), GroundInfo(vec3(200, 0, 24), False, 0)]
    points = [HeatmapPoint(vec3(20, 10, 24), 3), HeatmapPoint(vec3(0, 0, 150), 100)]
    moved = _nudge_towards_heatmap(original, [], _Simulator(), points, 1)
    assert moved[0].origin == vec3(20, 10, 24)
    assert moved[1] == original[1]
    assert len(moved) == len(original)


@pytest.mark.parametrize(
    "sim", [_Simulator(blocked=True), _Simulator(wall=True), _Simulator(contents=CONTENTS_LAVA), _Simulator(z=60)],
)
def test_rejects_unwalkable_unsafe_or_different_floor(sim: _Simulator) -> None:
    original = [GroundInfo(vec3(0, 0, 24), False, 0)]
    assert _nudge_towards_heatmap(original, [], sim, [HeatmapPoint(vec3(20, 0, 24), 3)], 1) == original


def test_does_not_violate_existing_marker_spacing() -> None:
    original = [GroundInfo(vec3(0, 0, 24), False, 0), GroundInfo(vec3(110, 0, 24), False, 0)]
    points = [HeatmapPoint(vec3(20, 0, 24), 3)]
    assert _nudge_towards_heatmap(original, [], _Simulator(), points, 1) == original


def test_cli_accepts_heatmap_and_reports_effect(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp = tmp_path / "testmap.bsp"
    bsp.write_bytes(collision_bsp)
    report = tmp_path / "heatmap.json"
    report.write_text(json.dumps(_report()), encoding="utf-8")
    output = tmp_path / "testmap.bot"
    result = CliRunner().invoke(app, ["generate", str(bsp), "--heatmap", str(report), "--out", str(output)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["heatmap_adjusted_markers"] == 0
    assert output.exists()


def test_cli_rejects_wrong_map_without_writing_output(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp = tmp_path / "other.bsp"
    bsp.write_bytes(collision_bsp)
    report = tmp_path / "heatmap.json"
    report.write_text(json.dumps(_report()), encoding="utf-8")
    output = tmp_path / "other.bot"
    result = CliRunner().invoke(app, ["generate", str(bsp), "--heatmap", str(report), "--out", str(output)])
    assert result.exit_code != 0
    assert "does not match" in result.output
    assert not output.exists()


@pytest.mark.parametrize(("max_adjusted", "expected_adjusted", "fallback"), [(1, 1, False), (0, 0, True)])
def test_generation_retries_or_reverts_when_reachability_is_lost(
    tmp_path: Path, collision_bsp: bytes, monkeypatch: pytest.MonkeyPatch,
    max_adjusted: int, expected_adjusted: int, fallback: bool,
) -> None:
    bsp = tmp_path / "testmap.bsp"
    bsp.write_bytes(collision_bsp)
    monkeypatch.setattr(generator, "load_heatmap", lambda *_: [HeatmapPoint(vec3(1, 0, 24), 1)])
    monkeypatch.setattr(
        generator, "build_entity_markers",
        lambda *_: [Marker(index=1, classname="info_player_deathmatch", info_pos=vec3(0, 0, 24))],
    )
    monkeypatch.setattr(generator, "build_jump_pads", lambda *_: [])
    monkeypatch.setattr(generator, "build_lifts", lambda *_: [])

    def custom(*args: Any, **kwargs: Any) -> list[Marker]:
        adjusted = bool(kwargs.get("heatmap"))
        return [
            Marker(index=index, classname="marker", info_pos=vec3(index * 100 + int(adjusted), 0, 24),
                   is_custom=True, heatmap_adjusted=adjusted)
            for index in (2, 3)
        ]

    def paths(markers: list[Marker], *args: Any, **kwargs: Any) -> list[Marker]:
        if sum(marker.heatmap_adjusted for marker in markers) > max_adjusted:
            markers = markers[:2]
        for marker in markers:
            marker.paths = [other.index for other in markers if other is not marker]
        return markers

    monkeypatch.setattr(generator, "build_custom_markers", custom)
    monkeypatch.setattr(generator, "build_paths", paths)
    monkeypatch.setattr(generator, "assign_zones", lambda _: 1)
    monkeypatch.setattr(generator, "assign_goals", lambda _: 0)
    result = generator.generate_waypoints(bsp, generator.GenerationSettings(heatmap=Path("test.json")))
    assert len(result.markers) == 3
    assert sum(marker.heatmap_adjusted for marker in result.markers) == expected_adjusted
    assert result.heatmap_fallback is fallback


@pytest.mark.parametrize(("max_centered", "expected_centered", "fallback"), [(1, 1, True), (0, 0, True)])
def test_centering_retries_or_reverts_when_reachability_is_lost(
    tmp_path: Path, collision_bsp: bytes, monkeypatch: pytest.MonkeyPatch,
    max_centered: int, expected_centered: int, fallback: bool,
) -> None:
    bsp = tmp_path / "testmap.bsp"
    bsp.write_bytes(collision_bsp)
    monkeypatch.setattr(
        generator, "build_entity_markers",
        lambda *_: [Marker(index=1, classname="info_player_deathmatch", info_pos=vec3(0, 0, 24))],
    )
    monkeypatch.setattr(generator, "build_jump_pads", lambda *_: [])
    monkeypatch.setattr(generator, "build_lifts", lambda *_: [])

    def custom(*args: Any, **kwargs: Any) -> list[Marker]:
        centered = bool(kwargs.get("center_markers"))
        return [
            Marker(index=index, classname="marker", info_pos=vec3(index * 100 + int(centered), 0, 24),
                   is_custom=True, centered=centered)
            for index in (2, 3)
        ]

    def paths(markers: list[Marker], *args: Any, **kwargs: Any) -> list[Marker]:
        if sum(marker.centered for marker in markers) > max_centered:
            markers = markers[:2]
        for marker in markers:
            marker.paths = [other.index for other in markers if other is not marker]
        return markers

    monkeypatch.setattr(generator, "build_custom_markers", custom)
    monkeypatch.setattr(generator, "build_paths", paths)
    monkeypatch.setattr(generator, "assign_zones", lambda _: 1)
    monkeypatch.setattr(generator, "assign_goals", lambda _: 0)
    result = generator.generate_waypoints(bsp, generator.GenerationSettings(center_markers=True))
    assert len(result.markers) == 3
    assert sum(marker.centered for marker in result.markers) == expected_centered
    assert result.centering_fallback is fallback


def test_cli_accepts_centering_and_reports_effect(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp = tmp_path / "testmap.bsp"
    bsp.write_bytes(collision_bsp)
    result = CliRunner().invoke(app, ["generate", str(bsp), "--center-markers", "--out", str(tmp_path / "test.bot")])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["centered_markers"] == 0
    assert json.loads(result.stdout)["centering_fallback"] is False
