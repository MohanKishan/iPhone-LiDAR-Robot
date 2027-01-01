import asyncio

import httpx
import numpy as np
import pytest
from websockets.asyncio.client import connect

from replay.run import Replay
from server.protocol import HEADER_SIZE, Source, Tracking, as_replay, decode_frame, encode_frame
from server.recording import Recorder, Recording, RecordingError
from server.sensor_client import stream
from simulator.scene import Simulator

from .helpers import make_frame, running_server
from .test_server import eventually, get, next_view, open_sensor, send, url


def record(folder, frames, gap=0.02):
    recorder = Recorder(folder, "test")
    messages = [encode_frame(f) for f in frames]
    for i, data in enumerate(messages):
        recorder.add(data, 50.0 + i * gap)
    recorder.close()
    assert recorder.error is None and recorder.frames == len(frames)
    return recorder.path, messages


def post(port, action):
    return httpx.post(f"http://127.0.0.1:{port}/api/recording/{action}")


def test_file_round_trip_is_byte_exact(tmp_path):
    sim = Simulator("room")
    path, messages = record(tmp_path, [sim.frame(i + 1, i * 0.1) for i in range(5)], gap=0.1)
    recording = Recording(path)
    assert [recording.message(i) for i in range(5)] == messages
    assert recording.offset(4) == pytest.approx(0.4)
    assert not recording.truncated
    recording.close()


def test_replay_changes_only_its_own_header_fields():
    rng = np.random.default_rng(0)
    depth = rng.uniform(0, 5, (192, 256)).astype(np.float32)
    depth[3, 3] = np.nan
    original = encode_frame(make_frame(
        depth, source=Source.IPHONE_LIDAR, tracking=Tracking.LIMITED, flags=1, session_id=5, sent_unix=1.7e9))
    data = as_replay(original, 99, 7.5, 1234)
    assert data[HEADER_SIZE:] == original[HEADER_SIZE:]
    changed = {i for i in range(HEADER_SIZE) if data[i] != original[i]}
    assert changed <= {11, *range(16, 32), *range(136, 140)}
    frame = decode_frame(data)
    assert frame.replay and not frame.live and frame.flags == 3
    assert (frame.frame_id, frame.timestamp, frame.session_id) == (99, 7.5, 1234)
    assert frame.source == Source.IPHONE_LIDAR
    assert decode_frame(original).live


def test_cut_off_and_damaged_files(tmp_path):
    path, _ = record(tmp_path, [make_frame(frame_id=i + 1) for i in range(3)])
    whole = path.read_bytes()
    path.write_bytes(whole[:-1000])
    recording = Recording(path)
    assert recording.truncated and len(recording) == 2
    recording.close()
    for bad in (b"", b"not a recording at all", whole[:16], whole[:24] + b"\xff" * 4 + whole[28:]):
        path.write_bytes(bad)
        with pytest.raises(RecordingError):
            Recording(path)


def test_empty_recording_leaves_no_file(tmp_path):
    Recorder(tmp_path, "x").close()
    assert list(tmp_path.iterdir()) == []


def test_speed_loop_and_long_gaps(tmp_path):
    path, _ = record(tmp_path, [make_frame(frame_id=i + 1) for i in range(3)], gap=1.0)
    recording = Recording(path)
    once = Replay(recording, speed=2)
    assert [once.advance() for _ in range(3)] == [pytest.approx(0.5), pytest.approx(0.5), None]
    looped = Replay(recording, loop=True)
    for _ in range(3):
        assert looped.advance() is not None
    assert looped.message(1, 0.0)[HEADER_SIZE:] == recording.message(0)[HEADER_SIZE:]
    recording.close()
    path, _ = record(tmp_path, [make_frame(frame_id=i + 1) for i in range(2)], gap=60.0)
    recording = Recording(path)
    assert Replay(recording).advance() == 2.0
    recording.close()


def test_record_then_replay_through_the_server(tmp_path):
    """Synthetic frames stand in for the phone; no real LiDAR is involved."""
    rng = np.random.default_rng(3)
    depths = [rng.uniform(1, 3, (192, 256)).astype(np.float32) for _ in range(4)]

    async def scenario(port):
        assert post(port, "start").status_code == 409  # no sensor yet
        async with await open_sensor(port) as phone:
            await send(phone, make_frame(frame_id=1, source=Source.IPHONE_LIDAR))
            assert post(port, "start").status_code == 200
            assert post(port, "start").status_code == 409
            for i, depth in enumerate(depths):
                await send(phone, make_frame(depth, i + 2, 2.0 + i, source=Source.IPHONE_LIDAR))
            assert get(port, "status")["mode"] == "LIVE"
            done = post(port, "stop").json()
        assert done["frames"] == 4 and "iphone" in done["file"]
        assert post(port, "stop").status_code == 409
        recording = Recording(tmp_path / done["file"])
        for i, depth in enumerate(depths):
            assert decode_frame(recording.message(i)).depth.tobytes() == depth.tobytes()

        await eventually(lambda: get(port, "status")["connection"] == "waiting")
        async with connect(url(port, "view"), max_size=None) as viewer:
            player = asyncio.create_task(stream(url(port), Replay(recording, loop=True)))
            header, arrays = await next_view(viewer)
            assert header["replay"] is True and header["source"] == "IPHONE_LIDAR"
            assert header["detection"]["motion_allowed"] is False
            assert (arrays["depth"] > 0).any()
            status = get(port, "status")
            assert status["mode"] == "REPLAY"
            assert status["safety"]["state"] == "UNKNOWN" and not status["safety"]["motion_allowed"]
            robot = get(port, "perception")
            assert robot["live"] is False and robot["motion_allowed"] is False
            assert (robot["state"], robot["sectors"]) == ("UNKNOWN", [])
            assert post(port, "start").status_code == 409  # no recording of a replay

            # A live phone takes over, and the replay does not come back.
            async with await open_sensor(port) as phone:
                await send(phone, make_frame(source=Source.IPHONE_LIDAR))
                assert get(port, "status")["mode"] == "LIVE"
                assert (await asyncio.wait_for(player, 3))["connections"] == 1
                async with await open_sensor(port) as late:
                    await late.send(as_replay(recording.message(0), 1, 1.0, 1))
                    await asyncio.wait_for(late.wait_closed(), 3)
                assert get(port, "status")["mode"] == "LIVE"
        recording.close()

    with running_server(recordings=tmp_path, sensor_timeout_s=5) as (port, _):
        asyncio.run(scenario(port))


def test_simulated_recording_stays_simulated(tmp_path):
    async def scenario(port):
        async with await open_sensor(port) as ws:
            await send(ws, make_frame(frame_id=1))
            name = post(port, "start").json()["file"]
            await send(ws, make_frame(frame_id=2, timestamp=2.0))
            assert post(port, "stop").json()["frames"] == 1
            assert "simulation" in name
            recording = Recording(tmp_path / name)
            # Becoming a replay halfway through a connection is refused.
            await ws.send(as_replay(recording.message(0), 9, 9.0, 1))
            await asyncio.wait_for(ws.wait_closed(), 3)
        await eventually(lambda: get(port, "status")["connection"] == "waiting")
        player = asyncio.create_task(stream(url(port), Replay(recording, loop=True)))
        await eventually(lambda: get(port, "status")["mode"] == "REPLAY")
        assert get(port, "status")["simulated"] is True
        async with await open_sensor(port) as sim:
            await send(sim, make_frame())
            await asyncio.wait_for(player, 3)
        recording.close()
    with running_server(recordings=tmp_path) as (port, _):
        asyncio.run(scenario(port))


def test_recording_survives_reconnection_but_not_another_source(tmp_path):
    async def scenario(port):
        real = {"source": Source.IPHONE_LIDAR}
        async with await open_sensor(port) as phone:
            await send(phone, make_frame(**real))
            post(port, "start")
            await send(phone, make_frame(frame_id=2, timestamp=2.0, **real))
        async with await open_sensor(port) as sim:
            await send(sim, make_frame())
        async with await open_sensor(port) as phone:
            await send(phone, make_frame(frame_id=1, timestamp=1.0, **real))
        done = post(port, "stop").json()
        assert done["frames"] == 2
        recording = Recording(tmp_path / done["file"])
        assert {decode_frame(recording.message(i)).source for i in range(2)} == {Source.IPHONE_LIDAR}
        recording.close()
    with running_server(recordings=tmp_path) as (port, _):
        asyncio.run(scenario(port))
