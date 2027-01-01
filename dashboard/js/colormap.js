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

/** Low objects get more of the colours than tall ones: share of the scale for a share of the height. */
export const LOW_BOOST = 0.6;
/** The surface itself stays out of the darkest colours, where shading would not show. */
export const SURFACE_PLACE = 0.86;
/** Position in the colour scale, for t from 0 at the top of the heights to 1 at the surface below them. */
export const boosted = (t) => SURFACE_PLACE * (1 - (1 - Math.min(1, Math.max(0, t))) ** LOW_BOOST);

/** Offset into a 256-entry RGB table for a depth within [near, far]. */
export function lutOffset(depth, near, far) {
  const x = ((depth - near) / (far - near)) * 255;
  return 3 * (x < 0 ? 0 : x > 255 ? 255 : x | 0);
}
