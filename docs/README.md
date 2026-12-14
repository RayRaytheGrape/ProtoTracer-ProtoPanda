# Documentation

## Guides
| Guide | What's in it |
|---|---|
| [hardware.md](hardware.md) | Parts, ESP32-S3 pinout, HUB75 panels, OLED, SD card, fan, power, wiring the Pi to the ESP |
| [imu.md](imu.md) | MPU6050 / MPU9250: wiring, mounting, calibration, compass status |
| [features.md](features.md) | Faces and expressions, editing faces, OLED menu, remote, media, 8-bit colour, games, radio, motion, radar |
| [pi.md](pi.md) | Pi companion: install, web page, Wi-Fi and hotspot, faster boot, serial protocol |
| [updating.md](updating.md) | One-click `.ppu` updates, Update from GitHub, flashing from a laptop, making releases |
| [iphone-app.md](iphone-app.md) | Home-screen web app and the native `.ipa` (Sideloadly, AltStore, SideStore) |
| [pi-games.md](pi-games.md) | Games on the Pi: old console games (your own ROM files) and game packs, writing your own |
| [troubleshooting.md](troubleshooting.md) | Symptoms and fixes for the ESP, panels, Pi, Wi-Fi, updates and the app |
| [upstream-readme.md](upstream-readme.md) | The original README of the ESP32-S3 port |

The other files in this folder are engineering notes from the upstream ESP32-S3 port (rendering, memory, BLE and optimisation reviews). They describe the renderer, not the Proto Panda build.

## Where each feature lives

Most of the work is still on open pull requests. Each later branch contains the earlier ones, so a feature listed on one branch is also on every branch after it.

| Feature | Where it is | Notes |
|---|---|---|
| Proto Panda pin map, panels, OLED menu, BLE-M3 remote, boop, mic mouth and calibration, LED strips, saved settings, SD face import, 21 expressions | `main` | Steps 1 to 3b |
| Snake, Breakout, Tetris; favourite-face wheel; random blinking; separate left/right LED colours; fan PWM on GPIO45; first Pi companion (step 4a) | branch `protopanda` | No PR of its own. Included in every PR below |
| Pi media (GIFs, pictures, video, text), Pi link over the GPIO UART at 921600, flashing the ESP over the RX/TX wires, IO0 recovery wire, panel colour order, **8-bit colour**, media **Enhance**, copying the library to the head | branch `claude/project-thread-yaf5rg` | No PR of its own. Included in #1 and #2 |
| Radio (RTL-SDR): spectrum, waterfall, bars, planes radar, OLED summary, listening in the browser | [PR #1](https://github.com/rayraythegrape/prototracer-protopanda/pull/1) (`claude/project-thread-bnjh5i`) | Also included in #2 |
| Head motion (MPU6050): face reactions, motion setup, heading sent to the Pi, radar turns with the head | branch `claude/project-thread-d5v5hq` | No PR of its own. Included in #2 |
| Slots game, boop works as OK in all games | branch `claude/project-thread-3haogv` | Included in #2 |
| One-click updates (`.ppu`, Update from GitHub, rollback, ESP flashed automatically), release workflow | [PR #2](https://github.com/rayraythegrape/prototracer-protopanda/pull/2) (`claude/project-thread-qzvvdm`) | Contains everything above |
| iPhone web app at `/app/`, spam-tap protection, native `.ipa` and its build workflow | [PR #3](https://github.com/rayraythegrape/prototracer-protopanda/pull/3) (`claude/project-thread-9dbp2z`) | Based on #2 |
| Faster Pi boot, Wi-Fi power saving off | [PR #4](https://github.com/rayraythegrape/prototracer-protopanda/pull/4) (`claude/project-thread-8nkwl9`) | Based on #2 |
| Wi-Fi manager: several saved networks, hotspot fallback and automatic return, roaming, second adapter | [PR #5](https://github.com/rayraythegrape/prototracer-protopanda/pull/5) (`claude/project-thread-m9j028`) | Contains #2, #4 and the web-app part of #3. The native `.ipa` commits are only in #3 |
| MPU9250 compass for the radar heading, compass calibration on the OLED, Pi page and app | [PR #7](https://github.com/rayraythegrape/prototracer-protopanda/pull/7) (`claude/project-thread-b2iqsy`) | Targets `main`. Bundle `pp-20261212c-compass`. Not tested on hardware yet |

### Suggested merge order
1. **#2** into `main`. #1's commits are already inside it, so #1 can be closed after this.
2. **#3** and **#4**. Change their base to `main` first, since they currently target #2's branch.
3. **#5** into `main`.
4. **#7** (compass) into `main`.
5. This docs PR last, or first if you'd rather. Either way, if `README.md` conflicts, keep the version from this docs PR: it covers everything the other PRs added to the README, and the Pi and app READMEs (`pi/README.md`, `ios-app/README.md`) are left as they are.

## Releases on GitHub
| Release | Contents |
|---|---|
| [`pp-20261211a`](https://github.com/rayraythegrape/prototracer-protopanda/releases/tag/pp-20261211a) | Built from #2: full image, `0x10000` update image, `.ppu` bundle and `protopanda-pi.tar.gz`. This is what **Update from GitHub** installs today |
| [`ios-app-latest`](https://github.com/rayraythegrape/prototracer-protopanda/releases/tag/ios-app-latest) | Pre-release with `ProtoPanda.ipa`, rebuilt whenever `ios-app/` changes. Update from GitHub ignores it |

Later builds (faster boot, Wi-Fi manager, app updates) were handed out as `.ppu` files and are not GitHub releases yet. Publishing one from #5 makes Update from GitHub pick them up. See [updating.md](updating.md#making-a-release).
