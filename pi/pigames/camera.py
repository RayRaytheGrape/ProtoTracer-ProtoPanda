"""Where to look: keeps a close-up window on the player.

At 64x32 a whole console screen turns a character into two or three pixels. Showing only the part around the
player at 2:1 or 3:1 makes it readable, but then the window has to follow the player. Two ways to find them:

  1. A few games are known by the title in their ROM: their own memory says where the player is (known()).
  2. All others: watch the picture (Tracker). Work out how far the background scrolled since the last look;
     what moved differently is a character or an enemy. The one near the last spot, while buttons are held,
     is taken to be the player, and its colours are remembered for when it stands still or something else moves.

The window also moves in steps of whole panel pixels and in step with the background, so the scenery
doesn't shimmer while it scrolls.
"""

try:
    import numpy as np
except ImportError:
    np = None

MOVE = 0b1111                    # up, down, left, right in the button mask


# ── games whose memory says where the player is ─────────────────────────────

def _u16(ram, a):
    return ram[a] | ram[a + 1] << 8


def _s16(v):
    return v - 65536 if v > 32767 else v


def _smw(ram):
    if ram[0x100] != 0x14:                       # not in a level (map, title)
        return None
    return _s16(_u16(ram, 0x7E)) + 8, _s16(_u16(ram, 0x80)) + 16


def _sonic(x, y, cam_x, cam_y):
    def at(ram):
        if ram[0xF600 ^ 1] & 0x7F != 0x0C:       # bytes are swapped in pairs in the emulator's memory
            return None
        return _s16((_u16(ram, x) - _u16(ram, cam_x)) & 0xFFFF), _s16((_u16(ram, y) - _u16(ram, cam_y)) & 0xFFFF)
    return at


def known(system, rom):
    """rom: its first 128 KB -> function(memory) -> (x, y) on the console's screen or None; None for an unknown game."""
    if system == "snes":
        # some files have a 512 byte header in front
        if any(rom[at:at + 21].upper().startswith(b"SUPER MARIOWORLD") for at in (0x7FC0, 0x81C0)):
            return _smw
    elif system == "md":
        title = b" ".join(rom[0x150:0x180].upper().split())
        if title == b"SONIC THE HEDGEHOG":
            return _sonic(0xD008, 0xD00C, 0xF700, 0xF704)
        if title == b"SONIC THE HEDGEHOG 2":
            return _sonic(0xB008, 0xB00C, 0xEE00, 0xEE04)
    return None


# ── all other games: from the picture ───────────────────────────────────────

class Tracker:
    REACH = 14                   # most console pixels the background can scroll between two looks

    def __init__(self):
        self.prev = None
        self.x = self.y = None
        self.scroll = (0, 0)     # how far the background has moved in total

    def _shift(self, new, old, axis):
        """How far the picture moved along one axis (whole pixels), 0 if unsure."""
        a, b = (new[::6], old[::6]) if axis == 1 else (new[:, ::6].T, old[:, ::6].T)
        r, n = self.REACH, a.shape[1]
        mid = a[:, r:n - r]
        edge = np.abs(mid - a[:, r + 1:n - r + 1]) > 12            # plain areas say nothing
        total = int(np.count_nonzero(edge))
        if total < 60:
            return 0
        best, still, at = -1, 0, 0
        for d in range(-r, r + 1):
            hit = int(np.count_nonzero((np.abs(mid - b[:, r - d:n - r - d]) < 8) & edge))
            if d == 0:
                still = hit
            if hit > best:
                best, at = hit, d
        return at if best > still * 1.08 and best > total * 0.3 else 0

    def look(self, rgb, gray, held):
        """rgb: the console's screen, uint8 (h, w, 3); gray: the same as int16 (h, w); held: buttons down.
        Returns (x, y), the best guess for the player."""
        h, w = gray.shape
        if self.prev is None or self.prev.shape != gray.shape:
            self.prev, self.x, self.y = gray, w / 2, h * 0.6
            self.mine = np.zeros(4096, np.float32)                 # colours seen on the player
            self.all = np.ones(4096, np.float32)                   # colours seen anywhere
            return self.x, self.y
        old, self.prev = self.prev, gray
        dx = self._shift(gray, old, 1)
        dy = self._shift(gray, old, 0) if not dx else 0
        self.scroll = (self.scroll[0] + dx, self.scroll[1] + dy)
        r = self.REACH + 2
        top = max(r, h // 7)                                       # the score line is up there
        ys, xs = np.arange(top, h - r, 2), np.arange(r, w - r, 2)
        now = gray[top:h - r:2, r:w - r:2]
        was = old[top - dy:h - r - dy:2, r - dx:w - r - dx:2]
        moved = np.abs(now - was) > 20
        share = float(moved.mean())
        if share > 0.35:                                           # everything changed: a new scene
            return self.x, self.y
        c = rgb[top:h - r:2, r:w - r:2] >> 4
        c = c[..., 0].astype(np.int32) << 8 | c[..., 1].astype(np.int32) << 4 | c[..., 2]
        known = min(1.0, float(self.mine.sum()) / 400)             # how well the player's colours are known
        like = (self.mine / (self.mine + self.all * 0.2))[c]
        # Moving counts, and having the player's colours counts, also while standing still.
        # Nearer to the last spot counts more; with a button held the player is the one moving.
        m = moved * (1 - known + known * like * 3) + like * like * known * 0.7
        reach = 44.0 if held else 26.0
        near = np.exp(-((ys - self.y) / reach) ** 2)[:, None] * np.exp(-((xs - self.x) / reach) ** 2)[None, :]
        q = m * near
        s = float(q.sum())
        if s < 4 and (held or known > 0.5):                        # lost: look everywhere, middle first
            q = m * np.exp(-((xs - w / 2) / (w * 0.3)) ** 2)[None, :]
            s = float(q.sum())
        if s > 1.5:
            gain = (0.85 if held else 0.3) * min(1.0, s / 12)
            self.x += gain * (float((q.sum(axis=0) * xs).sum()) / s - self.x)
            self.y += gain * (float((q.sum(axis=1) * ys).sum()) / s - self.y)
        self.all = self.all * 0.97 + np.bincount(c.ravel(), minlength=4096) * 0.03
        if (dx or dy) and held & MOVE:
            # The scenery scrolls because the player walks: what moves against it near the middle is the player.
            i, j = int((self.y - top) / 2), int((self.x - r) / 2)
            box = (slice(max(0, i - 9), max(0, i + 10)), slice(max(0, j - 6), max(0, j + 7)))
            seen = moved[box]
            if 3 < int(seen.sum()):
                self.mine = self.mine * 0.98 + np.bincount(c[box][seen], minlength=4096) * 0.3
        return self.x, self.y


class Camera:
    """The window's top left corner for a player at (x, y); calm, and in step with the scenery."""

    def __init__(self):
        self.left = self.top = None

    def window(self, x, y, cw, ch, w, h, k, scroll=(0, 0)):
        tx = min(max(x - cw / 2, 0), w - cw)
        ty = min(max(y - ch * 0.56, 0), h - ch)
        if self.left is None or abs(tx - self.left) > cw * 0.8 or abs(ty - self.top) > ch * 1.2:
            self.left, self.top = tx, ty                            # far away: jump there
        else:
            for name, t, slack, size in (("left", tx, cw * 0.07, cw), ("top", ty, ch * 0.10, ch)):
                off = t - getattr(self, name)
                if abs(off) > slack:                                # small moves of the player don't move the window
                    off -= slack if off > 0 else -slack
                    setattr(self, name, getattr(self, name) + off * (0.7 if abs(off) > size * 0.15 else 0.35))
        return self._step(self.left, w - cw, k, scroll[0]), self._step(self.top, h - ch, k, scroll[1])

    @staticmethod
    def _step(v, most, k, scroll):
        most = max(0, most)
        phase = scroll % k                                          # which console pixels share a panel pixel
        n = int(round((v - phase) / k)) * k + phase
        if n < 0:
            n += k
        if n > most:
            n -= k
        return max(0, min(most, n))
