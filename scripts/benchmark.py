"""Measures the pipeline on this computer with pre-rendered simulated frames.

    python scripts/benchmark.py            (about 20 s)

Latency runs from just before the sensor sends a frame until a viewer on the
same computer has received the processed result. Wi-Fi, the phone and browser
drawing are not included.
"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import psutil
from websockets.asyncio.client import connect

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server.protocol import encode_frame  # noqa: E402
from server.tests.helpers import free_port  # noqa: E402
from server.view_protocol import decode_view  # noqa: E402
from simulator.scene import Simulator  # noqa: E402


async def measure(port: int, fps: float, seconds: float, frames: list, process) -> None:
    sent, latency, processing = {}, [], []
    async with connect(f"ws://127.0.0.1:{port}/ws/view", max_size=None) as viewer, \
            connect(f"ws://127.0.0.1:{port}/ws/sensor", compression=None) as sensor:
        async def view():
            async for message in viewer:
                if isinstance(message, bytes):
                    now = time.perf_counter()
                    header = decode_view(message)[0]
                    latency.append((now - sent[header["frame_id"]]) * 1000)
                    processing.append(header["processing_ms"])

        async def drain():
            async for _ in sensor:
                pass

        tasks = [asyncio.create_task(view()), asyncio.create_task(drain())]
        process.cpu_percent()
        count, started = int(fps * seconds), time.perf_counter()
        for i in range(count):
            frame = frames[i % len(frames)]
            frame.frame_id, frame.timestamp = i + 1, 1000 + time.perf_counter() - started
            data = encode_frame(frame)
            sent[i + 1] = time.perf_counter()
            await sensor.send(data)
            await asyncio.sleep(max(0, started + (i + 1) / fps - time.perf_counter()))
        elapsed = time.perf_counter() - started
        cpu = process.cpu_percent()
        await asyncio.sleep(0.3)
        for task in tasks:
            task.cancel()
    print(json.dumps({
        "target_fps": fps,
        "sent_fps": round(count / elapsed, 1),
        "viewed_fps": round(len(latency) / elapsed, 1),
        "latency_ms_median_p95": np.percentile(latency, [50, 95]).round(1).tolist(),
        "processing_ms_median_p95": np.percentile(processing, [50, 95]).round(1).tolist(),
        "sensor_mbit_s": round(len(data) * 8 * count / elapsed / 1e6, 1),
        "server_cpu_percent_of_one_core": round(cpu),
        "server_memory_mb": round(process.memory_info().rss / 1e6),
    }))


def main() -> None:
    simulator = Simulator("room")
    frames = [simulator.frame(0, i * 0.1) for i in range(30)]
    port = free_port()
    with tempfile.TemporaryDirectory() as folder:
        config = Path(folder) / "config.json"
        config.write_text(json.dumps({"host": "127.0.0.1", "port": port}))
        server = subprocess.Popen(
            [sys.executable, "-m", "server.main"], cwd=ROOT, stdout=subprocess.DEVNULL,
            env={**os.environ, "LIDAR_CONFIG": str(config)},
        )
        try:
            process = psutil.Process(server.pid)
            # A virtual environment's python.exe starts the real one as a child.
            deadline = time.monotonic() + 15
            while not any(c.laddr.port == port for p in [process, *process.children()] for c in p.net_connections()):
                if time.monotonic() > deadline or server.poll() is not None:
                    raise SystemExit("server did not start")
                time.sleep(0.1)
            process = next(iter(process.children()), process)
            for fps, seconds in ((10, 6), (30, 5), (60, 4)):
                asyncio.run(measure(port, fps, seconds, frames, process))
        finally:
            for child in psutil.Process(server.pid).children():
                child.kill()
            server.kill()
            server.wait()


if __name__ == "__main__":
    main()
