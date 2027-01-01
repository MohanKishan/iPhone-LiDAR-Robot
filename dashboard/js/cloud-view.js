import * as THREE from "three";
import { OrbitControls } from "../vendor/three/OrbitControls.js";
import { LUT, lutOffset } from "./colormap.js";

// three.js wants linear colour values.
const linear = (rgb) => {
  const c = new THREE.Color().setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, THREE.SRGBColorSpace);
  return [c.r, c.g, c.b];
};
const LINEAR_LUT = new Float32Array(LUT.length);
for (let i = 0; i < LUT.length; i += 3) LINEAR_LUT.set(linear(LUT.subarray(i, i + 3)), i);
const CLASS_COLOURS = [[136, 150, 161], [70, 128, 150], [234, 90, 80], [136, 150, 161]].map(linear);
const CAPACITY = 100000;

export class CloudView {
  constructor(stage) {
    this.stage = stage;
    this.mode = "depth";
    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.setClearColor(0x0b0f12);
    stage.prepend(this.renderer.domElement);

    this.scene = new THREE.Scene();
    // Level frame (x forward, y left, z up) to three.js (x right, y up, z back).
    this.level = new THREE.Group();
    this.level.matrixAutoUpdate = false;
    this.level.matrix.set(0, -1, 0, 0, 0, 0, 1, 0, -1, 0, 0, 0, 0, 0, 0, 1);
    this.scene.add(this.level);

    this.geometry = new THREE.BufferGeometry();
    this.positions = new THREE.BufferAttribute(new Float32Array(CAPACITY * 3), 3).setUsage(THREE.DynamicDrawUsage);
    this.colours = new THREE.BufferAttribute(new Float32Array(CAPACITY * 3), 3).setUsage(THREE.DynamicDrawUsage);
    this.geometry.setAttribute("position", this.positions);
    this.geometry.setAttribute("color", this.colours);
    this.geometry.setDrawRange(0, 0);
    this.material = new THREE.PointsMaterial({ size: 2.5, sizeAttenuation: false, vertexColors: true });
    const points = new THREE.Points(this.geometry, this.material);
    points.frustumCulled = false; // the bounds change with every frame
    this.level.add(points);

    this.grid = new THREE.GridHelper(10, 20, 0x4a5963, 0x26313a);
    this.grid.position.set(0, -1, 0);
    this.scene.add(this.grid);
    this.level.add(new THREE.AxesHelper(0.4));

    this.camera = new THREE.PerspectiveCamera(55, 1, 0.02, 100);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.maxDistance = 30;
    this.reset();

    new ResizeObserver(() => this.resize()).observe(stage);
    this.renderer.setAnimationLoop(() => {
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
    });
  }

  reset() {
    this.camera.position.set(1.1, 1.3, 1.9);
    this.controls.target.set(0, -0.4, -2.2);
    this.controls.update();
  }

  resize() {
    const { clientWidth: w, clientHeight: h } = this.stage;
    if (!w || !h) return;
    this.renderer.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  show(frame, near, far) {
    this.frame = frame;
    const p = frame.points, count = Math.min(p.length / 3, CAPACITY);
    this.positions.array.set(p.subarray(0, count * 3));
    this.positions.needsUpdate = true;
    if (frame.detection.ground) this.grid.position.y = -frame.detection.ground.camera_height_m;
    this.geometry.setDrawRange(0, count);
    this.recolour(near, far);
  }

  recolour(near, far) {
    const f = this.frame;
    if (!f) return;
    const p = f.points, out = this.colours.array, [fx, fy, fz] = f.camera_forward;
    const n = Math.min(p.length, CAPACITY * 3);
    for (let i = 0; i < n; i += 3) {
      if (this.mode === "class") {
        out.set(CLASS_COLOURS[f.classes[i / 3]], i);
      } else {
        const c = lutOffset(p[i] * fx + p[i + 1] * fy + p[i + 2] * fz, near, far);
        out[i] = LINEAR_LUT[c]; out[i + 1] = LINEAR_LUT[c + 1]; out[i + 2] = LINEAR_LUT[c + 2];
      }
    }
    this.colours.needsUpdate = true;
  }

  clear() {
    this.frame = null;
    this.geometry.setDrawRange(0, 0);
  }
}
