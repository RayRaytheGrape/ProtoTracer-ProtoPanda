# ProtoTracer on a Proto Panda board

Build target: `pio run -e protopanda` (adds `-D PROTOPANDA`; all pins are in `src/BoardPins.h`).

## What the Proto Panda target adds
- **Pin map** for the Proto Panda ESP32-S3 (HUB75, I2C OLED, mic on GPIO1, boop on GPIO48, LED strips on 41/42, SD card, buzzer held low on boot).
- **BLE-M3 / HID remote** (`src/Peripherals/BleRemote.h`): a lean raw-NimBLE client (no per-attribute wrapper objects, so it fits in the little internal RAM left after HUB75 DMA). Every controller is reduced to Up/Down/Left/Right/Ok/Back.
- **OLED menu** (`src/Display/OledMenu.h`), modelled on Proto Panda's: home screen with face preview, a faces grid, settings, mic calibration and system info. Settings are kept in NVS.
- **Boop sensor** with Proto Panda's timing rules, plus power-cycling a stuck sensor.
- **Side LED strips** (`src/Peripherals/LedStrips.h`): pride, solid, breathe, audio, and a flash on boop.
- **SD card import** (`src/Peripherals/SdImport.h`): `/prototracer/animation.json` and `/prototracer/face.json` on the card replace the files in flash on boot.
- **Expression set** rebuilt in ProtoTracer style to match the Proto Panda faces (`data/example_animation.json`).
- **Mic calibration**: gain and noise gate in `MicrophoneFourier_MAX9814.h`, set from the OLED menu.

## Head motion (MPU6050)
`src/Peripherals/HeadMotion.h`. The MPU6050 (GY-521 board) shares the OLED's I2C bus:

| MPU6050 pin | Proto Panda |
|---|---|
| VCC | 3.3 V (same pin the OLED uses; GY-521 boards also take 5 V on VCC) |
| GND | GND |
| SDA | GPIO8 (OLED SDA) |
| SCL | GPIO9 (OLED SCL) |
| AD0 | leave open or GND (address 0x68); 3.3 V gives 0x69, also found |
| INT, XDA, XCL | not connected |

Keep the wires short (under ~20 cm); it runs at 400 kHz with the OLED. Mount it anywhere in the head, any way round, as long as it is solid (not flopping on its wires).

- **Settings -> Set up motion**: hold still 2 s, then nod "yes" a few times, looking down first. This learns how the sensor is mounted and the gyro offset. Do it once.
- **Reactions** (Settings -> Nod/Shake/Tilt/Dizzy face, each can be Off): nod -> Happy, shake -> Doubt, long shake or a full spin -> Dizzy, head held tilted -> Confused. The face goes back afterwards. Head motion ON/OFF turns them all off.
- **Recenter IMU**: hold your head straight and press it; levels the reference and zeroes the heading.
- **Heading** goes to the Pi ~10x a second; the planes radar turns with your head. No compass on an MPU6050, so it drifts a few degrees a minute; recenter or press "I'm facing north" on the Pi page.
- System info shows the IMU address, temperature and live heading/pitch/roll.

## Remote (BLE-M3)
| Screen | Left/Right | Up/Down | Tap (Ok) | Photo (Back) |
|---|---|---|---|---|
| Home | previous/next face | brightness | open menu | next LED mode |
| Menus | change value / column | move | select | back |

## Flashing
Merge to one image and write it at **0x0** with flash mode kept as DIO (`--flash-mode keep`); forcing QIO boot-loops this board.
