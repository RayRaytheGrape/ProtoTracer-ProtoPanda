#!/usr/bin/env python3
"""Software-defined radio (RTL-SDR) for the ProtoPanda Pi companion.

Turns an RTL-SDR dongle on the Pi's USB hub into something you can wear:

- Panels: 64x32 frames (waterfall, spectrum, both, or an ADS-B plane radar). They go to the
  ESP through the media player's frame path: 6144-byte RGB24 datagrams (64x32, top-left first)
  to UDP 127.0.0.1:5005, or bridge.media.show_frame() when running inside the bridge. The face
  comes back on its own a couple of seconds after the last frame. Frames are mirrored on the web page.
- OLED: a short summary line ({"cmd":"sdr",...}, see PiLink.h): mode/frequency, signal, mini spectrum.
- Web page: tune, pick a mode, and listen (WFM/NFM/AM audio streamed to the phone's browser).

Works without a dongle too: pick the "demo" source to see fake signals.

Receiver controls: tuner gain (auto or any of the dongle's own steps), the RTL2832's digital AGC,
frequency correction (PPM), the V3's bias tee (powers an LNA or active antenna through the coax), HF
below 24 MHz by direct sampling (V3; the V4 tunes HF itself), squelch, a scanner over bookmarks or
presets, and click-to-tune on the page's own high-resolution waterfall ("sdrrow" events).

The dongle is read on its own thread (Reader) into a short queue, so USB keeps streaming while a block is
being demodulated, drawn and sent to the panels. Reading it in the same loop made the audio stop and start.

USB speed matters. With dwc_otg.speed=1 the whole bus runs at 12 Mbit/s and the dongle can
only stream about 250 kS/s (250 kHz wide, fine for FM radio and a narrow waterfall). ADS-B needs
2 MS/s, so it only works when the dongle sits on a 480 Mbit/s bus.

Needs numpy and pyrtlsdr (install-sdr.sh). ADS-B also needs readsb or dump1090.
"""

import base64
import glob
import json
import math
import os
import queue
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections import deque

import numpy as np
from numpy.lib.stride_tricks import as_strided

from radio_decoders import PagerDecoder, RdsDecoder, SameDecoder
from radio_quiet import NORMAL, NoiseTest, Quiet
from wifi_location import WifiLocation

W, H = 64, 32
CONF_PATH = "/etc/protopanda-sdr.json"
FRAME_ADDR = ("127.0.0.1", 5005)

# Low and high speed USB: highest dependable sample rate for the dongle.
RATE_FULL_SPEED = 250_000      # 12 Mbit/s bus (dwc_otg.speed=1); RTL2832U accepts 225k..300k here
RATE_HIGH_SPEED = 2_048_000    # 480 Mbit/s bus
RATE_AUDIO = 250_000           # demodulation always runs at 250 kS/s (light enough for a Pi Zero 2 W)
AUDIO_OUT = 25_000             # audio sent to the browser, 16-bit mono

PRESETS = [
    # name, centre Hz, audio mode
    ("FM radio", 101_100_000, "wfm"),
    ("Airband", 121_500_000, "am"),
    ("NOAA weather", 162_550_000, "nfm"),
    ("Marine 16", 156_800_000, "nfm"),
    ("2 m ham", 146_520_000, "nfm"),
    ("Space station", 145_800_000, "nfm"),
    ("Ham pagers (DAPNET)", 439_987_500, "pager"),
    ("433 MHz ISM", 433_920_000, "nfm"),
    ("PMR446", 446_006_250, "nfm"),
    ("CB 19", 27_185_000, "am"),
    ("20 m ham", 14_250_000, "usb"),
    ("40 m ham", 7_200_000, "lsb"),
    ("Shortwave", 9_600_000, "am"),
    ("ADS-B planes", 1_090_000_000, "adsb"),
]

MODES = ("wfm", "nfm", "am", "usb", "lsb", "cw", "pager")     # everything that makes sound; "pager" also reads the text
CW_TONE = 700                  # Hz: Morse is received this far off, so it is heard as this tone
WEATHER = (162_390_000, 162_560_000)     # US/Canada weather radio: alerts are read while tuned here

DEFAULTS = {
    "freq": 101_100_000,
    "audio": "wfm",          # wfm / nfm / am / usb / lsb / cw / pager / off
    "view": "both",          # waterfall / spectrum / both / radar
    "theme": "turbo",        # turbo / fire / ice / mono
    "gain": "auto",          # "auto" (tuner AGC) or dB, snapped to the dongle's own gain steps
    "agc": False,            # RTL2832 digital AGC (helps weak AM/NFM; leave off for the waterfall)
    "ppm": 0,                # frequency correction, parts per million (V3/V4 TCXO: 0..2)
    "bias_tee": False,       # 4.5 V on the antenna socket (V3/V4) for an LNA or active antenna
    "hf": True,              # below 24 MHz use direct sampling (V3); ignored on a V4, which tunes HF itself
    "squelch": 0,            # dB above the noise floor before audio opens; 0 = always open
    "bookmarks": [],         # [{"name": .., "freq": .., "audio": ..}], shown on the page and scanned
    "range": 40,             # dB from noise floor to full colour
    "zoom": 1,               # 1, 2, 4: narrower slice of the spectrum on the panels
    "speed": 8,              # waterfall rows per second
    "source": "auto",        # auto / rtl / demo
    "panels": True,          # push frames to the panels (else page + OLED only)
    "dark": False,           # with panels off: no face either while listening, the panels go dark and silent
    "rest_leds": True,       # the ear lights hold still while listening (radio_quiet.py)
    "soft": 0,               # 0..3: softer panel signals while the radio runs, less noise in the antenna
    "clocks": {},            # {"101100000": 19}: the panel clock the noise test found quietest for a station
    "lat": None, "lon": None, "loc_src": None, "loc_t": 0, "loc_acc": None, "radar_km": 50,
    "radar_turn": True,      # planes radar turns with the head (MPU6050 heading from the ESP)
    "radar_info": True,      # radar on the left panel, details of the nearest planes on the right
                             # (head firmware pp-20261213a and later; older firmware shows the radar on both)
    "pager_panel": False,    # show the last pager message on the right panel (off: they can be private)
    "wifi_loc": False,       # find the position from the Wi-Fi networks around (wifi_location.py)
    "google_key": "",        # optional, for that; never sent back to the page
    "north": 0.0,            # degrees added to the ESP heading so 0 = north (set with "I'm facing north"), gyro only
    "mag_trim": 0.0,         # degrees added to the compass heading (MPU9250): magnetic declination + mounting,
                             # also set with "I'm facing north" while the compass is calibrated
}

COMPASS_STATES = ("ok", "bad")   # imu "cmp" values where the ESP heading is from magnetic north


# ───────────────────────── colour and drawing ─────────────────────────

def _ramp(stops, n=256):
    pos = np.array([s[0] for s in stops], dtype=np.float32)
    rgb = np.array([s[1] for s in stops], dtype=np.float32)
    x = np.linspace(0, 1, n, dtype=np.float32)
    lut = np.stack([np.interp(x, pos, rgb[:, c]) for c in range(3)], axis=1)
    return lut.clip(0, 255).astype(np.uint8)


# LED panels have few usable dim levels, so every theme keeps the noise floor black and climbs fast.
THEMES = {
    "turbo": _ramp([(0, (0, 0, 0)), (0.12, (0, 0, 30)), (0.3, (10, 30, 170)), (0.48, (0, 160, 200)),
                    (0.64, (30, 220, 60)), (0.8, (250, 210, 0)), (0.92, (255, 70, 0)), (1, (255, 230, 220))]),
    "fire": _ramp([(0, (0, 0, 0)), (0.15, (25, 0, 0)), (0.4, (170, 20, 0)), (0.65, (255, 120, 0)),
                   (0.85, (255, 220, 40)), (1, (255, 255, 230))]),
    "ice": _ramp([(0, (0, 0, 0)), (0.15, (0, 5, 30)), (0.45, (0, 60, 200)), (0.7, (0, 200, 255)),
                  (1, (230, 255, 255))]),
}


def theme_lut(name, hue=190):
    if name in THEMES:
        return THEMES[name]
    # mono: one colour (the face colour, by default cyan) from black to bright
    h = (hue % 360) / 60.0
    c = np.array([[1, h % 1, 0], [1 - h % 1, 1, 0], [0, 1, h % 1], [0, 1 - h % 1, 1], [h % 1, 0, 1], [1, 0, 1 - h % 1]][int(h) % 6])
    return _ramp([(0, (0, 0, 0)), (0.15, tuple(c * 20)), (0.8, tuple(c * 255)), (1, tuple(c * 128 + 127))])


# 3x5 digits and a few letters for the radar and labels
FONT = {
    "0": "111101101101111", "1": "010110010010111", "2": "111001111100111", "3": "111001111001111",
    "4": "101101111001001", "5": "111100111001111", "6": "111100111101111", "7": "111001010010010",
    "8": "111101111101111", "9": "111101111001111", ".": "000000000000010", " ": "000000000000000",
    "k": "100101110101101", "m": "000111111101101", "M": "101111111101101", "H": "101101111101101",
    "z": "000111011110111", "F": "111100110100100", "A": "010101111101101", "N": "110101101101101",
    "-": "000000111000000",
}


# Capital letters and a few signs for plane callsigns (3x5, row by row). Existing glyphs win.
for _ch, _rows in {
        "A": "010101111101101", "B": "110101110101110", "C": "011100100100011", "D": "110101101101110",
        "E": "111100110100111", "F": "111100110100100", "G": "011100101101011", "H": "101101111101101",
        "I": "111010010010111", "J": "001001001101010", "K": "101101110101101", "L": "100100100100111",
        "M": "101111111101101", "N": "110101101101101", "O": "010101101101010", "P": "110101110100100",
        "Q": "010101101110011", "R": "110101110101101", "S": "011100010001110", "T": "111010010010010",
        "U": "101101101101111", "V": "101101101101010", "W": "101101111111101", "X": "101101010101101",
        "Y": "101101010010010", "Z": "111001010100111", "/": "001001010100100", "+": "000010111010000",
        ":": "000010000010000", "^": "010111010010010", "~": "010010010111010"}.items():
    FONT.setdefault(_ch, _rows)


def draw_text(img, x, y, text, color):
    for ch in text:
        glyph = FONT.get(ch)
        if glyph:
            for i, bit in enumerate(glyph):
                if bit == "1":
                    px, py = x + i % 3, y + i // 3
                    if 0 <= px < W and 0 <= py < H:
                        img[py, px] = color
        x += 4
    return x


def draw_text_big(img, x, y, text, color, scale=2):
    """The same 3x5 font, each dot drawn scale x scale."""
    for ch in text:
        glyph = FONT.get(ch)
        if glyph:
            for i, bit in enumerate(glyph):
                if bit == "1":
                    px, py = x + (i % 3) * scale, y + (i // 3) * scale
                    img[max(0, py):max(0, min(H, py + scale)), max(0, px):max(0, min(W, px + scale))] = color
        x += 4 * scale
    return x


def text_width(text):
    return len(text) * 4 - 1


# ───────────────────────── signal processing ─────────────────────────

def lowpass_taps(cutoff, rate, n=63):
    """Windowed-sinc low-pass FIR (no scipy on the Pi needed)."""
    m = np.arange(n) - (n - 1) / 2
    h = np.sinc(2 * cutoff / rate * m) * np.hamming(n)
    return (h / h.sum()).astype(np.float32)


class Demod:
    """WFM / NFM / AM at 250 kS/s down to 25 kHz audio, keeping filter state between blocks."""

    def __init__(self, mode):
        self.mode = mode
        self.prev = np.complex64(0)
        self.dec1 = 5                                  # 250k -> 50k
        self.dec2 = 2                                  # 50k  -> 25k
        bw = {"nfm": 8_000, "am": 5_000, "usb": 5_000, "lsb": 5_000, "cw": 5_000}.get(mode, 8_000)
        self.fm = FmMultiplex() if mode == "wfm" else None
        self.mpx = None                        # everything the FM station sends, at 250 kHz, for RDS
        # wfm: the sound part of the demodulated station; else: the channel, before demodulation
        self.taps_rf = lowpass_taps(15_000 if mode == "wfm" else bw, RATE_AUDIO, 127)
        self.taps_af = lowpass_taps(11_000 if mode in ("wfm", "pager") else 4_000, 50_000, 63)
        self.ssb = None
        if mode in ("usb", "lsb", "cw"):       # one side only: a low-pass moved up (or down) in frequency
            mid, half = {"usb": (1500, 1250), "lsb": (-1500, 1250), "cw": (CW_TONE, 250)}[mode]
            m = np.arange(255) - 127
            self.ssb = (lowpass_taps(half, 50_000, 255) * np.exp(2j * np.pi * mid / 50_000 * m)).astype(np.complex64)
            self.tail_ssb = np.zeros(254, np.complex64)
        self.sound = np.zeros(0, np.float32)   # the last block of sound as numbers, for the weather alerts
        self.data = np.zeros(0, np.float32)    # and unfiltered at 25 kHz ("pager")
        self.tail_rf = np.zeros(len(self.taps_rf) - 1, np.float32 if mode == "wfm" else np.complex64)
        self.tail_af = np.zeros(len(self.taps_af) - 1, np.float32)
        k = math.exp(-1 / (50_000 * 75e-6))                # 75 us de-emphasis (Americas)
        self.taps_de = ((1 - k) * k ** np.arange(48)).astype(np.float32)
        self.tail_de = np.zeros(47, np.float32)
        self.agc = 0.1
        self.dc = 0.0

    @staticmethod
    def _fir(x, taps, tail, step):
        buf = np.concatenate([tail, x])
        n = len(taps)
        if step > 1 and buf.dtype == np.float32:        # work out only the samples that are kept
            y = as_strided(buf, ((len(buf) - n) // step + 1, n), (4 * step, 4), writeable=False).dot(np.ascontiguousarray(taps[::-1]))
        else:
            y = np.convolve(buf, taps, mode="valid")[::step]
        return y, buf[-(n - 1):]

    def process(self, iq):
        if self.fm:
            # A station is about 200 kHz wide: demodulate first, then make it narrower. The other way
            # round it folds over itself and sounds jumbled.
            self.mpx = self.fm.process(iq).astype(np.float32)
            a, self.tail_rf = self._fir(self.mpx, self.taps_rf, self.tail_rf, self.dec1)
            a, self.tail_de = self._fir(a, self.taps_de, self.tail_de, 1)
            a = a * 0.45                                   # full deviation just under full volume
            y, self.tail_af = self._fir(a, self.taps_af, self.tail_af, self.dec2)
            self.sound = y
            return (np.clip(y, -1, 1) * 30000).astype("<i2").tobytes()
        x, self.tail_rf = self._fir(iq.astype(np.complex64), self.taps_rf, self.tail_rf, self.dec1)
        if self.mode in ("nfm", "pager"):
            d = np.concatenate([[self.prev], x])
            self.prev = x[-1]
            a = np.angle(d[1:] * np.conj(d[:-1])).astype(np.float32)
            if self.mode == "pager":
                n = len(a) // 2
                self.data = (a[0:2 * n:2] + a[1:2 * n:2]).astype(np.float32)
                a = a * 1.2
            else:
                a = a * 3.0
        elif self.ssb is not None:
            z, self.tail_ssb = self._fir(x, self.ssb, self.tail_ssb, 1)
            a = z.real.astype(np.float32)
            peak = max(1e-4, float(np.abs(a).max()))
            self.agc = peak if peak > self.agc else 0.97 * self.agc + 0.03 * peak     # up at once, down slowly
            a = a / self.agc * 0.6
        else:                                   # AM: envelope, remove DC, AGC
            env = np.abs(x).astype(np.float32)
            self.dc = 0.95 * self.dc + 0.05 * float(env.mean())
            a = env - self.dc
            self.agc = 0.9 * self.agc + 0.1 * max(1e-4, float(np.abs(a).max()))
            a = a / self.agc * 0.5
        y, self.tail_af = self._fir(a, self.taps_af, self.tail_af, self.dec2)
        self.sound = y
        return (np.clip(y, -1, 1) * 30000).astype("<i2").tobytes()


class FmMultiplex:
    """Everything an FM station sends (sound, pilot, RDS), at 250 kHz.

    Three things against noise beside the antenna: a station is equally strong all the time, so whatever sticks out
    is cut off; only what belongs to the station gets to the demodulator; and a jump no station can make (the
    loudest is 1.9 rad from one sample to the next) is held back. In simulations (music with hiss, pulses, panel
    or LED strip noise) the sound was 1 to 4 dB cleaner where crackle starts and never worse."""

    CUT, TAPS, LIMIT, PEAK = 95_000, 41, 2.1, 1.2

    def __init__(self):
        self.h = lowpass_taps(self.CUT, RATE_AUDIO, self.TAPS)
        self.tail = np.zeros(self.TAPS - 1, np.complex64)
        self.prev = np.complex64(1)

    def process(self, iq):
        a = np.abs(iq)
        top = self.PEAK * float(a.mean())
        buf = np.concatenate([self.tail, iq * np.minimum(1, top / np.maximum(a, 1e-9))]).astype(np.complex64)
        self.tail = buf[-(self.TAPS - 1):]
        v, m, c = buf.view(np.float32).reshape(-1, 2), len(iq), self.TAPS // 2
        y = self.h[c] * v[c:c + m]
        for k in range(c):                      # both halves of the filter are the same: add first, multiply once
            y += self.h[k] * (v[k:k + m] + v[self.TAPS - 1 - k:self.TAPS - 1 - k + m])
        d = np.concatenate([[self.prev], y.view(np.complex64).ravel()])
        self.prev = d[-1]
        return np.clip(np.angle(d[1:] * np.conj(d[:-1])), -self.LIMIT, self.LIMIT)


class Spectrum:
    """FFT -> dB, averaged, with an automatic noise floor."""

    def __init__(self, n=1024):
        self.n = n
        self.win = np.hanning(n).astype(np.float32)
        self.avg = None
        self.floor = None

    def push(self, iq):
        n = self.n
        blocks = min(len(iq) // n, 16)          # 16 FFTs per block is plenty and keeps a Pi Zero cool
        if blocks == 0:
            return self.avg
        x = iq[: blocks * n].reshape(blocks, n) * self.win
        p = np.abs(np.fft.fftshift(np.fft.fft(x, axis=1), axes=1)) ** 2
        db = 10 * np.log10(p.mean(axis=0) + 1e-12)
        db[n // 2] = (db[n // 2 - 1] + db[n // 2 + 1]) / 2      # hide the DC spike
        self.avg = db if self.avg is None else 0.5 * self.avg + 0.5 * db
        f = float(np.percentile(self.avg, 25))
        self.floor = f if self.floor is None else 0.95 * self.floor + 0.05 * f
        return self.avg


def bins(db, count, zoom=1):
    """Reduce an FFT row to `count` columns by taking the max of each group (keeps narrow signals)."""
    n = len(db)
    if zoom > 1:
        span = n // zoom
        db = db[(n - span) // 2:(n + span) // 2]
    groups = np.array_split(db, count)
    return np.array([g.max() for g in groups], dtype=np.float32)


# ───────────────────────── sources ─────────────────────────

def usb_speed():
    """Bus speed in Mbit/s of the first RTL2832U dongle, or None if there is none."""
    for dev in glob.glob("/sys/bus/usb/devices/*"):
        try:
            vid = open(os.path.join(dev, "idVendor")).read().strip()
            pid = open(os.path.join(dev, "idProduct")).read().strip()
        except OSError:
            continue
        if vid == "0bda" and pid in ("2832", "2838"):
            try:
                return float(open(os.path.join(dev, "speed")).read().strip())
            except (OSError, ValueError):
                return None
    return None


def dongle_product():
    """USB product string of the first RTL2832U dongle ("RTL-SDR Blog V4", "RTL2838UHIDIR", ...)."""
    for dev in glob.glob("/sys/bus/usb/devices/*"):
        try:
            vid = open(os.path.join(dev, "idVendor")).read().strip()
            pid = open(os.path.join(dev, "idProduct")).read().strip()
        except OSError:
            continue
        if vid == "0bda" and pid in ("2832", "2838"):
            try:
                return open(os.path.join(dev, "product")).read().strip()
            except OSError:
                return ""
    return None


class Reader:
    """Reads the source on its own thread into a short queue.

    USB has to be drained continuously; if the processing loop is busy (FFT, demodulation, drawing,
    sending a frame) while nobody reads, the dongle's buffers overflow and samples are lost, which is
    what made the audio stop and start. When processing falls behind anyway, the oldest block is
    dropped so the sound never lags further and further behind."""

    def __init__(self, src, block, depth=8):
        self.src = src
        self.block = block
        self.q = queue.Queue(maxsize=depth)
        self.stop_ev = threading.Event()
        self.err = None
        self.dropped = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while not self.stop_ev.is_set():
            try:
                iq = self.src.read(self.block)
            except Exception as e:      # dongle unplugged, USB error
                self.err = e
                return
            try:
                self.q.put_nowait(iq)
            except queue.Full:
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    pass
                self.dropped += 1
                try:
                    self.q.put_nowait(iq)
                except queue.Full:
                    pass

    def get(self, timeout=1.0):
        while True:
            if self.err:
                raise RuntimeError(f"dongle stopped: {self.err}")
            try:
                return self.q.get(timeout=timeout)
            except queue.Empty:
                if not self.thread.is_alive():
                    raise RuntimeError("dongle stopped answering")
                return None

    def flush(self):
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                return

    def close(self):
        self.stop_ev.set()
        self.thread.join(2)


class DemoSource:
    """Fake signals: a few stations, a drifting carrier, bursts. For trying the views without a dongle."""

    name = "demo"

    def __init__(self):
        self.rate = RATE_FULL_SPEED
        self.freq = 101_100_000
        self.t = 0
        self.rng = np.random.default_rng()

    def set_rate(self, r):
        self.rate = r

    def set_freq(self, f):
        self.freq = f

    gains = [0.0, 0.9, 1.4, 2.7, 3.7, 7.7, 8.7, 12.5, 14.4, 15.7, 16.6, 19.7, 20.7, 22.9, 25.4, 28.0, 29.7,
             32.8, 33.8, 36.4, 37.2, 38.6, 40.2, 42.1, 43.4, 43.9, 44.5, 48.0, 49.6]
    product = "demo"

    def set_gain(self, g):
        self.gain = None if g == "auto" else float(g)

    def configure(self, conf):
        pass

    def read(self, n):
        time.sleep(n / self.rate)
        t = (self.t + np.arange(n)) / self.rate
        self.t += n
        noise = (self.rng.standard_normal(n) + 1j * self.rng.standard_normal(n)) * 0.02
        sig = np.zeros(n, np.complex64)
        span = self.rate
        sec = self.t / self.rate
        # a strong FM station in the middle, two weaker ones, a drifting carrier and a pulsing burst
        for off, amp, tone in ((0, 0.5, 400), (0.3 * span, 0.12, 700), (-0.36 * span, 0.08, 250)):
            dev = 0.04 * span * np.sin(2 * np.pi * tone * t) * (1 + 0.5 * math.sin(sec))
            phase = 2 * np.pi * (off * t + np.cumsum(dev) / self.rate)
            sig += amp * np.exp(1j * phase)
        drift = 0.35 * span * math.sin(sec * 0.4)
        sig += 0.06 * np.exp(2j * np.pi * drift * t)
        if int(sec * 2) % 5 < 2:
            sig += 0.15 * np.exp(2j * np.pi * (-0.18 * span) * t)
        return (sig + noise).astype(np.complex64)

    def close(self):
        pass


class RtlSource:
    """An RTL-SDR dongle. Every call goes through one lock, so the reader thread and a retune (scanner,
    gain change) never talk to librtlsdr at the same time."""

    name = "rtl"
    HF_LIMIT = 24_000_000

    def __init__(self, log=print):
        from rtlsdr import RtlSdr   # pyrtlsdr, imported here so the demo works without it
        self.log = log
        self.lock = threading.Lock()
        self.dev = RtlSdr()
        self.rate = None
        self.freq = None
        self.product = dongle_product() or ""
        self.v4 = "V4" in self.product
        try:
            g = list(self.dev.valid_gains_db)
        except Exception:
            try:
                g = [x / 10 for x in self.dev.get_gains()]
            except Exception:
                g = []
        self.gains = sorted(set(round(float(x), 1) for x in g))
        self.applied = {}               # last values sent, so nothing is set twice (librtlsdr errors on some repeats)
        self.direct = 0
        self.hf_wanted = True
        self.dev.set_manual_gain_enabled(False)

    def _call(self, what, fn):
        try:
            with self.lock:
                fn()
            return True
        except Exception as e:          # an option this dongle or this pyrtlsdr doesn't have: carry on
            self.log(f"[sdr] {what} failed: {e}")
            return False

    def set_rate(self, r):
        if r != self.rate:
            with self.lock:
                self.dev.sample_rate = r
            self.rate = r

    def set_freq(self, f):
        direct = 2 if (f < self.HF_LIMIT and self.hf_wanted and not self.v4) else 0
        if direct != self.direct:
            if self._call("direct sampling", lambda: self.dev.set_direct_sampling(direct)):
                self.direct = direct
        with self.lock:
            self.dev.center_freq = f
        self.freq = f

    def set_gain(self, g):
        if self.applied.get("gain") == g:
            return
        if g == "auto":
            ok = self._call("auto gain", lambda: self.dev.set_manual_gain_enabled(False))
        else:
            want = float(g)
            if self.gains:
                want = min(self.gains, key=lambda x: abs(x - want))

            def manual():
                self.dev.set_manual_gain_enabled(True)
                self.dev.gain = want
            ok = self._call("gain", manual)
        if ok:
            self.applied["gain"] = g

    def configure(self, conf):
        """AGC, PPM, bias tee, HF: applied when they change."""
        self.hf_wanted = bool(conf.get("hf", True))
        agc = bool(conf.get("agc"))
        if self.applied.get("agc") != agc and self._call("digital AGC", lambda: self.dev.set_agc_mode(agc)):
            self.applied["agc"] = agc
        ppm = int(conf.get("ppm") or 0)
        if self.applied.get("ppm", 0) != ppm and self._call("PPM", lambda: setattr(self.dev, "freq_correction", ppm)):
            self.applied["ppm"] = ppm
        bias = bool(conf.get("bias_tee"))
        if self.applied.get("bias", False) != bias:
            if hasattr(self.dev, "set_bias_tee"):
                if self._call("bias tee", lambda: self.dev.set_bias_tee(bias)):
                    self.applied["bias"] = bias
            else:
                self.log("[sdr] bias tee needs a newer pyrtlsdr (pip install -U pyrtlsdr)")
                self.applied["bias"] = bias

    def read(self, n):
        with self.lock:
            data = self.dev.read_samples(n)
        return np.asarray(data, dtype=np.complex64)

    def close(self):
        try:
            if self.applied.get("bias"):
                self.dev.set_bias_tee(False)    # don't leave the antenna socket powered
        except Exception:
            pass
        try:
            self.dev.close()
        except Exception:
            pass


# ───────────────────────── ADS-B ─────────────────────────

class Adsb:
    """Runs readsb / dump1090 and reads its aircraft.json."""

    BINARIES = ("readsb", "dump1090-fa", "dump1090-mutability", "dump1090")

    def __init__(self, log):
        self.log = log
        self.proc = None
        self.dir = tempfile.mkdtemp(prefix="pp-adsb-")
        self.planes = []

    @classmethod
    def binary(cls):
        for b in cls.BINARIES:
            p = shutil.which(b)
            if p:
                return p
        return None

    def start(self, gain):
        exe = self.binary()
        if not exe:
            return "install readsb or dump1090 for ADS-B"
        cmd = [exe, "--write-json", self.dir, "--quiet"]
        if os.path.basename(exe) == "readsb":
            cmd += ["--device-type", "rtlsdr"]
        if gain != "auto":
            cmd += ["--gain", str(gain)]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.log(f"[sdr] started {' '.join(cmd)}")
        return None

    def poll(self):
        try:
            with open(os.path.join(self.dir, "aircraft.json")) as f:
                data = json.load(f)
            self.planes = [a for a in data.get("aircraft", []) if a.get("seen", 99) < 60]
        except (OSError, ValueError):
            pass
        if self.proc and self.proc.poll() is not None:
            return "ADS-B decoder stopped"
        return None

    def stop(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None
        self.planes = []


# ───────────────────────── service ─────────────────────────

LIVE_KEYS = {"lat", "lon", "loc_src", "loc_t", "loc_acc", "bookmarks", "squelch", "radar_km",
             "radar_turn", "north", "mag_trim", "radar_info", "pager_panel", "wifi_loc", "google_key",
             "panels", "dark", "rest_leds", "soft", "clocks"}


class SdrService:
    def __init__(self, bridge=None, conf_path=CONF_PATH, wifi_scan=None):
        self.bridge = bridge
        self.messages = deque(maxlen=200)        # pager texts and weather alerts; only in memory
        self.rds = None                          # {"ps": station name, "rt": text}
        self.alert = None                        # (until, text): a weather alert, shown on the right panel
        self.conf_path = conf_path
        self.conf = dict(DEFAULTS)
        self._load()
        self.running = False
        self.error = None
        self.source = None
        self.rate = RATE_FULL_SPEED
        self.speed = None
        self.spec = Spectrum()
        self.water = np.zeros((H, W), np.float32)    # normalised 0..1 rows, newest at top
        self.peaks = np.zeros(W, np.float32)
        self.level_db = -99.0
        self.frame = np.zeros((H, W, 3), np.uint8)
        self.adsb = None
        self.audio_clients = []
        self.lock = threading.Lock()
        self.run_lock = threading.Lock()         # start/stop one at a time, even if tapped twice
        self.changed = threading.Event()
        self.thread = None
        self.last_oled = 0.0
        self.last_page = 0.0
        self.planes_n = 0
        self.floor_db = None
        self.squelched = False
        self.scan = None                         # {"freqs": [...], "names": [...], "i": .., "hold": .., "settle": ..}
        self.last_row = 0.0
        self.dropped = 0
        self.gains = list(DemoSource.gains)     # the last dongle's gain steps, kept for the page while stopped
        self.dongle = None
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.quiet = Quiet(bridge)
        self.test = None                         # NoiseTest: the running or the last one
        self.wifi = WifiLocation(self, wifi_scan) if wifi_scan else None
        if self.wifi:
            self.wifi.kick()

    # ── settings ──
    def _load(self):
        # Older versions kept this in /etc, which the bridge (not root) could never write: read it once.
        for path in (self.conf_path, CONF_PATH):
            try:
                with open(path) as f:
                    self.conf.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
                return
            except (OSError, ValueError):
                continue

    def _save(self):
        try:
            with open(self.conf_path, "w", opener=lambda p, fl: os.open(p, fl, 0o600)) as f:
                json.dump(self.conf, f)
            os.chmod(self.conf_path, 0o600)          # position and key: nobody else's business
        except OSError:
            pass

    def log(self, line):
        if self.bridge:
            self.bridge.add_log(line)
        else:
            print(line, flush=True)

    def state(self):
        conf = {k: v for k, v in self.conf.items() if k != "google_key"}
        return {"running": self.running, "error": self.error, "conf": conf, "rate": self.rate,
                "google_key": bool(self.conf.get("google_key")), "wifi": self.wifi.info() if self.wifi else None,
                "rds": self.rds if self.running else None, "messages": len(self.messages), "modes": MODES,
                "usb": self.speed, "source": self.source.name if self.source else None,
                "level": round(self.level_db, 1), "planes": self.planes_n,
                "presets": [{"name": n, "freq": f, "audio": a} for n, f, a in PRESETS],
                "heading": self.heading(),
                "compass": self.compass_info(),
                "adsb_ok": Adsb.binary() is not None,
                "gains": self.gains,
                "dongle": self.dongle,
                "hf_direct": bool(getattr(self.source, "direct", 0)),
                "squelched": self.squelched,
                "dropped": self.dropped,
                "quiet": {"ok": self.quiet.ok(), "clock": self._clock(), "test": self.test.info if self.test else None},
                "scan": None if not self.scan else {"freq": self.scan["freqs"][self.scan["i"]],
                                                    "name": self.scan["names"][self.scan["i"]],
                                                    "mode": self.scan["modes"][self.scan["i"]],
                                                    "holding": time.monotonic() < self.scan["hold"],
                                                    "count": len(self.scan["freqs"])}}

    def _imu(self):
        b = self.bridge
        imu = getattr(b, "imu", None) if b else None
        if not imu or time.time() - getattr(b, "imu_at", 0) > 3 or imu.get("hdg") is None:
            return None
        return imu

    def heading(self):
        """True heading in degrees (0 = north, clockwise) from the ESP's IMU, or None.
        With a calibrated compass (MPU9250) the ESP's heading is already from magnetic north, and
        "mag_trim" adds the declination/mounting; otherwise it is gyro-only and "north" is added."""
        imu = self._imu()
        if not imu:
            return None
        key = "mag_trim" if imu.get("cmp") in COMPASS_STATES else "north"
        return (float(imu["hdg"]) + float(self.conf.get(key) or 0)) % 360

    def compass_info(self):
        imu = self._imu()
        b = self.bridge
        cal = getattr(b, "magcal", None) if b else None
        return {"state": imu.get("cmp", "none") if imu else None,
                "field": imu.get("fld") if imu else None,
                "cal": cal}

    def update(self, changes):
        allowed = {k: v for k, v in changes.items() if k in DEFAULTS}
        if "freq" in allowed:
            allowed["freq"] = int(min(1_766_000_000, max(500_000, int(allowed["freq"]))))
            self.scan = None                 # tuning by hand ends a scan
        if "gain" in allowed and allowed["gain"] != "auto":
            try:
                allowed["gain"] = round(min(50.0, max(0.0, float(allowed["gain"]))), 1)
            except (TypeError, ValueError):
                allowed["gain"] = "auto"
        if "ppm" in allowed:
            allowed["ppm"] = int(min(200, max(-200, int(allowed["ppm"] or 0))))
        if "squelch" in allowed:
            allowed["squelch"] = int(min(60, max(0, int(allowed["squelch"] or 0))))
        for k in ("agc", "bias_tee", "hf", "panels", "radar_turn", "radar_info", "pager_panel", "wifi_loc", "dark", "rest_leds"):
            if k in allowed:
                allowed[k] = bool(allowed[k])
        allowed.pop("clocks", None)              # only the noise test sets these
        for k, choices in (("audio", MODES + ("adsb", "off")), ("view", ("waterfall", "spectrum", "both", "radar")),
                           ("theme", ("turbo", "fire", "ice", "mono")), ("source", ("auto", "rtl", "demo"))):
            if k in allowed and allowed[k] not in choices:
                del allowed[k]
        for k, lo, hi in (("range", 10, 90), ("speed", 1, 30), ("soft", 0, 3), ("radar_km", 1, 500), ("north", -360, 360), ("mag_trim", -360, 360)):
            if k in allowed:
                try:
                    allowed[k] = type(DEFAULTS[k])(min(hi, max(lo, float(allowed[k]))))
                except (TypeError, ValueError):
                    del allowed[k]
        if "google_key" in allowed:
            key = str(allowed["google_key"] or "").strip()
            allowed["google_key"] = key if all(ch.isalnum() or ch in "-_" for ch in key) and len(key) <= 100 else ""
        if "bookmarks" in allowed:
            marks = []
            for b in allowed["bookmarks"] if isinstance(allowed["bookmarks"], list) else []:
                try:
                    marks.append({"name": str(b.get("name") or "")[:24] or f"{int(b['freq']) / 1e6:.3f}",
                                  "freq": int(min(1_766_000_000, max(500_000, int(b["freq"])))),
                                  "audio": b.get("audio") if b.get("audio") in MODES else "nfm"})
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
            allowed["bookmarks"] = marks[:40]
        if "zoom" in allowed:
            allowed["zoom"] = 4 if int(allowed["zoom"]) >= 4 else (2 if int(allowed["zoom"]) >= 2 else 1)
        if "lat" in allowed or "lon" in allowed:
            # Radar centre. From the phone app ("iphone"), typed in ("typed"), or None to guess from the planes.
            try:
                lat, lon = allowed.get("lat"), allowed.get("lon")
                if lat is None or lon is None:
                    allowed.update(lat=None, lon=None, loc_src=None, loc_acc=None)
                else:
                    lat, lon = float(lat), float(lon)
                    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                        raise ValueError
                    allowed.update(lat=round(lat, 5), lon=round(lon, 5),
                                   loc_src=str(allowed.get("loc_src") or "typed")[:12],
                                   loc_acc=int(allowed["loc_acc"]) if isinstance(allowed.get("loc_acc"), (int, float)) else None)
                allowed["loc_t"] = int(time.time())
            except (TypeError, ValueError):
                for k in ("lat", "lon", "loc_src", "loc_t", "loc_acc"):
                    allowed.pop(k, None)
        else:
            for k in ("loc_src", "loc_t", "loc_acc"):
                allowed.pop(k, None)
        with self.lock:
            self.conf.update(allowed)
        self._save()
        # Settings read live (position, bookmarks, squelch...) don't restart the radio: restarting
        # would drop the sound and restart the plane decoder every time the phone sends a position.
        if set(allowed) - LIVE_KEYS:
            self.changed.set()
        if self.wifi and ({"wifi_loc", "google_key"} & set(allowed) or ("lat" in allowed and allowed["lat"] is None)):
            self.wifi.kick(now=True)
        return self.state()

    # ── scanner ──
    def start_scan(self, which="bookmarks"):
        if which == "bookmarks" and self.conf.get("bookmarks"):
            items = [(b["name"], b["freq"], b.get("audio") or self.conf["audio"]) for b in self.conf["bookmarks"]]
        else:
            items = [(n, f, a) for n, f, a in PRESETS if a not in ("adsb", "pager") and f > 24_000_000]
        if not items:
            return
        modes = [a if a in MODES else "nfm" for _, _, a in items]
        self.scan = {"freqs": [f for _, f, _ in items], "names": [n for n, _, _ in items], "modes": modes,
                     "i": 0, "hold": 0.0, "settle": 0.0, "moved": True}
        if self.conf.get("view") == "radar":
            self.conf["view"] = "both"
        if self.conf.get("audio") not in MODES:
            self.conf["audio"] = modes[0]              # off the planes decoder, back to sound
        self.changed.set()
        self.start()

    def stop_scan(self):
        if self.scan:
            f, mode = self.scan["freqs"][self.scan["i"]], self.scan["modes"][self.scan["i"]]
            self.scan = None
            self.update({"freq": f, "audio": mode})

    # ── quieter head ──
    def _clock(self):
        return int((self.conf.get("clocks") or {}).get(str(self.conf["freq"]), NORMAL["c"]))

    def _quiet_wish(self, listening):
        """How the head's wires should behave right now. Nothing special without a real receiver."""
        c, want = self.conf, dict(NORMAL)
        if self.source is None or self.source.name != "rtl":
            return want
        want["d"] = 3 - int(c.get("soft") or 0)
        want["c"] = NORMAL["c"] if self.scan else self._clock()
        if listening:
            want["l"] = int(bool(c.get("rest_leds")))
            # dark only instead of the face: a game or a clip somebody started stays visible
            if c.get("dark") and not c.get("panels") and not getattr(self.bridge, "panels_taken", bool)():
                want["p"] = "stop"
        return want

    def start_test(self):
        if self.test and self.test.running:
            return
        c = self.conf
        self.scan = None
        self.test = NoiseTest(self.quiet, c["freq"], c["audio"], c["gain"], self.gains, bool(c.get("panels")),
                              lambda info: self.bridge and self.bridge.publish("sdrquiet", info))
        if c["audio"] not in MODES or c["view"] == "radar":
            self.test.fail("Tune to a station first: the plane radar can't be measured.")
            return
        self.changed.set()
        self.start()

    def _end_test(self):
        """Keeps the quietest clock for this station, then the radio carries on as before."""
        t = self.test
        if t.info["state"] == "done":
            clocks = dict(self.conf.get("clocks") or {})
            clocks.pop(str(t.freq), None)
            if t.clock != NORMAL["c"]:
                clocks[str(t.freq)] = t.clock
            with self.lock:
                self.conf["clocks"] = dict(list(clocks.items())[-40:])
            self._save()
        self.changed.set()                       # the gain goes back to what it was

    def reset_quiet(self):
        with self.lock:
            self.conf.update(clocks={}, soft=0, dark=False)
        self._save()
        if self.test and not self.test.running:
            self.test = None

    # ── start / stop ──
    def start(self):
        with self.run_lock:
            if self.running:
                return
            old = getattr(self, "thread", None)
            if old and old.is_alive() and old is not threading.current_thread():
                old.join(timeout=3)                  # a quick stop+start: never two radio loops at once
            self.running = True
            self.error = None
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def stop(self):
        with self.run_lock:
            self.running = False
            self.changed.set()
            if self.thread:
                self.thread.join(5)
            self.thread = None

    def _open_source(self):
        want = self.conf.get("source", "auto")
        if want in ("auto", "rtl"):
            try:
                src = RtlSource(self.log)
                self.speed = usb_speed()
                return src
            except Exception as e:  # no dongle, no driver, busy...
                if want == "rtl":
                    raise RuntimeError(f"RTL-SDR not found ({e})")
                self.log(f"[sdr] no dongle ({e}), using demo signals")
        self.speed = None
        return DemoSource()

    def _run(self):
        try:
            self.source = self._open_source()
            if getattr(self.source, "gains", None):
                self.gains = list(self.source.gains)
            self.dongle = getattr(self.source, "product", None)
            self.log(f"[sdr] source {self.source.name} ({self.dongle or '?'}), USB {self.speed or '?'} Mbit/s, "
                     f"{len(self.gains)} gain steps")
            while self.running:
                self.changed.clear()
                if self.conf["audio"] == "adsb" or self.conf["view"] == "radar":
                    self._run_adsb()
                else:
                    self._run_spectrum()
        except Exception as e:
            self.error = str(e)
            self.log(f"[sdr] stopped: {e}")
        finally:
            if self.source:
                self.source.close()
            self.source = None
            if self.adsb:
                self.adsb.stop()
                self.adsb = None
            self.running = False
            if self.test:
                self.test.fail(f"The radio stopped: {self.error}" if self.error else "The radio was stopped.")
            self.quiet.set(NORMAL)
            self._send_oled(off=True)

    def _run_spectrum(self):
        src = self.source
        c = self.conf
        mode = self.scan["modes"][self.scan["i"]] if self.scan else c["audio"]
        listening = c["audio"] in MODES and bool(self.audio_clients)
        weather = mode == "nfm" and not self.scan and WEATHER[0] <= c["freq"] <= WEATHER[1]
        audio = listening or weather or (mode == "pager" and not self.scan)     # those two are read without a listener too
        hs = self.speed is not None and self.speed >= 480
        test = self.test if self.test and self.test.running else None
        if test:
            if src.name != "rtl":
                test.fail("There is no RTL-SDR, so there is nothing to measure.")
                test = None
            elif (test.freq, test.mode) != (c["freq"], mode) or self.scan:
                test.fail("The radio was retuned during the test.")
                test = None
            else:
                test.reset()                         # somebody pressed Listen meanwhile: from the start
        self.rate = RATE_AUDIO if (audio or not hs or self.scan or test) else RATE_HIGH_SPEED
        if not hs and src.name == "rtl":
            self.rate = RATE_FULL_SPEED
        src.set_rate(self.rate)
        src.configure(c)
        self._tune(src, self.scan["freqs"][self.scan["i"]] if self.scan else c["freq"], mode)
        src.set_gain(c["gain"])
        demod = Demod(mode) if audio else None
        pagers = PagerDecoder(AUDIO_OUT) if mode == "pager" and not self.scan else None
        same = SameDecoder(AUDIO_OUT) if weather else None
        rds = (FmMultiplex(), RdsDecoder(self.rate)) if mode == "wfm" and not self.scan and self.rate == RATE_AUDIO else None
        self.rds = None
        block = self.rate // 20                     # 50 ms of samples
        lut = theme_lut(c["theme"])
        row_every = 1.0 / max(1, min(30, int(c["speed"])))
        next_row = time.monotonic()
        silence = b"\0" * (2 * (block // 10 + 16))
        reader = Reader(src, block)
        try:
            while self.running and not self.changed.is_set():
                iq = reader.get()
                if iq is None:
                    continue
                self.dropped = reader.dropped
                now = time.monotonic()
                if not test:
                    self.quiet.set(self._quiet_wish(demod is not None))
                elif not test.block(iq, src, reader):
                    self._end_test()
                    test = None
                db = self.spec.push(iq)
                if db is None:
                    continue
                floor = self.spec.floor
                centre = db[len(db) // 2 - 8: len(db) // 2 + 8]
                self.level_db = float(centre.max() - floor)
                self.floor_db = float(floor)
                sq = float(c.get("squelch") or 0)
                self.squelched = bool(sq) and self.level_db < sq
                if demod is not None:
                    pcm = demod.process(iq)
                    self._push_audio(silence[:len(pcm)] if (self.squelched or (self.scan and now < self.scan["settle"])) else pcm)
                    if pagers:
                        for m in pagers.feed(demod.data):
                            self._message(m)
                    if same:
                        for m in same.feed(demod.sound):
                            self._message(m)
                    if listening and not self.audio_clients:
                        self.changed.set()           # nobody listening: back to the wide view
                if rds and self.level_db > 12 and reader.q.qsize() < 3:       # only with time to spare
                    if rds[1].feed(demod.mpx if demod is not None else rds[0].process(iq)):
                        self.rds = {"ps": rds[1].ps, "rt": rds[1].rt_text}
                        if self.bridge:
                            self.bridge.publish("sdrrds", self.rds)
                if self.scan and self._scan_step(src, reader, now, sq):
                    if demod is not None and demod.mode != self.scan["modes"][self.scan["i"]]:
                        demod = Demod(self.scan["modes"][self.scan["i"]])    # each channel in its own sound mode
                    continue
                top = floor + max(10, float(c["range"]))
                cols = bins(db, W, int(c["zoom"]))
                floor += 3                              # keep the noise itself black
                norm = np.clip((cols - floor) / (top - floor), 0, 1)
                if now >= next_row:
                    next_row = max(now, next_row + row_every)
                    self.water = np.roll(self.water, 1, axis=0)
                    self.water[0] = norm
                self.peaks = np.maximum(self.peaks - 0.02, norm)
                self.frame = self._render(norm, lut)
                self.info_frame = self._right_panel() if c.get("radar_info", True) else None
                self._output(cols, norm, floor)
                self.info_frame = None
                self._page_row(db, floor - 3, top)
        finally:
            reader.close()

    def _tune(self, src, freq, mode):
        src.set_freq(freq - CW_TONE if mode == "cw" else freq)

    def _message(self, m):
        """A pager text or weather alert: into the list, out to the pages."""
        self.messages.appendleft(m)
        if m["proto"] == "ALERT":
            self.alert = (time.time() + (20 if m.get("test") else 120), m["text"])
        if self.bridge:
            self.bridge.publish("pager", m)

    def _right_panel(self):
        now = time.time()
        if self.alert and now < self.alert[0]:
            blink = (255, 60, 40) if int(now * 2) % 2 else (255, 190, 0)
            return self._render_text("WEATHER ALERT", self.alert[1], blink)
        if self.conf.get("audio") == "pager" and self.conf.get("pager_panel") and self.messages:
            m = self.messages[0]
            return self._render_text(f"{m['proto']} {m['addr']}", m["text"] or "(BEEP)", (200, 150, 255))
        return self._render_tuner()

    @staticmethod
    def _render_text(title, text, color):
        """A heading and up to four lines; longer texts turn the page every 3 s."""
        img = np.zeros((H, W, 3), np.uint8)
        draw_text(img, 0, 0, title.upper()[:16], color)
        lines, line = [], ""
        for word in "".join(ch if ch in FONT else " " for ch in text.upper()).split():
            while len(word) > 16:
                if line:
                    lines.append(line)
                    line = ""
                lines.append(word[:16])
                word = word[16:]
            if line and len(line) + 1 + len(word) > 16:
                lines.append(line)
                line = word
            else:
                line = f"{line} {word}".strip()
        lines.append(line)
        pages = -(-len(lines) // 4)
        first = int(time.time() / 3) % pages * 4
        for k, l in enumerate(lines[first:first + 4]):
            draw_text(img, 0, 7 + 6 * k, l, (230, 230, 230))
        return img

    def _scan_step(self, src, reader, now, sq):
        """One block of scanning. Returns True while settling after a hop (the block is skipped)."""
        sc = self.scan
        if now < sc["settle"]:
            return True
        thr = sq or 12.0
        skip = sc.pop("skip", False)                  # "skip" from the page: hop now, even on a signal
        if self.level_db >= thr and not skip:
            sc["hold"] = now + 2.5                    # signal: stay, and for 2.5 s after it goes quiet
        elif skip or now >= sc["hold"]:
            sc["i"] = (sc["i"] + 1) % len(sc["freqs"])
            self._tune(src, sc["freqs"][sc["i"]], sc["modes"][sc["i"]])
            reader.flush()
            self.spec.avg = None
            sc["settle"] = now + 0.12
            return True
        return False

    def _page_row(self, db, floor, top):
        """A wide spectrum row (256 columns, 0..255) for the page's own waterfall, ~12 a second."""
        now = time.monotonic()
        if not self.bridge or now - self.last_row < 0.08:
            return
        self.last_row = now
        row = bins(db, 256, int(self.conf["zoom"]))
        v = np.clip((row - floor) / max(10.0, top - floor), 0, 1)
        f = self.scan["freqs"][self.scan["i"]] if self.scan else self.conf["freq"]
        self.bridge.publish("sdrrow", {"r": base64.b64encode((v * 255).astype(np.uint8).tobytes()).decode(),
                                       "f": f, "span": self.rate // int(self.conf["zoom"]),
                                       "lv": round(self.level_db, 1), "sq": self.squelched})

    def _run_adsb(self):
        c = self.conf
        self.quiet.set(NORMAL)                       # planes are far above anything the head makes
        if self.test:
            self.test.fail("The plane radar was started during the test.")
        hs = self.speed is not None and self.speed >= 480
        if self.source.name == "rtl" and not hs:
            raise RuntimeError("ADS-B needs the dongle on a 480 Mbit/s USB bus (this one is 12)")
        if self.source.name == "rtl":
            self.source.close()                    # the decoder opens the dongle itself
            self.source = DemoSource()
            self.source.name = "adsb"
            self.adsb = Adsb(self.log)
            err = self.adsb.start(c["gain"])
            if err:
                raise RuntimeError(err)
        while self.running and not self.changed.is_set():
            if self.adsb:
                err = self.adsb.poll()
                if err:
                    raise RuntimeError(err)
                planes = self.adsb.planes
            else:
                planes = self._demo_planes()
            self.planes_n = len(planes)
            self.info_frame = self._render_info(planes) if self.conf.get("radar_info", True) else None
            self.frame = self._render_radar(planes)
            self._output(None, None, None, planes=planes)
            self.info_frame = None
            time.sleep(0.1)
        if self.adsb:
            self.adsb.stop()
            self.adsb = None
            self.source = self._open_source()

    def _demo_planes(self):
        t = time.time()
        lat0, lon0 = self.conf.get("lat") or 40.0, self.conf.get("lon") or -75.0
        out = []
        for k in range(5):
            a = t / (40 + 13 * k) + k
            r = 0.1 + 0.07 * k
            out.append({"hex": f"demo{k}", "lat": lat0 + r * math.sin(a), "lon": lon0 + r * 1.3 * math.cos(a),
                        "alt_baro": 3000 + 8000 * k, "flight": f"DEMO{k}", "seen": 0})
        return out

    # ── drawing ──
    def _render(self, norm, lut):
        view = self.conf["view"]
        img = np.zeros((H, W, 3), np.uint8)
        if view == "waterfall":
            img[:] = lut[(self.water * 255).astype(np.uint8)]
        elif view == "spectrum":
            self._bars(img, norm, 0, H, lut)
        else:  # both: spectrum on top, waterfall underneath
            sh = 11
            self._bars(img, norm, 0, sh, lut)
            img[sh:] = lut[(self.water[: H - sh] * 255).astype(np.uint8)]
        return img

    def _bars(self, img, norm, y0, h, lut):
        for x in range(W):
            v = norm[x]
            n = int(round(v * h))
            for k in range(n):
                y = y0 + h - 1 - k
                img[y, x] = lut[int(80 + 175 * (k + 1) / h)]
            p = int(round(self.peaks[x] * (h - 1)))
            if p > 1 and p >= n:
                img[y0 + h - 1 - p, x] = (255, 255, 255)

    def _render_radar(self, planes):
        img = np.zeros((H, W, 3), np.uint8)
        cx, cy, r = W // 2, H // 2, H // 2 - 1
        # range rings and cross, dim green
        for a in np.linspace(0, 2 * np.pi, 120, endpoint=False):
            for rr, col in ((r, (0, 50, 15)), (r // 2, (0, 28, 8))):
                x, y = int(round(cx + rr * 1.0 * math.cos(a) * 1.9)), int(round(cy + rr * math.sin(a)))
                if 0 <= x < W and 0 <= y < H:
                    img[y, x] = col
        # sweep line with a fading trail
        t = time.time()
        for k in range(10):
            a = (t * 1.5 - k * 0.06) % (2 * np.pi)
            fade = 1 - k / 10
            for s in range(1, r + 1):
                x, y = int(round(cx + s * math.cos(a) * 1.9)), int(round(cy + s * math.sin(a)))
                if 0 <= x < W and 0 <= y < H:
                    g = int(120 * fade)
                    img[y, x] = np.maximum(img[y, x], (0, g, g // 4))
        img[cy, cx] = (255, 255, 255)
        lat0, lon0 = self.conf.get("lat"), self.conf.get("lon")
        if lat0 is None or lon0 is None:
            pts = [(p["lat"], p["lon"]) for p in planes if "lat" in p]
            if pts:
                lat0, lon0 = float(np.mean([p[0] for p in pts])), float(np.mean([p[1] for p in pts]))
        km = float(self.conf.get("radar_km") or 50)
        # Heading-up: the top of the radar is where the head points (MPU6050), else north-up.
        hdg = self.heading() if self.conf.get("radar_turn", True) else None
        ch, sh = (math.cos(math.radians(hdg)), math.sin(math.radians(hdg))) if hdg is not None else (1.0, 0.0)
        if hdg is not None:
            # "N" on the ring where north is
            nx, ny = -sh, ch
            x = int(round(cx + nx * (r - 2) * 1.9)) - 1
            y = int(round(cy - ny * (r - 2))) - 2
            draw_text(img, max(0, min(W - 3, x)), max(0, min(H - 5, y)), "N", (200, 60, 60))
            img[0, cx] = (255, 255, 255)        # facing mark at the top
        for p in planes:
            if "lat" not in p or lat0 is None:
                continue
            dy = (p["lat"] - lat0) * 111.0
            dx = (p["lon"] - lon0) * 111.0 * math.cos(math.radians(lat0))
            dx, dy = dx * ch - dy * sh, dx * sh + dy * ch      # rotate into the head's frame
            x = int(round(cx + dx / km * r * 1.9))
            y = int(round(cy - dy / km * r))
            if not (0 <= x < W - 1 and 0 <= y < H - 1):
                continue
            alt = p.get("alt_baro") if isinstance(p.get("alt_baro"), (int, float)) else 0
            col = THEMES["turbo"][int(np.clip(90 + alt / 40000 * 165, 90, 255))]
            if p.get("hex") and p.get("hex") == getattr(self, "info_hex", None) and int(t * 3) % 2 == 0:
                col = (255, 255, 255)      # the plane described on the right panel blinks white
            img[y:y + 2, x:x + 2] = col
        draw_text(img, 0, H - 5, str(len(planes)), (180, 180, 180))
        return img

    def _render_tuner(self):
        """Right panel next to the waterfall: frequency, sound mode, signal and what's playing.
        Redrawn at most 5 times a second."""
        now = time.monotonic()
        cached = getattr(self, "_tuner_cache", None)
        if cached is not None and now - cached[0] < 0.2:
            return cached[1]
        img = np.zeros((H, W, 3), np.uint8)
        c = self.conf
        freq = c["freq"]
        if self.scan:
            freq = self.scan["freqs"][self.scan["i"]]
        mhz = freq / 1e6
        txt = f"{mhz:.1f}" if mhz >= 1000 else f"{mhz:.2f}" if mhz >= 100 else f"{mhz:.3f}"
        txt = txt[:7]
        x0 = max(0, (W - (len(txt) * 8 - 2)) // 2)
        draw_text_big(img, x0, 0, txt, (120, 220, 255))
        mode = (self.scan["modes"][self.scan["i"]] if self.scan else c.get("audio") or "off").upper()
        draw_text(img, 0, 12, "MHZ", (110, 110, 110))
        draw_text(img, W - text_width(mode), 12, mode, (200, 150, 255))
        # what is on: scan channel / bookmark name / muted
        label = ""
        if self.scan:
            label = (self.scan["names"][self.scan["i"]] or "SCAN").upper()
            draw_text(img, W - text_width(f"{self.scan['i'] + 1}/{len(self.scan['freqs'])}"), 19,
                      f"{self.scan['i'] + 1}/{len(self.scan['freqs'])}", (110, 110, 110))
        else:
            for b in c.get("bookmarks") or []:
                if abs(int(b.get("freq", 0)) - int(freq)) < 5000:
                    label = str(b.get("name") or "").upper()
                    break
            if self.rds and self.rds["ps"]:
                label = self.rds["ps"].upper()
        if self.squelched:
            label = "MUTED"
        if label:
            draw_text(img, 0, 19, "".join(ch for ch in label if ch in FONT)[:11], (230, 230, 230))
        # signal meter: dB above the noise floor, green -> yellow -> red
        floor = self.floor_db if self.floor_db is not None else self.level_db - 20
        frac = float(np.clip((self.level_db - floor) / max(10.0, float(c.get("range") or 40)), 0, 1))
        n = int(round(frac * W))
        for xx in range(W):
            t = xx / (W - 1)
            col = (int(255 * min(1, 2 * t)), int(255 * min(1, 2 * (1 - t))), 40) if xx < n else (25, 25, 25)
            img[26:31, xx] = col
        self._tuner_cache = (now, img)
        return img

    def _radar_centre(self, planes):
        lat0, lon0 = self.conf.get("lat"), self.conf.get("lon")
        return (lat0, lon0) if lat0 is not None and lon0 is not None else (None, None)

    def _nearest(self, planes, n=4):
        """Up to n planes as (km or None, compass direction or "", plane), nearest first."""
        lat0, lon0 = self._radar_centre(planes)
        out = []
        for p in planes:
            if lat0 is not None and "lat" in p and "lon" in p:
                dy = (p["lat"] - lat0) * 111.0
                dx = (p["lon"] - lon0) * 111.0 * math.cos(math.radians(lat0))
                km = math.hypot(dx, dy)
                brg = (math.degrees(math.atan2(dx, dy)) + 360) % 360
                out.append((km, ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[int((brg + 22.5) // 45) % 8], p))
            else:
                out.append((None, "", p))
        out.sort(key=lambda e: (e[0] is None, e[0] if e[0] is not None else e[2].get("seen", 99)))
        return out[:n]

    def _render_info(self, planes):
        """Right panel next to the radar: one of the nearest planes, changing every 4 s."""
        img = np.zeros((H, W, 3), np.uint8)
        near = self._nearest(planes)
        dim, white = (110, 110, 110), (230, 230, 230)
        if not near:
            self.info_hex = None
            draw_text(img, 2, 8, "NO PLANES", white)
            draw_text(img, 2, 15, "IN RANGE", dim)
            return img
        k = int(time.time() / 4) % len(near)
        km, way, p = near[k]
        self.info_hex = p.get("hex")
        name = (p.get("flight") or "").strip() or (p.get("hex") or "?").upper()
        alt = p.get("alt_baro")
        col = THEMES["turbo"][int(np.clip(90 + (alt if isinstance(alt, (int, float)) else 0) / 40000 * 165, 90, 255))]
        bright = np.asarray(col, np.float32)
        bright = bright * (255.0 / max(1.0, float(bright.max())))        # same hue, full brightness
        bright = bright * 0.75 + 64                                       # and a bit lighter, readable on black
        draw_text(img, 0, 0, name[:10].upper(), tuple(int(min(255, c)) for c in bright))
        draw_text(img, W - text_width(f"{k + 1}/{len(near)}"), 0, f"{k + 1}/{len(near)}", dim)
        if alt == "ground":
            line = "ON GROUND"
        elif isinstance(alt, (int, float)):
            line = f"{int(alt)}FT"
            rate = p.get("baro_rate")
            if isinstance(rate, (int, float)) and abs(rate) >= 300:
                line += " ^" if rate > 0 else " ~"
        else:
            line = "ALT -"
        draw_text(img, 0, 7, line, white)
        gs = p.get("gs")
        draw_text(img, 0, 13, f"{int(gs)}KT" if isinstance(gs, (int, float)) else "SPD -", white)
        trk = p.get("track")
        if isinstance(trk, (int, float)):
            draw_text(img, 36, 13, f"{int(trk) % 360:03d}", dim)
        if km is None:
            draw_text(img, 0, 19, "SET YOUR", dim)
            draw_text(img, 0, 25, "LOCATION", dim)
        else:
            draw_text(img, 0, 19, (f"{km:.1f}" if km < 10 else f"{km:.0f}") + "KM " + way, white)
            sq = p.get("squawk")
            if sq:
                draw_text(img, 0, 25, "SQ " + str(sq)[:4], (255, 90, 90) if str(sq) in ("7500", "7600", "7700") else dim)
        return img

    # ── outputs ──
    def _output(self, cols, norm, floor, planes=None):
        now = time.monotonic()
        if self.conf.get("panels", True) and not (self.test and self.test.face):
            info = getattr(self, "info_frame", None)
            self._show(self.frame.tobytes(), None if info is None else info.tobytes())
        if now - self.last_page > 0.2:
            self.last_page = now
            if self.bridge:
                self.bridge.publish("sdr", {"frame": base64.b64encode(self.frame.tobytes()).decode(),
                                            "level": round(self.level_db, 1),
                                            "planes": len(planes) if planes is not None else None})
        if now - self.last_oled > 0.3:
            self.last_oled = now
            self._send_oled(norm=norm, planes=planes)

    def _show(self, rgb, right=None):
        media = getattr(self.bridge, "media", None)
        if media is not None and hasattr(media, "show_frame"):
            if right is not None:
                media.show_frame(rgb, right=right)
            else:
                media.show_frame(rgb)
            return
        try:
            self.udp.sendto(rgb, FRAME_ADDR)
        except OSError:
            pass

    def _send_oled(self, off=False, norm=None, planes=None):
        if not self.bridge:
            return
        if off:
            self.bridge.send({"cmd": "sdr", "off": True})
            return
        c = self.conf
        if planes is not None:
            l1, l2 = "ADS-B", f"{len(planes)} planes"
            hexs = "0" * 32
            lv = min(100, len(planes) * 10)
        else:
            mhz = c["freq"] / 1e6
            mode = "FM" if c["audio"] == "wfm" else c["audio"].upper() if c["audio"] in MODES else ""
            l1 = f"{mhz:.3f}".rstrip("0").rstrip(".") + " MHz"
            l2 = f"{mode} +{max(0, self.level_db):.0f}dB".strip()
            small = bins(norm, 32) if norm is not None else np.zeros(32)
            hexs = "".join("0123456789abcdef"[int(v * 15)] for v in np.clip(small, 0, 1))
            lv = int(np.clip(self.level_db / max(10, c["range"]) * 100, 0, 100))
        self.bridge.send({"cmd": "sdr", "l1": l1[:20], "l2": l2[:20], "s": hexs, "lv": lv})

    def _push_audio(self, pcm):
        for q in list(self.audio_clients):
            try:
                q.put_nowait(pcm)
            except queue.Full:
                pass

    # ── HTTP, called from the bridge's handler ──
    def handle(self, h, method, path, body=None):
        """Returns True if the path was ours."""
        if path == "/api/sdr" and method == "GET":
            h._send(200, self.state())
            return True
        if path == "/api/sdr/messages" and method == "GET":
            h._send(200, {"messages": list(self.messages)})
            return True
        if path == "/api/sdr" and method == "POST":
            try:
                obj = json.loads(body or b"{}")
            except ValueError:
                h._send(400, {"error": "bad json"})
                return True
            action = obj.pop("action", None)
            if obj:
                self.update(obj)
            if action == "north":
                # the wearer is facing north right now
                imu = getattr(self.bridge, "imu", None) if self.bridge else None
                if imu and imu.get("hdg") is not None:
                    key = "mag_trim" if imu.get("cmp") in COMPASS_STATES else "north"
                    trim = (-float(imu["hdg"])) % 360
                    if trim > 180:
                        trim -= 360
                    self.update({key: round(trim, 1)})
            elif action == "recenter" and self.bridge:
                self.bridge.send({"cmd": "imu", "recenter": True})
                imu = getattr(self.bridge, "imu", None)
                if not (imu and imu.get("cmp") in COMPASS_STATES):
                    self.update({"north": 0.0})       # the compass keeps its own north
            elif action in ("magcal_start", "magcal_finish", "magcal_cancel", "magcal_clear") and self.bridge:
                what = action.split("_", 1)[1]
                if what == "start":
                    self.bridge.magcal = {"type": "magcal", "state": "starting"}
                self.bridge.send({"cmd": "imu", "magcal": what})
                if what == "clear":
                    self.update({"mag_trim": 0.0})
            if action == "start":
                self.start()
            elif action == "stop":
                self.scan = None
                self.stop()
            elif action == "scan":
                self.start_scan(obj.get("list", "bookmarks") if isinstance(obj, dict) else "bookmarks")
            elif action == "scan_stop":
                self.stop_scan()
            elif action == "scan_skip" and self.scan:
                self.scan["skip"] = True
            elif action == "clear_messages":
                self.messages.clear()
            elif action == "noise_test":
                self.start_test()
            elif action == "noise_stop" and self.test:
                self.test.fail("Stopped.")
                self.changed.set()
            elif action == "noise_reset":
                self.reset_quiet()
            elif action == "wifi_look" and self.wifi:
                self.wifi.kick(now=True)
            h._send(200, self.state())
            return True
        if path == "/sdr/audio" and method == "GET":
            self._audio(h)
            return True
        return False

    def _audio(self, h):
        """Raw 16-bit mono PCM at 25 kHz, played by the page with Web Audio."""
        h.send_response(200)
        h.send_header("Content-Type", "application/octet-stream")
        h.send_header("Cache-Control", "no-store")
        h.send_header("X-Sample-Rate", str(AUDIO_OUT))
        h.end_headers()
        q = queue.Queue(maxsize=40)
        self.audio_clients.append(q)
        self.changed.set()                      # switch to the audio rate
        if not self.running:
            self.start()
        try:
            while self.running:
                try:
                    h.wfile.write(q.get(timeout=2))
                    h.wfile.flush()
                except queue.Empty:
                    continue
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            if q in self.audio_clients:
                self.audio_clients.remove(q)


# ───────────────────────── stand-alone preview ─────────────────────────

def main():
    """`python3 protopanda_sdr.py --png out.png` renders a few demo frames, no bridge or dongle needed."""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--png", default="sdr-preview.png")
    ap.add_argument("--seconds", type=float, default=5)
    args = ap.parse_args()
    views = ["waterfall", "spectrum", "both", "radar"]
    shots = []
    for view in views:
        svc = SdrService(conf_path=os.devnull)
        svc.conf.update(source="demo", view=view, audio="adsb" if view == "radar" else "wfm")
        svc.start()
        time.sleep(args.seconds)
        shots.append(svc.frame.copy())
        svc.stop()
    try:
        from PIL import Image
    except ImportError:
        print("install pillow for --png")
        return
    scale, gap = 8, 8
    out = Image.new("RGB", (W * scale, (H * scale + gap) * len(shots)), (40, 40, 40))
    for i, fr in enumerate(shots):
        img = Image.fromarray(fr).resize((W * scale, H * scale), Image.NEAREST)
        out.paste(img, (0, i * (H * scale + gap)))
    out.save(args.png)
    print(f"wrote {args.png}")


if __name__ == "__main__":
    main()
