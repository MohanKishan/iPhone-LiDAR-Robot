// Shades a depth map as if light fell on it from the upper left, so that close objects show their shape.
// For viewing only, like the sharpening.
const LIGHT = [-0.5, -0.5, 0.707];
const DARKEST = 0.3;
const STRENGTH = 2; // slopes look this much steeper than they are
const KERNEL = [1, 4, 6, 4, 1];

/** Mean of the neighbours along one direction. 0 means "not measured" and neither counts nor gets filled. */
function blur(from, to, width, height, dx, dy) {
  for (let v = 0, i = 0; v < height; v++) {
    for (let u = 0; u < width; u++, i++) {
      let sum = 0, total = 0;
      if (from[i] > 0) {
        for (let k = -2; k <= 2; k++) {
          const x = u + k * dx, y = v + k * dy;
          if (x < 0 || y < 0 || x >= width || y >= height) continue;
          const z = from[y * width + x];
          if (z > 0) { sum += KERNEL[k + 2] * z; total += KERNEL[k + 2]; }
        }
      }
      to[i] = total ? sum / total : 0;
    }
  }
}

/** Brightness from 0.3 to 1 for each pixel; about 0.8 where a surface faces the phone. */
export function relief(depth, width, height, { fx, fy }) {
  const half = new Float32Array(depth.length), smooth = new Float32Array(depth.length);
  blur(depth, half, width, height, 1, 0);
  blur(half, smooth, width, height, 0, 1);
  const out = new Float32Array(depth.length).fill(1);
  const slope = (i, before, after, pixels, focal) => {
    const a = smooth[before] || smooth[i], b = smooth[after] || smooth[i];
    return (STRENGTH * (b - a) * focal) / (pixels * smooth[i]);
  };
  for (let v = 0, i = 0; v < height; v++) {
    for (let u = 0; u < width; u++, i++) {
      if (!(smooth[i] > 0)) continue;
      const left = u > 0 ? 1 : 0, right = u < width - 1 ? 1 : 0, up = v > 0 ? 1 : 0, down = v < height - 1 ? 1 : 0;
      const sx = slope(i, i - left, i + right, left + right || 1, fx);
      const sy = slope(i, i - up * width, i + down * width, up + down || 1, fy);
      const light = (sx * LIGHT[0] + sy * LIGHT[1] + LIGHT[2]) / Math.hypot(sx, sy, 1);
      out[i] = DARKEST + (1 - DARKEST) * Math.max(0, light);
    }
  }
  return out;
}
