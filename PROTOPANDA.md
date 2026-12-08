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

## Remote (BLE-M3)
| Screen | Left/Right | Up/Down | Tap (Ok) | Photo (Back) |
|---|---|---|---|---|
| Home | previous/next face | brightness | open menu | next LED mode |
| Menus | change value / column | move | select | back |

## Flashing
Merge to one image and write it at **0x0** with flash mode kept as DIO (`--flash-mode keep`); forcing QIO boot-loops this board.
