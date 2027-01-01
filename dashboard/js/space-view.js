// Top-down fan of bearing sectors: free, occupied or unknown.
const rad = (deg) => (deg * Math.PI) / 180;

export class SpaceView {
  constructor(canvas) {
    this.canvas = canvas;
    this.settings = { detection_range_m: 4, warn_distance_m: 1.2, stop_distance_m: 0.5 };
    const tile = document.createElement("canvas");
    tile.width = tile.height = 6;
    const t = tile.getContext("2d");
    t.fillStyle = "#1e262c"; t.fillRect(0, 0, 6, 6);
    t.strokeStyle = "#4b5963"; t.lineWidth = 1.5;
    t.beginPath(); t.moveTo(-1, 7); t.lineTo(7, -1); t.moveTo(-1, 1); t.lineTo(1, -1); t.moveTo(5, 7); t.lineTo(7, 5); t.stroke();
    this.hatch = canvas.getContext("2d").createPattern(tile, "repeat");
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  show(detection) { this.detection = detection; this.draw(); }

  draw() {
    const { clientWidth: w, clientHeight: h } = this.canvas;
    const ratio = devicePixelRatio;
    this.canvas.width = w * ratio;
    this.canvas.height = h * ratio;
    const c = this.canvas.getContext("2d");
    c.scale(ratio, ratio);
    const range = this.settings.detection_range_m;
    const radius = Math.min(h - 26, w / 1.5), ox = w / 2, oy = h - 10;
    const px = (m) => (m / range) * radius;
    // Bearing is positive to the left; forward is up.
    const angle = (deg) => -Math.PI / 2 - rad(deg);
    const wedge = (s, from, to, fill) => {
      c.beginPath();
      c.arc(ox, oy, px(to), angle(s.from_deg), angle(s.to_deg), true);
      c.arc(ox, oy, px(from), angle(s.to_deg), angle(s.from_deg), false);
      c.closePath();
      c.fillStyle = fill;
      c.fill();
    };
    const sectors = this.detection?.sectors ?? [];
    for (const s of sectors) {
      wedge(s, 0, range, this.hatch);
      if (s.status === "free") wedge(s, 0, s.distance_m, "#2b6f55");
      if (s.status === "occupied") {
        // The space in front of a hit is not claimed as free, only as not hit.
        const d = Math.min(s.distance_m, range);
        wedge(s, 0, d, "#24424a");
        wedge(s, Math.max(0, d - range * 0.03), Math.min(range, d + range * 0.03), "#ea5a50");
      }
    }
    c.font = "11px 'Segoe UI', sans-serif";
    c.textAlign = "center";
    const span = Math.max(30, ...sectors.map((s) => Math.max(Math.abs(s.from_deg), Math.abs(s.to_deg))));
    const arc = (m, colour, width, dash = []) => {
      c.beginPath();
      c.setLineDash(dash);
      c.arc(ox, oy, px(m), angle(span), angle(-span));
      c.strokeStyle = colour; c.lineWidth = width; c.stroke();
      c.setLineDash([]);
    };
    const step = range > 6 ? 2 : 1;
    for (let m = step; m <= range + 1e-6; m += step) {
      arc(m, "#ffffff2e", 1);
      c.fillStyle = "#96a4ae";
      c.fillText(`${m} m`, ox + Math.sin(rad(span)) * px(m) + 14, oy - Math.cos(rad(span)) * px(m) + 4);
    }
    arc(this.settings.warn_distance_m, "#e2a72e", 1.5, [5, 4]);
    arc(this.settings.stop_distance_m, "#ea5a50", 1.5, [5, 4]);
    c.beginPath();
    c.moveTo(ox, oy - 7); c.lineTo(ox - 5, oy + 5); c.lineTo(ox + 5, oy + 5);
    c.fillStyle = "#e7edf0"; c.fill();
  }
}
