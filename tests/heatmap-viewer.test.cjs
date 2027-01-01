const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const root = path.join(__dirname, "..", "qw_waypoint_gen", "heatmap");
const page = fs.readFileSync(path.join(root, "viewer.py"), "utf8");
const shared = page.match(/<script>\r?\n"use strict";[\s\S]*?<\/script>/)[0]
  .replace(/^<script>/, "").replace(/<\/script>$/, "");
const library = fs.readFileSync(path.join(root, "vendor", "three.min.js"), "utf8");
const viewer = fs.readFileSync(path.join(root, "vendor", "heatmap-3d.js"), "utf8");
const editor = fs.readFileSync(path.join(root, "vendor", "waypoint-editor.js"), "utf8");

function openViewer(report, webgl = true, surfaces = [], icons = {}) {
  const elements = new Map();
  const context2d = new Proxy({}, {get: () => () => {}});
  function element(id) {
    if (!elements.has(id)) elements.set(id, {
      value: "", checked: id !== "selected-paths", hidden: id === "map", disabled: false,
      clientWidth: 800, clientHeight: 600, options: [{value: ""}], handlers: {}, attributes: {},
      get length() { return this.options.length; },
      set length(n) {
        this.options.length = n;
        if (!this.options.some(option => option.value === this.value)) this.value = "";
      },
      add(option) { this.options.push(option); },
      click() { this.emit("click"); },
      addEventListener(event, callback) { (this.handlers[event] ||= []).push(callback); },
      emit(event, data = {}) { for (const callback of this.handlers[event] || []) callback(data); },
      setAttribute(name, value) { this.attributes[name] = value; },
      appendChild() {}, replaceChildren() {}, getContext() { return context2d; },
      setPointerCapture() {}, getBoundingClientRect() { return {left: 0, top: 0, width: 800, height: 600}; }
    });
    return elements.get(id);
  }
  let lastScene, lastCamera, resizeObserver, downloaded = "", downloadName = "";
  const context = vm.createContext({
    console, document: {getElementById: element, createElement: () => ({style: {}})},
    window: {devicePixelRatio: 1, confirm: () => true,
      addEventListener(event, callback) { element("window").addEventListener(event, callback); }},
    ResizeObserver: class {
      constructor(callback) { resizeObserver = callback; }
      observe(target) { assert.equal(target, element("map-viewport")); }
    },
    Blob: class { constructor(parts) { downloaded = parts.join(""); } },
    URL: {createObjectURL: () => "blob:test", revokeObjectURL() {}}, setTimeout() {},
    Image: class { complete = true; },
    Option: function(text, value) { this.text = text; this.value = value; }
  });
  context.document.createElement = () => ({style: {}, click() { downloadName = this.download; }});
  context.document.querySelector = () => ({textContent: ""});
  vm.runInContext(library, context);
  context.THREE.WebGLRenderer = class {
    constructor() { if (!webgl) throw new Error("no WebGL"); }
    setClearColor() {} setPixelRatio() {} setSize() {}
    render(scene, camera) { lastScene = scene; lastCamera = camera; }
  };
  vm.runInContext(shared.replace("__DATA__", JSON.stringify({report, surfaces, icons})), context);
  vm.runInContext(editor, context);
  vm.runInContext(viewer, context);
  return {element, evaluate: code => vm.runInContext(code, context),
    arrows: () => lastScene.getObjectByName("route-direction-arrows"),
    waypointPoints: () => lastScene.getObjectByName("waypoint-markers"),
    waypointPaths: () => lastScene.getObjectByName("waypoint-paths"),
    lines: () => lastScene.children.find(child => child.isLineSegments), downloaded: () => downloaded,
    downloadName: () => downloadName,
    resizeViewport: () => resizeObserver(), camera: () => lastCamera};
}

function report() {
  return {
    map: "test", cell_size: 64,
    cells: [{index: [0, 0, 0], position: [0, 0, 24], seconds: 1, samples: 1}],
    demos: [{file: "one.mvd"}, {file: "two.mvd"}],
    player_routes: [
      {demo: "one.mvd", demo_index: 0, player: "same", player_id: "0:0", start_ms: 0, end_ms: 200,
        trajectory: [[0, 0, 0, 24], [100, 10, 0, 34], [200, 20, 0, 24]]},
      {demo: "two.mvd", demo_index: 1, player: "same", player_id: "1:0", start_ms: 0, end_ms: 200,
        trajectory: [[0, 0, 10, 24], [200, 20, 10, 24]]}
    ]
  };
}

test("Three.js routes render with per-player colors and react to filters", () => {
  const view = openViewer(report());
  view.element("mode2d").emit("click");
  assert.equal(view.element("map").hidden, false);
  view.element("mode3d").emit("click");
  assert.equal(view.element("view3d").hidden, false);
  assert.equal(view.lines().geometry.getAttribute("position").count, 6);
  const colors = view.lines().geometry.getAttribute("color").array;
  assert.notDeepEqual([...colors.slice(0, 3)], [...colors.slice(12, 15)]);
  view.element("route-demo").value = "0";
  view.element("route-demo").emit("input");
  assert.equal(view.element("route-player").options.length, 2);
  assert.equal(view.lines().geometry.getAttribute("position").count, 4);
  view.element("route-from").value = "0.05";
  view.element("route-to").value = "0.15";
  view.element("route-from").emit("input");
  assert.deepEqual([...view.lines().geometry.getAttribute("position").array],
    [5, 0, 29, 10, 0, 34, 10, 0, 34, 15, 0, 29]);
  view.element("minz").value = "30";
  view.element("minz").emit("input");
  assert.deepEqual([...view.lines().geometry.getAttribute("position").array],
    [6, 0, 30, 10, 0, 34, 10, 0, 34, 14, 0, 30]);
  view.element("show-routes").checked = false;
  view.element("show-routes").emit("input");
  assert.equal(view.lines().geometry.getAttribute("position").count, 0);
  view.element("show-heat").checked = false;
  view.element("show-heat").emit("change");
  assert.match(view.element("route-summary").textContent, /0 of 2/);
});

test("player selection stays distinct across demos and resets when excluded", () => {
  const view = openViewer(report());
  view.element("route-player").value = "1:0";
  view.element("route-player").emit("input");
  assert.equal(view.lines().geometry.getAttribute("position").count, 2);
  view.element("route-demo").value = "0";
  view.element("route-demo").emit("input");
  assert.equal(view.evaluate("selectedRoutes().length"), 1);
});

test("invalid ranges draw no edges, top-down and WebGL fallback remain usable", () => {
  const view = openViewer(report(), false);
  assert.equal(view.element("mode3d").disabled, true);
  assert.equal(view.element("map").hidden, false);
  view.element("route-from").value = "1";
  view.element("route-to").value = "0";
  view.element("route-from").emit("input");
  assert.equal(view.evaluate("routeEdges(routes[0]).length"), 0);
  assert.match(view.element("route-summary").textContent, /From must not exceed To/);
});

test("viewport resizing updates both 3D projection and top-down canvas", () => {
  const view = openViewer(report());
  view.element("view3d").clientWidth = 460;
  view.element("view3d").clientHeight = 500;
  view.resizeViewport();
  assert.equal(view.camera().aspect, 460 / 500);
  view.element("mode2d").emit("click");
  view.element("map").clientWidth = 460;
  view.element("map").clientHeight = 500;
  view.resizeViewport();
  assert.equal(view.element("map").width, 460);
  assert.equal(view.element("map").height, 500);
});

test("older reports work without routes or geometry", () => {
  const view = openViewer({map: "old", cells: [], cell_size: 64});
  assert.equal(view.element("show-routes").disabled, true);
  assert.equal(view.lines().geometry.getAttribute("position").count, 0);
  assert.match(view.element("route-summary").textContent, /Re-run analyze-demo/);
});

test("direction arrows point forward, support pure vertical travel, and can be hidden", () => {
  const data = report();
  data.player_routes = [data.player_routes[0]];
  data.player_routes[0].trajectory = [[0, 0, 0, 24], [100, 0, 0, 34], [200, 0, 0, 24]];
  const view = openViewer(data);
  const arrows = [...view.arrows().geometry.getAttribute("position").array];
  assert.equal(arrows.length, 24);
  assert.ok(arrows[5] > arrows[2], "first arrow points up");
  assert.ok(arrows[17] < arrows[14], "second arrow points down");
  view.element("route-color").value = "vertical";
  view.element("route-color").emit("input");
  const colors = view.lines().geometry.getAttribute("color").array;
  assert.notDeepEqual([...colors.slice(0, 3)], [...colors.slice(6, 9)]);
  assert.match(view.element("route-summary").textContent, /Green: up; red: down/);
  view.element("mode2d").emit("click");
  view.element("route-arrows").checked = false;
  view.element("route-arrows").emit("input");
  assert.equal(view.arrows().geometry.getAttribute("position").count, 0);
});

test("self-damage reports distinguish reconstructed events from unavailable data", () => {
  const data = report();
  data.demos[0].self_damage = {status: "available", source: "reconstructed",
    events: [{time: 120, attacker: "runner", victim: "runner", weapon: "rl", isSelf: true}]};
  data.demos[1].self_damage = {status: "unavailable: no damage stream", source: null, events: []};
  const view = openViewer(data);
  assert.equal(view.element("damage-summary").textContent, "1 self-damage event(s)");
  assert.match(view.element("damage-status").textContent, /source: reconstructed/);
  assert.match(view.element("damage-status").textContent, /unavailable: no damage stream/);
});

test("waypoint overlay shows directed paths, filters, and selected marker details", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [0, 0, 24], classname: "item_health", custom: false, zone: 1, goal: 2,
      flags: "", paths: [{slot: 0, to: 2, flags: "j"}]},
    {index: 2, position: [100, 0, 48], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: [{slot: 0, to: 1, flags: ""}]}
  ]};
  const view = openViewer(data);
  assert.equal(view.waypointPoints().count, 2);
  assert.equal(view.waypointPaths().geometry.getAttribute("position").count, 12);
  assert.match(view.evaluate("waypointDetail(waypoints[0])"), /goal 2; flags none; paths 2 \[j\]/);
  view.evaluate("selectedWaypoint = 1");
  view.element("selected-paths").checked = true;
  view.element("selected-paths").emit("change");
  assert.equal(view.waypointPaths().geometry.getAttribute("position").count, 6);
  view.element("minz").value = "30";
  view.element("minz").emit("input");
  assert.equal(view.waypointPoints().count, 1);
  assert.equal(view.waypointPaths().geometry.getAttribute("position").count, 0);
  view.element("show-waypoints").checked = false;
  view.element("show-waypoints").emit("change");
  assert.equal(view.waypointPoints().count, 0);
});

test("editor adds, links, deletes and renumbers custom markers with undo and safe export", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], death_height: -800, markers: [
    {index: 1, position: [0, 0, 24], classname: "item_health", custom: false, zone: 1, goal: 2,
      flags: "", paths: [{slot: 0, to: 2, flags: "r", angle_hint: 20, rocket_jump: [70, 90, 0]}]},
    {index: 2, position: [100, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: [{slot: 1, to: 1, flags: ""}], view_offset: 30}
  ]};
  const view = openViewer(data);
  view.evaluate("selectedWaypoint = 2; waypointSelected()");
  view.element("editor-x").value = "200";
  view.element("editor-y").value = "0";
  view.element("editor-z").value = "24";
  view.element("editor-add").emit("click");
  assert.equal(view.waypointPoints().count, 3);
  assert.equal(view.evaluate("selectedWaypoint"), 3);
  view.element("editor-destination").value = "1";
  view.element("editor-path-flags").value = "j";
  view.element("editor-link").emit("click");
  assert.equal(view.evaluate("waypoints[2].paths[0].to"), 1);
  view.evaluate("selectedWaypoint = 2; waypointSelected()");
  view.element("editor-delete").emit("click");
  assert.equal(view.waypointPoints().count, 2);
  assert.equal(view.evaluate("waypoints[1].index"), 2);
  assert.equal(view.evaluate("waypoints[0].paths.length"), 0);
  view.element("editor-undo").emit("click");
  assert.equal(view.waypointPoints().count, 3);
  assert.equal(view.evaluate("waypoints[0].paths[0].to"), 2);
  view.element("editor-export").emit("click");
  assert.equal(view.downloadName(), "test.bot");
  assert.match(view.downloaded(), /SetMapDeathHeight -800/);
  assert.match(view.downloaded(), /SetMarkerViewOfs 2 30/);
  assert.match(view.downloaded(), /SetRocketJumpPathFields 1 0 70 90 0/);
  assert.match(view.downloaded(), /SetMarkerPathAngleHint 1 0 20\nSetMarkerPathFlags 1 0 r\n/);
  assert.match(view.downloaded(), /SetMarkerPathFlags 3 0 j/);
  view.evaluate("selectedWaypoint = 1; waypointSelected()");
  view.element("editor-delete").emit("click");
  assert.match(view.element("editor-status").textContent, /Entity markers cannot be deleted/);
});

test("editor export names follow BSP map, not uploaded or generated temporary names", () => {
  for (const [format, file, expected] of [
    ["ktx", "upload.bot", "dm6+foo.bot"],
    ["ktx", "generated.bot", "dm6+foo.bot"],
    ["frogbot", "upload.qc", "map_dm6+foo.qc"],
    ["frogbot", "generated.qc", "map_dm6+foo.qc"],
    ["fbca", "unrelated.qc", "map_dm6+foo.qc"],
  ]) {
    const data = report();
    data.map = "dm6+foo";
    data.waypoints = {format, file, ignored_commands: [], markers: [
      {index: 1, position: [0, 0, 24], classname: "marker", custom: true,
        zone: 1, goal: 0, flags: "", paths: []}
    ]};
    const view = openViewer(data);
    view.element("editor-export").emit("click");
    assert.equal(view.downloadName(), expected);
    assert.ok(view.downloaded());
  }
});

test("editor blocks unsafe exports and reports structural issues", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: ["unknown"], markers: [
    {index: 1, position: [0, 0, 24], classname: "marker", custom: true, zone: 0, goal: 0,
      flags: "", paths: [{slot: 0, to: 1, flags: ""}]}
  ]};
  const view = openViewer(data);
  view.element("editor-export").emit("click");
  assert.equal(view.downloaded(), "");
  assert.match(view.element("editor-status").textContent, /unsupported commands/);
  assert.match(view.element("editor-status").textContent, /no zone/);
});

test("path flag help opens and closes with accessible state", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: []};
  const view = openViewer(data);
  const toggle = view.element("editor-path-help-toggle"), help = view.element("editor-path-help");
  help.hidden = true;
  toggle.emit("click");
  assert.equal(help.hidden, false);
  assert.equal(toggle.attributes["aria-expanded"], "true");
  assert.equal(toggle.attributes["aria-label"], "Hide path flag help");
  toggle.emit("click");
  assert.equal(help.hidden, true);
  assert.equal(toggle.attributes["aria-expanded"], "false");
});

test("floor placement and numeric selection work without changing entity markers", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [0, 0, 24], classname: "item_health", custom: false, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const view = openViewer(data);
  view.element("editor-select-index").value = "1";
  view.element("editor-select").emit("click");
  assert.equal(view.evaluate("selectedWaypoint"), 1);
  view.element("editor-pick").emit("click");
  assert.equal(view.evaluate("waypointPlacementActive"), true);
  view.evaluate("waypointPlacement({x: -10.5, y: 30, z: 8})");
  assert.deepEqual([...view.evaluate("waypoints[1].position")], [-11, 30, 32]);
  assert.equal(view.evaluate("waypointPlacementActive"), false);
  assert.equal(view.waypointPoints().count, 2);
  view.element("editor-select-index").value = "1";
  view.element("editor-select").emit("click");
  view.element("editor-x").value = "55";
  view.element("editor-x").emit("change");
  assert.match(view.element("editor-status").textContent, /cannot be moved/);
  assert.equal(view.evaluate("waypoints[0].position[0]"), 0);
});

test("committed coordinate edits move custom markers and can be undone", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [10, 20, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const view = openViewer(data);
  view.evaluate("selectedWaypoint = 1; waypointSelected()");
  view.element("editor-zone").value = "3";
  view.element("editor-x").value = "-15.5";
  view.element("editor-x").emit("change");
  assert.deepEqual([...view.evaluate("waypoints[0].position")], [-16, 20, 24]);
  assert.equal(view.element("editor-x").value, "-16");
  assert.equal(view.element("editor-zone").value, "3");
  assert.match(view.element("editor-status").textContent, /Marker moved/);
  const matrix = view.evaluate("new THREE.Matrix4()");
  view.waypointPoints().getMatrixAt(0, matrix);
  assert.equal(matrix.elements[12], -16);
  view.element("editor-y").value = "";
  view.element("editor-y").emit("change");
  assert.match(view.element("editor-status").textContent, /finite number/);
  assert.equal(view.evaluate("waypoints[0].position[1]"), 20);
  view.element("editor-undo").emit("click");
  assert.deepEqual([...view.evaluate("waypoints[0].position")], [10, 20, 24]);
  view.element("editor-x").emit("change");
  view.element("editor-undo").emit("click");
  assert.match(view.element("editor-status").textContent, /Nothing to undo/);
});

test("new marker coordinates do not move the previously selected marker", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [10, 20, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const view = openViewer(data);
  view.evaluate("selectedWaypoint = 1; waypointSelected()");
  view.element("editor-new").emit("click");
  assert.equal(view.evaluate("selectedWaypoint"), null);
  view.element("editor-x").value = "100";
  view.element("editor-x").emit("change");
  assert.equal(view.evaluate("waypoints[0].position[0]"), 10);
  view.element("editor-add").emit("click");
  assert.deepEqual([...view.evaluate("waypoints[1].position")], [100, 20, 24]);
  assert.equal(view.evaluate("selectedWaypoint"), 2);
});

test("top-down shift-click chooses destination and preserves existing path flags", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [0, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: [{slot: 0, to: 2, flags: "r", rocket_jump: [70, 90, 0]}]},
    {index: 2, position: [100, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []},
    {index: 3, position: [200, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const view = openViewer(data);
  view.element("mode2d").emit("click");
  assert.equal(view.element("map").handlers.click.length, 1);
  for (let i = 0; i < 3; i++) view.element("map").emit("mousemove", {clientX: 0, clientY: 0});
  assert.equal(view.element("map").handlers.click.length, 1);
  assert.equal(view.element("selected-paths").handlers.change.length, 2);
  function click(index, shiftKey = false) {
    const [clientX, clientY] = view.evaluate(
      `[transform.px(waypoints[${index - 1}].position[0]), transform.py(waypoints[${index - 1}].position[1])]`
    );
    view.element("map").emit("click", {clientX, clientY, shiftKey});
  }
  click(2, true);
  assert.match(view.element("editor-status").textContent, /Select a source/);
  assert.equal(view.element("editor").open, true);
  click(1);
  click(2, true);
  assert.equal(view.evaluate("selectedWaypoint"), 1);
  assert.equal(view.element("editor-destination").value, 2);
  assert.equal(view.element("editor-path-flags").value, "r");
  assert.equal(view.element("editor").open, true);
  assert.equal(view.evaluate("waypoints[0].paths[0].rocket_jump[0]"), 70);
  view.element("editor-link").emit("click");
  assert.equal(view.evaluate("waypoints[0].paths[0].rocket_jump[0]"), 70);
  click(3, true);
  assert.equal(view.element("editor-path-flags").value, "");
  assert.equal(view.evaluate("waypoints[0].paths.length"), 1);
  click(1, true);
  assert.match(view.element("editor-status").textContent, /different destination/);
  click(2);
  assert.equal(view.evaluate("selectedWaypoint"), 2);
  assert.equal(view.element("editor-destination").value, "");
});

test("3D shift-click targets a marker without placing a floor marker", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [0, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []},
    {index: 2, position: [100, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const view = openViewer(data);
  view.evaluate(`let testHit = 0;
  THREE.Raycaster.prototype.intersectObject = function(object) {
    return object.name === "waypoint-markers" ? [{instanceId: testHit}] : [];
  }`);
  function click(shiftKey) {
    view.element("view3d").emit("pointerdown", {button: 0, clientX: 20, clientY: 20, pointerId: 1});
    view.element("view3d").emit("pointerup", {clientX: 20, clientY: 20, shiftKey});
  }
  click(false);
  assert.equal(view.evaluate("selectedWaypoint"), 1);
  view.evaluate("testHit = 1");
  view.element("editor-pick").emit("click");
  click(true);
  assert.equal(view.evaluate("selectedWaypoint"), 1);
  assert.equal(view.element("editor-destination").value, 2);
  assert.equal(view.evaluate("waypoints.length"), 2);
  assert.equal(view.evaluate("waypointPlacementActive"), true);
});

test("dragging moves custom markers, with Alt for Z, stopping at walls unless Ctrl is held", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [0, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const wall = {normal: [-1, 0, 0], floor: false,
    vertices: [[100, -999, -999], [100, 999, -999], [100, 999, 999], [100, -999, 999]]};
  const floor = {normal: [0, 0, 1], floor: true,
    vertices: [[-999, -999, 0], [99, -999, 0], [99, 999, 0], [-999, 999, 0]]};
  const view = openViewer(data, true, [wall, floor]);
  view.evaluate(`THREE.Raycaster.prototype.intersectObject = function(object) {
    return object.name === "waypoint-markers" ? [{instanceId: 0}] : [];
  }`);
  const position = () => [...view.evaluate("waypoints[0].position")];
  function drag(clientX, clientY, keys = {}) {
    const element = view.element("view3d");
    element.emit("pointerdown", {button: 0, clientX: 400, clientY: 300, pointerId: 1, ...keys});
    element.emit("pointermove", {clientX, clientY, ...keys});
    element.emit("pointerup", {clientX, clientY, ...keys});
  }
  drag(600, 400);
  const free = position();
  assert.notDeepEqual(free.slice(0, 2), [0, 0]);
  assert.equal(free[2], 24);
  view.element("editor-undo").emit("click");
  assert.deepEqual(position(), [0, 0, 24]);
  drag(400, 200, {altKey: true});
  assert.deepEqual(position().slice(0, 2), [0, 0]);
  assert.ok(position()[2] > 24);
  view.element("editor-undo").emit("click");
  drag(400, 500, {altKey: true});
  assert.deepEqual(position(), [0, 0, 24]);
  drag(700, 400);
  assert.ok(position()[0] <= 84 && position()[0] >= 82, String(position()));
  assert.equal(position()[2], 24);
  view.element("editor-undo").emit("click");
  drag(700, 400, {ctrlKey: true});
  assert.ok(position()[0] > 84, String(position()));
});

test("clicking away from markers clears the selection in both views", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [0, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const view = openViewer(data);
  view.evaluate("THREE.Raycaster.prototype.intersectObject = () => []");
  const select = () => view.evaluate("chooseWaypoint(waypoints[0], false)");
  const assertCleared = () => {
    assert.equal(view.evaluate("selectedWaypoint"), null);
    assert.equal(view.element("editor-select-index").value, "");
  };
  select();
  view.element("view3d").emit("pointerdown", {button: 0, clientX: 20, clientY: 20, pointerId: 1});
  view.element("view3d").emit("pointerup", {clientX: 20, clientY: 20});
  assertCleared();
  view.element("mode2d").emit("click");
  select();
  view.element("map").emit("click", {clientX: -100, clientY: -100});
  assertCleared();
});

test("Delete key removes the selected marker but not while typing", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [0, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const view = openViewer(data);
  view.evaluate("chooseWaypoint(waypoints[0], false)");
  const press = target => view.element("window").emit("keydown", {key: "Delete", target, preventDefault() {}});
  press({tagName: "INPUT", type: "number"});
  assert.equal(view.evaluate("waypoints.length"), 1);
  press({tagName: "BODY"});
  assert.equal(view.evaluate("waypoints.length"), 0);
});

test("dragging walks up and down steps but not onto high ledges", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [0, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const slab = (x1, x2, z) => ({normal: [0, 0, 1], floor: true,
    vertices: [[x1, -999, z], [x2, -999, z], [x2, 999, z], [x1, 999, z]]});
  const riser = (x, z1, z2) => ({normal: [-1, 0, 0], floor: false,
    vertices: [[x, -999, z1], [x, 999, z1], [x, 999, z2], [x, -999, z2]]});
  for (const [height, expected] of [[16, 40], [32, 24]]) {
    data.waypoints.markers[0].position = [0, 0, 24];
    const view = openViewer(data, true,
      [slab(-999, 50, 0), riser(50, 0, height), slab(50, 999, height)]);
    view.evaluate("THREE.Raycaster.prototype.intersectObject = () => [{instanceId: 0}]");
    const element = view.element("view3d");
    element.emit("pointerdown", {button: 0, clientX: 400, clientY: 300, pointerId: 1});
    element.emit("pointermove", {clientX: 700, clientY: 400});
    assert.equal(view.evaluate("waypoints[0].position[2]"), expected);
    assert.equal(view.evaluate("waypoints[0].position[0]") > 50, height === 16);
    element.emit("pointermove", {clientX: 400, clientY: 300});
    assert.deepEqual([...view.evaluate("waypoints[0].position")], [0, 0, 24]);
  }
});

test("entity markers with an icon are drawn as sprites and stay clickable", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: ["item_armor1", "info_player_deathmatch"].map(
    (classname, i) => ({index: i + 1, position: [i * 100, 0, 24], classname, custom: false, zone: 1,
      goal: 0, flags: "", paths: []}))};
  const view = openViewer(data, true, [], {item_armor1: "data:image/png;base64,"});
  view.evaluate(`THREE.Raycaster.prototype.intersectObject = () => [{instanceId: 0}]`);
  assert.equal(view.waypointPoints().count, 2);
  view.element("view3d").emit("pointerdown", {button: 0, clientX: 20, clientY: 20, pointerId: 1});
  view.element("view3d").emit("pointerup", {clientX: 20, clientY: 20});
  assert.equal(view.evaluate("selectedWaypoint"), 1);
  view.element("show-icons").checked = false;
  view.element("show-icons").emit("change");
  view.element("show-icons").checked = true;
  view.evaluate(`waypointIcons.set("item_health_2", {})`);
  assert.equal(view.evaluate(`iconKey({classname: "item_health", spawnflags: 2})`), "item_health_2");
  assert.equal(view.evaluate(`iconKey({classname: "item_armor1", spawnflags: 2})`), "item_armor1");
});

test("deletion and undo clear stale destination values", () => {
  const data = report();
  data.waypoints = {file: "test.bot", ignored_commands: [], markers: [
    {index: 1, position: [0, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []},
    {index: 2, position: [100, 0, 24], classname: "marker", custom: true, zone: 1, goal: 0,
      flags: "", paths: []}
  ]};
  const view = openViewer(data);
  view.evaluate("selectedWaypoint = 1; waypointSelected(); waypointDestinationSelected(waypoints[1])");
  view.element("editor-delete").emit("click");
  assert.equal(view.element("editor-destination").value, "");
  view.element("editor-destination").value = "1";
  view.element("editor-path-flags").value = "j";
  view.element("editor-undo").emit("click");
  assert.equal(view.element("editor-destination").value, "");
  assert.equal(view.element("editor-path-flags").value, "");
});
