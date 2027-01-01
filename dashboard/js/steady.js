// Averages the depth over several frames, which removes noise without blurring. The phone may move: its
// tracked pose says where each point was in the frame before. For viewing only.
// A pixel that really changes, such as a falling item, starts again at once.
const SHARE = 0.12; // of the newest frame
const CHANGE_M = 0.006;
const JUMP_M = 0.1, JUMP_RAD = 0.2; // a larger step between two frames means lost tracking
const SAME_PIXEL = 0.03;

export class Steady {
  /** Returns measured and low-confidence depth together, averaged. */
  add(frame) {
    const { depth, uncertain, width, height, intrinsics: k, world_from_optical: pose, session_id: session } = frame;
    const out = new Float32Array(depth.length);
    for (let i = 0; i < out.length; i++) out[i] = depth[i] || uncertain[i];
    const before = this.pose, mean = this.mean;
    if (mean?.length === out.length && this.session === session && this.width === width) {
      // before from now = (world from before) inverse x (world from now)
      const r = [0, 1, 2].map((i) => [0, 1, 2].map((j) => before[0][i] * pose[0][j] + before[1][i] * pose[1][j] + before[2][i] * pose[2][j]));
      const step = [0, 1, 2].map((i) => pose[i][3] - before[i][3]);
      const t = [0, 1, 2].map((i) => before[0][i] * step[0] + before[1][i] * step[1] + before[2][i] * step[2]);
      const turn = Math.hypot(r[0][1], r[0][2], r[1][2]);
      if (Math.hypot(...t) < JUMP_M && turn < JUMP_RAD) this.blend(out, mean, width, height, k, r, t);
    }
    Object.assign(this, { mean: out, pose, session, width });
    return out;
  }

  blend(out, mean, width, height, { fx, fy, cx, cy }, r, t) {
    for (let v = 0, i = 0; v < height; v++) {
      const y = (v - cy) / fy;
      for (let u = 0; u < width; u++, i++) {
        const z = out[i];
        if (!(z > 0)) continue;
        const x = (u - cx) / fx;
        const Z = (r[2][0] * x + r[2][1] * y + r[2][2]) * z + t[2];
        if (!(Z > 0)) continue;
        const U = (((r[0][0] * x + r[0][1] * y + r[0][2]) * z + t[0]) / Z) * fx + cx;
        const V = (((r[1][0] * x + r[1][1] * y + r[1][2]) * z + t[1]) / Z) * fy + cy;
        let old;
        if (Math.abs(U - u) < SAME_PIXEL && Math.abs(V - v) < SAME_PIXEL) old = mean[i];
        else {
          const a = Math.floor(U), b = Math.floor(V);
          if (a < 0 || b < 0 || a >= width - 1 || b >= height - 1) continue;
          const j = b * width + a, p = mean[j], q = mean[j + 1], m = mean[j + width], n = mean[j + width + 1];
          if (!(p > 0 && q > 0 && m > 0 && n > 0)) continue;
          const c = U - a, d = V - b;
          old = (p * (1 - c) + q * c) * (1 - d) + (m * (1 - c) + n * c) * d;
        }
        const change = old - Z;
        if (old > 0 && Math.abs(change) < CHANGE_M) out[i] = z + change * (1 - SHARE);
      }
    }
  }
}
