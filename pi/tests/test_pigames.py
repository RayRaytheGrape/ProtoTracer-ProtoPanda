"""Pi games tests: run with  python3 pi/tests/test_pigames.py  (needs Pillow; numpy optional).

Covers uploads (names, zips, packs), the built-in packs, view modes, controls (HTTP, UDP, expiry),
the HTTP contract through the real handler, the panel layout preference, and the libretro frontend:
against ctypes mocks always, and against a tiny fake core built from fixtures/fake_libretro.c when a
C compiler is around (gcc/cc/clang, or MSVC on Windows). Nothing is downloaded; build output goes
to a temp folder.
"""
import ctypes
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.dirname(HERE)
sys.path.insert(0, PI)

import protopanda_bridge as pb  # noqa: E402
from pigames import manager as mg  # noqa: E402
from pigames import retro, scale  # noqa: E402
from pigames.canvas import Canvas, sprite  # noqa: E402

FAILS = []
PASSES = [0]


def check(name, cond, detail=""):
    if cond:
        PASSES[0] += 1
        print("ok   " + name)
    else:
        FAILS.append(name)
        print("FAIL " + name + (f"  ({detail})" if detail else ""))


def wait_for(fn, timeout=5.0, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(step)
    return bool(fn())


class FakeMedia:
    def __init__(self):
        self.frames = []
        self.bad = 0
        self.source = None
        self.loading = ""
        self.source_gen = 0
        self.live_blocked_until = 0
        self.settings = {"enhance": True}
        self.stopped = 0

    def show_frame(self, rgb, right=None):
        if right is not None:
            self.rights = getattr(self, "rights", []) + [bytes(right)]
        if len(rgb) != 6144:
            self.bad += 1
        self.frames.append(bytes(rgb))

    def publish(self):
        pass

    def stop(self):
        self.stopped += 1


class FakeBridge:
    connected = True
    flashing = False
    status, faces, log = {}, [], []

    def __init__(self):
        self.media = FakeMedia()
        self.events = []
        self.logs = []
        self.sdr = None
        self.updater = None
        self.pigames = None

    def publish(self, kind, data):
        self.events.append((kind, data))

    def add_log(self, line):
        self.logs.append(line)

    def send(self, obj, force=False):
        return True, None


def upload(pg, name, data):
    return pg.upload(name, io.BytesIO(data), len(data))


def make_zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, d in entries:
            z.writestr(n, d)
    return buf.getvalue()


def files_under(root):
    return {os.path.relpath(os.path.join(d, f), root).replace("\\", "/") for d, _, fs in os.walk(root) for f in fs}


# ── pure helpers ─────────────────────────────────────────────────────────────
def test_helpers():
    check("mask: up+a", mg.names_to_mask(["up", "a", "bogus"]) == (1 | 16))
    check("mask: names back", mg.mask_to_names(1 | 16 | 2048) == frozenset({"up", "a", "select"}))
    r = retro.mask_to_retro(1 | 16)                      # up + a -> retro UP(4) + A(8)
    check("retro ids: up, a", r == (1 << 4 | 1 << 8), r)
    check("retro ids: b, start", retro.mask_to_retro(32 | 1024) == (1 << 0 | 1 << 3))
    check("retro: up+down cancel", retro.mask_to_retro(1 | 2 | 16) == 1 << 8)
    check("retro: left+right cancel", retro.mask_to_retro(4 | 8) == 0)
    c = Canvas()
    c.clear((10, 20, 30))
    c.pixel(-1, 5, (255, 0, 0))
    c.pixel(63, 31, (255, 0, 0))
    w = c.text("Hi 42!", 0, 0, (255, 255, 255))
    c.rect(60, 0, 10, 10, "#00ff00")
    c.line(0, 31, 63, 0, 0x0000FF)
    c.blit(sprite(["r.r", ".r."], {"r": (255, 0, 0)}), 30, 20)
    b = c.tobytes()
    check("canvas: 6144 bytes", len(b) == 6144)
    check("canvas: text width 6*4-1", w == 23, w)
    check("canvas: pixel clipped / set", c.get(63, 31) == (255, 0, 255) or c.get(63, 31) == (255, 0, 0))
    check("canvas: sprite transparent", c.get(31, 20) != (255, 0, 0) and c.get(30, 20) == (255, 0, 0))


# ── view modes ───────────────────────────────────────────────────────────────
def test_scale():
    box, size, off = scale.layout(256, 240, "fit", 4 / 3)
    check("fit NES 4:3 -> 43x32 centred", size == (43, 32) and off == (10, 0), (size, off))
    box, size, off = scale.layout(256, 240, "fill", 4 / 3)
    check("fill NES crops height to 2:1", size == (64, 32) and box[2] - box[0] == 256 and box[3] - box[1] == 160,
          box)
    box, size, off = scale.layout(256, 240, "zoom", 4 / 3)
    check("zoom NES = centre 128x64", box == (64, 88, 192, 152) and size == (64, 32), box)
    box, size, off = scale.layout(160, 144, "fit", 10 / 9)
    check("fit GB -> 36x32", size == (36, 32), size)
    box, size, off = scale.layout(240, 160, "zoom", 1.5)
    check("zoom GBA = 128x64", (box[2] - box[0], box[3] - box[1]) == (128, 64), box)
    # a solid colour comes out as that colour, through each pixel format and both scalers
    w, h = 256, 240
    frames = {
        scale.FMT_RGB565: (struct.pack("<H", 0xF800) * (w * h), w * 2),                    # red
        scale.FMT_XRGB8888: (bytes((0, 255, 0, 0)) * (w * h), w * 4),                      # green (B,G,R,X)
        scale.FMT_0RGB1555: (struct.pack("<H", 0x001F) * (w * h), w * 2),                  # blue
    }
    want = {scale.FMT_RGB565: 0, scale.FMT_XRGB8888: 1, scale.FMT_0RGB1555: 2}
    for use_np in ([True, False] if scale.np is not None else [False]):
        for fmt, (raw, pitch) in frames.items():
            for view in scale.VIEWS:
                s = scale.Scaler(view, enhance=False, use_numpy=use_np)
                out = s.convert(raw, w, h, pitch, fmt, 4 / 3)
                ok = len(out) == 6144
                mid = out[(16 * 64 + 32) * 3:(16 * 64 + 32) * 3 + 3]
                ok = ok and mid[want[fmt]] > 240 and sum(mid) - mid[want[fmt]] < 20
                if view == "fit":
                    ok = ok and out[(16 * 64) * 3:(16 * 64) * 3 + 3] == b"\0\0\0"      # letterbox column
                check(f"scale {'numpy' if use_np else 'pillow'} fmt{fmt} {view}", ok, mid)
    s = scale.Scaler("fit", enhance=True)
    check("scale with LED enhance: 6144", len(s.convert(frames[2][0], w, h, w * 2, 2, 4 / 3)) == 6144)
    # padded pitch (cores often have wider lines than the picture)
    raw = (struct.pack("<H", 0x07E0) * 160 + b"\x00" * 64) * 144
    out = scale.Scaler("fill", enhance=False).convert(raw, 160, 144, 160 * 2 + 64, 2, 10 / 9)
    check("scale: padded pitch ignored", out[(16 * 64 + 2) * 3 + 1] > 240 and out[(16 * 64 + 2) * 3] < 10)


# ── uploads and library ──────────────────────────────────────────────────────
def test_uploads(pg, root):
    before_outside = set(os.listdir(os.path.dirname(root)))
    ok, gid, name, err = upload(pg, "../../evil.nes", b"NES\x1a" + b"\0" * 100)
    check("upload: path stripped", ok and gid == "rom:evil.nes", (ok, gid, err))
    ok, gid, name, err = upload(pg, "Super Fun Game!.SFC", b"x" * 1000)
    check("upload: name sanitised, ext kept", ok and gid == "rom:Super_Fun_Game.SFC" and name == "Super Fun Game", gid)
    ok, *_, err = upload(pg, ".hidden.nes", b"x")
    check("upload: dot file refused", not ok)
    ok, *_, err = upload(pg, "virus.exe", b"MZ")
    check("upload: other types refused", not ok and "unsupported" in err, err)
    ok, *_, err = pg.upload("big.gba", io.BytesIO(b""), mg.MAX_UPLOAD + 1)
    check("upload: over 64 MB refused", not ok)
    ok, *_, err = pg.upload("short.gba", io.BytesIO(b"abc"), 10)
    check("upload: cut short refused", not ok and "short" in err, err)
    z = make_zip([("folder/My Rom.gb", b"G" * 300), ("folder/readme.txt", b"hi")])
    ok, gid, name, err = upload(pg, "pack.zip", z)
    check("zip with one ROM -> roms/", ok and gid == "rom:My_Rom.gb"
          and os.path.getsize(os.path.join(root, "roms", "My_Rom.gb")) == 300, (gid, err))
    ok, *_, err = upload(pg, "two.zip", make_zip([("a.nes", b"1"), ("b.nes", b"2")]))
    check("zip with two ROMs refused", not ok and "2 ROMs" in err, err)
    ok, *_, err = upload(pg, "empty.zip", make_zip([("notes.txt", b"x")]))
    check("zip without a game refused", not ok, err)
    ok, *_, err = upload(pg, "bad.zip", b"PK not really")
    check("broken zip refused", not ok and "zip" in err, err)
    game = (b"class Game:\n    fps = 20\n    def __init__(self, api):\n        self.x = 0\n"
            b"        self.img = api.load_image('art/dot.png')\n"
            b"    def update(self, dt, keys):\n        self.x = (self.x + 1) % 64\n"
            b"    def draw(self, c):\n        c.blit(self.img, self.x, 10)\n        c.text('OK', 0, 0, (255,255,255))\n")
    png = io.BytesIO()
    from PIL import Image
    Image.new("RGBA", (2, 2), (255, 0, 0, 255)).save(png, "PNG")
    z = make_zip([("Cool Game/game.py", game), ("Cool Game/game.json", json.dumps({"name": "Cool Game",
                  "author": "me"})), ("Cool Game/art/dot.png", png.getvalue()), ("../evil.txt", b"x"),
                  ("Cool Game/../../evil2.txt", b"x"), ("__MACOSX/._game.py", b"junk")])
    ok, gid, name, err = upload(pg, "whatever.zip", z)
    check("pack zip -> packs/<folder>", ok and gid == "pack:Cool_Game" and name == "Cool Game", (gid, name, err))
    files = files_under(os.path.join(root, "packs", "Cool_Game"))
    check("pack zip: only the pack's files", files == {"game.py", "game.json", "art/dot.png"}, files)
    ok, gid, name, err = upload(pg, "tiny.game.py", b"class Game:\n    def __init__(self, api): pass\n"
                                b"    def update(self, dt, keys): pass\n    def draw(self, c): c.rect(0,0,4,4,(0,255,0))\n")
    check("single game.py upload -> pack", ok and gid == "pack:tiny_game", (gid, err))
    after_outside = set(os.listdir(os.path.dirname(root)))
    check("nothing written outside pigames/", before_outside == after_outside, after_outside - before_outside)
    every = files_under(root)
    check("no stray temp files", not any(f.startswith("tmp/") for f in every), [f for f in every if f.startswith("tmp/")])
    games = {g["id"]: g for g in pg.games()}
    check("library: 3 built-ins", sum(1 for g in games.values() if g["builtin"]) == 3, list(games))
    need = {"id", "name", "kind", "system", "size", "added", "builtin"}
    check("library: fields", all(need <= set(g) for g in games.values()))
    check("library: rom system", games.get("rom:My_Rom.gb", {}).get("system") == "gb")
    check("library: pack system", games.get("pack:Cool_Game", {}).get("system") == "pack")
    ok, err = pg.delete("builtin:glowmoth")
    check("delete built-in refused", not ok, err)
    ok, err = pg.delete("rom:evil.nes")
    check("delete ROM", ok and "rom:evil.nes" not in {g["id"] for g in pg.games()}, err)
    ok, err = pg.delete("rom:../../etc/passwd")
    check("delete with a path refused", not ok)
    check("ids with paths never resolve", not any(pg.resolve(i) for i in (
        "rom:..\\evil.nes", "rom:/etc/x.nes", "pack:..", "builtin:../packs/Cool_Game", "pack:.", "rom:", "nope")))
    with open(os.path.join(root, "roms", "My Game (USA).nes"), "wb") as f:     # copied in by hand
        f.write(b"NES\x1a")
    g = pg.resolve("rom:My Game (USA).nes")
    check("ROM copied in by hand (spaces) can start", g and g["system"] == "nes" and g["name"] == "My Game (USA)", g)
    os.unlink(os.path.join(root, "roms", "My Game (USA).nes"))


# ── packs ────────────────────────────────────────────────────────────────────
def test_packs(pg, bridge):
    for gid in ("builtin:glowmoth", "builtin:hexlane", "builtin:sparkjar", "pack:Cool_Game"):
        bridge.media.frames.clear()
        ok, err = pg.start(gid)
        # press A now and then so the built-ins leave their title screens
        for i in range(12):
            pg.set_keys(["a"] if i % 2 == 0 else ["right"])
            time.sleep(0.1)
        r = pg.running()
        n = len(bridge.media.frames)
        check(f"{gid}: runs and makes frames", ok and r and r["id"] == gid and n >= 8 and not r["error"],
              (ok, err, n, r))
        check(f"{gid}: frames are 6144 bytes", bridge.media.bad == 0)
        check(f"{gid}: frames change", len(set(bridge.media.frames)) > 3, len(set(bridge.media.frames)))
    pg.set_keys([])
    ok, _ = pg.set_paused(True)
    time.sleep(0.2)
    n = len(bridge.media.frames)
    time.sleep(1.5)
    r = pg.running()
    check("pause: no new game frames, pause picture kept alive",
          ok and r["paused"] and 1 <= len(bridge.media.frames) - n <= 3, len(bridge.media.frames) - n)
    pg.set_paused(False)
    check("unpause", not pg.running()["paused"])
    pg.stop()
    check("stop: running is null", pg.running() is None)
    # a pack that crashes stops with its error shown, and the bridge carries on
    bad = os.path.join(pg.dirs["packs"], "crashy")
    os.makedirs(bad, exist_ok=True)
    with open(os.path.join(bad, "game.py"), "w") as f:
        f.write("class Game:\n    def __init__(self, api):\n        self.n = 0\n"
                "    def update(self, dt, keys):\n        self.n += 1\n        if self.n > 5:\n            1 / 0\n"
                "    def draw(self, c):\n        c.pixel(self.n, 0, (255, 255, 255))\n")
    ok, err = pg.start("pack:crashy")
    wait_for(lambda: (pg.running() or {}).get("error"), 3)
    r = pg.running()
    check("crashing pack: error in status", ok and r and r["error"] and "ZeroDivisionError" in r["error"]
          and "line 7" in r["error"], r)
    check("crashing pack: not active", not pg.active())
    ok, err = pg.start("builtin:sparkjar")
    check("start after a crash works", ok and pg.running()["error"] is None)
    pg.stop()
    ok, err = pg.start("pack:nope")
    check("start unknown id refused", not ok)
    # the complete example in docs/pi-games.md runs as written
    doc = os.path.join(PI, "..", "docs", "pi-games.md")
    if os.path.exists(doc):
        text = open(doc, encoding="utf-8").read()
        start = text.index("### A complete example")
        code = text[text.index("```python", start) + 9:text.index("```", text.index("```python", start) + 9)]
        ex = os.path.join(pg.dirs["packs"], "doc_example")
        os.makedirs(ex, exist_ok=True)
        with open(os.path.join(ex, "game.py"), "w", encoding="utf-8") as f:
            f.write(code)
        bridge.media.frames.clear()
        ok, err = pg.start("pack:doc_example")
        for i in range(8):
            pg.set_keys(["right", "a"] if i % 2 else ["down"])
            time.sleep(0.1)
        pg.set_keys([])
        r = pg.running()
        check("docs example pack runs", ok and r and not r["error"] and len(bridge.media.frames) > 3, r)
        pg.stop()


# ── controls ─────────────────────────────────────────────────────────────────
def test_input(pg):
    pg.set_keys(["left", "b"])
    check("HTTP-style keys -> mask", pg.mask == (4 | 32))
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    wait_for(lambda: pg.udp_ok is not None, 2)
    s.sendto(b"PPG1" + struct.pack("<H", 1 | 16), ("127.0.0.1", pg.udp_port))
    check("UDP packet -> mask", wait_for(lambda: pg.mask == 17, 2), pg.mask)
    s.sendto(b"XXXX" + struct.pack("<H", 2), ("127.0.0.1", pg.udp_port))
    s.sendto(b"PPG1", ("127.0.0.1", pg.udp_port))
    time.sleep(0.2)
    check("UDP junk ignored", pg.mask == 17)
    held, pressed = pg._pack_input()
    check("pack input: held + just pressed", held == {"up", "a"} and {"up", "a"} <= pressed, (held, pressed))
    held, pressed = pg._pack_input()
    check("just pressed is reported once", held == {"up", "a"} and not pressed, pressed)
    pg.set_keys(["start"])
    pg.set_keys([])
    held, pressed = pg._pack_input()
    check("a quick tap still counts once", not held and pressed == {"start"}, (held, pressed))
    old = mg.HOLD_EXPIRE_S
    mg.HOLD_EXPIRE_S = 0.5
    try:
        s.sendto(b"PPG1" + struct.pack("<H", 8), ("127.0.0.1", pg.udp_port))
        wait_for(lambda: pg.mask == 8, 2)
        time.sleep(0.3)
        check("held while packets keep coming", pg.mask == 8)
        check("released after the timeout", wait_for(lambda: pg.mask == 0, 2))
    finally:
        mg.HOLD_EXPIRE_S = old
    s.close()


# ── HTTP contract through the real handler ───────────────────────────────────
def http(base, method, path, body=None, ctype="application/json"):
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_http(pg, bridge):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), pb.make_handler(bridge))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        code, st = http(base, "GET", "/api/pigames")
        check("GET: 200 + keys", code == 200 and set(st) >= {"systems", "games", "running", "view", "cores_hint"}, st.keys())
        sysd = {s["id"]: s for s in st["systems"]}
        check("GET: systems", set(sysd) == {"nes", "gb", "gba", "sms", "md", "snes"}
              and all(set(s) >= {"id", "name", "exts", "ready", "core", "note"} for s in st["systems"]))
        check("GET: SNES slow note", "slow" in sysd["snes"]["note"])
        check("GET: cores_hint form", st["cores_hint"] == "" or st["cores_hint"].startswith("sudo apt install libretro-"))
        code, r = http(base, "POST", "/api/pigames/upload?name=Hello%20World.nes", b"NES\x1a" + b"\0" * 64,
                       "application/octet-stream")
        check("upload: ok/id/name", code == 200 and r == {"ok": True, "id": "rom:Hello_World.nes", "name": "Hello World"}, r)
        code, r = http(base, "POST", "/api/pigames/upload?name=evil.sh", b"rm -rf /", "application/octet-stream")
        check("upload: bad type -> ok false", code == 400 and r["ok"] is False and r["error"], r)
        bridge.events.clear()
        code, r = http(base, "POST", "/api/pigames", {"action": "start", "id": "builtin:hexlane"})
        check("start: ok + state", code == 200 and r["ok"] and r["running"]["id"] == "builtin:hexlane"
              and set(r["running"]) >= {"id", "name", "system", "fps", "paused", "error"}, r.get("running"))
        check("SSE pigame on start", any(k == "pigame" and d and d["id"] == "builtin:hexlane" for k, d in bridge.events))
        time.sleep(1.3)
        check("SSE pigame about once a second", sum(1 for k, d in bridge.events if k == "pigame") >= 2)
        code, r = http(base, "POST", "/api/pigames/input", {"keys": ["up", "a"]})
        check("input: ok", code == 200 and r == {"ok": True} and pg.mask == 17, (r, pg.mask))
        code, r = http(base, "POST", "/api/pigames/input", {"keys": ["up", "a"]})
        check("input: same keys again not merged/refused", code == 200 and "dup" not in r)
        code, r = http(base, "POST", "/api/pigames/input", {"nope": 1})
        check("input: bad body 400", code == 400)
        code, r = http(base, "POST", "/api/pigames", {"action": "pause"})
        check("pause toggles on", code == 200 and r["running"]["paused"] is True)
        time.sleep(0.4)
        code, r = http(base, "POST", "/api/pigames", {"action": "pause"})
        check("pause toggles off", code == 200 and r["running"]["paused"] is False)
        code, r = http(base, "POST", "/api/pigames", {"action": "reset"})
        check("reset", code == 200 and r["ok"])
        code, r = http(base, "POST", "/api/pigames", {"action": "view", "view": "zoom"})
        check("view zoom saved", code == 200 and r["view"] == "zoom"
              and json.load(open(pg.settings_path))["view"] == "zoom")
        code, r = http(base, "POST", "/api/pigames", {"action": "view", "view": "huge"})
        check("view: bad value refused", code == 409 and r["ok"] is False and r["view"] == "zoom")
        code, r = http(base, "POST", "/api/pigames", {"action": "view", "view": "next"})
        check("view next", code == 200 and r["view"] == "near" and "close" in r["views"])
        code, r = http(base, "POST", "/api/pigames", {"action": "map", "on": True})
        check("whole screen on the right: saved", code == 200 and r["map"] is True and json.load(open(pg.settings_path))["map"] is True)
        code, r = http(base, "POST", "/api/pigames", {"action": "stop"})
        check("stop: running null", code == 200 and r["ok"] and r["running"] is None)
        check("SSE pigame null on stop", bridge.events and bridge.events[-1] == ("pigame", None), bridge.events[-1:])
        code, r = http(base, "POST", "/api/pigames", {"action": "delete", "id": "builtin:hexlane"})
        check("delete built-in -> ok false", code == 409 and r["ok"] is False)
        code, r = http(base, "POST", "/api/pigames", {"action": "delete", "id": "rom:Hello_World.nes"})
        check("delete ROM via HTTP", code == 200 and all(g["id"] != "rom:Hello_World.nes" for g in r["games"]))
        code, r = http(base, "POST", "/api/pigames", {"action": "fly"})
        check("unknown action 400", code == 400 and r["ok"] is False)
        code, r = http(base, "POST", "/api/pigames", {"action": "start", "id": "rom:Super_Fun_Game.SFC"})
        ready = {s["id"]: s["ready"] for s in pg.systems()}["snes"]
        check("start ROM without a core -> helpful error", ready or (code == 409 and "core" in r["error"]), r.get("error"))
        code, r = http(base, "GET", "/api/state")
        check("other routes still answer", code == 200 and "connected" in r)
    finally:
        srv.shutdown()
        srv.server_close()


def test_layout():
    tmp = tempfile.mkdtemp(prefix="pp-layout-")
    try:
        b = pb.Bridge.__new__(pb.Bridge)
        sent = []
        b.send = lambda obj, force=False: (sent.append(obj), (True, None))[1]
        b.prefs_path = os.path.join(tmp, "settings.json")
        b.prefs = {"layout": "copy"}
        b.layout_sent = False
        b._sync_layout({"type": "status"})
        check("layout: old firmware (no key) left alone", not sent)
        b._sync_layout({"type": "status", "layout": "copy"})
        check("layout: same as wanted -> nothing sent", not sent)
        b._sync_layout({"type": "status", "layout": "mirror"})
        b._sync_layout({"type": "status", "layout": "mirror"})
        check("layout: differs -> sent once", sent == [{"cmd": "layout", "media": "copy"}], sent)
        b.remember_layout("mirror")
        check("layout: choice saved", json.load(open(b.prefs_path))["layout"] == "mirror")
        b.layout_sent = False                         # what a hello / reconnect does
        b._sync_layout({"type": "status", "layout": "copy"})
        check("layout: re-sent after reconnect", sent[-1] == {"cmd": "layout", "media": "mirror"}, sent)
        b.remember_layout("sideways")
        check("layout: junk not saved", json.load(open(b.prefs_path))["layout"] == "mirror")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── libretro frontend against ctypes mocks ───────────────────────────────────
class MockLib:
    """Behaves like a core loaded with ctypes: calls the frontend's callbacks the way a core does."""

    def __init__(self, fmt=2):
        self.fmt = fmt
        self.sram = ctypes.create_string_buffer(256)
        self.frames = 0
        self.mask_seen = []
        self.env_results = {}
        self.loaded = None

    def retro_set_environment(self, cb):
        self.env = cb
        yes = ctypes.c_bool(False)
        self.env_results["dupe"] = cb(3, ctypes.addressof(yes)) and yes.value

    def retro_set_video_refresh(self, cb):
        self.video = cb

    def retro_set_audio_sample(self, cb):
        self.audio = cb

    def retro_set_audio_sample_batch(self, cb):
        self.batch = cb

    def retro_set_input_poll(self, cb):
        self.poll = cb

    def retro_set_input_state(self, cb):
        self.state = cb

    def retro_init(self):
        p = ctypes.c_char_p()
        self.env_results["sysdir"] = self.env(9, ctypes.addressof(p)) and p.value.decode()
        p = ctypes.c_char_p()
        self.env_results["savedir"] = self.env(31, ctypes.addressof(p)) and p.value.decode()
        f = ctypes.c_int(self.fmt)
        self.env_results["fmt"] = self.env(10, ctypes.addressof(f))
        v = retro.Variable(b"opt", b"x")
        self.env_results["var"] = (self.env(15, ctypes.addressof(v)), v.value)
        self.env_results["unknown"] = self.env(4242, None)

    def retro_deinit(self):
        pass

    def retro_get_system_info(self, ref):
        si = ref._obj
        si.library_name = b"Mock"
        si.library_version = b"0"
        si.need_fullpath = False

    def retro_load_game(self, ref):
        gi = ref._obj
        self.loaded = (gi.path, gi.size, ctypes.string_at(gi.data, gi.size) if gi.data else None)
        return True

    def retro_get_system_av_info(self, ref):
        av = ref._obj
        av.geometry.base_width, av.geometry.base_height, av.geometry.aspect_ratio = 64, 32, 2.0
        av.timing.fps = 60.0

    def retro_set_controller_port_device(self, port, dev):
        pass

    def retro_run(self):
        self.poll()
        m = 0
        for rid in range(12):
            if self.state(0, 1, 0, rid):
                m |= 1 << rid
        self.mask_seen.append(m)
        if m & (1 << 8):
            self.sram[0] = 0x55
        self.frames += 1
        self.audio(1, 1)
        buf = (ctypes.c_uint16 * (64 * 32))(*([0x07E0 if self.frames % 2 else 0xF800] * (64 * 32)))
        self.video(ctypes.addressof(buf), 64, 32, 128)
        self.video(None, 64, 32, 0)                       # a dupe right after: must be ignored

    def retro_reset(self):
        self.frames = 0

    def retro_unload_game(self):
        pass

    def retro_get_memory_data(self, mid):
        return ctypes.addressof(self.sram) if mid == 0 else None

    def retro_get_memory_size(self, mid):
        return 256 if mid == 0 else 0

    def retro_serialize_size(self):
        return 0


def test_retro_mock(tmp):
    rom = os.path.join(tmp, "game.nes")
    with open(rom, "wb") as f:
        f.write(b"ROMDATA")
    saves = os.path.join(tmp, "saves")
    os.makedirs(saves, exist_ok=True)
    with open(os.path.join(saves, "game.srm"), "wb") as f:
        f.write(b"\x11" * 256)
    lib = MockLib()
    real = retro.load_library
    retro.load_library = lambda path: lib
    frames, status = [], []
    try:
        r = retro.RetroRunner("mock_libretro.so", rom, saves, tmp, "game", frames.append, status.append,
                              enhance=False)
        r.start()
        wait_for(lambda: lib.frames > 5, 3)
        check("mock: SRAM loaded at start", lib.sram[1] == b"\x11", lib.sram[1])
        r.set_mask(16)                                     # a
        wait_for(lambda: lib.sram[0] == b"\x55", 2)
        r.set_mask(0)
        time.sleep(0.5)
        r.stop()
    finally:
        retro.load_library = real
    e = lib.env_results
    check("mock env: GET_CAN_DUPE true", e.get("dupe") is True)
    check("mock env: system/save dirs", e.get("sysdir") == tmp and e.get("savedir") == saves, e)
    check("mock env: SET_PIXEL_FORMAT accepted", e.get("fmt") is True)
    check("mock env: GET_VARIABLE -> false, NULL", e.get("var") == (False, None), e.get("var"))
    check("mock env: unknown -> false", e.get("unknown") is False)
    check("mock: ROM passed as data (need_fullpath false)", lib.loaded and lib.loaded[1] == 7
          and lib.loaded[2] == b"ROMDATA", lib.loaded)
    check("mock: A held reaches the core", any(m & (1 << 8) for m in lib.mask_seen))
    check("mock: about 30 panel frames/s from 60", 0.3 < len(frames) / max(1, lib.frames) < 0.7,
          (len(frames), lib.frames))
    check("mock: frames 6144 bytes", frames and all(len(f) == 6144 for f in frames))
    with open(os.path.join(saves, "game.srm"), "rb") as f:
        data = f.read()
    check("mock: SRAM written on stop", data[:2] == b"\x55\x11", data[:2])
    check("mock: status reported", any(s.get("started") for s in status) and any(s.get("stopped") for s in status))


# ── the fake core in C ───────────────────────────────────────────────────────
def build_fake_core(tmp):
    src = os.path.join(HERE, "fixtures", "fake_libretro.c")
    ext = ".dll" if os.name == "nt" else (".dylib" if sys.platform == "darwin" else ".so")
    out = os.path.join(tmp, "fake" + ext)
    for cc in ("gcc", "cc", "clang"):
        if shutil.which(cc):
            r = subprocess.run([cc, "-shared", "-fPIC", "-O2", "-o", out, src], capture_output=True, text=True)
            if r.returncode == 0 and os.path.exists(out):
                return out, cc
    if os.name == "nt":
        vswhere = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                               "Microsoft Visual Studio", "Installer", "vswhere.exe")
        if os.path.exists(vswhere):
            r = subprocess.run([vswhere, "-latest", "-products", "*", "-property", "installationPath"],
                               capture_output=True, text=True)
            for inst in r.stdout.splitlines():
                vcvars = os.path.join(inst.strip(), "VC", "Auxiliary", "Build", "vcvars64.bat")
                if not os.path.exists(vcvars):
                    continue
                bat = os.path.join(tmp, "build.bat")
                with open(bat, "w") as f:
                    f.write(f'@call "{vcvars}" >nul\r\ncl /nologo /LD /MD /O2 "{src}" /Fe:"{out}" /Fo:"{tmp}\\\\"\r\n')
                r = subprocess.run(["cmd", "/c", bat], capture_output=True, text=True, cwd=tmp)
                if os.path.exists(out):
                    return out, "msvc"
    return None, None


def test_retro_native(core, tmp):
    for fmt in (0, 1, 2):
        path = os.path.join(tmp, f"fmt{fmt}_{os.path.basename(core)}")
        shutil.copy(core, path)                          # a fresh copy = fresh core state
        os.environ["FAKE_CORE_FMT"] = str(fmt)
        try:
            lib = ctypes.CDLL(path)
        except OSError as e:
            check("native core loads", False, e)
            return
        lib.fake_report.restype = ctypes.c_char_p
        lib.fake_sram0.restype = ctypes.c_uint
        saves = os.path.join(tmp, f"saves{fmt}")
        os.makedirs(saves, exist_ok=True)
        rom = os.path.join(tmp, "test.nes")
        with open(rom, "wb") as f:
            f.write(b"\x01" * 1234)
        frames, status = [], []
        r = retro.RetroRunner(path, rom, saves, tmp, "test", frames.append, status.append, view="fit")
        t0 = time.time()
        r.start()
        wait_for(lambda: len(frames) >= 10, 4)
        rep = json.loads(lib.fake_report())
        x0 = rep["x"]
        r.set_mask(8 | 16)                               # right + a
        time.sleep(0.5)
        r.set_mask(0)
        time.sleep(0.4)
        r.command("save_state")
        time.sleep(0.3)
        rep = json.loads(lib.fake_report())
        r.stop()
        dt = time.time() - t0
        check(f"native fmt{fmt}: env answers", rep["fmt"] == fmt and rep["fmt_ok"] and rep["dupe"] and
              rep["var_ret"] == 0 and rep["var_null"] == 1 and rep["bitmasks"], rep)
        check(f"native fmt{fmt}: ROM data passed", rep["got_data"] == 1 and rep["rom_size"] == 1234, rep)
        check(f"native fmt{fmt}: runs near 60 fps", 40 < rep["frames"] / dt < 75, rep["frames"] / dt)
        check(f"native fmt{fmt}: ~30 panel fps", 18 < len(frames) / dt < 34, len(frames) / dt)
        check(f"native fmt{fmt}: frames 6144 bytes", all(len(f) == 6144 for f in frames))
        check(f"native fmt{fmt}: d-pad moves the square", rep["x"] > x0 + 10, (x0, rep["x"]))
        st = os.path.join(saves, "test.state")
        check(f"native fmt{fmt}: save state written", os.path.exists(st) and os.path.getsize(st) == 16)
        srm = os.path.join(saves, "test.srm")
        check(f"native fmt{fmt}: battery save on stop", os.path.exists(srm) and open(srm, "rb").read(1) == b"\x42")
        bright = max(max(f) for f in frames[-5:])
        check(f"native fmt{fmt}: picture not black", bright > 100, bright)
    # battery save loaded at start: a fresh core, no A pressed, the byte comes from the .srm
    path = os.path.join(tmp, "reload_" + os.path.basename(core))
    shutil.copy(core, path)
    lib = ctypes.CDLL(path)
    lib.fake_sram0.restype = ctypes.c_uint
    frames = []
    r = retro.RetroRunner(path, os.path.join(tmp, "test.nes"), os.path.join(tmp, "saves2"), tmp, "test",
                          frames.append)
    r.start()
    wait_for(lambda: len(frames) >= 3, 3)
    check("native: battery save loaded at start", lib.fake_sram0() == 0x42, lib.fake_sram0())
    r.stop()


def test_retro_child(core, tmp):
    """The whole path the bridge uses: manager -> child process -> frames on the panels."""
    data = os.path.join(tmp, "childdata")
    bridge = FakeBridge()
    pg = mg.PiGames(bridge, data, isolate=True, udp_port=None)
    ext = os.path.splitext(core)[1]
    shutil.copy(core, os.path.join(pg.dirs["cores"], "fceumm_libretro" + ext))
    pg._cores = (0, {})
    st = pg.state()
    nes = next(s for s in st["systems"] if s["id"] == "nes")
    check("child: NES ready with a core in cores/", nes["ready"] and nes["core"] == "fceumm", nes)
    with open(os.path.join(pg.dirs["roms"], "demo.nes"), "wb") as f:
        f.write(b"\x02" * 500)
    os.environ["FAKE_CORE_FMT"] = "2"
    ok, err = pg.start("rom:demo.nes")
    got = wait_for(lambda: len(bridge.media.frames) >= 20, 8)
    check("child: frames reach the panels", ok and got, (ok, err, len(bridge.media.frames)))
    pg.set_keys(["a"])
    time.sleep(0.4)
    pg.set_keys([])
    wait_for(lambda: (pg.running() or {}).get("fps"), 3)
    r = pg.running()
    check("child: running has fps and speed", r and r["fps"] > 10 and r.get("speed"), r)
    pg.action({"action": "view", "view": "close"})
    pg.action({"action": "map", "on": True})
    check("child: whole screen for the right panel", wait_for(lambda: len(getattr(bridge.media, "rights", [])) > 5, 4)
          and all(len(f) == 6144 for f in bridge.media.rights))
    pg.action({"action": "map", "on": False})
    pg.action({"action": "view", "view": "zoom"})
    pg.action({"action": "pause"})
    time.sleep(0.5)
    n = len(bridge.media.frames)
    time.sleep(1.2)
    check("child: paused -> only the pause picture", len(bridge.media.frames) - n <= 2, len(bridge.media.frames) - n)
    pg.action({"action": "pause"})
    check("child: resumes", wait_for(lambda: len(bridge.media.frames) - n > 10, 3))
    pg.stop()
    srm = os.path.join(pg.dirs["saves"], "demo.srm")
    check("child: battery save written on stop", os.path.exists(srm) and open(srm, "rb").read(1) == b"\x42")
    check("child: face brought back on stop", wait_for(lambda: bridge.media.stopped >= 1, 2))
    # a core that dies is reported, not fatal
    os.environ["FAKE_CORE_EXIT"] = "1"
    try:
        crash = os.path.join(pg.dirs["cores"], "fceumm_libretro" + ext)
        ok, err = pg.start("rom:demo.nes")
        got = wait_for(lambda: (pg.running() or {}).get("error"), 8)
        check("child: core exiting -> error shown", ok and got and "unexpectedly" in pg.running()["error"],
              pg.running())
        pg.stop()
        check("child: stop clears the error", pg.running() is None)
        del crash
    finally:
        os.environ.pop("FAKE_CORE_EXIT", None)


def main():
    tmp = tempfile.mkdtemp(prefix="pp-pigames-")
    try:
        test_helpers()
        test_scale()
        bridge = FakeBridge()
        data = os.path.join(tmp, "data")
        pg = mg.PiGames(bridge, data, isolate=True, udp_port=0)
        bridge.pigames = pg
        root = os.path.join(data, "pigames")
        test_uploads(pg, root)
        test_packs(pg, bridge)
        test_input(pg)
        test_http(pg, bridge)
        test_layout()
        test_retro_mock(tmp)
        core, how = build_fake_core(tmp)
        if not core:
            print("skip native libretro tests: no C compiler found (gcc/cc/clang/MSVC)")
        else:
            try:
                ctypes.CDLL(core)
                loadable = True
            except OSError as e:
                loadable = False
                print(f"skip native libretro tests: the freshly built core can't be loaded here ({e})")
            if loadable:
                print(f"native libretro tests with a fake core built by {how}")
                test_retro_native(core, tmp)
                test_retro_child(core, tmp)
    finally:
        os.environ.pop("FAKE_CORE_FMT", None)
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{PASSES[0]} passed, {len(FAILS)} failed")
    if FAILS:
        print("failed: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
