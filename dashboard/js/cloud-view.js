import * as THREE from "three";
import { OrbitControls } from "../vendor/three/OrbitControls.js";
import { LINEAR_LUT, linear } from "./cloud-colours.js";
import { boosted, lutOffset } from "./colormap.js";
import { DetailCloud } from "./detail-cloud.js";
import { RoomMap } from "./room-map.js";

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
    this.points = points;
    this.detail = true; // sharpen with the camera picture, if there is one
    this.dense = new DetailCloud();
    this.level.add(this.dense.points);

    this.grid = new THREE.GridHelper(10, 20, 0x4a5963, 0x26313a);
    this.grid.position.set(0, -1, 0);
    this.scene.add(this.grid);
    this.level.add(new THREE.AxesHelper(0.4));

    this.map = new RoomMap();
    this.map.group.visible = false;
    this.scene.add(this.map.group);

    this.camera = new THREE.PerspectiveCamera(55, 1, 0.005, 100);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.maxDistance = 30;
    this.controls.addEventListener("start", () => { this.moved = true; }); // the user now steers the view
    this.reset();

    new ResizeObserver(() => this.resize()).observe(stage);
    this.renderer.setAnimationLoop(() => {
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
    });
  }

  get showsMap() { return this.map.group.visible; }

  /** Switches between the newest frame and the room map. */
  showMap(on) {
    this.map.group.visible = on;
    this.level.visible = this.grid.visible = !on;
    this.reset();
  }

  /** Moves up to close objects, unless the user has already moved the view. */
  setCloseUp(on) {
    if (on === Boolean(this.closeUp)) return;
    this.closeUp = on;
    if (!this.moved && !this.showsMap) this.reset();
  }

  /** The middle of the points, in three.js axes. */
  middle() {
    const p = this.frame?.points;
    if (!p?.length) return null;
    const median = (axis) => {
      const values = [];
      for (let i = axis; i < p.length; i += 30) values.push(p[i]);
      return values.sort((a, b) => a - b)[values.length >> 1];
    };
    return new THREE.Vector3(-median(1), median(2), -median(0));
  }

  reset() {
    this.moved = false;
    const middle = this.closeUp && !this.showsMap && this.middle();
    if (middle) {
      // Beside the phone's own line of sight, where the heights become visible.
      const side = middle.clone().normalize().negate().add(new THREE.Vector3(0.5, 0.3, 1)).normalize();
      this.controls.target.copy(middle);
      this.camera.position.copy(middle).addScaledVector(side, Math.max(0.15, 0.95 * middle.length()));
      this.controls.update();
      return;
    }
    if (this.showsMap && this.map.phone.visible) {
      // From behind and above the phone, looking where it looks.
      const at = new THREE.Vector3().setFromMatrixPosition(this.map.phone.matrix);
      const forward = new THREE.Vector3().setFromMatrixColumn(this.map.phone.matrix, 0);
      this.camera.position.copy(at).addScaledVector(forward, -1.6).add(new THREE.Vector3(0, 1.3, 0));
      this.controls.target.copy(at).addScaledVector(forward, 1);
      this.controls.update();
      return;
    }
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

  /** True if the picture shows more points than the sensor measured. */
  get isDense() { return Boolean(this.detail && this.mode !== "class" && this.frame?.picture); }

  show(frame, near, far) {
    this.frame = frame;
    if (this.map.add(frame) && this.showsMap) this.reset();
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
    this.points.visible = !this.isDense;
    this.dense.points.visible = this.isDense;
    if (this.isDense) {
      if (this.dense.frame !== f) this.dense.show(f);
      this.dense.frame = f;
      const u = this.dense.uniforms;
      u.near.value = near;
      u.far.value = far;
      u.surface.value.set(...(f.surface?.plane ?? [0, 0, 0, 0]));
      u.photo.value = this.mode === "camera";
      u.pointSize.value = this.material.size * this.renderer.getPixelRatio();
      return;
    }
    const p = f.points, out = this.colours.array;
    const [fx, fy, fz, scale, shift] = f.surface ? [...f.surface.level(f), 1] : [...f.camera_forward, 1, 0];
    const n = Math.min(p.length, CAPACITY * 3);
    for (let i = 0; i < n; i += 3) {
      if (this.mode === "class") {
        out.set(CLASS_COLOURS[f.classes[i / 3]], i);
      } else {
        const value = (p[i] * fx + p[i + 1] * fy + p[i + 2] * fz - shift) * scale;
        const c = f.surface ? lutOffset(boosted((value - near) / (far - near)), 0, 1) : lutOffset(value, near, far);
        out[i] = LINEAR_LUT[c]; out[i + 1] = LINEAR_LUT[c + 1]; out[i + 2] = LINEAR_LUT[c + 2];
      }
    }
    this.colours.needsUpdate = true;
  }

  clear() {
    this.frame = null;
    this.dense.points.visible = false;
    this.geometry.setDrawRange(0, 0);
  }
}
