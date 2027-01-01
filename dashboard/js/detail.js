// Draws depth finer than the LiDAR measures it. Every output pixel takes the weighted mean of the
// depth pixels around it, and the camera picture decides which of them lie on the same surface.
// The result is an estimate for the eye: obstacle detection and distances never use it.
import { LOW_BOOST, LUT, SURFACE_PLACE } from "./colormap.js";

/** GLSL ES 3.00. What a depth is coloured by: the distance, or minus the height above a surface (see surface.js). */
export const COLOUR_VALUE = `
  uniform vec4 surface;
  float colourValue(vec2 uv, float z) {
    return surface.w > 0.0 ? (z * dot(surface.xyz, vec3(uv * depthSize - 0.5, 1.0)) - 1.0) * surface.w : z;
  }
  float colourPlace(vec2 uv, float z, float near, float far) {
    float t = clamp((colourValue(uv, z) - near) / (far - near), 0.0, 1.0);
    return surface.w > 0.0 ? ${SURFACE_PLACE} * (1.0 - pow(1.0 - t, ${LOW_BOOST})) : t;
  }`;

/** GLSL ES 3.00. Needs the uniforms below; `uv` runs over the upright image from its top left corner. */
export const SHARPEN = `
  uniform highp sampler2D depthMap;
  uniform sampler2D camera;
  uniform vec2 depthSize;
  uniform int turns;

  // The camera picture is still in the sensor's orientation; the depth map has been turned upright.
  vec2 cameraAt(vec2 uv) {
    if (turns == 1) return vec2(uv.y, 1.0 - uv.x);
    if (turns == 2) return 1.0 - uv;
    if (turns == 3) return vec2(1.0 - uv.y, uv.x);
    return uv;
  }

  // Metres, or 0 where nothing was measured.
  float sharpDepth(vec2 uv) {
    vec2 p = uv * depthSize - 0.5;
    ivec2 centre = ivec2(floor(p + 0.5)), last = ivec2(depthSize) - 1;
    if (texelFetch(depthMap, clamp(centre, ivec2(0), last), 0).r <= 0.0) return 0.0;
    vec3 here = textureLod(camera, cameraAt(uv), 0.0).rgb;
    float depths[25], weights[25], best = 0.0, surface = 0.0;
    for (int i = 0; i < 25; i++) {
      ivec2 q = centre + ivec2(i % 5, i / 5) - 2;
      float z = any(lessThan(q, ivec2(0))) || any(greaterThan(q, last)) ? 0.0 : texelFetch(depthMap, q, 0).r;
      vec2 offset = vec2(q) - p;
      vec3 change = textureLod(camera, cameraAt((vec2(q) + 0.5) / depthSize), 1.0).rgb - here;
      float weight = z > 0.0 ? exp(-dot(offset, offset) / 1.2 - dot(change, change) / 0.012) : 0.0;
      depths[i] = z;
      weights[i] = weight;
      if (weight > best) { best = weight; surface = z; }
    }
    // Never a depth between two surfaces: only neighbours on the same one count.
    float sum = 0.0, total = 0.0;
    for (int i = 0; i < 25; i++) {
      if (abs(depths[i] - surface) > 0.04 * surface) continue;
      sum += weights[i] * depths[i];
      total += weights[i];
    }
    return total > 0.0 ? sum / total : texelFetch(depthMap, clamp(centre, ivec2(0), last), 0).r;
  }`;

const vertexShader = `#version 300 es
  out vec2 uv;
  void main() {
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.0;
    uv = vec2(corner.x, 1.0 - corner.y);
    gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0);
  }`;
const fragmentShader = `#version 300 es
  precision highp float;
  in vec2 uv;
  out vec4 colour;
  uniform sampler2D brightness, scale;
  uniform float near, far;
  uniform bool mixed;
  ${SHARPEN}
  ${COLOUR_VALUE}
  void main() {
    float z = sharpDepth(uv);
    if (z <= 0.0) {
      vec2 pixel = floor(uv * depthSize);
      colour = vec4(mod(pixel.x + pixel.y, 4.0) < 2.0 ? vec3(30.0, 38.0, 44.0) / 255.0 : vec3(75.0, 89.0, 99.0) / 255.0, 1.0);
      return;
    }
    float t = colourPlace(uv, z, near, far);
    colour = vec4(texture(scale, vec2((t * 255.0 + 0.5) / 256.0, 0.5)).rgb * texture(brightness, uv).r, 1.0);
    if (mixed) {
      float lit = mix(0.6, 1.2, texture(brightness, uv).r);
      colour.rgb = mix(texture(camera, cameraAt(uv)).rgb * lit, colour.rgb, 0.45);
    }
  }`;

export class DetailPainter {
  constructor() {
    this.canvas = new OffscreenCanvas(1, 1);
    const gl = (this.gl = this.canvas.getContext("webgl2", { antialias: false }));
    if (!gl) throw new Error("no WebGL 2");
    const program = gl.createProgram();
    for (const [type, source] of [[gl.VERTEX_SHADER, vertexShader], [gl.FRAGMENT_SHADER, fragmentShader]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    gl.useProgram(program);
    gl.bindVertexArray(gl.createVertexArray());
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    this.at = (name) => gl.getUniformLocation(program, name);
    this.textures = ["depthMap", "camera", "brightness", "scale"].map((name, unit) => {
      gl.uniform1i(this.at(name), unit);
      const texture = gl.createTexture();
      this.bind(unit, texture);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, [gl.NEAREST, gl.LINEAR_MIPMAP_LINEAR, gl.LINEAR, gl.NEAREST][unit]);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, [gl.NEAREST, gl.LINEAR, gl.LINEAR, gl.NEAREST][unit]);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      return texture;
    });
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB8, 256, 1, 0, gl.RGB, gl.UNSIGNED_BYTE, LUT);
  }

  bind(unit, texture = this.textures[unit]) {
    this.gl.activeTexture(this.gl.TEXTURE0 + unit);
    this.gl.bindTexture(this.gl.TEXTURE_2D, texture);
  }

  /** depth and brightness: Float32Array and Uint8Array of width x height. Returns the canvas with the picture. */
  paint({ depth, brightness, width, height, picture, turns, near, far, surface, mixed }, outWidth, outHeight) {
    const { gl, canvas } = this;
    if (canvas.width !== outWidth || canvas.height !== outHeight) Object.assign(canvas, { width: outWidth, height: outHeight });
    gl.viewport(0, 0, outWidth, outHeight);
    this.bind(0);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R32F, width, height, 0, gl.RED, gl.FLOAT, depth);
    this.bind(1);
    if (picture !== this.picture) {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, picture);
      gl.generateMipmap(gl.TEXTURE_2D);
      this.picture = picture;
    }
    this.bind(2);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, width, height, 0, gl.RED, gl.UNSIGNED_BYTE, brightness);
    gl.uniform2f(this.at("depthSize"), width, height);
    gl.uniform1i(this.at("turns"), turns);
    gl.uniform1f(this.at("near"), near);
    gl.uniform1f(this.at("far"), far);
    gl.uniform4f(this.at("surface"), ...(surface ?? [0, 0, 0, 0]));
    gl.uniform1i(this.at("mixed"), mixed ? 1 : 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    return canvas;
  }
}

/** Draws the camera picture upright. */
export function drawCamera(canvas, picture, turns) {
  const sideways = turns % 2 === 1;
  const width = sideways ? picture.height : picture.width, height = sideways ? picture.width : picture.height;
  if (canvas.width !== width || canvas.height !== height) Object.assign(canvas, { width, height });
  const c = canvas.getContext("2d");
  c.setTransform(1, 0, 0, 1, width / 2, height / 2);
  c.rotate((turns * Math.PI) / 2);
  c.drawImage(picture, -picture.width / 2, -picture.height / 2);
}
