"""Round-trip and loss handling for waypoint format conversion."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from qw_waypoint_gen.cli import app
from qw_waypoint_gen.nav.bot_file import load_waypoint_file
from qw_waypoint_gen.nav.conversion import ConversionError, ConversionLoss, convert_waypoints


def test_conversion_round_trip_preserves_sparse_slots_and_aims(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, bot, qc, result = (tmp_path / name for name in ("test.bsp", "test.bot", "map_test.qc", "back.bot"))
    bsp.write_bytes(collision_bsp)
    bot.write_text(
        "CreateMarker 120 50 24\nSetZone 1 1\nSetZone 3 1\nSetGoal 3 2\nSetMarkerFlag 3 e\n"
        "SetMarkerPath 1 3 3\nSetMarkerPathFlags 1 3 rj\nSetRocketJumpPathFields 1 3 65 90 0\n",
        encoding="utf-8",
    )
    initial = load_waypoint_file(bsp, bot)
    text, warnings = convert_waypoints(initial, "test", "frogbot")
    assert not warnings
    qc.write_text(text, encoding="utf-8")
    middle = load_waypoint_file(bsp, qc)
    assert middle["markers"][0]["paths"][0]["slot"] == 3
    assert middle["markers"][0]["rj_angles"] == [65, 90]
    text, warnings = convert_waypoints(middle, "test", "ktx")
    assert not warnings
    result.write_text(text, encoding="utf-8")
    final = load_waypoint_file(bsp, result)
    assert final["markers"][0]["paths"] == initial["markers"][0]["paths"]
    assert final["markers"][2]["position"] == [120, 50, 24]
    assert final["markers"][2]["flags"] == "e"


def test_conversion_requires_approval_for_unrepresentable_settings(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, bot = tmp_path / "test.bsp", tmp_path / "test.bot"
    bsp.write_bytes(collision_bsp)
    bot.write_text(
        "SetMapDeathHeight -500\nSetMarkerFlag 1 n\nSetMarkerViewOfs 1 20\n"
        "SetMarkerPath 1 0 2\nSetMarkerPathFlags 1 0 r\nSetRocketJumpPathFields 1 0 65 90 2\n"
        "SetMarkerPath 1 1 2\nSetMarkerPathFlags 1 1 r\nSetRocketJumpPathFields 1 1 60 90 0\n"
        "SetMarkerPathAngleHint 1 1 10\nUnknownCommand 1\n",
        encoding="utf-8",
    )
    data = load_waypoint_file(bsp, bot)
    with pytest.raises(ConversionLoss) as exc:
        convert_waypoints(data, "test", "frogbot")
    message = str(exc.value)
    for item in ("death height", "no-touch", "view offset", "delay", "different rocket aims", "angle hint", "Unknown"):
        assert item in message
    text, warnings = convert_waypoints(data, "test", "frogbot", allow_lossy=True)
    assert len(warnings) >= 7
    assert ".rj_angles=" not in text
    assert "m1.P1=m2;" in text


def test_qc_unknown_bits_and_marker_limit(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, qc = tmp_path / "test.bsp", tmp_path / "map_test.qc"
    bsp.write_bytes(collision_bsp)
    qc.write_text(
        "void() map_test = { custom_marker_start=3; LSQ(); m1.T=2; m1.P0=m2; m1.D0=4; };",
        encoding="utf-8",
    )
    data = load_waypoint_file(bsp, qc)
    with pytest.raises(ConversionLoss, match="type bits") as exc:
        convert_waypoints(data, "test", "ktx")
    assert "description bits" in str(exc.value)
    text, warnings = convert_waypoints(data, "test", "ktx", allow_lossy=True)
    assert len(warnings) == 2
    assert "SetMarkerPath 1 0 2" in text
    data["markers"].extend([data["markers"][0]] * 299)
    with pytest.raises(ConversionError, match="at most 300"):
        convert_waypoints(data, "test", "ktx", allow_lossy=True)
    data["markers"] = [dict(data["markers"][0], zone=1) for _ in range(33)]
    with pytest.raises(ConversionError, match="zone 1 supports at most 32"):
        convert_waypoints(data, "test", "ktx", allow_lossy=True)


def test_cli_conversion_protects_files_and_reports_losses(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, bot, qc = tmp_path / "test.bsp", tmp_path / "test.bot", tmp_path / "map_test.qc"
    bsp.write_bytes(collision_bsp)
    bot.write_text("SetMapDeathHeight -500\n", encoding="utf-8")
    runner = CliRunner()
    args = ["convert", str(bsp), str(bot), "--out", str(qc)]
    result = runner.invoke(app, args)
    assert result.exit_code != 0
    assert "death height" in result.output
    assert not qc.exists()
    result = runner.invoke(app, [*args, "--allow-lossy"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["warnings"]
    assert qc.exists()
    assert runner.invoke(app, [*args, "--allow-lossy"]).exit_code != 0
    result = runner.invoke(app, ["convert", str(bsp), str(qc), "--out", str(bsp), "--overwrite"])
    assert result.exit_code != 0
    assert bsp.read_bytes() == collision_bsp


def test_qc_custom_positions_use_n_statements(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, qc = tmp_path / "test.bsp", tmp_path / "map_test.qc"
    bsp.write_bytes(collision_bsp)
    qc.write_text(
        "void() map_test = { custom_marker_start=3; N(1,2,3); N(4,5,6); LSQ(); };\n"
        "/* MarkerInfo\nm1 spawn 0 0 0;\nm2 weapon 0 0 0;\n"
        "m3 marker 9 9 9;\nm4 marker 8 8 8;\n*/",
        encoding="utf-8",
    )
    data = load_waypoint_file(bsp, qc)
    assert [marker["position"] for marker in data["markers"][2:]] == [[1, 2, 3], [4, 5, 6]]


def test_unknown_ktx_flags_and_rounded_positions_are_reported(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, bot = tmp_path / "test.bsp", tmp_path / "test.bot"
    bsp.write_bytes(collision_bsp)
    bot.write_text(
        "CreateMarker 1.5 2 3\nSetMarkerFlag 1 x\n"
        "SetMarkerPath 1 0 3\nSetMarkerPathFlags 1 0 z\n",
        encoding="utf-8",
    )
    with pytest.raises(ConversionLoss) as exc:
        convert_waypoints(load_waypoint_file(bsp, bot), "test", "frogbot")
    assert "fractional marker coordinates" in str(exc.value)
    assert "unknown marker flags" in str(exc.value)
    assert "unknown path flags" in str(exc.value)


def test_qc_content_outside_function_cannot_be_silently_discarded(
    tmp_path: Path, collision_bsp: bytes,
) -> None:
    bsp, qc = tmp_path / "test.bsp", tmp_path / "map_test.qc"
    bsp.write_bytes(collision_bsp)
    qc.write_text("void() map_test = { LSQ(); }; float extra_setting;", encoding="utf-8")
    with pytest.raises(ConversionLoss, match="outside the waypoint function"):
        convert_waypoints(load_waypoint_file(bsp, qc), "test", "ktx")


def test_frogbot_view_offset_requires_loss_confirmation(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, qc = tmp_path / "test.bsp", tmp_path / "map_test.qc"
    bsp.write_bytes(collision_bsp)
    qc.write_text("void() map_test = { LSQ(); m1.view_ofs_z=9; };", encoding="utf-8")
    with pytest.raises(ConversionLoss, match="Frogbot view offset"):
        convert_waypoints(load_waypoint_file(bsp, qc), "test", "ktx")


@pytest.mark.parametrize(("qc_yaw", "ktx_yaw"), [(-45, 315), (-1, 359), (0, 360), (90, 90)])
def test_rocket_yaw_converts_between_engine_conventions(
    tmp_path: Path, collision_bsp: bytes, qc_yaw: int, ktx_yaw: int,
) -> None:
    bsp, qc, bot = tmp_path / "test.bsp", tmp_path / "map_test.qc", tmp_path / "test.bot"
    bsp.write_bytes(collision_bsp)
    qc.write_text(
        f"void() map_test = {{ LSQ(); m1.P0=m2; m1.D0=512; m1.rj_angles='65 {qc_yaw} 0'; }};",
        encoding="utf-8",
    )
    text, warnings = convert_waypoints(load_waypoint_file(bsp, qc), "test", "ktx")
    assert not warnings
    assert f"SetRocketJumpPathFields 1 0 65.0 {ktx_yaw}.0 0" in text
    bot.write_text(text, encoding="utf-8")
    text, warnings = convert_waypoints(load_waypoint_file(bsp, bot), "test", "frogbot")
    assert not warnings
    assert f"m1.rj_angles='65.0 {float(qc_yaw)} 0';" in text


def test_dynamic_ktx_rocket_yaw_requires_loss_approval(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, bot = tmp_path / "test.bsp", tmp_path / "test.bot"
    bsp.write_bytes(collision_bsp)
    bot.write_text(
        "SetMarkerPath 1 0 2\nSetMarkerPathFlags 1 0 r\nSetRocketJumpPathFields 1 0 65 0 0\n",
        encoding="utf-8",
    )
    with pytest.raises(ConversionLoss, match="dynamic KTX rocket aim"):
        convert_waypoints(load_waypoint_file(bsp, bot), "test", "frogbot")


def test_legacy_qc_converts_to_both_formats(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, qc, bot, fb2 = (tmp_path / name for name in ("test.bsp", "legacy.qc", "test.bot", "fb2.qc"))
    bsp.write_bytes(collision_bsp)
    qc.write_text(
        '#include "maps.h"\n#ifdef MAP_test\nvoid() map_test = { '
        "N('10 -20 30'); LSQ(); Z1(m3); m3.P0=m1; m3.D0=1024; "
        "m3.T=2; m3.view_ofs_z=9; m3.rj_angles='65 -90 0'; };\n#endif\n",
        encoding="utf-8",
    )
    data = load_waypoint_file(bsp, qc)
    assert data["format"] == "fbca"
    assert data["markers"][2]["position"] == [10, -20, 30]
    assert data["ignored_commands"] == []
    with pytest.raises(ConversionLoss, match="entity numbering"):
        convert_waypoints(data, "test", "frogbot")
    text, warnings = convert_waypoints(data, "test", "frogbot", allow_lossy=True)
    assert warnings
    fb2.write_text(text, encoding="utf-8")
    converted = load_waypoint_file(bsp, fb2)
    assert converted["markers"][2]["type_bits"] == 2
    assert converted["markers"][2]["view_offset"] == 9
    assert converted["markers"][2]["rj_angles"] == [65, -90]
    assert converted["markers"][2]["paths"][0]["description_bits"] == 1024
    text, warnings = convert_waypoints(data, "test", "ktx", allow_lossy=True)
    assert any("type bits" in warning for warning in warnings)
    bot.write_text(text, encoding="utf-8")
    assert load_waypoint_file(bsp, bot)["markers"][2]["paths"][0]["to"] == 1


def test_legacy_qc_cli_explicit_target(tmp_path: Path, collision_bsp: bytes) -> None:
    bsp, qc, out = (tmp_path / name for name in ("test.bsp", "legacy.qc", "fb2.qc"))
    bsp.write_bytes(collision_bsp)
    qc.write_text("void() map_test = { N('1 2 3'); LSQ(); };", encoding="utf-8")
    result = CliRunner().invoke(app, [
        "convert", str(bsp), str(qc), "--format", "frogbot", "--out", str(out), "--allow-lossy",
    ])
    assert result.exit_code == 0, result.output
    assert "N(1,2,3);" in out.read_text(encoding="utf-8")
