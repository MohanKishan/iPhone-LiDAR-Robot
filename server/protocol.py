"""LDR1 binary sensor protocol: one WebSocket binary message per depth frame.

See docs/PROTOCOL.md. The Swift encoder in ios/LDRProtocol must produce the same
bytes; docs/golden_frame.bin is checked by both test suites.
"""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from enum import IntEnum

import numpy as np

MAGIC = b"LDR1"
VERSION = 1

# Little-endian, no implicit padding. Offsets are listed in docs/PROTOCOL.md.
HEADER = struct.Struct("<4sHHBBBBHHQdd4fHHBBH16fIIII")
HEADER_SIZE = HEADER.size
assert HEADER_SIZE == 144

MAX_DIMENSION = 2048
MAX_PIXELS = 1_000_000
MAX_CAMERA_BYTES = 1_000_000
MAX_MESSAGE_SIZE = HEADER_SIZE + MAX_PIXELS * 5 + MAX_CAMERA_BYTES


class Source(IntEnum):
    IPHONE_LIDAR = 1
    SIMULATOR = 2


class DepthFormat(IntEnum):
    FLOAT32_METRES = 1
    PACKED = 2  # depth and confidence, compressed together; see pack()


class ConfidenceFormat(IntEnum):
    NONE = 0
    UINT8_ARKIT = 1  # 0 low, 1 medium, 2 high


class Tracking(IntEnum):
    NOT_AVAILABLE = 0
    LIMITED = 1
    NORMAL = 2


PACKED_UNITS_PER_METRE = 2000  # half a millimetre, far below the sensor noise

FLAG_SMOOTHED = 1
FLAG_REPLAY = 2  # recorded earlier; never live, whatever the source


class ProtocolError(ValueError):
    """The message is not a valid LDR1 frame."""


@dataclass(frozen=True)
class Intrinsics:
    """Pinhole intrinsics. The origin is the centre of the upper-left pixel."""

    fx: float
    fy: float
    cx: float
    cy: float
    width: int
    height: int

    def scaled_to(self, width: int, height: int) -> "Intrinsics":
        sx, sy = width / self.width, height / self.height
        # Pixel centres are integers, so the image edge is at -0.5, not at 0.
        return Intrinsics(
            self.fx * sx,
            self.fy * sy,
            (self.cx + 0.5) * sx - 0.5,
            (self.cy + 0.5) * sy - 0.5,
            width,
            height,
        )


@dataclass
class DepthFrame:
    frame_id: int
    timestamp: float  # sensor monotonic clock, seconds
    source: Source
    depth: np.ndarray  # (H, W) float32, metres along the optical axis
    confidence: np.ndarray | None  # (H, W) uint8, 0..2
    intrinsics: Intrinsics  # at the camera's reference resolution
    pose: np.ndarray  # 4x4 camera-to-world, ARKit axes (x right, y up, z back)
    tracking: Tracking = Tracking.NORMAL
    sent_unix: float = 0.0
    session_id: int = 0
    flags: int = 0
    camera: bytes | None = None  # JPEG of the same moment and view, in sensor orientation. Display only.

    @property
    def replay(self) -> bool:
        return bool(self.flags & FLAG_REPLAY)

    @property
    def live(self) -> bool:
        """Measured by a real sensor just now."""
        return self.source == Source.IPHONE_LIDAR and not self.replay

    @property
    def width(self) -> int:
        return self.depth.shape[1]

    @property
    def height(self) -> int:
        return self.depth.shape[0]


def pack(depth: np.ndarray, confidence: np.ndarray | None) -> bytes:
    """Half-millimetre steps, each pixel as the difference from its left neighbour,
    low bytes then high bytes then confidence, as one raw deflate stream."""
    steps = np.nan_to_num(depth.astype(np.float32) * PACKED_UNITS_PER_METRE, nan=0, posinf=0, neginf=0)
    steps = np.floor(np.clip(steps + 0.5, 0, 65535)).astype(np.uint16)
    delta = steps.copy()
    delta[:, 1:] -= steps[:, :-1]
    zigzag = (delta << 1) ^ (0 - (delta >> 15)).astype(np.uint16)
    raw = (zigzag & 255).astype(np.uint8).tobytes() + (zigzag >> 8).astype(np.uint8).tobytes()
    if confidence is not None:
        raw += confidence.astype(np.uint8).tobytes()
    compressor = zlib.compressobj(5, zlib.DEFLATED, -15)
    return compressor.compress(raw) + compressor.flush()


def unpack(data: bytes, height: int, width: int, has_confidence: bool) -> tuple[np.ndarray, np.ndarray | None]:
    pixels = width * height
    expected = pixels * (3 if has_confidence else 2)
    stream = zlib.decompressobj(-15)
    try:
        raw = stream.decompress(data, expected + 1)  # never inflates beyond the frame size
    except zlib.error as exc:
        raise ProtocolError(f"damaged depth data: {exc}") from None
    if len(raw) != expected or not stream.eof or stream.unused_data:
        raise ProtocolError("packed payload size does not match dimensions")
    planes = np.frombuffer(raw, np.uint8)
    zigzag = planes[:pixels].astype(np.uint16) | (planes[pixels:2 * pixels].astype(np.uint16) << 8)
    delta = (zigzag >> 1) ^ (0 - (zigzag & 1)).astype(np.uint16)
    steps = np.cumsum(delta.reshape(height, width), axis=1, dtype=np.uint16)
    depth = steps.astype(np.float32) / np.float32(PACKED_UNITS_PER_METRE)
    return depth, planes[2 * pixels:].reshape(height, width) if has_confidence else None


def encode_frame(frame: DepthFrame, packed: bool = False) -> bytes:
    height, width = frame.depth.shape
    depth = np.ascontiguousarray(frame.depth, dtype="<f4").tobytes()
    conf = b""
    conf_format = ConfidenceFormat.NONE
    if frame.confidence is not None:
        if frame.confidence.shape != frame.depth.shape:
            raise ValueError("confidence and depth shapes differ")
        conf = np.ascontiguousarray(frame.confidence, dtype=np.uint8).tobytes()
        conf_format = ConfidenceFormat.UINT8_ARKIT
    depth_format = DepthFormat.FLOAT32_METRES
    if packed:
        depth_format, depth, conf = DepthFormat.PACKED, pack(frame.depth, frame.confidence), b""
    k = frame.intrinsics
    header = HEADER.pack(
        MAGIC, VERSION, HEADER_SIZE,
        frame.source, depth_format, conf_format, frame.flags,
        width, height, frame.frame_id, frame.timestamp, frame.sent_unix,
        k.fx, k.fy, k.cx, k.cy, k.width, k.height,
        frame.tracking, 0, 0,
        *np.asarray(frame.pose, dtype=np.float32).T.reshape(-1).tolist(),  # column-major
        len(depth), len(conf), frame.session_id, len(frame.camera or b""),
    )
    return header + depth + conf + (frame.camera or b"")


def without_camera(data: bytes) -> bytes:
    """A valid message with its camera picture removed."""
    size = struct.unpack_from("<I", data, 140)[0]
    return data[:140] + bytes(4) + data[144:len(data) - size] if size else data


def as_replay(data: bytes, frame_id: int, timestamp: float, session_id: int) -> bytes:
    """A recorded message, marked as replay and renumbered. Measurements are untouched."""
    out = bytearray(data)
    out[11] |= FLAG_REPLAY
    struct.pack_into("<Qd", out, 16, frame_id, timestamp)
    struct.pack_into("<I", out, 136, session_id)
    return bytes(out)


def decode_frame(data: bytes) -> DepthFrame:
    if len(data) < HEADER_SIZE:
        raise ProtocolError(f"message too short: {len(data)} bytes")
    f = HEADER.unpack_from(data)
    magic, version, header_size, source, depth_format, conf_format, flags = f[:7]
    width, height, frame_id, timestamp, sent_unix = f[7:12]
    fx, fy, cx, cy, ref_w, ref_h, tracking, _, _ = f[12:21]
    pose_values = f[21:37]
    depth_bytes, conf_bytes, session_id, camera_bytes = f[37:]

    if magic != MAGIC:
        raise ProtocolError("bad magic")
    if version != VERSION:
        raise ProtocolError(f"unsupported version {version}")
    if header_size != HEADER_SIZE:
        raise ProtocolError(f"unexpected header size {header_size}")
    try:
        source, tracking = Source(source), Tracking(tracking)
        depth_format, conf_format = DepthFormat(depth_format), ConfidenceFormat(conf_format)
    except ValueError as exc:
        raise ProtocolError(str(exc)) from None
    if not (8 <= width <= MAX_DIMENSION and 8 <= height <= MAX_DIMENSION):
        raise ProtocolError(f"invalid dimensions {width}x{height}")
    pixels = width * height
    if pixels > MAX_PIXELS:
        raise ProtocolError(f"frame too large: {width}x{height}")
    packed = depth_format == DepthFormat.PACKED
    if depth_bytes > pixels * 4 or (depth_bytes != pixels * 4 and not packed):
        raise ProtocolError("depth payload size does not match dimensions")
    if conf_bytes != (pixels if conf_format and not packed else 0):
        raise ProtocolError("confidence payload size does not match dimensions")
    if camera_bytes > MAX_CAMERA_BYTES:
        raise ProtocolError("camera picture too large")
    end = HEADER_SIZE + depth_bytes + conf_bytes
    if len(data) != end + camera_bytes:
        raise ProtocolError("message length does not match header")
    camera = data[end:] if camera_bytes else None
    if camera and not camera.startswith(b"\xff\xd8\xff"):
        raise ProtocolError("camera picture is not a JPEG")
    if not (math.isfinite(timestamp) and timestamp >= 0 and math.isfinite(sent_unix)):
        raise ProtocolError("invalid timestamp")
    if not all(map(math.isfinite, (fx, fy, cx, cy))) or fx <= 0 or fy <= 0:
        raise ProtocolError("invalid intrinsics")
    if ref_w == 0 or ref_h == 0 or not (0 <= cx < ref_w and 0 <= cy < ref_h):
        raise ProtocolError("principal point outside the reference image")

    pose = np.array(pose_values, dtype=np.float64).reshape(4, 4).T
    if not np.isfinite(pose).all():
        raise ProtocolError("non-finite pose")
    rotation = pose[:3, :3]
    if (
        not np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-2)
        or np.linalg.det(rotation) < 0
        or not np.allclose(pose[3], [0, 0, 0, 1], atol=1e-4)
    ):
        raise ProtocolError("pose is not a rigid transform")

    if packed:
        depth, confidence = unpack(data[HEADER_SIZE:end], height, width, bool(conf_format))
    else:
        depth = np.frombuffer(data, "<f4", pixels, HEADER_SIZE).reshape(height, width)
        confidence = None
        if conf_format:
            confidence = np.frombuffer(data, np.uint8, pixels, HEADER_SIZE + depth_bytes)
            confidence = confidence.reshape(height, width)
    if confidence is not None and confidence.max() > 2:
        raise ProtocolError("confidence value above 2")
    return DepthFrame(
        frame_id, timestamp, source, depth, confidence,
        Intrinsics(fx, fy, cx, cy, ref_w, ref_h),
        pose, tracking, sent_unix, session_id, flags, camera,
    )
