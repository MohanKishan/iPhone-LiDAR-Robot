# LDR1 sensor protocol

One WebSocket **binary** message is one complete frame: a 144-byte header, the depth map, the confidence map, then an optional camera picture. All numbers are little-endian. There is no padding between fields beyond what is listed.

Endpoint: `ws://<laptop>:8000/ws/sensor`. If the server has a `sensor_token`, send it in the `X-Sensor-Token` header.

| Offset | Type | Field |
|---:|---|---|
| 0 | 4 bytes | Magic, `LDR1` |
| 4 | u16 | Version, 1 |
| 6 | u16 | Header size, 144 |
| 8 | u8 | Source: 1 iPhone LiDAR, 2 simulator |
| 9 | u8 | Depth format: 1 = Float32 metres, 2 = packed |
| 10 | u8 | Confidence format: 0 none, 1 = UInt8 (0 low, 1 medium, 2 high) |
| 11 | u8 | Flags: bit 0 = depth smoothed over time by the sensor, bit 1 = replay of a recording |
| 12 | u16 | Width |
| 14 | u16 | Height |
| 16 | u64 | Frame ID |
| 24 | f64 | Sensor time in seconds, from a clock that never goes back |
| 32 | f64 | Unix time at sending (information only) |
| 40 | 4 × f32 | fx, fy, cx, cy at the reference resolution |
| 56 | u16 | Reference width |
| 58 | u16 | Reference height |
| 60 | u8 | Tracking: 0 not available, 1 limited, 2 normal |
| 61 | 3 bytes | Reserved, 0 |
| 64 | 16 × f32 | Camera-to-world matrix, column-major, ARKit axes |
| 128 | u32 | Depth payload bytes = width × height × 4. Packed: size of the whole compressed payload |
| 132 | u32 | Confidence payload bytes = width × height, or 0. Packed: always 0 |
| 136 | u32 | Session ID, chosen when streaming starts |
| 140 | u32 | Camera picture bytes, or 0 |
| 144 | | Depth rows from the top, then confidence rows, then the camera picture |

A 256 × 192 frame is 245,904 bytes, which is 19.7 Mbit/s at 10 FPS.

**Packed format (2).** The payload is one raw deflate stream (RFC 1951) of three byte planes: low bytes, high bytes, then confidence if the confidence format is 1. The 16-bit values are made like this:

1. Depth in steps of 0.5 mm, rounded to the nearest. 0 means "no reading"; 65535 means 32.77 m or more.
2. Each pixel minus its left neighbour, modulo 2^16. The first pixel of a row is kept as it is.
3. Zigzag: `(d << 1) ^ (d >> 15)` with an arithmetic shift, so small differences of either sign become small numbers.

Rounding changes depth by at most 0.25 mm. Real iPhone frames shrink from 246 KB to about 34 KB. A sensor may use this format only if the server lists it in `hello`.

**Camera picture.** An optional JPEG of up to 1 MB, taken at the same moment and covering the same view as the depth map, in the same orientation. The app sends 640 × 480. It is for display only: perception never reads it. A sensor may send it only if `hello` contains `"camera": true`, because older servers reject it.

**Depth** is the distance along the camera's viewing axis, not along the ray. NaN, infinity, zero and negative values all mean "no reading".

**Images are sent in the sensor's own landscape orientation.** The sender does not rotate or scale anything. The server scales the intrinsics and turns the image upright, so that this logic exists once and is tested on Windows.

## Conversation

1. The server sends `{"type":"hello","protocol":1,"depth_formats":[1,2],"camera":true}`.
2. The sensor sends frames. The server answers each with `{"type":"ack","frame_id":N,"result":"ok"|"out_of_order"|"late"}`, or with `{"type":"error","message":"..."}` for a malformed message.
3. The sensor keeps only a few unacknowledged frames (the app: two, or four if packed) and drops new ones while it waits. Dropped frames still use up a frame ID.

Frame ID and sensor time must increase within a connection. Both may restart on a new one.

| Close code | Meaning | Sensor should |
|---:|---|---|
| 4001 | Another sensor took over | stop |
| 4002 | Token rejected | stop |
| 4003 | A live iPhone is connected and this sensor is not live, or the source changed | retry later |
| 4004 | Ten malformed messages in a row | reconnect |
| 4008 | Frames arrive too late | reconnect, which drops the backlog |

## Recordings

An `.ldrec` file is `LDRREC1\n` and an f64 Unix start time, then for each frame: f64 seconds since the first frame, u32 length, and the LDR1 message as received. A replay sets flag bit 1 and replaces the frame ID, sensor time and session ID. Camera pictures are removed before recording. Every other byte stays the same, including the source, so a recorded simulation is still marked as simulated.

## Adding a sensor

Give it a new `Source` value in `server/protocol.py` and send the same layout. It needs metric depth, pinhole intrinsics and, if possible, a gravity-aligned pose. A sensor that is not a depth image needs a new magic value.

Compressors may produce different bytes for the same packed frame, so CI decodes a frame packed by Swift with Python and compares the values.

`docs/golden_frame.bin` is a reference frame that the Python and Swift encoders must both reproduce byte for byte.

## LDV1, server to viewers

`ws://<laptop>:8000/ws/view` sends JSON status text four times a second, and a binary message per processed frame: `LDV1`, u32 JSON length, JSON, then arrays. The JSON's `sections` gives each array's type, shape and offset, counted from the end of the JSON. Arrays: `depth` (Float32, 0 where invalid), `state` (why a pixel was rejected), `uncertain` (Float32 depth of low-confidence pixels, 0 elsewhere; for display only, perception never uses it), `points` (level frame), `classes` and `camera` (the JPEG, not rotated; only for browsers on the server computer). A viewer may send `{"max_points": 20000}`.
