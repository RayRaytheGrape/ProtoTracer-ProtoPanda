"""Game packs: small Python games written for the visor (see docs/pi-games.md).

A pack is a folder (or a .zip of one) with:
  game.py     defines class Game: __init__(self, api), update(self, dt, keys), draw(self, canvas)
  game.json   optional {"name": ..., "author": ..., "description": ...}
  anything else the game loads (pictures, more .py files)

Packs run inside the bridge as ordinary Python code with the bridge's permissions. There is no
sandbox: only install packs you trust.
"""

import importlib.util
import json
import os
import sys
import threading
import time
import traceback

from PIL import Image

from .canvas import Canvas, sprite as make_sprite, text_width

FRAME_BYTES = 64 * 32 * 3


def read_meta(folder):
    meta = {}
    try:
        with open(os.path.join(folder, "game.json"), encoding="utf-8") as f:
            m = json.load(f)
        if isinstance(m, dict):
            meta = {k: str(m[k])[:200] for k in ("name", "author", "description") if m.get(k)}
    except (OSError, ValueError):
        pass
    meta.setdefault("name", os.path.basename(folder.rstrip("/\\")).replace("_", " ").replace("-", " ").title())
    return meta


def is_pack(folder):
    return os.path.isfile(os.path.join(folder, "game.py"))


class GameAPI:
    """What a game gets as `api`."""
    width, height = 64, 32

    def __init__(self, folder, data_path, log):
        self.path = folder                # the pack's folder, for your own files
        self._data_path = data_path
        self._log = log
        self._held = frozenset()
        self._pressed = frozenset()
        self.time = 0.0                   # seconds since the game started
        self.frame = 0
        self.data = {}                    # kept between runs: put high scores here, then api.save()
        try:
            with open(data_path, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                self.data = d
        except (OSError, ValueError):
            pass

    def pressed(self, name):
        """True on the first frame a button is down (one tap = one True)."""
        return name in self._pressed

    def held(self, name):
        return name in self._held

    def save(self):
        """Writes api.data (must be JSON-friendly) so it is there next time."""
        tmp = self._data_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, self._data_path)

    def load_image(self, name):
        """A picture from the pack's folder as an RGBA Pillow image (blit it onto the canvas)."""
        p = os.path.realpath(os.path.join(self.path, name))
        if not p.startswith(os.path.realpath(self.path) + os.sep):
            raise ValueError("pictures must be inside the pack's folder")
        with Image.open(p) as im:
            return im.convert("RGBA")

    def sprite(self, rows, palette):
        return make_sprite(rows, palette)

    def text_width(self, s):
        return text_width(s)

    def log(self, msg):
        self._log(f"[game] {msg}")


def _short_error(e, folder):
    """'game.py line 12: ZeroDivisionError: division by zero' (the last line inside the pack)."""
    where = ""
    for fr in reversed(traceback.extract_tb(e.__traceback__)):
        if os.path.realpath(fr.filename).startswith(os.path.realpath(folder)):
            where = f"{os.path.basename(fr.filename)} line {fr.lineno}: "
            break
    return f"{where}{e.__class__.__name__}: {e}"[:300]


class PackRunner:
    """Runs one pack in a thread at its fps. on_frame(rgb) gets every new frame;
    on_end(error or None) is called once when it stops."""

    def __init__(self, folder, data_path, get_input, on_frame, on_end, log=print):
        self.folder = folder
        self.data_path = data_path
        self.get_input = get_input        # () -> (held frozenset, pressed-since-last-call frozenset)
        self.on_frame = on_frame
        self.on_end = on_end
        self.log = log
        self.running = False
        self.paused = False
        self.reset_wanted = False
        self.error = None
        self.fps = 0.0
        self.thread = None
        self.module = None
        self.mod_name = None

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._thread, daemon=True, name="pack")
        self.thread.start()

    def stop(self, timeout=3):
        self.running = False
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout)

    def _load(self):
        path = os.path.join(self.folder, "game.py")
        self.mod_name = "ppgame_%x_%s" % (abs(hash(self.folder)), int(time.time() * 1000))
        spec = importlib.util.spec_from_file_location(self.mod_name, path)
        mod = importlib.util.module_from_spec(spec)
        if self.folder not in sys.path:
            sys.path.insert(0, self.folder)       # lets game.py import its own helper modules
        sys.modules[self.mod_name] = mod
        spec.loader.exec_module(mod)
        if not hasattr(mod, "Game"):
            raise RuntimeError("game.py has no class Game")
        return mod

    def _unload(self):
        try:
            sys.path.remove(self.folder)
        except ValueError:
            pass
        real = os.path.realpath(self.folder) + os.sep
        for name, m in list(sys.modules.items()):
            f = getattr(m, "__file__", None)
            if name == self.mod_name or (f and os.path.realpath(f).startswith(real)):
                sys.modules.pop(name, None)

    def _thread(self):
        err = None
        try:
            self._run()
        except Exception as e:
            err = _short_error(e, self.folder)
            self.log(f"[pigames] {os.path.basename(self.folder)} stopped: {err}")
        finally:
            self.error = err
            self.running = False
            self._unload()
            self.on_end(err)

    def _new_game(self, api):
        game = self.module.Game(api)
        fps = getattr(game, "fps", 30)
        try:
            fps = float(fps)
        except (TypeError, ValueError):
            fps = 30.0
        return game, min(60.0, max(1.0, fps))

    def _run(self):
        self.module = self._load()
        api = GameAPI(self.folder, self.data_path, self.log)
        canvas = Canvas()
        game, fps = self._new_game(api)
        dt_target = 1.0 / fps
        last = time.monotonic()
        next_t = last
        last_frame = None
        stat_t, stat_n = last, 0
        while self.running:
            now = time.monotonic()
            if now < next_t:
                time.sleep(min(0.05, next_t - now))
                continue
            if self.reset_wanted:
                self.reset_wanted = False
                api.time, api.frame = 0.0, 0
                game, fps = self._new_game(api)
                dt_target = 1.0 / fps
                last = now
            held, pressed = self.get_input()
            dt = min(0.25, now - last)
            last = now
            next_t += dt_target
            if now - next_t > 0.25:
                next_t = now
            if now - stat_t >= 1.0:
                self.fps = stat_n / (now - stat_t)
                stat_t, stat_n = now, 0
            if self.paused:
                continue
            api._held, api._pressed = held | pressed, pressed
            api.time += dt
            api.frame += 1
            game.update(dt, set(held | pressed))
            canvas.clear()
            game.draw(canvas)
            rgb = canvas.tobytes()
            stat_n += 1
            if rgb != last_frame:
                last_frame = rgb
                self.on_frame(rgb)
