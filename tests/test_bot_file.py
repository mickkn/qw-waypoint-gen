"""Tests for reading KTX waypoint files and rendering them."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from qw_waypoint_gen.cli import app
from qw_waypoint_gen.nav.bot_file import BotFileError, load_bot_file, load_frogbot_qc, load_waypoint_file
from qw_waypoint_gen.nav.conversion import convert_waypoints


def test_load_bot_resolves_entity_and_custom_indices(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp = tmp_path / "test.bsp"
    bsp.write_bytes(collision_bsp)
    bot = tmp_path / "test.bot"
    bot.write_text(
        "// KTX commands\nCreateMarker 140 64 24\nSetZone 1 4\nSetGoal 2 3\n"
        "SetMarkerPathFlags 1 0 j\nSetMarkerPath 1 0 3\nSetMarkerPath 3 2 2\n"
        "SetMarkerViewOfs 2 30\nSetMarkerPathAngleHint 3 2 20\n"
        "SetRocketJumpPathFields 1 0 60 90 0\nSetMarkerFlag 3 e\n",
        encoding="utf-8",
    )
    data = load_bot_file(bsp, bot)
    markers = data["markers"]
    assert [m["classname"] for m in markers] == ["info_player_deathmatch", "weapon_rocketlauncher", "marker"]
    assert markers[0]["zone"] == 4
    assert markers[1]["goal"] == 3
    assert markers[2]["position"] == [140, 64, 24]
    assert markers[2]["flags"] == "e"
    assert markers[0]["paths"] == [{"slot": 0, "to": 3, "flags": "j", "rocket_jump": [60, 90, 0]}]
    assert markers[2]["paths"] == [{"slot": 2, "to": 2, "flags": "a", "angle_hint": 20}]
    assert markers[1]["view_offset"] == 30
    assert not data["ignored_commands"]


@pytest.mark.parametrize("line", [
    "CreateMarker nan 1 2", "SetMarkerPath 1 8 2", "SetMarkerPath 1 0 99",
    "SetMarkerPathFlags 1 8 j", "SetZone 99 1", "CreateMarker 1 2",
])
def test_invalid_bot_commands_report_line(tmp_path: Path, collision_bsp: bytes, line: str) -> None:
    bsp, bot = tmp_path / "test.bsp", tmp_path / "test.bot"
    bsp.write_bytes(collision_bsp)
    bot.write_text(f"// comment\n{line}\n", encoding="utf-8")
    with pytest.raises(BotFileError, match="line 2"):
        load_bot_file(bsp, bot)


def test_visualize_bot_command_and_input_protection(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, bot, out = tmp_path / "test.bsp", tmp_path / "test.bot", tmp_path / "view.html"
    bsp.write_bytes(collision_bsp)
    bot.write_text("CreateMarker 140 64 24\nSetMarkerPath 1 0 3\n", encoding="utf-8")
    runner = CliRunner()
    result = runner.invoke(app, ["visualize-bot", str(bsp), str(bot), "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["markers"] == 3
    html = out.read_text(encoding="utf-8")
    assert "waypoint-markers" in html and "waypoint-paths" in html
    assert '"to":3' in html and "waypoint-only" in html
    result = runner.invoke(app, ["visualize-bot", str(bsp), str(bot), "--out", str(bot)])
    assert result.exit_code != 0
    assert bot.read_text(encoding="utf-8").startswith("CreateMarker")


def test_preserves_map_height_and_ktx_path_settings(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, bot = tmp_path / "test.bsp", tmp_path / "test.bot"
    bsp.write_bytes(collision_bsp)
    bot.write_text(
        "SetMapDeathHeight -500\nCreateMarker -10.5 10.5 24\n"
        "SetMarkerPathAngleHint 1 0 30\nSetMarkerPathFlags 1 0 r\n"
        "SetRocketJumpPathFields 1 0 50 60 2\nSetMarkerPath 1 0 3\n",
        encoding="utf-8",
    )
    data = load_bot_file(bsp, bot)
    assert data["death_height"] == -500
    assert data["markers"][2]["position"] == [-11, 11, 24]
    assert data["markers"][0]["paths"] == [{
        "slot": 0, "to": 3, "flags": "r", "angle_hint": 30, "rocket_jump": [50, 60, 2],
    }]


def test_unassigned_path_metadata_blocks_editor_export(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, bot = tmp_path / "test.bsp", tmp_path / "test.bot"
    bsp.write_bytes(collision_bsp)
    bot.write_text("SetMarkerPathFlags 1 4 j\n", encoding="utf-8")
    data = load_bot_file(bsp, bot)
    assert data["ignored_commands"] == ["metadata on empty path 1:4"]


def test_load_frogbot_qc_for_visualization_and_editing(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, qc = tmp_path / "testmap.bsp", tmp_path / "map_testmap.qc"
    bsp.write_bytes(collision_bsp)
    qc.write_text(
        "void() map_testmap = {\n"
        "custom_marker_start=3;\nN(140,64,24);\nLSQ();\n"
        "Z1(m1);Z1(m2);Z1(m3);G1(m2);\n"
        "m1.T=8;m1.P0=m3;m1.D0=512;m1.rj_angles='65.0 -114.7 0';m3.P0=m1;\n"
        "};\n/* MarkerInfo\n"
        "m1 info_player_deathmatch 0 0 24;\nm2 weapon_rocketlauncher 64 0 24;\n"
        "m3 marker 140 64 24;\n*/\n",
        encoding="utf-8",
    )

    data = load_frogbot_qc(bsp, qc)

    assert data["format"] == "frogbot"
    assert data["max_markers"] == 350
    assert len(data["markers"]) == 3
    assert data["markers"][0]["position"] == [0, 0, 24]
    assert data["markers"][0]["flags"] == "6"
    assert data["markers"][0]["rj_angles"] == [65.0, -114.7]
    assert data["markers"][0]["paths"] == [{
        "slot": 0, "flags": "r", "to": 3, "description_bits": 512,
        "rocket_jump": [65.0, -114.7, 0],
    }]
    assert data["markers"][2]["custom"]
    assert load_waypoint_file(bsp, qc)["format"] == "frogbot"

    out = tmp_path / "view.html"
    result = CliRunner().invoke(app, ["visualize-bot", str(bsp), str(qc), "--out", str(out)])
    assert result.exit_code == 0, result.output
    html = out.read_text(encoding="utf-8")
    assert '"format":"frogbot"' in html
    assert "exportFrogbotQC" in html
    assert "`map_${mapName}.qc`" in html
    assert '<input id="selected-paths" type="checkbox">' in html


def test_frogbot_qc_rejects_mismatched_entity_marker_start(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, qc = tmp_path / "test.bsp", tmp_path / "map_test.qc"
    bsp.write_bytes(collision_bsp)
    qc.write_text("void() map_test = { custom_marker_start=99; LSQ(); };", encoding="utf-8")
    with pytest.raises(BotFileError, match="custom_marker_start"):
        load_frogbot_qc(bsp, qc)


def test_sparse_marker_info_keeps_bsp_and_custom_indices(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, qc = tmp_path / "test.bsp", tmp_path / "map_test.qc"
    bsp.write_bytes(collision_bsp)
    qc.write_text(
        "// custom markers start at m3\n"
        "void() map_test = { N(10,20,30); N(40,50,60); LSQ(); "
        "Z1(m1); Z1(m2); Z1(m3); Z1(m4); "
        "m1.view_ofs_z=9; m1.P3=m3; m3.P0=m1; };\n"
        "/* MarkerInfo\nm2 weapon_rocketlauncher 64 0 24;\n"
        "m4 marker 99 99 99;\n*/",
        encoding="utf-8",
    )
    data = load_frogbot_qc(bsp, qc)
    markers = data["markers"]
    assert len(markers) == 4
    assert markers[0]["classname"] == "info_player_deathmatch"
    assert markers[0]["view_offset"] == 9
    assert markers[0]["paths"] == [{"slot": 3, "flags": "", "to": 3}]
    assert markers[2]["position"] == [10, 20, 30]
    assert markers[3]["position"] == [40, 50, 60]
    assert not data["ignored_commands"]

    qc.write_text(qc.read_text(encoding="utf-8").replace("start at m3", "start at m4"), encoding="utf-8")
    with pytest.raises(BotFileError, match="custom markers start at m4"):
        load_frogbot_qc(bsp, qc)


def test_sparse_marker_info_rejects_out_of_range_entries(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, qc = tmp_path / "test.bsp", tmp_path / "map_test.qc"
    bsp.write_bytes(collision_bsp)
    qc.write_text(
        "void() map_test = { custom_marker_start=3; N(1,2,3); LSQ(); };\n"
        "/* MarkerInfo\nm4 marker 1 2 3;\n*/",
        encoding="utf-8",
    )
    with pytest.raises(BotFileError, match="MarkerInfo references marker 4"):
        load_frogbot_qc(bsp, qc)


def test_aerowalk_qc_loads_sparse_marker_info(monkeypatch: pytest.MonkeyPatch) -> None:
    qc = Path(__file__).resolve().parents[1] / "map_aerowalk.qc"
    if not qc.is_file():
        pytest.skip("Optional local Aerowalk QC fixture is not available")
    entities = [{
        "index": index, "position": [index, 0, 0], "classname": "entity",
        "custom": False, "zone": 0, "goal": 0, "flags": "", "paths": [], "position_estimated": True,
    } for index in range(1, 50)]
    monkeypatch.setattr("qw_waypoint_gen.nav.bot_file._entity_waypoints", lambda _: (None, entities))
    data = load_frogbot_qc(Path("aerowalk.bsp"), qc)
    assert len(data["markers"]) == 98
    assert data["markers"][9]["position"] == [10, 0, 0]
    assert data["markers"][2]["view_offset"] == 9
    assert data["markers"][49]["position"] == [129, 6, 248]
    assert not data["ignored_commands"]


def test_legacy_q1q3ospdm5_example(monkeypatch: pytest.MonkeyPatch) -> None:
    qc = Path(__file__).resolve().parents[1] / "map_q1q3ospdm5.qc"
    if not qc.is_file():
        pytest.skip("Optional local FBCA QC fixture is not available")
    entities = [{
        "index": index, "position": [index, 0, 0], "classname": "entity",
        "custom": False, "zone": 0, "goal": 0, "flags": "", "paths": [], "position_estimated": True,
    } for index in range(1, 66)]
    monkeypatch.setattr("qw_waypoint_gen.nav.bot_file._entity_waypoints", lambda _: (None, entities))
    data = load_frogbot_qc(Path("q1q3ospdm5.bsp"), qc)
    assert data["format"] == "fbca"
    assert len(data["markers"]) == 176
    assert data["markers"][65]["position"] == [-128, 1301, -41]
    assert data["markers"][175]["zone"] == 8
    assert data["markers"][165]["paths"][0]["flags"] == "j"
    assert not data["ignored_commands"]
    bot, _ = convert_waypoints(data, "q1q3ospdm5", "ktx", allow_lossy=True)
    fb2, _ = convert_waypoints(data, "q1q3ospdm5", "frogbot", allow_lossy=True)
    assert "SetMarkerPath 176 0 175" in bot
    assert "N(-128,1301,-41);" in fb2
    assert "m176.P0=m175;" in fb2


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not available")
def test_frogbot_editor_export_preserves_view_offset(tmp_path: Path, collision_bsp: bytes) -> None:
    editor = Path(__file__).resolve().parents[1] / "qw_waypoint_gen" / "heatmap" / "vendor" / "waypoint-editor.js"
    script = """
const fs = require("fs");
const source = fs.readFileSync(process.argv[1], "utf8");
const start = source.indexOf("  function exportFrogbotQC()");
const end = source.indexOf("  function warnings()", start);
const make = new Function("waypoints", "data", "knownPathBits", "pathFlagBits", "roundCoordinate",
  source.slice(start, end) + "; return exportFrogbotQC();");
const waypoints = [{index: 1, classname: "entity", custom: false, position: [1,2,3],
  zone: 0, goal: 0, type_bits: 0, view_offset: 9, paths: []},
  {index: 2, classname: "entity", custom: false, position: [4,5,6],
  zone: 0, goal: 0, type_bits: 0, paths: []}];
process.stdout.write(make(waypoints, {report: {map: "test"}}, 0, {}, Math.round));
"""
    result = subprocess.run(
        ["node", "-e", script, str(editor)], capture_output=True, text=True, check=True, timeout=10,
    )
    assert "m1.view_ofs_z=9;" in result.stdout
    bsp, qc = tmp_path / "test.bsp", tmp_path / "map_test.qc"
    bsp.write_bytes(collision_bsp)
    qc.write_text(result.stdout, encoding="utf-8")
    assert load_frogbot_qc(bsp, qc)["markers"][0]["view_offset"] == 9
