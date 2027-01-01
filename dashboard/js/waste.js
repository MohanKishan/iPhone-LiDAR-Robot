// The waste panel: learning the empty basket, the current item, and the items before it.
const $ = (id) => document.getElementById(id);
const mm = (value) => (value == null ? "?" : value.toFixed(0));
export const sizeText = (o) => (o.length_mm == null ? "measuring" : `${mm(o.length_mm)} × ${mm(o.width_mm)} × ${mm(o.height_mm)} mm`);

async function send(body) {
  try {
    const response = await fetch("/api/waste", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!response.ok) throw new Error((await response.json()).detail);
    return "";
  } catch (error) {
    return `Could not change waste mode: ${error.message}`;
  }
}

export class WastePanel {
  constructor(depthView) {
    this.view = depthView;
    this.note = "";
    $("waste-start").onclick = () => {
      if (!depthView.frame) return this.say("Connect the phone first.");
      this.say("Empty the basket, then drag a rectangle around its inside in the picture on the left.");
      depthView.pickArea(async (area) => this.say(await send({ action: "start", area })));
    };
    $("waste-again").onclick = async () => this.say(await send({ action: "start", area: this.area }));
    $("waste-stop").onclick = async () => { depthView.pickArea(null); this.say(await send({ action: "stop" })); };
  }

  say(text) {
    this.note = text;
    this.show(this.view.frame?.waste);
  }

  show(waste) {
    this.area = waste?.area ?? this.area;
    $("waste-again").hidden = $("waste-stop").hidden = !waste;
    $("waste-start").textContent = waste ? "Draw a new area" : "Start waste mode";
    const item = waste?.item;
    $("waste-state").textContent = { learning: "Learning", failed: "Not ready", ready: item ? "Item found" : "Basket empty" }[waste?.state] ?? "Off";
    $("waste-message").textContent = this.note || waste?.message
      || (item && !item.measured ? "The LiDAR gets no depth from this item. Length and width are estimates from the camera." : "");
    $("waste-size").textContent = !item ? "–" : item.still ? sizeText(item) : `moving, ${item.speed_m_s.toFixed(1)} m/s`;
    $("waste-done").replaceChildren(...(waste?.done ?? []).slice(0, 6).map((d) => {
      const row = document.createElement("tr");
      const size = !d.settled ? "did not rest" : d.measured ? sizeText(d) : `${sizeText(d)}, estimate`;
      for (const text of [`#${d.id}`, size, `${d.top_speed_m_s.toFixed(1)} m/s`]) row.append(Object.assign(document.createElement("td"), { textContent: text }));
      return row;
    }));
  }
}
