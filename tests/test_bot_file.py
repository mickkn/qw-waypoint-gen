"""Tests for reading KTX waypoint files and rendering them."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from qw_waypoint_gen.cli import app
from qw_waypoint_gen.nav.bot_file import BotFileError, load_bot_file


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
