import numpy as np
import pytest

from server.config import PerceptionConfig
from server.engine import PerceptionEngine
from server.obstacle_detector import PointClass
from server.protocol import Tracking
from simulator.scene import FLOOR, SCENES, Box, Simulator

from .helpers import make_frame

ROOM_WALL = Box((0, 1.5, -4.6), (12, 4, 0.1))


@pytest.fixture
def scene(monkeypatch):
    def run(shapes, cfg=None, roll=0.0, edit=None, noise=True, pitch=-12.0):
        monkeypatch.setitem(SCENES, "test", lambda t: shapes)
        frame = Simulator("test", sway=False, roll_deg=roll, noise=noise, pitch_deg=pitch).frame(1, 1.0)
        if edit:
            edit(frame)
        return PerceptionEngine(cfg or PerceptionConfig(detection_range_m=3.0)).process(frame)
    return run


def box_at(distance, y=0.5, x=0.0, size=(0.4, 1.0, 0.4)):
    return Box((x, y, -distance - size[2] / 2), size)


@pytest.mark.parametrize("roll", [0, 90, 180, 270])
def test_empty_room_is_clear_with_floor_found(scene, roll):
    d = scene([FLOOR, ROOM_WALL], roll=roll).detection
    assert d.ground.offset == pytest.approx(1.0, abs=0.03)
    assert d.obstacles == []
    assert (d.state, d.motion_allowed) == ("CLEAR", True)


@pytest.mark.parametrize("roll", [0, 90])
@pytest.mark.parametrize("distance,state", [(0.4, "STOP"), (0.9, "CAUTION"), (2.0, "CLEAR")])
def test_box_distance_and_state(scene, distance, state, roll):
    d = scene([FLOOR, ROOM_WALL, box_at(distance)], roll=roll).detection
    assert d.nearest_m == pytest.approx(distance, abs=0.04)
    assert d.obstacles[0].distance_m == pytest.approx(distance, abs=0.04)
    assert d.state == state
    assert d.motion_allowed == (state != "STOP")


@pytest.mark.parametrize("roll", [0, 90, 180, 270])
def test_left_is_left(scene, roll):
    r = scene([FLOOR, ROOM_WALL, box_at(2.0, x=-0.6)], roll=roll)
    obstacle = r.detection.obstacles[0]
    assert obstacle.bearing_deg > 5
    assert obstacle.centre[1] == pytest.approx(0.6, abs=0.06)
    assert obstacle.size[1] == pytest.approx(0.4, abs=0.07)
    assert (obstacle.bbox[0] + obstacle.bbox[2]) / 2 < r.view.intrinsics.width / 2


def test_obstacle_outside_forward_view_does_not_stop(scene):
    d = scene([FLOOR, ROOM_WALL, box_at(0.6, x=-0.62)], PerceptionConfig(detection_range_m=3.0, stop_distance_m=0.9)).detection
    assert d.obstacles
    assert d.nearest_m is None and d.state == "CLEAR"


def test_wide_wall_counts_where_it_is_ahead(scene):
    # Nearest point far to the side, yet the wall also crosses the path.
    d = scene([FLOOR, Box((0, 1.0, -1.0), (8, 2, 0.1), yaw=0.5)]).detection
    assert d.nearest_m is not None and d.nearest_m < 1.0


def test_missing_depth_is_never_free(scene):
    def lose_everything(frame):
        frame.depth[:] = 0
    d = scene([FLOOR, ROOM_WALL], edit=lose_everything).detection
    assert (d.state, d.motion_allowed) == ("UNKNOWN", False)

    def lose_middle(frame):
        frame.depth[:, 110:146] = np.nan
    d = scene([FLOOR, ROOM_WALL], edit=lose_middle).detection
    assert (d.state, d.motion_allowed) == ("UNKNOWN", False)
    middle = [s for s in d.sectors if s["from_deg"] in (-4, 0)]
    assert [s["status"] for s in middle] == ["unknown", "unknown"]


def test_absorbing_object_ahead_is_unknown(scene):
    d = scene([FLOOR, ROOM_WALL, Box((0, 0.5, -0.8), (0.5, 1.0, 0.3), absorbing=True)]).detection
    assert d.state == "UNKNOWN"


def test_low_confidence_is_unknown(scene):
    def doubt(frame):
        frame.confidence[:] = 0
    assert scene([FLOOR, ROOM_WALL], edit=doubt).detection.state == "UNKNOWN"


def test_forward_view_wider_than_camera_is_unknown(scene):
    cfg = PerceptionConfig(detection_range_m=3.0, forward_fov_deg=110)
    assert scene([FLOOR, ROOM_WALL], cfg).detection.state == "UNKNOWN"


def test_stop_wins_over_unknown(scene):
    def lose_right(frame):
        frame.depth[:, 200:] = 0
    cfg = PerceptionConfig(detection_range_m=3.0, forward_fov_deg=60)
    assert scene([FLOOR, ROOM_WALL, box_at(0.4)], cfg, edit=lose_right).detection.state == "STOP"


def test_without_floor_everything_measured_is_an_obstacle(scene):
    r = scene([Box((0, 1.0, -1.05), (12, 8, 0.1))], pitch=0)
    assert r.detection.ground is None
    assert r.detection.nearest_m == pytest.approx(1.0, abs=0.03)
    assert (r.classes[r.clean.valid] == PointClass.OBSTACLE).mean() > 0.95


def test_table_is_not_taken_for_the_floor(scene):
    table = Box((0, 0.35, -1.4), (1.2, 0.7, 1.0))
    for cfg in (PerceptionConfig(detection_range_m=3.0), PerceptionConfig(detection_range_m=3.0, camera_height_m=1.0)):
        d = scene([FLOOR, ROOM_WALL, table], cfg).detection
        assert d.ground.offset == pytest.approx(1.0, abs=0.04)
        assert d.nearest_m == pytest.approx(0.9, abs=0.06)


def test_known_lens_height_rejects_a_table_that_fills_the_view(scene):
    shapes = [Box((0, 0.35, 0), (20, 0.7, 20)), ROOM_WALL]
    d = scene(shapes, PerceptionConfig(detection_range_m=3.0, camera_height_m=1.0)).detection
    assert d.ground is None and d.obstacles


def test_drop_off_is_an_obstacle(scene):
    near_floor = Box((0, -0.05, 0), (40, 0.1, 3.0))  # ends 1.5 m ahead
    lower_floor = Box((0, -0.55, -2.5), (40, 0.1, 2.5))
    cfg = PerceptionConfig(detection_range_m=3.0, camera_height_m=1.0)
    d = scene([near_floor, lower_floor, ROOM_WALL], cfg, pitch=-30).detection
    assert any(o.drop_off for o in d.obstacles)


def test_looking_at_the_ceiling_is_unknown(scene):
    d = scene([FLOOR, Box((0, 2.5, 0), (40, 0.1, 40))], pitch=80).detection
    assert d.state == "UNKNOWN"


def test_no_pose_still_measures(scene):
    def drop_pose(frame):
        frame.tracking = Tracking.NOT_AVAILABLE
    r = scene([FLOOR, ROOM_WALL, box_at(0.8)], edit=drop_pose)
    assert not r.view.gravity_known
    assert r.detection.nearest_m is not None


def test_result_is_repeatable():
    frame = Simulator("room").frame(1, 1.0)
    a, b = (PerceptionEngine().process(frame).detection.to_dict() for _ in range(2))
    assert a == b


def test_engine_accepts_other_resolutions():
    r = PerceptionEngine().process(make_frame(np.full((48, 64), 1.5, np.float32)))
    assert r.distances["regions"]["centre"]["distance_m"] == 1.5
