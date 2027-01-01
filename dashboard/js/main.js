import { CloudView } from "./cloud-view.js";
import { LUT } from "./colormap.js";
import { DepthView } from "./depth-view.js";
import { Connection } from "./protocol.js";
import { SpaceView } from "./space-view.js";

const $ = (id) => document.getElementById(id);
const metres = (value) => (value == null ? "–" : `${value.toFixed(2)} m`);
const percent = (value) => `${(value * 100).toFixed(0)}%`;

const depthView = new DepthView($("depth-stage"), $("depth"), $("depth-overlay"), $("probe"));
const spaceView = new SpaceView($("space"));
let cloudView = null;
let cloudError = "";
try {
  cloudView = new CloudView($("cloud-stage"));
} catch (error) {
  console.error(error);
  cloudError = "3D view needs WebGL, which is not available in this browser";
}

let pending = null;
let frame = null;
let status = null;

// Draw only the newest frame, at most once per screen refresh.
const connection = new Connection({
  onFrame(next) {
    if (!pending) requestAnimationFrame(drawFrame);
    pending = next;
  },
  onStatus(next) { status = next; drawStatus(); },
  onClose() { status = null; drawStatus(); },
});

function drawFrame() {
  const next = pending;
  pending = null;
  if (!next || !status || status.connection === "waiting") return;
  frame = next;
  depthView.show(frame);
  cloudView?.show(frame, depthView.near, depthView.far);
  spaceView.show(frame.detection);

  const rotated = frame.rotation_deg ? `, rotated ${frame.rotation_deg}°` : "";
  $("depth-info").textContent = `${frame.sensor_width} × ${frame.sensor_height}${rotated}`;
  $("cloud-info").textContent = `${(frame.points.length / 3).toLocaleString()} of ${frame.total_points.toLocaleString()} points`;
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
    for (const cell of document.querySelectorAll(".cross b, #minimum")) cell.textContent = "–";
    for (const id of ["depth-info", "cloud-info", "ground"]) $(id).textContent = "";
    $("obstacles").replaceChildren();
  }
  for (const notice of document.querySelectorAll("[data-notice]")) {
    notice.hidden = state === "streaming";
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
for (let i = 0; i < 256; i++) gradient.data.set([LUT[i * 3], LUT[i * 3 + 1], LUT[i * 3 + 2], 255], i * 4);
legend.putImageData(gradient, 0, 0);

function setRange(changed) {
  let near = Number($("near").value), far = Number($("far").value);
  if (far - near < 0.3) {
    if (changed === "near") far = near + 0.3;
    else near = Math.max(0, far - 0.3);
    $("near").value = near;
    $("far").value = far;
  }
  depthView.near = near;
  depthView.far = far;
  $("legend-near").textContent = `${near.toFixed(1)} m`;
  $("legend-far").textContent = `${far.toFixed(1)} m`;
  depthView.draw();
  cloudView?.recolour(near, far);
}
$("near").oninput = () => setRange("near");
$("far").oninput = () => setRange("far");
$("smooth").onchange = (e) => {
  depthView.smooth = e.target.checked;
  $("depth").classList.toggle("soft", e.target.checked);
  $("key-dim").hidden = !e.target.checked;
  depthView.draw();
};
$("smooth").dispatchEvent(new Event("change")); // browsers may restore the box
$("boxes").onchange = (e) => { depthView.showBoxes = e.target.checked; depthView.draw(); };
$("regions").onchange = (e) => { depthView.showRegions = e.target.checked; depthView.draw(); };
$("density").oninput = (e) => connection.setMaxPoints(Number(e.target.value));
if (cloudView) {
  $("size").oninput = (e) => { cloudView.material.size = Number(e.target.value); };
  $("colour").onchange = (e) => { cloudView.mode = e.target.value; cloudView.recolour(depthView.near, depthView.far); };
  $("reset").onclick = () => cloudView.reset();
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
