import * as THREE from "three";
import { LUT } from "./colormap.js";

// three.js wants linear colour values.
export const linear = (rgb) => {
  const c = new THREE.Color().setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, THREE.SRGBColorSpace);
  return [c.r, c.g, c.b];
};
export const LINEAR_LUT = new Float32Array(LUT.length);
for (let i = 0; i < LUT.length; i += 3) LINEAR_LUT.set(linear(LUT.subarray(i, i + 3)), i);
