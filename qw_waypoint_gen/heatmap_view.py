"""Self-contained, top-down BSP floor and demo occupancy viewer."""

from __future__ import annotations

import html
import json
from typing import Any


def render_heatmap(report: dict[str, Any], floors: list[dict[str, Any]]) -> str:
    """Render a portable HTML overview with a selectable height range."""
    data = json.dumps({"report": report, "floors": floors}, separators=(",", ":"), allow_nan=False)
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return _PAGE.replace("__TITLE__", html.escape(str(report["map"]))).replace("__DATA__", data)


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
input { width: 100px; }
canvas { display: block; width: 100%; height: calc(100vh - 150px); min-height: 360px; }
#detail { min-height: 18px; }
</style>
</head>
<body>
<header>
<h1>__TITLE__ - player occupancy</h1>
<p>Top-down BSP floors with alive-player time. Brighter means more time, not necessarily more journeys.
Stacked floors overlap; filter by player-origin height. Airborne positions are included.</p>
<div class="controls">
<label>Min Z <input id="minz" type="number" step="16"></label>
<label>Max Z <input id="maxz" type="number" step="16"></label>
<span>Low <span style="color:#36a9ff">&#9632;</span>
<span style="color:#ffdc38">&#9632;</span> <span style="color:#ff4e21">&#9632;</span> High</span>
</div>
<p id="detail">Move the pointer over a cell for its coordinates and player-seconds.</p>
</header>
<canvas id="map"></canvas>
<script>
"use strict";
const data = __DATA__;
const cells = data.report.cells, floors = data.floors, size = data.report.cell_size;
const canvas = document.getElementById("map"), ctx = canvas.getContext("2d");
const minInput = document.getElementById("minz"), maxInput = document.getElementById("maxz");
const detail = document.getElementById("detail");
const bounds = { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity, minZ: Infinity, maxZ: -Infinity };
function extend(x, y, z) {
  bounds.minX = Math.min(bounds.minX,x); bounds.maxX = Math.max(bounds.maxX,x);
  bounds.minY = Math.min(bounds.minY,y); bounds.maxY = Math.max(bounds.maxY,y);
  bounds.minZ = Math.min(bounds.minZ,z); bounds.maxZ = Math.max(bounds.maxZ,z);
}
for (const floor of floors) for (const v of floor.vertices) extend(v[0],v[1],v[2]+24);
for (const c of cells) {
  extend(c.index[0]*size,c.index[1]*size,c.position[2]);
  extend((c.index[0]+1)*size,(c.index[1]+1)*size,c.position[2]);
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
  for (const cell of visible) {
    const intensity = Math.log1p(cell.seconds)/Math.log1p(max);
    ctx.fillStyle = `hsla(${210-200*intensity}, 100%, 55%, 0.72)`;
    ctx.fillRect(px(cell.index[0]*size), py((cell.index[1]+1)*size), size*scale, size*scale);
  }
}
canvas.addEventListener("mousemove", e => {
  const rect = canvas.getBoundingClientRect(), x = e.clientX-rect.left, y = e.clientY-rect.top;
  const low = Number(minInput.value), high = Number(maxInput.value);
  const hits = cells.filter(c => {
    const left = transform.px(c.index[0]*size), top = transform.py((c.index[1]+1)*size);
    return c.position[2] >= low && c.position[2] <= high &&
           x >= left && x <= left+size*transform.scale && y >= top && y <= top+size*transform.scale;
  });
  detail.textContent = hits.length ? hits.map(c =>
    `Z ${c.index[2]*size}..${(c.index[2]+1)*size}: ${c.seconds.toFixed(2)} player-seconds, ` +
    `mean (${c.position.map(v => v.toFixed(1)).join(", ")}), ${c.samples} intervals`).join(" | ")
    : "Move the pointer over a cell for its coordinates and player-seconds.";
});
minInput.addEventListener("input", draw); maxInput.addEventListener("input", draw);
window.addEventListener("resize", draw); draw();
</script>
</body>
</html>
"""
