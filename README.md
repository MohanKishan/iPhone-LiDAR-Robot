# iPhone LiDAR Robot

Turns an iPhone with LiDAR into a wireless depth sensor. The phone streams ARKit depth over Wi-Fi to a Windows laptop, which builds a 3D point cloud, measures distances, finds obstacles and shows everything live in a browser.

**Status:** the Windows side works and is tested with simulated data. The iPhone app is written but has not been compiled or run on a phone. ROS 2 is planned.

## Start

Once:

```powershell
.\scripts\setup.ps1
```

With simulated depth:

```powershell
.\scripts\start_all.ps1 -Simulate
```

With the iPhone, after [building the app](docs/IOS_BUILD.md) and running `scripts\allow_iphone.ps1` once as administrator:

```powershell
.\scripts\start_all.ps1
```

The dashboard is at http://localhost:8000. If Windows refuses to run scripts, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

| Script | Does |
|---|---|
| `start_server.ps1` | Runs the server in the current window |
| `start_dashboard.ps1` | Opens the dashboard |
| `start_simulator.ps1 -Scene approach -Portrait` | Streams a simulated scene: room, wall, approach, corridor or blackout |
| `run_tests.ps1` | Runs the tests |
| `benchmark.py` | Measures speed and latency |

## How it fits together

```
iPhone (ARKit) --LDR1 over Wi-Fi--> server/main.py --> engine.py --> /ws/view --> dashboard
simulator ------same protocol-----^                         |
                                                            +--> /api/perception --> robot
```

| Folder | Contains |
|---|---|
| `server/` | `engine.py` is the perception pipeline and needs no browser. `hub.py` handles connections and timeouts |
| `dashboard/` | Plain HTML, CSS and JavaScript with Three.js, served by the server |
| `simulator/` | Synthetic scenes, always labelled as simulation |
| `ios/` | The app, and the message encoder as a separate tested package |
| `docs/` | [Protocol](docs/PROTOCOL.md), [coordinate frames](docs/COORDINATE_FRAMES.md), [iPhone build](docs/IOS_BUILD.md), [log](docs/DEVELOPMENT_LOG.md) |

A simulator can never replace a connected iPhone, and an iPhone always replaces a simulator.

## Settings

The dashboard changes detection settings until the server restarts. To keep them, copy `config/config.example.json` to `config/local.json` and edit it.

**On a robot, set `camera_height_m`** to the height of the lens above the floor. Without it, a table that fills the view can be taken for the floor.

## Safety

`GET /api/perception` returns `state` and `motion_allowed`:

| State | Meaning | Motion allowed |
|---|---|---|
| CLEAR | Every forward sector was measured, with nothing near | yes |
| CAUTION | Obstacle within the warning distance | yes, slowly |
| STOP | Obstacle within the stop distance | no |
| UNKNOWN | Depth missing, untrusted or too old | no |

- A robot must also stop by itself when it gets no answer.
- LiDAR misses glass, mirrors, very dark surfaces, thin objects, and anything outside the camera's view.
- The iPhone must not be the only protection against collisions. Use bumpers, an emergency stop or a second sensor as well.

## Privacy

Anyone on the same network can open the dashboard and see the depth data. Only this computer can change settings. Set `sensor_token` in `config/local.json` to control which devices may send data. Traffic is not encrypted, so use a network you trust.
