import { LUT, boosted, lutOffset } from "./colormap.js";
import { DetailPainter, drawCamera } from "./detail.js";
import { relief } from "./relief.js";
import { sizeText } from "./waste.js";

const LOW_CONFIDENCE = 2;
const DIM = 0.45; // brightness of low-confidence depth
const DIM_CLOSE = 0.75; // the shading already darkens
const FADE_MS = 150;
const STATES = ["", "No reading", "Low confidence", "Too near", "Beyond range", "Noise"];
// Same fractions as server/distance.py: top, bottom, left, right.
const REGIONS = {
  Centre: [0.4, 0.6, 0.4, 0.6], Left: [0.35, 0.65, 0.05, 0.25], Right: [0.35, 0.65, 0.75, 0.95],
  Upper: [0.05, 0.25, 0.35, 0.65], Lower: [0.75, 0.95, 0.35, 0.65],
};

export class DepthView {
  constructor(stage, canvas, overlay, probe) {
    Object.assign(this, { stage, canvas, overlay, probe });
    this.near = 0.2;
    this.far = 5;
    this.showUncertain = true;
    this.source = "depth"; // or "camera", or "mixed"
    this.relief = false; // shade the surfaces, for close objects
    this.detail = true; // sharpen with the camera picture, if there is one
    try { this.painter = new DetailPainter(); } catch (error) { console.warn("no sharpened depth:", error.message); }
    this.showBoxes = true;
    this.showRegions = false;
    this.pointer = null;
    this.shownAt = 0;
    overlay.addEventListener("pointermove", (e) => {
      const r = overlay.getBoundingClientRect();
      this.pointer = [e.clientX - r.left, e.clientY - r.top];
      this.drawProbe();
    });
    overlay.addEventListener("pointerleave", () => { this.pointer = null; this.drawProbe(); });
    overlay.addEventListener("pointerdown", (e) => {
      if (!this.onArea || !this.box) return;
      overlay.setPointerCapture(e.pointerId);
      this.corner = this.fraction(e);
      this.drag = [...this.corner, ...this.corner];
    });
    overlay.addEventListener("pointermove", (e) => {
      if (!this.corner) return;
      const [x, y] = this.fraction(e), [a, b] = this.corner;
      this.drag = [Math.min(a, x), Math.min(b, y), Math.max(a, x), Math.max(b, y)];
      this.draw();
    });
    overlay.addEventListener("pointerup", () => {
      if (!this.corner) return;
      const done = this.onArea, area = this.drag;
      this.corner = this.drag = null;
      this.onArea = null;
      done(area);
    });
    new ResizeObserver(() => this.draw()).observe(stage);
  }

  /** Calls back with [x0, y0, x1, y1], as fractions of the picture, once the user has dragged a rectangle. */
  pickArea(done) { this.onArea = done; this.corner = this.drag = null; }

  fraction(event) {
    const r = this.overlay.getBoundingClientRect(), { x, y, scale } = this.box;
    const clamp = (v) => Math.min(1, Math.max(0, v));
    return [clamp((event.clientX - r.left - x) / (this.frame.width * scale)), clamp((event.clientY - r.top - y) / (this.frame.height * scale))];
  }

  show(frame) {
    const now = performance.now();
    this.fade(frame, 1 - Math.exp((this.shownAt - now) / FADE_MS));
    this.shownAt = now;
    this.frame = frame;
    this.draw();
  }

  /** Confidence flips at many pixels in every frame. Only brightness fades; the depth is always the newest. */
  fade(frame, step) {
    const { depth, state, width, height, intrinsics } = frame;
    let shade = null;
    if (this.relief) shade = relief(this.showUncertain ? frame.all : frame.steady, width, height, intrinsics);
    const restart = this.brightness?.length !== depth.length;
    if (restart) this.brightness = new Float32Array(depth.length);
    const b = this.brightness;
    for (let i = 0; i < b.length; i++) {
      const dim = this.showUncertain && state[i] === LOW_CONFIDENCE ? (shade ? DIM_CLOSE : DIM) : 1;
      const target = shade ? dim * shade[i] : dim;
      b[i] = restart ? target : b[i] + (target - b[i]) * step;
    }
    frame.light = Uint8Array.from(b, (x) => x * 255);
  }

  clear() {
    this.frame = null;
    this.brightness = null;
    this.canvas.width = this.canvas.height = 1;
    this.overlay.width = 1;
    this.probe.hidden = true;
  }

  draw() {
    const f = this.frame;
    if (!f) return;
    const { width, height } = f;
    const w = this.stage.clientWidth, h = this.stage.clientHeight;
    // Waste mode fills the view with the basket, except while the user draws the area.
    const [x0, y0, x1, y1] = f.waste && !this.onArea ? f.waste.area : [0, 0, 1, 1];
    const scale = Math.min(w / ((x1 - x0) * width), h / ((y1 - y0) * height));
    this.box = { x: w / 2 - ((x0 + x1) / 2) * width * scale, y: h / 2 - ((y0 + y1) / 2) * height * scale, scale };
    if (this.source === "camera" && f.picture) { drawCamera(this.canvas, f.picture, f.rotation_deg / 90); this.image = null; }
    else if (this.detail && f.picture && this.painter) this.drawDetail(scale);
    else this.drawMeasured();
    Object.assign(this.canvas.style, {
      left: `${this.box.x}px`, top: `${this.box.y}px`,
      width: `${width * scale}px`, height: `${height * scale}px`,
    });
    this.drawOverlay(w, h);
    this.drawProbe();
  }

  drawDetail(scale) {
    const { frame: f, canvas } = this, { width, height } = f;
    const size = Math.min(scale * devicePixelRatio, 2048 / Math.max(width, height));
    const outWidth = Math.max(1, Math.round(width * size)), outHeight = Math.max(1, Math.round(height * size));
    const painted = this.painter.paint({
      depth: this.showUncertain ? f.all : f.steady, brightness: f.light, width, height, picture: f.picture, turns: f.rotation_deg / 90, near: this.near, far: this.far,
      surface: f.surface?.plane, mixed: this.source === "mixed",
    }, outWidth, outHeight);
    if (canvas.width !== outWidth || canvas.height !== outHeight) Object.assign(canvas, { width: outWidth, height: outHeight });
    canvas.getContext("2d").drawImage(painted, 0, 0);
    this.image = null;
  }

  /** One square for each pixel that the sensor measured. */
  drawMeasured() {
    const { width, height, depth, state, uncertain, all, surface } = this.frame, { brightness, showUncertain } = this;
    if (this.canvas.width !== width || this.canvas.height !== height) {
      this.canvas.width = width;
      this.canvas.height = height;
      this.image = null;
    }
    const context = this.canvas.getContext("2d");
    this.image ??= context.createImageData(width, height);
    const pixels = this.image.data;
    for (let i = 0, p = 0; i < depth.length; i++, p += 4) {
      if (state[i] === 0 || (showUncertain && uncertain[i] > 0)) {
        const c = surface
          ? lutOffset(boosted((-surface.height(all[i], i % width, (i / width) | 0) - this.near) / (this.far - this.near)), 0, 1)
          : lutOffset(all[i], this.near, this.far);
        const b = brightness[i];
        pixels[p] = LUT[c] * b; pixels[p + 1] = LUT[c + 1] * b; pixels[p + 2] = LUT[c + 2] * b;
      } else {
        const stripe = ((i % width) + ((i / width) | 0)) % 4 < 2;
        pixels[p] = stripe ? 30 : 75; pixels[p + 1] = stripe ? 38 : 89; pixels[p + 2] = stripe ? 44 : 99;
      }
      pixels[p + 3] = 255;
    }
    context.putImageData(this.image, 0, 0);
  }

  drawOverlay(w, h) {
    const ratio = devicePixelRatio;
    this.overlay.width = w * ratio;
    this.overlay.height = h * ratio;
    const c = this.overlay.getContext("2d");
    c.scale(ratio, ratio);
    c.font = '600 13px Bahnschrift, "Segoe UI", sans-serif';
    c.textBaseline = "top";
    const { x, y, scale } = this.box, f = this.frame;
    const label = (text, lx, ly) => {
      const tw = c.measureText(text).width;
      lx = Math.min(lx, w - tw - 10);
      c.fillStyle = "#0b0f12d9";
      c.fillRect(lx, ly, tw + 10, 19);
      c.fillStyle = "#e7edf0";
      c.fillText(text, lx + 5, ly + 3);
    };
    if (this.showRegions) {
      c.strokeStyle = "#e7edf0b0";
      c.setLineDash([4, 4]);
      for (const [name, [t, b, l, r]] of Object.entries(REGIONS)) {
        const left = x + l * f.width * scale, top = y + t * f.height * scale;
        c.strokeRect(left, top, (r - l) * f.width * scale, (b - t) * f.height * scale);
        label(name, left, top);
      }
      c.setLineDash([]);
    }
    if (f.waste || this.drag) this.drawWaste(c, f, label);
    if (this.showBoxes && !f.waste) {
      c.lineWidth = 2;
      for (const o of f.detection.obstacles.slice(0, 8).reverse()) {
        const [u0, v0, u1, v1] = o.bbox;
        const left = x + u0 * scale, top = y + v0 * scale;
        c.strokeStyle = "#0b0f12";
        c.strokeRect(left - 1, top - 1, (u1 - u0 + 1) * scale + 2, (v1 - v0 + 1) * scale + 2);
        c.strokeStyle = "#ffffff";
        c.strokeRect(left, top, (u1 - u0 + 1) * scale, (v1 - v0 + 1) * scale);
        label(`${o.distance_m.toFixed(2)} m${o.drop_off ? " drop" : ""}`, left, top);
      }
    }
  }

  drawWaste(c, f, label) {
    const { x, y, scale } = this.box;
    const at = ([u, v]) => [x + u * f.width * scale, y + v * f.height * scale];
    const line = (points, close) => {
      c.beginPath();
      points.forEach((p, i) => (i ? c.lineTo(...at(p)) : c.moveTo(...at(p))));
      if (close) c.closePath();
      for (const [colour, width] of [["#0b0f12", 5], ["#ffffff", 2]]) { c.strokeStyle = colour; c.lineWidth = width; c.stroke(); }
    };
    const [x0, y0, x1, y1] = this.drag ?? f.waste.area;
    c.setLineDash([6, 5]);
    line([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], true);
    c.setLineDash([]);
    const item = f.waste?.item;
    if (!item || this.drag) return;
    line(item.path, false);
    line(item.polygon, true);
    const top = at(item.polygon.reduce((a, b) => (b[1] < a[1] ? b : a)));
    label(item.still ? `${item.measured ? "" : "about "}${sizeText(item)}` : `${item.speed_m_s.toFixed(1)} m/s`, top[0] + 8, Math.max(2, top[1] - 24));
  }

  drawProbe() {
    const f = this.frame;
    this.probe.hidden = true;
    if (!f || !this.pointer || !this.box) return;
    const [px, py] = this.pointer;
    const u = Math.floor((px - this.box.x) / this.box.scale), v = Math.floor((py - this.box.y) / this.box.scale);
    if (u < 0 || v < 0 || u >= f.width || v >= f.height) return;
    const i = v * f.width + u;
    const high = f.surface && f.all[i] > 0 ? `, ${Math.round(f.surface.height(f.all[i], u, v) * 1000)} mm high` : "";
    this.probe.textContent = f.state[i] === 0 ? `${f.depth[i].toFixed(3)} m${high}`
      : f.uncertain[i] > 0 ? `about ${f.uncertain[i].toFixed(2)} m, low confidence` : STATES[f.state[i]];
    this.probe.hidden = false;
    this.probe.style.left = `${Math.min(px + 14, this.stage.clientWidth - this.probe.offsetWidth - 4)}px`;
    this.probe.style.top = `${Math.min(py + 14, this.stage.clientHeight - this.probe.offsetHeight - 4)}px`;
  }
}
