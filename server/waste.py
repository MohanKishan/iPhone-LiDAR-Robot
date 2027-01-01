"""Finds, measures and follows single waste items in a sensing basket.

The phone stands still on a tripod. It first learns what the empty basket looks
like; whatever differs later is an item. Depth gives the size. The camera
picture sharpens the outline and also finds items that return no usable depth,
such as clear plastic.

Everything here works on images in the sensor's own orientation, because "up"
is not defined in the image when the phone looks almost straight down.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np

from .geometry import up_in_optical
from .pointcloud import RayTable, organized_points
from .protocol import DepthFrame, Tracking

LEARN_FRAMES = 20
MIN_RISE_M = 0.006  # an item stands at least this far in front of the empty basket
MIN_DEPTH_PIXELS = 20
MIN_AREA_M2 = 1e-4  # for items that only the camera sees: 1 cm2
MAX_STEP_M = 0.2  # farthest an item moves between two frames
LOST_S = 0.4
STILL_S = 0.3
STILL_M = 0.006
PATH_POINTS = 60
TRAIL_STEP_M = 0.01
KERNEL = np.ones((3, 3), np.uint8)


def to_sensor(x: float, y: float, turns: int) -> tuple[float, float]:
    """A point of the upright picture, as fractions, in the sensor's picture."""
    return [(x, y), (y, 1 - x), (1 - x, 1 - y), (1 - y, x)][turns % 4]


def to_upright(points: np.ndarray, turns: int) -> np.ndarray:
    x, y = points[:, 0], points[:, 1]
    return np.stack([(x, y), (1 - y, x), (1 - x, 1 - y), (y, 1 - x)][turns % 4], axis=1)


@dataclass
class Plane:
    """The basket's floor: normal . p = offset, in the optical frame, normal towards the camera."""

    normal: np.ndarray
    offset: float
    axes: np.ndarray  # 2x3, two directions along the floor

    def heights(self, points: np.ndarray) -> np.ndarray:
        return points @ self.normal - self.offset


@dataclass
class Empty:
    """What the camera sees when there is nothing in the basket."""

    kind: tuple
    session_id: int
    pose: np.ndarray
    depth: np.ndarray  # 0 where unknown
    threshold: np.ndarray
    picture: np.ndarray | None  # BGR, slightly blurred
    floor: Plane


@dataclass
class Track:
    id: int
    started: float
    seen: float
    sizes: deque = field(default_factory=lambda: deque(maxlen=15))
    path: deque = field(default_factory=lambda: deque(maxlen=PATH_POINTS))  # (time, x, y, position)
    trail: list = field(default_factory=list)  # (x, y, position) where it really moved
    top_speed: float = 0.0
    frames: int = 0


def fit_floor(points: np.ndarray, up: np.ndarray | None) -> Plane | None:
    """The plane with the most points; level if gravity is known and a level one exists."""
    if len(points) < 50:
        return None
    rng = np.random.default_rng(0)
    points = points[rng.permutation(len(points))[:3000]].astype(np.float64)
    triples = points[rng.integers(0, len(points), (400, 3))]
    normals = np.cross(triples[:, 1] - triples[:, 0], triples[:, 2] - triples[:, 0])
    length = np.linalg.norm(normals, axis=1)
    good = length > 1e-7
    normals, triples = normals[good] / length[good, None], triples[good]
    if not len(normals):
        return None
    offsets = np.einsum("ij,ij->i", normals, triples[:, 0])
    votes = (np.abs(points @ normals.T - offsets) < 0.004).sum(axis=0)
    if up is not None:
        level = np.abs(normals @ up) > np.cos(np.radians(12))
        if level.any() and votes[level].max() > 0.12 * len(points):
            votes = np.where(level, votes, 0)
    best = votes.argmax()
    inside = points[np.abs(points @ normals[best] - offsets[best]) < 0.004]
    centre = inside.mean(axis=0)
    normal = np.linalg.svd(inside - centre, full_matrices=False)[2][2]
    if normal @ centre > 0:
        normal = -normal  # towards the camera, which is at the origin
    a = np.cross(normal, [1.0, 0.0, 0.0] if abs(normal[0]) < 0.9 else [0.0, 1.0, 0.0])
    a /= np.linalg.norm(a)
    return Plane(normal, float(normal @ centre), np.stack([a, np.cross(normal, a)]))


def footprint(flat: np.ndarray, pixel: float) -> tuple[float, float]:
    """(length, width) of the smallest rectangle around the points, ignoring a few strays."""
    _, _, angle = cv2.minAreaRect(flat.astype(np.float32))
    c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
    turned = flat @ np.array([[c, -s], [s, c]])
    low, high = np.percentile(turned, [1, 99], axis=0)
    # A pixel's point is its centre, so half a pixel is missing on either side.
    sides = (high - low) / 0.98 + pixel
    return float(sides.max()), float(sides.min())


class WasteDetector:
    def __init__(self) -> None:
        self.latest: dict | None = None
        self._rays = RayTable()
        self._lock = threading.Lock()  # settings change from the web server's thread
        self._on = False
        self._area = (0.0, 0.0, 1.0, 1.0)  # upright, as the user drew it
        self._learning: list | None = None
        self._empty: Empty | None = None
        self._problem = ""
        self._forget()

    def _forget(self) -> None:
        self._track: Track | None = None
        self._next_id = 1
        self._deeper = 0  # frames that show more depth than the empty basket
        self._done: deque = deque(maxlen=10)

    def start(self, area: tuple[float, float, float, float]) -> None:
        """Learns the empty basket from the next frames. `area` is x0, y0, x1, y1 as fractions."""
        with self._lock:
            self._on, self._area, self._learning, self._empty, self._problem = True, area, [], None, ""
            self._forget()

    def stop(self) -> None:
        with self._lock:
            self._on, self._learning, self._empty, self.latest = False, None, None, None

    def reset(self) -> None:
        """The sensor reconnected. The tripod has not moved, so the empty basket stays known."""
        with self._lock:
            self._track = None
            if self._learning:
                self._learning = []

    # One frame

    def process(self, frame: DepthFrame, turns: int) -> dict | None:
        with self._lock:
            if not self._on:
                return None
            out = {"state": "learning", "area": list(self._area), "message": "", "item": None, "done": []}
            kind = (frame.source, frame.replay, frame.depth.shape)
            if self._empty and self._empty.kind != kind:
                self._empty, self._problem = None, "Another sensor is connected. Set the empty basket again."
            inside = self._area_mask(frame, turns)
            depth = self._clean(frame)
            picture = self._picture(frame)
            if self._learning is not None:
                self._learn(frame, kind, depth, picture, inside)
            if self._empty is None:
                out["state"] = "learning" if self._learning is not None else "failed"
                out["message"] = self._problem or "Learning the empty basket. Keep it empty."
            else:
                out["state"] = "ready"
                if self._moved(frame):
                    out["message"] = "The phone has moved. Set the empty basket again."
                if self._was_not_empty(depth, inside):
                    self._deeper += 1
                if self._deeper >= 5:
                    self._empty, self._track = None, None
                    self._problem = "Something was in the basket while learning. Empty it and press Set empty basket."
                    out["state"], out["message"] = "failed", self._problem
                else:
                    out["item"] = self._follow(frame, self._find(frame, depth, picture, inside), turns)
                out["done"] = list(self._done)
            self.latest = {**out, "timestamp": frame.timestamp}
            return out

    def _area_mask(self, frame: DepthFrame, turns: int) -> np.ndarray:
        h, w = frame.depth.shape
        x0, y0, x1, y1 = self._area
        (ax, ay), (bx, by) = to_sensor(x0, y0, turns), to_sensor(x1, y1, turns)
        mask = np.zeros((h, w), bool)
        mask[int(min(ay, by) * h):int(np.ceil(max(ay, by) * h)), int(min(ax, bx) * w):int(np.ceil(max(ax, bx) * w))] = True
        return mask

    @staticmethod
    def _clean(frame: DepthFrame) -> np.ndarray:
        depth = np.nan_to_num(frame.depth, nan=0, posinf=0, neginf=0).astype(np.float32)
        depth[(depth < 0.1) | (depth > 3)] = 0
        if frame.confidence is not None:
            depth[frame.confidence == 0] = 0
        return depth

    @staticmethod
    def _picture(frame: DepthFrame) -> np.ndarray | None:
        if not frame.camera:
            return None
        image = cv2.imdecode(np.frombuffer(frame.camera, np.uint8), cv2.IMREAD_COLOR)
        return None if image is None else cv2.GaussianBlur(image, (5, 5), 0)

    def _points(self, frame: DepthFrame, depth: np.ndarray) -> np.ndarray:
        return organized_points(depth, self._rays.get(frame.intrinsics.scaled_to(frame.width, frame.height)))

    def _learn(self, frame, kind, depth, picture, inside) -> None:
        if self._learning and self._learning[0][0] != kind:
            self._learning.clear()
        self._learning.append((kind, depth, picture))
        if len(self._learning) < LEARN_FRAMES:
            return
        stack = np.stack([d for _, d, _ in self._learning])
        pictures = [p for *_, p in self._learning if p is not None and picture is not None and p.shape == picture.shape]
        self._learning = None
        known = (stack > 0).sum(axis=0) >= LEARN_FRAMES // 2
        values = np.where(stack > 0, stack, np.nan)
        values[:, ~known] = 0
        middle = np.nanmedian(values, axis=0).astype(np.float32)
        spread = np.nanmedian(np.abs(values - middle), axis=0) * 1.48
        first, last = np.median(stack[:5], axis=0), np.median(stack[-5:], axis=0)
        changed = inside & (first > 0) & (last > 0) & (np.abs(first - last) > 0.01)
        if cv2.morphologyEx(changed.astype(np.uint8), cv2.MORPH_OPEN, KERNEL).sum() >= MIN_DEPTH_PIXELS:
            self._problem = "Something moved in the basket while learning. Empty it and press Set empty basket."
            return
        up = up_in_optical(frame.pose) if frame.tracking != Tracking.NOT_AVAILABLE else None
        floor = fit_floor(self._points(frame, middle)[inside & known], up)
        if floor is None:
            self._problem = "Too little depth in the area. Move the phone to 25 to 50 cm from the basket and try again."
            return
        self._empty = Empty(
            kind, frame.session_id, frame.pose.copy(), middle,
            np.maximum(MIN_RISE_M, 4 * spread).astype(np.float32),
            np.median(np.stack(pictures[::4]), axis=0).astype(np.uint8) if pictures else None, floor,
        )
        self._problem = ""

    def _was_not_empty(self, depth, inside) -> bool:
        """Seeing deeper than the "empty" basket means that something has since been taken out."""
        before = self._empty.depth
        deeper = inside & (before > 0) & (depth - before > np.maximum(0.012, 2 * self._empty.threshold))
        return cv2.morphologyEx(deeper.astype(np.uint8), cv2.MORPH_OPEN, KERNEL).sum() >= 2 * MIN_DEPTH_PIXELS

    def _moved(self, frame: DepthFrame) -> bool:
        before = self._empty.pose
        if frame.tracking == Tracking.NOT_AVAILABLE:
            return False
        tilt = up_in_optical(before) @ up_in_optical(frame.pose)
        if tilt < np.cos(np.radians(2)):
            return True
        # Positions are only comparable within one session of the app.
        return frame.session_id == self._empty.session_id and np.linalg.norm(before[:3, 3] - frame.pose[:3, 3]) > 0.02

    # Finding

    def _find(self, frame, depth, picture, inside) -> dict | None:
        """The largest thing that was not there when the basket was empty."""
        empty = self._empty
        height, width = depth.shape
        pixel = 1 / frame.intrinsics.scaled_to(width, height).fx
        points = self._points(frame, depth)
        heights = empty.floor.heights(points)
        nearer = (empty.depth > 0) & (empty.depth - depth > empty.threshold)
        uncovered = (empty.depth == 0) & (heights > MIN_RISE_M)
        mask = (inside & (depth > 0) & (nearer | uncovered)).astype(np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, KERNEL)
        solid = self._largest(mask, MIN_DEPTH_PIXELS)

        changed = self._changed(picture, inside)
        if solid is None and changed is None:
            return None
        if solid is not None:
            outline, trusted = solid, solid
            if changed is not None:
                size = (changed.shape[1], changed.shape[0])
                near = cv2.resize(cv2.dilate(solid, KERNEL, iterations=2), size, interpolation=cv2.INTER_NEAREST)
                sure = cv2.resize(cv2.erode(solid, KERNEL), size, interpolation=cv2.INTER_NEAREST)
                sharp = self._largest(cv2.morphologyEx((changed & near) | sure, cv2.MORPH_CLOSE, KERNEL, iterations=2), 20)
                wide = cv2.resize(solid, size, interpolation=cv2.INTER_NEAREST)
                # A camera outline that misses much of the item (same colour as the basket) is worse than none.
                if sharp is not None and (sharp & wide).sum() > 0.8 * wide.sum():
                    outline = sharp
                    share = cv2.resize(sharp.astype(np.float32), (width, height), interpolation=cv2.INTER_AREA)
                    trusted = solid & (share > 0.5)
            found = self._measure(points, heights, trusted, depth, pixel)
            if found is None:
                return None
            return {**found, "measured": True, "polygon": self._polygon(outline)}

        # Only the camera sees it: assume that it lies on the floor.
        item = self._largest(changed, 60)
        if item is None:
            return None
        polygon = self._polygon(item)
        k = frame.intrinsics.scaled_to(width, height)
        rays = np.stack([(polygon[:, 0] * width - 0.5 - k.cx) / k.fx, (polygon[:, 1] * height - 0.5 - k.cy) / k.fy, np.ones(len(polygon))], axis=1)
        along = rays @ empty.floor.normal
        if (along > -0.05).any():
            return None
        on_floor = rays * (empty.floor.offset / along)[:, None]
        flat = on_floor @ empty.floor.axes.T
        if cv2.contourArea(flat.astype(np.float32)) < MIN_AREA_M2:
            return None
        _, sides, _ = cv2.minAreaRect(flat.astype(np.float32))
        return {"length": max(sides), "width": min(sides), "height": None, "position": on_floor.mean(axis=0), "measured": False, "polygon": polygon}

    @staticmethod
    def _largest(mask: np.ndarray, least: int) -> np.ndarray | None:
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        if count < 2:
            return None
        best = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
        return (labels == best).astype(np.uint8) if stats[best, cv2.CC_STAT_AREA] >= least else None

    def _changed(self, picture, inside) -> np.ndarray | None:
        """Pixels whose colour changed, without plain shadows."""
        before = self._empty.picture
        if picture is None or before is None or picture.shape != before.shape:
            return None
        area = cv2.resize(inside.astype(np.uint8), (picture.shape[1], picture.shape[0]), interpolation=cv2.INTER_NEAREST)
        # The phone adjusts its exposure; most of the picture shows by how much.
        gain = np.median((picture[::8, ::8] + 8.0) / (before[::8, ::8] + 8.0), axis=(0, 1)).astype(np.float32)
        x, y, w, h = cv2.boundingRect(area)
        part = np.s_[y:y + h, x:x + w]
        now, then = picture[part].astype(np.float32) + 8, (before[part].astype(np.float32) + 8) * gain
        ratio = now / then
        light = ratio.mean(axis=2)
        tint = np.abs(ratio / light[..., None] - 1).max(axis=2)
        shadow = (light > 0.5) & (light <= 1.03) & (tint < 0.08)
        different = np.abs(now - then).max(axis=2) > 22
        mask = np.zeros_like(area)
        mask[part] = different & ~shadow
        mask &= area
        return cv2.morphologyEx(mask, cv2.MORPH_OPEN, KERNEL)

    def _measure(self, points, heights, solid, depth, pixel_angle) -> dict | None:
        floor = self._empty.floor
        # At an edge the sensor mixes item and background, so those pixels do not count.
        masked = np.where(depth > 0, depth, 0)
        span = cv2.dilate(masked, KERNEL) - cv2.erode(np.where(depth > 0, depth, 9).astype(np.float32), KERNEL)
        use = (solid > 0) & (heights > 0.5 * MIN_RISE_M)
        firm = use & (span < 0.02)
        if firm.sum() >= 0.5 * use.sum():
            use = firm
        if use.sum() < 8:
            return None
        chosen = points[use]
        height = float(np.percentile(heights[use], 97))
        # Blurred edges slope down to the floor and would make the item look larger.
        upper = chosen[heights[use] > 0.4 * height]
        length, width = footprint(upper @ floor.axes.T, float(np.median(depth[use])) * pixel_angle)
        return {
            "length": length, "width": width, "height": height,
            "position": np.median(chosen, axis=0),
        }

    @staticmethod
    def _polygon(mask: np.ndarray) -> np.ndarray:
        """The outline as fractions of the picture."""
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        contour = max(contours, key=cv2.contourArea)
        contour = cv2.approxPolyDP(contour, 0.0015 * sum(mask.shape), True)[:, 0]
        return (contour + 0.5) / [mask.shape[1], mask.shape[0]]

    # Following

    def _follow(self, frame: DepthFrame, found: dict | None, turns: int) -> dict | None:
        now, track = frame.timestamp, self._track
        if track and now - track.seen > LOST_S:
            self._finish(track)
            track = self._track = None
        if found is None:
            return None
        if track and np.linalg.norm(found["position"] - track.path[-1][3]) > MAX_STEP_M:
            self._finish(track)
            track = None
        if track is None:
            track = self._track = Track(self._next_id, now, now)
            self._next_id += 1
        speed = 0.0
        if track.path:
            then, _, _, before = track.path[-1]
            speed = float(np.linalg.norm(found["position"] - before) / max(now - then, 1e-3))
        x, y = found["polygon"].mean(axis=0)
        track.path.append((now, float(x), float(y), found["position"]))
        if not track.trail or np.linalg.norm(found["position"] - track.trail[-1][2]) > TRAIL_STEP_M:
            track.trail = [*track.trail[1 - PATH_POINTS:], (float(x), float(y), found["position"])]
        track.seen = now
        track.frames += 1
        recent = [p for t, _, _, p in track.path if t >= now - STILL_S]
        full = now - track.started >= STILL_S
        still = bool(full and max(np.linalg.norm(p - recent[-1]) for p in recent) < STILL_M)
        if not still:
            track.sizes.clear()  # sizes of a moving item are blurred
            track.top_speed = max(track.top_speed, speed)
        track.sizes.append((found["length"], found["width"], found["height"], found["measured"]))
        size = self._size(track)
        trail = to_upright(np.array([(px, py) for px, py, _ in track.trail]), turns)
        return {
            "id": track.id, "still": still, "speed_m_s": 0.0 if still else speed, **size,
            "polygon": to_upright(found["polygon"], turns).tolist(), "path": trail.tolist(),
        }

    @staticmethod
    def _size(track: Track) -> dict:
        solid = [s for s in track.sizes if s[3]]
        use = solid if len(solid) * 2 >= len(track.sizes) else [s for s in track.sizes if not s[3]]
        middle = [None if s[0] is None else float(np.median(s)) * 1000 for s in zip(*(u[:3] for u in use))]
        return {"length_mm": middle[0], "width_mm": middle[1], "height_mm": middle[2], "measured": use is solid}

    def _finish(self, track: Track) -> None:
        if track.frames < 3:
            return  # a flicker, not an item
        self._done.appendleft({
            "id": track.id, **self._size(track), "settled": len(track.sizes) >= 3,
            "seconds": track.seen - track.started, "top_speed_m_s": track.top_speed,
        })
