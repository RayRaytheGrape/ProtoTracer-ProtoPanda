# Features

Each section says which branch or PR the feature is on. `main` is the merged firmware. Branch and PR details are in [README.md](README.md#where-each-feature-lives).

## Faces and expressions (`main`)
22 entries in [`data/example_animation.json`](../data/example_animation.json), rebuilt in ProtoTracer style from the Proto Panda expression set: Normal, Angry, Boop, Bored, Charging, Confused, Crash, Dizzy, In love, Loading, Sad, Sleeping, UwU, Surprised, Rainbow, Happy, Shy, Doubt, Exclamation, Tones and Hollow square eyes, plus `reset_state`, which is used internally.

- **Mic mouth**: lip sync from the board microphone. Calibrate it from the menu (below).
- **Boop**: uses Proto Panda's timing (the signal must hold for 120 ms). It switches to the Boop face and flashes the LED strips, and the sensor is power-cycled if it gets stuck.
- **Face colour**: hue shift from Settings. Colours use ProtoTracer's gradient materials.
- **Random blinking** (`protopanda` branch and later).
- **Favourites** (`protopanda` branch and later): four favourite faces on the remote's arrows. Change them in Settings (Fav up, right, down, left) or on the Pi page.

## Editing faces
The faces use ProtoTracer's JSON-driven animation format:

| File | What it holds |
|---|---|
| `data/example_animation.json` (on the SD card: `/prototracer/animation.json`) | Expression list and order, each expression's morph weights (`anim_parameter`), material (`faceMat`), eye and mouth flags, boop faces (`boop_morphs`), face position (`x_offset`, `y_offset`), screen effects |
| `data/universal_face.json` (on the SD card: `/prototracer/face.json`) | The 3D face mesh and its morph targets |

An expression looks like this:
```json
"Angry": {"reset": true, "eye_shape": false, "faceMat": "redMat", "anim_parameter": {"Anger": 1.0}}
```

To change faces without reflashing:
1. Edit the JSON (start from the files in `data/`).
2. Copy them onto the ESP's SD card under `/prototracer/`, or upload them from the Pi page (**Media → Face & animation files**), which writes them onto the head's SD card.
3. Reboot the head. Changed files are copied into flash. The number of expressions comes from the file, so you can add or remove some.

After editing, `validate.ps1` checks that every morph the animation refers to exists in the face mesh.

**About Proto Panda's editor:** Proto Panda's `editor.html` draws frame-by-frame PNG expressions. This firmware renders 3D morph targets instead, so those PNG frames can't be loaded directly. The current expression set was rebuilt in ProtoTracer style to match them. There is no face editor in this repo yet.

## OLED menu (`main`, extended on later branches)
| Screen | What's on it |
|---|---|
| Home | Face preview, face name and number, brightness bar, live mic meter, remote status, and a line that rotates through FPS, RAM, LED mode and brightness. While the radio runs, it shows the frequency, mode, signal bar and a 32-bar mini spectrum instead |
| Favourites | The four favourite faces on the arrows. Ok opens the faces grid with a live preview |
| Faces | Grid of names, 2 columns by 4 rows per page. A dot marks the face in use |
| Settings | Brightness, LED brightness, LED sides (same/separate), LED mode and colour per side, Face colour, Favourites, Fan, Mic mouth, Calibrate mic, Mic gain, Boop, Swap L/R, Head motion, Nod/Shake/Tilt/Dizzy face, Set up motion, Calibrate compass (#7), Recenter IMU, Reset defaults |
| Calibrate mic | Stay quiet for 3 s, then talk normally for 4 s. A live mouth meter follows, where Up/Down nudges the gain. Ok saves, Back cancels |
| Games | Snake, Breakout, Tetris, Slots |
| System info | Firmware version, uptime, FPS, internal RAM, PSRAM, last reset reason, remote, face count, mic settings, boop, IMU |

Menus return to Home after 30 seconds without input. Settings are saved in flash (NVS) 2.5 seconds after the last change, so they survive a reboot.

## Remote (`main`)
Every remote is reduced to six buttons: Up, Down, Left, Right, Ok and Back.

| BLE-M3 | Button |
|---|---|
| Swipe left / right / up / down | Left / Right / Up / Down |
| Tap the centre | Ok |
| Photo button | Back |

| Screen | Left / Right | Up / Down | Ok | Back |
|---|---|---|---|---|
| Home (`protopanda` branch and later) | Previous / next face | Brightness | Favourites | Menu |
| Home (`main`) | Previous / next face | Brightness | Menu | Next LED mode |
| Menus | Change value | Move | Select | Back |
| Faces grid | Column / page | Move | Apply face | Back |

Keyboards: arrows, Enter for Ok, Esc or Backspace for Back. Media remotes: next/previous track or volume for Right/Left, play/pause for Ok. The remote is picked up about 15 seconds after boot. It pairs with devices named like `BLE-M3`, `remote`, `gamepad` or `shutter`, or anything advertising the HID service. The Pi page and the iPhone app also have an on-screen remote.

## LED strips (`main`)
Pride, Solid, Breathe, Audio and Off modes, with brightness and colour. From the `protopanda` branch on, the left and right strips can have separate modes and colours. They flash on a boop.

## 8-bit colour (`yaf5rg` branch and later)
The panels run at 8 bits per channel (256 levels instead of 64), which gives smoother dark tones and gradients. If the larger DMA buffer doesn't fit in internal RAM at boot, the driver falls back to 6 bits and scales the gamma table down so colours stay right. The build flags are in the `protopanda` environment in `platformio.ini`.

## Media (`yaf5rg` branch and later, needs the Pi)
From the Pi page or the app:
- Play **GIFs, pictures, videos and scrolling text** on the panels. **Fit / Fill / Stretch** decides how they're squeezed into 64x32.
- **Rotate** 0° / 90° / 180° / 270° and **Mirror**. These are remembered and baked into saved clips.
- **Enhance** (on by default): a little more saturation and contrast, a light sharpen, near-black pushed to black, and ordered dithering so gradients don't band. Small sources such as pixel art and sprites up to 128x64 are scaled with hard edges. Turn it off for art that's already made for 64x32.
- ▶ streams from the Pi (about 20 fps for busy video).
- ⇩ **saves onto the head**: up to 48 clips on the SD card (8 MB each), or 8 in flash (1 MB each) without a card. Videos are converted at 15 fps. Saved clips play with the Pi off.
- **Copy whole library to the head** saves everything that isn't on the head yet.
- Back, Left or Right on the remote returns to the face.
- Other programs can send live 64x32 frames: UDP to `127.0.0.1:5005`, exactly 6144 bytes of RGB24 per frame. The face comes back 2.5 s after the last frame.

## Games (`protopanda` branch and later; Slots from #2)
Snake, Breakout, Tetris and Slots, drawn on the panels and played with the remote, the Pi page or the app. A **boop works as OK** in every game (spin, launch, rotate, play again). Back quits.

**Slots**: three reels, with credits saved between sessions (you start with 100). Spin with OK, a boop or a nod (needs the IMU). Press again while spinning to stop sooner. Up/Down sets the bet (1 to 3), Left toggles auto spin, the photo button quits. It pays back about 95 %: three of a kind pays from 8x (cherry, lemon) up to 100x (red 7s), two cherries pay 3x, and a cherry on the first reel returns your bet. Best is the most credits you've ever held.

## Radio / SDR display (PR #1, included in #2)
Plug an RTL-SDR dongle into the Pi's hub, then on the Pi run `cd protopanda-pi && sudo bash install-sdr.sh`. That builds the rtl-sdr-blog driver (needed for the V4), installs numpy and pyrtlsdr, and optionally dump1090 for planes. Then open **Radio** on the page or the app:
- **Panel views**: spectrum plus waterfall, waterfall only, bars, or a planes (ADS-B) radar. Colour themes: rainbow, fire, ice, cyan. Zoom, contrast and scroll speed. **Page only** keeps the face on the panels.
- **OLED**: the Home screen shows the frequency, mode, signal and a mini spectrum. It goes stale 5 s after the radio stops.
- **Listen**: WFM, NFM or AM audio plays in the phone's browser.
- **Presets**: FM radio, airband, NOAA weather, 2 m ham, 433 MHz, PMR446 and ADS-B.
- With no dongle plugged in, a demo source lets you try the views.
- Needs the Pi's USB at high speed (480 Mbit/s), which is the default with the GPIO UART link. If `dwc_otg.speed=1` is still set from an old install, the dongle is held to 250 kS/s and planes are off.

## Head motion and the radar (`d5v5hq` branch, included in #2)
Face reactions to nods, shakes, tilts and spins, and the head's heading sent to the Pi so the planes radar turns with you. Wiring, mounting and calibration are in [imu.md](imu.md).

## Compass (PR #7)
An MPU9250 magnetometer gives the radar a true-north heading that doesn't drift. Calibrate it from **Settings → Calibrate compass**, the Pi page or the app. Details in [imu.md](imu.md#compass-mpu9250-pr-7).

## Fan (`protopanda` branch and later)
Off or 10 % to 100 % from Settings, the Pi page or the app. Wiring is in [hardware.md](hardware.md#fan).

## Where things live in the code
| File | What it does |
|---|---|
| `src/BoardPins.h` | Every GPIO, per board |
| `src/Display/OledMenu.h` | OLED menu and saved settings |
| `src/Peripherals/BleRemote.h` | Bluetooth remote (raw NimBLE GATT client) |
| `src/Peripherals/LedStrips.h` | Side LED strips |
| `src/Peripherals/SdImport.h` | SD card face import |
| `src/Peripherals/PiLink.h` | Serial JSON link to the Pi, media frames, flashing over the link |
| `src/Peripherals/HeadMotion.h` | MPU6050 head motion |
| `src/Games/Games.h`, `src/Games/Slots.h` | Games |
| `src/Media/MediaService.h` | Clips on the SD card or in flash |
| `src/Menu/ESPMenu.h` | Face and brightness state, boop sensor |
| `src/Sensors/MicrophoneFourier_MAX9814.h` | Mic sampling, gain and noise gate |
| `pi/` | Pi companion: bridge, media, radio, Wi-Fi manager, updater, installer, web page |
| `ios-app/` | Native iPhone app (SwiftUI) |
| `tools/make_update_bundle.py` | Builds the `.ppu` and `protopanda-pi.tar.gz` |
