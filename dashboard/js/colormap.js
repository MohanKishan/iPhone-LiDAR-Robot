// Plasma: lightness changes steadily, so it also reads in greyscale and with
// colour-blindness. Near is bright, far is dark blue.
const ANCHORS = ["#f0f921", "#fdb42f", "#ed7953", "#cc4778", "#9c179e", "#5c01a6", "#0d0887"]
  .map((hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)));

export const LUT = new Uint8Array(256 * 3);
for (let i = 0; i < 256; i++) {
  const x = (i / 255) * (ANCHORS.length - 1);
  const k = Math.min(Math.floor(x), ANCHORS.length - 2);
  for (let c = 0; c < 3; c++) LUT[i * 3 + c] = ANCHORS[k][c] + (x - k) * (ANCHORS[k + 1][c] - ANCHORS[k][c]);
}

/** Offset into a 256-entry RGB table for a depth within [near, far]. */
export function lutOffset(depth, near, far) {
  const x = ((depth - near) / (far - near)) * 255;
  return 3 * (x < 0 ? 0 : x > 255 ? 255 : x | 0);
}
