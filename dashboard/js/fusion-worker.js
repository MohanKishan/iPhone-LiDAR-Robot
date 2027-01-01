// Builds the room map away from the page's own thread, so that the live view never waits for it.
import { Fusion } from "./fusion.js";

const MAX_TURNING = 60 / 57.3; // radians per second. Depth and pose disagree while the phone turns fast.
let fusion = null;
let previous = null;

function turnsFast({ pose, timestamp }) {
  const last = previous;
  previous = { pose, timestamp };
  if (!last || timestamp <= last.timestamp) return false;
  let trace = 0;
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) trace += pose[i][j] * last.pose[i][j];
  return Math.acos(Math.max(-1, Math.min(1, (trace - 1) / 2))) / (timestamp - last.timestamp) > MAX_TURNING;
}

onmessage = ({ data }) => {
  if (data.cell) {
    if (fusion) fusion.clear(data.cell);
    else fusion = new Fusion(data.cell);
    previous = null;
    return;
  }
  const { depth, width, height, intrinsics, pose, generation } = data;
  const problem = turnsFast(data) ? "move slower" : fusion.add(depth, width, height, intrinsics, pose);
  const parts = [], buffers = [];
  fusion.flush((first, count) => {
    const positions = fusion.positions.slice(first * 3, (first + count) * 3);
    const surface = fusion.surface.slice(first * 4, (first + count) * 4);
    parts.push({ first, positions, surface });
    buffers.push(positions.buffer, surface.buffer);
  });
  postMessage({
    generation, parts, problem, used: fusion.used, count: fusion.count, full: fusion.full, correction: fusion.correction,
  }, buffers);
};
