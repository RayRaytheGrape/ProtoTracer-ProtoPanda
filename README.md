# ProtoTracer for Proto Panda (ESP32-S3)

ProtoTracer, the 3D face renderer, running on a **Proto Panda** ESP32-S3 board. The faces, renderer and look are ProtoTracer. The Proto Panda parts are the board's pins and the behaviour Proto Panda owners are used to: the OLED menu, the BLE-M3 remote, the boop sensor, the side LED strips and SD card files.

Built on the ESP32-S3 port of ProtoTracer by [BaiTian6641](https://github.com/BaiTian6641/ProtoTracer-ESP32S3-Port) and the fork of it by [Firaskh123](https://github.com/Firaskh123/ProtoTracer-ESP32S3-Port). See [Credits](#credits).

> **Status:** works on a Proto Panda board: two 64x32 HUB75 panels, OLED, BLE-M3 remote, boop sensor, LED strips and mic. Mini games and a phone control page are planned (see [Roadmap](#roadmap)).

---

## Contents
- [Features](#features)
- [Hardware](#hardware)
- [Wiring](#wiring)
- [Flashing](#flashing)
- [Remote controls](#remote-controls)
- [OLED menu](#oled-menu)
- [Faces and the SD card](#faces-and-the-sd-card)
- [Building from source](#building-from-source)
- [Serial console](#serial-console)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)
- [Credits](#credits)
- [Upstream ProtoTracer-ESP32 README](#upstream-prototracer-esp32-readme)
- [License](#license)

---

## Features
- **ProtoTracer faces**: 21 expressions rebuilt in ProtoTracer style to match the Proto Panda set (Normal, Angry, Boop, Bored, Charging, Confused, Crash, Dizzy, In love, Loading, Sad, Sleeping, UwU, Surprised, Rainbow, Happy, Shy, Doubt, Exclamation, Tones, Hollow square eyes).
- **Mic mouth**: lip sync from the board microphone, with calibration from the OLED menu.
- **Boop sensor**: uses Proto Panda's timing (the signal must hold for 120 ms), and power-cycles the sensor if it gets stuck. Booping switches to the Boop face and flashes the LED strips.
- **BLE-M3 remote**: also works with most Bluetooth HID remotes, keyboards and media buttons. It uses a lean NimBLE client, so it fits next to the HUB75 driver in the ESP32-S3's internal RAM.
- **OLED menu** modelled on Proto Panda's: face preview, a faces grid, settings, mic calibration and system info.
- **Side LED strips**: Pride, Solid, Breathe, Audio and Off modes, with adjustable brightness and color.
- **Settings saved** in flash (NVS), so brightness, face, LED mode, mic calibration and the rest survive a reboot.
- **SD card import**: drop new face/animation JSON files on the card and they load on boot.
- **Buzzer held silent** while booting.

## Hardware
| Part | Notes |
|---|---|
| Proto Panda board, ESP32-S3 **N16R8** | 16 MB flash, 8 MB PSRAM |
| 2x HUB75 64x32 panels | chained. The same 64x32 image is mirrored to both panels |
| SSD1306 / SSD1309 128x64 I2C OLED | address 0x3C |
| IR boop sensor | digital output, active HIGH |
| Analog microphone | on the Proto Panda mic input |
| 2x WS2812B strips, 64 LEDs each | left and right |
| micro SD card | optional |
| BLE-M3 remote | optional. Most BLE HID remotes work |
| 5 V buck converter | main power for panels and board |

## Wiring
All pin numbers are ESP32-S3 GPIOs. They are defined in [`src/BoardPins.h`](src/BoardPins.h) (`PROTOPANDA` block). If your board differs, change them there.

### HUB75 panels
| Signal | GPIO | | Signal | GPIO |
|---|---|---|---|---|
| R1 | 12 | | R2 | 20 |
| G1 | 10 | | G2 | 18 |
| B1 | 11 | | B2 | 19 |
| A | 17 | | LAT | 5 |
| B | 16 | | OE | 4 |
| C | 15 | | CLK | 6 |
| D | 7 | | E | not used (32-row panels) |

Panels are chained: board → panel 1 IN, panel 1 OUT → panel 2 IN. Panels take 5 V straight from the buck converter, not from the ESP32.

### I2C (OLED)
| Signal | GPIO |
|---|---|
| SDA | 8 |
| SCL | 9 |

The OLED is drawn rotated 180° (`STATUS_DISPLAY_ROTATION 3`) because it is mounted upside down. Set it to `1` if yours comes out upside down.

### Sensors and outputs
| Function | GPIO | Notes |
|---|---|---|
| Microphone (analog) | 1 | ADC input |
| Boop sensor signal | 48 | `INPUT`, active HIGH |
| Boop sensor power | 13 | driven HIGH. Pulled LOW for a moment to reset a stuck sensor |
| LED strip left (data) | 41 | WS2812B, 64 LEDs |
| LED strip right (data) | 42 | WS2812B, 64 LEDs |
| Buzzer | 40 | held LOW at boot so it stays quiet |
| Edit-mode button | 39 | |
| Battery sense | 3 | reserved, not used yet |

### micro SD card
| Signal | GPIO |
|---|---|
| CLK | 21 |
| CMD | 14 |
| D0 | 47 |
| CS (SPI fallback) | 38 |

The firmware tries SD_MMC 1-bit mode first, then falls back to SPI mode for older wiring.

### Pins to leave alone
- **GPIO 19 / 20** drive the HUB75 panels, so native USB is off. Use the board's USB-UART port for flashing and the serial console.
- **GPIO 21** is the SD clock. Don't use it as a backlight or anything else.
- **GPIO 43 / 44** are the serial console (UART0).

### Power
- Panels and LED strips draw several amps at full white. Feed them from the buck converter, with short and thick 5 V and GND wires.
- All grounds (buck, panels, strips, ESP32) must be connected together.
- For testing over USB, unplug the main buck power unless you know your board keeps the USB 5 V and buck 5 V separate.

### Buzzer beeps while flashing
That beep is a hardware issue: GPIO40 floats while the ESP32 is in the bootloader, before any firmware runs. To fix it, add a **10 kΩ resistor from GPIO40 to GND** or unplug the buzzer.

## Flashing
Each release is a single merged image (`protopanda-*-full.bin`) that includes the bootloader, partition table, firmware and the face files.

1. Open the [ESP web flasher](https://espressif.github.io/esptool-js/) in Chrome or Edge on a desktop.
2. Plug the board into the USB-UART port, click **Connect** and pick the port.
3. Set the flash address to **0x0**, not the default 0x1000.
4. Pick the `.bin` file, then click **Program**.
5. Press reset when it finishes.

If you merge your own image, keep the flash mode as DIO (`--flash-mode keep`). Forcing QIO makes this board boot-loop with `ets_loader.c 78`.

## Remote controls
Every remote is reduced to six buttons: Up, Down, Left, Right, Ok and Back.

| BLE-M3 | Button |
|---|---|
| swipe left / right / up / down | Left / Right / Up / Down |
| tap the center | Ok |
| photo button | Back |

| Screen | Left / Right | Up / Down | Ok | Back |
|---|---|---|---|---|
| Home | previous / next face | brightness | open menu | next LED strip mode |
| Menu lists | change the value | move | select / toggle | go back |
| Faces grid | change column / page | move | apply face | go back |

Keyboards: arrows for directions, Enter for Ok, Esc or Backspace for Back. Media remotes: next/previous track or volume buttons for Right/Left, play/pause for Ok.

The remote is picked up about 15 seconds after boot. It pairs with devices named like `BLE-M3`, `remote`, `gamepad` or `shutter`, or anything advertising the HID service. Every press shows up in the serial console as `[REMOTE] button ...`.

## OLED menu
- **Home**: face preview, face name and number, brightness bar, live mic meter, remote status, and a line that rotates through FPS, RAM, LED mode and brightness.
- **Faces**: a grid of names, 2 columns by 4 rows per page. A dot marks the face in use.
- **Settings**: Brightness, LED brightness, LED mode, LED color, Face color (hue shift), Mic mouth on/off, Calibrate mic, Mic gain, Boop on/off, Swap left/right, Reset defaults.
- **Calibrate mic**: stay quiet for 3 seconds, then talk normally for 4. You then get a live mouth meter to test with (Up/Down nudges the gain). Ok saves and Back cancels.
- **System info**: firmware version, uptime, FPS, internal RAM, PSRAM, last reset reason, remote, face count, mic settings and boop state.
- **Games**: Snake, Breakout, Tetris and Slots, drawn on the panels. A boop acts like OK in every game.
  - **Slots**: three reels with credits saved between sessions (start with 100). Spin with OK, a boop, or a nod (needs head motion). Press again while spinning to stop the reels sooner. Up/Down set the bet (1 to 3), Left turns auto spin on/off, photo button quits. Pays about 95 % back: three of a kind pays 8x (cherry, lemon) up to 100x (red 7s), two cherries pay 3x, a cherry on the first reel gives your bet back. Best = the most credits you ever held.

Menus go back to Home after 30 seconds without input. Settings are written to flash 2.5 seconds after the last change.

## Faces and the SD card
Faces are defined in [`data/example_animation.json`](data/example_animation.json), which is ProtoTracer's JSON-driven animation format. The face mesh is `data/universal_face.json`. Both are built into the LittleFS image.

To change faces without reflashing, put these files on the SD card:
```
/prototracer/animation.json
/prototracer/face.json
```
On boot they are copied into flash if they differ from what's there. The serial console logs `[SD] ...` lines.

## Building from source
Requires [PlatformIO](https://platformio.org/).

```bash
pio run -e protopanda              # firmware
pio run -e protopanda -t buildfs   # LittleFS image (faces)
```

To make one flashable image:
```bash
cd .pio/build/protopanda
esptool.py --chip esp32s3 merge-bin -o protopanda-full.bin \
  --flash-mode keep --flash-freq keep --flash-size keep \
  0x0 bootloader.bin 0x8000 partitions.bin \
  0xe000 ~/.platformio/packages/framework-arduinoespressif32/tools/partitions/boot_app0.bin \
  0x10000 firmware.bin 0xc90000 littlefs.bin
```
Partition table: `default_16MB.csv` (LittleFS at `0xc90000`).

The `protopanda` environment extends `esp32s3` and adds `-D PROTOPANDA -D ARDUINO_USB_CDC_ON_BOOT=0 -D NO_GESTURE_SENSOR`.

### Where things live
| File | What it does |
|---|---|
| `src/BoardPins.h` | every GPIO, per board |
| `src/Display/OledMenu.h` | the OLED menu and saved settings |
| `src/Peripherals/BleRemote.h` | Bluetooth remote (raw NimBLE GATT client) |
| `src/Peripherals/LedStrips.h` | side LED strips |
| `src/Peripherals/SdImport.h` | SD card face import |
| `src/Menu/ESPMenu.h` | face/brightness state, boop sensor |
| `src/Sensors/MicrophoneFourier_MAX9814.h` | mic sampling, gain and noise gate |

## Serial console
115200 baud on the USB-UART port. Useful lines:
- `[RAM] internalFree=... largestBlock=...`: internal RAM every 10 s. The HUB75 driver and Bluetooth share it, so watch `largestBlock`.
- `[REMOTE] ...`: remote scanning, pairing and button presses
- `[BOOP] booped / released`
- `[MENU] settings loaded / saved`
- `[MIC] calibrated ...`
- `[SD] ...`

## Troubleshooting
| Symptom | Fix |
|---|---|
| Solid random colors, boot loop `ets_loader.c 78` | image was merged with QIO. Re-merge with `--flash-mode keep` |
| Nothing happens after flashing | flashed at 0x1000. Flash at **0x0** |
| OLED upside down | change `STATUS_DISPLAY_ROTATION` (1 or 3) in `BoardPins.h` |
| Panels go black and the board reboots | out of internal RAM. Check the `[RAM]` lines, and turn off features you don't use |
| Remote won't connect | wait 15 s after boot, wake the remote, and check the `[REMOTE] seen ...` lines |
| Mouth doesn't move or always open | run **Calibrate mic** from the menu |
| Buzzer beeps while flashing | hardware fix: 10 kΩ from GPIO40 to GND |

## Roadmap
- [x] Proto Panda pin map, panels, OLED, boop, LED strips, mic
- [x] BLE-M3 remote
- [x] ProtoTracer-style Proto Panda expressions, SD card import
- [x] OLED menu, mic calibration, saved settings
- [ ] Companion computer (Pi Zero 2 W class) with its own Wi-Fi and an iPhone control page, linked to the ESP32 over serial
- [x] Mini games on the panels (snake, tetris, breakout, slots)
- [ ] Ideas: mouth-shape camera (XIAO ESP32-S3 Sense), RTL-SDR on the companion, Meshtastic link

## Credits
- **[ProtoTracer](https://github.com/coelacant1/ProtoTracer)** by **coelacant1**: the 3D rendering and animation engine. Support it on [Patreon](https://www.patreon.com/coelacant1).
- **[ProtoTracer-ESP32S3-Port](https://github.com/BaiTian6641/ProtoTracer-ESP32S3-Port)** by **BaiTian6641 (TassP0lar)**: the ESP32-S3 port.
- **[Firaskh123's fork](https://github.com/Firaskh123/ProtoTracer-ESP32S3-Port)**: color and gamma fixes, gradient mix and other changes this build starts from (see [CUSTOM_CHANGES.md](CUSTOM_CHANGES.md)).
- **[Proto Panda](https://github.com/mockthebear/proto-panda)** by **mockthebear**: the hardware this runs on, plus the menu layout, boop timing, remote mapping and expression set that were copied from it.

---

## Upstream ProtoTracer-ESP32 README
*The following is the original README of the ESP32-S3 port, kept for reference.*

This project is a live 3D rendering and animation engine designed for use on microcontrollers.


This port use old version ProtoTracer code, plus with some tweaks.
The ESP-NOW Remote Controller now is obsolete, please consider using Bluetooth instead.
Please notice, due to broadcom stop manufacture APDS9960 sensor, I replaced with PAJ7620 sensor.
Future roadmap will be available in Projects tab.
### Demonstration:
As a quick way to showcase the capabilities of this software, here is a demo showing a live rendering of a rotating and textured .OBJ file:

### Platform requirements:
* ESP32-S3-WROOM-1/1U NxxRx
Suggest N16R8 for future feature.

### Issues:
Memory issue occur during long peroid run.
Spectrum analyzer not working, need rewriting the DSP part of code.

### Usage:
The following links give a detailed description on how to import files, set up controllers, manipulate objects, and render to displays:
- [Creating a controller](https://github.com/coelacant1/ProtoTracer/wiki/Creating-a-custom-controller)
- [Using an existing controller](https://github.com/coelacant1/ProtoTracer/wiki/Using-an-Existing-Controller)
- [Creating an animation](https://github.com/coelacant1/ProtoTracer/wiki/Creating-an-Animation)
  - [Adding (.OBJ) objects with UV maps](https://github.com/coelacant1/ProtoTracer/wiki/Adding-.OBJ-Objects-with-UV-Maps)
  - [Adding (.FBX) objects with blend shapes](https://github.com/coelacant1/ProtoTracer/wiki/Adding-.FBX-objects-with-Blend-Shapes)
  - [Adding image materials](https://github.com/coelacant1/ProtoTracer/wiki/Adding-Image-Materials)
  - [Adding gif materials](https://github.com/coelacant1/ProtoTracer/wiki/Adding-GIF-Materials)
  - [Creating a shader material](https://github.com/coelacant1/ProtoTracer/wiki/Creating-a-Shader-Material)
  - [Modifying 3D objects](https://github.com/coelacant1/ProtoTracer/wiki/Modifying-3D-Objects)
  - [Keyframing animations](https://github.com/coelacant1/ProtoTracer/wiki/Keyframing-Animations)

### Questions?
Any recommendations on additional information to add can be requested in the discussions tab. If you have additional questions, you can @ me(TassP0lar#1695) in Coelacant's [Discord server](https://discord.gg/YwaWnhJ) or direct message me on [Twitter](https://twitter.com/P0larTas).

### Contributing:
If you would like to keep this project going, please support Coelacant on Patreon: https://www.patreon.com/coelacant1


## License
For this project, [AGPL-3.0](https://choosealicense.com/licenses/agpl-3.0/) is used for licensing as a means to make sure any contributions or usage of the software can benefit the community. If you use and modify this software for a product, you must make the modified code readily available as per the license agreement.

This repository keeps the AGPL-3.0 license of ProtoTracer and the ESP32-S3 port. Anyone who shares a modified build must also share its source code.
