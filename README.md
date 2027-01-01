# iPhone LiDAR Robot

Turns an iPhone with LiDAR into a wireless depth sensor. The phone streams ARKit depth over Wi-Fi to a Windows laptop, which builds a 3D point cloud, measures distances, finds obstacles and shows everything live in a browser.

**Status:** the Windows side works, and the app has streamed real LiDAR from an iPhone. The accuracy of the distances has not been checked with a tape measure yet. ROS 2 is planned.

## Install

### What you need

- A computer with Windows 10 or 11
- An iPhone with LiDAR (a Pro model from iPhone 12 Pro on) and iOS 17 or newer. You can try everything except live depth without one
- A USB cable and a free Apple Account, to put the app on the iPhone
- A Wi-Fi network for both devices, or the iPhone's own hotspot

No Mac and no paid Apple membership are needed.

### 1. Set up the computer

Open PowerShell and install [Python](https://www.python.org/downloads/) 3.11 or newer and [Git](https://git-scm.com/downloads), if you do not have them:

```powershell
winget install Python.Python.3.13 Git.Git
```

Close PowerShell and open it again, so that it finds them. Then download the project and set it up:

```powershell
git clone https://github.com/MohanKishan/iPhone-LiDAR-Robot.git
```
```powershell
cd iPhone-LiDAR-Robot
```
```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```
```powershell
.\scripts\setup.ps1
```

`Set-ExecutionPolicy` lets Windows run the project's scripts. `setup.ps1` puts the Python packages in a `.venv` folder inside the project and changes nothing else. If you downloaded the ZIP instead of using Git, first run `Get-ChildItem -Recurse *.ps1 | Unblock-File` in the project folder.

### 2. Try it without an iPhone

```powershell
.\scripts\start_all.ps1 -Simulate
```

The dashboard opens at http://localhost:8000 and shows a simulated room, labelled **SIMULATION**. Close the simulator's window to stop it. To stop the server, close its window too.

### 3. Put the app on the iPhone

1. Sign in to GitHub, open [the builds](https://github.com/MohanKishan/iPhone-LiDAR-Robot/actions/workflows/ci.yml), choose the newest one with a green tick, and download **LiDARStreamer-unsigned** under Artifacts. Unzip it to get `LiDARStreamer.ipa`. GitHub deletes builds after 90 days; if none is left, fork this repository and run the **CI** workflow in your copy.
2. Install [Sideloadly](https://sideloadly.io/) and the versions of iTunes and iCloud that its site links to, not the ones from the Microsoft Store.
3. Connect the iPhone by USB, unlock it and tap **Trust**.
4. Drag `LiDARStreamer.ipa` into Sideloadly, enter your Apple Account and press **Start**. Sideloadly is a third-party tool that signs the app with your account. You can use a separate Apple Account for it.
5. On the iPhone, open **Settings > General > VPN & Device Management**, tap your account and trust it.
6. Turn on **Settings > Privacy & Security > Developer Mode** and restart when asked. If the switch is missing, look again after step 4.

With a free account the app stops opening after 7 days. Repeat step 4 to renew it; your settings stay. [Other ways to install the app](docs/IOS_BUILD.md) need a paid Apple membership.

### 4. Stream live depth

1. Let the iPhone reach the computer. Do this once, and accept the administrator prompt:

   ```powershell
   Start-Process powershell -Verb RunAs -ArgumentList "-NoExit -ExecutionPolicy Bypass -File `"$PWD\scripts\allow_iphone.ps1`""
   ```

2. Connect both devices to the same Wi-Fi, or the computer to the iPhone's hotspot.
3. Start the server and the dashboard:

   ```powershell
   .\scripts\start_all.ps1
   ```

4. Press **Connect iPhone** in the dashboard and scan the code with the iPhone's Camera app, or type the address shown there into the app.
5. Tap **Start streaming** and allow Camera and Local Network.

The label at the top changes to **LIVE – iPhone LiDAR**.

### If it does not connect

| Problem | Try |
|---|---|
| The app keeps reconnecting | Use the iPhone's hotspot instead of the Wi-Fi. Many guest, school and office networks keep devices apart |
| It worked before, but not today | The computer's address changes with the network. Press **Connect iPhone** for the current one |
| No Local Network question appeared | On the iPhone: Settings > Privacy & Security > Local Network, and turn on LiDAR Streamer |
| "The laptop is not answering" | Run step 4.1, and turn off any VPN on both devices |
| The app no longer opens | The 7 days are over. Install it again with Sideloadly |
| Windows refuses to run scripts | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| "Could not create the Python environment" | Install Python with the command in step 1, then open a new PowerShell window |

### Update

```powershell
git pull
```
```powershell
.\scripts\setup.ps1
```

Then restart the server, and refresh the dashboard with Ctrl+F5.

## Scripts

| Script | Does |
|---|---|
| `start_server.ps1` | Runs the server in the current window |
| `start_dashboard.ps1` | Opens the dashboard |
| `start_simulator.ps1 -Scene approach -Portrait` | Streams a simulated scene: room, wall, approach, corridor or blackout |
| `start_replay.ps1 -Loop -Speed 0.5` | Replays the newest recording, or `-File` |
| `run_tests.ps1` | Runs the tests. The dashboard has its own: `node --test dashboard/tests/*.test.js` |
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
| `replay/` | Plays recorded sessions through the same protocol |
| `ios/` | The app, and the message encoder as a separate tested package |
| `docs/` | [Protocol](docs/PROTOCOL.md), [coordinate frames](docs/COORDINATE_FRAMES.md), [iPhone build](docs/IOS_BUILD.md), [log](docs/DEVELOPMENT_LOG.md) |

The dashboard always shows where its data comes from: **LIVE**, **SIMULATION** or **REPLAY**. A live iPhone replaces the other two, and they can never replace it.

## Record and replay

Press **Record** in the dashboard while the iPhone streams, and **Stop recording** when done. The server writes every frame exactly as received to `recordings/`, about 60 MB per minute at 30 FPS. Then stop the iPhone stream and run `scripts\start_replay.ps1`.

A replay gives the same depth map, point cloud, distances and obstacles, but it is never treated as live: `/api/perception` reports UNKNOWN with `motion_allowed: false`. Recordings show the inside of real rooms, so Git ignores them.

## Camera and sharpened depth

With app 0.4 or later, a small normal camera view sits on the depth picture. Untick **Camera** to hide it, or turn off **Send camera picture** in the app to stop sending it.

The LiDAR gives 256 × 192 depth pixels per frame; Apple offers no more. **Sharpen** uses the camera picture to draw edges between those pixels, in the depth picture and in the live point cloud. The extra pixels are estimates for viewing. Distances, obstacle detection, the room map and recordings use only measured depth. Untick **Sharpen** to see exactly what was measured.

## Room map

Choose **Room map** above the point cloud and move the phone slowly, 0.3 to 2 m from the surfaces. Pass over each part more than once: the detail builds up. The map uses every trusted depth pixel, in cells of 5 mm. For big rooms, choose a larger cell under **Detail**; this starts a new map.

For a close object, choose **Close-up, 2 mm**, hold the phone 0.25 to 0.5 m away and move slowly around it. Nearer than 0.2 m, few readings are reliable.

Each frame is first aligned with the map, because ARKit's position is slightly off while the phone moves. Frames taken while it turns fast are left out, and the page then shows "move slower". Points that the sensor later looks straight through are removed, so people who walk past disappear once the surface behind them is measured.

**Save map** writes a `.ply` file in metres with z up and surface normals, for CloudCompare, MeshLab or Blender. The position still drifts a little over long walks, so this is a picture of the room and not a surveyed map. Robots must not navigate by it.

The phone measures 256 × 192 depth pixels per frame. Objects thinner than about 1 cm, and fine edges, stay soft at any setting.

## Close objects

When nearly everything in view is closer than about 1.5 m, the dashboard spreads the colours over just those distances, shades the surfaces, and moves the 3D view up to the object. Closer than about 0.8 m it looks for the table or floor under the objects and colours by height above it, in millimetres; point at a spot to read its height. Several frames are averaged, also while the phone moves slowly; a tripod gives the cleanest shape. **Picture: Depth + camera** and **Colour: Camera** add the camera's detail.

Shading and camera detail are for the eye only: they do not add measured depth. Move **Near** or **Far** to set the colours yourself, and press **Reset view** after turning the 3D view. Keep the phone 20 to 30 cm from small objects, with some of the table in view. The page warns when it is nearer than about 15 cm.

## Waste mode

For a sorting machine with a sensing basket. The phone stands still and looks into the basket; the page outlines each item, measures it, and draws its path while it falls.

1. Put the phone on a tripod, 25 to 50 cm from the basket floor, looking down into the basket. It must see the floor, not only the wall. Use steady light.
2. Open the dashboard and press **Start waste mode**. With the basket empty, drag a rectangle around the inside of the basket in the depth picture.
3. Wait about a second while it learns the empty basket. Then drop in an item.

Press **Set empty basket** again after moving the phone, the basket or a lamp. **Picture: Camera** shows the outline on the normal camera picture (app 0.4).

- Length and width are measured along the basket floor, height above it. Only the visible side is measured.
- Clear or shiny items may return no depth. The camera then gives an approximate length and width, marked "about", and no height.
- It follows one item at a time. A fast fall gives only a few positions, so the path and speed are approximate.
- It finds and measures items. It does not recognise materials.

`GET /api/waste` returns the newest result, for example for the machine's controller. Check `live` first: it is false for simulated or old data. Try it without a phone: `python -m simulator.run --scene basket --fps 20`.

## Settings

The dashboard changes detection settings until the server restarts. To keep them, copy `config/config.example.json` to `config/local.json` and edit it.

**On a robot, set `camera_height_m`** to the height of the lens above the floor. Without it, a table that fills the view can be taken for the floor.

## Safety

`GET /api/perception` returns `live`, `state` and `motion_allowed`. A robot must check `live` too, because simulated data can report CLEAR:

| State | Meaning | Motion allowed |
|---|---|---|
| CLEAR | Every forward sector was measured, with nothing near | yes |
| CAUTION | Obstacle within the warning distance | yes, slowly |
| STOP | Obstacle within the stop distance | no |
| UNKNOWN | Depth missing, untrusted, too old or replayed | no |

- A robot must also stop by itself when it gets no answer.
- LiDAR misses glass, mirrors, very dark surfaces, thin objects, and anything outside the camera's view.
- The iPhone must not be the only protection against collisions. Use bumpers, an emergency stop or a second sensor as well.

## Privacy

Anyone on the same network can open the dashboard and see the depth data. The camera picture is shown only in a browser on this computer, and is never recorded. Only this computer can change settings. Set `sensor_token` in `config/local.json` to control which devices may send data. Traffic is not encrypted, so use a network you trust.
