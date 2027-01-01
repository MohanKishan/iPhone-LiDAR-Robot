"""Streams simulated frames exactly as the iPhone app does.

    python -m simulator.run --scene room --fps 10
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import time

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from server.hub import CLOSE_REPLACED, CLOSE_UNAUTHORISED
from server.protocol import encode_frame

from .scene import SCENES, Simulator

log = logging.getLogger("simulator")
MAX_IN_FLIGHT = 2


class StopStreaming(Exception):
    """The server told this sensor not to come back."""


async def stream(
    url: str, simulator: Simulator, fps: float, *, token: str | None = None,
    duration: float | None = None, session_id: int | None = None,
) -> dict:
    """Streams until `duration` has passed, reconnecting when the link drops."""
    session_id = random.getrandbits(32) if session_id is None else session_id
    started = time.monotonic()
    stats = {"sent": 0, "acked": 0, "dropped": 0, "connections": 0, "errors": 0}
    headers = {"X-Sensor-Token": token} if token else {}
    frame_id, backoff = 0, 0.5

    def finished() -> bool:
        return duration is not None and time.monotonic() - started >= duration

    while not finished():
        try:
            async with connect(
                url, additional_headers=headers, compression=None, open_timeout=3, close_timeout=1,
                ping_interval=5, ping_timeout=5,
            ) as ws:
                hello = json.loads(await asyncio.wait_for(ws.recv(), 3))
                if hello.get("type") != "hello":
                    raise ConnectionError("unexpected greeting")
                stats["connections"] += 1
                backoff = 0.5
                log.info("connected to %s", url)
                in_flight: set[int] = set()

                async def read_replies() -> None:
                    async for text in ws:
                        reply = json.loads(text)
                        if reply["type"] == "ack":
                            in_flight.discard(reply["frame_id"])
                            stats["acked"] += 1
                        else:
                            in_flight.clear()
                            stats["errors"] += 1
                            log.warning("server: %s", reply)

                reader = asyncio.create_task(read_replies())
                try:
                    next_due = time.monotonic()
                    while not finished():
                        if reader.done():
                            reader.result()
                            await ws.wait_closed()
                            raise ConnectionError(f"closed: {ws.close_code} {ws.close_reason}")
                        # Frame ids also advance for dropped frames, as on the phone.
                        frame_id += 1
                        if len(in_flight) < MAX_IN_FLIGHT:
                            frame = await asyncio.to_thread(
                                simulator.frame, frame_id, time.monotonic() - started, session_id, time.time()
                            )
                            in_flight.add(frame_id)
                            await ws.send(encode_frame(frame))
                            stats["sent"] += 1
                        else:
                            stats["dropped"] += 1
                        next_due = max(next_due + 1 / fps, time.monotonic() - 1 / fps)
                        await asyncio.sleep(max(0.0, next_due - time.monotonic()))
                    await asyncio.sleep(0.1)  # let the last replies arrive
                finally:
                    reader.cancel()
                    await asyncio.gather(reader, return_exceptions=True)
                    if ws.close_code in (CLOSE_REPLACED, CLOSE_UNAUTHORISED):
                        raise StopStreaming(ws.close_reason)
        except StopStreaming as exc:
            log.error("stopped: %s", exc)
            return stats
        except (OSError, ConnectionClosed, InvalidHandshake, asyncio.TimeoutError) as exc:
            if finished():
                break
            log.warning("%s; retrying in %.1f s", exc or type(exc).__name__, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 5)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulated LiDAR sensor (not real measurements)")
    parser.add_argument("--url", default="ws://127.0.0.1:8000/ws/sensor")
    parser.add_argument("--scene", choices=sorted(SCENES), default="room")
    parser.add_argument("--fps", type=float, default=10)
    parser.add_argument("--roll", type=float, default=0, help="phone roll in degrees; 90 is portrait")
    parser.add_argument("--no-noise", action="store_true")
    parser.add_argument("--duration", type=float)
    parser.add_argument("--token")
    args = parser.parse_args()
    if not 0.1 <= args.fps <= 60:
        parser.error("--fps must be between 0.1 and 60")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    print("SIMULATION: these frames are synthetic, not LiDAR measurements.", flush=True)
    simulator = Simulator(args.scene, noise=not args.no_noise, roll_deg=args.roll)
    try:
        print(asyncio.run(stream(args.url, simulator, args.fps, token=args.token, duration=args.duration)))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
