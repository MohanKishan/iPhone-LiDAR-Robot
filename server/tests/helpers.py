from __future__ import annotations

import contextlib
import socket
import threading
import time

import numpy as np
import uvicorn

from server.config import AppConfig, PerceptionConfig
from server.main import create_app
from server.protocol import MAX_MESSAGE_SIZE, DepthFrame, Intrinsics, Source

K = Intrinsics(1340.0, 1340.0, 959.5, 719.5, 1920, 1440)
RAW = PerceptionConfig(noise_filter=False)


def make_frame(depth=None, frame_id=1, timestamp=1.0, **kwargs) -> DepthFrame:
    if depth is None:
        depth = np.full((192, 256), 2.0, np.float32)
    kwargs.setdefault("source", Source.SIMULATOR)
    kwargs.setdefault("confidence", np.full(depth.shape, 2, np.uint8))
    kwargs.setdefault("intrinsics", K)
    kwargs.setdefault("pose", np.eye(4))
    return DepthFrame(frame_id=frame_id, timestamp=timestamp, depth=depth, **kwargs)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def running_server(port: int | None = None, **settings):
    """A real uvicorn server on a loopback port. Yields (port, app)."""
    port = port or free_port()
    app = create_app(AppConfig(host="127.0.0.1", port=port, **settings))
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="error", ws="websockets-sansio",
        ws_max_size=MAX_MESSAGE_SIZE, ws_per_message_deflate=False, timeout_graceful_shutdown=1,
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline and thread.is_alive(), "server did not start"
        time.sleep(0.02)
    try:
        yield port, app
    finally:
        server.should_exit = True
        thread.join(10)
