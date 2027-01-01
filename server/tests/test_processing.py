import numpy as np
import pytest

from server.config import PerceptionConfig
from server.depth_processor import DepthProcessor, PixelState
from server.distance import measure
from server.geometry import OrientationTracker, make_view, rotate_image, rotate_intrinsics
from server.pointcloud import organized_points, pixel_rays, subsample_indices
from server.protocol import Intrinsics, Tracking
from simulator.scene import camera_pose

from .helpers import RAW, make_frame

HIGH = np.full((20, 20), 2, np.uint8)


def flat(value=2.0, shape=(20, 20)):
    return np.full(shape, value, np.float32)


# Depth cleaning

def test_invalid_readings_are_marked_and_zeroed():
    raw = flat()
    raw[0, :4] = [np.nan, np.inf, 0, -1]
    raw[1, 0], raw[1, 1] = 0.05, 9.0
    out = DepthProcessor().process(raw, HIGH, RAW)
    assert (out.state[0, :4] == PixelState.NO_DATA).all()
    assert out.state[1, 0] == PixelState.TOO_NEAR
    assert out.state[1, 1] == PixelState.TOO_FAR
    assert (out.depth[~out.valid] == 0).all()
    assert out.valid.sum() == 400 - 6


@pytest.mark.parametrize("threshold,expected", [(0, 400), (1, 380), (2, 360)])
def test_confidence_filter(threshold, expected):
    confidence = HIGH.copy()
    confidence[0], confidence[1] = 0, 1
    cfg = PerceptionConfig(noise_filter=False, min_confidence=threshold)
    assert DepthProcessor().process(flat(), confidence, cfg).valid.sum() == expected


def test_low_confidence_far_reading_is_not_trusted_as_far():
    out = DepthProcessor().process(flat(9.0), np.zeros((20, 20), np.uint8), RAW)
    assert (out.state == PixelState.LOW_CONFIDENCE).all()


def test_noise_filter_drops_speckle_and_keeps_edges():
    raw = flat()
    raw[:, 10:] = 3.0
    raw[5, 5] = 0.5
    out = DepthProcessor().process(raw, HIGH, PerceptionConfig())
    assert out.state[5, 5] == PixelState.NOISE
    assert out.valid.sum() == 399
    assert set(np.unique(out.depth[out.valid])) == {2.0, 3.0}  # no blended depths


def test_temporal_filter_smooths_noise_but_not_motion():
    cfg = PerceptionConfig(noise_filter=False, temporal_filter=True, temporal_alpha=0.5)
    p = DepthProcessor()
    p.process(flat(2.00), HIGH, cfg)
    assert p.process(flat(2.02), HIGH, cfg).depth[0, 0] == pytest.approx(2.01)
    assert p.process(flat(1.00), HIGH, cfg).depth[0, 0] == pytest.approx(1.0)
    gone = p.process(flat(0), HIGH, cfg)
    assert not gone.valid.any() and (gone.depth == 0).all()  # old depth never fills a hole


# Geometry

def test_reconstruction_formula():
    k = Intrinsics(200.0, 210.0, 127.5, 95.5, 256, 192)
    points = organized_points(np.full((192, 256), 2.0, np.float32), pixel_rays(k))
    u, v = 200, 30
    np.testing.assert_allclose(points[v, u], [(u - 127.5) * 2 / 200, (v - 95.5) * 2 / 210, 2], rtol=1e-5)


@pytest.mark.parametrize("turns", range(4))
def test_rotated_intrinsics_describe_the_same_points(turns):
    """Rotating image and intrinsics must only relabel axes, not move geometry."""
    rng = np.random.default_rng(0)
    frame = make_frame(
        rng.uniform(1, 4, (192, 256)).astype(np.float32), pose=camera_pose(1.0, True, 20),
        intrinsics=Intrinsics(1340.0, 1290.0, 900.0, 760.0, 1920, 1440),  # off-centre on purpose
    )

    def world_points(n):
        view = make_view(frame, n)
        p = organized_points(rotate_image(frame.depth, n), pixel_rays(view.intrinsics)).reshape(-1, 3)
        world = p @ view.world_from_optical[:3, :3].T + view.world_from_optical[:3, 3]
        return world[np.lexsort(np.round(world, 3).T)]

    a, b = world_points(0), world_points(turns)
    assert np.abs(a.mean(0) - b.mean(0)).max() < 1e-5
    assert np.abs(np.sort(a, axis=0) - np.sort(b, axis=0)).max() < 1e-4


def test_four_quarter_turns_change_nothing():
    k = Intrinsics(200.0, 210.0, 120.0, 90.0, 256, 192)
    assert rotate_intrinsics(k, 4) == k
    assert rotate_intrinsics(k, 1).width == 192


@pytest.mark.parametrize("roll", [0, 90, 180, 270, 15, 75])
def test_auto_rotation_puts_up_at_the_top(roll):
    frame = make_frame(pose=camera_pose(0, False, roll))
    view = make_view(frame, OrientationTracker().update(frame, "auto"))
    up = view.world_from_optical[:3, :3].T @ [0, 1, 0]
    assert up[1] < -0.9  # image up is -y
    # The level frame is right-handed with z up, and the camera looks along +x.
    assert np.linalg.det(view.level_from_optical) == pytest.approx(1)
    assert view.level_from_optical[0, 2] > 0.9


def test_rotation_has_hysteresis_and_survives_looking_down():
    tracker = OrientationTracker()
    turns = [tracker.update(make_frame(pose=camera_pose(0, False, r)), "auto") for r in (0, 50, 60, 50, 40, 30)]
    assert turns[0] == turns[1] != turns[2]
    assert turns[2] == turns[3] == turns[4] != turns[5]
    down = make_frame(pose=camera_pose(0, False, 90, pitch_deg=-88))
    assert tracker.update(down, "auto") == turns[5]
    view = make_view(down, 0)
    assert np.isfinite(view.level_from_optical).all()


def test_fixed_rotation_and_missing_pose():
    tracker = OrientationTracker()
    frame = make_frame(pose=camera_pose(0, False, 90), tracking=Tracking.NOT_AVAILABLE)
    assert tracker.update(frame, "auto") == 0
    assert tracker.update(frame, "270") == 3
    view = make_view(frame, 0)
    assert not view.gravity_known
    np.testing.assert_allclose(view.level_from_optical, [[0, 0, 1], [-1, 0, 0], [0, -1, 0]], atol=1e-12)


def test_subsampling():
    assert len(subsample_indices(50, 100)) == 50
    idx = subsample_indices(49152, 1000)
    assert len(idx) == 1000 == len(set(idx.tolist())) and idx[-1] == 49151


# Distances

def test_region_distances_ignore_outliers_and_report_gaps():
    depth = flat(3.0, (192, 256))
    depth[:, :64] = 1.0
    depth[90:96, 120:130] = 0.3
    valid = np.ones(depth.shape, bool)
    valid[:, 190:] = False
    depth[~valid] = 0
    out = measure(depth, valid)
    assert out["regions"]["centre"]["distance_m"] == 3.0
    assert out["regions"]["left"]["distance_m"] == 1.0
    assert out["regions"]["right"]["distance_m"] is None
    assert out["minimum_m"] == pytest.approx(0.3)


def test_minimum_ignores_a_few_stray_pixels():
    depth = flat(3.0, (192, 256))
    depth[0, :5] = 0.2
    assert measure(depth, depth > 0)["minimum_m"] == 3.0
    assert measure(depth, np.zeros(depth.shape, bool))["minimum_m"] is None


def test_uncertain_depth_is_kept_apart_from_measurements():
    """Viewers may show low-confidence depth, but perception must not see it."""
    from server.engine import PerceptionEngine
    from server.view_protocol import decode_view, encode_view

    from .helpers import make_frame

    depth = np.full((192, 256), 2.0, np.float32)
    confidence = np.full(depth.shape, 2, np.uint8)
    confidence[:, :100] = 0
    depth[:, :50] = 0  # low confidence and no reading at all
    result = PerceptionEngine().process(make_frame(depth=depth, confidence=confidence))
    header, arrays = decode_view(encode_view(result, 1, 100_000))
    low = arrays["state"] == PixelState.LOW_CONFIDENCE
    assert low.sum() == 50 * 192
    assert (arrays["uncertain"][low] == 2).all() and not arrays["uncertain"][~low].any()
    assert not arrays["depth"][low].any()
    assert header["total_points"] == (arrays["state"] == PixelState.VALID).sum()


def test_world_points_do_not_depend_on_where_the_camera_looks():
    """The room map adds frames together, so one wall must stay in one place."""
    from server.engine import PerceptionEngine
    from simulator.scene import Simulator

    clouds = []
    for roll in (0, 90):
        sim = Simulator("room", noise=False, roll_deg=roll)
        for t in (0.0, 2.0):
            depth, confidence, pose = sim.render(t)
            from .helpers import make_frame
            result = PerceptionEngine().process(make_frame(depth=depth, confidence=confidence, pose=pose))
            m = result.view.world_from_level
            direct = result.view.world_from_optical
            np.testing.assert_allclose(m[:3, :3] @ m[:3, :3].T, np.eye(3), atol=1e-6)
            np.testing.assert_allclose(m[:3, :3] @ [0, 0, 1], [0, 1, 0], atol=1e-6)  # level up is world up
            points = result.points_level[result.clean.valid] @ m[:3, :3].T + m[:3, 3]
            v, u = np.nonzero(result.clean.valid)
            k, z = result.view.intrinsics, result.clean.depth[v, u]
            optical = np.stack([(u - k.cx) * z / k.fx, (v - k.cy) * z / k.fy, z], axis=1)
            np.testing.assert_allclose(points, optical @ direct[:3, :3].T + direct[:3, 3], atol=1e-4)
            clouds.append(points)
    floors = [np.percentile(c[:, 1], 2) for c in clouds]
    np.testing.assert_allclose(floors, floors[0], atol=0.03)
