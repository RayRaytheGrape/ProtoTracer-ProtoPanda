# ProtoPanda iPhone app (.ipa)

A real iPhone app for the head. It finds the Pi by itself (the address you typed, the last one that
worked, `proto.local` on home Wi-Fi, `10.42.0.1` on the Pi's "ProtoPanda" hotspot) and shows the
Pi's phone controls full screen: Face, Media, Games, Radio and More. It talks plain http to the Pi
on the local network, so no HTTPS or certificates are needed.

Native parts: its own icon and launch screen, finding the Pi again when you move between home Wi-Fi
and the hotspot, haptic taps, pull to refresh, proper iOS alerts, Photos/camera picker for media,
and other websites (like GitHub) opening in Safari.

The controls themselves come from the Pi (`pi/web/app/`), so every Pi update updates the app too,
without reinstalling. A Pi that hasn't been updated yet gets its full page instead.

## Getting the .ipa
GitHub builds it on a Mac for you (`.github/workflows/ios-app.yml`) whenever `ios-app/` changes, or
from the Actions tab → "iPhone app (.ipa)" → Run workflow. The newest one is on the
[ios-app-latest pre-release](../../releases/tag/ios-app-latest). It's unsigned on purpose: the
sideloading tool signs it with your own Apple ID.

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
