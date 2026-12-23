"""Media for the ProtoPanda bridge: GIFs, images, video, text and live frames on the panels.

The ESP's MediaService (src/Media/MediaService.h) shows 64x32 frames. This module
- converts files with Pillow (images, GIFs) and ffmpeg (video) to 64x32 RGB frames,
- streams them over the serial link as binary packets (one ack per frame),
- saves clips onto the head (SD card or flash) so they play with the Pi off,
- accepts live frames from other programs on UDP 127.0.0.1:5005 (6144-byte RGB24 frames)
  or in-process through Media.show_frame(rgb).

Wire format (see src/Peripherals/PiLink.h):
  JSON line  {"op":"media.stream","rid":N,...}  -> "#PP {"op":"media.reply","rid":N,...}"
  packet     0x02 'P' 'K' kind len_lo len_hi payload  -> "#PP {"op":"media.ack",...}"
  kind 1 = stream frame: codec bytes + 4-byte FNV-1a hash; kind 2 = upload block (<= 4096 bytes).
Codec (src/Media/MediaCodec.h): code byte 0/1 = RGB332 raw/RLE, 2/3 = RGB565 raw/RLE,
RLE = (count 1..255, colour) pairs, colours little-endian; always a whole 64x32 frame.
"""

import io
import json
import os
import queue
import re
import shutil
import socket
import struct
import subprocess
import threading
import time

try:
    from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageSequence
except ImportError:  # the page still works for live frames; conversions report the error
    Image = None
try:
    import numpy as np  # optional (install.sh adds it): light-correct scaling, vibrance, video steadying
except ImportError:
    np = None

W, H = 64, 32
FRAME_BYTES = W * H * 3
UDP_PORT = 5005
PHONE_UDP_PORT = 5006   # live frames from the iPhone app over Wi-Fi, in 4 chunks (see _phone_udp)
PHONE_MAGIC = b"PPL1"
IMAGE_EXT = {".gif", ".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".mpg", ".mpeg"}
STREAM_TIMEOUT_S = 2.5          # the ESP drops back to the face after this long without frames
KEEPALIVE_S = 1.0
MAX_CLIP_FRAMES = 1000          # MediaCodec::Header limit
VIDEO_FPS = 20
SAVE_FPS = 15


def fnv1a(data, h=2166136261):
    for b in data:
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h


def encode_frame(rgb):
    """64x32 RGB24 -> smallest MediaCodec payload (RGB565 RLE or raw)."""
    px = [((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
          for r, g, b in zip(rgb[0::3], rgb[1::3], rgb[2::3])]
    n = len(px)
    out = bytearray(b"\x03")
    i = 0
    while i < n:
        c = px[i]
        j = i + 1
        while j < n and px[j] == c and j - i < 255:
            j += 1
        out += bytes((j - i, c & 0xFF, c >> 8))
        i = j
        if len(out) > 1 + 2 * n:
            break
    if len(out) <= 1 + 2 * n and i >= n:
        return bytes(out)
    return b"\x02" + struct.pack("<%dH" % n, *px)


class FrameEncoder:
    """Live frames for heads that take "only what changed" frames (MediaCodec code 4, firmware pp-20261222a).

    A raw 64x32 frame is 4 KB, about 44 ms on the serial link, so games were stuck near 20 frames a second.
    Most of a game's picture stays the same from one frame to the next: sending just the difference is
    usually well under 1 KB. When a lot moves at once, pixels that are off by a hair wait for a calmer
    frame. `shown` is what the head has on its panels; anything unexpected and the next frame is whole."""

    BUDGET = 2200          # bytes, about 24 ms at 921600 baud

    def __init__(self):
        self.shown = None          # uint16 RGB565 pixels on the head
        self.hash = 0
        self._next = None

    def reset(self):
        self.shown = self._next = None
        self.hash = 0

    @staticmethod
    def pixels(rgb):
        a = np.frombuffer(rgb, np.uint8).reshape(-1, 3).astype(np.uint16)
        return ((a[:, 0] & 0xF8) << 8) | ((a[:, 1] & 0xFC) << 3) | (a[:, 2] >> 3)

    def encode(self, rgb):
        """Payload for one frame, checksum included. Call sent() with the head's answer."""
        if np is None:
            body = encode_frame(rgb)
            return body + struct.pack("<I", fnv1a(body))
        px = self.pixels(rgb)
        body = None
        if self.shown is not None and self.hash:
            old = self.shown
            exact = px != old
            mask = exact
            if int(np.count_nonzero(exact)) * 2 > self.BUDGET:
                a, b = px.astype(np.int32), old.astype(np.int32)
                diff = np.maximum(np.maximum(np.abs((a >> 11) - (b >> 11)), np.abs((a >> 6 & 31) - (b >> 6 & 31))),
                                  np.abs((a & 31) - (b & 31)))
                for tol in (1, 2, 3):
                    mask = diff > tol
                    if int(np.count_nonzero(mask)) * 2 <= self.BUDGET:
                        break
            mask = mask.copy()
            mask[1:-1] |= mask[:-2] & mask[2:]          # a gap of one costs as much as sending it
            body = b"\x04" + struct.pack("<I", self.hash) + self._tokens(px, mask)
            nxt = np.where(mask, px, old)
        if body is None or len(body) > 3000:
            whole = encode_frame(rgb)
            if body is None or len(whole) <= len(body):
                body, nxt = whole, px
        h = fnv1a(body)
        self._next = (nxt, h)
        return body + struct.pack("<I", h)

    def sent(self, ok):
        if ok and self._next is not None:
            self.shown, self.hash = self._next
            self._next = None
        else:
            self.reset()

    @staticmethod
    def _tokens(px, mask):
        """Skips, runs of one colour and stretches of pixels, over the whole frame."""
        n = len(px)
        out = bytearray()
        # borders between pieces: changed/unchanged, and colour changes inside the changed parts
        cut = np.empty(n, bool)
        cut[0] = True
        cut[1:] = (mask[1:] != mask[:-1]) | (mask[1:] & (px[1:] != px[:-1]))
        starts = np.flatnonzero(cut)
        ends = np.append(starts[1:], n)
        raw = px.astype("<u2").tobytes()
        lit = -1                                       # start of a stretch of single pixels not written yet

        def flush(upto):
            i = lit
            while i < upto:
                k = min(64, upto - i)
                out.append(0x80 | (k - 1))
                out.extend(raw[i * 2:(i + k) * 2])
                i += k

        for s, e, m in zip(starts.tolist(), ends.tolist(), mask[starts].tolist()):
            if m and e - s < 3:
                if lit < 0:
                    lit = s
                continue
            if lit >= 0:
                flush(s)
                lit = -1
            top, base = (64, 0xC0) if m else (128, 0)
            i = s
            while i < e:
                k = min(top, e - i)
                out.append(base | (k - 1))
                if m:
                    out.extend(raw[s * 2:s * 2 + 2])
                i += k
        if lit >= 0:
            flush(n)
        return bytes(out)


def packet(kind, payload):
    return b"\x02PK" + bytes((kind,)) + struct.pack("<H", len(payload)) + payload


def safe_name(name):
    base = os.path.basename(name or "").strip().replace(" ", "_")
    base = re.sub(r"[^A-Za-z0-9._-]", "", base)[:60]
    return base if base and not base.startswith(".") else None


# ── conversion ──────────────────────────────────────────────────────────────

def _orient_img(im, orient):
    """orient = (rotate degrees clockwise: 0/90/180/270, mirror: bool)."""
    rot, mirror = (orient or (0, False))[:2]
    if mirror:
        im = ImageOps.mirror(im)
    if rot == 90:
        im = im.transpose(Image.ROTATE_270)     # PIL's ROTATE_* turn counter-clockwise
    elif rot == 180:
        im = im.transpose(Image.ROTATE_180)
    elif rot == 270:
        im = im.transpose(Image.ROTATE_90)
    return im


def orient_frame(rgb, orient, fit="fit"):
    """Applies rotation/mirror to a finished 64x32 RGB24 frame (text, live feeds)."""
    if not orient or (orient[0] == 0 and not orient[1]) or Image is None:
        return rgb
    im = _orient_img(Image.frombytes("RGB", (W, H), bytes(rgb)), orient)
    if im.size != (W, H):
        im = _fit_image(im, fit, (0, False, False))
    return im.tobytes()


# ── making 64x32 look good on LEDs ──
# Shrinking a picture to 64x32 throws away almost everything, so how it is shrunk matters:
# - Scaling is done in linear light (with numpy): averaging the brightness the LEDs actually emit
#   instead of the sRGB numbers keeps small bright details (eyes, stars, text, edges) bright, where
#   plain scaling greys them out into mush.
# - "Enhance" (on by default) then puts back what the shrink costs: vibrance (dull colours get more
#   saturation than already-strong ones, so skin doesn't go orange), a little contrast, a light
#   sharpen, near-black pushed to real black (dim noise glows on LEDs), and an ordered dither so
#   gradients don't band when the frame is cut down to RGB565 for the ESP.
# - Video is steadied: pixels that barely change between frames are blended with the last frame,
#   which stops the shimmer that 64x32 scaling and the dither cause on still parts of a scene.
# Pixel art (small sources) is scaled with hard edges and no sharpening.
_BAYER4 = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
_DITHER = None
SS = 4                          # supersampling: scale to 4x the target, then average in linear light

if np is not None:
    _LIN = ((np.arange(256) / 255.0 + 0.055) / 1.055) ** 2.4
    _LIN = np.where(np.arange(256) <= 10, np.arange(256) / 255.0 / 12.92, _LIN).astype(np.float32)
    _t = np.linspace(0, 1, 4096)
    _SRGB = np.clip(np.where(_t <= 0.0031308, _t * 12.92, 1.055 * _t ** (1 / 2.4) - 0.055) * 255 + 0.5, 0, 255).astype(np.uint8)
    del _t


def _box_linear(arr, w, h):
    """uint8 (h*k, w*k, 3) -> uint8 (h, w, 3), averaged in linear light."""
    kh, kw = arr.shape[0] // h, arr.shape[1] // w
    lin = _LIN[arr[:kh * h, :kw * w]]
    lin = lin.reshape(h, kh, w, kw, 3).mean(axis=(1, 3))
    return _SRGB[(lin * 4095 + 0.5).astype(np.int32)]


def _resize(im, size, pixel_art=False):
    """Pillow image -> exactly `size`, the best way available."""
    w, h = size
    if pixel_art:
        return im.resize(size, Image.NEAREST)
    if np is None:
        return im.resize(size, Image.LANCZOS)
    big = im.resize((w * SS, h * SS), Image.LANCZOS, reducing_gap=3.0)
    return Image.fromarray(_box_linear(np.asarray(big, dtype=np.uint8), w, h), "RGB")


def _dither_pattern():
    global _DITHER
    if _DITHER is None:
        im = Image.new("RGB", (W, H))
        im.putdata([(_BAYER4[y & 3][x & 3] // 2, _BAYER4[y & 3][x & 3] // 4, _BAYER4[y & 3][x & 3] // 2)
                    for y in range(H) for x in range(W)])
        _DITHER = im
    return _DITHER


_BLACK_LUT = [0 if v < 8 else v for v in range(256)] * 3


def _vibrance(im):
    """Saturation boost that favours dull colours (1.55x for greyish ones, 1.15x for strong ones)."""
    if np is None:
        return ImageEnhance.Color(im).enhance(1.3)
    a = np.asarray(im, dtype=np.float32)
    mx, mn = a.max(axis=2, keepdims=True), a.min(axis=2, keepdims=True)
    sat = (mx - mn) / np.maximum(mx, 1.0)
    luma = a @ np.array([0.299, 0.587, 0.114], np.float32)
    f = 1.15 + 0.4 * (1.0 - sat)
    out = luma[..., None] + (a - luma[..., None]) * f
    return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), "RGB")


def finish_frame(im, enhance=True, pixel_art=False):
    """Final touch for a 64x32 RGB frame (PIL image)."""
    if not enhance:
        return im
    im = _vibrance(im)
    im = ImageEnhance.Contrast(im).enhance(1.08)
    if not pixel_art:
        im = im.filter(ImageFilter.UnsharpMask(radius=1, percent=60, threshold=2))
    im = im.point(_BLACK_LUT)
    return ImageChops.add(im, _dither_pattern())


def finish_bytes(rgb, enhance=True):
    if not enhance or Image is None:
        return rgb
    return finish_frame(Image.frombytes("RGB", (W, H), bytes(rgb)), True).tobytes()


def _enhance_of(orient):
    return bool(orient[2]) if orient and len(orient) > 2 else True


def _fit_image(im, fit, orient=None):
    im = im.convert("RGBA")
    bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
    im = Image.alpha_composite(bg, im).convert("RGB")
    if orient:
        im = _orient_img(im, orient)
    # Small sources (sprites, pixel art, emoji) keep hard pixel edges; photos are scaled smoothly.
    pixel_art = im.width <= 2 * W and im.height <= 2 * H
    if fit == "stretch":
        out = _resize(im, (W, H), pixel_art)
    elif fit == "fill":
        # crop the middle to the panel's 2:1 shape, then scale
        scale = max(W / im.width, H / im.height)
        cw, ch = min(im.width, round(W / scale)), min(im.height, round(H / scale))
        left, top = (im.width - cw) // 2, (im.height - ch) // 2
        out = _resize(im.crop((left, top, left + cw, top + ch)), (W, H), pixel_art)
    else:
        scale = min(W / im.width, H / im.height)
        size = (max(1, min(W, round(im.width * scale))), max(1, min(H, round(im.height * scale))))
        small = _resize(im, size, pixel_art)
        out = Image.new("RGB", (W, H))
        out.paste(small, ((W - small.width) // 2, (H - small.height) // 2))
    return finish_frame(out, _enhance_of(orient), pixel_art)


def image_frames(path, fit="fit", orient=None):
    """[(rgb bytes, delay ms)] for a still image or animated GIF/WebP/PNG."""
    if Image is None:
        raise RuntimeError("Pillow is not installed (re-run install.sh)")
    frames = []
    with Image.open(path) as im:
        for frame in ImageSequence.Iterator(im):
            delay = int(frame.info.get("duration", im.info.get("duration", 100)) or 100)
            frames.append((_fit_image(frame, fit, orient).tobytes(), max(20, min(delay, 60000))))
            if len(frames) >= MAX_CLIP_FRAMES:
                break
    return frames


def _ffmpeg_filter(fit, fps, orient=None, k=1):
    """ffmpeg filter chain to a (k*W)x(k*H) frame; k > 1 when numpy averages it down afterwards."""
    rot, mirror = (orient or (0, False))[:2]
    pre = ["hflip"] if mirror else []
    pre += {90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}.get(rot, [])
    w, h = W * k, H * k
    flags = "lanczos" if k > 1 else "area"
    if fit == "stretch":
        scale = f"scale={w}:{h}:flags={flags}"
    elif fit == "fill":
        scale = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags={flags},crop={w}:{h}"
    else:
        # keep the letterbox a whole number of supersampled pixels so it lands on panel pixels
        scale = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags={flags},"
                 f"scale=trunc(iw/{k})*{k}:trunc(ih/{k})*{k},pad={w}:{h}:trunc((ow-iw)/{2 * k})*{k}:trunc((oh-ih)/{2 * k})*{k}")
    return ",".join([f"fps={fps}"] + pre + [scale, "format=rgb24"])


class _Steady:
    """Blends pixels that barely changed with the previous frame: no shimmer on still parts, motion stays sharp."""

    def __init__(self, threshold=10.0):
        self.prev = None
        self.th = threshold

    def __call__(self, frame):
        cur = frame.astype(np.float32)
        if self.prev is not None:
            still = np.abs(cur - self.prev).max(axis=2, keepdims=True) < self.th
            cur = np.where(still, (cur + self.prev) * 0.5, cur)
        self.prev = cur
        return np.clip(cur + 0.5, 0, 255).astype(np.uint8)


def video_frames(path, fit="fit", fps=VIDEO_FPS, limit=None, realtime=False, orient=None):
    """Yields 64x32 RGB24 frames decoded by ffmpeg."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is not installed (re-run install.sh)")
    k = 3 if np is not None else 1          # 3x (not 4x) for video: the Pi Zero does this 20 times a second
    fb = FRAME_BYTES * k * k
    # Low priority: decoding must not starve the bridge (serial link, page) on the Zero 2 W's 4 cores.
    cmd = (["nice", "-n", "10"] if shutil.which("nice") else []) + ["ffmpeg", "-loglevel", "error", "-nostdin"]
    if realtime:
        cmd += ["-re"]
    cmd += ["-i", path, "-an", "-sn", "-vf", _ffmpeg_filter(fit, fps, orient, k), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    count = 0
    enhance = _enhance_of(orient)
    steady = _Steady() if np is not None else None
    try:
        while limit is None or count < limit:
            data = proc.stdout.read(fb)
            if len(data) < fb:
                break
            count += 1
            if k > 1:
                small = _box_linear(np.frombuffer(data, np.uint8).reshape(H * k, W * k, 3), W, H)
                data = steady(small).tobytes()
            yield finish_bytes(data, enhance)
    finally:
        proc.kill()
        proc.wait()


def text_frames(text, color=(255, 255, 255), speed=30, wide=False, swap=False):
    """A scrolling marquee: one frame per pixel step. wide=True scrolls across both panels as
    one 128x32 sign: frames are then (left, delay, right); swap=True if the halves come out in
    the wrong order on this head."""
    if Image is None:
        raise RuntimeError("Pillow is not installed (re-run install.sh)")
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 22)
    except OSError:
        font = ImageFont.load_default()
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    box = probe.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    vw = 2 * W if wide else W
    strip = Image.new("RGB", (tw + 2 * vw, H))
    ImageDraw.Draw(strip).text((vw - box[0], (H - th) // 2 - box[1]), text, font=font, fill=tuple(color))
    delay = max(20, int(1000 / max(1, speed)))
    step = 1 if len(range(0, tw + vw)) <= MAX_CLIP_FRAMES else 2
    if not wide:
        return [(strip.crop((x, 0, x + W, H)).tobytes(), delay * step) for x in range(0, tw + W, step)][:MAX_CLIP_FRAMES]
    out = []
    for x in range(0, tw + vw, step):
        left, right = strip.crop((x, 0, x + W, H)).tobytes(), strip.crop((x + W, 0, x + vw, H)).tobytes()
        if swap:
            left, right = right, left
        out.append((left, delay * step, right))
    return out[:MAX_CLIP_FRAMES]


def build_ptm(frames):
    """[(rgb, delay)] -> PTM1 clip file bytes (MediaService format)."""
    out = bytearray(b"PTM1" + bytes((W, H)) + struct.pack("<HI", len(frames), 0))
    for rgb, delay in frames:
        payload = encode_frame(rgb)
        out += struct.pack("<HH", max(20, min(int(delay), 65535)), len(payload)) + payload
    return bytes(out)


# ── player ──────────────────────────────────────────────────────────────────

class Media:
    def __init__(self, bridge, data_dir):
        self.bridge = bridge
        self.dir = data_dir
        os.makedirs(self.dir, exist_ok=True)
        self.replies = {}
        self.reply_cv = threading.Condition()
        self.acks = queue.Queue()
        self.encoder = FrameEncoder()
        self.rid = 0
        self.req_lock = threading.Lock()
        self.sync_lock = threading.Lock()        # one media request/transfer at a time
        self.job_lock = threading.Lock()         # claim a save/copy atomically (spam taps start only one)
        self.load_lock = threading.Lock()        # decode one clip at a time; stale taps are skipped
        self.source = None                       # dict describing what is playing from the Pi
        self.source_gen = 0
        self.live_frame = None
        self.live_right = None
        self.live_t = 0.0
        self.live_blocked_until = 0.0
        self.streaming = False
        self.stream_name = ""
        self.job = None                          # save/sync progress
        self.head = {"clips": [], "builtins": [], "card": False, "free_bytes": 0, "slots": 0}
        self.fps = 0.0
        self.loading = ""                         # name shown as "loading" until its first frame is on the panels
        self.cache = {}                           # (path, mtime, fit, orient) -> frames, a few recent clips
        self.cache_order = []
        self.thumbs = os.path.join(self.dir, ".thumbs")
        os.makedirs(self.thumbs, exist_ok=True)
        self.settings_path = os.path.join(os.path.dirname(self.dir.rstrip("/")) or self.dir, "media-settings.json")
        self.settings = {"rotate": 0, "mirror": False}
        try:
            with open(self.settings_path) as f:
                self.settings.update(json.load(f))
        except (OSError, ValueError):
            pass
        self.stream_started = 0.0
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._udp, daemon=True).start()
        self.phone_frames = {"udp": 0, "http": 0, "at": 0.0}
        threading.Thread(target=self._phone_udp, daemon=True).start()

    # ── messages from the ESP ──
    def on_message(self, msg):
        op = msg.get("op")
        if op == "media.ack":
            self.acks.put(msg)
        elif op == "media.reply":
            with self.reply_cv:
                self.replies[msg.get("rid", 0)] = msg
                self.reply_cv.notify_all()

    def on_status(self, status):
        # Somebody pressed Back on the remote (or picked a face): stop what the Pi was playing.
        if self.streaming and status.get("media") == "face" and time.time() - self.stream_started > 1.5:
            self.streaming = False
            if self.source:
                self.source = None
                self.source_gen += 1
                self.publish()
            if self.live_frame is not None:
                self.live_blocked_until = time.time() + 3600   # until the live feed pauses
            self.bridge.add_log("[media] stopped on the head")

    def on_link_lost(self):
        self.streaming = False

    def request(self, op, timeout=4.0, **fields):
        with self.reply_cv:
            self.rid = (self.rid % 60000) + 1
            rid = self.rid
            self.replies.pop(rid, None)
        msg = {"op": op, "rid": rid}
        msg.update(fields)
        ok, err = self.bridge.send(msg)
        if not ok:
            return {"ok": False, "error": err}
        deadline = time.time() + timeout
        with self.reply_cv:
            while rid not in self.replies:
                left = deadline - time.time()
                if left <= 0:
                    return {"ok": False, "error": "no answer from the ESP (old firmware?)"}
                self.reply_cv.wait(left)
            return self.replies.pop(rid)

    def _drain_acks(self):
        while True:
            try:
                self.acks.get_nowait()
            except queue.Empty:
                return

    def send_packet(self, kind, payload, timeout=1.0):
        if not self.bridge.write_raw(packet(kind, payload)):
            return None
        try:
            return self.acks.get(timeout=timeout)
        except queue.Empty:
            return None

    def publish(self):
        self.bridge.publish("media", self.state())

    def state(self):
        src = self.source
        live = self.live_frame is not None and time.time() - self.live_t < STREAM_TIMEOUT_S
        return {"playing": src["name"] if src else ("Live feed" if live else ""),
                "loading": self.loading, "streaming": self.streaming, "fps": round(self.fps, 1), "job": self.job,
                "busy": bool(self.job) or bool(getattr(self, "batch", False)),
                "rotate": self.settings["rotate"], "mirror": self.settings["mirror"],
                "enhance": self.settings.get("enhance", True),
                "head": self.head, "library": self.library()}

    def orient(self):
        """(rotate, mirror, enhance): everything that changes how a file is converted."""
        return (int(self.settings.get("rotate", 0)) % 360, bool(self.settings.get("mirror")),
                bool(self.settings.get("enhance", True)))

    def set_orient(self, rotate=None, mirror=None, enhance=None):
        if rotate is not None:
            self.settings["rotate"] = int(rotate) % 360 // 90 * 90
        if mirror is not None:
            self.settings["mirror"] = bool(mirror)
        if enhance is not None:
            self.settings["enhance"] = bool(enhance)
        try:
            with open(self.settings_path, "w") as f:
                json.dump(self.settings, f)
        except OSError:
            pass
        src = self.source
        if src and src.get("replay"):      # re-make what is playing with the new orientation
            kind, args = src["replay"]
            if kind == "file":
                self.play(*args)
            elif kind == "text":
                self.play_text(*args)
        self.publish()
        return True

    def _cached_frames(self, path, fit, orient):
        key = (path, os.path.getmtime(path), fit, orient)
        frames = self.cache.get(key)
        if frames is None:
            frames = image_frames(path, fit, orient)
            self.cache[key] = frames
            self.cache_order.append(key)
            while len(self.cache_order) > 6:
                self.cache.pop(self.cache_order.pop(0), None)
        return frames

    def thumb(self, name):
        """Path of a small PNG preview (first frame, panel-sized), made once and kept."""
        p = self.path(name)
        if not p or Image is None:
            return None
        out = os.path.join(self.thumbs, os.path.basename(p) + ".png")
        try:
            if os.path.getmtime(out) >= os.path.getmtime(p):
                return out
        except OSError:
            pass
        try:
            if os.path.splitext(p)[1].lower() in VIDEO_EXT:
                rgb = next(iter(video_frames(p, "fit", 1, limit=1)), None)
            else:
                with Image.open(p) as im:
                    rgb = _fit_image(im, "fit").tobytes()
            if rgb is None:
                return None
            Image.frombytes("RGB", (W, H), rgb).save(out)
            return out
        except Exception:
            return None

    # ── library on the Pi ──
    def library(self):
        items = []
        try:
            names = sorted(os.listdir(self.dir), key=str.lower)
        except OSError:
            names = []
        for n in names:
            p = os.path.join(self.dir, n)
            ext = os.path.splitext(n)[1].lower()
            if n.startswith(".") or not os.path.isfile(p) or ext not in IMAGE_EXT | VIDEO_EXT:
                continue
            items.append({"name": n, "bytes": os.path.getsize(p), "kind": "video" if ext in VIDEO_EXT else "image"})
        return items

    def path(self, name):
        n = safe_name(name)
        if not n:
            return None
        p = os.path.join(self.dir, n)
        return p if os.path.isfile(p) else None

    def save_upload(self, name, stream, length):
        n = safe_name(name)
        if not n or os.path.splitext(n)[1].lower() not in IMAGE_EXT | VIDEO_EXT:
            return None, "unsupported file type"
        tmp = os.path.join(self.dir, "." + n + ".part")
        remaining = length
        with open(tmp, "wb") as f:
            while remaining > 0:
                chunk = stream.read(min(1 << 16, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        if remaining:
            os.unlink(tmp)
            return None, "upload cut short"
        os.replace(tmp, os.path.join(self.dir, n))
        self.publish()
        return n, None

    def delete(self, name):
        p = self.path(name)
        if not p:
            return False
        if self.source and self.source.get("file") == os.path.basename(p):
            self.stop()
        os.unlink(p)
        self.publish()
        return True

    def frames_for(self, name, fit, fps=VIDEO_FPS, limit=None):
        """Finite frame list for a library item (videos are capped to `limit`)."""
        p = self.path(name)
        if not p:
            raise FileNotFoundError(name)
        if os.path.splitext(p)[1].lower() in VIDEO_EXT:
            return [(f, int(1000 / fps)) for f in video_frames(p, fit, fps, limit or MAX_CLIP_FRAMES, orient=self.orient())]
        return self._cached_frames(p, fit, self.orient())

    # ── playback from the Pi ──
    def play(self, name, fit="fit"):
        """Returns at once; the page shows "loading" until the first frame is on the panels."""
        p = self.path(name)
        if not p:
            return False, "no such file"
        ext = os.path.splitext(p)[1].lower()
        if ext in VIDEO_EXT and not shutil.which("ffmpeg"):
            return False, "ffmpeg is not installed (re-run install.sh online)"
        base = os.path.basename(p)
        if (self.loading == base and getattr(self, "loading_fit", None) == fit
                and time.time() - getattr(self, "loading_at", 0) < 5):
            return True, None             # already loading exactly this: a repeated tap changes nothing
        self.loading = base
        self.loading_fit = fit
        self.loading_at = time.time()
        self.source_gen += 1              # stop whatever was playing right away
        self.source = None
        self.publish()
        gen = self.source_gen
        threading.Thread(target=self._load, args=(p, base, ext, fit, gen), daemon=True).start()
        return True, None

    def _load(self, p, base, ext, fit, gen):
        with self.load_lock:              # rapid taps on many clips: decode one at a time...
            if gen != self.source_gen:    # ...and skip the ones somebody already tapped past
                return
            self._load_now(p, base, ext, fit, gen)

    def _load_now(self, p, base, ext, fit, gen):
        orient = self.orient()
        replay = ("file", (base, fit))
        try:
            if ext in VIDEO_EXT:
                src = {"name": base, "file": base, "video": p, "fit": fit, "orient": orient, "replay": replay}
            else:
                src = {"name": base, "file": base, "frames": self._cached_frames(p, fit, orient), "replay": replay}
        except Exception as e:
            if gen == self.source_gen:
                self.loading = ""
                self.publish()
                self.bridge.publish("media_error", {"error": f"cannot read {base}: {e}"})
            return
        if gen == self.source_gen:         # nobody picked something else meanwhile
            self.source = src
            self.live_blocked_until = 0
            self.publish()

    def play_text(self, text, color, speed, wide=False, swap=False):
        try:
            orient = self.orient()
            if wide and self.split_ok():
                frames = [(orient_frame(l, orient), d, orient_frame(r, orient))
                          for l, d, r in text_frames(text[:200], color, speed, wide=True, swap=swap)]
            else:
                frames = [(orient_frame(f, orient), d) for f, d in text_frames(text[:200], color, speed)]
        except Exception as e:
            return False, str(e)
        self._start_source({"name": "Text: " + text[:24], "frames": frames, "replay": ("text", (text, color, speed))})
        return True, None

    def play_testcard(self):
        """Three bars, red | green | blue, to read the panel's colour order."""
        row = bytes([255, 0, 0]) * 21 + bytes([0, 255, 0]) * 22 + bytes([0, 0, 255]) * 21
        self._start_source({"name": "Colour test", "frames": [(row * H, 1000)]})
        return True, None

    def _start_source(self, src):
        self.source = src
        self.source_gen += 1
        self.loading = src["name"]
        self.live_blocked_until = 0
        self.publish()

    def stop(self):
        self.source = None
        self.source_gen += 1
        self.loading = ""
        self.live_frame = None
        self.live_right = None
        self.streaming = False
        if self.bridge.connected:          # also stops a clip the head plays from its own card
            with self.req_lock:
                self.request("media.stop", timeout=2)
        self.publish()
        return True

    def show_frame(self, rgb, right=None):
        """Live frame from anywhere in the bridge (SDR, games...): 6144 bytes of 64x32 RGB24.
        `right` (optional, same size) is a different picture for the right panel, e.g. plane
        details next to the radar. Heads with older firmware just show `rgb` on both panels."""
        if len(rgb) != FRAME_BYTES or (right is not None and len(right) != FRAME_BYTES):
            raise ValueError("frame must be 6144 bytes (64x32 RGB24)")
        now = time.time()
        if now - self.live_t > 3.0:
            self.live_blocked_until = 0     # a new live session may take over again
        orient = self.orient()
        turn = orient[0] or orient[1]
        if right is not None:
            right = orient_frame(right, orient) if turn else bytes(right)
        self.live_right = right
        self.live_frame = orient_frame(rgb, orient) if turn else bytes(rgb)
        self.live_t = now

    def split_ok(self):
        """The head's firmware can show a separate right-panel picture (pp-20261213a and later)."""
        fw = str((getattr(self.bridge, "status", None) or {}).get("fw") or "")
        return fw[3:4].isdigit() and fw >= "pp-20261213a"

    def delta_ok(self):
        """The head takes frames that only hold what changed (pp-20261222a and later)."""
        fw = str((getattr(self.bridge, "status", None) or {}).get("fw") or "")
        return np is not None and fw[3:4].isdigit() and fw >= "pp-20261222a"

    def _send_right(self, rgb):
        """Right-panel picture (packet kind 5). No answer comes back; it just follows the frame."""
        try:
            self.bridge.write_raw(packet(5, encode_frame(rgb)))
        except Exception:
            pass

    def _udp(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("127.0.0.1", UDP_PORT))
        except OSError as e:
            self.bridge.add_log(f"[media] UDP {UDP_PORT} unavailable: {e}")
            return
        while True:
            data, _ = sock.recvfrom(65536)
            if len(data) == FRAME_BYTES:
                self.show_frame(data)

    def _phone_udp(self):
        """Live frames from the phone: b"PPL1" + frame id (u16) + chunk index (u8) + chunk count (u8)
        + that chunk's rows. 4 chunks of 8 rows (1536 bytes) stay under the Wi-Fi MTU, so nothing
        gets fragmented; a frame with a lost chunk is simply skipped (the next one is 50 ms away)."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("0.0.0.0", PHONE_UDP_PORT))
        except OSError as e:
            self.bridge.add_log(f"[media] phone UDP {PHONE_UDP_PORT} unavailable: {e}")
            return
        parts, current = {}, None
        while True:
            try:
                data, _ = sock.recvfrom(4096)
            except OSError:
                time.sleep(0.1)
                continue
            if len(data) < 8 or data[:4] != PHONE_MAGIC:
                continue
            fid = (data[4] << 8) | data[5]
            idx, count = data[6], data[7]
            if count == 0 or idx >= count or count > 16:
                continue
            if fid != current:                # a newer frame started: drop what's left of the old one
                current, parts = fid, {}
            parts[idx] = data[8:]
            if len(parts) == count:
                frame = b"".join(parts[i] for i in range(count))
                parts = {}
                if len(frame) == FRAME_BYTES:
                    self.phone_frame(frame, "udp")

    def phone_frame(self, rgb, how):
        self.show_frame(rgb)
        self.phone_frames[how] += 1
        self.phone_frames["at"] = time.time()

    # ── the streaming loop ──
    def _ensure_stream(self, name):
        if self.streaming and self.stream_name == name:
            return True
        if not self.bridge.connected or self.bridge.flashing:
            return False
        with self.req_lock:
            r = self.request("media.stream", timeout=2.5, name=name[:40])
        if r.get("ok"):
            self.streaming = True
            self.stream_name = name
            self.stream_started = time.time()
            self.encoder.reset()
            self._drain_acks()
            return True
        self.bridge.add_log(f"[media] stream refused: {r.get('error')}")
        if self.loading:
            self.loading = ""
            self.publish()
            self.bridge.publish("media_error", {"error": f"the head did not answer: {r.get('error')}"})
        return False

    def _send_frame(self, rgb, name):
        if not self._ensure_stream(name):
            time.sleep(0.5)
            return False
        if self.delta_ok():
            payload = self.encoder.encode(rgb)
        else:
            payload = encode_frame(rgb)
            payload += struct.pack("<I", fnv1a(payload))
        with self.req_lock:
            self._drain_acks()             # an answer that came too late belongs to an older frame
            ack = self.send_packet(1, payload)
        self.encoder.sent(bool(ack and ack.get("ok")))
        if ack is None or not ack.get("ok"):
            if ack is not None and ack.get("error") == "not_open":
                self.streaming = False   # the head left stream mode; reopen next frame
            return False
        return True

    def _frame_iter(self, src, gen):
        """Endless (rgb, delay) frames for the current source."""
        while gen == self.source_gen:
            if "frames" in src:
                for f in src["frames"]:
                    yield f
            else:
                got = False
                for f in video_frames(src["video"], src.get("fit", "fit"), VIDEO_FPS, orient=src.get("orient")):
                    got = True
                    yield f, 1000 // VIDEO_FPS
                    if gen != self.source_gen:
                        return
                if not got:
                    return

    def _worker(self):
        it = None
        it_gen = -1
        next_t = 0.0
        last_sent = 0.0
        last_live = None
        last_right = None
        right_at = 0.0
        sent = 0
        fps_t = time.time()
        while True:
            now = time.time()
            if now - fps_t >= 2:
                self.fps = sent / (now - fps_t)
                sent = 0
                fps_t = now
            live = (self.live_frame is not None and now - self.live_t < STREAM_TIMEOUT_S
                    and now >= self.live_blocked_until and self.source is None)
            if live:
                frame = self.live_frame
                right = getattr(self, "live_right", None)
                if frame is not last_live or right is not last_right or now - last_sent > KEEPALIVE_S:
                    if self._send_frame(frame, "Live feed"):
                        sent += 1
                        # the head keeps the right picture for 3 s: send it when it changed, or now and then
                        if right is not None and (right != last_right or now - right_at > 1.2) and self.split_ok():
                            self._send_right(right)
                            right_at = now
                    last_live = frame
                    last_right = right
                    last_sent = time.time()
                else:
                    time.sleep(0.005)
                continue
            src = self.source
            if src is None or not self.bridge.connected:
                it = None
                if self.streaming and src is None and self.live_frame is None:
                    pass   # the ESP times out by itself; stop() sends media.stop explicitly
                time.sleep(0.05)
                continue
            if it is None or it_gen != self.source_gen:
                it_gen = self.source_gen
                it = self._frame_iter(src, it_gen)
                next_t = time.time()
            if now < next_t:
                time.sleep(min(0.02, next_t - now))
                continue
            try:
                item = next(it)
                rgb, delay = item[0], item[1]
                right = item[2] if len(item) > 2 else None
            except StopIteration:
                self.source = None
                self.loading = ""
                it = None
                self.publish()
                continue
            except Exception as e:
                self.bridge.add_log(f"[media] playback error: {e}")
                self.source = None
                it = None
                self.publish()
                continue
            if self._send_frame(rgb, src["name"]):
                sent += 1
                if right is not None and self.split_ok():
                    self._send_right(right)
                if self.loading:
                    self.loading = ""
                    self.publish()
            next_t += delay / 1000.0
            if time.time() - next_t > 0.3:     # link slower than the clip: drop time, not frames
                next_t = time.time()

    # ── clips stored on the head ──
    def refresh_head(self):
        with self.req_lock:
            r = self.request("media.list", timeout=4)
        if r.get("ok"):
            self.head = {"clips": r.get("clips", []), "builtins": r.get("builtins", []),
                         "card": bool(r.get("card")), "free_bytes": r.get("free_bytes", 0),
                         "slots": r.get("slots", 8), "max_file_bytes": r.get("max_file_bytes", 0)}
            self.publish()
        return r

    def head_play(self, slot=None, builtin=None):
        self.source = None
        self.source_gen += 1
        self.streaming = False
        with self.req_lock:
            if builtin:
                r = self.request("media.play", builtin=str(builtin))
            else:
                r = self.request("media.play", slot=int(slot), timeout=6)
        self.publish()
        return r

    def head_delete(self, slot):
        with self.req_lock:
            r = self.request("media.delete", slot=int(slot))
        self.refresh_head()
        return r

    def _set_job(self, **job):
        self.job = job or None
        self.publish()

    def _upload(self, data, name, slot=None, target=None):
        """Sends a whole file to the head in 4 KB blocks. Returns (ok, error)."""
        fields = {"size": len(data), "hash": fnv1a(data), "name": name[:40]}
        if target:
            fields["target"] = target
        else:
            fields["slot"] = int(slot)
        self.source = None
        self.source_gen += 1
        self.streaming = False
        with self.req_lock:
            r = self.request("media.upload.begin", timeout=6, **fields)
            if not r.get("ok"):
                return False, r.get("error") or "upload refused"
            self._drain_acks()
            off = 0
            while off < len(data):
                block = data[off:off + 4096]
                ack = self.send_packet(2, block, timeout=3)
                if ack is None or not ack.get("ok"):
                    self.request("media.upload.cancel", timeout=2)
                    return False, "transfer failed at %d of %d bytes" % (off, len(data))
                off += len(block)
                self.job = dict(self.job or {}, sent=off, total=len(data))
                if off % (64 * 1024) < 4096:
                    self.publish()
            # the ESP checks every frame before keeping it, which takes a moment for big clips
            r = self.request("media.upload.end", timeout=30)
        return bool(r.get("ok")), r.get("error")

    def free_slot(self):
        used = {c.get("slot") for c in self.head.get("clips", [])}
        for i in range(int(self.head.get("slots") or 8)):
            if i not in used:
                return i
        return None

    def _claim(self, **job):
        """Marks a transfer as running, or says no if one already is (checked and set in one step)."""
        with self.job_lock:
            if self.job or getattr(self, "batch", False):
                return False
            self.job = job
        self.publish()
        return True

    def save_to_head(self, name, slot=None, fit="fit"):
        if not self.path(name):
            return False, "no such file"
        if not self._claim(kind="save", name=name, stage="starting"):
            return False, "another transfer is running"
        threading.Thread(target=self._save_worker, args=(name, slot, fit), daemon=True).start()
        return True, None

    def save_all_to_head(self, fit="fit"):
        """Copies every library item that isn't on the head yet, one after another."""
        with self.job_lock:
            if self.job or getattr(self, "batch", False):
                return False, "another transfer is running"
            self.batch = True
        threading.Thread(target=self._save_all_worker, args=(fit,), daemon=True).start()
        return True, None

    def _save_all_worker(self, fit):
        try:
            self._save_all(fit)
        finally:
            self.batch = False
            self.publish()

    def _save_all(self, fit):
        self.refresh_head()
        have = {str(c.get("name", "")) for c in self.head.get("clips", [])}
        todo = [i["name"] for i in self.library() if os.path.splitext(i["name"])[0] not in have]
        self.bridge.add_log(f"[media] copying {len(todo)} item(s) onto the head")
        for name in todo:
            if self.free_slot() is None:
                self.bridge.add_log("[media] the head is full; stopped copying")
                break
            self._save_worker(name, None, fit)

    def _save_worker(self, name, slot, fit):
        try:
            self._set_job(kind="save", name=name, stage="converting")
            self.refresh_head()
            if slot is None:
                slot = self.free_slot()
            if slot is None:
                raise RuntimeError("all clip slots on the head are used; delete one first")
            frames = self.frames_for(name, fit, fps=SAVE_FPS)
            if not frames:
                raise RuntimeError("no frames in that file")
            data = build_ptm(frames)
            limit = int(self.head.get("max_file_bytes") or 1024 * 1024)
            while len(data) > limit and len(frames) > 1:   # too big for flash: keep the start
                frames = frames[: max(1, int(len(frames) * limit / len(data) * 0.95))]
                data = build_ptm(frames)
            self._set_job(kind="save", name=name, stage="sending", sent=0, total=len(data))
            ok, err = self._upload(data, os.path.splitext(name)[0], slot=slot)
            if not ok:
                raise RuntimeError(err)
            self.bridge.add_log(f"[media] saved {name} to the head (slot {slot}, {len(frames)} frames, {len(data)} bytes)")
        except Exception as e:
            self.bridge.add_log(f"[media] save failed: {e}")
            self.job = None
            self.bridge.publish("media_error", {"error": str(e)})
        self.job = None
        self.refresh_head()

    def sync_file(self, target, data, reboot=True):
        """Puts face.json / animation.json on the head (its SD card, or flash without one)."""
        if target not in ("face", "animation"):
            return False, "target must be face or animation"
        try:
            json.loads(data.decode("utf-8-sig"))
        except Exception as e:
            return False, f"not valid JSON: {e}"
        threading.Thread(target=self._sync_worker, args=(target, data, reboot), daemon=True).start()
        return True, None

    def _sync_worker(self, target, data, reboot):
        with self.sync_lock:          # face + animation sent back to back wait for each other
            for _ in range(600):
                if not self.job:
                    break
                time.sleep(0.1)
            self._sync_one(target, data, reboot)

    def _sync_one(self, target, data, reboot):
        self._set_job(kind="sync", name=target + ".json", stage="sending", sent=0, total=len(data))
        ok, err = self._upload(data, target, target=target)
        self.job = None
        if ok:
            self.bridge.add_log(f"[media] {target}.json written to the head" + (", restarting it" if reboot else ""))
            if reboot:
                self.bridge.send({"cmd": "reboot"})
        else:
            self.bridge.add_log(f"[media] {target}.json upload failed: {err}")
            self.bridge.publish("media_error", {"error": f"{target}.json: {err}"})
        self.publish()
