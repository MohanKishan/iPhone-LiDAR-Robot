// Decodes LDV1 messages (see server/view_protocol.py) and keeps the socket open.

export function decode(buffer) {
  const view = new DataView(buffer);
  if (view.getUint32(0) !== 0x4c445631) throw new Error("not an LDV1 message");
  const length = view.getUint32(4, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 8, length)));
  const arrays = {};
  for (const [name, s] of Object.entries(header.sections)) {
    const start = 8 + length + s.offset;
    arrays[name] = s.dtype === "f4"
      ? new Float32Array(buffer, start, s.bytes / 4)
      : new Uint8Array(buffer, start, s.bytes);
  }
  return { ...header, ...arrays };
}

export class Connection {
  constructor({ onFrame, onStatus, onClose }) {
    Object.assign(this, { onFrame, onStatus, onClose });
    this.maxPoints = 50000; // all of them: a frame has 49,152 pixels
    this.delay = 500;
    this.open();
  }

  open() {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${scheme}://${location.host}/ws/view`);
    socket.binaryType = "arraybuffer";
    this.socket = socket;
    socket.onopen = () => { this.delay = 500; this.setMaxPoints(this.maxPoints); };
    socket.onmessage = ({ data }) => {
      if (typeof data === "string") this.onStatus(JSON.parse(data));
      else this.receive(decode(data));
    };
    socket.onclose = () => {
      this.onClose();
      setTimeout(() => this.open(), this.delay);
      this.delay = Math.min(this.delay * 2, 5000);
    };
  }

  /** Depth and camera picture belong together, so the frame waits the few milliseconds for the picture. */
  async receive(frame) {
    if (frame.camera) {
      const jpeg = new Blob([frame.camera], { type: "image/jpeg" });
      frame.picture = await createImageBitmap(jpeg, { colorSpaceConversion: "none" }).catch(() => null);
      if (frame.sequence < this.shown && frame.session_id === this.session) return frame.picture?.close(); // overtaken
    }
    this.shown = frame.sequence;
    this.session = frame.session_id;
    this.onFrame(frame);
  }

  setMaxPoints(count) {
    this.maxPoints = count;
    if (this.socket.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify({ max_points: count }));
  }
}
