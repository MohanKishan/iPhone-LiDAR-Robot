"""Settings. Defaults live here; config/local.json (git-ignored) overrides them."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parent.parent
RECORDINGS = ROOT / "recordings"
CONFIG_PATH = Path(os.environ.get("LIDAR_CONFIG", ROOT / "config" / "local.json"))


class PerceptionConfig(BaseModel):
    """Processing settings; can be changed while running."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    # Depth cleaning
    min_depth_m: float = Field(0.1, ge=0, le=5)
    max_depth_m: float = Field(5.0, gt=0.2, le=20)
    min_confidence: int = Field(1, ge=0, le=2)
    noise_filter: bool = True
    temporal_filter: bool = False
    temporal_alpha: float = Field(0.5, gt=0, le=1)

    # "auto" keeps gravity pointing down; a number fixes the clockwise rotation.
    image_rotation: Literal["auto", "0", "90", "180", "270"] = "auto"

    # Obstacles
    detection_range_m: float = Field(4.0, gt=0.2, le=20)
    warn_distance_m: float = Field(1.2, gt=0)
    stop_distance_m: float = Field(0.5, gt=0)
    forward_fov_deg: float = Field(40.0, ge=5, le=120)
    min_obstacle_height_m: float = Field(0.06, ge=0.01, le=1)
    max_obstacle_height_m: float = Field(2.0, gt=0.1, le=5)
    min_obstacle_points: int = Field(25, ge=3, le=5000)
    # Height of the lens above the floor. Set this on a robot: without it, a
    # table top seen from above can be mistaken for the floor.
    camera_height_m: float | None = Field(None, gt=0, le=5)
    min_observed_ratio: float = Field(0.8, gt=0, le=1)

    @model_validator(mode="after")
    def _ordering(self):
        if self.min_depth_m >= self.max_depth_m:
            raise ValueError("min_depth_m must be below max_depth_m")
        if not self.stop_distance_m < self.warn_distance_m <= self.detection_range_m:
            raise ValueError("need stop_distance_m < warn_distance_m <= detection_range_m")
        return self


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = "0.0.0.0"  # the iPhone has to reach this from the LAN
    port: int = Field(8000, ge=1, le=65535)
    sensor_timeout_s: float = Field(0.5, gt=0.05, le=10)
    max_frame_lag_s: float = Field(0.5, gt=0.05, le=10)
    # If set, sensors must send it in the X-Sensor-Token header.
    sensor_token: str | None = None
    recordings: Path = RECORDINGS
    perception: PerceptionConfig = Field(default_factory=PerceptionConfig)


def load_config(path: Path = CONFIG_PATH) -> AppConfig:
    if path.exists():
        return AppConfig.model_validate(json.loads(path.read_text(encoding="utf-8-sig")))
    return AppConfig()
