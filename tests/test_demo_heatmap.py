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
        assert args == ["parser", "-include", "positions", "one.mvd"]
        stdout.write(json.dumps(_result()).encode())
        stderr.write(b"parser warning")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(demo_heatmap.subprocess, "run", run_ok)
    report = analyze_demos(Path("testmap.bsp"), [Path("one.mvd")], "parser")
    assert report["demos"][0]["analyzer_warnings"] == "parser warning"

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
    assert json.loads(report.read_text(encoding="utf-8"))["map"] == "testmap"
    assert "player occupancy" in html.read_text(encoding="utf-8")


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
    assert 'id="mode2d"' in html
    assert 'id="mode3d"' in html
    assert 'id="show-jumps"' in html
    assert 'id="jump-list"' in html
    assert "__VIEWER__" not in html
