import struct
import zlib
from pathlib import Path

import numpy as np
import pytest

from server.protocol import (
    HEADER_SIZE, Intrinsics, ProtocolError, Source, Tracking, decode_frame, encode_frame,
)

from .golden import GOLDEN_PATH, check_packed, golden_frame
from .helpers import K, make_frame


def patched(offset: int, fmt: str, value) -> bytes:
    data = bytearray(encode_frame(make_frame()))
    struct.pack_into("<" + fmt, data, offset, value)
    return bytes(data)


def test_round_trip_is_exact():
    rng = np.random.default_rng(1)
    depth = rng.uniform(0.1, 5, (192, 256)).astype(np.float32)
    depth[0, 0] = np.nan
    pose = np.eye(4)
    pose[:3, 3] = [1, 2, 3]
    frame = make_frame(
        depth, frame_id=2**40, timestamp=123.456789, pose=pose, source=Source.IPHONE_LIDAR,
        confidence=rng.integers(0, 3, depth.shape).astype(np.uint8),
        tracking=Tracking.LIMITED, sent_unix=1.7e9, session_id=77, flags=1,
    )
    out = decode_frame(encode_frame(frame))
    assert out.depth.tobytes() == depth.tobytes()
    np.testing.assert_array_equal(out.confidence, frame.confidence)
    np.testing.assert_array_equal(out.pose, pose)
    for name in ("frame_id", "timestamp", "source", "intrinsics", "tracking", "sent_unix", "session_id", "flags"):
        assert getattr(out, name) == getattr(frame, name)


def test_size_and_missing_confidence():
    assert len(encode_frame(make_frame())) == HEADER_SIZE + 256 * 192 * 5
    data = encode_frame(make_frame(confidence=None))
    assert len(data) == HEADER_SIZE + 256 * 192 * 4
    assert decode_frame(data).confidence is None


def test_golden_bytes_shared_with_swift():
    assert encode_frame(golden_frame()) == Path(GOLDEN_PATH).read_bytes()


@pytest.mark.parametrize("data", [
    b"", b"LDR1", encode_frame(make_frame())[:-1], encode_frame(make_frame()) + b"x",
])
def test_wrong_length(data):
    with pytest.raises(ProtocolError):
        decode_frame(data)


@pytest.mark.parametrize("offset,fmt,value", [
    (0, "B", 0), (4, "H", 9), (6, "H", 100), (8, "B", 9), (9, "B", 2), (10, "B", 5), (10, "B", 0),
    (12, "H", 0), (12, "H", 255), (14, "H", 65535),
    (24, "d", float("nan")), (24, "d", -1.0), (32, "d", float("inf")),
    (40, "f", 0.0), (44, "f", float("nan")), (48, "f", 5000.0), (56, "H", 0), (60, "B", 7),
    (64, "f", float("nan")), (64, "f", 2.0), (76, "f", 0.5),
    (128, "I", 4), (132, "I", 4),
])
def test_bad_header_fields(offset, fmt, value):
    with pytest.raises(ProtocolError):
        decode_frame(patched(offset, fmt, value))


def test_confidence_out_of_range():
    data = bytearray(encode_frame(make_frame()))
    data[-1] = 3
    with pytest.raises(ProtocolError):
        decode_frame(bytes(data))


def test_intrinsic_scaling_keeps_pixel_centres():
    k = K.scaled_to(256, 192)
    assert k.fx == pytest.approx(1340 * 256 / 1920)
    assert k.fy == pytest.approx(1340 * 192 / 1440)
    # The centre of the image stays the centre of the image.
    assert (k.cx, k.cy) == (pytest.approx(127.5), pytest.approx(95.5))
    back = k.scaled_to(1920, 1440)
    assert (back.fx, back.cx, back.cy) == (pytest.approx(K.fx), pytest.approx(K.cx), pytest.approx(K.cy))
    assert Intrinsics(8, 8, 3.5, 3.5, 8, 8).scaled_to(4, 4) == Intrinsics(4, 4, 1.5, 1.5, 4, 4)


# Packed frames

def test_packed_frame_keeps_depth_within_a_quarter_millimetre():
    rng = np.random.default_rng(2)
    depth = rng.uniform(0.1, 5, (192, 256)).astype(np.float32)
    depth[0, :6] = np.nan, 0, -1, np.inf, 32.0, 100.0
    confidence = rng.integers(0, 3, depth.shape).astype(np.uint8)
    for given in (confidence, None):
        out = decode_frame(encode_frame(make_frame(depth, confidence=given), packed=True))
        np.testing.assert_allclose(out.depth[1:], depth[1:], atol=0.000251)
        assert out.depth[0, :6].tolist() == pytest.approx([0, 0, 0, 0, 32.0, 32.7675])  # unusable values become "no reading"
        if given is None:
            assert out.confidence is None
        else:
            np.testing.assert_array_equal(out.confidence, confidence)


def test_packed_golden_frame_is_exact():
    check_packed(encode_frame(golden_frame(), packed=True))


def with_payload(payload: bytes) -> bytes:
    data = bytearray(encode_frame(make_frame(), packed=True)[:HEADER_SIZE]) + payload
    struct.pack_into("<I", data, 128, len(payload))
    return bytes(data)


def deflate(raw: bytes) -> bytes:
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    return c.compress(raw) + c.flush()


@pytest.mark.parametrize("payload", [
    b"", b"rubbish", deflate(b"\0" * 100), deflate(b"\0" * 100_000_000),  # the last is a zip bomb
    deflate(b"\0" * (256 * 192 * 3)) + b"x", deflate(b"\0" * (256 * 192 * 3))[:-3],
    deflate(b"\0" * (256 * 192 * 2) + b"\3" * (256 * 192)),
])
def test_bad_packed_payloads(payload):
    with pytest.raises(ProtocolError):
        decode_frame(with_payload(payload))


@pytest.mark.parametrize("packed", [False, True])
def test_camera_picture_travels_with_the_frame(packed):
    picture = b"\xff\xd8\xff" + bytes(range(50))
    frame = make_frame(camera=picture)
    data = encode_frame(frame, packed)
    assert data.endswith(picture)
    decoded = decode_frame(data)
    assert decoded.camera == picture
    np.testing.assert_array_equal(decoded.depth, frame.depth)
    np.testing.assert_array_equal(decoded.confidence, frame.confidence)
    assert decode_frame(encode_frame(make_frame(), packed)).camera is None


def test_bad_camera_pictures():
    with pytest.raises(ProtocolError, match="JPEG"):
        decode_frame(encode_frame(make_frame(camera=b"<html>")))
    with pytest.raises(ProtocolError, match="too large"):
        decode_frame(patched(140, "I", 1_000_001))
    with pytest.raises(ProtocolError, match="length"):
        decode_frame(patched(140, "I", 10))
