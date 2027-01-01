import assert from "node:assert/strict";
import test from "node:test";
import { CloseUp, spread } from "../js/close-up.js";
import { relief } from "../js/relief.js";

const W = 64, H = 48, lens = { fx: 46, fy: 46 };
const frame = (z) => {
  const depth = Float32Array.from({ length: W * H }, (_, i) => z(i % W, Math.floor(i / W)));
  return { depth, uncertain: new Float32Array(W * H), state: new Uint8Array(W * H), width: W, height: H };
};

test("distances in view are found to 2 mm", () => {
  const distance = spread(frame((u) => (u < W / 2 ? 0.3 : 0.35)));
  assert.ok(Math.abs(distance(0.1) - 0.3) <= 0.0021 && Math.abs(distance(0.9) - 0.35) <= 0.0021);
  assert.equal(spread(frame(() => 0)), null);
});

test("close-up starts for near scenes only and does not flicker", () => {
  const close = new CloseUp();
  for (const [z, active, tooClose] of [[2, false, false], [1.6, false, false], [0.4, true, false], [1.6, true, false],
    [0.13, true, true], [0.16, true, true], [0.3, true, false], [1.9, false, false]]) {
    close.update(frame(() => z));
    assert.deepEqual([close.active, close.tooClose], [active, tooClose], `${z} m`);
  }
});

test("depth nearer than the lower limit also counts as too close", () => {
  const f = frame(() => 0);
  f.state.fill(3);
  const close = new CloseUp();
  close.update(f);
  assert.ok(close.tooClose);
});

test("relief is even on a flat surface and lit from the upper left", () => {
  const at = (image, u, v) => image[v * W + u];
  const flat = relief(frame(() => 0.3).depth, W, H, lens);
  assert.ok(Math.abs(at(flat, 20, 20) - at(flat, 40, 30)) < 1e-5);
  const dome = relief(frame((u, v) => 0.3 - 0.05 * Math.exp(-((u - 32) ** 2 + (v - 24) ** 2) / 100)).depth, W, H, lens);
  assert.ok(at(dome, 26, 18) > at(flat, 20, 20) && at(dome, 38, 30) < at(flat, 20, 20) - 0.15);
  assert.ok(dome.every((b) => b >= 0.29 && b <= 1));
  assert.ok(relief(new Float32Array(W * H), W, H, lens).every((b) => b === 1));
});
