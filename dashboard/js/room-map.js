import * as THREE from "three";
import { LUT } from "./colormap.js";
import { CAPACITY, HITS } from "./fusion.js";

const COLOURS = 190; // of 256: the darkest quarter would hardly stand out from the background

const vertexShader = `
  attribute vec4 surface;
  uniform float cell, pixelsPerMetre, low, high;
  uniform bool byHeight;
  uniform sampler2D scale;
  varying vec3 tint;
  void main() {
    vec4 eye = modelViewMatrix * vec4(position, 1.0);
    if (surface.w < ${HITS}.0) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      gl_PointSize = 1.0;
      return;
    }
    gl_Position = projectionMatrix * eye;
    gl_PointSize = clamp(1.7 * cell * pixelsPerMetre / -eye.z, 1.5, 48.0);
    vec3 normal = normalize(normalMatrix * surface.xyz);
    if (dot(normal, eye.xyz) > 0.0) normal = -normal;
    // Light from the upper left of the viewer, so that small shapes show.
    float light = 0.35 + 0.7 * pow(0.5 + 0.5 * dot(normal, normalize(vec3(-0.45, 0.6, 0.66))), 1.5);
    float t = clamp((high - position.y) / (high - low), 0.0, 1.0);
    vec3 colour = byHeight ? texture2D(scale, vec2((t * ${COLOURS}.0 + 0.5) / 256.0, 0.5)).rgb : vec3(0.82, 0.84, 0.86);
    tint = colour * light;
  }`;
const fragmentShader = `
  varying vec3 tint;
  void main() {
    vec2 p = gl_PointCoord - 0.5;
    if (dot(p, p) > 0.25) discard;
    gl_FragColor = vec4(tint, 1.0);
  }`;

/** Shows the fused map of one session in the phone's world frame (y up, as in three.js). */
export class RoomMap {
  constructor() {
    this.group = new THREE.Group();
    this.geometry = new THREE.BufferGeometry();
    this.positions = new THREE.BufferAttribute(new Float32Array(CAPACITY * 3), 3).setUsage(THREE.DynamicDrawUsage);
    this.surface = new THREE.BufferAttribute(new Int16Array(CAPACITY * 4), 4).setUsage(THREE.DynamicDrawUsage);
    this.geometry.setAttribute("position", this.positions);
    this.geometry.setAttribute("surface", this.surface);
    const rgba = new Uint8Array(256 * 4).fill(255);
    for (let i = 0; i < 256; i++) rgba.set(LUT.subarray(i * 3, i * 3 + 3), i * 4);
    const scale = new THREE.DataTexture(rgba, 256, 1);
    scale.needsUpdate = true;
    this.material = new THREE.ShaderMaterial({
      vertexShader, fragmentShader,
      uniforms: {
        cell: { value: 0 }, pixelsPerMetre: { value: 1 }, low: { value: 0 }, high: { value: 1 },
        byHeight: { value: true }, scale: { value: scale },
      },
    });
    const points = new THREE.Points(this.geometry, this.material);
    points.frustumCulled = false;
    const size = new THREE.Vector2();
    points.onBeforeRender = (renderer, scene, camera) => {
      this.material.uniforms.pixelsPerMetre.value = renderer.getDrawingBufferSize(size).y * camera.projectionMatrix.elements[5] / 2;
      this.material.uniformsNeedUpdate = true;
    };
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

    this.generation = 0;
    this.worker = new Worker(new URL("./fusion-worker.js", import.meta.url), { type: "module" });
    this.worker.onmessage = ({ data }) => this.receive(data);
    this.worker.onerror = (e) => { this.problem = `map failed: ${e.message}`; };
    this.cell = 0.005;
    this.clear();
  }

  /** Starts again, optionally with another cell size in metres. */
  clear(cell = this.cell) {
    this.cell = cell;
    this.material.uniforms.cell.value = cell;
    this.generation++; // results still on their way belong to the old map
    this.busy = false;
    this.used = 0;
    this.count = 0;
    this.full = false;
    this.problem = "";
    this.session = null;
    this.scaledAt = 0;
    this.correction = new THREE.Matrix4();
    this.source = "";
    this.geometry.setDrawRange(0, 0);
    this.worker.postMessage({ cell });
  }

  /** Returns true if the frame started a new map. */
  add(frame) {
    const key = `${frame.source} ${frame.replay} ${frame.session_id}`;
    const fresh = key !== this.session;
    if (fresh) {
      this.clear();
      this.session = key;
      this.source = frame.simulated ? "simulation" : frame.replay ? "iphone-replay" : "iphone";
    }
    this.phone.matrix.set(...frame.world_from_level.flat()).premultiply(this.correction);
    this.phone.matrixWorldNeedsUpdate = true;
    this.phone.visible = frame.gravity_known;
    // Without good tracking the position is a guess and would smear the map.
    if (frame.tracking !== "NORMAL") {
      this.problem = "tracking is weak";
      return fresh;
    }
    if (this.busy) return fresh;
    this.busy = true;
    const depth = frame.depth.slice();
    this.worker.postMessage({
      depth, width: frame.width, height: frame.height, intrinsics: frame.intrinsics,
      pose: frame.world_from_optical, timestamp: frame.timestamp, generation: this.generation,
    }, [depth.buffer]);
    return fresh;
  }

  receive({ generation, parts, problem, used, count, full, correction }) {
    if (generation !== this.generation) return;
    this.busy = false;
    Object.assign(this, { problem, used, count, full });
    this.correction.set(...correction.flat(), 0, 0, 0, 1);
    for (const { first, positions, surface } of parts) {
      this.positions.array.set(positions, first * 3);
      this.positions.addUpdateRange(first * 3, positions.length);
      this.surface.array.set(surface, first * 4);
      this.surface.addUpdateRange(first * 4, surface.length);
    }
    if (parts.length) this.positions.needsUpdate = this.surface.needsUpdate = true;
    this.geometry.setDrawRange(0, used);
    const now = performance.now();
    if (now - this.scaledAt > 1000) {
      this.scaledAt = now;
      this.fitHeight();
    }
  }

  /** Colours show height, so the scale follows the lowest and highest parts of the room. */
  fitHeight() {
    const heights = [], step = Math.max(1, Math.floor(this.used / 20000));
    for (let n = 0; n < this.used; n += step) {
      if (this.surface.array[n * 4 + 3] >= HITS) heights.push(this.positions.array[n * 3 + 1]);
    }
    if (heights.length < 100) return;
    heights.sort((a, b) => a - b);
    const { low, high } = this.material.uniforms;
    low.value = heights[Math.floor(heights.length * 0.01)];
    high.value = Math.max(heights[Math.floor(heights.length * 0.99)], low.value + 0.2);
  }

  /** Binary PLY in metres with z up, as robotics tools expect. With normals, for making a mesh of it. */
  toPLY() {
    const p = this.positions.array, s = this.surface.array, shown = [];
    for (let n = 0; n < this.used; n++) if (s[n * 4 + 3] >= HITS) shown.push(n);
    const header = new TextEncoder().encode([
      "ply", "format binary_little_endian 1.0", `comment source: ${this.source}`,
      "comment metres, z up, origin where the session started", `element vertex ${shown.length}`,
      ...["x", "y", "z", "nx", "ny", "nz"].map((n) => `property float ${n}`),
      ...["red", "green", "blue"].map((n) => `property uchar ${n}`), "end_header", "",
    ].join("\n"));
    const body = new DataView(new ArrayBuffer(shown.length * 27));
    const { low, high } = this.material.uniforms;
    let at = 0;
    for (const n of shown) {
      const q = n * 4, size = Math.hypot(s[q], s[q + 1], s[q + 2]);
      const values = [p[n * 3], -p[n * 3 + 2], p[n * 3 + 1], s[q] / size, -s[q + 2] / size, s[q + 1] / size];
      for (const value of values) { body.setFloat32(at, value, true); at += 4; }
      const t = Math.max(0, Math.min(1, (high.value - p[n * 3 + 1]) / (high.value - low.value)));
      const c = 3 * Math.round(t * COLOURS);
      for (let i = 0; i < 3; i++) body.setUint8(at++, LUT[c + i]);
    }
    return new Blob([header, body], { type: "application/octet-stream" });
  }
}
