import { CloudView } from "./cloud-view.js";
import { CloseUp, spread } from "./close-up.js";
import { LUT, boosted } from "./colormap.js";
import { DepthView } from "./depth-view.js";
import { drawCamera } from "./detail.js";
import "./connect.js";
import { Connection } from "./protocol.js";
import { SpaceView } from "./space-view.js";
import { Steady } from "./steady.js";
import { Surface } from "./surface.js";
import { WastePanel } from "./waste.js";

const $ = (id) => document.getElementById(id);
const metres = (value) => (value == null ? "–" : `${value.toFixed(2)} m`);
const percent = (value) => `${(value * 100).toFixed(0)}%`;

const depthView = new DepthView($("depth-stage"), $("depth"), $("depth-overlay"), $("probe"));
const wastePanel = new WastePanel(depthView);
const spaceView = new SpaceView($("space"));
let cloudView = null;
let cloudError = "";
try {
  cloudView = new CloudView($("cloud-stage"));
} catch (error) {
  console.error(error);
  cloudError = "3D view needs WebGL, which is not available in this browser";
}

const closeUp = new CloseUp(), steady = new Steady(), surface = new Surface();
let byHeight = false;
let pending = null;
let frame = null;
let status = null;
let lastMode = null;

// Draw only the newest frame, at most once per screen refresh.
const connection = new Connection({
  onFrame(next) {
    if (!pending) requestAnimationFrame(drawFrame);
    pending?.picture?.close();
    pending = next;
  },
  onStatus(next) { status = next; drawStatus(); },
  onClose() { status = null; drawStatus(); },
});

function drawFrame() {
  const next = pending;
  pending = null;
  if (!next || !status || status.connection === "waiting") return next?.picture?.close();
  const before = frame;
  frame = next;
  if (Boolean(before?.waste) !== Boolean(frame.waste)) {
    // The camera shows a small item best, where there is one.
    $("picture").value = frame.waste && frame.picture ? "camera" : "depth";
    $("picture").dispatchEvent(new Event("change"));
    if (!frame.waste && !closeUp.active && !$("auto").checked) resetRange();
  }
  const distance = spread(frame), wasClose = closeUp.active;
  closeUp.update(frame, distance);
  frame.all = steady.add(frame);
  frame.steady = frame.all.map((z, i) => (frame.state[i] === 0 ? z : 0));
  // Close objects are coloured by their height above the table or floor, if there is one.
  const wasByHeight = byHeight;
  byHeight = closeUp.onTable && !ownRange && surface.find(frame.all, frame, frame.waste?.area);
  if (byHeight !== wasByHeight) useRange(...(byHeight ? [-Math.max(0.03, surface.top * 1.05), -0.002] : [depthView.lastNear ?? 0.2, depthView.lastFar ?? 5]));
  if (byHeight) {
    frame.surface = surface;
    followHeight(surface.top);
  } else if (frame.waste) followRange(spread(frame, frame.waste.area), 0.01, 0.08);
  else if (closeUp.active && !ownRange) followRange(distance, 0.01, 0.08, !wasClose || byHeight !== wasByHeight);
  else if ($("auto").checked) followRange(distance);
  else if (wasClose && !closeUp.active && !ownRange) resetRange();
  depthView.relief = closeUp.active && $("relief").checked;
  $("too-close").hidden = !closeUp.tooClose;
  depthView.show(frame);
  cloudView?.show(frame, depthView.near, depthView.far);
  cloudView?.setCloseUp(closeUp.active);
  spaceView.show(frame.detection);
  wastePanel.show(frame.waste);
  if (frame.picture) drawCamera($("camera"), frame.picture, frame.rotation_deg / 90);
  $("camera-view").hidden = !frame.picture || !$("show-camera").checked || depthView.source === "camera";
  $("camera-controls").hidden = !frame.picture;
  if (before !== frame) requestAnimationFrame(() => before?.picture?.close()); // after the 3D view has drawn the new one

  const rotated = frame.rotation_deg ? `, rotated ${frame.rotation_deg}°` : "";
  $("depth-info").textContent = `${frame.sensor_width} × ${frame.sensor_height} measured${rotated}${depthView.detail && frame.picture ? ", sharpened with the camera" : ""}`;
  $("cloud-info").textContent = !cloudView?.showsMap
    ? cloudView?.isDense ? `about ${cloudView.dense.count.toLocaleString()} points from ${frame.total_points.toLocaleString()} measured` : `${(frame.points.length / 3).toLocaleString()} of ${frame.total_points.toLocaleString()} points`
    : `${cloudView.map.count.toLocaleString()} points${cloudView.map.full ? ", full" : cloudView.map.problem && `, paused: ${cloudView.map.problem}`}`;
  for (const [name, region] of Object.entries(frame.distances.regions)) {
    document.querySelector(`[data-region=${name}] b`).textContent = metres(region.distance_m);
  }
  $("minimum").textContent = metres(frame.distances.minimum_m);

  const { obstacles, ground } = frame.detection;
  $("ground").textContent = ground ? `floor ${ground.camera_height_m.toFixed(2)} m below lens` : "no floor found";
  $("obstacles").replaceChildren(...obstacles.slice(0, 7).map((o) => {
    const row = document.createElement("tr");
    const side = Math.abs(o.bearing_deg) < 0.5 ? "" : o.bearing_deg > 0 ? " left" : " right";
    const cells = [metres(o.distance_m), `${Math.abs(o.bearing_deg).toFixed(0)}°${side}`, metres(o.size[1]), o.drop_off ? "drop-off" : metres(o.size[2])];
    row.append(...cells.map((text) => Object.assign(document.createElement("td"), { textContent: text })));
    return row;
  }));
}

function drawStatus() {
  const state = status?.connection ?? "offline";
  const labels = { streaming: "Streaming", stalled: "No new frames", waiting: "Waiting for a sensor", offline: "Server not reachable" };
  $("connection").className = `link ${state}`;
  $("connection").lastElementChild.textContent = labels[state];

  const source = $("source");
  const recorded = status?.simulated ? "recorded simulation" : "recorded iPhone LiDAR";
  const [style, text] = {
    LIVE: ["real", "LIVE – iPhone LiDAR"],
    SIMULATION: ["simulated", "SIMULATION – not real measurements"],
    REPLAY: ["replay", `REPLAY – ${recorded}, not live`],
  }[status?.mode] ?? ["", "No sensor"];
  source.className = `tag ${style}`;
  source.textContent = text;
  $("connect-open").classList.toggle("primary", status?.mode !== "LIVE");
  if (status?.mode === "LIVE" && state === "streaming" && lastMode !== "LIVE") $("connect").close();
  lastMode = status?.mode;
  drawRecording();

  const safety = status?.safety ?? { state: "UNKNOWN", reason: "server not reachable" };
  $("safety").dataset.state = safety.state;
  $("safety").firstElementChild.textContent = safety.state;
  $("safety").lastElementChild.textContent = safety.reason;

  // Old data stays visible behind the notice only while a sensor is attached.
  if ((state === "waiting" || state === "offline") && frame) {
    frame = null;
    depthView.clear();
    cloudView?.clear();
    spaceView.show(null);
    wastePanel.show(null);
    $("camera-view").hidden = $("camera-controls").hidden = $("too-close").hidden = true;
    for (const cell of document.querySelectorAll(".cross b, #minimum")) cell.textContent = "–";
    for (const id of ["depth-info", "cloud-info", "ground"]) $(id).textContent = "";
    $("obstacles").replaceChildren();
  }
  for (const notice of document.querySelectorAll("[data-notice]")) {
    // A finished map stays usable after the phone has gone.
    const mapStays = cloudView?.showsMap && cloudView.map.count > 0 && notice.parentElement.id === "cloud-stage";
    notice.hidden = state === "streaming" || mapStays;
    notice.textContent = labels[state];
  }
  if (!cloudView) {
    const notice = $("cloud-stage").querySelector("[data-notice]");
    notice.hidden = false;
    notice.textContent = cloudError;
  }

  const c = status?.counters;
  const rows = {
    "Incoming": status ? `${status.incoming_fps.toFixed(1)} FPS` : "–",
    "Processed": status ? `${status.processing_fps.toFixed(1)} FPS` : "–",
    "Throughput": status ? `${((status.throughput_bytes_s * 8) / 1e6).toFixed(1)} Mbit/s` : "–",
    "Processing time": frame ? `${frame.processing_ms.toFixed(1)} ms` : "–",
    "Network delay above best": status?.transport_lag_ms != null ? `${status.transport_lag_ms.toFixed(0)} ms` : "–",
    "Frame": frame ? `${frame.frame_id}` : "–",
    "Sensor time": frame ? `${frame.timestamp.toFixed(2)} s` : "–",
    "Tracking": frame ? frame.tracking.toLowerCase().replace("_", " ") : "–",
    "Confidence low / med / high": frame?.confidence_ratio ? frame.confidence_ratio.map(percent).join(" / ") : "–",
    "Valid pixels": frame ? percent(frame.state_ratio[0]) : "–",
    "Skipped by sensor": c ? c.skipped_by_sensor : "–",
    "Dropped late / invalid": c ? `${c.late + c.superseded + c.out_of_order} / ${c.invalid}` : "–",
  };
  if (status?.last_error) rows["Last error"] = status.last_error;
  $("stats").replaceChildren(...Object.entries(rows).flatMap(([name, value]) => [
    Object.assign(document.createElement("dt"), { textContent: name }),
    Object.assign(document.createElement("dd"), { textContent: value }),
  ]));
}

// Recording

let recordNote = "";

function drawRecording() {
  const r = status?.recording;
  const button = $("record");
  button.classList.toggle("on", Boolean(r));
  button.textContent = r ? "Stop recording" : "Record";
  button.disabled = !r && !["LIVE", "SIMULATION"].includes(status?.mode);
  $("record-info").textContent = r
    ? r.error ? `Recording failed: ${r.error}` : `${r.frames} frames, ${(r.bytes / 1e6).toFixed(0)} MB`
    : recordNote;
}

$("record").onclick = async () => {
  const stopping = Boolean(status?.recording);
  try {
    const response = await fetch(`/api/recording/${stopping ? "stop" : "start"}`, { method: "POST" });
    const body = await response.json();
    if (!response.ok) throw new Error(body.detail);
    recordNote = !stopping ? "" : body.frames ? `Saved ${body.file}${body.error ? `, cut short: ${body.error}` : ""}` : "Nothing was recorded";
  } catch (error) {
    recordNote = `Recording: ${error.message}`;
  }
  drawRecording();
};

// Display controls

const legend = $("legend").getContext("2d");
const gradient = legend.createImageData(256, 1);
function drawLegend() {
  for (let i = 0; i < 256; i++) {
    const c = 3 * (byHeight ? Math.round(boosted(i / 255) * 255) : i);
    gradient.data.set([LUT[c], LUT[c + 1], LUT[c + 2], 255], i * 4);
  }
  legend.putImageData(gradient, 0, 0);
}
drawLegend();

function setRange(changed) {
  let near = Number($("near").value), far = Number($("far").value);
  if (far - near < 0.3) {
    if (changed === "near") far = near + 0.3;
    else near = Math.max(0, far - 0.3);
    $("near").value = near;
    $("far").value = far;
  }
  useRange(near, far);
  depthView.draw();
  cloudView?.recolour(near, far);
}

let legendFor = false;
function useRange(near, far) {
  if (legendFor !== byHeight) { legendFor = byHeight; drawLegend(); }
  if (byHeight) {
    depthView.near = near;
    depthView.far = far;
    $("legend-near").textContent = `${Math.round(-near * 1000)} mm high`;
    $("legend-far").textContent = "surface";
    return;
  }
  depthView.lastNear = near;
  depthView.lastFar = far;
  depthView.near = near;
  depthView.far = far;
  $("legend-near").textContent = `${near.toFixed(far - near < 1 ? 2 : 1)} m`;
  $("legend-far").textContent = `${far.toFixed(far - near < 1 ? 2 : 1)} m`;
}

/** Spreads the colours over the distances in view, slowly enough not to flicker. */
function followRange(distance, margin = 0.05, least = 0.4, snap = false) {
  if (!distance) return;
  const near = Math.max(0, distance(0.02) - margin), far = Math.max(distance(0.98) + 2 * margin, near + least);
  const ease = (from, to) => snap ? to : (Math.abs(to - from) > 0.1 * least ? from + (to - from) * 0.12 : from);
  useRange(ease(depthView.near, near), ease(depthView.far, far));
  $("near").value = depthView.near;
  $("far").value = depthView.far;
}

/** The brightest colour for the highest objects, the darkest for the surface that they stand on. */
function followHeight(top) {
  const target = -Math.max(0.03, top * 1.05);
  const near = Math.abs(target - depthView.near) > 0.003 ? depthView.near + (target - depthView.near) * 0.12 : depthView.near;
  useRange(near, -0.002);
}

/** The fixed colours that the page starts with. */
function resetRange() {
  for (const name of ["near", "far"]) $(name).value = $(name).defaultValue;
  setRange("near");
}
let ownRange = false; // the user has chosen the colours, so close-ups leave them alone
for (const name of ["near", "far"]) {
  $(name).oninput = () => { ownRange = true; byHeight = false; if (frame) frame.surface = null; $("auto").checked = false; setRange(name); };
}
$("auto").onchange = (e) => {
  ownRange = !e.target.checked;
  if (!ownRange) return;
  byHeight = false;
  if (frame) frame.surface = null;
  resetRange();
};
$("uncertain").onchange = (e) => {
  depthView.showUncertain = e.target.checked;
  $("key-dim").hidden = !e.target.checked;
  depthView.draw();
};
$("uncertain").dispatchEvent(new Event("change")); // browsers may restore the box
$("detail").onchange = (e) => {
  depthView.detail = e.target.checked;
  depthView.draw();
  if (cloudView) { cloudView.detail = e.target.checked; cloudView.recolour(depthView.near, depthView.far); }
};
$("show-camera").onchange = (e) => { $("camera-view").hidden = !e.target.checked || !frame?.picture || depthView.source === "camera"; };
$("picture").onchange = (e) => {
  depthView.source = e.target.value;
  depthView.draw();
  $("show-camera").dispatchEvent(new Event("change"));
};
$("boxes").onchange = (e) => { depthView.showBoxes = e.target.checked; depthView.draw(); };
$("regions").onchange = (e) => { depthView.showRegions = e.target.checked; depthView.draw(); };
$("density").oninput = (e) => connection.setMaxPoints(Number(e.target.value));
if (cloudView) {
  $("size").oninput = (e) => { cloudView.material.size = Number(e.target.value); cloudView.recolour(depthView.near, depthView.far); };
  $("colour").onchange = (e) => { cloudView.mode = e.target.value; cloudView.recolour(depthView.near, depthView.far); };
  $("reset").onclick = () => cloudView.reset();
  const chooseView = () => {
    const map = $("cloud-mode").value === "map";
    cloudView.showMap(map);
    for (const item of document.querySelectorAll("[data-cloud]")) item.hidden = item.dataset.cloud !== (map ? "map" : "live");
    drawStatus();
  };
  $("cloud-mode").onchange = chooseView;
  chooseView();
  $("map-clear").onclick = () => cloudView.map.clear();
  $("map-cell").onchange = (e) => cloudView.map.clear(Number(e.target.value));
  $("map-colour").onchange = (e) => { cloudView.map.material.uniforms.byHeight.value = e.target.value === "height"; };
  $("map-save").onclick = () => {
    const { map } = cloudView;
    if (!map.count) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(map.toPLY());
    const local = new Date(Date.now() - new Date().getTimezoneOffset() * 60000);
    link.download = `${local.toISOString().slice(0, 19).replace("T", "_").replaceAll(":", "")}_${map.source}_map.ply`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  };
}

for (const button of document.querySelectorAll("[data-full]")) {
  const panel = button.closest(".panel");
  button.onclick = () => (document.fullscreenElement ? document.exitFullscreen() : panel.requestFullscreen());
  panel.addEventListener("fullscreenchange", () => {
    button.textContent = document.fullscreenElement === panel ? "Exit full screen" : "Full screen";
  });
}

// Detection settings

const form = $("settings");

function fillSettings(config) {
  spaceView.settings = config;
  spaceView.draw();
  for (const field of form.elements) {
    if (!field.name) continue;
    if (field.type === "checkbox") field.checked = config[field.name];
    else field.value = config[field.name] ?? "";
  }
}

form.onsubmit = async (event) => {
  event.preventDefault();
  const changes = {};
  for (const field of form.elements) {
    if (!field.name) continue;
    if (field.type === "checkbox") changes[field.name] = field.checked;
    else if (field.name === "image_rotation") changes[field.name] = field.value;
    else changes[field.name] = field.value === "" ? null : Number(field.value);
  }
  const result = $("settings-result");
  try {
    const response = await fetch("/api/config", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(changes),
    });
    const body = await response.json();
    if (!response.ok) throw new Error(body.detail);
    fillSettings(body);
    result.textContent = "Applied";
  } catch (error) {
    result.textContent = `Not applied: ${error.message}`;
  }
};

fetch("/api/config").then((r) => r.json()).then(fillSettings).catch(() => {});
drawStatus();
