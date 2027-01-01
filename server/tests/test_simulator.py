import numpy as np
import pytest

from server.protocol import Source, decode_frame, encode_frame
from simulator.scene import SCENES, Simulator


@pytest.mark.parametrize("name", sorted(SCENES))
def test_every_scene_makes_valid_labelled_frames(name):
    frame = decode_frame(encode_frame(Simulator(name).frame(1, 1.0)))
    assert frame.source == Source.SIMULATOR
    assert frame.depth.shape == (192, 256)
    assert (frame.depth > 0).mean() > 0.5


def test_wall_depth_is_exact_without_noise():
    depth, confidence, _ = Simulator("wall", noise=False, sway=False).render(0)
    np.testing.assert_allclose(depth, 2.0, atol=1e-5)
    assert (confidence == 2).all()


def test_noise_confidence_and_holes():
    depth, confidence, _ = Simulator("room").render(1.0)
    assert set(np.unique(confidence)) == {0, 1, 2}
    assert (depth == 0).any()
    assert (confidence[depth == 0] == 0).all()


def test_objects_move_and_blackout_loses_depth():
    sim = Simulator("approach", noise=False, sway=False)
    assert sim.render(0)[0][96, 128] - sim.render(4)[0][96, 128] > 0.5
    assert (Simulator("blackout").render(5)[0] == 0).all()
