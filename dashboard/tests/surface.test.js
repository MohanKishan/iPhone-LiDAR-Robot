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

test("the surface keeps its place while the phone moves", () => {
  const at = (z) => [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, z], [0, 0, 0, 1]];
  const surface = new Surface();
  surface.find(new Float32Array(W * H).fill(0.3), { ...view, world_from_optical: at(0) });
  surface.follow({ ...view, world_from_optical: at(0.05) }); // 50 mm nearer
  assert.ok(Math.abs(surface.height(0.25, 30, 20)) < 1e-6 && Math.abs(surface.height(0.22, 90, 70) - 0.03) < 1e-6);
});

test("averaging follows a moving phone and lets real changes through", () => {
  const steady = new Steady(), lens = { fx: 20, fy: 20, cx: 7.5, cy: 5.5 };
  const pose = (x, z) => [[1, 0, 0, x], [0, 1, 0, 0], [0, 0, 1, z], [0, 0, 0, 1]];
  const add = (z, x = 0, forward = 0) => steady.add({
    depth: new Float32Array(16 * 12).fill(z), uncertain: new Float32Array(16 * 12), width: 16, height: 12,
    intrinsics: lens, world_from_optical: pose(x, forward), session_id: 1,
  })[6 * 16 + 8];
  const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-5, `${a} is not ${b}`);
  add(0.3);
  near(add(0.305), 0.3006);
  near(add(0.25), 0.25); // an item arrives
  near(add(0.255, 0.01), 0.2506); // the phone moved sideways
  near(add(0.2456, 0.01, 0.01), 0.2406 + 0.12 * 0.005); // and forward
  near(add(0), 0);
});
