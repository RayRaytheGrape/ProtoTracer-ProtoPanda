# ProtoPanda iPhone app (.ipa)

A real iPhone app for the head. It finds the Pi by itself (the address you typed, the last one that
worked, `proto.local` on home Wi-Fi, `10.42.0.1` on the Pi's "ProtoPanda" hotspot) and shows the
Pi's phone controls full screen: Face, Media, Games, Radio and More. It talks plain http to the Pi
on the local network, so no HTTPS or certificates are needed.

## What it does
- **Face**: every expression, favourites, brightness, mic mouth and boop, with the head's state live. Shake the phone for a random face.
- **Live**: things made on the phone and sent straight to the panels: a 64×32 **drawing pad** (mirror for both
  eyes, fill, undo, save to the library), the **camera mirror** (selfie or back camera, effects like Comic, Neon,
  Thermal), a **text and emoji scroller** in iOS fonts or rainbow, and a **music visualizer** from the phone's mic.
  Frames go to the Pi over UDP port 5006 (in 4 small chunks so Wi-Fi doesn't fragment them). If none arrive, it
  switches to HTTP (`POST /api/live`) by itself.
- **Convert**: pick a GIF, photo or video and the phone turns it into a 64×32 GIF. You choose fit, colour boost,
  frames per second, length and start point, and see a preview. Then show it live, add it to the Pi's library, play it,
  or save it onto the head. The upload is a few hundred KB instead of the whole video, which matters on the hotspot.
- **Remote**: a touchpad (swipe = arrows, keep holding after a swipe to repeat, tap = OK, long press = Back) or big
  hold-to-repeat buttons, previous/next/random face, brightness, mic, boop, back to the face, the head's own games,
  and tilt to steer.
- **Games**: phone games shown on the visor: Flappy, Pong (vs the computer or a friend on the same phone),
  Dodge, Reaction duel (party game) and Simon. The same page works on the Pi site at `/app/games.html`.
- **Screen** (in Live): mirror the phone's screen onto the visor with the system broadcast button. That's the
  ProtoPanda Screen extension, which shrinks every frame to 64×32 on the phone.
- **Cut out people**: on-phone AI (Vision) removes the background, for the camera mirror and the converter.
- **Updates** (More → Updates): the phone downloads the latest update bundle from GitHub with its own internet
  (mobile data still works on the ProtoPanda hotspot), keeps it, and installs it on the head. One file updates the
  Pi and the ESP. It also tells you when a new app build is out.
- **All**: the Pi's full page for everything else (media library, radio, LEDs, updates, flashing).
- **Siri & Shortcuts** (iOS 16+): "Random face on ProtoPanda", "Change expression on ProtoPanda", plus
  Set Expression, Set Head Brightness, Show Text on Head and Back to the Face actions in the Shortcuts app. They
  run without opening the app, so they work in automations (an NFC tag, a time of day, a Focus mode).

Native parts: its own icon and launch screen, finding the Pi again when you move between home Wi-Fi
and the hotspot, haptic taps, pull to refresh, proper iOS alerts, Photos/camera picker for media,
and other websites (like GitHub) opening in Safari.

Live frames from the phone need the Pi update from the same branch (it opens UDP 5006 and `/api/live`).
The "All" tab comes from the Pi, so Pi updates change it without reinstalling the app.

## Getting the .ipa
GitHub builds it on a Mac for you (`.github/workflows/ios-app.yml`) whenever `ios-app/` changes, or
from the Actions tab → "iPhone app (.ipa)" → Run workflow. The newest one is on the
[ios-app-latest pre-release](../../releases/tag/ios-app-latest). It's unsigned on purpose: the
sideloading tool signs it with your own Apple ID.

## Automatic app updates
Add this source once in SideStore or AltStore (Sources → +), and they update the app on their own after every build:
`https://github.com/RayRaytheGrape/ProtoTracer-ProtoPanda/releases/download/ios-app-latest/source.json`
(More → Updates in the app has buttons that do this).

## ProtoPuppet (test app)
`ProtoPuppet.ipa` is a separate app on the same release. Prop the phone up facing you, and its TrueDepth camera
(Face ID phones) turns your blinks, eyebrows, mouth and smile into a visor face live. It isn't part of the main app,
because the phone can't see your face while you're wearing the head.

## Installing without a Mac or a paid developer account
Any of these works with a free Apple ID:

- **Sideloadly** (Windows or Mac): plug the iPhone into the computer, drop `ProtoPanda.ipa` in,
  enter your Apple ID, Start. On the iPhone: Settings → General → VPN & Device Management → trust
  your Apple ID. On iOS 16+ also turn on Settings → Privacy & Security → Developer Mode (it restarts).
- **AltStore** / **SideStore**: install it once from a computer, then open the .ipa on the phone
  with it. SideStore can re-sign on the phone itself, so you don't need the computer every week.

With a free Apple ID, Apple makes sideloaded apps stop opening after **7 days**; re-sign it with the
same tool (AltStore/SideStore do it in the background when they can). A paid developer account
($99/year) makes that a year, and TestFlight/App Store would remove the step entirely.

The first time it connects, iPhone asks to find devices on your local network: allow it, or it can't
see the Pi (Settings → ProtoPanda → Local Network).

## Building it yourself on a Mac
```
brew install xcodegen
cd ios-app && xcodegen generate && open ProtoPanda.xcodeproj
```
Pick your team under Signing & Capabilities and run it on the phone.
