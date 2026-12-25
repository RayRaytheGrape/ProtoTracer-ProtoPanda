# iPhone app

There are two versions, both in PR #3. The phone has to be on the same network as the Pi (home Wi-Fi or the `ProtoPanda` hotspot), like any remote.

| | Home-screen web app | Native app (`.ipa`) |
|---|---|---|
| Install | Safari → Add to Home Screen | Sideload with Sideloadly, AltStore or SideStore |
| Needs | Nothing | A computer once, and a free Apple ID |
| Expires | Never | Every 7 days with a free Apple ID, unless re-signed |
| Updates | Automatically with the Pi | Install a newer `.ipa` (the "All" tab updates with the Pi) |
| Extras | | Live drawing, camera and music feeds, on-phone converter, haptics, Siri and Shortcuts |

## Home-screen web app
The Pi serves it at **`http://proto.local/app/`** (or `http://10.42.0.1/app/` on the hotspot).
1. Open that address in **Safari**. Only Safari can add apps to the iPhone home screen.
2. Tap **Share → Add to Home Screen → Add**.
3. Open **ProtoPanda** from the home screen. It runs full screen with its own icon.

Tabs:
- **Face**: live view of the head's OLED with its menu buttons (head firmware pp-20261212e or newer), expressions with search, favourites, saved Looks, Shuffle, brightness, mic, boop, head motion
- **Media**: upload from Photos with progress, play, save to the head, rotate, mirror, Enhance, scrolling text with quick phrases, clips on the head
- **Play**: phone games on the visor (Den Crawl 3D, Night Drive, Star Patrol, Fluff Run, Rocks and the classics) steered by touch, tilt or your head, plus the on-head games and a remote pad
- **Radio**: waterfall with tap-to-tune, listen, S-meter, manual gain, squelch, PPM, AGC, bias tee, bookmarks and scan, panel view settings
- **More**: LED strips, fan, Pi health and reboot/shut down, restart the head, Wi-Fi (#5), Update from GitHub or `.ppu`, colour test, log

It reconnects when you come back to it (iOS freezes background web apps) and shows a banner while the head can't be reached. The full page at `http://proto.local/` is still there for flashing by hand and face files.

## Native app (`.ipa`)
Source in `ios-app/` (SwiftUI). It finds the Pi by itself: the address you typed, the last one that worked, `proto.local`, then `10.42.0.1`.

- **Face**: every expression, favourites, brightness, mic and boop, with the head's state live. Shake the phone for a random face.
- **Live**, sent straight to the panels:
  - a 64x32 **drawing pad** (mirror for both eyes, fill, undo, save to the library)
  - the **camera mirror** (selfie or back camera, effects like Comic, Neon, Thermal)
  - a **text and emoji scroller** in iOS fonts or rainbow
  - a **music visualizer** from the phone's mic

  Frames go to the Pi over UDP port 5006 in four 1536-byte chunks. If none arrive, it switches to HTTP (`POST /api/live`) by itself.
- **Convert**: turn a GIF, photo or video into a 64x32 GIF on the phone (fit, colour boost, fps, length, start point), then show it live, add it to the library, play it, or save it onto the head. Uploads are a few hundred KB instead of a whole video, which helps on the hotspot.
- **Remote**: games and the remote pad with haptics. Tilt the phone to steer.
- **All**: the Pi's full page, for everything else.
- **Bluetooth remote** (head firmware pp-20261212e or newer): the phone also talks to the head's ESP32 directly
  over Bluetooth, with no Wi-Fi, Pi or hotspot. If the Pi can't be reached, the app opens a Bluetooth remote
  (faces, favourites, brightness, mic, boop, fan, LED strips, the OLED menu buttons) instead of "Can't find your
  head", keeps looking for the Pi every 20 s, and goes back to Wi-Fi when it answers. Face taps on the normal
  screens also go over Bluetooth when Wi-Fi drops. It reconnects on its own when you come back in range (about
  10 m). It's also under More → Bluetooth remote. Media, the radio and updates need Wi-Fi. Restarts and firmware
  writes are never accepted over Bluetooth, since anyone nearby can connect.
- **Radar position**: the app gives the radio's planes radar your phone's location (Radio → Planes radar →
  *Use this phone* or *Follow me*). Follow me carries on with the phone locked (iOS shows its
  location sign): every 50 m or 5 minutes, straight to the Pi. Swiping the app away stops it until you open it again.
- **Siri and Shortcuts** (iOS 16+): Set Expression, Random Expression, Set Head Brightness, Show Text on Head and Back to the Face, plus phrases like "Random face on ProtoPanda". They run without opening the app, so they work in automations (an NFC tag, a time of day, a Focus mode).

Live frames need the Pi update from the same branch, which opens UDP 5006 and `/api/live`.

The app's web tabs show the Pi's own pages (`/app/` and `/app/games.html`), so the OLED view, the new games and the
radio controls arrive with a Pi update, with no new `.ipa`. Only the native parts (colours, drawing pad, camera,
converter, Shortcuts) need a newer `.ipa`.

### Get the `.ipa`
GitHub builds it on a Mac runner (`.github/workflows/ios-app.yml`) whenever `ios-app/` changes, or from Actions → **iPhone app (.ipa)** → Run workflow. It only publishes when the build succeeds. The newest build is on the **[ios-app-latest](https://github.com/rayraythegrape/prototracer-protopanda/releases/tag/ios-app-latest)** pre-release as `ProtoPanda.ipa`. It's unsigned on purpose: the sideloading tool signs it with your own Apple ID.

### Install with Sideloadly (Windows or Mac)
1. Install [Sideloadly](https://sideloadly.io/) and plug the iPhone into the computer.
2. Drag `ProtoPanda.ipa` in, enter your Apple ID, and click **Start**.
3. On the iPhone: **Settings → General → VPN & Device Management**, and trust your Apple ID.
4. On iOS 16 or later, also turn on **Settings → Privacy & Security → Developer Mode** (the phone restarts).

### Install with SideStore or AltStore
Install SideStore or AltStore once from a computer, then open the `.ipa` with it on the phone. **SideStore** can re-sign apps on the phone itself, so you don't need the computer every week.

### The 7-day limit
With a free Apple ID, Apple stops sideloaded apps from opening after 7 days. Re-sign with the same tool (AltStore and SideStore do it in the background when they can). A paid developer account ($99 a year) makes it a year, and TestFlight or the App Store would remove the step.

### First launch
iOS asks to find devices on your local network. Allow it, or the app can't see the Pi. You can change it later in **Settings → ProtoPanda → Local Network**.

### Build it yourself on a Mac
```
brew install xcodegen
cd ios-app && xcodegen generate && open ProtoPanda.xcodeproj
```
Pick your team under Signing & Capabilities and run it on the phone.

## Status
The `.ipa` builds on GitHub's macOS runners (build 4 is on `ios-app-latest`). Neither version has been tried on a real iPhone with the head yet. The web app was tested with iPhone 13 emulation.
