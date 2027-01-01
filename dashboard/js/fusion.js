// Fuses depth frames into one thin surface. No three.js here, so Node can run it too.

export const CAPACITY = 3_000_000; // surface points, including those not confirmed yet
export const HITS = 3; // a point must be measured this often, which keeps out stray readings
const SLOTS = 2 ** 23;
const MAX_WEIGHT = 50; // later measurements still count, so the map can follow small drift
const UNIT = 32767;
const BLOCK = 4096; // points per upload block
const ALIGN_STEP = 3; // every third pixel in both directions is enough to align a frame
const MIN_MATCHES = 400;
const MAX_TURN = 0.1; // radians and metres. A larger correction is a mismatch, not a small pose error.
const MAX_SHIFT = 0.1;
const NOISE = 0.01; // metres. Measurements this close along the surface normal are of the same surface.

export class Fusion {
  constructor(cell) {
    this.keys = new Float64Array(SLOTS); // 0 = free
    this.slots = new Int32Array(SLOTS);
    this.positions = new Float32Array(CAPACITY * 3);
    this.surface = new Int16Array(CAPACITY * 4); // unit normal x, y, z and the number of hits
    this.dirty = new Uint8Array(Math.ceil(CAPACITY / BLOCK));
    this.boxes = new Float32Array(this.dirty.length * 6); // bounds of each block: low x, y, z, high x, y, z
    this.clear(cell);
  }

  clear(cell = this.cell) {
    this.cell = cell;
    // Search order along the normal, in cells, so that noise does not build a second layer.
    this.layers = [0];
    for (let i = 1; i <= Math.max(2, Math.ceil(NOISE / cell)); i++) this.layers.push(i, -i);
    if (this.used) this.keys.fill(0);
    this.used = 0; // points stored
    this.count = 0; // points confirmed
    this.dirty.fill(0);
    for (let i = 0; i < this.boxes.length; i++) this.boxes[i] = i % 6 < 3 ? Infinity : -Infinity;
    this.correction = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]; // from ARKit's world to the map
  }

  get full() { return this.used >= CAPACITY; }

  /** Index of the point in this cell, or the free slot for it as -1 - slot. */
  find(key, x, y, z) {
    let h = Math.imul(x, 73856093) ^ Math.imul(y, 19349663) ^ Math.imul(z, 83492791);
    h = Math.imul(h ^ (h >>> 15), 0x2c1b3c6d);
    let slot = (h ^ (h >>> 13)) & (SLOTS - 1);
    while (this.keys[slot] !== 0) {
      if (this.keys[slot] === key) return this.slots[slot];
      slot = (slot + 1) & (SLOTS - 1);
    }
    return -1 - slot;
  }

  /**
   * depth: metres, 0 = invalid. pose: 4x4, world from optical (x right, y down, z forward).
   * Returns why the frame was left out, or an empty string.
   */
  add(depth, width, height, k, pose) {
    if (this.measure(depth, width, height, k) < MIN_MATCHES) return "no clear depth in view";
    const start = multiply(this.correction, pose);
    this.project(width, height, k, start);
    const moved = this.align(width, height, start);
    if (!moved) return "view does not fit the map";
    this.correction = multiply(moved, this.correction);
    const at = multiply(moved, start);
    this.carve(depth, width, height, k, at);
    const { points: p, normals: m } = this;
    const [[a, b, c, tx], [d, e, f, ty], [g, h, l, tz]] = at;
    for (let i = 0; i < p.length; i += 3) {
      const nx = m[i], ny = m[i + 1], nz = m[i + 2];
      if (nz === 0) continue;
      const x = p[i], y = p[i + 1], z = p[i + 2];
      this.fuse(a * x + b * y + c * z + tx, d * x + e * y + f * z + ty, g * x + h * y + l * z + tz,
        a * nx + b * ny + c * nz, d * nx + e * ny + f * nz, g * nx + h * ny + l * nz);
    }
    return "";
  }

  /** Points and unit normals in the camera's frame. A normal of zero marks a pixel that is not used. Returns the number used. */
  measure(depth, width, height, { fx, fy, cx, cy }) {
    if (this.points?.length !== depth.length * 3) {
      this.points = new Float32Array(depth.length * 3);
      this.normals = new Float32Array(depth.length * 3);
    }
    const { points: p, normals: m } = this;
    m.fill(0);
    let used = 0;
    for (let v = 0, i = 0; v < height; v++) {
      const ry = (v - cy) / fy;
      for (let u = 0; u < width; u++, i++) {
        const z = depth[i];
        p[i * 3] = ((u - cx) / fx) * z; p[i * 3 + 1] = ry * z; p[i * 3 + 2] = z;
      }
    }
    for (let v = 1; v < height - 1; v++) {
      for (let u = 1; u < width - 1; u++) {
        const i = v * width + u, z = depth[i];
        const l = i - 1, r = i + 1, o = i - width, n = i + width;
        if (z === 0 || depth[l] === 0 || depth[r] === 0 || depth[o] === 0 || depth[n] === 0) continue;
        // At an edge the sensor reports depths between the two surfaces. They belong to neither.
        const step = 0.04 * z;
        if (Math.abs(depth[r] - depth[l]) > step || Math.abs(depth[n] - depth[o]) > step) continue;
        const ax = p[r * 3] - p[l * 3], ay = p[r * 3 + 1] - p[l * 3 + 1], az = p[r * 3 + 2] - p[l * 3 + 2];
        const bx = p[o * 3] - p[n * 3], by = p[o * 3 + 1] - p[n * 3 + 1], bz = p[o * 3 + 2] - p[n * 3 + 2];
        const nx = ay * bz - az * by, ny = az * bx - ax * bz, nz = ax * by - ay * bx;
        const size = Math.sqrt(nx * nx + ny * ny + nz * nz);
        const x = p[i * 3], y = p[i * 3 + 1];
        // Towards the camera, and not seen almost edge-on: that is measured badly.
        if (!(-(nx * x + ny * y + nz * z) > 0.2 * size * Math.sqrt(x * x + y * y + z * z))) continue;
        m[i * 3] = nx / size; m[i * 3 + 1] = ny / size; m[i * 3 + 2] = nz / size;
        used++;
      }
    }
    return used;
  }

  /** Calls back with (point, pixel, camera z) for every confirmed point inside the picture. */
  visible(width, height, { fx, fy, cx, cy }, [[a, b, c, tx], [d, e, f, ty], [g, h, l, tz]], callback) {
    const { positions: p, surface: s, boxes } = this;
    for (let block = 0; block * BLOCK < this.used; block++) {
      // Skip blocks that lie outside one side of the view.
      const q = block * 6, hx = (boxes[q + 3] - boxes[q]) / 2, hy = (boxes[q + 4] - boxes[q + 1]) / 2, hz = (boxes[q + 5] - boxes[q + 2]) / 2;
      const ox = boxes[q] + hx - tx, oy = boxes[q + 1] + hy - ty, oz = boxes[q + 2] + hz - tz, radius = Math.hypot(hx, hy, hz);
      const X = a * ox + d * oy + g * oz, Y = b * ox + e * oy + h * oz, Z = c * ox + f * oy + l * oz;
      if (Z < -radius || Math.abs(X) > ((Z + radius) * width) / fx + radius || Math.abs(Y) > ((Z + radius) * height) / fy + radius) continue;
      for (let n = block * BLOCK, end = Math.min(n + BLOCK, this.used); n < end; n++) {
        if (s[n * 4 + 3] < HITS) continue;
        const x = p[n * 3] - tx, y = p[n * 3 + 1] - ty, w = p[n * 3 + 2] - tz;
        const z = c * x + f * y + l * w;
        if (z < 0.05) continue;
        const u = Math.round(((a * x + d * y + g * w) / z) * fx + cx), v = Math.round(((b * x + e * y + h * w) / z) * fy + cy);
        if (u >= 0 && v >= 0 && u < width && v < height) callback(n, v * width + u, z);
      }
    }
  }

  /** The nearest map point for every pixel. */
  project(width, height, k, pose) {
    if (this.nearest?.length !== width * height) {
      this.nearest = new Int32Array(width * height);
      this.nearestZ = new Float32Array(width * height);
    }
    const { nearest, nearestZ } = this;
    nearest.fill(-1);
    nearestZ.fill(Infinity);
    this.visible(width, height, k, pose, (n, pixel, z) => {
      if (z < nearestZ[pixel]) { nearestZ[pixel] = z; nearest[pixel] = n; }
    });
  }

  /**
   * ARKit's pose is off by a degree or so while the phone moves, which would blur the map.
   * Finds the small motion that puts the frame onto the map (point-to-plane ICP).
   * Returns null if the frame contradicts the map.
   */
  align(width, height, pose) {
    const { points, normals, nearest, positions: p, surface: s } = this;
    let motion = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]];
    const H = new Float64Array(36), r = new Float64Array(6), J = new Float64Array(6);
    for (let round = 0; round < 7; round++) {
      const [[a, b, c, tx], [d, e, f, ty], [g, h, l, tz]] = multiply(motion, pose);
      const limit = round < 3 ? 0.08 : 0.04;
      H.fill(0); r.fill(0);
      let matches = 0, far = 0;
      for (let v = 1; v < height - 1; v += ALIGN_STEP) {
        for (let u = 1; u < width - 1; u += ALIGN_STEP) {
          const i = v * width + u, n = nearest[i];
          if (n < 0 || normals[i * 3 + 2] === 0) continue;
          const X = points[i * 3], Y = points[i * 3 + 1], Z = points[i * 3 + 2];
          // Relative to the camera, which keeps turning and shifting apart.
          const x = a * X + b * Y + c * Z, y = d * X + e * Y + f * Z, z = g * X + h * Y + l * Z;
          const dx = p[n * 3] - x - tx, dy = p[n * 3 + 1] - y - ty, dz = p[n * 3 + 2] - z - tz;
          if (dx * dx + dy * dy + dz * dz > limit * limit) { far++; continue; }
          const nx = s[n * 4] / UNIT, ny = s[n * 4 + 1] / UNIT, nz = s[n * 4 + 2] / UNIT;
          const q = i * 3, N = normals;
          if ((a * N[q] + b * N[q + 1] + c * N[q + 2]) * nx + (d * N[q] + e * N[q + 1] + f * N[q + 2]) * ny
            + (g * N[q] + h * N[q + 1] + l * N[q + 2]) * nz < 0.8) continue;
          const error = dx * nx + dy * ny + dz * nz;
          const w = 1 / (1 + (error / 0.01) ** 2);
          J[0] = y * nz - z * ny; J[1] = z * nx - x * nz; J[2] = x * ny - y * nx;
          J[3] = nx; J[4] = ny; J[5] = nz;
          for (let row = 0; row < 6; row++) {
            r[row] += w * J[row] * error;
            for (let column = row; column < 6; column++) H[row * 6 + column] += w * J[row] * J[column];
          }
          matches++;
        }
      }
      // A new part of the room: nothing to compare with, so trust the pose.
      if (matches < MIN_MATCHES) return round === 0 && far > 4 * MIN_MATCHES ? null : motion;
      // Pulls directions that the surfaces do not fix, such as along a bare wall, towards no motion.
      for (let row = 0; row < 6; row++) {
        H[row * 7] += 0.01 * matches;
        for (let column = 0; column < row; column++) H[row * 6 + column] = H[column * 6 + row];
      }
      const x = solve(H, r);
      // Turn about the camera, then shift.
      const turn = rotation(x[0], x[1], x[2]);
      const move = turn.map((line, row) => [...line, [tx, ty, tz][row] + x[3 + row] - line[0] * tx - line[1] * ty - line[2] * tz]);
      motion = multiply(move, motion);
    }
    const cosine = (motion[0][0] + motion[1][1] + motion[2][2] - 1) / 2;
    const now = multiply(motion, pose);
    const shift = Math.hypot(now[0][3] - pose[0][3], now[1][3] - pose[1][3], now[2][3] - pose[2][3]);
    return Math.acos(Math.min(1, cosine)) > MAX_TURN || shift > MAX_SHIFT ? null : motion;
  }

  /** Takes away points that the sensor now looks through: people who moved on, and stray readings. */
  carve(depth, width, height, k, pose) {
    const { surface: s, normals } = this;
    this.visible(width, height, k, pose, (n, pixel, z) => {
      // Only a measured surface behind the point counts. Missing depth says nothing.
      if (normals[pixel * 3 + 2] === 0 || z > depth[pixel] - Math.max(0.05, 0.05 * z)) return;
      const hits = Math.max(0, Math.min(s[n * 4 + 3], 12) - 3);
      s[n * 4 + 3] = hits;
      if (hits < HITS) this.count--;
      this.dirty[(n / BLOCK) | 0] = 1;
    });
  }

  fuse(x, y, z, nx, ny, nz) {
    const { cell, positions: p, surface: s } = this;
    let free = 0;
    for (const layer of this.layers) {
      const t = layer * cell;
      const i = Math.floor((x + nx * t) / cell), j = Math.floor((y + ny * t) / cell), k = Math.floor((z + nz * t) / cell);
      // 17 bits per axis: more than 300 m in each direction.
      const key = ((i + 65536) * 131072 + j + 65536) * 131072 + k + 65536;
      const n = this.find(key, i, j, k);
      if (n < 0) {
        if (layer === 0) { free = -1 - n; this.keyHere = key; }
        continue;
      }
      const q = n * 4, hits = s[q + 3];
      if (s[q] * nx + s[q + 1] * ny + s[q + 2] * nz < 0.5 * UNIT) {
        if (layer === 0) return; // the other side of a thin object, or a corner
        continue;
      }
      const m = n * 3, weight = 1 / (Math.min(hits, MAX_WEIGHT) + 1);
      p[m] += (x - p[m]) * weight; p[m + 1] += (y - p[m + 1]) * weight; p[m + 2] += (z - p[m + 2]) * weight;
      const ax = s[q] + (nx * UNIT - s[q]) * weight, ay = s[q + 1] + (ny * UNIT - s[q + 1]) * weight, az = s[q + 2] + (nz * UNIT - s[q + 2]) * weight;
      const scale = UNIT / Math.hypot(ax, ay, az);
      s[q] = Math.round(ax * scale); s[q + 1] = Math.round(ay * scale); s[q + 2] = Math.round(az * scale);
      if (hits < UNIT) s[q + 3] = hits + 1;
      if (hits + 1 === HITS) this.count++;
      this.touch(n, p[m], p[m + 1], p[m + 2]);
      return;
    }
    if (this.full) return;
    const n = this.used++;
    this.keys[free] = this.keyHere;
    this.slots[free] = n;
    p.set([x, y, z], n * 3);
    s.set([nx * UNIT, ny * UNIT, nz * UNIT, 1], n * 4);
    this.touch(n, x, y, z);
  }

  touch(n, x, y, z) {
    const block = (n / BLOCK) | 0, q = block * 6, b = this.boxes;
    this.dirty[block] = 1;
    if (x < b[q]) b[q] = x;
    if (y < b[q + 1]) b[q + 1] = y;
    if (z < b[q + 2]) b[q + 2] = z;
    if (x > b[q + 3]) b[q + 3] = x;
    if (y > b[q + 4]) b[q + 4] = y;
    if (z > b[q + 5]) b[q + 5] = z;
  }

  /** Calls back with (first point, number of points) for every part that changed since the last call. */
  flush(callback) {
    const blocks = Math.ceil(this.used / BLOCK);
    for (let i = 0; i < blocks; i++) {
      if (!this.dirty[i]) continue;
      let end = i;
      while (end < blocks && this.dirty[end]) this.dirty[end++] = 0;
      callback(i * BLOCK, Math.min(end * BLOCK, this.used) - i * BLOCK);
      i = end;
    }
  }
}

/** Product of two rigid motions, given as 3x4 or 4x4 rows. Returns 3x4. */
function multiply(a, b) {
  return [0, 1, 2].map((i) => [0, 1, 2, 3].map((j) =>
    a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j] + (j === 3 ? a[i][3] : 0)));
}

function rotation(x, y, z) {
  const angle = Math.hypot(x, y, z);
  if (angle < 1e-12) return [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
  x /= angle; y /= angle; z /= angle;
  const c = Math.cos(angle), s = Math.sin(angle), t = 1 - c;
  return [
    [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
    [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
    [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
  ];
}

/** Solves the symmetric positive definite 6x6 system by Cholesky factorisation. */
function solve(H, r) {
  const L = new Float64Array(36), x = new Float64Array(6);
  for (let i = 0; i < 6; i++) {
    for (let j = 0; j <= i; j++) {
      let sum = H[i * 6 + j];
      for (let k = 0; k < j; k++) sum -= L[i * 6 + k] * L[j * 6 + k];
      L[i * 6 + j] = i === j ? Math.sqrt(sum) : sum / L[j * 7];
    }
  }
  for (let i = 0; i < 6; i++) {
    let sum = r[i];
    for (let k = 0; k < i; k++) sum -= L[i * 6 + k] * x[k];
    x[i] = sum / L[i * 7];
  }
  for (let i = 5; i >= 0; i--) {
    let sum = x[i];
    for (let k = i + 1; k < 6; k++) sum -= L[k * 6 + i] * x[k];
    x[i] = sum / L[i * 7];
  }
  return x;
}
