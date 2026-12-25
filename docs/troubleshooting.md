# Troubleshooting

Start with the logs: the ESP's serial console (115200 baud over USB, or the **Serial log** on the Pi page), and on the Pi `journalctl -u protopanda -f`.

## ESP and flashing

### The ESP won't enter flashing mode / the flasher can't connect
1. Use the board's **USB-C** port and a cable that carries data. Many cables are charge-only.
2. Put it in flashing mode by hand: **hold BOOT, tap RESET, release BOOT**, then connect.
3. Make sure nothing else holds the serial line:
   - close other serial monitors (Arduino IDE, PlatformIO monitor, another browser tab)
   - if the Pi is wired to RX/TX, stop the bridge (`sudo systemctl stop protopanda`) or unplug the Pi
   - unplug the USB hub splice if the ESP's USB is also wired to the Pi, because two hosts on one USB line can't both talk
4. Check **GPIO45** (the fan pin). It must be LOW at power-on. If a transistor is wired backwards so the fan's 5 V reaches GPIO45, the chip picks the wrong flash voltage and won't boot or connect. With the power off, GPIO45 to GND should read about 10 kΩ (with the pulldown fitted), and GPIO45 to 5 V should read open. With the flat side of a PN2222A facing you, the legs are E, B, C.
5. Strip it back: disconnect the fan wire and the Pi wires, power the ESP from the laptop only, and run `esptool --chip esp32s3 -p <port> chip-id`. If that works, reconnect things one at a time to find the culprit.
6. On Windows, install the CH343 driver if no COM port appears.

### Nothing happens after flashing
The file was probably written at the wrong address. A `-full.bin` goes at **0x0** (the web flasher defaults to 0x1000). An `-update-0x10000.bin` goes at **0x10000**. If in doubt, click **Erase Flash**, then program the full image at 0x0.

### Random solid colours and a boot loop with `ets_loader.c 78`
The image was merged with QIO flash mode. Re-merge with `--flash-mode keep`.

### The buzzer beeps while flashing
That's the hardware: GPIO40 floats in the bootloader. Add 10 kΩ from GPIO40 to GND, or unplug the buzzer.

## Panels and face

| Symptom | Fix |
|---|---|
| Panels dark, the board reboots | Out of internal RAM. Check the `[RAM] ... largestBlock=` lines, and turn off features you don't use |
| Colours swapped (red shows as blue and so on) | Pi page → **Panels → Colours look wrong?** and pick the order the test card shows |
| Dark gradients look banded | 8-bit colour may have fallen back to 6-bit (not enough RAM at boot). The boot log then shows `[HUB75] DMA allocation failed at 8-bit depth, retrying at 6-bit depth` |
| Face FPS dropped after pp-20261212e | The animation object now lives in PSRAM to free ~17 KB of internal RAM (more room for 8-bit colour and Bluetooth). If the face got slower, build with `-D ANIMATION_IN_PSRAM=0` to put it back |
| Phone app's Bluetooth remote says "Waiting for the head" | The head needs firmware pp-20261212e or newer. Check Settings → ProtoPanda → Bluetooth is allowed. Only one phone can be connected over Bluetooth at a time |
| Only one panel lights | Check the chain: board → panel 1 IN, panel 1 OUT → panel 2 IN |
| Panels flicker or the head browns out at full white | Lower the brightness (50 to 60 % on a 5 A buck) and use short, thick power wires |
| OLED upside down | Change `STATUS_DISPLAY_ROTATION` (1 or 3) in `BoardPins.h` |
| Mouth doesn't move, or is always open | Run **Calibrate mic** from the menu |
| Boop doesn't trigger | Check **Settings → Boop** is ON and the `[BOOP]` lines in the log. The signal must hold for 120 ms |
| New faces on the SD card aren't loaded | Card must be **FAT32**, files in `/prototracer/`. Look for `[SD]` lines at boot |
| Fan stops at low speeds | 2-wire fans need slow PWM. Use firmware from step 4c or later; the minimum is 40 % |

## Remote

| Symptom | Fix |
|---|---|
| Remote won't connect | Wait 15 s after boot, wake the remote, and check the `[REMOTE] seen ...` lines. Its name should contain `BLE-M3`, `remote`, `gamepad` or `shutter`, or it must advertise HID |
| Presses do the wrong thing | Every press shows as `[REMOTE] button ...` in the log. The mapping is in [features.md](features.md#remote-main) |

## Pi

### The Pi page shows the ESP offline
1. Look at the Pi page's **Serial log**, or `journalctl -u protopanda -n 50`:
   - `no answer (received nothing at all), trying 115200 baud`: nothing is arriving. Check the wires.
   - `no answer (N bytes of noise)`: something arrives but it's garbled. Usually TX and RX are swapped, GND is missing, or the ESP's USB cable is plugged in and its CH343 chip is fighting the Pi on RX.
   - `ESP not answering at 921600 or 115200 baud`: check TX/RX/GND, and that the ESP is powered and running.
   - `the ESP was stuck in its bootloader (IO0 low at power-on?)`: the bridge restarted it. If it keeps happening, check the IO0 wire.
2. Check the wiring: Pi **pin 8 (TX) → ESP RX**, Pi **pin 10 (RX) → ESP TX**, and **GND to GND**. TX always goes to RX.
3. Run `protopanda-status`. It should show `/dev/serial0 -> /dev/ttyAMA0` and no serial console on it. If not, re-run `sudo bash install.sh` and reboot.
4. Unplug the ESP's USB-C cable from any computer.
5. The ESP firmware must have the Pi link (step 4a or later). Older firmware doesn't answer the Pi. Flash a newer one from a laptop once.
6. If the firmware is crash-looping, the Pi can recover it over the IO0 wire (see [updating.md](updating.md#how-the-pi-flashes-the-esp)).

### Can't reach `proto.local`
- `.local` names don't work on some Android phones and older Windows. Use the Pi's IP address (`protopanda-status` shows it) or `http://10.42.0.1/` on the hotspot.
- The phone must be on the same network as the Pi. If the Pi fell back to its hotspot, join **ProtoPanda** instead.
- The hotspot password is printed by the installer, and `sudo protopanda-status` shows it again.

### Wi-Fi drops or the hotspot keeps appearing (#5)
- `journalctl -u protopanda-wifi -n 50` shows every decision it made.
- An iPhone hotspot needs **Maximize Compatibility** on (2.4 GHz).
- The Zero 2 W's antenna is weak inside a head. A USB Wi-Fi adapter with an antenna on the hub fixes range (see [pi.md](pi.md#wi-fi-and-the-hotspot-5)).
- The hotspot disappears for about 10 s while the Pi looks for home Wi-Fi. That's normal.

### Slow boot
`sudo protopanda-status` shows boot time and the slowest services. `systemd-analyze blame | head -15` has more. The faster boot is in #4. Undo it with `sudo FAST_BOOT=0 bash install.sh`.

## Updates

| Symptom | Fix |
|---|---|
| Update from GitHub says no release, or fails | The Pi needs internet (home Wi-Fi, not the hotspot). Otherwise, install the `.ppu` file by hand |
| Update rolled back | The page didn't come back on the new version, so the old files were restored. **Last update log** says why |
| The ESP wasn't flashed | It only flashes when the firmware version differs. Older firmware than pp-step6c can't be flashed over the wires: flash once from a laptop |
| ESP flash over the wires failed | The old firmware keeps running when an update image is refused. Try again, or use the IO0 wire or a laptop |
| Result says reboot | Boot settings changed. `sudo reboot` once |
| Faces gone after flashing `full.bin` at 0x0 | Flash the release's `-faces-littlefs-0xC90000.bin` at **0xC90000** (see [updating.md](updating.md#flash-from-a-laptop)). From pp-20261212e the `full.bin` includes them |
| OLED box on the page says the firmware can't share its screen | The head runs firmware older than pp-20261212e. Update it (More → Update, or USB) |

## Radio

| Symptom | Fix |
|---|---|
| Only demo signals | The dongle isn't detected. Check `lsusb`, re-run `sudo bash install-sdr.sh` (the V4 needs the rtl-sdr-blog driver) |
| Only demo signals, log says `No module named 'pkg_resources'` | pyrtlsdr needs setuptools older than 81. Re-run `sudo bash install-sdr.sh` (or `install.sh`), which now installs `setuptools<81` |
| Sound stutters | Fixed in pp-20261212e: the dongle is read on its own thread. The **dropped** count on the page should stay near 0. If it climbs, the Pi is overloaded: close other pages or lower the waterfall speed |
| Crackle or hiss that goes away when the panels are off | The head's own noise. Radio -> **Noise test** on that station shows which part makes it (needs head firmware pp-20261224b). Then try Panels: **Face** or **Dark**, and softer **Signals** |
| Everything is a smear of signal | Gain too high. Switch Gain to **Manual** and lower it until the noise floor is dark |
| Stations are a little off frequency | Set **PPM** (try ±1 at a time until a known station is centred) |
| Gain, bookmarks or other radio settings reset after a restart | Fixed in pp-20261212e: they are now saved in `/var/lib/protopanda/sdr.json` (older versions tried `/etc`, which the bridge can't write) |
| Planes are greyed out, sample rate stuck at 250 kS/s | USB is at full speed. Remove `dwc_otg.speed=1` from `cmdline.txt` (re-running `install.sh` does it) and reboot |
| Head browns out with the SDR | Budget: Pi about 0.5 A plus SDR about 0.3 A on top of the panels. Lower the brightness or give the Pi its own supply |

## iPhone app

| Symptom | Fix |
|---|---|
| App can't find the head | Allow **Local Network** in Settings → ProtoPanda, and make sure the phone is on the Pi's network |
| App won't open after a week | Free Apple ID signatures last 7 days. Re-sign with Sideloadly, AltStore or SideStore |
| "Untrusted developer" | Settings → General → VPN & Device Management → trust your Apple ID |
| Developer Mode required | Settings → Privacy & Security → Developer Mode (iOS 16+) |
| Live tab does nothing | The Pi needs the update from the same branch (UDP 5006 and `/api/live`) |
