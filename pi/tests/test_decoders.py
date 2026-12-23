"""Round trips for radio_decoders.py: made-up signals in, text out, with noise, clock error and offset."""
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import radio_decoders as rd

rng = np.random.default_rng(7)
RATE = 25000


def wave(parts, rate=RATE, ppm=0):
    """[(symbols, baud)] -> samples, each symbol held, edges a little rounded."""
    out, t = [], 0.0
    for syms, baud in parts:
        n = rate / baud * (1 + ppm * 1e-6)
        at = np.round(t + n * np.arange(len(syms) + 1)).astype(int)
        out.append(np.repeat(np.asarray(syms, float), np.diff(at)))
        t += n * len(syms)
    return np.convolve(np.concatenate(out), np.ones(5) / 5, "same")


def run(dec, x, noise=0.0, dc=0.0, gain=1.0, block=1250):
    lead = rng.normal(0, 0.8, RATE // 5)
    x = np.concatenate([lead, x + rng.normal(0, noise, len(x)), lead]) * gain + dc
    out = []
    for i in range(0, len(x), block):
        out += dec.feed(x[i:i + block]) or []
    return out


# ── POCSAG encoder ──
def pocsag(msgs):
    def word(d21):
        w = rd.bch_encode(d21) << 1
        return w | rd.ones(w) & 1
    slots = []
    for addr, func, kind, text in msgs:
        while len(slots) % 16 != (addr & 7) * 2:
            slots.append(rd.POCSAG_IDLE)
        slots.append(word((addr >> 3) << 2 | func))
        if kind == "text":
            bits = "".join(format(rd.reverse_bits(ord(c), 7), "07b") for c in text)
            bits += "0" * (-len(bits) % 20)
        else:
            text += " " * (-len(text) % 5)
            bits = "".join(format(rd.reverse_bits(rd.POCSAG_DIGITS.index(c), 4), "04b") for c in text)
        slots += [word(1 << 20 | int(bits[i:i + 20], 2)) for i in range(0, len(bits), 20)]
        slots.append(rd.POCSAG_IDLE)
    slots += [rd.POCSAG_IDLE] * (-len(slots) % 16)
    bits = "10" * 288
    for i in range(0, len(slots), 16):
        bits += format(rd.POCSAG_SYNC, "032b") + "".join(format(w, "032b") for w in slots[i:i + 16])
    return [-1 if b == "1" else 1 for b in bits]


# ── FLEX encoder ──
def fword(d21):
    w = rd.reverse_bits(rd.bch_encode(rd.reverse_bits(d21, 21)), 31)
    return w | (rd.ones(w) & 1) << 31


def flex(code, phases, cycle=3, frame=77):
    baud, levels = rd.FLEX_MODES[code]
    sync = code << 48 | rd.FLEX_MARK << 16 | code ^ 0xFFFF
    s16 = [1, -1] * 40 + [-1 if sync >> i & 1 else 1 for i in range(63, -1, -1)] + [1, -1] * 8
    info = cycle << 4 | frame << 8
    info |= (15 - sum(info >> s & 15 for s in (4, 8, 12, 16))) & 15
    fw = fword(info)
    s16 += [1 if fw >> i & 1 else -1 for i in range(32)]
    fast = baud == 3200
    words = [[fword(w) for w in p + [0] * (88 - len(p))] for p in phases]
    data = [1, -1] * (baud * 25 // 2000)
    def bit(p, c):
        return words[p][(c >> 8) * 8 + (c & 7)] >> (c >> 3 & 31) & 1
    for c in range(2816):
        for hi in ((0, 2) if fast else (0,)):
            a, b = bit(hi, c), bit(hi + 1, c) if levels == 4 else 0
            data.append((1 if a else -1) * (1 / 3 if levels == 4 and b else 1))
    return [(s16, 1600), (data, baud)]


def flex_text(cap, text, frag=3, more=0, at=3):
    chars = (["\x03"] if frag == 3 else []) + list(text)
    chars += ["\x03"] * (-len(chars) % 3)
    body = [frag << 11 | more << 10] + [ord(chars[i]) | ord(chars[i + 1]) << 7 | ord(chars[i + 2]) << 14 for i in range(0, len(chars), 3)]
    return [2 << 10, cap + 0x8000, 5 << 4 | at << 7 | len(body) << 14] + body


def flex_digits(cap, text):
    text += "\x0c" * (-(len(text) * 4 + 2) % 21 // 4)
    bits = "00" + "".join(format(12 if c == "\x0c" else rd.FLEX_DIGITS.index(c), "04b")[::-1] for c in text)
    bits += "0" * (-len(bits) % 21)
    body = [int(bits[i:i + 21][::-1], 2) for i in range(0, len(bits), 21)]
    return [2 << 10, cap + 0x8000, 3 << 4 | 3 << 7 | (len(body) - 1) << 14] + body


def test_bch():
    for d in (0, 1, 0x155555, 0x1FFFFF, 0xABCDE):
        cw = rd.bch_encode(d)
        assert rd.bch_fix(cw) == (cw, 0)
        for i in range(31):
            assert rd.bch_fix(cw ^ 1 << i)[0] == cw
            assert rd.bch_fix(cw ^ 1 << i ^ 1 << (i * 7 + 3) % 31)[0] == cw or i == (i * 7 + 3) % 31
    # the standard's own sync and idle words
    assert rd.bch_syndrome(rd.POCSAG_IDLE >> 1) == 0 and rd.bch_syndrome(rd.POCSAG_SYNC >> 1) == 0


def test_pocsag():
    msgs = [(1234567, 3, "text", "Meet at the con entrance, bring the spare battery! 12:30"), (2008, 0, "digits", "555-0199"), (133703, 3, "text", "second one")]
    for baud in (512, 1200, 2400):
        for sign in (1, -1):
            for ppm, noise, dc in ((0, 0, 0), (80, 0.35, 0.4), (-80, 0.35, -0.7)):
                got = run(rd.PagerDecoder(RATE), sign * wave([(pocsag(msgs), baud)], ppm=ppm), noise, dc, 0.6)
                want = [(a, t) for a, _, _, t in msgs]
                assert [(m["addr"], m["text"]) for m in got] == want and all(m["baud"] == baud for m in got), (baud, sign, ppm, got)


def test_flex():
    a = flex_text(1001, "Dinner is ready, come downstairs.")
    b, c, d = flex_digits(2002, "0123456789"), flex_text(3003, "phase C here"), flex_text(4004, "and D")
    for code, (baud, levels) in rd.FLEX_MODES.items():
        ph = {(1600, 2): [a], (1600, 4): [a, b], (3200, 2): [a, [], c], (3200, 4): [a, b, c, d]}[baud, levels]
        want = {(1600, 2): "a", (1600, 4): "ab", (3200, 2): "ac", (3200, 4): "abcd"}[baud, levels]
        texts = {"a": (1001, "Dinner is ready, come downstairs."), "b": (2002, "0123456789"), "c": (3003, "phase C here"), "d": (4004, "and D")}
        ph = ph + [[]] * (4 - len(ph))
        for sign in (1, -1):
            for ppm, noise, dc in ((0, 0, 0), (60, 0.12, 0.3), (-60, 0.12, -0.3)):
                got = run(rd.PagerDecoder(RATE), sign * wave(flex(code, ph), ppm=ppm), noise, dc, 0.6)
                assert [(m["addr"], m["text"]) for m in got] == [texts[k] for k in want], (hex(code), sign, ppm, got)
                assert got[0]["frame"] == "03.077"
    # a long message over two frames
    dec = rd.PagerDecoder(RATE)
    x = np.concatenate([wave(flex(0x870C, [flex_text(5, "first half, ", 3, 1)])), wave(flex(0x870C, [flex_text(5, "second half.", 0, 0)], frame=78))])
    got = run(dec, x)
    assert [m["text"] for m in got] == ["first half, second half."], got


def test_noise():
    dec, t0 = rd.PagerDecoder(RATE), time.perf_counter()
    got = run(dec, rng.normal(0, 1, RATE * 60))
    print(f"   60 s of noise: {len(got)} messages, {time.perf_counter() - t0:.2f} s of work")
    assert not got


def test_rds():
    def block(d, off): return d << 10 | rd.rds_check(d) ^ rd.RDS_OFFSETS[off]
    pi, name, text = 0x54A8, "PANDA FM", "Now playing: something with a good beat"
    text = (text + "\r").ljust(64)
    groups = []
    for r in range(12):
        for i in range(4):
            groups.append((pi, 0x0408 | i, 0xE0CD, ord(name[2 * i]) << 8 | ord(name[2 * i + 1])))
        for i in range(16):
            q = [ord(c) for c in text[i * 4:i * 4 + 4]]
            groups.append((pi, 0x2400 | i, q[0] << 8 | q[1], q[2] << 8 | q[3]))
    groups = groups[:60]
    bits = [int(b) for g in groups for d, o in zip(g, "ABCD") for b in format(block(d, o), "026b")]
    diff, last = [], 0
    for b in bits:
        last ^= b; diff.append(last)
    rate = 250000
    half = [v for b in diff for v in ((1, -1) if b else (-1, 1))]
    bb = wave([(half, 2375)], rate, ppm=20)
    t = np.arange(len(bb)) / rate
    x = 0.4 * np.sin(2 * np.pi * 1000 * t) + 0.09 * np.sin(2 * np.pi * 19000 * t) + 0.04 * bb * np.cos(2 * np.pi * 57001 * t + 1) + rng.normal(0, 0.02, len(t))
    dec, t0 = rd.RdsDecoder(rate), time.perf_counter()
    for i in range(0, len(x), 12500):
        dec.feed(x[i:i + 12500])
    print(f"   RDS: {dec.ps!r} {dec.rt_text!r}, {len(t) / rate:.1f} s in {time.perf_counter() - t0:.2f} s")
    assert dec.ps == name and dec.rt_text == text.split("\r")[0] and dec.pi == pi


def test_same():
    head = "ZCZC-WXR-TOR-026125-026163+0030-3561830-KDTX/NWS-"
    bits = [int(b) for ch in b"\xab" * 16 + head.encode() for b in format(ch, "08b")[::-1]]
    f = wave([([6250 / 3 if b else 1562.5 for b in bits], 520.8333)])
    burst = 0.5 * np.sin(2 * np.pi * np.cumsum(f) / RATE)
    gap = np.zeros(RATE)
    got = run(rd.SameDecoder(RATE), np.concatenate([burst, gap, burst, gap, burst]), 0.1)
    assert len(got) == 1 and got[0]["text"] == "Tornado warning" and got[0]["addr"] == "KDTX/NWS" and not got[0]["test"], got


for name, fn in list(globals().items()):
    if name.startswith("test_"):
        fn(); print("ok  ", name)
