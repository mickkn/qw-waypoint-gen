"""
:File:      generator.py

:Details:   Top-level waypoint generation pipeline: BSP -> markers -> paths ->
            zones -> goals, ready for the KTX .bot or Frogbot QC exporter.

:Date:      2026-11-07
:Author:    Mick K
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from qw_waypoint_gen.heatmap.preferences import load_heatmap, load_rocket_candidates
from qw_waypoint_gen.nav.ctf import build_ctf_markers, missing_flags
from qw_waypoint_gen.nav.demo_rocket_jumps import add_demo_rocket_jumps
from qw_waypoint_gen.nav.goals import assign_goals
from qw_waypoint_gen.nav.islands import remove_custom_islands
from qw_waypoint_gen.nav.jump_pads import build_jump_pads
from qw_waypoint_gen.nav.lifts import build_lifts
from qw_waypoint_gen.nav.markers import (
    KTX_MAX_MARKERS,
    Marker,
    build_custom_markers,
    build_entity_markers,
    static_solid_models,
)
from qw_waypoint_gen.nav.paths import build_paths
from qw_waypoint_gen.nav.rocket_jumps import add_rocket_jumps
from qw_waypoint_gen.nav.rocket_shortcuts import add_rocket_shortcuts
from qw_waypoint_gen.nav.zones import assign_zones
from qw_waypoint_gen.parsers.bsp_parser import QuakeBsp
from qw_waypoint_gen.parsers.entity_parser import find_ent_file
from qw_waypoint_gen.sim.flight import FlightSimulator
from qw_waypoint_gen.sim.hull_trace import HULL_POINT, CompositeTracer, HullTracer
from qw_waypoint_gen.sim.movement import SAFE_FALL_HEIGHT, MovementSimulator
from qw_waypoint_gen.sim.rocket_jump import RocketJumpSimulator

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class GenerationSettings:
    """Tunable knobs for waypoint generation.

    Attributes:
        grid: Floor sampling grid spacing in map units.
        link_distance: Maximum straight-line path link distance.
        max_fall_height: Falls beyond this are not linked.
        max_markers: Total marker cap (KTX 300, Frogbot QuakeC 350).
        rocket_jumps: Add rocket jumps to items that cannot be reached on foot,
            and shortcuts that save long walks to valuable items.
        heatmap: Optional occupancy report used for local marker placement.
        demo_rocket_jumps: Optional demo report whose inferred jumps are simulated.
        center_markers: Experimentally center custom markers in constrained walkable space.
        sparse_paths: Experimentally remove redundant ordinary walking links.
        remove_islands: Remove disconnected custom-only islands after adding special paths.
        route_backbone: Experimentally simplify the generated waypoint graph.
        corridor_centering: Experimentally center custom markers between corridor walls.
        ctf: Prefer the ctf/ .ent override and add markers at flags and team spawns.
    """

    grid: float = 128.0
    link_distance: float = 400.0
    max_fall_height: float = SAFE_FALL_HEIGHT
    max_markers: int = KTX_MAX_MARKERS
    rocket_jumps: bool = False
    heatmap: Path | None = None
    demo_rocket_jumps: Path | None = None
    center_markers: bool = False
    sparse_paths: bool = False
    remove_islands: bool = False
    route_backbone: bool = False
    corridor_centering: bool = False
    ctf: bool = False


@dataclass
class GenerationResult:
    """Output of one generation run.

    Attributes:
        map_name: Lowercase BSP stem.
        markers: Final markers in index order.
        zone_count: Number of zones created.
        goal_count: Number of goal slots used.
        heatmap_fallback: True if guided placement reduced graph reachability.
        demo_rocket_jumps_added: Number of simulated demo-inferred paths added.
        centering_fallback: True if centering was reverted after losing reachability.
        island_markers_removed: Number of custom markers removed as disconnected islands.
        ctf_markers: Number of markers added for flags and team spawns.
        entity_file: .ent override used instead of the BSP entities.
        missing_flags: Flag classnames a CTF map lacks.
    """

    map_name: str
    markers: list[Marker]
    zone_count: int
    goal_count: int
    heatmap_fallback: bool = False
    demo_rocket_jumps_added: int = 0
    centering_fallback: bool = False
    island_markers_removed: int = 0
    ctf_markers: int = 0
    entity_file: Path | None = None
    missing_flags: tuple[str, ...] = ()


def _reachability(markers: list[Marker], original_indices: dict[int, int]) -> dict[int, set[int]]:
    """Map original marker indices to all reachable original indices."""
    by_index = {marker.index: marker for marker in markers}
    result: dict[int, set[int]] = {}
    for marker in markers:
        visited: set[int] = set()
        pending = [marker.index]
        while pending:
            index = pending.pop()
            if index in visited:
                continue
            visited.add(index)
            pending.extend(by_index[index].paths)
        result[original_indices[id(marker)]] = {original_indices[id(by_index[index])] for index in visited}
    return result


def _preserves_reachability(before: dict[int, set[int]], after: dict[int, set[int]]) -> bool:
    """Keep every baseline marker and every route reachable in the baseline."""
    return all(index in after and reachable <= after[index] for index, reachable in before.items())


def generate_waypoints(
    bsp_path: str | Path,
    settings: GenerationSettings | None = None,
    progress: Callable[[str], None] | None = None,
    detail_progress: Callable[[str, int, int], None] | None = None,
) -> GenerationResult:
    """Generate a full bot waypoint graph from a compiled BSP.

    Args:
        bsp_path: Path to the Quake BSP29 file.
        settings: Optional generation settings; defaults are sensible for
            standard deathmatch maps.
        progress: Optional callback receiving human-readable generation phases.
        detail_progress: Optional callback receiving a phase and completed/total work units.

    Returns:
        GenerationResult: Markers with paths, zones, and goals assigned.
    """
    if settings is None:
        settings = GenerationSettings()

    def stage(message: str) -> None:
        if progress is not None:
            progress(message)

    def path_progress(context: str) -> Callable[[str, int, int], None] | None:
        if detail_progress is None:
            return None

        def report(message: str, done: int, total: int) -> None:
            assert detail_progress is not None
            detail_progress(f"{context}: {message}", done, total)

        return report

    bsp_path = Path(bsp_path)
    stage("Loading map geometry")
    _LOG.info("Loading BSP map=%r", bsp_path.name)
    heatmap = load_heatmap(settings.heatmap, bsp_path.stem) if settings.heatmap is not None else None
    demo_jumps = (
        load_rocket_candidates(settings.demo_rocket_jumps, bsp_path.stem)
        if settings.demo_rocket_jumps is not None else []
    )
    entity_file = find_ent_file(bsp_path, settings.ctf)
    if entity_file is not None:
        stage(f"Using entity file {entity_file.name}")
        _LOG.info("Using entity override map=%r file=%r", bsp_path.name, str(entity_file))
    bsp = QuakeBsp.load(bsp_path, entity_file)
    player_tracer = CompositeTracer.for_player(bsp, static_solid_models(bsp))
    point_tracer = HullTracer.for_world_hull(bsp, HULL_POINT)
    sim = MovementSimulator(
        player_tracer=player_tracer,
        point_tracer=point_tracer,
        max_fall_height=settings.max_fall_height,
    )

    flight = FlightSimulator(player_tracer, sim)

    stage("Placing markers")
    _LOG.info("Placing entity and custom markers map=%r", bsp_path.name)
    entity_markers = build_entity_markers(bsp, sim)
    pads = build_jump_pads(bsp, entity_markers, sim)
    fixed_markers = entity_markers + [marker for pad in pads for marker in (pad.ground, pad.air)]
    ctf_markers = build_ctf_markers(bsp, sim, fixed_markers) if settings.ctf else []
    fixed_markers = fixed_markers + ctf_markers
    custom_markers = build_custom_markers(
        bsp, sim, fixed_markers, grid=settings.grid, max_total=settings.max_markers, heatmap=heatmap,
        center_markers=settings.center_markers,
        corridor_centering=settings.corridor_centering,
    )
    lifts = build_lifts(bsp, entity_markers)
    candidates = fixed_markers + custom_markers
    _LOG.info(
        "Markers placed map=%r entities=%d custom=%d jump_pads=%d lifts=%d",
        bsp_path.name, len(entity_markers), len(candidates) - len(entity_markers), len(pads), len(lifts),
    )
    original_indices = {id(marker): marker.index for marker in candidates}
    baseline: list[Marker] | None = None
    baseline_indices: dict[int, int] = {}
    guided_seed = None
    baseline_custom: list[Marker] = []
    if any(marker.heatmap_adjusted or marker.centered for marker in custom_markers):
        stage("Building baseline paths for placement comparison")
        _LOG.info("Building baseline paths for placement comparison map=%r", bsp_path.name)
        baseline_custom = build_custom_markers(
            bsp, sim, fixed_markers, grid=settings.grid, max_total=settings.max_markers
        )
        guided_seed = deepcopy((fixed_markers, custom_markers, lifts, pads))
        base_fixed, base_custom, base_lifts, base_pads = deepcopy((fixed_markers, baseline_custom, lifts, pads))
        base_candidates = base_fixed + base_custom
        baseline_indices = {id(marker): marker.index for marker in base_candidates}
        baseline = build_paths(
            base_candidates, sim, link_distance=settings.link_distance, lifts=base_lifts, pads=base_pads, flight=flight,
            sparse_paths=settings.sparse_paths,
            route_backbone=settings.route_backbone,
            progress=path_progress("Baseline"),
            stage=lambda message: stage(f"Baseline: {message}"),
        )
    stage("Building and validating paths")
    _LOG.info("Building and validating paths map=%r", bsp_path.name)
    markers = build_paths(
        candidates,
        sim,
        link_distance=settings.link_distance,
        lifts=lifts,
        pads=pads,
        flight=flight,
        sparse_paths=settings.sparse_paths,
        route_backbone=settings.route_backbone,
        progress=path_progress("Main route"),
        stage=lambda message: stage(f"Main route: {message}"),
    )
    heatmap_fallback = False
    centering_fallback = False
    if baseline is not None:
        stage("Comparing route reachability")
        before = _reachability(baseline, baseline_indices)
        after = _reachability(markers, original_indices)
        if not _preserves_reachability(before, after):
            stage("Retrying marker placement to preserve reachability")
            _LOG.info("Placement reduced reachability; retrying with fewer adjustments map=%r", bsp_path.name)
            markers = baseline
            heatmap_fallback = any(marker.heatmap_adjusted for marker in custom_markers)
            centering_fallback = any(marker.centered for marker in custom_markers)
            assert guided_seed is not None
            changed = [marker.index for marker in guided_seed[1] if marker.heatmap_adjusted or marker.centered]
            unchanged = {marker.index: marker for marker in baseline_custom}
            count = len(changed) // 2
            while count:
                retry_fixed, retry_custom, retry_lifts, retry_pads = deepcopy(guided_seed)
                selected = set(changed[:count])
                for marker in retry_custom:
                    if (marker.heatmap_adjusted or marker.centered) and marker.index not in selected:
                        previous = unchanged[marker.index]
                        marker.info_pos = previous.info_pos
                        marker.nav_pos = previous.nav_pos
                        marker.in_liquid = previous.in_liquid
                        marker.contents = previous.contents
                        marker.heatmap_adjusted = False
                        marker.centered = False
                retry = retry_fixed + retry_custom
                retry_indices = {id(marker): marker.index for marker in retry}
                trial = build_paths(
                    retry, sim, link_distance=settings.link_distance, lifts=retry_lifts,
                    pads=retry_pads, flight=flight, sparse_paths=settings.sparse_paths,
                    route_backbone=settings.route_backbone,
                    progress=path_progress(f"Retry with {count} adjusted markers"),
                    stage=lambda message: stage(f"Retry: {message}"),
                )
                stage("Comparing retry reachability")
                if _preserves_reachability(before, _reachability(trial, retry_indices)):
                    markers = trial
                    heatmap_fallback = False
                    centering_fallback = any(marker.centered and marker.index not in selected for marker in guided_seed[1])
                    break
                count //= 2
    demo_added = 0
    if settings.rocket_jumps or demo_jumps:
        stage("Simulating rocket jumps")
        _LOG.info("Simulating rocket jumps map=%r", bsp_path.name)
        rockets = RocketJumpSimulator(point_tracer, flight)
        demo_added = add_demo_rocket_jumps(markers, demo_jumps, sim, rockets)
    if settings.rocket_jumps:
        add_rocket_jumps(markers, sim, rockets)
        add_rocket_shortcuts(markers, sim, rockets)
    island_markers_removed = 0
    if settings.remove_islands:
        stage("Removing disconnected marker islands")
        markers, island_markers_removed = remove_custom_islands(markers)
        _LOG.info("Removed %d custom island markers map=%r", island_markers_removed, bsp_path.name)
    stage("Assigning zones and goals")
    _LOG.info("Assigning zones and goals map=%r", bsp_path.name)
    zone_count = assign_zones(markers)
    goal_count = assign_goals(markers)
    return GenerationResult(
        map_name=bsp_path.stem.lower(),
        markers=markers,
        zone_count=zone_count,
        goal_count=goal_count,
        heatmap_fallback=heatmap_fallback,
        demo_rocket_jumps_added=demo_added,
        centering_fallback=centering_fallback,
        island_markers_removed=island_markers_removed,
        ctf_markers=len(ctf_markers),
        entity_file=entity_file,
        missing_flags=tuple(missing_flags(bsp)) if settings.ctf else (),
    )
