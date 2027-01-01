import json

import cv2
import httpx
import numpy as np
import pytest

from server.waste import WasteDetector, to_sensor, to_upright
from simulator.scene import FIRST_ITEM_S, ITEM_PERIOD_S, ITEMS, Simulator

from .helpers import running_server

AREA = (0.2, 0.1, 0.8, 0.95)


def watch(times, camera=True, edit=lambda frame, t: None, detector=None, sim=None):
    """Learns the empty basket, then returns the result at each time. Depth edges are blurred as on a phone."""
    sim = sim or Simulator("basket", seed=1)
    if detector is None:
        detector = WasteDetector()
        detector.start(AREA)
        times = [*np.arange(20) / 20, *times]
    results = []
    for t in times:
        frame = sim.frame(int(t * 1000) + 1, t)
        frame.depth = cv2.GaussianBlur(frame.depth, (5, 5), 1.0)
        frame.camera = sim.picture(t) if camera else None
        edit(frame, t)
        results.append(detector.process(frame, 0))
        json.dumps(results[-1], allow_nan=False)  # the page receives it as JSON
    return results


@pytest.mark.parametrize("which", range(len(ITEMS)))
@pytest.mark.parametrize("camera", [True, False])
def test_size_of_a_resting_item(which, camera):
    start = FIRST_ITEM_S + which * ITEM_PERIOD_S
    item = watch(start + np.arange(10, 40) / 20, camera)[-1]["item"]
    x, y, z, _ = ITEMS[which]
    assert item["still"] and item["measured"]
    assert item["length_mm"] == pytest.approx(max(x, z) * 1000, abs=8)
    assert item["width_mm"] == pytest.approx(min(x, z) * 1000, abs=8)
    assert item["height_mm"] == pytest.approx(y * 1000, abs=5)


def test_falling_item_is_followed_and_logged_once():
    results = watch(np.arange(20, 180) / 20)
    assert results[30]["item"] is None
    moving = [r["item"] for r in results if r["item"] and r["item"]["speed_m_s"] > 0.5]
    assert moving and len(moving[-1]["path"]) >= 2
    resting = [r["item"] for r in results if r["item"] and r["item"]["still"]]
    assert len(resting[0]["path"]) == len(resting[-1]["path"])
    (done,) = results[-1]["done"]
    assert done["settled"] and 0.8 < done["top_speed_m_s"] < 2


def test_item_without_depth_is_found_by_the_camera():
    empty = Simulator("basket", seed=2)

    def clear_plastic(frame, t):
        frame.depth = empty.frame(1, 0.0).depth

    item = watch(FIRST_ITEM_S + np.arange(20, 40) / 20, edit=clear_plastic)[-1]["item"]
    assert not item["measured"] and item["height_mm"] is None
    assert 50 < item["length_mm"] < 100


def test_shadow_is_not_an_item():
    def shadow(frame, t):
        if t > 1:
            image = cv2.imdecode(np.frombuffer(frame.camera, np.uint8), 1)
            image[200:300, 260:400] = image[200:300, 260:400] * 0.7
            frame.camera = cv2.imencode(".jpg", image)[1].tobytes()

    assert watch(np.arange(21, 30) / 20, edit=shadow)[-1]["item"] is None


def test_moved_phone_and_changed_sensor_are_noticed():
    def nudge(frame, t):
        if t > 1:
            frame.pose[0, 3] += 0.05

    assert "moved" in watch([1.2], edit=nudge)[-1]["message"]
    detector = WasteDetector()
    detector.start(AREA)
    watch(np.arange(20) / 20, detector=detector)
    other = watch([1.2], detector=detector, edit=lambda frame, t: setattr(frame, "flags", 2))[-1]
    assert other["state"] == "failed" and "Another sensor" in other["message"]


def test_item_arriving_while_learning_is_reported():
    detector = WasteDetector()
    detector.start(AREA)
    result = watch(FIRST_ITEM_S - 0.4 + np.arange(20) / 20, detector=detector)[-1]
    assert result["state"] == "failed" and "moved in the basket" in result["message"]


def test_learning_a_full_basket_is_noticed_once_the_item_leaves():
    detector = WasteDetector()
    detector.start(AREA)
    resting = FIRST_ITEM_S + 1
    assert watch(resting + np.arange(20) / 20, detector=detector)[-1]["state"] == "ready"
    result = watch(FIRST_ITEM_S + 3.6 + np.arange(8) / 20, detector=detector)[-1]
    assert result["state"] == "failed" and "was in the basket" in result["message"]


def test_no_depth_while_learning_is_reported():
    result = watch([1.0], edit=lambda frame, t: frame.depth.fill(0))[-1]
    assert result["state"] == "failed" and "Too little depth" in result["message"]


@pytest.mark.parametrize("turns", range(4))
def test_picture_coordinates_round_trip(turns):
    x, y = to_sensor(0.2, 0.7, turns)
    assert to_upright(np.array([[x, y]]), turns)[0] == pytest.approx([0.2, 0.7])


def test_waste_api():
    with running_server() as (port, app):
        url = f"http://127.0.0.1:{port}/api/waste"
        assert httpx.get(url).json() == {"mode": None, "live": False, "result": None}
        assert httpx.post(url, json={"action": "start", "area": [0.1, 0.1, 0.9, 0.9]}).status_code == 200
        assert httpx.post(url, json={"action": "start", "area": [0.5, 0.5, 0.5, 0.9]}).status_code == 422
        assert httpx.post(url, json={"action": "start", "area": [0, 0, 2, 1]}).status_code == 422
        assert httpx.post(url, json={"action": "stop"}, headers={"Origin": "http://evil.example"}).status_code == 403
        sim = Simulator("basket")
        result = app.state.hub.engine.process(sim.frame(1, 0.0))
        assert json.dumps(result.waste) and result.waste["state"] == "learning"
        httpx.post(url, json={"action": "stop"})
        assert app.state.hub.engine.process(sim.frame(2, 0.1)).waste is None
