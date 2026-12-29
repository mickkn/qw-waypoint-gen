"""
:File:      cli.py

:Details:   Command line interface for generating KTX .bot route files (or
            Frogbot map_<name>.qc files) from compiled QuakeWorld BSP29 maps.

:Date:      2026-11-07
:Author:    Mick K
"""

from __future__ import annotations

import enum
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import typer

from qw_waypoint_gen.exporters.frogbot_qc import write_frogbot_qc
from qw_waypoint_gen.exporters.ktx_bot import write_ktx_bot
from qw_waypoint_gen.generator import GenerationResult, GenerationSettings, generate_waypoints
from qw_waypoint_gen.heatmap.analysis import DemoAnalysisError, analyze_demos, map_surfaces
from qw_waypoint_gen.heatmap.preferences import HeatmapError
from qw_waypoint_gen.heatmap.viewer import render_heatmap
from qw_waypoint_gen.nav.bot_file import BotFileError, load_waypoint_file
from qw_waypoint_gen.nav.conversion import ConversionError, convert_waypoints
from qw_waypoint_gen.nav.markers import FROGBOT_MAX_MARKERS, KTX_MAX_MARKERS
from qw_waypoint_gen.nav.zones import ZoneAssignmentError
from qw_waypoint_gen.parsers.bsp_parser import BspParseError
from qw_waypoint_gen.parsers.entity_parser import find_ent_file
from qw_waypoint_gen.sim.movement import SAFE_FALL_HEIGHT
from qw_waypoint_gen.validation.checks import summarize

app = typer.Typer(no_args_is_help=True)


class OutputFormat(str, enum.Enum):
    """Supported waypoint output formats."""

    KTX = "ktx"
    FROGBOT = "frogbot"


_MAX_MARKERS = {
    OutputFormat.KTX: KTX_MAX_MARKERS,
    OutputFormat.FROGBOT: FROGBOT_MAX_MARKERS,
}


def default_output_name(map_name: str, fmt: OutputFormat) -> str:
    """Return the conventional output file name for a map.

    Args:
        map_name: Lowercase BSP stem.
        fmt: Output format.

    Returns:
        str: "<map>.bot" for KTX, "map_<map>.qc" for Frogbot.
    """
    if OutputFormat.KTX == fmt:
        return f"{map_name}.bot"
    return f"map_{map_name}.qc"


def _write(out_path: Path, result: GenerationResult, fmt: OutputFormat) -> None:
    """Write the generation result in the requested format."""
    if OutputFormat.KTX == fmt:
        write_ktx_bot(out_path, result.map_name, result.markers)
    else:
        write_frogbot_qc(out_path, result.map_name, result.markers)


_ROCKET_JUMPS_HELP = (
    "Experimental: add rocket jumps to unreachable items and shortcuts to valuable items. "
    "Exports to KTX and Frogbot."
)
_CENTER_MARKERS_HELP = "Experimental: center custom markers in constrained walkable space."
_SPARSE_PATHS_HELP = "Experimental: remove redundant walk links while preserving reachability."
_REMOVE_ISLANDS_HELP = "Remove disconnected custom-only waypoint islands."
_ROUTE_BACKBONE_HELP = "Experimental: simplify custom markers and walking links into route backbones."
_CORRIDOR_CENTERING_HELP = "Experimental: center custom markers between corridor walls."
_CTF_HELP = "CTF map: mark flags and team spawns, preferring ctf/<map>.ent over <map>.ent."
_CTF_ENT_HELP = "Route was made for CTF: prefer ctf/<map>.ent over <map>.ent."


def _settings(
    grid: float, link_distance: float, max_fall: float, fmt: OutputFormat, rocket_jumps: bool,
    heatmap: Path | None = None, demo_rocket_jumps: Path | None = None,
    center_markers: bool = False, sparse_paths: bool = False, remove_islands: bool = False,
    route_backbone: bool = False,
    corridor_centering: bool = False,
    ctf: bool = False,
) -> GenerationSettings:
    """Build generation settings for the target format."""
    if demo_rocket_jumps is not None and OutputFormat.KTX != fmt:
        raise typer.BadParameter("demo rocket jumps need the ktx output format", param_hint="--demo-rocket-jumps")
    return GenerationSettings(
        grid=grid,
        link_distance=link_distance,
        max_fall_height=max_fall,
        max_markers=_MAX_MARKERS[fmt],
        rocket_jumps=rocket_jumps,
        heatmap=heatmap,
        demo_rocket_jumps=demo_rocket_jumps,
        center_markers=center_markers,
        sparse_paths=sparse_paths,
        remove_islands=remove_islands,
        route_backbone=route_backbone,
        corridor_centering=corridor_centering,
        ctf=ctf,
    )


def _generate_one(
    bsp_file: Path, out_path: Path | None, settings: GenerationSettings, fmt: OutputFormat
) -> dict[str, object]:
    """Generate and write waypoints for one BSP, returning its summary."""
    result = generate_waypoints(bsp_file, settings)
    target = out_path if out_path is not None else Path(default_output_name(result.map_name, fmt))
    _write(target, result, fmt)
    summary = summarize(result.markers, result.zone_count, result.goal_count, settings.max_markers)
    if settings.heatmap is not None:
        summary["heatmap_adjusted_markers"] = sum(marker.heatmap_adjusted for marker in result.markers)
        summary["heatmap_fallback"] = result.heatmap_fallback
    if settings.demo_rocket_jumps is not None:
        summary["demo_rocket_jumps_added"] = result.demo_rocket_jumps_added
    if settings.center_markers or settings.corridor_centering:
        summary["centered_markers"] = sum(marker.centered for marker in result.markers)
        summary["centering_fallback"] = result.centering_fallback
    if settings.remove_islands:
        summary["island_markers_removed"] = result.island_markers_removed
    if result.entity_file is not None:
        summary["entity_file"] = str(result.entity_file)
    if settings.ctf:
        summary["ctf_markers"] = result.ctf_markers
        summary["missing_flags"] = list(result.missing_flags)
    summary["output"] = str(target)
    return summary


def _batch_generate_one(
    bsp_file: Path, target: Path, settings: GenerationSettings, fmt: OutputFormat
) -> dict[str, object] | str:
    """Return a map summary or an expected, reportable generation failure."""
    try:
        return _generate_one(bsp_file, target, settings, fmt)
    except (BspParseError, ZoneAssignmentError, OSError) as exc:
        return f"failed: {exc}"


def _report_batch_result(map_name: str, target: Path, result: dict[str, object] | str) -> str:
    """Print one completed map's status from the main process."""
    if isinstance(result, str):
        typer.echo(f"{map_name}: {result}", err=True)
        return result
    status = "ok" if not result["problems"] else f"problems: {result['problems']}"
    typer.echo(f"{map_name}: {result['markers_total']} markers -> {target} ({status})", err=True)
    return status


@app.command("generate")
def generate(
    bsp_file: Path = typer.Argument(..., exists=True, readable=True, dir_okay=False),
    out: Path | None = typer.Option(None, "--out", "-o", help="Output path; defaults to <map>.bot (or map_<map>.qc)."),
    fmt: OutputFormat = typer.Option(OutputFormat.KTX, "--format", "-f", help="Output format."),
    grid: float = typer.Option(128.0, help="Floor sampling grid spacing (map units)."),
    link_distance: float = typer.Option(400.0, help="Maximum path link distance."),
    max_fall: float = typer.Option(SAFE_FALL_HEIGHT, help="Maximum fall height allowed on paths."),
    rocket_jumps: bool = typer.Option(False, "--rocket-jumps", help=_ROCKET_JUMPS_HELP),
    heatmap: Path | None = typer.Option(
        None, "--heatmap", exists=True, readable=True, dir_okay=False,
        help="Experimental: guide custom marker placement with an analyze-demo JSON report.",
    ),
    demo_rocket_jumps: Path | None = typer.Option(
        None, "--demo-rocket-jumps", exists=True, readable=True, dir_okay=False,
        help="Experimental KTX only: simulate likely rocket-jump routes from an analyze-demo JSON report.",
    ),
    center_markers: bool = typer.Option(False, "--center-markers", help=_CENTER_MARKERS_HELP),
    sparse_paths: bool = typer.Option(False, "--sparse-paths", help=_SPARSE_PATHS_HELP),
    remove_islands: bool = typer.Option(False, "--remove-islands", help=_REMOVE_ISLANDS_HELP),
    route_backbone: bool = typer.Option(False, "--route-backbone", help=_ROUTE_BACKBONE_HELP),
    corridor_centering: bool = typer.Option(False, "--corridor-centering", help=_CORRIDOR_CENTERING_HELP),
    ctf: bool = typer.Option(False, "--ctf", help=_CTF_HELP),
) -> None:
    """Generate a KTX <map>.bot (default) or Frogbot map_<map>.qc file from a compiled BSP."""
    target = out if out is not None else Path(default_output_name(bsp_file.stem.lower(), fmt))
    if heatmap is not None and target.resolve() == heatmap.resolve():
        raise typer.BadParameter("Output must not overwrite the heatmap report", param_hint="--out")
    if demo_rocket_jumps is not None and target.resolve() == demo_rocket_jumps.resolve():
        raise typer.BadParameter("Output must not overwrite the demo report", param_hint="--out")
    try:
        settings = _settings(grid, link_distance, max_fall, fmt, rocket_jumps, heatmap, demo_rocket_jumps,
                             center_markers, sparse_paths, remove_islands, route_backbone, corridor_centering, ctf)
        summary = _generate_one(bsp_file, out, settings, fmt)
    except HeatmapError as exc:
        typer.echo(f"Heatmap error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(json.dumps(summary, indent=2))
    if summary["problems"]:
        raise typer.Exit(code=1)


@app.command("analyze-demo")
def analyze_demo(
    bsp_file: Path = typer.Argument(..., exists=True, readable=True, dir_okay=False, help="Map BSP."),
    demos: list[Path] = typer.Argument(..., exists=True, readable=True, dir_okay=False, help="MVD demo files."),
    out: Path | None = typer.Option(None, "--out", "-o", help="HTML overview; defaults to <map>.heatmap.html."),
    report: Path | None = typer.Option(None, "--report", help="JSON grid and routes; defaults to <map>.heatmap.json."),
    analyzer: str = typer.Option("qw-analyze", help="Path to the external qw-analyze executable."),
    cell_size: float = typer.Option(64.0, help="3D heatmap cell size in map units."),
    bot: Path | None = typer.Option(None, "--bot", exists=True, readable=True, dir_okay=False,
                                    help="Overlay a KTX .bot or Frogbot .qc waypoint file."),
) -> None:
    """Analyze MVD player movement and render a map overview."""
    html_path = out or Path(f"{bsp_file.stem.lower()}.heatmap.html")
    json_path = report or Path(f"{bsp_file.stem.lower()}.heatmap.json")
    inputs = {path.resolve() for path in [bsp_file, *demos, *([bot] if bot is not None else [])]}
    if html_path.resolve() == json_path.resolve() or {html_path.resolve(), json_path.resolve()} & inputs:
        raise typer.BadParameter("Output paths must differ from each other and the input files")
    try:
        heatmap = analyze_demos(bsp_file, demos, analyzer, cell_size)
        if bot is not None:
            heatmap["waypoints"] = load_waypoint_file(bsp_file, bot, find_ent_file(bsp_file))
        surfaces = map_surfaces(bsp_file)
        html_path.write_text(render_heatmap(heatmap, surfaces), encoding="utf-8")
        json_path.write_text(json.dumps(heatmap, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    except (DemoAnalysisError, BspParseError, BotFileError, OSError, UnicodeError) as exc:
        typer.echo(f"Demo analysis failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    for demo in heatmap["demos"]:
        if demo["analyzer_warnings"]:
            typer.echo(f"{demo['file']}: {demo['analyzer_warnings']}", err=True)
        typer.echo(f"{demo['file']}: rocket jump detection: {demo['rocket_jump_detection']}", err=True)
    typer.echo(json.dumps({
        "map": heatmap["map"],
        "demos": len(demos),
        "cells": len(heatmap["cells"]),
        "player_routes": len(heatmap["player_routes"]),
        "rocket_jump_candidates": len(heatmap["rocket_jump_candidates"]),
        "html": str(html_path),
        "report": str(json_path),
    }, indent=2))


@app.command("visualize-bot")
def visualize_bot(
    bsp_file: Path = typer.Argument(..., exists=True, readable=True, dir_okay=False, help="Matching map BSP."),
    bot_file: Path = typer.Argument(..., exists=True, readable=True, dir_okay=False, help="KTX .bot or Frogbot .qc file."),
    out: Path | None = typer.Option(None, "--out", "-o", help="HTML output; defaults to <map>.waypoints.html."),
    ctf: bool = typer.Option(False, "--ctf", help=_CTF_ENT_HELP),
) -> None:
    """Render a KTX .bot or Frogbot .qc waypoint file on an interactive 3D map."""
    target = out or Path(f"{bsp_file.stem.lower()}.waypoints.html")
    if target.resolve() in {bsp_file.resolve(), bot_file.resolve()}:
        raise typer.BadParameter("Output must not overwrite an input file", param_hint="--out")
    try:
        waypoints = load_waypoint_file(bsp_file, bot_file, find_ent_file(bsp_file, ctf))
        report = {"map": bsp_file.stem, "cell_size": 64, "cells": [], "waypoints": waypoints,
                  "waypoint_only": True}
        target.write_text(render_heatmap(report, map_surfaces(bsp_file)), encoding="utf-8")
    except (BspParseError, BotFileError, OSError, UnicodeError) as exc:
        typer.echo(f"Waypoint visualization failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    for name in waypoints["ignored_commands"]:
        typer.echo(f"Warning: unsupported bot command {name}", err=True)
    for warning in waypoints.get("compatibility_warnings", []):
        typer.echo(f"Warning: {warning}", err=True)
    typer.echo(json.dumps({"markers": len(waypoints["markers"]), "output": str(target)}, indent=2))


@app.command("convert")
def convert(
    bsp_file: Path = typer.Argument(..., exists=True, readable=True, dir_okay=False, help="Matching map BSP."),
    route_file: Path = typer.Argument(..., exists=True, readable=True, dir_okay=False, help="Input .bot or .qc."),
    out: Path | None = typer.Option(None, "--out", "-o", help="Output file path."),
    fmt: OutputFormat | None = typer.Option(None, "--format", "-f", help="Target format; defaults to the other format."),
    allow_lossy: bool = typer.Option(False, "--allow-lossy", help="Allow conversion that discards settings."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Replace an existing output file."),
    ctf: bool = typer.Option(False, "--ctf", help=_CTF_ENT_HELP),
) -> None:
    """Convert between KTX .bot and Frogbot .qc using the matching BSP."""
    suffix = route_file.suffix.lower()
    if suffix not in (".bot", ".qc"):
        raise typer.BadParameter("Input must be a .bot or .qc file", param_hint="route_file")
    target_format = fmt or (OutputFormat.FROGBOT if suffix == ".bot" else OutputFormat.KTX)
    target = out or Path(default_output_name(bsp_file.stem.lower(), target_format))
    expected_suffix = ".qc" if target_format == OutputFormat.FROGBOT else ".bot"
    if target.suffix.lower() != expected_suffix:
        raise typer.BadParameter(f"Output must use the {expected_suffix} extension", param_hint="--out")
    if target.resolve() in {bsp_file.resolve(), route_file.resolve()}:
        raise typer.BadParameter("Output must not overwrite an input file", param_hint="--out")
    if target.exists() and not overwrite:
        raise typer.BadParameter("Output already exists; use --overwrite to replace it", param_hint="--out")
    try:
        data = load_waypoint_file(bsp_file, route_file, find_ent_file(bsp_file, ctf))
        text, warnings = convert_waypoints(data, bsp_file.stem, target_format.value, allow_lossy=allow_lossy)
        target.write_text(text, encoding="utf-8", newline="\n")
    except (ConversionError, BspParseError, BotFileError, OSError, UnicodeError) as exc:
        typer.echo(f"Conversion failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    for warning in warnings:
        typer.echo(f"Warning: {warning}", err=True)
    typer.echo(json.dumps({"output": str(target), "warnings": warnings}, indent=2))


@app.command("batch")
def batch(
    maps_dir: Path = typer.Argument(..., exists=True, file_okay=False, help="Directory containing .bsp files."),
    out_dir: Path = typer.Option(..., "--out-dir", "-o", help="Output directory, e.g. <ktx>/bots/maps."),
    fmt: OutputFormat = typer.Option(OutputFormat.KTX, "--format", "-f", help="Output format."),
    overwrite: bool = typer.Option(False, help="Regenerate files that already exist in the output directory."),
    grid: float = typer.Option(128.0, help="Floor sampling grid spacing (map units)."),
    link_distance: float = typer.Option(400.0, help="Maximum path link distance."),
    max_fall: float = typer.Option(SAFE_FALL_HEIGHT, help="Maximum fall height allowed on paths."),
    rocket_jumps: bool = typer.Option(False, "--rocket-jumps", help=_ROCKET_JUMPS_HELP),
    center_markers: bool = typer.Option(False, "--center-markers", help=_CENTER_MARKERS_HELP),
    sparse_paths: bool = typer.Option(False, "--sparse-paths", help=_SPARSE_PATHS_HELP),
    remove_islands: bool = typer.Option(False, "--remove-islands", help=_REMOVE_ISLANDS_HELP),
    route_backbone: bool = typer.Option(False, "--route-backbone", help=_ROUTE_BACKBONE_HELP),
    corridor_centering: bool = typer.Option(False, "--corridor-centering", help=_CORRIDOR_CENTERING_HELP),
    workers: int = typer.Option(0, min=0, help="Worker processes; 0 uses CPU count minus one, 1 runs sequentially."),
    ctf: bool = typer.Option(False, "--ctf", help=_CTF_HELP),
) -> None:
    """Generate waypoint files for every .bsp in a directory.

    Existing files (e.g. hand-made .bot files shipped with KTX) are kept unless
    --overwrite is given.
    """
    settings = _settings(
        grid, link_distance, max_fall, fmt, rocket_jumps, center_markers=center_markers, sparse_paths=sparse_paths,
        remove_islands=remove_islands,
        route_backbone=route_backbone,
        corridor_centering=corridor_centering,
        ctf=ctf,
    )
    report: dict[str, object] = {}
    jobs: list[tuple[Path, Path]] = []
    for bsp_file in sorted(maps_dir.glob("*.bsp")):
        map_name = bsp_file.stem.lower()
        target = out_dir / default_output_name(map_name, fmt)
        if map_name in report:
            raise typer.BadParameter(f"Multiple BSP files share the output name {target.name}", param_hint="maps_dir")
        if target.exists() and not overwrite:
            report[map_name] = "skipped (exists)"
            continue
        report[map_name] = "pending"
        jobs.append((bsp_file, target))

    worker_count = workers or max(1, (os.cpu_count() or 1) - 1)
    if sys.platform == "win32":
        worker_count = min(worker_count, 61)
    worker_count = min(worker_count, len(jobs))
    if worker_count == 1:
        for bsp_file, target in jobs:
            map_name = bsp_file.stem.lower()
            result = _batch_generate_one(bsp_file, target, settings, fmt)
            report[map_name] = _report_batch_result(map_name, target, result)
    elif worker_count > 1:
        with ProcessPoolExecutor(max_workers=worker_count) as executor:
            futures = {
                executor.submit(_batch_generate_one, bsp_file, target, settings, fmt): (bsp_file.stem.lower(), target)
                for bsp_file, target in jobs
            }
            for future in as_completed(futures):
                map_name, target = futures[future]
                report[map_name] = _report_batch_result(map_name, target, future.result())
    typer.echo(json.dumps(report, indent=2, sort_keys=True))


@app.command("version")
def version() -> None:
    """Print the tool version."""
    typer.echo("qw-waypoint-gen 1.1.0")


if __name__ == "__main__":
    app()
