# IMU (head motion) and compass

Code: [`src/Peripherals/HeadMotion.h`](../src/Peripherals/HeadMotion.h), on branch `claude/project-thread-d5v5hq` and every PR from #2 on. The compass is still being written (see [Compass](#compass-mpu9250-in-progress)).

## Supported sensors
| Sensor | What works |
|---|---|
| **MPU6050** (GY-521 board) | Accelerometer and gyro: face reactions, heading for the radar (gyro only, drifts slowly) |
| **MPU9250** | Works today exactly like an MPU6050 (same registers). Its AK8963 magnetometer will give a real compass heading once the compass work lands |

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
- **Low at the back of the head**, away from the magnet at the top. A magnet near the sensor ruins the compass reading. It doesn't matter for an MPU6050 with no compass, but mounting it there now means you won't have to move it when you switch to an MPU9250.
- Keep it away from the panels' and buck's thick power wires and from the fan motor, which also disturb a magnetometer.
- Fix it solidly (glue, screw or foam tape). It must not flop around on its wires.
- Any orientation works. Setup learns which way round it is.

## Calibrate it
Do this once after mounting, from the OLED menu (**Menu → Settings**):

1. **Set up motion**: hold your head still for 2 seconds, then nod "yes" a few times, looking down first. This learns how the sensor is mounted and the gyro offset. The setting then shows `done`.
2. **Recenter IMU**: look straight ahead and press it. This levels the reference and zeroes the heading. Do it again any time the face reactions feel off.
3. For the planes radar, face north and press **I'm facing north** on the Pi page (**Radio → Planes radar position**). With an MPU6050 the heading drifts a few degrees a minute, so press it again when the radar has drifted, or press **Recenter**.

**System info** on the OLED shows the IMU's address, its temperature and the live heading, pitch and roll, which is a quick way to check it's working.

## What it does
- **Face reactions** (Settings → Nod / Shake / Tilt / Dizzy face; each can be set to any face, or Off): nod → Happy, shake → Doubt, a long shake or a full spin → Dizzy, head held tilted → Confused. The face goes back afterwards. **Head motion ON/OFF** turns them all off.
- **Heading to the Pi**: about 10 times a second as `#PP {"type":"imu","hdg":..,"pitch":..,"roll":..}`. The planes radar turns with your head: the top of the radar is where you're looking, and a red N marks north. **Turns with me** or **North up** is picked on the Pi page.
- **Slots**: a nod spins the reels.

## Compass (MPU9250, in progress)
Being added in a separate piece of work that hasn't been pushed to GitHub yet. The plan:
- Detect the MPU9250's AK8963 magnetometer automatically, and fuse it with the gyro so the radar heading points to real north without drifting.
- A calibration routine (turn your head slowly through every direction) saved in flash, with controls on the OLED, the Pi page and the iPhone app.
- An MPU6050 keeps working as it does now.

This section will be updated with the branch and the exact calibration steps when that work is done.
