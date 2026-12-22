"""Tests for demo occupancy analysis and the map overview."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from qw_waypoint_gen import cli
from qw_waypoint_gen.geom.vector import vec3
from qw_waypoint_gen.heatmap import analysis as demo_heatmap
from qw_waypoint_gen.heatmap.analysis import DemoAnalysisError, analyze_demos
from qw_waypoint_gen.heatmap.viewer import render_heatmap
from qw_waypoint_gen.models import Surface


def _result() -> dict[str, Any]:
    return {
        "match": {"map": "testmap"},
        "streams": {"players": [{
            "pos": {
                "t": [0, 100, 200, 300, 800, 900],
                "x": [-1, -1, 65, 65, 65, 65],
                "y": [2, 2, 2, 2, 2, 2],
                "z": [24, 24, 88, 88, 88, 88],
            },
            "alive": [{"s": 50, "e": 250}, {"s": 800, "e": 850}],
        }]},
    }


def test_occupancy_weights_time_and_preserves_height_and_negative_cells(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(demo_heatmap, "_read_demo", lambda *_: _result())
    report = analyze_demos(Path("testmap.bsp"), [Path("one.mvd"), Path("two.mvd")], cell_size=64)
    cells = report["cells"]
    assert [cell["index"] for cell in cells] == [[-1, 0, 0], [1, 0, 1]]
    assert [cell["seconds"] for cell in cells] == [0.3, 0.2]
    assert [cell["samples"] for cell in cells] == [4, 4]
    assert cells[0]["position"] == [-1, 2, 24]
    assert [demo["player_seconds"] for demo in report["demos"]] == [0.25, 0.25]


def test_routes_keep_recorded_samples_and_distinguish_demos(monkeypatch: pytest.MonkeyPatch) -> None:
    result = _result()
    player = result["streams"]["players"][0]
    player["name"] = "runner"
    player["alive"] = [{"s": 0, "e": 1000}]
    monkeypatch.setattr(demo_heatmap, "_read_demo", lambda *_: result)
    report = analyze_demos(Path("testmap.bsp"), [Path("one.mvd"), Path("two.mvd")])
    routes = report["player_routes"]
    assert len(routes) == 4
    assert {key: value for key, value in routes[0].items() if key != "movement"} == {
        "demo": "one.mvd", "demo_index": 0, "player": "runner", "player_id": "0:0",
        "start_ms": 0, "end_ms": 300,
        "trajectory": [[0, -1, 2, 24], [100, -1, 2, 24], [200, 65, 2, 88], [300, 65, 2, 88]],
    }
    assert routes[1]["trajectory"] == [[800, 65, 2, 88], [900, 65, 2, 88]]
    assert routes[2]["player_id"] == "1:0"
    assert report["max_route_speed"] == 2000
    assert [m["vertical"] for m in routes[0]["movement"]] == ["level", "up", "level"]
    assert routes[0]["movement"][1]["velocity"] == [660, 0, 640]
    assert routes[0]["movement"][1]["rocket_jump_candidates"] == []


def test_route_movement_records_direction_and_vertical_speed() -> None:
    trajectory = [[0, 0, 0, 24], [100, 3, 0, 28], [200, 3, 0, 18], [300, 3, 0, 18]]
    movement = demo_heatmap._route_movement(trajectory, [])
    assert movement[0]["direction"] == pytest.approx([0.6, 0, 0.8])
    assert movement[0]["velocity"] == [30, 0, 40]
    assert movement[1]["direction"] == [0, 0, -1]
    assert movement[1]["velocity"] == [0, 0, -100]
    assert movement[2]["direction"] == [0, 0, 0]
    assert [m["vertical"] for m in movement] == ["up", "down", "level"]


@pytest.mark.parametrize("source", ["ktx", "reconstructed"])
def test_retains_self_damage_without_enemy_damage(source: str) -> None:
    event = {"time": 120, "attacker": "runner", "victim": "runner", "weapon": "rl",
             "isSelf": True, "damage": 30}
    result = {"damage": {"source": source, "events": [
        event, {"time": 150, "attacker": "enemy", "victim": "runner", "weapon": "rl", "isSelf": False},
    ]}}
    assert demo_heatmap._self_damage(result, Path("one.mvd")) == {
        "status": "available", "source": source, "events": [event],
    }
    assert demo_heatmap._self_damage({"damage": {"source": source, "events": []}}, Path("one.mvd")) == {
        "status": "available", "source": source, "events": [],
    }


def test_rejects_malformed_self_damage() -> None:
    with pytest.raises(DemoAnalysisError, match="invalid self-damage"):
        demo_heatmap._self_damage({"damage": {"events": [
            {"time": 120, "attacker": "runner", "victim": "enemy", "weapon": "rl", "isSelf": True},
        ]}}, Path("one.mvd"))


def test_route_movement_links_only_overlapping_same_player_demo_jumps(monkeypatch: pytest.MonkeyPatch) -> None:
    result = _result()
    result["streams"]["players"][0].update(name="runner", alive=[{"s": 0, "e": 1000}])
    monkeypatch.setattr(demo_heatmap, "_read_demo", lambda *_: result)
    monkeypatch.setattr(demo_heatmap, "detect_rocket_jumps", lambda *_: ([
        {"player": "runner", "trajectory": [[100, -1, 2, 24], [200, 65, 2, 88]], "land_ms": 200},
        {"player": "other", "trajectory": [[100, -1, 2, 24], [200, 65, 2, 88]], "land_ms": 200},
    ], "analyzed"))
    report = analyze_demos(Path("testmap.bsp"), [Path("one.mvd"), Path("two.mvd")])
    assert [m["rocket_jump_candidates"] for m in report["player_routes"][0]["movement"]] == [[], [0], []]
    assert [m["rocket_jump_candidates"] for m in report["player_routes"][2]["movement"]] == [[], [2], []]
    assert report["player_routes"][1]["movement"][0]["rocket_jump_candidates"] == []


@pytest.mark.parametrize(
    ("times", "xs", "alive", "expected"),
    [
        ([0, 100, 200, 300], [0, 10, 20, 30], [(0, 150), (150, 400)], [[0, 100], [200, 300]]),
        ([0, 100, 200, 300], [0, 10, 1000, 1010], [(0, 400)], [[0, 100], [200, 300]]),
        ([0, 100, 100, 200], [0, 10, 20, 30], [(0, 300)], [[0, 100], [100, 200]]),
        ([0, 100, 200], [0, 10, 20], [(50, 200)], []),
        ([0, 250, 500], [0, 500, 1000], [(0, 600)], [[0, 250, 500]]),
        ([0, 251], [0, 1], [(0, 600)], []),
    ],
)
def test_route_discontinuities(
    times: list[int], xs: list[float], alive: list[tuple[int, int]], expected: list[list[int]],
) -> None:
    segments = demo_heatmap._route_segments(times, xs, [0.0]*len(times), [24.0]*len(times), alive)
    assert [[p[0] for p in segment] for segment in segments] == expected


def test_routes_distinguish_same_named_players(monkeypatch: pytest.MonkeyPatch) -> None:
    result = _result()
    player = result["streams"]["players"][0]
    player["name"] = "same"
    player["alive"] = [{"s": 0, "e": 1000}]
    result["streams"]["players"].append(player.copy())
    monkeypatch.setattr(demo_heatmap, "_read_demo", lambda *_: result)
    report = analyze_demos(Path("testmap.bsp"), [Path("one.mvd")])
    assert {r["player_id"] for r in report["player_routes"]} == {"0:0", "0:1"}


@pytest.mark.parametrize("size", [0.0, -1.0, float("nan"), float("inf")])
def test_rejects_invalid_cell_sizes(size: float) -> None:
    with pytest.raises(DemoAnalysisError, match="Cell size"):
        analyze_demos(Path("testmap.bsp"), [Path("one.mvd")], cell_size=size)


def test_rejects_cell_sizes_that_overflow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(demo_heatmap, "_read_demo", lambda *_: _result())
    with pytest.raises(DemoAnalysisError, match="too small"):
        analyze_demos(Path("testmap.bsp"), [Path("one.mvd")], cell_size=1e-320)


@pytest.mark.parametrize(
    ("modify", "message"),
    [
        (lambda r: r["match"].update(map="another"), "does not match"),
        (lambda r: r.pop("match"), "no match map"),
        (lambda r: r.pop("streams"), "missing player position"),
        (lambda r: r["streams"]["players"][0].pop("alive"), "missing alive"),
        (lambda r: r["streams"]["players"][0]["pos"]["x"].pop(), "malformed position"),
        (lambda r: r["streams"]["players"][0]["pos"]["x"].__setitem__(0, float("nan")), "invalid position"),
        (lambda r: r["streams"]["players"][0].update(alive=[]), "no usable"),
    ],
)
def test_rejects_wrong_map_or_bad_tracks(
    monkeypatch: pytest.MonkeyPatch, modify: Any, message: str,
) -> None:
    result = _result()
    modify(result)
    monkeypatch.setattr(demo_heatmap, "_read_demo", lambda *_: result)
    with pytest.raises(DemoAnalysisError, match=message):
        analyze_demos(Path("testmap.bsp"), [Path("one.mvd")])


def test_external_parser_output_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def run_ok(args: list[str], *, stdout: Any, stderr: Any, check: bool) -> subprocess.CompletedProcess[bytes]:
        assert args == ["parser", "-include", "positions,projectiles,beams", "one.mvd"]
        stdout.write(json.dumps(_result()).encode())
        stderr.write(b"parser warning")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(demo_heatmap.subprocess, "run", run_ok)
    report = analyze_demos(Path("testmap.bsp"), [Path("one.mvd")], "parser")
    assert report["demos"][0]["analyzer_warnings"] == "parser warning"
    assert report["demos"][0]["self_damage"]["status"] == "unavailable: no damage stream"

    def run_failed(args: list[str], *, stdout: Any, stderr: Any, check: bool) -> subprocess.CompletedProcess[bytes]:
        stderr.write(b"bad demo")
        return subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr(demo_heatmap.subprocess, "run", run_failed)
    with pytest.raises(DemoAnalysisError, match="bad demo"):
        analyze_demos(Path("testmap.bsp"), [Path("one.mvd")], "parser")


def test_cli_writes_html_and_json(tmp_path: Path, collision_bsp: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    bsp = tmp_path / "testmap.bsp"
    bsp.write_bytes(collision_bsp)
    demo = tmp_path / "demo.mvd"
    demo.touch()
    monkeypatch.setattr(demo_heatmap, "_read_demo", lambda *_: _result())
    html = tmp_path / "view.html"
    report = tmp_path / "view.json"
    result = CliRunner().invoke(
        cli.app, ["analyze-demo", str(bsp), str(demo), "--out", str(html), "--report", str(report)],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["cells"] == 2
    assert json.loads(result.stdout)["player_routes"] == 1
    saved_report = json.loads(report.read_text(encoding="utf-8"))
    assert saved_report["map"] == "testmap"
    assert saved_report["player_routes"][0]["trajectory"] == [[100, -1, 2, 24], [200, 65, 2, 88]]
    assert saved_report["player_routes"][0]["movement"][0]["vertical"] == "up"
    assert saved_report["player_routes"][0]["movement"][0]["velocity"] == [660, 0, 640]
    assert "player occupancy" in html.read_text(encoding="utf-8")


def test_cli_overlays_bot_on_demo(tmp_path: Path, collision_bsp: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    bsp, demo, bot = tmp_path / "testmap.bsp", tmp_path / "demo.mvd", tmp_path / "testmap.bot"
    bsp.write_bytes(collision_bsp)
    demo.touch()
    bot.write_text("CreateMarker 140 64 24\nSetMarkerPath 1 0 3\n", encoding="utf-8")
    monkeypatch.setattr(demo_heatmap, "_read_demo", lambda *_: _result())
    html, report = tmp_path / "view.html", tmp_path / "view.json"
    result = CliRunner().invoke(
        cli.app, ["analyze-demo", str(bsp), str(demo), "--bot", str(bot),
                  "--out", str(html), "--report", str(report)],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(report.read_text(encoding="utf-8"))["waypoints"]["markers"][0]["paths"][0]["to"] == 3
    assert '"waypoints"' in html.read_text(encoding="utf-8")
    result = CliRunner().invoke(cli.app, ["analyze-demo", str(bsp), str(demo), "--bot", str(bot), "--out", str(bot)])
    assert result.exit_code != 0
    assert bot.read_text(encoding="utf-8").startswith("CreateMarker")


def test_cli_prevents_overwriting_inputs(tmp_path: Path) -> None:
    bsp = tmp_path / "testmap.bsp"
    demo = tmp_path / "demo.mvd"
    bsp.write_bytes(b"original")
    demo.touch()
    result = CliRunner().invoke(cli.app, ["analyze-demo", str(bsp), str(demo), "--out", str(bsp)])
    assert result.exit_code != 0
    assert bsp.read_bytes() == b"original"


def test_html_escapes_embedded_data() -> None:
    html = render_heatmap({"map": "</script><script>alert(1)</script>", "cells": [], "cell_size": 64}, [])
    assert "</script><script>alert(1)</script>" not in html
    assert "\\u003c/script\\u003e" in html


def test_view_controls_enclose_header_content_and_embedded_title_is_hidden() -> None:
    report = {"map": "dm6", "cells": [], "cell_size": 64, "waypoint_only": True}
    standalone = render_heatmap(report, [])
    embedded = render_heatmap(report, [], embedded=True)
    header = standalone.split("<header>", 1)[1].split("</header>", 1)[0].strip()
    assert header.startswith('<details class="view-options" id="view-options" open>')
    assert header.endswith("</details>")
    assert '<h1 class="viewer-title">dm6 - waypoints</h1>' in header
    for element in ('id="detail"', 'id="waypoint-summary"', 'id="route-summary"', 'id="damage-summary"'):
        assert element in header
    assert '<body class="waypoint-only">' in standalone
    assert '<body class="waypoint-only embedded">' in embedded
    assert ".embedded .viewer-title { display: none; }" in embedded


def test_map_surfaces_includes_walls_and_excludes_sky(monkeypatch: pytest.MonkeyPatch) -> None:
    floor = Surface(vertices=[vec3(0, 0, 0), vec3(1, 0, 0), vec3(0, 1, 0)], normal=vec3(0, 0, 1))
    wall = Surface(vertices=[vec3(0, 0, 0), vec3(0, 1, 0), vec3(0, 0, 1)], normal=vec3(1, 0, 0))
    sky = Surface(vertices=floor.vertices, normal=floor.normal, texture="sky1")
    lava = Surface(vertices=floor.vertices, normal=floor.normal, texture="*lava")

    class FakeBsp:
        def surfaces(self, model_index: int = 0) -> list[Surface]:
            return [floor, wall, sky, lava] if model_index == 0 else [wall]

    monkeypatch.setattr(demo_heatmap.QuakeBsp, "load", lambda _: FakeBsp())
    monkeypatch.setattr(demo_heatmap, "static_solid_models", lambda _: [1])
    surfaces = demo_heatmap.map_surfaces(Path("test.bsp"))
    assert [surface["floor"] for surface in surfaces] == [True, False, False, False]
    assert surfaces[1]["normal"] == [1, 0, 0]


def test_html_bundles_viewer_and_library() -> None:
    html = render_heatmap({"map": "test", "cells": [], "cell_size": 64}, [])
    assert "THREE.WebGLRenderer" in html
    assert "The MIT License" in html
    assert '<details class="view-options" id="view-options" open>' in html
    assert "<summary>View controls</summary>" in html
    assert '["editor", "view-options"]' in html
    assert 'id="mode2d"' in html
    assert 'id="mode3d"' in html
    assert 'id="show-jumps"' in html
    assert 'id="jump-list"' in html
    assert 'id="show-routes"' in html
    assert 'id="show-heat"' in html
    assert 'id="route-player"' in html
    assert 'id="route-arrows"' in html
    assert 'id="route-color"' in html
    assert 'id="damage-summary"' in html
    assert 'aria-controls="editor-path-help"' in html
    assert 'id="editor-path-help" class="flag-help" hidden' in html
    for description in ("water jump", "DM6 door", "rocket jump", "jump ledge", "vertical platform", "angle hint"):
        assert description in html
    assert "THREE.LineSegments" in html
    assert "__VIEWER__" not in html
