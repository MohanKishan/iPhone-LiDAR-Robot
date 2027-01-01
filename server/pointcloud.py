"""Pinhole reconstruction of a depth map."""

from __future__ import annotations

import numpy as np

from .protocol import Intrinsics


class RayTable:
    """Caches ((u-cx)/fx, (v-cy)/fy, 1) for every pixel."""

    def __init__(self) -> None:
        self._key: Intrinsics | None = None
        self._rays: np.ndarray | None = None

    def get(self, k: Intrinsics) -> np.ndarray:
        if k != self._key:
            self._rays = pixel_rays(k)
            self._key = k
        return self._rays


def pixel_rays(k: Intrinsics) -> np.ndarray:
    u = (np.arange(k.width, dtype=np.float32) - k.cx) / k.fx
    v = (np.arange(k.height, dtype=np.float32) - k.cy) / k.fy
    rays = np.ones((k.height, k.width, 3), np.float32)
    rays[..., 0] = u
    rays[..., 1] = v[:, None]
    return rays


def organized_points(depth: np.ndarray, rays: np.ndarray) -> np.ndarray:
    """(H, W, 3) optical-frame points: X=(u-cx)Z/fx, Y=(v-cy)Z/fy, Z=depth."""
    return rays * depth[..., None]


def subsample_indices(count: int, limit: int) -> np.ndarray:
    """At most `limit` evenly spread indices."""
    if count <= limit:
        return np.arange(count)
    return np.linspace(0, count - 1, limit).astype(np.int64)
