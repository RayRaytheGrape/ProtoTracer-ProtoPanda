# Updating and recovery

There are three ways to update, from easiest to most hands-on:

| Way | Needs | Updates |
|---|---|---|
| **Update from GitHub** on the Pi page | Pi online (home Wi-Fi) | Pi app and ESP firmware |
| **`.ppu` file** on the Pi page | Pi reachable, even on its hotspot | Pi app and ESP firmware |
| **Flash from a laptop** | USB-C cable to the ESP | ESP firmware only. Also the recovery path |

One-click updates are in PR #2 and later. Before that, the Pi page could already flash a `.bin` by hand.

## Files in a release
| File | What it is | Flash at |
|---|---|---|
| `protopanda-update-<version>.ppu` | One bundle: Pi app + ESP firmware + `manifest.json` with a sha256 for every file | Pi page, **Update** |
| `protopanda-<version>-update-0x10000.bin` | ESP firmware only. Keeps settings and saved clips | **0x10000** |
| `protopanda-<version>-full.bin` | Merged image: bootloader, partitions, firmware **and the face files**. **Erases saved settings** | **0x0** |
| `protopanda-<version>-faces-littlefs-0xC90000.bin` | The face files only (LittleFS image) | **0xC90000** |
| `protopanda-pi.tar.gz` | Pi app for the first manual install | (see [pi.md](pi.md#install)) |

## Update from GitHub
On the Pi page (or **More** in the app), open **Update** and tap **Update from GitHub**. The Pi downloads the newest release of `rayraythegrape/prototracer-protopanda` (`releases/latest`, so the `ios-app-latest` pre-release is ignored) and installs it as below.

## Install a `.ppu` file (no internet)
On the hotspot the Pi can't reach GitHub, so:
1. On your phone, download the `.ppu` from the releases page (the Update section links to it), or get it from wherever it was shared.
2. Join the `ProtoPanda` hotspot and open `http://10.42.0.1/`.
3. Under **Update**, pick the file and tap **Install this file**.

An old `protopanda-pi.tar.gz` or a plain firmware `.bin` works there too.

## What happens during an update
1. The bridge checks the file and drops it at `/var/lib/protopanda/update/pending.ppu`.
2. `protopanda-update.path` starts the root updater, which runs the bundle's `install.sh` in quick mode (`PP_UPDATE=1`: no apt or pip unless something is missing, boot files rewritten only if they change).
3. It waits for the page to come back on the new version. If it doesn't, **the old files are put back**.
4. The restarted bridge flashes the ESP over the RX/TX wires, but **only if the ESP reports a different firmware version** (`OLED_MENU_VERSION`). Settings and saved clips stay.
5. The page reconnects by itself. **Last update log** shows what happened (`/var/lib/protopanda/update/apply.log`). If boot settings changed, the result tells you to reboot once.

Anyone who can open the page can install an update, so keep the hotspot password private.

## How the Pi flashes the ESP
Also available by hand under **Update → Flash a firmware .bin by hand**:
- **Update (0x10000)**: the file is sent over the normal serial link and the firmware writes it to its spare app slot itself (MD5 checked, about 30 s). No bootloader or BOOT wire is involved, and a bad file is refused while the old firmware keeps running. Needs firmware pp-step6c or later.
- **Full image (0x0)**, or firmware that can't do the above: the bridge holds IO0 low through the BOOT wire (GPIO27), asks the firmware for a chip reset so it lands in the ROM bootloader, flashes with esptool, then restarts it with the watchdog. No reset (EN) wire is needed. A full image also replaces the saved settings (brightness, favourites...).
- **Firmware-only file through the bootloader**: after writing it, the Pi also clears the ESP's "which app slot to boot" record (pp-20261213a and later). Before that fix, a head that had once been updated over the link kept booting its old firmware from the other slot, so a bootloader flash looked like it did nothing.
- **Recovery with only the IO0 wire** (TX, RX, GND and BOOT, no reset): the Pi holds IO0 low and waits up to 60 s for the ESP to restart. A crash or software restart doesn't re-read IO0 on the ESP32-S3, so from pp-20261213a the firmware checks IO0 first thing after any restart that wasn't a power-on and, if the Pi is holding it low, does the chip reset that does land in the bootloader. So a crash-looping firmware can be reflashed from the page. A firmware that hangs without restarting needs the head power-cycled; at power-on the firmware never does this, so a head without the Pi always starts normally.
- **No wires at all**: hold BOOT while powering the board on (or tap RESET if you can reach it), release BOOT, then flash from the page.

Firmware older than pp-step6c can't be flashed over the wires. Flash pp-step6c or later once from a laptop.

## Flash from a laptop
This always works, even when the Pi or the firmware is broken.

### Web flasher (easiest)
1. Open the [ESP web flasher](https://espressif.github.io/esptool-js/) in **Chrome or Edge** on a desktop.
2. Plug the board's **USB-C** port into the computer. If the Pi is wired to the ESP's RX/TX, that's fine, but stop the bridge first (`sudo systemctl stop protopanda`) or unplug the Pi so it doesn't talk on the same line.
3. Click **Connect** and pick the port. If it won't connect, put the ESP in flashing mode: **hold BOOT, tap RESET, release BOOT**, then connect again.
4. Set the address: **0x0** for a `-full.bin`, **0x10000** for an `-update-0x10000.bin`. The web flasher defaults to 0x1000, which is wrong for both.
5. Pick the file, click **Program**, then press RESET when it finishes.

If the board acts strangely after a full image, click **Erase Flash** once, then program the full image again at 0x0.

**Faces gone after flashing a full image?** Releases before pp-20261212e had a `-full.bin` without the face files, and
flashing it at 0x0 wiped them. Flash `protopanda-<version>-faces-littlefs-0xC90000.bin` at **0xC90000** to put them
back. The firmware and your settings are not touched.

### esptool (command line)
```bash
pipx install esptool
# firmware only, keeps settings
esptool --chip esp32s3 -p /dev/ttyACM0 -b 460800 write-flash 0x10000 protopanda-<version>-update-0x10000.bin
# full image, erases settings
esptool --chip esp32s3 -p /dev/ttyACM0 -b 460800 write-flash 0x0 protopanda-<version>-full.bin
# face files only
esptool --chip esp32s3 -p /dev/ttyACM0 -b 460800 write-flash 0xc90000 protopanda-<version>-faces-littlefs-0xC90000.bin
# check the connection
esptool --chip esp32s3 -p /dev/ttyACM0 chip-id
```
The port is `/dev/ttyACM0` or `/dev/ttyUSB0` on Linux, `/dev/cu.usbmodem*` on a Mac, and `COMx` on Windows. To watch the serial log afterwards: `python -m serial.tools.miniterm /dev/ttyACM0 115200`. Firmware with the Pi link prints at 921600 instead.

## Building images yourself
```bash
pio run -e protopanda              # firmware → .pio/build/protopanda/firmware.bin (flash at 0x10000)
pio run -e protopanda -t buildfs   # faces → littlefs.bin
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
The partition table is `default_16MB.csv` (LittleFS at 0xc90000). **Keep the flash mode** (`--flash-mode keep`, DIO). Forcing QIO makes this board boot-loop with `ets_loader.c 78`.

## Making a release
On the branches with PR #2 and later, `.github/workflows/protopanda-release.yml` builds the firmware, makes the bundle and publishes a release. Start it any of these ways:
- Actions tab → **ProtoPanda update bundle** → Run workflow (pick the branch)
- push a tag named `pp-...`
- change the first line of `RELEASE.txt` (the version, such as `pp-20261211a`) and push

By hand: `python3 tools/make_update_bundle.py` (after `pio run -e protopanda`) writes `dist/protopanda-update-<version>.ppu` and `dist/protopanda-pi.tar.gz`.

**Bump `OLED_MENU_VERSION`** in `src/Display/OledMenu.h` for any new firmware. That's what the Pi compares to decide whether to flash the ESP.

The iPhone app has its own workflow (`ios-app.yml`), which publishes the `ios-app-latest` pre-release. See [iphone-app.md](iphone-app.md).
