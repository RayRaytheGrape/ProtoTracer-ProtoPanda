"""Console picture -> 64x32 RGB24 for the panels.

View modes:
  fit   the whole screen, letterboxed (keeps the console's shape)
  fill  cropped in the middle to fill the 2:1 panels
  zoom  a 2:1 window of about 128x64 console pixels around the centre (bigger sprites)
  close 2:1 like zoom, but the window follows the player (camera.py)
  near  the same at 3:1: sees more of the level, smaller characters

With numpy the picture is shrunk in linear light, and pixels that stand out from what is around them count
more (_shrink), so eyes, outlines and shots survive instead of being averaged away. A plain backdrop (sky)
is dimmed: on LEDs a full bright sky drowns everything in front of it. Then a light LED touch-up: a bit
more colour and near-black to black. Without numpy it is Pillow's box filter only.
All of it is done only for frames that are actually sent.
"""

import os
import sys

from PIL import Image, ImageEnhance

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import media  # noqa: E402  (pi/media.py: LED colour helpers)

try:
    from .camera import Camera, Tracker
except ImportError:                                  # scale.py used on its own
    from pigames.camera import Camera, Tracker  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

W, H = 64, 32
FRAME_BYTES = W * H * 3
VIEWS = ("fit", "fill", "zoom", "close", "near")     # the order is the protocol with retro.py: add at the end
FOLLOW = {"close": 2, "near": 3}                      # console pixels per panel pixel
SKY = 0.30                                           # how much of a plain backdrop's light is kept

# libretro pixel formats
FMT_0RGB1555, FMT_XRGB8888, FMT_RGB565 = 0, 1, 2
_PIL_RAW = {FMT_0RGB1555: ("BGR;15", 2), FMT_XRGB8888: ("BGRX", 4), FMT_RGB565: ("BGR;16", 2)}


def layout(w, h, view, aspect=0.0):
    """(crop box in source pixels, output size, paste offset) for a w x h source."""
    a = aspect if aspect and aspect > 0 else w / max(1, h)
    if view == "zoom":
        cw, ch = min(w, 128), min(h, 64)
        if cw / ch > 2:
            cw = ch * 2
        else:
            ch = max(1, cw // 2)
        left, top = (w - cw) // 2, (h - ch) // 2
        return (left, top, left + cw, top + ch), (W, H), (0, 0)
    if view == "fill":
        if a > 2:
            cw, ch = max(1, round(w * 2 / a)), h
        else:
            cw, ch = w, max(1, round(h * a / 2))
        left, top = (w - cw) // 2, (h - ch) // 2
        return (left, top, left + cw, top + ch), (W, H), (0, 0)
    # fit
    if a >= 2:
        ow, oh = W, max(1, min(H, round(W / a)))
    else:
        ow, oh = max(1, min(W, round(H * a))), H
    return (0, 0, w, h), (ow, oh), ((W - ow) // 2, (H - oh) // 2)


class Scaler:
    def __init__(self, view="fit", enhance=True, use_numpy=True):
        self.view = view if view in VIEWS else "fit"
        self.enhance = enhance
        self.np = np is not None and use_numpy
        self.cache = {}
        self.sky = None
        self.sky_n = 0
        self.tracker = self.camera = None

    def set_view(self, view):
        if view in VIEWS:
            self.view = view
            self.tracker = self.camera = None

    def _follow(self, im, w, h, held, player):
        """The window around the player, or None when this screen can't be followed."""
        k = FOLLOW[self.view] if w >= W * 3 else 2               # handhelds are small already
        cw, ch = W * k, H * k
        if not self.np or w < cw or h < ch:
            return None
        if self.camera is None:
            self.camera, self.tracker = Camera(), Tracker()
        x, y = self.tracker.look(np.asarray(im), np.asarray(im.convert("L"), dtype=np.int16), held)
        if player is not None and -32 < player[0] < w + 32 and -64 < player[1] < h + 64:
            x, y = self.tracker.x, self.tracker.y = float(player[0]), float(player[1])
        left, top = self.camera.window(x, y, cw, ch, w, h, k, self.tracker.scroll)
        return (left, top, left + cw, top + ch), (W, H), (0, 0)

    def _backdrop(self, im):
        """The one colour that fills a good part of the screen (sky, blue background), if there is one."""
        self.sky_n -= 1
        if self.sky_n < 0:
            self.sky_n = 15
            a = np.asarray(im)[::4, ::4].reshape(-1, 3) >> 3
            v = a[:, 0].astype(np.int32) << 10 | a[:, 1].astype(np.int32) << 5 | a[:, 2]
            n = np.bincount(v, minlength=32768)
            c = int(n.argmax())
            rgb = np.array([c >> 10, c >> 5 & 31, c & 31]) * 8 + 4
            self.sky = rgb if n[c] > 0.16 * len(v) and rgb.max() > 70 else None
        return self.sky

    def _plan(self, w, h, aspect):
        key = (w, h, round(aspect or 0, 4), self.view)
        p = self.cache.get(key)
        if p is None:
            p = layout(w, h, self.view, aspect)
            if len(self.cache) > 16:
                self.cache.clear()
            self.cache[key] = p
        return p

    def convert(self, raw, w, h, pitch, fmt, aspect=0.0, held=0, player=None):
        """One core video frame (bytes) -> 6144 bytes of 64x32 RGB24. held: buttons down; player: where the
        game's memory says the player is (console pixels), if known. Both only matter to close and near."""
        rawmode, _ = _PIL_RAW[fmt]
        whole = Image.frombuffer("RGB", (w, h), raw, "raw", rawmode, pitch, 1)
        if self.view in FOLLOW and (w >= 400 or h >= 400):       # double-resolution screens (some SNES menus)
            w, h = w // 2 if w >= 400 else w, h // 2 if h >= 400 else h
            whole = whole.resize((w, h), Image.BOX)
        plan = self._follow(whole, w, h, held, player) if self.view in FOLLOW else None
        box, (ow, oh), off = plan or self._plan(w, h, aspect)
        region = whole.crop(box)
        if self.np:
            k = max(2, min(4, (box[3] - box[1]) // oh))
            if region.size != (ow * k, oh * k):
                region = region.resize((ow * k, oh * k), Image.BOX)
            small = Image.fromarray(_shrink(np.asarray(region), ow, oh, k, self._backdrop(whole) if self.enhance else None), "RGB")
        else:
            small = region.resize((ow, oh), Image.BOX)
        if (ow, oh) == (W, H):
            im = small
        else:
            im = Image.new("RGB", (W, H))
            im.paste(small, off)
        if self.enhance:
            im = finish(im)
        return im.tobytes()


def _shrink(a, w, h, k, sky=None):
    """(h*k, w*k, 3) -> (h, w, 3): averaged in linear light, but a pixel counts more the further it is from
    the average around its spot. Pixels of the backdrop count less, and are dimmed."""
    cells = a.reshape(h, k, w, k, 3).transpose(0, 2, 1, 3, 4).reshape(h, w, k * k, 3)
    lum = cells @ np.array([0.30, 0.55, 0.15], np.float32)
    mean = lum.mean(axis=2)
    pad = np.pad(mean, 1, mode="edge")                           # the 3x3 spots around, corners left out
    around = (2 * mean + pad[:-2, 1:-1] + pad[2:, 1:-1] + pad[1:-1, :-2] + pad[1:-1, 2:]) / 6
    weight = 10.0 + np.abs(lum - around[:, :, None])
    lin = media._LIN[cells]
    if sky is not None:
        plain = (np.abs(cells.astype(np.int16) - sky) < 10).all(axis=3)
        weight = np.where(plain, 6.0, weight)
        lin = np.where(plain[..., None], lin * SKY, lin)
    out = (lin * weight[..., None]).sum(axis=2) / weight.sum(axis=2)[..., None]
    return media._SRGB[(out * 4095 + 0.5).astype(np.int32)]


def finish(im):
    """A lighter media.finish_frame for 30 fps: more colour and near-black pushed to black. No dither:
    console graphics are flat colours, and black bars and backgrounds should stay fully dark."""
    im = ImageEnhance.Color(im).enhance(1.25)
    return im.point(media._BLACK_LUT)
