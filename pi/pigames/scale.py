"""Console picture -> 64x32 RGB24 for the panels.

View modes:
  fit   the whole screen, letterboxed (keeps the console's shape)
  fill  cropped in the middle to fill the 2:1 panels
  zoom  a 2:1 window of about 128x64 console pixels around the centre (bigger sprites)

Pillow's box filter (C, fast) shrinks the picture to twice the panel size; with numpy the last
2x2 step is averaged in linear light (media._box_linear), which keeps small bright things (shots,
stars, outlines) bright. Then a light LED touch-up: a bit more colour and near-black to black.
All of it is done only for frames that are actually sent (about 1 ms on a PC).
"""

import os
import sys

from PIL import Image, ImageEnhance

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import media  # noqa: E402  (pi/media.py: LED colour helpers)

try:
    import numpy as np
except ImportError:
    np = None

W, H = 64, 32
FRAME_BYTES = W * H * 3
VIEWS = ("fit", "fill", "zoom")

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

    def set_view(self, view):
        if view in VIEWS:
            self.view = view

    def _plan(self, w, h, aspect):
        key = (w, h, round(aspect or 0, 4), self.view)
        p = self.cache.get(key)
        if p is None:
            p = layout(w, h, self.view, aspect)
            if len(self.cache) > 16:
                self.cache.clear()
            self.cache[key] = p
        return p

    def convert(self, raw, w, h, pitch, fmt, aspect=0.0):
        """One core video frame (bytes) -> 6144 bytes of 64x32 RGB24."""
        box, (ow, oh), off = self._plan(w, h, aspect)
        rawmode, _ = _PIL_RAW[fmt]
        region = Image.frombuffer("RGB", (w, h), raw, "raw", rawmode, pitch, 1).crop(box)
        if self.np:
            if region.size != (ow * 2, oh * 2):
                region = region.resize((ow * 2, oh * 2), Image.BOX)
            small = Image.fromarray(media._box_linear(np.asarray(region), ow, oh), "RGB")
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


def finish(im):
    """A lighter media.finish_frame for 30 fps: more colour and near-black pushed to black. No dither:
    console graphics are flat colours, and black bars and backgrounds should stay fully dark."""
    im = ImageEnhance.Color(im).enhance(1.25)
    return im.point(media._BLACK_LUT)
