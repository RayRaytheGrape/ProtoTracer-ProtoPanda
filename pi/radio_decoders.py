"""Text out of radio signals, in numpy and plain Python (no extra programs):

  PagerDecoder   POCSAG (512/1200/2400 baud) and FLEX (1600/3200 symbols/s, 2 and 4 level) pagers
  RdsDecoder     the station name and song text FM stations send along (RDS / RBDS)
  SameDecoder    the digital header of US/Canada weather radio alerts (SAME)

All of them take blocks of samples of any length and keep their state in between; found messages come
back as dicts from feed(). They run on the radio's thread, so everything per sample is numpy and only the
work per symbol (a few thousand a second at most) is Python.
"""

import math
import time

import numpy as np


# ───────────────────────── BCH(31,21), shared by POCSAG and FLEX ─────────────────────────

BCH_POLY = 0x769


def bch_syndrome(cw31):
    """Remainder of a 31-bit word (21 data bits first, then 10 check bits); 0 = no errors."""
    r = cw31
    for i in range(30, 9, -1):
        if r >> i & 1:
            r ^= BCH_POLY << (i - 10)
    return r


def _error_table():
    t = {}
    one = [bch_syndrome(1 << i) for i in range(31)]
    for i in range(31):
        t[one[i]] = 1 << i
        for j in range(i):
            t[one[i] ^ one[j]] = (1 << i) | (1 << j)
    return t


BCH_ERRORS = _error_table()


def bch_fix(cw31):
    """(corrected 31-bit word, wrong bits), or (None, 3) when more than two bits are wrong."""
    s = bch_syndrome(cw31)
    if s == 0:
        return cw31, 0
    e = BCH_ERRORS.get(s)
    if e is None:
        return None, 3
    return cw31 ^ e, bin(e).count("1")


def bch_encode(data21):
    return data21 << 10 | bch_syndrome(data21 << 10)


def reverse_bits(v, n):
    r = 0
    for _ in range(n):
        r = r << 1 | (v & 1)
        v >>= 1
    return r


def ones(v):
    return bin(v).count("1")


# ───────────────────────── symbol clock ─────────────────────────

def smooth(x, n):
    """Moving average over n (odd) samples, same length, centred."""
    c = np.cumsum(np.concatenate([np.zeros(n // 2 + 1), x, np.zeros(n // 2)]))
    return (c[n:] - c[:-n]) / n


class SymbolClock:
    """Samples a smoothed baseband in the middle of every symbol. Sign changes steer the timing."""

    def __init__(self, rate, baud):
        self.rate = rate
        self.speed(baud)
        self.keep = int(self.sps * 2) + self.n + 2
        self.tail = np.zeros(self.keep)
        self.t = float(self.keep)
        self.prev = 0.0
        self.recent = np.zeros(0)
        self.window = int(max(rate * 0.12, self.sps * 40))
        self.auto = (0.0, 1.0)
        self.locked = None                     # (centre, size) once a decoder knows them better

    def speed(self, baud):
        """Another symbol length from the next symbol on (never slower than the first one)."""
        self.sps = self.rate / baud
        self.n = max(1, int(self.sps * 0.7)) | 1

    def feed(self, x):
        """Yields symbol values around 0, about -1..1. lock(), unlock() and speed() act on the next one."""
        buf = np.concatenate([self.tail, x])
        self.recent = np.concatenate([self.recent, x])[-self.window:]
        lo, hi = np.percentile(self.recent, (6, 94)) if len(self.recent) else (0.0, 0.0)
        self.auto = (float(hi + lo) / 2, max(1e-6, float(hi - lo) / 2))
        n = 0
        while True:
            if n != self.n:
                n, sps = self.n, self.sps
                y = smooth(buf, n).tolist()
            t = self.t
            if t >= len(buf) - self.keep // 4 - 1:
                break
            dc, amp = self.locked or self.auto
            v = (y[int(t + 0.5)] - dc) / amp
            if (v > 0) != (self.prev > 0):
                edge = (y[int(t - sps / 2 + 0.5)] - dc) / amp      # should be 0 right between two symbols
                t += max(-1.0, min(1.0, edge if v < 0 else -edge)) * sps * 0.08
            self.prev = v
            self.t = t + sps
            yield v
            if n != self.n:                                       # half a symbol of each length
                self.t = t + (sps + self.sps) / 2
        self.tail = buf[-self.keep:]
        self.t -= len(buf) - self.keep

    def lock(self, symbols):
        """Set the centre and size from known two-level symbols (values as feed() gave them)."""
        a = np.asarray(symbols)
        up, down = a[a > 0], a[a <= 0]
        if not len(up) or not len(down):
            return
        dc, amp = self.locked or self.auto
        u, d = float(up.mean()) * amp + dc, float(down.mean()) * amp + dc
        self.locked = ((u + d) / 2, max(1e-6, (u - d) / 2))

    def unlock(self):
        self.locked = None


# ───────────────────────── POCSAG ─────────────────────────

POCSAG_SYNC = 0x7CD215D8
POCSAG_IDLE = 0x7A89C197
POCSAG_DIGITS = "0123456789*U -)("


def printable(s):
    good = sum(1 for ch in s if " " <= ch <= "~" or ch in "\r\n")
    return good / len(s) if s else 0.0


def clean(s):
    """Text for the page: control characters out, spaces tidy."""
    s = "".join(ch if " " <= ch <= "~" else ("\n" if ch in "\r\n" else "") for ch in s)
    return "\n".join(p.strip() for p in s.split("\n") if p.strip()).strip()


class Pocsag:
    def __init__(self, rate, baud):
        self.baud = baud
        self.clock = SymbolClock(rate, baud)
        self.reg = 0
        self.last = []                    # the last 32 symbol values, for the clock's level
        self.collect = None               # bits of the batch being read (after a sync word)
        self.invert = 0
        self.want_sync = False
        self.msg = None                   # [address, function, data bits, errors]
        self.bad = 0

    def feed(self, x):
        out = []
        for v in self.clock.feed(x):
            # POCSAG sends a 1 on the lower frequency
            self._bit((1 if v < 0 else 0) ^ self.invert, v, out)
        return out

    def _bit(self, b, v, out):
        self.reg = (self.reg << 1 | b) & 0xFFFFFFFF
        if self.collect is None:
            self.last.append(v)
            if len(self.last) > 32:
                self.last.pop(0)
            e = ones(self.reg ^ POCSAG_SYNC)
            if e <= 2 or e >= 30:
                if e >= 30:                              # tuned upside down: flip from here on
                    self.invert ^= 1
                self.clock.lock(self.last)
                self.collect, self.want_sync, self.bad = 0, False, 0
            return
        self.collect += 1
        if self.collect % 32:
            return
        if self.want_sync:                               # the sync word before the next batch
            if ones(self.reg ^ POCSAG_SYNC) <= 4:
                self.collect, self.want_sync = 0, False
            else:
                self._end(out)
                self._hunt()
            return
        self._word(self.reg, (self.collect // 32 - 1) // 2, out)
        if self.bad >= 8:                                # lost it
            self._end(out)
            self._hunt()
        elif self.collect == 512:
            self.collect, self.want_sync = 0, True

    def _hunt(self):
        self.collect = None
        self.invert = 0
        self.last = []
        self.clock.unlock()

    def _word(self, cw, frame, out):
        fixed, errors = bch_fix(cw >> 1)
        if fixed is None:
            self.bad += 1
            if self.msg:
                self.msg[2].append(None)
            return
        self.bad = 0
        if fixed == POCSAG_IDLE >> 1:
            self._end(out)
        elif fixed >> 30:                                # message
            if self.msg:
                self.msg[2].append(fixed >> 10 & 0xFFFFF)
                self.msg[3] += errors
        else:
            self._end(out)
            d = fixed >> 10
            self.msg = [(d >> 2 & 0x3FFFF) << 3 | frame, d & 3, [], errors]

    def _end(self, out):
        m, self.msg = self.msg, None
        if not m:
            return
        addr, func, words, errors = m
        while words and words[-1] is None:
            words.pop()
        text, kind = pocsag_text(words, func)
        if not text and words:
            return
        out.append({"proto": "POCSAG", "baud": self.baud, "addr": addr, "func": "ABCD"[func],
                    "kind": kind, "text": text, "errors": errors})


def pocsag_text(words, func):
    """20-bit message words -> (text, "text" | "digits" | "tone")."""
    if not words:
        return "", "tone"
    digits = "".join("?????" if w is None else "".join(POCSAG_DIGITS[reverse_bits(w >> s & 15, 4)] for s in (16, 12, 8, 4, 0))
                     for w in words)
    chars, acc, n, lost = [], 0, 0, False
    for w in words:
        for s in range(19, -1, -1):
            lost |= w is None
            acc |= (0 if w is None else w >> s & 1) << n     # characters come lowest bit first
            n += 1
            if n == 7:
                chars.append("?" if lost else chr(acc))
                acc, n, lost = 0, 0, False
    raw = "".join(chars).rstrip("\0\x03\x04\x17")
    text = clean(raw)
    score = printable(raw.replace("\0", "").replace("\x03", "").replace("\x04", "").replace("\x17", ""))
    # function A is digits by custom and D is text, but not everybody keeps to that
    odd = sum(ch in "*U)(" for ch in digits) / len(digits)
    if func == 0 and (odd < 0.15 or score < 0.9):
        return digits.rstrip(), "digits"
    if score >= 0.85 and text:
        return text, "text"
    return digits.rstrip(), "digits"


# ───────────────────────── FLEX ─────────────────────────

FLEX_MARK = 0xA6C6AAAA
FLEX_MODES = {0x870C: (1600, 2), 0xB068: (1600, 4), 0x7B18: (3200, 2), 0xDEA0: (3200, 4), 0x4C7C: (3200, 4)}
FLEX_DIGITS = "0123456789 U -]["


class Flex:
    def __init__(self, rate):
        self.rate = rate
        self.clock = SymbolClock(rate, 1600)
        self.reg = 0
        self.last = []
        self.state = "hunt"
        self.count = 0
        self.flip = 1.0
        self.parts = {}                   # address -> text of a message that continues in a later frame

    def feed(self, x):
        out = []
        for v in self.clock.feed(x):
            self._symbol(v, out)
        return out

    def _symbol(self, v, out):
        if self.state == "hunt":
            self.last.append(v)
            if len(self.last) > 64:
                self.last.pop(0)
            self.reg = (self.reg << 1 | (1 if v < 0 else 0)) & 0xFFFFFFFFFFFFFFFF
            for flip, reg in ((1.0, self.reg), (-1.0, self.reg ^ 0xFFFFFFFFFFFFFFFF)):
                code, inv = reg >> 48, reg & 0xFFFF
                if ones((reg >> 16 & 0xFFFFFFFF) ^ FLEX_MARK) < 4 and ones(code ^ inv ^ 0xFFFF) < 4:
                    mode = next((m for c, m in FLEX_MODES.items() if ones(c ^ code) < 4), None)
                    if mode:
                        self.flip, self.mode = flip, mode
                        self.clock.lock(self.last)
                        self.state, self.count, self.fiw = "info", 0, 0
                    break
            return
        v *= self.flip
        self.count += 1
        if self.state == "info":                    # 16 symbols left of the sync, then the 32-bit frame word
            if self.count > 16:
                self.fiw = self.fiw >> 1 | (0x80000000 if v > 0 else 0)
            if self.count == 48:
                w = flex_word(self.fiw)
                if w is None or (sum(w >> s & 15 for s in (0, 4, 8, 12, 16)) + (w >> 20)) & 15 != 15:
                    return self._hunt()
                self.cycle, self.frame = w >> 4 & 15, w >> 8 & 127
                baud, self.levels = self.mode
                self.fast = baud == 3200
                if self.fast:
                    self.clock.speed(3200)
                self.state, self.count = "sync2", 0
                self.skip, self.want = baud * 25 // 1000, baud * 1760 // 1000
                self.phases = [[0] * 88 for _ in range(4)]
                self.pos = 0
            return
        if self.state == "sync2":
            if self.count >= self.skip:
                self.state, self.count = "data", 0
            return
        # data: which phase(s) this symbol belongs to
        a = v > 0
        b = -2 / 3 < v < 2 / 3
        p = 2 if self.fast and (self.count - 1) & 1 else 0
        c = self.pos
        i = c >> 5 & 0xFFF8 | c & 7                  # 8 words at a time, bit by bit
        if i < 88:
            bit = 1 << (c >> 3 & 31)
            if a:
                self.phases[p][i] |= bit
            if self.levels == 4 and b:
                self.phases[p + 1][i] |= bit
        if not self.fast or p:
            self.pos += 1
        if self.count >= self.want:
            used = {(False, 2): (0,), (False, 4): (0, 1), (True, 2): (0, 2), (True, 4): (0, 1, 2, 3)}[(self.fast, self.levels)]
            for k in used:
                self._phase([flex_word(w) for w in self.phases[k]], "ABCD"[k], out)
            self._hunt()

    def _hunt(self):
        self.state, self.reg, self.last = "hunt", 0, []
        self.clock.speed(1600)
        self.clock.unlock()

    def _phase(self, w, phase, out):
        info = w[0]
        if info is None or info in (0, 0x1FFFFF):
            return
        first, vectors = (info >> 8 & 3) + 1, info >> 10 & 63
        if vectors < first or 2 * vectors - first > 88:
            return
        i = first
        while i < vectors:
            aw, v = w[i], vectors + i - first
            i += 1
            if aw is None or aw in (0, 0x1FFFFF):
                continue
            long = aw < 0x8001 or aw > 0x1E0000
            cap = aw - 0x8000
            if long:                                   # two address words, two vector words
                second = w[i] if i < vectors else None
                i += 1
                if second is None:
                    continue
                cap = aw + ((second ^ 0x1FFFFF) << 15) + 0x1F9000
            vw = w[v] if v < 88 else None
            if vw is None or cap < 0:
                continue
            self._message(w, v, vw, long, cap, phase, out)

    def _message(self, w, v, vw, long, cap, phase, out):
        kind = vw >> 4 & 7
        msg = {"proto": "FLEX", "baud": self.mode[0] * (2 if self.levels == 4 else 1), "addr": cap, "func": phase,
               "frame": f"{self.cycle:02d}.{self.frame:03d}", "errors": 0}
        start, n = vw >> 7 & 127, vw >> 14 & 127
        if kind in (0, 5):                              # text
            body = [w[k] if 0 < k < 88 else None for k in range(start, min(start + n, 88))]
            if long:                                    # its first word sits in the second vector word
                body = [w[v + 1] if v + 1 < 88 else None] + body[:max(0, n - 1)]
            if not body or body[0] is None:
                return
            head, chars = body[0], []
            frag, more = head >> 11 & 3, head >> 10 & 1
            for k, word in enumerate(body[1:]):
                for s in (0, 7, 14):
                    if k == 0 and s == 0 and frag == 3:
                        continue                        # a checksum, not a letter
                    ch = "?" if word is None else chr(word >> s & 127)
                    if ch != "\x03":
                        chars.append(ch)
            text = "".join(chars)
            if frag != 3:
                text = self.parts.pop(cap, "…") + text
            if more:
                if len(self.parts) > 50:
                    self.parts.clear()
                self.parts[cap] = text[-2000:]
                return
            text = clean(text.replace("…", "...").rstrip("\0\x17\x04"))
            if text:
                out.append(dict(msg, kind="text", text=text))
        elif kind in (3, 4, 7):                         # digits
            n = (vw >> 14 & 7) + 1
            body = [w[k] if 0 < k < 88 else None for k in range(start, min(start + n, 88))]
            if long:
                body = [w[v + 1] if v + 1 < 88 else None] + body[:n - 1]
            bits, digits = "", []
            for word in body:
                bits += "?" * 21 if word is None else format(reverse_bits(word, 21), "021b")
            bits = bits[10 if kind == 7 else 2:]
            for k in range(0, len(bits) - 3, 4):
                d = bits[k:k + 4]
                if "?" in d:
                    digits.append("?")
                elif d != "0011":                       # 12 = filler
                    digits.append(FLEX_DIGITS[int(d[::-1], 2)])
            text = "".join(digits).strip()
            if text:
                out.append(dict(msg, kind="digits", text=text))
        elif kind == 2:
            out.append(dict(msg, kind="tone", text=""))


def flex_word(raw):
    """32 received bits (first one lowest) -> the 21 data bits, or None."""
    fixed, _ = bch_fix(reverse_bits(raw & 0x7FFFFFFF, 31))
    return None if fixed is None else reverse_bits(fixed >> 10, 21)


class PagerDecoder:
    """Every pager format at once on one channel. x: FM-demodulated samples."""

    def __init__(self, rate):
        self.parts = [Pocsag(rate, b) for b in (512, 1200, 2400)] + [Flex(rate)]
        self.seen = []                   # the last messages, to drop repeats

    def feed(self, x):
        out = []
        for p in self.parts:
            for m in p.feed(x):
                now = time.time()
                key = (m["proto"], m["addr"], m["text"])
                self.seen = [s for s in self.seen if now - s[1] < 30][-60:]
                if m["text"] and any(s[0] == key for s in self.seen):
                    continue
                self.seen.append((key, now))
                out.append(dict(m, t=int(now)))
        return out


# ───────────────────────── RDS ─────────────────────────

RDS_POLY = 0x5B9
RDS_OFFSETS = {"A": 0x0FC, "B": 0x198, "C": 0x168, "c": 0x350, "D": 0x1B4}


def rds_check(data16):
    r = data16 << 10
    for i in range(25, 9, -1):
        if r >> i & 1:
            r ^= RDS_POLY << (i - 10)
    return r


def rds_ok(block, *names):
    c = rds_check(block >> 10) ^ (block & 0x3FF)
    return any(c == RDS_OFFSETS[n] for n in names)


class RdsDecoder:
    """Station name ("ps") and text ("rt") from the 57 kHz subcarrier. x: FM-demodulated at `rate` (250 kHz)."""

    SPS = 16                                   # samples per bit after resampling
    DEC = 10

    def __init__(self, rate):
        self.rate = rate
        self.phase = 0.0
        n = 161
        m = np.arange(n) - (n - 1) / 2
        h = np.sinc(2 * 2400 / rate * m) * np.hamming(n)
        self.taps = h / h.sum()
        self.tail = np.zeros(n - 1, complex)
        self.skip = 0                          # samples to the next one we keep
        self.low = np.zeros(0, complex)        # at rate / DEC
        self.t = 0.0                           # position of the next resampled value in `low`
        self.step = rate / self.DEC / (1187.5 * self.SPS)
        self.bb = np.zeros(0, complex)         # at 16 samples per bit
        self.energy = np.zeros(self.SPS)
        self.off = 0
        self.last = 0j
        self.reg = 0
        self.nbits = 0
        self.reset_text()

    def reset_text(self):
        self.ps_new = [None] * 4
        self.ps = ""
        self.rt = [None] * 64
        self.rt_flag = None
        self.rt_text = ""
        self.pi = None
        self.good = 0

    def feed(self, x):
        """True when the name or text changed."""
        n = len(x)
        w = 2 * math.pi * 57000 / self.rate
        mixed = x * np.exp(-1j * (self.phase + w * np.arange(n)))
        self.phase = (self.phase + w * n) % (2 * math.pi)
        buf = np.concatenate([self.tail, mixed])
        nt = len(self.taps)
        win = np.lib.stride_tricks.sliding_window_view(buf, nt)[self.skip::self.DEC]
        self.low = np.concatenate([self.low, win @ self.taps])
        self.skip = (self.skip - n) % self.DEC
        self.tail = buf[-(nt - 1):]
        # to exactly 16 samples per bit
        count = int((len(self.low) - 1 - self.t) / self.step)
        if count > 0:
            at = self.t + self.step * np.arange(count)
            i = at.astype(int)
            f = at - i
            self.bb = np.concatenate([self.bb, self.low[i] * (1 - f) + self.low[i + 1] * f])
            self.t += self.step * count
            drop = int(self.t)
            self.low, self.t = self.low[drop:], self.t - drop
        S = self.SPS
        if len(self.bb) < S * 80:
            return False
        # each bit is a half up, half down (or the other way round)
        c = np.cumsum(np.concatenate([[0], self.bb]))
        m = len(self.bb) - S
        k = c[S // 2:S // 2 + m] - c[:m]
        k = k - (c[S:S + m] - c[S // 2:S // 2 + m])
        bits = (m - S) // S
        e = (np.abs(k[:bits * S].reshape(bits, S)) ** 2).sum(axis=0)
        self.energy = 0.7 * self.energy + e
        best = int(np.argmax(self.energy))
        move = (best - self.off + S // 2) % S - S // 2
        self.off += move                       # crossing a border slips one bit; the next group finds itself again
        if self.off < 0 or self.off >= S:
            self.off %= S
        sym = k[self.off:self.off + bits * S:S]
        self.bb = self.bb[bits * S:]
        turned = np.real(sym * np.conj(np.concatenate([[self.last], sym[:-1]]))) < 0
        self.last = sym[-1]
        before = (self.ps, self.rt_text)
        for b in turned.tolist():
            self.reg = (self.reg << 1 | b) & ((1 << 104) - 1)
            self.nbits += 1
            if self.nbits >= 26 and rds_ok(self.reg & 0x3FFFFFF, "D"):
                self._group(self.reg)
        return (self.ps, self.rt_text) != before

    def _group(self, g):
        a, b, c, d = (g >> 78 & 0x3FFFFFF, g >> 52 & 0x3FFFFFF, g >> 26 & 0x3FFFFFF, g & 0x3FFFFFF)
        if not rds_ok(b, "B") or not (rds_ok(a, "A") or rds_ok(c, "C", "c")):
            return
        self.nbits = 0
        self.good += 1
        B, D = b >> 10, d >> 10
        if rds_ok(a, "A"):
            pi = a >> 10
            if self.pi is not None and pi != self.pi:
                good = self.good
                self.reset_text()
                self.good = good
            self.pi = pi
        kind, chars = B >> 12, lambda v: "".join(chr(ch) if 32 <= ch < 127 else " " for ch in (v >> 8, v & 255))
        if kind == 0:
            i, two = B & 3, chars(D)
            if self.ps_new[i] not in (None, two):       # another name on its way
                self.ps_new = [None] * 4
            self.ps_new[i] = two
            if None not in self.ps_new:
                self.ps = "".join(self.ps_new).strip()
        elif kind == 2 and not B >> 11 & 1 and rds_ok(c, "C"):
            flag = B >> 4 & 1
            if flag != self.rt_flag:
                self.rt, self.rt_flag = [None] * 64, flag
            i = (B & 15) * 4
            four = ["\r" if ch == 13 else chr(ch) if 32 <= ch < 127 else " " for ch in (c >> 18, c >> 10 & 255, D >> 8, D & 255)]
            again = self.rt[i:i + 4] == four               # it starts over: that was all of it
            self.rt[i:i + 4] = four
            text = self.rt[:self.rt.index("\r")] if "\r" in self.rt else self.rt
            if again or None not in text:
                self.rt_text = "".join(ch or " " for ch in text).strip()


# ───────────────────────── SAME (weather radio alerts) ─────────────────────────

SAME_EVENTS = {
    "TOR": "Tornado warning", "TOA": "Tornado watch", "SVR": "Severe thunderstorm warning", "SVA": "Severe thunderstorm watch",
    "FFW": "Flash flood warning", "FFA": "Flash flood watch", "FLW": "Flood warning", "FLA": "Flood watch", "SVS": "Severe weather statement",
    "WSW": "Winter storm warning", "WSA": "Winter storm watch", "BZW": "Blizzard warning", "HWW": "High wind warning", "HUW": "Hurricane warning",
    "HUA": "Hurricane watch", "TRW": "Tropical storm warning", "TRA": "Tropical storm watch", "EWW": "Extreme wind warning",
    "SMW": "Special marine warning", "SPS": "Special weather statement", "TSW": "Tsunami warning", "FRW": "Fire warning",
    "CAE": "Child abduction emergency", "CEM": "Civil emergency message", "EVI": "Evacuate immediately", "SPW": "Shelter in place",
    "NIC": "National information center", "RWT": "Weekly test", "RMT": "Monthly test", "NPT": "National test", "DMO": "Demo",
}


class SameDecoder:
    """520.83 baud, 2083.3 Hz = 1, 1562.5 Hz = 0, letters lowest bit first. x: demodulated sound at 25 kHz."""

    def __init__(self, rate):
        self.rate = rate
        self.n = int(round(rate / 520.8333))
        self.k = 0
        self.tail = np.zeros(self.n - 1, complex), np.zeros(self.n - 1, complex)
        self.clock = SymbolClock(rate, 520.8333)
        self.clock.locked = (0.0, 1.0)
        self.reg = 0
        self.text = None
        self.nbits = 0
        self.seen = {}

    def _tone(self, x, freq, tail):
        w = 2 * math.pi * freq / self.rate
        z = np.concatenate([tail, x * np.exp(-1j * w * (self.k + np.arange(len(x))))])
        c = np.cumsum(np.concatenate([[0], z]))
        return np.abs(c[self.n:] - c[:-self.n]), z[-(self.n - 1):]

    def feed(self, x):
        a, ta = self._tone(x, 6250 / 3, self.tail[0])
        b, tb = self._tone(x, 1562.5, self.tail[1])
        self.tail = ta, tb
        self.k = (self.k + len(x)) % (12 * self.rate)          # both tones repeat after 12 s
        d = (a - b) / np.maximum(1e-9, a + b)
        out = []
        for v in self.clock.feed(d):
            self.reg = self.reg >> 1 | (0x80000000 if v > 0 else 0)
            if self.text is None:
                if self.reg == 0x435A435A:                      # "ZCZC"
                    self.text, self.nbits = "ZCZC", 0
                continue
            self.nbits += 1
            if self.nbits % 8:
                continue
            ch = self.reg >> 24
            if 32 <= ch < 127 and len(self.text) < 268:
                self.text += chr(ch)
            if not 32 <= ch < 127 or len(self.text) >= 268 or self._whole():
                m = self._message()
                self.text = None
                if m:
                    out.append(m)
        return out

    def _whole(self):
        """ZCZC-ORG-EEE-PSSCCC(-...)+TTTT-JJJHHMM-LLLLLLLL-"""
        plus = self.text.find("+")
        return plus > 0 and self.text[plus:].count("-") >= 3

    def _message(self):
        p = self.text.split("-")
        if len(p) < 6 or "+" not in self.text or len(p[2]) != 3:
            return None
        now = time.time()
        if now - self.seen.get(self.text, -1e9) < 900:          # sent three times in a row
            return None
        self.seen = {self.text: now}
        return {"proto": "ALERT", "baud": 521, "addr": p[-2].strip(), "func": p[2], "kind": "text", "errors": 0, "t": int(now),
                "text": SAME_EVENTS.get(p[2], f"Alert {p[2]}"), "test": p[2] in ("RWT", "RMT", "NPT", "DMO")}
