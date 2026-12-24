"""A small libretro frontend in pure Python (ctypes): runs an emulator core on a ROM and turns
its picture into 64x32 frames for the visor.

Sound is thrown away. Input is one joypad (the held-button bitmask from the phone).
Battery saves (SRAM) are loaded at start and written on stop and every 30 s when they changed.

The bridge runs this file as a child process (python retro.py '<json config>'), so the emulator
gets a CPU core of its own and a crashing core can't take the bridge down. Protocol:
  stdin   b"K" + u16 LE button mask | b"V" + view byte (place in scale.VIEWS) | b"M" + 0/1 whole screen too | b"P" + 0/1 pause
          | b"R" reset | b"S" save state | b"L" load state | b"Q" quit (saves first)
  stdout  b"F" + 6144 bytes (64x32 RGB24) | b"G" + the same, the whole screen for the right panel | b"J" + u32 LE length + JSON status
RetroRunner can also be used in-process (tests do).
"""

import ctypes
import glob
import hashlib
import json
import os
import struct
import sys
import threading
import time

if __package__ in (None, ""):                       # run as a script (child process)
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from pigames.scale import Scaler, VIEWS, FOLLOW, FRAME_BYTES  # noqa: E402
    from pigames import camera  # noqa: E402
else:
    from .scale import Scaler, VIEWS, FOLLOW, FRAME_BYTES
    from . import camera

# ── systems and cores ─────────────────────────────────────────────────────────
# cores: libretro core names in order of preference (file <name>_libretro.so)
# pkgs:  Debian packages that provide one of them
SYSTEMS = [
    {"id": "nes", "name": "NES", "exts": [".nes"], "cores": ["fceumm", "nestopia", "quicknes"],
     "pkgs": ["libretro-nestopia"], "note": ""},
    {"id": "gb", "name": "Game Boy / Color", "exts": [".gb", ".gbc"], "cores": ["gambatte", "mgba", "sameboy"],
     "pkgs": ["libretro-gambatte"], "note": ""},
    {"id": "gba", "name": "Game Boy Advance", "exts": [".gba"], "cores": ["mgba"],
     "pkgs": ["libretro-mgba"], "note": ""},
    {"id": "sms", "name": "Master System / Game Gear", "exts": [".sms", ".gg"],
     "cores": ["genesis_plus_gx", "picodrive", "smsplus"], "pkgs": ["libretro-genesisplusgx"], "note": ""},
    {"id": "md", "name": "Mega Drive / Genesis", "exts": [".md", ".gen"], "cores": ["genesis_plus_gx", "picodrive"],
     "pkgs": ["libretro-genesisplusgx"], "note": ""},
    {"id": "snes", "name": "SNES", "exts": [".sfc", ".smc"],
     "cores": ["snes9x2005", "snes9x2010", "snes9x", "bsnes_mercury_performance"],
     "pkgs": ["libretro-snes9x", "libretro-bsnes-mercury-performance"], "note": "may be slow on a Pi Zero"},
]
SYSTEM_BY_ID = {s["id"]: s for s in SYSTEMS}
EXT_TO_SYSTEM = {e: s["id"] for s in SYSTEMS for e in s["exts"]}
ROM_EXTS = set(EXT_TO_SYSTEM)

CORE_DIRS = ["/usr/lib/aarch64-linux-gnu/libretro", "/usr/lib/arm-linux-gnueabihf/libretro",
             "/usr/lib/x86_64-linux-gnu/libretro", "/usr/lib/libretro", "/usr/local/lib/libretro",
             "/usr/lib/*/libretro"]
CORE_SUFFIXES = ("_libretro.so", "_libretro.dll", "_libretro.dylib")


def core_dirs(extra=()):
    dirs = list(extra) + [d for d in os.environ.get("PP_LIBRETRO_DIRS", "").split(os.pathsep) if d]
    for d in CORE_DIRS:
        dirs += sorted(glob.glob(d)) if "*" in d else [d]
    seen, out = set(), []
    for d in dirs:
        if d not in seen and os.path.isdir(d):
            seen.add(d)
            out.append(d)
    return out


def find_cores(extra=()):
    """{core name: path} for every libretro core found."""
    found = {}
    for d in core_dirs(extra):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            for suf in CORE_SUFFIXES:
                if n.endswith(suf):
                    found.setdefault(n[:-len(suf)], os.path.join(d, n))
    return found


def core_for(system_id, cores):
    """(core name, path) of the best installed core for a system, or (None, None)."""
    for c in SYSTEM_BY_ID[system_id]["cores"]:
        if c in cores:
            return c, cores[c]
    return None, None


# ── libretro API (libretro.h) ─────────────────────────────────────────────────
EXP = 0x10000
ENV = dict(SET_ROTATION=1, GET_OVERSCAN=2, GET_CAN_DUPE=3, SET_MESSAGE=6, SHUTDOWN=7, SET_PERFORMANCE_LEVEL=8,
           GET_SYSTEM_DIRECTORY=9, SET_PIXEL_FORMAT=10, SET_INPUT_DESCRIPTORS=11, SET_KEYBOARD_CALLBACK=12,
           SET_DISK_CONTROL_INTERFACE=13, SET_HW_RENDER=14, GET_VARIABLE=15, SET_VARIABLES=16,
           GET_VARIABLE_UPDATE=17, SET_SUPPORT_NO_GAME=18, GET_LIBRETRO_PATH=19, SET_FRAME_TIME_CALLBACK=21,
           SET_AUDIO_CALLBACK=22, GET_RUMBLE_INTERFACE=23, GET_INPUT_DEVICE_CAPABILITIES=24,
           GET_LOG_INTERFACE=27, GET_PERF_INTERFACE=28, GET_CORE_ASSETS_DIRECTORY=30, GET_SAVE_DIRECTORY=31,
           SET_SYSTEM_AV_INFO=32, SET_PROC_ADDRESS_CALLBACK=33, SET_SUBSYSTEM_INFO=34, SET_CONTROLLER_INFO=35,
           SET_MEMORY_MAPS=36 | EXP, SET_GEOMETRY=37, GET_USERNAME=38, GET_LANGUAGE=39,
           SET_SUPPORT_ACHIEVEMENTS=42 | EXP, SET_SERIALIZATION_QUIRKS=44, GET_AUDIO_VIDEO_ENABLE=47 | EXP,
           GET_FASTFORWARDING=49 | EXP, GET_TARGET_REFRESH_RATE=50 | EXP, GET_INPUT_BITMASKS=51 | EXP,
           GET_CORE_OPTIONS_VERSION=52, SET_CORE_OPTIONS_DISPLAY=55, GET_INPUT_MAX_USERS=61,
           SET_MINIMUM_AUDIO_LATENCY=63, SET_CONTENT_INFO_OVERRIDE=65)
RETRO_DEVICE_JOYPAD = 1
RETRO_DEVICE_ID_JOYPAD_MASK = 256
RETRO_MEMORY_SAVE_RAM = 0
RETRO_MEMORY_SYSTEM_RAM = 2

# our button order (bit 0 = up) -> libretro joypad ids
BUTTONS = ["up", "down", "left", "right", "a", "b", "x", "y", "l", "r", "start", "select"]
_RETRO_ID = {"b": 0, "y": 1, "select": 2, "start": 3, "up": 4, "down": 5, "left": 6, "right": 7,
             "a": 8, "x": 9, "l": 10, "r": 11}
_BIT_TO_RETRO = [_RETRO_ID[n] for n in BUTTONS]


def mask_to_retro(mask):
    """Our 12-bit mask -> libretro joypad bitmask, with opposite directions cancelled."""
    if mask & 3 == 3:
        mask &= ~3
    if mask & 12 == 12:
        mask &= ~12
    out = 0
    for i, rid in enumerate(_BIT_TO_RETRO):
        if mask >> i & 1:
            out |= 1 << rid
    return out


class SystemInfo(ctypes.Structure):
    _fields_ = [("library_name", ctypes.c_char_p), ("library_version", ctypes.c_char_p),
                ("valid_extensions", ctypes.c_char_p), ("need_fullpath", ctypes.c_bool),
                ("block_extract", ctypes.c_bool)]


class GameGeometry(ctypes.Structure):
    _fields_ = [("base_width", ctypes.c_uint), ("base_height", ctypes.c_uint), ("max_width", ctypes.c_uint),
                ("max_height", ctypes.c_uint), ("aspect_ratio", ctypes.c_float)]


class SystemTiming(ctypes.Structure):
    _fields_ = [("fps", ctypes.c_double), ("sample_rate", ctypes.c_double)]


class AvInfo(ctypes.Structure):
    _fields_ = [("geometry", GameGeometry), ("timing", SystemTiming)]


class GameInfo(ctypes.Structure):
    _fields_ = [("path", ctypes.c_char_p), ("data", ctypes.c_void_p), ("size", ctypes.c_size_t),
                ("meta", ctypes.c_char_p)]


class Variable(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("value", ctypes.c_char_p)]


class Message(ctypes.Structure):
    _fields_ = [("msg", ctypes.c_char_p), ("frames", ctypes.c_uint)]


ENV_CB = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_uint, ctypes.c_void_p)
VIDEO_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t)
AUDIO_CB = ctypes.CFUNCTYPE(None, ctypes.c_int16, ctypes.c_int16)
AUDIO_BATCH_CB = ctypes.CFUNCTYPE(ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t)
POLL_CB = ctypes.CFUNCTYPE(None)
STATE_CB = ctypes.CFUNCTYPE(ctypes.c_int16, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint)


def load_library(path):
    lib = ctypes.CDLL(path)
    proto = {
        "retro_set_environment": (None, [ENV_CB]),
        "retro_set_video_refresh": (None, [VIDEO_CB]),
        "retro_set_audio_sample": (None, [AUDIO_CB]),
        "retro_set_audio_sample_batch": (None, [AUDIO_BATCH_CB]),
        "retro_set_input_poll": (None, [POLL_CB]),
        "retro_set_input_state": (None, [STATE_CB]),
        "retro_init": (None, []),
        "retro_deinit": (None, []),
        "retro_api_version": (ctypes.c_uint, []),
        "retro_get_system_info": (None, [ctypes.POINTER(SystemInfo)]),
        "retro_get_system_av_info": (None, [ctypes.POINTER(AvInfo)]),
        "retro_set_controller_port_device": (None, [ctypes.c_uint, ctypes.c_uint]),
        "retro_reset": (None, []),
        "retro_run": (None, []),
        "retro_serialize_size": (ctypes.c_size_t, []),
        "retro_serialize": (ctypes.c_bool, [ctypes.c_void_p, ctypes.c_size_t]),
        "retro_unserialize": (ctypes.c_bool, [ctypes.c_void_p, ctypes.c_size_t]),
        "retro_load_game": (ctypes.c_bool, [ctypes.POINTER(GameInfo)]),
        "retro_unload_game": (None, []),
        "retro_get_memory_data": (ctypes.c_void_p, [ctypes.c_uint]),
        "retro_get_memory_size": (ctypes.c_size_t, [ctypes.c_uint]),
    }
    for name, (res, args) in proto.items():
        fn = getattr(lib, name, None)
        if fn is None:
            if name in ("retro_serialize_size", "retro_serialize", "retro_unserialize",
                        "retro_set_controller_port_device", "retro_api_version"):
                continue
            raise RuntimeError(f"{os.path.basename(path)} is not a libretro core (no {name})")
        fn.restype = res
        fn.argtypes = args
    return lib


class RetroRunner:
    """Runs one core + ROM in its own thread. Every libretro call happens on that thread.

    on_frame(rgb24_6144_bytes) and on_status(dict) are called from the emulator thread."""

    SRAM_EVERY = 30.0

    def __init__(self, core_path, rom_path, save_dir, system_dir, save_name, on_frame, on_status=None,
                 view="fit", enhance=True, panel_fps=30.0, use_numpy=True,
                 system="", on_map=None, show_map=False):
        self.core_path = core_path
        self.rom_path = rom_path
        self.save_dir = save_dir
        self.system_dir = system_dir
        self.save_name = save_name
        self.on_frame = on_frame
        self.on_status = on_status or (lambda s: None)
        self.scaler = Scaler(view, enhance, use_numpy)
        self.map_scaler = Scaler("fit", enhance, use_numpy)
        self.on_map = on_map or (lambda rgb: None)
        self.show_map = bool(show_map)        # with a close-up view: the whole screen as well, for the right panel
        self.next_map = 0.0
        self.system = system
        self.where = None                     # reads the player's place from this game's memory, if it is known
        self.ram = None
        self.mask = 0                         # held buttons, our order
        # Pictures are made on a thread of their own, so the emulator never waits for them. Only the newest
        # screen is kept: when it can't keep up, pictures are skipped.
        self.shot = None
        self.shot_ready = threading.Condition()
        self.painter_err = False
        self.panel_dt = 1.0 / max(1.0, float(panel_fps))
        self.held = 0                 # libretro joypad mask
        self.latched = 0              # pressed since the last frame (short taps still count)
        self.cmds = []                # ("reset",), ("save_state",), ... run between frames
        self.cmd_lock = threading.Lock()
        self.paused = False
        self.running = False
        self.error = None
        self.info = {}
        self.fmt = 0                  # RETRO_PIXEL_FORMAT_0RGB1555 is the libretro default
        self.aspect = 0.0
        self.fps = 60.0
        self.emu_fps = 0.0
        self.panel_fps_now = 0.0
        self.next_panel = 0.0
        self.sent = 0
        self.frames = 0
        self.thread = None
        self.lib = None
        self._keep = []               # ctypes objects the core holds pointers to
        self._strings = {}

    # ── control (any thread) ──
    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._thread, daemon=True, name="retro")
        self.thread.start()

    def stop(self, timeout=10):
        self.running = False
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout)

    def set_mask(self, mask):
        self.mask = mask
        r = mask_to_retro(mask)
        self.latched |= r & ~self.held
        self.held = r

    def set_view(self, view):
        self.scaler.set_view(view)

    def command(self, *cmd):
        with self.cmd_lock:
            self.cmds.append(cmd)

    # ── callbacks (emulator thread) ──
    def _cstr(self, key, value):
        b = ctypes.c_char_p(value.encode())
        self._strings[key] = b
        return b

    def _env(self, cmd, data):
        try:
            return self._env_inner(cmd, data)
        except Exception:
            return False

    def _env_inner(self, cmd, data):
        if cmd == ENV["GET_CAN_DUPE"]:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_bool))[0] = True
            return True
        if cmd == ENV["SET_PIXEL_FORMAT"]:
            fmt = ctypes.cast(data, ctypes.POINTER(ctypes.c_int))[0]
            if fmt in (0, 1, 2):
                self.fmt = fmt
                return True
            return False
        if cmd in (ENV["GET_SYSTEM_DIRECTORY"], ENV["GET_SAVE_DIRECTORY"], ENV["GET_CORE_ASSETS_DIRECTORY"],
                   ENV["GET_LIBRETRO_PATH"]):
            path = {ENV["GET_SYSTEM_DIRECTORY"]: self.system_dir, ENV["GET_SAVE_DIRECTORY"]: self.save_dir,
                    ENV["GET_LIBRETRO_PATH"]: self.core_path}.get(cmd, self.system_dir)
            ctypes.cast(data, ctypes.POINTER(ctypes.c_char_p))[0] = self._cstr(cmd, path)
            return True
        if cmd == ENV["GET_VARIABLE"]:
            ctypes.cast(data, ctypes.POINTER(Variable))[0].value = None
            return False
        if cmd == ENV["GET_VARIABLE_UPDATE"]:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_bool))[0] = False
            return True
        if cmd in (ENV["GET_OVERSCAN"], ENV["GET_FASTFORWARDING"]):
            ctypes.cast(data, ctypes.POINTER(ctypes.c_bool))[0] = False
            return True
        if cmd == ENV["GET_LANGUAGE"]:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_uint))[0] = 0      # English
            return True
        if cmd == ENV["GET_INPUT_MAX_USERS"]:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_uint))[0] = 1
            return True
        if cmd == ENV["GET_INPUT_BITMASKS"]:
            return True
        if cmd == ENV["GET_AUDIO_VIDEO_ENABLE"]:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_int))[0] = 1        # video on, audio off
            return True
        if cmd == ENV["GET_TARGET_REFRESH_RATE"]:
            ctypes.cast(data, ctypes.POINTER(ctypes.c_float))[0] = float(self.fps)
            return True
        if cmd == ENV["SET_GEOMETRY"]:
            g = ctypes.cast(data, ctypes.POINTER(GameGeometry))[0]
            self.aspect = float(g.aspect_ratio)
            return True
        if cmd == ENV["SET_SYSTEM_AV_INFO"]:
            av = ctypes.cast(data, ctypes.POINTER(AvInfo))[0]
            self.aspect = float(av.geometry.aspect_ratio)
            if av.timing.fps > 1:
                self.fps = float(av.timing.fps)
            return True
        if cmd == ENV["SET_MESSAGE"]:
            m = ctypes.cast(data, ctypes.POINTER(Message))[0]
            if m.msg:
                self.on_status({"message": m.msg.decode("utf-8", "replace")[:200]})
            return True
        if cmd == ENV["SHUTDOWN"]:
            self.running = False
            return True
        if cmd in (ENV["SET_INPUT_DESCRIPTORS"], ENV["SET_PERFORMANCE_LEVEL"], ENV["SET_VARIABLES"],
                   ENV["SET_SUPPORT_NO_GAME"], ENV["SET_CONTROLLER_INFO"], ENV["SET_MEMORY_MAPS"],
                   ENV["SET_SUBSYSTEM_INFO"], ENV["SET_SUPPORT_ACHIEVEMENTS"], ENV["SET_SERIALIZATION_QUIRKS"],
                   ENV["SET_CORE_OPTIONS_DISPLAY"], ENV["SET_MINIMUM_AUDIO_LATENCY"],
                   ENV["SET_DISK_CONTROL_INTERFACE"], ENV["SET_CONTENT_INFO_OVERRIDE"]):
            return True
        return False          # everything else (options v1/v2, log, perf, rumble, hw render...): not offered

    def _video(self, data, width, height, pitch):
        if not data:                       # duplicate frame: nothing new to show
            return
        now = time.monotonic()
        if now < self.next_panel - 0.006:  # not sending this one: no conversion work
            return
        late = now - self.next_panel
        self.next_panel = (self.next_panel if late < self.panel_dt else now) + self.panel_dt
        raw = ctypes.string_at(data, pitch * height)
        player = None
        if self.where and self.ram and self.scaler.view in FOLLOW:
            try:
                player = self.where(self.ram)
            except (IndexError, ValueError):
                self.where = None
        with self.shot_ready:
            self.shot = (raw, width, height, pitch, self.fmt, self.aspect, self.mask, player)
            self.shot_ready.notify()

    def _painter(self):
        while True:
            with self.shot_ready:
                while self.shot is None:
                    if not self.running:
                        return
                    self.shot_ready.wait(0.2)
                shot, self.shot = self.shot, None
            try:
                rgb = self.scaler.convert(*shot)
                self.sent += 1
                self.on_frame(rgb)
                now = time.monotonic()
                if self.show_map and self.scaler.view in FOLLOW and now >= self.next_map:
                    self.next_map = now + 0.25               # a quarter second is plenty for an overview
                    self.on_map(self.map_scaler.convert(*shot[:6]))
            except Exception as e:                           # one odd picture must not end the game
                if not self.painter_err:
                    self.painter_err = True
                    self.on_status({"message": f"picture problem: {e}"[:200]})

    def _audio(self, left, right):
        pass

    def _audio_batch(self, data, frames):
        return frames

    def _poll(self):
        pass

    def _state(self, port, device, index, rid):
        if port != 0 or (device & 0xFF) != RETRO_DEVICE_JOYPAD:
            return 0
        m = self.held | self.latched
        if rid == RETRO_DEVICE_ID_JOYPAD_MASK:
            return m
        return 1 if rid < 16 and m >> rid & 1 else 0

    # ── saves ──
    def _sram(self):
        size = self.lib.retro_get_memory_size(RETRO_MEMORY_SAVE_RAM)
        ptr = self.lib.retro_get_memory_data(RETRO_MEMORY_SAVE_RAM)
        return (ptr, size) if ptr and size else (None, 0)

    def _sram_path(self):
        return os.path.join(self.save_dir, self.save_name + ".srm")

    def _load_sram(self):
        ptr, size = self._sram()
        if not ptr:
            return None
        try:
            with open(self._sram_path(), "rb") as f:
                data = f.read(size)
        except OSError:
            data = b""
        if data:
            ctypes.memmove(ptr, data, min(len(data), size))
        return hashlib.md5(ctypes.string_at(ptr, size)).digest()

    def _save_sram(self, last_hash):
        ptr, size = self._sram()
        if not ptr:
            return last_hash
        data = ctypes.string_at(ptr, size)
        h = hashlib.md5(data).digest()
        if h != last_hash:
            tmp = self._sram_path() + ".tmp"
            try:
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, self._sram_path())
            except OSError as e:
                self.on_status({"message": f"could not write the save: {e}"})
                return last_hash
        return h

    def _state_path(self):
        return os.path.join(self.save_dir, self.save_name + ".state")

    def _save_state(self):
        fn = getattr(self.lib, "retro_serialize_size", None)
        size = fn() if fn else 0
        if not size:
            return "this core can't save states"
        buf = ctypes.create_string_buffer(size)
        if not self.lib.retro_serialize(buf, size):
            return "the core refused to save its state"
        with open(self._state_path(), "wb") as f:
            f.write(buf.raw)
        return None

    def _load_state(self):
        if not getattr(self.lib, "retro_unserialize", None):
            return "this core can't load states"
        try:
            with open(self._state_path(), "rb") as f:
                data = f.read()
        except OSError:
            return "no saved state yet"
        buf = ctypes.create_string_buffer(data, len(data))
        if not self.lib.retro_unserialize(buf, len(data)):
            return "the core refused that state"
        return None

    # ── the emulator thread ──
    def _thread(self):
        try:
            self._run()
        except Exception as e:
            self.error = str(e) or e.__class__.__name__
            self.on_status({"error": self.error})
        finally:
            self.running = False
            self.on_status({"stopped": True, "error": self.error})

    def _run(self):
        lib = self.lib = load_library(self.core_path)
        cbs = [ENV_CB(self._env), VIDEO_CB(self._video), AUDIO_CB(self._audio),
               AUDIO_BATCH_CB(self._audio_batch), POLL_CB(self._poll), STATE_CB(self._state)]
        self._keep += cbs
        lib.retro_set_environment(cbs[0])
        lib.retro_init()
        try:
            lib.retro_set_video_refresh(cbs[1])
            lib.retro_set_audio_sample(cbs[2])
            lib.retro_set_audio_sample_batch(cbs[3])
            lib.retro_set_input_poll(cbs[4])
            lib.retro_set_input_state(cbs[5])
            si = SystemInfo()
            lib.retro_get_system_info(ctypes.byref(si))
            self.info = {"core": (si.library_name or b"").decode(errors="replace"),
                         "core_version": (si.library_version or b"").decode(errors="replace")}
            path_b = os.path.abspath(self.rom_path).encode()
            try:
                with open(self.rom_path, "rb") as f:
                    self.where = camera.known(self.system, f.read(1 << 17))
            except (OSError, IndexError):
                pass
            gi = GameInfo(path=path_b, data=None, size=0, meta=None)
            buf = None
            if not si.need_fullpath:
                with open(self.rom_path, "rb") as f:
                    rom = f.read()
                buf = ctypes.create_string_buffer(rom, len(rom))
                gi.data = ctypes.addressof(buf)
                gi.size = len(rom)
            self._keep += [path_b, buf, gi]
            if not lib.retro_load_game(ctypes.byref(gi)):
                raise RuntimeError(f"the {self.info['core'] or 'emulator'} core could not load this ROM")
            try:
                av = AvInfo()
                lib.retro_get_system_av_info(ctypes.byref(av))
                if av.timing.fps > 1:
                    self.fps = float(av.timing.fps)
                if not self.aspect:
                    self.aspect = float(av.geometry.aspect_ratio)
                if getattr(lib, "retro_set_controller_port_device", None):
                    lib.retro_set_controller_port_device(0, RETRO_DEVICE_JOYPAD)
                self._loop(lib)
            finally:
                lib.retro_unload_game()
        finally:
            lib.retro_deinit()

    def _loop(self, lib):
        sram_hash = self._load_sram()
        size = lib.retro_get_memory_size(RETRO_MEMORY_SYSTEM_RAM) if self.where else 0
        ptr = lib.retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM) if size else None
        self.ram = (ctypes.c_uint8 * size).from_address(ptr) if ptr else None
        painter = threading.Thread(target=self._painter, daemon=True, name="painter")
        painter.start()
        last_sram = time.monotonic()
        self.on_status({"started": True, "fps_target": round(self.fps, 2), **self.info})
        frame_dt = 1.0 / self.fps
        next_t = time.monotonic()
        stat_t, stat_frames, stat_sent = next_t, 0, 0
        try:
            while self.running:
                with self.cmd_lock:
                    cmds, self.cmds = self.cmds, []
                for c in cmds:
                    if c[0] == "reset":
                        lib.retro_reset()
                    elif c[0] == "save_state":
                        err = self._save_state()
                        self.on_status({"message": err or "state saved"})
                    elif c[0] == "load_state":
                        err = self._load_state()
                        self.on_status({"message": err or "state loaded"})
                now = time.monotonic()
                if now - last_sram > self.SRAM_EVERY:
                    last_sram = now
                    sram_hash = self._save_sram(sram_hash)
                if now - stat_t >= 1.0:
                    self.emu_fps = stat_frames / (now - stat_t)
                    self.panel_fps_now = (self.sent - stat_sent) / (now - stat_t)
                    stat_t, stat_frames, stat_sent = now, 0, self.sent
                    self.on_status({"emu_fps": round(self.emu_fps, 1), "fps": round(self.panel_fps_now, 1),
                                    "speed": round(100 * self.emu_fps / self.fps), "paused": self.paused})
                    # a heavy game that runs slow: fewer pictures, full speed first
                    if not self.paused and self.frames > 2 * self.fps and self.emu_fps < 0.95 * self.fps:
                        self.panel_dt = max(self.panel_dt, 1.0 / 30)
                if self.paused:
                    time.sleep(0.05)
                    next_t = time.monotonic()
                    continue
                if now < next_t:
                    time.sleep(next_t - now)
                lib.retro_run()
                self.latched = 0
                self.frames += 1
                stat_frames += 1
                next_t += frame_dt
                if time.monotonic() - next_t > 0.25:       # too slow (or was paused): don't try to catch up
                    next_t = time.monotonic()
        finally:
            self._save_sram(sram_hash)
            self.running = False
            painter.join(2)


# ── child process ─────────────────────────────────────────────────────────────
def child_main(conf):
    # The protocol goes over a private copy of stdout; the core's own printf output goes to stderr.
    out = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)
    out_lock = threading.Lock()

    def write(b):
        with out_lock:
            try:
                out.write(b)
            except OSError:
                os._exit(0)

    def on_frame(rgb):
        write(b"F" + rgb)

    def on_status(d):
        j = json.dumps(d).encode()
        write(b"J" + struct.pack("<I", len(j)) + j)

    r = RetroRunner(conf["core"], conf["rom"], conf["save_dir"], conf["system_dir"], conf["save_name"],
                    on_frame, on_status, conf.get("view", "fit"), conf.get("enhance", True),
                    conf.get("panel_fps", 30), system=conf.get("system", ""),
                    on_map=lambda rgb: write(b"G" + rgb), show_map=conf.get("map", False))
    r.start()
    inp = sys.stdin.buffer

    def read(n):
        b = b""
        while len(b) < n:
            c = inp.read(n - len(b))
            if not c:
                return None
            b += c
        return b

    while r.running or r.thread.is_alive():
        k = read(1)
        if k is None or k == b"Q":
            break
        if k == b"K":
            m = read(2)
            if m is None:
                break
            r.set_mask(struct.unpack("<H", m)[0])
        elif k == b"V":
            v = read(1)
            if v is None:
                break
            r.set_view(VIEWS[min(len(VIEWS) - 1, v[0])])
        elif k == b"M":
            v = read(1)
            if v is None:
                break
            r.show_map = bool(v[0])
        elif k == b"P":
            v = read(1)
            if v is None:
                break
            r.paused = bool(v[0])
        elif k == b"R":
            r.command("reset")
        elif k == b"S":
            r.command("save_state")
        elif k == b"L":
            r.command("load_state")
    r.stop(15)
    out.close()


if __name__ == "__main__":
    child_main(json.loads(sys.argv[1]))
    os._exit(0)          # don't wait for the core's own threads, if it left any
