import assert from "node:assert/strict";
import test from "node:test";
import { Steady } from "../js/steady.js";
import { Surface } from "../js/surface.js";

const W = 128, H = 96, k = { fx: 92, fy: 92, cx: 63.5, cy: 47.5 };
const tilt = 0.6, n = [0, Math.sin(tilt), Math.cos(tilt)], far = 0.3; // table: n . P = far
/** A tilted table with a 40 mm high box on it, and nothing but distant floor beyond its edge. */
function scene(box = 0.04, noise = 0) {
  const depth = new Float32Array(W * H);
  for (let v = 0; v < H; v++) {
    for (let u = 0; u < W; u++) {
      const q = n[0] * (u - k.cx) / k.fx + n[1] * (v - k.cy) / k.fy + n[2];
      const raised = u > 50 && u < 75 && v > 40 && v < 60 ? box : 0;
      depth[v * W + u] = (v < 20 ? 0.9 : (far - raised) / q) + (Math.random() - 0.5) * noise;
    }
  }
  return depth;
}
const view = { width: W, height: H, intrinsics: k };

test("height above a tilted table, not distance from the phone", () => {
  const surface = new Surface();
  for (let i = 0; i < 5; i++) assert.ok(surface.find(scene(0.04, 0.003), view));
  const depth = scene();
  const at = (u, v) => surface.height(depth[v * W + u], u, v);
  assert.ok(Math.abs(at(60, 50) - 0.04) < 0.002, `${at(60, 50)}`);
  for (const [u, v] of [[10, 30], [110, 30], [10, 90], [110, 90]]) assert.ok(Math.abs(at(u, v)) < 0.002);
  assert.ok(Math.abs(surface.top - 0.04) < 0.004, `${surface.top}`);
});

test("the same height in the level frame", () => {
  const surface = new Surface();
  surface.find(scene(), view);
  const c = Math.cos(0.4), s = Math.sin(0.4);
  const optical = [[0, 0, 1, 5], [-c, s, 0, 6], [-s, -c, 0, 7], [0, 0, 0, 1]];
  const level = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
  const m = surface.level({ intrinsics: k, world_from_level: level, world_from_optical: optical });
  const z = scene()[50 * W + 60], P = [(60 - k.cx) / k.fx * z, (50 - k.cy) / k.fy * z, z];
  const p = [0, 1, 2].map((i) => optical[i][0] * P[0] + optical[i][1] * P[1] + optical[i][2] * P[2]);
  assert.ok(Math.abs(-(m[0] * p[0] + m[1] * p[1] + m[2] * p[2] - 1) * m[3] - 0.04) < 0.002);
});

test("no surface in clutter or without depth", () => {
  const surface = new Surface();
  assert.equal(surface.find(new Float32Array(W * H), view), false);
  assert.equal(surface.find(Float32Array.from({ length: W * H }, () => 0.2 + Math.random()), view), false);
});

test("averaging needs a phone that stands still, and lets real changes through", () => {
  const pose = (x) => [[1, 0, 0, x], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]];
  const steady = new Steady(), zero = new Float32Array(1);
  const add = (z, x = 0) => steady.add({ depth: Float32Array.of(z), uncertain: zero, world_from_optical: pose(x), session_id: 1 })[0];
  add(0.3);
  assert.ok(Math.abs(add(0.305) - 0.301) < 1e-6);
  assert.ok(Math.abs(add(0.25) - 0.25) < 1e-6, "an item arrives");
  assert.ok(Math.abs(add(0.254, 0.01) - 0.254) < 1e-6, "the phone moved");
  assert.equal(add(0, 0.01), 0);
});
