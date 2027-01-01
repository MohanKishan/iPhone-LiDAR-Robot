"""Robust distances for regions of the upright depth image."""

from __future__ import annotations

import numpy as np

# (top, bottom, left, right) as fractions of the image.
REGIONS = {
    "centre": (0.4, 0.6, 0.4, 0.6),
    "left": (0.35, 0.65, 0.05, 0.25),
    "right": (0.35, 0.65, 0.75, 0.95),
    "upper": (0.05, 0.25, 0.35, 0.65),
    "lower": (0.75, 0.95, 0.35, 0.65),
}
MIN_VALID_RATIO = 0.2
MINIMUM_SUPPORT = 10


def region_slices(name: str, shape: tuple[int, int]) -> tuple[slice, slice]:
    top, bottom, left, right = REGIONS[name]
    h, w = shape
    return slice(int(top * h), int(bottom * h)), slice(int(left * w), int(right * w))


def measure(depth: np.ndarray, valid: np.ndarray) -> dict:
    """Median depth per region; None when too little of the region was measured."""
    regions = {}
    for name in REGIONS:
        window = region_slices(name, depth.shape)
        values, ok = depth[window], valid[window]
        ratio = float(ok.mean())
        enough = ratio >= MIN_VALID_RATIO
        regions[name] = {
            "distance_m": float(np.median(values[ok])) if enough else None,
            "valid_ratio": ratio,
        }
    everything = depth[valid]
    minimum = None
    if everything.size >= MINIMUM_SUPPORT:
        # The tenth-nearest pixel: one stray reading cannot set the minimum.
        minimum = float(np.partition(everything, MINIMUM_SUPPORT - 1)[MINIMUM_SUPPORT - 1])
    return {"regions": regions, "minimum_m": minimum}
