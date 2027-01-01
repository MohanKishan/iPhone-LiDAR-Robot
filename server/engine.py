"""The perception pipeline: DepthFrame in, PerceptionResult out.

It knows nothing about browsers, sockets or ROS, so a robot can use it directly.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from .config import PerceptionConfig
from .depth_processor import CleanDepth, DepthProcessor
from .distance import measure
from .geometry import OrientationTracker, View, make_view, rotate_image
from .obstacle_detector import Detection, ObstacleDetector
from .pointcloud import RayTable, organized_points
from .protocol import DepthFrame
from .waste import WasteDetector


@dataclass
class PerceptionResult:
    frame: DepthFrame
    view: View
    turns: int
    clean: CleanDepth
    points_level: np.ndarray  # (H, W, 3)
    classes: np.ndarray  # (H, W) PointClass
    distances: dict
    detection: Detection
    confidence_ratio: list[float] | None  # low, medium, high
    processing_ms: float
    waste: dict | None = None  # see waste.py; None when waste mode is off


class PerceptionEngine:
    def __init__(self, config: PerceptionConfig | None = None) -> None:
        self.config = config or PerceptionConfig()
        self._orientation = OrientationTracker()
        self._depth = DepthProcessor()
        self._rays = RayTable()
        self._detector = ObstacleDetector()
        self.waste = WasteDetector()

    def reset(self) -> None:
        """Forget earlier frames. Call this when the sensor changes."""
        self._orientation = OrientationTracker()
        self._depth.reset()
        self.waste.reset()

    def process(self, frame: DepthFrame) -> PerceptionResult:
        started = time.perf_counter()
        cfg = self.config
        previous = self._orientation.turns
        turns = self._orientation.update(frame, cfg.image_rotation)
        if turns != previous:
            self._depth.reset()
        view = make_view(frame, turns)

        raw = rotate_image(frame.depth, turns)
        confidence = None if frame.confidence is None else rotate_image(frame.confidence, turns)
        clean = self._depth.process(raw, confidence, cfg)

        rays = self._rays.get(view.intrinsics)
        rays_level = rays @ view.level_from_optical.T.astype(np.float32)
        points = organized_points(clean.depth, rays_level)
        detection, classes = self._detector.detect(points, rays_level, clean, cfg)
        ratio = None
        if confidence is not None:
            ratio = (np.bincount(confidence.ravel(), minlength=3) / confidence.size).tolist()
        waste = self.waste.process(frame, turns)
        return PerceptionResult(
            frame, view, turns, clean, points, classes,
            measure(clean.depth, clean.valid), detection, ratio,
            (time.perf_counter() - started) * 1000, waste,
        )
