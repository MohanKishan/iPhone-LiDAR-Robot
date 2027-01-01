"""Ground separation, obstacle clustering and free space, in the level frame.

Missing depth is never free space. A sector is free only if most of its rays
returned a trusted reading and none of them hit an obstacle.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import IntEnum

import cv2
import numpy as np

from .config import PerceptionConfig
from .depth_processor import CleanDepth, PixelState

CELL_M = 0.05
SECTOR_DEG = 4.0
# Rays outside this elevation band do not say whether the way ahead is clear.
BAND_DEG = (-35.0, 10.0)


class PointClass(IntEnum):
    NONE = 0
    GROUND = 1
    OBSTACLE = 2
    OTHER = 3  # above the height limit, or beyond the detection range


@dataclass
class Plane:
    normal: np.ndarray  # unit, pointing up
    offset: float  # height of the lens above the plane


@dataclass
class Obstacle:
    distance_m: float  # horizontal, nearest robust point
    bearing_deg: float  # positive to the left
    centre: list[float]  # level frame
    size: list[float]  # extent along x, y and z
    points: int
    bbox: list[int]  # u0, v0, u1, v1 in the upright image
    drop_off: bool


@dataclass
class Detection:
    state: str  # CLEAR, CAUTION, STOP or UNKNOWN
    motion_allowed: bool
    reason: str
    nearest_m: float | None
    obstacles: list[Obstacle] = field(default_factory=list)
    sectors: list[dict] = field(default_factory=list)
    ground: Plane | None = None

    def to_dict(self) -> dict:
        ground = None
        if self.ground is not None:
            ground = {"normal": self.ground.normal.tolist(), "camera_height_m": self.ground.offset}
        return {
            "state": self.state,
            "motion_allowed": self.motion_allowed,
            "reason": self.reason,
            "nearest_m": self.nearest_m,
            "obstacles": [asdict(o) for o in self.obstacles],
            "sectors": self.sectors,
            "ground": ground,
        }


def unknown(reason: str) -> Detection:
    return Detection("UNKNOWN", False, reason, None)


def find_ground(points: np.ndarray, cfg: PerceptionConfig) -> Plane | None:
    """RANSAC for a near-horizontal plane below the lens."""
    below = points[points[:, 2] < -0.1]
    if cfg.camera_height_m is not None:
        slack = 0.1 + 0.12 * below[:, 0].clip(0)
        below = below[np.abs(below[:, 2] + cfg.camera_height_m) < slack]
    for _ in range(3):
        if len(below) < 150:
            return None
        plane, inliers = _ransac_plane(below)
        if plane is None or inliers < max(150, 0.05 * len(points)):
            return None
        if cfg.camera_height_m is not None:
            return plane if abs(plane.offset - cfg.camera_height_m) < 0.15 else None
        # A large surface well below this one means this was a table, not the floor.
        height = below @ plane.normal + plane.offset
        lower = height < -0.15
        if lower.sum() < max(150, 0.05 * len(points)):
            return plane
        below = below[lower]
    return None


def _ransac_plane(points: np.ndarray) -> tuple[Plane | None, int]:
    rng = np.random.default_rng(0)  # the same frame always gives the same answer
    sample = points[rng.integers(0, len(points), 1500)] if len(points) > 1500 else points
    a, b, c = (sample[rng.integers(0, len(sample), 80)] for _ in range(3))
    normals = np.cross(b - a, c - a)
    lengths = np.linalg.norm(normals, axis=1)
    usable = lengths > 1e-4
    normals, a = normals[usable] / lengths[usable, None], a[usable]
    normals *= np.where(normals[:, 2] < 0, -1, 1)[:, None]
    flat = normals[:, 2] > np.cos(np.radians(12))
    normals, a = normals[flat], a[flat]
    if not len(normals):
        return None, 0
    offsets = -np.einsum("ij,ij->i", normals, a)
    tolerance = 0.02 + 0.01 * np.linalg.norm(sample, axis=1)
    errors = np.abs(sample @ normals.T + offsets)
    best = int((errors < tolerance[:, None]).sum(axis=0).argmax())
    normal, offset = normals[best], offsets[best]

    # Least-squares refinement on the inliers of the full set.
    tolerance = 0.02 + 0.01 * np.linalg.norm(points, axis=1)
    inliers = points[np.abs(points @ normal + offset) < tolerance]
    if len(inliers) < 3:
        return None, 0
    centre = inliers.mean(axis=0)
    _, vectors = np.linalg.eigh(np.cov((inliers - centre).T))
    refined = vectors[:, 0] * (1 if vectors[2, 0] > 0 else -1)
    if refined[2] > np.cos(np.radians(12)):
        normal, offset = refined, -refined.dot(centre)
    if offset <= 0.1:
        return None, 0
    count = int((np.abs(points @ normal + offset) < tolerance).sum())
    return Plane(normal.astype(np.float64), float(offset)), count


class ObstacleDetector:
    def detect(
        self,
        points: np.ndarray,  # (H, W, 3), level frame
        rays: np.ndarray,  # (H, W, 3), level frame, any length
        clean: CleanDepth,
        cfg: PerceptionConfig,
    ) -> tuple[Detection, np.ndarray]:
        """Returns the detection and a PointClass image."""
        valid = clean.valid
        classes = np.zeros(valid.shape, np.uint8)
        if valid.mean() < 0.02:
            return unknown("almost no valid depth"), classes

        v, u = np.nonzero(valid)
        pts = points[v, u]
        ground = find_ground(pts, cfg)
        distance = np.hypot(pts[:, 0], pts[:, 1])
        if ground is not None:
            height = pts @ ground.normal + ground.offset
            # Depth noise and plane error both grow with distance.
            margin = np.maximum(cfg.min_obstacle_height_m, 0.025 * distance)
            is_ground = np.abs(height) <= margin
            is_tall = height > cfg.max_obstacle_height_m
        else:
            # No floor found: treat everything that was measured as an obstacle.
            height = pts[:, 2]
            is_ground = np.zeros(len(pts), bool)
            is_tall = height > cfg.max_obstacle_height_m
        is_obstacle = ~is_ground & ~is_tall & (distance <= cfg.detection_range_m)

        kinds = np.full(len(pts), PointClass.OTHER, np.uint8)
        kinds[is_ground] = PointClass.GROUND

        obstacles, member = self._cluster(
            pts[is_obstacle], u[is_obstacle], v[is_obstacle],
            distance[is_obstacle], height[is_obstacle], ground is not None, cfg,
        )
        index = np.nonzero(is_obstacle)[0]
        kinds[index[member]] = PointClass.OBSTACLE
        classes[v, u] = kinds

        sectors = self._sectors(points, rays, clean, classes, cfg)
        return self._decide(obstacles, sectors, ground, cfg), classes

    @staticmethod
    def _cluster(pts, u, v, distance, height, has_ground, cfg):
        """Connected occupied cells of a top-down grid."""
        if len(pts) == 0:
            return [], np.zeros(0, bool)
        reach = cfg.detection_range_m
        size = int(np.ceil(2 * reach / CELL_M)) + 1
        row = ((pts[:, 0] + reach) / CELL_M).astype(np.int32).clip(0, size - 1)
        col = ((pts[:, 1] + reach) / CELL_M).astype(np.int32).clip(0, size - 1)
        grid = np.zeros((size, size), np.uint8)
        grid[row, col] = 1
        _, labels = cv2.connectedComponents(grid, connectivity=8)
        label = labels[row, col]
        counts = np.bincount(label)
        keep = np.nonzero(counts >= cfg.min_obstacle_points)[0]

        order = np.argsort(label, kind="stable")
        ends = np.cumsum(counts)
        obstacles = []
        for n in keep:
            idx = order[ends[n] - counts[n]:ends[n]]
            p, d = pts[idx], distance[idx]
            rank = min(cfg.min_obstacle_points, len(d)) // 2
            near = np.partition(d, rank)[rank]
            closest = p[d <= near].mean(axis=0)
            low, high = np.percentile(p, [2, 98], axis=0)
            obstacles.append(Obstacle(
                distance_m=float(near),
                bearing_deg=float(np.degrees(np.arctan2(closest[1], closest[0]))),
                centre=((low + high) / 2).tolist(),
                size=(high - low).tolist(),
                points=int(counts[n]),
                bbox=[int(u[idx].min()), int(v[idx].min()), int(u[idx].max()), int(v[idx].max())],
                drop_off=bool(has_ground and np.median(height[idx]) < 0),
            ))
        obstacles.sort(key=lambda o: o.distance_m)
        return obstacles, np.isin(label, keep)

    @staticmethod
    def _sectors(points, rays, clean, classes, cfg):
        """Status of each bearing sector of the camera's view."""
        bearing = np.degrees(np.arctan2(rays[..., 1], rays[..., 0]))
        elevation = np.degrees(np.arctan2(rays[..., 2], np.hypot(rays[..., 0], rays[..., 1])))
        band = (elevation > BAND_DEG[0]) & (elevation < BAND_DEG[1])
        if not band.any():
            return []
        # Cover the whole forward field of view, even where the camera cannot see.
        half = cfg.forward_fov_deg / 2
        low = min(float(bearing[band].min()), -half)
        high = max(float(bearing[band].max()), half)
        first, last = int(np.floor(low / SECTOR_DEG)), int(np.ceil(high / SECTOR_DEG))
        n = last - first
        which = (np.floor(bearing / SECTOR_DEG).astype(np.int32) - first).clip(0, n - 1)

        # A trusted reading past the range limit still shows the ray was clear.
        far = clean.state == PixelState.TOO_FAR
        observed = band & (clean.valid | far)
        total = np.bincount(which[band], minlength=n)
        seen = np.bincount(which[observed], minlength=n)
        distance = np.hypot(points[..., 0], points[..., 1])

        hit = classes == PointClass.OBSTACLE
        hit_sector, hit_distance = which[hit], distance[hit]
        clear = observed & ~hit
        clear_distance = np.where(far, cfg.detection_range_m, distance)[clear]
        clear_sector = which[clear]

        usual = np.median(total[total > 0])
        sectors = []
        for i in range(n):
            ratio = float(seen[i] / total[i]) if total[i] else 0.0
            hits = hit_distance[hit_sector == i]
            status, reach = "unknown", None
            if len(hits) >= 5:
                status, reach = "occupied", float(np.partition(hits, 4)[4])
            elif total[i] >= 0.25 * usual and ratio >= cfg.min_observed_ratio:
                seen_to = clear_distance[clear_sector == i]
                if len(seen_to):
                    status = "free"
                    reach = float(min(np.percentile(seen_to, 95), cfg.detection_range_m))
            sectors.append({
                "from_deg": (first + i) * SECTOR_DEG,
                "to_deg": (first + i + 1) * SECTOR_DEG,
                "status": status,
                "distance_m": reach,
                "observed_ratio": ratio,
            })
        return sectors

    @staticmethod
    def _decide(obstacles, sectors, ground, cfg) -> Detection:
        half = cfg.forward_fov_deg / 2
        ahead = [s for s in sectors if s["to_deg"] > -half and s["from_deg"] < half]
        # Sectors follow every part of an obstacle, so a wide wall counts where it
        # is ahead, not only where its nearest point is.
        near = [s["distance_m"] for s in ahead if s["status"] == "occupied"]
        nearest = min(near) if near else None
        blind = sum(s["status"] == "unknown" for s in ahead)

        if nearest is not None and nearest < cfg.stop_distance_m:
            state, reason = "STOP", f"obstacle at {nearest:.2f} m"
        elif not ahead:
            state, reason = "UNKNOWN", "camera is not looking ahead"
        elif blind:
            state, reason = "UNKNOWN", f"no reliable depth in {blind} of {len(ahead)} forward sectors"
        elif nearest is not None and nearest < cfg.warn_distance_m:
            state, reason = "CAUTION", f"obstacle at {nearest:.2f} m"
        else:
            state, reason = "CLEAR", "no obstacle within warning distance"
        return Detection(
            state, state in ("CLEAR", "CAUTION"), reason, nearest, obstacles, sectors, ground
        )
