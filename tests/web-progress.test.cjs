"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {TextDecoder, TextEncoder} = require("node:util");

const html = fs.readFileSync(path.join(__dirname, "..", "qw_waypoint_gen", "web", "index.html"), "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

function openPage(response) {
  const elements = new Map(), statuses = [];
  function element(id) {
    if (!elements.has(id)) {
      const el = {
        value: "", checked: true, hidden: id === "generation-progress", disabled: false,
        classList: {toggle() {}}, addEventListener(type, handler) { this[type] = handler; },
        removeAttribute(name) { if (name === "value") this.value = undefined; },
        replaceChildren() {}, add() {},
        set textContent(value) { this._text = value; if (id === "status") statuses.push(value); },
        get textContent() { return this._text; },
      };
      elements.set(id, el);
    }
    return elements.get(id);
  }
  element("map").value = "test.bsp";
  const context = vm.createContext({
    document: {getElementById: element}, Option: function() {},
    fetch: async url => url === "/api/maps" ? {
      ok: true, json: async () => ({maps: [{label: "test", id: "test.bsp"}]}),
    } : response,
    URL: {createObjectURL: () => "blob:viewer", revokeObjectURL() {}},
    Blob, TextDecoder, Number, JSON, window: {},
  });
  vm.runInContext(script, context);
  return {element, statuses, context};
}

test("map filter matches substrings case-insensitively", () => {
  const {context} = openPage();
  const maps = ["dm4.bsp", "ctf/E1M2.bsp", "q1q3wcp9_beta1.bsp"].map(label => ({label}));
  const labels = query => Array.from(context.matchMaps(maps, query), map => map.label);
  assert.deepEqual(labels("e1m"), ["ctf/E1M2.bsp"]);
  assert.deepEqual(labels("4.b"), ["dm4.bsp"]);
  assert.equal(labels("").length, 3);
});

function streamResponse(chunks) {
  let index = 0;
  return {
    ok: true, headers: {get: () => "application/x-ndjson"},
    body: {getReader: () => ({read: async () => index < chunks.length ?
      {value: chunks[index++], done: false} : {done: true}})},
  };
}

test("generation displays live phases and loads the completed viewer", async () => {
  const bytes = new TextEncoder().encode(
    '{"type":"progress","message":"Placing markers"}\n' +
    '{"type":"complete","html":"<html>ok</html>"}\n'
  );
  const page = openPage(streamResponse([bytes.slice(0, 15), bytes.slice(15, 55), bytes.slice(55)]));
  const button = page.element("generate");
  await button.click({currentTarget: button});
  assert.ok(page.statuses.includes("Placing markers…"));
  assert.equal(page.element("workspace").src, "blob:viewer");
  assert.equal(page.element("active-map").textContent, "test - waypoints");
  assert.match(page.element("status").textContent, /Ready/);
  assert.equal(page.element("generation-progress").hidden, true);
  assert.equal(button.disabled, false);
});

test("generation reports streamed errors and incomplete responses", async () => {
  for (const text of [
    '{"type":"error","message":"Map failed"}\n',
    '{"type":"progress","message":"Working"}\n',
  ]) {
    const page = openPage(streamResponse([new TextEncoder().encode(text)]));
    const button = page.element("generate");
    await button.click({currentTarget: button});
    assert.match(page.element("status").textContent, /Map failed|ended before the result/);
    assert.equal(page.element("generation-progress").hidden, true);
    assert.equal(button.disabled, false);
    assert.equal(page.element("workspace").src, undefined);
  }
});

test("generation shows activity until the response finishes", async () => {
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  let reads = 0;
  const page = openPage({
    ok: true, headers: {get: () => "application/x-ndjson"},
    body: {getReader: () => ({read: async () => {
      if (reads++ === 0) {
        return {value: new TextEncoder().encode('{"type":"progress","message":"Building paths"}\n'), done: false};
      }
      await wait;
      return {done: true};
    }})},
  });
  const button = page.element("generate");
  const generating = button.click({currentTarget: button});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(page.element("generation-progress").hidden, false);
  assert.equal(button.disabled, true);
  assert.equal(page.element("status").textContent, "Building paths…");
  release();
  await generating;
  assert.equal(page.element("generation-progress").hidden, true);
});

test("generation reports validation errors before streaming begins", async () => {
  const page = openPage({
    ok: false, status: 429, headers: {get: () => "application/json"},
    json: async () => ({error: "Another map is being generated"}),
  });
  const button = page.element("generate");
  await button.click({currentTarget: button});
  assert.equal(page.element("status").textContent, "Another map is being generated");
  assert.equal(page.element("generation-progress").hidden, true);
  assert.equal(button.disabled, false);
});

test("step progress displays completed work and resets for indeterminate phases", async () => {
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  let reads = 0;
  const page = openPage({
    ok: true, headers: {get: () => "application/x-ndjson"},
    body: {getReader: () => ({read: async () => {
      if (reads++ === 0) return {
        value: new TextEncoder().encode(
          '{"type":"progress","message":"Baseline: Classifying markers","done":25,"total":100}\n'
        ), done: false,
      };
      await wait;
      if (reads === 2) return {
        value: new TextEncoder().encode('{"type":"progress","message":"Finalizing paths"}\n'), done: false,
      };
      return {done: true};
    }})},
  });

  const button = page.element("generate");
  const generating = button.click({currentTarget: button});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(page.element("generation-bar").value, 25);
  assert.equal(page.element("generation-bar").max, 100);
  assert.equal(page.element("status").textContent, "Baseline: Classifying markers: 25/100 (25%)");
  release();
  await generating;
  assert.equal(page.element("generation-bar").value, undefined);
  assert.ok(page.statuses.includes("Finalizing paths…"));
});

test("active map follows the completed generation, not a later selection", async () => {
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  let reads = 0;
  const page = openPage({
    ok: true, headers: {get: () => "application/x-ndjson"},
    body: {getReader: () => ({read: async () => {
      if (reads++ === 0) {
        await wait;
        return {value: new TextEncoder().encode('{"type":"complete","html":"<html></html>"}\n'), done: false};
      }
      return {done: true};
    }})},
  });
  page.element("map").value = "custom/DM6.bsp";
  const button = page.element("generate");
  const generating = button.click({currentTarget: button});
  page.element("map").value = "other.bsp";
  release();
  await generating;
  assert.equal(page.element("active-map").textContent, "DM6 - waypoints");
});

test("added routes select the same-named map and report when there is none", async () => {
  const page = openPage({
    ok: true, headers: {get: () => "text/html"},
    blob: async () => new Blob(["<html></html>"]),
  });
  page.context.fetch = async url => url === "/api/visualize" ? {
    ok: true, headers: {get: () => "text/html"}, blob: async () => new Blob(["<html></html>"]),
  } : null;
  await new Promise(resolve => setImmediate(resolve));
  vm.runInContext(`allMaps = ["dm4", "dm6"].map(name => ({name, id: name + ".bsp", label: name + ".bsp"}))`,
    page.context);
  const route = page.element("route");
  async function add(name) {
    page.element("workspace").src = undefined;
    route.files = [{name, text: async () => "route"}];
    await route.change();
    return page.element("status").textContent;
  }
  page.element("map").value = "dm6.bsp";
  await add("map_DM4 (1).qc");
  assert.equal(page.element("map").value, "dm4.bsp");
  assert.equal(page.element("active-map").textContent, "dm4 - waypoints");
  assert.match(await add("e1m1.bot"), /No map named e1m1\.bsp.*used the selected map dm4\.bsp/);
  page.element("map").value = "";
  assert.match(await add("e1m1.bot"), /No map named e1m1\.bsp.*Choose the matching map/);
  assert.equal(page.element("workspace").src, undefined);
});

test("upload updates the active map only after loading succeeds", async () => {
  const page = openPage({
    ok: true, headers: {get: () => "text/html"},
    blob: async () => new Blob(["<html></html>"]),
  });
  page.element("map").value = "custom/e1m2.bsp";
  const route = page.element("route");
  route.files = [{name: "route.bot", text: async () => "route contents"}];
  await route.change();
  assert.equal(page.element("active-map").textContent, "e1m2 - waypoints");
  assert.equal(page.element("workspace").src, "blob:viewer");
});
