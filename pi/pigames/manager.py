"""Pi games manager: the game library, starting/stopping, controls, and the HTTP side.

Data lives in <data>/pigames/:
  roms/    ROM files you uploaded (your own, legally obtained)
  packs/   game packs (one folder each)
  saves/   battery saves (<rom name>.srm), save states, and pack data (<pack>.json)
  system/  BIOS files, for cores that want them (most don't)
  cores/   extra libretro cores (*_libretro.so), besides the ones apt installs

Controls: POST /api/pigames/input {"keys": [...]} or UDP port 5007 (b"PPG1" + u16 LE mask,
bit 0 = up, then down left right a b x y l r start select). Both say "this is everything held
right now"; with no news for 3 s everything is released.
"""

import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from collections import deque

from . import retro
from .packs import PackRunner, is_pack, read_meta
from .scale import FOLLOW, VIEWS

try:
    from media import safe_name
except ImportError:                     # tests that load the package on its own
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from media import safe_name

HERE = os.path.dirname(os.path.abspath(__file__))
BUILTIN_DIR = os.path.join(HERE, "builtin")
RETRO_PY = os.path.join(HERE, "retro.py")
BUTTONS = retro.BUTTONS
UDP_PORT = 5007
UDP_MAGIC = b"PPG1"
HOLD_EXPIRE_S = 3.0
MAX_UPLOAD = 64 * 1024 * 1024
MAX_PACK_FILES = 2000
PANEL_FPS = 30                  # what a head with older firmware can keep up with
PANEL_FPS_FAST = 60             # firmware pp-20261222a: only what changed is sent, the link sets the pace
FRAME_BYTES = 64 * 32 * 3


def names_to_mask(names):
    m = 0
    for n in names or ():
        if isinstance(n, str) and n.lower() in BUTTONS:
            m |= 1 << BUTTONS.index(n.lower())
    return m


def mask_to_names(mask):
    return frozenset(n for i, n in enumerate(BUTTONS) if mask >> i & 1)


def _plain_name(n):
    """A file or folder name the user put there (maybe with spaces), but never a path."""
    return (isinstance(n, str) and n and n == os.path.basename(n) and not n.startswith(".")
            and not any(ch in n for ch in "/\\\0"))


def _folder_name(s):
    n = safe_name((s or "").replace(".", "_"))
    return n[:40] if n else None


def _dir_size(path):
    total = 0
    for d, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
    return total


def _pause_frame(rgb):
    """The last picture, dimmed, with a pause sign in the corner."""
    try:
        from PIL import Image, ImageDraw
        im = Image.frombytes("RGB", (64, 32), bytes(rgb)).point(lambda v: v // 3)
        d = ImageDraw.Draw(im)
        d.rectangle((56, 2, 57, 8), fill=(255, 255, 255))
        d.rectangle((60, 2, 61, 8), fill=(255, 255, 255))
        return im.tobytes()
    except Exception:
        return rgb


class RomSession:
    """One emulator run: a child process (retro.py) by default, or an in-process thread."""

    def __init__(self, conf, on_frame, on_status, isolate=True, on_map=None):
        self.on_frame = on_frame
        self.on_map = on_map or (lambda rgb: None)
        self.on_status = on_status
        self.isolate = isolate
        self.ended = False
        self.err_tail = deque(maxlen=12)
        self.wlock = threading.Lock()
        self.proc = self.runner = None
        if isolate:
            self.proc = subprocess.Popen([sys.executable, RETRO_PY, json.dumps(conf)], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
            threading.Thread(target=self._read, daemon=True).start()
            threading.Thread(target=self._read_err, daemon=True).start()
        else:
            self.runner = retro.RetroRunner(conf["core"], conf["rom"], conf["save_dir"], conf["system_dir"],
                                            conf["save_name"], on_frame, self._status, conf.get("view", "fit"),
                                            conf.get("enhance", True), conf.get("panel_fps", PANEL_FPS),
                                            system=conf.get("system", ""), on_map=self.on_map, show_map=conf.get("map", False))
            self.runner.start()

    def _send(self, b):
        with self.wlock:
            try:
                self.proc.stdin.write(b)
            except (OSError, ValueError, AttributeError):
                pass

    def set_mask(self, mask):
        if self.isolate:
            self._send(b"K" + struct.pack("<H", mask & 0xFFFF))
        else:
            self.runner.set_mask(mask)

    def set_view(self, view):
        if self.isolate:
            self._send(b"V" + bytes((VIEWS.index(view),)))
        else:
            self.runner.set_view(view)

    def set_map(self, on):
        if self.isolate:
            self._send(b"M" + (b"\x01" if on else b"\x00"))
        else:
            self.runner.show_map = on

    def set_paused(self, paused):
        if self.isolate:
            self._send(b"P" + (b"\x01" if paused else b"\x00"))
        else:
            self.runner.paused = paused

    def command(self, what):
        if self.isolate:
            self._send({"reset": b"R", "save_state": b"S", "load_state": b"L"}[what])
        else:
            self.runner.command(what)

    def stop(self):
        if not self.isolate:
            self.runner.stop()
            return
        self._send(b"Q")
        with self.wlock:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
        try:
            self.proc.wait(15)                  # it writes the battery save on the way out
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5)

    def _status(self, d):
        if d.get("stopped"):
            if self.ended:
                return
            self.ended = True
        self.on_status(self, d)

    def _read_exact(self, n):
        out = b""
        while len(out) < n:
            c = self.proc.stdout.read(n - len(out))
            if not c:
                return None
            out += c
        return out

    def _read(self):
        try:
            while True:
                t = self._read_exact(1)
                if t is None:
                    break
                if t in (b"F", b"G"):
                    rgb = self._read_exact(FRAME_BYTES)
                    if rgb is None:
                        break
                    (self.on_frame if t == b"F" else self.on_map)(rgb)
                elif t == b"J":
                    n = self._read_exact(4)
                    body = self._read_exact(struct.unpack("<I", n)[0]) if n else None
                    if body is None:
                        break
                    try:
                        self._status(json.loads(body))
                    except ValueError:
                        pass
                else:
                    break
        except (OSError, ValueError):
            pass
        self.proc.wait()
        time.sleep(0.1)                         # let the stderr reader catch the last lines
        if not self.ended:
            tail = " | ".join(list(self.err_tail)[-3:])
            self._status({"stopped": True, "error": "the emulator stopped unexpectedly (exit code "
                          f"{self.proc.returncode})" + (f": {tail}" if tail else "")})

    def _read_err(self):
        try:
            for line in self.proc.stderr:
                line = line.decode("utf-8", "replace").strip()
                if line:
                    self.err_tail.append(line[:200])
        except (OSError, ValueError):
            pass


class PiGames:
    def __init__(self, bridge, data_dir, isolate=True, udp_port=UDP_PORT):
        self.bridge = bridge
        self.root = os.path.join(data_dir, "pigames")
        self.dirs = {k: os.path.join(self.root, k) for k in ("roms", "packs", "saves", "system", "cores", "tmp")}
        for d in self.dirs.values():
            os.makedirs(d, exist_ok=True)
        for f in os.listdir(self.dirs["tmp"]):          # leftovers from an upload cut short by a restart
            shutil.rmtree(os.path.join(self.dirs["tmp"], f), ignore_errors=True)
            try:
                os.unlink(os.path.join(self.dirs["tmp"], f))
            except OSError:
                pass
        self.builtin_dir = BUILTIN_DIR
        self.isolate = isolate
        self.settings_path = os.path.join(self.root, "settings.json")
        self.settings = {"view": "near", "map": False}
        try:
            with open(self.settings_path) as f:
                s = json.load(f)
            if s.get("view") in VIEWS:
                self.settings["view"] = s["view"]
            self.settings["map"] = s.get("map") is True
        except (OSError, ValueError, AttributeError):
            pass
        self.lock = threading.RLock()            # start/stop/delete one at a time
        self.cur = None                          # what is running (dict), see running()
        self.mask = 0
        self.latch = 0
        self.head_mask = 0                       # what the head's own games were last told
        self.keys_t = 0.0
        self.in_lock = threading.Lock()
        self.last_rgb = None
        self.last_show = 0.0
        self.last_pub = 0.0
        self.last_published = None
        self.sdr_restore = False
        self._cores = (0.0, {})
        self.udp_port = udp_port
        self.udp_ok = None
        threading.Thread(target=self._ticker, daemon=True, name="pigames").start()
        if udp_port is not None:
            threading.Thread(target=self._udp, daemon=True, name="pigames-udp").start()

    # ── helpers ──
    def log(self, line):
        add = getattr(self.bridge, "add_log", None)
        (add or print)(line)

    def publish(self, force=False):
        r = self.running()
        if force or r != self.last_published:
            self.last_published = r
            self.last_pub = time.time()
            pub = getattr(self.bridge, "publish", None)
            if pub:
                pub("pigame", r)

    def active(self):
        """True while a game has the panels (running, paused or not)."""
        c = self.cur
        return bool(c and not c.get("error"))

    def cores(self):
        t, found = self._cores
        if time.time() - t > 10:
            found = retro.find_cores([self.dirs["cores"]])
            self._cores = (time.time(), found)
        return found

    # ── library ──
    def systems(self):
        cores = self.cores()
        out = []
        for s in retro.SYSTEMS:
            core, _ = retro.core_for(s["id"], cores)
            note = s["note"]
            if not core:
                note = f"needs an emulator core (sudo apt install {s['pkgs'][0]})" + (f"; {note}" if note else "")
            out.append({"id": s["id"], "name": s["name"], "exts": list(s["exts"]), "ready": bool(core),
                        "core": core or "", "note": note})
        return out

    def cores_hint(self, systems=None):
        pkgs = []
        for s in systems or self.systems():
            if not s["ready"]:
                for p in retro.SYSTEM_BY_ID[s["id"]]["pkgs"][:1]:
                    if p not in pkgs:
                        pkgs.append(p)
        return ("sudo apt install " + " ".join(pkgs)) if pkgs else ""

    def _packs_in(self, folder, prefix, builtin):
        items = []
        try:
            names = sorted(os.listdir(folder), key=str.lower)
        except OSError:
            return items
        for n in names:
            p = os.path.join(folder, n)
            if n.startswith((".", "_")) or not os.path.isdir(p) or not is_pack(p):
                continue
            meta = read_meta(p)
            items.append({"id": prefix + n, "name": meta["name"], "kind": "pack", "system": "pack",
                          "size": _dir_size(p), "added": int(os.path.getmtime(os.path.join(p, "game.py"))),
                          "builtin": builtin, "author": meta.get("author", ""),
                          "description": meta.get("description", "")})
        return items

    def games(self):
        items = self._packs_in(self.builtin_dir, "builtin:", True) + self._packs_in(self.dirs["packs"], "pack:", False)
        try:
            names = sorted(os.listdir(self.dirs["roms"]), key=str.lower)
        except OSError:
            names = []
        for n in names:
            p = os.path.join(self.dirs["roms"], n)
            ext = os.path.splitext(n)[1].lower()
            if n.startswith(".") or ext not in retro.ROM_EXTS or not os.path.isfile(p):
                continue
            items.append({"id": "rom:" + n, "name": os.path.splitext(n)[0].replace("_", " "), "kind": "rom",
                          "system": retro.EXT_TO_SYSTEM[ext], "size": os.path.getsize(p),
                          "added": int(os.path.getmtime(p)), "builtin": False})
        return items

    def resolve(self, gid):
        """id -> {"id", "kind", "path", "system", "name", "builtin"} or None."""
        if not isinstance(gid, str) or ":" not in gid:
            return None
        kind, n = gid.split(":", 1)
        if not _plain_name(n):
            return None
        if kind == "rom":
            if os.path.splitext(n)[1].lower() not in retro.ROM_EXTS:
                return None
            p = os.path.join(self.dirs["roms"], n)
            if not os.path.isfile(p):
                return None
            return {"id": gid, "kind": "rom", "path": p, "system": retro.EXT_TO_SYSTEM[os.path.splitext(n)[1].lower()],
                    "name": os.path.splitext(n)[0].replace("_", " "), "builtin": False}
        if kind in ("pack", "builtin"):
            p = os.path.join(self.builtin_dir if kind == "builtin" else self.dirs["packs"], n)
            if not is_pack(p):
                return None
            return {"id": gid, "kind": "pack", "path": p, "system": "pack", "name": read_meta(p)["name"],
                    "builtin": kind == "builtin"}
        return None

    def running(self):
        c = self.cur
        if not c:
            return None
        r = {"id": c["id"], "name": c["name"], "system": c["system"],
             "fps": 0.0 if (c["paused"] or c.get("error")) else round(float(c.get("fps") or 0.0), 1),
             "paused": bool(c["paused"]), "error": c.get("error")}
        if c["kind"] == "rom":
            r["speed"] = c.get("speed")
            r["core"] = c.get("core", "")
        if c.get("message"):
            r["message"] = c["message"]
        return r

    def state(self):
        systems = self.systems()
        return {"systems": systems, "games": self.games(), "running": self.running(),
                "view": self.settings["view"], "map": self.settings["map"], "views": VIEWS, "cores_hint": self.cores_hint(systems),
                "head_pad": True}                     # the pad also plays the head's own games

    # ── uploads ──
    def upload(self, name, stream, length):
        """Returns (ok, id, name, error)."""
        if length <= 0 or length > MAX_UPLOAD:
            return False, None, None, "file missing or too large (64 MB at most)"
        n = safe_name(name)
        if not n:
            return False, None, None, "bad file name"
        ext = os.path.splitext(n)[1].lower()
        if ext not in retro.ROM_EXTS | {".zip", ".py"}:
            return False, None, None, ("unsupported file type; use a ROM (" + " ".join(sorted(retro.ROM_EXTS))
                                       + "), a game pack .zip or a game.py")
        tmp = os.path.join(self.dirs["tmp"], uuid.uuid4().hex + ".part")
        try:
            remaining = length
            with open(tmp, "wb") as f:
                while remaining > 0:
                    chunk = stream.read(min(1 << 16, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            if remaining:
                return False, None, None, "upload cut short"
            if ext in retro.ROM_EXTS:
                os.replace(tmp, os.path.join(self.dirs["roms"], n))
                res = (True, "rom:" + n, os.path.splitext(n)[0].replace("_", " "), None)
            elif ext == ".py":
                folder = _folder_name(os.path.splitext(n)[0]) or "game"
                new = os.path.join(self.dirs["tmp"], uuid.uuid4().hex)
                os.makedirs(new)
                os.replace(tmp, os.path.join(new, "game.py"))
                res = self._install_pack(new, folder)
            else:
                res = self._from_zip(tmp, os.path.splitext(n)[0])
        except OSError as e:
            res = (False, None, None, f"could not save it: {e}")
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        if res[0]:
            self.log(f"[pigames] added {res[1]}")
            self.publish(force=True)
        return res

    def _install_pack(self, new, folder):
        dest = os.path.join(self.dirs["packs"], folder)
        with self.lock:
            if self.cur and self.cur["id"] == "pack:" + folder:
                self.stop()
            if os.path.isdir(dest):
                shutil.rmtree(dest)
            os.replace(new, dest)
        return True, "pack:" + folder, read_meta(dest)["name"], None

    def _from_zip(self, path, stem):
        try:
            z = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError):
            return False, None, None, "not a valid zip file"
        with z:
            infos = []
            for i in z.infolist():
                fn = i.filename.replace("\\", "/")
                parts = [p for p in fn.split("/") if p]
                if i.is_dir() or not parts or "__MACOSX" in parts or parts[-1].startswith("."):
                    continue
                infos.append((parts, i))
            games = [parts for parts, _ in infos if parts[-1] == "game.py"]
            if games:
                root = min(games, key=len)[:-1]
                members = [(parts[len(root):], i) for parts, i in infos if parts[:len(root)] == root]
                if len(members) > MAX_PACK_FILES:
                    return False, None, None, "too many files in the pack"
                if sum(i.file_size for _, i in members) > MAX_UPLOAD:
                    return False, None, None, "the pack is too big unpacked (64 MB at most)"
                folder = _folder_name(root[-1] if root else stem) or "game"
                new = os.path.join(self.dirs["tmp"], uuid.uuid4().hex)
                os.makedirs(new)
                try:
                    for rel, i in members:
                        comps = [safe_name(c) for c in rel]
                        if not comps or any(c is None or c in (".", "..") for c in comps):
                            continue
                        dest = os.path.join(new, *comps)
                        if not os.path.realpath(dest).startswith(os.path.realpath(new) + os.sep):
                            continue
                        os.makedirs(os.path.dirname(dest), exist_ok=True)
                        with z.open(i) as src, open(dest, "wb") as dst:
                            shutil.copyfileobj(src, dst, 1 << 16)
                    if not is_pack(new):
                        return False, None, None, "the pack's game.py could not be unpacked"
                    return self._install_pack(new, folder)
                finally:
                    shutil.rmtree(new, ignore_errors=True)
            roms = [(parts, i) for parts, i in infos if os.path.splitext(parts[-1])[1].lower() in retro.ROM_EXTS]
            if len(roms) == 1:
                parts, i = roms[0]
                n = safe_name(parts[-1])
                if not n:
                    return False, None, None, "bad file name inside the zip"
                if i.file_size > MAX_UPLOAD:
                    return False, None, None, "the ROM is too big (64 MB at most)"
                tmp = os.path.join(self.dirs["tmp"], uuid.uuid4().hex + ".part")
                try:
                    with z.open(i) as src, open(tmp, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1 << 16)
                    os.replace(tmp, os.path.join(self.dirs["roms"], n))
                finally:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                return True, "rom:" + n, os.path.splitext(n)[0].replace("_", " "), None
            if len(roms) > 1:
                return False, None, None, f"the zip holds {len(roms)} ROMs; put one ROM in each zip"
            return False, None, None, "no game.py or ROM file in the zip"

    # ── start / stop ──
    def _fast_link(self):
        m = getattr(self.bridge, "media", None)
        try:
            return bool(m is not None and m.delta_ok())
        except Exception:
            return False

    def _take_panels(self):
        """Games take the panels like any live source: clips from the Pi and the radio's picture stop."""
        m = getattr(self.bridge, "media", None)
        if m is not None:
            if getattr(m, "source", None) is not None or getattr(m, "loading", ""):
                m.source = None
                m.source_gen += 1
                m.loading = ""
                try:
                    m.publish()
                except Exception:
                    pass
            m.live_blocked_until = 0
        sdr = getattr(self.bridge, "sdr", None)
        if sdr is not None and getattr(sdr, "running", False) and sdr.conf.get("panels", True):
            with sdr.lock:
                sdr.conf["panels"] = False       # not saved: given back when the game stops
            self.sdr_restore = True
            self.log("[pigames] the radio's picture is off the panels while the game runs")

    def _give_back_panels(self):
        sdr = getattr(self.bridge, "sdr", None)
        if self.sdr_restore and sdr is not None:
            with sdr.lock:
                sdr.conf["panels"] = True
            self.sdr_restore = False
            if getattr(sdr, "running", False):
                return                           # the radio picture comes straight back
        m = getattr(self.bridge, "media", None)
        if m is not None and getattr(m, "source", None) is None and getattr(self.bridge, "connected", False):
            # the face comes back by itself 2.5 s after the last frame; this makes it immediate
            threading.Thread(target=m.stop, daemon=True).start()

    def start(self, gid):
        g = self.resolve(gid)
        if not g:
            return False, "no such game"
        core = core_path = None
        if g["kind"] == "rom":
            core, core_path = retro.core_for(g["system"], self.cores())
            if not core:
                s = retro.SYSTEM_BY_ID[g["system"]]
                return False, (f"no {s['name']} emulator core installed (sudo apt install {s['pkgs'][0]},"
                               " or re-run install.sh online)")
        with self.lock:
            self.stop(give_back=False)
            cur = {"id": g["id"], "name": g["name"], "system": g["system"], "kind": g["kind"], "paused": False,
                   "error": None, "fps": 0.0, "started": time.time(), "session": None}
            if g["kind"] == "rom":
                m = getattr(self.bridge, "media", None)
                enhance = bool(m.settings.get("enhance", True)) if m is not None and hasattr(m, "settings") else True
                conf = {"core": core_path, "rom": g["path"], "save_dir": self.dirs["saves"],
                        "system_dir": self.dirs["system"], "save_name": os.path.splitext(os.path.basename(g["path"]))[0],
                        "view": self.settings["view"], "map": self.settings["map"], "system": g["system"], "enhance": enhance,
                        "panel_fps": PANEL_FPS_FAST if self._fast_link() else PANEL_FPS}
                cur["core"] = core
                self.cur = cur
                self._take_panels()
                try:
                    sess = RomSession(conf, lambda rgb, c=cur: self._frame(c, rgb), self._rom_status, self.isolate,
                                      on_map=lambda rgb, c=cur: c.__setitem__("map_rgb", rgb))
                except Exception as e:
                    self.cur = None
                    self._give_back_panels()
                    return False, f"could not start the emulator: {e}"
                cur["session"] = sess
                sess.set_mask(self.mask)
            else:
                data_name = ("builtin_" if g["builtin"] else "") + os.path.basename(g["path"]) + ".json"
                cur["save_path"] = os.path.join(self.dirs["saves"], data_name)
                self.cur = cur
                self._take_panels()
                runner = PackRunner(g["path"], cur["save_path"], self._pack_input,
                                    lambda rgb, c=cur: self._frame(c, rgb),
                                    lambda err, c=cur: self._pack_end(c, err), self.log)
                cur["session"] = runner
                runner.start()
            self.log(f"[pigames] started {g['name']}" + (f" ({cur.get('core')})" if g["kind"] == "rom" else ""))
        self.publish(force=True)
        return True, None

    def stop(self, give_back=True):
        with self.lock:
            c, self.cur = self.cur, None
            if not c:
                return True
            sess = c.get("session")
            c["session"] = None
            if sess is not None:
                sess.stop()
            if not c.get("error"):
                self.log(f"[pigames] stopped {c['name']}")
            if give_back:
                self._give_back_panels()
        self.last_rgb = None
        self.publish(force=True)
        return True

    def _end(self, c, error):
        """A game ended by itself (error, or the core asked to quit)."""
        with self.lock:
            if self.cur is not c:
                return
            sess, c["session"] = c.get("session"), None
            if error:
                c["error"] = str(error)[:300]
                c["paused"] = False
                self.log(f"[pigames] {c['name']}: {c['error']}")
            else:
                self.cur = None
            self._give_back_panels()
        if sess is not None and isinstance(sess, RomSession):
            threading.Thread(target=sess.stop, daemon=True).start()
        self.publish(force=True)

    def _pack_end(self, c, err):
        if c.get("session") is None and self.cur is not c:
            return                                   # stopped on purpose
        self._end(c, err)

    def _rom_status(self, sess, d):
        c = self.cur
        if not c or c.get("session") is not sess:
            return
        if d.get("stopped"):
            self._end(c, d.get("error"))
            return
        if d.get("error"):
            c["error"] = d["error"]
        if "fps" in d:
            c["fps"] = d["fps"]
        if "speed" in d:
            c["speed"] = d["speed"]
        if d.get("core"):
            c["core"] = c.get("core") or d["core"]
        if d.get("message"):
            c["message"] = d["message"]
            self.log(f"[pigames] {d['message']}")

    def _frame(self, c, rgb):
        if self.cur is not c or c["paused"]:
            return
        self.last_rgb = rgb
        self.last_show = time.time()
        m = getattr(self.bridge, "media", None)
        if m is not None:
            try:
                if self.settings["map"] and self.settings["view"] in FOLLOW and c.get("map_rgb"):
                    m.show_frame(rgb, right=c["map_rgb"])
                else:
                    m.show_frame(rgb)
            except Exception:
                pass

    def set_paused(self, paused, hidden=False):
        """hidden: paused because something else took the panels; don't show the pause picture."""
        c = self.cur
        if not c or c.get("error") or not c.get("session"):
            return False, "no game is running"
        c["paused"] = bool(paused)
        c["hidden"] = bool(paused and hidden)
        sess = c["session"]
        if c["kind"] == "rom":
            sess.set_paused(c["paused"])
        else:
            sess.paused = c["paused"]
        if c["paused"]:
            self.last_show = 0                       # show the pause picture now
        else:
            self._take_panels()
        self.publish(force=True)
        return True, None

    def reset(self):
        c = self.cur
        if not c or c.get("error") or not c.get("session"):
            return False, "no game is running"
        if c["kind"] == "rom":
            c["session"].command("reset")
        else:
            c["session"].reset_wanted = True
        return True, None

    def save_state(self, load=False):
        c = self.cur
        if not c or c.get("error") or not c.get("session") or c["kind"] != "rom":
            return False, "no console game is running"
        c["session"].command("load_state" if load else "save_state")
        return True, None

    def delete(self, gid):
        g = self.resolve(gid)
        if not g:
            return False, "no such game"
        if g["builtin"]:
            return False, "built-in games can't be deleted"
        with self.lock:
            if self.cur and self.cur["id"] == g["id"]:
                self.stop()
            try:
                if g["kind"] == "rom":
                    os.unlink(g["path"])             # its battery save stays in saves/
                else:
                    shutil.rmtree(g["path"])
            except OSError as e:
                return False, f"could not delete it: {e}"
        self.log(f"[pigames] deleted {g['id']}")
        return True, None

    def set_map(self, on):
        """The whole screen on the right panel while the left one shows a close-up."""
        self.settings["map"] = bool(on)
        self._save_settings()
        c = self.cur
        if c and c["kind"] == "rom" and c.get("session"):
            c["session"].set_map(bool(on))
        return True, None

    def _save_settings(self):
        try:
            with open(self.settings_path, "w") as f:
                json.dump(self.settings, f)
        except OSError:
            pass

    def set_view(self, view):
        if view == "next":                       # the button on the game pad
            order = ("near", "close", "fit")
            v = self.settings["view"]
            view = order[(order.index(v) + 1) % 3] if v in order else order[0]
        if view not in VIEWS:
            return False, "view must be one of " + ", ".join(VIEWS)
        self.settings["view"] = view
        self._save_settings()
        c = self.cur
        if c and c["kind"] == "rom" and c.get("session"):
            c["session"].set_view(view)
        return True, None

    def action(self, obj):
        """POST /api/pigames. Returns (ok, error)."""
        a = obj.get("action")
        if a == "start":
            return self.start(obj.get("id"))
        if a == "stop":
            return self.stop(), None
        if a == "pause":
            c = self.cur
            return self.set_paused(not (c and c["paused"]))
        if a == "reset":
            return self.reset()
        if a == "delete":
            return self.delete(obj.get("id"))
        if a == "view":
            return self.set_view(obj.get("view"))
        if a == "map":
            return self.set_map(obj.get("on"))
        if a in ("save_state", "load_state"):
            return self.save_state(load=a == "load_state")
        return False, "unknown action"

    # ── controls ──
    def set_mask(self, mask):
        mask &= 0xFFF
        with self.in_lock:
            self.keys_t = time.time()
            if mask == self.mask:
                return
            self.latch |= mask & ~self.mask
            self.mask = mask
        c = self.cur
        if c and c["kind"] == "rom" and c.get("session"):
            c["session"].set_mask(mask)
        elif not self.active():
            self._head_pad(mask)

    # ── the same pad for the head's own games (Snake, Breakout, Blocks, Slots) ──
    HEAD_BUTTONS = (("up", "up"), ("down", "down"), ("left", "left"), ("right", "right"), ("a", "ok"), ("b", "ok"),
                    ("start", "ok"), ("select", "back"))

    def _head_pad(self, mask, again=False):
        """Pass the held buttons on to the head. Older firmware only knows single presses."""
        status = getattr(self.bridge, "status", None) or {}
        send = getattr(self.bridge, "send", None)
        if send is None:
            return
        fw = str(status.get("fw") or "")
        pressed = mask & ~self.head_mask
        self.head_mask = mask
        if fw[3:4].isdigit() and fw >= "pp-20261222a":
            send({"cmd": "pad", "m": mask})
        elif status.get("game") and not again:
            for name, button in self.HEAD_BUTTONS:
                if pressed >> BUTTONS.index(name) & 1:
                    send({"cmd": "button", "b": button})

    def set_keys(self, names):
        self.set_mask(names_to_mask(names))

    def _pack_input(self):
        with self.in_lock:
            held, latch = self.mask, self.latch
            self.latch = 0
        return mask_to_names(held), mask_to_names(latch)

    def _udp(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("0.0.0.0", self.udp_port))
            self.udp_ok = True
        except OSError as e:
            self.udp_ok = False
            self.log(f"[pigames] UDP {self.udp_port} unavailable: {e}")
            return
        self.udp_port = sock.getsockname()[1]
        while True:
            try:
                data, _ = sock.recvfrom(64)
            except OSError:
                time.sleep(0.1)
                continue
            if len(data) >= 6 and data[:4] == UDP_MAGIC:
                self.set_mask(struct.unpack_from("<H", data, 4)[0])

    # ── housekeeping: held-button expiry, pause picture, panels kept alive, fps to the page ──
    def _ticker(self):
        while True:
            time.sleep(0.25)
            try:
                self._tick()
            except Exception as e:                   # never let the ticker die
                self.log(f"[pigames] {e}")

    def _tick(self):
        now = time.time()
        if self.mask and now - self.keys_t > HOLD_EXPIRE_S:
            self.set_mask(0)                         # the phone went quiet: let go of everything
        c = self.cur
        if not c or c.get("error"):
            if self.mask:
                self._head_pad(self.mask, again=True)    # still held (the head lets go after 1.5 s)
            return
        m = getattr(self.bridge, "media", None)
        if m is not None and not c["paused"]:
            if getattr(m, "source", None) is not None:
                self.log("[pigames] a clip started: game paused")
                self.set_paused(True, hidden=True)
            elif getattr(m, "live_blocked_until", 0) > now and self.last_show and now - self.last_show < 5:
                self.log("[pigames] back to the face on the head: game paused")
                self.set_paused(True, hidden=True)
        if self.last_rgb is not None and now - self.last_show > 1.0 and m is not None and not c.get("hidden") \
                and getattr(m, "source", None) is None and getattr(m, "live_blocked_until", 0) <= now:
            self.last_show = now
            try:
                m.show_frame(_pause_frame(self.last_rgb) if c["paused"] else self.last_rgb)
            except Exception:
                pass
        if c.get("kind") == "pack" and c.get("session"):
            c["fps"] = c["session"].fps
        if now - self.last_pub >= 1.0:
            self.publish(force=True)
