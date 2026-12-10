# ProtoPanda Pi companion

Runs on a Raspberry Pi Zero 2 W inside the head. It talks to the ESP32-S3 over its USB-serial port
(the Proto Panda's CH343 chip, shows up as `/dev/ttyACM0`) and gives you:

- a phone control page at **http://&lt;hostname&gt;.local/** (e.g. `http://proto.local/`): faces, favourites,
  brightness, LED strips, mic, boop, fan, games and a virtual remote
- the ESP's **serial log**, live in the page
- **wireless flashing**: upload a `.bin` on the page and tap *Flash ESP*
- its own **Wi-Fi hotspot** (`ProtoPanda`) if home Wi-Fi is not up 60 s after boot

## Wiring
Leave the USB **5 V wire unconnected** so the Pi and the buck converter never back-feed each other.
- **Plug-in:** Pi **USB** port (the inner micro-USB, not PWR) → OTG adapter → ESP board's USB port,
  with a data-only cable or a USB power blocker.
- **Soldered:** from a cut USB cable on the ESP side, D+ (green) → Pi pad **USB_DP**, D− (white) → pad **USB_DM**,
  GND (black) → any Pi **GND** pad. The installer forces host mode (`dtoverlay=dwc2,dr_mode=host`).
- Power the Pi from the 5 V buck: the PWR micro-USB, or pin 2 (5 V) and pin 6 (GND).

## Install
1. Flash **Raspberry Pi OS Lite** with Raspberry Pi Imager (hostname, user, home Wi-Fi, SSH enabled).
2. From your computer: `scp protopanda-pi.tar.gz ray@proto.local:~`
3. On the Pi:
   ```
   tar xzf protopanda-pi.tar.gz && cd protopanda-pi && sudo bash install.sh
   ```
   Read the output and write down the hotspot password. **Then**, as a separate step: `sudo reboot`

What the installer does, and doesn't do:
- Never changes or restarts the Wi-Fi you are connected through, and never reboots.
- The hotspot profile is saved with autoconnect off. A boot service (`protopanda-wifi-fallback`)
  waits 60 s and starts the hotspot only if wlan0 has not joined a network.
- Adds `dtoverlay=dwc2,dr_mode=host` under a final `[all]` in `config.txt`
  (the stock `[cm5]` line does not apply to a Pi Zero).
- Logs everything to `/var/log/protopanda-install.log` and keeps going if SSH drops.
- Safe to re-run; keeps the hotspot password (`/etc/protopanda.conf`).

## Check it
```
protopanda-status          # page URL, Wi-Fi, service, USB mode, ESP port, USB devices
sudo protopanda-status     # same, plus the hotspot password
ls /dev/ttyACM*            # the ESP
```

## Using it
- At home: open **http://proto.local/** on any device on the same Wi-Fi.
- Away: join **ProtoPanda** from your phone, then open **http://10.42.0.1/**.
- Stop the hotspot by hand: `sudo nmcli con down protopanda-ap` (home Wi-Fi reconnects on its own or at next boot).
- Change the wait: edit `FALLBACK_WAIT=` in `/etc/protopanda.conf`.

## Flashing from the page
- **Update (0x10000)**: the normal firmware file (`...-update-0x10000.bin`). Keeps settings.
- **Full image (0x0)**: the merged image (`...-full.bin`). Erases saved settings.

## Serial protocol
One JSON object per line at 115200 baud, for example `{"cmd":"face","i":3}`. The ESP answers with lines
starting with `#PP ` followed by JSON (see `PiLink.h` in the firmware).

## Troubleshooting
- `journalctl -u protopanda -f`: bridge log. `journalctl -u protopanda-wifi-fallback`: hotspot decision.
- No `/dev/ttyACM*`: check `lsusb` shows `1a86:55d3` (CH343). If not, check the cable is a data cable and
  that `grep dwc2 /boot/firmware/config.txt` shows `dr_mode=host` in the last `[all]` section.
