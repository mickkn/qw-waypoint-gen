/* Offline KTX and Frogbot route editing; entity markers keep their indices. */
"use strict";
(() => {
  if (!waypointData) return;
  const el = id => document.getElementById("editor-" + id);
  const panel = document.getElementById("editor");
  panel.hidden = false;
  const history = [];
  let placing = false;
  let destinationSource = null;
  const isFrogbot = waypointData.format === "frogbot" || waypointData.format === "fbca";
  const maxMarkers = waypointData.max_markers || 300;
  const markerFlags = isFrogbot ? "u6btef" : "u6btefn", pathFlags = isFrogbot ? "w6rjv" : "w6rjva";
  const markerFlagBits = {u: 1, "6": 8, b: 16, f: 32, t: 64, e: 128, n: 1024};
  const pathFlagBits = {w: 2, "6": 256, r: 512, j: 1024, v: 2048};
  const knownMarkerBits = Object.values(markerFlagBits).reduce((bits, value) => bits | value, 0);
  const knownPathBits = Object.values(pathFlagBits).reduce((bits, value) => bits | value, 0);
  el("export").textContent = `Export .${isFrogbot ? "qc" : "bot"}`;
  if (isFrogbot) document.querySelector("#editor-path-help li:last-child").textContent = "a — KTX-only angle hint";
  function status(message) { el("status").textContent = message; }
  el("path-help-toggle").addEventListener("click", () => {
    const help = el("path-help");
    help.hidden = !help.hidden;
    el("path-help-toggle").setAttribute("aria-expanded", String(!help.hidden));
    el("path-help-toggle").setAttribute("aria-label", help.hidden ? "Show path flag help" : "Hide path flag help");
  });
  function fail(message) { throw new Error(message); }
  function selected() {
    const marker = waypointByIndex.get(selectedWaypoint);
    if (!marker) fail("Select a marker first.");
    return marker;
  }
  function integer(id, min, max) {
    const text = String(el(id).value).trim(), n = Number(text);
    if (!text || !Number.isInteger(n) || n < min || n > max) fail(`${id} must be an integer from ${min} to ${max}.`);
    return n;
  }
  function coordinate(id) {
    const text = String(el(id).value).trim(), n = Number(text);
    if (!text || !Number.isFinite(n)) fail(`${id} must be a finite number.`);
    return roundCoordinate(n);
  }
  function roundCoordinate(value) { return value < 0 ? -Math.round(-value) : Math.round(value); }
  function flags(id, allowed) {
    const value = el(id).value.trim();
    if ([...value].some(c => !allowed.includes(c))) fail(`Invalid ${id}; allowed: ${allowed}.`);
    return [...new Set(value)].join("");
  }
  function snapshot() {
    history.push(JSON.stringify({markers: waypoints, selected: selectedWaypoint}));
    if (history.length > 100) history.shift();
  }
  function refresh() {
    waypointByIndex.clear();
    for (const marker of waypoints) waypointByIndex.set(marker.index, marker);
    waypointSelected();
    waypointChanged();
    if (!canvas.hidden) draw();
  }
  function safe(action) {
    try { action(); } catch (error) { status(error.message); }
  }
  function add(position) {
    if (waypoints.length >= maxMarkers) fail(`${isFrogbot ? "Frogbot" : "KTX"} supports at most ${maxMarkers} markers.`);
    const zone = waypointByIndex.get(selectedWaypoint)?.zone || 0;
    snapshot();
    const marker = {index: waypoints.length + 1, position, classname: "marker", custom: true,
      zone, goal: 0, flags: "", type_bits: 0, paths: [], position_estimated: false};
    waypoints.push(marker);
    selectedWaypoint = marker.index;
    refresh();
    status("Marker added. Check its zone and connect it with paths; placement is not collision-tested.");
  }
  waypointSelected = () => {
    const marker = waypointByIndex.get(selectedWaypoint);
    if (destinationSource !== selectedWaypoint) {
      el("destination").value = "";
      el("path-flags").value = "";
      destinationSource = selectedWaypoint;
    }
    if (!marker) {
      el("select-index").value = "";
      return;
    }
    el("select-index").value = marker.index;
    [el("x").value, el("y").value, el("z").value] = marker.position.map(String);
    el("zone").value = marker.zone;
    el("goal").value = marker.goal;
    el("flags").value = marker.flags;
    detail.textContent = waypointDetail(marker);
  };
  waypointDestinationSelected = marker => {
    panel.open = true;
    const source = waypointByIndex.get(selectedWaypoint);
    if (!source) {
      status("Select a source marker before Shift-clicking a destination.");
      return;
    }
    if (marker.index === source.index) {
      status("Choose a different destination; a marker cannot link to itself.");
      return;
    }
    const path = source.paths.find(p => p.to === marker.index);
    el("destination").value = marker.index;
    el("path-flags").value = path ? path.flags : "";
    status(`Destination ${marker.index} selected for marker ${source.index}. ` +
      (path ? "Existing path flags loaded. " : "") + "Click Add/update path or Remove path.");
  };
  el("select").addEventListener("click", () => safe(() => {
    selectedWaypoint = integer("select-index", 1, waypoints.length);
    refresh();
    status(`Selected marker ${selectedWaypoint}.`);
  }));
  el("new").addEventListener("click", () => {
    selectedWaypoint = null;
    el("select-index").value = "";
    waypointSelected();
    waypointChanged();
    if (!canvas.hidden) draw();
    detail.textContent = "No marker selected.";
    status("Enter coordinates, then choose Add marker at coordinates.");
  });
  el("add").addEventListener("click", () => safe(() => add(["x", "y", "z"].map(coordinate))));
  el("pick").addEventListener("click", () => {
    placing = !placing;
    waypointPlacementActive = placing;
    status(placing ? "Click a visible 3D floor to add a marker 24 units above it; click again to cancel." :
      "Floor placement cancelled.");
  });
  waypointPlacement = (point) => {
    if (!placing) return false;
    if (point) safe(() => {
      add([roundCoordinate(point.x), roundCoordinate(point.y), roundCoordinate(point.z + 24)]);
      placing = false;
      waypointPlacementActive = false;
    });
    else status("No visible floor at that point. Try another location or cancel floor placement.");
    return true;
  };
  // Mouse dragging; `first` records a single undo step for the whole drag.
  waypointMove = (marker, position, first) => {
    if (first) snapshot();
    marker.position = position;
    [el("x").value, el("y").value, el("z").value] = position.map(String);
    detail.textContent = waypointDetail(marker);
    waypointChanged();
    if (!canvas.hidden) draw();
    status("Marker moved. Paths are not collision-tested.");
  };
  el("delete").addEventListener("click", () => safe(() => {
    const marker = selected();
    if (!marker.custom) fail("Entity markers cannot be deleted; their numbering is assigned by the map.");
    if (!window.confirm(`Delete marker ${marker.index} and all paths to it? Later custom markers are renumbered.`)) return;
    snapshot();
    const index = marker.index;
    waypoints.splice(waypoints.indexOf(marker), 1);
    for (const other of waypoints) {
      other.paths = other.paths.filter(path => path.to !== index);
      for (const path of other.paths) if (path.to > index) path.to--;
      if (other.index > index) other.index--;
    }
    selectedWaypoint = null;
    el("destination").value = "";
    el("path-flags").value = "";
    detail.textContent = "Marker deleted.";
    refresh();
    status("Marker deleted; incoming paths removed and later custom markers renumbered.");
  }));
  window.addEventListener("keydown", e => {
    if (e.key !== "Delete" || e.repeat || selectedWaypoint === null) return;
    // Delete still edits text while a form field has focus.
    const field = e.target;
    if (field && (field.tagName === "TEXTAREA" || field.tagName === "SELECT" ||
        field.tagName === "INPUT" && field.type !== "checkbox")) return;
    e.preventDefault();
    el("delete").click();
  });
  el("undo").addEventListener("click", () => safe(() => {
    if (!history.length) fail("Nothing to undo.");
    const previous = JSON.parse(history.pop());
    el("destination").value = "";
    el("path-flags").value = "";
    waypoints.splice(0, waypoints.length, ...previous.markers);
    selectedWaypoint = previous.selected;
    refresh();
    status("Last change undone.");
  }));
  ["x", "y", "z"].forEach((axis, index) => {
    el(axis).addEventListener("change", () => safe(() => {
      const marker = waypointByIndex.get(selectedWaypoint);
      if (!marker) return;
      if (!marker.custom) fail("Entity markers cannot be moved; coordinates can be used to add a marker.");
      const value = coordinate(axis);
      el(axis).value = String(value);
      if (value === marker.position[index]) return;
      snapshot();
      marker.position[index] = value;
      detail.textContent = waypointDetail(marker);
      waypointChanged();
      if (!canvas.hidden) draw();
      status("Marker moved. Placement and paths are not collision-tested.");
    }));
  });
  el("apply").addEventListener("click", () => safe(() => {
    const marker = selected(), zone = integer("zone", 0, 24), goal = integer("goal", 0, 24);
    const value = flags("flags", markerFlags);
    snapshot();
    const typeBits = [...value].reduce((bits, flag) => bits | markerFlagBits[flag], 0);
    marker.type_bits = ((marker.type_bits || 0) & ~knownMarkerBits) | typeBits;
    Object.assign(marker, {zone, goal, flags: value});
    refresh();
    status("Marker settings updated.");
  }));
  el("link").addEventListener("click", () => safe(() => {
    const marker = selected(), destination = integer("destination", 1, waypoints.length);
    if (destination === marker.index) fail("A marker cannot link to itself.");
    const value = flags("path-flags", pathFlags);
    let path = marker.paths.find(p => p.to === destination);
    if (!path && marker.paths.length >= 8) fail("A marker can have at most 8 outgoing paths.");
    snapshot();
    if (!path) {
      const slot = Array.from({length: 8}, (_, i) => i).find(i => !marker.paths.some(p => p.slot === i));
      path = {slot, to: destination, flags: value};
      marker.paths.push(path);
      marker.paths.sort((a, b) => a.slot-b.slot);
    } else {
      path.flags = value;
      if (path.angle_hint !== undefined && Boolean(path.angle_hint) !== value.includes("a")) {
        delete path.angle_hint;
      }
      if (!value.includes("r")) delete path.rocket_jump;
    }
    refresh();
    status("Path updated. Its direction is selected marker → destination; it is not movement-tested.");
  }));
  el("unlink").addEventListener("click", () => safe(() => {
    const marker = selected(), destination = integer("destination", 1, waypoints.length);
    if (!marker.paths.some(p => p.to === destination)) fail("No path to that destination.");
    snapshot();
    marker.paths = marker.paths.filter(p => p.to !== destination);
    refresh();
    status("Path removed.");
  }));
  function errors() {
    const problems = [];
    if (waypointData.ignored_commands.length)
      problems.push(`Export blocked: unsupported commands or path metadata: ${waypointData.ignored_commands.join(", ")}.`);
    if (waypoints.length > maxMarkers) problems.push(`More than ${maxMarkers} markers.`);
    const sizes = new Map();
    for (const marker of waypoints) {
      if (marker.zone) sizes.set(marker.zone, (sizes.get(marker.zone) || 0) + 1);
      if (marker.zone < 0 || marker.zone > 24 || marker.goal < 0 || marker.goal > 24)
        problems.push(`Marker ${marker.index}: zone or goal outside route limits.`);
      if (marker.paths.length > 8) problems.push(`Marker ${marker.index}: more than 8 paths.`);
      if (marker.paths.length && !marker.zone) problems.push(`Marker ${marker.index}: paths but no zone.`);
      for (const path of marker.paths) {
        const target = waypointByIndex.get(path.to);
        if (!target || !target.zone) problems.push(`Marker ${marker.index}: path to missing or unzoned marker ${path.to}.`);
      }
    }
    for (const [zone, count] of sizes) if (count > 32) problems.push(`Zone ${zone} has ${count} markers (maximum 32).`);
    return problems;
  }
  function exportText() {
    const problems = errors();
    if (problems.length) fail(problems.join("\n"));
    if (isFrogbot) return exportFrogbotQC();
    const lines = ["// Edited by qw-waypoint-gen"];
    if (waypointData.death_height !== null && waypointData.death_height !== undefined)
      lines.push(`SetMapDeathHeight ${waypointData.death_height}`);
    for (const marker of waypoints) if (marker.custom) lines.push(`CreateMarker ${marker.position.join(" ")}`);
    for (const marker of waypoints) {
      if (marker.zone) lines.push(`SetZone ${marker.index} ${marker.zone}`);
      if (marker.goal) lines.push(`SetGoal ${marker.index} ${marker.goal}`);
      if (marker.view_offset !== undefined) lines.push(`SetMarkerViewOfs ${marker.index} ${marker.view_offset}`);
      if (marker.flags) lines.push(`SetMarkerFlag ${marker.index} ${marker.flags}`);
      for (const path of marker.paths) {
        lines.push(`SetMarkerPath ${marker.index} ${path.slot} ${path.to}`);
        if (path.angle_hint !== undefined) lines.push(`SetMarkerPathAngleHint ${marker.index} ${path.slot} ${path.angle_hint}`);
        if (path.flags || path.angle_hint !== undefined)
          lines.push(`SetMarkerPathFlags ${marker.index} ${path.slot} ${path.flags || "(none)"}`);
        if (path.rocket_jump) lines.push(`SetRocketJumpPathFields ${marker.index} ${path.slot} ${path.rocket_jump.join(" ")}`);
      }
    }
    return lines.join("\n") + "\n";
  }
  function exportFrogbotQC() {
    const mapName = String(data.report.map).replace(/\+/g, "PLUS").replace(/-/g, "DASH");
    const entityCount = waypoints.filter(marker => !marker.custom).length;
    const lines = [
      "// Edited by qw-waypoint-gen.",
      `void() map_${mapName} =`,
      "{",
      `custom_marker_start=${entityCount + 1};`,
    ];
    const customs = waypoints.filter(marker => marker.custom);
    for (let i = 0; i < customs.length; i += 4) {
      lines.push(customs.slice(i, i + 4)
        .map(marker => `N(${marker.position.map(roundCoordinate).join(",")});`).join(""));
    }
    lines.push("LSQ();");
    const zones = waypoints.filter(marker => marker.zone).map(marker => `Z${marker.zone}(m${marker.index});`);
    const goals = waypoints.filter(marker => marker.goal).map(marker => `G${marker.goal}(m${marker.index});`);
    const types = waypoints.filter(marker => marker.type_bits)
      .map(marker => `m${marker.index}.T=${marker.type_bits};`);
    const offsets = waypoints.filter(marker => marker.view_offset !== undefined)
      .map(marker => `m${marker.index}.view_ofs_z=${marker.view_offset};`);
    for (const statements of [zones, goals, types, offsets]) {
      for (let i = 0; i < statements.length; i += 8) lines.push(statements.slice(i, i + 8).join(""));
    }
    const paths = [], descriptions = [], angles = [];
    for (const marker of waypoints) {
      for (const path of marker.paths) {
        paths.push(`m${marker.index}.P${path.slot}=m${path.to};`);
        const bits = ((path.description_bits || 0) & ~knownPathBits) |
          [...path.flags].reduce((value, flag) => value | (pathFlagBits[flag] || 0), 0);
        if (bits) descriptions.push(`m${marker.index}.D${path.slot}=${bits};`);
      }
      if (marker.rj_angles) {
        angles.push(`m${marker.index}.rj_angles='${marker.rj_angles[0]} ${marker.rj_angles[1]} 0';`);
      }
    }
    for (const statements of [paths, descriptions]) {
      for (let i = 0; i < statements.length; i += 6) lines.push(statements.slice(i, i + 6).join(""));
    }
    lines.push(...angles, "};", "/* MarkerInfo");
    for (const marker of waypoints) {
      lines.push(`m${marker.index} ${marker.classname} ${marker.position.map(roundCoordinate).join(" ")};`);
    }
    lines.push("*/", "");
    return lines.join("\n");
  }
  function warnings() {
    const deadEnds = [];
    for (const marker of waypoints) for (const path of marker.paths) {
      const target = waypointByIndex.get(path.to);
      if (target && !target.paths.length) deadEnds.push(`${marker.index} → ${path.to}`);
    }
    return deadEnds.length ? `Paths to markers without exits: ${deadEnds.join(", ")}.` : "";
  }
  el("validate").addEventListener("click", () => {
    const problems = errors(), warning = warnings();
    status([...(problems.length ? problems : ["No structural limit violations found."]), warning,
      "Collision, route reachability and bot movement have not been tested."].filter(Boolean).join("\n"));
  });
  el("export").addEventListener("click", () => safe(() => {
    const text = exportText();
    const warning = [...(waypointData.compatibility_warnings || []), warnings()].filter(Boolean).join("\n");
    if (warning && !window.confirm(`${warning}\nExport anyway?`)) return;
    const blob = new Blob([text], {type: "text/plain;charset=utf-8"});
    const url = URL.createObjectURL(blob), link = document.createElement("a");
    link.href = url;
    const mapName = String(data.report.map);
    link.download = isFrogbot ? `map_${mapName}.qc` : `${mapName}.bot`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    status("Exported. Paths and marker positions have not been collision-tested; test the route in game.");
  }));
  if (waypointData.ignored_commands.length)
    status("Export is disabled: unsupported commands or empty-path metadata would be lost.");
  else if (waypointData.compatibility_warnings && waypointData.compatibility_warnings.length)
    status(waypointData.compatibility_warnings.join("\n"));
})();
