# ProtoPanda Pi companion

Runs on a Raspberry Pi Zero 2 W inside the head. It talks to the ESP32-S3 over its USB-serial port
(the Proto Panda's CH343 chip, shows up as `/dev/ttyACM0`) and gives you:

- a phone control page at **http://&lt;hostname&gt;.local/** (e.g. `http://proto.local/`): faces, favourites,
  brightness, LED strips, mic, boop, fan, games and a virtual remote
- the ESP's **serial log**, live in the page
- **wireless flashing**: upload a `.bin` on the page and tap *Flash ESP*
- its own **Wi-Fi hotspot** (`ProtoPanda`) when home Wi-Fi is out of range (a few seconds after boot, 20 s at most)

## Wiring
Leave the USB **5 V wire unconnected** so the Pi and the buck converter never back-feed each other.
- **Plug-in:** Pi **USB** port (the inner micro-USB, not PWR) → OTG adapter → ESP board's USB port,
  with a data-only cable or a USB power blocker.
- **Soldered:** a USB hub's upstream D+ (green) → Pi pad **USB_DP**, D− (white) → pad **USB_DM**, GND (black) → Pi **GND**.
  Power the hub's 5 V from the buck, never from a data line. Tested with a VL812 hub; a cheap hub that had 5 V on a
  data line got damaged and shorted D+ to GND.
- USB driver: the stock `dwc_otg` driver with `dwc_otg.speed=1` in `cmdline.txt` (whole bus at USB 1.1 full speed).
  Without it every full/low-speed device behind the hub (the ESP's CH34x, a mouse) failed with error -71.
  The installer sets this and turns off any `dtoverlay=dwc2` line.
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
- The hotspot profile is saved with autoconnect off. A boot service (`protopanda-wifi-fallback`) starts it
  right away if no Wi-Fi is saved, as soon as a scan shows none of your saved networks (about 6 s), or after
  `FALLBACK_WAIT` (20 s) if home Wi-Fi still hasn't connected.
- USB: removes `dtoverlay=dwc2` lines and adds `dwc_otg.speed=1` to `cmdline.txt`.
- Faster boot (skip with `sudo FAST_BOOT=0 bash install.sh`): disables wait-online, ModemManager, triggerhappy and
  apt/man-db timers, skips cloud-init after the first boot (Wi-Fi stays; change it later with `sudo nmtui`),
  and turns off the splash, boot delay and camera/display probing in `config.txt`.
  The web page starts without waiting for the network.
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
- Change the max wait: edit `FALLBACK_WAIT=` in `/etc/protopanda.conf`.
- Boot time: `systemd-analyze` and `systemd-analyze blame | head -15`.

## Flashing from the page
- **Update (0x10000)**: the normal firmware file (`...-update-0x10000.bin`). Keeps settings.
- **Full image (0x0)**: the merged image (`...-full.bin`). Erases saved settings.

## Serial protocol
One JSON object per line at 115200 baud, for example `{"cmd":"face","i":3}`. The ESP answers with lines
starting with `#PP ` followed by JSON (see `PiLink.h` in the firmware).

## Troubleshooting
- `journalctl -u protopanda -f`: bridge log. `journalctl -u protopanda-wifi-fallback`: hotspot decision.
- No `/dev/ttyACM*` / `/dev/ttyUSB*`: check `lsusb` shows the hub and a `1a86:` device (CH34x).
  `dmesg | grep -i usb` showing `error -71` means `dwc_otg.speed=1` is missing from `cmdline.txt`.
  No hub at all means wiring or hub power.
