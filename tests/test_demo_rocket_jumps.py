"""Demo rocket-jump detection and report validation."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from qw_waypoint_gen.cli import app
from qw_waypoint_gen.geom.vector import vec3
from qw_waypoint_gen.heatmap.preferences import HeatmapError, load_rocket_candidates
from qw_waypoint_gen.heatmap.rocket_detection import detect_rocket_jumps, find_candidates
from qw_waypoint_gen.sim.movement import GroundInfo


class _Ground:
    def snap_to_ground(self, point: Any, max_drop: float) -> GroundInfo:
        return GroundInfo(vec3(point.x, point.y, 24), False, 0)

    def has_clear_line(self, start: Any, end: Any) -> bool:
        return True


def _data() -> tuple[list[Any], list[Any], list[Any]]:
    player = {
        "name": "player",
        "pos": {
            "t": [0, 100, 200, 300, 400, 500, 600, 700],
            "x": [0, 0, 20, 40, 60, 80, 100, 120],
            "y": [0] * 8,
            "z": [24, 24, 60, 100, 120, 100, 60, 24],
        },
        "alive": [{"s": 0, "e": 800}],
    }
    return (
        [player],
        [{"player": "player", "time": 100, "weapon": "rl", "source": "sound"}],
        [{"attacker": "player", "victim": "player", "time": 120, "weapon": "rl", "isSelf": True}],
    )


def test_finds_correlated_continuous_flight_and_preserves_evidence() -> None:
    players, shots, damage = _data()
    result = find_candidates(players, shots, damage, _Ground(), "match.mvd", damage)
    assert len(result) == 1
    jump = result[0]
    assert jump["player"] == "player"
    assert jump["shot_ms"] == 100
    assert jump["impact_ms"] == 120
    assert jump["land_ms"] == 700
    assert jump["start"] == [0, 0, 24]
    assert jump["end"] == [120, 0, 24]
    assert len(jump["trajectory"]) == 7


def test_finds_launch_ground_when_rocket_is_fired_after_jump() -> None:
    players, shots, damage = _data()
    shots[0]["time"] = 200
    damage[0]["time"] = 220
    result = find_candidates(players, shots, damage, _Ground(), "match.mvd", damage)
    assert len(result) == 1
    assert result[0]["trajectory"][0][0] == 100


@pytest.mark.parametrize(
    "change",
    [
        lambda p, s, d: s.clear(),
        lambda p, s, d: s[0].update(player="other"),
        lambda p, s, d: s[0].update(weapon="sg"),
        lambda p, s, d: s[0].update(time=-500),
        lambda p, s, d: p.append(deepcopy(p[0])),
        lambda p, s, d: p[0]["pos"]["z"].__setitem__(slice(None), [24, 24, 30, 40, 50, 40, 30, 24]),
        lambda p, s, d: p[0]["pos"]["t"].__setitem__(slice(None), [0, 100, 200, 300, 700, 800, 900, 1000]),
        lambda p, s, d: p[0]["pos"]["x"].__setitem__(3, 5000),
        lambda p, s, d: p[0]["alive"][0].update(e=500),
        lambda p, s, d: p[0]["pos"]["z"].__setitem__(7, float("nan")),
        lambda p, s, d: d.append({"attacker": "other", "victim": "player", "time": 400}),
    ],
)
def test_rejects_ambiguous_evidence(change: Any) -> None:
    players, shots, damage = _data()
    change(players, shots, damage)
    assert find_candidates(players, shots, damage[:1], _Ground(), "match.mvd", damage) == []


def test_reports_missing_streams_without_opening_bsp() -> None:
    assert detect_rocket_jumps({}, Path("missing.bsp"), Path("test.mvd"))[1] == "unavailable: no shot stream"
    assert detect_rocket_jumps({"shots": {"shots": []}}, Path("missing.bsp"), Path("test.mvd"))[1] == (
        "unavailable: no damage stream"
    )


def test_load_candidates_requires_detection_and_matching_map(tmp_path: Path) -> None:
    path = tmp_path / "report.json"
    report: dict[str, Any] = {
        "version": 1, "map": "test", "demos": [{"rocket_jump_detection": "analyzed (damage source: ktx)"}],
        "rocket_jump_candidates": [{"start": [0, 0, 24], "end": [120, 0, 24]}],
    }
    path.write_text(json.dumps(report), encoding="utf-8")
    assert load_rocket_candidates(path, "TEST") == [(vec3(0, 0, 24), vec3(120, 0, 24))]
    with pytest.raises(HeatmapError, match="does not match"):
        load_rocket_candidates(path, "other")
    report["demos"][0]["rocket_jump_detection"] = "unavailable: no damage stream"
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(HeatmapError, match="unavailable"):
        load_rocket_candidates(path, "test")
    report["demos"][0]["rocket_jump_detection"] = "analyzed"
    report["rocket_jump_candidates"][0]["end"] = [float("nan"), 0, 0]
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(HeatmapError, match="coordinates"):
        load_rocket_candidates(path, "test")


def test_cli_rejects_frogbot_and_overwriting_report(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, report = tmp_path / "test.bsp", tmp_path / "report.json"
    bsp.write_bytes(collision_bsp)
    report.write_text("original", encoding="utf-8")
    runner = CliRunner()
    result = runner.invoke(app, ["generate", str(bsp), "--format", "frogbot", "--demo-rocket-jumps", str(report)])
    assert result.exit_code != 0
    result = runner.invoke(app, ["generate", str(bsp), "--demo-rocket-jumps", str(report), "--out", str(report)])
    assert result.exit_code != 0
    assert report.read_text(encoding="utf-8") == "original"
