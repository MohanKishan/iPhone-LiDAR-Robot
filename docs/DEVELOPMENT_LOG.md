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

**Sharper room map**, measured on the first real recording (149 frames, 10 s):
- One frame is smooth to about 1 mm, but frames half a second apart disagreed by 11 mm (median). ARKit's pose was typically 1.7 degrees off against the depth while the phone moved. Aligning two frames with point-to-plane ICP reduced this to 4.4 mm.
- The map now uses all depth pixels instead of 20,000 points, 5 mm cells instead of 20 mm, averaging, alignment to the map, and no frames above 60 degrees per second.
- Points after 10 s: 43,000 before, 283,000 now. Local thickness of surfaces: 8.8 mm before, 4.9 mm now (median).
- It runs in a worker. Median screen refresh stayed at 6 ms, 99th percentile 6.2 ms, with single pauses up to 115 ms.

**App 0.3 (not yet run on a phone):** sends `sceneDepth` instead of `smoothedSceneDepth`, which ARKit averages over time. A switch in the app brings the steadier picture back.

**App 0.4 (not yet run on a phone):** sends a 640 × 480 camera picture with each depth frame, and the dashboard uses it to sharpen the live picture.
- Checked only with simulated depth and a drawn camera picture, against the exact simulated distance (three noisy frames, calculated with a Python copy of the shader's method). Typical surface error: 9.2 mm with plain pixels, 3.1 mm sharpened. Pixels wrong by more than 5 cm near edges: 12.2 % and 2.6 %. Real camera pictures have shadows, texture and blur, so expect less.
- Dashboard with simulated frames at 10 per second: median screen refresh 6 ms, 99th percentile 12 ms.
- Room map with 2 mm cells on the first real recording: 455,000 points instead of 283,000, local thickness 3.8 mm instead of 4.9 mm (median).

**Waste mode (not yet tried on the real machine):** compares each frame with the learned empty basket.
- Tested only with simulated boxes of 25 to 60 mm in a 12 cm basket, seen from 0.4 m, with noise and blurred depth edges. Errors: up to 7 mm in length and width, 1 mm in height. Without blurred edges: up to 3 mm and 4 mm.
- Takes about 20 ms per frame with a camera picture, 2 ms without.
- The simulated basket is square and matt. Real baskets, shiny items and real LiDAR blur will be harder; sizes still have to be compared with a ruler.

**Close-up view:** a real screw box at 0.13 m looked flat, because the fixed colours cover 0.2 to 5 m and the phone was too close. Checked with a real iPhone recording (0.5 to 1.4 m) and with the simulated basket at 0.4 and 0.17 m. The screw box itself has not been seen again yet. The shading takes about 2 ms per frame.

**Height colours:** a tilted table and the drop behind its edge used up the colours, so a real bowl still looked flat. Close objects are now coloured by height above the surface found under them. Checked with the simulated basket (walls 73 mm by the legend) and, for the distance colours, with a real recording. Finding the surface and averaging take about 2 ms per frame.

**Checked on a real table** (iPhone recording `2027-01-02_002136`, 621 frames, hand-held, two small bowls): the table was found in every frame. Averaging now follows the phone's motion and ran in 620 frames instead of 295. The table level moved by 0.13 mm between frames (median) instead of 0.8 mm. A bowl shows its rim and hollow, clearest at about 20 cm. Heights were not compared with a ruler.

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
