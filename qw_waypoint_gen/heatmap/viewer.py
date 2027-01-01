"""Self-contained BSP and demo occupancy viewer."""

from __future__ import annotations

import base64
import html
import json
from importlib.resources import files
from typing import Any


def render_heatmap(
    report: dict[str, Any], surfaces: list[dict[str, Any]], *, embedded: bool = False
) -> str:
    """Render portable 2D and 3D views with a selectable height range."""
    icons = {
        icon.name.removesuffix(".png"): "data:image/png;base64," + base64.b64encode(icon.read_bytes()).decode("ascii")
        for icon in files("qw_waypoint_gen.heatmap").joinpath("icons").iterdir()
        if icon.name.endswith(".png")
    } if report.get("waypoints") else {}
    data = json.dumps(
        {"report": report, "surfaces": surfaces, "icons": icons}, separators=(",", ":"), allow_nan=False
    )
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    assets = files("qw_waypoint_gen.heatmap").joinpath("vendor")
    library = assets.joinpath("three.min.js").read_text(encoding="utf-8")
    license_text = assets.joinpath("THREE-LICENSE.txt").read_text(encoding="utf-8")
    viewer = assets.joinpath("heatmap-3d.js").read_text(encoding="utf-8")
    editor = assets.joinpath("waypoint-editor.js").read_text(encoding="utf-8")
    return (_PAGE.replace("__LICENSE__", license_text).replace("__THREE__", library).replace("__VIEWER__", viewer)
            .replace("__EDITOR__", editor)
            .replace("__TITLE__", html.escape(str(report["map"]))).replace("__DATA__", data)
            .replace("__BODY_CLASS__", " ".join(
                name for name, enabled in (("waypoint-only", report.get("waypoint_only")), ("embedded", embedded))
                if enabled
            ))
            .replace("__VIEW_TITLE__", "waypoints" if report.get("waypoint_only") else "player occupancy"))


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ - __VIEW_TITLE__</title>
<style>
:root {
  color-scheme: dark;
  --background: #15130f;
  --panel: #29231e;
  --panel-raised: #362d25;
  --border: #504337;
  --text: #eee2d0;
  --muted: #c1ad94;
  --accent: #d3a869;
}
* { box-sizing: border-box; }
body {
  display: grid; grid-template-rows: auto minmax(360px, 1fr); min-height: 100vh; height: 100vh;
  margin: 0; background: var(--background); color: var(--text);
  font: 13px/1.4 "Segoe UI", system-ui, sans-serif;
}
header {
  padding: 10px 16px; background: linear-gradient(145deg, #302820, #211b17);
  border-bottom: 1px solid var(--border);
}
h1 { margin: 0 0 6px; font-size: 15px; font-weight: 700; letter-spacing: .01em; }
.embedded .viewer-title { display: none; }
p { margin: 6px 0; color: var(--muted); }
.controls { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.viewer-controls { padding: 7px; border: 1px solid #504337; border-radius: 6px; background: #201b17; }
.view-options[open] > summary { margin-bottom: 6px; }
label { display: inline-flex; gap: 6px; align-items: center; color: #e2d3bd; font-size: 12px; }
.viewer-controls label { padding: 4px 6px; border-radius: 4px; background: #302820; }
button, input, select { font: inherit; }
button, input:not([type="checkbox"]), select {
  min-height: 30px; border: 1px solid #5b4b3b; border-radius: 4px;
  background: #171410; color: var(--text);
}
button { padding: 5px 9px; background: #49392b; cursor: pointer; font-weight: 600; }
button:hover:not(:disabled) { background: #604b36; border-color: #a3835a; }
button:active:not(:disabled) { background: #35281e; }
button[aria-pressed="true"] { color: #20160c; background: var(--accent); border-color: var(--accent); }
button:disabled, input:disabled, select:disabled { opacity: .48; cursor: not-allowed; }
button:focus-visible, input:focus-visible, select:focus-visible, summary:focus-visible {
  outline: 2px solid var(--accent); outline-offset: 2px;
}
input:not([type="checkbox"]), select { padding: 4px 7px; }
input[type="number"] { width: 80px; }
input[type="checkbox"] { width: 14px; height: 14px; margin: 0; accent-color: var(--accent); }
.workspace { display: flex; position: relative; min-height: 360px; }
.map-viewport { flex: 1; min-width: 0; min-height: 0; }
canvas { display: block; width: 100%; height: 100%; }
canvas[hidden], [hidden] { display: none !important; }
#detail { min-height: 1.4em; color: #d3c3ae; font-size: 12px; }
#waypoint-summary, #route-summary { font-size: 12px; }
.waypoint-only .demo-only { display: none; }
details { color: var(--muted); }
summary { cursor: pointer; color: #eee2d0; font-weight: 600; }
.view-options > details.demo-only { margin-top: 6px; }
#editor {
  flex: 0 0 130px; align-self: stretch; overflow-y: auto;
  border-right: 1px solid var(--border); background: var(--panel);
}
#editor[open] { flex-basis: 320px; }
#editor > summary { position: sticky; top: 0; z-index: 1; padding: 10px 12px; color: var(--text); background: var(--panel); }
#editor[open] > summary { border-bottom: 1px solid var(--border); }
.editor-content { padding: 6px 10px 12px; }
.editor-intro { font-size: 11px; line-height: 1.4; }
.editor-section { margin-top: 8px; padding: 9px; border: 1px solid #504337; border-radius: 6px; background: #201b17; }
.editor-section h2 { margin: 0 0 7px; color: #d6ba90; font-size: 10px; letter-spacing: .1em; text-transform: uppercase; }
.editor-help { margin: 0 0 7px; font-size: 11px; }
.editor-help summary { color: #d0bea5; font-weight: 500; }
.editor-help p { margin: 5px 0; }
#editor .controls { gap: 6px; }
#editor input[type="number"] { width: 70px; }
#editor input[type="text"] { width: 76px; }
#editor .info-button {
  min-width: 24px; min-height: 24px; padding: 0; border-radius: 50%;
  color: var(--accent); font-size: 13px;
}
.flag-help { margin-top: 10px; padding: 10px; border: 1px solid var(--border); border-radius: 6px; background: var(--panel-raised); }
.flag-help p, .flag-help ul { margin: 0 0 8px; font-size: 12px; }
.flag-help ul { padding-left: 18px; }
.flag-help p:last-child { margin-bottom: 0; }
#editor-export { color: #20160c; background: var(--accent); border-color: var(--accent); }
#editor-export:hover:not(:disabled) { background: #e6c18b; }
#editor-delete, #editor-unlink { color: #ffc2bf; }
#editor-status {
  position: sticky; bottom: 0; margin-bottom: 0; padding: 8px; border-radius: 6px;
  color: #ffcd7a; background: var(--panel-raised); white-space: pre-wrap;
}
#editor-status:empty { display: none; }
@media (max-width: 700px) {
  #editor { position: absolute; top: 0; left: 0; z-index: 2; max-height: 100%; box-shadow: 0 4px 16px #0008; }
  #editor[open] { width: min(320px, 85%); }
}
@media (max-width: 600px) {
  body { grid-template-rows: auto minmax(320px, 1fr); }
  header { padding: 10px 12px; }
  .viewer-controls { gap: 6px; }
  .editor-content { padding: 4px 10px 10px; }
  .workspace { min-height: 320px; }
}
</style>
</head>
<body class="__BODY_CLASS__">
<header>
<details class="view-options" id="view-options" open>
<summary>View controls</summary>
<h1 class="viewer-title">__TITLE__ - __VIEW_TITLE__</h1>
<p class="demo-only">Alive-player time, not necessarily journeys. Brighter means more time; airborne positions are included.</p>
<div class="controls viewer-controls">
<button id="mode3d" type="button" aria-pressed="true" title="Switch to the interactive 3D map view.">3D view</button>
<button id="mode2d" type="button" aria-pressed="false" title="Switch to the top-down map view.">Top-down view</button>
<button id="reset3d" type="button" title="Reset the 3D camera to its initial position.">Reset camera</button>
<label id="geometry-control" title="Show or hide the map geometry in the 3D view."><input id="show-geometry" type="checkbox" checked> Map geometry</label>
<label class="demo-only" title="Show or hide the player occupancy heatmap."><input id="show-heat" type="checkbox" checked> Occupancy</label>
<label class="demo-only" title="Show or hide player movement routes from the demos."><input id="show-routes" type="checkbox" checked> Player routes</label>
<label class="demo-only" title="Show or hide direction arrows on player routes."><input id="route-arrows" type="checkbox" checked> Direction arrows</label>
<label class="demo-only">Route colors <select id="route-color"><option value="player">Player</option>
<option value="vertical">Up / down</option></select></label>
<label class="demo-only">Demo <select id="route-demo"><option value="">All demos</option></select></label>
<label class="demo-only">Player <select id="route-player"><option value="">All players</option></select></label>
<label class="demo-only">From (s) <input id="route-from" type="number" min="0" step="0.1"></label>
<label class="demo-only">To (s) <input id="route-to" type="number" min="0" step="0.1"></label>
<label class="demo-only" title="Show or hide inferred jump paths and their start and landing points."><input id="show-jumps" type="checkbox" checked> Inferred jumps: orange path, green start, red landing</label>
<label id="waypoint-control" hidden title="Show or hide waypoint markers."><input id="show-waypoints" type="checkbox" checked> Waypoints</label>
<label id="waypoint-icon-control" hidden title="Show entity markers as item icons instead of yellow dots."><input id="show-icons" type="checkbox" checked> Entity icons</label>
<label id="waypoint-path-control" hidden title="Show or hide connections between waypoint markers."><input id="show-waypoint-paths" type="checkbox" checked> Waypoint paths</label>
<label id="waypoint-selection-control" hidden title="Show only paths leaving the selected marker."><input id="selected-paths" type="checkbox"> Selected marker paths only</label>
<label>Min Z <input id="minz" type="number" step="16"></label>
<label>Max Z <input id="maxz" type="number" step="16"></label>
<span class="demo-only">Low <span style="color:#36a9ff">&#9632;</span>
<span style="color:#ffdc38">&#9632;</span> <span style="color:#ff4e21">&#9632;</span> High</span>
</div>
<p id="detail">3D: drag to orbit, right-drag to pan, scroll to zoom, click a point for details.</p>
<p id="waypoint-summary" hidden></p>
<p class="demo-only" id="route-summary"></p>
<details class="demo-only"><summary>Player route colors</summary><div id="route-legend"></div></details>
<details class="demo-only"><summary id="jump-summary"></summary><p id="jump-status"></p><ul id="jump-list"></ul></details>
<details class="demo-only"><summary id="damage-summary">Self-damage</summary><p id="damage-status"></p><ul id="damage-list"></ul></details>
</details>
</header>
<main class="workspace">
<details id="editor" hidden>
<summary>Waypoint editor</summary>
<div class="editor-content">
<p class="editor-intro">Changes stay in this page until exported. Coordinates are player origins. Changes are not collision-tested.</p>
<section class="editor-section">
<h2>Actions</h2>
<details class="editor-help"><summary>Using marker actions</summary>
<p class="editor-intro">Select a marker in either view. To add one by coordinates without moving the selection,
first choose New marker coordinates; or place it on a visible 3D floor.
Only custom markers can be moved or deleted; deleting one also removes incoming paths.</p>
<p class="editor-intro">In the 3D view, drag a custom marker to move it in X/Y. Hold <strong>Alt</strong> to move it
up or down. It stops where a standing player would collide with the map, stepping up and down stairs; hold <strong>Ctrl</strong> to move it freely.</p>
</details>
<div class="controls">
<button id="editor-new" type="button" title="Deselect the current marker before entering coordinates for a new one.">New marker coordinates</button>
<button id="editor-add" type="button" title="Add a custom marker at the entered X, Y and Z coordinates.">Add marker at coordinates</button>
<button id="editor-pick" type="button" title="Toggle floor placement, then click a visible 3D floor to add a marker.">Place on 3D floor</button>
<button id="editor-delete" type="button" title="Delete the selected custom marker and its incoming paths.">Delete selected</button>
<button id="editor-undo" type="button" title="Undo the most recent marker or path edit.">Undo</button>
<button id="editor-validate" type="button" title="Check route structure and limits; movement and collision are not tested.">Check route</button>
<button id="editor-export" type="button" title="Download the edited route in its current waypoint format.">Export route</button>
</div>
</section>
<section class="editor-section">
<h2>Selected marker</h2>
<details class="editor-help"><summary>Editing marker settings</summary>
<p class="editor-intro">Click a marker or enter its number. A custom marker moves when you finish editing a coordinate.
Change its zone, goal or marker flags and use Apply marker settings.</p>
</details>
<div class="controls">
<label>Marker # <input id="editor-select-index" type="number" min="1" step="1"></label>
<button id="editor-select" type="button" title="Select the marker with the entered number.">Select marker</button>
<label>X <input id="editor-x" type="number" step="1"></label>
<label>Y <input id="editor-y" type="number" step="1"></label>
<label>Z <input id="editor-z" type="number" step="1"></label>
<label>Zone <input id="editor-zone" type="number" min="0" max="24" step="1"></label>
<label>Goal <input id="editor-goal" type="number" min="0" max="24" step="1"></label>
<label>Marker flags <input id="editor-flags" type="text" size="7"></label>
<button id="editor-apply" type="button" title="Save the entered zone, goal and marker flags for the selected marker.">Apply marker settings</button>
</div>
</section>
<section class="editor-section">
<h2>Outgoing path</h2>
<details class="editor-help"><summary>Connecting markers</summary>
<p class="editor-intro">Select the source, then <strong>Shift-click</strong> a marker in either view to choose the
destination, or enter its marker number. Click Add/update path to save the one-way connection from source
to destination, or Remove path to delete it. Shift-click loads existing path flags or clears them for a new path;
when entering a number manually, check the flags yourself. Paths are not movement-tested.</p>
</details>
<div class="controls">
<label>Destination # <input id="editor-destination" type="number" min="1" step="1"></label>
<label>Path flags <input id="editor-path-flags" type="text" size="7"></label>
<button id="editor-path-help-toggle" class="info-button" type="button" aria-label="Show path flag help"
  aria-expanded="false" aria-controls="editor-path-help" title="Show or hide explanations of path flags.">i</button>
<button id="editor-link" type="button" title="Add or update a one-way path from the selected marker to the destination.">Add/update path</button>
<button id="editor-unlink" type="button" title="Remove the one-way path from the selected marker to the destination.">Remove path</button>
</div>
<div id="editor-path-help" class="flag-help" hidden>
<p>Leave empty for no flags, or combine these lowercase letters:</p>
<ul>
<li><strong>w</strong> &mdash; water jump</li>
<li><strong>6</strong> &mdash; DM6 door</li>
<li><strong>r</strong> &mdash; rocket jump</li>
<li><strong>j</strong> &mdash; jump ledge</li>
<li><strong>v</strong> &mdash; vertical platform</li>
<li><strong>a</strong> &mdash; angle hint</li>
</ul>
<p>Rocket jumps and angle hints may need extra path metadata. The editor cannot configure it;
removing a flag can remove its existing metadata. Flags alone do not ensure a usable route.</p>
</div>
</section>
<p id="editor-status" role="status"></p>
</div>
</details>
<div class="map-viewport" id="map-viewport">
<canvas id="view3d"></canvas>
<canvas id="map" hidden></canvas>
</div>
</main>
<!-- __LICENSE__ -->
<script>__THREE__</script>
<script>
"use strict";
const data = __DATA__;
const cells = data.report.cells, surfaces = data.surfaces, size = data.report.cell_size;
const waypointData = data.report.waypoints || null;
const waypoints = waypointData ? waypointData.markers : [];
const waypointByIndex = new Map(waypoints.map(m => [m.index, m]));
const showWaypoints = document.getElementById("show-waypoints");
const showWaypointPaths = document.getElementById("show-waypoint-paths");
const selectedPaths = document.getElementById("selected-paths");
const showIcons = document.getElementById("show-icons");
let selectedWaypoint = null;
let waypointChanged = () => {};
let waypointSelected = () => {};
let waypointDestinationSelected = () => {};
let waypointPlacement = () => false;
let waypointPlacementActive = false;
let waypointMove = () => {};
let resize3d = () => {};
// Entity markers with an icon for their classname are drawn with it instead of a dot.
const waypointIcons = new Map(Object.entries(data.icons || {}).map(([classname, source]) => {
  const image = new Image();
  image.src = source;
  return [classname, image];
}));
for (const id of ["waypoint-control", "waypoint-icon-control", "waypoint-path-control", "waypoint-selection-control", "waypoint-summary"]) {
  document.getElementById(id).hidden = !waypointData;
}
if (waypointData) {
  document.getElementById("waypoint-summary").textContent =
    `${waypointData.file}: ${waypoints.length} markers. Cyan: custom; item icons or yellow: entity; red: selected. ` +
    "Arrows show path direction; orange indicates flagged paths. Click a marker for details." +
    (data.report.generation_summary && data.report.generation_summary.island_markers_removed !== undefined
      ? ` Removed ${data.report.generation_summary.island_markers_removed} custom island markers.` : "") +
    (data.report.generation_summary && data.report.generation_summary.centered_markers !== undefined
      ? ` Centered ${data.report.generation_summary.centered_markers} markers` +
        (data.report.generation_summary.centering_fallback ? " (some moves reverted)." : ".") : "") +
    (data.report.generation_summary && data.report.generation_summary.entity_file
      ? ` Entities from ${data.report.generation_summary.entity_file}.` : "") +
    (data.report.generation_summary && data.report.generation_summary.ctf_markers !== undefined
      ? ` Added ${data.report.generation_summary.ctf_markers} CTF markers.` +
        (data.report.generation_summary.missing_flags.length
          ? ` WARNING: missing ${data.report.generation_summary.missing_flags.join(", ")}.` : "") : "") +
    (waypointData.ignored_commands.length ? ` Unsupported commands: ${waypointData.ignored_commands.join(", ")}.` : "");
}
// Item size variants (spawnflags 1 and 2: large ammo, rotten and mega health) have their own icons.
function iconKey(marker) {
  if (!showIcons.checked) return null;
  const variant = `${marker.classname}_${(marker.spawnflags || 0) & 3}`;
  return waypointIcons.has(variant) ? variant : marker.classname;
}
function waypointVisible(marker) {
  return marker.position[2] >= Number(minInput.value) && marker.position[2] <= Number(maxInput.value);
}
function waypointEdges() {
  if (!showWaypoints.checked || !showWaypointPaths.checked) return [];
  return waypoints.flatMap(marker => marker.paths
    .filter(path => !selectedPaths.checked || marker.index === selectedWaypoint)
    .map(path => ({source: marker, target: waypointByIndex.get(path.to), flags: path.flags}))
    .filter(edge => edge.target && waypointVisible(edge.source) && waypointVisible(edge.target)));
}
function waypointDetail(marker) {
  return `Marker ${marker.index} (${marker.classname}${marker.position_estimated ? ", estimated position" : ""}) ` +
    `at (${marker.position.map(v => v.toFixed(1)).join(", ")}); zone ${marker.zone}; goal ${marker.goal}; ` +
    `flags ${marker.flags || "none"}` +
    (marker.view_offset === undefined ? "" : `; view offset ${marker.view_offset}`) + "; paths " +
    (marker.paths.map(p => `${p.to}${p.flags ? ` [${p.flags}]` : ""}` +
      (p.angle_hint === undefined ? "" : ` angle ${p.angle_hint}`) +
      (p.rocket_jump ? ` rocket ${p.rocket_jump.join("/")}` : "")).join(", ") || "none");
}
function clearWaypointSelection() {
  if (selectedWaypoint === null) return;
  selectedWaypoint = null;
  detail.textContent = "No marker selected.";
  waypointSelected();
}
function chooseWaypoint(marker, shiftKey) {
  if (shiftKey) {
    waypointDestinationSelected(marker);
  } else {
    selectedWaypoint = marker.index;
    detail.textContent = waypointDetail(marker);
    waypointSelected();
  }
}
const jumps = data.report.rocket_jump_candidates || [];
const floors = surfaces.filter(s => s.floor);
const canvas = document.getElementById("map"), ctx = canvas.getContext("2d");
const minInput = document.getElementById("minz"), maxInput = document.getElementById("maxz");
const detail = document.getElementById("detail");
const showJumps = document.getElementById("show-jumps");
const showHeat = document.getElementById("show-heat");
const showRoutes = document.getElementById("show-routes");
const routeArrows = document.getElementById("route-arrows"), routeColor = document.getElementById("route-color");
const verticalColors = {up: "#4bf08c", down: "#ff6060", level: "#65c8ff"};
const routeDemo = document.getElementById("route-demo"), routePlayer = document.getElementById("route-player");
const routeFrom = document.getElementById("route-from"), routeTo = document.getElementById("route-to");
const routes = data.report.player_routes || [];
const routePlayers = [...new Map(routes.map(r => [r.player_id, r])).values()];
const routeColors = new Map(routePlayers.map((r, i) => [r.player_id, `hsl(${(i*137.508+90)%360}, 85%, 65%)`]));
for (const [index, demo] of (data.report.demos || []).entries()) {
  routeDemo.add(new Option(demo.file, String(index)));
}
function updatePlayerOptions() {
  const selected = routePlayer.value;
  routePlayer.length = 1;
  for (const route of routePlayers) {
    if (routeDemo.value !== "" && String(route.demo_index) !== routeDemo.value) continue;
    routePlayer.add(new Option(`${route.player} (${route.demo})`, route.player_id));
  }
  if ([...routePlayer.options].some(o => o.value === selected)) routePlayer.value = selected;
}
updatePlayerOptions();
routeFrom.value = routes.reduce((n, r) => Math.min(n, r.start_ms/1000), Infinity);
routeTo.value = routes.reduce((n, r) => Math.max(n, r.end_ms/1000), 0);
if (!routes.length) {
  routeFrom.value = 0;
  for (const control of [showRoutes, routeArrows, routeColor, routeDemo, routePlayer, routeFrom, routeTo]) {
    control.disabled = true;
  }
}
function selectedRoutes() {
  return routes.filter(r => (routeDemo.value === "" || String(r.demo_index) === routeDemo.value) &&
    (routePlayer.value === "" || r.player_id === routePlayer.value));
}
function routeFilterError() {
  if ([routeFrom, routeTo, minInput, maxInput].some(input =>
    input.value === "" || !Number.isFinite(Number(input.value)))) return "Enter finite time and Z bounds.";
  if (Number(routeFrom.value) > Number(routeTo.value)) return "From must not exceed To.";
  if (Number(minInput.value) > Number(maxInput.value)) return "Min Z must not exceed Max Z.";
  return "";
}
function edgeColor(route, a, b) {
  return routeColor.value === "vertical" ?
    verticalColors[b[3] > a[3] ? "up" : b[3] < a[3] ? "down" : "level"] : routeColors.get(route.player_id);
}
// Clip each recorded edge, rather than joining samples across excluded times or heights.
function routeEdges(route) {
  const from = Number(routeFrom.value)*1000, to = Number(routeTo.value)*1000;
  const low = Number(minInput.value), high = Number(maxInput.value);
  if (routeFilterError()) return [];
  const edges = [];
  for (let i = 1; i < route.trajectory.length; i++) {
    const a = route.trajectory[i-1], b = route.trajectory[i];
    let first = 0, last = 1;
    for (const [axis, min, max] of [[0, from, to], [3, low, high]]) {
      const delta = b[axis]-a[axis];
      if (delta === 0) {
        if (a[axis] < min || a[axis] > max) { last = -1; break; }
      } else {
        const u = (min-a[axis])/delta, v = (max-a[axis])/delta;
        first = Math.max(first, Math.min(u, v));
        last = Math.min(last, Math.max(u, v));
      }
    }
    if (first < last) edges.push([a.map((v, j) => v+(b[j]-v)*first), a.map((v, j) => v+(b[j]-v)*last)]);
  }
  return edges;
}
function updateRouteSummary() {
  const visible = showRoutes.checked ? selectedRoutes().filter(r => routeEdges(r).length) : [];
  const legend = document.getElementById("route-legend");
  legend.replaceChildren();
  for (const route of new Map(visible.map(r => [r.player_id, r])).values()) {
    const label = document.createElement("span");
    label.textContent = `${route.player} (${route.demo})`;
    label.style.color = routeColor.value === "vertical" ? "#e4e9ef" : routeColors.get(route.player_id);
    label.style.marginRight = "16px";
    legend.appendChild(label);
  }
  document.getElementById("route-summary").textContent = routes.length ?
    (routeFilterError() || `${visible.length} of ${routes.length} recorded route segments shown.`) +
    (routeColor.value === "vertical" ? " Green: up; red: down; blue: level. " : " Colors identify players. ") +
    "Arrows point forward in match time. Orange inferred jumps use shot/damage evidence, not ascent alone. " +
    "Routes break between lives, across gaps and at implausible speeds. These are not validated bot paths." :
    "No recorded routes in this report. Re-run analyze-demo to include player routes.";
}
document.getElementById("jump-summary").textContent = `${jumps.length} inferred rocket jump(s)`;
document.getElementById("jump-status").textContent = (data.report.demos || [])
  .map(d => `${d.file}: ${d.rocket_jump_detection || "not analyzed"}`).join(" | ");
const jumpList = document.getElementById("jump-list");
let selfDamageCount = 0;
const damageList = document.getElementById("damage-list");
document.getElementById("damage-status").textContent = (data.report.demos || []).map(d => {
  const damage = d.self_damage;
  if (!damage) return `${d.file}: not retained; re-run analyze-demo`;
  for (const event of damage.events) {
    const item = document.createElement("li");
    item.textContent = `${event.attacker} at ${(event.time/1000).toFixed(2)}s: ${event.weapon} self-damage ` +
      `in ${d.file} (${damage.source || "unspecified"})`;
    damageList.appendChild(item);
    selfDamageCount++;
  }
  return `${d.file}: ${damage.status}; source: ${damage.source || "unavailable"}`;
}).join(" | ");
document.getElementById("damage-summary").textContent = `${selfDamageCount} self-damage event(s)`;
for (const jump of jumps) {
  const item = document.createElement("li");
  item.textContent = `${jump.player} at ${(jump.shot_ms/1000).toFixed(2)}s in ${jump.demo}: ` +
    `(${jump.start.map(v => v.toFixed(1)).join(", ")}) to (${jump.end.map(v => v.toFixed(1)).join(", ")})`;
  jumpList.appendChild(item);
}
const bounds = { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity, minZ: Infinity, maxZ: -Infinity };
function extend(x, y, z) {
  bounds.minX = Math.min(bounds.minX,x); bounds.maxX = Math.max(bounds.maxX,x);
  bounds.minY = Math.min(bounds.minY,y); bounds.maxY = Math.max(bounds.maxY,y);
  bounds.minZ = Math.min(bounds.minZ,z); bounds.maxZ = Math.max(bounds.maxZ,z);
}
for (const floor of surfaces) for (const v of floor.vertices) extend(v[0],v[1],v[2]+24);
for (const c of cells) {
  extend(c.index[0]*size,c.index[1]*size,c.position[2]);
  extend((c.index[0]+1)*size,(c.index[1]+1)*size,c.position[2]);
}
for (const route of routes) for (const p of route.trajectory) extend(p[1], p[2], p[3]);
for (const marker of waypoints) extend(...marker.position);
if (!Number.isFinite(bounds.minX)) {
  extend(0, 0, 0); extend(size, size, size);
}
minInput.value = Math.floor(bounds.minZ);
maxInput.value = Math.ceil(bounds.maxZ);
let transform;
function draw() {
  const width = canvas.clientWidth, height = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio; canvas.height = height * ratio;
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.fillStyle = "#141a22"; ctx.fillRect(0, 0, width, height);
  const scale = Math.min((width-40)/Math.max(1,bounds.maxX-bounds.minX),
                         (height-40)/Math.max(1,bounds.maxY-bounds.minY));
  const ox = (width-(bounds.maxX-bounds.minX)*scale)/2;
  const oy = (height-(bounds.maxY-bounds.minY)*scale)/2;
  const px = x => ox+(x-bounds.minX)*scale;
  const py = y => height-oy-(y-bounds.minY)*scale;
  transform = {px, py, scale};
  const low = Number(minInput.value), high = Number(maxInput.value);
  ctx.fillStyle = "#3a4653"; ctx.strokeStyle = "#526171"; ctx.lineWidth = 0.5;
  for (const floor of floors) {
    const z = floor.vertices.reduce((sum,v) => sum+v[2],0)/floor.vertices.length+24;
    if (z < low || z > high) continue;
    ctx.beginPath(); floor.vertices.forEach((v,i) => i ? ctx.lineTo(px(v[0]),py(v[1])) : ctx.moveTo(px(v[0]),py(v[1])));
    ctx.closePath(); ctx.fill(); ctx.stroke();
  }
  const visible = cells.filter(c => c.position[2] >= low && c.position[2] <= high);
  const max = visible.reduce((n,c) => Math.max(n,c.seconds), 1);
  for (const cell of showHeat.checked ? visible : []) {
    const intensity = Math.log1p(cell.seconds)/Math.log1p(max);
    ctx.fillStyle = `hsla(${210-200*intensity}, 100%, 55%, 0.72)`;
    ctx.fillRect(px(cell.index[0]*size), py((cell.index[1]+1)*size), size*scale, size*scale);
  }
  if (showRoutes.checked) {
    ctx.lineWidth = 1.5;
    for (const route of selectedRoutes()) {
      for (const [a, b] of routeEdges(route)) {
        ctx.strokeStyle = edgeColor(route, a, b);
        ctx.beginPath();
        ctx.moveTo(px(a[1]), py(a[2])); ctx.lineTo(px(b[1]), py(b[2]));
        if (routeArrows.checked) {
          const dx = px(b[1])-px(a[1]), dy = py(b[2])-py(a[2]), length = Math.hypot(dx, dy);
          if (length > 2) {
            const ux = dx/length, uy = dy/length, head = Math.min(7, length*0.4);
            const x = (px(a[1])+px(b[1]))/2, y = (py(a[2])+py(b[2]))/2;
            ctx.moveTo(x-ux*head-uy*head*0.5, y-uy*head+ux*head*0.5);
            ctx.lineTo(x, y);
            ctx.lineTo(x-ux*head+uy*head*0.5, y-uy*head-ux*head*0.5);
          } else if (b[3] !== a[3]) {
            // Pure vertical travel has no projected heading in the top-down view.
            ctx.fillStyle = ctx.strokeStyle;
            ctx.fillText(b[3] > a[3] ? "UP" : "DOWN", px(a[1])+3, py(a[2])-3);
          }
        }
        ctx.stroke();
      }
    }
  }
  if (showJumps.checked) {
    ctx.strokeStyle = "#ff9d28"; ctx.lineWidth = 2;
    for (const jump of jumps) {
      ctx.beginPath();
      let drawing = false;
      for (const point of jump.trajectory) {
        if (point[3] < low || point[3] > high) { drawing = false; continue; }
        if (drawing) ctx.lineTo(px(point[1]), py(point[2]));
        else ctx.moveTo(px(point[1]), py(point[2]));
        drawing = true;
      }
      ctx.stroke();
      for (const [position, color] of [[jump.start, "#4bf08c"], [jump.end, "#ff6060"]]) {
        if (position[2] < low || position[2] > high) continue;
        ctx.fillStyle = color;
        ctx.beginPath(); ctx.arc(px(position[0]), py(position[1]), 4, 0, 2*Math.PI); ctx.fill();
      }
      if (showWaypoints.checked) {
        ctx.lineWidth = 1.5;
        for (const edge of waypointEdges()) {
          const a = edge.source.position, b = edge.target.position;
          const x1 = px(a[0]), y1 = py(a[1]), x2 = px(b[0]), y2 = py(b[1]);
          ctx.strokeStyle = edge.flags ? "#ff9d28" : "#7dc8ff";
          ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2);
          const dx = x2-x1, dy = y2-y1, length = Math.hypot(dx, dy);
          if (length > 2) {
            const ux = dx/length, uy = dy/length, x = x1+dx*0.65, y = y1+dy*0.65;
            ctx.moveTo(x-ux*7-uy*3, y-uy*7+ux*3); ctx.lineTo(x, y);
            ctx.lineTo(x-ux*7+uy*3, y-uy*7-ux*3);
          }
          ctx.stroke();
        }
        for (const marker of waypoints.filter(waypointVisible)) {
          const selected = marker.index === selectedWaypoint;
          const icon = waypointIcons.get(iconKey(marker));
          const x = px(marker.position[0]), y = py(marker.position[1]);
          ctx.fillStyle = selected ? "#ff6060" : marker.custom ? "#50e4ed" : "#ffdc38";
          ctx.beginPath(); ctx.arc(x, y, icon ? 10 : 4, 0, 2*Math.PI); ctx.fill();
          if (icon && icon.complete) ctx.drawImage(icon, x-7, y-7, 14, 14);
        }
      }
    }
  }
}
showJumps.addEventListener("change", draw);
showHeat.addEventListener("change", () => { if (!canvas.hidden) draw(); });
const routeControls = [showRoutes, routeArrows, routeColor, routeDemo, routePlayer, routeFrom, routeTo];
routeDemo.addEventListener("change", updatePlayerOptions);
for (const control of routeControls) control.addEventListener("input", () => {
  if (control === routeDemo) updatePlayerOptions();
  updateRouteSummary();
  if (!canvas.hidden) draw();
});
updateRouteSummary();
canvas.addEventListener("mousemove", e => {
  if (selectedWaypoint !== null && waypointData) return;
  const rect = canvas.getBoundingClientRect(), x = e.clientX-rect.left, y = e.clientY-rect.top;
  const low = Number(minInput.value), high = Number(maxInput.value);
  const hits = (showHeat.checked ? cells : []).filter(c => {
    const left = transform.px(c.index[0]*size), top = transform.py((c.index[1]+1)*size);
    return c.position[2] >= low && c.position[2] <= high &&
           x >= left && x <= left+size*transform.scale && y >= top && y <= top+size*transform.scale;
  });
  detail.textContent = hits.length ? hits.map(c =>
    `Z ${c.index[2]*size}..${(c.index[2]+1)*size}: ${c.seconds.toFixed(2)} player-seconds, ` +
    `mean (${c.position.map(v => v.toFixed(1)).join(", ")}), ${c.samples} intervals`).join(" | ")
    : "Move the pointer over a cell for its coordinates and player-seconds.";
});
canvas.addEventListener("click", e => {
  if (!showWaypoints.checked || !transform) return;
  const rect = canvas.getBoundingClientRect(), x = e.clientX-rect.left, y = e.clientY-rect.top;
  const visible = waypoints.filter(waypointVisible).map(marker => ({
    marker, distance: Math.hypot(transform.px(marker.position[0])-x, transform.py(marker.position[1])-y)
  })).filter(hit => hit.distance <= 10).sort((a, b) => a.distance-b.distance);
  if (visible.length) {
    chooseWaypoint(visible[0].marker, e.shiftKey);
    draw();
  } else if (!e.shiftKey) {
    clearWaypointSelection();
    draw();
  }
});
for (const control of [showWaypoints, showIcons, showWaypointPaths, selectedPaths]) {
  control.addEventListener("change", () => { if (!canvas.hidden) draw(); });
}
minInput.addEventListener("input", () => { updateRouteSummary(); if (!canvas.hidden) draw(); });
maxInput.addEventListener("input", () => { updateRouteSummary(); if (!canvas.hidden) draw(); });
window.addEventListener("resize", () => { if (!canvas.hidden) draw(); });
if (typeof ResizeObserver !== "undefined") {
  new ResizeObserver(() => {
    if (!canvas.hidden) draw();
    resize3d();
  }).observe(document.getElementById("map-viewport"));
} else {
  for (const id of ["editor", "view-options"]) {
    document.getElementById(id).addEventListener("toggle", () => {
      requestAnimationFrame(() => { if (!canvas.hidden) draw(); resize3d(); });
    });
  }
}
</script>
<script>__EDITOR__</script>
<script>__VIEWER__</script>
</body>
</html>
"""
