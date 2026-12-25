# Raspberry Pi companion

A Raspberry Pi Zero 2 W in the head, linked to the ESP over serial. It's optional: the face runs without it. Code is in `pi/` on the PR branches (first in the `protopanda` branch; Wi-Fi manager in #5, faster boot in #4). The most detailed reference is `pi/README.md` on those branches.

## What it gives you
- A control page at **`http://proto.local/`** (hostname set in Raspberry Pi Imager), or **`http://10.42.0.1/`** on the Pi's hotspot.
- An iPhone app at `/app/` and a native `.ipa` (see [iphone-app.md](iphone-app.md)).
- The ESP's **serial log**, live in the page.
- **Media** on the panels, the **radio**, and one-click **updates** of the Pi and the ESP.
- **Flashing the ESP** over the wires, with no laptop.

## Install
1. Flash **Raspberry Pi OS Lite** with Raspberry Pi Imager. In its settings, set the hostname (for example `proto`), a user, your home Wi-Fi, and turn on SSH.
2. Wire the Pi to the ESP (see [hardware.md](hardware.md#raspberry-pi-companion)).
3. Copy the Pi package over from your computer (swap in your user and hostname):
   ```
   scp protopanda-pi.tar.gz ray@proto.local:~
   ```
4. On the Pi:
   ```
   tar xzf protopanda-pi.tar.gz && cd protopanda-pi && sudo bash install.sh
   ```
   Read the output and **write down the hotspot password**. Then, as a separate step, `sudo reboot`.

You only do this once. After that, updates come from the page (see [updating.md](updating.md)).

Get `protopanda-pi.tar.gz` from the [latest release](https://github.com/rayraythegrape/prototracer-protopanda/releases/latest), or build it with `python3 tools/make_update_bundle.py`.

The installer:
- never changes or restarts the Wi-Fi you're connected through, and never reboots by itself
- turns on the GPIO UART (`enable_uart=1`, `dtoverlay=disable-bt`) and removes the serial console from `cmdline.txt`
- keeps the Pi's USB at normal high speed (480 Mbit/s) and removes the old Ethernet hub's settings (`dwc_otg.speed`, `dwc_otg.fiq_fsm_enable`)
- installs ffmpeg and Pillow for media (uploads live in `/var/lib/protopanda/media`)
- sets up the Wi-Fi manager and hotspot, and the faster boot (below)
- is safe to re-run, keeps the hotspot password in `/etc/protopanda.conf`, and logs to `/var/log/protopanda-install.log`

Optional recovery wires: `sudo ESP_EN_GPIO=17 ESP_BOOT_GPIO=27 bash install.sh`. GPIO27 for IO0 is the default.

Check it with `protopanda-status` (page address, Wi-Fi, service, ESP link, media, USB devices). `sudo protopanda-status` also shows the hotspot password and boot timing.

## The web page
Sections, top to bottom:

| Section | What it does |
|---|---|
| Media | Upload and play GIFs, pictures, video and text. Fit/Fill/Stretch, rotate, mirror, Enhance. Save clips onto the head, copy the whole library. **Face & animation files** uploads `animation.json` and `face.json` to the head's SD card |
| Favourites | The four favourite faces, and changing them |
| Faces | Every expression |
| Panels | Brightness, mic mouth, boop, fan. **Colours look wrong?** shows a test card and saves the panel colour order |
| LED strips | Mode, colour and brightness per side |
| Games & remote | Start a game, and an on-screen remote |
| Radio (SDR) | Start/stop, presets, tuning, view, listen. **Planes radar position**: Turns with me, North up, I'm facing north, Recenter |
| Wi-Fi | Signal, saved networks, scan, add/forget/join, ★ priority, hotspot on/off, log (#5) |
| Update | Update from GitHub, install a `.ppu`, last update log, flash a `.bin` by hand |
| Serial log | The ESP's serial output, live |

Taps are protected against spamming: a tapped button shows a spinner and ignores taps until the Pi answers, quick double taps are dropped, and sliders send only the latest value. The bridge also refuses a duplicate command that arrives while the first is still running (#3).

## Wi-Fi and the hotspot (#5)
The Wi-Fi manager (`protopanda_wifi.py`, service `protopanda-wifi`) keeps the Pi reachable:

- **Several saved networks.** Add them in the Wi-Fi section: home, your phone's hotspot, a friend's. It joins the strongest one in range. Tap ★ to prefer one. On an iPhone hotspot, turn on **Maximize Compatibility**, because the Zero 2 W only does 2.4 GHz.
- **Hotspot fallback.** The Pi starts its own **`ProtoPanda`** hotspot right away if nothing is saved, as soon as a scan shows none of your networks (about 6 s), or after 20 s if a saved one is in range but won't connect. On the hotspot, the page is at `http://10.42.0.1/`.
- **Losing Wi-Fi later.** It waits 30 s for the network to come back, tries your other saved networks, then starts the hotspot.
- **Returning automatically.** While nobody is connected to the hotspot, it looks for your networks after 1, 2 and 4 minutes, then every 5 minutes, and switches back by itself. The hotspot disappears for about 10 s each time. With a phone connected it stays put; tap **Look for home Wi-Fi** to switch.
- **Weak signal.** Power saving is off, saved networks retry forever, and it roams to a clearly stronger saved network when the current one drops below 35 %.
- **Second adapter.** Plug a USB Wi-Fi adapter with an antenna into the hub and reboot. Home Wi-Fi then uses it (`wlan1`, much better range), and the hotspot stays up on the built-in Wi-Fi all the time. Pick one with an in-kernel driver, such as MT7610U (Alfa AWUS036ACHM) or MT7612U (AWUS036ACM).
- Settings are in `/etc/protopanda.conf`. Log: `journalctl -u protopanda-wifi -n 50`.

Before #5, the Pi had a simpler fallback that only ran at boot: if home Wi-Fi wasn't found, it started the hotspot.

## Faster boot (#4)
The Pi stays on Raspberry Pi OS Lite, trimmed for a headless head:
- `config.txt` (in a managed `# >>> ProtoPanda: faster boot` block): `initial_turbo=30`, no splash or boot delay, no camera, display or audio probing, KMS display driver commented out.
- `cmdline.txt`: `quiet`.
- Services turned off: wait-online, ModemManager, triggerhappy, bluetooth, keyboard-setup, and the apt, man-db, e2scrub and dpkg-backup timers. cloud-init is skipped after the first boot.
- The hotspot fallback no longer counts as boot time. The journal is capped at 32 MB. The app is precompiled at install, and the radio module loads after the page is up.
- Wi-Fi power saving off, and ffmpeg runs at low priority.

To undo all of it: `sudo FAST_BOOT=0 bash install.sh`. This is remembered for later updates. Check boot time with `sudo protopanda-status`, `systemd-analyze critical-chain` and `systemd-analyze blame | head -15`.

## Serial protocol
One JSON object per line at 921600 baud (older firmware runs at 115200, and the bridge detects it), for example `{"cmd":"face","i":3}`. The ESP answers with lines that start with `#PP ` followed by JSON. Media uses `media.*` operations and binary frame packets on the same link. See `src/Peripherals/PiLink.h` and `pi/media.py`.

## Logs
- `journalctl -u protopanda -f`: the bridge (page, ESP link, flashing)
- `journalctl -u protopanda-wifi`: Wi-Fi and hotspot decisions
- `/var/lib/protopanda/update/apply.log`: the last update
