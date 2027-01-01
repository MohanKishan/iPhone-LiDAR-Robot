"""LDV1: the server-to-viewer message. A JSON header followed by raw arrays.

Layout: "LDV1", uint32 header length, UTF-8 JSON, then the sections listed in
the JSON. Offsets count from the end of the JSON and are multiples of 4.
"""

from __future__ import annotations

import json
import struct

import numpy as np

from .engine import PerceptionResult
from .pointcloud import subsample_indices
from .protocol import Source

MAGIC = b"LDV1"


def _round(value, digits=4):
    if isinstance(value, float):
        return round(value, digits)
    if isinstance(value, dict):
        return {k: _round(v, digits) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_round(v, digits) for v in value]
    return value


def encode_view(result: PerceptionResult, sequence: int, max_points: int, camera: bool = True) -> bytes:
    frame, view, clean = result.frame, result.view, result.clean
    valid = clean.valid
    points = result.points_level[valid]
    classes = result.classes[valid]
    chosen = subsample_indices(len(points), max_points)
    sections = {
        "depth": clean.depth.astype("<f4"),
        "state": clean.state,
        "uncertain": clean.uncertain.astype("<f4"),
        "points": points[chosen].astype("<f4"),
        "classes": classes[chosen],
    }
    if camera and frame.camera:
        sections["camera"] = np.frombuffer(frame.camera, np.uint8)  # still in sensor orientation
    k = view.intrinsics
    header = {
        "sequence": sequence,
        "frame_id": frame.frame_id,
        "session_id": frame.session_id,
        "source": frame.source.name,
        "simulated": frame.source == Source.SIMULATOR,
        "replay": frame.replay,
        "timestamp": frame.timestamp,
        "width": k.width,
        "height": k.height,
        "sensor_width": frame.width,
        "sensor_height": frame.height,
        "rotation_deg": result.turns * 90,
        "tracking": frame.tracking.name,
        "gravity_known": view.gravity_known,
        "intrinsics": _round({"fx": k.fx, "fy": k.fy, "cx": k.cx, "cy": k.cy}),
        "camera_forward": view.level_from_optical[:, 2].tolist(),
        "world_from_level": view.world_from_level.tolist(),
        "world_from_optical": view.world_from_optical.tolist(),
        "total_points": int(len(points)),
        "distances": _round(result.distances),
        "detection": _round(result.detection.to_dict()),
        "waste": _round(result.waste),
        "confidence_ratio": _round(result.confidence_ratio),
        "state_ratio": _round((np.bincount(clean.state.ravel(), minlength=6) / valid.size).tolist()),
        "processing_ms": round(result.processing_ms, 2),
        "sections": {},
    }
    payloads, sizes = [], []
    for array in sections.values():
        data = np.ascontiguousarray(array).tobytes()
        sizes.append(len(data))
        payloads.append(data + b"\0" * (-len(data) % 4))

    # Offsets are relative to the first section, so the JSON length cannot
    # change them; the viewer adds the (aligned) start of the sections.
    offset = 0
    for (name, array), data, size in zip(sections.items(), payloads, sizes):
        header["sections"][name] = {
            "offset": offset, "bytes": size,
            "dtype": "f4" if array.dtype == np.dtype("<f4") else "u1",
            "shape": list(array.shape),
        }
        offset += len(data)
    text = json.dumps(header, allow_nan=False, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    return b"".join([MAGIC, struct.pack("<I", len(text)), text, *payloads])


def decode_view(data: bytes) -> tuple[dict, dict[str, np.ndarray]]:
    if data[:4] != MAGIC:
        raise ValueError("not an LDV1 message")
    length = struct.unpack_from("<I", data, 4)[0]
    header = json.loads(data[8:8 + length])
    arrays = {}
    for name, s in header["sections"].items():
        start = 8 + length + s["offset"]
        dtype = "<f4" if s["dtype"] == "f4" else "u1"
        arrays[name] = np.frombuffer(data[start:start + s["bytes"]], dtype).reshape(s["shape"])
    return header, arrays
