// Averages the depth over several frames while the phone stands still, which removes noise without blurring.
// For viewing only. A pixel that really changes, such as a falling item, starts again at once.
const STILL_M = 0.0015, STILL_RAD = 0.003; // between two frames
const SHARE = 0.2; // of the newest frame
const CHANGE_M = 0.006;

export class Steady {
  /** Returns measured and low-confidence depth together, averaged. */
  add({ depth, uncertain, world_from_optical: pose, session_id: session }) {
    const before = this.pose, mean = this.mean?.length === depth.length && this.session === session ? this.mean : null;
    const still = mean && Math.hypot(...[0, 1, 2].map((i) => pose[i][3] - before[i][3])) < STILL_M
      && Math.hypot(...[0, 1, 2].flatMap((i) => [0, 1, 2].map((j) => pose[i][j] - before[i][j]))) < STILL_RAD * Math.SQRT2;
    const out = new Float32Array(depth.length);
    for (let i = 0; i < out.length; i++) {
      const z = depth[i] || uncertain[i], m = still ? mean[i] : 0;
      out[i] = z > 0 && m > 0 && Math.abs(z - m) < CHANGE_M ? m + (z - m) * SHARE : z;
    }
    Object.assign(this, { mean: out, pose, session });
    return out;
  }
}
