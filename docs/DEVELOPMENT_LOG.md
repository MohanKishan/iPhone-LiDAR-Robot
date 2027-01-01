# Development log

## 2027-01-01

**Environment found:** Windows 11, Core Ultra 9 275HX, 32 GB, RTX 5070 Laptop. Python 3.14, Git and Node are installed. GitHub CLI, WSL, Docker and Swift are not. Wi-Fi uses the Public firewall profile.

**Done and tested on Windows, with simulated data only**
- LDR1 protocol, perception engine, server, simulator and dashboard.
- Automated tests, several of which run over real WebSocket connections.
- Dashboard checked in a browser: landscape, portrait and loss of depth.

- Recording and replay, tested with synthetic frames only.

**First live run on a real iPhone (1 January 2027):** the app, installed with a free Apple account, streamed real LiDAR over the phone's hotspot. Distances have not been compared with a tape measure.
- 18 to 20 frames per second at about 39 Mbit/s. Typical gap between frames 48 ms, 99th percentile 121 ms, largest 138 ms in 20 s; one gap of 0.6 s in a later 10 s recording.
- About 11 % of frames were skipped by the phone because two were still unacknowledged.
- ARKit fills every pixel, but 25 % had low confidence, and 17 % of pixels changed between trusted and untrusted in each frame while the phone moved. Blanking them made the picture flicker. The dashboard now shows them dimmed and fades the brightness; in a replay of the recording, pixels with a sharp colour change fell from 16.1 % to 1.0 % per update. Perception still ignores them.

**App 0.2 (built by CI, not yet run on a phone):** packed depth, four frames in flight instead of two, 30 FPS by default, and connecting by QR code.
- Packing 15 real frames from the first recording: 246 KB to 34 KB on average, largest error 0.25 mm, 0.7 ms to unpack.
- Dashboard checked with the real recording replayed at 37 FPS: median screen refresh 6 ms, 99th percentile 12 ms, with a room map of 49,000 points.

**Colours:** fixed colours from 0.2 to 5 m are the default again, because the user preferred them to the automatic range. **Auto colours** is still available as an option.

**Not started:** ROS 2 (postponed), accuracy check of real distances.

**Performance**, from `scripts/benchmark.py` with simulated 256 × 192 frames on this laptop. Latency is from sending a frame to receiving its result on the same computer, without Wi-Fi, phone or drawing:

| Frames per second | Shown | Latency, median / p95 | Processing, median | Server CPU, share of one core |
|---:|---:|---|---:|---:|
| 10 | 10 | 24 / 28 ms | 16 ms | 24 % |
| 30 | 30 | 23 / 26 ms | 16 ms | 95 % |
| 60 | 60 | 17 / 33 ms | 11 ms | 163 % |

The server used 87 to 96 MB of memory.

**Decisions**
- Open3D is not used. NumPy and OpenCV cover the present needs with a much smaller installation.
- The phone sends raw sensor orientation and unscaled intrinsics. Rotation and scaling run on the server, where they can be tested.
- Acknowledgements limit frames in flight, because a finished `send` on the phone only means that the data reached a local buffer.
- Lateness is measured against the fastest delivery on the connection, because the two clocks are not synchronised.
- The state is UNKNOWN if even one forward sector lacks trusted depth. Long corridors beyond the sensor's range therefore read UNKNOWN, on purpose.
- Three.js 0.188.0 is stored in the repository, so the dashboard works without internet.
