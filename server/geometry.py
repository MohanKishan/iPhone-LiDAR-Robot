"""Coordinate frames and image orientation. Conventions: docs/COORDINATE_FRAMES.md.

optical: x right, y down, z forward (image axes)
ARKit camera: x right, y up, z backward
level: x forward, y left, z up; origin at the lens, z opposite to gravity
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .protocol import DepthFrame, Intrinsics, Tracking

ARKIT_FROM_OPTICAL = np.diag([1.0, -1.0, -1.0])

# Axes of the clockwise-rotated optical frame, as columns in the original one.
_QUARTER_TURN = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])


def rotate_intrinsics(k: Intrinsics, turns: int) -> Intrinsics:
    """Intrinsics after rotating the image clockwise by `turns` quarter turns."""
    for _ in range(turns % 4):
        k = Intrinsics(k.fy, k.fx, k.height - 1 - k.cy, k.cx, k.height, k.width)
    return k


def rotate_image(image: np.ndarray, turns: int) -> np.ndarray:
    return np.ascontiguousarray(np.rot90(image, -turns)) if turns % 4 else image


def up_in_optical(pose: np.ndarray) -> np.ndarray:
    """World up (ARKit +Y) in the optical frame."""
    return ARKIT_FROM_OPTICAL @ pose[:3, :3].T @ np.array([0.0, 1.0, 0.0])


class OrientationTracker:
    """Chooses the quarter turn that puts the top of the image upwards."""

    def __init__(self) -> None:
        self.turns = 0

    def update(self, frame: DepthFrame, mode: str) -> int:
        if mode != "auto":
            self.turns = int(mode) // 90
        elif frame.tracking != Tracking.NOT_AVAILABLE:
            x, y, _ = up_in_optical(frame.pose)
            # Looking almost straight up or down says nothing about roll.
            if np.hypot(x, y) > 0.35:
                # Clockwise turn taking direction (x, y) to image-up (0, -1).
                wanted = np.degrees(np.arctan2(-x, -y)) % 360
                error = abs((wanted - self.turns * 90 + 180) % 360 - 180)
                if error > 55:  # hysteresis around the 45 degree boundary
                    self.turns = int(round(wanted / 90)) % 4
        return self.turns


@dataclass(frozen=True)
class View:
    """An upright camera view."""

    intrinsics: Intrinsics
    level_from_optical: np.ndarray  # 3x3
    world_from_optical: np.ndarray  # 4x4, in the ARKit world
    gravity_known: bool

    @property
    def world_from_level(self) -> np.ndarray:
        """4x4. Turns points of the level frame into ARKit world points (y up)."""
        out = self.world_from_optical.copy()
        out[:3, :3] = self.world_from_optical[:3, :3] @ self.level_from_optical.T
        return out


def make_view(frame: DepthFrame, turns: int) -> View:
    k = rotate_intrinsics(frame.intrinsics.scaled_to(frame.width, frame.height), turns)
    turn = np.linalg.matrix_power(_QUARTER_TURN, turns % 4)
    world = np.eye(4)
    world[:3, :3] = frame.pose[:3, :3] @ ARKIT_FROM_OPTICAL @ turn
    world[:3, 3] = frame.pose[:3, 3]

    gravity_known = frame.tracking != Tracking.NOT_AVAILABLE
    # Without a pose, assume that the camera is held level.
    up = world[:3, :3].T @ [0.0, 1.0, 0.0] if gravity_known else np.array([0.0, -1.0, 0.0])
    up = up / np.linalg.norm(up)
    forward = np.array([0.0, 0.0, 1.0])
    forward = forward - forward.dot(up) * up
    if np.linalg.norm(forward) < 0.17:  # within about 10 degrees of vertical
        forward = np.array([0.0, -1.0, 0.0]) * (-np.sign(up[2]) or 1.0)
        forward = forward - forward.dot(up) * up
    forward /= np.linalg.norm(forward)
    left = np.cross(up, forward)
    return View(k, np.stack([forward, left, up]), world, gravity_known)
