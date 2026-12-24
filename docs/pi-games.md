# Games on the Pi

The Raspberry Pi in the head can run games by itself and show them on the visor. The picture is
64x32 pixels, the same as everything else on the panels. There are two kinds of game:

- **Console games.** Your own ROM files for old consoles, run by an emulator (a "libretro core").
- **Game packs.** Small games written in Python for the visor. Three come built in:
  Glowmoth (fly through a cave), Hexlane (a lane runner) and Spark Jar (catch the sparks).

While a game runs, it has the panels: a clip playing from the Pi and the radio picture step aside.
When you stop it, the face comes back.

## Console games

### Which consoles

| Console | Files | Emulator cores it looks for (first found wins) |
|---|---|---|
| NES | `.nes` | fceumm, nestopia, quicknes |
| Game Boy / Color | `.gb` `.gbc` | gambatte, mgba, sameboy |
| Game Boy Advance | `.gba` | mgba |
| Master System / Game Gear | `.sms` `.gg` | genesis_plus_gx, picodrive, smsplus |
| Mega Drive / Genesis | `.md` `.gen` | genesis_plus_gx, picodrive |
| SNES | `.sfc` `.smc` | snes9x2005, snes9x2010, snes9x, bsnes_mercury_performance |

The games page shows which consoles are ready. A console is ready when one of its cores is installed.

### Installing the emulator cores

`install.sh` does this for you when the Pi is online. It installs whichever of these apt has:
`libretro-nestopia`, `libretro-gambatte`, `libretro-mgba`, `libretro-genesisplusgx`, `libretro-snes9x`,
`libretro-bsnes-mercury-performance` and `libretro-core-info`. Missing ones are skipped, and the install
never fails because of them. At the end it prints which consoles are ready. Updates from the page look
for the cores once, the first time the Pi is online.

To do it by hand:

```
sudo apt install --no-install-recommends libretro-nestopia libretro-gambatte libretro-mgba libretro-genesisplusgx
protopanda-status          # the "Games" line lists the cores it found
```

The bridge finds cores in `/usr/lib/*/libretro/` and in `/var/lib/protopanda/pigames/cores/`. If you build
or download a core yourself (a file named like `fceumm_libretro.so`), put it in that `cores` folder.

### Adding your ROMs

No games are included, and the Pi never downloads any. Use ROM files you are allowed to have, for example
dumps of your own cartridges, or homebrew games whose authors share them.

- On the games page, pick a file and upload it. A `.zip` with exactly one ROM inside works too; it is
  unpacked. Files can be up to 64 MB.
- Or copy files straight into `/var/lib/protopanda/pigames/roms/` (for example with `scp`).

Names are cleaned up when you upload: spaces become `_`, and odd characters are dropped.

### Saves

Battery saves (the in-game save files that cartridges kept) are written to
`/var/lib/protopanda/pigames/saves/<rom name>.srm` when you stop the game and every 30 seconds while
it runs. They are loaded when the game starts. This is the same format RetroArch uses, so you can copy
saves between them. Deleting a ROM keeps its save.

Some cores want BIOS files. Most of the cores above don't. If one does, put the file in
`/var/lib/protopanda/pigames/system/`.

### Fitting the picture into 64x32

A console screen is much bigger than the visor (the NES is 256x240), so it has to be shrunk. Pick a view:

- **Follow** (`near`, the default): a 3:1 close-up (192x96 console pixels) that follows your character. On handhelds
  (Game Boy, Game Gear) it is 2:1.
- **Follow close** (`close`): the same at 2:1 (128x64 console pixels). Characters are biggest, you see less ahead.
- **Whole screen** (`fit`): everything, with black bars at the sides.
- **Fill**: fills the whole visor and cuts off the top and bottom.
- **Middle** (`zoom`): shows only the middle of the screen (about 128x64 console pixels), so everything is twice as big.
  Good for games where the action stays in the middle.

The **View** button (an eye in the app) on the game pad switches between Follow, Follow close and Whole screen while you
play: use Whole screen for menus and text. "Whole screen on the right panel" shows the overview there while the left
panel follows.

How it finds your character: a few games are known by their title and their memory says where the player is (Super
Mario World, Sonic 1 and 2). For all others the Pi watches the picture: what moves against the scrolling background
while you hold buttons is taken to be you, and its colours are remembered. It can be fooled, for example by a crowd of
moving things; then use another view.

The choice is remembered. Pixels that stand out (eyes, outlines, shots) count more than plain ones when the picture
is shrunk, in linear light, and with Enhance on a plain sky is dimmed so the things in front of it stand out. With **Enhance** on (the switch in Media) colours get a small boost and
near-black becomes black. Rotate and mirror from Media apply to games too.

### Speed

The emulator runs in its own process, so it gets a CPU core of its own and the rest of the head stays
responsive. Sound is turned off; there is no speaker. The visor shows up to about 30 frames a second.

On a Pi Zero 2 W, NES, Game Boy, Master System and Mega Drive should run at full speed. Game Boy
Advance is heavier. SNES may be slow, depending on the game and the core (snes9x2005 is the fastest).
The page shows the speed while a game runs (`speed` in the API, 100 = full speed).

## Controls

The buttons are: up, down, left, right, A, B, X, Y, L, R, Start and Select.

- **Phone page and iPhone app**: on-screen buttons on the games page.
- **A game controller**: pair a Bluetooth or USB controller with the phone; the games page and the app
  pass its buttons on.
- If the phone goes quiet for 3 seconds (lost Wi-Fi, locked screen), every button is let go, so nothing
  stays stuck.

On consoles, A and B are the console's A and B. X, Y, L and R are used by SNES and GBA games.

## Writing a game pack

A pack is a folder with a file called `game.py`. It can also have a `game.json` with a name, and any
pictures or other `.py` files the game uses:

```
my_game/
  game.py
  game.json      {"name": "Dot Garden", "author": "you", "description": "Plant flowers with A."}
  flower.png     (optional)
```

Zip the folder and upload the `.zip` on the games page, or copy the folder into
`/var/lib/protopanda/pigames/packs/`. A single `.py` file also works: it becomes a pack on its own.

**Packs are Python code and run inside the bridge with its permissions. There is no sandbox. Only
install packs you trust.**

### A complete example

```python
import random


class Game:
    fps = 30                                  # frames per second (1 to 60), optional

    def __init__(self, api):
        self.api = api
        self.x, self.y = 32, 16
        self.flowers = []
        self.best = api.data.get("best", 0)   # api.data is kept between runs

    def update(self, dt, keys):
        # dt: seconds since the last frame. keys: the buttons held right now.
        if "left" in keys:
            self.x = max(0, self.x - 1)
        if "right" in keys:
            self.x = min(63, self.x + 1)
        if "up" in keys:
            self.y = max(6, self.y - 1)
        if "down" in keys:
            self.y = min(31, self.y + 1)
        if self.api.pressed("a"):             # once per press, not every frame it is held
            colour = random.choice([(255, 80, 120), (255, 200, 60), (120, 160, 255)])
            self.flowers.append((self.x, self.y, colour))
            if len(self.flowers) > self.best:
                self.best = len(self.flowers)
                self.api.data["best"] = self.best
                self.api.save()
        if self.api.pressed("b"):
            self.flowers.clear()

    def draw(self, canvas):
        # The canvas is cleared to black before every draw.
        canvas.line(0, 5, 63, 5, (20, 60, 20))
        for x, y, colour in self.flowers:
            canvas.pixel(x, y, colour)
            canvas.pixel(x, y + 1, (40, 160, 40))
        blink = int(self.api.time * 4) % 2
        canvas.pixel(self.x, self.y, (255, 255, 255) if blink else (90, 90, 90))
        canvas.text(len(self.flowers), 0, 0, (255, 255, 255))
        canvas.text("BEST %d" % self.best, 63 - canvas.text_width("BEST %d" % self.best), 0, (120, 255, 120))
```

### What a game gets

`Game(api)` is made once when the game starts. Then, `fps` times a second, the bridge calls
`update(dt, keys)` and then `draw(canvas)`. Reset on the page makes a new `Game`.

**keys** is a set of the button names held now: `"up" "down" "left" "right" "a" "b" "x" "y" "l" "r"
"start" "select"`. A very short tap still shows up for one frame.

**api**

| | |
|---|---|
| `api.pressed(name)` | True on the first frame a button is down. Use it for jumps, menus, firing. |
| `api.held(name)` | True while it is down (the same as `name in keys`). |
| `api.time`, `api.frame` | Seconds and frames since the game started. |
| `api.width`, `api.height` | 64 and 32. |
| `api.data`, `api.save()` | A dict kept between runs (high scores). Call `save()` after changing it. JSON values only. |
| `api.load_image("pic.png")` | A picture from the pack's folder, as a Pillow RGBA image. Load it once, in `__init__`. |
| `api.sprite(rows, palette)` | A picture from text, e.g. `api.sprite([".r.", "rrr"], {"r": (255, 0, 0)})`. `.` is see-through. |
| `api.text_width(text)` | Width in pixels of `canvas.text`. |
| `api.log(message)` | Writes a line to the bridge log (the Log section of the page). |
| `api.path` | The pack's folder. |

**canvas** (64x32; colours are `(r, g, b)`, `"#rrggbb"` or `0xRRGGBB`)

| | |
|---|---|
| `canvas.clear(colour=(0, 0, 0))` | Fill everything. |
| `canvas.pixel(x, y, colour)` | One pixel. Off-screen pixels are ignored. |
| `canvas.get(x, y)` | The colour of a pixel. |
| `canvas.rect(x, y, w, h, colour, fill=True)` | A rectangle (`fill=False` for an outline). |
| `canvas.line(x0, y0, x1, y1, colour)` | A line. |
| `canvas.text(text, x, y, colour, center=False)` | Text in the built-in 3x5 font, 4 pixels per letter. Lower case is drawn as upper case. Returns the width. |
| `canvas.text_width(text)` | Width in pixels. |
| `canvas.blit(image, x, y)` | Draw a Pillow image (from `load_image` or `sprite`). |
| `canvas.image` | The Pillow image itself, for anything else (`ImageDraw`, `paste`...). |

If the game raises an error, it stops, the page shows the error and the line it happened on, and the
face comes back. The rest of the head carries on.

### Tips for 64x32

- One pixel is a lot. Think in blocks of 2 to 4 pixels for things the eye should follow.
- Use bright colours on black. Dark greys and dim colours look muddy or vanish on LEDs.
- The 3x5 font fits 16 letters across. Keep words short ("A: GO", "BEST 12").
- 30 fps is plenty. Draw with `rect` and `line` rather than many single pixels.
- Load pictures once in `__init__`, not in `draw`.

### Making a pack from a simple Python or pygame game

Most simple games split into the same parts. What to change:

| In a pygame-style game | In a pack |
|---|---|
| `pygame.init()`, `set_mode((640, 480))` | Nothing. The screen is the 64x32 canvas. Scale positions and sizes down. |
| The `while True:` loop with `clock.tick(60)` | Remove the loop. Its body goes into `update` (game logic) and `draw` (drawing). Set `fps`. |
| `pygame.event.get()` / `KEYDOWN` | `api.pressed("a")` for one-off presses. |
| `pygame.key.get_pressed()[K_LEFT]` | `"left" in keys`. |
| `screen.fill`, `pygame.draw.rect/line` | `canvas.clear`, `canvas.rect`, `canvas.line`. |
| `pygame.image.load` + `blit` | `api.load_image` in `__init__`, `canvas.blit` in `draw`. Shrink pictures to their 64x32 size first. |
| `font.render` | `canvas.text`. |
| Sounds and music | Leave them out; there is no speaker. |
| `time.sleep`, `input()` | Not allowed: they freeze the game. Count time with `dt` instead. |
| A score file | `api.data` and `api.save()`. |

Keep the state in `self`, move things by speed times `dt`, and the game runs the same at any fps.

## For app authors: the API

- `GET /api/pigames` returns `systems`, `games`, `running` (or null), `view` and `cores_hint`.
- `POST /api/pigames/upload?name=<file name>` with the file as the body
  (`application/octet-stream`). Answers `{"ok": true, "id", "name"}` or `{"ok": false, "error"}`.
- `POST /api/pigames` with `{"action": "start", "id": ...}`, `stop`, `pause` (toggles), `reset`,
  `{"action": "delete", "id": ...}`, `{"action": "view", "view": "near"|"close"|"fit"|"fill"|"zoom"|"next"}`, `{"action": "map", "on": true}`. Answers `ok` and
  `error` plus the same fields as GET. Also `save_state` and `load_state` for console games.
- `POST /api/pigames/input` with `{"keys": ["up", "a"]}`: everything held right now. Send it on every
  press and release, and again every second or so while something is held (held buttons are let go
  after 3 seconds without news).
- UDP to port 5007: `b"PPG1"` + a 16-bit little-endian mask, bit 0 = up, then down, left, right, a, b,
  x, y, l, r, start, select. Same meaning as `/api/pigames/input`.
- Server-sent event `pigame` on `/events`: the `running` object (or null) when it changes, and about
  once a second while a game runs. `running.error` is set when a game stopped by itself with an error;
  `stop` clears it.

## Limits

- 64x32 pixels. Text in console games is usually unreadable; action games work best.
- No sound.
- One player.
- SNES and some GBA games may run slower than full speed on a Pi Zero 2 W.
- Cores that need 3D graphics (N64, PlayStation and newer) don't work here.

## Files

```
/var/lib/protopanda/pigames/
  roms/      your ROM files
  packs/     your game packs, one folder each
  saves/     battery saves (.srm), save states (.state), pack data (.json)
  system/    BIOS files, if a core needs them
  cores/     extra libretro cores, besides the ones from apt
```

The code is in `pi/pigames/` (manager, libretro frontend, pack runner, the built-in packs) and the
tests are in `pi/tests/test_pigames.py`.
