# ProtoPanda Pi companion

Runs on a Raspberry Pi Zero 2 W inside the head. It talks to the ESP32-S3 over USB and gives you:

- a phone control page at **http://protopanda.local/**: faces, favourites, brightness, LED strips, mic, boop, fan, games and a virtual remote
- the ESP's **serial log**, live in the page
- **wireless flashing**: upload a `.bin` on the page and tap *Flash ESP*
- its own **Wi-Fi hotspot** (`ProtoPanda`) when your home Wi-Fi is out of range

## Wiring
Either way, leave the USB **5 V wire unconnected** so the Pi and the buck converter never back-feed each other.
- **Plug-in:** Pi **USB** port (the inner micro-USB, not PWR) → OTG adapter → small USB hub → ESP board's USB port,
  with a data-only cable or a USB power blocker.
- **Soldered:** from a cut USB cable on the ESP side, D+ (green) → Pi pad **USB_DP**, D− (white) → pad **USB_DM**,
  GND (black) → any Pi **GND** pad. Don't swap D+ and D−. `install.sh` forces host mode (`dtoverlay=dwc2,dr_mode=host`),
  since no OTG adapter grounds the ID pin. The RTL-SDR will later need a small hub spliced in on these lines.
- Power the Pi from the 5 V buck: the PWR micro-USB, or pin 2 (5 V) and pin 6 (GND).

## Install
1. Flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. In its settings set hostname `protopanda`,
   a user, your home Wi-Fi, and enable SSH.
2. Copy this `pi/` folder to the Pi, for example from your computer:
   `scp -r pi ray@protopanda.local:~/protopanda-pi`
3. On the Pi:
   ```
   cd ~/protopanda-pi
   sudo ./install.sh
   sudo reboot
   ```
   The installer prints the hotspot password (also kept in `/etc/protopanda.conf`).

## Using it
- At home: open **http://protopanda.local/** on any device on the same Wi-Fi.
- Away: join the **ProtoPanda** Wi-Fi from your phone, then open **http://protopanda.local/** or **http://10.42.0.1/**.
  The Pi picks home Wi-Fi at boot when it is in range, otherwise the hotspot.
- Add the page to your iPhone home screen (Share → Add to Home Screen) and it opens like an app.

## Flashing from the page
- **Update (0x10000)**: the normal firmware file (`...-update-0x10000.bin`). Keeps settings and best scores.
- **Full image (0x0)**: the merged image (`...-full.bin`). Erases saved settings; only for first installs or when the faces changed.

## Serial protocol
One JSON object per line at 115200 baud, for example `{"cmd":"face","i":3}`. The ESP answers with lines that start
with `#PP ` followed by JSON. All commands are listed at the top of `src/Peripherals/PiLink.h`.

## Troubleshooting
- `journalctl -u protopanda -f` shows the bridge log.
- "cannot open serial port: Permission denied": log out and back in after installing (dialout group), or reboot.
- Page says offline: check the USB cable is a data cable and `ls /dev/ttyACM*` shows the ESP.
