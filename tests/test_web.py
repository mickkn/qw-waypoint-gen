"""Tests for the Docker-friendly waypoint web service."""

from __future__ import annotations

import json
import logging
import threading
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import pytest

from qw_waypoint_gen.generator import generate_waypoints
from qw_waypoint_gen.web.server import create_server


class ButtonTitles(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.buttons: dict[str, str] = {}
        self.checkboxes: dict[str, str] = {}
        self.label_title = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "button":
            self.buttons[attributes.get("id") or ""] = attributes.get("title") or ""
        elif tag == "label":
            self.label_title = attributes.get("title") or ""
        elif tag == "input" and attributes.get("type") == "checkbox":
            self.checkboxes[attributes.get("id") or ""] = self.label_title

    def handle_endtag(self, tag: str) -> None:
        if tag == "label":
            self.label_title = ""


def _assert_button_titles(body: bytes, expected: set[str]) -> None:
    parser = ButtonTitles()
    parser.feed(body.decode("utf-8"))
    assert set(parser.buttons) == expected
    assert all(title.strip() for title in parser.buttons.values())


def _assert_checkbox_titles(body: bytes, expected: set[str]) -> None:
    parser = ButtonTitles()
    parser.feed(body.decode("utf-8"))
    assert set(parser.checkboxes) == expected
    assert all(title.strip() for title in parser.checkboxes.values())


@pytest.fixture
def web_server(tmp_path: Path, collision_bsp: bytes):
    maps = tmp_path / "maps"
    maps.mkdir()
    (maps / "testmap.bsp").write_bytes(collision_bsp)
    server = create_server(maps)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, maps
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _request(server, method: str, path: str, data: dict[str, object] | None = None):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=30)
    body = json.dumps(data).encode("utf-8") if data is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    result = response.read()
    status = response.status
    content_type = response.getheader("Content-Type", "")
    connection.close()
    return status, content_type, result


def test_web_lists_maps_and_serves_editor(web_server) -> None:
    server, _ = web_server
    status, content_type, body = _request(server, "GET", "/")
    assert status == 200
    assert "text/html" in content_type
    assert b"QuakeWorld Waypoint Workshop" in body
    assert b'<details class="map-tools" open>' in body
    assert b"<summary>Map and waypoint tools</summary>" in body
    assert b'<input id="rocket-jumps" type="checkbox" checked>' in body
    for option in ("center-markers", "sparse-paths", "remove-islands", "route-backbone", "corridor-centering"):
        assert f'<input id="{option}" type="checkbox" checked>'.encode() in body
    assert b'id="convert-route"' in body
    assert b'id="convert"' in body
    assert b'id="active-map"' in body
    assert b'<div id="generation-progress" hidden>' in body
    assert b'<progress id="generation-bar" aria-describedby="status"></progress>' in body
    _assert_button_titles(body, {"generate", "convert"})
    _assert_checkbox_titles(body, {
        "rocket-jumps", "center-markers", "sparse-paths", "remove-islands", "route-backbone", "corridor-centering",
        "ctf",
    })

    status, _, body = _request(server, "GET", "/api/maps")
    assert status == 200
    assert json.loads(body) == {
        "maps": [{"id": "testmap.bsp", "name": "testmap", "label": "testmap.bsp"}]
    }


@pytest.mark.parametrize(
    ("fmt", "expected_format"),
    [("ktx", b'"format":"ktx"'), ("frogbot", b'"format":"frogbot"')],
)
def test_generate_waypoints_in_browser(web_server, fmt: str, expected_format: bytes) -> None:
    server, maps = web_server
    before = (maps / "testmap.bsp").read_bytes()
    status, content_type, body = _request(
        server,
        "POST",
        "/api/generate",
        {"map": "testmap.bsp", "format": fmt},
    )
    assert status == 200
    assert "text/html" in content_type
    assert b"waypoint-markers" in body
    assert expected_format in body
    assert b'id="editor-export"' in body
    assert b'<body class="waypoint-only embedded">' in body
    _assert_button_titles(body, {
        "mode3d", "mode2d", "reset3d", "editor-new", "editor-add", "editor-pick",
        "editor-delete", "editor-undo", "editor-validate", "editor-export", "editor-select",
        "editor-apply", "editor-path-help-toggle", "editor-link", "editor-unlink",
    })
    _assert_checkbox_titles(body, {
        "show-geometry", "show-heat", "show-routes", "route-arrows", "show-jumps",
        "show-waypoints", "show-waypoint-paths", "selected-paths",
    })
    assert (maps / "testmap.bsp").read_bytes() == before
    assert list(maps.iterdir()) == [maps / "testmap.bsp"]


def test_generation_stream_reports_live_progress_and_result(web_server) -> None:
    server, _ = web_server
    entered, resume = threading.Event(), threading.Event()

    def paused_generation(path, settings, progress, detail_progress):
        progress("Test phase")
        entered.set()
        if not resume.wait(timeout=10):
            raise RuntimeError("Test did not resume generation")
        return generate_waypoints(path, settings, progress=progress, detail_progress=detail_progress)

    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
    with patch("qw_waypoint_gen.web.server.generate_waypoints", side_effect=paused_generation):
        try:
            connection.request(
                "POST", "/api/generate-stream",
                body=json.dumps({"map": "testmap.bsp", "rocket_jumps": False}),
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            assert response.status == 200
            assert response.getheader("Content-Type").startswith("application/x-ndjson")
            assert json.loads(response.readline())["message"] == "Starting generation"
            assert json.loads(response.readline()) == {"type": "progress", "message": "Test phase"}
            assert entered.wait(timeout=5)
            status, _, _ = _request(server, "POST", "/api/generate-stream", {"map": "testmap.bsp"})
            assert status == 429
            resume.set()
            events = [json.loads(line) for line in response.read().splitlines()]
            assert any(event.get("message") == "Placing markers" for event in events)
            for step in ("Main route: Classifying markers", "Main route: Testing candidate links"):
                samples = [event for event in events if event.get("message") == step]
                assert samples
                assert samples[0]["done"] == 0
                assert samples[-1]["done"] == samples[-1]["total"] > 0
                assert [sample["done"] for sample in samples] == sorted(sample["done"] for sample in samples)
            assert any(event.get("message") == "Main route: Finalizing paths" for event in events)
            assert any(event.get("message") == "Preparing route and map viewer" for event in events)
            assert events[-1]["type"] == "complete"
            assert 'id="editor-export"' in events[-1]["html"]
            assert '<body class="waypoint-only embedded">' in events[-1]["html"]
        finally:
            resume.set()
            connection.close()


def test_generation_stream_reports_errors_and_releases_lock(web_server) -> None:
    server, _ = web_server
    with patch("qw_waypoint_gen.web.server.generate_waypoints", side_effect=ValueError("Invalid map data")):
        status, content_type, body = _request(
            server, "POST", "/api/generate-stream", {"map": "testmap.bsp"}
        )
    assert status == 200
    assert "application/x-ndjson" in content_type
    events = [json.loads(line) for line in body.splitlines()]
    assert events[-1] == {"type": "error", "message": "Invalid map data"}
    assert server.generation_lock.acquire(blocking=False)
    server.generation_lock.release()
    status, _, _ = _request(server, "POST", "/api/generate-stream", {"map": "missing.bsp"})
    assert status == 400


def test_generation_logs_stages_and_request_without_payload(web_server, caplog: pytest.LogCaptureFixture) -> None:
    server, _ = web_server
    caplog.set_level(logging.INFO)
    status, _, _ = _request(server, "POST", "/api/generate", {
        "map": "testmap.bsp", "rocket_jumps": False, "remove_islands": True,
    })
    assert status == 200
    for text in ("Generating map=", "Loading BSP", "Placing entity", "Building and validating paths",
                 "Assigning zones", "Generation complete", "Viewer ready", "POST /api/generate"):
        assert text in caplog.text
    assert "islands_removed=" in caplog.text


def test_request_logs_exclude_uploaded_contents_and_health_checks(web_server, caplog: pytest.LogCaptureFixture) -> None:
    server, _ = web_server
    caplog.set_level(logging.INFO)
    status, _, _ = _request(server, "POST", "/api/visualize", {
        "map": "testmap.bsp", "filename": "test.bot", "contents": "// private route text\n",
    })
    assert status == 200
    assert "Visualizing map=" in caplog.text
    assert "private route text" not in caplog.text
    status, _, _ = _request(server, "GET", "/api/health")
    assert status == 200
    assert "/api/health" not in caplog.text


@pytest.mark.parametrize(("option", "expected"), [(None, True), (True, True), (False, False)])
def test_generate_rocket_jump_default_and_override(web_server, option: bool | None, expected: bool) -> None:
    server, _ = web_server
    payload: dict[str, object] = {"map": "testmap.bsp"}
    if option is not None:
        payload["rocket_jumps"] = option
    with patch("qw_waypoint_gen.web.server.generate_waypoints", wraps=generate_waypoints) as generate:
        status, _, _ = _request(server, "POST", "/api/generate", payload)
    assert status == 200
    assert generate.call_args.args[1].rocket_jumps is expected


@pytest.mark.parametrize(("option", "expected"), [(None, False), (True, True), (False, False)])
def test_generate_sparse_paths_default_and_override(web_server, option: bool | None, expected: bool) -> None:
    server, _ = web_server
    payload: dict[str, object] = {"map": "testmap.bsp"}
    if option is not None:
        payload["sparse_paths"] = option
    with patch("qw_waypoint_gen.web.server.generate_waypoints", wraps=generate_waypoints) as generate:
        status, _, _ = _request(server, "POST", "/api/generate", payload)
    assert status == 200
    assert generate.call_args.args[1].sparse_paths is expected


@pytest.mark.parametrize(("option", "expected"), [(None, False), (True, True), (False, False)])
def test_generate_remove_islands_default_and_override(web_server, option: bool | None, expected: bool) -> None:
    server, _ = web_server
    payload: dict[str, object] = {"map": "testmap.bsp"}
    if option is not None:
        payload["remove_islands"] = option
    with patch("qw_waypoint_gen.web.server.generate_waypoints", wraps=generate_waypoints) as generate:
        status, _, body = _request(server, "POST", "/api/generate", payload)
    assert status == 200
    assert generate.call_args.args[1].remove_islands is expected
    if expected:
        assert b'"island_markers_removed":' in body


@pytest.mark.parametrize(("option", "expected"), [(None, False), (True, True), (False, False)])
def test_generate_route_backbone_default_and_override(web_server, option: bool | None, expected: bool) -> None:
    server, _ = web_server
    payload: dict[str, object] = {"map": "testmap.bsp", "rocket_jumps": False}
    if option is not None:
        payload["route_backbone"] = option
    with patch("qw_waypoint_gen.web.server.generate_waypoints", wraps=generate_waypoints) as generate:
        status, _, _ = _request(server, "POST", "/api/generate", payload)
    assert status == 200
    assert generate.call_args.args[1].route_backbone is expected


@pytest.mark.parametrize(("option", "expected"), [(None, False), (True, True), (False, False)])
def test_generate_corridor_centering(web_server, option: bool | None, expected: bool) -> None:
    server, _ = web_server
    payload: dict[str, object] = {"map": "testmap.bsp", "rocket_jumps": False}
    if option is not None:
        payload["corridor_centering"] = option
    with patch("qw_waypoint_gen.web.server.generate_waypoints", wraps=generate_waypoints) as generate:
        status, _, body = _request(server, "POST", "/api/generate", payload)
    assert status == 200
    assert generate.call_args.args[1].corridor_centering is expected
    if expected:
        assert b'"centered_markers":' in body


def test_upload_qc_and_reject_invalid_map_or_filename(web_server) -> None:
    server, maps = web_server
    qc = (
        "void() map_testmap = { custom_marker_start=3; N(140,64,24); LSQ(); "
        "Z1(m1);Z1(m2);Z1(m3);m1.P0=m3;m3.P0=m1; }; "
        "/* MarkerInfo\nm1 info_player_deathmatch 0 0 24;\n"
        "m2 weapon_rocketlauncher 64 0 24;\nm3 marker 140 64 24;\n*/"
    )
    status, content_type, body = _request(
        server,
        "POST",
        "/api/visualize",
        {"map": "testmap.bsp", "filename": "map_testmap.qc", "contents": qc},
    )
    assert status == 200
    assert "text/html" in content_type
    assert b'"format":"frogbot"' in body
    assert b"exportFrogbotQC" in body
    assert b'<body class="waypoint-only embedded">' in body
    assert list(maps.iterdir()) == [maps / "testmap.bsp"]

    status, _, body = _request(
        server,
        "POST",
        "/api/visualize",
        {"map": "../outside.bsp", "filename": "routes.bot", "contents": ""},
    )
    assert status == 400
    assert "map path" in json.loads(body)["error"]

    status, _, body = _request(
        server,
        "POST",
        "/api/visualize",
        {"map": "testmap.bsp", "filename": "../routes.bot", "contents": ""},
    )
    assert status == 400
    assert "plain .bot or .qc" in json.loads(body)["error"]


def test_convert_uploaded_routes_with_loss_confirmation(web_server) -> None:
    server, maps = web_server
    payload = {"map": "testmap.bsp", "filename": "testmap.bot", "contents": "SetMapDeathHeight -500\n"}
    status, _, body = _request(server, "POST", "/api/convert", payload)
    assert status == 422
    assert "death height" in json.loads(body)["warnings"][0]
    status, _, body = _request(server, "POST", "/api/convert", {**payload, "allow_lossy": True})
    result = json.loads(body)
    assert status == 200
    assert result["filename"] == "map_testmap.qc"
    assert "custom_marker_start=3;" in result["contents"]
    assert result["warnings"]
    status, _, body = _request(server, "POST", "/api/convert", {
        "map": "testmap.bsp", "filename": result["filename"], "contents": result["contents"],
    })
    assert status == 200
    assert json.loads(body)["filename"] == "testmap.bot"
    assert list(maps.iterdir()) == [maps / "testmap.bsp"]


def test_upload_aerowalk_qc_with_sparse_marker_info(web_server, monkeypatch: pytest.MonkeyPatch) -> None:
    qc = Path(__file__).resolve().parents[1] / "map_aerowalk.qc"
    if not qc.is_file():
        pytest.skip("Optional local Aerowalk QC fixture is not available")
    server, _ = web_server
    entities = [{
        "index": index, "position": [index, 0, 0], "classname": "entity",
        "custom": False, "zone": 0, "goal": 0, "flags": "", "paths": [], "position_estimated": True,
    } for index in range(1, 50)]
    monkeypatch.setattr("qw_waypoint_gen.nav.bot_file._entity_waypoints", lambda _: (None, entities))
    status, _, body = _request(server, "POST", "/api/visualize", {
        "map": "testmap.bsp", "filename": qc.name, "contents": qc.read_text(encoding="utf-8"),
    })
    assert status == 200
    assert b'"view_offset":9.0' in body
    assert b'"ignored_commands":[]' in body


def test_upload_and_convert_legacy_qc(web_server) -> None:
    server, _ = web_server
    payload = {
        "map": "testmap.bsp", "filename": "legacy.qc",
        "contents": "void() map_testmap = { N('1 2 3'); LSQ(); Z1(m3); };",
    }
    status, _, body = _request(server, "POST", "/api/visualize", payload)
    assert status == 200
    assert b'"format":"fbca"' in body
    status, _, body = _request(server, "POST", "/api/convert", {**payload, "target": "frogbot"})
    assert status == 422
    assert "entity numbering" in json.loads(body)["warnings"][0]
    status, _, body = _request(server, "POST", "/api/convert", {
        **payload, "target": "frogbot", "allow_lossy": True,
    })
    assert status == 200
    assert "N(1,2,3);" in json.loads(body)["contents"]
