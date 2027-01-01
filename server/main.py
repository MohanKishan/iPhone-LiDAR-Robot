"""FastAPI server: /ws/sensor takes LDR1 frames in, /ws/view sends LDV1 out."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import socket
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from urllib.parse import urlsplit

import cv2
import psutil
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import hub as hub_module
from .config import ROOT, AppConfig, PerceptionConfig, load_config
from .hub import FrameGate, Hub, SensorLink
from .protocol import MAX_MESSAGE_SIZE, VERSION, DepthFormat, ProtocolError, decode_frame
from .view_protocol import encode_view

log = logging.getLogger("lidar.server")
LOOPBACK = {"127.0.0.1", "::1"}
STATUS_INTERVAL_S = 0.25


Fraction = Annotated[float, Field(ge=0, le=1)]


class WasteCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    action: Literal["start", "stop"]
    area: tuple[Fraction, Fraction, Fraction, Fraction] = (0, 0, 1, 1)  # x0, y0, x1, y1 of the upright picture


def same_origin(connection: Request | WebSocket) -> bool:
    """Stops other web pages in the user's browser from talking to this server."""
    origin = connection.headers.get("origin")
    return origin is None or urlsplit(origin).netloc == connection.headers.get("host")


def is_local(connection: Request | WebSocket) -> bool:
    """A browser on this computer may also have opened the page by its network address."""
    own = LOOPBACK | {address for _, address in lan_addresses()}
    client = connection.client.host if connection.client else None
    # Checking the host name as well stops web pages that point their own name at this computer.
    named = urlsplit(f"//{connection.headers.get('host', '')}").hostname
    return client in own and named in own | {"localhost"} and same_origin(connection)


def require_local(request: Request) -> None:
    if not is_local(request):
        raise HTTPException(403, "this can only be changed on the server computer")


async def _close(websocket: WebSocket, code: int, reason: str) -> None:
    with contextlib.suppress(RuntimeError, WebSocketDisconnect, asyncio.TimeoutError):
        await asyncio.wait_for(websocket.close(code, reason), 2)


def create_app(config: AppConfig | None = None) -> FastAPI:
    config = config or load_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.hub = Hub(config)
        worker = asyncio.create_task(app.state.hub.run())
        yield
        worker.cancel()
        app.state.hub.close()

    app = FastAPI(title="iPhone LiDAR perception", lifespan=lifespan)
    closing: set[asyncio.Task] = set()

    @app.websocket("/ws/sensor")
    async def sensor(websocket: WebSocket) -> None:
        hub: Hub = app.state.hub
        await websocket.accept()
        token = websocket.headers.get("x-sensor-token", "")
        if not same_origin(websocket) or (
            config.sensor_token
            and not hmac.compare_digest(token.encode(), config.sensor_token.encode())
        ):
            await _close(websocket, hub_module.CLOSE_UNAUTHORISED, "sensor token rejected")
            return
        address = websocket.client.host if websocket.client else "unknown"
        link = SensorLink(websocket, address, FrameGate(config.max_frame_lag_s))
        errors = late = 0
        try:
            await websocket.send_json({"type": "hello", "protocol": VERSION, "depth_formats": [int(f) for f in DepthFormat], "camera": True})
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                received = time.monotonic()
                data = message.get("bytes")
                try:
                    if data is None:
                        raise ProtocolError("expected a binary message")
                    frame = decode_frame(data)
                except ProtocolError as exc:
                    errors += 1
                    if hub.active is link:
                        hub.counters.invalid += 1
                    hub.last_error = f"invalid frame from {address}: {exc}"
                    log.warning(hub.last_error)
                    await websocket.send_json({"type": "error", "message": str(exc)})
                    if errors >= hub_module.MAX_CONSECUTIVE_ERRORS:
                        await _close(websocket, hub_module.CLOSE_TOO_MANY_ERRORS, "too many invalid frames")
                        return
                    continue
                errors = 0
                admitted, displaced = hub.admit(link, frame)
                if displaced is not None:
                    task = asyncio.create_task(
                        _close(displaced.websocket, hub_module.CLOSE_REPLACED, "replaced by another sensor")
                    )
                    closing.add(task)
                    task.add_done_callback(closing.discard)
                if not admitted or hub.active is not link:
                    await _close(websocket, hub_module.CLOSE_REAL_SENSOR_ACTIVE, "a live sensor is active")
                    return
                verdict = hub.submit(link, frame, data, received)
                # The sensor limits its frames in flight by these acknowledgements.
                await websocket.send_json({"type": "ack", "frame_id": frame.frame_id, "result": verdict})
                late = late + 1 if verdict == "late" else 0
                if late >= hub_module.MAX_CONSECUTIVE_LATE:
                    await _close(websocket, hub_module.CLOSE_LAGGING, "frames arrive too late")
                    return
        except (WebSocketDisconnect, RuntimeError):
            pass  # the peer went away during a send
        finally:
            hub.release(link)

    @app.websocket("/ws/view")
    async def view(websocket: WebSocket) -> None:
        hub: Hub = app.state.hub
        if not same_origin(websocket):
            await websocket.close(1008)
            return
        await websocket.accept()
        max_points = 20_000
        camera = is_local(websocket)  # the picture shows people and papers: not for the whole network
        changed = asyncio.Event()
        hub.listeners.add(changed)

        async def receive() -> None:
            nonlocal max_points
            while True:
                text = await websocket.receive_text()
                with contextlib.suppress(ValueError, TypeError, KeyError):
                    max_points = max(100, min(int(json.loads(text)["max_points"]), 100_000))

        async def send() -> None:
            sent, next_status = 0, 0.0
            while True:
                now = time.monotonic()
                if now >= next_status:
                    await websocket.send_json(hub.status())
                    next_status = now + STATUS_INTERVAL_S
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(changed.wait(), max(0.0, next_status - now))
                changed.clear()
                # A slow viewer skips to the newest result and delays nobody else.
                latest = hub.latest
                if latest is not None and latest.sequence > sent:
                    data = await asyncio.to_thread(encode_view, latest.result, latest.sequence, max_points, camera)
                    sent = latest.sequence
                    if hub.latest is not None:
                        await websocket.send_bytes(data)

        tasks = [asyncio.create_task(receive()), asyncio.create_task(send())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            hub.listeners.discard(changed)
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for error in results:
                if isinstance(error, Exception) and not isinstance(error, (WebSocketDisconnect, RuntimeError)):
                    log.error("viewer failed", exc_info=error)
            await _close(websocket, 1000, "")

    @app.get("/api/status")
    async def status() -> dict:
        return app.state.hub.status()

    @app.get("/api/perception")
    async def perception() -> dict:
        """Obstacle result for a robot. UNKNOWN when the data is missing, old or replayed."""
        hub: Hub = app.state.hub
        mode = hub.active.mode if hub.active else None
        return {"mode": mode, "live": mode == "LIVE", **hub.detection().to_dict()}

    def sensor_addresses() -> list[str]:
        return [f"{address}:{config.port}" for _, address in lan_addresses()]

    @app.get("/api/connect")
    async def connect() -> dict:
        return {"addresses": sensor_addresses(), "needs_token": bool(config.sensor_token)}

    @app.get("/api/connect-qr")
    async def connect_qr() -> Response:
        """Opens the iPhone app with the address filled in."""
        addresses = sensor_addresses()
        if not addresses:
            raise HTTPException(404, "this computer is not on a network")
        code = cv2.QRCodeEncoder.create().encode(f"lidarstreamer://connect?address={addresses[0]}")
        code = cv2.copyMakeBorder(code, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=255)
        code = cv2.resize(code, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
        png = cv2.imencode(".png", code)[1].tobytes()
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/config")
    async def get_config() -> dict:
        return app.state.hub.engine.config.model_dump()

    @app.post("/api/config")
    async def set_config(request: Request) -> dict:
        """Changes processing settings until the server restarts."""
        require_local(request)
        try:
            changes = await request.json()
            if not isinstance(changes, dict):
                raise ValueError("expected a JSON object")
            hub: Hub = app.state.hub
            merged = PerceptionConfig.model_validate({**hub.engine.config.model_dump(), **changes})
        except ValidationError as exc:
            detail = "; ".join(f"{'.'.join(map(str, e['loc']))} {e['msg']}".strip() for e in exc.errors())
            raise HTTPException(422, detail) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        hub.engine.config = merged
        return merged.model_dump()

    @app.get("/api/waste")
    async def waste() -> dict:
        """The newest result for other programs, such as the sorting machine."""
        hub: Hub = app.state.hub
        fresh = hub.status()["connection"] == "streaming"
        mode = hub.active.mode if hub.active else None
        return {"mode": mode, "live": fresh and mode == "LIVE", "result": hub.engine.waste.latest if fresh else None}

    @app.post("/api/waste")
    async def set_waste(request: Request, command: WasteCommand) -> dict:
        require_local(request)
        detector = app.state.hub.engine.waste
        if command.action == "stop":
            detector.stop()
        else:
            x0, y0, x1, y1 = command.area
            if x1 - x0 < 0.05 or y1 - y0 < 0.05:
                raise HTTPException(422, "the area is too small")
            detector.start(command.area)
        return {"ok": True}

    @app.post("/api/recording/{action}")
    async def recording(action: Literal["start", "stop"], request: Request) -> dict:
        require_local(request)
        hub: Hub = app.state.hub
        if action == "start":
            try:
                hub.start_recording()
            except (ValueError, OSError) as exc:
                raise HTTPException(409, str(exc)) from None
            return hub.recorder.status()
        recorder = hub.take_recorder()
        if recorder is None:
            raise HTTPException(409, "not recording")
        await asyncio.to_thread(recorder.close)
        return recorder.status()

    app.mount("/", StaticFiles(directory=ROOT / "dashboard", html=True), name="dashboard")
    return app


def lan_addresses() -> list[tuple[str, str]]:
    """(interface, IPv4) for interfaces that are up. Wi-Fi first, virtual adapters last."""
    def rank(item: tuple[str, str]) -> int:
        name = item[0].lower()
        if any(word in name for word in ("virtual", "vethernet", "vmware", "vpn", "tailscale")):
            return 2
        return 0 if any(word in name for word in ("wi-fi", "wlan", "wireless")) else 1

    stats = psutil.net_if_stats()
    found = [
        (name, entry.address)
        for name, entries in psutil.net_if_addrs().items()
        if name in stats and stats[name].isup
        for entry in entries
        if entry.family == socket.AF_INET and not entry.address.startswith(("127.", "169.254."))
    ]
    return sorted(found, key=rank)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_config()
    print(f"\n  Dashboard: http://localhost:{config.port}")
    for name, address in lan_addresses():
        print(f"  iPhone:    {address}:{config.port}   ({name})")
    print("  Press Ctrl+C to stop.\n", flush=True)
    uvicorn.run(
        create_app(config), host=config.host, port=config.port, log_level="warning",
        ws="websockets-sansio", ws_max_size=MAX_MESSAGE_SIZE, ws_per_message_deflate=False,
        ws_ping_interval=5, ws_ping_timeout=5, timeout_graceful_shutdown=2,
    )


if __name__ == "__main__":
    main()
