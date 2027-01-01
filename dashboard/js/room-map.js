import * as THREE from "three";
import { LINEAR_LUT } from "./cloud-colours.js";

const VOXEL = 0.02; // metres
const CAPACITY = 400000;
const HITS = 3; // a point must be measured this often, which keeps out stray readings
const MAX_CANDIDATES = 3e6;
const INTERVAL_MS = 90;

/** Adds the frames of one session together in the phone's world frame (y up, as in three.js). */
export class RoomMap {
  constructor() {
    this.group = new THREE.Group();
    this.geometry = new THREE.BufferGeometry();
    const attribute = () => new THREE.BufferAttribute(new Float32Array(CAPACITY * 3), 3).setUsage(THREE.DynamicDrawUsage);
    this.positions = attribute();
    this.colours = attribute();
    this.geometry.setAttribute("position", this.positions);
    this.geometry.setAttribute("color", this.colours);
    this.material = new THREE.PointsMaterial({ size: 2, sizeAttenuation: false, vertexColors: true });
    const points = new THREE.Points(this.geometry, this.material);
    points.frustumCulled = false;
    this.group.add(points);

    // The phone: a small pyramid that opens in the viewing direction (level x).
    const [d, w, h] = [0.18, 0.07, 0.09];
    const corners = [[d, w, h], [d, -w, h], [d, -w, -h], [d, w, -h]];
    const lines = corners.flatMap((c, i) => [0, 0, 0, ...c, ...c, ...corners[(i + 1) % 4]]);
    this.phone = new THREE.LineSegments(
      new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute(lines, 3)),
      new THREE.LineBasicMaterial({ color: 0xffffff }),
    );
    this.phone.matrixAutoUpdate = false;
    this.phone.visible = false;
    this.phone.frustumCulled = false;
    this.group.add(this.phone);
    this.clear();
  }

  clear() {
    this.voxels = new Map(); // key -> index of a shown point, or minus the number of hits so far
    this.count = 0;
    this.session = null;
    this.addedAt = 0;
    this.colouredAt = 0;
    this.range = [0, 1];
    this.source = "";
    this.geometry.setDrawRange(0, 0);
  }

  get full() { return this.count >= CAPACITY || this.voxels.size >= MAX_CANDIDATES; }

  /** Returns true if the frame started a new map. */
  add(frame) {
    const key = `${frame.source} ${frame.replay} ${frame.session_id}`;
    const fresh = key !== this.session;
    if (fresh) {
      this.clear();
      this.session = key;
      this.source = frame.simulated ? "simulation" : frame.replay ? "iphone-replay" : "iphone";
    }
    const m = frame.world_from_level;
    this.phone.matrix.set(...m.flat());
    this.phone.matrixWorldNeedsUpdate = true;
    this.phone.visible = frame.gravity_known;
    const now = performance.now();
    // Without good tracking the position is a guess and would smear the map.
    if (frame.tracking !== "NORMAL" || now - this.addedAt < INTERVAL_MS) return fresh;
    this.addedAt = now;

    const first = this.count, p = frame.points, out = this.positions.array;
    for (let i = 0; i < p.length && !this.full; i += 3) {
      const a = p[i], b = p[i + 1], c = p[i + 2];
      const x = m[0][0] * a + m[0][1] * b + m[0][2] * c + m[0][3];
      const y = m[1][0] * a + m[1][1] * b + m[1][2] * c + m[1][3];
      const z = m[2][0] * a + m[2][1] * b + m[2][2] * c + m[2][3];
      // 17 bits per axis: more than a kilometre in each direction.
      const voxel = ((Math.floor(x / VOXEL) + 65536) * 131072 + Math.floor(y / VOXEL) + 65536) * 131072
        + Math.floor(z / VOXEL) + 65536;
      const seen = this.voxels.get(voxel) ?? 0;
      if (seen > 0) continue;
      if (seen > 1 - HITS) { this.voxels.set(voxel, seen - 1); continue; }
      const n = this.count++;
      this.voxels.set(voxel, n + 1);
      out[n * 3] = x; out[n * 3 + 1] = y; out[n * 3 + 2] = z;
      this.colour(n);
    }
    if (this.count > first) {
      for (const attribute of [this.positions, this.colours]) {
        attribute.addUpdateRange(first * 3, (this.count - first) * 3);
        attribute.needsUpdate = true;
      }
      this.geometry.setDrawRange(0, this.count);
    }
    if (now - this.colouredAt > 1000) this.recolour(now);
    return fresh;
  }

  colour(n) {
    const [low, high] = this.range, out = this.colours.array;
    // Bright at the top; the darkest quarter of the scale is left out, to stand out from the background.
    const t = Math.max(0, Math.min(1, (high - this.positions.array[n * 3 + 1]) / (high - low)));
    const c = 3 * ((t * 190) | 0);
    out[n * 3] = LINEAR_LUT[c]; out[n * 3 + 1] = LINEAR_LUT[c + 1]; out[n * 3 + 2] = LINEAR_LUT[c + 2];
  }

  /** Colours show height, so the scale follows the lowest and highest parts of the room. */
  recolour(now) {
    this.colouredAt = now;
    if (this.count < 100) return;
    const step = Math.max(1, Math.floor(this.count / 5000)), heights = [];
    for (let n = 0; n < this.count; n += step) heights.push(this.positions.array[n * 3 + 1]);
    heights.sort((a, b) => a - b);
    const low = heights[Math.floor(heights.length * 0.01)];
    const high = Math.max(heights[Math.floor(heights.length * 0.99)], low + 0.2);
    if (Math.abs(low - this.range[0]) < 0.03 && Math.abs(high - this.range[1]) < 0.03) return;
    this.range = [low, high];
    for (let n = 0; n < this.count; n++) this.colour(n);
    this.colours.clearUpdateRanges();
    this.colours.needsUpdate = true;
  }

  /** Binary PLY in metres with z up, as robotics tools expect. */
  toPLY() {
    const header = new TextEncoder().encode([
      "ply", "format binary_little_endian 1.0", `comment source: ${this.source}`,
      "comment metres, z up, origin where the session started", `element vertex ${this.count}`,
      ...["x", "y", "z"].map((n) => `property float ${n}`),
      ...["red", "green", "blue"].map((n) => `property uchar ${n}`), "end_header", "",
    ].join("\n"));
    const body = new DataView(new ArrayBuffer(this.count * 15));
    const p = this.positions.array, c = this.colours.array, colour = new THREE.Color();
    for (let n = 0, at = 0; n < this.count; n++, at += 15) {
      body.setFloat32(at, p[n * 3], true);
      body.setFloat32(at + 4, -p[n * 3 + 2], true);
      body.setFloat32(at + 8, p[n * 3 + 1], true);
      const hex = colour.setRGB(c[n * 3], c[n * 3 + 1], c[n * 3 + 2]).getHex();
      body.setUint8(at + 12, hex >> 16); body.setUint8(at + 13, (hex >> 8) & 255); body.setUint8(at + 14, hex & 255);
    }
    return new Blob([header, body], { type: "application/octet-stream" });
  }
}
