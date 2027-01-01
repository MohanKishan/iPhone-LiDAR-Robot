"""Ray-cast scenes that imitate the iPhone's ARKit depth output.

World axes are ARKit's: x right, y up, -z ahead; the floor is y = 0. Noise and
confidence are plausible approximations, not a calibrated sensor model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from server.geometry import ARKIT_FROM_OPTICAL
from server.pointcloud import pixel_rays
from server.protocol import DepthFrame, Intrinsics, Source

WIDTH, HEIGHT = 256, 192
PICTURE_SIZE = (640, 480)
# Nominal wide-camera values. A real phone sends its own with every frame.
INTRINSICS = Intrinsics(1340.0, 1340.0, 959.5, 719.5, 1920, 1440)


@dataclass
class Box:
    centre: tuple[float, float, float]
    size: tuple[float, float, float]
    yaw: float = 0.0
    absorbing: bool = False  # returns no depth, like glass or matt black

    def hit(self, origin: np.ndarray, rays: np.ndarray):
        c, s = np.cos(self.yaw), np.sin(self.yaw)
        local = np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]], np.float32)
        o = local @ (origin - self.centre).astype(np.float32)
        d = rays @ local.T
        d = np.where(np.abs(d) < 1e-9, 1e-9, d)
        half = np.asarray(self.size, np.float32) / 2
        t1, t2 = (-half - o) / d, (half - o) / d
        low, high = np.minimum(t1, t2), np.maximum(t1, t2)
        near, far = low.max(axis=-1), high.min(axis=-1)
        t = np.where((near <= far) & (near > 0), near, np.inf)
        return t, np.abs(d[np.arange(len(d)), low.argmax(axis=-1)])


@dataclass
class Cylinder:
    """An upright cylinder standing on `base`."""

    base: tuple[float, float, float]
    radius: float
    height: float
    absorbing: bool = False

    def hit(self, origin: np.ndarray, rays: np.ndarray):
        ox, oz = origin[0] - self.base[0], origin[2] - self.base[2]
        dx, dz = rays[..., 0], rays[..., 2]
        a = dx * dx + dz * dz + 1e-12
        b = ox * dx + oz * dz
        disc = b * b - a * (ox * ox + oz * oz - self.radius ** 2)
        side = (-b - np.sqrt(np.maximum(disc, 0))) / a
        y = origin[1] + side * rays[..., 1]
        ok = (disc > 0) & (side > 0) & (y >= self.base[1]) & (y <= self.base[1] + self.height)
        side = np.where(ok, side, np.inf)
        cosine = np.sqrt(np.maximum(disc, 0) / a) / self.radius * np.sqrt(a)

        dy = np.where(np.abs(rays[..., 1]) < 1e-9, 1e-9, rays[..., 1])
        top = (self.base[1] + self.height - origin[1]) / dy
        x, z = ox + top * dx, oz + top * dz
        top = np.where((top > 0) & (x * x + z * z <= self.radius ** 2), top, np.inf)
        return np.minimum(side, top), np.where(side < top, cosine, np.abs(dy))


FLOOR = Box((0, -0.05, 0), (40, 0.1, 40))


def _room(t: float) -> list:
    return [
        FLOOR,
        Box((0, 1.5, -4.2), (7, 3, 0.1)),
        Box((-2.4, 1.5, -2), (0.1, 3, 7)),
        Box((2.4, 1.5, -2), (0.1, 3, 7)),
        Box((-0.95, 0.3, -2.2), (0.5, 0.6, 0.5), yaw=0.5),
        Cylinder((0.95, 0, -2.6), 0.18, 1.1),
        Box((1.5, 1.2, -4.1), (0.8, 1.2, 0.12), absorbing=True),
        Cylinder((1.3 * np.sin(0.7 * t), 0, -1.9 - 0.5 * np.cos(0.5 * t)), 0.15, 1.5),
    ]


def _wall(t: float) -> list:
    return [Box((0, 1.5, -2.05), (12, 6, 0.1))]  # front face exactly 2 m ahead


def _approach(t: float) -> list:
    distance = 1.65 + 1.35 * np.cos(0.5 * t)
    return [
        FLOOR,
        Box((0, 1.5, -4.5), (8, 3, 0.1)),
        Box((0, 0.6, -distance - 0.2), (0.5, 1.2, 0.4)),
    ]


def _corridor(t: float) -> list:
    return [
        FLOOR,
        Box((-1.0, 1.5, -5), (0.1, 3, 12)),
        Box((1.0, 1.5, -5), (0.1, 3, 12)),
        Box((0, 1.5, -8), (4, 3, 0.1)),
    ]


BASKET = (0.0, -0.19)  # x, z of its centre
ITEMS = [(0.060, 0.030, 0.040, 0.4), (0.030, 0.050, 0.030, 0.0), (0.045, 0.015, 0.025, 1.1)]  # x, y, z in metres, yaw
ITEM_PERIOD_S = 5.0
FIRST_ITEM_S = 4.0


def basket_item(t: float) -> tuple[int, float, float] | None:
    """(which item, height of its underside, yaw): it falls in, rests 3 s, and leaves through the door."""
    n, since = divmod(t - FIRST_ITEM_S, ITEM_PERIOD_S)
    if n < 0 or since > 3.5:
        return None
    which = int(n) % len(ITEMS)
    return which, max(0.0, 0.16 - 4.905 * since ** 2), ITEMS[which][3]


def _basket(t: float) -> list:
    x, z = BASKET
    half, wall, tall = 0.06, 0.006, 0.07
    shapes = [
        FLOOR,
        Box((x - half, tall / 2, z), (wall, tall, 2 * half)), Box((x + half, tall / 2, z), (wall, tall, 2 * half)),
        Box((x, tall / 2, z - half), (2 * half, tall, wall)), Box((x, tall / 2, z + half), (2 * half, tall, wall)),
    ]
    if item := basket_item(t):
        which, bottom, yaw = item
        size = ITEMS[which][:3]
        shapes.append(Box((x, bottom + size[1] / 2, z), size, yaw=yaw))
    return shapes


SCENES: dict[str, Callable[[float], list]] = {
    "room": _room, "wall": _wall, "approach": _approach, "corridor": _corridor,
    "basket": _basket,  # a phone on a tripod above a sensing basket
    "blackout": _room,  # the room, with all depth lost for 2 s in every 6 s
}


def camera_pose(t: float, sway: bool, roll_deg: float, height: float = 1.0, pitch_deg: float = -12) -> np.ndarray:
    """Camera-to-world in ARKit axes. roll_deg turns the phone anticlockwise."""
    yaw = np.radians(4 * np.sin(0.4 * t)) if sway else 0.0
    pitch, roll = np.radians(pitch_deg), np.radians(roll_deg)
    cy, sy, cp, sp, cr, sr = (f(a) for a in (yaw, pitch, roll) for f in (np.cos, np.sin))
    pose = np.eye(4)
    pose[:3, :3] = (
        np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        @ np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
        @ np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
    )
    pose[:3, 3] = [0.03 * np.sin(0.6 * t) if sway else 0.0, height, 0]
    return pose


class Simulator:
    def __init__(
        self, scene: str = "room", *, noise: bool = True, sway: bool = True,
        roll_deg: float = 0.0, pitch_deg: float = -12.0, seed: int = 0,
    ) -> None:
        self.scene = scene
        self.noise = noise
        self.sway = sway
        self.roll_deg = roll_deg
        self.pitch_deg = {"wall": 0.0, "basket": -65.0}.get(scene, pitch_deg)
        self.height = 1.0
        if scene == "basket":
            self.sway, self.height = False, 0.4
        self._rng = np.random.default_rng(seed)
        self._rays = pixel_rays(INTRINSICS.scaled_to(WIDTH, HEIGHT)).reshape(-1, 3)
        half = INTRINSICS.scaled_to(PICTURE_SIZE[0] // 2, PICTURE_SIZE[1] // 2)
        self._picture_rays = pixel_rays(half).reshape(-1, 3)

    def picture(self, t: float) -> bytes:
        """A drawn stand-in for the camera picture, as JPEG. It says that it is a simulation."""
        pose = camera_pose(t, self.sway, self.roll_deg, self.height, self.pitch_deg)
        rays = self._picture_rays @ (pose[:3, :3] @ ARKIT_FROM_OPTICAL).T.astype(np.float32)
        nearest = np.full(len(rays), np.inf, np.float32)
        cosine = np.zeros_like(nearest)
        owner = np.zeros(len(rays), np.intp)
        for i, shape in enumerate(SCENES[self.scene](t)):
            hit, normal_dot = shape.hit(pose[:3, 3], rays)
            nearer = np.flatnonzero(hit < nearest)
            nearest[nearer], cosine[nearer], owner[nearer] = hit[nearer], normal_dot[nearer], i
        tones = np.array([[90 + i * 67 % 130, 100 + i * 41 % 120, 110 + i * 89 % 110] for i in range(owner.max() + 1)], np.float32)
        shade = np.where(np.isfinite(nearest), 0.5 + 0.5 * cosine / np.linalg.norm(rays, axis=-1), 0)
        image = (tones[owner] * shade[:, None]).astype(np.uint8).reshape(PICTURE_SIZE[1] // 2, -1, 3)
        image = cv2.resize(image, PICTURE_SIZE, interpolation=cv2.INTER_LINEAR)  # drawn at half size, for speed
        cv2.putText(image, "SIMULATION", (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3)
        return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()

    def render(self, t: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(depth, confidence, pose) at scene time t."""
        pose = camera_pose(t, self.sway, self.roll_deg, self.height, self.pitch_deg)
        rays = self._rays @ (pose[:3, :3] @ ARKIT_FROM_OPTICAL).T.astype(np.float32)
        # Rays have unit z in the optical frame, so the hit parameter is the depth.
        depth = np.full(len(rays), np.inf, np.float32)
        cosine = np.ones_like(depth)
        absorbing = np.zeros(depth.shape, bool)
        for shape in SCENES[self.scene](t):
            hit, normal_dot = shape.hit(pose[:3, 3], rays)
            nearer = hit < depth
            depth = np.where(nearer, hit, depth)
            cosine = np.where(nearer, normal_dot, cosine)
            absorbing = np.where(nearer, shape.absorbing, absorbing)
        cosine = (cosine / np.linalg.norm(rays, axis=-1)).reshape(HEIGHT, WIDTH)
        depth = depth.reshape(HEIGHT, WIDTH)
        absorbing = absorbing.reshape(HEIGHT, WIDTH)

        confidence = np.full(depth.shape, 2, np.uint8)
        if self.noise:
            finite = np.isfinite(depth)
            filled = np.where(finite, depth, 50.0)
            step = np.maximum(
                np.abs(np.diff(filled, axis=0, prepend=filled[:1])),
                np.abs(np.diff(filled, axis=1, prepend=filled[:, :1])),
            )
            edge = step > 0.08 * filled
            confidence[(filled > 3.5) | (cosine < 0.25)] = 1
            confidence[(filled > 5.5) | (cosine < 0.08) | edge] = 0
            sigma = 0.002 + 0.0015 * filled ** 2
            depth = depth + self._rng.standard_normal(depth.shape, np.float32) * sigma
            lost = self._rng.random(depth.shape) < 0.002
            depth[lost] = np.nan
            confidence[lost] = 0
        missing = absorbing | ~np.isfinite(depth)
        if self.scene == "blackout" and t % 6 > 4:
            missing[:] = True
        depth[missing] = 0
        confidence[missing] = 0
        return depth.astype(np.float32), confidence, pose

    def frame(self, frame_id: int, t: float, session_id: int = 0, sent_unix: float = 0.0) -> DepthFrame:
        depth, confidence, pose = self.render(t)
        return DepthFrame(
            frame_id, t, Source.SIMULATOR, depth, confidence, INTRINSICS, pose,
            sent_unix=sent_unix, session_id=session_id,
        )
