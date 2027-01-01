"""The sending side of LDR1, shared by the simulator and the replay tool."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Protocol

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from .hub import CLOSE_REPLACED, CLOSE_UNAUTHORISED

log = logging.getLogger("sensor")
MAX_IN_FLIGHT = 2


class FrameSource(Protocol):
    def message(self, frame_id: int, elapsed: float) -> bytes:
        """The current frame as an LDR1 message. Called on a worker thread."""

    def advance(self) -> float | None:
        """Moves to the next frame. Returns the seconds until it, or None at the end."""


class StopStreaming(Exception):
    """The server told this sensor not to come back."""


async def stream(
    url: str, source: FrameSource, *, token: str | None = None, duration: float | None = None
) -> dict:
    """Streams until the source ends or `duration` passes, reconnecting when the link drops."""
    started = time.monotonic()
    stats = {"sent": 0, "acked": 0, "dropped": 0, "connections": 0, "errors": 0}
    headers = {"X-Sensor-Token": token} if token else {}
    frame_id, backoff, ended = 0, 0.5, False

    def finished() -> bool:
        return ended or (duration is not None and time.monotonic() - started >= duration)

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
                log.info("connected to %s", url)
                in_flight: set[int] = set()

                async def read_replies() -> None:
                    nonlocal backoff
                    async for text in ws:
                        reply = json.loads(text)
                        if reply["type"] == "ack":
                            backoff = 0.5  # accepted, not merely connected
                            in_flight.discard(reply["frame_id"])
                            stats["acked"] += 1
                        else:
                            in_flight.clear()
                            stats["errors"] += 1
                            log.warning("server: %s", reply)

                reader = asyncio.create_task(read_replies())
                try:
                    due = time.monotonic()
                    while not finished():
                        if reader.done():
                            reader.result()
                            await ws.wait_closed()
                            raise ConnectionError(f"closed: {ws.close_code} {ws.close_reason}")
                        # Frame ids also advance for dropped frames, as on the phone.
                        frame_id += 1
                        if len(in_flight) < MAX_IN_FLIGHT:
                            data = await asyncio.to_thread(source.message, frame_id, time.monotonic() - started)
                            in_flight.add(frame_id)
                            await ws.send(data)
                            stats["sent"] += 1
                        else:
                            stats["dropped"] += 1
                        interval = source.advance()
                        if interval is None:
                            ended = True
                            break
                        due = max(due + interval, time.monotonic() - interval)
                        await asyncio.sleep(max(0.0, due - time.monotonic()))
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
