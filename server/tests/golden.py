"""The reference frame. ios/LDRProtocol builds the same one and compares bytes.

Check a packed frame written by the Swift test: python -m server.tests.golden FILE
Regenerate docs/golden_frame.bin with: python -m server.tests.golden
"""

import sys
from pathlib import Path

import numpy as np

from server.config import ROOT
from server.protocol import DepthFrame, Intrinsics, Source, Tracking, decode_frame, encode_frame

GOLDEN_PATH = ROOT / "docs" / "golden_frame.bin"


def golden_frame() -> DepthFrame:
    depth = (np.arange(64, dtype=np.float32) * 0.0625).reshape(8, 8)
    confidence = (np.arange(64) % 3).astype(np.uint8).reshape(8, 8)
    # A quarter turn about z, plus a translation.
    pose = np.array([[0, -1, 0, 1.5], [1, 0, 0, -2.25], [0, 0, 1, 0.125], [0, 0, 0, 1]], float)
    return DepthFrame(
        42, 1234.5, Source.IPHONE_LIDAR, depth, confidence,
        Intrinsics(1340.5, 1341.25, 959.5, 719.75, 1920, 1440),
        pose, Tracking.NORMAL, 1700000000.25, 0xDEADBEEF, 1,
    )


def check_packed(data: bytes) -> None:
    """Every depth step in the golden frame is a multiple of the packed step, so nothing may change."""
    assert data[9] == 2, "the frame is not packed"
    assert encode_frame(decode_frame(data)) == encode_frame(golden_frame())


if __name__ == "__main__":
    if len(sys.argv) > 1:
        check_packed(Path(sys.argv[1]).read_bytes())
        print("packed frame matches")
    else:
        GOLDEN_PATH.write_bytes(encode_frame(golden_frame()))
        print("wrote", GOLDEN_PATH)
