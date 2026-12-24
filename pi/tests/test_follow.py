"""Close-up views of console games: does the window keep the player in sight, is the scenery steady, are the
positions from known games' memory read right. Uses a made-up level (platform_scene.py), no ROMs."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import platform_scene as scene
from pigames import camera, scale

for step, need in ((2, 0.9), (3, 0.8)):
    tr, cams, ok, n = camera.Tracker(), {2: camera.Camera(), 3: camera.Camera()}, {2: 0, 3: 0}, 0
    for t in range(0, 1200, step):
        im, (px, py), held = scene.frame(t)
        x, y = tr.look(np.asarray(im), np.asarray(im.convert("L")).astype(np.int16), held)
        n += 1
        for k, c in cams.items():
            left, top = c.window(x, y, 64 * k, 32 * k, 256, 224, k, tr.scroll)
            assert 0 <= left <= 256 - 64 * k and 0 <= top <= 224 - 32 * k
            ok[k] += left <= px - 6 and px + 6 <= left + 64 * k and top <= py - 10 and py + 10 <= top + 32 * k
    print(f"ok   {60 // step} pictures a second: player in sight {100 * ok[2] // n}% (close), {100 * ok[3] // n}% (near)")
    assert ok[2] / n > need and ok[3] / n > 0.95

# known games: made-up memory
ram = bytearray(0x20000)
rom = bytearray(0x10000); rom[0x7FC0:0x7FD0] = b"SUPER MARIOWORLD"
at = camera.known("snes", bytes(rom))
assert at(ram) is None
ram[0x100], ram[0x7E], ram[0x80] = 0x14, 100, 150
assert at(ram) == (108, 166)
assert camera.known("snes", bytes(512) + bytes(rom))(ram) == (108, 166) and camera.known("snes", b"x" * 99) is None
rom = bytearray(0x200); rom[0x150:0x180] = b"SONIC THE               HEDGEHOG 2".ljust(48)
ram[0xF601] = 0x0C
for a, v in ((0xB008, 1000), (0xB00C, 700), (0xEE00, 860), (0xEE04, 600)):
    ram[a:a + 2] = v.to_bytes(2, "little")
assert camera.known("md", bytes(rom))(ram) == (140, 100) and camera.known("nes", bytes(rom)) is None
print("ok   positions from memory")

# all sizes and views give a picture; a position from memory wins
for w, h in ((160, 144), (240, 160), (256, 224), (256, 240), (320, 224), (512, 448), (100, 40)):
    a = np.random.default_rng(1).integers(0, 255, (h, w, 4), np.uint8).tobytes()
    for v in scale.VIEWS:
        s = scale.Scaler(v)
        for _ in range(3):
            assert len(s.convert(a, w, h, w * 4, 1, 4 / 3, 8, (w - 5, h - 5))) == 6144, (w, h, v)
im = np.zeros((224, 256, 4), np.uint8); im[190:200, 30:40] = 255
out = np.frombuffer(scale.Scaler("close").convert(im.tobytes(), 256, 224, 1024, 1, 0, 0, (35, 195)), np.uint8)
assert out.max() > 200
print("ok   sizes and views")
