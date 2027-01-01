"""Depth cleaning. Every rejected pixel keeps the reason why it was rejected."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

import cv2
import numpy as np

from .config import PerceptionConfig


class PixelState(IntEnum):
    VALID = 0
    NO_DATA = 1  # NaN, infinite, zero or negative
    LOW_CONFIDENCE = 2
    TOO_NEAR = 3
    TOO_FAR = 4  # a trusted reading beyond max_depth_m
    NOISE = 5


@dataclass
class CleanDepth:
    depth: np.ndarray  # float32 metres, 0 where not valid
    state: np.ndarray  # uint8 PixelState
    uncertain: np.ndarray  # raw depth of LOW_CONFIDENCE pixels, else 0. For display only.

    @property
    def valid(self) -> np.ndarray:
        return self.state == PixelState.VALID


def speckle_mask(depth: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Valid pixels with fewer than two neighbours at a similar depth."""
    padded = np.pad(np.where(valid, depth, np.nan), 1, constant_values=np.nan)
    tolerance = np.maximum(0.05, 0.05 * depth)
    support = np.zeros(depth.shape, np.uint8)
    h, w = depth.shape
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            if dy == 1 and dx == 1:
                continue
            support += np.abs(padded[dy:dy + h, dx:dx + w] - depth) < tolerance
    return valid & (support < 2)


def median_where_complete(depth: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """3x3 median, only where all nine pixels are valid, so holes cannot leak in."""
    complete = cv2.erode(
        valid.astype(np.uint8), np.ones((3, 3), np.uint8),
        borderType=cv2.BORDER_CONSTANT, borderValue=0,
    )
    return np.where(complete > 0, cv2.medianBlur(depth, 3), depth)


class DepthProcessor:
    def __init__(self) -> None:
        self._previous: np.ndarray | None = None

    def reset(self) -> None:
        self._previous = None

    def process(
        self, raw: np.ndarray, confidence: np.ndarray | None, cfg: PerceptionConfig
    ) -> CleanDepth:
        measured = np.isfinite(raw) & (raw > 0)
        depth = np.where(measured, raw, 0).astype(np.float32)
        state = np.zeros(raw.shape, np.uint8)
        # Later assignments win: a missing reading outranks every other reason.
        state[depth > cfg.max_depth_m] = PixelState.TOO_FAR
        state[depth < cfg.min_depth_m] = PixelState.TOO_NEAR
        if confidence is not None:
            state[confidence < cfg.min_confidence] = PixelState.LOW_CONFIDENCE
        state[~measured] = PixelState.NO_DATA

        valid = state == PixelState.VALID
        uncertain = np.where(state == PixelState.LOW_CONFIDENCE, depth, 0)
        depth[~valid] = 0
        if cfg.noise_filter:
            noise = speckle_mask(depth, valid)
            state[noise] = PixelState.NOISE
            depth[noise] = 0
            depth = median_where_complete(depth, valid & ~noise)
        if cfg.temporal_filter:
            depth = self._smooth_over_time(depth, cfg.temporal_alpha)
        else:
            self._previous = None
        return CleanDepth(depth, state, uncertain)

    def _smooth_over_time(self, depth: np.ndarray, alpha: float) -> np.ndarray:
        previous = self._previous
        if previous is not None and previous.shape == depth.shape:
            # Blend only small changes, so that moving objects are not smeared.
            similar = (
                (depth > 0) & (previous > 0)
                & (np.abs(depth - previous) < np.maximum(0.05, 0.03 * depth))
            )
            depth = np.where(similar, alpha * depth + (1 - alpha) * previous, depth)
            depth = depth.astype(np.float32)
        self._previous = depth
        return depth
