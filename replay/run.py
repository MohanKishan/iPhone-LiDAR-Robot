"""Plays a recording through the same WebSocket protocol as the iPhone.

    python -m replay.run                     the newest recording
    python -m replay.run FILE --loop --speed 0.5

Every frame is marked as a replay. Depth, confidence, intrinsics and pose are
sent unchanged; only the frame id, time, session id and replay flag are new.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import random
import time
from pathlib import Path

from server.config import RECORDINGS
from server.protocol import Source, as_replay
from server.recording import Recording, RecordingError
from server.sensor_client import stream

MAX_GAP_S = 2.0  # longer pauses, such as lost Wi-Fi, are shortened to this


class Replay:
    def __init__(self, recording: Recording, *, speed: float = 1.0, loop: bool = False) -> None:
        self.recording = recording
        self.speed = speed
        self.loop = loop
        self._i = 0
        self._session_id = random.getrandbits(32)

    def message(self, frame_id: int, elapsed: float) -> bytes:
        return as_replay(self.recording.message(self._i), frame_id, elapsed, self._session_id)

    def advance(self) -> float | None:
        self._i += 1
        if self._i < len(self.recording):
            gap = self.recording.offset(self._i) - self.recording.offset(self._i - 1)
            return min(gap, MAX_GAP_S) / self.speed
        if not self.loop:
            return None
        self._i = 0
        return 0.1 / self.speed


def newest() -> Path:
    files = sorted(RECORDINGS.glob("*.ldrec"), key=lambda p: p.stat().st_mtime)
    if not files:
        raise RecordingError(f"no recordings in {RECORDINGS}")
    return files[-1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Replays a recorded sensor session (not live)")
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("--url", default="ws://127.0.0.1:8000/ws/sensor")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--token")
    args = parser.parse_args()
    if not 0.1 <= args.speed <= 10:
        parser.error("--speed must be between 0.1 and 10")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    try:
        recording = Recording(args.file or newest())
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Cannot replay: {exc}") from None
    what = "iPhone LiDAR" if recording.first.source == Source.IPHONE_LIDAR else "SIMULATED data"
    seconds = recording.offset(len(recording) - 1)
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(recording.created_unix))
    print(f"REPLAY, not live: {recording.path.name}, {what}, {when}, {len(recording)} frames, {seconds:.0f} s", flush=True)
    if recording.truncated:
        print("The recording was cut off; its complete frames are played.")
    try:
        print(asyncio.run(stream(args.url, Replay(recording, speed=args.speed, loop=args.loop), token=args.token)))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
