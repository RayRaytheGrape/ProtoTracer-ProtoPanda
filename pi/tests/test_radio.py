"""The radio service with made-up receivers: pagers, station names, alerts, sound modes, settings, Wi-Fi position,
and a made-up noisy head for the noise test."""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
with contextlib.redirect_stdout(io.StringIO()):
    import test_decoders as td
import protopanda_sdr as ps
import radio_quiet as rq
import wifi_location as wl

RATE = 250000


def fm(base, dev, rate=RATE, noise=0.05):
    x = 0.5 * np.exp(2j * np.pi * np.cumsum(base * dev) / rate)
    return (x + noise * (td.rng.standard_normal(len(x)) + 1j * td.rng.standard_normal(len(x)))).astype(np.complex64)


class Bridge:
    def __init__(self): self.events, self.sent, self.media = [], [], self; self.frames = []
    def publish(self, k, d): self.events.append((k, json.loads(json.dumps(d))))
    def send(self, o): self.sent.append(o); return True, None
    def add_log(self, l): pass
    def show_frame(self, rgb, right=None): self.frames.append((rgb, right))


class Source(ps.DemoSource):
    """Plays one recording, then noise."""
    def __init__(self, iq): super().__init__(); self.iq, self.at, self.tuned = iq, 0, []
    def set_freq(self, f): self.freq = f; self.tuned.append(f)
    def read(self, n):
        time.sleep(n / self.rate / 6)
        b = self.iq[self.at:self.at + n]; self.at += n
        return np.concatenate([b, 0.05 * (td.rng.standard_normal(n - len(b)) + 0j)]).astype(np.complex64)


def service(iq, **conf):
    b = Bridge()
    s = ps.SdrService(b, conf_path=os.path.join(tempfile.mkdtemp(), "sdr.json"))
    s.update(conf)
    src = Source(iq)
    s._open_source = lambda: src
    return s, b, src


def listen(iq, until, **conf):
    s, b, src = service(iq, **conf)
    s.start()
    end = time.time() + 15
    while time.time() < end and s.running and not until(s):
        time.sleep(0.05)
    err = s.error
    s.stop()
    assert not err, err
    return s, b, src


def test_pagers():
    msgs = [(1234567, 3, "text", "Fursuit parade at 3 in the main hall"), (200, 0, "digits", "5550199")]
    x = np.concatenate([np.zeros(RATE // 4), td.wave([(td.pocsag(msgs), 1200)], RATE), np.zeros(RATE // 4),
                        td.wave(td.flex(0xDEA0, [td.flex_text(77, "four level flex")] + [[]] * 3), RATE), np.zeros(RATE // 4)])
    s, b, _ = listen(fm(x, 4500), lambda s: len(s.messages) >= 3, audio="pager", freq=439987500, pager_panel=True)
    assert [m["text"] for m in s.messages] == ["four level flex", "5550199", "Fursuit parade at 3 in the main hall"], list(s.messages)
    assert [k for k, _ in b.events].count("pager") == 3 and b.frames[-1][1]


def test_rds_and_weather():
    td_x = {}
    real = td.rd.RdsDecoder.feed
    # reuse the signal test_decoders makes
    def grab(self, x): td_x.setdefault("x", []).append(x); return real(self, x)
    td.rd.RdsDecoder.feed = grab
    with contextlib.redirect_stdout(io.StringIO()): td.test_rds()
    td.rd.RdsDecoder.feed = real
    s, b, _ = listen(fm(np.concatenate(td_x["x"]), 75000), lambda s: s.rds and s.rds["ps"] and s.rds["rt"], audio="wfm", freq=101100000)
    assert s.rds["ps"] == "PANDA FM" and s.rds["rt"].startswith("Now playing"), s.rds
    bits = [int(q) for ch in b"\xab" * 16 + b"ZCZC-WXR-SVR-026125+0030-3561830-KDTX/NWS-" for q in format(ch, "08b")[::-1]]
    f = td.wave([([6250 / 3 if q else 1562.5 for q in bits], 520.8333)], RATE)
    x = np.concatenate([np.zeros(RATE // 4), np.sin(2 * np.pi * np.cumsum(f) / RATE), np.zeros(RATE)])
    s, b, _ = listen(fm(x, 4000), lambda s: s.messages, audio="nfm", freq=162550000)
    assert s.messages[0]["text"] == "Severe thunderstorm warning" and s.alert


def test_sidebands():
    t = np.arange(RATE) / RATE
    def level(mode, f):
        d, out = ps.Demod(mode), b""
        iq = (0.3 * np.exp(2j * np.pi * f * t)).astype(np.complex64)
        for i in range(0, RATE, 12500):
            d.process(iq[i:i + 12500]); 
            d.agc = 1.0                       # a fixed level, to compare
        a = np.abs(np.fft.rfft(d.sound * np.hanning(len(d.sound))))
        return a.max(), a.argmax() * 25000 / len(d.sound)
    for mode, good, bad in (("usb", 1000, -1000), ("lsb", -1000, 1000), ("cw", 700, -700)):
        a, f = level(mode, good); b, _ = level(mode, bad)
        assert a > 100 * b and abs(f - abs(good)) < 30, (mode, a, b, f)


def test_settings():
    s, _, src = service(np.zeros(0), google_key="abc_DEF-1", audio="nonsense", view="<x>", speed="4", radar_km=1e9, radar_info=0)
    st = s.state()
    assert st["conf"]["audio"] == "wfm" and st["conf"]["view"] == "both" and st["conf"]["speed"] == 4 and st["conf"]["radar_km"] == 500 and st["conf"]["radar_info"] is False
    assert st["google_key"] is True and "abc_DEF" not in json.dumps(st)
    s.update({"google_key": "a b&c"}); assert s.state()["google_key"] is False
    assert (ps.H, ps.W, 3) == s._render_text("x", "a long text " * 20 + "W" * 40, (1, 2, 3)).shape
    s, _, src = listen(np.zeros(0), lambda s: src_tuned(s), audio="cw", freq=14050000)
    assert src.tuned[0] == 14050000 - 700


class Head(Bridge):
    """A head whose parts make a known amount of noise, and which does what {"cmd":"rf"} says."""
    CLOCK = {16: 1.0, 17: .5, 18: .6, 19: .08, 20: .4, 21: .9, 22: 1.6, 23: .3, 24: .7}

    def __init__(self, answers=True, old=False):
        super().__init__()
        self.rf, self.rf_at, self.rf_ok, self.answers, self.old = None, 0.0, None, answers, old
        self.set, self.taken = dict(rq.NORMAL), False

    def send(self, o):
        if o.get("cmd") == "rf" and self.old: self.rf_ok = False
        elif o.get("cmd") == "rf" and self.answers:
            self.set = {k: o[k] for k in "pdcl"}
            self.rf, self.rf_at, self.rf_ok = dict(self.set, type="rf"), time.monotonic(), True
        return super().send(o)

    def panels_taken(self): return self.taken

    def noise(self):
        s = self.set
        return 1 + 4 * (s["l"] == 0) + 5 * (s["p"] == "run") + 40 * (s["p"] != "stop") * self.CLOCK[s["c"]] * 2.0 ** (s["d"] - 3)


class NoisySource(ps.DemoSource):
    """An FM station (or an empty channel) with the head's noise on top."""
    name, SPEED = "rtl", 8
    def __init__(self, head, amp): super().__init__(); self.head, self.amp, self.k, self.set_gains = head, amp, 0, []
    def set_gain(self, g): self.set_gains.append(g)
    def read(self, n):
        time.sleep(n / self.rate / self.SPEED)
        t = (self.k + np.arange(n)) / self.rate; self.k += n
        x = self.amp * np.exp(1j * 60 * np.sin(2 * np.pi * 1000 * t))                    # 60 kHz up and down
        e = np.sqrt(self.head.noise() / 2) * .012 * (td.rng.standard_normal(n) + 1j * td.rng.standard_normal(n))
        return (x + e).astype(np.complex64)


def noisy(head, amp, **conf):
    s = ps.SdrService(head, conf_path=os.path.join(tempfile.mkdtemp(), "sdr.json"))
    s.update(conf)
    src = NoisySource(head, amp)
    def opened(): s.speed = 480.0; return src
    s._open_source = opened
    return s, src


def wait(what, secs=30):
    end = time.time() + secs
    while time.time() < end and not what(): time.sleep(.02)
    assert what()


def test_noise_test():
    rq.NoiseTest.FACE_S = .3
    db = lambda a, b: 10 * np.log10(a / b)
    for amp, conf in ((.3, dict(audio="wfm", freq=101100000)), (0, dict(audio="wfm", freq=91500000)), (0, dict(audio="nfm", freq=146520000, gain=20.7))):
        h = Head(); s, src = noisy(h, amp, **conf)
        s.start_test(); wait(lambda: not s.test.running)
        r = s.test.info; assert r["state"] == "done", r
        rows = {x["name"]: x["db"] for x in r["rows"]}
        base = h.noise() if h.set == rq.NORMAL else 50
        for name, true in (("Ear lights resting", 46), ("Softer", 16), ("Panel LEDs off", 41), ("Panel wires still", 1), ("Panel clock 8.4 MHz, the quietest here", 9.2), ("Softest, with that clock", 6.4)):
            assert abs(rows[name] - db(true, 50)) < 1.5, (amp, name, rows[name], db(true, 50))
        assert r["clock"] == 19 and s.conf["clocks"] == {str(conf["freq"]): 19} and "panel ribbons" in r["say"], r["say"]
        assert ("Gain fixed at 29.7 dB instead of Auto" in rows) == (amp > 0)
        assert [i["pct"] for k, i in h.events if k == "sdrquiet" and i["state"] == "run"] == sorted(i["pct"] for k, i in h.events if k == "sdrquiet" and i["state"] == "run")
        wait(lambda: h.set["c"] == 19 and h.set["p"] == "run"); assert src.set_gains[-1] == conf.get("gain", "auto")
        s.update({"freq": 88700000}); wait(lambda: h.set["c"] == 16)                      # another station: the normal clock
        s.update({"freq": conf["freq"]}); wait(lambda: h.set["c"] == 19)
        s.stop(); assert h.set == rq.NORMAL
        assert json.load(open(s.conf_path))["clocks"] == {str(conf["freq"]): 19}
        s.reset_quiet(); assert s.conf["clocks"] == {}


def test_noise_test_problems():
    for h, why in ((Head(old=True), "too old"), (Head(answers=False), "doesn't answer")):
        s, _ = noisy(h, .3); s.start_test(); wait(lambda: not s.test.running)
        assert s.test.info["state"] == "failed" and why in s.test.info["why"], s.test.info
        assert s.running and s.conf["clocks"] == {}; s.stop()
    s, _ = noisy(Head(), .3); s.start_test(); time.sleep(.5); s.update({"freq": 99500000}); wait(lambda: not s.test.running)
    assert "retuned" in s.test.info["why"]; s.start_test(); time.sleep(.5); s.stop(); assert "stopped" in s.test.info["why"]
    s, _, _ = service(np.zeros(0)); s.start_test(); wait(lambda: not s.test.running); assert "no RTL-SDR" in s.test.info["why"]; s.stop()
    s.update({"view": "radar"}); s.start_test(); assert "station" in s.test.info["why"]


def test_quiet_while_listening():
    rq.Quiet.EVERY = .3
    h = Head(); s, _ = noisy(h, .3, audio="wfm", soft=9, clocks={"101100000": 24}); s.start()
    assert s.conf["soft"] == 3 and s.conf["clocks"] == {}, "limits; and the page can't set clocks"
    wait(lambda: h.set == dict(rq.NORMAL, d=0))                                         # nobody listens: the lights go on as usual
    import queue
    q = queue.Queue(maxsize=5); s.audio_clients.append(q); s.changed.set()
    wait(lambda: h.set == dict(rq.NORMAL, d=0, l=1))
    s.update({"dark": True}); time.sleep(.2); assert h.set["p"] == "run", "the radio picture is on the panels"
    s.update({"panels": False}); wait(lambda: h.set["p"] == "stop")
    n = len([o for o in h.sent if o["cmd"] == "rf"]); time.sleep(1); assert 2 <= len([o for o in h.sent if o["cmd"] == "rf"]) - n <= 5, "reminders"
    h.taken = True; wait(lambda: h.set["p"] == "run"); h.taken = False; wait(lambda: h.set["p"] == "stop")
    s.update({"rest_leds": False}); wait(lambda: h.set["l"] == 0)
    s.stop(); assert h.set == rq.NORMAL
    s, b, _ = listen(np.zeros(0), lambda s: len(s.bridge.frames) > 3, soft=3); assert not [o for o in b.sent if o["cmd"] == "rf"], "demo signals: nothing to keep quiet"


def test_fm_against_noise():
    """A weak station in noise: the new demodulator has to beat plain FM demodulation of everything, and leave a good one alone."""
    t = np.arange(RATE) / RATE
    x = np.exp(1j * 75 * np.sin(2 * np.pi * 1000 * t)).astype(np.complex64)
    class Plain:
        prev = np.complex64(1)
        def process(self, iq):
            d = np.concatenate([[self.prev], iq]); self.prev = iq[-1]; return np.angle(d[1:] * np.conj(d[:-1]))
    def clean(iq, plain):
        d, out = ps.Demod("wfm"), []
        if plain: d.fm = Plain()
        for i in range(0, RATE, 12500): d.process(iq[i:i + 12500]); out.append(d.sound)
        y = np.concatenate(out)[5000:]; p = np.abs(np.fft.rfft(y * np.hanning(len(y)))) ** 2; k = round(1000 * len(y) / 25000)
        return 10 * np.log10(p[k - 3:k + 4].sum() / (p.sum() - p[k - 3:k + 4].sum()))
    hiss = .63 * (td.rng.standard_normal(RATE) + 1j * td.rng.standard_normal(RATE)) / 2 ** .5
    pulses = np.zeros(RATE, complex); pulses[td.rng.integers(0, RATE, 1500)] = 8
    for noise, better in ((hiss, 1), (pulses, 0)):
        y = (x + noise).astype(np.complex64); old, new = clean(y, True), clean(y, False)
        assert new >= old + better, (old, new)
    assert clean(x, False) > 60, clean(x, False)


def src_tuned(s):
    return s.source is not None and s.source.tuned


def test_wifi():
    aps = [{"bssid": f"00:11:22:33:44:{i:02X}", "ssid": f"n{i}", "dbm": -50 - i, "chan": 6} for i in range(5)]
    junk = [{"bssid": "02:11:22:33:44:55", "ssid": "phone"}, {"bssid": "00:11:22:33:44:99", "ssid": "x_nomap"},
            {"bssid": "00:11:22:33:44:98", "ssid": "ProtoPanda"}, {"bssid": "bad", "ssid": ""}]
    pts = wl.usable(aps + junk, "ProtoPanda")
    assert len(pts) == 5 and pts[0]["signalStrength"] == -50 and "ssid" not in json.dumps(pts).lower()

    from http.server import BaseHTTPRequestHandler, HTTPServer
    asked, answer = [], {"location": {"lat": 42.5, "lng": -83.1}, "accuracy": 40}
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            d = json.dumps(answer).encode(); self.send_response(200); self.end_headers(); self.wfile.write(d)
        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    wl.BEACONDB = f"http://127.0.0.1:{srv.server_port}/"
    seen = {"ok": True, "aps": aps, "own": ""}
    b = Bridge()
    s = ps.SdrService(b, conf_path=os.path.join(tempfile.mkdtemp(), "sdr.json"), wifi_scan=lambda: seen)
    time.sleep(0.2); assert not asked, "nothing is sent while it is off"
    s.update({"wifi_loc": True})
    for _ in range(40):
        if s.conf["lat"] is not None: break
        time.sleep(0.05)
    assert (s.conf["lat"], s.conf["lon"], s.conf["loc_src"]) == (42.5, -83.1, "wifi") and asked[0]["considerIp"] is False
    s.wifi.once(); assert len(asked) == 1, "same networks: not asked again"
    answer.update(fallback="ipf"); s.wifi.last = (frozenset(), 0); s.wifi.once()
    assert "rough" in s.wifi.note and s.conf["lat"] == 42.5
    del answer["fallback"]; answer["location"] = {"lat": 1, "lng": 2}
    s.update({"lat": 10, "lon": 20, "loc_src": "typed"}); s.wifi.last = (frozenset(), 0); s.wifi.once()
    assert s.conf["lat"] == 10, "a typed position wins"
    # the iPhone first; the Wi-Fi only once it has been quiet for 15 minutes, or is kilometres vague
    phone = {"lat": 42.3, "lon": -83.2, "loc_src": "iphone", "loc_acc": 8}
    s.update(phone); assert not s.wifi._wanted() and s.conf["lat"] == 42.3
    s.conf["loc_t"] -= 901; assert s.wifi._wanted(); s.wifi.once(); assert (s.conf["lat"], s.conf["loc_src"]) == (1, "wifi")
    s.update(dict(phone, loc_acc=5000)); assert s.wifi._wanted()
    s.update(phone); s.wifi.once(); assert s.conf["loc_src"] == "iphone", "a late Wi-Fi answer doesn't win"
    s.conf["loc_t"] -= 901; wl.BEACONDB = "http://127.0.0.1:9/"; s.wifi._wanted(); s.wifi.last = (frozenset(), 0); s.wifi.once()
    assert s.conf["lat"] == 42.3 and "internet" in s.wifi.note, "nothing found: the last known spot stays"
    s.update({"wifi_loc": False}); srv.shutdown()


for name, fn in list(globals().items()):
    if name.startswith("test_"):
        fn(); print("ok  ", name)
