# ProtoPanda Pi companion

Runs on a Raspberry Pi Zero 2 W inside the head. It talks to the ESP32-S3 over the Pi's GPIO UART
(`/dev/serial0`, soldered to the Proto Panda's RX/TX pads; a USB-serial cable still works as a fallback) and gives you:

- a phone control page at **http://&lt;hostname&gt;.local/** (e.g. `http://proto.local/`): faces, favourites,
  brightness, LED strips, mic, boop, fan, games and a virtual remote
- the ESP's **serial log**, live in the page
- **media on the panels**: GIFs, pictures, videos and scrolling text, played from the Pi or saved onto the
  head (its SD card, or flash without a card) so they loop with the Pi off
- **live frames** from other programs (e.g. the SDR display): UDP datagrams to `127.0.0.1:5005`, each exactly
  6144 bytes = 64x32 RGB24, top-left first; the face comes back 2.5 s after the last one
- **face/animation files** copied onto the head's SD card from the page
- **one-click updates** of the Pi app and the ESP firmware, from GitHub or an uploaded `.ppu` file (see *Updates*)
- **wireless flashing**: upload a `.bin` on the page and tap *Flash ESP* (works over the RX/TX wires)
- **Wi-Fi that copes with a weak signal**: several saved networks (home, your phone's hotspot...), the strongest one wins,
  its own **hotspot** (`ProtoPanda`) within seconds when none is in range, and back to home Wi-Fi by itself (see *Wi-Fi*)

## Wiring
- **ESP link (UART):** Pi **GPIO14 / TXD (pin 8)** → Proto Panda **RX**, Pi **GPIO15 / RXD (pin 10)** → Proto Panda **TX**,
  **GND → GND**. Both sides are 3.3 V. Leave the board's USB cable unplugged so its CH343 chip stays unpowered and
  doesn't fight the Pi on the RX line.
- **Optional recovery wires** (only needed if a bad firmware stops answering): Pi **GPIO17 (pin 11)** → ESP **EN**,
  Pi **GPIO27 (pin 13)** → ESP **IO0**. Install with `sudo ESP_EN_GPIO=17 ESP_BOOT_GPIO=27 bash install.sh`.
  The bridge only ever pulls them low or lets go (never drives them high; idle they are inputs with the Pi's pull-up), so the board's buttons still work.
  With only the IO0 wire (the installer default: GPIO27, pin 13), the Pi holds IO0 low and catches the next
  crash/watchdog reboot (up to 30 s), so a crash-looping firmware recovers by itself; a hung one needs a power-cycle
  of the head while the flash is waiting. Without any wire: hold BOOT, tap RESET, release BOOT, then flash from the page.
- **USB** stays at normal high speed (480 Mbit/s) for the SDR; the installer removes the old Ethernet hub's workarounds,
  `dwc_otg.speed=1` and `dwc_otg.fiq_fsm_enable=0`.
- Power the Pi from the 5 V buck: the PWR micro-USB, or pin 2 (5 V) and pin 6 (GND).

## Install
1. Flash **Raspberry Pi OS Lite** with Raspberry Pi Imager (hostname, user, home Wi-Fi, SSH enabled).
2. From your computer: `scp protopanda-pi.tar.gz ray@proto.local:~`
3. On the Pi:
   ```
   tar xzf protopanda-pi.tar.gz && cd protopanda-pi && sudo bash install.sh
   ```
   Read the output and write down the hotspot password. **Then**, as a separate step: `sudo reboot`

That manual install is only needed once. After it, updates come from the page (see *Updates* below).

What the installer does, and doesn't do:
- Never changes or restarts the Wi-Fi you are connected through, and never reboots.
- The hotspot profile is saved with autoconnect off; the Wi-Fi manager (`protopanda-wifi`) decides when it runs (see *Wi-Fi*).
- UART: adds `enable_uart=1` and `dtoverlay=disable-bt` to `config.txt` (the Pi's own Bluetooth is turned off so
  the full UART is free), removes the serial console and the old USB hub settings from `cmdline.txt`.
- Installs ffmpeg and Pillow for media; uploaded files live in `/var/lib/protopanda/media`.
- Faster boot and a snappier page (turn off with `sudo FAST_BOOT=0 bash install.sh`, which also puts every
  default back and is remembered for later updates):
  - services nothing here needs: wait-online, ModemManager, triggerhappy, bluetooth (the radio is already off
    for the UART), keyboard-setup, and the apt/man-db/e2scrub/dpkg-backup timers; cloud-init is skipped after
    the first boot (Wi-Fi stays; change it later with `sudo nmtui`)
  - `config.txt`: `initial_turbo=30` (full clock while booting), no splash or boot delay, no camera/display/audio
    probing, and the KMS display driver commented out (the head has no screen; HDMI still shows a console)
  - `cmdline.txt`: `quiet` (the kernel stops printing every line to the screen console)
  - the hotspot fallback no longer counts as "boot not finished" while it waits for home Wi-Fi
  - Wi-Fi power saving off (the page and live media stop lagging; about 30 mA), journal capped at 32 MB
  - the Python app is precompiled at install, and the radio module (numpy) loads after the page is up
  - ffmpeg conversions run at low priority so they never starve the serial link or the page
  The web page starts without waiting for the network.
- Logs everything to `/var/log/protopanda-install.log` and keeps going if SSH drops.
- Safe to re-run; keeps the hotspot password (`/etc/protopanda.conf`).

## Check it
```
protopanda-status          # page URL, Wi-Fi, service, ESP link, media, USB devices
sudo protopanda-status     # same, plus the hotspot password
```

## Using it
- At home: open **http://proto.local/** on any device on the same Wi-Fi.
- Away: join **ProtoPanda** from your phone, then open **http://10.42.0.1/**.
- Wi-Fi networks, signal and the hotspot: the **Wi-Fi** section (page, and More in the app).
- Boot time: `sudo protopanda-status` shows the total, when the bridge came up and the slowest services.
  More detail: `systemd-analyze critical-chain` and `systemd-analyze blame | head -15`.

## Wi-Fi
The Wi-Fi manager (`protopanda_wifi.py`, service `protopanda-wifi`) keeps the Pi reachable:
- **Saved networks**: add them on the page (Wi-Fi section): home, your phone's hotspot, a friend's. It joins the
  strongest one in range; tap ★ to prefer one over the others. On an iPhone hotspot turn on **Maximize Compatibility**
  (the Pi Zero 2 W only does 2.4 GHz).
- **Boot**: hotspot right away if nothing is saved, as soon as a scan shows none of your networks (~6 s), or after
  `FALLBACK_WAIT` (20 s) if a saved one is in range but won't connect.
- **Signal lost later**: waits `LOST_WAIT` (30 s) for it to come back, tries the other saved networks, then the hotspot.
- **On the hotspot**: while nobody is connected to it, it looks for your networks after 1, 2, 4 then every 5 minutes
  (`PROBE_MIN`/`PROBE_MAX`; the hotspot vanishes for ~10 s each time) and switches back by itself. With a phone on the
  hotspot it stays put; tap *Look for home Wi-Fi* to switch.
- **Weak link**: Wi-Fi power saving is off, saved networks retry forever, and it moves to another saved network
  that is clearly stronger when the current one drops below 35 %.
- **Second adapter**: plug a USB Wi-Fi adapter with an antenna into the hub and reboot. Home Wi-Fi then goes through
  it (`wlan1`, much better range) and the hotspot stays on the built-in Wi-Fi all the time, so the page is always
  reachable. Pick one with an in-kernel Linux driver, for example MT7610U (Alfa AWUS036ACHM) or MT7612U (AWUS036ACM).
- Settings live in `/etc/protopanda.conf`; log: `journalctl -u protopanda-wifi -n 50`.

## iPhone app
The Pi serves an app made for phones at **http://proto.local/app/** (or **http://10.42.0.1/app/** on the hotspot).
To put it on the home screen:
1. Open that address in **Safari** (not Chrome; only Safari can add apps on iPhone).
2. Tap the **Share** button, then **Add to Home Screen**, then **Add**.
3. Open **ProtoPanda** from the home screen: it runs full screen with its own icon, tabs for Face, Media,
   Play, Radio and More, and reconnects by itself when you come back to it.

What's in it:
- **Face**: a live copy of the head's OLED screen with the menu buttons under it (needs head firmware
  pp-20261212e or newer), favourites, expressions with search, **Looks** (face + brightness + LEDs + fan saved
  under a name, kept on the Pi so every phone sees them), **Shuffle** (a random face every 15 s to 15 min, from
  faces you pick; it pauses while a game, clip or the radio is on the panels), mic, boop and head motion.
- **Play**: phone games drawn at 64x32 and shown on the visor: Den Crawl 3D (raycast maze), Night Drive (3D
  racer), Star Patrol (waves and bosses), Fluff Run, Rocks, Flappy, Pong, Dodge, Duel and Simon. Steer by touch,
  by tilting the phone, or with your own head (the head's motion sensor). Plus the on-head games and remote.
- **Radio**: see [Radio](#radio-sdr).
- **More**: LED strips, fan, Pi health (temperature, load, RAM, SD space, uptime, under-voltage warnings),
  restart the app, reboot or shut down the Pi, restart the head, Wi-Fi, updates, colour test and the log.

No App Store, Mac or paid developer account needed, and it never expires. It updates itself whenever the Pi
is updated (the Pi serves the newest version). It needs the phone on the Pi's network to do anything, like
any remote would. The full page at http://proto.local/ is still there for manual flashing and face files.

### Spam taps
Both the app and the full page keep one request per button: a tapped button shows a spinner and ignores
taps until the Pi answers, quick double taps are dropped, and sliders send only the latest value.
The bridge also protects itself (`RequestGate` in `protopanda_bridge.py`): the same command arriving again
while the first is still running is answered "busy", a repeat within 0.35 s gets the first answer back
without being sent to the ESP again, and app retries carry an `X-Req-Id` so a retried tap never runs twice.
Remote/game buttons are exempt, so three presses of ▶ are still three moves. Firmware flashing, clip
copying, radio start/stop and clip loading are also claimed atomically, so two taps can never start two.
Check it with `python3 pi/tests/test_spam_taps.py` (needs pyserial and Pillow).

## Media
- **Fit / Fill / Stretch** chooses how pictures and videos are squeezed into the 64x32 panels.
- **0° / 90° / 180° / 270° / Mirror** turns everything the Pi shows (files, text, live feeds); it is remembered,
  applied while converting (no extra work per frame for files), and baked into clips you save to the head.
- ▶ streams from the Pi (about 20 fps for busy video at 921600 baud, more for simple graphics).
- ⇩ saves onto the head: up to 48 clips on the SD card (8 MB each) or 8 in flash (1 MB each). Videos are converted at
  15 fps and trimmed to fit. Saved clips are listed under *On the head* with the built-in ones.
- Back, Left or Right on the remote (on the home screen) returns to the face.

## Media look and the head's SD card
- **Enhance** (on by default, next to the rotate buttons): a bit more saturation and contrast, a light sharpen,
  near-black pushed to black, and an ordered dither so gradients don't band. Small sources (pixel art,
  sprites up to 128x64) are scaled with hard edges. Turn it off for already-tuned 64x32 art.
- **Scaling for LEDs:** with numpy installed (`install.sh` adds it), pictures and video are shrunk in linear light
  (the way LEDs mix light) from a 4x (pictures) or 3x (video) larger size. Thin bright lines, stars and text stay
  visible instead of turning to mush, and colour boost goes to dull colours more than already-bright ones, so skin
  doesn't go orange. Video also gets a light shimmer filter: pixels that barely change are held steady, so
  flat areas don't crawl. Without numpy it falls back to the old scaling.
- **Copy whole library to the head** saves everything that isn't on the head yet, so it all plays with the Pi off.
- The head's SD card must be **FAT32** (exFAT isn't supported by the firmware). Cards up to 32 GB format as FAT32
  normally; for bigger ones use a FAT32 formatter. Clips go in `/media`, faces in `/prototracer/`.

## Games on the Pi
The Pi can run games itself and show them on the visor at 64x32 (`pigames/`, full guide in
[docs/pi-games.md](../docs/pi-games.md)):
- **Console games** from your own ROM files (NES, Game Boy / Color, Game Boy Advance, Master System / Game Gear,
  Mega Drive / Genesis, SNES) through libretro emulator cores. `install.sh` installs the cores apt has when the Pi
  is online; `protopanda-status` lists them. Upload a ROM (or a .zip with one ROM) on the games page. No ROMs
  are included: use your own cartridge dumps or homebrew.
- **Game packs**: small Python games written for the visor (a folder or .zip with `game.py`). Three come built in.
  Packs run as Python code with the bridge's permissions, so only install packs you trust.
- **Fit / Fill / Zoom** picks how a console screen fits the panels (**Follow** keeps a close-up on your character). Battery saves are kept in
  `/var/lib/protopanda/pigames/saves`.
- Controls come from the phone (page, app, or a Bluetooth/USB controller paired with the phone): `POST
  /api/pigames/input` or UDP port 5007. The emulator runs in its own process, on its own CPU core.
- The on-screen **game pad** fills the screen with its buttons at the bottom; the gear sets size and height, and the
  d-pad moves to wherever your left thumb lands. The same pad plays the head's own games.
- With head firmware pp-20261222a or later only the changed parts of each picture are sent to the head, so games
  can run at up to 60 pictures a second instead of about 20.
- Check it with `python3 pi/tests/test_pigames.py` (and `test_delta.py`, `test_radio.py`, `test_decoders.py`).

## Updates (one click)
Open the page, go to **Update**:
- **Update from GitHub** (Pi online, e.g. on home Wi-Fi): downloads the newest release of
  `rayraythegrape/prototracer-protopanda` and installs it.
- **No internet** (on the hotspot): on your phone, download the `.ppu` file from the releases page (the link is
  in the Update section), join the hotspot, pick the file under Update and tap *Install this file*.
  An old `protopanda-pi.tar.gz` or a plain firmware `.bin` works there too.

One `.ppu` bundle holds the Pi app and the ESP firmware. The Pi installs its own part first (quick: no apt or pip
unless something is missing), checks the page comes back with the new version and puts the old files back if it
doesn't. Then it flashes the ESP over the RX/TX wires, but only if the ESP reports a different firmware version, so
settings and saved clips stay. The page reconnects by itself; *Last update log* shows what happened
(`/var/lib/protopanda/update/apply.log`). If boot settings changed, the result says to reboot once.

How it works: the bridge (normal user) checks the file and drops it at `/var/lib/protopanda/update/pending.ppu`;
`protopanda-update.path` starts the root updater (`/usr/local/sbin/protopanda-apply-update`), which runs the bundle's
`install.sh` with `PP_UPDATE=1`. Anyone who can open the page can install an update, the same as flashing the ESP,
so keep the hotspot password private.

Making a release: run the **ProtoPanda update bundle** workflow in the repo's Actions tab, or push a tag named
`pp-...`, or change `RELEASE.txt` at the repo root and push; it builds the firmware, makes the bundle and publishes the release. By hand:
`python3 tools/make_update_bundle.py` (after `pio run -e protopanda`) writes `dist/protopanda-update-<version>.ppu`
and `dist/protopanda-pi.tar.gz`. Bump `OLED_MENU_VERSION` for new firmware: that's what the Pi compares.

## Flashing from the page
- **Update (0x10000)**: the normal firmware file (`...-update-0x10000.bin`). Keeps settings.
- **Full image (0x0)**: the merged image (`...-full.bin`). Erases saved settings.
- **Update** over the UART (pp-step6c and later): the file is sent over the normal link and written to the spare
  app slot by the firmware itself (MD5 checked, ~30 s). No bootloader or BOOT wire involved; a bad file is refused
  and the old firmware keeps running.
- **Full image**, or firmware that can't do the above: the bridge holds IO0 low (BOOT wire, GPIO27), asks the
  firmware to do a chip reset so it lands in the ROM bootloader, flashes with esptool, then restarts it.
  Firmware older than pp-step6c can't do either over the wires; flash pp-step6c once by USB.

## Serial protocol
One JSON object per line at 921600 baud (older firmware: 115200, the bridge detects it), for example
`{"cmd":"face","i":3}`. The ESP answers with lines starting with `#PP ` followed by JSON. Media uses `media.*` ops
and binary frame packets on the same line (see `PiLink.h` and `media.py`).

## Troubleshooting
- `journalctl -u protopanda -f`: bridge log. `journalctl -u protopanda-wifi`: Wi-Fi and hotspot decisions.
- Page says offline: `protopanda-status` should show `/dev/serial0 -> /dev/ttyAMA0` and no console on it.
  Check TX/RX aren't swapped and GND is connected. The log shows `trying 115200 baud` while it looks for older firmware.

## Radio (SDR)
Plug an RTL-SDR dongle (an RTL-SDR Blog V4 works well) into a free hub port, then on the Pi:
```
cd protopanda-pi && sudo bash install-sdr.sh
```
This builds the rtl-sdr-blog driver, adds numpy and pyrtlsdr, and optionally installs dump1090 for planes.
Open **Radio** on the page:
- **Views on the panels:** spectrum and waterfall together, waterfall only, bars, or a planes radar.
  Colours: rainbow, fire, ice, cyan. You can also set zoom, contrast and scroll speed, or choose *Page only* to keep the face on.
- **OLED:** while the radio runs, the Home screen shows the frequency, mode, signal strength and a mini spectrum.
- **Listen:** FM, NFM, AM, USB, LSB or CW (Morse) plays in the phone's browser, with a volume slider.
- **Station name and song text** (RDS) show by themselves on FM, on the page and the right panel.
- **Pagers:** reads POCSAG (512/1200/2400) and FLEX (1600 to 6400 bit/s) as text into a message list. It keeps reading
  while nobody listens. Messages are only kept in memory (the last 200). "Newest on the right panel" is off by
  default. Pager texts can be about real people, and receiving ones that aren't meant for you is restricted in some
  countries, including the US; the ham network DAPNET (439.9875 MHz, mostly Europe) is a good one to try.
- **Weather alerts** (US/Canada): tuned to a weather radio channel (162.4 to 162.55 MHz, NFM), alert headers show
  up in the message list and blink on the right panel. Don't rely on it for your safety.
- **Waterfall on the page:** a sharp 256-column waterfall with an S-meter. Tap a signal to tune to it.
- **Gain:** *Auto* or *Manual*. Manual uses the dongle's real gain steps (0 to ~50 dB). Start around 30 dB, go up
  for weak signals and down if strong stations smear across the waterfall.
- **Squelch:** mutes the sound until a signal is that many dB above the noise.
- **PPM:** corrects the dongle's crystal if stations sit slightly off frequency. **Digital AGC** helps weak AM/NFM.
  **Bias tee** puts 4.5 V on the antenna socket for an LNA or active antenna only. **HF below 24 MHz** uses direct
  sampling on a V3; a V4 does HF by itself.
- **Bookmarks and scan:** ★ saves the frequency and sound mode. *Scan* steps through your bookmarks (or the presets),
  stops on anything above the squelch (or 12 dB), stays 2.5 s after it goes quiet, then moves on. Each channel
  plays in its own sound mode. *Skip* moves on straight away.
- **Presets:** FM radio, airband, NOAA weather, marine, ham bands, the space station, ham pagers, CB, shortwave, 433 MHz, PMR446 and ADS-B planes.
- Radio settings and bookmarks are kept in `/var/lib/protopanda/sdr.json`.
- With no dongle plugged in, it shows demo signals so you can try the views.

With the ESP on the GPIO UART the USB bus runs at 480 Mbit/s and everything works, planes included. If `dwc_otg.speed=1` is still set (ESP on USB), the dongle is held to 250 kHz and planes are off.
Panel frames use the media player's path (UDP 127.0.0.1:5005, 64x32 RGB24). The face comes back about 2.5 s after you stop the radio.

### Radar position (from the phone)
The radar needs to know where the head is. On the phone page (Radio → Planes radar) or the full page (Radar):
- **Use this phone** (full page: **Use my location**) sends the position once; **Follow me** keeps sending it.
  The iPhone app sends its GPS straight to the Pi, also with the phone locked: every 50 m or 5 minutes. If the head
  doesn't answer for 15 minutes it rests until you open the app. In a browser it only works while the page is open.
- Or paste coordinates or a maps link ("42.67, -83.21" or a Google/Apple Maps link) and press Set.
- The native iPhone app gives the location itself. A browser only shares location over https, so on
  `http://proto.local` use the app or paste coordinates.
- **Find me by Wi-Fi** (off by default) is the backup for when the phone goes quiet: the Pi sends the addresses and strengths of the Wi-Fi
  routers around it (not their names) to [beaconDB](https://beacondb.net) and gets a position back, usually within a
  street or so. It looks every 3 minutes while the planes radar is on and asks again only when the networks around
  you changed. It needs internet, so it can't work while the Pi is its own hotspot; the last position stays then. A
  position from your phone (last 15 minutes) or typed in wins. A Google Geolocation API key is optional and is
  never shown again after saving.
- Changing the position doesn't restart the radio or the plane decoder. It is saved in `sdr.json`.

### Station details on the right panel
While listening (waterfall, spectrum or both), the right panel shows the frequency in big digits, the
sound mode, the bookmark or scan channel name, MUTED when the squelch is closed, and a signal meter.
Same switch as the radar: "Right panel: Plane details / Radar too".

### Text across both panels
"Across both panels" (next to the text box on the Media tab) scrolls text over both panels as one
wide sign. If the words come out in the wrong order on your head, tick "Swap sides" (remembered).
Needs head firmware pp-20261213a; older firmware shows the normal one-panel scroller.

### Radar on one panel, plane details on the other
With head firmware pp-20261213a or later, the radar shows on the left panel and the right panel shows
the nearest planes one at a time (every 4 s): callsign, altitude (with a climb/descend arrow), speed,
heading, distance and direction from you, and the squawk (red for emergencies). The plane being described
blinks white on the radar. Distances need your position (see above). Switch it with
Radio -> Planes radar -> "Right panel: Plane details / Radar too". Older firmware shows the radar on both.

### Radar and the head sensor (MPU6050)
With an MPU6050 in the head (wiring in PROTOPANDA.md), the ESP sends its heading and the planes radar turns with your
head: the top of the radar is where you are looking, and a red N marks north. Under "Planes radar position":
"Turns with me" / "North up", "I'm facing north" (face north, press once) and "Recenter". The heading comes from
the gyro only, so press "I'm facing north" again if it has drifted.

