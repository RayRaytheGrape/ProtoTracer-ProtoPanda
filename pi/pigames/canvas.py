"""A 64x32 drawing surface for game packs, with a tiny 3x5 pixel font.

Colours can be (r, g, b) tuples, "#rrggbb" strings or 0xRRGGBB numbers.
canvas.image is the Pillow image underneath, for anything the helpers don't cover.
"""

from PIL import Image, ImageDraw

W, H = 64, 32

# 3x5 glyphs, one number per row, 3 bits (left pixel = 4).
_FONT = {
    " ": (0, 0, 0, 0, 0),
    "0": (7, 5, 5, 5, 7), "1": (2, 6, 2, 2, 7), "2": (7, 1, 7, 4, 7), "3": (7, 1, 3, 1, 7),
    "4": (5, 5, 7, 1, 1), "5": (7, 4, 7, 1, 7), "6": (7, 4, 7, 5, 7), "7": (7, 1, 1, 2, 2),
    "8": (7, 5, 7, 5, 7), "9": (7, 5, 7, 1, 7),
    "A": (2, 5, 7, 5, 5), "B": (6, 5, 6, 5, 6), "C": (3, 4, 4, 4, 3), "D": (6, 5, 5, 5, 6),
    "E": (7, 4, 6, 4, 7), "F": (7, 4, 6, 4, 4), "G": (3, 4, 5, 5, 3), "H": (5, 5, 7, 5, 5),
    "I": (7, 2, 2, 2, 7), "J": (1, 1, 1, 5, 2), "K": (5, 5, 6, 5, 5), "L": (4, 4, 4, 4, 7),
    "M": (5, 7, 7, 5, 5), "N": (6, 5, 5, 5, 5), "O": (2, 5, 5, 5, 2), "P": (6, 5, 6, 4, 4),
    "Q": (2, 5, 5, 6, 3), "R": (6, 5, 6, 5, 5), "S": (3, 4, 2, 1, 6), "T": (7, 2, 2, 2, 2),
    "U": (5, 5, 5, 5, 7), "V": (5, 5, 5, 5, 2), "W": (5, 5, 7, 7, 5), "X": (5, 5, 2, 5, 5),
    "Y": (5, 5, 2, 2, 2), "Z": (7, 1, 2, 4, 7),
    ".": (0, 0, 0, 0, 2), ",": (0, 0, 0, 2, 4), "!": (2, 2, 2, 0, 2), "?": (6, 1, 2, 0, 2),
    ":": (0, 2, 0, 2, 0), ";": (0, 2, 0, 2, 4), "-": (0, 0, 7, 0, 0), "+": (0, 2, 7, 2, 0),
    "/": (1, 1, 2, 4, 4), "'": (2, 2, 0, 0, 0), '"': (5, 5, 0, 0, 0), "(": (1, 2, 2, 2, 1),
    ")": (4, 2, 2, 2, 4), "=": (0, 7, 0, 7, 0), "*": (5, 2, 5, 0, 0), "<": (1, 2, 4, 2, 1),
    ">": (4, 2, 1, 2, 4), "%": (5, 1, 2, 4, 5), "#": (5, 7, 5, 7, 5), "_": (0, 0, 0, 0, 7),
    "[": (3, 2, 2, 2, 3), "]": (6, 2, 2, 2, 6), "@": (7, 5, 7, 4, 3), "&": (2, 5, 2, 5, 3),
    "$": (3, 6, 2, 3, 6), "^": (2, 5, 0, 0, 0), "|": (2, 2, 2, 2, 2),
}
FONT_W, FONT_H, ADVANCE = 3, 5, 4
_MASKS = {}


def _mask(ch):
    m = _MASKS.get(ch)
    if m is None:
        rows = _FONT.get(ch) or _FONT.get(ch.upper()) or _FONT["?"]
        m = Image.new("L", (FONT_W, FONT_H))
        m.putdata([255 if rows[y] & (4 >> x) else 0 for y in range(FONT_H) for x in range(FONT_W)])
        _MASKS[ch] = m
    return m


def color(c):
    """(r, g, b) / "#rrggbb" / 0xRRGGBB -> (r, g, b)."""
    if isinstance(c, int):
        return (c >> 16) & 255, (c >> 8) & 255, c & 255
    if isinstance(c, str):
        s = c.lstrip("#")
        if len(s) == 3:
            s = "".join(ch * 2 for ch in s)
        v = int(s[:6], 16)
        return (v >> 16) & 255, (v >> 8) & 255, v & 255
    r, g, b = c[:3]
    return int(r) & 255, int(g) & 255, int(b) & 255


def text_width(s):
    return max(0, len(str(s)) * ADVANCE - 1)


def sprite(rows, palette):
    """Builds an RGBA image from strings, e.g. sprite([".r.", "rrr"], {"r": (255, 0, 0)}).
    "." and " " are see-through."""
    h = len(rows)
    w = max((len(r) for r in rows), default=0)
    im = Image.new("RGBA", (max(1, w), max(1, h)), (0, 0, 0, 0))
    pal = {k: color(v) + (255,) for k, v in palette.items()}
    im.putdata([pal.get(ch, (0, 0, 0, 0)) if ch not in ". " else (0, 0, 0, 0)
                for r in rows for ch in r.ljust(w)])
    return im


class Canvas:
    width, height = W, H

    def __init__(self):
        self.image = Image.new("RGB", (W, H))
        self._draw = ImageDraw.Draw(self.image)

    def clear(self, c=(0, 0, 0)):
        self.image.paste(color(c), (0, 0, W, H))

    def pixel(self, x, y, c):
        x, y = int(x), int(y)
        if 0 <= x < W and 0 <= y < H:
            self.image.putpixel((x, y), color(c))

    def get(self, x, y):
        x, y = int(x), int(y)
        if 0 <= x < W and 0 <= y < H:
            return self.image.getpixel((x, y))
        return (0, 0, 0)

    def rect(self, x, y, w, h, c, fill=True):
        x, y, w, h = int(x), int(y), int(w), int(h)
        if w <= 0 or h <= 0:
            return
        if fill:
            self._draw.rectangle((x, y, x + w - 1, y + h - 1), fill=color(c))
        else:
            self._draw.rectangle((x, y, x + w - 1, y + h - 1), outline=color(c))

    def line(self, x0, y0, x1, y1, c):
        self._draw.line((int(x0), int(y0), int(x1), int(y1)), fill=color(c))

    def text(self, s, x, y, c=(255, 255, 255), center=False):
        """Draws text in the 3x5 font (4 pixels per letter). center=True centres it on x.
        Returns the width in pixels."""
        s = str(s)
        width = text_width(s)
        x, y = int(x) - (width // 2 if center else 0), int(y)
        col = color(c)
        for i, ch in enumerate(s):
            cx = x + i * ADVANCE
            if ch != " " and -FONT_W < cx < W and -FONT_H < y < H:
                self.image.paste(col, (cx, y), _mask(ch))
        return width

    @staticmethod
    def text_width(s):
        return text_width(s)

    def blit(self, img, x, y):
        """Pastes a Pillow image (RGBA: its alpha decides what shows)."""
        x, y = int(x), int(y)
        if img.mode == "RGBA":
            self.image.paste(img, (x, y), img)
        else:
            self.image.paste(img.convert("RGB"), (x, y))

    def tobytes(self):
        return self.image.tobytes()
