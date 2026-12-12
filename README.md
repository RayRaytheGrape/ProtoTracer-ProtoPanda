# ProtoTracer for Proto Panda (ESP32-S3 + Raspberry Pi)

ProtoTracer's 3D faces running on a **Proto Panda** ESP32-S3 protogen head, with a **Raspberry Pi Zero 2 W** companion that adds Wi-Fi, a phone page, an iPhone app, media playback, a software-defined radio, and one-click updates.

- The **ESP32-S3** drives the face: two 64x32 HUB75 panels, the OLED menu, the BLE remote, the boop sensor, the mic mouth, LED strips, fan, games and head motion. It boots in about a second and keeps running if the Pi crashes.
- The **Pi** does everything that needs Wi-Fi or Linux: the control page at `http://proto.local/`, its own `ProtoPanda` hotspot when you're away from home, media conversion, the radio, and flashing the ESP over two wires.

The faces, renderer and look come from [ProtoTracer](https://github.com/coelacant1/ProtoTracer), by way of the ESP32-S3 port. The pin map, menu layout, remote mapping, boop timing and expression set come from [Proto Panda](https://github.com/mockthebear/proto-panda). See [Credits](#credits).

> **Branch status (Dec 2026):** `main` holds the ESP firmware up to step 3b: faces, OLED menu, remote, boop, mic, LED strips and SD import. Most later features, including the Pi companion, media, games, the radio, head motion, one-click updates, the iPhone app and the Wi-Fi manager, are still on open pull requests #1 to #5, and the MPU9250 compass is on #7. [docs/README.md](docs/README.md#where-each-feature-lives) has a table that says which PR or branch each feature is on and the order to merge them in.

---

## Documentation

| Guide | What's in it |
|---|---|
| [Hardware and wiring](docs/hardware.md) | Parts list, full ESP32-S3 pinout, HUB75 panels, OLED, SD card (FAT32), fan, power, and how the Pi is wired to the ESP |
| [IMU and compass](docs/imu.md) | MPU6050 / MPU9250 on SDA 8 / SCL 9, where to mount it, and how to calibrate it |
| [Features](docs/features.md) | Faces and expressions, editing faces, OLED menu, remote, media with Enhance, 8-bit colour, games including Slots, radio (SDR), head motion and the planes radar, compass |
| [Pi companion](docs/pi.md) | Installing, the web page, Wi-Fi with several networks, the hotspot fallback, faster boot |
| [Updating and recovery](docs/updating.md) | One-click `.ppu` updates, Update from GitHub, flashing from a laptop, making releases |
| [iPhone app](docs/iphone-app.md) | The home-screen web app, the native `.ipa`, and sideloading it with Sideloadly or SideStore |
| [Troubleshooting](docs/troubleshooting.md) | ESP won't enter flashing mode, Pi shows the ESP offline, dark panels, remote, Wi-Fi, and more |
| [All docs and where each feature lives](docs/README.md) | Index, plus the PR and branch for each feature |

---

## Quick start

1. **Flash the ESP once from a laptop.** In Chrome or Edge, open the [ESP web flasher](https://espressif.github.io/esptool-js/), connect to the board's USB port, set the address to **0x0**, and program `protopanda-<version>-full.bin` from the [latest release](https://github.com/rayraythegrape/prototracer-protopanda/releases/latest). The full steps are in [Updating and recovery](docs/updating.md#flash-from-a-laptop).
2. **Optional: put faces on the SD card.** Format a card **FAT32**, put `animation.json` and `face.json` in a `/prototracer/` folder, and insert it in the ESP's slot. See [Hardware](docs/hardware.md#sd-card).
3. **Set up the Pi.** Flash Raspberry Pi OS Lite, copy `protopanda-pi.tar.gz` over and run `sudo bash install.sh` once. See [Pi companion](docs/pi.md#install).
4. **Open the page.** At home, go to `http://proto.local/`. Away from home, join the `ProtoPanda` Wi-Fi and go to `http://10.42.0.1/`. From then on, updates are one tap under **Update**.
5. **iPhone:** add `http://proto.local/app/` to the home screen from Safari, or sideload the native `ProtoPanda.ipa`. See [iPhone app](docs/iphone-app.md).

## What it does

| Area | Highlights |
|---|---|
| Face | 21 ProtoTracer-style expressions based on the Proto Panda set, mic lip sync, boop reaction, face colour, four favourite faces on the remote |
| Controls | BLE-M3 or any BLE HID remote, OLED menu, Pi web page, iPhone app, Siri Shortcuts |
| Display | 8-bit colour (falls back to 6-bit if memory is short), selectable panel colour order |
| Media | GIFs, pictures, video and scrolling text from the Pi, with Enhance. Clips can be saved onto the head and play with the Pi off |
| Games | Snake, Breakout, Tetris and Slots on the panels. A boop works as OK |
| Motion | MPU6050 reactions (nod, shake, tilt, dizzy) and the head heading for the radar. MPU9250 compass for a true-north radar (#7) |
| Radio | RTL-SDR spectrum, waterfall and planes radar on the panels, OLED summary, listen in the browser |
| Pi | Several saved Wi-Fi networks, automatic hotspot, faster boot, live serial log, flashing the ESP over two wires |
| Updates | One `.ppu` file updates both the Pi and the ESP. Update from GitHub when online. Automatic rollback |

## Building from source

The firmware uses [PlatformIO](https://platformio.org/):

```bash
pio run -e protopanda              # firmware
pio run -e protopanda -t buildfs   # LittleFS image (faces)
python3 tools/make_update_bundle.py  # .ppu bundle + protopanda-pi.tar.gz (on the update branches)
```

Merging a full image, the partition layout and the release workflow are covered in [Updating and recovery](docs/updating.md#building-images-yourself). The source layout is in [docs/features.md](docs/features.md#where-things-live-in-the-code).

## Credits
- **[ProtoTracer](https://github.com/coelacant1/ProtoTracer)** by **coelacant1** is the 3D rendering and animation engine. Support it on [Patreon](https://www.patreon.com/coelacant1).
- **[ProtoTracer-ESP32S3-Port](https://github.com/BaiTian6641/ProtoTracer-ESP32S3-Port)** by **BaiTian6641 (TassP0lar)** ported it to the ESP32-S3.
- **[Firaskh123's fork](https://github.com/Firaskh123/ProtoTracer-ESP32S3-Port)** added the colour and gamma fixes, gradient mix and other changes this build starts from (see [CUSTOM_CHANGES.md](CUSTOM_CHANGES.md)).
- **[Proto Panda](https://github.com/mockthebear/proto-panda)** by **mockthebear** is the hardware this runs on. The menu layout, boop timing, remote mapping and expression set are based on it.

The original README of the ESP32-S3 port is kept in [docs/upstream-readme.md](docs/upstream-readme.md).

## License
[AGPL-3.0](LICENSE), the same as ProtoTracer and the ESP32-S3 port. If you share a modified build, you must share its source code too.
