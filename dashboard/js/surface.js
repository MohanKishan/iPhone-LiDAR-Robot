// Finds the flat surface under close objects, such as a table, so that they can be coloured by their height
// above it. Distance from the phone hides small heights as soon as the phone is tilted.
// On a plane, 1/distance is a linear function of the pixel: 1/z = a u + b v + c.
const TOLERANCE_M = 0.006;
const SAMPLE_STEP = 5;
const FOUND = 0.3, LOST = 0.2; // share of the samples on the surface
const BLEND = 0.15; // of the newest frame's surface
const KEEP = 1.25; // another surface must be this much larger to take over

/** Least squares for a symmetric 3 x 3 system, or null if the points lie on a line. */
function solve([uu, uv, u, vv, v, n], [x, y, z]) {
  const A = vv * n - v * v, B = v * u - uv * n, C = uv * v - vv * u;
  const det = uu * A + uv * B + u * C;
  if (Math.abs(det) < 1e-9 * uu * vv * n) return null;
  return [
    (A * x + B * y + C * z) / det,
    (B * x + (uu * n - u * u) * y + (uv * u - uu * v) * z) / det,
    (C * x + (uv * u - uu * v) * y + (uu * vv - uv * uv) * z) / det,
  ];
}

export class Surface {
  constructor() { this.plane = null; this.found = false; }

  /** [a, b, c, 1/|normal|], with which height = (1 - z (a u + b v + c)) / |normal|. */
  static of([a, b, c], k) { return [a, b, c, 1 / Math.hypot(a * k.fx, b * k.fy, a * k.cx + b * k.cy + c)]; }

  height(z, u, v) {
    const [a, b, c, scale] = this.plane;
    return (1 - z * (a * u + b * v + c)) * scale;
  }

  /** The surface stays where it is in the room while the phone moves. */
  follow({ intrinsics: k, world_from_optical: now }) {
    const before = this.pose;
    this.pose = now;
    if (!this.plane || !before || !now) return;
    const [a, b, c] = this.plane, n = [a * k.fx, b * k.fy, a * k.cx + b * k.cy + c];
    const world = [0, 1, 2].map((i) => before[i][0] * n[0] + before[i][1] * n[1] + before[i][2] * n[2]);
    const s = 1 + world.reduce((sum, w, i) => sum + w * (before[i][3] - now[i][3]), 0);
    if (!(s > 0.1)) { this.plane = null; return; }
    const [x, y, z] = [0, 1, 2].map((j) => (now[0][j] * world[0] + now[1][j] * world[1] + now[2][j] * world[2]) / s);
    const p = [x / k.fx, y / k.fy];
    this.plane = Surface.of([...p, z - p[0] * k.cx - p[1] * k.cy], k);
  }

  /** depth: metres, 0 where unknown. Looks only inside area. Returns whether there is a surface. */
  find(depth, frame, [x0, y0, x1, y1] = [0, 0, 1, 1]) {
    const { width, height, intrinsics: k } = frame;
    this.follow(frame);
    const points = [];
    for (let v = Math.floor(y0 * height); v < y1 * height && v < height; v += SAMPLE_STEP) {
      for (let u = Math.floor(x0 * width); u < x1 * width && u < width; u += SAMPLE_STEP) {
        const z = depth[v * width + u];
        if (z > 0) points.push([u, v, z]);
      }
    }
    if (points.length < 60) { this.plane = null; return (this.found = false); }

    const count = (p) => {
      let n = 0;
      for (const [u, v, z] of points) if (Math.abs(1 - z * (p[0] * u + p[1] * v + p[2])) * p[3] < TOLERANCE_M) n++;
      return n;
    };
    const fit = (chosen) => {
      const m = [0, 0, 0, 0, 0, 0], r = [0, 0, 0];
      for (const [u, v, z] of chosen) {
        const w = 1 / z;
        m[0] += u * u; m[1] += u * v; m[2] += u; m[3] += v * v; m[4] += v; m[5]++;
        r[0] += u * w; r[1] += v * w; r[2] += w;
      }
      const p = solve(m, r);
      return p && Surface.of(p, k);
    };
    const refine = (p) => {
      for (let i = 0; i < 3 && p; i++) {
        const on = points.filter(([u, v, z]) => Math.abs(1 - z * (p[0] * u + p[1] * v + p[2])) * p[3] < TOLERANCE_M);
        p = (on.length > 20 && fit(on)) || p;
      }
      return p;
    };

    const old = this.plane && refine(this.plane), oldCount = old ? count(old) : 0;
    let best = null, most = 0;
    for (let i = 0; i < (this.found ? 15 : 80); i++) {
      const pick = () => points[(Math.random() * points.length) | 0];
      const p = fit([pick(), pick(), pick()]);
      const n = p ? count(p) : 0;
      if (n > most) { most = n; best = p; }
    }
    if (best) { best = refine(best); most = count(best); }
    const keep = old && most < KEEP * oldCount;
    const steady = this.plane;
    this.plane = keep ? Surface.of([0, 1, 2].map((i) => steady[i] + (old[i] - steady[i]) * BLEND), k) : best;
    this.found = Boolean(this.plane) && (keep ? oldCount : most) > (this.found ? LOST : FOUND) * points.length;
    if (!this.found) this.plane = null;
    if (this.found) {
      const raised = points.map(([u, v, z]) => this.height(z, u, v)).filter((h) => h > TOLERANCE_M).sort((a, b) => a - b);
      this.top = raised.length > 0.01 * points.length ? raised[Math.floor(0.9 * raised.length)] : 0;
    }
    return this.found;
  }

  /** The surface for points in the level frame: value = (n . p - 1) scale, which is minus the height. */
  level(frame) {
    const [a, b, c, scale] = this.plane, k = frame.intrinsics;
    const n = [a * k.fx, b * k.fy, a * k.cx + b * k.cy + c], A = frame.world_from_level, B = frame.world_from_optical;
    const world = [0, 1, 2].map((i) => B[i][0] * n[0] + B[i][1] * n[1] + B[i][2] * n[2]);
    return [...[0, 1, 2].map((j) => A[0][j] * world[0] + A[1][j] * world[1] + A[2][j] * world[2]), scale];
  }
}
