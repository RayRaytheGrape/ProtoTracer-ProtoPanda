"""The radio service with made-up receivers: pagers, station names, alerts, sound modes, settings, Wi-Fi position."""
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
    s.update({"wifi_loc": False}); srv.shutdown()


for name, fn in list(globals().items()):
    if name.startswith("test_"):
        fn(); print("ok  ", name)
