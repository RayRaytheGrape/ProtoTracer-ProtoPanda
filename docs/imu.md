# IMU (head motion) and compass

Code: [`src/Peripherals/HeadMotion.h`](../src/Peripherals/HeadMotion.h), on branch `claude/project-thread-d5v5hq` and every PR from #2 on. The MPU9250 compass is on PR #7 (see [Compass](#compass-mpu9250-pr-7)).

## Supported sensors
| Sensor | What works |
|---|---|
| **MPU6050** (GY-521 board) | Accelerometer and gyro: face reactions, heading for the radar (gyro only, drifts slowly) |
| **MPU9250** | Everything above, plus a real compass heading from its AK8963 magnetometer (PR #7). Without PR #7 it works like an MPU6050 |

Clones that answer with a different `WHO_AM_I` value (0x70, 0x72, 0x98 and so on) also work. The serial log shows `[IMU] MPU6050 at 0x68 (WHO_AM_I 0x..)` at boot, or `[IMU] no MPU6050 on SDA8/SCL9` if it isn't found.

## Wiring
The IMU shares the OLED's I2C bus, so no new ESP pins are needed.

| IMU pin | Proto Panda |
|---|---|
| VCC | 3.3 V (the OLED's supply; GY-521 boards also take 5 V on VCC) |
| GND | GND |
| SDA | **GPIO8** (OLED SDA) |
| SCL | **GPIO9** (OLED SCL) |
| AD0 | Open or GND for address 0x68. 3.3 V gives 0x69, which is also found |
| INT, XDA, XCL, NCS, FSYNC | Not connected |

Keep the wires under about 20 cm. The bus runs at 400 kHz.

## Where to mount it
- **Low at the back of the head**, away from the magnet at the top. A magnet near the sensor ruins the compass reading. See [Mounting for the compass](#mounting-for-the-compass).
- Keep it away from the panels' and buck's thick power wires and from the fan motor, which also disturb a magnetometer.
- Fix it solidly (glue, screw or foam tape). It must not flop around on its wires.
- Any orientation works, including standing on edge or slightly tilted (for example X pointing up, chip facing forward, tilted a little to the left). **Set up motion** learns which way is up from gravity and the nod axis from your nods, and the firmware maps the compass axes to match. Just make it rigid, and run Set up motion again if you ever remount it.

## Calibrate it
Do this once after mounting, from the OLED menu (**Menu → Settings**):

1. **Set up motion**: hold your head still for 2 seconds, then nod "yes" a few times, looking down first. This learns how the sensor is mounted and the gyro offset. The setting then shows `done`.
2. **Recenter IMU**: look straight ahead and press it. This levels the reference and zeroes the heading. Do it again any time the face reactions feel off.
3. For the planes radar, face north and press **I'm facing north** on the Pi page (**Radio → Planes radar position**). With an MPU6050 the heading drifts a few degrees a minute, so press it again when the radar has drifted, or press **Recenter**. With a calibrated MPU9250 you press it once.

**System info** on the OLED shows the IMU's address, its temperature and the live heading, pitch and roll, which is a quick way to check it's working.

## What it does
- **Face reactions** (Settings → Nod / Shake / Tilt / Dizzy face; each can be set to any face, or Off): nod → Happy, shake → Doubt, a long shake or a full spin → Dizzy, head held tilted → Confused. The face goes back afterwards. **Head motion ON/OFF** turns them all off.
- **Heading to the Pi**: about 10 times a second as `#PP {"type":"imu","hdg":..,"pitch":..,"roll":..}`. The planes radar turns with your head: the top of the radar is where you're looking, and a red N marks north. **Turns with me** or **North up** is picked on the Pi page.
- **Slots**: a nod spins the reels.

## Compass (MPU9250, PR #7)
On [PR #7](https://github.com/rayraythegrape/prototracer-protopanda/pull/7) (branch `claude/project-thread-b2iqsy`, firmware `pp-step7b-compass`, bundle `pp-20261212c-compass`). It hasn't been tested on the real head yet.

- **Chips**: MPU6050, MPU6500, MPU9250 and MPU9255 are detected automatically from `WHO_AM_I`. On an MPU9250/9255 the AK8963 magnetometer is reached at 0x0C through the IMU's I2C bypass, on the same SDA 8 / SCL 9 wires (IMU at 0x68). An MPU6050 keeps working gyro-only.
- The magnetometer is fused with the gyro, so the radar heading points to real north and doesn't drift.

### Mounting for the compass
- As far as possible from the top magnet, ideally **15 cm or more**: low at the back or bottom of the head.
- Before calibrating, **System info** shows `Cmp uncal NNuT`, the raw field strength. It should be under about 200 µT, ideally under 100. Higher means a magnet or steel is too close.
- Keep it **5 cm or more** from panel and fan power wires, the buck converter, the speaker and steel screws. Twist each +/− power pair together.
- Mount it rigidly: the magnet must not move relative to the sensor. Recalibrate if anything near it changes.

### Calibrate the compass
1. Do **Settings → Set up motion** first (above). It must come before the compass calibration, and both must be redone if the sensor is remounted.
2. Start the compass calibration from any of these:
   - OLED: **Settings → Calibrate compass** (OK finishes early, the photo/Back button stops)
   - Pi page: **Radio → Planes radar position and compass → Calibrate compass** (also Finish now, Cancel, Forget)
   - iPhone app: **Face** tab → **Head compass** card → Calibrate
3. Slowly turn your head every way for 15 to 60 seconds: chin to chest, look up, ear to each shoulder, and turn your whole body round. It stops by itself when the fit is good. Just spinning on the spot isn't enough and gets rejected. The result is saved in flash.
4. Face true north and press **I'm facing north** once (Pi page or app). This stores the declination and mounting trim.

**System info** then shows `Cmp ok 48/49uT`. The Pi page and app show "gyro only" while the field looks wrong. Once a compass is calibrated, **Recenter** only levels the head and no longer zeroes the heading.

Protocol: `{"cmd":"imu","magcal":"start|finish|cancel|clear|state"}` from the Pi; the ESP answers `#PP {"type":"magcal","state":"run|done|failed",...}`, and the `imu` line gains `"cmp"` (none, uncal, ok, bad) and `"fld"`.
