"""HTTP API and static page for the browser-based waypoint editor."""

from __future__ import annotations

import json
import logging
import math
import tempfile
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

from qw_waypoint_gen.exporters.frogbot_qc import write_frogbot_qc
from qw_waypoint_gen.exporters.ktx_bot import write_ktx_bot
from qw_waypoint_gen.generator import GenerationResult, GenerationSettings, generate_waypoints
from qw_waypoint_gen.heatmap.analysis import map_surfaces
from qw_waypoint_gen.heatmap.viewer import render_heatmap
from qw_waypoint_gen.nav.bot_file import BotFileError, load_waypoint_file
from qw_waypoint_gen.nav.conversion import ConversionLoss, convert_waypoints
from qw_waypoint_gen.nav.markers import FROGBOT_MAX_MARKERS, KTX_MAX_MARKERS
from qw_waypoint_gen.nav.zones import ZoneAssignmentError
from qw_waypoint_gen.parsers.bsp_parser import BspParseError
from qw_waypoint_gen.parsers.entity_parser import find_ent_file
from qw_waypoint_gen.sim.movement import SAFE_FALL_HEIGHT
from qw_waypoint_gen.validation.checks import summarize

_LOG = logging.getLogger(__name__)
_MAX_REQUEST_BYTES = 8 * 1024 * 1024


class WaypointHTTPServer(ThreadingHTTPServer):
    """HTTP server configured with a confined map root."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], maps_dir: Path):
        super().__init__(address, WaypointRequestHandler)
        self.maps_dir = maps_dir.resolve()
        self.generation_lock = Lock()


class WaypointRequestHandler(BaseHTTPRequestHandler):
    """Serve the editor page and its JSON/HTML APIs."""

    server: WaypointHTTPServer

    def do_GET(self) -> None:
        route = urlsplit(self.path).path
        if route == "/":
            page = Path(__file__).with_name("index.html").read_bytes()
            self._send(HTTPStatus.OK, page, "text/html; charset=utf-8")
        elif route == "/api/health":
            self._json(HTTPStatus.OK, {"status": "ok"})
        elif route == "/api/maps":
            self._list_maps()
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        route = urlsplit(self.path).path
        try:
            body = self._read_body()
            if route == "/api/generate":
                self._generate(body)
            elif route == "/api/generate-stream":
                self._generate(body, stream=True)
            elif route == "/api/visualize":
                self._visualize(body)
            elif route == "/api/convert":
                self._convert(body)
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
        except ConversionLoss as exc:
            _LOG.info("Conversion requires confirmation: %d warnings", len(exc.warnings))
            self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc), "warnings": exc.warnings})
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError) as exc:
            _LOG.warning("Request %s rejected: %s", route, type(exc).__name__)
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except (BspParseError, BotFileError, ZoneAssignmentError, OSError) as exc:
            _LOG.warning("Request %s failed: %s", route, type(exc).__name__)
            self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
        except Exception:  # noqa: BLE001
            _LOG.exception("Waypoint web request failed")
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "The waypoint operation failed"})

    def _read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ValueError("Content-Length is required")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length < 0 or length > _MAX_REQUEST_BYTES:
            raise ValueError(f"Request body exceeds {_MAX_REQUEST_BYTES // (1024 * 1024)} MiB")
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError("Incomplete request body")
        return body

    def _list_maps(self) -> None:
        maps = []
        for path in self.server.maps_dir.rglob("*"):
            if path.suffix.lower() != ".bsp" or not path.is_file():
                continue
            try:
                relative = path.resolve().relative_to(self.server.maps_dir)
            except ValueError:
                continue
            maps.append({"id": relative.as_posix(), "name": path.stem, "label": relative.as_posix()})
        maps.sort(key=lambda item: item["id"].casefold())
        self._json(HTTPStatus.OK, {"maps": maps})

    def _json_request(self, body: bytes) -> dict[str, Any]:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise TypeError("Expected a JSON object")
        return data

    def _map_path(self, map_id: Any) -> Path:
        if not isinstance(map_id, str) or not map_id or "\\" in map_id:
            raise ValueError("Select a valid map")
        relative = PurePosixPath(map_id)
        if relative.is_absolute() or any(
            part in ("", ".", "..") or "\x00" in part or ":" in part for part in relative.parts
        ):
            raise ValueError("Invalid map path")
        path = (self.server.maps_dir / Path(*relative.parts)).resolve()
        try:
            path.relative_to(self.server.maps_dir)
        except ValueError as exc:
            raise ValueError("Map path must stay inside the mounted maps folder") from exc
        if path.suffix.lower() != ".bsp" or not path.is_file():
            raise ValueError("The selected BSP map does not exist")
        return path

    def _entity_file(self, bsp_path: Path, ctf: bool) -> Path | None:
        entity_file = find_ent_file(bsp_path, ctf)
        if entity_file is not None and not entity_file.resolve().is_relative_to(self.server.maps_dir):
            raise ValueError("Entity file must stay inside the mounted maps folder")
        return entity_file

    def _generate(self, body: bytes, *, stream: bool = False) -> None:
        data = self._json_request(body)
        bsp_path = self._map_path(data.get("map"))
        fmt = data.get("format", "ktx")
        if fmt not in ("ktx", "frogbot"):
            raise ValueError("Format must be ktx or frogbot")
        settings = GenerationSettings(
            rocket_jumps=self._boolean(data, "rocket_jumps", True),
            center_markers=self._boolean(data, "center_markers", False),
            sparse_paths=self._boolean(data, "sparse_paths", False),
            remove_islands=self._boolean(data, "remove_islands", False),
            route_backbone=self._boolean(data, "route_backbone", False),
            corridor_centering=self._boolean(data, "corridor_centering", False),
            grid=self._number(data, "grid", 128.0, minimum=16.0, maximum=1024.0),
            link_distance=self._number(data, "link_distance", 400.0, minimum=64.0, maximum=2048.0),
            max_fall_height=self._number(
                data, "max_fall", SAFE_FALL_HEIGHT, minimum=0.0, maximum=4096.0
            ),
            max_markers=FROGBOT_MAX_MARKERS if fmt == "frogbot" else KTX_MAX_MARKERS,
            ctf=self._boolean(data, "ctf", False),
        )
        self._entity_file(bsp_path, settings.ctf)
        if not self.server.generation_lock.acquire(blocking=False):
            _LOG.warning("Generation busy; request for %r rejected", bsp_path.name)
            self._json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Another map is being generated; try again shortly"})
            return
        started = time.monotonic()
        _LOG.info(
            "Generating map=%r format=%s grid=%g link_distance=%g rocket_jumps=%s center=%s sparse=%s islands=%s backbone=%s corridor=%s",
            bsp_path.name, fmt, settings.grid, settings.link_distance, settings.rocket_jumps,
            settings.center_markers, settings.sparse_paths, settings.remove_islands,
            settings.route_backbone,
            settings.corridor_centering,
        )
        try:
            try:
                if stream:
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Accel-Buffering", "no")
                    self.end_headers()
                    self._generation_event({"type": "progress", "message": "Starting generation"})
                    result = generate_waypoints(
                        bsp_path, settings,
                        progress=lambda message: self._generation_event({"type": "progress", "message": message}),
                        detail_progress=lambda message, done, total: self._generation_event({
                            "type": "progress", "message": message, "done": done, "total": total,
                        }),
                    )
                else:
                    result = generate_waypoints(bsp_path, settings)
            finally:
                self.server.generation_lock.release()
            if stream:
                self._generation_event({"type": "progress", "message": "Preparing route and map viewer"})
            self._generated_viewer(bsp_path, fmt, settings, result, started, stream=stream)
        except (BrokenPipeError, ConnectionResetError):
            _LOG.info("Generation client disconnected map=%r", bsp_path.name)
        except Exception as exc:
            if not stream:
                raise
            _LOG.exception("Generation failed map=%r", bsp_path.name)
            if isinstance(exc, (ValueError, TypeError, BspParseError, BotFileError, ZoneAssignmentError, OSError)):
                message = str(exc)
            else:
                message = "The waypoint operation failed"
            try:
                self._generation_event({"type": "error", "message": message})
            except (BrokenPipeError, ConnectionResetError):
                _LOG.info("Generation client disconnected map=%r", bsp_path.name)

    def _generation_event(self, event: dict[str, str | int]) -> None:
        self.wfile.write((json.dumps(event, ensure_ascii=True) + "\n").encode("utf-8"))
        self.wfile.flush()

    def _generated_viewer(
        self, bsp_path: Path, fmt: str, settings: GenerationSettings, result: GenerationResult,
        started: float, *, stream: bool
    ) -> None:
        output_suffix = ".qc" if fmt == "frogbot" else ".bot"
        with tempfile.TemporaryDirectory(prefix="qw-waypoint-gen-") as temp_dir:
            route_path = Path(temp_dir) / f"generated{output_suffix}"
            if fmt == "frogbot":
                write_frogbot_qc(route_path, result.map_name, result.markers)
            else:
                write_ktx_bot(route_path, result.map_name, result.markers)
            waypoints = load_waypoint_file(bsp_path, route_path, result.entity_file)
        summary = summarize(result.markers, result.zone_count, result.goal_count, settings.max_markers)
        if result.entity_file is not None:
            summary["entity_file"] = result.entity_file.relative_to(bsp_path.parent).as_posix()
        if settings.ctf:
            summary["ctf_markers"] = result.ctf_markers
            summary["missing_flags"] = list(result.missing_flags)
        if settings.remove_islands:
            summary["island_markers_removed"] = result.island_markers_removed
        if settings.center_markers or settings.corridor_centering:
            summary["centered_markers"] = sum(marker.centered for marker in result.markers)
            summary["centering_fallback"] = result.centering_fallback
        report = {
            "map": result.map_name,
            "cell_size": 64,
            "cells": [],
            "waypoints": waypoints,
            "waypoint_only": True,
            "generation_summary": summary,
        }
        _LOG.info(
            "Generation complete map=%r elapsed=%.1fs markers=%d paths=%d islands_removed=%d; rendering viewer",
            bsp_path.name, time.monotonic() - started, len(result.markers),
            sum(len(marker.paths) for marker in result.markers), result.island_markers_removed,
        )
        if stream:
            html = render_heatmap(report, map_surfaces(bsp_path), embedded=True)
            self._generation_event({"type": "complete", "html": html})
        else:
            self._html(report, bsp_path)
        _LOG.info("Viewer ready map=%r elapsed=%.1fs", bsp_path.name, time.monotonic() - started)

    def _visualize(self, body: bytes) -> None:
        data = self._json_request(body)
        bsp_path = self._map_path(data.get("map"))
        waypoints = self._load_upload(data, bsp_path)
        _LOG.info("Visualizing map=%r format=%s markers=%d", bsp_path.name, waypoints["format"], len(waypoints["markers"]))
        report = {
            "map": bsp_path.stem.lower(),
            "cell_size": 64,
            "cells": [],
            "waypoints": waypoints,
            "waypoint_only": True,
        }
        self._html(report, bsp_path)

    def _load_upload(self, data: dict[str, Any], bsp_path: Path) -> dict[str, Any]:
        filename = data.get("filename")
        contents = data.get("contents")
        if not isinstance(filename, str) or Path(filename.replace("\\", "/")).name != filename:
            raise ValueError("Provide a plain .bot or .qc filename")
        suffix = Path(filename).suffix.lower()
        if suffix not in (".bot", ".qc"):
            raise ValueError("Only .bot and .qc waypoint files are supported")
        if not isinstance(contents, str):
            raise TypeError("Uploaded waypoint file must be text")
        encoded = contents.encode("utf-8")
        if len(encoded) > _MAX_REQUEST_BYTES:
            raise ValueError(f"Waypoint file exceeds {_MAX_REQUEST_BYTES // (1024 * 1024)} MiB")
        with tempfile.TemporaryDirectory(prefix="qw-waypoint-upload-") as temp_dir:
            route_path = Path(temp_dir) / f"upload{suffix}"
            route_path.write_bytes(encoded)
            entity_file = self._entity_file(bsp_path, self._boolean(data, "ctf", False))
            return load_waypoint_file(bsp_path, route_path, entity_file)

    def _convert(self, body: bytes) -> None:
        data = self._json_request(body)
        bsp_path = self._map_path(data.get("map"))
        waypoints = self._load_upload(data, bsp_path)
        target = data.get("target")
        if target is None:
            target = "frogbot" if waypoints["format"] == "ktx" else "ktx"
        if target not in ("ktx", "frogbot"):
            raise ValueError("Target format must be ktx or frogbot")
        text, warnings = convert_waypoints(
            waypoints, bsp_path.stem, target, allow_lossy=self._boolean(data, "allow_lossy", False)
        )
        _LOG.info("Converted map=%r source=%s target=%s warnings=%d", bsp_path.name, waypoints["format"], target, len(warnings))
        filename = f"map_{bsp_path.stem.lower()}.qc" if target == "frogbot" else f"{bsp_path.stem.lower()}.bot"
        self._json(HTTPStatus.OK, {"filename": filename, "contents": text, "warnings": warnings})

    def _html(self, report: dict[str, Any], bsp_path: Path) -> None:
        html = render_heatmap(report, map_surfaces(bsp_path), embedded=True)
        self._send(HTTPStatus.OK, html.encode("utf-8"), "text/html; charset=utf-8")

    @staticmethod
    def _boolean(data: dict[str, Any], key: str, default: bool) -> bool:
        value = data.get(key, default)
        if not isinstance(value, bool):
            raise TypeError(f"{key} must be true or false")
        return value

    @staticmethod
    def _number(data: dict[str, Any], key: str, default: float, minimum: float, maximum: float) -> float:
        value = data.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{key} must be a number")
        result = float(value)
        if not math.isfinite(result) or not minimum <= result <= maximum:
            raise ValueError(f"{key} must be between {minimum:g} and {maximum:g}")
        return result

    def _json(self, status: HTTPStatus, data: dict[str, Any]) -> None:
        self._send(status, json.dumps(data, allow_nan=False).encode("utf-8"), "application/json; charset=utf-8")

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: object) -> None:
        if urlsplit(self.path).path == "/api/health":
            return
        _LOG.info("%s - %s", self.address_string(), fmt % args)


def create_server(maps_dir: Path, host: str = "127.0.0.1", port: int = 0) -> WaypointHTTPServer:
    """Create a web server for BSP files rooted in one mounted directory."""
    root = maps_dir.resolve()
    if not root.is_dir():
        raise ValueError(f"Map directory does not exist: {root}")
    return WaypointHTTPServer((host, port), root)
