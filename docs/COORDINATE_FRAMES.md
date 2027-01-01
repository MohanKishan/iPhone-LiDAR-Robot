# Coordinate frames

Units are metres. All frames are right-handed.

| Frame | x | y | z | Used for |
|---|---|---|---|---|
| ARKit camera | right | up | backward, towards the viewer | pose sent by the phone |
| ARKit world (`.gravity`) | right at start | up, against gravity | backward at start | pose sent by the phone |
| Optical | right in the image | down in the image | forward | reconstruction |
| Level | forward | left | up, against gravity | obstacles, free space, 3D view |

"Right" and "up" for the ARKit camera refer to the sensor's landscape image, and do not change when the phone is turned.

**Reconstruction**, for pixel (u, v) with depth Z: `X = (u - cx) Z / fx`, `Y = (v - cy) Z / fy`. Pixel centres are whole numbers, so scaling an image by s gives `cx' = (cx + 0.5) s - 0.5`.

**Optical to ARKit camera**: `diag(1, -1, -1)`.

**Upright image**: the server turns the image in quarter turns until gravity points down, and turns the intrinsics and pose with it. For one clockwise turn of a W × H image: `fx' = fy`, `fy' = fx`, `cx' = H - 1 - cy`, `cy' = cx`. Near 45° it keeps the current orientation, and it also does so when the camera looks almost straight up or down. Set `image_rotation` to fix it for a mounted phone.

**Level frame**: its origin is the lens. z is opposite to gravity and x is the viewing direction made horizontal. Obstacle bearing is positive to the left. Without tracking, the server assumes that the phone is held level and reports `gravity_known: false`.

**Later, for ROS 2** (REP 103, z up), from the ARKit world: `x = -z`, `y = -x`, `z = y`.
