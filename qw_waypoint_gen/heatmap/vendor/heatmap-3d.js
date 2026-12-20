/* Interactive Three.js view. Coordinates remain in Quake's Z-up space. */
"use strict";
(() => {
  const view = document.getElementById("view3d");
  const mode3d = document.getElementById("mode3d");
  const mode2d = document.getElementById("mode2d");
  const reset = document.getElementById("reset3d");
  const geometryControl = document.getElementById("geometry-control");
  const showGeometry = document.getElementById("show-geometry");
  const hint = "3D: drag to orbit, right-drag to pan, scroll to zoom, click a point for details.";
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({canvas: view, antialias: true});
  } catch (error) {
    mode3d.disabled = true;
    mode3d.setAttribute("aria-pressed", "false");
    mode2d.setAttribute("aria-pressed", "true");
    view.hidden = true;
    canvas.hidden = false;
    reset.hidden = true;
    geometryControl.hidden = true;
    document.getElementById("editor-pick").disabled = true;
    detail.textContent = "3D view unavailable (WebGL): " + error.message;
    draw();
    return;
  }
  renderer.setClearColor(0x141a22);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.localClippingEnabled = true;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(45, 1, 1, 100000);
  camera.up.set(0, 0, 1);
  const center = new THREE.Vector3(
    (bounds.minX+bounds.maxX)/2, (bounds.minY+bounds.maxY)/2, (bounds.minZ+bounds.maxZ)/2-24
  );
  const span = Math.max(bounds.maxX-bounds.minX, bounds.maxY-bounds.minY, bounds.maxZ-bounds.minZ, size);
  const initialDistance = span * 1.8;
  const target = center.clone();
  let azimuth = -Math.PI/4, elevation = Math.PI/4, distance = initialDistance;
  const clipLow = new THREE.Plane(new THREE.Vector3(0, 0, 1), 0);
  const clipHigh = new THREE.Plane(new THREE.Vector3(0, 0, -1), 0);
  const jumpLow = new THREE.Plane(new THREE.Vector3(0, 0, 1), 0);
  const jumpHigh = new THREE.Plane(new THREE.Vector3(0, 0, -1), 0);
  const vertices = [], colors = [], floorTriangles = [];
  for (const surface of surfaces) {
    const normal = surface.normal || [0, 0, 1];
    const shade = 0.3 + 0.22 * Math.abs(normal[2]);
    for (let i = 1; i < surface.vertices.length-1; i++) {
      floorTriangles.push(surface.floor);
      for (const v of [surface.vertices[0], surface.vertices[i], surface.vertices[i+1]]) {
        vertices.push(...v);
        colors.push(shade*0.75, shade*0.86, shade);
      }
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(vertices, 3));
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
  geometry.computeVertexNormals();
  const material = new THREE.MeshBasicMaterial({
    vertexColors: true, side: THREE.DoubleSide, transparent: true, opacity: 0.22,
    depthWrite: false, clippingPlanes: [clipLow, clipHigh]
  });
  const world = new THREE.Mesh(geometry, material);
  scene.add(world);
  const jumpLines = new THREE.Group();
  const endpoints = [], endpointColors = [];
  for (const jump of jumps) {
    const points = jump.trajectory.map(p => new THREE.Vector3(p[1], p[2], p[3]));
    const line = new THREE.Line(
      new THREE.BufferGeometry().setFromPoints(points),
      new THREE.LineBasicMaterial({color: 0xff9d28, depthTest: false, clippingPlanes: [jumpLow, jumpHigh]})
    );
    line.renderOrder = 2;
    jumpLines.add(line);
    endpoints.push(...jump.start, ...jump.end);
    endpointColors.push(0.29, 0.94, 0.55, 1, 0.38, 0.38);
  }
  const endpointGeometry = new THREE.BufferGeometry();
  endpointGeometry.setAttribute("position", new THREE.Float32BufferAttribute(endpoints, 3));
  endpointGeometry.setAttribute("color", new THREE.Float32BufferAttribute(endpointColors, 3));
  const endpointPoints = new THREE.Points(endpointGeometry, new THREE.PointsMaterial({
    size: Math.max(size*0.25, 6), vertexColors: true, depthTest: false, clippingPlanes: [jumpLow, jumpHigh]
  }));
  endpointPoints.renderOrder = 3;
  jumpLines.add(endpointPoints);
  scene.add(jumpLines);
  const routeGeometry = new THREE.BufferGeometry();
  const routeLines = new THREE.LineSegments(routeGeometry, new THREE.LineBasicMaterial({
    vertexColors: true, depthTest: false
  }));
  routeLines.renderOrder = 2;
  scene.add(routeLines);
  const arrowGeometry = new THREE.BufferGeometry();
  const arrows = new THREE.LineSegments(arrowGeometry, routeLines.material);
  arrows.renderOrder = 3;
  arrows.name = "route-direction-arrows";
  scene.add(arrows);
  const waypointGeometry = new THREE.SphereGeometry(Math.max(size*0.12, 4), 10, 7);
  const waypointPoints = new THREE.InstancedMesh(waypointGeometry, new THREE.MeshBasicMaterial({
    depthTest: false
  }), Math.max(300, waypoints.length));
  waypointPoints.name = "waypoint-markers";
  waypointPoints.frustumCulled = false;
  waypointPoints.renderOrder = 4;
  scene.add(waypointPoints);
  const waypointLineGeometry = new THREE.BufferGeometry();
  const waypointLines = new THREE.LineSegments(waypointLineGeometry, new THREE.LineBasicMaterial({
    vertexColors: true, depthTest: false
  }));
  waypointLines.name = "waypoint-paths";
  waypointLines.renderOrder = 3;
  scene.add(waypointLines);
  let visibleWaypoints = [];
  function updateWaypoints() {
    visibleWaypoints = showWaypoints.checked ? waypoints.filter(waypointVisible) : [];
    const matrix = new THREE.Matrix4(), color = new THREE.Color();
    visibleWaypoints.forEach((marker, index) => {
      matrix.makeTranslation(...marker.position);
      waypointPoints.setMatrixAt(index, matrix);
      color.set(marker.index === selectedWaypoint ? 0xff6060 : marker.custom ? 0x50e4ed : 0xffdc38);
      waypointPoints.setColorAt(index, color);
    });
    waypointPoints.count = visibleWaypoints.length;
    waypointPoints.instanceMatrix.needsUpdate = true;
    if (waypointPoints.instanceColor) waypointPoints.instanceColor.needsUpdate = true;
    waypointPoints.boundingSphere = null;
    const positions = [], colors = [];
    for (const edge of waypointEdges()) {
      const start = new THREE.Vector3(...edge.source.position), end = new THREE.Vector3(...edge.target.position);
      const direction = end.clone().sub(start), length = direction.length();
      color.set(edge.flags ? 0xff9d28 : 0x7dc8ff);
      function segment(a, b) {
        positions.push(a.x, a.y, a.z, b.x, b.y, b.z);
        colors.push(color.r, color.g, color.b, color.r, color.g, color.b);
      }
      segment(start, end);
      if (!length) continue;
      direction.normalize();
      const side = new THREE.Vector3().crossVectors(direction,
        Math.abs(direction.z) < 0.9 ? new THREE.Vector3(0, 0, 1) : new THREE.Vector3(0, 1, 0)).normalize();
      const tip = start.clone().lerp(end, 0.65), head = Math.min(12, length*0.25);
      const base = tip.clone().addScaledVector(direction, -head);
      for (const sign of [-1, 1]) segment(base.clone().addScaledVector(side, sign*head*0.5), tip);
    }
    waypointLineGeometry.dispose();
    waypointLineGeometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    waypointLineGeometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
    waypointLineGeometry.computeBoundingSphere();
    render();
  }
  waypointChanged = updateWaypoints;
  function updateRoutes() {
    const positions = [], colors = [], arrowPositions = [], arrowColors = [];
    const color = new THREE.Color();
    if (showRoutes.checked) for (const route of selectedRoutes()) {
      for (const [a, b] of routeEdges(route)) {
        color.setStyle(edgeColor(route, a, b));
        for (const point of [a, b]) {
          positions.push(point[1], point[2], point[3]);
          colors.push(color.r, color.g, color.b);
        }
        if (!routeArrows.checked) continue;
        const start = new THREE.Vector3(a[1], a[2], a[3]);
        const end = new THREE.Vector3(b[1], b[2], b[3]);
        const direction = end.clone().sub(start), length = direction.length();
        if (!length) continue;
        direction.normalize();
        const side = new THREE.Vector3().crossVectors(direction,
          Math.abs(direction.z) < 0.9 ? new THREE.Vector3(0, 0, 1) : new THREE.Vector3(0, 1, 0)).normalize();
        const head = Math.min(size*0.2, length*0.4), tip = start.clone().lerp(end, 0.5);
        const base = tip.clone().addScaledVector(direction, -head);
        for (const sign of [-1, 1]) {
          const wing = base.clone().addScaledVector(side, sign*head*0.5);
          arrowPositions.push(wing.x, wing.y, wing.z, tip.x, tip.y, tip.z);
          arrowColors.push(color.r, color.g, color.b, color.r, color.g, color.b);
        }
      }
    }
    routeGeometry.dispose();
    routeGeometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    routeGeometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
    routeGeometry.computeBoundingSphere();
    arrowGeometry.dispose();
    arrowGeometry.setAttribute("position", new THREE.Float32BufferAttribute(arrowPositions, 3));
    arrowGeometry.setAttribute("color", new THREE.Float32BufferAttribute(arrowColors, 3));
    arrowGeometry.computeBoundingSphere();
    render();
  }
  const sphere = new THREE.SphereGeometry(Math.max(size*0.16, 1), 10, 7);
  const heat = new THREE.InstancedMesh(sphere, new THREE.MeshBasicMaterial({
    depthTest: false
  }), cells.length);
  heat.renderOrder = 1;
  heat.frustumCulled = false;
  scene.add(heat);
  const matrix = new THREE.Matrix4(), color = new THREE.Color();
  let visibleCells = [];
  function updateHeat() {
    const low = Number(minInput.value), high = Number(maxInput.value);
    // Floor surfaces are 24 units below standing player origins.
    clipLow.constant = -(low-24);
    clipHigh.constant = high-24;
    jumpLow.constant = -low;
    jumpHigh.constant = high;
    visibleCells = cells.filter(c => c.position[2] >= low && c.position[2] <= high);
    const max = visibleCells.reduce((n, c) => Math.max(n, c.seconds), 1);
    visibleCells.forEach((c, i) => {
      matrix.makeTranslation(...c.position);
      heat.setMatrixAt(i, matrix);
      const intensity = Math.log1p(c.seconds)/Math.log1p(max);
      color.setHSL((210-200*intensity)/360, 1, 0.5);
      heat.setColorAt(i, color);
    });
    heat.count = visibleCells.length;
    heat.instanceMatrix.needsUpdate = true;
    if (heat.instanceColor) heat.instanceColor.needsUpdate = true;
    heat.boundingSphere = null;
    render();
  }
  function render() {
    if (view.hidden) return;
    camera.position.set(
      target.x + distance*Math.cos(elevation)*Math.cos(azimuth),
      target.y + distance*Math.cos(elevation)*Math.sin(azimuth),
      target.z + distance*Math.sin(elevation)
    );
    camera.lookAt(target);
    camera.updateMatrixWorld();
    renderer.render(scene, camera);
  }
  function resize() {
    if (view.hidden) return;
    const width = view.clientWidth, height = view.clientHeight;
    if (!width || !height) return;
    renderer.setSize(width, height, false);
    camera.aspect = width/height;
    camera.near = Math.max(0.1, span/10000);
    camera.far = Math.max(10000, span*100);
    camera.updateProjectionMatrix();
    render();
  }
  resize3d = resize;
  function selectView(is3d) {
    view.hidden = !is3d;
    canvas.hidden = is3d;
    mode3d.setAttribute("aria-pressed", String(is3d));
    mode2d.setAttribute("aria-pressed", String(!is3d));
    reset.hidden = !is3d;
    geometryControl.hidden = !is3d;
    detail.textContent = selectedWaypoint !== null ? waypointDetail(waypointByIndex.get(selectedWaypoint)) :
      is3d ? hint : "Move the pointer over a cell for its coordinates and player-seconds.";
    if (is3d) { updateWaypoints(); resize(); } else draw();
  }
  mode3d.addEventListener("click", () => selectView(true));
  mode2d.addEventListener("click", () => selectView(false));
  reset.addEventListener("click", () => {
    target.copy(center); azimuth = -Math.PI/4; elevation = Math.PI/4; distance = initialDistance; render();
  });
  showGeometry.addEventListener("change", () => { world.visible = showGeometry.checked; render(); });
  showJumps.addEventListener("change", () => { jumpLines.visible = showJumps.checked; render(); });
  showHeat.addEventListener("change", () => { heat.visible = showHeat.checked; render(); });
  for (const control of routeControls) control.addEventListener("input", updateRoutes);
  minInput.addEventListener("input", updateRoutes);
  maxInput.addEventListener("input", updateRoutes);
  minInput.addEventListener("input", updateHeat);
  maxInput.addEventListener("input", updateHeat);
  for (const control of [showWaypoints, showWaypointPaths, selectedPaths]) {
    control.addEventListener("change", updateWaypoints);
  }
  minInput.addEventListener("input", updateWaypoints);
  maxInput.addEventListener("input", updateWaypoints);
  window.addEventListener("resize", resize);
  view.addEventListener("contextmenu", e => e.preventDefault());
  let drag = null;
  view.addEventListener("pointerdown", e => {
    if (e.button !== 0 && e.button !== 2) return;
    drag = {x: e.clientX, y: e.clientY, button: e.button, moved: false};
    view.setPointerCapture(e.pointerId);
  });
  view.addEventListener("pointermove", e => {
    if (!drag) return;
    const dx = e.clientX-drag.x, dy = e.clientY-drag.y;
    if (Math.abs(dx)+Math.abs(dy) > 0) drag.moved = true;
    drag.x = e.clientX; drag.y = e.clientY;
    if (drag.button === 0) {
      azimuth -= dx*0.006;
      elevation = THREE.MathUtils.clamp(elevation+dy*0.006, -1.5, 1.5);
    } else {
      const right = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 0);
      const up = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 1);
      const factor = distance*0.0015;
      target.addScaledVector(right, -dx*factor).addScaledVector(up, dy*factor);
    }
    render();
  });
  view.addEventListener("pointerup", e => {
    if (!drag) return;
    if (!drag.moved && drag.button === 0) {
      const rect = view.getBoundingClientRect();
      const mouse = new THREE.Vector2((e.clientX-rect.left)/rect.width*2-1, -(e.clientY-rect.top)/rect.height*2+1);
      const ray = new THREE.Raycaster();
      ray.setFromCamera(mouse, camera);
      const waypointHit = showWaypoints.checked ? ray.intersectObject(waypointPoints)[0] : null;
      if (e.shiftKey) {
        if (waypointHit && waypointHit.instanceId !== undefined) {
          chooseWaypoint(visibleWaypoints[waypointHit.instanceId], true);
          updateWaypoints();
        }
        drag = null;
        return;
      }
      const floorHit = waypointPlacementActive ? ray.intersectObject(world).find(hit => floorTriangles[hit.faceIndex] &&
        hit.point.z + 24 >= Number(minInput.value) && hit.point.z + 24 <= Number(maxInput.value)) : null;
      if (waypointPlacementActive && waypointPlacement(floorHit ? floorHit.point : null)) {
        drag = null;
        return;
      }
      const hit = heat.visible ? ray.intersectObject(heat)[0] : null;
      if (waypointHit && waypointHit.instanceId !== undefined) {
        const marker = visibleWaypoints[waypointHit.instanceId];
        chooseWaypoint(marker, false);
        updateWaypoints();
      } else if (hit && hit.instanceId !== undefined) {
        const c = visibleCells[hit.instanceId];
        detail.textContent = `${c.seconds.toFixed(2)} player-seconds; mean (${c.position.map(v => v.toFixed(1)).join(", ")}); ${c.samples} intervals.`;
      } else detail.textContent = hint;
    }
    drag = null;
  });
  view.addEventListener("pointercancel", () => { drag = null; });
  view.addEventListener("wheel", e => {
    e.preventDefault();
    distance = THREE.MathUtils.clamp(distance*Math.exp(e.deltaY*0.001), span*0.01, span*20);
    render();
  }, {passive: false});
  updateHeat();
  updateRoutes();
  updateWaypoints();
  resize();
})();
