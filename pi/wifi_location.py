"""Where the head is, from the Wi-Fi networks around it: the backup for when no phone tells it.

The names in the air are not used, only the addresses (BSSIDs) and strengths of the access points nearby:
they are sent to a lookup service that knows where many of them are. BeaconDB is free and needs no key;
with a Google key in the settings Google is asked first. Off until it is switched on, and nothing is sent
while the same networks are around as last time.
"""

import json
import re
import threading
import time
import urllib.error
import urllib.request

BEACONDB = "https://api.beacondb.net/v1/geolocate"
GOOGLE = "https://www.googleapis.com/geolocation/v1/geolocate"
AGENT = "ProtoPanda/1.0 (open source protogen visor)"
EVERY = 180                # seconds between looks while the planes radar is on
ASK_AGAIN = 1800           # same networks around: ask the service again only after this long
PHONE_FRESH = 900          # the phone's position counts this long; the app sends at least every 5 minutes
MAX_ACC = 2000             # metres; anything vaguer is a guess, not a position


class NoFix(Exception):
    """No position this time; the text is for the page."""


def usable(aps, own_ssid=""):
    """Access points worth sending: not hotspots that move about, not those that opted out."""
    out = {}
    for a in aps:
        mac, ssid = str(a.get("bssid") or "").lower(), str(a.get("ssid") or "")
        if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac) or ssid.endswith("_nomap") or (own_ssid and ssid == own_ssid):
            continue
        if int(mac[:2], 16) & 3:                       # made-up address: phone hotspots, guest networks
            continue
        out[mac] = {"macAddress": mac, "signalStrength": int(a.get("dbm") or -80)}
        if a.get("chan"):
            out[mac]["channel"] = int(a["chan"])
    return sorted(out.values(), key=lambda e: -e["signalStrength"])[:25]


def ask(url, points, timeout=12):
    body = json.dumps({"considerIp": False, "wifiAccessPoints": points}).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read(65536))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NoFix("these networks aren't on the map yet") from None
        if e.code in (400, 401, 403):
            raise NoFix(f"the lookup was refused ({e.code}): check the key") from None
        raise NoFix(f"the lookup service answered {e.code}") from None
    except (OSError, ValueError):
        raise NoFix("no internet right now") from None     # never the address: it can hold the key
    try:
        lat, lon, acc = float(data["location"]["lat"]), float(data["location"]["lng"]), float(data.get("accuracy") or 0)
    except (KeyError, TypeError, ValueError):
        raise NoFix("the lookup gave no position") from None
    if data.get("fallback") or acc > MAX_ACC:              # from the internet address or a phone mast
        raise NoFix("only a rough guess came back, not used")
    return lat, lon, int(acc) or 100


def locate(points, google_key=""):
    """(lat, lon, accuracy in m, service)"""
    if len(points) < 2:
        raise NoFix("not enough Wi-Fi networks around")
    if google_key:
        try:
            return (*ask(f"{GOOGLE}?key={google_key}", points), "Google")
        except NoFix:
            pass
    return (*ask(BEACONDB, points), "BeaconDB")


class WifiLocation:
    """Thread behind the "Find me by Wi-Fi" switch. `sdr` is the SdrService whose settings hold the position."""

    def __init__(self, sdr, scan):
        self.sdr = sdr
        self.scan = scan                # () -> {"ok":.., "aps":[..], "own":"hotspot name", "error":..}
        self.note = ""
        self.at = 0
        self.busy = False
        self.last = (frozenset(), 0.0)
        self.next = 0.0
        self.wake = threading.Event()
        self.thread = None

    def info(self):
        return {"note": self.note, "at": self.at, "busy": self.busy}

    def kick(self, now=False):
        """Settings changed, or (now) someone asked for a look."""
        if now:
            self.last = (frozenset(), 0.0)
            self.next = 0.0
        if self.sdr.conf.get("wifi_loc") and (self.thread is None or not self.thread.is_alive()):
            self.next = 0.0
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        self.wake.set()

    def _wanted(self):
        """A position from a phone (fresh) or typed in beats this one."""
        c = self.sdr.conf
        if c.get("lat") is not None:
            if c.get("loc_src") == "typed":
                self.note = "using the position you typed in"
                return False
            if (c.get("loc_src") in ("iphone", "browser") and time.time() - (c.get("loc_t") or 0) < PHONE_FRESH
                    and (c.get("loc_acc") or 0) <= MAX_ACC):           # "approximate location" is kilometres off
                self.note = "using your phone's position"
                self.last = (frozenset(), 0.0)          # once the phone goes quiet, look properly
                return False
        return True

    def _run(self):
        while self.sdr.conf.get("wifi_loc"):
            c = self.sdr.conf
            due = time.monotonic() >= self.next
            looking = c.get("view") == "radar" and self.sdr.running
            if due and (looking or not self.at or self.next == 0.0) and self._wanted():
                self.next = time.monotonic() + EVERY
                self.once()
            self.wake.wait(10)
            self.wake.clear()

    def once(self):
        self.busy = True
        try:
            r = self.scan()
            if not r.get("ok"):
                raise NoFix(r.get("error") or "can't look for networks right now")
            pts = usable(r.get("aps") or [], r.get("own") or "")
            macs = frozenset(p["macAddress"] for p in pts)
            old, asked = self.last
            if old and len(macs & old) * 2 >= len(macs | old) and time.monotonic() - asked < ASK_AGAIN:
                self.note = f"same {len(pts)} networks around, so you haven't moved"
                return
            lat, lon, acc, who = locate(pts, self.sdr.conf.get("google_key") or "")
            self.last = (macs, time.monotonic())
            if self.sdr.conf.get("wifi_loc") and self._wanted():
                self.sdr.update({"lat": lat, "lon": lon, "loc_acc": acc, "loc_src": "wifi"})
                self.at = int(time.time())
                self.note = f"found by {len(pts)} networks ({who})"
        except NoFix as e:
            self.note = str(e)                  # the last known position stays
        except Exception as e:
            self.note = f"didn't work ({type(e).__name__})"
        finally:
            self.busy = False
            if self.sdr.bridge:
                self.sdr.bridge.publish("sdrloc", {"wifi": self.info(), "conf": {k: self.sdr.conf.get(k) for k in ("lat", "lon", "loc_src", "loc_t", "loc_acc")}})
