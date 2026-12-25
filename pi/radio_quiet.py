"""Less noise from the head itself while the radio listens.

The panel wires, the LEDs and the ear lights sit right beside the antenna. The head's firmware
(pp-20261224b and later, RadioQuiet.h) can keep them quieter while they run:

    {"cmd":"rf","p":"run","d":3,"c":16,"l":0,"ms":10000}
    p  panels: "run", "blank" (LEDs off, signals carry on) or "stop" (LEDs off, every panel wire still)
    d  strength of the panel signals, 3 (normal) to 0 (softest)
    c  panel clock: 160 MHz divided by 16 (normal) to 24
    l  ear lights: 0 as usual, 1 lit but still, 2 dark

Quiet keeps a wish alive on the head; it goes back to normal by itself when the Pi stops asking.
NoiseTest tries all of it on the tuned station, one thing after the other, and measures what each does
there: which part of the head is loud, and which panel clock is the quietest for this station.
"""

import time
from collections import deque

import numpy as np

NORMAL = {"p": "run", "d": 3, "c": 16, "l": 0}
CLOCKS = range(17, 25)              # besides the normal 16

RATE = 250_000                      # the test listens the way the radio does
_N = 1000                           # 250 Hz per FFT bin
_WIN = np.hanning(_N).astype(np.float32)
_F = np.abs(np.fft.fftfreq(_N, 1 / RATE))
_NEAR = (_F > 15e3) & (_F < 60e3)
_OWN = (_F > 500) & (_F < 6e3)
_EMPTY = slice(400, 480)            # 100 to 120 kHz
_PURE = np.pi ** 2 / 3 * float((_WIN ** 2).sum())


def measure(iq):
    """One block of samples, three looks at the noise (as power):
    under an FM station: the demodulated signal at 100-120 kHz. No station sends anything there, so what
        is there is noise. The music and echoes hardly change it. About 1 = noise only, no station.
    beside the channel: the usual level 15-60 kHz away.
    in the channel: the noise itself, as long as nobody is talking."""
    m = (len(iq) - 1) // _N * _N
    d = np.angle(iq[1:m + 1] * np.conj(iq[:m])).reshape(-1, _N)
    fm = np.abs(np.fft.rfft(d * _WIN, axis=1)[:, _EMPTY]) ** 2
    p = (np.abs(np.fft.fft(iq[:m].reshape(-1, _N) * _WIN, axis=1)) ** 2).mean(axis=0)
    return float(fm.mean()) / _PURE, float(np.median(p[_NEAR])), float(p[_OWN].mean())


class Quiet:
    """What the radio wants from the head's wires. Said again every few seconds while it isn't "normal"."""

    EVERY = 3.0                     # seconds between reminders
    HOLD = 10_000                   # ms: how long the head keeps it without one

    def __init__(self, bridge):
        self.bridge = bridge
        self.want = dict(NORMAL)
        self.at = 0.0

    def ok(self):
        """True: the head can do it. False: its firmware is too old. None: not asked yet."""
        return getattr(self.bridge, "rf_ok", None)

    def set(self, want, again=False):
        now = time.monotonic()
        if not self.bridge or (self.ok() is False and not again):
            return
        if not again and want == self.want and (want == NORMAL or now - self.at < self.EVERY):
            return
        if self.bridge.send(dict(want, cmd="rf", ms=self.HOLD))[0]:
            self.want, self.at = dict(want), now

    def confirmed(self, want, since):
        rf = getattr(self.bridge, "rf", None)
        return bool(rf) and getattr(self.bridge, "rf_at", 0) >= since and all(rf.get(k) == v for k, v in want.items())


class NoiseTest:
    """Fed with the radio's blocks of samples (50 ms each) until block() says it is over."""

    KEEP = 8                        # blocks measured per try
    SKIP = 2                        # blocks thrown away after a change: they were already on their way
    FACE_S = 3.4                    # the face is back this long after the last radio picture

    def __init__(self, quiet, freq, mode, gain, gains, picture, publish=lambda info: None):
        self.quiet, self.freq, self.mode, self.publish = quiet, freq, mode, publish
        self.gain, self.gains, self.picture = gain, sorted(gains or []), picture
        self.clock = None
        self.reset()

    def reset(self):
        """Start from the beginning."""
        self.info = {"state": "run", "pct": 0, "freq": self.freq, "mode": self.mode}
        self.got, self.step, self.tries, self.face = {}, None, 0, False
        self.auto = self.gain == "auto" and bool(self.gains)
        # Auto gain would answer to the noise, so one that fits is held for the whole test.
        self.fixed = min(self.gains, key=lambda g: abs(g - 29.7)) if self.auto else self.gain
        self.fitting = self.auto
        still = dict(NORMAL, l=1)
        steps = [("now", NORMAL), ("leds", still), ("blank", dict(still, p="blank")), ("stop", dict(still, p="stop"))]
        steps += [(f"soft{3 - d}", dict(still, d=d)) for d in (2, 1, 0)]
        steps += [(f"clock{c}", dict(still, c=c)) for c in CLOCKS]
        if self.auto and self.mode == "wfm":
            steps.insert(0, ("auto", NORMAL))
        # There and back again: whatever changes slowly on its own (you moving, the signal) evens out.
        self.todo = deque(steps + steps[::-1])
        self.total, self.done, self.extra = len(self.todo) + 2 + 5 * self.picture, 0, False

    @property
    def running(self):
        return self.info["state"] == "run"

    def fail(self, why):
        if self.running:
            self.info = {"state": "failed", "why": why, "freq": self.freq, "mode": self.mode}
            self.face = False
            self.publish(self.info)

    def block(self, iq, src, reader):
        """One block. False once the test is over."""
        now = time.monotonic()
        if self.fitting:
            return self._fit(iq, src, reader)
        if self.step is None:
            if not self.todo and not self._more():
                return False
            self.step, self.acked = self.todo.popleft(), False
            self.info = dict(self.info, pct=max(1, int(100 * self.done / self.total)))
            self.publish(self.info)
            self._send(src)
            return True
        name, want = self.step
        if not self.acked:
            if self.quiet.ok() is False:
                self.fail("The head's own software is too old for this. Update the head first (Update).")
                return False
            if self.quiet.confirmed(want, self.sent):
                self.acked, self.tries, self.skip, self.keep = True, 0, self.SKIP, []
                self.wait = now + (self.FACE_S if self.face else 0)
                reader.flush()
            elif now - self.sent > 1.0:
                self.tries += 1
                if self.tries >= 4:
                    self.fail("The head doesn't answer. Check that it is on and connected to the Pi.")
                    return False
                self._send(src)
            return True
        if now < self.wait:
            self.quiet.set(want)
            return True
        if self.skip:
            self.skip -= 1
            return True
        self.keep.append(measure(iq))
        if len(self.keep) >= self.KEEP * (2 if self.extra else 1):
            self.got.setdefault(name, []).extend(self.keep)
            self.done += 6 if self.face else 1
            self.step = None
        return True

    def _send(self, src):
        name, want = self.step
        self.face = name == "face"
        src.set_gain("auto" if name == "auto" else self.fixed)
        self.sent = time.monotonic()
        self.quiet.set(want, again=True)

    def _fit(self, iq, src, reader):
        """Turns the gain down until the strongest signal fits, before anything is measured."""
        if self.info["pct"] == 0:
            self.info["pct"] = 1
            self.publish(self.info)
        elif float((np.maximum(np.abs(iq.real), np.abs(iq.imag)) > 0.97).mean()) < 0.002 or self.fixed <= self.gains[0]:
            self.fitting = False
            return True
        else:
            self.fixed = max((g for g in self.gains if g <= self.fixed - 3), default=self.gains[0])
        src.set_gain(self.fixed)
        reader.flush()
        return True

    # ── what it means ──
    def _more(self):
        """After the round trip: the softest signals on the best clock, and the face instead of the picture."""
        if self.extra:
            self._finish()
            return False
        self.extra = True
        got = {k: np.array(v) for k, v in self.got.items()}
        quietest = got["stop"]
        self.fm = self.mode == "wfm" and float(np.median(quietest[:, 0])) < 0.4         # there is a station
        self.silent = float(np.quantile(quietest[:, 2], .25)) < 4 * float(np.median(quietest[:, 1]))
        best = min(CLOCKS, key=lambda c: self._db(f"clock{c}"))
        self.clock = best if self._db(f"clock{best}") < self._db("leds") - 1.5 else 16
        still = dict(NORMAL, l=1)
        self.todo.append(("both", dict(still, d=0, c=self.clock)))
        if self.picture:
            self.todo.append(("face", still))
        return True

    def _db(self, name):
        m = np.array(self.got[name])
        if self.fm:
            v = np.median(m[:, 0])
        else:
            v = np.median(m[:, 1])
            if self.silent:                     # nobody is talking: a whistle right in the channel counts too
                v = max(v, np.quantile(m[:, 2], .25))
        return 10 * float(np.log10(v + 1e-15))

    def _finish(self):
        base = self._db("auto") if self.fm and "auto" in self.got else self._db("now")
        db = {k: self._db(k) - base for k in self.got if k != "auto"}
        rows = []
        if self.fm and "auto" in self.got:
            rows.append((f"Gain fixed at {self.fixed:g} dB instead of Auto", db["now"]))
        rows.append(("Ear lights resting", db["leds"]))
        if "face" in db:
            rows.append(("The face instead of the radio picture", db["face"]))
        rows += [("Soft panel signals", db["soft1"]), ("Softer", db["soft2"]), ("Softest", db["soft3"])]
        if self.clock != 16:
            rows += [(f"Panel clock {160 / self.clock:.1f} MHz, the quietest here", db[f"clock{self.clock}"]),
                     ("Softest, with that clock", db["both"])]
        rows += [("Panel LEDs off", db["blank"]), ("Panel wires still", db["stop"])]
        self.info = {"state": "done", "freq": self.freq, "mode": self.mode, "clock": self.clock, "t": int(time.time()),
                     "rows": [{"name": n, "db": round(v, 1) + 0.0} for n, v in rows], "say": self._say(db)}
        self.publish(self.info)

    def _say(self, db):
        power = {k: 10 ** (v / 10) for k, v in db.items()}
        parts = {"the ear lights": power["now"] - power["leds"], "the current to the panel LEDs": power["leds"] - power["blank"],
                 "the signals in the panel ribbons": power["blank"] - power["stop"]}
        head = db["now"] - db["stop"]
        if head < 2:
            say = ("The panels and ear lights are not the problem on this station: with all of them still, the noise is the same. "
                   "Look at the antenna and its cable, the USB cable, the Pi and the power converter.")
        else:
            most = max(parts, key=parts.get)
            say = f"The panels and ear lights add {head:.0f} dB of noise on this station, most of it from {most}."
        if self.clock != 16:
            say += " The panels now use the quietest clock here."
        softer = (db["both"] if self.clock != 16 else db["soft3"]) - (db[f"clock{self.clock}"] if self.clock != 16 else db["leds"])
        if head >= 2 and softer <= -2:
            say += f" Softer panel signals can take off up to {-softer:.0f} dB more: try them and watch the picture."
        if db["now"] <= -1.5:
            say += f" A fixed gain of {self.fixed:g} dB is better here than Auto."
        return say
