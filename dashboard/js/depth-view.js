import { LUT, lutOffset } from "./colormap.js";
import { DetailPainter } from "./detail.js";

const LOW_CONFIDENCE = 2;
const DIM = 0.45; // brightness of low-confidence depth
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
    new ResizeObserver(() => this.draw()).observe(stage);
  }

  show(frame) {
    const now = performance.now();
    this.fade(frame, 1 - Math.exp((this.shownAt - now) / FADE_MS));
    this.shownAt = now;
    this.frame = frame;
    this.draw();
  }

  /** Confidence flips at many pixels in every frame. Only brightness fades; the depth is always the newest. */
  fade({ depth, state }, step) {
    const restart = this.brightness?.length !== depth.length;
    if (restart) this.brightness = new Float32Array(depth.length);
    const b = this.brightness;
    for (let i = 0; i < b.length; i++) {
      const target = state[i] === LOW_CONFIDENCE ? DIM : 1;
      b[i] = restart ? target : b[i] + (target - b[i]) * step;
    }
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
    const scale = Math.min(w / width, h / height);
    this.box = { x: (w - width * scale) / 2, y: (h - height * scale) / 2, scale };
    if (this.detail && f.picture && this.painter) this.drawDetail(scale);
    else this.drawMeasured();
    Object.assign(this.canvas.style, {
      left: `${this.box.x}px`, top: `${this.box.y}px`,
      width: `${width * scale}px`, height: `${height * scale}px`,
    });
    this.drawOverlay(w, h);
    this.drawProbe();
  }

  drawDetail(scale) {
    const { frame: f, canvas, brightness, showUncertain } = this, { width, height } = f;
    const shown = f.depth.slice(), light = new Uint8Array(shown.length).fill(255);
    if (showUncertain) {
      for (let i = 0; i < shown.length; i++) {
        if (f.uncertain[i] > 0) shown[i] = f.uncertain[i];
        light[i] = brightness[i] * 255;
      }
    }
    const outWidth = Math.max(1, Math.round(width * scale * devicePixelRatio)), outHeight = Math.max(1, Math.round(height * scale * devicePixelRatio));
    const painted = this.painter.paint({
      depth: shown, brightness: light, width, height, picture: f.picture, turns: f.rotation_deg / 90, near: this.near, far: this.far,
    }, outWidth, outHeight);
    if (canvas.width !== outWidth || canvas.height !== outHeight) Object.assign(canvas, { width: outWidth, height: outHeight });
    canvas.getContext("2d").drawImage(painted, 0, 0);
    this.image = null;
  }

  /** One square for each pixel that the sensor measured. */
  drawMeasured() {
    const { width, height, depth, state, uncertain } = this.frame, { brightness, showUncertain } = this;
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
        const c = lutOffset(state[i] === 0 ? depth[i] : uncertain[i], this.near, this.far);
        const b = showUncertain ? brightness[i] : 1;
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
    if (this.showBoxes) {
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

  drawProbe() {
    const f = this.frame;
    this.probe.hidden = true;
    if (!f || !this.pointer || !this.box) return;
    const [px, py] = this.pointer;
    const u = Math.floor((px - this.box.x) / this.box.scale), v = Math.floor((py - this.box.y) / this.box.scale);
    if (u < 0 || v < 0 || u >= f.width || v >= f.height) return;
    const i = v * f.width + u;
    this.probe.textContent = f.state[i] === 0 ? `${f.depth[i].toFixed(3)} m`
      : f.uncertain[i] > 0 ? `about ${f.uncertain[i].toFixed(2)} m, low confidence` : STATES[f.state[i]];
    this.probe.hidden = false;
    this.probe.style.left = `${Math.min(px + 14, this.stage.clientWidth - this.probe.offsetWidth - 4)}px`;
    this.probe.style.top = `${Math.min(py + 14, this.stage.clientHeight - this.probe.offsetHeight - 4)}px`;
  }
}
