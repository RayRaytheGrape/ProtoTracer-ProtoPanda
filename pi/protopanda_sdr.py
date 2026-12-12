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

import numpy as np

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
    ("2 m ham", 146_520_000, "nfm"),
    ("433 MHz ISM", 433_920_000, "nfm"),
    ("PMR446", 446_006_250, "nfm"),
    ("ADS-B planes", 1_090_000_000, "adsb"),
]

DEFAULTS = {
    "freq": 101_100_000,
    "audio": "wfm",          # wfm / nfm / am / off
    "view": "both",          # waterfall / spectrum / both / radar
    "theme": "turbo",        # turbo / fire / ice / mono
    "gain": "auto",          # "auto" or dB
    "range": 40,             # dB from noise floor to full colour
    "zoom": 1,               # 1, 2, 4: narrower slice of the spectrum on the panels
    "speed": 8,              # waterfall rows per second
    "source": "auto",        # auto / rtl / demo
    "panels": True,          # push frames to the panels (else page + OLED only)
    "lat": None, "lon": None, "radar_km": 50,
    "radar_turn": True,      # planes radar turns with the head (MPU6050 heading from the ESP)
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
        bw = {"wfm": 100_000, "nfm": 8_000, "am": 5_000}.get(mode, 8_000)
        self.taps_rf = lowpass_taps(bw, RATE_AUDIO, 63 if mode == "wfm" else 127)
        self.taps_af = lowpass_taps(11_000 if mode == "wfm" else 4_000, 50_000, 63)
        self.tail_rf = np.zeros(len(self.taps_rf) - 1, np.complex64)
        self.tail_af = np.zeros(len(self.taps_af) - 1, np.float32)
        self.deemph = 0.0
        self.alpha = 1 - math.exp(-1 / (50_000 * 75e-6))   # 75 us de-emphasis (Americas)
        self.agc = 0.1
        self.dc = 0.0

    @staticmethod
    def _fir(x, taps, tail, step):
        buf = np.concatenate([tail, x])
        y = np.convolve(buf, taps, mode="valid")[::step]
        return y, buf[-(len(taps) - 1):]

    def process(self, iq):
        x, self.tail_rf = self._fir(iq.astype(np.complex64), self.taps_rf, self.tail_rf, self.dec1)
        if self.mode in ("wfm", "nfm"):
            d = np.concatenate([[self.prev], x])
            self.prev = x[-1]
            a = np.angle(d[1:] * np.conj(d[:-1])).astype(np.float32)
            if self.mode == "wfm":            # de-emphasis, one pole
                out = np.empty_like(a)
                y = self.deemph
                k = self.alpha
                for i in range(len(a)):        # 10k samples per block: fast enough
                    y += k * (a[i] - y)
                    out[i] = y
                self.deemph = y
                a = out * 1.5
            else:
                a = a * 3.0
        else:                                   # AM: envelope, remove DC, AGC
            env = np.abs(x).astype(np.float32)
            self.dc = 0.95 * self.dc + 0.05 * float(env.mean())
            a = env - self.dc
            self.agc = 0.9 * self.agc + 0.1 * max(1e-4, float(np.abs(a).max()))
            a = a / self.agc * 0.5
        y, self.tail_af = self._fir(a, self.taps_af, self.tail_af, self.dec2)
        return (np.clip(y, -1, 1) * 30000).astype("<i2").tobytes()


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

    def set_gain(self, g):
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
    name = "rtl"

    def __init__(self):
        from rtlsdr import RtlSdr   # pyrtlsdr, imported here so the demo works without it
        self.dev = RtlSdr()
        self.rate = None
        self.dev.set_manual_gain_enabled(False)

    def set_rate(self, r):
        if r != self.rate:
            self.dev.sample_rate = r
            self.rate = r

    def set_freq(self, f):
        self.dev.center_freq = f

    def set_gain(self, g):
        if g == "auto":
            self.dev.gain = "auto"
        else:
            self.dev.gain = float(g)

    def read(self, n):
        return np.asarray(self.dev.read_samples(n), dtype=np.complex64)

    def close(self):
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

class SdrService:
    def __init__(self, bridge=None, conf_path=CONF_PATH):
        self.bridge = bridge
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
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    # ── settings ──
    def _load(self):
        try:
            with open(self.conf_path) as f:
                self.conf.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def _save(self):
        try:
            with open(self.conf_path, "w") as f:
                json.dump(self.conf, f)
        except OSError:
            pass

    def log(self, line):
        if self.bridge:
            self.bridge.add_log(line)
        else:
            print(line, flush=True)

    def state(self):
        return {"running": self.running, "error": self.error, "conf": self.conf, "rate": self.rate,
                "usb": self.speed, "source": self.source.name if self.source else None,
                "level": round(self.level_db, 1), "planes": self.planes_n,
                "presets": [{"name": n, "freq": f, "audio": a} for n, f, a in PRESETS],
                "heading": self.heading(),
                "compass": self.compass_info(),
                "adsb_ok": Adsb.binary() is not None}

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
            allowed["freq"] = int(min(1_766_000_000, max(24_000_000, int(allowed["freq"]))))
        if "zoom" in allowed:
            allowed["zoom"] = 4 if int(allowed["zoom"]) >= 4 else (2 if int(allowed["zoom"]) >= 2 else 1)
        with self.lock:
            self.conf.update(allowed)
        self._save()
        self.changed.set()
        return self.state()

    # ── start / stop ──
    def start(self):
        with self.run_lock:
            if self.running:
                return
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
                src = RtlSource()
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
            self.log(f"[sdr] source {self.source.name}, USB {self.speed or '?'} Mbit/s")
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
            self._send_oled(off=True)

    def _run_spectrum(self):
        src = self.source
        c = self.conf
        audio = c["audio"] in ("wfm", "nfm", "am") and self.audio_clients
        hs = self.speed is not None and self.speed >= 480
        self.rate = RATE_AUDIO if (audio or not hs) else RATE_HIGH_SPEED
        if not hs and src.name == "rtl":
            self.rate = RATE_FULL_SPEED
        src.set_rate(self.rate)
        src.set_freq(c["freq"])
        src.set_gain(c["gain"])
        demod = Demod(c["audio"]) if audio else None
        block = self.rate // 20                     # 50 ms of samples
        lut = theme_lut(c["theme"])
        row_every = 1.0 / max(1, min(30, int(c["speed"])))
        next_row = time.monotonic()
        while self.running and not self.changed.is_set():
            iq = src.read(block)
            if demod is not None:
                pcm = demod.process(iq)
                self._push_audio(pcm)
                if not self.audio_clients:
                    self.changed.set()           # nobody listening: back to the wide view
            db = self.spec.push(iq)
            if db is None:
                continue
            floor = self.spec.floor
            top = floor + max(10, float(c["range"]))
            cols = bins(db, W, int(c["zoom"]))
            floor += 3                              # keep the noise itself black
            norm = np.clip((cols - floor) / (top - floor), 0, 1)
            centre = db[len(db) // 2 - 8: len(db) // 2 + 8]
            self.level_db = float(centre.max() - floor)
            now = time.monotonic()
            if now >= next_row:
                next_row = max(now, next_row + row_every)
                self.water = np.roll(self.water, 1, axis=0)
                self.water[0] = norm
            self.peaks = np.maximum(self.peaks - 0.02, norm)
            self.frame = self._render(norm, lut)
            self._output(cols, norm, floor)

    def _run_adsb(self):
        c = self.conf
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
            self.frame = self._render_radar(planes)
            self._output(None, None, None, planes=planes)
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
            img[y:y + 2, x:x + 2] = col
        draw_text(img, 0, H - 5, str(len(planes)), (180, 180, 180))
        return img

    # ── outputs ──
    def _output(self, cols, norm, floor, planes=None):
        now = time.monotonic()
        if self.conf.get("panels", True):
            self._show(self.frame.tobytes())
        if now - self.last_page > 0.2:
            self.last_page = now
            if self.bridge:
                self.bridge.publish("sdr", {"frame": base64.b64encode(self.frame.tobytes()).decode(),
                                            "level": round(self.level_db, 1),
                                            "planes": len(planes) if planes is not None else None})
        if now - self.last_oled > 0.3:
            self.last_oled = now
            self._send_oled(norm=norm, planes=planes)

    def _show(self, rgb):
        media = getattr(self.bridge, "media", None)
        if media is not None and hasattr(media, "show_frame"):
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
            mode = {"wfm": "FM", "nfm": "NFM", "am": "AM"}.get(c["audio"], "")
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
                self.stop()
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
