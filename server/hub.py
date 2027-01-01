"""Sensor connection state, frame ordering, latest-only processing, watchdog."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .config import AppConfig
from .engine import PerceptionEngine, PerceptionResult
from .obstacle_detector import Detection, unknown
from .protocol import DepthFrame, Source

log = logging.getLogger("lidar.hub")

CLOSE_REPLACED = 4001  # a newer sensor took over; do not reconnect
CLOSE_UNAUTHORISED = 4002
CLOSE_REAL_SENSOR_ACTIVE = 4003  # a simulator may not displace an iPhone
CLOSE_TOO_MANY_ERRORS = 4004
CLOSE_LAGGING = 4008  # reconnect to drop the backlog

MAX_CONSECUTIVE_ERRORS = 10
MAX_CONSECUTIVE_LATE = 20


class RateMeter:
    """Events and bytes per second over a sliding window."""

    def __init__(self, window_s: float = 2.0) -> None:
        self.window = window_s
        self._events: deque[tuple[float, int]] = deque()

    def add(self, size: int = 0, now: float | None = None) -> None:
        self._events.append((time.monotonic() if now is None else now, size))

    def rates(self, now: float | None = None) -> tuple[float, float]:
        now = time.monotonic() if now is None else now
        while self._events and self._events[0][0] < now - self.window:
            self._events.popleft()
        if len(self._events) < 2:
            return 0.0, 0.0
        span = max(now - self._events[0][0], 1e-3)
        return (len(self._events) - 1) / span, sum(s for _, s in self._events) / span


class FrameGate:
    """Accepts frames that are in order and not late.

    Sensor and laptop clocks are not synchronised, so lateness is measured
    against the fastest delivery seen on this connection.
    """

    def __init__(self, max_lag_s: float) -> None:
        self.max_lag = max_lag_s
        self.lag = 0.0
        self._last_id = -1
        self._last_timestamp = -1.0
        self._last_received = 0.0
        self._offset: float | None = None

    def check(self, frame: DepthFrame, received: float) -> tuple[str, int]:
        """Returns ("ok" | "out_of_order" | "late", frame ids skipped by the sender)."""
        if frame.frame_id <= self._last_id or frame.timestamp <= self._last_timestamp:
            return "out_of_order", 0
        skipped = frame.frame_id - self._last_id - 1 if self._last_id >= 0 else 0
        offset = received - frame.timestamp
        if self._offset is None:
            self._offset = offset
        else:
            # The small leak follows clock drift of up to 100 ppm.
            leak = 1e-4 * (received - self._last_received)
            self._offset = min(offset, self._offset + leak)
        self.lag = offset - self._offset
        self._last_id, self._last_timestamp = frame.frame_id, frame.timestamp
        self._last_received = received
        return ("late" if self.lag > self.max_lag else "ok"), skipped


@dataclass(eq=False)
class SensorLink:
    """One sensor connection."""

    websocket: object
    address: str
    gate: FrameGate
    source: Source | None = None
    session_id: int = 0


@dataclass
class Counters:
    received: int = 0
    processed: int = 0
    invalid: int = 0
    out_of_order: int = 0
    late: int = 0
    skipped_by_sensor: int = 0
    superseded: int = 0  # replaced by a newer frame before being processed


@dataclass
class Published:
    sequence: int
    received: float  # monotonic
    result: PerceptionResult


class Hub:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.engine = PerceptionEngine(config.perception)
        self.active: SensorLink | None = None
        self.latest: Published | None = None
        self.counters = Counters()
        self.incoming = RateMeter()
        self.processing = RateMeter()
        self.last_error: str | None = None
        self.listeners: set[asyncio.Event] = set()
        self._pending: tuple[SensorLink, DepthFrame, float] | None = None
        self._wake = asyncio.Event()
        self._sequence = 0
        self._needs_reset = False
        self._executor = ThreadPoolExecutor(1, thread_name_prefix="perception")

    # Sensor side

    def admit(self, link: SensorLink, frame: DepthFrame) -> tuple[bool, SensorLink | None]:
        """Decides whether this link may be the sensor. Returns (ok, displaced link)."""
        if link.source is not None and frame.source != link.source:
            return False, None  # one connection cannot change what it is
        link.source, link.session_id = frame.source, frame.session_id
        if self.active is link:
            return True, None
        if (
            self.active is not None
            and self.active.source == Source.IPHONE_LIDAR
            and frame.source != Source.IPHONE_LIDAR
        ):
            return False, None
        displaced, self.active = self.active, link
        self._forget_sensor_data()
        self.counters = Counters()
        self.last_error = None
        log.info("sensor active: %s from %s", frame.source.name, link.address)
        return True, displaced

    def submit(self, link: SensorLink, frame: DepthFrame, size: int, received: float) -> str:
        self.counters.received += 1
        self.incoming.add(size, received)
        verdict, skipped = link.gate.check(frame, received)
        self.counters.skipped_by_sensor += skipped
        if verdict == "out_of_order":
            self.counters.out_of_order += 1
        elif verdict == "late":
            self.counters.late += 1
        else:
            if self._pending is not None:
                self.counters.superseded += 1
            self._pending = (link, frame, received)  # a single slot: newest wins
            self._wake.set()
        return verdict

    def release(self, link: SensorLink) -> None:
        if self.active is link:
            self.active = None
            self._forget_sensor_data()
            log.info("sensor disconnected: %s", link.address)

    def _forget_sensor_data(self) -> None:
        # Never let readings from one sensor appear under another one's name.
        self._pending = None
        self.latest = None
        self._needs_reset = True
        self.incoming, self.processing = RateMeter(), RateMeter()
        self._notify()

    # Processing

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            await self._wake.wait()
            self._wake.clear()
            if self._pending is None:
                continue
            link, frame, received = self._pending
            self._pending = None
            if self._needs_reset:
                self.engine.reset()
                self._needs_reset = False
            try:
                result = await loop.run_in_executor(self._executor, self.engine.process, frame)
            except Exception as exc:  # keep serving, but fail safe
                log.exception("processing failed")
                self.last_error = f"processing failed: {exc}"
                self.latest = None
                continue
            if self.active is not link:
                continue
            self._sequence += 1
            self.counters.processed += 1
            self.processing.add()
            self.latest = Published(self._sequence, received, result)
            self._notify()

    def _notify(self) -> None:
        for event in self.listeners:
            event.set()

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    # Output

    def detection(self) -> Detection:
        """The current safety state. Old data is never reported as current."""
        latest = self.latest
        if latest is None:
            return unknown(self.last_error or "no sensor data")
        age = time.monotonic() - latest.received
        if age > self.config.sensor_timeout_s:
            return unknown(f"sensor timeout: last frame {age:.1f} s ago")
        return latest.result.detection

    def status(self) -> dict:
        fps, throughput = self.incoming.rates()
        active, latest = self.active, self.latest
        age = None if latest is None else time.monotonic() - latest.received
        if active is None:
            connection = "waiting"
        elif age is None or age > self.config.sensor_timeout_s:
            connection = "stalled"
        else:
            connection = "streaming"
        detection = self.detection()
        return {
            "type": "status",
            "connection": connection,
            "source": active.source.name if active else None,
            "simulated": bool(active and active.source == Source.SIMULATOR),
            "sensor_address": active.address if active else None,
            "session_id": active.session_id if active else None,
            "incoming_fps": fps,
            "processing_fps": self.processing.rates()[0],
            "throughput_bytes_s": throughput,
            "transport_lag_ms": active.gate.lag * 1000 if active else None,
            "frame_age_ms": None if age is None else age * 1000,
            "counters": dict(vars(self.counters)),
            "safety": {
                "state": detection.state,
                "motion_allowed": detection.motion_allowed,
                "reason": detection.reason,
                "nearest_m": detection.nearest_m,
            },
            "last_error": self.last_error,
        }
