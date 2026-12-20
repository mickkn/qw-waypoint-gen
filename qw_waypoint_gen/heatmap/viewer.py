"""Self-contained BSP and demo occupancy viewer."""

from __future__ import annotations

import html
import json
from importlib.resources import files
from typing import Any


def render_heatmap(report: dict[str, Any], surfaces: list[dict[str, Any]]) -> str:
    """Render portable 2D and 3D views with a selectable height range."""
    data = json.dumps({"report": report, "surfaces": surfaces}, separators=(",", ":"), allow_nan=False)
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    assets = files("qw_waypoint_gen.heatmap").joinpath("vendor")
    library = assets.joinpath("three.min.js").read_text(encoding="utf-8")
    license_text = assets.joinpath("THREE-LICENSE.txt").read_text(encoding="utf-8")
    viewer = assets.joinpath("heatmap-3d.js").read_text(encoding="utf-8")
    return (_PAGE.replace("__LICENSE__", license_text).replace("__THREE__", library).replace("__VIEWER__", viewer)
            .replace("__TITLE__", html.escape(str(report["map"]))).replace("__DATA__", data))


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ - demo heatmap</title>
<style>
body { margin: 0; background: #141a22; color: #e4e9ef; font: 14px sans-serif; }
header { padding: 14px 18px; }
h1 { margin: 0 0 8px; font-size: 19px; }
p { margin: 6px 0; color: #bac5d1; }
.controls { display: flex; flex-wrap: wrap; gap: 16px; align-items: center; }
label { display: flex; gap: 7px; align-items: center; }
input[type="number"] { width: 100px; }
canvas { display: block; width: 100%; height: calc(100vh - 150px); min-height: 360px; }
canvas[hidden], [hidden] { display: none; }
button { cursor: pointer; }
#detail { min-height: 18px; }
</style>
</head>
<body>
<header>
<h1>__TITLE__ - player occupancy</h1>
<p>Alive-player time, not necessarily journeys. Brighter means more time; airborne positions are included.</p>
<div class="controls">
<button id="mode3d" type="button" aria-pressed="true">3D view</button>
<button id="mode2d" type="button" aria-pressed="false">Top-down view</button>
<button id="reset3d" type="button">Reset camera</button>
<label id="geometry-control"><input id="show-geometry" type="checkbox" checked> Map geometry</label>
<label><input id="show-heat" type="checkbox" checked> Occupancy</label>
<label><input id="show-routes" type="checkbox" checked> Player routes</label>
<label><input id="route-arrows" type="checkbox" checked> Direction arrows</label>
<label>Route colors <select id="route-color"><option value="player">Player</option>
<option value="vertical">Up / down</option></select></label>
<label>Demo <select id="route-demo"><option value="">All demos</option></select></label>
<label>Player <select id="route-player"><option value="">All players</option></select></label>
<label>From (s) <input id="route-from" type="number" min="0" step="0.1"></label>
<label>To (s) <input id="route-to" type="number" min="0" step="0.1"></label>
<label><input id="show-jumps" type="checkbox" checked> Inferred jumps: orange path, green start, red landing</label>
<label>Min Z <input id="minz" type="number" step="16"></label>
<label>Max Z <input id="maxz" type="number" step="16"></label>
<span>Low <span style="color:#36a9ff">&#9632;</span>
<span style="color:#ffdc38">&#9632;</span> <span style="color:#ff4e21">&#9632;</span> High</span>
</div>
<p id="detail">3D: drag to orbit, right-drag to pan, scroll to zoom, click a point for details.</p>
<p id="route-summary"></p>
<details><summary>Player route colors</summary><div id="route-legend"></div></details>
<details><summary id="jump-summary"></summary><p id="jump-status"></p><ul id="jump-list"></ul></details>
<details><summary id="damage-summary">Self-damage</summary><p id="damage-status"></p><ul id="damage-list"></ul></details>
</header>
<canvas id="view3d"></canvas>
<canvas id="map" hidden></canvas>
<!-- __LICENSE__ -->
<script>__THREE__</script>
<script>
"use strict";
const data = __DATA__;
const cells = data.report.cells, surfaces = data.surfaces, size = data.report.cell_size;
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
minInput.addEventListener("input", () => { updateRouteSummary(); if (!canvas.hidden) draw(); });
maxInput.addEventListener("input", () => { updateRouteSummary(); if (!canvas.hidden) draw(); });
window.addEventListener("resize", () => { if (!canvas.hidden) draw(); });
</script>
<script>__VIEWER__</script>
</body>
</html>
"""
