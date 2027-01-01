// Run with: node --test dashboard/tests/fusion.test.js
import assert from "node:assert/strict";
import { test } from "node:test";
import { Fusion, HITS } from "../js/fusion.js";

const W = 128, H = 96, K = { fx: 100, fy: 100, cx: 63.5, cy: 47.5 };
const POSE = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]];
const fusion = new Fusion(0.005);

/** Depth of a room corner: a wall at 1 m, a side wall at x = 0.4 and a floor at y = 0.3, from a camera at `pose`. */
function corner(pose) {
  const depth = new Float32Array(W * H);
  const planes = [[2, 1], [0, 0.4], [1, 0.3]]; // axis, position
  for (let i = 0; i < depth.length; i++) {
    const ray = [((i % W) - K.cx) / K.fx, (Math.floor(i / W) - K.cy) / K.fy, 1];
    const d = [0, 1, 2].map((r) => pose[r][0] * ray[0] + pose[r][1] * ray[1] + pose[r][2] * ray[2]);
    depth[i] = Math.min(...planes.map(([axis, at]) => (at - pose[axis][3]) / d[axis]).filter((t) => t > 0));
  }
  return depth;
}

function confirmed() {
  const out = [];
  for (let n = 0; n < fusion.used; n++) {
    if (fusion.surface[n * 4 + 3] >= HITS) out.push([...fusion.positions.subarray(n * 3, n * 3 + 3)]);
  }
  assert.equal(out.length, fusion.count);
  return out;
}

const distance = ([x, y, z]) => Math.min(Math.abs(z - 1), Math.abs(x - 0.4), Math.abs(y - 0.3));

test("a point appears only after it was measured often enough", () => {
  fusion.clear();
  for (let i = 1; i < HITS; i++) fusion.add(corner(POSE), W, H, K, POSE);
  assert.equal(fusion.count, 0);
  fusion.add(corner(POSE), W, H, K, POSE);
  assert.ok(confirmed().length > 5000);
  assert.ok(confirmed().every((p) => distance(p) < 0.002));
});

test("an error in the reported pose does not blur the map", () => {
  fusion.clear();
  for (let i = 0; i < HITS; i++) fusion.add(corner(POSE), W, H, K, POSE);
  const c = Math.cos(0.02), s = Math.sin(0.02);
  const wrong = [[c, 0, s, 0.01], [0, 1, 0, -0.01], [-s, 0, c, 0.012]];
  for (let i = 0; i < 10; i++) assert.equal(fusion.add(corner(POSE), W, H, K, wrong), "");
  const errors = confirmed().map(distance).sort((a, b) => a - b);
  assert.ok(errors[Math.floor(errors.length * 0.95)] < 0.003, `95 % within ${errors[Math.floor(errors.length * 0.95)]} m`);
});

test("noise does not build several layers", () => {
  fusion.clear();
  let seed = 1;
  const noise = () => { seed = (seed * 16807) % 2147483647; return (seed / 2147483647 - 0.5) * 0.016; };
  for (let i = 0; i < 20; i++) fusion.add(corner(POSE).map((z) => z + noise() * 0.5), W, H, K, POSE);
  const wall = confirmed().filter(([x, y]) => Math.abs(x) < 0.2 && Math.abs(y) < 0.2).map((p) => p[2]);
  const mean = wall.reduce((a, b) => a + b) / wall.length;
  assert.ok(Math.sqrt(wall.reduce((a, z) => a + (z - mean) ** 2, 0) / wall.length) < 0.002);
});

test("an object that moved away is removed, but missing depth removes nothing", () => {
  fusion.clear();
  const empty = corner(POSE), object = empty.slice();
  for (let v = 30; v < 60; v++) for (let u = 20; u < 50; u++) object[v * W + u] = 0.6;
  for (let i = 0; i < 8; i++) fusion.add(object, W, H, K, POSE);
  const near = () => confirmed().filter((p) => p[2] < 0.65 && p[0] < 0).length;
  const before = near();
  assert.ok(before > 300);
  const hole = empty.slice();
  for (let v = 25; v < 65; v++) for (let u = 15; u < 55; u++) hole[v * W + u] = 0;
  for (let i = 0; i < 10; i++) fusion.add(hole, W, H, K, POSE);
  assert.equal(near(), before);
  for (let i = 0; i < 10; i++) fusion.add(empty, W, H, K, POSE);
  assert.ok(near() < before * 0.02, `${near()} of ${before} left`);
});

test("says why a frame was left out", () => {
  fusion.clear();
  assert.match(fusion.add(new Float32Array(W * H), W, H, K, POSE), /no clear depth/);
});
