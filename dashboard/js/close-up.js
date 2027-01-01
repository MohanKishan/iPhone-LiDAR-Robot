// Notices when everything in view is close, and when the phone is too close to measure well.
const STEP_M = 0.002, LAST = 4999;
const bins = new Uint32Array(LAST + 1);
const TOO_NEAR_STATE = 3;

/** Distances in a part of the picture: a function from a share (0 to 1) to metres, or null without enough depth. */
export function spread({ depth, uncertain, width, height }, [x0, y0, x1, y1] = [0, 0, 1, 1]) {
  bins.fill(0);
  let total = 0;
  for (let v = Math.floor(y0 * height); v < y1 * height; v++) {
    for (let u = Math.floor(x0 * width) + (v % 3); u < x1 * width; u += 3) {
      const z = depth[v * width + u] || uncertain[v * width + u];
      if (z > 0) { bins[Math.min(LAST, (z / STEP_M) | 0)]++; total++; }
    }
  }
  if (total < 50) return null;
  return (share) => {
    let sum = 0, b = 0;
    while (b < LAST && (sum += bins[b]) < share * total) b++;
    return b * STEP_M;
  };
}

/** Two limits each, so that the view does not flip back and forth at one distance. */
export class CloseUp {
  constructor() { this.active = this.onTable = this.tooClose = false; }

  update(frame, distance = spread(frame)) {
    let near = 0;
    for (const s of frame.state) if (s === TOO_NEAR_STATE) near++;
    const blind = near > 0.3 * frame.state.length;
    if (distance) this.active = distance(0.9) < (this.active ? 1.8 : 1.5);
    if (distance) this.onTable = distance(0.9) < (this.onTable ? 1.0 : 0.8); // near enough for heights in millimetres
    this.tooClose = blind || Boolean(distance && distance(0.5) < (this.tooClose ? 0.17 : 0.15));
  }
}
