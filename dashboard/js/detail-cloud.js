import * as THREE from "three";
import { LUT } from "./colormap.js";
import { COLOUR_VALUE, SHARPEN } from "./detail.js";

const FACTOR = 2.5; // points per depth pixel in each direction: 640 x 480

/** The newest frame as a dense point cloud, sharpened with the camera picture on the graphics card. */
export class DetailCloud {
  constructor() {
    const rgba = new Uint8Array(256 * 4).fill(255);
    for (let i = 0; i < 256; i++) rgba.set(LUT.subarray(i * 3, i * 3 + 3), i * 4);
    const scale = new THREE.DataTexture(rgba, 256, 1);
    scale.needsUpdate = true;
    const u = (value) => ({ value });
    this.uniforms = {
      depthMap: u(null), camera: u(null), depthSize: u(new THREE.Vector2()), turns: u(0), scale: u(scale),
      grid: u(new THREE.Vector2()), focal: u(new THREE.Vector2()), centre: u(new THREE.Vector2()),
      levelFromOptical: u(new THREE.Matrix3()), near: u(0), far: u(1), pointSize: u(1),
      surface: u(new THREE.Vector4()), light: u(null), photo: u(false),
    };
    const material = new THREE.ShaderMaterial({
      glslVersion: THREE.GLSL3,
      uniforms: this.uniforms,
      vertexShader: `
        uniform vec2 grid, focal, centre;
        uniform mat3 levelFromOptical;
        uniform float near, far, pointSize;
        uniform sampler2D scale, light;
        uniform bool photo;
        out vec3 tint;
        ${SHARPEN}
        ${COLOUR_VALUE}
        void main() {
          int width = int(grid.x);
          vec2 uv = (vec2(gl_VertexID % width, gl_VertexID / width) + 0.5) / grid;
          float z = sharpDepth(uv);
          gl_PointSize = pointSize;
          if (z <= 0.0) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
          vec3 optical = vec3((uv * depthSize - 0.5 - centre) / focal, 1.0) * z;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(levelFromOptical * optical, 1.0);
          float t = clamp((colourValue(uv, z) - near) / (far - near), 0.0, 1.0);
          tint = textureLod(scale, vec2((t * 255.0 + 0.5) / 256.0, 0.5), 0.0).rgb;
          float lit = textureLod(light, uv, 0.0).r;
          tint = photo ? textureLod(camera, cameraAt(uv), 0.0).rgb * mix(1.0, lit, 0.5) : tint * lit;
        }`,
      fragmentShader: `
        in vec3 tint;
        out vec4 colour;
        void main() { colour = vec4(tint, 1.0); }`,
    });
    this.geometry = new THREE.BufferGeometry(); // no attributes: the shader makes the points
    this.geometry.setDrawRange(0, 0);
    this.points = new THREE.Points(this.geometry, material);
    this.points.frustumCulled = false;
    this.count = 0;
  }

  show(frame) {
    const { width, height, intrinsics: k, picture } = frame, u = this.uniforms;
    if (this.width !== width || this.height !== height) {
      Object.assign(this, { width, height });
      u.depthMap.value?.dispose();
      u.depthMap.value = new THREE.DataTexture(frame.steady, width, height, THREE.RedFormat, THREE.FloatType);
      u.light.value?.dispose();
      u.light.value = new THREE.DataTexture(frame.light, width, height, THREE.RedFormat);
      u.light.value.unpackAlignment = 1;
      u.light.value.minFilter = u.light.value.magFilter = THREE.LinearFilter;
      u.grid.value.set(Math.round(width * FACTOR), Math.round(height * FACTOR));
      u.depthSize.value.set(width, height);
      this.geometry.setDrawRange(0, u.grid.value.x * u.grid.value.y);
    }
    u.depthMap.value.image.data = frame.steady;
    u.light.value.image.data = frame.light;
    u.depthMap.value.needsUpdate = u.light.value.needsUpdate = true;
    const old = u.camera.value;
    if (!old || old.image.width !== picture.width || old.image.height !== picture.height) {
      old?.dispose();
      const texture = new THREE.Texture(picture);
      texture.flipY = false;
      texture.minFilter = THREE.LinearMipmapLinearFilter;
      u.camera.value = texture;
    }
    u.camera.value.image = picture;
    u.camera.value.needsUpdate = true;
    u.turns.value = frame.rotation_deg / 90;
    u.focal.value.set(k.fx, k.fy);
    u.centre.value.set(k.cx, k.cy);
    // level from optical = (world from level) transposed x (world from optical); both are rotations.
    const a = frame.world_from_level, b = frame.world_from_optical;
    u.levelFromOptical.value.set(...[0, 1, 2].flatMap((i) => [0, 1, 2].map((j) => a[0][i] * b[0][j] + a[1][i] * b[1][j] + a[2][i] * b[2][j])));
    this.count = Math.round(frame.total_points * FACTOR * FACTOR);
  }
}
