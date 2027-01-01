import asyncio
import json
import time

import httpx
import numpy as np
import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from server.hub import (
    CLOSE_LAGGING, CLOSE_REAL_SENSOR_ACTIVE, CLOSE_REPLACED, CLOSE_TOO_MANY_ERRORS,
    CLOSE_UNAUTHORISED, FrameGate, RateMeter,
)
from server.protocol import Source, encode_frame
from server.view_protocol import decode_view
from simulator.run import stream
from simulator.scene import Simulator

from .helpers import free_port, make_frame, running_server


def url(port, path="sensor"):
    return f"ws://127.0.0.1:{port}/ws/{path}"


def get(port, path):
    return httpx.get(f"http://127.0.0.1:{port}/api/{path}").json()


async def open_sensor(port, **kwargs):
    ws = await connect(url(port), compression=None, **kwargs)
    assert json.loads(await ws.recv())["type"] == "hello"
    return ws


async def send(ws, frame):
    await ws.send(encode_frame(frame))
    return json.loads(await asyncio.wait_for(ws.recv(), 3))


async def next_view(ws, after=0):
    async with asyncio.timeout(5):
        while True:
            message = await ws.recv()
            if isinstance(message, bytes):
                header, arrays = decode_view(message)
                if header["frame_id"] > after:
                    return header, arrays


async def eventually(check, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "condition not reached"
        await asyncio.sleep(0.02)


# Ordering and lateness

def test_gate_rejects_old_and_repeated_frames():
    gate = FrameGate(0.5)
    assert gate.check(make_frame(frame_id=5, timestamp=1.0), 100.0) == ("ok", 0)
    assert gate.check(make_frame(frame_id=5, timestamp=1.1), 100.1)[0] == "out_of_order"
    assert gate.check(make_frame(frame_id=4, timestamp=1.1), 100.1)[0] == "out_of_order"
    assert gate.check(make_frame(frame_id=6, timestamp=0.9), 100.1)[0] == "out_of_order"
    assert gate.check(make_frame(frame_id=9, timestamp=1.4), 100.4) == ("ok", 3)


def test_gate_detects_backlog_and_recovers():
    gate = FrameGate(0.5)
    gate.check(make_frame(frame_id=1, timestamp=1.0), 100.0)
    assert gate.check(make_frame(frame_id=2, timestamp=1.1), 102.1)[0] == "late"
    assert gate.lag == pytest.approx(2.0, abs=0.01)
    assert gate.check(make_frame(frame_id=3, timestamp=3.0), 102.05)[0] == "ok"


def test_rate_meter():
    meter = RateMeter(2.0)
    for i in range(21):
        meter.add(1000, now=i * 0.1)
    fps, throughput = meter.rates(now=2.0)
    assert fps == pytest.approx(10, abs=0.5) and throughput == pytest.approx(10000, rel=0.1)
    assert meter.rates(now=10.0) == (0.0, 0.0)


# Real sockets

def test_frame_reaches_viewer_with_exact_depth():
    async def scenario(port):
        async with connect(url(port, "view"), max_size=None) as viewer, await open_sensor(port) as sensor:
            await viewer.send(json.dumps({"max_points": 1000}))
            await asyncio.sleep(0.05)
            frame = make_frame(np.full((192, 256), 1.2345, np.float32), frame_id=7)
            assert await send(sensor, frame) == {"type": "ack", "frame_id": 7, "result": "ok"}
            header, arrays = await next_view(viewer)
            assert header["simulated"] is True and header["source"] == "SIMULATOR"
            assert arrays["depth"].shape == (192, 256)
            assert (arrays["depth"] == np.float32(1.2345)).all()
            assert arrays["points"].shape == (1000, 3)
            assert header["total_points"] == 192 * 256
    with running_server() as (port, _):
        asyncio.run(scenario(port))


def test_order_and_invalid_frames_over_the_wire():
    async def scenario(port):
        async with await open_sensor(port) as ws:
            assert (await send(ws, make_frame(frame_id=2, timestamp=2.0)))["result"] == "ok"
            assert (await send(ws, make_frame(frame_id=1, timestamp=1.0)))["result"] == "out_of_order"
            await ws.send(b"garbage")
            assert json.loads(await ws.recv())["type"] == "error"
            await ws.send("text")
            assert json.loads(await ws.recv())["type"] == "error"
            assert (await send(ws, make_frame(frame_id=3, timestamp=2.1)))["result"] == "ok"
            counters = get(port, "status")["counters"]
            assert (counters["invalid"], counters["out_of_order"]) == (2, 1)
            with pytest.raises(ConnectionClosed):
                for _ in range(20):
                    await ws.send(b"garbage")
                    await ws.recv()
            assert ws.close_code == CLOSE_TOO_MANY_ERRORS
    with running_server() as (port, _):
        asyncio.run(scenario(port))


def test_backlogged_sensor_is_told_to_reconnect():
    async def scenario(port):
        async with await open_sensor(port) as ws:
            await send(ws, make_frame(frame_id=1, timestamp=100.0))
            with pytest.raises(ConnectionClosed):
                for i in range(2, 40):  # timestamps crawl while real time passes
                    await asyncio.sleep(0.02)
                    await send(ws, make_frame(frame_id=i, timestamp=100.0 + i * 1e-4))
            assert ws.close_code == CLOSE_LAGGING
    with running_server(max_frame_lag_s=0.1) as (port, _):
        asyncio.run(scenario(port))


def test_timeout_makes_the_state_unknown():
    async def scenario(port):
        async with await open_sensor(port) as ws:
            frame = Simulator("approach", sway=False).frame(1, 1.0)
            await send(ws, frame)
            await eventually(lambda: get(port, "perception")["state"] == "CLEAR")
            await asyncio.sleep(0.4)
            stale = get(port, "perception")
            assert (stale["state"], stale["motion_allowed"]) == ("UNKNOWN", False)
            assert "timeout" in stale["reason"] and stale["sectors"] == []
            assert get(port, "status")["connection"] == "stalled"
        await eventually(lambda: get(port, "status")["connection"] == "waiting")
        assert get(port, "perception")["reason"] == "no sensor data"
    with running_server(sensor_timeout_s=0.3) as (port, _):
        asyncio.run(scenario(port))


def test_real_sensor_takes_over_and_is_never_mixed():
    async def scenario(port):
        real = {"source": Source.IPHONE_LIDAR}
        async with connect(url(port, "view"), max_size=None) as viewer:
            simulated = await open_sensor(port)
            await send(simulated, make_frame())
            assert (await next_view(viewer))[0]["simulated"] is True
            async with await open_sensor(port) as phone:
                await send(phone, make_frame(frame_id=100, **real))
                await asyncio.wait_for(simulated.wait_closed(), 3)
                assert simulated.close_code == CLOSE_REPLACED
                assert (await next_view(viewer, after=99))[0]["simulated"] is False

                async with await open_sensor(port) as second:
                    await second.send(encode_frame(make_frame(frame_id=500)))
                    await asyncio.wait_for(second.wait_closed(), 3)
                    assert second.close_code == CLOSE_REAL_SENSOR_ACTIVE
                assert get(port, "status")["source"] == "IPHONE_LIDAR"

                # One connection may not change its identity either.
                await phone.send(encode_frame(make_frame(frame_id=101, timestamp=2.0)))
                await asyncio.wait_for(phone.wait_closed(), 3)
    with running_server() as (port, _):
        asyncio.run(scenario(port))


def test_reconnecting_phone_replaces_its_dead_connection():
    async def scenario(port):
        real = {"source": Source.IPHONE_LIDAR}
        old = await open_sensor(port)
        await send(old, make_frame(frame_id=50, timestamp=50.0, **real))
        async with await open_sensor(port) as new:
            # Frame numbers may restart on a new connection.
            assert (await send(new, make_frame(frame_id=1, timestamp=1.0, **real)))["result"] == "ok"
            await asyncio.wait_for(old.wait_closed(), 3)
            await asyncio.sleep(0.05)
            assert get(port, "status")["source"] == "IPHONE_LIDAR"
    with running_server() as (port, _):
        asyncio.run(scenario(port))


def test_token_and_origin_checks():
    async def scenario(port):
        ws = await connect(url(port))
        await asyncio.wait_for(ws.wait_closed(), 3)
        assert ws.close_code == CLOSE_UNAUTHORISED
        async with await open_sensor(port, additional_headers={"X-Sensor-Token": "secret"}) as ok:
            assert (await send(ok, make_frame()))["type"] == "ack"
        with pytest.raises(InvalidStatus):
            await connect(url(port, "view"), origin="http://evil.example")
    with running_server(sensor_token="secret") as (port, _):
        asyncio.run(scenario(port))


def test_config_api():
    with running_server() as (port, _):
        address = f"http://127.0.0.1:{port}/api/config"
        assert httpx.post(address, json={"stop_distance_m": 0.7}).json()["stop_distance_m"] == 0.7
        assert httpx.post(address, json={"stop_distance_m": 9}).status_code == 422
        assert httpx.post(address, json={"nonsense": 1}).status_code == 422
        assert httpx.post(address, content=b"{").status_code == 422
        assert httpx.post(address, json={}, headers={"Origin": "http://evil.example"}).status_code == 403
        assert httpx.get(address).json()["stop_distance_m"] == 0.7


def test_dashboard_is_served_without_internet():
    with running_server() as (port, _):
        root = f"http://127.0.0.1:{port}/"
        page = httpx.get(root)
        assert page.status_code == 200 and "https://" not in page.text
        for path in ("js/main.js", "vendor/three/three.module.js", "vendor/three/three.core.js", "vendor/three/OrbitControls.js"):
            reply = httpx.get(root + path)
            assert reply.status_code == 200 and "javascript" in reply.headers["content-type"]


def test_processing_failure_fails_safe(monkeypatch):
    async def scenario(port, app):
        async with await open_sensor(port) as ws:
            monkeypatch.setattr(app.state.hub.engine, "process", lambda frame: 1 / 0)
            await send(ws, make_frame())
            await eventually(lambda: "processing failed" in get(port, "perception")["reason"])
            assert get(port, "perception")["motion_allowed"] is False
            monkeypatch.undo()
            await send(ws, make_frame(frame_id=2, timestamp=1.1))
            await eventually(lambda: get(port, "status")["counters"]["processed"] == 1)
    with running_server() as (port, app):
        asyncio.run(scenario(port, app))


def test_simulator_streams_and_reconnects_after_server_restart():
    port = free_port()

    async def scenario():
        sender = asyncio.create_task(stream(url(port), Simulator("wall"), 20))
        try:
            with running_server(port):
                await eventually(lambda: get(port, "status")["counters"]["processed"] > 5, 6)
                assert get(port, "status")["simulated"] is True
            await asyncio.sleep(0.3)
            # Frames on the new server can only come from a reconnection.
            with running_server(port):
                await eventually(lambda: get(port, "status")["counters"]["processed"] > 5, 8)
                assert get(port, "status")["counters"]["invalid"] == 0
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    asyncio.run(scenario())


def test_replaced_simulator_does_not_fight_back():
    async def scenario(port):
        first = asyncio.create_task(stream(url(port), Simulator("wall"), 10, duration=10))
        await eventually(lambda: get(port, "status")["counters"]["processed"] > 0)
        await stream(url(port), Simulator("wall"), 10, duration=1)
        assert (await asyncio.wait_for(first, 3))["connections"] == 1
    with running_server() as (port, _):
        asyncio.run(scenario(port))


# Connecting the phone

def test_qr_code_opens_the_app_with_this_address(monkeypatch):
    import cv2

    from server import main

    monkeypatch.setattr(main, "lan_addresses", lambda: [("Wi-Fi", "192.168.7.8"), ("Ethernet", "10.0.0.2")])
    with running_server(sensor_token="secret") as (port, _):
        assert get(port, "connect") == {
            "addresses": [f"192.168.7.8:{port}", f"10.0.0.2:{port}"], "needs_token": True,
        }
        png = httpx.get(f"http://127.0.0.1:{port}/api/connect-qr").content
        text = cv2.QRCodeDetector().detectAndDecode(cv2.imdecode(np.frombuffer(png, np.uint8), 0))[0]
        assert text == f"lidarstreamer://connect?address=192.168.7.8:{port}"


def test_settings_reject_other_computers_and_rebound_names(monkeypatch):
    from server import main

    with running_server() as (port, _):
        address = f"http://127.0.0.1:{port}/api/config"
        assert httpx.post(address, json={}).status_code == 200
        evil = {"Host": f"evil.example:{port}", "Origin": f"http://evil.example:{port}"}
        assert httpx.post(address, json={}, headers=evil).status_code == 403
        # A page opened by this computer's network address counts as local.
        monkeypatch.setattr(main, "LOOPBACK", set())
        monkeypatch.setattr(main, "lan_addresses", lambda: [("Wi-Fi", "127.0.0.1")])
        assert httpx.post(address, json={}).status_code == 200
        monkeypatch.setattr(main, "lan_addresses", lambda: [("Wi-Fi", "192.168.7.8")])
        assert httpx.post(address, json={}).status_code == 403


def test_packed_frames_over_the_wire():
    async def scenario(port):
        async with connect(url(port, "view"), max_size=None) as viewer, connect(url(port), compression=None) as ws:
            assert json.loads(await ws.recv())["depth_formats"] == [1, 2]
            await ws.send(encode_frame(make_frame(session_id=9), packed=True))
            assert json.loads(await ws.recv())["result"] == "ok"
            header, arrays = await next_view(viewer)
            assert header["session_id"] == 9 and (arrays["depth"] == 2).all()
    with running_server() as (port, _):
        asyncio.run(scenario(port))


def test_camera_picture_is_shown_on_this_computer_only(monkeypatch):
    from server import main

    picture = b"\xff\xd8\xff" + bytes(50)

    async def scenario(port):
        async with connect(url(port, "view"), max_size=None) as own, connect(url(port), compression=None) as ws:
            assert json.loads(await ws.recv())["camera"] is True
            # From now on, this test's connections look like another computer on the network.
            monkeypatch.setattr(main, "LOOPBACK", set())
            monkeypatch.setattr(main, "lan_addresses", lambda: [("Wi-Fi", "192.168.7.8")])
            async with connect(url(port, "view"), max_size=None) as other:
                await asyncio.wait_for(other.recv(), 3)
                await ws.send(encode_frame(make_frame(camera=picture)))
                assert json.loads(await ws.recv())["result"] == "ok"
                _, arrays = await next_view(own)
                assert arrays["camera"].tobytes() == picture
                _, arrays = await next_view(other)
                assert "camera" not in arrays and (arrays["depth"] == 2).all()
    with running_server() as (port, _):
        asyncio.run(scenario(port))


def test_recordings_leave_out_the_camera_picture(tmp_path):
    from server.recording import Recording

    frame = make_frame(session_id=4)

    async def scenario(port):
        async with connect(url(port), compression=None) as ws:
            await ws.recv()
            await send(ws, frame)
            assert httpx.post(f"http://127.0.0.1:{port}/api/recording/start").status_code == 200
            frame.frame_id, frame.timestamp, frame.camera = 2, 1.1, b"\xff\xd8\xff" + bytes(50)
            assert (await send(ws, frame))["result"] == "ok"
            assert httpx.post(f"http://127.0.0.1:{port}/api/recording/stop").status_code == 200
    with running_server(recordings=tmp_path) as (port, _):
        asyncio.run(scenario(port))
    frame.camera = None
    assert Recording(next(tmp_path.glob("*.ldrec"))).message(0) == encode_frame(frame)
