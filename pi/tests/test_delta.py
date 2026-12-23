"""FrameEncoder ("only what changed" frames): what the head ends up showing, checked with a Python copy of
the firmware's decoder, or with the real MediaCodec.h when PP_CODEC_DLL points at a build of it."""
import ctypes
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import media

N = 2048


class PyHead:
    def __init__(self):
        self.px, self.hash = np.zeros(N, np.uint16), 0

    def feed(self, p):
        body, h = p[:-4], struct.unpack("<I", p[-4:])[0]
        if media.fnv1a(body) != h:
            return False
        out, at = self.px.copy(), 0
        if body[0] == 4:
            if not self.hash or struct.unpack_from("<I", body, 1)[0] != self.hash:
                return False
            i = 5
            while i < len(body):
                t = body[i]; i += 1
                run = (t & (127 if t < 128 else 63)) + 1
                if at + run > N:
                    return False
                if 128 <= t < 192:
                    out[at:at + run] = np.frombuffer(body, "<u2", run, i); i += run * 2
                elif t >= 192:
                    out[at:at + run] = struct.unpack_from("<H", body, i)[0]; i += 2
                at += run
        elif body[0] == 2:
            out[:] = np.frombuffer(body, "<u2", N, 1); at = N
        else:
            for i in range(1, len(body), 3):
                out[at:at + body[i]] = body[i + 1] | body[i + 2] << 8; at += body[i]
        if at != N:
            return False
        self.px, self.hash = out, h
        return True


class RealHead:
    def __init__(self, path):
        self.d = ctypes.CDLL(path); self.d.px.restype = ctypes.POINTER(ctypes.c_uint8); self.d.reset()

    def feed(self, p):
        return bool(self.d.feed(p, len(p)))

    @property
    def px(self):
        return media.FrameEncoder.pixels(bytes(self.d.px()[:N * 3]))


def far(a, b):
    a, b = a.astype(int), b.astype(int)
    return max(abs((a >> 11) - (b >> 11)).max(), abs((a >> 6 & 31) - (b >> 6 & 31)).max(), abs((a & 31) - (b & 31)).max())


def main():
    dll = os.environ.get("PP_CODEC_DLL")
    head = RealHead(dll) if dll else PyHead()
    enc = media.FrameEncoder()
    rng = np.random.default_rng(1)

    def show(a, lose=False):
        p = enc.encode(a.tobytes())
        ok = False if lose else head.feed(p)
        enc.sent(ok)
        return ok, p

    # a tile map scrolling with a sprite on it, like a console game
    tiles = np.repeat(np.repeat(rng.integers(0, 255, (16, 64, 3), np.uint8) // 64 * 64, 2, 0), 4, 1)
    sizes, t0 = [], time.perf_counter()
    for f in range(240):
        a = tiles[:, (f // 4) % 190:][:, :64].copy()
        a[10 + f % 9:16 + f % 9, 20:26] = (255, 60, 0)
        ok, p = show(a)
        assert ok, f
        sizes.append(len(p))
        assert far(head.px, enc.pixels(a.tobytes())) <= 3
    ms = (time.perf_counter() - t0) / 240 * 1000
    for _ in range(2):
        ok, p = show(a)
    assert ok and (head.px == enc.pixels(a.tobytes())).all(), "a still picture ends up exact"
    print(f"game: {np.mean(sizes):.0f} bytes a frame on average, still {len(p)}, {ms:.2f} ms here")
    # noise, plain colours, single pixels, last pixel, lost frames
    for f in range(400):
        k = f % 5
        if k == 0: a = rng.integers(0, 255, (32, 64, 3), np.uint8)
        elif k == 1: a = np.full((32, 64, 3), f % 255, np.uint8)
        elif k == 2: a = a.copy(); a[31, 63] ^= 255
        elif k == 3: a = a.copy(); a[rng.integers(0, 32, 30), rng.integers(0, 64, 30)] = 255
        else: a = np.roll(a, 1, 1)
        lose = rng.random() < 0.1
        ok, p = show(a, lose)
        assert ok or lose, (f, p[0])
        assert len(p) <= 4101
        if ok:
            assert far(head.px, enc.pixels(a.tobytes())) <= 3
    # a head that restarted: refuses the difference, then takes a whole frame
    show(a); show(a)
    if dll: head.d.reset()
    else: head.hash = 0
    a = a.copy(); a[3, 3] ^= 255
    assert not show(a)[0] and show(a)[0]
    print("delta frames: all checks passed" + (" (firmware decoder)" if dll else ""))


main()
