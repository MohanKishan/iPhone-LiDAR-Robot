"""Streams simulated frames exactly as the iPhone app does.

    python -m simulator.run --scene room --fps 10
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import random
import time

from server import sensor_client
from server.protocol import encode_frame

from .scene import SCENES, Simulator


class SimulatedFrames:
    def __init__(self, simulator: Simulator, fps: float) -> None:
        self.simulator, self.interval = simulator, 1 / fps
        self._session_id = random.getrandbits(32)

    def message(self, frame_id: int, elapsed: float) -> bytes:
        frame = self.simulator.frame(frame_id, elapsed, self._session_id, time.time())
        frame.camera = self.simulator.picture(elapsed)
        return encode_frame(frame)

    def advance(self) -> float:
        return self.interval


async def stream(url: str, simulator: Simulator, fps: float, **options) -> dict:
    return await sensor_client.stream(url, SimulatedFrames(simulator, fps), **options)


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
