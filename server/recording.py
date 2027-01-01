"""Lossless recordings of sensor sessions (.ldrec).

File: "LDRREC1\\n", f64 Unix start time, then per frame: f64 seconds since the
start, u32 length, and the LDR1 message exactly as it was received.
"""

from __future__ import annotations

import logging
import queue
import shutil
import struct
import threading
import time
from pathlib import Path

from .protocol import HEADER_SIZE, MAX_MESSAGE_SIZE, DepthFrame, decode_frame

log = logging.getLogger("lidar.recording")
MAGIC = b"LDRREC1\n"
_START = struct.Struct("<d")
_ENTRY = struct.Struct("<dI")
MIN_FREE_BYTES = 1_000_000_000


class RecordingError(ValueError):
    """The file is not a usable recording."""


class Recorder:
    """Writes one file on its own thread, so that a slow disk cannot delay frames.

    If the disk cannot keep up the recording stops with an error: a file with
    silent gaps would be worse than a short one.
    """

    def __init__(self, folder: Path, name: str) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{time.strftime('%Y-%m-%d_%H%M%S')}_{name}"
        for n in range(1000):
            self.path = folder / f"{stem}{f'-{n}' if n else ''}.ldrec"
            try:
                self._file = open(self.path, "xb")
                break
            except FileExistsError:
                continue
        else:
            raise OSError("could not choose a file name")
        self._file.write(MAGIC + _START.pack(time.time()))
        self.frames = 0
        self.bytes = 0
        self.error: str | None = None
        self._started: float | None = None
        self._queue: queue.Queue = queue.Queue(maxsize=100)
        self._thread = threading.Thread(target=self._write, name="recorder", daemon=True)
        self._thread.start()

    def add(self, data: bytes, received: float) -> None:
        if self.error:
            return
        if self._started is None:
            self._started = received
        try:
            self._queue.put_nowait((received - self._started, data))
        except queue.Full:
            self.error = "the disk is too slow"

    def _write(self) -> None:
        try:
            with self._file as file:
                while (item := self._queue.get()) is not None:
                    offset, data = item
                    if self.frames % 50 == 0 and shutil.disk_usage(self.path.parent).free < MIN_FREE_BYTES:
                        raise OSError("less than 1 GB of disk space is left")
                    file.write(_ENTRY.pack(offset, len(data)))
                    file.write(data)
                    self.frames += 1
                    self.bytes += len(data)
        except OSError as exc:
            log.exception("recording failed")
            self.error = self.error or str(exc)

    def close(self) -> None:
        """Finishes the file. Blocks until everything queued has been written."""
        while self._thread.is_alive():
            try:
                self._queue.put(None, timeout=0.2)
                break
            except queue.Full:
                continue
        self._thread.join()
        if self.frames == 0:
            self.path.unlink(missing_ok=True)

    def status(self) -> dict:
        return {"file": self.path.name, "frames": self.frames, "bytes": self.bytes, "error": self.error}


class Recording:
    """Random access to the messages of a file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.truncated = False
        self._file = open(self.path, "rb")
        try:
            self._index = self._read_index()
            if not self._index:
                raise RecordingError(f"{self.path.name} contains no frames")
            self.first: DepthFrame = decode_frame(self.message(0))
        except Exception:
            self._file.close()
            raise

    def _read_index(self) -> list[tuple[float, int, int]]:
        head = self._file.read(len(MAGIC) + _START.size)
        if len(head) < len(MAGIC) + _START.size or not head.startswith(MAGIC):
            raise RecordingError(f"{self.path.name} is not a LiDAR recording")
        self.created_unix = _START.unpack_from(head, len(MAGIC))[0]
        size, position = self.path.stat().st_size, len(head)
        index: list[tuple[float, int, int]] = []
        while position < size:
            self._file.seek(position)
            entry = self._file.read(_ENTRY.size)
            if len(entry) < _ENTRY.size:
                self.truncated = True  # the computer stopped while writing
                break
            offset, length = _ENTRY.unpack(entry)
            if not HEADER_SIZE <= length <= MAX_MESSAGE_SIZE or not offset >= (index[-1][0] if index else 0):
                raise RecordingError(f"{self.path.name} is damaged at byte {position}")
            position += _ENTRY.size
            if position + length > size:
                self.truncated = True
                break
            index.append((offset, position, length))
            position += length
        return index

    def __len__(self) -> int:
        return len(self._index)

    def offset(self, i: int) -> float:
        return self._index[i][0]

    def message(self, i: int) -> bytes:
        _, position, length = self._index[i]
        self._file.seek(position)
        return self._file.read(length)

    def close(self) -> None:
        self._file.close()
